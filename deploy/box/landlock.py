#!/usr/bin/python3
"""landlock.py [--ro PATH]... [--rw PATH]... -- CMD [ARG...]

Chạy CMD với quyền tệp bị giới hạn bằng Landlock: chỉ đọc được cây --ro/--rw, chỉ ghi được cây --rw.
Áp cho cả mọi tiến trình con, không gỡ được, không cần quyền root, và lồng được trong bubblewrap
(khác với bwrap lồng bwrap). Đây là ranh giới giữa các agent chạy chung một hộp: executor không
đọc được phiên đăng nhập của reviewer và không sửa được sổ của CAO; reviewer không ghi được repo.
Đường dẫn không tồn tại thì bỏ qua (không cấp gì). Thiếu Landlock thì thoát 70, không chạy trần.
"""
import ctypes, os, sys

EXECUTE, WRITE_FILE, READ_FILE, READ_DIR = 1, 2, 4, 8
MAKE_AND_REMOVE = 0x1FF0          # REMOVE_DIR|REMOVE_FILE|MAKE_{CHAR,DIR,REG,SOCK,FIFO,BLOCK,SYM}
REFER, TRUNCATE = 1 << 13, 1 << 14  # ABI 2, ABI 3
READ = EXECUTE | READ_FILE | READ_DIR
WRITE = WRITE_FILE | MAKE_AND_REMOVE | REFER | TRUNCATE
FILE_ONLY = EXECUTE | WRITE_FILE | READ_FILE | TRUNCATE
SYS_CREATE, SYS_ADD_RULE, SYS_RESTRICT = 444, 445, 446  # x86_64 và aarch64 dùng chung số


def restrict(ro: list[str], rw: list[str]) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    abi = libc.syscall(SYS_CREATE, None, 0, 1)
    if abi < 3:
        sys.exit(f"landlock: nhân không hỗ trợ đủ (ABI {abi}), từ chối chạy")
    handled = ctypes.c_uint64(READ | WRITE)
    fd = libc.syscall(SYS_CREATE, ctypes.byref(handled), 8, 0)
    if fd < 0:
        sys.exit(f"landlock: create_ruleset lỗi errno={ctypes.get_errno()}")
    for paths, access in ((ro, READ), (rw, READ | WRITE)):
        for p in paths:
            try:
                pfd = os.open(p, os.O_PATH | os.O_CLOEXEC)
            except OSError:
                continue
            allowed = access if os.path.isdir(p) else access & FILE_ONLY
            rule = (ctypes.c_uint64(allowed), ctypes.c_int32(pfd))
            buf = ctypes.create_string_buffer(bytes(rule[0]) + bytes(rule[1]), 12)  # struct packed 12 byte
            if libc.syscall(SYS_ADD_RULE, fd, 1, buf, 0):
                sys.exit(f"landlock: add_rule {p} lỗi errno={ctypes.get_errno()}")
            os.close(pfd)
    if libc.prctl(38, 1, 0, 0, 0) or libc.syscall(SYS_RESTRICT, fd, 0):
        sys.exit(f"landlock: restrict_self lỗi errno={ctypes.get_errno()}")
    os.close(fd)


def main(argv: list[str]) -> None:
    ro, rw = [], []
    while argv and argv[0] in ("--ro", "--rw"):
        (ro if argv[0] == "--ro" else rw).append(argv[1])
        argv = argv[2:]
    if not argv or argv[0] != "--" or len(argv) < 2:
        sys.exit(__doc__)
    try:
        restrict(ro, rw)
    except SystemExit:
        raise
    except Exception as e:
        print(f"landlock: {e!r}", file=sys.stderr)
        sys.exit(70)
    os.execvp(argv[1], argv[1:])


if __name__ == "__main__":
    main(sys.argv[1:])
