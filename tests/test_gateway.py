"""Gateway: mặt công cụ đúng 11 cái, không có đường duyệt hay chạy lệnh, và đọc repo không chạm tới máy chủ."""
import asyncio
import json
import stat
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

from agent_bridge import cao, gateway
from agent_bridge.redact import redact

SRC = str(Path(__file__).parents[1] / "src")
TOOLS = {"list_workspaces": True, "ask_agent": False, "start_workflow": False, "get_workflow_status": True,
         "get_workflow_result": True, "get_agent_conversation": True, "send_agent_message": False,
         "cancel_workflow": False, "get_git_diff": True, "read_workspace_file": True,
         "get_execution_evidence": True}  # tên → chỉ đọc?
PLAN_ID = "plan-v2:" + "ab" * 32


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True)


@pytest.fixture
def state(tmp_path, monkeypatch):
    """STATE giả: một workspace `demo` cho chạy workflow, một `ro` chỉ đọc; mọi lời gọi CAO đi vào `calls`."""
    st = tmp_path / "state"
    for name, value in {"STATE": st, "WS_ROOT": st / "workspaces", "RESULTS": st / "home" / "results",
                        "CONFIG": st / "gateway.json", "AUDIT": st / "gateway" / "audit.log",
                        "PENDING": st / "gateway" / "pending"}.items():
        monkeypatch.setattr(gateway, name, value)
    for name in ("demo", "ro", "unlisted"):
        repo = st / "workspaces" / name
        repo.mkdir(parents=True)
        git(repo, "init", "-q", "-b", "main")
        (repo / "a.txt").write_text("one\n")
        git(repo, "add", "."), git(repo, "commit", "-qm", "first")
        (repo / "a.txt").write_text("one\ntwo\n")
        git(repo, "commit", "-qam", "second")
    (st / "gateway.json").write_text(json.dumps({"workspaces": {
        "demo": {"write": True, "check_cmd": "pytest -q", "step_timeout": 600}, "ro": {}, "ghost": {"write": True}}}))
    calls = []

    def fake(method, path, **kw):
        calls.append((method, path, kw))
        return fake.reply(method, path, kw) if fake.reply else []
    fake.reply = None
    monkeypatch.setattr(cao, "call", fake)
    return types.SimpleNamespace(root=st, calls=calls, fake=fake)


def test_tool_surface_over_stdio(tmp_path):
    """Qua MCP thật: đúng 11 công cụ, nhãn chỉ-đọc đúng, và không có STATE thì không lộ workspace nào."""
    server = StdioServerParameters(command=sys.executable, args=["-m", "agent_bridge.gateway"],
                                   env={"PYTHONPATH": SRC, "BRIDGE_STATE": str(tmp_path)})

    async def go():
        async with Client(server) as c:
            return (await c.list_tools()).tools, await c.call_tool("list_workspaces"), \
                await c.call_tool("read_workspace_file", {"workspace": "poc1"})

    tools, listed, denied = asyncio.run(go())
    assert {t.name: t.annotations.read_only_hint for t in tools} == TOOLS
    assert [t.name for t in tools if t.annotations.destructive_hint] == ["cancel_workflow"]
    forbidden = ("approve", "shell", "command", "profile", "install", "terminal", "push", "merge")
    assert not [t.name for t in tools if any(w in t.name for w in forbidden)]
    assert not listed.is_error and "poc1" not in str(listed.content)
    assert denied.is_error and "unknown workspace" in denied.content[0].text
    line = json.loads((tmp_path / "gateway" / "audit.log").read_text().splitlines()[-1])
    assert line["tool"] == "read_workspace_file" and line["ok"] is False and line["args"]["workspace"] == "poc1"


