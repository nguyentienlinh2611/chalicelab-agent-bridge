"""Nhận nút Linh bấm trong Telegram, bằng long polling. Duyệt/Từ chối dưới một kế hoạch: đúng việc của lệnh duyệt ở
terminal (gateway.approve_ref / deny_ref, cùng khoá, cùng sổ). Gộp/Không gộp dưới một PR: merge.press / merge.decline;
đây là đường duy nhất gộp được một PR. Chạy cạnh gateway: deploy/tunnel.py up gateway.

    python -m agent_bridge.approver

Chỉ nhận lần bấm của tài khoản đã ghi danh, trong cuộc trò chuyện đã ghi danh, với dữ liệu nút `a:<plan_ref>`,
`d:<plan_ref>`, `m:<ref>` hay `x:<ref>`. Mọi update khác bị bỏ, không trả lời; sổ kiểm toán ghi một dòng chỉ có mã
người gửi và loại update, không bao giờ chữ của tin. Lỗi Telegram ra stderr chỉ bằng tên lớp lỗi (URL mang token). Xoá
hay đổi tệp ghi danh thì approver dừng ở vòng hỏi sau; bật lại bằng cách khởi động lại tunnel.

Telegram giữ lần bấm tới 24 giờ khi approver tắt. Với Duyệt, Từ chối và Không gộp thì hàng chờ đó không bị bỏ: lần bấm
cho kế hoạch còn hạn là hợp lệ, kế hoạch đã hết hạn thì được báo "không còn". Lần bấm Gộp thì không bao giờ được thực
hiện muộn: quá STALE giây từ lần cuối biết hàng chờ rỗng thì không gộp; Linh được bảo bấm lại, hay được báo PR đã ở đâu
nếu nó đã xong.

Một luồng riêng (`watch`) mỗi phút xem lại PR của các run mức `merge` và gửi tin có nút Gộp khi một PR đạt mọi luật
(agent_bridge.merge). Luồng đó không bao giờ gộp và không bao giờ làm dừng vòng hỏi.
"""
from __future__ import annotations

import math
import re
import sys
import threading
import time
from collections.abc import Callable

from agent_bridge import gateway, merge, runs, telegram

DATA = re.compile(r"[admx]:" + gateway.NAME.pattern)  # so bằng fullmatch; m: Gộp, x: Không gộp
POLL = 50     # giây nhiều nhất Telegram giữ một lần getUpdates khi chưa có gì
WAIT = 60     # timeout của urllib cho lần getUpdates đó: dài hơn POLL
PAGE = 100    # số update nhiều nhất Telegram trả trong một lần; đủ số đó thì có thể còn lần bấm cũ hơn đang chờ
REPLY = 10    # timeout mỗi lời trả lời một lần bấm
RETRY = 5     # giây chờ sau một lỗi rồi hỏi lại
TRIES = 3     # lần gửi tin kết quả của Gộp/Không gộp: gửi trùng thì được, mất thì không
AGAIN = 2     # giây giữa hai lần gửi đó
STALE = 120   # giây từ lần cuối biết hàng chờ rỗng; lâu hơn thì không biết nút Gộp được bấm từ bao giờ
WATCH_EVERY = 60  # giây giữa hai lượt xem lại PR
FINAL = ("approved", "already", "denied", "gone")  # kết quả cuối: gỡ nút. cao_down/cao_error: giữ nút để bấm lại
NOT_HEARD = "Lần bấm này đến lúc máy chưa nghe. Bấm lại nếu bạn vẫn muốn gộp."
RECEIVED = {"m": "Đang xem lại PR rồi mới gộp, có thể mất một phút. Kết quả ở tin sau.",
            "x": "Đã nhận. Kết quả ở tin sau."}
KEEP = ("busy", "stale", "error")   # lần bấm Gộp/Không gộp chưa làm gì: để nguyên nút

GOAL = 60  # đơn vị UTF-16 (cách Telegram đếm; emoji là hai) đầu của mục tiêu đưa vào lời báo; toast Telegram chỉ nhận 200 ký tự


