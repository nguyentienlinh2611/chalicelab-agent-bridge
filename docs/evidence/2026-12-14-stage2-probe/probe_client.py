#!/usr/bin/python3 -I
"""Client thử của chặng 2 (mã dùng một lần, chỉ thư viện chuẩn). Đứng ở PATH của pane CAO thử dưới tên `claude`.

CAO gõ `claude --permission-mode auto --session-id … --append-system-prompt-file …` vào bash của pane; bash chạy
tệp này (tên tiến trình tiền cảnh là `python3`, không phải một shell, nên CAO giữ khung bracketed paste). Client:

1. ghi argv nó nhận (`--session-id` che còn 8 ký tự) vào thư mục thô;
2. đọc kích thước tty của pane, nối tới socket của cổng, gửi dòng đầu JSON (argv, kích thước, TERM, các id CAO_*);
3. đặt tty ở chế độ raw (byte ^C, ^Z, ^\\ tới claude, không thành tín hiệu ở đây), chuyển byte hai chiều,
   chuyển mọi SIGWINCH thành khung 'W';
4. SIGHUP, EOF hay EIO trên tty: đóng socket và thoát (cổng sẽ giết claude). Cổng đóng: khôi phục tty, thoát với
   mã của claude; cổng đóng mà không có mã thì in đúng một dòng lỗi.

Cấu hình: biến PROBE_CLIENT_CONFIG, nếu không có thì `<thư mục của argv[0]>/../client.json`, dạng
{"sock": "<socket của cổng>", "raw": "<thư mục thô>"}.
"""
from __future__ import annotations

import fcntl
import json
import os
import select
import signal
import socket
import struct
import sys
import termios
import time
import tty

ID_KEYS = ("CAO_TERMINAL_ID", "CAO_WORKFLOW_RUN_ID", "CAO_WORKFLOW_STEP_ID", "CAO_WORKFLOW_GENERATION")


def frame(kind: bytes, data: bytes = b"") -> bytes:
    return kind + struct.pack(">I", len(data)) + data


def frames(buf: bytearray):
    while len(buf) >= 5:
        n = struct.unpack(">I", bytes(buf[1:5]))[0]
        if len(buf) < 5 + n:
            return
        kind, data = bytes(buf[:1]), bytes(buf[5:5 + n])
        del buf[:5 + n]
        yield kind, data


def mask(argv: list[str]) -> list[str]:
    out, hide = [], False
    for a in argv:
        out.append(a[:8] + "…" if hide else a)
        hide = a == "--session-id"
    return out


def winsize(fd: int) -> tuple[int, int]:
    try:
        rows, cols, _, _ = struct.unpack("HHHH", fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\0" * 8))
        return rows or 50, cols or 220
    except OSError:
        return 50, 220


def write_all(fd: int, data: bytes) -> None:
    while data:
        try:
            n = os.write(fd, data)
            data = data[n:]
        except BlockingIOError:
            select.select([], [fd], [], 1)


def main() -> int:
    t_start = time.time()
    cfg_path = os.environ.get("PROBE_CLIENT_CONFIG") or os.path.join(
        os.path.dirname(os.path.abspath(sys.argv[0])), os.pardir, "client.json")
    with open(cfg_path) as f:
        cfg = json.load(f)
    argv = ["claude", *sys.argv[1:]]
    ids = {k: os.environ[k] for k in ID_KEYS if k in os.environ}
    try:
        os.makedirs(cfg["raw"], mode=0o700, exist_ok=True)
        name = f"argv-{ids.get('CAO_TERMINAL_ID', 'none')}-{os.getpid()}.json"
        fd = os.open(os.path.join(cfg["raw"], name), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"argv": mask(argv), "cwd": os.getcwd(), "ids": ids, "t_start": t_start,
                       "term": os.environ.get("TERM")}, f, ensure_ascii=False, indent=1)
    except OSError as e:
        print(f"probe-client: không ghi được argv ({e.strerror})", file=sys.stderr)
    stdin, stdout = 0, 1
    rows, cols = winsize(stdin)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.connect(cfg["sock"])
    except OSError as e:
        print(f"probe-client: không nối được cổng ({e.strerror})", file=sys.stderr)
        return 1
    hdr = {"v": 1, "argv": argv, "rows": rows, "cols": cols, "term": os.environ.get("TERM"), "ids": ids,
           "t_start": t_start}
    sock.sendall(json.dumps(hdr).encode() + b"\n")

    rpipe, wpipe = os.pipe()
    os.set_blocking(wpipe, False)
    events: list[str] = []

    def on_signal(sig, _frame):
        events.append(signal.Signals(sig).name)
        try:
            os.write(wpipe, b"!")
        except OSError:
            pass

    for s in (signal.SIGWINCH, signal.SIGHUP, signal.SIGTERM):
        signal.signal(s, on_signal)
    is_tty = os.isatty(stdin)
    saved = termios.tcgetattr(stdin) if is_tty else None
    if is_tty:
        tty.setraw(stdin)
    code, err, hup = None, b"", False
    inbuf = bytearray()
    try:
        while code is None:
            try:
                r, _, _ = select.select([stdin, sock, rpipe], [], [])
            except InterruptedError:
                continue
            if rpipe in r:
                os.read(rpipe, 64)
                while events:
                    ev = events.pop(0)
                    if ev == "SIGWINCH":
                        rr, cc = winsize(stdin)
                        sock.sendall(frame(b"W", struct.pack(">HH", rr, cc)))
                    else:
                        hup = True
                if hup:
                    break
            if stdin in r:
                try:
                    data = os.read(stdin, 65536)
                except OSError:  # EIO: pane đã bị hangup
                    data = b""
                if not data:
                    hup = True
                    break
                sock.sendall(frame(b"D", data))
            if sock in r:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                inbuf += chunk
                for kind, data in frames(inbuf):
                    if kind == b"D":
                        write_all(stdout, data)
                    elif kind == b"E":
                        err = data
                    elif kind == b"X" and len(data) == 4:
                        code = struct.unpack(">i", data)[0]
    except (BrokenPipeError, ConnectionResetError):
        pass
    finally:
        try:
            sock.close()
        except OSError:
            pass
        if saved is not None and not hup:
            try:
                termios.tcsetattr(stdin, termios.TCSADRAIN, saved)
            except termios.error:
                pass
    if hup:
        return 129
    if err:
        print(err.decode(errors="replace"), file=sys.stderr)
    if code is None:
        print("probe-client: cổng đóng mà không báo mã thoát", file=sys.stderr)
        return 1
    return code


if __name__ == "__main__":
    sys.exit(main())
