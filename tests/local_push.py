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


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL).stdout


def _inside(path: str, root: Path) -> Path:
    """`path` phải là đường dẫn tuyệt đối đã chuẩn (không symlink, không `..`, không URL) và nằm trong `root`."""
    if not os.path.isabs(path) or os.path.realpath(path) != path or root not in Path(path).parents:
        raise Unsafe(f"not a canonical path inside the test directory: {path!r}")
    return Path(path)


def _plain_repo(git_dir: Path) -> None:
    """Không symlink nào và không alternates: push không đọc hay ghi ra ngoài thư mục git đã kiểm."""
    if (git_dir / "objects" / "info" / "alternates").exists() or any(p.is_symlink() for p in git_dir.rglob("*")):
        raise Unsafe(f"symlink or alternates in {git_dir}")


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
    _inside(repo, root)
    _plain_repo(_inside(_git("-C", repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip(), root))
    env = dict(os.environ)
    guarded = all(env.get(k) == v for k, v in PUSH_BLOCK.items())
    target = _inside(_destination(Path(repo), remote, guarded), root)
    if _git(f"--git-dir={target}", "rev-parse", "--is-bare-repository", "--path-format=absolute",
            "--git-common-dir").split("\n")[:2] != ["true", str(target)]:
        raise Unsafe(f"not a bare repository: {target}")
    _plain_repo(target)
    if guarded:
        for k in PUSH_BLOCK:
            del env[k]
    env["GIT_ALLOW_PROTOCOL"] = "file"
    subprocess.run(["git", "-C", repo, "push", "-q", "--no-verify", "--no-recurse-submodules",
                    "--receive-pack=git-receive-pack", *(["-u"] if set_upstream else []), remote, *refspecs],
                   env=env, check=True, capture_output=True, stdin=subprocess.DEVNULL)
