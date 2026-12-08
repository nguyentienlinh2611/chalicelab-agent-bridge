"""Client mỏng tới HTTP API của cao-server, qua unix socket mà hộp mở ra (deploy/box.py).

    python -m agent_bridge.cao GET /health
    python -m agent_bridge.cao POST /sessions 'provider=codex&agent_profile=codex_reviewer'
    python -m agent_bridge.cao POST /workflows/runs:submit '{"name": "review_loop"}'
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

STATE = Path(os.environ.get("BRIDGE_STATE", "~/.local/share/chalicelab-agent-bridge")).expanduser()
SOCK = STATE / "run" / "cao.sock"


class CaoError(Exception):
    def __init__(self, status: int, body: Any):
        super().__init__(f"CAO trả HTTP {status}: {str(body)[:300]}")
        self.status, self.body = status, body


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("127.0.0.1", 9889, timeout=timeout)  # cao-server chỉ nhận Host là loopback
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def call(method: str, path: str, *, params: dict | None = None, body: Any = None, timeout: float = 30.0) -> Any:
    """Gọi một route của CAO. Trả JSON đã giải mã (hoặc chuỗi). Ném CaoError nếu không phải 2xx."""
    if params:
        path += "?" + urlencode({k: v for k, v in params.items() if v is not None})
    conn = _UnixConnection(str(SOCK), timeout)
    try:
        data = None if body is None else json.dumps(body).encode()
        conn.request(method, path, body=data, headers={"Content-Type": "application/json"} if data else {})
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
    finally:
        conn.close()
    try:
        out = json.loads(raw)
    except ValueError:
        out = raw
    if not 200 <= resp.status < 300:
        raise CaoError(resp.status, out)
    return out


if __name__ == "__main__":
    m, p, *rest = sys.argv[1:]
    arg = rest[0] if rest else None
    kw: dict = {}
    if arg and arg.lstrip().startswith(("{", "[")):
        kw["body"] = json.loads(arg)
    elif arg:
        p += "?" + arg
    try:
        res = call(m, p, timeout=float(os.environ.get("CAO_TIMEOUT", "30")), **kw)
    except CaoError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    print(res if isinstance(res, str) else json.dumps(res, indent=1, ensure_ascii=False))
