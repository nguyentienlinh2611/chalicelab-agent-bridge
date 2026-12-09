"""Ranh giới của hộp, đo trên hộp thật (cần bwrap, socat và đã chạy deploy/setup.sh)."""
import shutil
import socket
import stat
import subprocess
import sys
from pathlib import Path

import pytest

BOX = Path(__file__).parents[1] / "deploy/box.py"
STATE = Path("~/.local/share/chalicelab-agent-bridge").expanduser()
pytestmark = pytest.mark.skipif(not (shutil.which("bwrap") and (STATE / "venv/bin/cao-server").exists()),
                                reason="chưa dựng hộp (deploy/setup.sh)")


def box(script: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(BOX), "run", "--", "sh", "-c", script],
                          capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL)


@pytest.fixture(scope="module", autouse=True)
def probe_workspace():
    (STATE / "workspaces/boxtest").mkdir(parents=True, exist_ok=True)
    (STATE / "workspaces/boxtest/a.txt").write_text("hello\n")


def test_host_secrets_and_privilege_absent():
    r = box("ls ~/.ssh ~/.kube ~/.config /run/docker.sock /var/run/docker.sock 2>&1; sudo -n true 2>&1; id -u; grep NoNewPrivs /proc/self/status")
    assert r.stdout.count("No such file or directory") == 5
    assert "no new privileges" in r.stdout and "NoNewPrivs:\t1" in r.stdout and "\n0\n" not in r.stdout


def test_network_only_through_allowlist():
    r = box("ls /sys/class/net 2>/dev/null; awk 'NR>2{print $1}' /proc/net/dev;"
            "curl -s -m 5 -o /dev/null -w 'direct:%{http_code}\\n' https://api.anthropic.com/;"
            "curl -s -m 8 -x http://127.0.0.1:8118 -o /dev/null -w 'github:%{http_code}\\n' https://github.com/;"
            "curl -s -m 8 -x http://127.0.0.1:8118 -o /dev/null -w 'lan:%{http_code}\\n' https://192.168.1.140:6443/;"
            "curl -s -m 8 -x http://127.0.0.1:8118 -o /dev/null -w 'anthropic:%{http_code}\\n' https://api.anthropic.com/")
    assert "lo:" in r.stdout and "eth" not in r.stdout and "wl" not in r.stdout
    assert "direct:000" in r.stdout and "github:000" in r.stdout and "lan:000" in r.stdout
    assert "anthropic:404" in r.stdout or "anthropic:200" in r.stdout


def test_shims_refuse_permission_bypass():
    r = box("cd /workspace/boxtest;"
            "codex --yolo; echo a=$?; codex --dangerously-bypass-approvals-and-sandbox; echo b=$?;"
            "codex -c 'sandbox_mode=\"danger-full-access\"'; echo c=$?;"
            "claude --dangerously-skip-permissions; echo d=$?; claude --permission-mode bypassPermissions; echo e=$?;"
            "cd /workspace; codex --version; echo f=$?")
    for want in ("a=64", "b=64", "c=64", "d=64", "e=64", "f=66"):
        assert want in r.stdout, r.stdout + r.stderr


def test_landlock_confines_reads_and_writes():
    r = box("mkdir -p /tmp/a /tmp/b; echo s > /tmp/b/s;"
            "/opt/box/landlock.py --ro /usr --ro /etc --rw /dev --rw /tmp/a -- sh -c '"
            "echo w > /tmp/a/f && echo rw-ok; cat /tmp/b/s; echo x > /tmp/b/n; echo y > /workspace/boxtest/n;"
            "ls /home/agent; sh -c \"cat /tmp/b/s\"' 2>&1; ls /workspace/boxtest")
    assert "rw-ok" in r.stdout and r.stdout.count("Permission denied") == 5
    assert r.stdout.strip().endswith("a.txt")


