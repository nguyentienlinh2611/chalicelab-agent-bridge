"""Chốt một run `host` đúng một lần, và dọn thư mục run sau này (`clean`, lệnh của người ở máy).

`finalize` đọc bảng đầu nhánh, gỡ worktree rỗng (hoặc giữ khi chuỗi còn câu hỏi đang mở), báo những gì run đã đổi
ngoài nhánh của nó mà không sửa gì, rồi ghi kết quả vào sổ run (`host.final`). Gọi lại thì trả đúng kết quả đã lưu.

Thứ tự (R40): trong khoá sổ, `finalized_at` được ghi trước, nên cổng từ chối mọi việc mới của run và vòng canh của
phiên người làm giết phiên còn sống. Ngoài khoá sổ, `finalize` chờ khoá của chuỗi tối đa `FINALIZE_WAIT` giây. Không
giành được thì không gỡ gì.

Repo thật của Linh: module này không bao giờ đổi nhánh đang mở, index hay tệp chưa commit. Nó chỉ gỡ worktree
`agent/<run>` (bằng `git worktree remove`, rồi `os.rmdir` thư mục run khi rỗng, không bao giờ `rmtree`) và xoá nhánh
`agent/<run>`. Những gì run đổi ngoài nhánh đó (`source_changed`, `remote_refs_changed`, `containers_new`,
`memory_changed`) chỉ được báo.

Phát hiện push (`remote_refs_changed`) so sha256 của `git ls-remote origin` lúc tạo run với lúc chốt. Giới hạn:
- chỉ thấy sau khi push đã xảy ra, không chặn được nó;
- không thấy ghi qua `gh` hay API của GitHub (PR, issue, bình luận, release);
- không thấy ref bị đổi rồi trả lại như cũ trước lúc chốt;
- ref do người khác đẩy lên origin trong lúc run chạy cũng làm nó đúng: báo, không kết luận ai đẩy.
Chỉ đo repo `primary` (gateway lưu một `remote_refs_before`).

Lệnh tới origin chạy chương trình do cấu hình git chọn, mà người làm ghi được cả cấu hình của repo (thư mục .git chung
với worktree) lẫn cấu hình git chung của Linh. Nên:
- mọi lệnh tới origin ghim `--upload-pack=git-upload-pack`, `core.sshCommand=/usr/bin/ssh`,
  `protocol.ext.allow=never` (`rundir.REMOTE_FLAGS`); mọi lệnh git chạy với PATH=/usr/bin:/bin và không mang
  GIT_EXEC_PATH, GIT_SSH* hay GIT_CONFIG* của người gọi (`rundir._env`);
- `finalize` không gọi origin, và báo `remote_refs_changed: None`, `remote_branch: unknown` cùng `REMOTE_SKIPPED`, khi:
  thư mục .git chung của một repo đã đổi (`gitdir`), không đọc được hay không có bản trước run; cấu hình git chung
  (`rundir.git_global_state`) khác lúc tạo run hay không có bản ghi lúc đó (`git_global_before`); hoặc phiên người làm
  có thể còn sống (không giành được khoá chuỗi). `clean` làm như vậy so với lúc run cuối của chuỗi bắt đầu.
Giới hạn còn lại: không thấy cấu hình người làm sửa rồi trả lại y như cũ trước lúc chốt; không che `~/.ssh/config`
(ProxyCommand chỉ chạy với remote ssh), hay cấu hình hệ thống.

`clean` không chạy `git worktree prune` (lệch brief, có chủ ý): prune xoá mục quản trị của mọi worktree mà thư mục
không có mặt lúc đó, kể cả worktree của Linh nằm trên ổ chưa gắn hay đã dời, và mất HEAD với index của nó. Thay vào
đó `clean` chỉ gỡ đúng mục mà `git worktree list` cho thấy là đường dẫn worktree của run, ở nhánh `agent/<chuỗi>`
(`worktree remove --force` gỡ được cả mục mà thư mục đã mất).

Mô hình đe doạ: người làm chạy bằng uid của Linh (Linh bỏ tường quanh nó ngày 10/12), nên các báo cáo ở đây chỉ để
tham khảo: bắt được nhầm lẫn, không bắt được người làm cố ý giấu. Mọi giá trị "trước run" (`source_before`,
`remote_refs_before`, `git_global_before`, `containers_before`) nằm trong sổ run, mà người làm ghi được; nó cũng ghi
được cấu hình git của Linh và đọc được môi trường của mọi tiến trình cùng uid (kể cả gateway). Đổi cấu hình git chỉ
được báo một lần, trong bảng đã chốt; Task 10 bắt Linh xem bảng bằng `finish` (`needs_ack`, `acknowledged_at`) trước
khi cho run host kế tiếp. git luôn chạy từ `rundir.GIT` (/usr/bin/git hay /bin/git), và các chương trình con của nó
cũng không theo PATH của người gọi. `clean` giữ nhánh có ref khác là symref tới nó (đọc lại ngay trước khi xoá), không
bao giờ hỏi xoá nhánh đã push (theo lần chốt hay ref origin/<nhánh>), và hỏi (không giữ im) khi không kiểm được origin.

Chữ do người làm điều khiển (tiêu đề commit, tên tệp, bảng diff) được lưu sau khi ký tự điều khiển và ký tự định dạng
hiện thành \\uXXXX (`runs.plain`); tên (tệp, container, ghi nhớ) dùng `runs.plain_line`, nên một xuống dòng trong
tên không thành dòng mới trong bảng hay câu hỏi `xoa`. Gateway che bí mật thêm trước khi trả ra MCP.
"""
from __future__ import annotations

