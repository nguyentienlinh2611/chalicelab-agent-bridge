"""Scratch riêng, trên đĩa, cho một lần chạy lệnh kiểm (AB-PAR-0). Tắt khi `gateway.json` không có `check_scratch`.

Lệnh kiểm không được đặt TMPDIR nên công cụ rơi về `/tmp`, một tmpfs dùng chung cho mọi run: cây pytest nhỏ mà nhiều tệp
làm cạn inode trong khi byte còn nhiều. Khi bật, mỗi lần chạy có một thư mục riêng `<root>/c-<12 hex>` (0700) và chỉ bắt
đầu khi phân vùng của root còn đủ cả byte lẫn inode.

Đóng chặt: chính sách, root, số đo hay lệnh không hợp thì `Refusal`, lệnh không chạy. Chính sách là của người vận hành
(`gateway.json`), được ghim vào kế hoạch lúc lập và sổ run lúc nhận run; cổng chỉ đọc bản ghim. Hộp và agent không đưa được
gì vào đây. Đây không phải chỗ giữ chỗ: hai lần chạy cùng lúc có thể cùng qua phép đo trên cùng phần trống
(`docs/architecture.md`, AB-PAR-0). Cầu nối không bao giờ xoá thư mục đã tạo:
xem `hostexec._keep_scratch`."""
from __future__ import annotations

import errno
import os
import re
import secrets
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

NUMBERS = ("check_bytes", "check_inodes", "reserve_bytes", "reserve_inodes")
KEYS = {"root", *NUMBERS}
ROOT_MAX = 64                               # socket unix dưới TMPDIR: sun_path chỉ có 107 ký tự
ENV = ("TMPDIR", "TEMP", "TMP")
FILESYSTEMS = {"ext4", "xfs"}               # trên đĩa và có số inode thật (btrfs báo 0, tmpfs là bộ nhớ)
MOUNTINFO = Path("/proc/self/mountinfo")
_ENTRY = re.compile(r"c-[0-9a-f]{12}")
_ROOT = re.compile(r"(?:/[A-Za-z0-9._-]+)+")
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC

# Lệnh tự chọn chỗ tạm thì TMPDIR của cổng vô dụng. Phép dò trên chữ của lệnh, không phải ranh giới: một script mà lệnh
# gọi vẫn tự chọn được.
_DEFAULTED = re.compile(r"\$\{(?:TMPDIR|TEMP|TMP):?-/(?:var/)?tmp/?\}")     # `${TMPDIR:-/tmp}`: TMPDIR luôn có giá trị
_SHARED = re.compile(r"(?<![\w.~})])/(?:tmp|var/tmp|usr/tmp|dev/shm)(?![\w.-])")
_NAMES = re.compile(r"(?<![$\w])(?<!\$\{)(?:TMPDIR|TEMP|TMP)(?!\w)")        # gán, unset, env -u; không tính `$TMPDIR`
_CLEAN_ENV = re.compile(r"\benv(?:\s+(?:-\S+|\w+=\S*))*\s+(?:-i|-|--ignore-environment)(?=\s)")
_BASETEMP = re.compile(r"--basetemp(?:=|\s+)?(\S*)")
_INSIDE = re.compile(r"[\"']?\$(?:TMPDIR|\{TMPDIR\})[\"']?/[\w.-]")


class Refusal(Exception):
    """Lệnh kiểm không được chạy. `code`: `resource_wait` (thiếu chỗ, thử lại sau) hay `scratch_refused` (phải sửa cấu
    hình). Chữ của nó ra ngoài cổng: câu cố định, không có đường dẫn."""

    def __init__(self, code: str, text: str, figures: dict | None = None):
        super().__init__(text)
        self.code, self.figures = code, figures or {}


@dataclass
class Scratch:
    name: str
    path: str
    root_fd: int
    fd: int                                 # thư mục riêng, mở suốt: danh tính của nó
    need: dict
    before: dict
    passed: bool = False

    def close(self) -> None:
        os.close(self.fd)
        os.close(self.root_fd)

    def in_place(self) -> bool:
        """Tên trong root vẫn là đúng thư mục đã tạo."""
        there, mine = os.stat(self.name, dir_fd=self.root_fd, follow_symlinks=False), os.fstat(self.fd)
        return (there.st_dev, there.st_ino) == (mine.st_dev, mine.st_ino)


def policy(raw: object) -> dict | None:
    """Mục `check_scratch` của gateway.json đã kiểm, None khi không có, hay ValueError(lý do)."""
    if not isinstance(raw, dict):
        raise ValueError("gateway.json must be an object")
    if "check_scratch" not in raw:
        return None
    p = raw["check_scratch"]
    if not isinstance(p, dict) or p.keys() != KEYS:
        raise ValueError(f"needs exactly the keys {sorted(KEYS)}")
    root = p["root"]
    if (not isinstance(root, str) or len(root) > ROOT_MAX or not _ROOT.fullmatch(root)
            or {".", ".."} & set(root.split("/"))):
        raise ValueError(f"root must be a plain absolute path of at most {ROOT_MAX} characters")
    for k in NUMBERS:
        least = 1 if k.startswith("check_") else 0
        if type(p[k]) is not int or p[k] < least:
            raise ValueError(f"{k} must be a whole number of at least {least}")
    return p