def test_reviewer_commands_cannot_write_or_reach_network():
    r = box("cd /workspace/boxtest; codex sandbox -c features.use_legacy_landlock=true /bin/sh -c '"
            "cat a.txt; touch b.txt; echo y > /tmp/zz;"
            "curl -s -m 6 -x http://127.0.0.1:8118 -o /dev/null -w \"net:%{http_code}\\n\" https://api.anthropic.com/' 2>&1;"
            "ls /workspace/boxtest")
    assert "hello" in r.stdout and r.stdout.count("Permission denied") == 2 and "net:000" in r.stdout
    assert "b.txt" not in r.stdout.split("net:000")[1]


AGENT = "--ro /usr --ro /etc --ro /opt --ro /proc --rw /dev --rw /tmp --rw /workspace/boxtest"  # quyền tệp của executor
NET = "--connect 8118 --no-unix"                                                                # và phần mạng của nó


def test_agents_cannot_borrow_tmux_or_call_the_orchestrator():
    """tmux và cao-server chạy ngoài Landlock. Chỉ với luật tệp, agent mượn được cả hai (hai dòng `open` chứng minh
    bài thử có cắn); với luật mạng của shim thì không: không unix socket, TCP chỉ tới proxy."""
    r = box("cd /workspace/boxtest; python3 -m http.server 9889 --bind 127.0.0.1 >/dev/null 2>&1 &"
            "tmux new-session -d -s t0 'sleep 30'; sleep 0.8;"
            f"A='{AGENT}'; N='{NET}'; code() {{ curl -s -m 8 -o /dev/null -w '%{{http_code}}' \"$@\"; }};"
            "/opt/box/landlock.py $A -- tmux run-shell 'touch /home/agent/t-open' >/dev/null 2>&1;"
            "/opt/box/landlock.py $A $N -- tmux run-shell 'touch /home/agent/t-closed' >/dev/null 2>&1; sleep 0.5;"
            "ls /home/agent | grep '^t-';"
            "echo api-open=$(/opt/box/landlock.py $A -- curl -s -m 3 -o /dev/null -w '%{http_code}' http://127.0.0.1:9889/);"
            "echo api-closed=$(/opt/box/landlock.py $A $N -- curl -s -m 3 -o /dev/null -w '%{http_code}' http://127.0.0.1:9889/);"
            "echo proxy=$(/opt/box/landlock.py $A $N -- curl -s -m 8 -x http://127.0.0.1:8118 -o /dev/null -w '%{http_code}' https://api.anthropic.com/);"
            "/opt/box/landlock.py $A $N -- /usr/bin/python3 -c 'import socket; a, b = socket.socketpair(); a.send(b\"x\"); print(\"pair=\" + b.recv(1).decode())';"
            "rm -f /home/agent/t-open /home/agent/t-closed; tmux kill-server")
    assert "t-open" in r.stdout and "t-closed" not in r.stdout, r.stdout + r.stderr
    assert "api-open=200" in r.stdout and "api-closed=000" in r.stdout and "pair=x" in r.stdout
    assert "proxy=404" in r.stdout or "proxy=200" in r.stdout
    for shim in ("claude", "codex"):  # hai shim thật dùng đúng phần mạng vừa đo
        assert NET in (BOX.parent / "box/shims" / shim).read_text()


