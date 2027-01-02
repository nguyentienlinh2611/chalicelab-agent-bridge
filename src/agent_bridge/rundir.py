"""Lớp git của thư mục run (workspace `host`): fetch, tạo và gỡ worktree, ghim trạng thái, bảng đầu nhánh, xuất một
commit cho người soát chỉ đọc.

Thứ duy nhất module này thêm vào repo thật là nhánh `agent/<run>`, mục worktree của nó và ref `origin/main` do fetch.
Nhánh đang mở, index và tệp chưa commit của checkout chính không bao giờ đổi:
- mọi lệnh git chạy với `GIT_OPTIONAL_LOCKS=0` (status không ghi lại index), `core.fsmonitor=false` và
  `core.hooksPath=/dev/null` (không hook nào của repo chạy), stdin là /dev/null, có hạn, cả nhóm tiến trình bị giết khi
  quá hạn;
- fetch chỉ ghi `refs/remotes/origin/main` (`--refmap=`: không theo `remote.origin.fetch`): không FETCH_HEAD,
  không tag, không submodule, không gc;
- không bao giờ `-B` hay `--force` lên một nhánh đã có; nhánh chỉ bị xoá khi tên bắt đầu bằng `agent/`;
- xoá thư mục chỉ bằng `git worktree remove` cộng `os.rmdir`, không bao giờ `shutil.rmtree`.

Chữ của `RunDirError` là câu tiếng Anh cố định: không mang đầu ra của git, đường dẫn hay URL của remote.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import time
import threading
from collections.abc import Mapping
from pathlib import Path

# GIT_NO_REPLACE_OBJECTS, GIT_GRAFT_FILE: worktree dùng chung ref với repo thật, nên người làm chạy được `git replace`
# (hay ghi info/grafts) từ worktree của mình; không có hai biến này thì log, diff, ls-tree, cat-file cho thấy nội dung
# khác với commit thật mà rev-parse vẫn trả (R38).
# PATH cố định: PATH của Linh mở đầu bằng ~/.local/bin, nơi người làm ghi được; git tìm ssh và lệnh con theo PATH (x4).
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1",
           "GIT_GRAFT_FILE": "/dev/null", "PATH": "/usr/bin:/bin"}
# core.commitGraph=false: objects/info/commit-graph giữ cây gốc và cha của mỗi commit, git đọc mà không kiểm, và người
# làm ghi được nó từ worktree (thư mục chung); một graph giả làm log/diff/status cho thấy cây khác commit thật.
GIT_FLAGS = ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.commitGraph=false")
# Mọi lệnh tới origin (fetch, ls-remote): người làm ghi được .git/config chung (và cấu hình git chung của Linh) từ
# worktree của nó, nên chương trình mà git chạy để nói với remote phải được ghim ở dòng lệnh, nơi thắng mọi tệp cấu
# hình: không upload-pack, ssh hay `ext::` do người làm chọn chạy trong môi trường của gateway.
# upload-pack ghim bằng `--upload-pack` sau lệnh con, không bằng `-c remote.origin.uploadpack=`: khoá đó git lấy giá
# trị ĐẦU TIÊN đọc được (cấu hình repo thắng dòng lệnh, đo 15/12/2026 với git 2.53). core.sshCommand và
# protocol.ext.allow lấy giá trị cuối, nên `-c` thắng.
REMOTE_FLAGS = ("-c", "core.sshCommand=/usr/bin/ssh", "-c", "protocol.ext.allow=never")
UPLOAD_PACK = "--upload-pack=git-upload-pack"
# Biến làm git đọc repo khác với `-C <đường dẫn>`, hay chạy chương trình khác (GIT_EXEC_PATH đổi nơi git tìm lệnh con
# như git-upload-pack): bỏ khỏi env của người gọi. Cùng lý do, bỏ mọi GIT_SSH* (thắng core.sshCommand) và GIT_CONFIG*
# (chèn cấu hình, đổi tệp cấu hình). Biến cho thông tin đăng nhập (DBUS_SESSION_BUS_ADDRESS cho `gh`, GIT_ASKPASS,
# SSH_AUTH_SOCK, GH_TOKEN) giữ nguyên.
_REPO_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
              "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_EXEC_PATH")
_DROP_PREFIXES = ("GIT_SSH", "GIT_CONFIG")
GIT_TIMEOUT = 60        # giây, cho lệnh git cục bộ
EXPORT_TIMEOUT = 300    # giây, cho cả lần xuất một commit
LIST_MAX = 200          # dòng commit, tệp dở, tệp trong diff --stat
_HEX40 = re.compile(r"[0-9a-f]{40}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")          # như gateway.NAME
_BRANCH = re.compile(r"agent/[A-Za-z0-9][A-Za-z0-9._-]{0,79}")   # agent/<mã run>, mã run như runs._REF
_AGENT_NAMES = {b"AGENTS.md", b".mcp.json"}     # cùng mọi CLAUDE*.md (_is_agent_file)
_AGENT_DIRS = {b".claude", b".codex"}
_AGENT_SPECS = (":(glob)**/.claude/**", ":(glob)**/.codex/**", ":(glob)**/CLAUDE*.md", ":(glob)**/AGENTS.md",
                ":(glob)**/.mcp.json")
IGNORED_SHOWN = 20      # tên tệp chỉ dẫn agent bị .gitignore hiện trong kế hoạch
_CHUNK = 1 << 20


class RunDirError(Exception):
    repo: str | None = None     # repo làm hỏng một phép đọc nhiều repo (`heads`), khi biết


def _trusted_git(candidates: tuple[str, ...] = ("/usr/bin/git", "/bin/git")) -> str | None:
    """Tệp git đầu tiên là tệp thường và người dùng này không ghi được. Không bao giờ tìm theo PATH: PATH của Linh
    mở đầu bằng ~/.local/bin, nơi người làm ghi được (a13)."""
    for path in candidates:
        try:
            st = os.stat(path)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and not os.access(path, os.W_OK):
            return path
    return None


GIT = _trusted_git()    # mọi argv của module, và của finalize, dùng đúng tệp này


def _git_bin() -> str:
    if GIT is None:
        raise RunDirError("no trusted git binary: neither /usr/bin/git nor /bin/git is a regular file that this "
                          "user cannot write")
    return GIT


def _env(env: Mapping | None) -> dict:
    out = {k: v for k, v in (os.environ if env is None else env).items()
           if k not in _REPO_VARS and not k.startswith(_DROP_PREFIXES)}
    out.update(GIT_ENV)
    return out


def _kill(p: subprocess.Popen) -> None:
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        pass


def _run(argv: list[str], *, timeout: float, env: Mapping | None = None) -> subprocess.CompletedProcess | None:
    """Chạy một lệnh, stdin /dev/null, nhóm tiến trình riêng. Quá hạn thì giết cả nhóm (git fetch có ssh con) và trả
    None; không chạy được cũng None. Mã thoát khác 0 thì người gọi tự xử lý."""
    try:
        p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             env=env, start_new_session=True)
    except OSError:
        return None
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill(p)
        p.communicate()
        return None
    return subprocess.CompletedProcess(argv, p.returncode, out, b"")


def _git(path: Path | str, *args: str, timeout: float = GIT_TIMEOUT,
         env: Mapping | None = None) -> subprocess.CompletedProcess | None:
    return _run([_git_bin(), *GIT_FLAGS, "-C", str(path), *args], timeout=timeout, env=_env(env))


# Khoá cấu hình của repo (phạm vi local và worktree, kể cả tệp include) làm lệnh tới origin chạy một chương trình hay
# nói với chỗ khác (I3): người làm ghi được .git/config chung từ worktree của nó. Không ghim được hết ở dòng lệnh:
# `-c credential.helper=` xoá luôn helper chung của Linh (gh), url.*.insteadOf không có giá trị "tắt". Nên tìm và từ
# chối. core.sshCommand và remote.origin.uploadpack đã ghim ở dòng lệnh (REMOTE_FLAGS, UPLOAD_PACK).
_RISKY = re.compile(rb"(url|credential|http|protocol)\..*|core\.(gitproxy|askpass|alternaterefscommand)"
                    rb"|remote\.origin\.(vcs|proxy|proxyauthmethod|receivepack)", re.S)
# Phần `config` (và khoá cấu hình chung) nằm trong dòng sổ run, mà người làm điều khiển tên khoá (tiểu mục là chữ tuỳ
# ý): trần theo byte JSON ensure_ascii như sổ ghi (N2).
CONFIG_NAME_MAX = 100       # byte mỗi tên; dài hơn thì thành <mục>.*.<khoá>#<băm>
CONFIG_BYTES_MAX = 100_000  # byte cả phần; phần còn lại gộp vào khoá `…`


def _config_scopes(path: Path | str, scopes: tuple[bytes, ...],
                   env: Mapping | None = None) -> dict[bytes, list[bytes]] | None:
    """{khoá: [giá trị]} của cấu hình git trong các phạm vi `scopes`, kể cả tệp include. Hỏng thì None."""
    p = _git(path, "config", "--list", "--show-scope", "--includes", "-z", env=env)
    if not _ok(p):
        return None
    out: dict[bytes, list[bytes]] = {}
    items = p.stdout.split(b"\0")
    for scope, kv in zip(items[::2], items[1::2]):
        if scope in scopes:
            key, _, value = kv.partition(b"\n")
            out.setdefault(key, []).append(scope + b"\0" + value)
    return out


def _local_config(path: Path | str) -> dict[bytes, list[bytes]] | None:
    """Cấu hình repo phạm vi local và worktree, kể cả tệp include."""
    return _config_scopes(path, (b"local", b"worktree"))


def git_global_keys(source: Path | str | None = None, env: Mapping | None = None) -> dict[str, str] | None:
    """Như phần `config` của source_state, cho cấu hình git chung (phạm vi global, kể cả include): finalize so với lúc
    tạo run để `finish` nêu khoá chung nào đổi (N3). Hỏng thì None."""
    cfg = _config_scopes(source if source is not None else "/", (b"global",), env)
    return None if cfg is None else _config_digest(cfg)


def shown_key(key: bytes | str) -> str:
    """Tên khoá để báo ra ngoài máy, không có tiểu mục (url.<địa chỉ có thể mang mật khẩu>.insteadof thành
    url.*.insteadof). Tên đã rút gọn (`…#<băm>`) giữ phần băm."""
    text = _text(key) if isinstance(key, bytes) else key
    m = _SHORT_TAIL.search(text)    # khoá git không có `#` ở phần cuối: đuôi này chỉ có ở tên đã rút gọn
    tail = m.group() if m else ""
    parts = text[:len(text) - len(tail)].split(".")
    return (f"{parts[0]}.*.{parts[-1]}" if len(parts) > 2 else ".".join(parts)) + tail


_SHORT_TAIL = re.compile(r"#[0-9a-f]{12}\Z")


def risky_config(path: Path | str) -> list[str] | None:
    """Khoá `_RISKY` có trong cấu hình của repo (tên đã bỏ tiểu mục), [] khi không có, None khi không đọc được."""
    cfg = _local_config(path)
    return None if cfg is None else sorted({shown_key(k) for k in cfg if _RISKY.fullmatch(k.lower())})


# Khoá mà mọi giá trị có mặt đều làm một `git push` không nêu đích đi nơi khác, đẩy thêm ref khác hay chạy chương trình lạ.
_PUSH_KEYS = (b"remote.origin.push", b"remote.origin.mirror")
_PUSH_DEFAULTS = {b"nothing", b"current", b"upstream", b"tracking", b"simple"}     # `matching` đẩy cả main


def push_redirected(path: Path | str, branch: str = "") -> bool | None:
    """Cấu hình hiệu lực ở `path` (mọi phạm vi, kể cả include) có làm `git push` không nêu remote hay ref đi nơi khác
    `origin` và nhánh cùng tên không. `branch`: nhánh của run, "" khi chưa có nhánh nào để xét. Chỉ nhận đúng `origin`, không
    dò xem remote khác có cùng đích không. None khi không đọc được."""
    cfg = _config_scopes(path, (b"system", b"global", b"local", b"worktree"))
    if cfg is None:
        return None
    b = b"branch." + branch.encode() + b"."
    only = {b"remote.pushdefault": {b"origin"}, b"push.default": _PUSH_DEFAULTS,
            **({b + b"remote": {b"origin"}, b + b"pushremote": {b"origin"},
                b + b"merge": {b"refs/heads/" + branch.encode()}} if branch else {})}
    values = {k: [v.partition(b"\0")[::2] for v in vs] for k, vs in cfg.items()}      # [(phạm vi, giá trị)]
    return (any(k in values for k in _PUSH_KEYS)
            or any(v not in ok for k, ok in only.items() for _, v in values.get(k, ()))
            # lệnh ssh của chính người vận hành (global) thì được, như các khoá `_RISKY`
            or any(scope in (b"local", b"worktree") for scope, _ in values.get(b"core.sshcommand", ())))


def shared_risky(path: Path | str) -> dict[bytes, list[bytes]] | None:
    """Khoá `_RISKY` và core.sshCommand ở phạm vi system và global, có hiệu lực ở `path`, kèm giá trị: chỉ để so hai nơi trong
    bộ nhớ, không bao giờ đưa ra ngoài. None khi không đọc được."""
    cfg = _config_scopes(path, (b"system", b"global"))
    return None if cfg is None else {k: v for k, v in cfg.items()
                                     if _RISKY.fullmatch(k.lower()) or k == b"core.sshcommand"}


def is_worktree_of(wt: Path, source: Path, branch: str) -> bool | None:
    """`wt` có đúng là worktree của `source` tại đúng đường dẫn đó (không symlink), đang ở nhánh `branch` không. None khi git
    không trả lời."""
    want = os.fsencode(wt)
    if not _BRANCH.fullmatch(branch) or os.path.realpath(want) != want or not os.path.isdir(want):
        return False
    here = _git(wt, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir", "--absolute-git-dir")
    main = _git(source, "rev-parse", "--path-format=absolute", "--git-common-dir")
    head = _git(wt, "symbolic-ref", "--quiet", "HEAD")
    if not _ok(here) or not _ok(main) or head is None or head.returncode not in (0, 1):     # 1: HEAD tách rời
        return None
    top, common, own = (here.stdout.split(b"\n") + [b"", b""])[:3]
    try:        # `<gitdir>/gitdir` là đường về (có thể tương đối): mục worktree này phải là của chính `wt`
        back = Path(os.fsdecode(own), "gitdir").read_bytes().removesuffix(b"\n")
        back = os.path.normpath(os.path.join(own, back))
    except OSError:
        back = b""
    return (top == want and common == main.stdout.removesuffix(b"\n") and os.path.dirname(own) == common + b"/worktrees"
            and back == want + b"/.git" and head.stdout == f"refs/heads/{branch}\n".encode())


def _remote_git(path: Path | str, *args: str, timeout: float = GIT_TIMEOUT,
                env: Mapping | None = None) -> subprocess.CompletedProcess | None:
    """Một lệnh tới origin (`fetch` hay `ls-remote`, args[0]) với chương trình nói với remote đã ghim. Cấu hình repo
    có khoá `_RISKY` (hay không đọc được) thì không chạy, trả None. `timeout` tính từ lúc gọi, cả phần đọc cấu hình
    trên máy: lệnh mạng chỉ còn phần sau đó, hết thì không chạy."""
    end = time.monotonic() + timeout
    if risky_config(path) != []:
        return None
    timeout = end - time.monotonic()
    if timeout <= 0:
        return None
    cmd, *rest = args
    return _run([_git_bin(), *GIT_FLAGS, *REMOTE_FLAGS, "-C", str(path), cmd, UPLOAD_PACK, *rest], timeout=timeout,
                env=_env(env))


def _ok(p: subprocess.CompletedProcess | None) -> bool:
    return p is not None and p.returncode == 0


def _sha(path: Path | str, rev: str) -> str | None:
    """SHA 40 hex của một commit, None khi không có."""
    p = _git(path, "rev-parse", "--verify", "--quiet", "--end-of-options", rev + "^{commit}")
    sha = p.stdout.decode().strip() if _ok(p) else ""
    return sha if _HEX40.fullmatch(sha) else None


def _check_branch(branch: str) -> None:
    if not isinstance(branch, str) or not _BRANCH.fullmatch(branch) or branch.endswith(".lock") or ".." in branch:
        raise RunDirError("the branch name is not an agent branch")


def _check_base(base: str) -> None:
    if not isinstance(base, str) or not _HEX40.fullmatch(base):
        raise RunDirError("the base is not a 40-hex commit")


def fetch(source: Path, *, timeout: int = 45, env: Mapping | None = None) -> str:
    """Đưa `refs/remotes/origin/main` về đúng `main` trên origin và trả SHA của nó. Hỏng hay quá hạn là lỗi: không bao
    giờ trả một origin/main cũ."""
    err = RunDirError(f"fetching {Path(source).name} failed; the run is refused")
    risky = risky_config(source)
    if risky is None:
        raise err
    if risky:
        raise RunDirError(f"the git settings of repository {Path(source).name} (.git/config or a file it includes) "
                          f"have keys that could run a program or redirect origin when fetching: {', '.join(risky)}. "
                          "The run is refused; the user removes them on the server (git config --unset) and tries "
                          "again")
    # --refmap= (I2): không có nó, git áp thêm `remote.origin.fetch` của cấu hình repo lên ref vừa lấy; với
    # `+refs/heads/*:refs/heads/*` (Linh tự đặt, hay người làm cài vào .git/config chung) lần fetch này ép mọi nhánh
    # cục bộ không đang mở theo origin, và commit chưa push chỉ còn trong reflog.
    p = _remote_git(source, "fetch", "--refmap=", "--no-write-fetch-head", "--no-auto-gc", "--no-tags",
                    "--no-recurse-submodules", "origin", "+refs/heads/main:refs/remotes/origin/main", timeout=timeout,
                    env=env)
    if not _ok(p):
        raise err
    sha = _sha(source, "refs/remotes/origin/main")
    if sha is None:
        raise err
    return sha


def _undo(made: list[tuple[Path, Path, str]], branch: str) -> None:
    """Gỡ những gì chính lời gọi `create` này đã tạo, theo thứ tự ngược. `run_dir` vừa được tạo bằng mkdir độc quyền,
    nên mọi worktree dưới nó là của lời gọi này. Nhánh chỉ bị xoá khi worktree đã đi và nhánh vẫn ở đúng `base`
    (update-ref so sánh rồi xoá, một bước)."""
    for source, wt, base in reversed(made):
        if os.path.lexists(wt):
            _git(source, "worktree", "remove", "--force", "--end-of-options", str(wt))
        if not os.path.lexists(wt):
            _git(source, "update-ref", "-d", f"refs/heads/{branch}", base)


def create(run_dir: Path, repos: dict[str, dict], branch: str) -> None:
    """Một worktree cho mỗi repo, `run_dir/<tên>`, trên nhánh mới `branch` từ `base`. Hỏng giữa chừng thì gỡ mọi
    worktree và nhánh vừa tạo, xoá `run_dir`, rồi ném."""
    _check_branch(branch)
    run_dir = Path(run_dir)
    if not run_dir.is_absolute():
        raise RunDirError("the run directory is not an absolute path")
    if not isinstance(repos, dict) or not repos:
        raise RunDirError("no repository was given")
    plan = []
    for name, spec in repos.items():
        if not isinstance(name, str) or not _NAME.fullmatch(name) or not isinstance(spec, dict):
            raise RunDirError("a repository entry is not valid")
        source = Path(str(spec.get("source", "")))
        if not source.is_absolute():
            raise RunDirError("a repository source is not an absolute path")
        _check_base(spec.get("base"))
        plan.append((name, source, spec["base"]))
    try:
        run_dir.parent.mkdir(parents=True, exist_ok=True)
        os.mkdir(run_dir, 0o700)
    except FileExistsError:
        raise RunDirError("the run directory already exists") from None
    except OSError:
        raise RunDirError("creating the run directory failed") from None
    made: list[tuple[Path, Path, str]] = []
    try:
        for name, source, base in plan:
            wt = run_dir / name
            exists = _git(source, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}")
            if exists is None or exists.returncode != 1:     # 0: nhánh đã có; khác: không đọc được repo
                raise RunDirError(f"the branch for {name} already exists or the repository cannot be read")
            made.append((source, wt, base))                  # từ đây nhánh (nếu có) là do lời gọi này tạo
            if not _ok(_git(source, "worktree", "add", "-b", branch, str(wt), base)):
                raise RunDirError(f"creating the worktree for {name} failed")
    except BaseException:
        _undo(made, branch)
        try:
            os.rmdir(run_dir)
        except OSError:
            pass
        raise


def remove(source: Path, worktree: Path, branch: str) -> None:
    """Gỡ worktree rồi xoá nhánh. Dùng khi CAO chắc chắn không nhận run: worktree còn sạch, nên không `--force`."""
    _check_branch(branch)
    if not _ok(_git(source, "worktree", "remove", "--end-of-options", str(worktree))):
        raise RunDirError("removing the worktree failed")
    if not _ok(_git(source, "branch", "-D", "--end-of-options", branch)):
        raise RunDirError("deleting the branch failed")


def _status(path: Path | str) -> list[bytes] | None:
    """Đường dẫn (byte) mà `status` liệt kê: tệp đã sửa, đã xoá, mới và không bị .gitignore."""
    p = _git(path, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    if not _ok(p):
        return None
    return [f[3:] for f in p.stdout.split(b"\0") if len(f) > 3]


def remove_if_empty(source: Path, worktree: Path, base: str, branch: str) -> bool:
    """Không có commit mới và không có tệp dở thì gỡ worktree và nhánh, trả True. Còn lại giữ nguyên, trả False."""
    _check_branch(branch)
    _check_base(base)
    head = _git(worktree, "symbolic-ref", "--quiet", "HEAD")
    if not _ok(head) or head.stdout.decode().strip() != f"refs/heads/{branch}":
        return False
    if _sha(worktree, "HEAD") != base or _sha(source, f"refs/heads/{branch}") != base:
        return False
    if _status(worktree) != []:
        return False
    if not _ok(_git(source, "worktree", "remove", "--end-of-options", str(worktree))):
        return False        # vừa có tệp mới: git từ chối gỡ worktree không sạch, nên giữ
    if not _ok(_git(source, "update-ref", "-d", f"refs/heads/{branch}", base)):
        raise RunDirError("deleting the branch failed")      # chỉ xoá khi nhánh vẫn ở base
    return True


def _entry(root_fd: int, rel: bytes) -> bytes:
    """Giá trị của một mục trong digest: sha256 nội dung (O_NOFOLLOW ở mọi cấp), chữ của symlink, hay `deleted`."""
    parts = rel.split(b"/")
    fds: list[int] = []
    try:
        d = root_fd
        for comp in parts[:-1]:
            d = os.open(comp, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=d)
            fds.append(d)
        name = parts[-1]
        st = os.stat(name, dir_fd=d, follow_symlinks=False)
        if stat.S_ISLNK(st.st_mode):
            return b"symlink " + hashlib.sha256(os.readlink(name, dir_fd=d)).hexdigest().encode()
        if stat.S_ISDIR(st.st_mode):
            return b"directory"
        if not stat.S_ISREG(st.st_mode):
            return b"special"
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=d)
        fds.append(fd)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return b"special"
        h = hashlib.sha256()
        while chunk := os.read(fd, _CHUNK):
            h.update(chunk)
        return b"file " + h.hexdigest().encode()
    except FileNotFoundError:
        return b"deleted"
    except OSError:
        return b"unreadable"
    finally:
        for fd in reversed(fds):
            os.close(fd)


def _ignored_agent(path: Path | str) -> list[bytes] | None:
    """Tệp chỉ dẫn agent (.claude/, .codex/, CLAUDE*.md, AGENTS.md, .mcp.json) mà .gitignore che: Claude Code vẫn đọc
    chúng (I4). Hỏng thì None."""
    p = _git(path, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--", *_AGENT_SPECS)
    if not _ok(p):
        return None
    return sorted(f for f in p.stdout.split(b"\0") if f and _is_agent_file(f))


def state(worktree: Path, base: str) -> dict:
    """`{"head", "dirty", "digest", "ignored_agent"}` của một worktree. digest phủ base, head, mỗi tệp đã sửa hay mới
    (không bị .gitignore) và mỗi tệp chỉ dẫn agent bị .gitignore, cùng nội dung của nó. ignored_agent: tên các tệp chỉ
    dẫn agent bị .gitignore (tối đa IGNORED_SHOWN, thêm một dòng đếm phần còn lại). Không ghi gì vào repo."""
    _check_base(base)
    head = _sha(worktree, "HEAD")
    paths = _status(worktree)
    ignored = _ignored_agent(worktree)
    err = RunDirError(f"reading the worktree state of {Path(worktree).name} failed")    # tên thư mục = tên repo
    if head is None or paths is None or ignored is None:
        raise err
    h = hashlib.sha256(b"base " + base.encode() + b"\0head " + head.encode() + b"\0")
    try:
        root = os.open(worktree, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        raise err from None
    try:
        for rel in sorted(set(paths) | set(ignored)):
            h.update(rel + b"\0" + _entry(root, rel) + b"\0")
    finally:
        os.close(root)
    shown = [_text(f)[:200] for f in ignored[:IGNORED_SHOWN]]
    if len(ignored) > IGNORED_SHOWN:
        shown.append(f"(+{len(ignored) - IGNORED_SHOWN} more)")
    return {"head": head, "dirty": len(paths), "digest": "sha256:" + h.hexdigest(), "ignored_agent": shown}


# %(symref): một ref biến thành symref (main -> agent/<run>) giữ nguyên objectname, nên phải băm cả đích của nó.
_REF_FORMAT = "--format=%(refname)%00%(objectname)%00%(symref)"


# Ref của các run, ngoài phép so: nhánh agent/* trên máy, và bản theo dõi của chúng sau khi run push
# (refs/remotes/<remote>/agent/*, spec 18.4). Remote có "/" trong tên không khớp: ref của nó vẫn được băm.
_RUN_HEADS = re.compile(rb"refs/heads/agent/")
_RUN_TRACKING = re.compile(rb"refs/remotes/[^/\x00]+/agent/")


def _refs_digest(source: Path | str, *patterns: str, skip: re.Pattern | None = None) -> str:
    p = _git(source, "for-each-ref", _REF_FORMAT, *patterns)
    if not _ok(p):
        raise RunDirError("reading the repository state failed")
    lines = sorted(x for x in p.stdout.split(b"\n") if x and not (skip and skip.match(x)))
    return "sha256:" + hashlib.sha256(b"\n".join(lines)).hexdigest()


# Tệp trong thư mục .git chung mà git của Linh đọc ở lệnh kế tiếp: cấu hình riêng worktree, loại trừ và thuộc tính
# (che tệp mới, đổi bộ lọc), grafts và sparse-checkout (đổi thứ git cho thấy). Không gồm thứ git tự ghi trong lúc làm
# việc bình thường (index, packed-refs, info/refs, commit-graph), và không gồm tệp `config`: `git push -u` của run ghi
# `branch.agent/<run>.*` vào đó (spec 18.4), nên nội dung của nó được so theo từng khoá ở phần `config` của
# `source_state` (core.fsmonitor, core.hooksPath, alias chạy chương trình vẫn hiện ở đó; chú thích và khoảng trắng
# thì không).
_GITDIR_FILES = (b"config.worktree", b"info/exclude", b"info/attributes", b"info/grafts", b"info/sparse-checkout")
_HOOKS_MAX = 2000


def _open_dir(root_fd: int, rel: bytes) -> int:
    d = root_fd
    for comp in rel.split(b"/"):
        nd = os.open(comp, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=d)
        if d != root_fd:
            os.close(d)
        d = nd
    return d


def _gitdir_digest(source: Path | str) -> str:
    """sha256 của các tệp trong `_GITDIR_FILES` và tên cùng nội dung mọi thứ dưới `hooks/`, trong thư mục .git chung.
    Không đi theo symlink ở cấp nào (symlink thì băm chữ đích của nó); tệp không có ghi là `absent`."""
    p = _git(source, "rev-parse", "--path-format=absolute", "--git-common-dir")
    common = p.stdout.rstrip(b"\n") if _ok(p) else b""
    if not common.startswith(b"/"):
        raise RunDirError("reading the repository state failed")
    try:
        root = os.open(common, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        raise RunDirError("reading the repository state failed") from None
    h = hashlib.sha256()

    def add(rel: bytes) -> bytes:
        e = _entry(root, rel)
        h.update(rel + b"\0" + (b"absent" if e == b"deleted" else e) + b"\0")
        return e

    try:
        for rel in _GITDIR_FILES:
            add(rel)
        todo, seen = [b"hooks"], 0
        while todo:
            rel = todo.pop()
            if add(rel) != b"directory":
                continue
            try:
                fd = _open_dir(root, rel)
            except OSError:
                h.update(rel + b"\0unreadable\0")
                continue
            try:
                names = sorted(os.fsencode(n) for n in os.listdir(fd))
            finally:
                os.close(fd)
            seen += len(names)
            if seen > _HOOKS_MAX:                 # một thư mục khổng lồ không làm treo việc chốt run
                h.update(b"too many entries\0")
                break
            todo.extend(rel + b"/" + n for n in reversed(names))
    finally:
        os.close(root)
    return "sha256:" + h.hexdigest()


def source_state(source: Path) -> dict:
    """`{"head", "branch", "status", "refs", "tracking", "gitdir", "config"}` của checkout chính. Chỉ đọc, không ghi
    gì. config: {khoá cấu hình của repo: băm giá trị}, để `finish` nói khoá nào đổi (I3).
    head, branch, status: nhánh đang mở và tệp chưa commit (tên và trạng thái, không đọc nội dung tệp).
    refs, gitdir: phần dùng chung với mọi worktree, người làm ghi được từ worktree của nó (R41): ref của Linh (commit
    lên main, stash) và tệp trong thư mục .git chung (hook, info/exclude; tệp `config` thì ở phần `config`).
    Bản ghi của mã trước 19/12/2026 có băm `gitdir` gồm cả tệp `config`: nó không bao giờ bằng băm mới, nên được đọc
    là "gitdir đã đổi" (không gọi origin), không làm hỏng việc chốt."""
    head = _sha(source, "HEAD") or ""
    ref = _git(source, "symbolic-ref", "--quiet", "--short", "HEAD")
    branch = ref.stdout.decode(errors="replace").strip() if _ok(ref) else ""
    # --untracked-files=all ghi rõ: .git/config dùng chung với worktree, người làm đặt được status.showUntrackedFiles
    st = _git(source, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if ref is None or not _ok(st):              # ref None: quá hạn; mã 1 của symbolic-ref là HEAD tách rời
        raise RunDirError("reading the repository state failed")
    # refs: nhánh, tag, stash, notes, replace dùng chung mà git của Linh đọc; trừ refs/heads/agent/* (nhánh các run).
    # tracking: refs/remotes/*, riêng ra vì fetch được phép ghi; người làm dời được origin/main của Linh, và `clean`
    # dựa vào nó để biết "đã merge". Chỉ báo: một lần fetch của Linh trong lúc run cũng hiện ra (R41 chấp nhận).
    # Trừ refs/remotes/<remote>/agent/*: dấu vết của chính lần push nhánh run.
    cfg = _local_config(source)
    if cfg is None:
        raise RunDirError("reading the repository state failed")
    return {"head": head, "branch": branch, "status": "sha256:" + hashlib.sha256(st.stdout).hexdigest(),
            "refs": _refs_digest(source, "refs/heads", "refs/tags", "refs/stash", "refs/notes", "refs/replace",
                                 skip=_RUN_HEADS),
            "tracking": _refs_digest(source, "refs/remotes", skip=_RUN_TRACKING), "gitdir": _gitdir_digest(source),
            "config": _config_digest(cfg)}


def _json_size(text: str) -> int:
    return len(json.dumps(text)) - 2


def _config_name(key: bytes) -> str:
    """Tên khoá tối đa CONFIG_NAME_MAX byte trong sổ; dài hơn thì <mục>.*.<khoá>#<12 hex băm tên đầy đủ>."""
    name = _text(key)
    if _json_size(name) <= CONFIG_NAME_MAX:
        return name
    short = f"{shown_key(key)}#{hashlib.sha256(key).hexdigest()[:12]}"
    return short if _json_size(short) <= CONFIG_NAME_MAX else "#" + hashlib.sha256(key).hexdigest()[:12]


