"""Checkpoint bền vững của một chuỗi bước (AB-2A): bước nào đã xong, bước nào đang dở, worktree lúc đó ra sao. Chỉ là
thư viện, chạy hoàn toàn trên máy, không gọi CAO. Người gọi duy nhất là `advisory.py` (AB-QA2A, cổng của run `host`).

Dưới thư mục `root` riêng do người gọi đưa (ngoài mọi checkout), mỗi chuỗi một thư mục:

    <root>/<chain>/ledger.json   sổ, nguồn sự thật duy nhất; chỉ thay bằng os.replace, có fsync tệp và thư mục
    <root>/<chain>/.lock         khoá flock của mọi lần đọc rồi ghi
    <root>/<chain>/HANDOFF.md    bản cho người và agent đọc, dựng từ sổ; không bao giờ được đọc lại

Luật (`_admit`; `_replay` áp lại đúng các luật đó lên cả sổ mỗi lần đọc và trước mỗi lần ghi):
- các bước chạy theo thứ tự đã duyệt, mỗi lúc một attempt; bước đã xong không bao giờ bắt đầu lại, dù run, provider hay
  model nào hỏi;
- mỗi lần ghi tăng `seq`; mỗi lần `interrupt` tăng `generation`, và chủ cũ (`Owner`) không ghi được gì nữa;
- một bước chỉ bắt đầu khi worktree đúng như lần ghi sổ gần nhất. Bước `write` bị ngắt chỉ đi tiếp từ phần đang dở, với
  một sự chấp thuận gắn đúng attempt, kế hoạch và vân tay phần dở đó; không bao giờ tự quay về `before`.

Không bảo đảm: thư viện không biết tiến trình cũ đã dừng thật chưa (người gọi đưa bằng chứng, ở đây chỉ kiểm hình dạng
và việc nó gắn đúng attempt), không biết ai thật sự chấp thuận, và vân tay là băm chứ không phải bản sao: phần dở chỉ
nằm trong worktree, nơi module này không bao giờ ghi. Tệp bị .gitignore và tác động ngoài worktree không được theo dõi.

Chữ của `CheckpointError` là câu tiếng Anh cố định, không mang đường dẫn hay nội dung; `code` để người gọi rẽ nhánh.
"""
from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import json
import os
import re
import stat
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from agent_bridge import ledger as commands      # chỉ dùng phép che chữ của sổ lệnh
from agent_bridge import rundir
from agent_bridge.redact import redact

VERSION = 1
LEDGER_MAX = 4_000_000          # byte
SCOPE_MAX = 2000                # ký tự phạm vi giữ lại sau khi che
ENTRIES_MAX = 200_000           # mục trong một worktree
BYTES_MAX = 4 << 30             # byte tệp đọc cho một lần chụp
DEPTH_MAX = 200                 # tầng thư mục (mỗi tầng giữ một fd)
_LEDGER, _LOCK, _HANDOFF = "ledger.json", ".lock", "HANDOFF.md"

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")              # như gateway.NAME
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+\[\]-]{0,99}")     # tên model, phiên bản: `llama3:8b`, `x[1m]`
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_HEX40 = re.compile(r"[0-9a-f]{40}")


class CheckpointError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Owner:
    """Quyền ghi kết quả của một attempt, do `begin` trả. Không phải bí mật: nó chặn chủ cũ, không chặn kẻ giả mạo."""
    attempt_id: str
    seq: int
    generation: int


@dataclass(frozen=True)
class Checkpoint:
    doc: dict
    ledger_hash: str
    handoff_fresh: bool | None = None       # None: lời gọi này không ghi HANDOFF.md; False: ghi hỏng, gọi regenerate
    owner: Owner | None = None

    @property
    def seq(self) -> int:
        return self.doc["seq"]

    @property
    def generation(self) -> int:
        return self.doc["generation"]


def digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _dump(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=1) + "\n").encode()


# --- vân tay worktree -----------------------------------------------------------------------------------------------

class _Unknown(Exception):
    """Worktree có phần không đọc được hay không biểu diễn được; args[0] là lý do, một từ cố định."""


# trong thư mục git của worktree: một phép git dở dang, hay một khoá còn lại sau khi git bị giết
_BUSY = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG", "rebase-merge", "rebase-apply", "sequencer")
_LOCKS = ("index.lock", "HEAD.lock")


@dataclass
class _Tree:
    tracked: dict[bytes, tuple[bytes, bytes]]       # đường dẫn → (mode, oid) trong index
    ignored: set[bytes]                             # thư mục có "/" ở cuối
    dirty: set[bytes]
    hash: "hashlib._Hash" = field(default_factory=hashlib.sha256)
    seen: set[bytes] = field(default_factory=set)
    entries: int = 0
    bytes: int = 0

    def add(self, *parts: bytes) -> None:
        for p in parts:
            self.hash.update(b"%d:" % len(p) + p)   # có độ dài: hai dãy khác nhau không bao giờ thành cùng byte