def _goal(ref: str) -> str:
    """Mấy chữ đầu của mục tiêu kế hoạch, đã làm sạch, hoặc "" khi không còn tệp. Phải đọc TRƯỚC khi duyệt/từ chối:
    từ chối xoá tệp. Chữ do ChatGPT gửi nên đi qua runs.plain như tin kế hoạch (điều khiển, bidi hiện thành \\uXXXX)."""
    with runs.lock(gateway.PENDING):
        d = runs.pending_load(gateway.PENDING, ref, gateway._now())
    obj = d["show"].get("objective") if d else None
    if not isinstance(obj, str) or not obj.split():
        return ""
    out, n = [], 0
    for c in " ".join(obj.split()):  # gộp khoảng trắng/xuống dòng trước, rồi làm sạch từng ký tự (không cắt giữa \\uXXXX)
        piece = runs.plain(c)
        w = len(piece.encode("utf-16-le")) // 2
        if n + w > GOAL:
            return f' ("{"".join(out).rstrip()}…")'
        out.append(piece)
        n += w
    return f' ("{"".join(out)}")'


def _words(out: str, ref: str, goal: str = "") -> str:
    who = f"kế hoạch {ref}{goal}"  # cùng mã với dòng đầu tin kế hoạch: Linh so được
    return {
        "approved": f"Đã duyệt lúc {time.strftime('%H:%M')} {who}. Bảo ChatGPT gọi lại.",  # giờ máy
        "already": f"Đã duyệt từ trước: {who}. Bảo ChatGPT gọi lại.",
        "denied": f"Đã từ chối {who}. Gọi lại sẽ lập kế hoạch mới.",
        "gone": f"Kế hoạch {ref}{goal} không còn (đã chạy, đã từ chối hoặc quá 30 phút).",
        "cao_down": f"Chưa duyệt được {who}: hộp CAO không chạy. Kế hoạch vẫn đang chờ, bấm lại sau.",
        "cao_error": f"Chưa duyệt được {who}: CAO trả lỗi. Kế hoạch vẫn đang chờ, bấm lại sau.",
    }[out]  # giá trị lạ: KeyError, không bao giờ nói "đã duyệt" hay gỡ nút


def _int(v: object) -> int | None:
    return v if type(v) is int else None  # bool không phải mã


def _from(update: dict) -> int | None:
    """Mã người gửi của một update bất kỳ, hoặc None. Chỉ con số: không tên, không chữ."""
    for v in update.values():
        if isinstance(v, dict) and isinstance(v.get("from"), dict):
            return _int(v["from"].get("id"))
    return None


def _call(conf: dict, method: str, body: dict, api) -> bool:
    """Một lời gọi Telegram, True khi được. Hỏng thì chỉ in tên lớp lỗi: việc của lần bấm không được làm lại, huỷ hay
    bỏ vì nó."""
    try:
        api(conf["token"], method, body, timeout=REPLY)
    except Exception as e:  # noqa: BLE001
        merge.log(f"approver: {method}: {type(e).__name__}")
        return False
    return True


def _say(conf: dict, text: str, api) -> bool:
    """Tin ghi lại kết quả: thông báo nổi biến mất sau vài giây."""
    return _call(conf, "sendMessage", {"chat_id": conf["chat_id"], "text": text}, api)


def _drop_buttons(conf: dict, msg: dict, api) -> None:
    if _int(msg.get("message_id")) is not None:
        _call(conf, "editMessageReplyMarkup", {"chat_id": conf["chat_id"], "message_id": msg["message_id"],
                                               "reply_markup": {"inline_keyboard": []}}, api)


def _say_for_sure(conf: dict, text: str, api) -> bool:
    for n in range(TRIES):
        if n:
            time.sleep(AGAIN)
        if _say(conf, text, api):
            return True
    return False


def _find(ref: str) -> dict | None:
    """Ứng viên của một nút, tìm lại lúc bấm: Linh bỏ khoá `merge` hay dọn run là nút hết tác dụng ngay."""
    return next((c for c in gateway.merge_candidates(gateway._now()) if c["ref"] == ref), None)


