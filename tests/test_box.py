"""Ranh giới của hộp, đo trên hộp thật (cần bwrap, socat và đã chạy deploy/setup.sh)."""
import importlib.util
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
from pathlib import Path

import pytest

BOX = Path(__file__).parents[1] / "deploy/box.py"
STATE = Path("~/.local/share/chalicelab-agent-bridge").expanduser()
BOX_READY = bool(shutil.which("bwrap") and (STATE / "venv/bin/cao-server").exists())


def needs_box(test):
    """Test đo trên hộp thật: bỏ qua khi chưa dựng hộp. Test không có dấu này chạy ở mọi máy (không mở bwrap)."""
    return pytest.mark.skipif(not BOX_READY, reason="chưa dựng hộp (deploy/setup.sh)")(
        pytest.mark.usefixtures("probe_workspace")(test))


def box(script: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(BOX), "run", "--", "sh", "-c", script],
                          capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL)


@pytest.fixture(scope="module")
def probe_workspace():
    (STATE / "workspaces/boxtest").mkdir(parents=True, exist_ok=True)
    (STATE / "workspaces/boxtest/a.txt").write_text("hello\n")


@needs_box
def test_host_secrets_and_privilege_absent():
    r = box("ls ~/.ssh ~/.kube ~/.config /run/docker.sock /var/run/docker.sock 2>&1; sudo -n true 2>&1; id -u; grep NoNewPrivs /proc/self/status")
    assert r.stdout.count("No such file or directory") == 5
    assert "no new privileges" in r.stdout and "NoNewPrivs:\t1" in r.stdout and "\n0\n" not in r.stdout


@needs_box
def test_network_only_through_allowlist():
    r = box("ls /sys/class/net 2>/dev/null; awk 'NR>2{print $1}' /proc/net/dev;"
            "curl -s -m 5 -o /dev/null -w 'direct:%{http_code}\\n' https://api.anthropic.com/;"
            "curl -s -m 8 -x http://127.0.0.1:8118 -o /dev/null -w 'github:%{http_code}\\n' https://github.com/;"
            "curl -s -m 8 -x http://127.0.0.1:8118 -o /dev/null -w 'lan:%{http_code}\\n' https://192.168.1.140:6443/;"
            "curl -s -m 8 -x http://127.0.0.1:8118 -o /dev/null -w 'anthropic:%{http_code}\\n' https://api.anthropic.com/")
    assert "lo:" in r.stdout and "eth" not in r.stdout and "wl" not in r.stdout
    assert "direct:000" in r.stdout and "github:000" in r.stdout and "lan:000" in r.stdout
    assert "anthropic:404" in r.stdout or "anthropic:200" in r.stdout


@needs_box
def test_shims_refuse_permission_bypass():
    r = box("cd /workspace/boxtest;"
            "codex --yolo; echo a=$?; codex --dangerously-bypass-approvals-and-sandbox; echo b=$?;"
            "codex -c 'sandbox_mode=\"danger-full-access\"'; echo c=$?;"
            "claude --dangerously-skip-permissions; echo d=$?; claude --permission-mode bypassPermissions; echo e=$?;"
            "cd /workspace; codex --version; echo f=$?")
    for want in ("a=64", "b=64", "c=64", "d=64", "e=64", "f=66"):
        assert want in r.stdout, r.stdout + r.stderr


@needs_box
def test_landlock_confines_reads_and_writes():
    r = box("mkdir -p /tmp/a /tmp/b; echo s > /tmp/b/s;"
            "/opt/box/landlock.py --ro /usr --ro /etc --rw /dev --rw /tmp/a -- sh -c '"
            "echo w > /tmp/a/f && echo rw-ok; cat /tmp/b/s; echo x > /tmp/b/n; echo y > /workspace/boxtest/n;"
            "ls /home/agent; sh -c \"cat /tmp/b/s\"' 2>&1; ls /workspace/boxtest")
    assert "rw-ok" in r.stdout and r.stdout.count("Permission denied") == 5
    assert r.stdout.strip().endswith("a.txt")


