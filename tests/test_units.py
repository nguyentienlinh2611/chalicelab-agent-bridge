"""Unit systemd --user của cổng chạy lệnh (deploy/hostexec_units.py). Chạy script thật với HOME, STATE tạm và một
`systemctl` giả trên PATH ghi lại mọi lời gọi: không test nào chạm systemd thật."""
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "deploy" / "hostexec_units.py"
SOCKET = "agent-bridge-exec.socket"
SERVICE = "agent-bridge-exec@.service"

# systemctl giả: ghi argv, và lúc gọi thì tệp unit và hook đã có chưa (để kiểm thứ tự). `list-units` in nội dung của
# FAKE_LIST nếu có (giả một phiên còn chạy). sudo và loginctl giả: chỉ ghi lại, test đòi không bao giờ bị gọi.
FAKE_SYSTEMCTL = """#!/bin/sh
u="$HOME/.config/systemd/user/agent-bridge-exec@.service"
h="$BRIDGE_STATE/run/hooks/deny_remote_writes.py"
printf '%s|units=%s|hook=%s\\n' "$*" "$([ -e "$u" ] && echo 1 || echo 0)" "$([ -f "$h" ] && echo 1 || echo 0)" >> "$FAKE_LOG"
case "$*" in *list-units*) [ -f "$FAKE_LIST" ] && cat "$FAKE_LIST";; esac
exit 0
"""
FAKE_OTHER = """#!/bin/sh
echo "$(basename "$0") $*|units=x|hook=x" >> "$FAKE_LOG"
exit 0
"""


@pytest.fixture
def host(tmp_path):
    home, state, fakebin = tmp_path / "home", tmp_path / "state", tmp_path / "fakebin"
    for d in (home, state, fakebin):
        d.mkdir()
    for name, text in (("systemctl", FAKE_SYSTEMCTL), ("sudo", FAKE_OTHER), ("loginctl", FAKE_OTHER)):
        (fakebin / name).write_text(text)
        (fakebin / name).chmod(0o755)
    env = {"HOME": str(home), "BRIDGE_STATE": str(state), "PATH": f"{fakebin}:/usr/bin:/bin",
           "FAKE_LOG": str(tmp_path / "calls.log"), "FAKE_LIST": str(tmp_path / "list.txt"), "LANG": "C.UTF-8"}

    def run(*args) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), *args], env=env, capture_output=True, text=True,
                              timeout=30, stdin=subprocess.DEVNULL)

    def calls() -> list[str]:
        p = tmp_path / "calls.log"
        return p.read_text().splitlines() if p.exists() else []

    units = home / ".config" / "systemd" / "user"
    return type("Host", (), {"run": staticmethod(run), "calls": staticmethod(calls), "units": units, "state": state,
                             "list": tmp_path / "list.txt", "hook": state / "run" / "hooks" / "deny_remote_writes.py"})


