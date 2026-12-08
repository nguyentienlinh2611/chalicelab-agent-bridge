"""Máy chủ thử cổng 5: nói MCP qua stdio thật, công cụ ghi chỉ chạm vào nhật ký của nó."""
import asyncio
import json
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters

SRC = str(Path(__file__).parents[1] / "src")


def test_probe_read_and_write_over_stdio(tmp_path):
    log = tmp_path / "probe.log"
    server = StdioServerParameters(command=sys.executable, args=["-m", "agent_bridge.probe"],
                                   env={"PYTHONPATH": SRC, "BRIDGE_PROBE_LOG": str(log)})

    async def go():
        async with Client(server) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            read1 = await c.call_tool("probe_read")
            wrote = await c.call_tool("probe_write", {"note": "xin chào\n\x00" + "x" * 500})
            read2 = await c.call_tool("probe_read")
            return tools, read1, wrote, read2

    tools, read1, wrote, read2 = asyncio.run(go())
    assert set(tools) == {"probe_read", "probe_write"}
    assert tools["probe_read"].annotations.read_only_hint is True
    assert tools["probe_write"].annotations.read_only_hint is False
    assert "notes written so far: 0" in read1.content[0].text
    assert "notes written so far: 1" in read2.content[0].text
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert [c["tool"] for c in calls] == ["probe_read", "probe_write", "probe_read"]
    note = calls[1]["note"]
    assert len(note) == 200 and note.startswith("xin chào  x") and "\n" not in note and "\x00" not in note
    assert not wrote.is_error