def own_temp(cmd: str) -> str | None:
    """Lý do từ chối một lệnh tự chọn chỗ tạm, hay None. Lệnh đã duyệt không bao giờ bị sửa."""
    text = _DEFAULTED.sub("$TMPDIR", cmd)
    if _SHARED.search(text):
        return "the check command names a shared temporary directory"
    if _NAMES.search(text) or _CLEAN_ENV.search(text):
        return "the check command changes TMPDIR, TEMP or TMP"
    if any(not _INSIDE.match(v) or ".." in v for v in _BASETEMP.findall(text)):
        return "the check command sets --basetemp outside $TMPDIR"
    return None


def _on_disk(dev: int) -> bool:
    want, types = f"{os.major(dev)}:{os.minor(dev)}", set()
    for line in MOUNTINFO.read_text().splitlines():
        left, _, right = line.partition(" - ")
        if left.split()[2:3] == [want]:
            types.add(right.split()[0])
    return bool(types) and types <= FILESYSTEMS


def open_root(root: str, apart: Sequence[Path] = ()) -> int:
    """fd của root đã kiểm, hay ValueError/OSError. Mở từng cấp từ `/` bằng O_NOFOLLOW; cấp cha phải là của root hay của
    người dùng này và người khác không ghi được (trừ thư mục sticky); không nằm trong checkout git hay trong `apart`; root
    là của người dùng này, 0700, trên đĩa, và chỉ chứa thư mục do chính module này tạo."""
    me = os.getuid()
    for other in apart:
        if Path(root).is_relative_to(other.resolve()) or other.resolve().is_relative_to(root):
            raise ValueError("root overlaps the bridge's own folders")
    fd = os.open("/", _DIR)
    try:
        for part in root.split("/")[1:]:
            st = os.fstat(fd)
            if st.st_uid not in (0, me) or (st.st_mode & 0o022 and not st.st_mode & stat.S_ISVTX):
                raise ValueError("a parent of root can be changed by another user")
            child = os.open(part, _DIR, dir_fd=fd)
            os.close(fd)
            fd = child
            try:
                os.stat(".git", dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise ValueError("root is inside a git checkout")
        st = os.fstat(fd)
        if st.st_uid != me or stat.S_IMODE(st.st_mode) != 0o700:
            raise ValueError("root must belong to this user with mode 0700")
        if not _on_disk(st.st_dev):
            raise ValueError(f"root must be on a disk filesystem ({', '.join(sorted(FILESYSTEMS))})")
        for name in os.listdir(fd):
            if not _ENTRY.fullmatch(name) or not stat.S_ISDIR(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                raise ValueError("root holds something the bridge did not create")
        return fd
    except BaseException:
        os.close(fd)
        raise


def free(fd: int) -> dict:
    """Byte và inode còn trống cho người dùng thường trên phân vùng của `fd`; số đo vô lý thì ValueError."""
    v = os.fstatvfs(fd)
    if (v.f_flag & os.ST_RDONLY or v.f_frsize <= 0 or not 0 <= v.f_bavail <= v.f_blocks or not v.f_blocks
            or not 0 <= v.f_favail <= v.f_files or not v.f_files):
        raise ValueError("the free space of root cannot be measured")
    return {"bytes": v.f_bavail * v.f_frsize, "inodes": v.f_favail}


def allocate(p: dict, cmd: str, apart: Sequence[Path] = ()) -> Scratch:
    """Kiểm lệnh, root và chỗ trống, rồi tạo thư mục riêng của lần chạy này. Không được thì `Refusal`."""
    if why := own_temp(cmd):
        raise Refusal("scratch_refused", why)
    need = {k: p[f"check_{k}"] + p[f"reserve_{k}"] for k in ("bytes", "inodes")}
    figures, fds = {"need": need}, []
    try:
        fds.append(open_root(p["root"], apart))
        before = figures["before"] = free(fds[0])
        if short := [k for k in need if before[k] < need[k]]:
            raise Refusal("resource_wait", f"not enough free {' and '.join(short)} for the check", figures)
        name = f"c-{secrets.token_hex(6)}"
        os.mkdir(name, 0o700, dir_fd=fds[0])    # luôn mới: tên có sẵn là lỗi, không bao giờ dùng lại
        fds.append(os.open(name, _DIR, dir_fd=fds[0]))
        st = os.fstat(fds[1])
        if (st.st_uid, stat.S_IMODE(st.st_mode), st.st_dev) != (os.getuid(), 0o700, os.fstat(fds[0]).st_dev):
            raise ValueError("the new scratch directory is not private")
        return Scratch(name, f"{p['root']}/{name}", fds[0], fds[1], need, before)
    except BaseException as e:
        for fd in fds:
            os.close(fd)
        if isinstance(e, OSError):
            full = e.errno in (errno.ENOSPC, errno.EDQUOT)
            raise Refusal("resource_wait" if full else "scratch_refused",
                          f"the check scratch could not be prepared ({type(e).__name__})", figures) from None
        if isinstance(e, (ValueError, RuntimeError)):
            raise Refusal("scratch_refused", f"check_scratch: {e}", figures) from None
        raise
