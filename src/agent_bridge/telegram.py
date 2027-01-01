"""Bot Telegram của Linh: gửi kế hoạch chờ duyệt kèm nút Duyệt/Từ chối, và ghi danh một lần. Chỉ thư viện chuẩn.

    python -m agent_bridge.gateway telegram-enroll   (người, trên máy, một lần) ghi danh bot

Token nằm trong URL của mọi lời gọi, nên lỗi chỉ mang tên method cùng mã HTTP, error_code của Telegram hay tên lớp
lỗi; không bao giờ mang URL, token hay chữ mô tả của Telegram. Tệp ghi danh nằm dưới STATE/gateway/, nơi hộp không
gắn vào. Tin dựng từ `show` của tệp chờ duyệt, không từ chữ ChatGPT gửi kèm, và gửi dạng chữ thường (không parse_mode).
"""
from __future__ import annotations

import contextlib
import getpass
import http.client
import json
import os
import re
import secrets
import stat
import time
import urllib.error
import urllib.request
from typing import Any

from agent_bridge import cao, runs

CONF = cao.STATE / "gateway" / "telegram.json"  # {"token", "user_id", "chat_id"}, quyền 600. Xoá tệp là tắt.
LIMIT = 4000        # mỗi tin, kể cả tiền tố "(phần i/n)"; trần của Telegram là 4.096
SEND_SECONDS = 10   # tổng thời gian gửi một kế hoạch: gửi không bao giờ làm start_workflow chờ lâu
POLL = 25           # giây mỗi lần long polling khi ghi danh
TOKEN = re.compile(r"[0-9]{1,20}:[A-Za-z0-9_-]{20,100}")  # dạng BotFather đưa; không ký tự nào đổi được URL
BOT_NAME = re.compile(r"[A-Za-z0-9_]{1,64}")  # tên bot đi vào đường dẫn t.me in cho Linh mở


class TelegramError(Exception):
    """Chỉ "<method>: HTTP <mã>" | "<method>: error_code <mã>" | "<method>: <tên lớp lỗi>"."""


def api(token: str, method: str, body: dict, *, timeout: float) -> Any:
    """POST JSON tới Bot API, trả trường `result` (dict, list hay bool tuỳ method)."""
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:  # trước OSError: HTTPError là một URLError
        why = f"HTTP {e.code}"
    except (OSError, ValueError, http.client.HTTPException) as e:  # mạng, hết giờ, JSON hỏng, URL không hợp lệ
        why = type(e).__name__
    else:
        if isinstance(data, dict) and data.get("ok") is True and "result" in data:
            return data["result"]
        code = data.get("error_code") if isinstance(data, dict) else None
        why = f"error_code {code}" if type(code) is int else "bad reply"
    raise TelegramError(f"{method}: {why}")  # ngoài khối except: lỗi gốc (chữ của nó mang URL) không bám theo


