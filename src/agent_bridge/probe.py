"""Máy chủ MCP thử cho cổng 5: ChatGPT.com có gọi được một công cụ đọc và một công cụ ghi qua tunnel không.

Chạy qua stdio, do tunnel-client khởi động (không mở cổng nào trên máy). Hai công cụ đều vô hại: công cụ
ghi chỉ thêm một dòng vào tệp nhật ký của chính nó. Mọi lời gọi được ghi lại để đối chiếu với những gì
ChatGPT hiển thị. Không phải gateway: không đụng tới CAO, repo hay hộp.

    python -m agent_bridge.probe          # nói MCP trên stdin/stdout
"""
import json
import os
import re
import time
from pathlib import Path

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

LOG = Path(os.environ.get("BRIDGE_PROBE_LOG") or Path.home() / ".local/share/chalicelab-agent-bridge/tunnel/probe.log")
mcp = MCPServer("chalicelab-probe", instructions="Connectivity probe for ChaliceLab Agent Bridge: two harmless tools.")


def _calls() -> list[dict]:
    return [json.loads(line) for line in LOG.read_text().splitlines()] if LOG.exists() else []


def _record(tool: str, **fields) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as f:
        f.write(json.dumps({"ts": round(time.time(), 3), "tool": tool, **fields}, ensure_ascii=False) + "\n")


@mcp.tool(title="Probe: read", annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def probe_read() -> str:
    """Read-only check. Returns the server time and how many notes have been written so far."""
    notes = sum(c["tool"] == "probe_write" for c in _calls())
    _record("probe_read")
    return f"probe ok; server time {time.strftime('%Y-%m-%d %H:%M:%S %z')}; notes written so far: {notes}"


@mcp.tool(title="Probe: write a note",
          annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                      open_world_hint=False))
def probe_write(note: str) -> str:
    """Write check. Appends one short note (at most 200 characters) to the probe's own log file on the server."""
    clean = re.sub(r"[\x00-\x1f\x7f]", " ", note)[:200]  # đầu vào từ ChatGPT là dữ liệu lạ: bỏ ký tự điều khiển, cắt
    _record("probe_write", note=clean)
    return f"written ({len(clean)} characters): {clean}"


if __name__ == "__main__":
    mcp.run()