def fingerprint(path: Path | str) -> dict:
    """Vân tay chỉ đọc của một worktree git: {"state": "known", "digest", "head", "dirty"} hay {"state": "unknown",
    "reason"}. `digest` gồm HEAD, nhánh, nơi để dữ liệu git, index (cả cờ và phần staged), và mọi mục không bị ignore
    trên đĩa: byte tệp, đích symlink (không đi theo), bit quyền; không gồm thời gian, chủ sở hữu, ACL. `dirty` đếm
    đường dẫn khác index theo từng byte, nên một tệp có bộ lọc (LFS, đổi xuống dòng) có thể bị đếm dù git coi là sạch.

    Không dùng `git status` (`rundir.state`): nó chạy bộ lọc clean do repo đặt, giấu tệp assume-unchanged, và thoát 0
    khi không mở được một thư mục mới. Git chỉ cho biết HEAD, index và danh sách ignore; phần trên đĩa tự đọc.
    Chụp hai lần: hai lần khác nhau nghĩa là còn ai đó đang ghi."""
    try:
        first, second = _capture(path), _capture(path)
    except _Unknown as e:
        return {"state": "unknown", "reason": e.args[0]}
    except rundir.RunDirError:
        return {"state": "unknown", "reason": "git_failed"}
    except OSError:
        return {"state": "unknown", "reason": "unreadable"}
    return first if first == second else {"state": "unknown", "reason": "changed_while_reading"}


def _git(path: Path | str, *args: str) -> bytes:
    # GIT_NO_LAZY_FETCH: một bản clone thiếu object không được tự gọi mạng để lấy
    p = rundir._git(path, *args, env={**os.environ, "GIT_NO_LAZY_FETCH": "1"})
    if p is None or p.returncode != 0:
        raise _Unknown("git_failed")
    return p.stdout


def _capture(path: Path | str) -> dict:
    where = _git(path, "rev-parse", "--show-toplevel", "--absolute-git-dir").removesuffix(b"\n").split(b"\n")
    if len(where) != 2 or where[0] != os.fsencode(path):    # thư mục con, đường có symlink, core.worktree trỏ chỗ khác
        raise _Unknown("not_a_worktree_root")
    git_dir = os.fsdecode(where[1])
    if any(os.path.lexists(os.path.join(git_dir, n)) for n in _LOCKS):
        raise _Unknown("locked")
    if any(os.path.lexists(os.path.join(git_dir, n)) for n in _BUSY):
        raise _Unknown("operation_in_progress")
    head = rundir._sha(path, "HEAD")
    if head is None:
        raise _Unknown("git_failed")
    branch = rundir._git(path, "symbolic-ref", "--quiet", "HEAD")
    if branch is None or branch.returncode not in (0, 1):   # 1: HEAD không ở nhánh nào
        raise _Unknown("git_failed")

    index = _git(path, "ls-files", "-s", "-v", "-z")        # -v: cờ assume-unchanged, skip-worktree
    staged = _git(path, "diff-index", "--cached", "--raw", "--no-renames", "-z", "HEAD")
    # `add -N` và một tệp rỗng đã add giống hệt nhau trong hai đầu ra trên; chỉ cờ này tách chúng
    really = _git(path, "diff-index", "--cached", "--raw", "--no-renames", "--ita-invisible-in-index", "-z", "HEAD")
    # --directory gộp một thư mục khi nó bị ignore hay chỉ chứa tệp bị ignore; không có nó thì node_modules ra từng tệp
    ignored = _git(path, "ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z")

    t = _Tree(tracked={}, ignored=set(ignored.split(b"\0")) - {b""}, dirty=set(staged.split(b"\0")[1::2]))
    absent_ok = set()
    for row in index.split(b"\0")[:-1]:
        meta, _, name = row.partition(b"\t")
        tag, mode, oid, stage = meta.split(b" ")
        if mode == b"160000":
            raise _Unknown("submodule")
        t.tracked[name] = (mode, oid)
        if stage != b"0":
            t.dirty.add(name)
        if tag in (b"S", b"s"):
            absent_ok.add(name)
    t.add(where[1], head.encode(), branch.stdout, index, staged, really)

    parents = {name[:i] for name in t.tracked for i in range(len(name)) if name[i:i + 1] == b"/"}
    root = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        t.add(b"root", b"%o" % stat.S_IMODE(os.fstat(root).st_mode))   # _walk chỉ thấy mục con
        _walk(t, root, b"", 0, False, parents)
    finally:
        os.close(root)
    t.dirty |= t.tracked.keys() - t.seen - absent_ok        # đã xoá trên đĩa
    return {"state": "known", "digest": "sha256:" + t.hash.hexdigest(), "head": head, "dirty": len(t.dirty)}


