"""Sổ giữ chỗ và hàng chờ nhận nhiều workflow (AB-PAR-1). Chỉ là thư viện, chạy hoàn toàn trên máy: không gọi CAO, không
đo máy, không duyệt hay tiêu lượt duyệt nào. CHƯA module nào gọi nó; gateway vẫn cho một run một lúc (`_busy_in_lock`).

<root>/admission/admission.json là nguồn sự thật duy nhất, để và khoá như checkpoint.py (flock, tệp tạm, fsync,
os.replace). Mỗi lần đọc và trước mỗi lần ghi, `_consistent` áp lại mọi luật lên cả sổ. Sổ mất, hỏng, lạ phiên bản hay
tự mâu thuẫn thì bị từ chối và giữ nguyên; chỉ `create` mở sổ mới, và nó từ chối nơi đã từng có sổ.

    queued → reserved → submitting → started → settled          settled: cả mục bị huỷ khi còn chờ
                                   ↘ uncertain ↗ ↘ settled

Luật:
- một mục là một kế hoạch (`plan_digest`), cả đời sổ chỉ một mục: gửi lại thì nhận mục cũ, kể cả khi nó đã xong;
- `admit` giữ mọi khoá và mọi tài nguyên của một mục trong đúng một lần ghi, hay không giữ gì;
- mục đã giữ chỗ chỉ nhả bằng `settle`, với `Grant` hiện tại và bằng chứng gắn đúng fence và run. Không có hạn giờ nào nhả
  chỗ; `takeover` thay chủ sau khi sập và biến `submitting` thành `uncertain`, không bao giờ nhả;
- không biết (None, vắng, cũ) thì mục đứng chờ kèm lý do. Không có trần số workflow viết cứng, không tự đổi model.

Khoá độc quyền của một mục: workspace; và với mỗi repo: ID của repo trên GitHub, tên origin, tên chính thức, đường dẫn nguồn
(trùng hay lồng nhau). Trùng MỘT khoá là đụng. ID không đổi khi repo đổi tên, nên hai bản clone mang tên cũ và tên mới vẫn
đụng nhau; ID chưa biết thì từ chối lúc xếp hàng.

Không bảo đảm: thư viện không xác thực ai. Lượt duyệt, ID repo, số đo và bằng chứng là do người gọi tin cậy đưa; ở đây chỉ
kiểm hình dạng, độ mới và việc chúng khớp nhau. Hợp đồng chuẩn hoá: `docs/architecture.md`, AB-PAR-1.

Chữ của `AdmissionError` là câu tiếng Anh cố định, không mang đường dẫn hay nội dung; `code` để người gọi rẽ nhánh.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from agent_bridge import checkpoint as cp       # chỉ dùng phép để tệp an toàn và phép kiểm hình dạng

VERSION = 1
# ponytail: mục đã xong nằm lại để chặn gửi trùng, nên trần này chặn tổng lịch sử (vài nghìn kế hoạch), không chặn số run
# cùng lúc; tới gần trần thì thêm phép chuyển mục cũ sang tệp lưu.
LEDGER_MAX = 16_000_000         # byte
GROWTH = 3_000                  # byte một mục còn lớn thêm tới khi xong: `enqueue` chừa sẵn, để settle luôn ghi được
MAX_AGE = 30                    # giây: số đo cũ hơn là không biết
MAX_PASSES = 8                  # số lần mục trẻ hơn được vượt một mục đang thiếu chỗ, trước khi chỗ được để dành cho nó
SOURCES = ("telegram", "terminal")      # hai đường duyệt hiện có của chủ sở hữu (`approved_via`)
_DIRNAME, _FILE = "admission", "admission.json"
_HOLDING = ("reserved", "submitting", "uncertain", "started")

_MESSAGES = {
    "invalid": "a name, digest, number, time or field is not valid",
    "missing": "there is no admission ledger here",
    "exists": "there already is an admission ledger here; it was left as it is",
    "lost": "an admission ledger was here and its file is gone; runs may still be active, so none was created",
    "malformed": "the admission ledger is not valid; it was left as it is",
    "unknown_version": "the admission ledger has a version this code does not know",
    "too_large": "the admission ledger is, or would be, over its size limit; nothing was written",
    "unsafe_path": "the ledger directory or a file in it is missing, a link, not a plain file, not private to this "
                   "user, or inside a git checkout",
    "io": "reading or writing the ledger failed; it is the old or the new one, never a mix: load it before going on",
    "identity_unresolved": "a repository has no resolved stable identity; nothing was queued",
    "path_changed": "a repository source is not an existing real directory path",
    "overlap": "two repositories of this plan are the same one or lie inside each other",
    "plan_conflict": "this plan digest is already in the ledger with other content",
    "approval_mismatch": "the approval is for another plan",
    "approval_expired": "the approval is not valid at this time",
    "approval_used": "the approval already belongs to another plan",
    "unknown_plan": "the ledger has no such plan",
    "wrong_state": "the plan is not in a state that allows this",
    "stale_grant": "the token or fence is not the current one for this plan",
    "bad_snapshot": "the capacity snapshot is not valid or not about this ledger",
    "snapshot_stale": "the observation is too old, from the future, or older than the last change it must follow",
    "identity_unknown": "the repository identity could not be observed",
    "identity_changed": "the repository identity is not the one in the plan",
    "base_unknown": "the base commit could not be observed",
    "base_changed": "the base commit is not the one in the plan; a new plan is needed",
    "run_reused": "this run id already belongs to another plan",
    "bad_evidence": "the evidence is not valid, not for this run and fence, or does not prove this step",
    "settle_conflict": "the plan was already settled with other evidence",
}


class AdmissionError(Exception):
    def __init__(self, code: str):
        super().__init__(_MESSAGES[code])
        self.code = code


@dataclass(frozen=True)
class Ledger:
    doc: dict
    changed: bool = False           # False: chỉ đọc, hay lời gọi trùng y hệt một lần đã ghi

    @property
    def seq(self) -> int:
        """Đọc số này TRƯỚC khi đo máy, rồi đưa vào `ledger_seq` của bản chụp."""
        return self.doc["seq"]

    def entry(self, plan: str) -> dict:
        return _find(self.doc, plan)


@dataclass(frozen=True)
class Grant:
    """Quyền làm bước kế tiếp của một mục đang giữ chỗ. Sổ chỉ giữ băm của token; mất token thì `takeover`."""
    plan_digest: str
    fence: int
    token: str = field(repr=False)


@dataclass(frozen=True)
class Admission:
    ledger: Ledger
    grants: list[Grant]
    blocked: dict[str, list[dict]]  # plan_digest → [{"code", "resource"}], theo thứ tự hàng chờ


# --- hình dạng ------------------------------------------------------------------------------------------------------

_name, _label, _hash, _shape, _maybe = cp._name, cp._label, cp._hash, cp._shape, cp._maybe
_plan = cp._text(re.compile(r"plan-v2:[0-9a-f]{64}"))           # `plan_id` của CAO, như gateway.PLAN
_hex64 = cp._text(re.compile(r"[0-9a-f]{64}"))
# chữ thường, không `.git`: GitHub không phân biệt hoa thường. Chưa chuẩn hoá thì từ chối, không tự sửa hộ
_repo_name = cp._text(re.compile(r"[a-z0-9][a-z0-9-]*/(?!\.{1,2}$)(?![a-z0-9._-]*\.git$)[a-z0-9._-]{1,100}"))


def _amount(low: int):
    return lambda v: type(v) is int and low <= v < 2**63        # hữu hạn: không float, không bool


def _one_of(*values):
    return lambda v: isinstance(v, str) and v in values


def _rec(spec: dict):
    return lambda v: _shape(v, spec)


def _list(check, low: int = 0):
    return lambda v: isinstance(v, list) and len(v) >= low and all(check(x) for x in v)


def _map(key, value, low: int = 0):
    return lambda v: isinstance(v, dict) and len(v) >= low and all(key(k) and value(x) for k, x in v.items())


_time, _some, _any = _amount(0), _amount(1), _amount(0)
_HOST = ("cpu_millis", "memory_bytes", "processes")
_UPSTREAM = {"host": _one_of("github.com"), "repository_id": _some, "origin": _repo_name, "canonical": _repo_name,
             "source": _name, "digest": _hash, "verified_at": _time}
_REPO = {"path": cp._is_path, "base": cp._text(cp._HEX40), "upstream": _rec(_UPSTREAM)}
_SESSION = {"role": _name, "provider": _name, "account": _name, "model": _label, "effort": _label, "quota_units": _some}
_DISK = {"bytes": _some, "inodes": _some, "reserve_bytes": _any, "reserve_inodes": _any}
_SPEC = {"plan_digest": _plan, "workspace": _name, "backend": _name, "repos": _list(_rec(_REPO), 1),
         "sessions": _list(_rec(_SESSION), 1),
         "demand": _rec({**dict.fromkeys(_HOST, _some), "disks": _map(_name, _rec(_DISK), 1)})}
_APPROVAL = {"approval_id": _name, "source": _one_of(*SOURCES), "plan_digest": _plan, "approved_at": _time,
             "expires_at": _time}
_EVIDENCE = {"kind": _name, "run_id": _maybe(_name), "fence": _some, "source": _name, "digest": _hash,
             "observed_at": _time}
_FINISHED = _EVIDENCE | {"kind": _one_of("finished"), "run_state": _one_of("completed", "failed", "cancelled"),
                         "processes": _one_of("gone")}
# bằng chứng nào nhả được mục ở trạng thái nào. `absent` không nhả `submitting`: lời nộp có thể còn đang bay
_RELEASES = {"reserved": ("not_submitted",), "submitting": ("rejected",), "uncertain": ("rejected", "absent"),
             "started": ("finished",)}
_ENTRY = {
    "spec": _rec(_SPEC), "spec_digest": _hash, "approval": _rec(_APPROVAL),
    "state": _one_of("queued", *_HOLDING, "settled"), "at": _time, "passed": _any, "fence": _maybe(_some),
    "token_digest": _maybe(_hash), "run_id": _maybe(_name), "accepted": _maybe(_rec(_EVIDENCE)),
    "settled": _maybe(_rec({"from": _one_of("queued", *_HOLDING),
                            "evidence": _maybe(lambda v: _shape(v, _FINISHED) or _shape(v, _EVIDENCE))}))}
_DOC = {"version": lambda v: type(v) is int and v == VERSION, "seq": _some, "fence": _any, "released_seq": _any,
        "entries": _list(_rec(_ENTRY))}

_OBSERVED = {"taken_at": _time, "repos": _map(cp._is_path, _rec({
    "repository_id": _maybe(_some), "origin": _maybe(_repo_name), "base": _maybe(cp._text(cp._HEX40))}))}
_ready = _maybe(lambda v: type(v) is bool)
_SNAPSHOT = _OBSERVED | {
    "ledger_seq": _some, "host": _rec(dict.fromkeys(_HOST, _maybe(_any))),
    "disks": _map(_name, _rec({"bytes": _maybe(_any), "inodes": _maybe(_any)})),
    "backends": _map(_name, _rec({"ready": _ready, "drive_limit": _maybe(_any), "other_active": _maybe(_any)})),
    "providers": _map(lambda k: isinstance(k, str) and k.count("/") == 1 and all(map(_name, k.split("/"))), _rec({
        "ready": _ready, "quota_units": _maybe(_any), "models": _maybe(_map(_label, _list(_label)))}))}


# --- khoá và tài nguyên của một mục ---------------------------------------------------------------------------------

def _repo_keys(repo: dict) -> set[str]:
    up = repo["upstream"]
    return {f"repo-id:{up['host']}/{up['repository_id']}", f"repo:{up['host']}/{up['origin']}",
            f"repo:{up['host']}/{up['canonical']}", f"path:{repo['path']}"}


def _keys(spec: dict) -> set[str]:
    return {f"workspace:{spec['workspace']}"}.union(*map(_repo_keys, spec["repos"]))


def _clash(mine: set[str], other: set[str]) -> str | None:
    """Khoá của `mine` đụng `other`: trùng, hay hai đường dẫn nằm trong nhau."""
    if same := mine & other:
        return min(same)
    theirs = [k.removeprefix("path:") for k in other if k.startswith("path:")]
    for k in sorted(k for k in mine if k.startswith("path:")):
        p = Path(k.removeprefix("path:"))
        if any(p.is_relative_to(q) or Path(q).is_relative_to(p) for q in theirs):
            return k
    return None


def _overlaps(spec: dict) -> bool:
    sets = [_repo_keys(r) for r in spec["repos"]]
    return any(_clash(a, b) for i, a in enumerate(sets) for b in sets[:i])


def _demand(spec: dict) -> Counter:
    need = Counter({f"host:{k}": spec["demand"][k] for k in _HOST} | {f"backend:{spec['backend']}:drives": 1, "cap": 1})
    for fs, d in spec["demand"]["disks"].items():
        need |= Counter({f"disk:{fs}:bytes": d["bytes"], f"disk:{fs}:inodes": d["inodes"]})
    for s in spec["sessions"]:
        need[f"provider:{s['provider']}/{s['account']}:quota"] += s["quota_units"]
    return need


def _reserve(spec: dict) -> Counter:
    return Counter({f"disk:{fs}:{k}": d[f"reserve_{k}"] for fs, d in spec["demand"]["disks"].items()
                    for k in ("bytes", "inodes")})


def _measured(snap: dict, max_active: int | None) -> dict[str, int | None]:
    """Số đo theo cùng khoá với `_demand`. Khoá vắng hay None là không biết."""
    out = {f"host:{k}": v for k, v in snap["host"].items()}
    out |= {f"disk:{fs}:{k}": v for fs, d in snap["disks"].items() for k, v in d.items()}
    for name, b in snap["backends"].items():
        known = b["drive_limit"] is not None and b["other_active"] is not None
        out[f"backend:{name}:drives"] = b["drive_limit"] - b["other_active"] if known else None
    out |= {f"provider:{k}:quota": p["quota_units"] for k, p in snap["providers"].items()}
    return out | {"cap": 2**63 if max_active is None else max_active}


def _real(path: str) -> bool:
    try:
        return os.path.realpath(path, strict=True) == path and os.path.isdir(path)
    except (OSError, ValueError):
        return False


def _why(code: str, resource: str = "") -> dict:
    return {"code": code, "resource": resource}


def _approval_valid(approval: dict, now: int) -> bool:
    return approval["approved_at"] <= now < approval["expires_at"]


def _revalidate(e: dict, seen: dict, now: int) -> list[dict]:
    """Lý do mục không còn là thứ đã duyệt: lượt duyệt, đường dẫn, ID repo, commit nền."""
    out = [] if _approval_valid(e["approval"], now) else [_why("approval_expired", e["approval"]["approval_id"])]
    for r in e["spec"]["repos"]:
        path, got = r["path"], seen["repos"].get(r["path"]) or dict.fromkeys(("repository_id", "origin", "base"))
        if not _real(path):
            out.append(_why("path_changed", path))
        if got["repository_id"] is None or got["origin"] is None:
            out.append(_why("identity_unknown", path))
        elif (got["repository_id"], got["origin"]) != (r["upstream"]["repository_id"], r["upstream"]["origin"]):
            out.append(_why("identity_changed", path))
        if got["base"] is None:
            out.append(_why("base_unknown", path))
        elif got["base"] != r["base"]:
            out.append(_why("base_changed", path))
    return out


def _readiness(spec: dict, snap: dict) -> list[dict]:
    out, b = [], snap["backends"].get(spec["backend"])
    if b is None or b["ready"] is not True:
        out.append(_why("backend_unready" if b and b["ready"] is False else "backend_unknown", spec["backend"]))
    for s in spec["sessions"]:
        who = f"{s['provider']}/{s['account']}"
        p = snap["providers"].get(who)
        if p is None or p["ready"] is not True:
            why = _why("provider_unready" if p and p["ready"] is False else "provider_unknown", who)
        elif p["models"] is None:
            why = _why("provider_unknown", who)
        elif s["effort"] not in p["models"].get(s["model"], []):    # không bao giờ thay bằng model hay mức khác
            why = _why("model_unavailable", f"{who}:{s['model']}@{s['effort']}")
        else:
            continue
        if why not in out:
            out.append(why)
    return out


# --- luật của cả sổ -------------------------------------------------------------------------------------------------

def _entry_fits(e: dict, doc: dict) -> bool:
    state, settled, ev = e["state"], e["settled"], (e["settled"] or {}).get("evidence")
    at = settled["from"] if settled else state      # trạng thái giữ chỗ cuối cùng
    return (e["spec_digest"] == cp.digest(cp._dump(e["spec"])) and not _overlaps(e["spec"])
            and e["approval"]["plan_digest"] == e["spec"]["plan_digest"]
            and (state == "settled") == (settled is not None)
            and (e["fence"] is not None) == (e["token_digest"] is not None) == (at != "queued")
            and (e["fence"] or 0) <= doc["fence"]
            and (e["run_id"] is not None) == (at in ("submitting", "uncertain", "started"))
            and (e["accepted"] is not None) == (at == "started")
            and (e["accepted"] is None or (e["accepted"]["kind"] == "accepted" and e["accepted"]["fence"] <= e["fence"]
                                           and e["accepted"]["run_id"] == e["run_id"]))
            and (settled is None or (ev is None if at == "queued" else ev is not None and _proves(e, ev, at))))


def _proves(e: dict, ev: dict, state: str) -> bool:
    return (_shape(ev, _FINISHED if state == "started" else _EVIDENCE) and ev["kind"] in _RELEASES[state]
            and ev["fence"] == e["fence"] and ev["run_id"] == e["run_id"])


def _unique(values: list) -> bool:
    values = [v for v in values if v is not None]
    return len(set(values)) == len(values)


def _consistent(doc: dict) -> bool:
    entries = doc["entries"]
    held = [_keys(e["spec"]) for e in entries if e["state"] in _HOLDING]
    return (all(_entry_fits(e, doc) for e in entries) and doc["released_seq"] <= doc["seq"]
            and _unique([e["spec"]["plan_digest"] for e in entries]) and _unique([e["run_id"] for e in entries])
            and _unique([e["approval"]["approval_id"] for e in entries]) and _unique([e["fence"] for e in entries])
            and not any(_clash(a, b) for i, a in enumerate(held) for b in held[:i]))


# --- tệp ------------------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def _dir(root: Path | str, **how) -> Iterator[int]:
    try:
        with cp._chain_dir(root, _DIRNAME, **how) as fd:
            yield fd
    except cp.CheckpointError as e:
        raise AdmissionError(e.code) from None          # missing, unsafe_path, io


def _bytes(doc: dict) -> bytes:
    return cp._dump(doc | {"checksum": cp.digest(cp._dump(doc))})


def _parse(raw: bytes) -> dict:
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        raise AdmissionError("malformed") from None
    if not isinstance(doc, dict):
        raise AdmissionError("malformed")
    if not _DOC["version"](doc.get("version")):
        raise AdmissionError("unknown_version")
    doc.pop("checksum", None)
    # dựng lại từng byte: bắt tệp sửa tay, khoá lặp, NaN và mọi cách viết khác
    if not _shape(doc, _DOC) or _bytes(doc) != raw or not _consistent(doc):
        raise AdmissionError("malformed")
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
        raise AdmissionError("too_large")
    return _parse(raw)


def _save(dir_fd: int, doc: dict, limit: int = LEDGER_MAX) -> Ledger:
    raw = _bytes(doc)
    if len(raw) > limit:
        raise AdmissionError("too_large")
    _parse(raw)                                         # không bao giờ ghi thứ mà lần đọc sau từ chối
    cp._replace(dir_fd, _FILE, raw)
    return Ledger(doc, True)


def _change(root: Path | str, now: int | None, edit: Callable[[dict, int], bool], *, grows: bool = False) -> Ledger:
    """Đọc, sửa, ghi dưới khoá. `edit` sửa doc và trả True, trả False khi không có gì để ghi, hay ném. Giờ được đọc trong
    khoá: chờ khoá lâu không làm một lượt duyệt đã hết hạn thành còn hạn."""
    with _dir(root) as fd:
        doc = _read(fd)
        now = int(time.time()) if now is None else now
        if not _time(now):
            raise AdmissionError("invalid")
        if not edit(doc, now):
            os.fsync(fd)        # lần trước có thể đã hỏng đúng ở fsync thư mục: đừng báo xong khi chưa bền
            return Ledger(doc)
        doc["seq"] += 1
        still_open = sum(e["state"] != "settled" for e in doc["entries"])
        return _save(fd, doc, LEDGER_MAX - GROWTH * still_open if grows else LEDGER_MAX)


def _find(doc: dict, plan: object) -> dict:
    for e in doc["entries"]:
        if e["spec"]["plan_digest"] == plan:
            return e
    raise AdmissionError("unknown_plan")


def _held(doc: dict, grant: Grant) -> dict:
    e = _find(doc, grant.plan_digest)
    if e["fence"] is None or (grant.fence, cp.digest(grant.token.encode())) != (e["fence"], e["token_digest"]):
        raise AdmissionError("stale_grant")
    return e


def _hand_over(doc: dict, e: dict, now: int) -> Grant:
    """Chủ mới của mục: fence chỉ tăng trên cả sổ, token cũ hết tác dụng."""
    grant = Grant(e["spec"]["plan_digest"], doc["fence"] + 1, secrets.token_hex(32))
    doc["fence"] = grant.fence
    e.update(fence=grant.fence, token_digest=cp.digest(grant.token.encode()), at=now)
    return grant


def _proof(e: dict, evidence: object, now: int) -> dict:
    """Bằng chứng đúng khuôn, của đúng run và fence, quan sát sau bước gần nhất của mục."""
    if (not (_shape(evidence, _EVIDENCE) or _shape(evidence, _FINISHED)) or evidence["fence"] != e["fence"]
            or evidence["run_id"] != e["run_id"] or not e["at"] <= evidence["observed_at"] <= now):
        raise AdmissionError("bad_evidence")
    return evidence


# --- API ------------------------------------------------------------------------------------------------------------

def create(root: Path | str) -> Ledger:
    """Mở sổ trống. Chỉ người vận hành gọi, khi biết chắc không run nào đang chạy: nơi đã từng có sổ mà tệp không còn thì
    từ chối (`lost`), vì sổ trống sẽ quên mọi chỗ đang giữ."""
    used = os.path.lexists(Path(root) / _DIRNAME / cp._LOCK)
    with _dir(root, create=True) as fd:
        if cp._exists(_FILE, fd):
            raise AdmissionError("exists")
        if used:
            raise AdmissionError("lost")
        return _save(fd, {"version": VERSION, "seq": 1, "fence": 0, "released_seq": 0, "entries": []})


def load(root: Path | str) -> Ledger:
    """Đọc và kiểm sổ, không khoá và không ghi gì."""
    with _dir(root, lock=False) as fd:
        return Ledger(_read(fd))


def _unresolved(spec: object) -> bool:
    """Có repo mà người gọi chưa biết ID: mã lỗi riêng, để người gọi biết phải đi phân giải chứ không phải sửa khuôn."""
    repos = spec.get("repos") if isinstance(spec, dict) else None
    ups = [r.get("upstream") for r in repos if isinstance(r, dict)] if isinstance(repos, list) else []
    return any(up is None or (isinstance(up, dict) and up.get("repository_id") is None) for up in ups)


def enqueue(root: Path | str, spec: dict, approval: dict, *, now: int | None = None) -> Ledger:
    """Xếp một kế hoạch ĐÃ được chủ sở hữu duyệt vào cuối hàng. Kế hoạch đã có trong sổ thì trả mục cũ, không ghi."""
    if _unresolved(spec):
        raise AdmissionError("identity_unresolved")
    if not _shape(spec, _SPEC) or not _shape(approval, _APPROVAL):
        raise AdmissionError("invalid")
    if _overlaps(spec):
        raise AdmissionError("overlap")
    spec, approval = json.loads(json.dumps([spec, approval]))       # bản riêng: người gọi sửa dict của mình không tới sổ

    def edit(doc, now):
        mine = cp.digest(cp._dump(spec))
        for e in doc["entries"]:
            if e["spec"]["plan_digest"] == spec["plan_digest"]:
                if e["spec_digest"] != mine:
                    raise AdmissionError("plan_conflict")
                return False
        _check_approval(doc, spec["plan_digest"], approval, now)
        if any(r["upstream"]["verified_at"] > now for r in spec["repos"]):
            raise AdmissionError("invalid")
        if not all(_real(r["path"]) for r in spec["repos"]):
            raise AdmissionError("path_changed")
        doc["entries"].append({"spec": spec, "spec_digest": mine, "approval": approval, "state": "queued", "at": now,
                               "passed": 0, "fence": None, "token_digest": None, "run_id": None, "accepted": None,
                               "settled": None})
        return True
    return _change(root, now, edit, grows=True)


def _check_approval(doc: dict, plan: str, approval: dict, now: int) -> None:
    if approval["plan_digest"] != plan:
        raise AdmissionError("approval_mismatch")
    if not _approval_valid(approval, now):
        raise AdmissionError("approval_expired")
    if any(e["approval"]["approval_id"] == approval["approval_id"] and e["spec"]["plan_digest"] != plan
           for e in doc["entries"]):
        raise AdmissionError("approval_used")


def renew(root: Path | str, plan: str, approval: dict, *, now: int | None = None) -> Ledger:
    """Thay lượt duyệt của đúng kế hoạch đó khi nó chưa nộp. Giữ nguyên chỗ trong hàng. Commit nền đổi thì không cứu được
    bằng cách này: đó là kế hoạch mới."""
    if not _shape(approval, _APPROVAL):
        raise AdmissionError("invalid")

    def edit(doc, now):
        e = _find(doc, plan)
        if e["approval"] == approval:
            return False
        if e["state"] not in ("queued", "reserved"):
            raise AdmissionError("wrong_state")
        _check_approval(doc, plan, approval, now)
        e["approval"] = dict(approval)
        return True
    return _change(root, now, edit)


def cancel(root: Path | str, plan: str, *, now: int | None = None) -> Ledger:
    """Huỷ đúng một mục còn đang chờ. Mục đã giữ chỗ thì không: chỉ `settle` nhả được."""
    def edit(doc, now):
        e = _find(doc, plan)
        if e["settled"] and e["settled"]["from"] == "queued":
            return False
        if e["state"] != "queued":
            raise AdmissionError("wrong_state")
        e.update(state="settled", at=now, settled={"from": "queued", "evidence": None})
        return True
    return _change(root, now, edit)


def _fresh(seen: dict, now: int, max_age: int) -> bool:
    return 0 <= now - seen["taken_at"] <= max_age


def admit(root: Path | str, snapshot: dict, *, max_active: int | None = None, max_age: int = MAX_AGE,
          max_passes: int = MAX_PASSES, now: int | None = None) -> Admission:
    """Duyệt hàng chờ một lượt theo thứ tự vào, giữ chỗ cho mọi mục vừa, tất cả trong một lần ghi. Mục không được nhận có
    lý do trong `blocked`. `max_active`: trần tuỳ chọn của người vận hành, mặc định không có.

    Chỗ trống = số đo − toàn bộ nhu cầu của mọi mục đang giữ chỗ − phần chừa. Số đo đã gồm phần các mục đó đang dùng, nên
    phép này có thể nhận ít hơn mức máy chịu được, không bao giờ nhiều hơn.

    Mục đang chờ khoá hay chờ chỗ vẫn giữ phần ưu tiên trên khoá của nó: mục trẻ hơn đụng khoá đó phải đợi sau. Mục không
    đụng gì thì vượt được, tới `max_passes` lần nếu cùng cần thứ mà mục cũ đang thiếu; sau đó chỗ được để dành cho mục cũ.
    Mục mà chờ run khác xong cũng chưa chạy được (hết hạn duyệt, nền đổi, không biết, lớn hơn cả máy, hay vướng một mục
    `uncertain`, thứ có thể đứng đó rất lâu) không giữ ưu tiên gì."""
    if not _shape(snapshot, _SNAPSHOT):
        raise AdmissionError("bad_snapshot")
    if not _maybe(_some)(max_active) or not _any(max_age) or not _any(max_passes):
        raise AdmissionError("invalid")
    grants: list[Grant] = []
    blocked: dict[str, list[dict]] = {}

    def edit(doc, now):
        queued = [e for e in doc["entries"] if e["state"] == "queued"]
        if snapshot["ledger_seq"] > doc["seq"]:
            raise AdmissionError("bad_snapshot")
        # đo trước lần nhả gần nhất thì chỗ của run vừa xong có thể bị tính hai lần
        if not _fresh(snapshot, now, max_age) or snapshot["ledger_seq"] < doc["released_seq"]:
            blocked.update({e["spec"]["plan_digest"]: [_why("snapshot_stale")] for e in queued})
            return False
        measured = _measured(snapshot, max_active)
        holding = [e for e in doc["entries"] if e["state"] in _HOLDING]
        # returning: phần đang giữ sẽ được trả khi run xong. unsure: phần của mục `uncertain`, không hứa gì
        returning, unsure, floor = Counter(), Counter(), Counter()
        for h in holding:
            (unsure if h["state"] == "uncertain" else returning).update(_demand(h["spec"]))
            floor |= _reserve(h["spec"])
        aside = Counter()                                       # để dành cho mục cũ đã bị vượt đủ số lần
        locks = [(_keys(h["spec"]), h["state"] == "uncertain") for h in holding]
        claims: list[set[str]] = []                             # khoá của mục cũ hơn đang chờ
        waiting: list[tuple[dict, set[str]]] = []               # mục cũ chỉ thiếu chỗ, và thứ nó thiếu
        changed = False

        for e in queued:
            spec = e["spec"]
            plan, keys, need, keep = spec["plan_digest"], _keys(spec), _demand(spec), floor | _reserve(spec)
            left = {k: None if (m := measured.get(k)) is None else m - keep[k] - need[k] for k in need}
            # không vừa, kể cả khi mọi run đang giữ chỗ xong và trả lại hết phần của nó
            never = {k for k, v in left.items() if v is not None and v + returning[k] - unsure[k] < 0}
            stuck = (_revalidate(e, snapshot, now) + _readiness(spec, snapshot)
                     + [_why("capacity_unknown", k) for k in sorted(left) if left[k] is None]
                     + [_why("exceeds_capacity" if left[k] + returning[k] < 0 else "held_uncertain", k)
                        for k in sorted(never)]
                     + [_why("held_uncertain", k) for other, lost in locks if lost and (k := _clash(keys, other))])
            left = {k: v if v is None else v - returning[k] - unsure[k] for k, v in left.items()}
            short = {k for k, v in left.items() if v is not None and k not in never and v - aside[k] < 0}
            waits = [_why("locked", k) for other, lost in locks if not lost and (k := _clash(keys, other))]
            waits += [_why("behind_older", k) for other in claims if (k := _clash(keys, other))]
            lacks = [_why("short" if left[k] < 0 else "kept_for_older", k) for k in sorted(short)]
            if stuck or waits or lacks:
                blocked[plan] = stuck + waits + lacks
                if never and e["passed"]:
                    e["passed"], changed = 0, True
                if stuck:
                    continue
                claims.append(keys)
                if not waits:
                    waiting.append((e, short))
                    if e["passed"] >= max_passes:
                        aside += need
                        floor = keep
                continue
            grants.append(_hand_over(doc, e, now))
            e.update(state="reserved")
            locks.append((keys, False))
            returning += need
            floor = keep
            for older, lacking in waiting:
                if lacking & need.keys():
                    older["passed"] += 1
                    if older["passed"] == max_passes:       # đủ ngay giữa lượt này: từ đây để dành
                        aside += _demand(older["spec"])
                        floor |= _reserve(older["spec"])
            changed = True
        return changed
    return Admission(_change(root, now, edit), grants, blocked)


def takeover(root: Path | str, plan: str, *, expect_fence: int, now: int | None = None) -> Grant:
    """Chủ mới cho một mục đang giữ chỗ, sau khi chủ cũ sập hay mất token. Không nhả gì: `submitting` thành `uncertain`, vì
    không ai biết lời nộp đã tới backend chưa."""
    out = []

    def edit(doc, now):
        e = _find(doc, plan)
        if e["state"] not in _HOLDING:
            raise AdmissionError("wrong_state")
        if type(expect_fence) is not int or e["fence"] != expect_fence:
            raise AdmissionError("stale_grant")
        out.append(_hand_over(doc, e, now))
        if e["state"] == "submitting":
            e["state"] = "uncertain"
        return True
    _change(root, now, edit)
    return out[0]


def begin_submit(root: Path | str, grant: Grant, *, run_id: str, observed: dict, max_age: int = MAX_AGE,
                 now: int | None = None) -> Ledger:
    """Ghi bền rằng run sắp được nộp, TRƯỚC khi nộp, sau khi kiểm lại lượt duyệt, ID repo và commit nền trên một lần quan
    sát mới hơn lúc giữ chỗ. Chỉ thành công một lần; lời gọi này lỗi thì không được nộp."""
    if not _name(run_id) or not _shape(observed, _OBSERVED):
        raise AdmissionError("invalid")

    def edit(doc, now):
        e = _held(doc, grant)
        if e["state"] != "reserved":
            raise AdmissionError("wrong_state")
        if not _fresh(observed, now, max_age) or observed["taken_at"] < e["at"]:
            raise AdmissionError("snapshot_stale")
        if why := _revalidate(e, observed, now):
            raise AdmissionError(why[0]["code"])
        if any(o["run_id"] == run_id for o in doc["entries"]):
            raise AdmissionError("run_reused")
        e.update(state="submitting", run_id=run_id, at=now)
        return True
    return _change(root, now, edit)


def mark_uncertain(root: Path | str, grant: Grant, *, now: int | None = None) -> Ledger:
    """Lời nộp không có câu trả lời rõ (hết giờ, 5xx, mất kết nối): giữ nguyên mọi chỗ tới khi có bằng chứng."""
    def edit(doc, now):
        e = _held(doc, grant)
        if e["state"] == "uncertain":
            return False
        if e["state"] != "submitting":
            raise AdmissionError("wrong_state")
        e.update(state="uncertain", at=now)
        return True
    return _change(root, now, edit)


def mark_started(root: Path | str, grant: Grant, evidence: dict, *, now: int | None = None) -> Ledger:
    """Backend xác nhận đã nhận đúng `run_id` (bằng chứng `accepted`)."""
    def edit(doc, now):
        e = _held(doc, grant)
        if e["state"] == "started" and e["accepted"] == evidence:
            return False
        if e["state"] not in ("submitting", "uncertain"):
            raise AdmissionError("wrong_state")
        if _proof(e, evidence, now)["kind"] != "accepted":
            raise AdmissionError("bad_evidence")
        e.update(state="started", accepted=dict(evidence), at=now)
        return True
    return _change(root, now, edit)


def settle(root: Path | str, grant: Grant, evidence: dict, *, now: int | None = None) -> Ledger:
    """Đường DUY NHẤT nhả chỗ. Bằng chứng theo trạng thái: `reserved` cần `not_submitted`; `submitting` cần `rejected` (câu
    từ chối của đúng lời nộp đó); `uncertain` thêm `absent` (backend khẳng định không có và sẽ không có run này);
    `started` cần `finished`: run đã kết thúc VÀ mọi tiến trình của nó đã hết."""
    def edit(doc, now):
        e = _held(doc, grant)
        if e["state"] == "settled":
            if e["settled"]["evidence"] != evidence:
                raise AdmissionError("settle_conflict")
            return False
        if not _proves(e, _proof(e, evidence, now), e["state"]):
            raise AdmissionError("bad_evidence")
        e.update(state="settled", settled={"from": e["state"], "evidence": dict(evidence)}, at=now)
        doc["released_seq"] = doc["seq"] + 1
        return True
    return _change(root, now, edit)
