"""Ranh giới của hộp tunnel, đo trên hộp thật không có khoá (cần bwrap, socat, mạng, và đã chạy deploy/setup.sh)."""
import os, shutil, subprocess, sys
from pathlib import Path

import pytest

TUNNEL = Path(__file__).parents[1] / "deploy/tunnel.py"
STATE = Path(os.environ.get("BRIDGE_STATE", "~/.local/share/chalicelab-agent-bridge")).expanduser()
pytestmark = pytest.mark.skipif(not (shutil.which("bwrap") and (STATE / "venv/bin/python").exists()),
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
echo done
"""


def test_tunnel_box_reaches_only_openai_and_sees_no_secrets():
    out = subprocess.run([sys.executable, str(TUNNEL), "run", "--", "/bin/sh", "-c", SCRIPT, "sh",
                          str(Path.home()), str(STATE), str(TUNNEL.parents[1])],
                         capture_output=True, text=True, timeout=120).stdout.split()
    assert "done" in out
    assert "openai=401" in out            # tới được api.openai.com (401 vì không có khoá)
    assert {"github=000", "lan=000", "direct=000", "cao=000", "keys=0"} <= set(out)
    assert not [l for l in out if l.startswith("visible=")] and "repo=writable" not in out