def _walk(t: _Tree, fd: int, prefix: bytes, depth: int, inside_ignored: bool, parents: set[bytes]) -> None:
    """Băm mọi mục dưới thư mục `fd`, theo thứ tự tên, không theo symlink. Trong thư mục bị ignore chỉ băm tệp đã được
    git theo dõi. Lỗi đọc nổi lên thành UNKNOWN: không bao giờ bỏ qua một mục."""
    if depth > DEPTH_MAX:
        raise _Unknown("too_large")
    for name in sorted(map(os.fsencode, os.listdir(fd))):
        path = prefix + name
        if name == b".git":
            if prefix:
                raise _Unknown("nested_repository")
            continue
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        mode = b"%o" % stat.S_IMODE(st.st_mode)
        is_dir = stat.S_ISDIR(st.st_mode)
        skip = inside_ignored or path + (b"/" if is_dir else b"") in t.ignored
        if skip and path not in (parents if is_dir else t.tracked):
            continue
        t.entries += 1
        if t.entries > ENTRIES_MAX:
            raise _Unknown("too_large")
        if is_dir:
            t.add(b"dir", path, mode)
            sub = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            try:
                _walk(t, sub, path + b"/", depth + 1, skip, parents)
            finally:
                os.close(sub)
            continue
        if stat.S_ISLNK(st.st_mode):
            target = os.readlink(name, dir_fd=fd)
            t.add(b"link", path, target)
            now = (b"120000", hashlib.sha1(b"blob %d\0" % len(target) + target).hexdigest().encode())
        elif stat.S_ISREG(st.st_mode):
            content, blob = _hash_file(t, fd, name)
            t.add(b"file", path, mode, content)
            now = (b"100755" if st.st_mode & stat.S_IXUSR else b"100644", blob)
        else:
            raise _Unknown("special_file")
        t.seen.add(path)
        if t.tracked.get(path) != now:
            t.dirty.add(path)


def _hash_file(t: _Tree, fd: int, name: bytes) -> tuple[bytes, bytes]:
    """(sha256 của nội dung, oid blob git của đúng các byte đó)."""
    f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
    try:
        st = os.fstat(f)
        if not stat.S_ISREG(st.st_mode):
            raise _Unknown("changed_while_reading")
        t.bytes += st.st_size
        if t.bytes > BYTES_MAX:
            raise _Unknown("too_large")
        content, blob, left = hashlib.sha256(), hashlib.sha1(b"blob %d\0" % st.st_size), st.st_size
        while chunk := os.read(f, 1 << 20):
            left -= len(chunk)
            if left < 0:
                break
            content.update(chunk)
            blob.update(chunk)
        if left:
            raise _Unknown("changed_while_reading")
        return content.digest(), blob.hexdigest().encode()
    finally:
        os.close(f)


def _state_digest(repos: dict) -> str | None:
    """Một digest cho mọi repo của chuỗi; None (UNKNOWN) khi có một repo không biết."""
    return digest(_dump(repos)) if all(r["state"] == "known" for r in repos.values()) else None


def _snapshot(doc: dict) -> dict:
    repos = {name: fingerprint(path) for name, path in doc["repos"].items()}
    return {"digest": _state_digest(repos), "repos": repos}


# --- hình dạng của sổ -----------------------------------------------------------------------------------------------

def _text(pattern: re.Pattern):
    """Chuỗi khớp cả mẫu và không trông như một bí mật: mã và tên đi thẳng vào sổ và HANDOFF.md."""
    return lambda v: isinstance(v, str) and pattern.fullmatch(v) is not None and redact(v) == v


def _shape(v: object, spec: dict) -> bool:
    return isinstance(v, dict) and v.keys() == spec.keys() and all(check(v[k]) for k, check in spec.items())


def _maybe(check):
    return lambda v: v is None or check(v)


def _count(low: int):
    return lambda v: type(v) is int and v >= low        # bool là int trong Python: không nhận


_name, _label, _hash = _text(_NAME), _text(_LABEL), _text(_DIGEST)
_KNOWN = {"state": lambda v: v == "known", "digest": _hash, "head": _text(_HEX40), "dirty": _count(0)}
_UNKNOWN = {"state": lambda v: v == "unknown", "reason": _name}


def _is_snapshot(v: object) -> bool:
    return (_shape(v, {"digest": _maybe(_hash), "repos": lambda r: isinstance(r, dict)})
            and all(_shape(r, _KNOWN) or _shape(r, _UNKNOWN) for r in v["repos"].values())
            and v["digest"] == _state_digest(v["repos"]))