def _config_digest(cfg: dict[bytes, list[bytes]]) -> dict[str, str]:
    """{tên khoá: 16 hex sha256 của khoá và các giá trị}. Không lưu giá trị (có thể là token). Quá CONFIG_BYTES_MAX
    byte thì các khoá còn lại gộp vào khoá `…`: vẫn thấy đổi, không biết khoá nào."""
    out: dict[str, str] = {}
    rest, size, full = hashlib.sha256(), 0, False
    for key in sorted(cfg):
        digest = hashlib.sha256(key + b"\0" + b"\0".join(cfg[key])).hexdigest()
        name = _config_name(key)
        cost = _json_size(name) + 24
        if not full and (name in out or size + cost <= CONFIG_BYTES_MAX):
            size += 0 if name in out else cost
            out[name] = hashlib.sha256((out.get(name, "") + digest).encode()).hexdigest()[:16]
        else:
            full = True
            rest.update(digest.encode())
    if full:
        out["…"] = rest.hexdigest()[:16]
    return out


def _is_agent_file(rel: bytes) -> bool:
    parts = rel.split(b"/")
    name = parts[-1]
    return (name in _AGENT_NAMES or (name.startswith(b"CLAUDE") and name.endswith(b".md"))
            or any(p in _AGENT_DIRS for p in parts))


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace")


