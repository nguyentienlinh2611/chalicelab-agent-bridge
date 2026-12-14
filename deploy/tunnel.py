#!/usr/bin/env python3
"""Hộp chạy tunnel-client của OpenAI: đường để ChatGPT.com gọi vào MỘT máy chủ MCP.

    tunnel.py up gateway      gateway 11 công cụ sau tunnel (tiền cảnh; Ctrl-C hoặc `down` để tắt), cùng approver
                              (nút Duyệt/Từ chối trên Telegram) nếu đã ghi danh Telegram
    tunnel.py up probe        máy chủ thử hai công cụ sau tunnel (cổng 5), không chạm tới CAO
    tunnel.py run -- CMD...   chạy một lệnh trong hộp giống hệt nhưng KHÔNG có mã tunnel và khoá (để đo ranh giới)
    tunnel.py down            tắt

Tắt là hết đường vào: tunnel-client chỉ gọi RA, không có cổng nào nghe trên máy.

Ranh giới mà hộp ép (hộp riêng, không chung gì với hộp CAO ở box.py):
  - mạng: network namespace riêng; đường ra duy nhất là proxy CONNECT tới api.openai.com:443.
    Không tới được mạng LAN, cụm k3s, loopback của máy chủ hay cao-server.
  - tệp: /usr, tệp chạy tunnel-client, mã của repo này (chỉ đọc); ghi được đúng STATE/tunnel.
    Không có HOME thật, ~/.ssh, ~/.config, tệp bí mật, hay STATE/run (socket của CAO).
  - gateway chạy NGOÀI hộp này (nó cần socket của CAO); tunnel-client chỉ thấy tệp socket MCP của gateway,
    tức chỉ nói được MCP với 11 công cụ.
  - máy chủ không ghi gì vào STATE/tunnel (thư mục hộp ghi được): socket, nhật ký của gateway và tệp pid
    nằm ở STATE/run, nơi hộp không thấy. Tệp trong STATE/tunnel do tunnel-client viết: đừng tin nội dung.
  - kênh: chỉ `main`. Harpoon (máy khách HTTP mà tunnel-client có thể mở tới địa chỉ nội bộ) và việc dò
    OAuth đều tắt bằng cờ; nếu cờ có sót thì ranh giới mạng ở trên vẫn chặn.
Mã tunnel và khoá chạy (và mã tổ chức org-... nếu có) được tìm theo mẫu trong tệp SECRET, vào hộp qua
biến môi trường, không ghi ra đâu.
"""
import os, re, signal, subprocess, sys, time
from pathlib import Path

import box  # proxy CONNECT theo danh sách và thư mục STATE dùng chung với hộp CAO

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DIR = box.STATE / "tunnel"                                    # vùng ghi duy nhất của hộp này
RUN = box.STATE / "run"                                       # của riêng máy chủ; hộp chỉ thấy hai tệp socket trong đó
GW_SOCK = RUN / "gateway.sock"
BIN = box.STATE / "tunnel-client" / "tunnel-client-runtime"   # v0.0.22 linux-amd64, xem docs/tunnel-setup.md
SECRET = Path(os.environ.get("BRIDGE_TUNNEL_SECRET", "~/.config/chalicelab/openai-tunnel.env")).expanduser()
PY = REPO / ".venv/bin/python"
PROBE = ["--mcp.command", f"{PY} -m agent_bridge.probe"]  # stdio, chạy trong hộp
GATEWAY = ["--mcp.server-url", "channel=main,url=http://gateway/mcp,unix-socket=/run/gateway.sock"]
box.ALLOW = {("api.openai.com", 443)}  # proxy của tiến trình NÀY; hộp CAO chạy tiến trình khác, danh sách khác
box.EGRESS = "tunnel-egress.log"       # không ghi chung sổ với hộp CAO: get_execution_evidence đọc sổ kia làm bằng chứng của agent


def secrets():
    t = SECRET.read_text()
    tid, key = re.search(r"tunnel_[0-9a-f]{32}\b", t), re.search(r"sk-[A-Za-z0-9_-]{20,}", t)
    if not (tid and key):
        sys.exit(f"{SECRET}: không thấy mã tunnel (tunnel_ + 32 hex) hoặc khoá chạy (sk-...)")
    org = re.search(r"\borg-[A-Za-z0-9]{10,}", t)  # tuỳ chọn: lối thoát mà lỗi 401 tunnel_active_organization_required gợi ý; chưa đo
    return {"CONTROL_PLANE_TUNNEL_ID": tid.group(), "CONTROL_PLANE_API_KEY": key.group(),
            **({"CONTROL_PLANE_ORGANIZATION_ID": org.group()} if org else {})}


