"""Ranh giới của hộp, đo trên hộp thật (cần bwrap, socat và đã chạy deploy/setup.sh)."""
import shutil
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