_STEP = {"id": _name, "kind": lambda v: v in ("read", "write")}
_EVIDENCE = {"attempt_id": _name, "run_id": _name, "source": _name, "digest": _hash}
_APPROVAL = {"approval_id": _name, "attempt_id": _name, "plan_digest": _hash, "partial_digest": _hash}
_ASKED = {"step": _name, "attempt_id": _name, "run_id": _name, "role": _label, "provider": _label,
          "provider_version": _label, "model": _label, "effort": _label, "input_hash": _hash,
          "approval": _maybe(lambda v: _shape(v, _APPROVAL))}
_ATTEMPT = _ASKED | {
    "seq": _count(2), "generation": _count(1), "status": lambda v: v in ("started", "completed", "interrupted"),
    "before": _is_snapshot, "after": _maybe(_is_snapshot), "partial": _maybe(_is_snapshot),
    "output_hash": _maybe(_hash), "evidence": lambda v: isinstance(v, list) and all(_shape(e, _EVIDENCE) for e in v)}
_CREATED = {
    "chain": _name, "plan_digest": _hash,
    "scope": lambda v: isinstance(v, str) and 0 < len(v) <= SCOPE_MAX and v.isprintable(),
    "steps": lambda v: (isinstance(v, list) and v and all(_shape(s, _STEP) for s in v)
                        and len({s["id"] for s in v}) == len(v)),
    "repos": lambda v: isinstance(v, dict) and v and all(_name(n) and _is_path(p) for n, p in v.items())}
_DOC = _CREATED | {"version": lambda v: type(v) is int and v == VERSION, "seq": _count(1), "generation": _count(1),
                   "baseline": _is_snapshot, "attempts": lambda v: isinstance(v, list) and all(
                       _shape(a, _ATTEMPT) for a in v)}


def _is_path(v: object) -> bool:
    return isinstance(v, str) and v.startswith("/") and os.path.normpath(v) == v and "\0" not in v


# --- luật chuyển trạng thái -----------------------------------------------------------------------------------------

@dataclass
class _State:
    tree: str | None                    # digest worktree lúc bước xong gần nhất (hay baseline)
    seq: int = 1
    generation: int = 1
    done: list[dict] = field(default_factory=list)
    last: dict | None = None
    ids: set[str] = field(default_factory=set)
    approvals: set[str] = field(default_factory=set)

    @property
    def broken(self) -> dict | None:
        """Attempt bị ngắt mà bước của nó chưa ai làm lại."""
        return self.last if self.last and self.last["status"] == "interrupted" else None


def _kinds(doc: dict) -> dict[str, str]:
    return {s["id"]: s["kind"] for s in doc["steps"]}


def _pending(doc: dict, s: _State) -> str | None:
    return doc["steps"][len(s.done)]["id"] if len(s.done) < len(doc["steps"]) else None


def _admit(doc: dict, s: _State, att: dict) -> None:
    """Attempt `att` được phép bắt đầu ở trạng thái `s`, hay ném."""
    kind = _kinds(doc).get(att["step"])
    if kind is None:
        raise CheckpointError("unknown_step", "the step is not in the approved plan")
    if any(a["step"] == att["step"] for a in s.done):
        raise CheckpointError("step_completed", "the step is already completed and is never run again")
    if s.last and s.last["status"] == "started":
        raise CheckpointError("attempt_active", "another attempt is recorded as started")
    if att["step"] != _pending(doc, s):
        raise CheckpointError("out_of_order", "an earlier step is not completed")
    if att["attempt_id"] in s.ids:
        raise CheckpointError("attempt_reused", "the attempt id was already used in this chain")
    want, approval, broken = s.tree, att["approval"], s.broken
    if broken and broken["partial"]["digest"] is None:
        raise CheckpointError("tree_unknown", "the worktree could not be read when the last attempt was interrupted; "
                                              "record the interruption again with fresh evidence")
    if broken and kind == "write":
        want = broken["partial"]["digest"]
        if approval is None:
            raise CheckpointError("approval_required", "an interrupted write continues only with an explicit approval")
        if (approval["attempt_id"], approval["plan_digest"], approval["partial_digest"]) != (
                broken["attempt_id"], doc["plan_digest"], want):
            raise CheckpointError("approval_mismatch", "the approval is for another attempt, plan or worktree state")
        if approval["approval_id"] in s.approvals:
            raise CheckpointError("approval_used", "the approval was already used")
    elif approval is not None:
        raise CheckpointError("approval_unexpected", "this step does not continue an interrupted write")
    elif broken and broken["partial"]["digest"] != want:
        raise CheckpointError("tree_changed", "the worktree changed while the interrupted read step ran")
    if att["before"]["digest"] is None:
        raise CheckpointError("tree_unknown", "a worktree cannot be read or represented completely")
    if att["before"]["digest"] != want:
        raise CheckpointError("tree_changed", "a worktree is not in the state this chain last recorded")


