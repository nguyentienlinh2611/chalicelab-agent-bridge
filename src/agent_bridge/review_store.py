"""Bản soát bất biến theo (workspace, run, bước, lượt) — AB-PAR-2B.

CHƯA NỐI VÀO ĐÂU: chỉ `delivery.py` nhập nó, mà không gì nhập `delivery.py` (`test_only_delivery_uses_the_store`).
`review/` chung của workspace (`hostexec.snapshot`) vẫn là đường duy nhất đang chạy và không đổi.

Chỗ lưu: `hostexec.PRIVATE/review-v1/<workspace>/<run>/<bước>/<lượt>/` gồm `manifest.json` và `content/` (`<repo>/`,
`<repo>.diff`, `<repo>.commits` như `review/`). Hộp không thấy thư mục này, và dọn run (`<run>.d`) không đụng tới nó.

- Đường dẫn chỉ ghép từ định danh đã kiểm; người gọi không đưa đường dẫn, không có glob. `entry` là dòng sổ run đáng
  tin, `expected` là `{repo: {"commit", "tree"}}` cho đúng các repo của run.
- Xuất bản một lần: dựng trong `.stage-<ngẫu nhiên>` rồi đổi tên vào chỗ. Khoá đã có (hay thua cuộc đua) thì cùng danh
  tính trả bản đã có, khác thì từ chối. Bản đã xuất bản không bao giờ bị ghi lại hay xoá.
- Không xoá gì: bản dựng dở (lỗi, chết giữa chừng, thua cuộc đua) ở lại. Kho chỉ lớn lên; chưa có chính sách giữ.
- Manifest chỉ mô tả nội dung. Nó không mang VERDICT, chấp thuận hay quyền nào.

STATE phải có sẵn và riêng tư; kho không tạo nó.

Giới hạn: các thư mục phía trên STATE được tin, không kiểm. Tiến trình cùng uid ở ngoài hộp sửa được cả nội dung lẫn
manifest; phát hiện việc đó cần sổ danh tính bền ngoài kho này.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat

from agent_bridge import hostexec, rundir
from agent_bridge.hostexec import Refused

ROOT = "review-v1"
STEP = re.compile(r"review-proposal|(?:review|advice)-[1-9][0-9]?")
MANIFEST_MAX = 4 << 20
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def publish(entry: dict, step: str, attempt: str, expected: dict) -> dict:
    """Xuất bản (hay trả lại) bản soát của khoá này. Chỉ dựng khi nhánh run đang đúng `expected`. Trả
    `{"content": <thư mục>, "manifest": {...}}`; lỗi là `Refused` hay `rundir.RunDirError`."""
    identity = _identity(entry, step, attempt, expected)
    try:
        sfd = _step_fd(identity, create=True)
        try:
            if not _exists(sfd, attempt):
                _build(entry["host"], identity, sfd)
            os.fsync(sfd)       # cả khi người khác vừa đổi tên: trả về thì mục đó đã bền
            return _open_artifact(sfd, identity)
        finally:
            os.close(sfd)
    except (OSError, ValueError):
        raise Refused("the review store is not safe") from None


def load(entry: dict, step: str, attempt: str, expected: dict) -> dict:
    """Đọc bản đã xuất bản của đúng danh tính này, kiểm lại toàn bộ nội dung. Không tạo gì."""
    identity = _identity(entry, step, attempt, expected)
    try:
        sfd = _step_fd(identity, create=False)
        try:
            return _open_artifact(sfd, identity)
        finally:
            os.close(sfd)
    except FileNotFoundError:
        raise Refused("no review artifact for this identity") from None
    except (OSError, ValueError):
        raise Refused("the review store is not safe") from None


def _identity(entry: dict, step: object, attempt: object, expected: object) -> dict:
    host, workspace, run_id = entry.get("host"), entry.get("workspace"), entry.get("run_id")
    if not (all(isinstance(v, str) and rundir._NAME.fullmatch(v) for v in (workspace, run_id, attempt))
            and isinstance(step, str) and STEP.fullmatch(step) and isinstance(host, dict)):
        raise Refused("review identity not allowed")
    if not isinstance(expected, dict) or not expected or expected.keys() != host["repos"].keys():
        raise Refused("expected commits do not match the run repositories")
    repos = {}
    for name, spec in host["repos"].items():
        want = expected[name]
        if not (rundir._NAME.fullmatch(name) and isinstance(want, dict) and want.keys() == {"commit", "tree"}
                and all(isinstance(v, str) and rundir._HEX40.fullmatch(v) for v in want.values())):
            raise Refused("review identity not allowed")
        repos[name] = {"source": spec["source"], "base": spec["base"], **want}
    return {"version": 1, "workspace": workspace, "run_id": run_id, "step": step, "attempt": attempt,
            "branch": host["branch"], "repos": repos}


def _only_mine(fd: int, denied: int = 0o077) -> int:
    """Trả lại `fd` của một thư mục không mở quyền nào trong `denied` (mặc định: nhóm và người khác không có gì); khác
    thì đóng và từ chối."""
    if os.fstat(fd).st_mode & denied:
        os.close(fd)
        raise PermissionError("not private")
    return fd


def _child_dir(name: str, parent: int, create: bool, denied: int = 0o077) -> int:
    """fd của thư mục `name` dưới `parent`: của người dùng này, không phải symlink, qua được `_only_mine`."""
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
        os.fsync(parent)
    return _only_mine(hostexec._open_owned(name, parent), denied)


def _step_fd(identity: dict, *, create: bool) -> int:
    return private_dir((ROOT, identity["workspace"], identity["run_id"], identity["step"]), create=create)


def private_dir(names: tuple[str, ...], *, create: bool) -> int:
    """fd của `PRIVATE/<names…>`, tên do người gọi đã kiểm. Đi từ `STATE` đã có xuống từng cấp bằng fd của cấp cha, không
    theo symlink. Mỗi cấp được kiểm chủ và quyền trước khi đi xuống hay ghi vào trong; chỉ `create` mới tạo cấp còn thiếu,
    `STATE` thì không bao giờ được tạo ở đây."""
    above = hostexec.PRIVATE.relative_to(hostexec.STATE).parts[:-1]         # `run/`
    below = (hostexec.PRIVATE.name, *names)
    # Đường dẫn trả ra còn dùng sau khi đóng fd, nên phía trên kho cũng không ai khác được đổi tên gì: STATE riêng tư
    # (deploy/setup.sh chmod 700) chặn người khác vào mọi thứ dưới nó. `run/` tạo theo umask nên nhóm được phép có
    # quyền, người khác thì không được ghi.
    fd = _only_mine(hostexec._open_owned(hostexec.STATE))
    for name, denied in [(n, stat.S_IWOTH) for n in above] + [(n, 0o077) for n in below]:
        try:
            nfd = _child_dir(name, fd, create, denied)
        finally:
            os.close(fd)
        fd = nfd
    return fd


def _exists(dir_fd: int, name: str) -> bool:
    try:
        os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        return True
    except FileNotFoundError:
        return False


def _build(host: dict, identity: dict, step_fd: int) -> None:
    plan = hostexec._review_plan(host)
    for name, source, row in plan:
        want = identity["repos"][name]
        tree = rundir._git(source, "rev-parse", "--verify", "--quiet", "--end-of-options", want["commit"] + "^{tree}")
        if row["head"] != want["commit"] or not rundir._ok(tree) or tree.stdout.decode().strip() != want["tree"]:
            raise Refused(f"the run branch is not at the expected commit and tree in {name}")
    stage = f".stage-{secrets.token_hex(8)}"        # lượt bắt đầu bằng chữ hay số, nên không trùng được
    os.mkdir(stage, 0o700, dir_fd=step_fd)
    wfd = _child_dir(stage, step_fd, False)
    try:
        cfd = _child_dir("content", wfd, True)
        try:
            report = hostexec._export_review(plan, cfd)
            digest = _digest(cfd, sync=True)
            os.fsync(cfd)
        finally:
            os.close(cfd)
        doc = {**identity, "report": report, "content_digest": digest}
        hostexec._write_new(wfd, "manifest.json", json.dumps(doc, sort_keys=True).encode(), 0o600)
        mfd = os.open("manifest.json", _READ, dir_fd=wfd)
        try:
            os.fsync(mfd)
        finally:
            os.close(mfd)
        os.fsync(wfd)
    finally:
        os.close(wfd)
    try:
        # một bản đã xuất bản không bao giờ rỗng, nên rename không đè được nó (ENOTEMPTY)
        os.rename(stage, identity["attempt"], src_dir_fd=step_fd, dst_dir_fd=step_fd)
    except OSError:
        if not _exists(step_fd, identity["attempt"]):
            raise


def _open_artifact(step_fd: int, identity: dict) -> dict:
    fd = _child_dir(identity["attempt"], step_fd, False)
    try:
        if sorted(os.listdir(fd)) != ["content", "manifest.json"]:
            raise Refused("the review artifact does not match its manifest")
        mfd = os.open("manifest.json", _READ, dir_fd=fd)
        with os.fdopen(mfd, "rb") as f:
            st = os.fstat(mfd)
            if not (stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_nlink == 1
                    and not st.st_mode & 0o077 and st.st_size <= MANIFEST_MAX):
                raise Refused("the review store is not safe")
            doc = json.loads(f.read(MANIFEST_MAX + 1))
        if (not isinstance(doc, dict) or doc.keys() != identity.keys() | {"report", "content_digest"}
                or any(doc[k] != v for k, v in identity.items())):
            raise Refused("the review artifact belongs to another identity")
        cfd = _child_dir("content", fd, False)
        try:
            if _digest(cfd) != doc["content_digest"]:
                raise Refused("the review artifact does not match its manifest")
        finally:
            os.close(cfd)
    finally:
        os.close(fd)
    content = hostexec.PRIVATE.joinpath(ROOT, identity["workspace"], identity["run_id"], identity["step"],
                                        identity["attempt"], "content")
    return {"content": content, "manifest": doc}


def _digest(root_fd: int, *, sync: bool = False) -> str:
    """sha256 của cả cây: loại, quyền chạy, đường dẫn và nội dung mọi mục. Chỉ nhận thư mục và tệp thường (một liên
    kết) của người dùng này mà nhóm và người khác không ghi được; không đi theo symlink. `sync`: fsync từng mục."""
    total = hashlib.sha256()

    def walk(dir_fd: int, prefix: bytes) -> None:
        for name in sorted(os.listdir(dir_fd)):
            st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
            folder = stat.S_ISDIR(st.st_mode)
            if st.st_uid != os.getuid() or st.st_mode & 0o022 or not (
                    folder or stat.S_ISREG(st.st_mode) and st.st_nlink == 1):
                raise Refused("the review store is not safe")
            fd = os.open(name, _READ, dir_fd=dir_fd)
            try:
                rel = prefix + os.fsencode(name)
                if folder:
                    walk(fd, rel + b"/")
                    kind = b"dir"
                else:
                    body = hashlib.sha256()
                    while chunk := os.read(fd, 1 << 20):
                        body.update(chunk)
                    kind = (b"exec " if st.st_mode & 0o100 else b"file ") + body.hexdigest().encode()
                total.update(kind + b"\0" + rel + b"\0")
                if sync:
                    os.fsync(fd)
            finally:
                os.close(fd)

    walk(root_fd, b"")
    return "sha256:" + total.hexdigest()
