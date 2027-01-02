"""CHỈ DÀNH CHO TEST. `git push` của fixture vào một bare repo tạm, cả khi tiến trình test mang `PUSH_BLOCK`.

Lớp chặn push của mức `branch` (`hostexec.PUSH_BLOCK`) theo env vào lệnh kiểm, nên `git push` thường của fixture đi tới
URL chết. `local_push` chỉ bỏ ba biến đó trong bản sao env của MỘT lệnh push, sau khi đã xác minh repo nguồn và đích đều
nằm trong `root`. Mọi lệnh git xác minh chạy bằng env còn nguyên. Không dùng cho test kiểm chính lớp chặn."""
import os
import subprocess
from pathlib import Path

from agent_bridge.hostexec import PUSH_BLOCK

_REDIRECTS = ("GIT_DIR", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE",
              "GIT_CONFIG")                  # chỉ `git config` đọc GIT_CONFIG, `git push` thì không: bước xác minh sẽ mù
_KEYS = r"^(url\..*\.(insteadof|pushinsteadof)|remote\..*\.(url|pushurl))$"


class Unsafe(Exception):
    """Đích hay nguồn không chứng minh được là cục bộ trong `root`: không push."""


def _git(*args: str, env: dict | None = None) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, env=env).stdout


def _inside(path: str, root: Path) -> Path:
    """`path` phải là đường dẫn tuyệt đối đã chuẩn (không symlink, không `..`, không URL) và nằm trong `root`."""
    if not os.path.isabs(path) or os.path.realpath(path) != path or root not in Path(path).parents:
        raise Unsafe(f"not a canonical path inside the test directory: {path!r}")
    return Path(path)


def _plain_repo(git_dir: Path) -> None:
    """Không symlink nào và không alternates: push không đọc hay ghi ra ngoài thư mục git đã kiểm."""
    if (git_dir / "objects" / "info" / "alternates").exists() or any(p.is_symlink() for p in git_dir.rglob("*")):
        raise Unsafe(f"symlink or alternates in {git_dir}")


def _follow(base: Path, value: str, root: Path) -> Path:
    """Đường dẫn ghi trong metadata git (tương đối thì từ `base`): không đi qua symlink, phải dừng trong `root`."""
    path = base
    for part in Path(value).parts:                # phần "/" đầu của đường tuyệt đối thay cả `base`
        path = path.parent if part == ".." else path / part
        if path.is_symlink():
            raise Unsafe(f"symlink on a git metadata path: {path}")
    return _inside(str(path), root)


def _source(repo: Path, root: Path, env: dict | None = None) -> None:
    """Thư mục git riêng và common dir của `repo`. Đọc tệp trên đĩa trước, vì git trả đường dẫn đã giải symlink.
    `env`: env của git khi đối chiếu, mặc định là env của tiến trình."""
    try:
        git_dir = _follow(repo, ".git", root)
        if not git_dir.is_dir():                                  # linked worktree: tệp "gitdir: <đường dẫn>"
            key, _, value = git_dir.read_text().partition(" ")
            if key != "gitdir:":
                raise Unsafe(f"not a gitfile: {git_dir}")
            git_dir = _follow(repo, value.rstrip("\r\n"), root)
        common = git_dir
        if os.path.lexists(git_dir / "commondir"):
            pointer = _follow(git_dir, "commondir", root).read_text()
            common = _follow(git_dir, pointer.rstrip("\r\n"), root)
    except (OSError, UnicodeError) as e:
        raise Unsafe(f"cannot read the git metadata of {repo}: {e}") from e
    seen = _git("-C", str(repo), "rev-parse", "--path-format=absolute", "--absolute-git-dir", "--git-common-dir",
                env=env)
    if seen.split("\n")[:2] != [str(git_dir), str(common)]:
        raise Unsafe(f"git uses another git directory than {git_dir} with {common}: {seen!r}")
    for d in {git_dir, common}:
        _plain_repo(d)


def _destination(repo: Path, remote: str, guarded: bool) -> str:
    """Đích mà `git push <remote>` sẽ dùng khi không còn lớp chặn. `remote` là `origin` hay đường dẫn tuyệt đối."""
    out = subprocess.run(["git", "-C", str(repo), "config", "--show-scope", "--null", "--get-regexp", _KEYS],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if out.returncode not in (0, 1):                             # 1: không khoá nào khớp
        raise Unsafe(f"cannot read the git config: {out.stderr}")
    fields = out.stdout.split("\0")
    found: dict[str, list[str]] = {"url": [], "pushurl": []}
    for scope, entry in zip(fields[::2], fields[1::2]):
        key, _, value = entry.partition("\n")
        if key.startswith("url."):
            raise Unsafe(f"URL rewriting is configured: {key.rsplit('.', 1)[1]}")
        if guarded and scope == "command" and key == PUSH_BLOCK["GIT_CONFIG_KEY_0"] \
                and value == PUSH_BLOCK["GIT_CONFIG_VALUE_0"]:
            continue
        name, _, kind = key.removeprefix("remote.").rpartition(".")
        if name != "origin":
            raise Unsafe(f"unexpected remote: {name!r}")
        found[kind].append(value)
    if os.path.isabs(remote):
        return remote
    if remote != "origin" or len(found["url"]) != 1 or len(found["pushurl"]) > 1:
        raise Unsafe(f"unknown or ambiguous remote {remote!r}: {found}")
    return (found["pushurl"] or found["url"])[0]


def local_push(repo, root, *refspecs: str, remote="origin", set_upstream: bool = False) -> None:
    """`git push` từ `repo` tới `remote`, cả hai phải nằm trong `root` (thư mục tạm của test). Chỉ giao thức `file`."""
    repo, root, remote = str(repo), Path(root), str(remote)
    if os.path.realpath(root) != str(root) or root == Path(root.anchor):
        raise Unsafe(f"not a test directory: {root}")
    if not refspecs or any(r.startswith("-") for r in refspecs):
        raise Unsafe(f"bad refspecs: {refspecs}")
    if any(k in os.environ for k in _REDIRECTS):
        raise Unsafe("git is redirected by the environment")
    _source(_inside(repo, root), root)
    env = dict(os.environ)
    guarded = all(env.get(k) == v for k, v in PUSH_BLOCK.items())
    target = _inside(_destination(Path(repo), remote, guarded), root)
    if os.path.lexists(target / ".git"):                   # receive-pack thử `<đích>/.git` trước chính `<đích>`
        raise Unsafe(f"the destination has its own .git: {target}")
    if _git(f"--git-dir={target}", "rev-parse", "--is-bare-repository", "--path-format=absolute",
            "--absolute-git-dir", "--git-common-dir").split("\n")[:3] != ["true", str(target), str(target)]:
        raise Unsafe(f"not a bare repository: {target}")
    _plain_repo(target)
    if guarded:
        for k in PUSH_BLOCK:
            del env[k]
    env["GIT_ALLOW_PROTOCOL"] = "file"
    subprocess.run(["git", "-C", repo, "push", "-q", "--no-verify", "--no-recurse-submodules",
                    "--receive-pack=git-receive-pack", *(["-u"] if set_upstream else []), remote, *refspecs],
                   env=env, check=True, capture_output=True, stdin=subprocess.DEVNULL)