def load() -> dict | None:
    """Tệp ghi danh, hoặc None: không có, là liên kết, của người khác, quyền khác 600, hay không đúng khuôn."""
    try:
        fd = os.open(CONF, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o600:
            return None
        try:
            d = json.loads(f.read(65536))
        except (OSError, ValueError):
            return None
    if not (isinstance(d, dict) and isinstance(d.get("token"), str) and d["token"]
            and type(d.get("user_id")) is int and type(d.get("chat_id")) is int):
        return None
    return {"token": d["token"], "user_id": d["user_id"], "chat_id": d["chat_id"]}


LEVEL_NOTE = {"branch": "không push", "pr": "được push nhánh của run, mở PR, bình luận; không gộp",
              "merge": "được push nhánh của run, mở PR, bình luận; bạn bấm nút Gộp riêng cho từng PR"}


def host_lines(show: dict) -> list[str]:
    """Mức giao và gốc từng repo của kế hoạch `host` (lượt nối tiếp thêm đầu nhánh và số tệp chưa commit). Dùng chung
    cho tin Telegram và lệnh duyệt ở terminal."""
    level = show["deliver"]       # spec 18.3: nói đúng điều mức đó cho; mức lạ không bao giờ in "không push"
    note = LEVEL_NOTE.get(level) if isinstance(level, str) else None
    out = [f"Mức giao: {level} ({note or 'mức không rõ: đừng duyệt'})"]
    if button := show.get("merge"):      # chỉ kế hoạch mức `merge`
        none = f" Không có nút: {', '.join(button['none'])}." if button["none"] else ""
        out.append(f"Nút Gộp: {', '.join(button['button']) or 'không repo nào'}.{none}")
    if show.get("advice"):
        out.append("Hỏi kỹ thuật: người làm được hỏi người soát tối đa một câu, thay cho một lượt soát; câu trả lời chỉ là "
                   "góp ý, không phải duyệt")
    if turn := show.get("advice_resume"):
        out.append(f"Khôi phục lượt hỏi kỹ thuật ở bước {turn['step']}. Câu hỏi của người làm: {runs.plain_line(turn['question'])}")
        out.append(f"Góp ý đã lưu của người soát (không phải duyệt): {runs.plain_line(turn['advice'])}" if turn["state"] == "resolved" else
                   "Chưa có góp ý nào được lưu: run này chỉ hỏi lại người soát rồi dừng, không sửa mã. Góp ý đó sẽ được "
                   "trình ở một kế hoạch thứ hai trước khi người làm dùng nó")
        if turn["state"] == "resolved":
            out.append("Duyệt là cho đúng một phiên người làm mới đi tiếp với đúng góp ý trên, trong worktree cũ")
    if show.get("primary"):      # kế hoạch chờ viết trước chặng 3 không có khoá này
        out.append(f"Người làm đứng ở: {show['primary']}")
    for r in show["repos"]:
        out.append(f"Repo {r['name']}: gốc {str(r['base'])[:12]}"
                   + (f", đầu nhánh {str(r['head'])[:12]}, {r['uncommitted']} tệp chưa commit" if r["head"] else "")
                   + (f"; tệp chỉ dẫn agent bị .gitignore: {', '.join(r['ignored_agent_files'])}"
                      if r.get("ignored_agent_files") else ""))
        if got := (show.get("repo_identity") or {}).get(r["name"]):     # AB-PAR-2A, chỉ khi khoá được bật
            was = [f"origin ghi {got['origin']}"] if got["origin"] != got["canonical"] else []
            was += [f"trước đây chuỗi này ghim {old}" for old in dict.fromkeys(
                got[k] for k in ("previous_canonical", "previous_origin") if k in got)]
            out.append(f"GitHub của {r['name']}: {got['canonical']}, ID {got['repository_id']}"
                       + (f" (tên đã đổi: {'; '.join(was)})" if was else ""))
        if r.get("check"):      # mục 7: lệnh kiểm chạy ngoài hộp bằng quyền của Linh, nên là thứ được duyệt
            cmd, limit = r["check"]
            out.append(f"Lệnh kiểm của {r['name']} (chạy ngoài hộp, bằng quyền của Linh): "
                       f"{runs.plain_line(str(cmd))[:200]}, hạn {limit} giây")
    if show.get("repo_identity_from_now"):
        out.append("Chuỗi này bắt đầu khi chưa ghim ID GitHub: ID ở trên chỉ được xác thực từ run này")
    return out


HOST_WARNING = ("Người làm sẽ chạy NGOÀI hộp bằng quyền của bạn, và nạp CLAUDE.md, .claude/ (cả hook) của repo này. "
                "Chỉ duyệt repo bạn tin.")


def register_lines(show: dict) -> list[str]:
    """Kế hoạch đăng ký một workspace. Dùng chung cho tin Telegram và lệnh duyệt ở terminal."""
    s, host = show, show["mode"] == "host"
    where = {"checkout": "checkout sẵn có của bạn trong ~/Documents", "clone": "bản clone mới do cầu nối quản lý"}
    out = [f"Đăng ký workspace mới: {s['workspace']}", f"Repo: github.com/{s['repository']}",
           f"Nhánh {s['ref']}, commit {s['commit']}",
           f"Profile {s['profile']}: chế độ {s['mode']}" + (f", nguồn là {where[s['source']]}" if host else "")]
    if host:
        out += [f"Mức giao cao nhất: {s['max_deliver']} ({LEVEL_NOTE[s['max_deliver']]})",
                HOST_WARNING]
    out += [f"Cho chạy workflow: {'có' if s['write'] else 'không'}",
            f"Lệnh kiểm{' (chạy ngoài hộp, bằng quyền của bạn)' if host else ''}: {s['check_cmd'] or 'không có'}",
            f"Hạn mỗi bước {s['step_timeout']} giây (tối đa {s['step_timeout_max']})",
            "Duyệt xong: bảo ChatGPT gọi lại register_workspace, rồi khởi động lại hộp (deploy/box.py) để dùng được."]
    return out


_FIELDS = {"enabled": "Trạng thái", "ref": "Nhánh", "commit": "Commit", "profile": "Profile", "write": "Cho chạy workflow",
           "max_deliver": "Mức giao cao nhất", "max_rounds": "Số vòng mặc định", "check_cmd": "Lệnh kiểm",
           "check_timeout": "Hạn lệnh kiểm (giây)", "step_timeout": "Hạn mỗi bước (giây)",
           "step_timeout_max": "Hạn bước tối đa (giây)"}


def update_lines(show: dict) -> list[str]:
    """Kế hoạch sửa hay bật lại một workspace đã đăng ký: mọi giá trị sau khi duyệt, và giá trị cũ ở chỗ đổi."""
    old, new = show["before"], show["after"]

    def say(key: str, v: object) -> str:
        if key == "enabled":
            return "đang bật" if v else "đang tắt"
        return {True: "có", False: "không", "": "không có"}.get(v, str(v)) if isinstance(v, (bool, str)) else str(v)
    out = [f"Sửa workspace đã đăng ký: {show['workspace']}", f"Repo (không đổi): github.com/{show['repository']}",
           f"Chế độ (không đổi): {new['mode']}" + (f", nguồn {new['source']}" if new["mode"] == "host" else "")]
    for key, label in _FIELDS.items():
        if key in new:
            same = old[key] == new[key] and not (key == "check_cmd" and show["check_cmd_changed"])  # chỗ đổi bị che
            out.append(f"{label}: {say(key, new[key])}" if same else
                       f"ĐỔI — {label}: {say(key, old[key])} → {say(key, new[key])}")
    if new["mode"] == "host":
        out += [f"Mức {new['max_deliver']}: {LEVEL_NOTE[new['max_deliver']]}. Lệnh kiểm chạy ngoài hộp.", HOST_WARNING]
    if (old["ref"], old["commit"]) != (new["ref"], new["commit"]):
        out.append("Checkout cũ được chuyển sang gateway/registry/retired/, không bị xoá; sau đó phải khởi động lại hộp "
                   "(deploy/box.py).")
    return out + [f"Bản sổ đăng ký: {show['registry_revision'][:12]} (sổ đổi thì kế hoạch này hết hiệu lực)",
                  "Chỉ duyệt được bằng nút dưới tin này. Duyệt xong: bảo ChatGPT gọi lại update_workspace."]


def plan_text(ref: str, show: dict) -> str:
    """Chữ của tin, chỉ từ `show` của tệp chờ duyệt. Câu về model và hạn giờ như lệnh duyệt ở terminal."""
    if show.get("kind") == "update":
        return runs.plain("\n".join([f"Kế hoạch chờ duyệt: {ref}", *update_lines(show)]))
    if show.get("kind") == "register":
        return runs.plain("\n".join([f"Kế hoạch chờ duyệt: {ref}", *register_lines(show)]))

    def say(v: object) -> str:
        return str(v) if v else "mặc định của CLI"

    s = show
    lines = [
        f"Kế hoạch chờ duyệt: {ref}",
        f"Workspace: {s['workspace']}",
    ]
    if s.get("mode") == "host":  # thứ Linh duyệt ở `host` là gốc của từng repo; `head` cấp trên chỉ để đếm khoá
        lines += host_lines(s)
    else:
        lines.append(f"Commit gốc: {s['head']}, {s['uncommitted_files']} tệp chưa commit")
    lines += [
        f"Người làm (Claude): model {say(s['executor_model'])}, mức suy luận {say(s['executor_effort'])}",
        f"Người soát (Codex): model {say(s['reviewer_model'])}, mức suy luận {say(s['reviewer_effort'])}",
        f"Tối đa {s['max_rounds']} vòng, hạn mỗi bước {s['step_timeout_seconds']} giây: "
        f"cả run dài nhất khoảng {s['worst_case_minutes']} phút",
    ]
    if s.get("advice_resume"):
        lines.append(f"Nối tiếp run {s['continue_run']}")
    elif s["continue_run"]:
        who = "cầu nối" if s.get("question_by_bridge") else "người làm"     # tệp chờ duyệt cũ không có cờ này
        lines += [f"Nối tiếp run {s['continue_run']}", "", f"Câu hỏi của {who}:", s["question"], "",
                  "Câu trả lời (ChatGPT chuyển):", s["answer"]]
    if s["abandons"]:
        lines += ["", f"Run mới này bỏ dở câu hỏi đang mở của run {s['abandons']}."]
    lines += ["", "Mục tiêu:", s["objective"], "", "Tiêu chí nghiệm thu:", s["criteria"]]
    hint = s.get("plan_hint")       # tệp chờ duyệt cũ không có khoá này
    if isinstance(hint, list) and hint:   # spec 17.1: chỉ là gợi ý, không chặn
        lines += ["", "Gợi ý (không chặn): các dòng dưới đây của mục tiêu hay tiêu chí có vẻ đòi một việc run này không "
                  "được làm (push hay ghi lên GitHub khi mức giao là branch; gộp ở mọi mức). Run có thể dừng giữa chừng "
                  "vì thế; cân nhắc sửa lời giao hoặc đổi mức giao:", *(runs.plain_line(str(h)) for h in hint)]
    return runs.plain("\n".join(lines))


def _units(s: str) -> int:
    """Độ dài theo cách Telegram đếm (UTF-16): ký tự ngoài BMP, như emoji, tính hai."""
    return len(s.encode("utf-16-le")) // 2


def _cut(text: str, budget: int) -> list[str]:
    parts = []
    while _units(text) > budget:
        used = n = 0
        for c in text:  # số ký tự đầu vừa budget
            used += 2 if ord(c) > 0xFFFF else 1
            if used > budget:
                break
            n += 1
        head = text[:n]
        i = head.rfind("\n\n")
        if i > 0:
            n = i + 2
        elif (i := head.rfind("\n")) > 0:
            n = i + 1
        parts.append(text[:n])
        text = text[n:]
    return [*parts, text]


def split(text: str, limit: int = LIMIT) -> list[str]:
    """Các tin, mỗi tin kể cả tiền tố "(phần i/n)\\n" không quá limit. Cắt ở dòng trống, rồi ở xuống dòng, rồi
    cắt cứng; bỏ tiền tố rồi nối lại thì được đúng text. Một tin thì không có tiền tố."""
    if _units(text) <= limit:
        return [text]
    n = 2
    while True:  # tiền tố dài theo số chữ số của n: tính lại khi số phần nhiều chữ số hơn dự đoán
        budget = limit - _units(f"(phần {n}/{n})\n")
        if budget < 2:
            raise ValueError("limit too small")
        parts = _cut(text, budget)
        if len(str(len(parts))) <= len(str(n)):
            return [f"(phần {i}/{len(parts)})\n{p}" for i, p in enumerate(parts, 1)]
        n = len(parts)


def notify_text(text: str) -> bool:
    """Gửi một tin chữ trơn (cảnh báo), không nút."""
    return notify_buttons(text, [])


def notify_plan(ref: str, show: dict) -> bool:
    """Gửi kế hoạch với nút Duyệt/Từ chối."""
    return notify_buttons(plan_text(ref, show), [("Duyệt", f"a:{ref}"), ("Từ chối", f"d:{ref}")])


def notify_buttons(text: str, buttons: list[tuple[str, str]]) -> bool:
    """Gửi chữ trơn tới cuộc trò chuyện đã ghi danh, một hàng nút (chữ, dữ liệu) ở tin cuối. False nếu chưa ghi danh,
    Telegram lỗi, hay hết SEND_SECONDS trước tin cuối (khi đó không gửi nút: không ai duyệt thứ chưa đọc hết)."""
    conf = load()
    if conf is None:
        return False
    parts = split(runs.plain(text))
    deadline = time.monotonic() + SEND_SECONDS
    try:
        for i, part in enumerate(parts, 1):
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            body = {"chat_id": conf["chat_id"], "text": part, "link_preview_options": {"is_disabled": True}}
            if buttons and i == len(parts):
                body["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in buttons]]}
            api(conf["token"], "sendMessage", body, timeout=left)
    except TelegramError:
        return False
    return True


def _start(update: dict, code: str) -> dict | None:
    """Tin đúng "/start <code>" (chỉ bỏ khoảng trắng hai đầu) trong cuộc trò chuyện riêng, hoặc None."""
    m = update.get("message")
    if not isinstance(m, dict):
        return None
    chat, sender, text = m.get("chat"), m.get("from"), m.get("text")
    if (isinstance(chat, dict) and chat.get("type") == "private" and type(chat.get("id")) is int
            and isinstance(sender, dict) and type(sender.get("id")) is int
            and isinstance(text, str) and text.strip() == f"/start {code}"):
        return m
    return None


def _save(conf: dict) -> bool:
    """Tạo tệp ghi danh một lần, quyền 600; False nếu tệp đã có. Không bao giờ để lộ tệp dở dang."""
    CONF.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = CONF.with_name(f"{CONF.name}.{secrets.token_hex(4)}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(conf, f)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, CONF)  # tạo-một-lần như O_EXCL (lỗi nếu CONF đã có)
        except FileExistsError:
            return False
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
    return True


def enroll(*, ask_secret=getpass.getpass, say=print, api=api, wait: float = 300) -> int:
    """Ghi danh (spec 6.8 bước 1): hỏi token, in một mã dùng một lần cùng đường dẫn t.me/<bot>?start=<mã>, chờ đúng
    "/start <mã>" trong cuộc trò chuyện riêng (mọi tin khác bị bỏ, không làm lệnh thôi chờ), gửi tin thử có nút
    "Đúng là tôi", chờ đúng người đó bấm, rồi mới lưu. Mã gắn tài khoản với người đang nhìn terminal; hết lượt ghi danh
    thì mã không còn là bí mật. Không bao giờ in token. Quá `wait` giây thì không lưu gì."""
    already = f"Đã ghi danh Telegram. Muốn ghi danh lại: xoá tệp {CONF} rồi chạy lại."
    if os.path.lexists(CONF):
        say(already)
        return 1
    token = ask_secret("Token của bot (BotFather đưa; không hiện khi gõ): ").strip()
    if not TOKEN.fullmatch(token):
        say("Token không đúng dạng <số>:<chuỗi> mà BotFather đưa. Chưa lưu gì.")
        return 1
    deadline, offset = time.monotonic() + wait, None

    def poll() -> list | None:
        """Một lần long polling; None khi hết `wait`. offset đi qua mọi update đã nhận, kể cả update bị bỏ."""
        nonlocal offset
        left = deadline - time.monotonic()
        if left <= 0:
            return None
        t = min(POLL, int(left))
        got = api(token, "getUpdates", {"timeout": t, "allowed_updates": ["message", "callback_query"],
                                        **({} if offset is None else {"offset": offset})}, timeout=t + 10)
        for u in got:
            offset = u["update_id"] + 1
        return got

    late = f"Quá {wait:.0f} giây mà chưa xong. Chưa lưu gì; chạy lại lệnh."
    code = secrets.token_urlsafe(16)  # 22 ký tự [A-Za-z0-9_-]: đúng bộ ký tự Telegram cho phép sau ?start=
    try:
        bot = api(token, "getMe", {}, timeout=15)
        bot = bot.get("username") if isinstance(bot, dict) else None
        if not (isinstance(bot, str) and BOT_NAME.fullmatch(bot)):
            raise TelegramError("getMe: bad reply")
        # Bỏ mọi update có trước lệnh này: một /start gửi trước đó, của bất kỳ ai tìm ra bot, không được tính.
        old = api(token, "getUpdates", {"offset": -1, "timeout": 0}, timeout=15)
        if old:
            offset = old[-1]["update_id"] + 1
        say(f"Bot @{bot}. Mở đường dẫn này trên Telegram của chính bạn rồi bấm Bắt đầu (Start):")
        say(f"  https://t.me/{bot}?start={code}")
        say(f"hoặc gửi cho bot đúng dòng: /start {code}")
        say(f"Mã này dùng một lần; mọi tin khác gửi tới bot bị bỏ qua. Chờ {wait:.0f} giây.")
        start = None
        while start is None:
            got = poll()
            if got is None:
                say(late)
                return 1
            start = next((m for u in got if (m := _start(u, code))), None)
        user_id, chat_id = start["from"]["id"], start["chat"]["id"]
        name = " ".join(str(start["from"].get(k, "")) for k in ("first_name", "last_name")).strip()
        say(runs.plain(f"Nhận đúng mã từ {name or '(không tên)'}, mã người dùng {user_id}."))
        data = f"e:{secrets.token_hex(8)}"
        api(token, "sendMessage", {
            "chat_id": chat_id, "text": "Tin thử của Agent Bridge. Bấm nút dưới đây để máy chủ ghi danh tài khoản "
            "này: từ giờ kế hoạch chờ duyệt được gửi tới đây, kèm nút Duyệt và Từ chối.",
            "reply_markup": {"inline_keyboard": [[{"text": "Đúng là tôi", "callback_data": data}]]}}, timeout=15)
        say("Bấm nút Đúng là tôi trong tin bot vừa gửi. Không nhận được tin đó thì người gửi mã không phải bạn (có ai "
            "đã thấy terminal này): dừng lệnh (Ctrl-C).")
        pressed = None
        while pressed is None:
            got = poll()
            if got is None:
                say(late)
                return 1
            pressed = next((q for u in got if isinstance(q := u.get("callback_query"), dict)
                            and q.get("data") == data and isinstance(q.get("from"), dict)
                            and q["from"].get("id") == user_id), None)
        if not _save({"token": token, "user_id": user_id, "chat_id": chat_id}):
            say(already)
            return 1
        with contextlib.suppress(TelegramError):
            api(token, "answerCallbackQuery", {"callback_query_id": pressed["id"], "text": "Đã ghi danh."},
                timeout=10)
        with contextlib.suppress(TelegramError):  # báo đã đọc: approver bật sau không đọc lại các update này
            api(token, "getUpdates", {"offset": offset, "timeout": 0}, timeout=10)
    except TelegramError as e:
        say(f"Gọi Telegram không được ({e}). Chưa lưu gì.")
        return 1
    say("Đã ghi danh. Từ giờ kế hoạch chờ duyệt được gửi tới cuộc trò chuyện này.")
    return 0
