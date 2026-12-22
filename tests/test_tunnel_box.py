"""Ranh giới của hộp tunnel, đo trên hộp thật không có khoá (cần bwrap, socat, mạng, và đã chạy deploy/setup.sh)."""
import importlib.util, os, shutil, socket, subprocess, sys, time
from pathlib import Path

import pytest

TUNNEL = Path(__file__).parents[1] / "deploy/tunnel.py"
STATE = Path(os.environ.get("BRIDGE_STATE", "~/.local/share/chalicelab-agent-bridge")).expanduser()
# Test đo trên hộp thật; test không có dấu này chỉ dựng argv, chạy ở mọi máy.
needs_box = pytest.mark.skipif(not (shutil.which("bwrap") and (STATE / "venv/bin/python").exists()),
                               reason="chưa dựng hộp (deploy/setup.sh)")

SCRIPT = r"""
code() { curl -s -o /dev/null -m 8 -w '%{http_code}' "$@" 2>/dev/null; }
echo "openai=$(code -x http://127.0.0.1:8118 https://api.openai.com/v1/models)"
echo "github=$(code -x http://127.0.0.1:8118 https://github.com/)"
echo "lan=$(code -x http://127.0.0.1:8118 -k https://192.168.1.140:6443/)"
echo "direct=$(code https://api.openai.com/v1/models)"
echo "cao=$(code http://127.0.0.1:9889/health)"
for p in "$1/.ssh" "$1/.secret" "$1/.config" "$1/.kube" "$2/run" "$2/home"; do ls "$p" >/dev/null 2>&1 && echo "visible=$p"; done
( : > "$3/src/x" ) 2>/dev/null && echo "repo=writable"
echo "keys=$(env | grep -c CONTROL_PLANE)"
echo "run=$(ls /run | grep -v '^gateway.sock$' | tr '\n' ,)"
echo done
"""


@needs_box
def test_tunnel_box_reaches_only_openai_and_sees_no_secrets():
    agents_log = STATE / "run" / "egress.log"   # bằng chứng mạng của agent: lượt của tunnel không được lẫn vào
    before = agents_log.stat().st_size if agents_log.exists() else 0
    out = subprocess.run([sys.executable, str(TUNNEL), "run", "--", "/bin/sh", "-c", SCRIPT, "sh",
                          str(Path.home()), str(STATE), str(TUNNEL.parents[1])],
                         capture_output=True, text=True, timeout=120).stdout.split()
    assert "done" in out
    assert "openai=401" in out            # tới được api.openai.com (401 vì không có khoá)
    assert {"github=000", "lan=000", "direct=000", "cao=000", "keys=0", "run=proxy.sock,tunnel,"} <= set(out)
    assert not [l for l in out if l.startswith("visible=")] and "repo=writable" not in out
    added = agents_log.read_text()[before:] if agents_log.exists() else ""
    assert "api.openai.com" not in added and "api.openai.com" in (STATE / "run" / "tunnel-egress.log").read_text()


@needs_box
def test_bare_up_starts_nothing():
    """Đưa gateway ra ChatGPT phải là việc gõ rõ ra: `up` trần chỉ in cách dùng."""
    pid = STATE / "run" / "tunnel.pid"   # tunnel thật có thể đang chạy: so trước và sau, không đòi tệp vắng mặt
    before = pid.read_text() if pid.exists() else None
    r = subprocess.run([sys.executable, str(TUNNEL), "up"], capture_output=True, text=True, timeout=20)
    assert r.returncode == 2 and "up gateway" in r.stdout and (pid.read_text() if pid.exists() else None) == before


@needs_box
def test_gateway_is_reachable_from_the_tunnel_box_only_as_a_socket(tmp_path):
    """Socket và nhật ký của gateway nằm ở STATE/run (hộp không thấy); hộp chỉ thấy đúng tệp socket, không xoá được."""
    gw = STATE / "run" / "gateway.sock"
    if gw.exists():
        pytest.skip("gateway đang chạy")
    proc = subprocess.Popen([sys.executable, "-m", "agent_bridge.gateway", "serve", str(gw)], stderr=subprocess.DEVNULL,
                            env={"PYTHONPATH": str(TUNNEL.parents[1] / "src"), "BRIDGE_STATE": str(tmp_path)})
    try:
        for _ in range(100):
            if gw.exists():
                break
            time.sleep(0.1)
        script = ("curl -s -m 8 -o /dev/null -w 'mcp=%{http_code}\n' --unix-socket /run/gateway.sock "
                  "-H 'Accept: application/json, text/event-stream' -H 'Content-Type: application/json' "
                  "-d '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/list\"}' http://gateway/mcp;"
                  "rm -f /run/gateway.sock 2>/dev/null; test -e /run/gateway.sock && echo kept; ls /run/tunnel | grep -c '^gateway'")
        out = subprocess.run([sys.executable, str(TUNNEL), "run", "--", "/bin/sh", "-c", script],
                             capture_output=True, text=True, timeout=60).stdout.split()
    finally:
        proc.terminate()
        proc.wait(10)
        gw.unlink(missing_ok=True)
    assert out == ["mcp=200", "kept", "0"], out


def test_tunnel_sandbox_never_mounts_the_exec_dir(tmp_path, monkeypatch):
    """Hộp tunnel (ChatGPT) không bao giờ thấy cổng chạy lệnh, kể cả khi STATE/exec có thật và có workspace host."""
    state = tmp_path / "state"
    (state / "venv" / "bin").mkdir(parents=True)
    (state / "venv" / "bin" / "python").symlink_to(sys.executable)
    (state / "workspaces").mkdir()
    (state / "exec").mkdir(mode=0o700)
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(str(state / "exec" / "exec.sock"))
    (state / "exec" / "host-workspaces").write_text("chalicelab\n")
    (state / "gateway.json").write_text('{"workspaces": {"chalicelab": {"mode": "host"}}}')
    monkeypatch.setenv("BRIDGE_STATE", str(state))
    mods = {}
    for name, path in (("box", TUNNEL.parent / "box.py"), ("tunnel_under_test", TUNNEL)):
        spec = importlib.util.spec_from_file_location(name, path)
        mods[name] = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, mods[name])     # tunnel.py làm `import box`: bản đọc STATE tạm
        spec.loader.exec_module(mods[name])
    try:
        argv = mods["tunnel_under_test"].bwrap(tmp_path / "p.sock")
    finally:
        srv.close()
    pairs = [(argv[i + 1], argv[i + 2]) for i, a in enumerate(argv) if a in ("--bind", "--ro-bind", "--dev-bind")]
    assert (str(state / "tunnel"), "/run/tunnel") in pairs                  # đúng là bản đọc STATE tạm
    assert not [p for p in pairs if p[0].startswith(str(state / "exec")) or "/exec" in p[1]], pairs