def _bound(evidence: object, att: dict) -> bool:
    return (_shape(evidence, _EVIDENCE) and evidence["attempt_id"] == att["attempt_id"]
            and evidence["run_id"] == att["run_id"])


def _status_ok(att: dict, kind: str) -> bool:
    out, after, partial, evidence = att["output_hash"], att["after"], att["partial"], att["evidence"]
    if att["status"] == "interrupted":
        return (out is None and after is None and partial is not None and bool(evidence)
                and all(_bound(e, att) for e in evidence) and len({e["digest"] for e in evidence}) == len(evidence))
    if partial is not None or evidence:
        return False
    if att["status"] == "started":
        return out is None and after is None
    return (out is not None and after is not None and after["digest"] is not None
            and (kind == "write" or after["digest"] == att["before"]["digest"]))


def _replay(doc: dict) -> _State:
    """Trạng thái suy ra từ các attempt, áp lại từng luật; ném khi sổ không thể do các luật này sinh ra."""
    bad = CheckpointError("malformed", "the ledger is not consistent")
    snaps = [doc["baseline"], *(a[k] for a in doc["attempts"] for k in ("before", "after", "partial") if a[k])]
    if doc["baseline"]["digest"] is None or any(s["repos"].keys() != doc["repos"].keys() for s in snaps):
        raise bad
    s = _State(tree=doc["baseline"]["digest"])
    for att in doc["attempts"]:
        _admit(doc, s, att)
        s.seq += 1
        if (att["seq"], att["generation"]) != (s.seq, s.generation) or not _status_ok(att, _kinds(doc)[att["step"]]):
            raise bad
        s.last = att
        s.ids.add(att["attempt_id"])
        if att["approval"]:
            s.approvals.add(att["approval"]["approval_id"])
        if att["status"] == "completed":
            s.seq += 1
            s.done.append(att)
            s.tree = att["after"]["digest"]
        s.seq += len(att["evidence"])
        s.generation += len(att["evidence"])
    if (doc["seq"], doc["generation"]) != (s.seq, s.generation):
        raise bad
    return s


def _parse(raw: bytes, chain: str) -> tuple[dict, _State]:
    bad = CheckpointError("malformed", "the ledger is not valid; it was left as it is")
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        raise bad from None
    if not isinstance(doc, dict):
        raise bad
    if not _DOC["version"](doc.get("version")):
        raise CheckpointError("unknown_version", "the ledger has a version this code does not know")
    # sổ luôn do _dump ghi: so lại từng byte bắt luôn khoá lặp, NaN và mọi cách viết khác
    if not _shape(doc, _DOC) or _dump(doc) != raw or doc["chain"] != chain:
        raise bad
    try:
        return doc, _replay(doc)
    except CheckpointError:
        raise bad from None


# --- tệp ------------------------------------------------------------------------------------------------------------

def _unsafe() -> CheckpointError:
    return CheckpointError("unsafe_path", "the checkpoint directory or a file in it is missing, a link, not a plain "
                                          "file, not private to this user, or inside a git checkout")


_DIR = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _open(name: str, flags: int, dir_fd: int | None = None, mode: int = 0o600) -> int:
    try:
        return os.open(name, flags | os.O_NOFOLLOW | os.O_CLOEXEC, mode, dir_fd=dir_fd)
    except FileNotFoundError:
        raise CheckpointError("missing", "there is no checkpoint for this chain") from None
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.ENOTDIR, errno.EISDIR, errno.ENXIO):
            raise _unsafe() from None
        raise


def _exists(name: str, dir_fd: int) -> bool:
    try:
        os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def _private(fd: int) -> None:
    st = os.fstat(fd)
    if st.st_uid != os.geteuid() or st.st_mode & 0o022:
        raise _unsafe()


def _plain(fd: int) -> os.stat_result:
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_nlink != 1:
        raise _unsafe()
    return st


@contextlib.contextmanager
def _chain_dir(root: Path | str, chain: str, *, create: bool = False, lock: bool = True) -> Iterator[int]:
    """fd của <root>/<chain>, đã khoá. Đi từ `/` từng thành phần, không theo symlink nào, và từ chối khi một thư mục
    trên đường (kể cả chính nó) có `.git`: sổ không bao giờ nằm trong một checkout."""
    if not _name(chain):
        raise CheckpointError("invalid", "the chain name is not valid")
    if not _is_path(str(root)):
        raise _unsafe()
    fds: list[int] = []
    try:
        fds.append(_open("/", os.O_PATH | os.O_DIRECTORY))
        parts = [p for p in str(root).split("/") if p]
        for i, part in enumerate(parts):
            if _exists(".git", fds[-1]):
                raise _unsafe()
            try:
                fds.append(_open(part, (os.O_RDONLY if i == len(parts) - 1 else os.O_PATH) | _DIR, fds[-1]))
            except CheckpointError:
                raise _unsafe() from None         # thư mục `root` không có cũng là lỗi của người gọi
        base = fds[-1]
        if _exists(".git", base):
            raise _unsafe()
        _private(base)
        if create:
            with contextlib.suppress(FileExistsError):
                os.mkdir(chain, 0o700, dir_fd=base)
            os.fsync(base)
        fd = _open(chain, os.O_RDONLY | _DIR, base)
        fds.append(fd)
        if _exists(".git", fd):
            raise _unsafe()
        _private(fd)
        if lock:
            fds.append(_open(_LOCK, os.O_RDWR | os.O_CREAT | os.O_NONBLOCK, fd))
            _plain(fds[-1])
            fcntl.flock(fds[-1], fcntl.LOCK_EX)     # đóng là nhả
        yield fd
    except OSError:
        raise CheckpointError("io", "reading or writing the checkpoint failed; the ledger is the old or the new one, "
                                    "never a mix: load it, or repeat the same call") from None
    finally:
        for fd in reversed(fds):
            os.close(fd)


