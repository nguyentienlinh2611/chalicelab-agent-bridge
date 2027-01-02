"""Giao đúng một commit đã soát tới đúng nhánh của run trên repo GitHub đã ghim (AB-PAR-2D).

CHƯA NỐI VÀO ĐÂU: không module nào nhập nó, không có khoá cấu hình, và người gọi phải tự đưa `transport`; module không có sẵn
cái nào chạm mạng. Người làm ở mức `pr`/`merge` vẫn tự push như trước. Một mình nó KHÔNG phải hàng rào bảo mật.

Đầu vào, đều do cổng đưa, không bao giờ lấy từ chữ của agent, hộp hay PR:
- `entry`: dòng sổ run đáng tin, mang mức giao đã duyệt và bản ghim ID (`identity.of_chain`);
- `approval`: bằng chứng duyệt của đúng MỘT lượt soát, đúng các khoá
  `{"version": 1, "workspace", "run_id", "step", "attempt", "verdict": "APPROVE", "content_digest",
    "repos": {tên: {"commit", "tree"}}}`, `content_digest` là của bản soát mà lượt đó đọc (`review_store`).
  Tệp kết quả do hộp ghi không có `attempt` nên không dùng được làm bằng chứng. Module xét bằng chứng có gắn đúng không,
  không xét được ai viết ra nó: cổng phải tự dựng nó từ lượt soát do chính cổng cấp.

`prepare` chỉ đọc. `deliver` gọi lại `prepare`, rồi chạy một `git push` không ép, một refspec, từ một repo bare riêng:
- repo đó không có hook hay remote, chỉ mượn kho object của nguồn qua alternates, nên git không đọc `.git/config`,
  `config.worktree` hay hook của nguồn. Object bị sửa thì bên nhận tự băm lại và không nhận;
- tệp git đã kiểm (`rundir.GIT`), môi trường dựng từ đầu (không HOME, proxy, askpass, ssh, GIT_* nào của tiến trình này), không
  cấu hình chung hay hệ thống, chỉ giao thức https, không theo chuyển hướng HTTP. Không có thông tin đăng nhập nào.

Mỗi (workspace, run, repo, commit) chỉ được thử một lần: tên thư mục repo bare đó là dấu giữ chỗ, có ngay trước khi gọi `transport` và
không bao giờ bị xoá ở đây, kể cả khi tiến trình chết. Kết quả không rõ thì nói là không rõ, không tự thử lại.

Lỗi là `Refused` hay `rundir.RunDirError`, chữ cố định, không mang URL hay đầu ra của git.
"""
from __future__ import annotations

import os
import re
import secrets
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import NamedTuple

from agent_bridge import hostexec, identity, review_store, rundir, runs
from agent_bridge.hostexec import Refused

ROOT = "delivery-v1"
TIMEOUT = 120           # giây, cho cả lần push
DELIVERED, REJECTED, UNKNOWN = "delivered", "rejected", "unknown"
_CODE_REVIEW = re.compile(r"review-[1-9][0-9]?")        # không phải lượt soát kế hoạch hay lượt hỏi
# HOME phải có và không tồn tại: thiếu HOME thì curl tìm ~/.netrc theo /etc/passwd. LC_ALL: `_outcome` đọc chữ của git.
ENV = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
       "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_ATTR_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
       "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": "/dev/null", "GIT_ALLOW_PROTOCOL": "https"}
FLAGS = (*rundir.GIT_FLAGS, "-c", "http.followRedirects=false", "-c", "credential.helper=")
_OWN_CONFIG = {b"core.repositoryformatversion", b"core.filemode", b"core.bare"}      # thứ `git init` ghi

Transport = Callable[[list[str], dict[str, str], float], "subprocess.CompletedProcess | None"]


class Prepared(NamedTuple):
    repo: str
    remote: str
    commit: str
    tree: str
    ref: str

    @property
    def refspec(self) -> str:
        return f"{self.commit}:{self.ref}"