import contextlib
import errno
import fcntl
import json
import os
import re
import shutil
import stat
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from agent_bridge import cao, rundir, runs

CHAIN_LOCKS = cao.STATE / "run" / "hostexec"    # khoá theo chuỗi; cổng (Task 6) dùng đúng thư mục này
GATE_LOG = cao.STATE / "run" / "hostexec.log"    # sổ của cổng: một dòng JSON mỗi việc (Task 6 `log_job`)
FINALIZE_WAIT = 20      # giây chờ khoá chuỗi; cổng nhả trong WATCH_EVERY + END_SEND + KILL_GRACE + SWEEP_MAX = 16 giây
REMOTE_REFS_TIMEOUT = 10
LOG_MAX = 20_000_000    # byte đọc tối đa của sổ cổng
MEMORY_NOTE = "may include changes by other sessions of the user"
PUSH_WARNING = ("The refs on origin changed while the run was open: something was pushed to the remote, by this "
                "run or by someone else. Check the remote before trusting that nothing was pushed.")
REMOTE_SKIPPED = ("The server did not contact origin: the repository's shared git settings or the user's global git "
                  "settings changed during the run, could not be compared, or the executor may still be running. "
                  "Whether anything was pushed is unknown; check the remote.")
KEPT_RUNNING = "executor still running"
KEPT_UNREADABLE = "the branch table could not be read"
KEPT_ASKED = "the caller asked to keep the worktrees"
KEPT_QUESTION = "the run stopped with a question for the user"
KEPT_CONTINUATION = "a continuation of the chain ended without approval"
# Trần chữ do người làm điều khiển trong `final` (Task 10, C1): một tiêu đề commit hay tên tệp khổng lồ làm dòng sổ
# quá 1 MB, book_read bỏ dòng đó, và mọi lớp bảo vệ `host` dựa vào dòng sổ thành mở. Trần tính theo byte mà sổ ghi
# (JSON ensure_ascii: một emoji là 12 byte), không theo ký tự. Mỗi danh sách tối đa _LIST_MAX phần tử; bảng vẫn quá
# runs.BOOK_MAX thì lưu bảng tối thiểu (FINAL_TOO_LARGE).
FINAL_HEADROOM = 1024   # byte dòng sổ để trống sau bảng chốt (acknowledged_at, push_warned_at)
TEXT_MAX = 500          # byte JSON mỗi dòng commit, mỗi tên (tệp, container, ghi nhớ, khoá cấu hình)
STAT_MAX = 20_000       # byte JSON của diff --stat
CUT = " [cut]"
FINAL_TOO_LARGE = ("The closing table was too large for the run book, so only this summary was kept (no branch table, "
                   "file or memory lists). Look at the run directory and the repository on the server.")
_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,127}")
_LIST_MAX = rundir.LIST_MAX
_plain = runs.plain
_plain_line = runs.plain_line


@contextlib.contextmanager
def chain_lock(chain: str, wait: float):
    """Khoá loại trừ của một chuỗi: `fcntl.flock` trên `CHAIN_LOCKS/<chain>.lock` (mở O_NOFOLLOW), thử lại tới `wait`
    giây. Trả True khi giành được, False khi hết giờ. Đóng tệp là nhả; tiến trình chết cũng nhả."""
    if not isinstance(chain, str) or not runs._REF.fullmatch(chain):
        raise ValueError("invalid chain")
    CHAIN_LOCKS.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(CHAIN_LOCKS / f"{chain}.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        deadline = time.monotonic() + max(0.0, wait)
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                got = True
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    got = False
                    break
                time.sleep(0.05)
        yield got
    finally:
        os.close(fd)


def _project_dir(path: Path | str) -> Path:
    """Thư mục dự án của Claude cho một thư mục làm việc (M1: mọi ký tự không phải chữ hay số thành `-`)."""
    return Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(path))


def _keep(entry: dict, keep_worktrees: bool | None, result_of: Callable[[str], dict | None],
          question: bool = False) -> str:
    """Lý do giữ worktree (R39, luật 6.9 bước 5), hoặc "" khi không giữ. Câu hỏi xét trước `keep_worktrees`: kịch bản
    hộp gọi finish (với `keep` tường minh và cờ `question`) trước khi ghi tệp kết quả."""
    res = result_of(entry["run_id"])
    status = res.get("status") if isinstance(res, dict) else None
    if question or status == "escalated:needs_input":
        return KEPT_QUESTION
    if keep_worktrees is not None:
        return KEPT_ASKED if keep_worktrees else ""
    if entry["chain"] != entry["run_id"] and status != "approved":
        return KEPT_CONTINUATION
    return ""