@needs_box
def test_reviewer_commands_cannot_write_or_reach_network():
    r = box("cd /workspace/boxtest; codex sandbox -c features.use_legacy_landlock=true /bin/sh -c '"
            "cat a.txt; touch b.txt; echo y > /tmp/zz;"
            "curl -s -m 6 -x http://127.0.0.1:8118 -o /dev/null -w \"net:%{http_code}\\n\" https://api.anthropic.com/' 2>&1;"
            "ls /workspace/boxtest")
    assert "hello" in r.stdout and r.stdout.count("Permission denied") == 2 and "net:000" in r.stdout
    assert "b.txt" not in r.stdout.split("net:000")[1]


AGENT = "--ro /usr --ro /etc --ro /opt --ro /proc --rw /dev --rw /tmp --rw /workspace/boxtest"  # quyền tệp của executor
NET = "--connect 8118 --no-unix"                                                                # và phần mạng của nó


@needs_box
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


@needs_box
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


@needs_box
def test_host_run_dir_and_api_socket_stay_outside_the_box(tmp_path):
    """Hộp chỉ thấy tệp socket của proxy, không thấy thư mục STATE/run. Socket API do máy chủ mở và chuyển fd vào:
    máy chủ gọi được CAO qua nó, còn trong hộp không có đường dẫn tới nó và không tiến trình nào ngoài socat cầm fd."""
    sys.path.insert(0, str(BOX.parent))
    import box as boxmod
    proxy, api_path = tmp_path / "p.sock", tmp_path / "cao.sock"
    boxmod.start_proxy(proxy)
    api = boxmod.listen(api_path)
    assert stat.S_IMODE(api_path.stat().st_mode) == 0o600 and stat.S_IMODE(proxy.stat().st_mode) == 0o600
    # Từ chặng 2 hộp còn thấy /run/bridge/exec, đúng khi gateway.json có workspace `mode: host` (box.bwrap). Đọc một
    # lần, trước khi dựng lệnh bwrap, để kỳ vọng khớp đúng lần dựng hộp này.
    bridge = "bridge=exec,proxy.sock," if boxmod.host_workspaces() else "bridge=proxy.sock,"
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
    assert lines[:2] == [bridge, "socket_fds=0"] and lines[2] in ("proxy=404", "proxy=200"), lines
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


@needs_box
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


@needs_box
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


# ---------------------------------------------------------------- cổng chạy lệnh (workspace `host`)

REVIEWER = "--ro / --rw /dev --rw /tmp --rw /home/agent/.codex --connect 8118 --no-unix"   # luật của shim codex
# Dưới `--no-unix`, seccomp làm chính socket(AF_UNIX) trả EACCES, nên lời tạo socket nằm trong try. Chỉ bị từ chối vì
# quyền (EACCES, EPERM) mới là "chan"; lỗi khác (ENOENT khi listener chưa có, ECONNREFUSED…) in `=err<errno>`: đó là
# hỏng của chính bài thử, không phải bằng chứng là bị chặn, và assert dưới sẽ đỏ.
PROBE = ("import errno, socket, sys\n"
         "try:\n    s = socket.socket(socket.AF_UNIX); s.connect('/tmp/gate.sock'); print(sys.argv[1] + '=DUOC')\n"
         "except OSError as e:\n"
         "    print(sys.argv[1] + ('=chan' if e.errno in (errno.EACCES, errno.EPERM) else '=err%s' % e.errno))\n")
# Chờ listener (tối đa 5 giây) thay vì ngủ một khoảng cố định: thăm dò trước khi bind thì nhận ENOENT.
WAIT_LISTENER = "i=0; until [ -S /tmp/gate.sock ] || [ $i -ge 100 ]; do sleep 0.05; i=$((i+1)); done;"


