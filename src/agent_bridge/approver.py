"""Nhận nút Duyệt/Từ chối mà Linh bấm dưới kế hoạch trong Telegram, bằng long polling, và làm đúng việc của lệnh duyệt
ở terminal (gateway.approve_ref / deny_ref, cùng khoá, cùng sổ). Chạy cạnh gateway: deploy/tunnel.py up gateway.

    python -m agent_bridge.approver

Chỉ nhận lần bấm của tài khoản đã ghi danh, trong cuộc trò chuyện đã ghi danh, với dữ liệu nút `a:<plan_ref>` hay
`d:<plan_ref>`. Mọi update khác bị bỏ, không trả lời; sổ kiểm toán ghi một dòng chỉ có mã người gửi và loại update,
không bao giờ chữ của tin. Lỗi Telegram ra stderr chỉ bằng tên lớp lỗi (URL mang token). Không bỏ hàng chờ khi khởi
động: lần bấm cho kế hoạch còn hạn là hợp lệ, kế hoạch đã hết hạn thì được báo "không còn". Xoá hay đổi tệp ghi danh
thì approver dừng ở vòng hỏi sau; bật lại bằng cách khởi động lại tunnel.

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

DATA = re.compile(r"[ad]:" + gateway.NAME.pattern)  # so bằng fullmatch
POLL = 50     # giây Telegram giữ một lần getUpdates khi chưa có gì
WAIT = 60     # timeout của urllib cho lần getUpdates đó: dài hơn POLL
REPLY = 10    # timeout mỗi lời trả lời một lần bấm
RETRY = 5     # giây chờ sau một lỗi rồi hỏi lại
WATCH_EVERY = 60  # giây giữa hai lượt xem lại PR
FINAL = ("approved", "already", "denied", "gone")  # kết quả cuối: gỡ nút. cao_down/cao_error: giữ nút để bấm lại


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


def handle(update: dict, conf: dict, *, api=telegram.api) -> None:
    """Một update. Lần bấm hợp lệ: duyệt hay từ chối, rồi trả lời trên Telegram; mọi thứ khác: một dòng sổ."""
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
    goal = _goal(ref)
    out = gateway.approve_ref(ref, via="telegram") if kind == "a" else gateway.deny_ref(ref, via="telegram")
    text = _words(out, ref, goal)
    toast = {"callback_query_id": q["id"], "text": text}
    if out not in FINAL:  # duyệt hỏng: hộp thoại phải bấm OK, không phải thông báo nổi tắt sau vài giây
        toast["show_alert"] = True
    calls = [("answerCallbackQuery", toast)]
    if out in FINAL:  # tin ghi lại kết quả: thông báo nổi biến mất sau vài giây
        if _int(msg.get("message_id")) is not None:
            calls.append(("editMessageReplyMarkup", {"chat_id": conf["chat_id"], "message_id": msg["message_id"],
                                                     "reply_markup": {"inline_keyboard": []}}))
        calls.append(("sendMessage", {"chat_id": conf["chat_id"], "text": text}))
    for method, body in calls:  # việc đã xong ở trên: trả lời hỏng không làm lại hay huỷ gì
        try:
            api(conf["token"], method, body, timeout=REPLY)
        except telegram.TelegramError as e:
            print(f"approver: {method}: {type(e).__name__}", file=sys.stderr, flush=True)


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


def main(*, api=telegram.api, sleep: Callable[[float], object] = time.sleep) -> int:
    """Vòng long polling; chỉ dừng khi chưa (hay không còn) ghi danh, hoặc Ctrl-C. Không bao giờ thoát vì lỗi mạng."""
    conf = telegram.load()
    if conf is None:
        print("approver: chưa ghi danh Telegram (python -m agent_bridge.gateway telegram-enroll); không làm gì.",
              file=sys.stderr, flush=True)
        return 0
    offset, stop = None, threading.Event()
    threading.Thread(target=watch, args=(stop,), daemon=True).start()   # daemon: lời gọi mạng dở không giữ tiến trình
    try:
        while True:
            if telegram.load() != conf:
                print("approver: tệp ghi danh Telegram đã bị xoá hoặc đổi; dừng.", file=sys.stderr, flush=True)
                return 0
            try:
                got = api(conf["token"], "getUpdates",
                          {**({} if offset is None else {"offset": offset}), "timeout": POLL,
                           "allowed_updates": ["callback_query", "message"]}, timeout=WAIT)
            except Exception as e:  # noqa: BLE001 — TelegramError (mạng, 409 khi có người hỏi cùng lúc) hay lỗi lạ
                print(f"approver: getUpdates: {type(e).__name__}", file=sys.stderr, flush=True)
                sleep(RETRY)
                continue
            for u in got if isinstance(got, list) else []:
                if not (isinstance(u, dict) and _int(u.get("update_id")) is not None):
                    continue
                offset = u["update_id"] + 1  # trước handle: một update làm handle hỏng không bị đọc lại mãi
                try:
                    handle(u, conf, api=api)
                except Exception as e:  # noqa: BLE001
                    print(f"approver: {type(e).__name__}", file=sys.stderr, flush=True)
    except KeyboardInterrupt:
        return 0
    finally:
        stop.set()


if __name__ == "__main__":
    sys.exit(main())