def prepare(entry: Mapping, repo: str, step: str, attempt: str, approval: Mapping) -> Prepared:
    """Đích và refspec của `repo`, sau khi mọi thứ của CẢ run còn khớp nhau. Không ghi gì, không gọi mạng."""
    if not (isinstance(entry, dict) and entry.get("mode") == "host" and runs._book_ok(entry, entry.get("run_id"))):
        raise Refused("the run record is not valid")
    host = entry["host"]
    if hostexec.deliver_level(entry) == "branch":
        raise Refused("the approved delivery level does not allow publishing")
    # Lượt nối tiếp dùng nhánh của run đầu chuỗi: chưa nhận ở đây.
    if host["branch"] != f"agent/{entry['run_id']}":
        raise Refused("the branch is not the branch of this run")
    if not isinstance(repo, str) or repo not in host["repos"]:
        raise Refused("the repository is not part of this run")
    try:
        pins = identity.of_chain([entry])
    except ValueError:
        pins = None
    if pins is None or {n: p["path"] for n, p in pins.items()} != {n: r["source"] for n, r in host["repos"].items()}:
        raise Refused("the pinned repository identity is missing, damaged or for other repositories")

    bound = {"version": 1, "workspace": entry["workspace"], "run_id": entry["run_id"], "step": step, "attempt": attempt,
             "verdict": "APPROVE"}
    if not (isinstance(step, str) and _CODE_REVIEW.fullmatch(step) and isinstance(approval, dict)
            and approval.keys() == bound.keys() | {"repos", "content_digest"}
            and all(approval[k] == v for k, v in bound.items())):
        raise Refused("there is no approval for exactly this review attempt")
    manifest = review_store.load(entry, step, attempt, approval["repos"])["manifest"]
    if manifest["content_digest"] != approval["content_digest"]:
        raise Refused("the approval is for other review content")

    sources = {n: Path(p["path"]) for n, p in pins.items()}
    try:
        identity.worktrees(pins, sources, Path(host["run_dir"]), host["branch"])
    except identity.IdentityError as e:
        raise Refused(f"repository {e.repo}: {identity.WHY[e.code]}") from None
    ref = f"refs/heads/{host['branch']}"
    for n, want in approval["repos"].items():
        if rundir._sha(sources[n], ref) != want["commit"]:
            raise Refused(f"the run branch is not at the reviewed commit in {n}")
    want = approval["repos"][repo]
    if want["commit"] == host["repos"][repo]["base"]:
        raise Refused("the run has no new commit in this repository")
    return Prepared(repo, f"https://{identity.HOST}/{pins[repo]['canonical']}.git", want["commit"], want["tree"], ref)


def deliver(entry: Mapping, repo: str, step: str, attempt: str, approval: Mapping, *, transport: Transport) -> str:
    """Một lần push duy nhất qua `transport(argv, env, timeout)`; trả `DELIVERED`, `REJECTED` (remote không đổi) hay `UNKNOWN`
    (có thể đã tới nơi: phải đọc remote). `transport` phải giết tiến trình khi quá hạn và trả None, như `rundir._run`.
    Ném trước khi gọi `transport` nghĩa là chưa gửi gì."""
    want = prepare(entry, repo, step, attempt, approval)
    key = (ROOT, entry["workspace"], entry["run_id"], repo)
    try:
        fd = review_store.private_dir(key, create=True)
        try:
            _claim(fd, hostexec.PRIVATE.joinpath(*key), want, Path(entry["host"]["repos"][repo]["source"]))
        finally:
            os.close(fd)
    except (OSError, ValueError):
        raise Refused("the delivery store is not safe") from None
    argv = [*_git(hostexec.PRIVATE.joinpath(*key, want.commit)), "push", "--porcelain", "--no-verify", "--no-follow-tags",
            "--no-signed", "--recurse-submodules=no", "--receive-pack=git-receive-pack", "--", want.remote, want.refspec]
    try:
        return _outcome(transport(argv, dict(ENV), TIMEOUT), want.refspec)
    except Exception:  # noqa: BLE001 — đã gọi transport: không biết nó tới đâu, và chữ của lỗi có thể mang địa chỉ
        return UNKNOWN


