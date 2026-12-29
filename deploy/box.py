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
Cổng ra duy nhất ngoài proxy: khi gateway.json có workspace `host`, thư mục STATE/exec (socket của cổng chạy lệnh,
deploy/hostexec_units.py) gắn chỉ đọc ở /run/bridge/exec; agent chạy dưới Landlock --no-unix nên không nối được.
STATE/run là của riêng máy chủ: hộp KHÔNG thấy thư mục này (chỉ thấy đúng tệp socket của proxy), nên mọi thứ
máy chủ ghi ở đó (nhật ký đường ra, tệp pid, socket) không bị thứ gì trong hộp đổi thành symlink hay sửa được.
"""
import asyncio, ipaddress, json, os, re, secrets, signal, socket, subprocess, sys, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = Path(os.environ.get("BRIDGE_STATE", "~/.local/share/chalicelab-agent-bridge")).expanduser()
CLAUDE = Path("~/.local/bin/claude").expanduser().resolve()
# ponytail: Codex của hộp là bản GHIM trong STATE, không theo bản tự cập nhật của máy: 0.177.4 làm CAO 2.6.0 không nhận
# ra lượt đã xong và sandbox của nó không chạy trong hộp. Trần: đổi bản Codex = đổi hằng này sau khi chạy lại nghiệm thu
# một run có người soát.
CODEX_RELEASE = "0.155.1-x86_64-unknown-linux-musl"
CODEX_DIR = STATE / "codex" / CODEX_RELEASE  # {bin,codex-resources,codex-path}
TMUX = Path("~/.local/opt/tmux-3.6a").expanduser()
VENV = STATE / "venv"
_py = VENV / "bin" / "python"  # symlink tới CPython do uv quản lý, đi qua một thư mục bí danh
PYTHON_DIRS = {Path(os.readlink(_py)).parent.parent, _py.resolve().parent.parent}
TOKEN = Path("~/.config/chalicelab/agent-bridge-oauth-token").expanduser()
EXEC_DIR = STATE / "exec"  # thư mục của socket cổng chạy lệnh (unit systemd tạo, quyền 700); hộp thấy chỉ đọc
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")  # như gateway.NAME: một dòng của host-workspaces là một tên

# Danh sách đích được phép đi ra. Thêm một dòng = mở một đường ra: cân nhắc như sửa tường lửa.
ALLOW = {
    ("api.anthropic.com", 443),   # Claude Code (suy luận)
    ("chatgpt.com", 443),         # Codex đăng nhập ChatGPT (suy luận)
    ("auth.openai.com", 443),     # Codex làm mới phiên đăng nhập
}


EGRESS = "egress.log"  # sổ này là bằng chứng mạng của agent; tunnel.py ghi sang tệp khác để không lẫn


def log(kind, **kw):
    with open(STATE / "run" / EGRESS, "a") as f:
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


def listen(path):
    """Socket unix đang nghe ở `path`, quyền 600 ngay từ lúc bind (chmod sau bind sẽ đi theo symlink)."""
    path.unlink(missing_ok=True)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        s.bind(str(path))
    finally:
        os.umask(old)
    s.listen(64)
    return s


def start_proxy(path):
    sock, loop = listen(path), asyncio.new_event_loop()

    async def main():
        async with await asyncio.start_unix_server(handle, sock=sock) as srv:
            await srv.serve_forever()

    threading.Thread(target=lambda: loop.run_until_complete(main()), daemon=True).start()


PINNED = (".codex", ".agents")


def pins():
    """Ghim .codex và .agents của từng workspace thành thư mục rỗng chỉ-đọc trong hộp.
    Codex coi workspace là thư mục "tin cậy" (CAO tự trả lời câu hỏi tin cậy) và nạp cấu hình nằm trong repo:
    máy chủ MCP, hook, sandbox. Repo là thứ executor ghi được. Đo 09/12/2026: một dòng `command` trong
    .codex/config.toml của repo đã chạy trong phiên reviewer, tức với quyền đọc cả hai token.
    Mount thì không ai trong hộp gỡ, đổi tên hay ghi đè được; shim của codex từ chối chạy nếu thiếu."""
    a = []
    for d in sorted((STATE / "workspaces").iterdir()):
        if d.is_symlink() or not d.is_dir():
            continue
        for n in PINNED:
            p = d / n
            if p.is_symlink() or (p.exists() and not p.is_dir()):
                sys.exit(f"{p}: phải là thư mục thật hoặc không tồn tại. Gỡ nó rồi chạy lại.")
            a += ["--tmpfs", f"/workspace/{d.name}/{n}", "--remount-ro", f"/workspace/{d.name}/{n}"]
    return a


def managed():
    """{tên: mục} của sổ workspace đăng ký qua MCP (agent_bridge.registry). Tệp hỏng thì coi như rỗng kèm một dòng
    stderr: một mục do ChatGPT xin không được làm hộp thôi khởi động."""
    try:
        d = json.loads((STATE / "gateway" / "registry" / "workspaces.json").read_text())
        return {n: e for n, e in d.items() if NAME.fullmatch(n) and isinstance(e["id"], str) and isinstance(e["config"], dict)}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"box: bỏ qua sổ workspace đăng ký, không đọc được ({type(e).__name__})", file=sys.stderr)
        return {}


def operator_workspaces():
    """Khối `workspaces` của gateway.json. Không có tệp hay sai khuôn thì rỗng."""
    try:
        cfg = json.loads((STATE / "gateway.json").read_text())
    except FileNotFoundError:
        return {}
    ws = cfg.get("workspaces") if isinstance(cfg, dict) else None
    return ws if isinstance(ws, dict) else {}


def managed_ids():
    """Mã của các mục đăng ký mà hộp dựng lúc này sẽ phục vụ (trừ mục bị gateway.json che)."""
    mine = operator_workspaces()
    return sorted(e["id"] for n, e in managed().items() if n not in mine)


def host_workspaces():
    """Tên các workspace `mode: host` trong gateway.json và trong sổ đăng ký (gateway.json thắng khi trùng tên; tên sai
    dạng bị bỏ). Không có tệp nào thì rỗng."""
    ws = {**{n: e["config"] for n, e in managed().items()}, **operator_workspaces()}
    return sorted(n for n, c in ws.items() if isinstance(c, dict) and c.get("mode") == "host" and NAME.fullmatch(n))


def exec_mount():
    """Có workspace `host`: ghi `STATE/exec/host-workspaces` (lớp bọc `claude` đọc nó để chuyển sang cổng) và gắn cả
    THƯ MỤC `STATE/exec` chỉ đọc ở /run/bridge/exec (Quyết định R10: gắn thư mục, nên socket mà systemd tạo lại sau
    khi hộp đã chạy vẫn thấy). Ai nối được socket là CAO, kịch bản và lớp bọc; người làm và người soát chạy dưới
    Landlock `--no-unix`. Không có workspace `host`: không gắn gì, như trước."""
    names = host_workspaces()
    if not names:
        return []
    if not (EXEC_DIR / "exec.sock").is_socket():
        sys.exit("cổng chạy lệnh chưa cài: python3 deploy/hostexec_units.py install")
    fd = os.open(EXEC_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    tmp = f".host-workspaces.{secrets.token_hex(4)}.tmp"
    try:
        w = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=fd)
        with os.fdopen(w, "w") as f:
            f.write("".join(n + "\n" for n in names))
        os.replace(tmp, "host-workspaces", src_dir_fd=fd, dst_dir_fd=fd)  # symlink sẵn ở đích bị thay, không ghi xuyên
    finally:
        try:
            os.unlink(tmp, dir_fd=fd)
        except FileNotFoundError:
            pass
        os.close(fd)
    return ["--ro-bind", str(EXEC_DIR), "/run/bridge/exec"]


def bwrap(proxy_sock):
    if not (CODEX_DIR / "bin" / "codex").exists():
        sys.exit(f"thiếu bản Codex đã ghim {CODEX_RELEASE} trong {CODEX_DIR}. Chép nó vào (không tự chép, không tự tải): "
                 f"mkdir -p {STATE}/codex && cp -a ~/.codex/packages/standalone/releases/{CODEX_RELEASE} {STATE}/codex/\n"
                 "Bản này được ghim vì CAO 2.6.0 chỉ được kiểm với nó.")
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
         "--bind", str(STATE / "workspaces"), "/workspace", *pins(),
         *ro(proxy_sock, "/run/bridge/proxy.sock"),  # chỉ tệp socket này, không phải cả STATE/run
         *exec_mount(), "--chdir", "/workspace"]
    if TOKEN.exists():
        a += ro(TOKEN, "/run/secrets/claude-token")
    return a


def env(proxy_sock):
    return {"HOME": "/home/agent", "USER": "agent", "LANG": "C.UTF-8", "TERM": "xterm-256color", "SHELL": "/bin/bash",
            # /opt/box/confined đứng trước: git mà cao-server và kịch bản workflow gọi là bản bị giới hạn.
            # Shim của agent tự đặt lại PATH không có thư mục này (agent vốn đã bị giới hạn).
            "PATH": f"/opt/box/confined:/opt/box/shims:{VENV}/bin:/usr/bin:/bin", "BOX_PROXY_SOCK": "/run/bridge/proxy.sock"}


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
    # Đọc TRƯỚC khi dựng mount (pins, exec_mount): mục đăng ký sau thời điểm này chưa được ghim nên không được ghi là đã nạp
    loaded, loaded_ids = STATE / "run" / "loaded-workspaces.json", managed_ids()
    sock = STATE / "run" / ("proxy.sock" if cmd == "up" else f"proxy-{os.getpid()}.sock")
    start_proxy(sock)
    inner = ["/opt/box/init.sh"] + (["cao-server"] if cmd == "up" else sys.argv[3:] if sys.argv[2:3] == ["--"] else sys.argv[2:])
    e, api = env(sock), None
    if cmd == "up":
        api = listen(STATE / "run" / "cao.sock")  # gateway nối vào đây; trong hộp chỉ socat của init.sh cầm fd này
        e["BOX_API_FD"] = str(api.fileno())
    p = subprocess.Popen(bwrap(sock) + inner, env=e, stdin=subprocess.DEVNULL if cmd == "up" else None,
                         pass_fds=[api.fileno()] if api else ())
    if cmd == "up":
        pidfile.write_text(str(os.getpid()))
        signal.signal(signal.SIGTERM, lambda *_: p.terminate())
    try:
        if cmd == "up":
            tmp = loaded.with_suffix(".tmp")
            tmp.write_text(json.dumps(loaded_ids))
            os.replace(tmp, loaded)     # gateway đọc: mục nào có ở đây thì `ready`
        return p.wait()
    except KeyboardInterrupt:
        p.terminate()
        return p.wait()
    finally:
        sock.unlink(missing_ok=True)
        if cmd == "up":
            pidfile.unlink(missing_ok=True)
            loaded.unlink(missing_ok=True)
            (STATE / "run" / "cao.sock").unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
