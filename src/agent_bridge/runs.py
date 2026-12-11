"""Tệp chờ duyệt và cỡ input của một run. Hàm thuần trên một thư mục; không gọi CAO.

Mỗi lần duyệt mua đúng một run: input nộp cho CAO mang một `nonce` ngẫu nhiên, nên mã kế hoạch đổi sau mỗi run.
Tệp chờ duyệt giữ nonce đó (và mã kế hoạch của CAO) trên máy chủ, dưới STATE/gateway/, nơi hộp không gắn vào:

    PENDING/<plan_ref>.json  {"plan_id", "plan_ref", "requested_at", "approved_at",
                              "request": mọi input trừ nonce, kèm workspace,
                              "inputs": đúng thứ nộp cho CAO, có nonce,
                              "show": đúng approve_arguments đã trả cho ChatGPT}
"""
from __future__ import annotations

import json
import math
import os
import re
import secrets
import stat
import unicodedata
from pathlib import Path

PENDING_TTL = 1800              # giây: chờ duyệt quá 30 phút, hoặc đã duyệt mà 30 phút không chạy
INPUT_BUDGET = 32_768 - 512     # CAO từ chối input quá 32.768 byte; chừa 512 byte cho khác biệt cách đếm
QUESTION_MAX = 1000             # như deploy/box/workflows/review_loop.py
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")   # như gateway.NAME: không "/", không bắt đầu bằng "."
_PLAN = re.compile(r"plan-v2:[0-9a-f]{64}")
_MAX_FILE = 1_000_000


def normalise(s: str) -> str:
    """Chép từ deploy/box/workflows/review_loop.py (kịch bản chạy trong hộp, không nhập được module này); test giữ
    hai bản khớp nhau. Một dạng duy nhất của câu hỏi; gọi hai lần vẫn ra một."""
    s = "".join(c for c in (s or "") if c.isprintable() or c.isspace())  # lọc trước, gộp khoảng trắng sau
    s = unicodedata.normalize("NFC", " ".join(s.split()))
    return s[:QUESTION_MAX].rstrip() + " [cut]" if len(s) > QUESTION_MAX else s


def input_bytes(inputs: dict) -> int:
    """Cỡ input theo cách CAO đếm: JSON gọn, ensure_ascii mặc định (mỗi chữ có dấu thành \\uXXXX, sáu byte)."""
    return len(json.dumps(inputs, separators=(",", ":")).encode())


def _file(root: Path, ref: str) -> Path | None:
    return root / f"{ref}.json" if isinstance(ref, str) and _REF.fullmatch(ref) else None


def _time(v: object) -> bool:
    return type(v) in (int, float) and math.isfinite(v)  # không bool, không NaN, không vô cực


def _read(path: Path) -> dict | None:
    """Tệp đúng khuôn, hoặc None. Không đi theo liên kết, chỉ tệp thường, có trần."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as f:
            d = json.loads(f.read(_MAX_FILE)) if stat.S_ISREG(os.fstat(fd).st_mode) else None
    except (OSError, ValueError, RecursionError):  # UnicodeDecodeError và JSON hỏng đều là ValueError
        return None
    ok = (isinstance(d, dict) and isinstance(d.get("plan_id"), str) and _PLAN.fullmatch(d["plan_id"])
          and d.get("plan_ref") == path.stem and _time(d.get("requested_at"))
          and (d.get("approved_at") is None or _time(d["approved_at"]))
          and all(isinstance(d.get(k), dict) for k in ("request", "inputs", "show"))
          and isinstance(d["request"].get("workspace"), str))
    return d if ok else None


def _write(path: Path, d: dict) -> None:
    """Quyền 600, ghi qua tệp tạm rồi os.replace: người đọc không bao giờ thấy tệp ghi dở."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.stem}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(d, indent=1))  # ensure_ascii: chữ lạ của ChatGPT (nửa cặp surrogate) vẫn ghi được
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def pending_write(root: Path, plan_id: str, *, request: dict, inputs: dict, show: dict, now: float) -> str:
    ref = plan_id[8:24]
    _write(root / f"{ref}.json", {"plan_id": plan_id, "plan_ref": ref, "requested_at": now, "approved_at": None,
                                  "request": request, "inputs": inputs, "show": show})
    return ref


def pending_load(root: Path, ref: str, now: float) -> dict | None:
    """Tệp còn hạn, hoặc None. Tệp hết hạn hoặc không đọc được thành đúng khuôn thì bị xoá."""
    path = _file(root, ref)
    if path is None:
        return None
    d = _read(path)
    if d is not None:
        since = d["requested_at"] if d["approved_at"] is None else d["approved_at"]
        # đồng hồ lùi xa cũng là hết hạn: không tệp nào sống mãi. Duyệt chỉ được trong 30 phút sau yêu cầu và
        # sống thêm 30 phút, nên yêu cầu cũ hơn 60 phút là tệp giả (giờ quá xa làm hỏng cả lệnh pending)
        if abs(now - since) <= PENDING_TTL and abs(now - d["requested_at"]) <= 2 * PENDING_TTL:
            return d
    try:
        pending_drop(root, ref)
    except OSError:  # tệp hỏng không xoá được: bỏ qua, nó không bao giờ được đọc thành kế hoạch
        pass
    return None


def pending_find(root: Path, request: dict, now: float) -> dict | None:
    """Tệp còn hạn có "request" đúng bằng request. Dọn luôn mọi tệp hết hạn hay hỏng gặp trên đường."""
    found = None
    for f in sorted(root.glob("*.json")) if root.is_dir() else []:
        d = pending_load(root, f.stem, now)
        if found is None and d is not None and d["request"] == request:
            found = d
    return found


def pending_mark(root: Path, ref: str, at: float | None) -> None:
    """Đặt (lúc CAO nhận lượt duyệt) hoặc xoá "approved_at". Tệp không còn thì không làm gì."""
    path = _file(root, ref)
    d = None if path is None else _read(path)
    if d is not None:
        _write(path, {**d, "approved_at": at})


def pending_drop(root: Path, ref: str) -> None:
    """Xoá tệp; không còn thì thôi. Không xoá được thì ném OSError: người gọi cần biết tệp còn đó."""
    path = _file(root, ref)
    if path is not None:
        path.unlink(missing_ok=True)