def bwrap(proxy_sock):
    ro = lambda src, dst=None: ["--ro-bind", str(src), str(dst or src)]
    pydirs = {Path(os.readlink(PY)).parent.parent, PY.resolve().parent.parent}  # venv trỏ tới CPython của uv
    return ["bwrap", "--unshare-user", "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--unshare-cgroup-try",
            "--unshare-net", "--die-with-parent", "--new-session",
            *ro("/usr"), "--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin",
            "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            *ro("/etc/ssl"), *ro("/etc/ld.so.cache"), *ro("/etc/nsswitch.conf"), *ro("/etc/alternatives"),
            *ro(HERE / "box/etc/passwd", "/etc/passwd"), *ro(HERE / "box/etc/group", "/etc/group"),
            *ro(HERE / "box/etc/hosts", "/etc/hosts"),
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            *ro(BIN.parent, "/opt/tunnel-client"), *ro(HERE / "box/init.sh", "/opt/box/init.sh"),
            *ro(REPO / "src"), *ro(REPO / ".venv"), *[x for d in sorted(pydirs) for x in ro(d)],
            "--bind", str(DIR), "/run/tunnel", "--chdir", "/run/tunnel",
            *ro(proxy_sock, "/run/proxy.sock"), *(ro(GW_SOCK, "/run/gateway.sock") if GW_SOCK.exists() else [])]


CLIENT = ["/opt/tunnel-client/tunnel-client-runtime", "run",
          "--http-proxy", "http://127.0.0.1:8118",
          "--control-plane.poll-channel", "main",            # danh sách kênh: không có `harpoon`
          "--mcp.oauth-discovery", "disabled",
          "--harpoon.hosts-include-loopback=false", "--harpoon.hosts-include-private=false",
          "--health.unix-socket", "/run/tunnel/health.sock",  # đọc từ ngoài: curl --unix-socket .../tunnel/health.sock
          "--log.file", "/run/tunnel/tunnel-client.log"]


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    pidfile = RUN / "tunnel.pid"
    for d in (DIR, RUN):
        d.mkdir(parents=True, exist_ok=True)
    os.chmod(box.STATE, 0o700)
    os.chmod(DIR, 0o700)
    if cmd == "down":
        os.kill(int(pidfile.read_text()), signal.SIGTERM)
        return 0
    mode = sys.argv[2] if cmd == "up" and len(sys.argv) > 2 else ""
    if cmd not in ("up", "run") or (cmd == "up" and mode not in ("gateway", "probe")):
        print(__doc__)  # `up` trần không chạy gì: đưa gateway ra ChatGPT phải là việc gõ rõ ra
        return 2
    env = {"HOME": "/run/tunnel", "USER": "agent", "LANG": "C.UTF-8", "PATH": "/usr/bin:/bin",
           "BOX_PROXY_SOCK": "/run/proxy.sock", "BRIDGE_PROBE_LOG": "/run/tunnel/probe.log"}
    sock = RUN / ("tunnel-proxy.sock" if cmd == "up" else f"tunnel-proxy-{os.getpid()}.sock")
    probe = mode == "probe"
    inner = CLIENT + (PROBE if probe else GATEWAY) if cmd == "up" else sys.argv[3:] if sys.argv[2:3] == ["--"] else sys.argv[2:]
    gateway = approver = None
    if cmd == "up":
        env |= secrets()
        (DIR / "health.sock").unlink(missing_ok=True)
        if not probe:  # gateway ở ngoài hộp, bằng uid này; hộp chỉ thấy socket của nó
            gw_sock = GW_SOCK
            gw_sock.unlink(missing_ok=True)
            host_env = {"PATH": "/usr/bin:/bin", "HOME": os.environ["HOME"], "PYTHONPATH": str(REPO / "src"),
                        **({"BRIDGE_STATE": os.environ["BRIDGE_STATE"]} if "BRIDGE_STATE" in os.environ else {})}
            gateway = subprocess.Popen([str(PY), "-m", "agent_bridge.gateway", "serve", str(gw_sock)], env=host_env,
                                       stdin=subprocess.DEVNULL, stderr=open(RUN / "gateway.log", "a"))
            for _ in range(100):
                if gw_sock.exists() or gateway.poll() is not None:
                    break
                time.sleep(0.1)
            if not gw_sock.exists():
                gateway.kill()
                sys.exit("gateway không lên; xem " + str(RUN / "gateway.log"))
            # Cùng gốc STATE với telegram.CONF (không nhập agent_bridge: deploy/ không có src trên đường nhập).
            # Approver cũng ở ngoài hộp: nó gọi api.telegram.org và giữ token. Nó thoát sớm thì tunnel vẫn chạy.
            if (box.STATE / "gateway" / "telegram.json").exists():
                approver = subprocess.Popen([str(PY), "-m", "agent_bridge.approver"], env=host_env,
                                            stdin=subprocess.DEVNULL, stderr=open(RUN / "approver.log", "a"))
    box.start_proxy(sock)
    p = subprocess.Popen(bwrap(sock) + ["/opt/box/init.sh"] + inner, env=env, stdin=subprocess.DEVNULL if cmd == "up" else None)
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
        if approver:
            approver.terminate()
        if gateway:
            gateway.terminate()
            GW_SOCK.unlink(missing_ok=True)
        if cmd == "up":
            pidfile.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
