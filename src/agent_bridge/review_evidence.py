"""Bằng chứng duyệt do cổng cấp cho đúng một lượt soát mã (AB-PAR-2F). Ngoại tuyến.

CHƯA NỐI VÀO ĐÂU: chỉ cửa giao của AB-PAR-2H, cũng chưa ai gọi, nhập nó; không có khoá cấu hình, không gọi CAO, hộp hay agent nào.

    issue → (lượt soát đọc đúng bản soát đó) → collect → approval → `delivery.prepare`

- `issue`: cổng tự sinh mã lượt, xuất bản bản soát bất biến (`review_store`), rồi ghi bền phiếu: run, workspace, bước `review-N`,
  commit và tree của MỌI repo, băm manifest, `content_digest`. Phiếu mới của run làm phiếu cũ hết giá trị. Bước không đi lùi, và
  bước đã có kết quả thì không cấp lại: không ai hỏi lại tới khi được APPROVE.
- `collect`: hỏi `result_of(phiếu)`, hàm do cổng đưa. Chỉ nhận `GateResult` mang lại đúng phiếu đó; dict, chữ, tên tệp hay câu
  trả lời cho phiếu khác thì từ chối và không ghi gì. Mỗi phiếu chỉ một kết quả; câu thứ hai, giống hay khác, đều bị từ chối.
- `approval`: chỉ khi phiếu mới nhất của run có APPROVE đã bền và bản soát còn nguyên. Trả đúng dict mà `delivery.prepare` nhận.
  Dict đã trả ra thì không tự hết hạn khi có phiếu mới; `holding` giữ khoá của run để không phiếu mới nào của run đó chen vào giữa.

Hai khoá (AB-PAR-2I). Khoá của RUN (`run-<run_id>.lock`) xếp hàng mọi lần cấp phiếu, ghi kết quả và giao của một run, và được giữ qua việc
lâu: git, băm, `transport`. Khoá của SỔ chỉ giữ trong lúc đọc hay đọc-rồi-ghi tệp sổ, luôn là khoá lấy sau cùng, và không gì khác được xin
hay gọi ra ngoài trong lúc đó. Thứ tự: khoá run → sổ giữ chỗ → sổ giao → sổ này. Một luồng giữ nhiều nhất một khoá run. Giữ khoá không cho
quyền gì: quyền chỉ đến từ dòng APPROVE trong sổ, đọc lại mỗi lần.

Phải tin: `entry`, `expected`, và `result_of`. Module này không biết ai viết câu trả lời; kiểu `GateResult` chỉ chặn nhầm lẫn, và
mã Python nào cũng dựng được nó. Tệp kết quả do hộp ghi (`gateway._result_file`) và bước của CAO không mang mã lượt của cổng, nên
không được dùng làm `result_of`. Checksum chỉ bắt hỏng và sửa tay: tiến trình cùng uid sửa được sổ, kho soát và cả mã này. Còn
thế cho tới khi cổng có uid và thông tin đăng nhập riêng. Chi tiết: `docs/architecture.md`, AB-PAR-2F.

Lỗi: `ReviewEvidenceError` (sổ này), `Refused` hay `rundir.RunDirError` (`review_store`). Chữ cố định, không đường dẫn hay lời agent.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import secrets
import stat
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

from agent_bridge import checkpoint as cp       # chỉ các phép tệp và hình dạng đã soát (test_checkpoint)
from agent_bridge import delivery, review_store, runs

VERSION = 1
# ponytail: mọi phiếu nằm lại trong một tệp; tới gần trần thì chuyển run đã xong sang tệp lưu.
LEDGER_MAX = 16_000_000         # byte
RESERVE = 1_000_000             # byte `issue` chừa lại, để kết quả của phiếu đã cấp luôn ghi được
_DIRNAME, _FILE = "review-evidence", "review-evidence.json"

_MESSAGES = {
    "invalid": "the run record, a name, number or time is not valid",
    "missing": "there is no review evidence ledger here",
    "exists": "there already is a review evidence ledger here; it was left as it is",
    "lost": "a review evidence ledger was here and its file is gone; none was created",
    "malformed": "the review evidence ledger is not valid; it was left as it is",
    "unknown_version": "the review evidence ledger has a version this code does not know",
    "too_large": "the review evidence ledger is, or would be, over its size limit; nothing was written",
    "unsafe_path": "the ledger directory or a file in it is missing, a link, not a plain file, not private to this "
                   "user, or inside a git checkout; or the lock file of a run is not private and empty",
    "io": "reading or writing the ledger failed; it is the old or the new one, never a mix: load it before going on",
    "not_code_review": "only a code review step can give an approval",
    "step_closed": "this review step already has a result, or a later step was already issued",
    "unknown_attempt": "the gate issued no such attempt for this run and step",
    "superseded": "a newer review attempt of this run was issued",
    "already_recorded": "this attempt already has a result; it was left as it is",
    "no_result": "the gate has no result for this attempt",
    "bad_result": "the answer is not a valid gate result",
    "result_mismatch": "the gate result is for another attempt, run, step or content",
    "not_approved": "the latest review attempt has no recorded approval",
    "artifact_changed": "the review artifact is not the one this attempt was issued for",
    "reentrant": "this thread already holds the review lock of a run; nothing was asked, read or written",
    "guard_lost": "the lock file of this run is gone or was replaced, so another owner may be at work; none was created",
}


class ReviewEvidenceError(Exception):
    def __init__(self, code: str):
        super().__init__(_MESSAGES[code])
        self.code = code


@dataclass(frozen=True)
class Ledger:
    doc: dict


@dataclass(frozen=True)
class Ticket:
    """Một lượt soát cổng đã cấp, và đúng nội dung nó được đọc."""
    run_id: str
    workspace: str
    step: str
    attempt: str
    repos: dict                 # {tên: {"commit", "tree"}}, mọi repo của run
    manifest: str               # băm của manifest trong kho soát
    content_digest: str


@dataclass(frozen=True)
class GateResult:
    """Câu trả lời của một lượt soát, do CỔNG nhận và dựng. `digest`: băm của lời người soát mà cổng đã nhận."""
    ticket: Ticket
    verdict: str                # "APPROVE" hay "REQUEST_CHANGES"
    source: str
    digest: str


# --- hình dạng và luật ----------------------------------------------------------------------------------------------

def _count(v: object) -> bool:
    return type(v) is int and 0 <= v < 2**63


def _all(key, value):
    return lambda v: isinstance(v, dict) and bool(v) and all(key(k) and value(x) for k, x in v.items())


_sha = cp._text(cp._HEX40)
_step = cp._text(delivery._CODE_REVIEW)
_ANSWER = {"verdict": lambda v: isinstance(v, str) and v in ("APPROVE", "REQUEST_CHANGES"), "source": cp._name, "digest": cp._hash}
_RESULT = _ANSWER | {"at": _count, "seq": _count}
_TICKET = {"run_id": cp._name, "workspace": cp._name, "step": _step, "attempt": cp._text(re.compile(r"att-[0-9a-f]{32}")),
           "repos": _all(cp._name, lambda v: cp._shape(v, {"commit": _sha, "tree": _sha})), "manifest": cp._hash,
           "content_digest": cp._hash}
_ROW = _TICKET | {"at": _count, "seq": _count, "result": cp._maybe(lambda v: cp._shape(v, _RESULT))}
_DOC = {"version": lambda v: type(v) is int and v == VERSION, "seq": _count,
        "attempts": lambda v: isinstance(v, list) and all(cp._shape(r, _ROW) for r in v)}


def _number(step: str) -> int:
    return int(step.removeprefix("review-"))


def _follows(old: dict, workspace: str, step: str) -> bool:
    """Run có phiếu mới nhất `old` được cấp phiếu cho `step` không."""
    ahead = _number(step) - _number(old["step"])
    return workspace == old["workspace"] and (ahead > 0 or (ahead == 0 and old["result"] is None))


def _consistent(doc: dict) -> bool:
    latest, last = {}, 0
    for r in doc["attempts"]:
        old = latest.get(r["run_id"])
        if r["seq"] <= last or (old and not (_follows(old, r["workspace"], r["step"])
                                             and (old["result"] is None or old["result"]["seq"] < r["seq"]))):
            return False
        if r["result"] and r["result"]["seq"] <= r["seq"]:
            return False
        latest[r["run_id"]], last = r, r["seq"]
    seqs = [r["seq"] for r in doc["attempts"]] + [r["result"]["seq"] for r in doc["attempts"] if r["result"]]
    names = [r["attempt"] for r in doc["attempts"]]
    return len(set(seqs)) == len(seqs) and max(seqs, default=0) <= doc["seq"] and len(set(names)) == len(names)


# --- tệp: cùng phép và cùng thứ tự với hai sổ kia -------------------------------------------------------------------

@contextlib.contextmanager
def _dir(root: Path | str, **how) -> Iterator[int]:
    """Thư mục của sổ, đã khoá (trừ khi `lock=False`). Trong thân chỉ đọc và ghi sổ: mọi run đều chờ khoá này."""
    try:
        with cp._chain_dir(root, _DIRNAME, **how) as fd:
            yield fd
    except cp.CheckpointError as e:
        raise ReviewEvidenceError(e.code) from None         # missing, unsafe_path, io


def _bytes(doc: dict) -> bytes:
    return cp._dump(doc | {"checksum": cp.digest(cp._dump(doc))})


def _parse(raw: bytes) -> dict:
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        raise ReviewEvidenceError("malformed") from None
    if not isinstance(doc, dict):
        raise ReviewEvidenceError("malformed")
    if not _DOC["version"](doc.get("version")):
        raise ReviewEvidenceError("unknown_version")
    doc.pop("checksum", None)
    if not cp._shape(doc, _DOC) or _bytes(doc) != raw or not _consistent(doc):
        raise ReviewEvidenceError("malformed")
    return doc


def _read(dir_fd: int) -> dict:
    fd = cp._open(_FILE, os.O_RDONLY | os.O_NONBLOCK, dir_fd)
    try:
        cp._plain(fd)
        with open(fd, "rb", closefd=False) as f:
            raw = f.read(LEDGER_MAX + 1)
    finally:
        os.close(fd)
    if len(raw) > LEDGER_MAX:
        raise ReviewEvidenceError("too_large")
    return _parse(raw)


def _save(dir_fd: int, doc: dict, limit: int) -> None:
    raw = _bytes(doc)
    if len(raw) > limit:
        raise ReviewEvidenceError("too_large")
    _parse(raw)                                         # không bao giờ ghi thứ mà lần đọc sau từ chối
    cp._replace(dir_fd, _FILE, raw)


# --- khoá của một run -----------------------------------------------------------------------------------------------

_mine = threading.local()       # `held`: luồng này đang giữ khoá của một run


def _outside() -> None:
    """Từ chối lời gọi đến từ bên trong một khoá run (callback của `transport`), của chính run đó hay run khác: flock gắn với lần mở tệp
    nên xin lại khoá mình đang giữ thì treo mãi, và giữ hai khoá run thì hai luồng chờ chéo nhau được."""
    if getattr(_mine, "held", False):
        raise ReviewEvidenceError("reentrant")


@dataclass(frozen=True)
class Held:
    """Khoá đang giữ của đúng một run. Chỉ `holding` dựng."""
    root: Path | str
    run: tuple[str, str]        # (run_id, workspace), đã kiểm
    fd: int

    @contextlib.contextmanager
    def ledger(self) -> Iterator[int]:
        """Một đoạn NGẮN trong khoá của sổ, sau khi thấy tệp khoá của run vẫn là tệp đang giữ."""
        with _dir(self.root) as fd:
            _same(fd, self.run[0], self.fd)
            yield fd

    def approved(self, step: str, attempt: str) -> dict:
        """Dòng sổ của phiếu này, khi nó còn mới nhất của run và có APPROVE đã bền."""
        with self.ledger() as fd:
            row = _latest(_read(fd), self.run, attempt)
            os.fsync(fd)        # lần ghi trước có thể đã hỏng đúng ở fsync thư mục: đừng trả thứ chưa bền
        if row["step"] != step:
            raise ReviewEvidenceError("unknown_attempt")
        if row["result"] is None or row["result"]["verdict"] != "APPROVE":
            raise ReviewEvidenceError("not_approved")
        return row

    def approval(self, entry: Mapping, step: str, attempt: str) -> dict:
        """Như `review_evidence.approval`, đọc lại sổ và bản soát ở MỖI lần gọi. Bản soát được băm ngoài khoá của sổ."""
        row = self.approved(step, attempt)
        manifest = review_store.load(entry, step, attempt, row["repos"])["manifest"]
        if (cp.digest(cp._dump(manifest)), manifest["content_digest"]) != (row["manifest"], row["content_digest"]):
            raise ReviewEvidenceError("artifact_changed")
        return {"version": 1, **{k: row[k] for k in ("workspace", "run_id", "step", "attempt", "content_digest", "repos")},
                "verdict": "APPROVE"}


def _guard_name(run_id: str) -> str:
    return f"run-{run_id}.lock"         # chỉ theo mã run: cùng mã mà khác workspace thì gặp đúng khoá này rồi bị từ chối


def _same(dir_fd: int, run_id: str, held: int) -> None:
    """`held` phải còn là tệp khoá đang mang tên của run, và là tệp thường, trống, riêng tư, một liên kết."""
    mine = os.fstat(held)
    try:
        there = os.stat(_guard_name(run_id), dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        raise ReviewEvidenceError("guard_lost") from None
    if (there.st_dev, there.st_ino) != (mine.st_dev, mine.st_ino):
        raise ReviewEvidenceError("guard_lost")
    cp._plain(held)
    if stat.S_IMODE(mine.st_mode) != 0o600 or mine.st_size:
        raise ReviewEvidenceError("unsafe_path")


@contextlib.contextmanager
def holding(root: Path | str, entry: Mapping, *, first: bool = False) -> Iterator[Held]:
    """Giữ khoá của run này. Trong lúc đó không phiếu hay kết quả nào của run được ghi; các run khác vẫn đi tiếp. Lấy trước khoá của sổ
    giữ chỗ và sổ giao.

    Tệp khoá không bao giờ bị xoá hay thay. Chỉ `first` (`issue`) được tạo nó, và chỉ khi sổ chưa có phiếu nào của run: đã có phiếu mà
    thiếu tệp nghĩa là có thể một bên khác đang giữ tệp cũ, nên từ chối (`guard_lost`)."""
    _outside()
    run = _run_of(entry)
    name, how = _guard_name(run[0]), os.O_RDWR | os.O_NONBLOCK
    guard = None
    try:
        with _dir(root) as fd:
            try:
                guard = cp._open(name, how, fd)
            except cp.CheckpointError as e:
                if e.code != "missing":
                    raise
                if any(r["run_id"] == run[0] for r in _read(fd)["attempts"]):
                    raise ReviewEvidenceError("guard_lost") from None
                if not first:
                    raise ReviewEvidenceError("unknown_attempt") from None
                guard = cp._open(name, how | os.O_CREAT | os.O_EXCL, fd)
                os.fsync(fd)
            _same(fd, run[0], guard)
        try:
            fcntl.flock(guard, fcntl.LOCK_EX)           # đứng chờ ở đây, khi không giữ khoá nào; đóng là nhả
        except OSError:
            raise ReviewEvidenceError("io") from None
        _mine.held = True
        try:
            yield Held(root, run, guard)
        finally:
            _mine.held = False
    finally:
        if guard is not None:
            os.close(guard)


# --- API ------------------------------------------------------------------------------------------------------------

def create(root: Path | str) -> Ledger:
    """Mở sổ trống. Chỉ người vận hành gọi. Nơi đã từng có sổ mà tệp không còn thì từ chối (`lost`)."""
    _outside()
    used = os.path.lexists(Path(root) / _DIRNAME / cp._LOCK)
    with _dir(root, create=True) as fd:
        if cp._exists(_FILE, fd):
            raise ReviewEvidenceError("exists")
        if used:
            raise ReviewEvidenceError("lost")
        doc = {"version": VERSION, "seq": 1, "attempts": []}
        _save(fd, doc, LEDGER_MAX)
        return Ledger(doc)


def load(root: Path | str) -> Ledger:
    """Đọc và kiểm sổ, không khoá và không ghi gì."""
    with _dir(root, lock=False) as fd:
        return Ledger(_read(fd))


def _run_of(entry: object) -> tuple[str, str]:
    if not (isinstance(entry, dict) and entry.get("mode") == "host" and runs._book_ok(entry, entry.get("run_id"))
            and cp._name(entry["run_id"]) and cp._name(entry["workspace"])):      # mã run thành tên tệp khoá
        raise ReviewEvidenceError("invalid")
    return entry["run_id"], entry["workspace"]


def _now(now: int | None) -> int:
    now = int(time.time()) if now is None else now
    if not _count(now):
        raise ReviewEvidenceError("invalid")
    return now


def _latest(doc: dict, run: tuple[str, str], attempt: object) -> dict:
    """Phiếu `attempt` của đúng run và workspace này, và nó phải là phiếu mới nhất của run."""
    mine = [r for r in doc["attempts"] if (r["run_id"], r["workspace"]) == run]
    if not any(r["attempt"] == attempt for r in mine):
        raise ReviewEvidenceError("unknown_attempt")
    if mine[-1]["attempt"] != attempt:
        raise ReviewEvidenceError("superseded")
    return mine[-1]


def _unanswered(doc: dict, run: tuple[str, str], attempt: object) -> dict:
    row = _latest(doc, run, attempt)
    if row["result"] is not None:
        raise ReviewEvidenceError("already_recorded")
    return row


def _ticket(row: dict) -> Ticket:
    return Ticket(**json.loads(json.dumps({k: row[k] for k in _TICKET})))      # bản riêng: sửa phiếu không tới sổ


def _may_issue(doc: dict, run: tuple[str, str], step: str) -> None:
    old = next((r for r in reversed(doc["attempts"]) if r["run_id"] == run[0]), None)
    if old and run[1] != old["workspace"]:
        raise ReviewEvidenceError("invalid")
    if old and not _follows(old, run[1], step):
        raise ReviewEvidenceError("step_closed")


def issue(root: Path | str, entry: Mapping, step: str, expected: Mapping, *, now: int | None = None) -> Ticket:
    """Cấp một lượt soát mã mới cho nội dung `expected` (`{repo: {"commit", "tree"}}`, mọi repo của run), mà nhánh run phải đang ở đúng
    đó. Xuất bản trong khoá của run, ngoài khoá của sổ. Chết giữa xuất bản và ghi sổ thì còn lại một bản soát mồ côi, không phải một
    lượt đã cấp."""
    if not _step(step):
        raise ReviewEvidenceError("not_code_review")
    with holding(root, entry, first=True) as held:
        now = _now(now)
        with held.ledger() as fd:
            _may_issue(_read(fd), held.run, step)
        attempt = f"att-{secrets.token_hex(16)}"
        manifest = review_store.publish(entry, step, attempt, expected)["manifest"]
        with held.ledger() as fd:
            doc = _read(fd)                             # run khác có thể đã ghi trong lúc xuất bản
            _may_issue(doc, held.run, step)
            doc["seq"] += 1
            row = {"run_id": held.run[0], "workspace": held.run[1], "step": step, "attempt": attempt,
                   "repos": {n: {k: r[k] for k in ("commit", "tree")} for n, r in manifest["repos"].items()},
                   "manifest": cp.digest(cp._dump(manifest)), "content_digest": manifest["content_digest"],
                   "at": now, "seq": doc["seq"], "result": None}
            doc["attempts"].append(row)
            _save(fd, doc, LEDGER_MAX - RESERVE)
        return _ticket(row)


def collect(root: Path | str, entry: Mapping, attempt: str, *, result_of: Callable[[Ticket], GateResult | None],
            now: int | None = None) -> None:
    """Hỏi cổng kết quả của đúng phiếu này và ghi bền. Không khoá nào bị giữ trong lúc hỏi, nên mọi điều được xét lại sau đó, trong
    khoá của run. Gọi từ bên trong một khoá run thì bị từ chối trước khi hỏi."""
    _outside()
    asked = _ticket(_unanswered(load(root).doc, _run_of(entry), attempt))
    try:
        got = result_of(asked)
    except Exception:  # noqa: BLE001 — chữ của lỗi có thể mang lời agent hay địa chỉ: bỏ
        got = None
    if got is None:
        raise ReviewEvidenceError("no_result")
    if type(got) is not GateResult or not cp._shape(
            answer := {"verdict": got.verdict, "source": got.source, "digest": got.digest}, _ANSWER):
        raise ReviewEvidenceError("bad_result")
    with holding(root, entry) as held, held.ledger() as fd:
        doc, now = _read(fd), _now(now)
        row = _unanswered(doc, held.run, attempt)
        if type(got.ticket) is not Ticket or asdict(got.ticket) != asdict(_ticket(row)):
            raise ReviewEvidenceError("result_mismatch")
        doc["seq"] += 1
        row["result"] = {**answer, "at": now, "seq": doc["seq"]}
        _save(fd, doc, LEDGER_MAX)


def approval(root: Path | str, entry: Mapping, step: str, attempt: str) -> dict:
    """Bằng chứng duyệt cho `delivery.prepare`, dựng từ sổ, không từ người gọi."""
    with holding(root, entry) as held:
        return held.approval(entry, step, attempt)