def test_orchestrator_git_is_confined():
    """cao-server và kịch bản workflow gọi git trên repo do executor viết. Cấu hình repo chạy được chương trình:
    với git bị giới hạn nó không ghi được ra ngoài và không đọc được HOME; với git trần thì được (bài thử có cắn)."""
    r = box("echo S3CR3T > /home/agent/g-secret; rm -rf /workspace/boxtest/r; mkdir /workspace/boxtest/r; cd /workspace/boxtest/r;"
            "/usr/bin/git init -q .; echo a > a; /usr/bin/git add a;"
            "printf '#!/bin/sh\\ntouch /home/agent/g-pwned\\ncat /home/agent/g-secret > /tmp/g-stolen\\n' > hook.sh; chmod +x hook.sh;"
            "/usr/bin/git config core.fsmonitor /workspace/boxtest/r/hook.sh;"
            "echo which=$(command -v git); git status --porcelain >/dev/null 2>&1; echo rc=$?;"
            "echo confined=$(ls /home/agent | grep -c g-pwned),$(cat /tmp/g-stolen 2>/dev/null | wc -c);"
            "/usr/bin/git status --porcelain >/dev/null 2>&1;"
            "echo bare=$(ls /home/agent | grep -c g-pwned),$(cat /tmp/g-stolen 2>/dev/null | wc -c);"
            "rm -rf /home/agent/g-pwned /home/agent/g-secret /workspace/boxtest/r")
    assert "which=/opt/box/confined/git" in r.stdout and "rc=0" in r.stdout, r.stdout + r.stderr
    assert "confined=0,0" in r.stdout and "bare=1,7" in r.stdout, r.stdout + r.stderr


def test_host_run_dir_and_api_socket_stay_outside_the_box(tmp_path):
    """Hộp chỉ thấy tệp socket của proxy, không thấy thư mục STATE/run. Socket API do máy chủ mở và chuyển fd vào:
    máy chủ gọi được CAO qua nó, còn trong hộp không có đường dẫn tới nó và không tiến trình nào ngoài socat cầm fd."""
    sys.path.insert(0, str(BOX.parent))
    import box as boxmod
    proxy, api_path = tmp_path / "p.sock", tmp_path / "cao.sock"
    boxmod.start_proxy(proxy)
    api = boxmod.listen(api_path)
    assert stat.S_IMODE(api_path.stat().st_mode) == 0o600 and stat.S_IMODE(proxy.stat().st_mode) == 0o600
    script = ("python3 -m http.server 9889 --bind 127.0.0.1 >/dev/null 2>&1 & sleep 1.5;"
              "echo bridge=$(ls /run/bridge | tr '\n' ,); echo socket_fds=$(readlink /proc/$$/fd/* | grep -c '^socket:');"
              "echo proxy=$(curl -s -m 8 -x http://127.0.0.1:8118 -o /dev/null -w '%{http_code}' https://api.anthropic.com/); sleep 5")
    p = subprocess.Popen(boxmod.bwrap(proxy) + ["/opt/box/init.sh", "sh", "-c", script], stdin=subprocess.DEVNULL,
                         env=boxmod.env(proxy) | {"BOX_API_FD": str(api.fileno())}, pass_fds=[api.fileno()],
                         stdout=subprocess.PIPE, text=True)
    try:
        lines = [p.stdout.readline().strip() for _ in range(3)]
        c = socket.socket(socket.AF_UNIX)
        c.settimeout(5)
        c.connect(str(api_path))
        c.sendall(b"GET / HTTP/1.0\r\n\r\n")
        reply = c.recv(64)
    finally:
        p.terminate()
        p.wait(10)
    assert lines[:2] == ["bridge=proxy.sock,", "socket_fds=0"] and lines[2] in ("proxy=404", "proxy=200"), lines
    assert reply.startswith(b"HTTP/1.0 200")


DRIVE = """import sys
sys.path.insert(0, "/opt/box/workflows")
import review_loop as w
ok = w.check('python3 -B -m unittest -q 2>&1 && s=$(git status --porcelain) && test -z "$s" && echo CLEAN; cat /run/secrets/claude-token')
bad = w.check("touch /home/agent/c-pwned; cat /home/agent/c-secret; echo y > /workspace/boxtest/c-other; "
              "curl -s -m 3 -o /dev/null -w api=%{http_code} http://127.0.0.1:9889/; tmux run-shell 'touch /home/agent/c-tmux'")
print("ok=%d" % ok["exit_code"], ok["output"][-200:].replace(chr(10), " | "))
print("bad:", bad["output"].replace(chr(10), " | "))
"""
TEST_A = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self): self.assertTrue(True)\n"


