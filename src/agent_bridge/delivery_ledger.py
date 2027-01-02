"""Sổ bền cho trạng thái giao một artifact đã soát, và đối soát sau gián đoạn (AB-PAR-2E). Ngoại tuyến.

CHƯA NỐI VÀO ĐÂU: không module nào nhập nó, không có khoá cấu hình, không có `transport` hay lệnh đọc remote nào sẵn. Nó không
xếp lịch, không duyệt, không nhả chỗ: sổ giữ chỗ (`admission`) chỉ được đọc, và `delivery.deliver` vẫn là lời gọi giao duy nhất.

    pending → attempted → delivered | rejected | needs_operator
                       ↘ ambiguous ↗

- `record` gắn MỘT lần giao (run, repo, commit) với mục giữ chỗ `started` khớp từng trường, rồi ghi `pending`. Phần gắn
  (`binding`) không bao giờ đổi. Thiếu dòng sổ run hay bản ghim thì từ chối, không bao giờ hiểu là "run cũ chưa ghim".
- `deliver` ghi bền `attempted` TRƯỚC khi gọi transport, gọi đúng một lần, rồi ghi kết quả. Chết ở đâu sau đó cũng để lại
  `attempted`: không đường nào ở đây gửi lại.
- `reconcile` không cần dòng sổ run: danh tính lấy từ `binding` và được so lại với mục giữ chỗ. Nó chỉ tin một quan sát
  remote mới, đúng repo (ID và tên) và đúng ref, do cổng đưa. Đúng commit thì `delivered`; nhánh vắng thì vẫn `ambiguous`;
  commit khác thì `needs_operator`, không có lối ra tự động. Cũ, không biết hay của repo khác thì từ chối, không ghi.
- Lần giao chưa ngã ngũ chặn commit khác của cùng run và repo.

Fence là `admission.Grant`: mỗi lần ghi kiểm nó trong khoá của sổ giữ chỗ rồi mới lấy khoá của sổ này, nên `takeover` không
chen vào giữa được. Không khoá nào bị giữ trong lúc gọi transport.

Phải tin người gọi ở: dòng sổ run, `approval`, quan sát remote, và việc tiến trình của chủ cũ đã hết trước khi `takeover` hay
`settle`. Tiến trình cùng uid sửa được mọi tệp ở đây. Lý do và việc còn lại: `docs/architecture.md`, AB-PAR-2E.

Lỗi: `DeliveryLedgerError` (sổ này), `AdmissionError` (sổ giữ chỗ, kể cả token cũ), `Refused` hay `rundir.RunDirError`
(`delivery.prepare`). Chữ cố định, không đường dẫn, địa chỉ, token hay đầu ra của git.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from agent_bridge import admission as ad
from agent_bridge import checkpoint as cp       # chỉ các phép đã soát cho admission.py (test_checkpoint)
from agent_bridge import delivery, hostexec

VERSION = 1
# ponytail: mọi lần giao nằm lại trong một tệp để chặn gửi trùng; tới gần trần thì chuyển mục đã xong sang tệp lưu.
LEDGER_MAX = 16_000_000         # byte
GROWTH = 3_000                  # byte một lần giao còn lớn thêm: `record` chừa sẵn, để kết quả luôn ghi được
MAX_AGE = 30                    # giây: quan sát remote cũ hơn là không biết
_DIRNAME, _FILE = "delivery", "delivery.json"

_MESSAGES = {
    "invalid": "a name, digest, number, time or field is not valid",
    "missing": "there is no delivery ledger here",
    "exists": "there already is a delivery ledger here; it was left as it is",
    "lost": "a delivery ledger was here and its file is gone; deliveries may be unresolved, so none was created",
    "malformed": "the delivery ledger is not valid; it was left as it is",
    "unknown_version": "the delivery ledger has a version this code does not know",
    "too_large": "the delivery ledger is, or would be, over its size limit; nothing was written",
    "unsafe_path": "the ledger directory or a file in it is missing, a link, not a plain file, not private to this "
                   "user, or inside a git checkout",
    "io": "reading or writing the ledger failed; it is the old or the new one, never a mix: load it before going on",
    "not_admitted": "the admission entry is not a started run with exactly this identity",
    "stale_grant": "the delivery ledger was last written under a newer fence",
    "binding_conflict": "this commit is already recorded with other evidence",
    "unresolved": "another delivery of this run and repository is not resolved",
    "unknown_delivery": "the ledger has no such delivery",
    "wrong_state": "the delivery is not in a state that allows this; it is never sent again",
    "bad_observation": "the remote observation is not valid",
    "observation_unknown": "the remote branch could not be observed",
    "observation_stale": "the remote observation is too old, from the future, or older than what it must follow",
    "observation_mismatch": "the remote observation is for another repository or branch",
}


class DeliveryLedgerError(Exception):
    def __init__(self, code: str):
        super().__init__(_MESSAGES[code])
        self.code = code


@dataclass(frozen=True)
class Ledger:
    doc: dict


# --- hình dạng ------------------------------------------------------------------------------------------------------

_sha = cp._text(cp._HEX40)
_REPO = {"host": ad._one_of("github.com"), "repository_id": ad._some, "origin": ad._repo_name, "canonical": ad._repo_name,
         "path": cp._is_path, "base": _sha, "commit": _sha, "tree": _sha}
_BINDING = {
    # từ mục giữ chỗ; `accepted` là băm bằng chứng backend đã nhận run
    "plan": ad._plan, "spec_digest": cp._hash, "approval_id": cp._name, "accepted": cp._hash,
    # từ dòng sổ run
    "run_id": cp._name, "chain": cp._name, "workspace": cp._name, "level": ad._one_of("pr", "merge"),
    "branch": cp._text(re.compile(r"agent/[A-Za-z0-9][A-Za-z0-9._-]{0,79}")),
    "repo": cp._name, "repos": ad._map(cp._name, ad._rec(_REPO), 1),
    # từ lượt soát; `approval` là băm bằng chứng duyệt, `handoff` là băm bản bàn giao nếu có
    "step": cp._text(delivery._CODE_REVIEW), "attempt": cp._name, "content_digest": cp._hash, "approval": cp._hash,
    "handoff": cp._maybe(cp._hash)}
_OBSERVATION = {"host": ad._one_of("github.com"), "repository_id": ad._some, "canonical": ad._repo_name,
                "ref": cp._text(re.compile(r"refs/heads/[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")),
                "state": ad._one_of("present", "absent", "unknown"), "commit": cp._maybe(_sha), "source": cp._name,
                "digest": cp._hash, "observed_at": ad._time}
# ai được đưa lần giao tới trạng thái nào; `observation` thì tính lại từ chính quan sát đã lưu
_BY = {"record": ("pending",), "claim": ("attempted",), "answer": ("delivered", "rejected", "ambiguous"),
       "refused": ("ambiguous",), "observation": ("delivered", "ambiguous", "needs_operator")}
_NEXT = {None: ("pending",), "pending": ("attempted",),
         "attempted": ("ambiguous", "delivered", "rejected", "needs_operator"),
         "ambiguous": ("delivered", "rejected", "needs_operator")}
_OPEN = ("pending", "attempted", "ambiguous", "needs_operator")
_EVENT = {"state": ad._one_of(*_OPEN, "delivered", "rejected"), "by": ad._one_of(*_BY), "at": ad._time, "fence": ad._some,
          "evidence": cp._maybe(ad._rec(_OBSERVATION))}
_DOC = {"version": lambda v: type(v) is int and v == VERSION, "seq": ad._some, "records": ad._list(ad._rec(
    {"binding": ad._rec(_BINDING), "events": ad._list(ad._rec(_EVENT), 1)}))}


def state_of(record: Mapping) -> str:
    return record["events"][-1]["state"]


def _key(b: dict) -> tuple:
    return b["run_id"], b["repo"], b["repos"][b["repo"]]["commit"]


# --- luật của sổ ----------------------------------------------------------------------------------------------------

def _about(b: dict, seen: dict) -> bool:
    """Quan sát nói về đúng repo (ID ổn định và tên đã ghim) và đúng nhánh run."""
    want = b["repos"][b["repo"]]
    return (all(seen[k] == want[k] for k in ("host", "repository_id", "canonical"))
            and seen["ref"] == f"refs/heads/{b['branch']}")


def _shows(b: dict, seen: dict) -> str | None:
    """Trạng thái mà một quan sát đúng repo và nhánh chứng minh được; None khi nó không biết."""
    if seen["state"] == "unknown":
        return None
    if seen["state"] == "absent":
        return "ambiguous"          # lần push có thể còn đang bay hay nhánh đã bị xoá: không nhả, không gửi lại
    return "delivered" if seen["commit"] == b["repos"][b["repo"]]["commit"] else "needs_operator"


def _well_formed(seen: object) -> bool:
    return cp._shape(seen, _OBSERVATION) and (seen["state"] == "present") == (seen["commit"] is not None)


def _record_fits(r: dict) -> bool:
    b, last, fence = r["binding"], None, 0
    if b["repo"] not in b["repos"] or b["branch"] != f"agent/{b['chain']}":
        return False
    for ev in r["events"]:
        seen = ev["evidence"]
        if (ev["state"] not in _NEXT.get(last, ()) or ev["state"] not in _BY[ev["by"]] or ev["fence"] < fence
                or (seen is not None) != (ev["by"] == "observation")
                or (seen is not None and not (_well_formed(seen) and _about(b, seen) and _shows(b, seen) == ev["state"]))):
            return False
        last, fence = ev["state"], ev["fence"]
    return True


def _consistent(doc: dict) -> bool:
    records = doc["records"]
    if not all(map(_record_fits, records)):
        return False
    waiting = [_key(r["binding"])[:2] for r in records if state_of(r) in _OPEN]
    return ad._unique([_key(r["binding"]) for r in records]) and ad._unique(waiting)


def _admitted(b: dict, e: dict) -> bool:
    """Mục giữ chỗ `started` mang đúng danh tính của `b`: kế hoạch, run, workspace và mọi repo, không thiếu không thừa."""
    spec = e["spec"]
    held = {r["path"]: {"base": r["base"], **{k: r["upstream"][k] for k in ("host", "repository_id", "origin", "canonical")}}
            for r in spec["repos"]}
    mine = {r["path"]: {k: r[k] for k in ("base", "host", "repository_id", "origin", "canonical")}
            for r in b["repos"].values()}
    return (e["state"] == "started" and e["run_id"] == b["run_id"] and spec["workspace"] == b["workspace"]
            and held == mine and len(mine) == len(b["repos"]) and all(b[k] == v for k, v in _evidence(e).items()))


def _evidence(e: dict) -> dict:
    return {"plan": e["spec"]["plan_digest"], "spec_digest": e["spec_digest"], "approval_id": e["approval"]["approval_id"],
            "accepted": cp.digest(cp._dump(e["accepted"]))}


# --- tệp ------------------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def _dir(root: Path | str, **how) -> Iterator[int]:
    try:
        with cp._chain_dir(root, _DIRNAME, **how) as fd:
            yield fd
    except cp.CheckpointError as e:
        raise DeliveryLedgerError(e.code) from None         # missing, unsafe_path, io


def _bytes(doc: dict) -> bytes:
    return cp._dump(doc | {"checksum": cp.digest(cp._dump(doc))})


def _parse(raw: bytes) -> dict:
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        raise DeliveryLedgerError("malformed") from None
    if not isinstance(doc, dict):
        raise DeliveryLedgerError("malformed")
    if not _DOC["version"](doc.get("version")):
        raise DeliveryLedgerError("unknown_version")
    doc.pop("checksum", None)
    if not cp._shape(doc, _DOC) or _bytes(doc) != raw or not _consistent(doc):      # từng byte, như sổ giữ chỗ
        raise DeliveryLedgerError("malformed")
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
        raise DeliveryLedgerError("too_large")
    return _parse(raw)


def _save(dir_fd: int, doc: dict, limit: int) -> None:
    raw = _bytes(doc)
    if len(raw) > limit:
        raise DeliveryLedgerError("too_large")
    _parse(raw)                                         # không bao giờ ghi thứ mà lần đọc sau từ chối
    cp._replace(dir_fd, _FILE, raw)


def _change(root: Path | str, grant: ad.Grant, now: int | None, edit: Callable[[dict, dict, int], tuple[dict, bool]], *,
            grows: bool = False) -> dict:
    """Khoá sổ giữ chỗ, kiểm `grant`, rồi khoá và sửa sổ này. Luôn theo thứ tự đó. `edit(mục giữ chỗ, doc, giờ)` trả
    (lần giao, có đổi không), hay ném. Sổ giữ chỗ không bao giờ bị ghi."""
    with ad._dir(root) as afd:
        e = ad._held(ad._read(afd), grant)              # AdmissionError("stale_grant") khi đã có chủ mới
        with _dir(root) as fd:
            doc = _read(fd)
            now = int(time.time()) if now is None else now
            if not ad._time(now):
                raise DeliveryLedgerError("invalid")
            # sổ giữ chỗ bị khôi phục về bản cũ thì token cũ lại "đúng": sổ này nhớ fence cao hơn của cùng kế hoạch
            if any(r["events"][-1]["fence"] > grant.fence for r in doc["records"]
                   if r["binding"]["plan"] == grant.plan_digest):
                raise DeliveryLedgerError("stale_grant")
            record, changed = edit(e, doc, now)
            if changed:
                doc["seq"] += 1
                still_open = sum(state_of(r) in _OPEN for r in doc["records"])
                _save(fd, doc, LEDGER_MAX - GROWTH * still_open if grows else LEDGER_MAX)
            else:
                os.fsync(fd)        # lần trước có thể đã hỏng đúng ở fsync thư mục: đừng báo xong khi chưa bền
            return record


def _find(doc: dict, e: dict, repo: object, commit: object) -> dict:
    for r in doc["records"]:
        if _key(r["binding"]) == (e["run_id"], repo, commit):
            return r
    raise DeliveryLedgerError("unknown_delivery")


def _add(r: dict, state: str, by: str, now: int, fence: int, evidence: dict | None = None) -> None:
    r["events"].append({"state": state, "by": by, "at": now, "fence": fence, "evidence": evidence})


# --- API ------------------------------------------------------------------------------------------------------------

def create(root: Path | str) -> Ledger:
    """Mở sổ trống. Chỉ người vận hành gọi, khi biết chắc không lần giao nào còn dở: nơi đã từng có sổ mà tệp không còn thì
    từ chối (`lost`), không bao giờ coi là chưa giao gì."""
    used = os.path.lexists(Path(root) / _DIRNAME / cp._LOCK)
    with _dir(root, create=True) as fd:
        if cp._exists(_FILE, fd):
            raise DeliveryLedgerError("exists")
        if used:
            raise DeliveryLedgerError("lost")
        doc = {"version": VERSION, "seq": 1, "records": []}
        _save(fd, doc, LEDGER_MAX)
        return Ledger(doc)


def load(root: Path | str) -> Ledger:
    """Đọc và kiểm sổ, không khoá và không ghi gì."""
    with _dir(root, lock=False) as fd:
        return Ledger(_read(fd))


def _bind(e: dict, entry: dict, want: delivery.Prepared, step: str, attempt: str, approval: Mapping,
          handoff: str | None) -> dict:
    """Phần gắn của một lần giao mà `delivery.prepare` vừa nhận, đã khớp với mục giữ chỗ `e`."""
    host = entry["host"]
    pins = host["repo_identity"]["repos"]           # `prepare` đã đối chiếu với `mark` và `identity_pin`
    b = {**_evidence(e), **{k: entry[k] for k in ("run_id", "chain", "workspace")},
         "level": hostexec.deliver_level(entry), "branch": host["branch"], "repo": want.repo,
         "repos": {n: {**pins[n], "base": host["repos"][n]["base"], **approval["repos"][n]} for n in pins},
         "step": step, "attempt": attempt, "content_digest": approval["content_digest"],
         "approval": cp.digest(cp._dump(approval)), "handoff": handoff}
    if not _admitted(b, e):
        raise DeliveryLedgerError("not_admitted")
    if not cp._shape(b, _BINDING):
        raise DeliveryLedgerError("invalid")
    return b


def record(root: Path | str, grant: ad.Grant, entry: Mapping, repo: str, step: str, attempt: str, approval: Mapping, *,
           handoff: str | None = None, now: int | None = None) -> dict:
    """Ghi `pending` cho commit đã soát của `repo`. Gọi lại y hệt thì trả bản đã có; cùng commit với bằng chứng khác thì từ
    chối. `handoff`: băm bản bàn giao của chuỗi, giữ nguyên để tra lại, không phải quyền."""
    want = delivery.prepare(entry, repo, step, attempt, approval)

    def edit(e, doc, now):
        b = _bind(e, entry, want, step, attempt, approval, handoff)
        for r in doc["records"]:
            if _key(r["binding"]) == _key(b):
                if r["binding"] != b:
                    raise DeliveryLedgerError("binding_conflict")
                return r, False
            if _key(r["binding"])[:2] == _key(b)[:2] and state_of(r) in _OPEN:
                raise DeliveryLedgerError("unresolved")
        r = {"binding": b, "events": []}
        _add(r, "pending", "record", now, grant.fence)
        doc["records"].append(r)
        return r, True
    return _change(root, grant, now, edit, grows=True)


def deliver(root: Path | str, grant: ad.Grant, entry: Mapping, repo: str, step: str, attempt: str, approval: Mapping, *,
            transport: delivery.Transport, now: int | None = None) -> dict:
    """Giao lần đã `record`, đúng một lần. `attempted` bền rồi mới gọi `delivery.deliver`; lời gọi này lỗi, hay chết, sau đó
    thì chỉ còn `reconcile`. `AdmissionError("stale_grant")` sau khi gửi nghĩa là đã có chủ mới: kết quả không được ghi."""
    want = delivery.prepare(entry, repo, step, attempt, approval)

    def claim(e, doc, now):
        r = _find(doc, e, repo, want.commit)
        if r["binding"] != _bind(e, entry, want, step, attempt, approval, r["binding"]["handoff"]):
            raise DeliveryLedgerError("binding_conflict")
        if state_of(r) != "pending":
            raise DeliveryLedgerError("wrong_state")
        _add(r, "attempted", "claim", now, grant.fence)
        return r, True
    _change(root, grant, now, claim)
    try:
        got, by = delivery.deliver(entry, repo, step, attempt, approval, transport=transport), "answer"
    except Exception:  # noqa: BLE001 — cả "đã thử rồi" cũng ném ở đây, nên không suy ra được là chưa gửi; chữ của lỗi bỏ
        got, by = delivery.UNKNOWN, "refused"
    state = {delivery.DELIVERED: "delivered", delivery.REJECTED: "rejected"}.get(got, "ambiguous")

    def outcome(e, doc, now):
        r = _find(doc, e, repo, want.commit)
        if not _admitted(r["binding"], e):
            raise DeliveryLedgerError("not_admitted")
        if state not in _NEXT.get(state_of(r), ()):     # một lần đối soát trong lúc gửi đã biết bằng hay hơn câu này
            return r, False
        _add(r, state, by, now, grant.fence)
        return r, True
    return _change(root, grant, now, outcome)


def reconcile(root: Path | str, grant: ad.Grant, *, repo: str, commit: str, observation: Mapping,
              now: int | None = None) -> dict:
    """Xét một lần giao `attempted` hay `ambiguous` theo một quan sát remote do cổng đọc SAU lần ghi gần nhất và SAU khi chủ
    hiện tại nhận mục. Không gửi gì, không nhả gì. Không cần dòng sổ run."""
    def edit(e, doc, now):
        r = _find(doc, e, repo, commit)
        b = r["binding"]
        if not _admitted(b, e):
            raise DeliveryLedgerError("not_admitted")
        if state_of(r) not in ("attempted", "ambiguous"):
            raise DeliveryLedgerError("wrong_state")
        if not _well_formed(observation):
            raise DeliveryLedgerError("bad_observation")
        if not _about(b, observation):
            raise DeliveryLedgerError("observation_mismatch")
        if not max(r["events"][-1]["at"], e["at"], now - MAX_AGE) <= observation["observed_at"] <= now:
            raise DeliveryLedgerError("observation_stale")
        state = _shows(b, observation)
        if state is None:
            raise DeliveryLedgerError("observation_unknown")
        if state == state_of(r):                        # nhánh vẫn vắng: không có gì mới để ghi
            return r, False
        _add(r, state, "observation", now, grant.fence, dict(observation))
        return r, True
    return _change(root, grant, now, edit)
