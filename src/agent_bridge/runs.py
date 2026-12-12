"""Tệp chờ duyệt và cỡ input của một run. Hàm thuần trên một thư mục; không gọi CAO.

Mỗi lần duyệt mua đúng một run: input nộp cho CAO mang một `nonce` ngẫu nhiên, nên mã kế hoạch đổi sau mỗi run.
Tệp chờ duyệt giữ nonce đó (và mã kế hoạch của CAO) trên máy chủ, dưới STATE/gateway/, nơi hộp không gắn vào:

    PENDING/<plan_ref>.json  {"plan_id", "plan_ref", "requested_at", "approved_at",
                              "request": mọi input trừ nonce, kèm workspace,
                              "inputs": đúng thứ nộp cho CAO, có nonce,
                              "show": đúng khoá `plan` đã trả cho ChatGPT}
    PENDING/.lock               khoá flock chung của mọi tiến trình đọc rồi ghi hay xoá các tệp trên
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import secrets
import stat
import unicodedata
from collections.abc import Callable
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
    # so sánh int với float là chính xác, không tràn: 10**400, NaN, vô cực, bool đều trượt
    return type(v) in (int, float) and 0 <= v < 1e11


def _load(path: Path) -> object:
    """JSON của một tệp, hoặc None. Không đi theo liên kết, chỉ tệp thường, có trần; chưa kiểm khuôn."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as f:
            d = json.loads(f.read(_MAX_FILE)) if stat.S_ISREG(os.fstat(fd).st_mode) else None
    except (OSError, ValueError, RecursionError):  # UnicodeDecodeError và JSON hỏng đều là ValueError
        return None
    return d


def _read(path: Path) -> dict | None:
    """Tệp chờ duyệt đúng khuôn, hoặc None."""
    d = _load(path)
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
        if abs(now - since) <= PENDING_TTL:  # đồng hồ lùi xa cũng là hết hạn: không tệp nào sống mãi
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


def pending_mark(root: Path, ref: str, at: float | None) -> bool:
    """Đặt (lúc CAO nhận lượt duyệt) hoặc xoá "approved_at". Tệp không còn thì False, không tạo lại.
    Đọc rồi ghi: người gọi giữ lock(root), nếu không tệp đã dùng có thể sống lại."""
    path = _file(root, ref)
    d = None if path is None else _read(path)
    if d is None:
        return False
    _write(path, {**d, "approved_at": at})
    return True


def pending_drop(root: Path, ref: str) -> None:
    """Lấy tệp bằng cách xoá nó: chỉ một người lấy được. Tệp đã mất thì FileNotFoundError (người khác đã lấy),
    không xoá được thì OSError khác: người gọi cần biết."""
    path = _file(root, ref)
    if path is not None:
        path.unlink()


def _book_ok(d: object, stem: str) -> bool:
    return (isinstance(d, dict) and d.get("run_id") == stem and isinstance(d.get("workspace"), str)
            and _time(d.get("submitted_at")) and isinstance(d.get("chain"), str) and bool(_REF.fullmatch(d["chain"]))
            and isinstance(d.get("inputs"), dict))


def book_write(root: Path, run_id: str, *, workspace: str, inputs: dict, chain: str, now: float) -> None:
    """Một dòng sổ cho một run đã nộp: workspace, giờ nộp, chuỗi (mã run đầu; run thường là chính nó) và input đã nộp.
    Không bao giờ giữ `nonce`. Ném OSError nếu không ghi được, ValueError nếu mã run không phải tên tệp hợp lệ."""
    path = _file(root, run_id)
    if path is None or _file(root, chain) is None:
        raise ValueError("invalid run id")
    _write(path, {"run_id": run_id, "workspace": workspace, "submitted_at": now, "chain": chain,
                  "inputs": {k: v for k, v in inputs.items() if k != "nonce"}})


def book_read(root: Path, run_id: str) -> dict | None:
    path = _file(root, run_id)
    d = None if path is None else _load(path)
    return d if _book_ok(d, run_id) else None


def book_of(root: Path, workspace: str) -> list[dict]:
    """Mọi run của workspace, sắp theo (giờ nộp, mã run). Tệp hỏng hoặc sai dạng bị bỏ qua: không bao giờ làm gãy
    người gọi. Thư mục không có thì rỗng."""
    out = []
    try:
        names = sorted(root.glob("*.json"))
    except OSError:
        return []
    for f in names:
        d = book_read(root, f.stem)
        if d is not None and d["workspace"] == workspace:
            out.append(d)
    return sorted(out, key=lambda d: (d["submitted_at"], d["run_id"]))


def open_question(entries: list[dict], result_of: Callable[[str], dict | None]) -> dict | None:
    """Câu hỏi đang mở của chuỗi mà run nộp gần nhất thuộc về. Đi qua các run của chuỗi theo thứ tự nộp:
    `escalated:needs_input` kèm câu hỏi là chuỗi không rỗng thì mở (hoặc thay) câu hỏi; `approved` thì đóng; mọi
    trạng thái khác (hết hạn bước, lượt nối tiếp bị giết, không có kết quả) giữ nguyên. Tệp kết quả do hộp ghi: kiểu
    sai thì không phải câu hỏi."""
    if not entries:
        return None
    chain, found = entries[-1]["chain"], None
    for e in entries:
        if e["chain"] != chain:
            continue
        res = result_of(e["run_id"])
        status = res.get("status") if isinstance(res, dict) else None
        q = res.get("question") if isinstance(res, dict) else None
        if status == "escalated:needs_input" and isinstance(q, str) and normalise(q[:20_000]).strip():
            found = {"run_id": e["run_id"], "question": q, "asked_at_step": res.get("asked_at_step")}
        elif status == "approved":
            found = None
    return found


@contextlib.contextmanager
def lock(root: Path):
    """Khoá loại trừ giữa các tiến trình dùng chung thư mục chờ duyệt (gateway serve, gateway stdio, terminal).
    ponytail: một khoá cho cả thư mục, giữ tối đa một lời gọi CAO; khoá theo tệp nếu có lúc phải chờ lâu."""
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(root / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # đóng là nhả


def plain(text: str) -> str:
    """Chữ tới từ ChatGPT: ký tự điều khiển và ký tự định dạng (đảo chiều chữ, không độ rộng) hiện thành \\uXXXX,
    để người duyệt thấy đúng thứ mình duyệt."""
    return "".join(c if c.isprintable() or c == "\n" else f"\\u{ord(c):04x}" for c in text)
