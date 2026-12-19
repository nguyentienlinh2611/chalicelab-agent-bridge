"""Unit systemd --user của cổng chạy lệnh (deploy/hostexec_units.py). Chạy script thật với HOME, STATE tạm và một
`systemctl` giả trên PATH ghi lại mọi lời gọi: không test nào chạm systemd thật."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "deploy" / "hostexec_units.py"
SOCKET = "agent-bridge-exec.socket"
SERVICE = "agent-bridge-exec@.service"

# systemctl giả: ghi argv, và lúc gọi thì tệp unit đã có chưa (để kiểm thứ tự). `list-units` in nội dung của
# FAKE_LIST nếu có (giả một phiên còn chạy). sudo và loginctl giả: chỉ ghi lại, test đòi không bao giờ bị gọi.
FAKE_SYSTEMCTL = """#!/bin/sh
u="$HOME/.config/systemd/user/agent-bridge-exec@.service"
printf '%s|units=%s\\n' "$*" "$([ -e "$u" ] && echo 1 || echo 0)" >> "$FAKE_LOG"
case "$*" in *list-units*) [ -f "$FAKE_LIST" ] && cat "$FAKE_LIST";; esac
exit 0
"""
FAKE_OTHER = """#!/bin/sh
echo "$(basename "$0") $*|units=x" >> "$FAKE_LOG"
exit 0
"""
# Bản hook mà các bản cài trước 18/12/2026 để lại (spec 18.2). Tên viết rời: cả repo chỉ còn một dòng mang tên này,
# là dòng xoá bản cũ trong deploy/hostexec_units.py.
OLD_HOOK = "deny_remote" + "_writes.py"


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
                             "list": tmp_path / "list.txt", "old_hook": state / "run" / "hooks" / OLD_HOOK})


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


def test_install_adds_no_command_filter(host):
    """Spec 18.2: cầu nối không còn cài hook nào. Cài trên máy sạch không tạo thư mục hook và không nhắc tới nó. (Tên
    test không mang chữ "hook": đường dẫn tạm của pytest lấy tên test, và nó được in ra.)"""
    r = host.run("install")
    assert r.returncode == 0, r.stderr
    assert not host.old_hook.parent.exists() and not (host.state / "run").exists()
    assert "hook" not in (r.stdout + r.stderr).lower()
    assert not (REPO / "deploy" / "hooks" / OLD_HOOK).exists()


@pytest.mark.parametrize("left", ["file", "symlink", "with_other_file"])
def test_install_removes_a_leftover_hook_copy(host, tmp_path, left):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    host.old_hook.parent.mkdir(parents=True, mode=0o700)
    if left == "symlink":
        host.old_hook.symlink_to(victim)                        # gỡ symlink, không đụng tệp nó trỏ tới
    else:
        host.old_hook.write_text("# old hook\n")
    other = host.old_hook.parent / "mine.txt"
    if left == "with_other_file":
        other.write_text("x")
    r = host.run("install")
    assert r.returncode == 0, r.stderr
    assert not host.old_hook.exists() and not host.old_hook.is_symlink() and victim.read_text() == "keep"
    assert str(host.old_hook) in r.stdout                       # nói rõ đã xoá gì
    # thư mục chỉ bị xoá khi rỗng: tệp khác của người vận hành ở đó còn nguyên
    assert host.old_hook.parent.exists() is (left == "with_other_file")
    assert other.exists() is (left == "with_other_file")
    assert (host.units / SOCKET).exists() and any(" enable " in c for c in host.calls())


def test_install_never_follows_a_symlinked_leftover_folder(host, tmp_path):
    """HU-1: thư mục của tệp cũ là symlink thì không xoá gì qua nó, và cài đặt vẫn xong."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / host.old_hook.name).write_text("mine\n")
    host.old_hook.parent.parent.mkdir(parents=True, exist_ok=True)
    host.old_hook.parent.symlink_to(elsewhere, target_is_directory=True)
    r = host.run("install")
    assert r.returncode == 0, r.stderr
    assert (elsewhere / host.old_hook.name).read_text() == "mine\n" and "Đã xoá" not in r.stdout
    assert host.old_hook.parent.is_symlink() and (host.units / SOCKET).exists()


def test_install_goes_on_when_the_leftover_cannot_be_removed(host):
    host.old_hook.mkdir(parents=True)                           # một thư mục ở chỗ tệp: không xoá, không dừng cài
    (host.old_hook / "x").write_text("x")
    r = host.run("install")
    assert r.returncode == 0, r.stderr
    assert (host.old_hook / "x").exists() and (host.units / SOCKET).exists()


def test_uninstall_stops_sessions_before_deleting_the_files(host):
    assert host.run("install").returncode == 0
    r = host.run("uninstall")
    assert r.returncode == 0, r.stderr
    calls = host.calls()[2:]
    names = [c.split("|")[0] for c in calls]
    assert names == [f"--user disable --now {SOCKET}", "--user stop agent-bridge-exec@*.service",
                     "--user list-units agent-bridge-exec@* --no-legend", "--user daemon-reload"]
    assert all(c.endswith("units=1") for c in calls[:3])            # tệp còn nguyên tới sau khi đã dừng và kiểm
    assert calls[3].split("|")[1] == "units=0"
    assert not (host.units / SOCKET).exists() and not (host.units / SERVICE).exists()
    assert str(host.state / "run" / "hostexec") in r.stdout          # mục 15: thư mục riêng của cổng được nêu tên
    assert "hook" not in r.stdout.lower()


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
    r = host.run("status")
    assert r.returncode == 0 and "hook" not in r.stdout.lower()
    usage = host.run("bogus")
    assert usage.returncode == 2 and "hook" not in usage.stdout.lower()
    assert all(" enable " not in c and " stop " not in c for c in host.calls())
    assert not os.path.exists(host.units / SOCKET)