def _git(git_dir: Path) -> list[str]:
    return [rundir._git_bin(), *FLAGS, f"--git-dir={git_dir}"]


def _claim(fd: int, folder: Path, want: Prepared, source: Path) -> None:
    """Dựng repo bare riêng dưới tên tạm rồi đổi tên thành `<commit>`: ai đổi được tên thì giữ lượt giao duy nhất. Hỏng trước
    đó thì bản dở ở lại và lượt giao chưa bị dùng."""
    used = Refused("a delivery of this commit was already attempted; read the remote branch to learn its result")
    if review_store._exists(fd, want.commit):
        raise used
    common = rundir._git(source, "rev-parse", "--path-format=absolute", "--git-common-dir")
    objects = common.stdout.removesuffix(b"\n") + b"/objects" if rundir._ok(common) else b""
    if not objects.startswith(b"/") or b"\n" in objects:
        raise Refused("the object store of the repository could not be read")
    stage = f".stage-{secrets.token_hex(8)}"
    os.mkdir(stage, 0o700, dir_fd=fd)
    git = _git(folder / stage)

    def run(*args: str) -> bytes | None:
        p = rundir._run([*git, *args], timeout=rundir.GIT_TIMEOUT, env=dict(ENV))
        return p.stdout if rundir._ok(p) else None

    if run("init", "-q", "--bare", "--template=", "--object-format=sha1", "--ref-format=files") is None:
        raise Refused("the isolated repository could not be made")
    (folder / stage / "objects/info/alternates").write_bytes(objects + b"\n")
    # Cấu hình hiệu lực phải đúng là thứ `git init` vừa ghi cộng `FLAGS`, không thêm khoá nào từ nơi khác.
    config = (run("config", "--list", "--show-scope", "--name-only", "-z") or b"").split(b"\0")
    seen = {(scope, key) for scope, key in zip(config[::2], config[1::2]) if scope != b"command"}
    if seen != {(b"local", k) for k in _OWN_CONFIG}:
        raise Refused("the isolated repository has unexpected git settings")
    if run("rev-parse", "--verify", "--quiet", "--end-of-options", want.commit + "^{tree}") != f"{want.tree}\n".encode():
        raise Refused("the reviewed commit and tree could not be read")
    try:
        os.rename(stage, want.commit, src_dir_fd=fd, dst_dir_fd=fd)     # đích đã có thì không rỗng: ENOTEMPTY
    except OSError:
        if review_store._exists(fd, want.commit):
            raise used from None
        raise
    os.fsync(fd)


def _outcome(p: subprocess.CompletedProcess | None, refspec: str) -> str:
    """Chỉ nhận câu trả lời trọn vẹn của git cho đúng refspec này; thiếu, thừa hay lạ ở đâu cũng là `UNKNOWN`."""
    lines = p.stdout.split(b"\n") if p is not None else []
    if len(lines) != 4 or not lines[0].startswith(b"To ") or lines[2:] != [b"Done", b""]:
        return UNKNOWN
    flag, _, rest = lines[1].partition(b"\t")
    pushed, _, summary = rest.partition(b"\t")
    if pushed != refspec.encode():
        return UNKNOWN
    if p.returncode == 0 and flag in (b"*", b" ", b"="):        # nhánh mới, tiến thẳng, đã ở đúng commit
        return DELIVERED
    if p.returncode == 1 and flag == b"!" and summary.startswith((b"[rejected] ", b"[remote rejected] ")):
        return REJECTED
    return UNKNOWN