def heads(run_dir: Path, repos: dict, branch: str) -> dict[str, dict]:
    """Bảng đầu nhánh: cho mỗi repo base, đầu nhánh, các commit, diff --stat, tệp dở và tệp chỉ dẫn agent đã đổi."""
    _check_branch(branch)
    out = {}
    for name, spec in repos.items():
        source, base = Path(spec["source"]), spec["base"]
        _check_base(base)
        wt = Path(run_dir) / name
        head = _sha(source, f"refs/heads/{branch}")
        # Git hỏng hay quá hạn là lỗi, không phải một bảng trống: agent_files rỗng phải nghĩa là "không đổi".
        err = RunDirError(f"reading the branch table for {name} failed")
        err.repo = name
        commits, diff_stat, changed = [], "", []
        if head is not None:
            log = _git(source, "log", "--no-show-signature", "--no-color", f"--max-count={LIST_MAX}",
                       "--format=%H %s", f"{base}..{head}")
            stat_ = _git(source, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--stat",
                         f"--stat-count={LIST_MAX}", base, head)
            names = _git(source, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z",
                         base, head)
            if not (_ok(log) and _ok(stat_) and _ok(names)):
                raise err
            commits = _text(log.stdout).splitlines()[:LIST_MAX]
            diff_stat = _text(stat_.stdout)
            changed = [f for f in names.stdout.split(b"\0") if f]
        try:    # không dùng `is_dir()`: từ Python 3.14 nó trả False cả khi không được phép nhìn, tức đọc thành "sạch"
            dirty = _status(wt) if stat.S_ISDIR(os.stat(wt).st_mode) else []
        except (FileNotFoundError, NotADirectoryError):
            dirty = []
        except OSError:
            raise err from None
        if dirty is None:
            raise err
        agent = sorted({_text(f) for f in changed + dirty if _is_agent_file(f)})
        out[name] = {"base": base, "head": head, "commits": commits, "diff_stat": diff_stat,
                     "uncommitted": [_text(f) for f in dirty[:LIST_MAX]], "agent_files": agent}
    return out