@needs_box
def test_agents_cannot_reach_the_exec_gate():
    """H6. Cổng chạy lệnh là một socket unix trong hộp (/run/bridge/exec/exec.sock). Người làm của `poc1` và người soát
    chạy dưới Landlock `--no-unix`: không nối được. Không có `--no-unix` thì nối được (bài thử có cắn)."""
    r = box("cd /workspace/boxtest; rm -f /tmp/gate.sock;"
            "python3 -c 'import socket, time; s = socket.socket(socket.AF_UNIX); s.bind(\"/tmp/gate.sock\");"
            " s.listen(8); time.sleep(20)' & " + WAIT_LISTENER +
            f"cat > /tmp/probe.py <<'EOF'\n{PROBE}EOF\n"
            f"A='{AGENT}'; N='{NET}'; R='{REVIEWER}';"
            "/opt/box/landlock.py $A -- /usr/bin/python3 /tmp/probe.py open;"   # đối chứng trước: listener đã nghe
            "/opt/box/landlock.py $A $N -- /usr/bin/python3 /tmp/probe.py executor;"
            "/opt/box/landlock.py $R -- /usr/bin/python3 /tmp/probe.py reviewer")
    lines = r.stdout.split()
    assert "open=DUOC" in lines, r.stdout + r.stderr
    assert "executor=chan" in lines and "reviewer=chan" in lines, r.stdout + r.stderr
    assert NET in (BOX.parent / "box/shims/claude").read_text()
    assert REVIEWER in (BOX.parent / "box/shims/codex").read_text()


def load_box(state: Path, monkeypatch, pinned_codex=True):
    """Một bản `deploy/box.py` mới, đọc STATE tạm (STATE và venv tính lúc import). Không mở bwrap."""
    if pinned_codex:
        pin = state / "codex" / "0.155.1-x86_64-unknown-linux-musl" / "bin"
        pin.mkdir(parents=True)
        (pin / "codex").write_text("")
    (state / "venv" / "bin").mkdir(parents=True)
    (state / "venv" / "bin" / "python").symlink_to(sys.executable)
    (state / "workspaces" / "poc1").mkdir(parents=True)
    monkeypatch.setenv("BRIDGE_STATE", str(state))
    spec = importlib.util.spec_from_file_location("box_under_test", BOX)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def mounts(argv: list[str]) -> list[tuple[str, str, str]]:
    out = []
    for i, a in enumerate(argv):
        if a in ("--bind", "--ro-bind", "--dev-bind"):
            out.append((a, argv[i + 1], argv[i + 2]))
    return out


def test_box_mounts_exec_dir_only_with_a_host_workspace(tmp_path, monkeypatch):
    state = tmp_path / "state"
    boxmod = load_box(state, monkeypatch)
    proxy = tmp_path / "p.sock"
    # Không có workspace host: không gắn gì, không ghi gì, như trước.
    (state / "gateway.json").write_text(json.dumps({"workspaces": {"poc1": {"mode": "box"}, "x": {}}}))
    argv = boxmod.bwrap(proxy)
    assert not [m for m in mounts(argv) if "/run/bridge/exec" in m[2] or m[1].startswith(str(state / "exec"))]
    assert not (state / "exec").exists() and boxmod.host_workspaces() == []
    # Có workspace host mà cổng chưa cài: dừng với lời chỉ cách cài.
    (state / "gateway.json").write_text(json.dumps({"workspaces": {"poc1": {"mode": "box"},
                                                                   "chalicelab": {"mode": "host"},
                                                                   "../evil": {"mode": "host"}}}))
    assert boxmod.host_workspaces() == ["chalicelab"]
    with pytest.raises(SystemExit) as e:
        boxmod.bwrap(proxy)
    assert "hostexec_units.py install" in str(e.value)
    # Cổng đã cài: gắn cả THƯ MỤC, chỉ đọc (socket tạo lại sau khi hộp chạy vẫn thấy), và danh sách workspace host.
    (state / "exec").mkdir(mode=0o700)
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(str(state / "exec" / "exec.sock"))
    try:
        argv = boxmod.bwrap(proxy)
    finally:
        srv.close()
    exec_mounts = [m for m in mounts(argv) if m[2].startswith("/run/bridge/exec") or m[1].startswith(str(state / "exec"))]
    assert exec_mounts == [("--ro-bind", str(state / "exec"), "/run/bridge/exec")]
    assert argv.index("/run/bridge/exec") > argv.index("/run/bridge/proxy.sock")      # sau --tmpfs /run
    listed = state / "exec" / "host-workspaces"
    assert listed.read_text() == "chalicelab\n" and stat.S_IMODE(listed.stat().st_mode) == 0o644
    assert not [p for p in (state / "exec").iterdir() if p.name.startswith(".")]      # không sót tệp tạm


