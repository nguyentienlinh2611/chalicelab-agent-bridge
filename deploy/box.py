#!/usr/bin/env python3
"""Hộp chạy CAO: cao-server + tmux + mọi agent nằm trong MỘT sandbox bubblewrap.

    box.py up              chạy cao-server trong hộp (tiền cảnh; Ctrl-C hoặc `down` để tắt)
    box.py run -- CMD...   chạy một lệnh trong hộp mới, cùng HOME và workspace (để cài profile, kiểm thử)
    box.py down            tắt hộp đang chạy (mọi tiến trình bên trong chết theo)

Ranh giới mà hộp ép (tmux và git worktree KHÔNG phải ranh giới):
  - tệp: chỉ thấy /usr (chỉ đọc), HOME riêng, thư mục workspaces; không có ~/.ssh, ~/.claude,
    ~/.config, ~/.kube, chalicelab-deploy hay docker.sock của máy chủ;
  - mạng: network namespace riêng, không có đường ra nào ngoài proxy CONNECT theo danh sách ALLOW;
  - tiến trình: PID namespace riêng, tắt hộp là chết hết; không root, không sudo (no_new_privs).
Cổng vào duy nhất: API của cao-server qua unix socket STATE/run/cao.sock (quyền 600).
"""
import asyncio, ipaddress, json, os, signal, subprocess, sys, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = Path(os.environ.get("BRIDGE_STATE", "~/.local/share/chalicelab-agent-bridge")).expanduser()
CLAUDE = Path("~/.local/bin/claude").expanduser().resolve()
CODEX_DIR = Path("~/.local/bin/codex").expanduser().resolve().parent.parent  # .../<release>/{bin,codex-resources,codex-path}
TMUX = Path("~/.local/opt/tmux-3.6a").expanduser()
VENV = STATE / "venv"
_py = VENV / "bin" / "python"  # symlink tới CPython do uv quản lý, đi qua một thư mục bí danh
PYTHON_DIRS = {Path(os.readlink(_py)).parent.parent, _py.resolve().parent.parent}
TOKEN = Path("~/.config/chalicelab/agent-bridge-oauth-token").expanduser()

# Danh sách đích được phép đi ra. Thêm một dòng = mở một đường ra: cân nhắc như sửa tường lửa.
ALLOW = {
    ("api.anthropic.com", 443),   # Claude Code (suy luận)
    ("chatgpt.com", 443),         # Codex đăng nhập ChatGPT (suy luận)
    ("auth.openai.com", 443),     # Codex làm mới phiên đăng nhập
}


def log(kind, **kw):
    with open(STATE / "run" / "egress.log", "a") as f:
        f.write(json.dumps({"ts": round(time.time(), 3), "kind": kind, **kw}) + "\n")


async def handle(r, w):
    try:
        parts = (await asyncio.wait_for(r.readline(), 10)).decode("latin1").split()
        while (await r.readline()) not in (b"\r\n", b"\n", b""):
            pass
        if len(parts) < 2 or parts[0] != "CONNECT":
            log("deny", why="not-connect", target=" ".join(parts[:2]))
            w.write(b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
            return
        host, _, port = parts[1].rpartition(":")
        if (host.lower(), int(port)) not in ALLOW:
            log("deny", target=parts[1])
            w.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
            return
        ur, uw = await asyncio.open_connection(host, int(port))
        peer = uw.get_extra_info("peername")[0]
        if not ipaddress.ip_address(peer).is_global:  # tên được phép nhưng trỏ về mạng nội bộ
            log("deny", why="non-global-address", target=parts[1], peer=peer)
            uw.close()
            w.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
            return
        log("allow", target=parts[1])
        w.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await w.drain()

        async def pump(a, b):
            try:
                while d := await a.read(65536):
                    b.write(d)
                    await b.drain()
            except Exception:
                pass
            finally:
                b.close()

        await asyncio.gather(pump(r, uw), pump(ur, w))
    except Exception as e:
        log("error", error=repr(e)[:200])
    finally:
        w.close()


def start_proxy(path):
    path.unlink(missing_ok=True)
    loop = asyncio.new_event_loop()

    async def main():
        srv = await asyncio.start_unix_server(handle, path=str(path))
        os.chmod(path, 0o600)
        async with srv:
            await srv.serve_forever()

    threading.Thread(target=lambda: loop.run_until_complete(main()), daemon=True).start()
    while not path.exists():
        time.sleep(0.01)


def bwrap(proxy_sock):
    ro = lambda src, dst=None: ["--ro-bind", str(src), str(dst or src)]
    a = ["bwrap", "--unshare-user", "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--unshare-cgroup-try",
         "--unshare-net", "--die-with-parent", "--new-session",
         *ro("/usr"), "--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin",
         "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
         *ro("/etc/ssl"), *ro("/etc/ld.so.cache"), *ro("/etc/nsswitch.conf"), *ro("/etc/alternatives"),
         *ro(HERE / "box/etc/passwd", "/etc/passwd"), *ro(HERE / "box/etc/group", "/etc/group"),
         *ro(HERE / "box/etc/hosts", "/etc/hosts"),
         "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/run",
         *ro(CLAUDE, "/opt/claude/claude"), *ro(CODEX_DIR, "/opt/codex"), *ro(TMUX, "/opt/tmux"),
         *ro(HERE / "box", "/opt/box"), *ro(VENV), *[x for d in sorted(PYTHON_DIRS) for x in ro(d)],
         "--bind", str(STATE / "home"), "/home/agent",
         "--bind", str(STATE / "workspaces"), "/workspace",
         "--bind", str(STATE / "run"), "/run/bridge",
         "--chdir", "/workspace"]
    if TOKEN.exists():
        a += ro(TOKEN, "/run/secrets/claude-token")
    return a


def env(proxy_sock):
    return {"HOME": "/home/agent", "USER": "agent", "LANG": "C.UTF-8", "TERM": "xterm-256color", "SHELL": "/bin/bash",
            "PATH": f"/opt/box/shims:{VENV}/bin:/usr/bin:/bin", "BOX_PROXY_SOCK": f"/run/bridge/{proxy_sock.name}"}


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    pidfile = STATE / "run" / "box.pid"
    for d in ("home", "workspaces", "run"):
        (STATE / d).mkdir(parents=True, exist_ok=True)
    os.chmod(STATE, 0o700)
    if cmd == "down":
        os.kill(int(pidfile.read_text()), signal.SIGTERM)
        return 0
    if cmd not in ("up", "run"):
        print(__doc__)
        return 2
    sock = STATE / "run" / ("proxy.sock" if cmd == "up" else f"proxy-{os.getpid()}.sock")
    start_proxy(sock)
    inner = ["/opt/box/init.sh"] + (["cao-server"] if cmd == "up" else sys.argv[3:] if sys.argv[2:3] == ["--"] else sys.argv[2:])
    p = subprocess.Popen(bwrap(sock) + inner, env=env(sock), stdin=subprocess.DEVNULL if cmd == "up" else None)
    if cmd == "up":
        pidfile.write_text(str(os.getpid()))
        signal.signal(signal.SIGTERM, lambda *_: p.terminate())
    try:
        return p.wait()
    except KeyboardInterrupt:
        p.terminate()
        return p.wait()
    finally:
        sock.unlink(missing_ok=True)
        if cmd == "up":
            pidfile.unlink(missing_ok=True)
            (STATE / "run" / "cao.sock").unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