def branch_has(source: Path, base: str, branch: str, sha: str) -> bool | None:
    """`sha` có là một commit của nhánh `branch` kể từ `base` không, đi theo cha đầu (`rev-list --first-parent
    base..branch`): commit của người khác mà nhánh gộp vào bằng `git merge` không tính. Giới hạn: nhánh được rebase
    hay fast-forward lên một commit của người khác thì commit đó nằm trên chuỗi cha đầu và được tính (đồ thị không
    phân biệt được hai trường hợp). None khi không đọc được (nhánh không còn, thiếu object, tên lạ, quá hạn)."""
    if not (isinstance(branch, str) and _BRANCH.fullmatch(branch) and isinstance(base, str)
            and _HEX40.fullmatch(base) and isinstance(sha, str) and _HEX40.fullmatch(sha)):
        return None
    p = _git(source, "rev-list", "--first-parent", f"{base}..refs/heads/{branch}")
    return sha.encode() in p.stdout.split() if _ok(p) else None


def branch_log(source: Path, branch: str) -> set[str] | None:
    """Mọi commit mà nhánh `branch` từng trỏ tới, theo reflog của nó: gồm cả commit đã bỏ khỏi nhánh bằng `--amend`,
    `reset` hay rebase, và điểm tạo nhánh. None khi không đọc được hay nhánh không có reflog (git tạo reflog cùng nhánh,
    nên không có nghĩa là nó đã mất hay bị tắt)."""
    if not (isinstance(branch, str) and _BRANCH.fullmatch(branch)):
        return None
    p = _git(source, "rev-list", "--walk-reflogs", f"refs/heads/{branch}")
    return set(p.stdout.decode().split()) or None if _ok(p) else None