def _late(ref: str) -> tuple[str, dict]:
    """Kết quả của một lần bấm Gộp đến muộn: PR đã xong hay đang gộp thì nói vậy (approver có thể đã chết giữa lúc gộp
    và lúc báo), không thì mời bấm lại. Chỉ đọc bản ghi, và không đọc được thì vẫn phải trả lời."""
    try:
        out, rec = merge.past(gateway.MERGES, ref)
    except Exception:  # noqa: BLE001
        out = None
    return (out, rec) if out else ("stale", {})


def _result(out: str, rec: dict) -> str:
    return {"stale": NOT_HEARD,
            "error": "Máy gặp lỗi khi xử lý lần bấm này, lần bấm này không gộp gì. Bấm lại sau."}.get(out) \
        or merge.press_text(out, rec)


def handle(update: dict, conf: dict, *, api=telegram.api, until: float = -math.inf) -> None:
    """Một update. Lần bấm hợp lệ: làm việc của nút đó, rồi trả lời trên Telegram; mọi thứ khác: một dòng sổ. `until`
    (giờ `_boot()`): quá giờ đó thì nút Gộp không chạy, các nút khác vẫn chạy; không đưa thì coi như đã quá."""
    t0 = time.time()
    q = update.get("callback_query")
    msg = q.get("message") if isinstance(q, dict) else None
    chat = msg.get("chat") if isinstance(msg, dict) else None
    sender = q.get("from") if isinstance(q, dict) else None
    data = q.get("data") if isinstance(q, dict) else None
    if not (isinstance(sender, dict) and _int(sender.get("id")) == conf["user_id"]
            and isinstance(chat, dict) and _int(chat.get("id")) == conf["chat_id"]
            and isinstance(data, str) and DATA.fullmatch(data) and isinstance(q.get("id"), str)):
        kind = next((k for k in update if k != "update_id"), None)
        gateway._audit("telegram:ignored", {"from": _from(update), "kind": kind}, t0, None)
        return
    kind, ref = data.split(":", 1)
    toast = {"callback_query_id": q["id"]}
    if kind in ("a", "d"):
        goal = _goal(ref)
        out = gateway.approve_ref(ref, via="telegram") if kind == "a" else gateway.deny_ref(ref, via="telegram")
        toast["text"] = text = _words(out, ref, goal)
        if out not in FINAL:  # duyệt hỏng: hộp thoại phải bấm OK, không phải thông báo nổi tắt sau vài giây
            toast["show_alert"] = True
        _call(conf, "answerCallbackQuery", toast, api)
        if out in FINAL:
            _drop_buttons(conf, msg, api)
            _say(conf, text, api)
        return
    # trả lời trước mọi việc lâu: nút quay tới khi có trả lời, và Telegram bỏ câu trả lời tới muộn (nên lần bấm cũ còn
    # được báo bằng một tin). Hộp thoại nhận nhiều nhất 200 ký tự
    toast |= ({"text": merge._short(_result(*_late(ref)), 200), "show_alert": True}
              if kind == "m" and _boot() > until else {"text": RECEIVED[kind]})
    _call(conf, "answerCallbackQuery", toast, api)
    rec: dict = {}
    try:
        if kind == "m" and _boot() > until:     # xét lại: máy có thể đã ngủ trong lúc trả lời
            out, rec = _late(ref)
        elif kind == "m":
            out, rec = merge.press(ref, _find, root=gateway.MERGES, now=gateway._now)
        else:
            out = merge.decline(ref, root=gateway.MERGES, now=gateway._now())
            rec = merge.load(gateway.MERGES, ref) or {}
    except Exception as e:  # noqa: BLE001 — `press` chỉ ném trước khi giành bản ghi: lần bấm này không gộp gì
        out, rec = "error", {"cause": type(e).__name__}
    try:
        gateway._audit("merge@telegram" if kind == "m" else "decline_merge@telegram",
                       {"ref": ref, **{k: rec[k] for k in ("run_id", "repo", "number", "detail", "cause") if k in rec},
                        "result": out, **({"codes": list(rec["why"])} if out == "blocked" else {})},
                       t0, None if out in ("merged", "already", "declined") else out)
    finally:        # sổ kiểm toán hỏng thì Linh vẫn phải biết đã gộp hay chưa
        # nói trước, gỡ nút sau: tin không tới được thì nút còn đó, và bấm lại được trả lời PR đang ở đâu
        if not _say_for_sure(conf, _result(out, rec), api):
            gateway._audit("merge_reply", {"ref": ref, "result": out}, t0, "not sent")
        elif out not in KEEP:
            _drop_buttons(conf, msg, api)