def _size(text: str) -> int:
    return len(json.dumps(text)) - 2


def _cap(text: str, limit: int = TEXT_MAX) -> str:
    """`text` cắt sao cho phần giữ lại tốn tối đa `limit` byte trong sổ, kèm CUT khi bị cắt."""
    if _size(text) <= limit:
        return text
    out, n = [], 0
    for c in text[:limit]:
        k = _size(c)
        if n + k > limit:
            break
        out.append(c)
        n += k
    return "".join(out) + CUT


def _names(items, plain=_plain_line) -> list[str]:
    return [_cap(plain(x)) for x in list(items)[:_LIST_MAX]]


def _clean_row(row: dict) -> dict:
    """Một dòng bảng đầu nhánh, chữ do người làm điều khiển đã hiện ký tự lạ và có trần; chỉ dict, list, str, None."""
    return {"base": row.get("base"), "head": row.get("head"),
            "commits": _names(row.get("commits") or [], _plain),
            "diff_stat": _cap(_plain(row.get("diff_stat") or ""), STAT_MAX),
            "uncommitted": _names(row.get("uncommitted") or []),
            "agent_files": _names(row.get("agent_files") or [])}


def _source_changes(host: dict, config: dict[str, list[str]]) -> dict[str, list[str]]:
    """{tên repo: [khoá khác so với lúc tạo run]}; không đọc được thì ["unreadable"], thiếu bản trước thì
    ["no_record_before"]. Chỉ báo, không sửa gì (R41). `config` nhận {repo: [khoá cấu hình git của repo đã thêm, bỏ
    hay đổi giá trị]} (I3): chỉ tên khoá, không giá trị."""
    out = {}
    before_all = host.get("source_before") or {}
    for name, spec in host["repos"].items():
        before = before_all.get(name)
        try:
            now = rundir.source_state(Path(spec["source"]))
        except rundir.RunDirError:
            out[name] = ["unreadable"]
            continue
        if not isinstance(before, dict):
            out[name] = ["no_record_before"]
            continue
        diff = sorted(k for k in set(before) | set(now) if before.get(k) != now.get(k))
        if diff:
            out[name] = diff
        b, a = before.get("config"), now.get("config")
        keys = _changed_keys(b, a)
        if keys:
            config[name] = keys
    return out


def _changed_keys(b, a) -> list[str]:
    """Tên khoá cấu hình đã thêm, bỏ hay đổi giá trị giữa hai bản {khoá: băm}; thiếu một bản thì []."""
    if not (isinstance(b, dict) and isinstance(a, dict)):
        return []
    return _names(sorted(k for k in set(b) | set(a) if b.get(k) != a.get(k)))


_UNSAFE_PARTS = {"gitdir", "config", "unreadable", "no_record_before"}


def _remote_safe(changes: dict[str, list[str]], global_before: str | None, primary: Path,
                 env: Mapping | None) -> bool:
    """Được gọi origin không: .git chung của mọi repo còn như lúc tạo run, và cấu hình git chung cũng vậy. Thiếu bản
    ghi lúc tạo run là "đã đổi"."""
    if any(_UNSAFE_PARTS & set(parts) for parts in changes.values()):
        return False
    return global_before is not None and rundir.git_global_state(primary, env) == global_before


def _memory_changed(host: dict) -> list[str]:
    """Tên các tệp dưới thư mục ghi nhớ có mtime sau lúc run bắt đầu (R18). M1: ghi nhớ là của checkout chính của repo
    `primary`; thư mục dự án của worktree cũng được xem vì Claude tạo nó cho bản ghi phiên. Không đi theo symlink."""
    since = host["started_at"]
    primary = host["primary"]
    dirs = [_project_dir(host["repos"][primary]["source"]) / "memory",
            _project_dir(Path(host["run_dir"]) / primary) / "memory"]
    found: list[str] = []
    for d in dirs:
        if not d.is_dir() or d.is_symlink():
            continue
        for top, subdirs, files in os.walk(d, followlinks=False):
            for f in files:
                p = Path(top) / f
                try:
                    if os.lstat(p).st_mtime > since:
                        found.append(_plain_line(str(p.relative_to(d))))
                except OSError:
                    continue
            subdirs.sort()
    return _names(sorted(set(found)))