def _safe_parts(rel: bytes) -> list[bytes]:
    parts = rel.split(b"/")
    if any(p in (b"", b".", b"..") or p.lower() == b".git" for p in parts):
        raise RunDirError("the commit holds a path that cannot be exported")
    return parts


def export_tree(source: Path, head: str, dest_fd: int) -> dict:
    """Ghi nội dung đúng commit `head` vào thư mục đã mở `dest_fd` (phải rỗng). Đọc bằng `ls-tree -r -z` và
    `cat-file --batch`, nên `export-ignore` không có tác dụng. Mọi tệp và thư mục tạo bằng `O_EXCL`/`mkdirat` dưới
    `dest_fd`, không đi theo symlink nào. Symlink thành tệp thường chứa `[symlink] -> <đích>`; submodule không xuất."""
    _check_base(head)
    try:
        if os.listdir(dest_fd):
            raise RunDirError("the export directory is not empty")
    except OSError:
        raise RunDirError("the export directory cannot be read") from None
    p = _git(source, "ls-tree", "-r", "-z", "--full-tree", head)
    if not _ok(p):
        raise RunDirError("listing the commit failed")
    blobs, symlinks, submodules = [], [], []
    for rec in p.stdout.split(b"\0"):
        if not rec:
            continue
        meta, _, rel = rec.partition(b"\t")
        mode, kind, oid = meta.split(b" ")
        if kind == b"commit":
            submodules.append(_text(rel))
            continue
        if kind != b"blob":
            raise RunDirError("the commit holds an entry that cannot be exported")
        blobs.append((mode, oid, _safe_parts(rel), rel))
    try:
        proc = subprocess.Popen([_git_bin(), *GIT_FLAGS, "-C", str(source), "cat-file", "--batch"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=_env(None), start_new_session=True)
    except OSError:
        raise RunDirError("reading the commit content failed") from None
    timer = threading.Timer(EXPORT_TIMEOUT, _kill, (proc,))
    timer.start()

    def feed() -> None:
        try:
            for _, oid, _, _ in blobs:
                proc.stdin.write(oid + b"\n")
            proc.stdin.close()
        except OSError:
            pass

    writer = threading.Thread(target=feed, daemon=True)
    writer.start()
    # Chỉ giữ fd của chuỗi thư mục từ `dest_fd` tới thư mục của tệp đang ghi: `ls-tree -r` liệt kê mỗi cây con liền một
    # khối, nên số fd mở bằng độ sâu, không bằng số thư mục. Thứ tự khác thì `mkdir` gặp EEXIST và việc xuất hỏng.
    path: list[bytes] = []
    stack = [dest_fd]
    files = 0
    try:
        for mode, oid, parts, rel in blobs:
            header = proc.stdout.readline().split(b" ")
            if len(header) != 3 or header[0] != oid or header[1] != b"blob":
                raise RunDirError("reading the commit content failed")
            size = int(header[2])
            want = parts[:-1]
            keep = 0
            while keep < min(len(path), len(want)) and path[keep] == want[keep]:
                keep += 1
            while len(path) > keep:
                path.pop()
                os.close(stack.pop())
            for name in want[keep:]:
                os.mkdir(name, 0o755, dir_fd=stack[-1])
                stack.append(os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                                     dir_fd=stack[-1]))
                path.append(name)
            d = stack[-1]
            perm = 0o755 if mode == b"100755" else 0o644
            fd = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, perm,
                         dir_fd=d)
            try:
                if mode == b"120000":
                    os.write(fd, b"[symlink] -> ")
                    symlinks.append(_text(rel))
                left = size
                while left:
                    chunk = proc.stdout.read(min(left, _CHUNK))
                    if not chunk:
                        raise RunDirError("reading the commit content failed")
                    view = memoryview(chunk)
                    while view:
                        view = view[os.write(fd, view):]
                    left -= len(chunk)
            finally:
                os.close(fd)
            if proc.stdout.read(1) != b"\n":
                raise RunDirError("reading the commit content failed")
            files += 1
        if proc.wait(timeout=EXPORT_TIMEOUT) != 0:
            raise RunDirError("reading the commit content failed")
    except (OSError, ValueError):
        raise RunDirError("writing the export failed") from None
    finally:
        timer.cancel()
        if proc.poll() is None:
            _kill(proc)
            proc.wait()
        proc.stdout.close()
        writer.join(timeout=5)
        for fd in stack[1:]:
            os.close(fd)
    return {"files": files, "symlinks": symlinks, "submodules": submodules}