def _read(dir_fd: int, chain: str) -> tuple[dict, _State, str]:
    fd = _open(_LEDGER, os.O_RDONLY | os.O_NONBLOCK, dir_fd)
    try:
        _plain(fd)      # trước open(): một thư mục mở được O_RDONLY, và open() ném lỗi khác cho nó
        with open(fd, "rb", closefd=False) as f:
            raw = f.read(LEDGER_MAX + 1)
    finally:
        os.close(fd)
    if len(raw) > LEDGER_MAX:
        raise CheckpointError("too_large", "the ledger is over its size limit")
    return *_parse(raw, chain), digest(raw)


def _replace(dir_fd: int, name: str, data: bytes) -> None:
    """Tệp cũ hay tệp mới, không bao giờ nửa chừng, kể cả khi mất điện. Người gọi giữ khoá, nên một tên tạm là đủ."""
    tmp = f".{name}.tmp"
    with contextlib.suppress(FileNotFoundError):
        os.unlink(tmp, dir_fd=dir_fd)               # còn lại sau một lần sập
    with open(_open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, dir_fd), "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    os.fsync(dir_fd)


def _save(dir_fd: int, doc: dict, owner: Owner | None = None) -> Checkpoint:
    raw = _dump(doc)
    if len(raw) > LEDGER_MAX:
        raise CheckpointError("too_large", "the ledger would be over its size limit; nothing was written")
    state = _parse(raw, doc["chain"])[1]            # không bao giờ ghi thứ mà lần đọc sau từ chối
    _replace(dir_fd, _LEDGER, raw)
    return _with_handoff(dir_fd, doc, state, digest(raw), owner)


def _with_handoff(dir_fd: int, doc: dict, state: _State, ledger_hash: str, owner: Owner | None = None) -> Checkpoint:
    """Sổ đã bền rồi: HANDOFF.md hỏng thế nào cũng không làm lời gọi thất bại, chỉ báo là bản cũ."""
    try:
        _write_handoff(dir_fd, doc, state, ledger_hash)
        fresh = True
    except Exception:
        fresh = False
    return Checkpoint(doc, ledger_hash, fresh, owner)


# --- API ------------------------------------------------------------------------------------------------------------

def create(root: Path | str, chain: str, *, plan_digest: str, scope: str, steps: list[dict],
           repos: Mapping[str, str]) -> Checkpoint:
    """Mở một chuỗi mới cho một kế hoạch đã duyệt. `steps`: [{"id", "kind": "read" | "write"}] theo thứ tự chạy;
    `repos`: {tên: đường dẫn tuyệt đối của worktree}. Các phần này và `baseline` không đổi được về sau. `scope` được
    che bí mật trước khi vào sổ."""
    if not isinstance(scope, str) or len(scope) > commands.INPUT_MAX:
        raise CheckpointError("invalid", "the scope is not a text of an allowed length")
    clean = commands._clean(scope, SCOPE_MAX + 1)
    if len(clean) > SCOPE_MAX:
        clean = clean[:SCOPE_MAX - 1] + "…"
    doc = {"chain": chain, "plan_digest": plan_digest, "scope": clean, "steps": steps, "repos": repos}
    if not _shape(doc, _CREATED):
        raise CheckpointError("invalid", "the chain, plan digest, scope, steps or repositories are not valid")
    with _chain_dir(root, chain, create=True) as fd:
        if _exists(_LEDGER, fd):
            raise CheckpointError("exists", "this chain already has a ledger; it was left as it is")
        baseline = _snapshot(doc)
        if baseline["digest"] is None:
            raise CheckpointError("tree_unknown", "a worktree cannot be read or represented completely")
        return _save(fd, doc | {"version": VERSION, "seq": 1, "generation": 1, "baseline": baseline, "attempts": []})


