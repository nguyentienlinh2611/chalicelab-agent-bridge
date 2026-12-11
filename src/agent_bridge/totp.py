"""Mã sáu số (TOTP, RFC 6238) cho việc duyệt kế hoạch từ ChatGPT. Chỉ thư viện chuẩn.

Khoá và sổ đếm nằm dưới STATE/gateway/, nơi hộp không gắn vào. Mã không bao giờ vào lỗi, sổ hay tệp trạng thái.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import stat
import struct
import threading
import time

from agent_bridge import cao

KEY = cao.STATE / "gateway" / "totp.key"                 # khoá base32, quyền 600. Xoá tệp là tắt duyệt bằng mã.
STATE_FILE = cao.STATE / "gateway" / "totp-state.json"   # {"fails": int, "locked_until": float, "last_step": int}
STEP, DIGITS, WINDOW, MAX_FAILS, LOCK_SECONDS = 30, 6, 1, 5, 900

# ponytail: gateway là một tiến trình; nhiều tiến trình thì khoá tệp
_LOCK = threading.Lock()


class Rejected(Exception):
    """reason: "not_enrolled" | "locked" | "wrong" | "used". wait: giây còn khoá. left: số lần sai còn lại."""

    def __init__(self, reason: str, *, wait: int = 0, left: int = 0):
        super().__init__(reason)  # chỉ lý do; không bao giờ mang mã người gõ
        self.reason, self.wait, self.left = reason, wait, left


def code(secret: str, step: int) -> str:
    key = base64.b32decode(secret.strip().upper())
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    o = mac[-1] & 15
    return str((struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS).zfill(DIGITS)


def _read_key() -> str | None:
    """Đọc khoá MỘT lần, ở MỘT chỗ. Chỉ nhận tệp thường của đúng người dùng này, không ai khác đọc được,
    và nội dung là đúng 20 byte base32; còn lại (kể cả liên kết, tệp rỗng, lỗi giải mã) là chưa ghi danh."""
    try:
        fd = os.open(KEY, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            return None
        text = os.read(fd, 256).decode("ascii").strip().upper()
        return text if len(base64.b32decode(text)) == 20 else None
    except (OSError, ValueError):  # binascii.Error và UnicodeDecodeError đều là ValueError
        return None
    finally:
        os.close(fd)


def enrolled() -> bool:
    return _read_key() is not None


def _load() -> dict | None:
    """Tệp chưa có: ba số 0. Không đọc được thành đúng ba trường hợp lệ: None (đóng cửa)."""
    try:
        d = json.loads(STATE_FILE.read_text())
    except FileNotFoundError:
        return {"fails": 0, "locked_until": 0.0, "last_step": 0}
    except (OSError, ValueError):
        return None
    if not (isinstance(d, dict) and set(d) == {"fails", "locked_until", "last_step"}):
        return None
    f, u, l = d["fails"], d["locked_until"], d["last_step"]
    isint = lambda v: isinstance(v, int) and not isinstance(v, bool)
    if not (isint(f) and 0 <= f < MAX_FAILS and isint(l) and l >= 0
            and isinstance(u, (int, float)) and not isinstance(u, bool) and math.isfinite(u) and u >= 0):
        return None
    return {"fails": f, "locked_until": float(u), "last_step": l}


def _save(s: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_name(STATE_FILE.name + f".{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(s, f)
    os.replace(tmp, STATE_FILE)


def _fail(s: dict, reason: str, now: float) -> Rejected:
    s["fails"] += 1
    if s["fails"] >= MAX_FAILS:
        s["fails"], s["locked_until"] = 0, now + LOCK_SECONDS
        _save(s)
        return Rejected("locked", wait=LOCK_SECONDS)
    _save(s)
    return Rejected(reason, left=MAX_FAILS - s["fails"])


def check(candidate: str, *, now: float) -> None:
    with _LOCK:
        secret = _read_key()
        if secret is None:
            raise Rejected("not_enrolled")
        s = _load()
        if s is None:  # tệp hỏng: khoá, không mở cửa
            _save({"fails": 0, "locked_until": now + LOCK_SECONDS, "last_step": 0})
            raise Rejected("locked", wait=LOCK_SECONDS)
        if now < s["locked_until"]:
            raise Rejected("locked", wait=math.ceil(s["locked_until"] - now))
        if not (isinstance(candidate, str) and re.fullmatch(r"[0-9]{6}", candidate)):
            raise _fail(s, "wrong", now)
        base = int(now // STEP)
        hit = None
        for step in range(base - WINDOW, base + WINDOW + 1):  # không dừng sớm: so đủ ba bước
            if hmac.compare_digest(code(secret, step), candidate):
                hit = step
        if hit is None:
            raise _fail(s, "wrong", now)
        if hit <= s["last_step"]:
            raise _fail(s, "used", now)
        _save({"fails": 0, "locked_until": 0.0, "last_step": hit})


def enroll(*, ask=input, say=print, now=time.time) -> int:
    if os.path.lexists(KEY):
        say(f"Đã ghi danh. Muốn ghi danh lại: xoá tệp {KEY} rồi chạy lại.")
        return 1
    secret = base64.b32encode(secrets.token_bytes(20)).decode()
    say("Khoá của ứng dụng xác thực (chỉ hiện một lần):")
    say(secret)
    say(f"otpauth://totp/ChaliceLab:agent-bridge?secret={secret}&issuer=ChaliceLab&digits=6&period=30")
    got, base = ask("Nhập mã sáu số đang hiện trong ứng dụng: "), int(now() // STEP)
    hit = None
    if isinstance(got, str) and re.fullmatch(r"[0-9]{6}", got.strip()):
        for step in range(base - WINDOW, base + WINDOW + 1):
            if hmac.compare_digest(code(secret, step), got.strip()):
                hit = step
    if hit is None:
        say("Mã không khớp. Chưa lưu gì.")
        return 1
    KEY.parent.mkdir(parents=True, exist_ok=True)
    tmp = KEY.with_name(KEY.name + f".{secrets.token_hex(4)}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secret + "\n")
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, KEY)  # tạo-một-lần như O_EXCL (lỗi nếu KEY đã có), mà không bao giờ để lộ tệp dở dang
        except FileExistsError:
            say(f"Đã ghi danh. Muốn ghi danh lại: xoá tệp {KEY} rồi chạy lại.")
            return 1
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
    _save({"fails": 0, "locked_until": 0.0, "last_step": hit})  # mã ghi danh không dùng lại được
    say("Đã lưu. Từ giờ duyệt kế hoạch bằng mã sáu số.")
    return 0