def _sessions(run_id: str) -> list[str]:
    """Bản ghi phiên của các việc `claude` của run, lấy từ sổ cổng. Dòng không đọc được và `session_id` không phải mã
    trơn đều bị bỏ, nên một dòng giả không thành đường dẫn. Chỉ trả đường dẫn có thật, viết dạng
    `~/.claude/projects/*/<id>.jsonl` (không lộ tên người dùng, kể cả trong tên thư mục dự án)."""
    try:
        fd = os.open(GATE_LOG, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return []
    try:
        with os.fdopen(fd, "rb") as f:
            raw = f.read(LOG_MAX) if stat.S_ISREG(os.fstat(f.fileno()).st_mode) else b""
    except OSError:
        return []
    projects = Path.home() / ".claude" / "projects"
    out: list[str] = []
    for line in raw.splitlines():
        try:
            d = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(d, dict) or d.get("job") != "claude" or d.get("run_id") != run_id:
            continue
        sid = d.get("session_id")
        if not isinstance(sid, str) or not _SESSION.fullmatch(sid):
            continue
        shown = f"~/.claude/projects/*/{sid}.jsonl"
        if shown not in out and any(p.is_file() for p in projects.glob(f"*/{sid}.jsonl")):
            out.append(shown)
    return out[:_LIST_MAX]


def _remove_empty(host: dict, table: dict) -> dict[str, bool]:
    """Gỡ worktree rỗng của từng repo (rundir kiểm lại: không commit mới, không tệp dở, nhánh đúng ở base). head None
    không bao giờ được đọc là "nhánh đã mất": rundir tự đọc lại. Rồi rmdir thư mục run khi nó rỗng."""
    removed = {}
    run_dir = Path(host["run_dir"])
    for name, spec in host["repos"].items():
        ok = False
        if name in table:
            try:
                ok = rundir.remove_if_empty(Path(spec["source"]), run_dir / name, spec["base"], host["branch"])
            except rundir.RunDirError:
                ok = False
        removed[name] = ok
    if removed and all(removed.values()):
        try:
            os.rmdir(run_dir)               # chỉ xoá được khi rỗng; còn gì thì để nguyên
        except OSError:
            pass
    return removed


def finalize(book: Path, run_id: str, *, keep_worktrees: bool | None = None, now: float,
             result_of: Callable[[str], dict | None], env: Mapping | None = None, question: bool = False) -> dict:
    """Chốt run `host` một lần; trả và lưu `host.final`. Run đã có `final` thì trả lại nó, không làm gì thêm.
    `env`: môi trường cho hai lời gọi tới origin (ls-remote), như `rundir.remote_refs`."""
    with runs.lock(book):
        entry = runs.book_read(book, run_id)
        if entry is None or entry.get("mode") != "host":
            raise ValueError("not a host run")
        if entry["host"].get("final") is not None:
            return entry["host"]["final"]
        if entry["host"].get("finalized_at") is None:
            entry = runs.book_update(book, run_id, finalized_at=now)    # trước hết: cổng ngừng, vòng canh giết phiên
    host = entry["host"]
    reason = _keep(entry, keep_worktrees, result_of, question)
    with chain_lock(entry["chain"], FINALIZE_WAIT) as got:
        if not got:
            reason = KEPT_RUNNING
        else:
            with runs.lock(book):               # một finalize khác đã xong trong lúc chờ khoá chuỗi
                again = runs.book_read(book, run_id)
                if again is not None and again["host"].get("final") is not None:
                    return again["host"]["final"]
        try:
            table = rundir.heads(Path(host["run_dir"]), host["repos"], host["branch"])
        except rundir.RunDirError:
            table, reason = None, reason if reason == KEPT_RUNNING else KEPT_UNREADABLE
        removed = _remove_empty(host, table) if table is not None and not reason else {}
        repos = None if table is None else {n: {**_clean_row(r), "removed": removed.get(n, False)}
                                            for n, r in table.items()}
        config: dict[str, list[str]] = {}
        changes = _source_changes(host, config)  # trước mọi lệnh tới origin: quyết định có được gọi origin không
        primary = Path(host["repos"][host["primary"]]["source"])
        remote_ok = got and _remote_safe(changes, host.get("git_global_before"), primary, env)
        before_refs = host.get("remote_refs_before")
        after_refs = rundir.remote_refs(primary, timeout=REMOTE_REFS_TIMEOUT, env=env) \
            if before_refs and remote_ok else None
        pushed = None if before_refs is None or after_refs is None else after_refs != before_refs
        before_c, after_c = host.get("containers_before"), rundir.containers()
        final = {
            "repos": repos,
            "remote_branch": {n: rundir.remote_branch(Path(s["source"]), host["branch"], env) if remote_ok
                              else "unknown" for n, s in host["repos"].items()},
            "remote_refs_changed": pushed,
            "containers_new": None if before_c is None or after_c is None
            else _names(c for c in after_c if c not in before_c),
            "source_changed": sorted(changes),
            "source_changed_parts": changes,
            "config_changed": config,
            # N3: khoá chung không bị từ chối, nhưng Linh phải biết khoá nào đổi (needs_ack)
            "global_config_changed": _changed_keys(host.get("git_global_keys_before"),
                                                   rundir.git_global_keys(primary, env)),
            "memory_changed": _memory_changed(host),
            "memory_note": MEMORY_NOTE,
            "sessions": _sessions(run_id),
            "kept_worktrees": bool(reason),
            "kept_reason": reason,
            "warnings": ([PUSH_WARNING] if pushed else []) + ([] if remote_ok else [REMOTE_SKIPPED]),
        }
        with runs.lock(book):
            again = runs.book_read(book, run_id)
            if again is not None and again["host"].get("final") is not None:
                return again["host"]["final"]
            try:        # mục 4: chừa 1024 byte cho acknowledged_at và các dấu ghi sau bảng chốt
                runs.book_update(book, run_id, final=final, limit=runs.BOOK_MAX - FINAL_HEADROOM)
            except ValueError:      # không vừa sổ (C1): bảng tối thiểu, repos None nên needs_ack đòi Linh xem
                final = {**{k: final[k] for k in _SMALL}, "repos": None, "error": "final_too_large",
                         "warnings": final["warnings"] + [FINAL_TOO_LARGE]}
                runs.book_update(book, run_id, final=final)
    return final


# Trường của bảng tối thiểu: mỗi cái có cỡ chặn bởi cấu hình hay hằng (tên repo, tên phần, lý do giữ), không bởi người
# làm.
_SMALL = ("remote_branch", "remote_refs_changed", "source_changed", "source_changed_parts", "memory_note",
          "kept_worktrees", "kept_reason")


def needs_ack(entry: dict) -> bool:
    """Run đã chốt mà Linh chưa xem bảng bằng `finish`, trong khi bảng có điều cần xem: repo thật đổi, ref trên origin
    đổi hay không so được, có cảnh báo, hoặc không đọc được bảng đầu nhánh. Task 10 từ chối run host kế tiếp của
    workspace khi run trước còn `needs_ack`."""
    h = entry.get("host") or {}
    if h.get("finalized_at") is None or h.get("acknowledged_at") is not None:
        return False
    f = h.get("final") or {}        # chốt dở (không có final): không biết gì, phải xem
    return bool(f.get("source_changed") or f.get("remote_refs_changed") is not False or f.get("warnings")
                or f.get("global_config_changed") or f.get("repos") is None)


# ---------------------------------------------------------------- clean: lệnh của người ở máy

def _host_rows(book: Path) -> list[dict]:
    try:
        names = sorted(book.glob("*.json"))
    except OSError:
        return []
    rows = [runs.book_read(book, f.stem) for f in names]
    return sorted((r for r in rows if r is not None and r.get("mode") == "host"),
                  key=lambda r: (r["submitted_at"], r["run_id"]))


def _claude_json_has(paths: list[str]) -> list[str]:
    """Đường dẫn nào trong `paths` có mục dự án trong ~/.claude.json. Chỉ đọc khoá `projects`, không in gì khác."""
    try:
        fd = os.open(Path.home() / ".claude.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as f:
            d = json.loads(f.read(50_000_000)) if stat.S_ISREG(os.fstat(f.fileno()).st_mode) else None
    except (OSError, ValueError, RecursionError):
        return []
    projects = d.get("projects") if isinstance(d, dict) else None
    return [p for p in paths if isinstance(projects, dict) and p in projects]


def _worktree_branches(src: Path) -> dict[str, str | None] | None:
    """{đường dẫn worktree (realpath, như git ghi): ref nhánh hay None} theo `git worktree list --porcelain -z`."""
    p = rundir._git(src, "worktree", "list", "--porcelain", "-z")
    if not rundir._ok(p):
        return None
    out: dict[str, str | None] = {}
    path = None
    for field in p.stdout.split(b"\0"):
        if field.startswith(b"worktree "):
            path = os.fsdecode(field[9:])
            out[path] = None
        elif field.startswith(b"branch ") and path is not None:
            out[path] = field[7:].decode(errors="replace")
    return out


def _real_dir(path: Path) -> bool | None:
    """True: thư mục thật (lstat, không phải symlink); False: có mà không phải; None: không có."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode)


def _clean_worktree(name: str, src: Path, wt: Path, branch: str, ask: Callable[[str], bool]) -> list[str]:
    """Gỡ worktree của run, và chỉ nó: đường dẫn mà git liệt kê đúng là `wt` (realpath) ở `refs/heads/<branch>`."""
    listed = _worktree_branches(src)
    here = _real_dir(wt)
    if listed is None:
        return [f"Worktree {name}: không đọc được danh sách worktree; để nguyên."] if here is not None else []
    target = os.path.realpath(wt)
    if listed.get(target, "") != f"refs/heads/{branch}":
        return [f"{wt}: không phải worktree của run; để nguyên."] if here is not None else []
    if here is None:                    # thư mục đã mất, mục quản trị còn: gỡ đúng mục đó, không prune cả repo
        ok = rundir._ok(rundir._git(src, "worktree", "remove", "--force", "--end-of-options", target))
        return [f"Worktree {name}: thư mục đã mất; " + ("đã gỡ mục của nó trong git." if ok else "gỡ mục không được.")]
    if here is False:
        return [f"Worktree {name} ({wt}): không phải thư mục thật; để nguyên."]
    dirty = rundir._status(wt)
    if dirty is None:
        return [f"Worktree {name} ({wt}): không đọc được trạng thái git; để nguyên."]
    if dirty:
        files = ", ".join(_plain_line(rundir._text(f)) for f in dirty[:5]) + (", …" if len(dirty) > 5 else "")
        q = (f"Worktree {name} ({wt}) có {len(dirty)} tệp chưa commit: {files}. "
             f"Xoá worktree cùng các tệp đó? Gõ 'xoa' để đồng ý: ")
        if not ask(_plain_line(q)):
            return [f"Worktree {name}: giữ (có tệp chưa commit)."]
        ok = rundir._ok(rundir._git(src, "worktree", "remove", "--force", "--end-of-options", target))
        return [f"Worktree {name}: " + ("đã xoá (kèm tệp chưa commit)." if ok else "xoá không được.")]
    ok = rundir._ok(rundir._git(src, "worktree", "remove", "--end-of-options", target))
    return [f"Worktree {name}: " + ("đã xoá." if ok else "xoá không được; để nguyên.")]


def _symrefs_to(src: Path, branch: str) -> list[str] | None:
    """Các ref là symref tới `refs/heads/<branch>` (như main do người làm trỏ sang nhánh agent). Hỏng thì None."""
    p = rundir._git(src, "for-each-ref", "--format=%(refname) %(symref)")
    if not rundir._ok(p):
        return None
    target = f"refs/heads/{branch}"
    return [ref for ref, _, to in (line.decode(errors="replace").partition(" ") for line in p.stdout.splitlines())
            if to == target]


def _delete_branch(name: str, src: Path, branch: str, done: str) -> list[str]:
    """`branch -D`, nhưng đọc lại symref ngay trước đó: một symref tạo trong lúc câu hỏi 'xoa' còn mở (x2) cũng làm
    main hỏng nếu xoá."""
    pointing = _symrefs_to(src, branch)
    if pointing is None:
        return [f"Nhánh {branch} của {name}: không đọc được danh sách ref; giữ."]
    if pointing:
        return [_plain_line(f"Nhánh {branch} của {name}: giữ, vì {', '.join(pointing[:5])} trỏ tới nó (symref); "
                            f"xoá nhánh thì các ref đó hỏng. Sửa các ref đó trước, rồi dọn lại.")]
    ok = rundir._ok(rundir._git(src, "branch", "-D", "--end-of-options", branch))
    return [f"Nhánh {branch} của {name}: " + (done if ok else "xoá không được.")]


def _clean_branch(name: str, src: Path, wt: Path, branch: str, ask: Callable[[str], bool],
                  heads: dict[str, str] | None, why: str, pushed: bool, tracking_moved: bool) -> list[str]:
    """`heads`: nhánh trên origin (ls-remote) hoặc None khi không hỏi được / không được hỏi (`why` nói vì sao).
    `pushed`: lần chốt cuối thấy nhánh trên origin, hay còn ref origin/<nhánh> trên máy. `tracking_moved`: origin/main
    trên máy đổi trong run cuối, nên số commit đếm theo nó có thể sai."""
    sha = rundir._sha(src, f"refs/heads/{branch}")
    if sha is None:
        return [f"Nhánh {branch} của {name}: không còn (hoặc không đọc được)."]
    if os.path.lexists(wt):
        return [f"Nhánh {branch} của {name}: giữ, vì worktree còn."]
    pointing = _symrefs_to(src, branch)     # xoá nhánh thì các ref này hỏng, và commit chỉ chúng giữ có thể mất (a1)
    if pointing is None:
        return [f"Nhánh {branch} của {name}: không đọc được danh sách ref; giữ."]
    if pointing:
        return [_plain_line(f"Nhánh {branch} của {name}: giữ, vì {', '.join(pointing[:5])} trỏ tới nó (symref); "
                            f"xoá nhánh thì các ref đó hỏng. Sửa các ref đó trước, rồi dọn lại.")]
    if heads is not None:
        # "Đã merge" chỉ khi origin/main cục bộ đúng bằng main trên origin: người làm dời được refs/remotes/origin/main
        # từ worktree của nó. `branch -d` so với HEAD của Linh, nên không dùng.
        tracked = rundir._sha(src, "refs/remotes/origin/main")
        if tracked is not None and heads.get("refs/heads/main") == tracked and rundir._ok(
                rundir._git(src, "merge-base", "--is-ancestor", sha, tracked)):
            return _delete_branch(name, src, branch, "đã xoá (đã nằm trong origin/main).")
        if f"refs/heads/{branch}" in heads:
            return [f"Nhánh {branch} của {name}: đã có trên origin; không xoá, chỉ liệt kê."]
    if pushed:                              # đã push: không bao giờ hỏi xoá, kể cả khi origin không với tới (H20)
        return [f"Nhánh {branch} của {name}: đã push lên origin (theo lần chốt hay ref origin/{branch} trên máy); "
                f"không xoá, chỉ liệt kê."]
    if heads is None:                       # không biết nhánh có trên origin không: hỏi, không giữ im mãi (N3)
        tracked = rundir._sha(src, "refs/remotes/origin/main")
        if tracked is None:
            listed = "không có origin/main trên máy để đếm commit chưa vào main"
        else:
            n = rundir._git(src, "rev-list", "--count", sha, f"^{tracked}")
            log = rundir._git(src, "log", "--format=%h %s", "-n", "5", sha, f"^{tracked}", "--")
            shown = "; ".join(_plain_line(x) for x in log.stdout.decode(errors="replace").splitlines()) \
                if rundir._ok(log) else "?"
            listed = (f"{n.stdout.decode().strip() if rundir._ok(n) else '?'} commit chưa vào origin/main trên máy"
                      + (f": {shown}" if shown else ""))
        moved = (" Lưu ý: refs/remotes/origin/main đã đổi trong lúc run (có thể do người làm), nên số commit này có "
                 "thể sai." if tracking_moved else "")
        q = (f"Nhánh {branch} của {name}: không kiểm được origin ({why}), nên không biết nhánh đã vào main hay đã có "
             f"trên origin chưa. Nhánh có {listed}.{moved} Xoá nhánh trên máy? Gõ 'xoa' để đồng ý: ")
        if not ask(_plain_line(q)):
            return [f"Nhánh {branch} của {name}: không kiểm được origin; giữ."]
        return _delete_branch(name, src, branch, "đã xoá.")
    main = heads.get("refs/heads/main")
    n = rundir._git(src, "rev-list", "--count", sha, *([f"^{main}"] if main and rundir._sha(src, main) else []))
    count = n.stdout.decode().strip() if rundir._ok(n) else "?"
    q = (f"Nhánh {branch} của {name} có {count} commit chưa vào main trên origin và chưa có trên origin. "
         f"Xoá nhánh? Gõ 'xoa' để đồng ý: ")
    if not ask(_plain_line(q)):
        return [f"Nhánh {branch} của {name}: giữ."]
    return _delete_branch(name, src, branch, "đã xoá.")


def _clean_chain(last: dict, repos: dict[str, str], ask: Callable[[str], bool], env: Mapping | None) -> list[str]:
    """`last`: `host` của run cuối của chuỗi (run_dir và nhánh chung cả chuỗi; bản trước run để biết có được gọi
    origin không)."""
    run_dir, branch = Path(last["run_dir"]), last["branch"]
    if _real_dir(run_dir) is False:
        return [f"Thư mục run {run_dir} không phải thư mục thật (symlink hay tệp); không dọn gì."]
    out: list[str] = []
    before = last.get("source_before") or {}
    for name, source in repos.items():
        if not rundir._NAME.fullmatch(name):
            out.append("Bỏ qua một repo có tên lạ trong sổ.")
            continue
        src, wt = Path(source), run_dir / name
        out += _clean_worktree(name, src, wt, branch, ask)
        try:
            now = rundir.source_state(src)
        except rundir.RunDirError:
            now = None
        b = before.get(name) if isinstance(before.get(name), dict) else {}
        safe = (now is not None and b.get("gitdir") == now["gitdir"] and last.get("git_global_before") is not None
                and rundir.git_global_state(src, env) == last["git_global_before"])
        heads = rundir.remote_heads(src, env=env) if safe else None
        why = ("ls-remote tới origin hỏng" if safe else
               "cấu hình git của repo hay cấu hình git chung đã đổi từ lúc run bắt đầu, hoặc không so được; "
               "khi đó không gọi origin")
        final = last.get("final") if isinstance(last.get("final"), dict) else {}
        pushed = ((final.get("remote_branch") or {}).get(name) == "present"
                  or rundir._sha(src, f"refs/remotes/origin/{branch}") is not None)
        moved = "tracking" in ((final.get("source_changed_parts") or {}).get(name) or [])
        out += _clean_branch(name, src, wt, branch, ask, heads, why, pushed, moved)
    left: list[str] = []
    try:
        os.rmdir(run_dir)
        out.append(f"Thư mục run {run_dir}: đã xoá.")
    except FileNotFoundError:
        pass
    except OSError as e:
        if e.errno in (errno.ENOTEMPTY, errno.EEXIST):
            try:
                fd = os.open(run_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
                try:
                    left = sorted(os.listdir(fd))
                finally:
                    os.close(fd)
            except OSError:
                left = []
            shown = ", ".join(_plain_line(x) for x in left[:20]) + (", …" if len(left) > 20 else "")
            out.append(f"Thư mục run {run_dir} còn: {shown}. Không xoá; xem rồi tự xoá nếu muốn.")
        else:
            out.append(f"Thư mục run {run_dir}: không xoá được.")
    places = [str(run_dir)] + [str(run_dir / n) for n in repos if rundir._NAME.fullmatch(n)]
    for p in places:
        proj = _project_dir(p)
        if os.path.lexists(proj):
            out.append(f"Còn thư mục dự án của Claude: {proj} (không xoá; tự xoá nếu muốn).")
    for p in _claude_json_has(places):
        out.append(f"Còn mục dự án {p} trong ~/.claude.json (không sửa; tự gỡ nếu muốn).")
    return out


def clean(book: Path, target: str, *, ask: Callable[[str], bool], now: float,
          env: Mapping | None = None) -> list[str]:
    """Dọn worktree, nhánh và thư mục run của một run (`target` là mã run) hay của mọi run `host` đã chốt (`--all`).
    Trả các dòng in cho Linh, tiếng Việt. `ask(câu hỏi)` True nghĩa là Linh đồng ý. Từ chối khi chuỗi còn run đang
    chạy hay còn phiên người làm giữ khoá chuỗi."""
    rows = _host_rows(book)
    out: list[str] = []
    if target == "--all":
        chains = list(dict.fromkeys(r["chain"] for r in rows if r["host"].get("finalized_at") is not None))
        try:
            bad = [f.name for f in sorted(book.glob("*.json")) if runs.book_read(book, f.stem) is None]
        except OSError:
            bad = []
        if bad:
            out.append(_plain_line(f"Bỏ qua {len(bad)} dòng sổ không đọc được (hỏng, sai khuôn hay quá lớn): "
                                   f"{', '.join(bad[:10])}" + (", …" if len(bad) > 10 else "") + "."))
    else:
        e = runs.book_read(book, target) if isinstance(target, str) else None
        path = runs._file(book, target) if isinstance(target, str) else None
        if e is None and path is not None and os.path.lexists(path):
            return [_plain_line(f"Dòng sổ của run {target} không đọc được (hỏng, sai khuôn hay quá lớn): {path}. "
                                "Không dọn gì.")]
        if e is None or e.get("mode") != "host":
            return [_plain(f"Không có run host tên {target} trong sổ.")]
        chains = [e["chain"]]
    for chain in chains:
        if any(runs.book_running(r, now) for r in rows if r["chain"] == chain):
            out.append(f"Chuỗi {chain}: còn run đang chạy; không dọn.")
            continue
        with chain_lock(chain, 0) as got:
            if not got:
                out.append(f"Chuỗi {chain}: phiên người làm còn sống, hay một lượt nối tiếp đang được tạo (giữ khoá "
                           "chuỗi); không dọn.")
                continue
            # Mục 13: đọc lại trong khoá. Lượt nối tiếp ghi sổ trong khoá này (gateway._start_host), nên dòng nào
            # chen vào giữa lần kiểm ở trên và lúc giành khoá đều thấy ở đây.
            members = [r for r in _host_rows(book) if r["chain"] == chain]
            if not members or any(runs.book_running(r, now) for r in members):
                out.append(f"Chuỗi {chain}: còn run đang chạy; không dọn.")
                continue
            repos: dict[str, str] = {}
            for r in members:
                for name, spec in r["host"]["repos"].items():
                    repos.setdefault(name, spec["source"])
            out.append(f"Chuỗi {chain}:")
            out += _clean_chain(members[-1]["host"], repos, ask, env)
            out += _remove_private(members)
    if target == "--all":
        out += _orphan_dirs(book)
    if not chains:
        out.append("Không có run nào để dọn.")
    return out


def _remove_private(members: list[dict]) -> list[str]:
    """Mục 15: xoá `CHAIN_LOCKS/<run>.d` (bản chép lời nhắc, dấu bước của cổng) của mọi run trong chuỗi đã dọn.
    `shutil.rmtree` không đi theo symlink (bản dùng fd trên Linux); thư mục gốc là symlink thì nó từ chối."""
    out = []
    for r in members:
        d = CHAIN_LOCKS / f"{r['run_id']}.d"
        if not os.path.lexists(d):
            continue
        try:
            shutil.rmtree(d)
            out.append(f"Thư mục riêng của cổng {d}: đã xoá.")
        except OSError:
            out.append(f"Thư mục riêng của cổng {d}: không xoá được; tự xoá nếu muốn.")
    return out


def _orphan_dirs(book: Path) -> list[str]:
    """Mục 23: thư mục run dưới `RUNS_ROOT` không có dòng sổ (gateway dừng giữa `rundir.create` và `book_write`).
    Không gỡ gì tự động: chỉ in hai lệnh git cho Linh tự chạy ở repo thật."""
    try:
        dirs = sorted(e.name for e in os.scandir(runs.RUNS_ROOT)
                      if e.is_dir(follow_symlinks=False) and runs._REF.fullmatch(e.name))
    except OSError:
        return []
    out = []
    for name in dirs:
        if os.path.lexists(book / f"{name}.json"):
            continue
        run_dir = runs.RUNS_ROOT / name
        try:
            repos = sorted(e.name for e in os.scandir(run_dir)
                           if e.is_dir(follow_symlinks=False) and rundir._NAME.fullmatch(e.name))
        except OSError:
            repos = []
        out.append(_plain_line(f"Thư mục run {run_dir} không có dòng sổ (gateway dừng giữa lúc tạo worktree và ghi "
                               "sổ). Không dọn tự động; xem rồi chạy ở repo thật của từng repo:"))
        out += [_plain_line(f"  git -C <thư mục repo thật> worktree remove {run_dir / n}") for n in repos]
        out.append(_plain_line(f"  git -C <thư mục repo thật> branch -D agent/{name}"))
    return out