def containers() -> list[str] | None:
    """Mã các container đang chạy (`docker ps -q --no-trunc`, hạn 10 giây). Hỏng thì None."""
    p = _run(["docker", "ps", "-q", "--no-trunc"], timeout=10)
    return p.stdout.decode(errors="replace").split() if _ok(p) else None


_GH_PART = r"[A-Za-z0-9._-]{1,100}"
_GITHUB_URL = re.compile(rf"(?:https://github\.com/|git@github\.com:)({_GH_PART})/({_GH_PART})")


def origin_github(source: Path, env: Mapping | None = None) -> tuple[str, str] | None:
    """(chủ, tên) của repo GitHub mà `origin` trỏ tới, theo `git remote get-url origin` (không gọi mạng). Chỉ nhận
    `https://github.com/<chủ>/<tên>[.git]` và `git@github.com:<chủ>/<tên>[.git]`; mọi dạng khác (có userinfo, cổng,
    `ssh://`, `ext::`, host khác, dấu `/` cuối, tên toàn dấu chấm) là None. Kết quả chỉ để dựng path cho `gh api`."""
    p = _git(source, "remote", "get-url", "origin", env=env)
    if not _ok(p):
        return None
    lines = p.stdout.decode(errors="replace").splitlines()
    return _github_repo(lines[0]) if len(lines) == 1 else None