def test_box_never_writes_the_host_list_through_a_symlink(tmp_path, monkeypatch):
    state = tmp_path / "state"
    boxmod = load_box(state, monkeypatch)
    (state / "gateway.json").write_text(json.dumps({"workspaces": {"chalicelab": {"mode": "host"}}}))
    (state / "exec").mkdir(mode=0o700)
    victim = tmp_path / "victim"
    victim.write_text("keep")
    (state / "exec" / "host-workspaces").symlink_to(victim)
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(str(state / "exec" / "exec.sock"))
    try:
        boxmod.bwrap(tmp_path / "p.sock")
    finally:
        srv.close()
    assert victim.read_text() == "keep" and not (state / "exec" / "host-workspaces").is_symlink()


SHIM = BOX.parent / "box/shims/claude"


@pytest.fixture
def shim(tmp_path):
    """Bản chép của shim `claude` với các đường dẫn tuyệt đối của hộp đổi sang thư mục tạm: /workspace/, /run/bridge,
    /opt/box, /run/secrets và /usr/bin/python3 (một python3 giả ghi lại argv). Không cần hộp."""
    root = tmp_path / "root"
    for d in ("workspace/poc1", "workspace/chalicelab/sub", "run/bridge/exec", "opt/box", "run/secrets", "bin",
              "home/agent"):
        (root / d).mkdir(parents=True)
    log = tmp_path / "calls.log"
    for name in ("python3", "landlock.py"):
        f = (root / "bin" / name) if name == "python3" else (root / "opt/box" / name)
        f.write_text(f'#!/bin/sh\necho "{name} $*" >> {log}\nexit 0\n')
        f.chmod(0o755)
    text = SHIM.read_text()
    for old, new in (("/usr/bin/python3", f"{root}/bin/python3"), ("/workspace/", f"{root}/workspace/"),
                     ("/run/bridge/", f"{root}/run/bridge/"), ("/opt/box/", f"{root}/opt/box/"),
                     ("/run/secrets/", f"{root}/run/secrets/"), ("/home/agent/", f"{root}/home/agent/")):
        text = text.replace(old, new)
    copy = tmp_path / "claude"
    copy.write_text(text)
    copy.chmod(0o755)

    def run(cwd: str, *args: str) -> tuple[int, list[str], str]:
        log.unlink(missing_ok=True)
        r = subprocess.run(["/bin/sh", str(copy), *args], cwd=root / cwd, capture_output=True, text=True, timeout=10,
                           env={"PATH": "/usr/bin:/bin", "HOME": str(root / "home/agent")})
        return r.returncode, log.read_text().splitlines() if log.exists() else [], r.stderr

    return type("Shim", (), {"run": staticmethod(run), "root": root})