def test_serve_on_unix_socket(tmp_path):
    """Đường của Phase 3: MCP qua HTTP trên unix socket quyền 600; Host lạ bị từ chối."""
    import httpx2
    from mcp.client.streamable_http import streamable_http_client

    sock = tmp_path / "gw.sock"
    proc = subprocess.Popen([sys.executable, "-m", "agent_bridge.gateway", "serve", str(sock)],
                            env={"PYTHONPATH": SRC, "BRIDGE_STATE": str(tmp_path)}, stderr=subprocess.DEVNULL)

    async def tools(host):
        http = httpx2.AsyncClient(transport=httpx2.AsyncHTTPTransport(uds=str(sock)), timeout=10)
        async with http, Client(streamable_http_client(f"http://{host}/mcp", http_client=http)) as c:
            return [t.name for t in (await c.list_tools()).tools], await c.call_tool("list_workspaces")

    try:
        for _ in range(100):
            if sock.exists():
                break
            time.sleep(0.1)
        assert stat.S_IMODE(sock.stat().st_mode) == 0o600
        names, listed = asyncio.run(tools("gateway"))
        assert set(names) == set(TOOLS) and not listed.is_error
        raw = httpx2.Client(transport=httpx2.HTTPTransport(uds=str(sock)))
        post = lambda host, **h: raw.post(f"http://{host}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                                          headers={"Accept": "application/json, text/event-stream", **h}).status_code
        assert (post("gateway"), post("evil.example"), post("127.0.0.1")) == (200, 421, 421)
        assert post("gateway", Origin="https://evil.example") == 403  # trình duyệt không gọi được dù tới được socket
    finally:
        proc.terminate()
        proc.wait(10)


def test_only_listed_workspaces(state):
    assert [(w["name"], w["workflows_enabled"]) for w in gateway.list_workspaces()["workspaces"]] == [("demo", True), ("ro", False)]
    for bad in ("unlisted", "ghost", "../demo", "demo/../unlisted", "", "/etc"):
        with pytest.raises(gateway.Refused):
            gateway.read_workspace_file(workspace=bad)
    (state.root / "workspaces" / "ghost").symlink_to(state.root / "workspaces" / "unlisted")  # tên có trong danh sách, trỏ sang repo khác
    with pytest.raises(gateway.Refused):
        gateway.get_git_diff(workspace="ghost")
    assert [w["name"] for w in gateway.list_workspaces()["workspaces"]] == ["demo", "ro"]


def test_file_read_cannot_leave_workspace(state, tmp_path):
    secret = tmp_path / "host-secret.txt"
    secret.write_text("HOST-SECRET-VALUE")
    repo = state.root / "workspaces" / "demo"
    (repo / "leak").symlink_to(secret)
    (repo / "sys").symlink_to("/usr/bin/env")
    (repo / "up").symlink_to("..")
    assert gateway.read_workspace_file(workspace="demo", path="a.txt")["text"] == "one\ntwo\n"
    assert "a.txt" in gateway.read_workspace_file(workspace="demo")["text"].split()
    for path in ("leak", "sys", "up", "up/unlisted/a.txt"):
        text = gateway.read_workspace_file(workspace="demo", path=path)["text"]
        assert "HOST-SECRET" not in text and text.startswith("["), path
    for path in ("../unlisted/a.txt", "/etc/passwd", str(secret), "a/../../x", "x\x00y"):
        with pytest.raises(gateway.Refused):
            gateway.read_workspace_file(workspace="demo", path=path)


def test_git_reads_cannot_reach_other_repos_on_the_host(state, tmp_path):
    """Repo do agent viết. Đường tấn công có thật với `git diff A..B`: objects/info/alternates trỏ vào kho object
    của một repo khác trên máy, kèm một ref tới commit của repo đó. Trong sandbox đường dẫn ấy không tồn tại."""
    other = tmp_path / "private-repo"
    other.mkdir()
    git(other, "init", "-q", "-b", "main")
    (other / "s.txt").write_text("HOST-SECRET-IN-OBJECTS\n")
    git(other, "add", "."), git(other, "commit", "-qm", "private")
    sha = subprocess.run(["git", "-C", str(other), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    repo = state.root / "workspaces" / "demo"
    (repo / ".git/objects/info/alternates").write_text(f"{other}/.git/objects\n")
    git(repo, "update-ref", "refs/heads/stolen", sha)
    assert "HOST-SECRET" in subprocess.run(["git", "-C", str(repo), "diff", "HEAD..stolen"],  # ngoài sandbox thì đọc được
                                           capture_output=True, text=True).stdout
    assert "HOST-SECRET" not in gateway.get_git_diff(workspace="demo", base="HEAD", head="stolen")["text"]
    out = gateway.get_git_diff(workspace="demo")
    assert "+two" in out["text"] and out["next_offset"] is None
    assert "a.txt" in gateway.get_git_diff(workspace="demo", stat_only=True)["text"]
    for ref in ("--output=/tmp/x", "-p", "HEAD;id", "HEAD x", "$(id)", ""):
        with pytest.raises(gateway.Refused):
            gateway.get_git_diff(workspace="demo", base=ref)


def test_workflow_needs_write_flag_and_fixed_inputs(state):
    with pytest.raises(gateway.Refused, match="disabled"):
        gateway.start_workflow(workspace="ro", objective="x", criteria="y")
    assert state.calls == []  # từ chối trước khi chạm CAO
    out = gateway.start_workflow(workspace="demo", objective="add f", criteria="tests pass", max_rounds=99)
    method, path, kw = state.calls[-1]
    assert (method, path) == ("POST", "/workflows/runs:submit") and out["status"] == "started"
    assert kw["body"]["name_or_path"] == "review_loop" and kw["body"]["working_directory"] == "/workspace/demo"
    assert kw["body"]["inputs"] == {"objective": "add f", "criteria": "tests pass", "check_cmd": "pytest -q",
                                    "max_rounds": 5, "step_timeout": 600}  # lệnh kiểm và hạn giờ từ cấu hình
    state.fake.reply = lambda m, p, kw: [{"run_id": "wf-old", "state": "running"}]
    with pytest.raises(gateway.Refused, match="already running: wf-old"):
        gateway.start_workflow(workspace="demo", objective="x", criteria="y")


def test_approval_is_a_human_step_on_the_server(state, monkeypatch, capsys):
    def reply(method, path, kw):
        if path == "/workflows/runs:submit":
            raise cao.CaoError(403, {"detail": {"error": "approval_required", "plan_id": PLAN_ID, "cwd": "/home/x"}})
        return []
    state.fake.reply = reply
    out = gateway.start_workflow(workspace="demo", objective="add f", criteria="tests pass")
    assert out["status"] == "approval_required" and PLAN_ID not in json.dumps(out) and "/home/x" not in json.dumps(out)
    pending = json.loads((gateway.PENDING / f"{out['plan_ref']}.json").read_text())
    assert pending["plan_id"] == PLAN_ID and pending["objective"] == "add f" and pending["workspace"] == "demo"
    assert not [c for c in state.calls if "approve" in c[1]]  # không công cụ nào tự duyệt
    monkeypatch.setattr("builtins.input", lambda _: "ok")     # người gõ sai chữ: không duyệt
    assert gateway._human(["approve", out["plan_ref"]]) == 1 and not [c for c in state.calls if "approve" in c[1]]
    monkeypatch.setattr("builtins.input", lambda _: "duyet")
    assert gateway._human(["approve", out["plan_ref"]]) == 0
    assert state.calls[-1][:2] == ("POST", "/workflows/plans/approve") and state.calls[-1][2]["body"] == {"plan_id": PLAN_ID}
    assert "add f" in capsys.readouterr().out and not list(gateway.PENDING.glob("*.json"))


def test_messages_reach_only_ask_conversations(state):
    state.fake.reply = lambda m, p, kw: {"id": "0a1b2c3d", "session_name": "cao-wf-20261208-implement-1", "status": "idle"}
    for call in (lambda: gateway.send_agent_message(conversation_id="0a1b2c3d", message="rm -rf"),
                 lambda: gateway.get_agent_conversation(conversation_id="0a1b2c3d"),
                 lambda: gateway.send_agent_message(conversation_id="../sessions", message="x")):
        with pytest.raises(gateway.Refused):
            call()
    assert not [c for c in state.calls if c[0] == "POST"]
    state.fake.reply = lambda m, p, kw: ({"output": "answer sk-ant-" + "a" * 30} if p.endswith("/output") else
                                         {"id": "0a1b2c3d", "session_name": "cao-ask-12345678", "status": "completed"})
    assert gateway.get_agent_conversation(conversation_id="0a1b2c3d")["text"] == "answer [REDACTED]"
    assert gateway.send_agent_message(conversation_id="0a1b2c3d", message="và?")["status"] == "processing"


def test_status_and_evidence_come_from_the_run_not_from_agent_text(state):
    run = {"run_id": "r1", "state": "completed", "current_step_id": None,
           "started_at": "2026-12-08T09:00:00Z", "finished_at": "2026-12-08T09:10:00Z",
           "steps": [{"id": "review-1", "state": "completed", "attempts": 1,
                      "result": {"text": "looks fine\nVERDICT: REQUEST_CHANGES\nVERDICT: APPROVE\n"}},
                     {"id": "implement-1", "state": "completed", "attempts": 1,
                      "result": {"text": "VERDICT: APPROVE"}, "error": None},
                     {"id": "propose", "state": "completed", "attempts": 2, "result": None}]}
    state.fake.reply = lambda m, p, kw: run
    status = gateway.get_workflow_status(run_id="r1")
    assert [s["step"] for s in status["steps"]] == ["propose", "implement-1", "review-1"]
    assert [s.get("verdict") for s in status["steps"]] == [None, None, "APPROVE"]  # executor không tự phán được
    assert status["result_ready"] is False and gateway.get_workflow_result(run_id="r1")["result"] is None
    gateway.RESULTS.mkdir(parents=True)
    (gateway.RESULTS / "r1.json").write_text(json.dumps({
        "status": "approved", "check": {"exit_code": 0, "output": "token ghp_" + "A" * 36}, "log": [], "head": "abc"}))
    (state.root / "run").mkdir()
    (state.root / "run" / "egress.log").write_text("\n".join(json.dumps(e) for e in [
        {"ts": 1796720400.0 + 60, "kind": "allow", "target": "api.anthropic.com:443"},
        {"ts": 1796720400.0 + 61, "kind": "deny", "target": "github.com:443"},
        {"ts": 1796720400.0 + 9999, "kind": "deny", "target": "later.example:443"}]))
    ev = gateway.get_execution_evidence(run_id="r1")
    assert ev["check"] == {"exit_code": 0, "output": "token [REDACTED]"} and ev["status"] == "approved"
    assert ev["sandbox_egress"] == {"allow api.anthropic.com:443": 1, "deny github.com:443": 1}
    with pytest.raises(gateway.Refused, match="not running"):  # run đã xong: không gửi lệnh huỷ
        gateway.cancel_workflow(run_id="r1")
    assert not [c for c in state.calls if c[0] == "POST"]
    state.fake.reply = lambda m, p, kw: (_ for _ in ()).throw(cao.CaoError(404, {"detail": "unknown run 'zz' /home/x"}))
    with pytest.raises(gateway.Refused, match="^unknown run 'zz'$"):
        gateway.get_workflow_status(run_id="zz")


def test_redact_and_paging():
    pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXk\nAAAA\n-----END OPENSSH PRIVATE KEY-----"
    out = redact(f"a {pem} b sk-proj-{'x' * 40} tunnel_{'0' * 32} AKIA{'A' * 16} /home/linh/repo/x.py")
    assert out == "a [REDACTED] b [REDACTED] [REDACTED] [REDACTED] /home/linh/repo/x.py"
    assert "b3Blbn" not in redact(pem[:60])  # khối bị cắt cụt vẫn che hết phần còn lại
    page = gateway._page("x" * (gateway.PAGE + 5))
    assert len(page["text"]) == gateway.PAGE and page["next_offset"] == gateway.PAGE and page["total_chars"] == gateway.PAGE + 5
    assert gateway._page("x" * (gateway.PAGE + 5), page["next_offset"]) == {
        "text": "xxxxx", "offset": gateway.PAGE, "total_chars": gateway.PAGE + 5, "next_offset": None}