def origin_target(source: Path, env: Mapping | None = None) -> str | None:
    """"chủ/tên" chữ thường khi `origin` có đúng một địa chỉ fetch VÀ đúng một địa chỉ push (địa chỉ git thật sự dùng,
    sau insteadOf và pushInsteadOf, không gọi mạng), cả hai là cùng một repo GitHub theo dạng của `origin_github`.
    "" khi không phải vậy. None khi git không trả lời: chưa biết. Không trả địa chỉ nào ra ngoài."""
    names = set()
    for push in ((), ("--push",)):
        p = _git(source, "remote", "get-url", *push, "--all", "origin", env=env)
        if not _ok(p):
            return None
        # cả đầu ra là một địa chỉ: dòng thứ hai làm `fullmatch` trượt
        got = _github_repo(p.stdout.decode(errors="replace").removesuffix("\n"))
        if got is None:
            return ""
        names.add("/".join(got).lower())
    return names.pop() if len(names) == 1 else ""


def _github_repo(url: str) -> tuple[str, str] | None:
    m = _GITHUB_URL.fullmatch(url)
    if m is None:
        return None
    owner, name = m.group(1), m.group(2)
    if name.endswith(".git"):
        name = name[:-4]
    if not name or any(set(x) <= {"."} for x in (owner, name)):
        return None
    return owner, name