def load(root: Path | str, chain: str) -> Checkpoint:
    """Đọc và kiểm sổ, không khoá và không ghi gì (thay tệp là một bước, nên không bao giờ thấy nửa chừng)."""
    with _chain_dir(root, chain, lock=False) as fd:
        doc, _, ledger_hash = _read(fd, chain)
        return Checkpoint(doc, ledger_hash)


def regenerate(root: Path | str, chain: str) -> Checkpoint:
    """Dựng lại HANDOFF.md từ sổ; sổ không đổi."""
    with _chain_dir(root, chain) as fd:
        doc, state, ledger_hash = _read(fd, chain)
        _write_handoff(fd, doc, state, ledger_hash)
        return Checkpoint(doc, ledger_hash, True)


def _expect(doc: dict, expect: object) -> None:
    if not (isinstance(expect, tuple) and len(expect) == 2 and all(type(n) is int for n in expect)):
        raise CheckpointError("invalid", "expect is not a (seq, generation) pair")
    if expect != (doc["seq"], doc["generation"]):
        raise CheckpointError("stale", "the ledger moved on since it was read; load it again")


def begin(root: Path | str, chain: str, *, step: str, attempt_id: str, run_id: str, role: str, provider: str,
          provider_version: str, model: str, effort: str, input_hash: str, plan_digest: str, expect: tuple[int, int],
          approval: dict | None = None) -> Checkpoint:
    """Ghi rằng một attempt bắt đầu; chỉ làm việc sau khi hàm này trả về. `owner` của kết quả cần cho `complete`.
    `expect` là (seq, generation) người gọi vừa đọc. `approval` chỉ dành cho bước `write` bị ngắt: {"approval_id",
    "attempt_id" bị ngắt, "plan_digest", "partial_digest"}, dùng một lần."""
    att = {"step": step, "attempt_id": attempt_id, "run_id": run_id, "role": role, "provider": provider,
           "provider_version": provider_version, "model": model, "effort": effort, "input_hash": input_hash,
           "approval": approval}
    if not _shape(att, _ASKED) or not _hash(plan_digest):
        raise CheckpointError("invalid", "a step, attempt, agent, hash or approval field is not valid")
    with _chain_dir(root, chain) as fd:
        doc, state, _ = _read(fd, chain)
        _expect(doc, expect)
        if plan_digest != doc["plan_digest"]:
            raise CheckpointError("plan_changed", "this chain belongs to another approved plan")
        att |= {"seq": doc["seq"] + 1, "generation": doc["generation"], "status": "started",
                "before": _snapshot(doc), "after": None, "partial": None, "output_hash": None, "evidence": []}
        _admit(doc, state, att)
        doc["attempts"].append(att)
        doc["seq"] += 1
        return _save(fd, doc, Owner(attempt_id, att["seq"], att["generation"]))


def complete(root: Path | str, chain: str, owner: Owner, output_hash: str) -> Checkpoint:
    """Ghi rằng attempt của `owner` đã xong. Gọi lại y hệt thì trả sổ hiện tại và không đổi sổ."""
    if not isinstance(owner, Owner) or not _hash(output_hash):
        raise CheckpointError("invalid", "the owner or the output hash is not valid")
    with _chain_dir(root, chain) as fd:
        doc, state, ledger_hash = _read(fd, chain)
        att = next((a for a in doc["attempts"] if Owner(a["attempt_id"], a["seq"], a["generation"]) == owner), None)
        if att is None or att["status"] == "interrupted":
            raise CheckpointError("stale", "this attempt no longer owns the step; its result is not recorded")
        if att["status"] == "completed":
            if att["output_hash"] != output_hash:
                raise CheckpointError("output_conflict", "the attempt already completed with another output")
            os.fsync(fd)        # lần trước có thể đã hỏng đúng ở fsync thư mục: đừng báo xong khi chưa bền
            return _with_handoff(fd, doc, state, ledger_hash)
        after = _snapshot(doc)
        if after["digest"] is None:
            raise CheckpointError("tree_unknown", "a worktree cannot be read or represented completely")
        if _kinds(doc)[att["step"]] == "read" and after["digest"] != att["before"]["digest"]:
            raise CheckpointError("read_changed_tree", "a read step changed a worktree")
        att.update(status="completed", output_hash=output_hash, after=after)
        doc["seq"] += 1
        return _save(fd, doc)


