"""Sổ bền cho trạng thái giao một artifact đã soát, và đối soát sau gián đoạn (AB-PAR-2E, 2F). Ngoại tuyến.

CHƯA NỐI VÀO ĐÂU: chỉ cửa giao của AB-PAR-2H, cũng chưa ai gọi, nhập nó; không có khoá cấu hình, không có `transport` hay lệnh
đọc remote nào sẵn. Nó không xếp lịch, không duyệt, không nhả chỗ: sổ giữ chỗ (`admission`) chỉ được đọc, và `delivery.deliver` vẫn là lời gọi giao duy nhất.

    pending → attempted → delivered | rejected
                       ↘ ambiguous → (confirm_exit) → delivered | needs_operator

- `record` gắn MỘT lần giao (run, repo, commit) với mục giữ chỗ `started` khớp từng trường, rồi ghi `pending`. Phần gắn
  (`binding`) không bao giờ đổi. Thiếu dòng sổ run hay bản ghim thì từ chối, không bao giờ hiểu là "run cũ chưa ghim".
- `deliver` ghi bền `attempted` kèm mã lần gửi (`send`) TRƯỚC khi gọi transport, gọi đúng một lần, rồi ghi kết quả. Chết ở
  đâu sau đó cũng để lại `attempted`: không đường nào ở đây gửi lại.
- `confirm_exit` ghi bằng chứng của cổng rằng tiến trình của ĐÚNG lần gửi đó đã hết. Từ `attempted` thì chỉ chủ có fence mới
  hơn được ghi, nên người đang gửi không tự tuyên bố mình đã xong. Nó không kết luận gì về remote: vẫn `ambiguous`.
- `reconcile` từ chối khi chưa có bằng chứng đó. Nó không cần dòng sổ run: danh tính lấy từ `binding` và được so lại với mục
  giữ chỗ. Nó chỉ tin một quan sát remote do cổng đưa, đúng repo (ID và tên), đúng ref, đúng lần gửi, của fence hiện tại, và
  bắt đầu SAU bằng chứng theo số thứ tự của sổ (`ledger_seq`), không chỉ theo giây. Đúng commit thì `delivered`; nhánh vắng
  thì vẫn `ambiguous`; commit khác thì `needs_operator`, không có lối ra tự động. Còn lại thì từ chối, không ghi.
- Lần giao chưa ngã ngũ chặn commit khác của cùng run và repo.

Fence là `admission.Grant`: mỗi lần ghi kiểm nó trong khoá của sổ giữ chỗ rồi mới lấy khoá của sổ này, nên `takeover` không
chen vào giữa được. Không khoá nào bị giữ trong lúc gọi transport.

Phải tin người gọi ở: dòng sổ run, `approval`, quan sát remote và bằng chứng tiến trình đã hết. Tiến trình cùng uid sửa được
mọi tệp ở đây. Lý do và việc còn lại: `docs/architecture.md`, AB-PAR-2E và AB-PAR-2F.

Phiên bản 2. Tệp phiên bản 1 (AB-PAR-2E) bị từ chối cả tệp (`unknown_version`) và giữ nguyên, không tự chuyển đổi: nó không có mã
lần gửi, nên không gì chứng minh được lần gửi nào đã hết.

Lỗi: `DeliveryLedgerError` (sổ này), `AdmissionError` (sổ giữ chỗ, kể cả token cũ), `Refused` hay `rundir.RunDirError`
(`delivery.prepare`). Chữ cố định, không đường dẫn, địa chỉ, token hay đầu ra của git.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from agent_bridge import admission as ad
from agent_bridge import checkpoint as cp       # chỉ các phép đã soát cho admission.py (test_checkpoint)
from agent_bridge import delivery, hostexec

VERSION = 2
# ponytail: mọi lần giao nằm lại trong một tệp để chặn gửi trùng; tới gần trần thì chuyển mục đã xong sang tệp lưu.
LEDGER_MAX = 16_000_000         # byte
GROWTH = 3_000                  # byte một lần giao còn lớn thêm: `record` chừa sẵn, để kết quả luôn ghi được
MAX_AGE = 30                    # giây: quan sát remote hay bằng chứng cũ hơn là không biết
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
    "observation_mismatch": "the remote observation is for another repository, branch or attempt",
    "not_quiescent": "the transport of this attempt is not proven to have ended; nothing was concluded",
    "same_owner": "the owner that started this attempt cannot declare it ended; a newer fence is needed",
    "bad_proof": "the exit proof is not valid",
    "proof_mismatch": "the exit proof is for another attempt or owner, or does not cover the owner",
    "proof_stale": "the exit proof is too old, from the future, or older than what it must follow",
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
_send = cp._text(re.compile(r"[0-9a-f]{32}"))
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
                "digest": cp._hash, "observed_at": ad._time,
                # lần gửi được xét, fence của chủ đã đọc, và `seq` của sổ này đọc TRƯỚC khi bắt đầu đọc remote
                "send": _send, "fence": ad._some, "ledger_seq": ad._some}
# `owner_exited`: chủ đã gửi (fence đó) và mọi tiến trình của lần gửi đã hết. `transport_exited`: chỉ tiến trình của lần gửi,
# đủ khi sổ đã có câu trả lời, tức lời gọi transport đã trả về. `ledger_seq` đọc TRƯỚC khi bắt đầu xét tiến trình.
_EXIT = {"kind": ad._one_of("owner_exited", "transport_exited"), "send": _send, "fence": ad._some, "source": cp._name,
         "digest": cp._hash, "observed_at": ad._time, "ledger_seq": ad._some}
# ai được đưa lần giao tới trạng thái nào; `observation` thì tính lại từ chính quan sát đã lưu
_BY = {"record": ("pending",), "claim": ("attempted",), "answer": ("delivered", "rejected", "ambiguous"),
       "refused": ("ambiguous",), "exit": ("ambiguous",), "observation": ("delivered", "needs_operator")}
# (trạng thái, ai) → ai được đi tiếp. Vắng là hết đường: `refused` nghĩa là có thể có một lần gửi mà sổ không biết mã
_NEXT = {(None, None): ("record",), ("pending", "record"): ("claim",), ("attempted", "claim"): ("answer", "refused", "exit"),
         ("ambiguous", "answer"): ("exit",), ("ambiguous", "exit"): ("observation",)}
_OPEN = ("pending", "attempted", "ambiguous", "needs_operator")
_EVENT = {"state": ad._one_of(*_OPEN, "delivered", "rejected"), "by": ad._one_of(*_BY), "at": ad._time, "fence": ad._some,
          "seq": ad._some, "send": cp._maybe(_send),
          "evidence": cp._maybe(lambda v: cp._shape(v, _OBSERVATION) or cp._shape(v, _EXIT))}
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


def _allows(events: list[dict], by: str) -> bool:
    last = (events[-1]["state"], events[-1]["by"]) if events else (None, None)
    return by in _NEXT.get(last, ())


def _ends(before: list[dict], proof: object, fence: int) -> bool:
    """`proof` nói về đúng lần gửi của `before`, và đủ mạnh cho chỗ nó đang đứng: chưa có câu trả lời thì phải là cả chủ cũ đã
    hết, do một chủ mới hơn (`fence`) đưa."""
    sent = before[1]
    return (cp._shape(proof, _EXIT) and proof["send"] == sent["send"] and proof["fence"] == sent["fence"]
            and (state_of({"events": before}) != "attempted" or (proof["kind"] == "owner_exited" and fence > sent["fence"])))


def _record_fits(r: dict) -> bool:
    b, events = r["binding"], r["events"]
    if b["repo"] not in b["repos"] or b["branch"] != f"agent/{b['chain']}":
        return False
    for i, ev in enumerate(events):
        before, seen = events[:i], ev["evidence"]
        last = before[-1] if before else {"fence": 0, "seq": 0}
        if (not _allows(before, ev["by"]) or ev["state"] not in _BY[ev["by"]] or ev["fence"] < last["fence"]
                or ev["seq"] <= last["seq"] or (ev["send"] is None) != (i == 0) or (i > 1 and ev["send"] != last["send"])):
            return False
        if ev["by"] in ("exit", "observation"):
            if seen is None or not last["seq"] <= seen["ledger_seq"] < ev["seq"]:
                return False
            if not (_ends(before, seen, ev["fence"]) if ev["by"] == "exit" else
                    _well_formed(seen) and _about(b, seen) and _shows(b, seen) == ev["state"] and seen["send"] == ev["send"]
                    and seen["fence"] == ev["fence"]):
                return False
        elif seen is not None:
            return False
    return True


def _consistent(doc: dict) -> bool:
    records = doc["records"]
    if not all(map(_record_fits, records)):
        return False
    waiting = [_key(r["binding"])[:2] for r in records if state_of(r) in _OPEN]
    seqs = [ev["seq"] for r in records for ev in r["events"]]
    sends = [r["events"][1]["send"] for r in records if len(r["events"]) > 1]
    return (ad._unique([_key(r["binding"]) for r in records]) and ad._unique(waiting) and ad._unique(seqs)
            and ad._unique(sends) and max(seqs, default=0) <= doc["seq"])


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


def _add(doc: dict, r: dict, state: str, by: str, now: int, fence: int, *, send: str | None = None,
         evidence: dict | None = None) -> None:
    """Nối một sự kiện. `seq` là số của chính lần ghi này (`_change` tăng nó); `send` giữ nguyên từ `attempted` trở đi."""
    send = send or (r["events"][-1]["send"] if r["events"] else None)
    r["events"].append({"state": state, "by": by, "at": now, "fence": fence, "seq": doc["seq"] + 1, "send": send,
                        "evidence": evidence})


# Thứ được ghi và bằng chứng duyệt của nó. Gọi TRONG hai khoá, ngay trước khi ghi: `record` và `deliver` đã kiểm từ trước nên chỉ
# trả lại; cửa giao của AB-PAR-2H kiểm lại mọi thứ ở đó. Ném thì không ghi gì.
Checked = Callable[[], tuple[delivery.Prepared, Mapping]]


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
    return _record(root, grant, entry, step, attempt, lambda: (want, approval), handoff, now)


def _record(root: Path | str, grant: ad.Grant, entry: Mapping, step: str, attempt: str, checked: Checked,
            handoff: str | None, now: int | None) -> dict:
    def edit(e, doc, now):
        want, approval = checked()
        b = _bind(e, entry, want, step, attempt, approval, handoff)
        for r in doc["records"]:
            if _key(r["binding"]) == _key(b):
                if r["binding"] != b:
                    raise DeliveryLedgerError("binding_conflict")
                return r, False
            if _key(r["binding"])[:2] == _key(b)[:2] and state_of(r) in _OPEN:
                raise DeliveryLedgerError("unresolved")
        r = {"binding": b, "events": []}
        _add(doc, r, "pending", "record", now, grant.fence)
        doc["records"].append(r)
        return r, True
    return _change(root, grant, now, edit, grows=True)


def deliver(root: Path | str, grant: ad.Grant, entry: Mapping, repo: str, step: str, attempt: str, approval: Mapping, *,
            transport: delivery.Transport, now: int | None = None) -> dict:
    """Giao lần đã `record`, đúng một lần. `attempted` bền rồi mới gọi `delivery.deliver`; lời gọi này lỗi, hay chết, sau đó
    thì chỉ còn `confirm_exit` rồi `reconcile`. `transport` của cổng đọc `send` từ sổ (`load`) trước khi sinh tiến trình, để sau
    này chứng minh được đúng tiến trình đó đã hết. Lời gọi này ném KHÔNG có nghĩa là chưa gửi: `stale_grant` là đã có chủ mới,
    `wrong_state` có thể là sổ đã bị thay trong lúc gửi; kết quả khi đó không được ghi. Đọc sổ để biết."""
    want = delivery.prepare(entry, repo, step, attempt, approval)
    return _deliver(root, grant, entry, repo, step, attempt, lambda: (want, approval), lambda _: transport, now)


def _deliver(root: Path | str, grant: ad.Grant, entry: Mapping, repo: str, step: str, attempt: str, checked: Checked,
             sender: Callable[[dict], delivery.Transport], now: int | None) -> dict:
    """`sender(lần giao vừa ghi attempted)` trả `transport` cho đúng lần gửi đó."""
    send = secrets.token_hex(16)
    want = approval = None

    def claim(e, doc, now):
        nonlocal want, approval
        want, approval = checked()
        r = _find(doc, e, repo, want.commit)
        if r["binding"] != _bind(e, entry, want, step, attempt, approval, r["binding"]["handoff"]):
            raise DeliveryLedgerError("binding_conflict")
        if state_of(r) != "pending":
            raise DeliveryLedgerError("wrong_state")
        _add(doc, r, "attempted", "claim", now, grant.fence, send=send)
        return r, True
    claimed = _change(root, grant, now, claim)
    try:
        got, by = delivery.deliver(entry, repo, step, attempt, approval, transport=sender(claimed)), "answer"
    except Exception:  # noqa: BLE001 — cả "đã thử rồi" cũng ném ở đây, nên không suy ra được là chưa gửi; chữ của lỗi bỏ
        got, by = delivery.UNKNOWN, "refused"
    state = {delivery.DELIVERED: "delivered", delivery.REJECTED: "rejected"}.get(got, "ambiguous")

    def outcome(e, doc, now):
        r = _find(doc, e, repo, want.commit)
        if not _admitted(r["binding"], e):
            raise DeliveryLedgerError("not_admitted")
        if not _allows(r["events"], by) or r["events"][-1]["send"] != send:     # chỉ khi tệp bị thay trong lúc gửi
            raise DeliveryLedgerError("wrong_state")
        _add(doc, r, state, by, now, grant.fence)
        return r, True
    return _change(root, grant, now, outcome)


def _still_claimed(root: Path | str, grant: ad.Grant, claimed: dict, now: int | None) -> None:
    """Ném nếu sổ không còn giữ nguyên vẹn lần giao `claimed` (phần gắn, mã lần gửi, fence, số thứ tự), hay `grant` đã cũ. Không đổi
    gì, và nhả cả hai khoá trước khi trả về."""
    def edit(e, doc, now):
        if claimed not in doc["records"]:
            raise DeliveryLedgerError("wrong_state")
        if not _admitted(claimed["binding"], e):
            raise DeliveryLedgerError("not_admitted")
        return claimed, False
    _change(root, grant, now, edit)


def confirm_exit(root: Path | str, grant: ad.Grant, *, repo: str, commit: str, proof: Mapping, now: int | None = None) -> dict:
    """Ghi bằng chứng (`_EXIT`) do cổng đưa rằng lần gửi này đã hết tiến trình. Lần giao thành, hay vẫn là, `ambiguous`: không gửi
    gì, không nhả gì, không kết luận gì về remote. Đã có bằng chứng rồi thì một bằng chứng đúng lần gửi chỉ trả bản đang có."""
    def edit(e, doc, now):
        r = _find(doc, e, repo, commit)
        events = r["events"]
        if not _admitted(r["binding"], e):
            raise DeliveryLedgerError("not_admitted")
        known = (state_of(r), events[-1]["by"]) == ("ambiguous", "exit")
        if not known and not _allows(events, "exit"):
            raise DeliveryLedgerError("wrong_state")
        if not cp._shape(proof, _EXIT):
            raise DeliveryLedgerError("bad_proof")
        if state_of(r) == "attempted" and grant.fence <= events[-1]["fence"]:
            raise DeliveryLedgerError("same_owner")
        if not _ends(events, proof, grant.fence):
            raise DeliveryLedgerError("proof_mismatch")
        if known:
            return r, False
        if (not max(events[-1]["at"], now - MAX_AGE) <= proof["observed_at"] <= now
                or not events[-1]["seq"] <= proof["ledger_seq"] <= doc["seq"]):
            raise DeliveryLedgerError("proof_stale")
        _add(doc, r, "ambiguous", "exit", now, grant.fence, evidence=dict(proof))
        return r, True
    return _change(root, grant, now, edit)


def reconcile(root: Path | str, grant: ad.Grant, *, repo: str, commit: str, observation: Mapping,
              now: int | None = None) -> dict:
    """Xét một lần giao đã có bằng chứng `confirm_exit` theo một quan sát remote mà chủ hiện tại bắt đầu đọc SAU khi bằng chứng
    đó đã bền. Không gửi gì, không nhả gì. Không cần dòng sổ run."""
    def edit(e, doc, now):
        r = _find(doc, e, repo, commit)
        b = r["binding"]
        if not _admitted(b, e):
            raise DeliveryLedgerError("not_admitted")
        if state_of(r) not in ("attempted", "ambiguous"):
            raise DeliveryLedgerError("wrong_state")
        last = r["events"][-1]
        if not _allows(r["events"], "observation"):
            raise DeliveryLedgerError("not_quiescent")
        if not _well_formed(observation):
            raise DeliveryLedgerError("bad_observation")
        if not _about(b, observation) or observation["send"] != last["send"]:
            raise DeliveryLedgerError("observation_mismatch")
        if (not max(last["at"], e["at"], now - MAX_AGE) <= observation["observed_at"] <= now
                or not last["seq"] <= observation["ledger_seq"] <= doc["seq"] or observation["fence"] != grant.fence):
            raise DeliveryLedgerError("observation_stale")
        state = _shows(b, observation)
        if state is None:
            raise DeliveryLedgerError("observation_unknown")
        if state == state_of(r):                        # nhánh vẫn vắng: không có gì mới để ghi
            return r, False
        _add(doc, r, state, "observation", now, grant.fence, evidence=dict(observation))
        return r, True
    return _change(root, grant, now, edit)
