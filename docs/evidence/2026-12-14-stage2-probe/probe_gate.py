#!/usr/bin/python3 -I
"""Cổng thử của chặng 2 (mã dùng một lần, chỉ thư viện chuẩn). KHÔNG phải cổng thật của Task 6-7.

    probe_gate.py --fd N --config GATE.json

Nhận MỘT kết nối đã accept (fd N; dưới systemd `Accept=yes` là fd 3 kèm LISTEN_FDS=1), đọc dòng đầu JSON của
probe_client.py, dựng lại argv theo danh sách cho phép, chạy `claude` trên một pty riêng (đặt đúng kích thước trước
khi exec), rồi chuyển byte hai chiều:

    client -> cổng: khung 'D' (byte gõ vào), 'W' (rows, cols: >HH)
    cổng -> client: khung 'D' (byte màn hình), 'E' (một dòng lỗi), 'X' (mã thoát: >i)
    khung = 1 byte loại + 4 byte độ dài (big-endian) + dữ liệu

Kết nối đóng (client chết, pane bị hangup) thì cổng gửi SIGHUP rồi SIGTERM rồi SIGKILL cho nhóm tiến trình của
claude, rồi thoát; dưới systemd `KillMode=control-group` dọn nốt phần còn lại của cgroup (M11 đo điều này).

Cấu hình (GATE.json, run_probe.py ghi trước mỗi bước):
    claude       đường dẫn tệp chạy (đã phân giải)
    cwd          thư mục chạy claude (không lấy từ client)
    settings     chuỗi JSON cho --settings, hoặc null
    extra_env    biến thêm cho bước này (ví dụ GIT_ALLOW_PROTOCOL cho M3); không được trùng tên trong OPTIONAL_ENV
    optional_env danh sách TÊN biến xin thêm cho bước này, chỉ chọn trong OPTIONAL_ENV (M2d); giá trị luôn lấy từ
                 OPTIONAL_ENV, không từ cấu hình hay client; tên lạ thì cổng từ chối kết nối. Không có = như cũ.
    prompt_root  thư mục duy nhất được nhận tệp lời nhắc (CAO_HOME_DIR/tmp của CAO thử)
    prompts      thư mục cổng chép lời nhắc sang (600)
    records      thư mục ghi sổ của từng kết nối (thô, không commit)
    kill_grace   số giây giữa SIGTERM và SIGKILL

Sổ của mỗi kết nối: records/<terminal_id>-<pid>.json, ghi lại sau mỗi sự kiện: giờ kết nối, giờ thấy banner, giờ
thấy khung bracketed paste đầu tiên, giờ thấy `/exit`, các lần đổi kích thước, mã thoát, lý do kết thúc, cgroup.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import pty
import re
import select
import signal
import socket
import stat
import struct
import sys
import termios
import time

ENV_NAMES = ("HOME", "USER", "LOGNAME", "LANG", "PATH", "SHELL", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
             "SSH_AUTH_SOCK")
FIXED_ENV = {"CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN": "1", "DISABLE_AUTOUPDATER": "1"}
# Biến bản thử được xin thêm cho một bước (M2d: tắt tác vụ nền của Claude Code). Danh sách cố định: cấu hình của bước
# chỉ chọn TÊN trong đây, giá trị luôn là giá trị ở đây; client (CAO) không có đường nào chạm tới.
OPTIONAL_ENV = {"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"}
TERMS = ("tmux-256color", "screen-256color", "xterm-256color")
IDS = re.compile(r"[A-Za-z0-9_-]{1,64}")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
WORD = re.compile(r"[A-Za-z0-9._:\[\]-]{1,100}")
MODES = ("auto", "acceptEdits", "default", "plan")
VALUE_FLAGS = {"--permission-mode", "--session-id", "--model", "--effort", "--fallback-model",
               "--append-system-prompt-file", "--disallowedTools"}
ONCE = {"--permission-mode", "--session-id", "--append-system-prompt-file"}
PROMPT_MAX = 256 * 1024
HEADER_MAX = 64 * 1024
ANSI = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
PASTE_OPEN, PASTE_CLOSE = b"\x1b[200~", b"\x1b[201~"
# Claude Code vẽ khoảng trắng bằng mã dời con trỏ sang phải (CSI n C): bỏ hết mã ANSI thì banner thật thành
# "ClaudeCodev2.1.332" và mẫu cũ "Claude Code v\d" không bao giờ khớp (lần chạy thứ nhất: t_banner trống ở mọi bước).
# `plain` đổi CSI n C thành n khoảng trắng trước khi bỏ mã ANSI; mẫu vẫn cho phép thiếu khoảng trắng (phòng khi
# khoảng trắng được vẽ bằng một mã khác, như đặt cột tuyệt đối).
CUF = re.compile(rb"\x1b\[(\d{0,4})C")
BANNER = re.compile(rb"Welcome\s*to|Claude\s*Code\s*v\d")


def plain(data: bytes) -> bytes:
    """Chữ trên màn hình: mã dời con trỏ sang phải thành khoảng trắng, mọi mã ANSI khác bỏ đi."""
    return ANSI.sub(b"", CUF.sub(lambda m: b" " * min(int(m.group(1) or 1) or 1, 512), data))


def frame(kind: bytes, data: bytes = b"") -> bytes:
    return kind + struct.pack(">I", len(data)) + data


def frames(buf: bytearray):
    """Lấy mọi khung đã đủ khỏi buf."""
    while len(buf) >= 5:
        n = struct.unpack(">I", bytes(buf[1:5]))[0]
        if n > 1 << 20:
            raise ValueError("khung quá lớn")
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


class Record:
    def __init__(self, directory: str, tid: str):
        self.path = os.path.join(directory, f"{tid}-{os.getpid()}.json")
        self.data: dict = {"pid": os.getpid(), "terminal_id": tid, "winsizes": [], "pastes_open": 0,
                           "pastes_close": 0, "enters": 0, "enters_before_paste": 0, "downs_before_paste": 0,
                           "bytes_before_paste": 0, "input_bytes": 0, "output_bytes": 0, "signals": []}
        try:
            with open("/proc/self/cgroup") as f:
                self.data["cgroup"] = f.read().strip().split("::", 1)[-1]
        except OSError:
            self.data["cgroup"] = None

    def set(self, **kw) -> None:
        self.data.update(kw)
        self.flush()

    def flush(self) -> None:
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)


def copy_prompt(path: str, cfg: dict, tid: str) -> str:
    """Chép tệp lời nhắc của CAO sang thư mục riêng của cổng. Chỉ nhận đúng <prompt_root>/<tid>.prompt, mở không
    theo symlink, phải là tệp thường cùng uid, có trần kích thước."""
    root = os.path.realpath(cfg["prompt_root"])
    if os.path.dirname(path) != root or os.path.basename(path) != f"{tid}.prompt":
        raise PermissionError("tệp lời nhắc không đúng chỗ")
    dfd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(f"{tid}.prompt", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
    finally:
        os.close(dfd)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_size > PROMPT_MAX:
            raise PermissionError("tệp lời nhắc không phải tệp thường của mình, hoặc quá lớn")
        data = os.read(fd, PROMPT_MAX + 1)
    finally:
        os.close(fd)
    os.makedirs(cfg["prompts"], mode=0o700, exist_ok=True)
    out = os.path.join(cfg["prompts"], f"{tid}.prompt")
    wfd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(wfd, "wb") as f:
        f.write(data)
    return out


def build_argv(argv_in: list[str], cfg: dict, tid: str, rec: Record) -> list[str]:
    """Dựng lại argv chỉ từ danh sách cho phép: mỗi cờ là một đối số riêng trong VALUE_FLAGS, giá trị là đối số kế
    tiếp và phải qua kiểm. Mọi thứ khác (cờ lạ, dạng `--x=…`, cờ ngắn gộp, đối số không phải cờ, chữ
    bypassPermissions ở bất cứ đâu) bị từ chối; argv lạ vẫn được ghi vào sổ trước khi từ chối, để M4 biết CAO gửi gì.
    Task 6 không được chép kiểu cho qua cờ lạ."""
    out, seen, i = [cfg["claude"]], set(), 1
    unknown = [a for j, a in enumerate(argv_in[1:], 1)
               if a not in VALUE_FLAGS and not (j > 1 and argv_in[j - 1] in VALUE_FLAGS)]
    rec.set(unknown_args=mask(unknown))
    if any("bypasspermissions" in a.lower() for a in argv_in):
        raise PermissionError("có bypassPermissions trong argv")
    while i < len(argv_in):
        a = argv_in[i]
        if a not in VALUE_FLAGS:
            raise PermissionError(f"đối số không có trong danh sách cho phép: {a.split('=', 1)[0][:40]}")
        if a in ONCE and a in seen:
            raise PermissionError(f"{a} lặp lại")
        seen.add(a)
        if i + 1 >= len(argv_in):
            raise PermissionError(f"thiếu giá trị cho {a}")
        v = argv_in[i + 1]
        ok = {"--permission-mode": v in MODES, "--session-id": bool(UUID.fullmatch(v)),
              "--append-system-prompt-file": v.startswith("/")}.get(a, bool(WORD.fullmatch(v)) and v[0] != "-")
        if not ok:
            raise PermissionError(f"giá trị không hợp lệ cho {a}")
        if a == "--append-system-prompt-file":
            v = copy_prompt(v, cfg, tid)
        out += [a, v]
        i += 2
    if cfg.get("settings"):
        json.loads(cfg["settings"])
        out += ["--settings", cfg["settings"]]
    rec.set(argv_out=mask(out[1:]))
    return out


def optional_env(cfg: dict) -> dict:
    """Biến xin thêm của bước: `optional_env` của cấu hình phải là danh sách tên trong OPTIONAL_ENV (không có = rỗng);
    giá trị lấy từ OPTIONAL_ENV. Bất cứ thứ gì khác (tên lạ, không phải danh sách, phần tử không phải chuỗi, kể cả
    một dict tên → giá trị) bị từ chối."""
    names = cfg.get("optional_env")
    if names is None:
        return {}
    if not isinstance(names, list) or any(not isinstance(n, str) or n not in OPTIONAL_ENV for n in names):
        raise PermissionError("optional_env chỉ nhận danh sách tên trong OPTIONAL_ENV")
    return {n: OPTIONAL_ENV[n] for n in names}


def build_env(hdr: dict, cfg: dict) -> dict:
    """Môi trường của claude. Chỉ `term` lấy từ client (theo danh sách); phần còn lại từ cổng và cấu hình của bước."""
    env = {k: os.environ[k] for k in ENV_NAMES if k in os.environ}
    env.update(FIXED_ENV)
    term = hdr.get("term")
    env["TERM"] = term if term in TERMS else "xterm-256color"
    extra = cfg.get("extra_env") or {}
    if any(str(k) in OPTIONAL_ENV for k in extra):  # biến của OPTIONAL_ENV chỉ đi đường optional_env, giá trị cố định
        raise PermissionError("extra_env không được đặt biến của OPTIONAL_ENV")
    for k, v in extra.items():
        env[str(k)] = str(v)
    env.update(optional_env(cfg))
    return env


def read_header(sock: socket.socket) -> dict:
    buf = b""
    while b"\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise EOFError("kết nối đóng trước dòng đầu")
        buf += chunk
        if len(buf) > HEADER_MAX:
            raise ValueError("dòng đầu quá dài")
    line, rest = buf.split(b"\n", 1)
    hdr = json.loads(line)
    hdr["_rest"] = rest
    return hdr


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def kill_group(pgid: int, grace: float, rec: Record) -> None:
    """SIGHUP, rồi SIGTERM, rồi SIGKILL cho cả nhóm. Không lọc theo tên, chỉ theo nhóm của chính claude."""
    for sig, wait in ((signal.SIGHUP, 1.0), (signal.SIGTERM, grace), (signal.SIGKILL, 1.0)):
        if not group_alive(pgid):
            return
        try:
            os.killpg(pgid, sig)
            rec.data["signals"].append(signal.Signals(sig).name)
        except ProcessLookupError:
            return
        end = time.time() + wait
        while time.time() < end:
            try:
                os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                pass
            if not group_alive(pgid):
                return
            time.sleep(0.05)


def spawn(argv: list[str], env: dict, cwd: str, rows: int, cols: int) -> tuple[int, int]:
    pid, master = pty.fork()
    if pid == 0:  # con: pty.fork đã setsid và lấy pty làm tty điều khiển
        try:
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            for s in (signal.SIGPIPE, signal.SIGXFSZ, signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
                signal.signal(s, signal.SIG_DFL)  # tín hiệu bị bỏ qua thì vẫn bị bỏ qua sau exec
            os.closerange(3, 65536)  # socket của kết nối không được lọt sang claude
            os.chdir(cwd)
            os.execve(argv[0], argv, env)
        except BaseException:
            os._exit(127)
    return pid, master


def serve(sock: socket.socket, cfg: dict) -> int:
    t_connect = time.time()
    hdr = read_header(sock)
    ids = hdr.get("ids") or {}
    tid = ids.get("CAO_TERMINAL_ID") or "none"
    if not IDS.fullmatch(tid):
        tid = "bad"
    rec = Record(cfg["records"], tid)
    rows, cols = int(hdr.get("rows") or 50), int(hdr.get("cols") or 220)
    rec.set(t_connect=t_connect, t_client_start=hdr.get("t_start"), argv_in=mask(hdr.get("argv") or []),
            ids={k: v for k, v in ids.items() if isinstance(v, str) and IDS.fullmatch(v)}, initial=[rows, cols],
            cwd=cfg["cwd"], settings=bool(cfg.get("settings")), extra_env=sorted(cfg.get("extra_env") or {}))
    argv_in = hdr.get("argv") or []
    sid = next((argv_in[i + 1] for i, a in enumerate(argv_in[:-1]) if a == "--session-id"), None)
    if sid and UUID.fullmatch(sid):
        rec.set(sid=sid)  # bản đầy đủ chỉ ở sổ thô, để tìm bản ghi phiên (M1)
    try:
        argv = build_argv(argv_in, cfg, tid, rec)
        env = build_env(hdr, cfg)
    except (PermissionError, OSError, ValueError) as e:
        msg = f"probe-gate: từ chối: {e}".encode()
        rec.set(refused=str(e), end_reason="refused", exit_code=126)
        sock.sendall(frame(b"E", msg) + frame(b"X", struct.pack(">i", 126)))
        return 126
    pid, master = spawn(argv, env, cfg["cwd"], rows, cols)
    # optional_env: tên và giá trị (chỉ có thể là giá trị cố định của OPTIONAL_ENV) mà claude thật sự nhận
    rec.set(t_spawn=time.time(), child_pid=pid, env_names=sorted(env),
            optional_env={k: env[k] for k in OPTIONAL_ENV if k in env})
    try:
        return relay(sock, cfg, rec, hdr, pid, master)
    except BaseException:
        kill_group(pid, float(cfg.get("kill_grace", 3)), rec)  # lỗi giữa chừng: không để claude sống một mình
        rec.set(end_reason="gate_error", group_alive_after=group_alive(pid))
        raise


def relay(sock: socket.socket, cfg: dict, rec: Record, hdr: dict, pid: int, master: int) -> int:
    os.set_blocking(master, False)
    sock.setblocking(False)
    inbuf, to_master, to_sock = bytearray(hdr["_rest"]), bytearray(), bytearray()
    tail_out, tail_in = b"", b""
    pre_out, pre_saved = bytearray(), False  # màn hình trước lời giao: run_probe.py tìm hộp thoại lúc đầu trong đó

    def save_pre() -> None:
        nonlocal pre_saved
        if pre_saved:
            return
        pre_saved = True
        fd = os.open(rec.path[:-5] + ".pre.txt", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(plain(bytes(pre_out)))
    exit_code, reason = None, None
    while True:
        for kind, data in frames(inbuf):
            if kind == b"D":
                to_master += data
                rec.data["input_bytes"] += len(data)
                scan = tail_in + data
                rec.data["pastes_open"] += scan.count(PASTE_OPEN) - tail_in.count(PASTE_OPEN)
                rec.data["pastes_close"] += scan.count(PASTE_CLOSE) - tail_in.count(PASTE_CLOSE)
                rec.data["enters"] += data.count(b"\r")
                if "t_first_paste" not in rec.data:  # phím CAO gõ trước lời giao = nó trả lời một hộp thoại lúc đầu
                    pre = data.split(PASTE_OPEN, 1)[0]
                    rec.data["enters_before_paste"] += pre.count(b"\r")
                    rec.data["downs_before_paste"] += pre.count(b"\x1b[B") + pre.count(b"\x1bOB")
                    rec.data["bytes_before_paste"] += len(pre)
                if PASTE_OPEN in scan and "t_first_paste" not in rec.data:
                    rec.data["t_first_paste"] = time.time()
                    save_pre()
                if b"/exit" in scan and "t_exit_typed" not in rec.data:
                    rec.data["t_exit_typed"] = time.time()
                tail_in = scan[-16:]
                rec.flush()
            elif kind == b"W" and len(data) == 4:
                r, c = struct.unpack(">HH", data)
                fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", r, c, 0, 0))  # nhân gửi SIGWINCH
                rec.data["winsizes"].append([r, c, round(time.time(), 3)])
                rec.flush()
        if exit_code is None:
            try:
                wpid, status = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                wpid, status = pid, 0
            if wpid == pid:
                exit_code = os.waitstatus_to_exitcode(status)
                rec.set(t_child_exit=time.time(), exit_code=exit_code)
        rl = [sock] + ([master] if master is not None else [])
        wl = ([master] if to_master and master is not None else []) + ([sock] if to_sock else [])
        if exit_code is not None and not to_sock and master is None:
            break
        r, w, _ = select.select(rl, wl, [], 0.2)
        if master is not None and master in r:
            try:
                data = os.read(master, 65536)
            except BlockingIOError:
                data = None
            except OSError:  # EIO: không còn ai giữ đầu slave
                data = b""
            if data == b"":
                os.close(master)
                master = None
                if exit_code is None:
                    try:
                        _, status = os.waitpid(pid, 0)
                        exit_code = os.waitstatus_to_exitcode(status)
                    except ChildProcessError:
                        exit_code = 0
                    rec.set(t_child_exit=time.time(), exit_code=exit_code)
            elif data:
                to_sock += frame(b"D", data)
                rec.data["output_bytes"] += len(data)
                if not pre_saved and len(pre_out) < (1 << 20):
                    pre_out += data
                if "t_banner" not in rec.data:
                    tail_out = (tail_out + data)[-8192:]
                    if BANNER.search(plain(tail_out)):
                        rec.set(t_banner=time.time())
        elif exit_code is not None and master is not None:
            os.close(master)  # claude đã thoát và màn hình đã rút hết
            master = None
        if sock in r:
            try:
                chunk = sock.recv(65536)
            except BlockingIOError:
                chunk = None
            except OSError:
                chunk = b""
            if chunk == b"":
                reason = "client_closed"
                break
            if chunk:
                inbuf += chunk
        if master is not None and master in w and to_master:
            try:
                n = os.write(master, to_master)
                del to_master[:n]
            except BlockingIOError:
                pass
            except OSError:
                to_master.clear()
        if sock in w and to_sock:
            try:
                n = sock.send(to_sock)
                del to_sock[:n]
            except BlockingIOError:
                pass
            except OSError:
                reason = "client_closed"
                break
    save_pre()
    if reason == "client_closed":
        rec.set(t_eof=time.time())
        kill_group(pid, float(cfg.get("kill_grace", 3)), rec)
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass
        rec.set(end_reason="client_closed", group_alive_after=group_alive(pid))
        return 0
    try:
        sock.setblocking(True)
        sock.sendall(frame(b"X", struct.pack(">i", exit_code if exit_code is not None else 1)))
    except OSError:
        pass
    if group_alive(pid):  # claude thoát nhưng còn tiến trình trong nhóm của nó
        kill_group(pid, float(cfg.get("kill_grace", 3)), rec)
    rec.set(end_reason="child_exited", group_alive_after=group_alive(pid))
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--fd", type=int, required=True)
    p.add_argument("--config", required=True)
    a = p.parse_args()
    if "LISTEN_FDS" in os.environ and (os.environ.get("LISTEN_FDS") != "1" or a.fd != 3):
        print("probe-gate: systemd phải trao đúng một fd (3)", file=sys.stderr)
        return 2
    with open(a.config) as f:
        cfg = json.load(f)
    sock = socket.socket(fileno=a.fd)
    try:
        return serve(sock, cfg)
    except Exception as e:  # bản thử: ghi lỗi ra stderr (tệp log trong thư mục thô), không ra client
        print(f"probe-gate: lỗi {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    finally:
        try:
            sock.close()
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