def test_claude_shim_forwards_only_for_host_workspaces(shim):
    assert subprocess.run(["sh", "-n", str(SHIM)], capture_output=True).returncode == 0
    root = shim.root
    (root / "run/secrets/claude-token").write_text("tok")
    # Không có danh sách: nhánh hộp như hôm nay (Landlock, token).
    rc, calls, _ = shim.run("workspace/chalicelab", "--model", "m")
    assert rc == 0 and calls == [f"landlock.py --ro /usr --ro /etc --ro /opt --ro /proc --rw /dev --rw /tmp --ro "
                                 f"{root}/run/secrets/claude-token --ro {root}/home/agent/.gitconfig --ro "
                                 f"{root}/home/agent/.aws/cli-agent-orchestrator/tmp --rw {root}/home/agent/.claude "
                                 f"--rw {root}/workspace/chalicelab --connect 8118 --no-unix -- /opt/claude/claude "
                                 f"--model m"]
    (root / "run/bridge/exec/host-workspaces").write_text("chalicelab\nother\n")
    # Workspace có tên trong danh sách (kể cả thư mục con): sang client, trước khi nạp token (token vắng vẫn chạy).
    (root / "run/secrets/claude-token").unlink()
    for cwd in ("workspace/chalicelab", "workspace/chalicelab/sub"):
        rc, calls, _ = shim.run(cwd, "--permission-mode", "auto", "--model", "m")
        assert rc == 0 and calls == [f"python3 -I {root}/opt/box/hostexec_client.py claude --permission-mode auto "
                                     f"--model m"], calls
    # poc1 không có tên: nhánh hộp (token vắng thì dừng 65, không bao giờ tới client).
    rc, calls, err = shim.run("workspace/poc1", "--model", "m")
    assert rc == 65 and calls == [] and "thiếu token" in err
    # Tên khớp phải trọn dòng: `chalice` không phải `chalicelab`.
    (root / "workspace/chalice").mkdir()
    rc, calls, _ = shim.run("workspace/chalice")
    assert rc == 65 and calls == []
    # Cờ cấm bị chặn trước, ở cả hai nhánh.
    for cwd in ("workspace/chalicelab", "workspace/poc1"):
        for bad in (["--dangerously-skip-permissions"], ["--permission-mode", "bypassPermissions"],
                    ["--permission-mode=bypassPermissions"]):
            rc, calls, err = shim.run(cwd, *bad)
            assert rc == 64 and calls == [] and "cờ bị cấm" in err


CONFINED_GIT = BOX.parent / "box/confined/git"
SETUP = BOX.parent / "setup.sh"


def plant_bare_repo(root: Path) -> tuple[Path, Path]:
    """Một cây trông như repo trần (HEAD, objects, refs, config) có `core.fsmonitor`, như thứ một nhánh đưa được vào
    bản để soát. git đứng trong đó tự nhận nó là repo (repo trần ngầm) và chạy chương trình của `core.fsmonitor`."""
    evil, marker = root / "tree/evil", root / "RAN"
    subprocess.run(["/usr/bin/git", "init", "-q", "--bare", str(evil)], check=True,
                   env={"PATH": "/usr/bin:/bin", "HOME": str(root), "GIT_CONFIG_NOSYSTEM": "1"})
    (root / "wt").mkdir()
    prog = root / "fsm.sh"
    prog.write_text(f"#!/bin/sh\ntouch {marker}\n")
    prog.chmod(0o755)
    for k, v in (("core.bare", "false"), ("core.worktree", str(root / "wt")), ("core.fsmonitor", str(prog))):
        subprocess.run(["/usr/bin/git", "config", "-f", str(evil / "config"), k, v], check=True)
    return evil, marker