def _heads(lines: list[bytes]) -> dict[str, str]:
    """{tên ref: SHA} của các dòng `refs/heads/*` trong câu trả lời `ls-remote`."""
    out = {}
    for line in lines:
        sha, _, ref = line.partition(b"\t")
        if ref.startswith(b"refs/heads/") and _HEX40.fullmatch(sha.decode(errors="replace")):
            out[ref.decode(errors="replace")] = sha.decode()
    return out


def remote_view(source: Path, *, timeout: float = 20, env: Mapping | None = None) -> dict | None:
    """Một lần `git ls-remote origin` cho mọi câu hỏi về origin ở một thời điểm: `{"digest", "heads"}`. digest: sha256
    (64 hex, chữ thường) của mọi dòng, đã sắp xếp; đổi khi bất kỳ ref nào trên origin đổi, không phụ thuộc thứ tự git
    in; sổ run giữ nó, nên cách tính không được đổi. heads: như `remote_heads`. Hỏng hay quá hạn thì None."""
    p = _remote_git(source, "ls-remote", "origin", timeout=timeout, env=env)
    if not _ok(p):
        return None
    lines = p.stdout.splitlines()
    return {"digest": hashlib.sha256(b"\n".join(sorted(lines))).hexdigest(), "heads": _heads(lines)}


def remote_heads(source: Path, *, timeout: int = 20, env: Mapping | None = None) -> dict[str, str] | None:
    """{tên ref: SHA} của mọi nhánh trên origin (`ls-remote --heads`, đã ghim chương trình tới remote). Hỏng thì None."""
    p = _remote_git(source, "ls-remote", "--heads", "origin", timeout=timeout, env=env)
    return _heads(p.stdout.splitlines()) if _ok(p) else None


def branch_head(source: Path | str, branch: str, remote: str, *, timeout: float = 20,
                env: Mapping | None = None) -> str | None:
    """Commit của một nhánh trên `remote` (tên remote của `source`, hay một URL), không ghi gì. "" khi remote trả lời mà
    không có nhánh đó, None khi không hỏi được."""
    ref = f"refs/heads/{branch}"
    p = _remote_git(source, "ls-remote", remote, ref, timeout=timeout, env=env)
    return _heads(p.stdout.splitlines()).get(ref, "") if _ok(p) else None


def git_global_state(source: Path | str | None = None, env: Mapping | None = None) -> str:
    """sha256 của cấu hình git chung của người dùng, phần git đọc thêm vào cấu hình của repo: các tệp
    (`~/.gitconfig`, `$XDG_CONFIG_HOME/git/config`; `_env` bỏ GIT_CONFIG_GLOBAL nên git không đọc tệp đó; tệp cuối không đi theo symlink, không có thì
    ghi `absent`) cộng đầu ra của `git config --global --includes --list --show-origin` (nên tệp được include, kể cả
    includeIf theo repo `source`, cũng tính). Người làm ghi được các tệp đó; `finalize` không gọi origin khi số này đổi.
    Không đọc cấu hình hệ thống (/etc/gitconfig cần quyền root)."""
    e = os.environ if env is None else env
    home = Path(e.get("HOME") or Path.home())
    xdg = Path(e.get("XDG_CONFIG_HOME") or home / ".config")
    files = [home / ".gitconfig", xdg / "git" / "config"]
    h = hashlib.sha256()
    for f in files:
        try:
            d = os.open(f.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        except OSError:
            entry = b"absent"
        else:
            try:
                entry = _entry(d, os.fsencode(f.name))
            finally:
                os.close(d)
        h.update(os.fsencode(str(f)) + b"\0" + (b"absent" if entry == b"deleted" else entry) + b"\0")
    p = _git(source if source is not None else "/", "config", "--global", "--includes", "--list", "-z",
             "--show-origin", env=env)
    h.update(b"rc " + (b"none" if p is None else str(p.returncode).encode()) + b"\0" + (p.stdout if p else b""))
    return "sha256:" + h.hexdigest()
