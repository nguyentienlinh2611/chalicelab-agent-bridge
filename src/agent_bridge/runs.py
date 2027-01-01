"""Tệp chờ duyệt và cỡ input của một run. Hàm thuần trên một thư mục; không gọi CAO.

Mỗi lần duyệt mua đúng một run: input nộp cho CAO mang một `nonce` ngẫu nhiên, nên mã kế hoạch đổi sau mỗi run.
Tệp chờ duyệt giữ nonce đó (và mã kế hoạch của CAO) trên máy chủ, dưới STATE/gateway/, nơi hộp không gắn vào:

    PENDING/<plan_ref>.json  {"plan_id", "plan_ref", "requested_at", "approved_at", "approved_via" (khi đã duyệt),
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

from agent_bridge import options, rundir

PENDING_TTL = 1800              # giây: chờ duyệt quá 30 phút, hoặc đã duyệt mà 30 phút không chạy
INPUT_BUDGET = 32_768 - 512     # CAO từ chối input quá 32.768 byte; chừa 512 byte cho khác biệt cách đếm
QUESTION_MAX = 1000             # như deploy/box/workflows/review_loop.py
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")   # như gateway.NAME: không "/", không bắt đầu bằng "."
_PLAN = re.compile(r"plan-v2:[0-9a-f]{64}")
_MAX_FILE = 5_000_000
# Ngân sách một dòng sổ run, dưới trần đọc: dòng quá _MAX_FILE thì book_read bỏ nó, và mọi lớp bảo vệ `host` dựa vào
# dòng sổ (cổng xác nhận, ẩn màn hình người làm, `finish`) thành mở (C1). Nên ghi thì từ chối trước.
# 4 triệu byte: tám repo mang hai băm cấu hình tới rundir.CONFIG_BYTES_MAX mỗi repo (~2 triệu byte) đã ở dòng lúc nộp.
# Không chia trần băm đó cho số repo: cấu hình thật đo được ~10,8 KB mỗi repo, sát 100 KB / 8, và khoá quá trần bị gộp
# làm lúc chốt báo đổi cấu hình sai rồi không gọi origin.
BOOK_MAX = 4_000_000
# book_write chừa chỗ này cho mọi lần ghi sau của gateway (finalized_at, bảng chốt tối thiểu, push_warned_at,
# acknowledged_at): một dòng ghi sát BOOK_MAX từng làm finalized_at không ghi được, run không bao giờ được chốt (N2).
# Bảng tối thiểu của tám repo ở trần (PR, tên check hỏng, lần ghi GitHub) đo được chừng 700 KB (finalize._SMALL).
BOOK_RESERVE = 1_000_000
_HEX40 = re.compile(r"[0-9a-f]{40}")
# Thư mục run của workspace `host`; `clean` xoá theo nó nên `_book_ok` đòi đúng RUNS_ROOT/<chuỗi>.
RUNS_ROOT = Path.home() / "Documents" / "chalicelab-runs"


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


def _write(path: Path, d: dict, limit: int | None = None) -> None:
    """Quyền 600, ghi qua tệp tạm rồi os.replace: người đọc không bao giờ thấy tệp ghi dở. `limit`: quá số byte này
    thì ValueError, không ghi gì."""
    text = json.dumps(d, indent=1)  # ensure_ascii: chữ lạ của ChatGPT (nửa cặp surrogate) vẫn ghi được
    if limit is not None and len(text) > limit:
        raise ValueError("run book row is too large")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.stem}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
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


def pending_mark(root: Path, ref: str, at: float | None, via: str = "") -> bool:
    """Đặt (lúc CAO nhận lượt duyệt) hoặc xoá "approved_at", cùng đường duyệt `via` (telegram, terminal). Tệp không còn thì False, không tạo lại.
    Đọc rồi ghi: người gọi giữ lock(root), nếu không tệp đã dùng có thể sống lại."""
    path = _file(root, ref)
    d = None if path is None else _read(path)
    if d is None:
        return False
    _write(path, {**d, "approved_at": at, **({"approved_via": via} if via else {})})
    return True


def pending_drop(root: Path, ref: str) -> None:
    """Lấy tệp bằng cách xoá nó: chỉ một người lấy được. Tệp đã mất thì FileNotFoundError (người khác đã lấy),
    không xoá được thì OSError khác: người gọi cần biết."""
    path = _file(root, ref)
    if path is not None:
        path.unlink()


def _abs(v: object) -> bool:
    return isinstance(v, str) and "\0" not in v and Path(v).is_absolute()


MAX_HOST_REPOS = 8
# Trường "trước run" của `host` -> kiểu của một giá trị. Mỗi trường có hai dạng: một giá trị (chặng 2, của repo
# `primary`) hoặc {tên repo: giá trị hay None}.
_BEFORE = {"remote_refs_before": str, "remote_main_before": str, "git_global_before": str,
           "git_global_keys_before": dict}


def _per_repo(field: str, v: object) -> bool:
    """`v` ở dạng theo repo. `git_global_keys_before` của chặng 2 đã là dict ({khoá git: băm}): rỗng hay có giá trị
    chuỗi là dạng cũ."""
    return isinstance(v, dict) and (_BEFORE[field] is str or (bool(v) and not any(isinstance(x, str) for x in v.values())))


def before_of(h: dict, field: str, repo: str):
    """Số đo lúc tạo run của `repo`, hay None khi không có. Dạng một giá trị chỉ thuộc về repo `primary`."""
    v = h.get(field)
    if _per_repo(field, v):
        return v.get(repo)
    return v if repo == h["primary"] else None


def _before_ok(h: dict, field: str) -> bool:
    v, one = h.get(field), _BEFORE[field]
    if _per_repo(field, v):
        return v.keys() <= h["repos"].keys() and all(x is None or isinstance(x, one) for x in v.values())
    return v is None or isinstance(v, one)


def _host_ok(h: object, chain: str) -> bool:
    """Khuôn của `host`. Sai một chỗ thì cả dòng sổ bỏ: `clean` xoá theo `run_dir`, không tin dòng sổ hỏng."""
    if not isinstance(h, dict) or not _abs(h.get("run_dir")) or Path(h["run_dir"]) != RUNS_ROOT / chain:
        return False
    repos, checks = h.get("repos"), h.get("checks")
    # Tên repo thành một phần đường dẫn (`run_dir/<tên>`) mà `clean` gỡ: chỉ tên trơn, không "/", không "..".
    # Nhánh đúng là agent/<chuỗi>: `clean` xoá nhánh theo trường này.
    return (h.get("branch") == f"agent/{chain}"
            and isinstance(repos, dict) and isinstance(checks, dict) and isinstance(h.get("primary"), str)
            and h["primary"] in repos
            and all(isinstance(n, str) and rundir._NAME.fullmatch(n) and isinstance(r, dict) and _abs(r.get("source"))
                    and isinstance(r.get("base"), str) and _HEX40.fullmatch(r["base"]) for n, r in repos.items())
            and all(isinstance(n, str) and isinstance(c, list) and len(c) == 2 and isinstance(c[0], str)
                    and type(c[1]) is int and 1 <= c[1] <= 1800 and n in repos for n, c in checks.items())
            and _time(h.get("running_until")) and _time(h.get("started_at"))
            and (h.get("finalized_at") is None or _time(h["finalized_at"]))
            and (h.get("containers_before") is None
                 or (isinstance(h["containers_before"], list) and all(isinstance(x, str) for x in h["containers_before"])))
            and isinstance(h.get("source_before"), dict)
            and (h.get("final") is None or isinstance(h["final"], dict))
            and all(_before_ok(h, f) for f in _BEFORE)
            and (h.get("acknowledged_at") is None or _time(h["acknowledged_at"])))


def _book_ok(d: object, stem: str) -> bool:
    ok = (isinstance(d, dict) and d.get("run_id") == stem and isinstance(d.get("workspace"), str)
          and _time(d.get("submitted_at")) and isinstance(d.get("chain"), str) and bool(_REF.fullmatch(d["chain"]))
          and isinstance(d.get("inputs"), dict))
    if not ok or d.get("mode", "box") == "box":
        return ok
    return d["mode"] == "host" and _host_ok(d.get("host"), d["chain"])


PIN = "identity_pin"        # dấu của run đã ghim ID repo, ngoài `host`: mất một trong hai bản thì còn bản kia (identity.py)
_PINNED_NONCE = re.compile(r"[0-9a-f]{32}(\.[0-9a-f]{64})")   # đuôi là băm bản ghim đã duyệt; phần ngẫu nhiên không lưu


def book_write(root: Path, run_id: str, *, workspace: str, inputs: dict, chain: str, now: float,
               host: dict | None = None) -> None:
    """Một dòng sổ cho một run đã nộp: workspace, giờ nộp, chuỗi (mã run đầu; run thường là chính nó) và input đã nộp.
    Không bao giờ giữ `nonce`. Ném OSError nếu không ghi được, ValueError nếu mã run không phải tên tệp hợp lệ.
    Có `host`: ghi thêm mode "host" và các trường của nó; `running_until` là giờ nộp cộng CAO_KILL_SECONDS (R37)."""
    path = _file(root, run_id)
    if path is None or _file(root, chain) is None:
        raise ValueError("invalid run id")
    d = {"run_id": run_id, "workspace": workspace, "submitted_at": now, "chain": chain,
         "inputs": {k: v for k, v in inputs.items() if k != "nonce"}}
    if host is not None:
        if pinned := _PINNED_NONCE.fullmatch(str(inputs.get("nonce"))):
            d[PIN] = pinned[1]
        d["mode"] = "host"
        d["host"] = {"containers_before": None, "source_before": {}, **host, "started_at": now,
                     "running_until": now + options.CAO_KILL_SECONDS, "finalized_at": None, "final": None}
    if not _book_ok(d, run_id):  # dòng không đọc lại được làm run vô hình: không ghi gì, dòng cũ giữ nguyên
        raise ValueError("run book row would not read back")
    _write(path, d, BOOK_MAX - BOOK_RESERVE)


def book_update(root: Path, run_id: str, *, limit: int | None = None, **fields) -> dict | None:
    """Gộp `fields` vào `host` của dòng sổ rồi ghi lại. Không có dòng (hay không phải `host`) thì None.
    Người gọi giữ lock(root). Dòng sau khi gộp mà sai khuôn hay quá `limit` (mặc định BOOK_MAX) byte thì ValueError,
    không ghi."""
    d = book_read(root, run_id)
    if d is None or d.get("mode") != "host":
        return None
    d = {**d, "host": {**d["host"], **fields}}
    if not _book_ok(d, run_id):
        raise ValueError("run book row would not read back")
    _write(_file(root, run_id), d, BOOK_MAX if limit is None else limit)
    return d


def book_drop(root: Path, run_id: str) -> None:
    """Xoá dòng sổ của run mà CAO chắc chắn không nhận (403, 409). Người gọi giữ lock(root)."""
    path = _file(root, run_id)
    if path is not None:
        path.unlink(missing_ok=True)


def book_running(entry: dict, now: float) -> bool:
    """Run `host` còn được coi là đang chạy: chưa chốt và chưa quá hạn CAO giết kịch bản."""
    h = entry.get("host")
    return entry.get("mode") == "host" and isinstance(h, dict) and h.get("finalized_at") is None \
        and now < h["running_until"]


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


CHAIN_CLOSERS = ("approved", "escalated:policy_conflict")   # trạng thái đóng câu hỏi đang mở của chuỗi


def open_question(entries: list[dict], result_of: Callable[[str], dict | None]) -> dict | None:
    """Câu hỏi đang mở của chuỗi mà run nộp gần nhất thuộc về. Đi qua các run của chuỗi theo thứ tự nộp:
    `escalated:needs_input` kèm câu hỏi là chuỗi không rỗng thì mở (hoặc thay) câu hỏi; `approved` hay
    `escalated:policy_conflict` (việc phải viết lại thành run mới, spec 17.1) thì đóng; mọi
    trạng thái khác (hết hạn bước, lượt nối tiếp bị giết, không có kết quả) giữ nguyên. Tệp kết quả do hộp ghi: kiểu
    sai thì không phải câu hỏi."""
    return _chain_question(entries, entries[-1]["chain"], result_of) if entries else None


def open_questions(entries: list[dict], result_of: Callable[[str], dict | None]) -> list[dict]:
    """Câu hỏi đang mở của mọi chuỗi (mỗi chuỗi một phần tử, theo thứ tự chuỗi xuất hiện), cùng luật `open_question`.
    Dùng cho `host`, nơi nhiều chuỗi chạy song song trên một workspace (R8)."""
    chains = list(dict.fromkeys(e["chain"] for e in entries))
    return [q for c in chains if (q := _chain_question(entries, c, result_of)) is not None]


def _chain_question(entries: list[dict], chain: str, result_of: Callable[[str], dict | None]) -> dict | None:
    found = None
    for e in entries:
        if e["chain"] != chain:
            continue
        res = result_of(e["run_id"])
        status = res.get("status") if isinstance(res, dict) else None
        q = res.get("question") if isinstance(res, dict) else None
        if status == "escalated:needs_input" and isinstance(q, str) and normalise(q[:20_000]).strip():
            found = {"run_id": e["run_id"], "question": q, "asked_at_step": res.get("asked_at_step")}
        elif status in CHAIN_CLOSERS:
            found = None
    return found


@contextlib.contextmanager
def lock(root: Path, *, wait: bool = True):
    """Khoá loại trừ giữa các tiến trình dùng chung thư mục chờ duyệt (gateway serve, gateway stdio, terminal).
    `wait=False`: người khác đang giữ thì BlockingIOError ngay, không chờ.
    ponytail: một khoá cho cả thư mục, giữ tối đa một lời gọi CAO; khoá theo tệp nếu có lúc phải chờ lâu."""
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(root / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        yield
    finally:
        os.close(fd)  # đóng là nhả


def plain_line(text: str) -> str:
    """Như `plain`, và xuống dòng cũng hiện thành \\u000a: một tên (tệp, container) do người làm đặt không bao giờ
    thành dòng mới trong bảng in cho Linh hay trong câu hỏi `xoa`."""
    return plain(text).replace("\n", "\\u000a")


def plain(text: str) -> str:
    """Chữ tới từ ChatGPT: ký tự điều khiển và ký tự định dạng (đảo chiều chữ, không độ rộng) hiện thành \\uXXXX,
    để người duyệt thấy đúng thứ mình duyệt."""
    return "".join(c if c.isprintable() or c == "\n" else f"\\u{ord(c):04x}" for c in text)