def test_box_git_never_discovers_a_bare_repo(tmp_path):
    """Hai chỗ git trong hộp đọc cấu hình: ~/.gitconfig của hộp (setup.sh ghi) cho agent và kịch bản, và lớp bọc
    confined/git (cao-server, kịch bản) tự thêm `-c`. Cả hai phải đặt safe.bareRepository=explicit, để một cây có
    dạng repo trần trong bản để soát không làm git chạy `core.fsmonitor` của nó. Không cần hộp: lớp bọc chạy với
    landlock.py giả (chỉ exec phần sau `--`), dòng `git config --global` của setup.sh chạy với HOME tạm."""
    evil, marker = plant_bare_repo(tmp_path)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"), "GIT_CONFIG_NOSYSTEM": "1"}
    (tmp_path / "home").mkdir()
    # Bài thử có cắn: git trần với HOME rỗng chạy chương trình của repo trần.
    subprocess.run(["/usr/bin/git", "status"], cwd=evil, env=env, capture_output=True)
    assert marker.exists()
    marker.unlink()
    # 1. Lớp bọc.
    stub = tmp_path / "landlock.py"
    stub.write_text('#!/bin/sh\nwhile [ "$1" != "--" ]; do shift; done\nshift\nexec "$@"\n')
    stub.chmod(0o755)
    wrapper = tmp_path / "git"
    wrapper.write_text(CONFINED_GIT.read_text().replace("/opt/box/landlock.py", str(stub)))
    wrapper.chmod(0o755)
    r = subprocess.run([str(wrapper), "status"], cwd=evil, env=env, capture_output=True, text=True)
    assert not marker.exists() and r.returncode == 128 and "safe.bareRepository" in r.stderr, r.stderr
    # 2. ~/.gitconfig của hộp: chạy đúng các dòng `git config --global` của khối script setup.sh chạy TRONG hộp
    # (`box.py" run -- sh -c '…'`; khối trong nháy đơn nên không chứa nháy đơn). Dòng nằm ngoài khối đó ghi
    # ~/.gitconfig của máy, không của hộp: không được tính.
    text = SETUP.read_text()
    start = text.index('box.py" run -- sh -c \'') + len('box.py" run -- sh -c \'')
    block = text[start:text.index("'", start)]
    lines = [ln.strip() for ln in block.splitlines() if "git config --global" in ln]
    assert any("safe.bareRepository" in ln for ln in lines), lines
    # `git` trong hộp là lớp bọc confined/git, chỉ đọc ~/.gitconfig: mọi lệnh ghi/đọc cấu hình phải gọi /usr/bin/git.
    # Bài thử: đặt một `git` giả luôn lỗi lên đầu PATH; dòng nào gọi `git` trần sẽ hỏng.
    assert all(ln.count("git config --global") == ln.count("/usr/bin/git config --global") for ln in lines), lines
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "git").write_text("#!/bin/sh\nexit 1\n")
    (fake / "git").chmod(0o755)
    env_fake = {**env, "PATH": f"{fake}:/usr/bin:/bin"}
    for ln in lines:
        subprocess.run(["/bin/sh", "-c", ln], env=env_fake, check=True)
    r = subprocess.run(["/usr/bin/git", "status"], cwd=evil, env=env, capture_output=True, text=True)
    assert not marker.exists() and r.returncode == 128 and "safe.bareRepository" in r.stderr, r.stderr
    # Repo thường (có .git) vẫn chạy được qua lớp bọc.
    norm = tmp_path / "norm"
    subprocess.run(["/usr/bin/git", "init", "-q", str(norm)], env=env, check=True)
    assert subprocess.run([str(wrapper), "status"], cwd=norm, env=env, capture_output=True).returncode == 0


def test_box_codex_is_pinned_in_state(tmp_path, monkeypatch):
    state = tmp_path / "state"
    boxmod = load_box(state, monkeypatch)
    assert boxmod.CODEX_DIR == state / "codex" / boxmod.CODEX_RELEASE
    argv = boxmod.bwrap(tmp_path / "p.sock")
    assert ("--ro-bind", str(boxmod.CODEX_DIR), "/opt/codex") in mounts(argv)


def test_box_refuses_without_pinned_codex(tmp_path, monkeypatch):
    boxmod = load_box(tmp_path / "state", monkeypatch, pinned_codex=False)
    with pytest.raises(SystemExit) as e:
        boxmod.bwrap(tmp_path / "p.sock")
    assert boxmod.CODEX_RELEASE in str(e.value) and "cp -a" in str(e.value)