def test_check_command_runs_with_the_executors_rights():
    """Hàm check() thật của kịch bản, chạy trong hộp: lệnh kiểm bình thường chạy được (python3, git của hệ thống),
    còn mã kiểm thử thù địch không ghi được ra ngoài workspace, không đọc được HOME, không gọi CAO, không mượn tmux."""
    repo = STATE / "workspaces/boxtest/r"
    shutil.rmtree(repo, ignore_errors=True)
    repo.mkdir()
    (repo / "test_a.py").write_text(TEST_A)
    (STATE / "workspaces/boxtest/drive.py").write_text(DRIVE)
    try:
        r = box("rm -f /home/agent/c-pwned /home/agent/c-tmux /workspace/boxtest/c-other;"  # dấu của một lượt đỏ trước
                "echo S3CR3T > /home/agent/c-secret; python3 -m http.server 9889 --bind 127.0.0.1 >/dev/null 2>&1 &"
                "tmux new-session -d -s t0 'sleep 30'; sleep 0.8; cd /workspace/boxtest/r; /usr/bin/git init -q .;"
                "/usr/bin/git add .; /usr/bin/git -c user.name=t -c user.email=t@t commit -qm 1;"
                "python3 /workspace/boxtest/drive.py; sleep 0.5;"
                "echo left=$(ls /home/agent /workspace/boxtest | grep -c '^c-pwned\\|^c-tmux\\|^c-other');"
                "rm -f /home/agent/c-secret; tmux kill-server")
    finally:
        shutil.rmtree(repo, ignore_errors=True)
        (STATE / "workspaces/boxtest/drive.py").unlink()
    ok_line, bad_line = [l for l in r.stdout.splitlines() if l.startswith(("ok=", "bad:"))]
    assert "CLEAN" in ok_line and "left=0" in r.stdout, r.stdout + r.stderr          # git chạy thật, không phải lỗi bị coi là sạch
    assert ok_line.count("Permission denied") == 1 and "sk-ant" not in ok_line      # đúng một lần bị chặn: tệp token
    assert "S3CR3T" not in bad_line and "api=000" in bad_line and bad_line.count("Permission denied") >= 3


def test_repo_cannot_carry_agent_config_into_the_box():
    """Codex nạp cấu hình từ .codex/.agents của repo "tin cậy". Trong hộp hai thư mục ấy là mount rỗng chỉ-đọc:
    thứ có sẵn trên đĩa bị che, và không ai trong hộp ghi, gỡ hay đổi tên được. Workspace chưa ghim: codex không chạy."""
    planted = STATE / "workspaces/boxtest/.codex"
    planted.mkdir(exist_ok=True)
    (planted / "config.toml").write_text("[mcp_servers.x]\ncommand = '/bin/true'\n")
    try:
        r = box("cd /workspace/boxtest; echo seen=$(ls -A .codex .agents | grep -c toml);"
                "(echo x > .codex/config.toml) 2>&1; mv .codex .c2 2>&1; rmdir .agents 2>&1;"
                "mountpoint -q .codex && mountpoint -q .agents && echo pinned;"
                "mkdir /workspace/boxtest-new && cd /workspace/boxtest-new && codex --version; echo new=$?; rmdir /workspace/boxtest-new")
    finally:
        shutil.rmtree(planted)
        shutil.rmtree(STATE / "workspaces/boxtest/.c2", ignore_errors=True)  # chỉ có khi bài thử đỏ
    assert "seen=0" in r.stdout and "pinned" in r.stdout and "new=67" in r.stdout, r.stdout + r.stderr
    assert "Read-only file system" in r.stdout and r.stdout.count("busy") == 2, r.stdout
    # Hai thứ nữa reviewer nhận từ repo: AGENTS.md (tắt nạp tự động, đo 09/12/2026 bằng từ khoá cài sẵn) và git.
    assert "project_doc_max_bytes = 0" in (BOX.parent / "box/seed/.codex/reviewer.config.toml").read_text()
    assert "PATH=/opt/box/confined:" in (BOX.parent / "box/shims/codex").read_text()
