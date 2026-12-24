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
hiện muộn: tới lúc máy chưa nghe (STALE) thì không gộp, Linh được bảo bấm lại.

Một luồng riêng (`watch`) mỗi phút xem lại PR của các run mức `merge` và gửi tin có nút Gộp khi một PR đạt mọi luật
(agent_bridge.merge). Luồng đó không bao giờ gộp và không bao giờ làm dừng vòng hỏi.
"""
from __future__ import annotations

import contextlib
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
STALE = 120   # giây từ lần nghe được Telegram trước; lâu hơn thì không biết nút Gộp được bấm từ bao giờ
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


def _send(conf: dict, calls: list[tuple[str, dict]], api) -> None:
    """Gửi từng lời trả lời; hỏng thì chỉ in tên lớp lỗi: việc của lần bấm không được làm lại, huỷ hay bỏ vì nó."""
    for method, body in calls:
        try:
            api(conf["token"], method, body, timeout=REPLY)
        except Exception as e:  # noqa: BLE001
            with contextlib.suppress(Exception):    # đĩa đầy thì stderr cũng hỏng: vẫn không được ném
                print(f"approver: {method}: {type(e).__name__}", file=sys.stderr, flush=True)


def _closing(conf: dict, msg: dict, text: str, *, drop_buttons: bool) -> list[tuple[str, dict]]:
    """Gỡ nút rồi gửi tin ghi lại kết quả: thông báo nổi biến mất sau vài giây."""
    calls = []
    if drop_buttons and _int(msg.get("message_id")) is not None:
        calls.append(("editMessageReplyMarkup", {"chat_id": conf["chat_id"], "message_id": msg["message_id"],
                                                 "reply_markup": {"inline_keyboard": []}}))
    return [*calls, ("sendMessage", {"chat_id": conf["chat_id"], "text": text})]


def _find(ref: str) -> dict | None:
    """Ứng viên của một nút, tìm lại lúc bấm: Linh bỏ khoá `merge` hay dọn run là nút hết tác dụng ngay."""
    return next((c for c in gateway.merge_candidates(gateway._now()) if c["ref"] == ref), None)


def handle(update: dict, conf: dict, *, api=telegram.api, fresh: bool = True) -> None:
    """Một update. Lần bấm hợp lệ: làm việc của nút đó, rồi trả lời trên Telegram; mọi thứ khác: một dòng sổ. `fresh`:
    máy đang nghe lúc Linh bấm; không thì nút Gộp không chạy, các nút khác vẫn chạy."""
    t0, began = time.time(), _boot()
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
        _send(conf, [("answerCallbackQuery", toast),
                     *(_closing(conf, msg, text, drop_buttons=True) if out in FINAL else [])], api)
        return
    stale = kind == "m" and not fresh
    # trả lời trước mọi việc lâu: nút quay tới khi có trả lời, và Telegram bỏ câu trả lời tới muộn (nên lần bấm cũ còn
    # được báo bằng một tin)
    _send(conf, [("answerCallbackQuery",
                  toast | ({"text": NOT_HEARD, "show_alert": True} if stale else {"text": RECEIVED[kind]}))], api)
    rec: dict = {}
    try:
        if stale or (kind == "m" and _boot() - began > STALE):      # máy ngủ trong lúc trả lời
            out = "stale"
        elif kind == "m":
            out, rec = merge.press(ref, _find, root=gateway.MERGES, now=gateway._now)
        else:
            out = merge.decline(ref, root=gateway.MERGES, now=gateway._now())
            rec = merge.load(gateway.MERGES, ref) or {}
    except Exception as e:  # noqa: BLE001 — `press` chỉ ném trước khi giành bản ghi: lần bấm này không gộp gì
        out, rec = "error", {"cause": type(e).__name__}
    text = {"stale": NOT_HEARD,
            "error": "Máy gặp lỗi khi xử lý lần bấm này, lần bấm này không gộp gì. Bấm lại sau."}.get(out)
    try:
        gateway._audit("merge@telegram" if kind == "m" else "decline_merge@telegram",
                       {"ref": ref, **{k: rec[k] for k in ("run_id", "repo", "number", "detail", "cause") if k in rec},
                        "result": out, **({"codes": list(rec["why"])} if out == "blocked" else {})},
                       t0, None if out in ("merged", "already", "declined") else out)
    finally:        # sổ kiểm toán hỏng thì Linh vẫn phải biết đã gộp hay chưa
        _send(conf, _closing(conf, msg, text or merge.press_text(out, rec), drop_buttons=out not in KEEP), api)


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
            with contextlib.suppress(Exception):    # stderr hỏng cũng không giết luồng
                print(f"approver: watch: {type(e).__name__}", file=sys.stderr, flush=True)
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
                print("approver: tệp ghi danh Telegram đã bị xoá hoặc đổi; dừng.", file=sys.stderr, flush=True)
                return 0
            # lần bấm tới trong lúc chờ phải còn trong hạn STALE: vừa bật, vừa mất mạng hay vừa xử lâu thì chờ ngắn lại
            wait = 0 if heard is None else max(0, min(POLL, int(STALE - (WAIT - POLL) - (_boot() - heard))))
            sent = _boot()
            try:
                got = api(conf["token"], "getUpdates",
                          {**({} if offset is None else {"offset": offset}), "timeout": wait,
                           "allowed_updates": ["callback_query", "message"]}, timeout=WAIT)
            except Exception as e:  # noqa: BLE001 — TelegramError (mạng, 409 khi có người hỏi cùng lúc) hay lỗi lạ
                print(f"approver: getUpdates: {type(e).__name__}", file=sys.stderr, flush=True)
                sleep(RETRY)
                continue
            at, page = _boot(), got if isinstance(got, list) else []
            listening = heard is not None and at - heard <= STALE
            # trang đầy: còn update chưa nhận; đọc muộn (máy ngủ): câu trả lời nói về lúc trước khi ngủ
            heard = at if len(page) < PAGE and at - sent <= WAIT else None
            for u in page:
                if not (isinstance(u, dict) and _int(u.get("update_id")) is not None):
                    continue
                offset = u["update_id"] + 1  # trước handle: một update làm handle hỏng không bị đọc lại mãi
                try:
                    # xử update trước trong lượt này quá lâu (máy ngủ) thì lần bấm này cũng đã cũ
                    handle(u, conf, api=api, fresh=listening and _boot() - at <= STALE)
                except Exception as e:  # noqa: BLE001
                    print(f"approver: {type(e).__name__}", file=sys.stderr, flush=True)
    except KeyboardInterrupt:
        return 0
    finally:
        stop.set()


if __name__ == "__main__":
    sys.exit(main())