def directives(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in text.splitlines():
        if "=" in line and not line.startswith(("#", "[")):
            k, _, v = line.partition("=")
            out.setdefault(k.strip(), []).append(v.strip())
    return out


def test_units_render_with_socket_activation_and_cgroup_kill(host):
    r = host.run("install")
    assert r.returncode == 0, r.stderr
    sock, svc = (host.units / SOCKET).read_text(), (host.units / SERVICE).read_text()
    s, v = directives(sock), directives(svc)
    assert s["ListenStream"] == [f"{host.state}/exec/exec.sock"]
    assert s["Accept"] == ["yes"] and s["SocketMode"] == ["0600"] and s["DirectoryMode"] == ["0700"]
    assert s["MaxConnections"] == ["8"]
    assert v["ExecStart"] == [f"{REPO}/.venv/bin/python -m agent_bridge.hostexec"]
    assert f"PYTHONPATH={REPO}/src" in v["Environment"] and f"BRIDGE_STATE={host.state}" in v["Environment"]
    assert v["StandardInput"] == ["socket"] and v["KillMode"] == ["control-group"]
    assert v["StandardOutput"] == ["journal"] and v["StandardError"] == ["journal"]
    assert v["TimeoutStopSec"] == ["10"] and v["RuntimeMaxSec"] == ["8700"] and v["NoNewPrivileges"] == ["yes"]
    assert s["WantedBy"] == ["sockets.target"] and v["CollectMode"] == ["inactive-or-failed"]
    for text in (sock, svc):
        assert not re.search(r"@[A-Z]+@", text) and "sudo" not in text
    calls = [c.split("|")[0] for c in host.calls()]
    assert calls == ["--user daemon-reload", f"--user enable --now {SOCKET}"]
    assert not any(c.startswith(("sudo", "loginctl")) for c in host.calls())


def test_install_puts_the_hook_in_place_before_enabling_the_socket(host):
    r = host.run("install")
    assert r.returncode == 0, r.stderr
    src = (REPO / "deploy" / "hooks" / "deny_remote_writes.py").read_bytes()
    assert host.hook.read_bytes() == src and stat.S_ISREG(host.hook.lstat().st_mode)
    assert stat.S_IMODE(host.hook.stat().st_mode) & 0o077 == 0
    assert stat.S_IMODE(host.hook.parent.stat().st_mode) == 0o700
    enable = [c for c in host.calls() if " enable " in c]
    assert enable and enable[0].endswith("hook=1")              # hook có trước khi socket bật
    assert not list(host.hook.parent.glob(".*"))                # không sót tệp tạm


def test_install_replaces_a_hook_symlink_instead_of_writing_through_it(host, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    host.hook.parent.mkdir(parents=True)
    host.hook.symlink_to(victim)
    assert host.run("install").returncode == 0
    assert victim.read_text() == "keep" and not host.hook.is_symlink() and host.hook.is_file()


def test_uninstall_stops_sessions_before_deleting_the_files(host):
    assert host.run("install").returncode == 0
    r = host.run("uninstall")
    assert r.returncode == 0, r.stderr
    calls = host.calls()[2:]
    names = [c.split("|")[0] for c in calls]
    assert names == [f"--user disable --now {SOCKET}", "--user stop agent-bridge-exec@*.service",
                     "--user list-units agent-bridge-exec@* --no-legend", "--user daemon-reload"]
    assert all(c.endswith("units=1|hook=1") for c in calls[:3])     # tệp còn nguyên tới sau khi đã dừng và kiểm
    assert calls[3].split("|")[1] == "units=0"
    assert not (host.units / SOCKET).exists() and not (host.units / SERVICE).exists()
    assert str(host.state / "run" / "hostexec") in r.stdout          # mục 15: thư mục riêng của cổng được nêu tên


def test_uninstall_keeps_the_files_while_a_session_is_still_listed(host):
    assert host.run("install").returncode == 0
    host.list.write_text("agent-bridge-exec@0-1234-1000.service loaded active running x\n")
    r = host.run("uninstall")
    assert r.returncode != 0 and "agent-bridge-exec@0-1234-1000.service" in r.stderr
    assert (host.units / SOCKET).exists() and (host.units / SERVICE).exists()
    assert not any("daemon-reload" in c for c in host.calls()[2:])


def test_install_refuses_paths_systemd_would_misread(host, tmp_path):
    env_state = tmp_path / "state with space"
    env_state.mkdir()
    r = subprocess.run([sys.executable, str(SCRIPT), "install"], capture_output=True, text=True, timeout=30,
                       env={"HOME": str(tmp_path / "home"), "BRIDGE_STATE": str(env_state),
                            "PATH": f"{tmp_path / 'fakebin'}:/usr/bin:/bin", "FAKE_LOG": str(tmp_path / "calls.log")})
    assert r.returncode != 0 and not (host.units / SOCKET).exists() and host.calls() == []


def test_status_and_usage(host):
    assert host.run("status").returncode == 0
    assert host.run("bogus").returncode == 2
    assert all(" enable " not in c and " stop " not in c for c in host.calls())
    assert not os.path.exists(host.units / SOCKET)