def _offer(ref: str, text: str) -> bool:
    return telegram.notify_buttons(text, [("Gộp", f"m:{ref}"), ("Không gộp", f"x:{ref}")])


def watch(stop: threading.Event) -> None:
    """Xem lại PR của các run mức `merge` mỗi WATCH_EVERY giây tới khi `stop`. Lỗi nào cũng chỉ in tên lớp rồi đi tiếp:
    luồng chết là nút không bao giờ tới mà không ai biết. Chưa ghi danh thì không đọc và không gửi gì."""
    while not stop.is_set():
        try:
            if telegram.load() is not None:
                cands = gateway.merge_candidates(gateway._now())    # đọc git của mọi run: lấy lại giờ sau đó
                merge.tick(cands, root=gateway.MERGES, now=gateway._now(), offer=_offer, say=telegram.notify_text,
                           audit=gateway._audit)
        except Exception as e:  # noqa: BLE001
            merge.log(f"approver: watch: {type(e).__name__}")
        stop.wait(WATCH_EVERY)


def _boot() -> float:
    """Giây từ lúc bật máy, tính cả lúc máy ngủ (`time.monotonic` đứng yên khi đó) và không đổi theo giờ hệ thống."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def main(*, api=telegram.api, sleep: Callable[[float], object] = time.sleep) -> int:
    """Vòng long polling; chỉ dừng khi chưa (hay không còn) ghi danh, hoặc Ctrl-C. Không bao giờ thoát vì lỗi mạng."""
    conf = telegram.load()
    if conf is None:
        print("approver: chưa ghi danh Telegram (python -m agent_bridge.gateway telegram-enroll); không làm gì.",
              file=sys.stderr, flush=True)
        return 0
    offset, stop = None, threading.Event()
    heard = None        # `_boot()` lúc biết chắc không còn lần bấm nào đang chờ; None: chưa biết
    threading.Thread(target=watch, args=(stop,), daemon=True).start()   # daemon: lời gọi mạng dở không giữ tiến trình
    try:
        while True:
            if telegram.load() != conf:
                merge.log("approver: tệp ghi danh Telegram đã bị xoá hoặc đổi; dừng.")
                return 0
            # lần bấm tới trong lúc chờ phải còn trong hạn STALE: vừa bật, vừa mất mạng hay vừa xử lâu thì chờ ngắn lại
            wait = 0 if heard is None else max(0, min(POLL, int(STALE - (WAIT - POLL) - (_boot() - heard))))
            sent = _boot()
            try:
                got = api(conf["token"], "getUpdates",
                          {**({} if offset is None else {"offset": offset}), "timeout": wait,
                           "allowed_updates": ["callback_query", "message"]}, timeout=WAIT)
                if not isinstance(got, list):       # không nói gì về hàng chờ: như một lần hỏi hỏng
                    raise TypeError
            except Exception as e:  # noqa: BLE001 — TelegramError (mạng, 409 khi có người hỏi cùng lúc) hay lỗi lạ
                merge.log(f"approver: getUpdates: {type(e).__name__}")
                sleep(RETRY)
                continue
            # mọi lần bấm trong trang này tới sau `heard` cũ: một hạn cho cả lúc chờ, lúc xử update trước và lúc trả lời
            at, until = _boot(), -math.inf if heard is None else heard + STALE
            # trang đầy: còn update chưa nhận; đọc muộn (máy ngủ): câu trả lời nói về lúc trước khi ngủ
            heard = at if len(got) < PAGE and at - sent <= WAIT else None
            for u in got:
                if not (isinstance(u, dict) and _int(u.get("update_id")) is not None):
                    continue
                offset = u["update_id"] + 1  # trước handle: một update làm handle hỏng không bị đọc lại mãi
                try:
                    handle(u, conf, api=api, until=until)
                except Exception as e:  # noqa: BLE001
                    merge.log(f"approver: {type(e).__name__}")
    except KeyboardInterrupt:
        return 0
    finally:
        stop.set()


if __name__ == "__main__":
    sys.exit(main())
