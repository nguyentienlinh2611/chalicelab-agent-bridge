#!/usr/bin/python3 -I
"""Client của cổng chạy lệnh, chạy TRONG hộp: lớp bọc `claude` gọi nó khi workspace là `host`.

    /usr/bin/python3 -I /opt/box/hostexec_client.py claude ARGS...

Nối /run/bridge/exec/exec.sock, gửi một dòng header (run, bước, terminal của CAO, argv, kích thước, TERM), rồi chuyển
terminal hai chiều theo khung `struct.pack(">cI", loại, độ dài) + dữ liệu`: chữ gõ đi bằng khung `D`, đổi kích thước
(SIGWINCH) bằng khung `W` (`>HH` hàng, cột); màn hình về bằng `D`, kết thúc bằng `X` (`>i` mã thoát của claude) hay
`E` (lý do cổng từ chối hay dừng phiên). Đóng kết nối là cổng giết cả phiên ở ngoài.

Mã thoát: mã của claude (chết vì tín hiệu N: 128+N); 66 khi cổng từ chối, không nối được hay không phải bước của
kịch bản; 129 khi terminal mất (SIGHUP, EOF, EIO). Chỉ thư viện chuẩn: chạy bằng python3 của hệ thống trong hộp.
"""
import errno
import json
import os
import selectors
import signal
import socket
import struct
import sys
import termios
import tty

SOCK = "/run/bridge/exec/exec.sock"
FRAME = struct.Struct(">cI")
FRAME_MAX = 1 << 20
BUF_CAP = 1 << 20
HUP = 129
REFUSED = 66


def say(text: str) -> None:
    os.write(2, f"bridge: {text}\n".encode())


def size() -> tuple[int, int]:
    try:
        cols, rows = os.get_terminal_size(0)
    except OSError:
        return 24, 80
    return (rows or 24), (cols or 80)


def frame(kind: bytes, payload: bytes) -> bytes:
    return FRAME.pack(kind, len(payload)) + payload


def relay(sock: socket.socket) -> tuple[int, str]:
    """Vòng chuyển. Trả (mã thoát của client, câu in ra sau khi terminal đã về chế độ cũ; rỗng thì không in)."""
    flags = {"winch": False, "hup": False}
    rfd, wfd = os.pipe()
    os.set_blocking(wfd, False)
    os.set_blocking(rfd, False)
    old_wakeup = signal.set_wakeup_fd(wfd)
    signal.signal(signal.SIGWINCH, lambda *_: flags.__setitem__("winch", True))
    signal.signal(signal.SIGHUP, lambda *_: flags.__setitem__("hup", True))
    sel = selectors.DefaultSelector()
    sel.register(rfd, selectors.EVENT_READ)
    sock.setblocking(False)
    out, inbuf = bytearray(), bytearray()
    lost = (REFUSED, "the exec gate closed the connection")
    bad = (REFUSED, "bad frame from the exec gate")
    try:
        while True:
            if flags["hup"]:
                return HUP, ""
            if flags["winch"]:
                flags["winch"] = False
                out += frame(b"W", struct.pack(">HH", *size()))
            want = (selectors.EVENT_READ | (selectors.EVENT_WRITE if out else 0))
            for obj, mask in ((sock, want), (0, selectors.EVENT_READ if len(out) < BUF_CAP else 0)):
                try:
                    key = sel.get_key(obj)
                    if not mask:
                        sel.unregister(obj)
                    elif key.events != mask:
                        sel.modify(obj, mask)
                except KeyError:
                    if mask:
                        sel.register(obj, mask)
            for key, ev in sel.select():
                if key.fileobj == rfd:
                    try:
                        os.read(rfd, 4096)
                    except BlockingIOError:
                        pass
                elif key.fileobj == 0:
                    try:
                        data = os.read(0, 65536)
                    except OSError as e:
                        if e.errno in (errno.EAGAIN, errno.EINTR):
                            continue
                        return HUP, ""                              # EIO: terminal đã mất
                    if not data:
                        return HUP, ""
                    out += frame(b"D", data)
                else:
                    if ev & selectors.EVENT_WRITE and out:
                        try:
                            del out[:sock.send(out)]
                        except BlockingIOError:
                            pass
                        except OSError:
                            return lost
                    if ev & selectors.EVENT_READ:
                        try:
                            data = sock.recv(65536)
                        except BlockingIOError:
                            continue
                        except OSError:
                            data = b""
                        if not data:
                            return lost
                        inbuf += data
                        while len(inbuf) >= FRAME.size:
                            kind, n = FRAME.unpack_from(inbuf)
                            if n > FRAME_MAX:
                                return bad
                            if len(inbuf) < FRAME.size + n:
                                break
                            payload = bytes(inbuf[FRAME.size:FRAME.size + n])
                            del inbuf[:FRAME.size + n]
                            if kind == b"D":
                                view = memoryview(payload)
                                while view:
                                    view = view[os.write(1, view):]
                            elif kind == b"X" and n == 4:
                                code = struct.unpack(">i", payload)[0]
                                rc = code if 0 <= code <= 255 else 128 - code if code < 0 else 1
                                return rc, f"claude exited code {code}"
                            elif kind == b"E":
                                return REFUSED, payload.decode("utf-8", "replace")
                            else:
                                return bad
    finally:
        sel.close()
        signal.set_wakeup_fd(old_wakeup)
        os.close(rfd)
        os.close(wfd)


def main(argv: list[str]) -> int:
    if not argv or argv[0] != "claude":
        say("usage: hostexec_client.py claude ARGS...")
        return 64
    run_id = os.environ.get("CAO_WORKFLOW_RUN_ID")
    if not run_id:
        say("not a workflow step")
        return REFUSED
    rows, cols = size()
    header = {"v": 1, "job": "claude", "run_id": run_id, "step": os.environ.get("CAO_WORKFLOW_STEP_ID"),
              "terminal": os.environ.get("CAO_TERMINAL_ID"), "argv": argv[1:], "rows": rows, "cols": cols,
              "term": os.environ.get("TERM")}
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(10)
        sock.connect(SOCK)
        sock.sendall(json.dumps(header).encode() + b"\n")
    except OSError:
        sock.close()
        say("cannot reach the exec gate")
        return REFUSED
    saved = None
    if os.isatty(0):
        saved = termios.tcgetattr(0)
        tty.setraw(0, termios.TCSANOW)
    rc, text = HUP, ""
    try:
        rc, text = relay(sock)
    finally:
        sock.close()                                    # trước khi trả terminal: cổng giết phiên ngay
        if saved is not None:
            try:
                termios.tcsetattr(0, termios.TCSADRAIN, saved)
            except termios.error:
                pass
    if text:
        say(text)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
