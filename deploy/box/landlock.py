#!/usr/bin/python3
"""landlock.py [--ro PATH]... [--rw PATH]... [--connect PORT]... [--no-unix] -- CMD [ARG...]

Chạy CMD với quyền tệp bị giới hạn bằng Landlock: chỉ đọc được cây --ro/--rw, chỉ ghi được cây --rw.
Có --connect thì TCP chỉ nối ra được các cổng đã liệt kê (trong hộp: 8118 là proxy đường ra), tức không
gọi được API của CAO ở 9889. Không có --connect thì mạng không bị đụng tới.
Có --no-unix thì không tạo được unix socket (seccomp). Landlock ở nhân 7.0 không chặn connect() tới unix
socket theo đường dẫn, mà tmux nghe ở một socket như thế: đo 09/12/2026, `tmux run-shell` gọi từ tiến trình
bị giới hạn chạy được lệnh NGOÀI lớp giới hạn. Mọi agent phải chạy với cờ này.
Áp cho cả mọi tiến trình con, không gỡ được, không cần quyền root, và lồng được trong bubblewrap
(khác với bwrap lồng bwrap). Đây là ranh giới giữa các agent chạy chung một hộp: executor không
đọc được phiên đăng nhập của reviewer và không sửa được sổ của CAO; reviewer không ghi được repo.
Đường dẫn không tồn tại thì bỏ qua (không cấp gì). Thiếu Landlock thì thoát 70, không chạy trần.
"""
import ctypes, os, struct, sys

EXECUTE, WRITE_FILE, READ_FILE, READ_DIR = 1, 2, 4, 8
MAKE_AND_REMOVE = 0x1FF0          # REMOVE_DIR|REMOVE_FILE|MAKE_{CHAR,DIR,REG,SOCK,FIFO,BLOCK,SYM}
REFER, TRUNCATE = 1 << 13, 1 << 14  # ABI 2, ABI 3
READ = EXECUTE | READ_FILE | READ_DIR
WRITE = WRITE_FILE | MAKE_AND_REMOVE | REFER | TRUNCATE
FILE_ONLY = EXECUTE | WRITE_FILE | READ_FILE | TRUNCATE
SYS_CREATE, SYS_ADD_RULE, SYS_RESTRICT = 444, 445, 446  # x86_64 và aarch64 dùng chung số


CONNECT_TCP, RULE_NET_PORT = 2, 2  # ABI 4


def restrict(ro: list[str], rw: list[str], ports: list[int] = ()) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    abi = libc.syscall(SYS_CREATE, None, 0, 1)
    if abi < (4 if ports else 3):
        sys.exit(f"landlock: nhân không hỗ trợ đủ (ABI {abi}), từ chối chạy")
    attr = (ctypes.c_uint64 * 2)(READ | WRITE, CONNECT_TCP if ports else 0)  # {handled_access_fs, handled_access_net}
    fd = libc.syscall(SYS_CREATE, ctypes.byref(attr), 16 if ports else 8, 0)
    if fd < 0:
        sys.exit(f"landlock: create_ruleset lỗi errno={ctypes.get_errno()}")
    for port in ports:
        rule = (ctypes.c_uint64 * 2)(CONNECT_TCP, port)  # struct landlock_net_port_attr
        if libc.syscall(SYS_ADD_RULE, fd, RULE_NET_PORT, ctypes.byref(rule), 0):
            sys.exit(f"landlock: add_rule cổng {port} lỗi errno={ctypes.get_errno()}")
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


def no_unix_sockets() -> None:
    """seccomp: socket(AF_UNIX, ...) trả EACCES; io_uring_setup trả ENOSYS (io_uring tạo socket mà seccomp không thấy).
    socketpair() vẫn được: node cần nó cho stdio của tiến trình con, và cặp đã nối thì không connect() đi đâu được."""
    if os.uname().machine != "x86_64":
        sys.exit("landlock: --no-unix chỉ viết cho x86_64, từ chối chạy")
    ins = lambda code, jt, jf, k: struct.pack("HBBI", code, jt, jf, k)
    LD, JEQ, JGE, RET = 0x20, 0x15, 0x35, 0x06
    ALLOW, KILL, ERRNO = 0x7FFF0000, 0x80000000, 0x00050000
    prog = b"".join([
        ins(LD, 0, 0, 4), ins(JEQ, 1, 0, 0xC000003E), ins(RET, 0, 0, KILL),   # chỉ x86_64: int 0x80 32-bit có số syscall khác
        ins(LD, 0, 0, 0), ins(JGE, 0, 1, 0x40000000), ins(RET, 0, 0, KILL),   # và không phải ABI x32
        ins(JEQ, 0, 1, 425), ins(RET, 0, 0, ERRNO | 38),                       # io_uring_setup -> ENOSYS
        ins(JEQ, 0, 3, 41), ins(LD, 0, 0, 16), ins(JEQ, 0, 1, 1), ins(RET, 0, 0, ERRNO | 13),  # socket(AF_UNIX) -> EACCES
        ins(RET, 0, 0, ALLOW),
    ])
    buf = ctypes.create_string_buffer(prog, len(prog))
    fprog = struct.pack("HxxxxxxP", len(prog) // 8, ctypes.addressof(buf))    # struct sock_fprog
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(38, 1, 0, 0, 0) or libc.prctl(22, 2, ctypes.c_char_p(fprog), 0, 0):  # NO_NEW_PRIVS, SECCOMP_MODE_FILTER
        sys.exit(f"landlock: seccomp lỗi errno={ctypes.get_errno()}")


def main(argv: list[str]) -> None:
    ro, rw, ports, no_unix = [], [], [], False
    while argv and argv[0] in ("--ro", "--rw", "--connect", "--no-unix"):
        if argv[0] == "--no-unix":
            no_unix, argv = True, argv[1:]
            continue
        {"--ro": ro, "--rw": rw, "--connect": ports}[argv[0]].append(argv[1])
        argv = argv[2:]
    if not argv or argv[0] != "--" or len(argv) < 2:
        sys.exit(__doc__)
    try:
        restrict(ro, rw, [int(p) for p in ports])
        if no_unix:
            no_unix_sockets()
    except SystemExit:
        raise
    except Exception as e:
        print(f"landlock: {e!r}", file=sys.stderr)
        sys.exit(70)
    os.execvp(argv[1], argv[1:])


if __name__ == "__main__":
    main(sys.argv[1:])