def interrupt(root: Path | str, chain: str, *, attempt_id: str, expect: tuple[int, int], evidence: dict) -> Checkpoint:
    """Ghi rằng attempt đang chạy đã dừng, và chụp phần đang dở. Chủ cũ mất quyền ghi từ đây. `evidence`: {"attempt_id",
    "run_id", "source", "digest"}, bằng chứng của người gọi rằng tiến trình đã kết thúc; hàm này không tự kiểm điều đó.
    Phần dở chụp ra UNKNOWN thì gọi lại được, với bằng chứng mới; đã biết thì không chụp lại nữa."""
    with _chain_dir(root, chain) as fd:
        doc, state, _ = _read(fd, chain)
        _expect(doc, expect)
        att = state.last
        if att is None or att["attempt_id"] != attempt_id or att["status"] == "completed" or (
                state.broken and att["partial"]["digest"] is not None):
            raise CheckpointError("not_active", "the attempt is not the one that is waiting for an outcome")
        if not _bound(evidence, att) or evidence["digest"] in {e["digest"] for e in att["evidence"]}:
            raise CheckpointError("bad_evidence", "the termination evidence is not valid, not for this attempt, or "
                                                  "already used")
        att.update(status="interrupted", partial=_snapshot(doc), evidence=[*att["evidence"], evidence])
        doc["seq"] += 1
        doc["generation"] += 1
        return _save(fd, doc)


# --- HANDOFF.md -----------------------------------------------------------------------------------------------------

def _code(text: object) -> str:
    """Mọi giá trị nằm trong một đoạn mã trên một dòng: không thành tiêu đề, liên kết hay HTML."""
    return "`" + str(text).replace("`", "'") + "`"


def _next_action(doc: dict, s: _State) -> str:
    step, last, broken = _pending(doc, s), s.last, s.broken
    if step is None:
        return "All steps are completed. Do not run any of them again."
    if broken is None and last and last["status"] == "started":
        return (f"Attempt {_code(last['attempt_id'])} of step {_code(step)} is recorded as started. Do not start "
                "another one. If it has stopped, record the interruption with termination evidence.")
    if broken is None:
        return f"Step {_code(step)} may begin while the worktrees still match the fingerprints above."
    who = f"Attempt {_code(broken['attempt_id'])} of step {_code(step)} was interrupted"
    if broken["partial"]["digest"] is None:
        return (f"{who} and a worktree could not be read completely. Do not resume. Fix the cause without discarding "
                "changes, then record the interruption again with fresh evidence.")
    if _kinds(doc)[step] == "write":
        return (f"{who}. Its partial changes are only in the worktrees: do not reset, stash, check out, commit or "
                f"delete them. It continues only with an explicit approval linked to that attempt and to state "
                f"{_code(broken['partial']['digest'])}.")
    if broken["partial"]["digest"] != s.tree:
        return f"{who} after a worktree changed during a read step. It cannot be retried in this chain."
    return f"{who} and may be retried while the worktrees still match the fingerprints above."


def _render(doc: dict, s: _State, ledger_hash: str) -> str:
    last = s.last or {}
    snap = last.get("partial") or last.get("after") or last.get("before") or doc["baseline"]
    out = ["# Handoff", "",
           "Generated from `ledger.json`, which is the only source of truth. No program reads this file, and nothing "
           "resumes by itself. Ignored files and effects outside the worktrees are not tracked.", "",
           f"- Chain: {_code(doc['chain'])}", f"- Sequence: {doc['seq']}", f"- Generation: {doc['generation']}",
           f"- Ledger hash: {_code(ledger_hash)}", f"- Approved plan: {_code(doc['plan_digest'])}",
           f"- Approved scope: {_code(doc['scope'])}", "", "## Completed steps", ""]
    for att in s.done:
        heads = []
        for name, repo in att["after"]["repos"].items():
            old, new = att["before"]["repos"][name]["head"], repo["head"]
            heads.append(f"{_code(name)} at {_code(new)}" + (f" (was {_code(old)})" if old != new else ""))
        out.append(f"- {_code(att['step'])} ({_kinds(doc)[att['step']]}), attempt {_code(att['attempt_id'])}: "
                   + ", ".join(heads))
    step = _pending(doc, s)
    out += [] if s.done else ["None."]
    out += ["", f"Pending step: {_code(step) + ' (' + _kinds(doc)[step] + ')' if step else 'none'}", "",
            "## Worktrees when the ledger was last written", ""]
    for name, repo in snap["repos"].items():
        out.append(f"- {_code(name)}: HEAD {_code(repo['head'])}, {repo['dirty']} dirty, fingerprint "
                   f"{_code(repo['digest'])}" if repo["state"] == "known"
                   else f"- {_code(name)}: UNKNOWN ({_code(repo['reason'])})")
    return "\n".join([*out, "", "## Next action", "", _next_action(doc, s), ""])


def _write_handoff(dir_fd: int, doc: dict, state: _State, ledger_hash: str) -> None:
    if _exists(_HANDOFF, dir_fd) and not stat.S_ISREG(
            os.stat(_HANDOFF, dir_fd=dir_fd, follow_symlinks=False).st_mode):
        raise _unsafe()
    _replace(dir_fd, _HANDOFF, _render(doc, state, ledger_hash).encode())
