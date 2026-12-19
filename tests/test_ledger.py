"""Sổ lệnh (Task 15, spec 17.4): rút các lần gọi công cụ từ bản ghi phiên của người làm, che bí mật trước khi ghi.

Mọi bản ghi phiên ở đây là tệp giả, cùng dạng với bản ghi thật của Claude Code (đọc tên trường từ run
`wf-20261216-071532-ca60`): dòng `assistant` mang `message.content[]` có `tool_use` (`id`, `name`, `input`, `caller`),
dòng `user` mang `tool_result` (`tool_use_id`, `is_error` có thể vắng, `content` là chuỗi), dòng `api-request-blob`
chép lại các khối đó cho lời gọi API sau và không được đếm lần nữa."""
import json
import os
import stat
from pathlib import Path

import pytest

from agent_bridge import ledger

SID = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
SID2 = "11111111-2222-3333-4444-555555555555"
# lời chặn của hook cũ (đã gỡ ngày 18/12/2026, spec 18.2): giờ chỉ là nội dung của một kết quả lỗi như mọi lỗi khác
OLD_DENIAL = ("PreToolUse:Bash hook error: [python3 /home/u/.local/lib/deny_remote_writes.py]: Blocked by the agent "
              "bridge: gh pr create is not allowed in this session. This run must not push or write to GitHub.")
ENTRY_KEYS = {"ts", "session_id", "tool", "summary", "error"}


@pytest.fixture
def where(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger, "COMMANDS", tmp_path / "state" / "run" / "commands")
    cwd = tmp_path / "runs" / "wf-1" / "repo"
    projects = tmp_path / "home" / ".claude" / "projects"
    folder = projects / ledger.project_name(cwd)
    folder.mkdir(parents=True)
    return cwd, projects, folder


def use(tid, name, inp, ts="2026-12-16T07:20:00.000Z", sid=SID):
    return {"type": "assistant", "timestamp": ts, "sessionId": sid, "session_id": sid, "isSidechain": False,
            "cwd": "/x", "uuid": "u", "parentUuid": None,
            "message": {"role": "assistant", "id": "msg_1", "type": "message", "model": "m",
                        "content": [{"type": "thinking", "thinking": "..."},
                                    {"type": "tool_use", "id": tid, "name": name, "input": inp,
                                     "caller": {"type": "direct"}}]}}


def res(tid, content="ok", is_error=None, sid=SID):
    block = {"type": "tool_result", "tool_use_id": tid, "content": content}
    if is_error is not None:
        block["is_error"] = is_error
    return {"type": "user", "timestamp": "2026-12-16T07:20:01.000Z", "sessionId": sid, "session_id": sid,
            "isSidechain": False, "toolUseResult": "Error: x" if is_error else {"stdout": ""},
            "message": {"role": "user", "content": [block]}}


def blob(*lines):
    """Dòng `api-request-blob`: chép lại các khối của lần gọi trước; không phải một lần gọi công cụ mới."""
    content = [b for d in lines for b in d["message"]["content"]]
    return {"type": "api-request-blob", "hash": "h", "sessionId": SID, "message": {"role": "user", "content": content}}


def put(folder, sid, lines, tail=""):
    p = folder / f"{sid}.jsonl"
    p.write_text("".join(json.dumps(d) + "\n" for d in lines) + tail)
    return p


def test_build_extracts_bash_and_file_tools(where):
    cwd, projects, folder = where
    lines = [{"type": "permission-mode", "sessionId": SID},
             use("t1", "Bash", {"command": "git status", "description": "status"}),
             res("t1", "clean", is_error=False),
             use("t2", "Read", {"file_path": "/w/a.py"}, ts="2026-12-16T07:21:00.000Z"),
             res("t2", "text"),
             use("t3", "Write", {"file_path": "/w/b.py", "content": "secret body"}),
             res("t3"),
             use("t4", "Edit", {"file_path": "/w/c.py", "old_string": "a", "new_string": "b"}),
             res("t4", "Exit code 1\nfailed", is_error=True),
             use("t5", "NotebookEdit", {"notebook_path": "/w/n.ipynb", "file_path": "/w/n.ipynb"}),
             use("t6", "WebFetch", {"url": "https://example.com/p", "prompt": "read"}),
             use("t7", "WebSearch", {"query": "cobra flags"}),
             use("t8", "Grep", {"pattern": "def x", "path": "src"}),
             use("t9", "Glob", {"pattern": "**/*.py"}),
             use("t10", "TodoWrite", {"todos": [{"content": "private plan"}]}),
             blob(use("t1", "Bash", {"command": "git status"}), res("t1", "clean"))]
    put(folder, SID, lines)
    out = ledger.build("wf-1", cwd, [SID], projects=projects)
    assert out["source"] == ledger.SOURCE
    assert out["source"].startswith("self-reported: extracted from the executor's own session transcript")
    assert out["sessions"] == [{"session_id": SID, "state": "ok"}]
    got = [(e["tool"], e["summary"], e["error"]) for e in out["entries"]]
    assert got == [("Bash", "git status", False), ("Read", "/w/a.py", False),
                   ("Write", "/w/b.py", False), ("Edit", "/w/c.py", True),
                   ("NotebookEdit", "/w/n.ipynb", False), ("WebFetch", "https://example.com/p", False),
                   ("WebSearch", "cobra flags", False), ("Grep", "def x src", False),
                   ("Glob", "**/*.py", False), ("TodoWrite", "TodoWrite", False)]
    assert all(set(e) == ENTRY_KEYS for e in out["entries"])
    assert out["entries"][1]["ts"] == "2026-12-16T07:21:00.000Z"
    assert all(e["session_id"] == SID for e in out["entries"])
    assert out["counts"] == {"Bash": 1, "Read": 1, "Write": 1, "Edit": 1, "NotebookEdit": 1, "WebFetch": 1,
                             "WebSearch": 1, "Grep": 1, "Glob": 1, "TodoWrite": 1}
    assert "secret body" not in json.dumps(out) and "private plan" not in json.dumps(out)


def test_entries_carry_an_error_flag_and_no_hook_flag(where):
    """Hook đã gỡ (spec 18.2): mục của sổ không còn cờ `hook_denied`, kể cả khi kết quả mang lời chặn của hook cũ; cờ
    `error` vẫn theo `is_error` của kết quả, bất kể nội dung là chuỗi hay danh sách khối chữ."""
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": "gh pr create"}), res("t1", OLD_DENIAL, is_error=True),
                      use("t2", "Bash", {"command": "pytest"}), res("t2", "Exit code 1\nE  x", is_error=True),
                      use("t3", "Bash", {"command": "cat hook.py"}), res("t3", OLD_DENIAL, is_error=False),
                      use("t4", "Bash", {"command": "git push"}),
                      res("t4", [{"type": "text", "text": OLD_DENIAL}], is_error=True),
                      use("t5", "Bash", {"command": "sleep 1"})])           # không có kết quả: không lỗi
    out = ledger.build("wf-1", cwd, [SID], projects=projects)
    assert [x["error"] for x in out["entries"]] == [True, True, False, True, False]
    assert all(set(x) == ENTRY_KEYS for x in out["entries"])
    assert "hook_denied" not in json.dumps(out)
    assert not hasattr(ledger, "HOOK_MARK") and not hasattr(ledger, "_DENIED")


def test_secrets_are_masked_before_write(where):
    cwd, projects, folder = where
    token = "ghp_" + "A1b2C3d4" * 5
    cmds = [f"GH_TOKEN={token} gh pr list",
            "curl -H 'Authorization: Bearer xyzzy-plain-bearer' https://api.example.com",
            "MY_API_KEY=abc123plain ./run.sh",
            "mysql -u root -pS3cret db",
            "psql --password hunter2-plain",
            "tool --password=hunter3-plain",
            "export SESSION_COOKIE='quoted value here' && echo ok"]
    lines = []
    for i, c in enumerate(cmds):
        lines += [use(f"t{i}", "Bash", {"command": c}), res(f"t{i}")]
    put(folder, SID, lines)
    data = ledger.build("wf-1", cwd, [SID], projects=projects)
    path = ledger.write("wf-1", data)
    assert path == ledger.COMMANDS / "wf-1.json"
    text = path.read_text()
    for secret in (token, "xyzzy-plain-bearer", "abc123plain", "S3cret", "hunter2-plain", "hunter3-plain",
                   "quoted value here"):
        assert secret not in text
    s = [e["summary"] for e in json.loads(text)["entries"]]
    assert s[0].startswith("GH_TOKEN=") and s[0].endswith(" gh pr list")
    assert "Authorization:" in s[1] and s[1].endswith("https://api.example.com")
    assert s[2] == "MY_API_KEY=*** ./run.sh" and s[3] == "mysql -u root -p*** db"
    assert s[6].endswith("&& echo ok")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert ledger.read("wf-1") == json.loads(text)
    again = ledger.write("wf-1", {**data, "entries": []})          # ghi lại: đè cùng tệp, không tệp tạm sót lại
    assert again == path and ledger.read("wf-1")["entries"] == []
    assert sorted(os.listdir(path.parent)) == ["wf-1.json"]


def test_summary_is_one_plain_line_and_capped(where):
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": "echo a\nrm -rf x\x1b[2J" + "z" * 5000})])
    e = ledger.build("wf-1", cwd, [SID], projects=projects)["entries"][0]
    assert "\n" not in e["summary"] and "\x1b" not in e["summary"] and "\\u000a" in e["summary"]
    assert len(e["summary"]) <= ledger.SUMMARY_MAX


def test_symlink_transcript_is_unreadable(where, tmp_path):
    cwd, projects, folder = where
    real = put(tmp_path, SID, [use("t1", "Bash", {"command": "ls"})])
    (folder / f"{SID}.jsonl").symlink_to(real)
    os.mkfifo(folder / f"{SID2}.jsonl")                                 # không phải tệp thường: không treo
    out = ledger.build("wf-1", cwd, [SID, SID2], projects=projects)
    assert out["sessions"] == [{"session_id": SID, "state": "unreadable"},
                               {"session_id": SID2, "state": "unreadable"}]
    assert out["entries"] == [] and out["counts"] == {}


def test_missing_and_truncated_sessions(where):
    cwd, projects, folder = where
    first = json.dumps(use("t1", "Bash", {"command": "first"})) + "\n"
    put(folder, SID, [use("t1", "Bash", {"command": "first"}), use("t2", "Bash", {"command": "second"})])
    out = ledger.build("wf-1", cwd, [SID, SID2, "../../etc/passwd"], projects=projects,
                       max_bytes=len(first) + 10)
    assert out["sessions"] == [{"session_id": SID, "state": "truncated"}, {"session_id": SID2, "state": "missing"},
                               {"session_id": "../../etc/passwd", "state": "unreadable"}]
    assert [e["summary"] for e in out["entries"]] == ["first"]          # chỉ các dòng trọn trong giới hạn
    exact = ledger.build("wf-1", cwd, [SID], projects=projects, max_bytes=(folder / f"{SID}.jsonl").stat().st_size)
    assert exact["sessions"][0]["state"] == "ok" and len(exact["entries"]) == 2


def test_broken_json_lines_are_skipped(where):
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": "one"}), "not a dict", {"type": "assistant", "message": "x"},
                      {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": 3, "name": None,
                                                                     "input": "x"}, "junk"]}},
                      use("t2", "Bash", {"command": 7})],
        tail="{broken json\n" + "[" * 100_000 + "\n" + "\xff\n")
    with open(folder / f"{SID}.jsonl", "ab") as f:
        f.write(b"\xff\xfe\n" + (json.dumps(use("t3", "Bash", {"command": "three"})) + "\n").encode())
    out = ledger.build("wf-1", cwd, [SID], projects=projects)
    assert out["sessions"][0]["state"] == "ok"
    assert [e["summary"] for e in out["entries"]] == ["one", "Bash", "three"]


def test_only_the_run_cwd_directory_is_read(where):
    cwd, projects, folder = where
    other = projects / ledger.project_name(cwd.parent / "other-repo")
    other.mkdir()
    put(other, SID, [use("t1", "Bash", {"command": "elsewhere"})])
    out = ledger.build("wf-1", cwd, [SID], projects=projects)
    assert out["sessions"] == [{"session_id": SID, "state": "missing"}] and out["entries"] == []
    put(folder, SID, [use("t1", "Bash", {"command": "here"})])
    assert [e["summary"] for e in ledger.build("wf-1", cwd, [SID], projects=projects)["entries"]] == ["here"]


def test_entries_cap_keeps_the_last_2000(where):
    cwd, projects, folder = where
    put(folder, SID, [use(f"a{i}", "Bash", {"command": f"a{i}"}) for i in range(1500)])
    put(folder, SID2, [use(f"b{i}", "Read", {"file_path": f"b{i}"}) for i in range(1500)])
    out = ledger.build("wf-1", cwd, [SID, SID2], projects=projects)
    assert len(out["entries"]) == ledger.ENTRIES_MAX == 2000
    assert out["entries"][0]["summary"] == "a1000" and out["entries"][-1]["summary"] == "b1499"
    assert out["entries"][499]["session_id"] == SID and out["entries"][500]["session_id"] == SID2
    assert out["counts"] == {"Bash": 1500, "Read": 1500}


def test_read_missing_or_corrupt_is_none(where):
    assert ledger.read("wf-none") is None
    ledger.COMMANDS.mkdir(parents=True)
    (ledger.COMMANDS / "wf-bad.json").write_text("{not json")
    assert ledger.read("wf-bad") is None
    (ledger.COMMANDS / "wf-list.json").write_text("[1]")
    assert ledger.read("wf-list") is None
    with pytest.raises(ValueError):
        ledger.write("../x", {"entries": []})


# ---------------------------------------------------------------- vòng sửa 1

SECRET = "SEKRETVALUE123"
CREDENTIAL_FORMS = [
    f"curl -H 'X-Api-Key: {SECRET}' https://api.example.com",
    f"curl -H 'PRIVATE-TOKEN: {SECRET}' https://gitlab.example.com",
    f"curl -H \"X-Auth-Token: {SECRET}\" https://x",
    f"curl -H 'Cookie: sid={SECRET}; theme=dark' https://x",
    f"python3 -c 'token = \"{SECRET}\"'",
    f"python3 -c \"import os; os.environ['X_TOKEN']='{SECRET}'\"",
    f"python3 -c 'requests.get(u, headers={{\"Authorization\": \"Bearer {SECRET}\"}})'",
    f"curl -d '{{\"password\":\"{SECRET}\"}}' https://x",
    f"echo Bearer {SECRET}",
    f"vercel deploy --token {SECRET}",
    f"tool --api-key {SECRET} --verbose",
    f"tool --secret '{SECRET}'",
    f"psql --password {SECRET}",
    f"tool --auth {SECRET}",
    f"npm config set --auth-token {SECRET}",
    f"curl -u admin:{SECRET} https://x",
    f"curl --user admin:{SECRET} https://x",
    f"curl --user=admin:{SECRET} https://x",
    f"curl -uadmin:{SECRET} https://x",
    f"git clone https://oauth2:{SECRET}@gitlab.example.com/x.git",
    f"curl 'https://x.example.com/api?token={SECRET}&page=2'",
    f"curl 'https://x.example.com/api?page=2&api_key={SECRET}'",
    f"export AWS_CREDENTIALS={SECRET}",
]


@pytest.mark.parametrize("command", CREDENTIAL_FORMS)
def test_more_credential_forms_are_masked(where, command):
    """Vòng sửa 1, phán quyết 1: không bao giờ trả thông tin đăng nhập qua MCP; che thừa được, che thiếu thì không."""
    from agent_bridge import gateway
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": command})])
    path = ledger.write("wf-1", ledger.build("wf-1", cwd, [SID], projects=projects))
    assert SECRET not in path.read_text()
    assert SECRET not in json.dumps(gateway._clean(gateway._commands("wf-1", {})))


@pytest.mark.parametrize("command", ["git push -u origin main", "mkdir -p src/x", "git log --oneline -5",
                                     "curl https://example.com/page?id=4"])
def test_ordinary_commands_are_not_masked(where, command):
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": command})])
    assert ledger.build("wf-1", cwd, [SID], projects=projects)["entries"][0]["summary"] == command


def test_blob_lines_add_no_entry_and_flip_no_flag(where):
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": "real"}), res("t1", "ok", is_error=False),
                      blob(use("new-1", "Bash", {"command": "only in a blob"})),
                      blob(res("t1", "Exit code 1", is_error=True))])
    e = ledger.build("wf-1", cwd, [SID], projects=projects)["entries"]
    assert [(x["summary"], x["error"]) for x in e] == [("real", False)]


def sub(folder, sid=SID):
    d = folder / sid / "subagents"
    d.mkdir(parents=True, exist_ok=True)
    return d


def test_subagent_calls_are_read(where):
    """Phán quyết 2: lệnh của subagent nằm ở <sid>/subagents/agent-*.jsonl; mỗi tệp là một mục `sessions`, có
    `parent`. Bản sao một tool_use của subagent trong tệp chính chỉ được tính một lần."""
    cwd, projects, folder = where
    copy = use("s1", "Bash", {"command": "gh pr list"})
    copy["isSidechain"] = True
    put(folder, SID, [use("a1", "Agent", {"prompt": "secret plan", "description": "d"}), copy,
                      res("a1", "done")])
    put(sub(folder), "agent-a02c5ad8", [use("s1", "Bash", {"command": "gh pr list"}),
                                        res("s1", "Exit code 1", is_error=True),
                                        use("s2", "Read", {"file_path": "/w/x.py"})])
    out = ledger.build("wf-1", cwd, [SID], projects=projects)
    assert out["sessions"] == [{"session_id": SID, "state": "ok"},
                               {"session_id": f"{SID}/agent-a02c5ad8", "parent": SID, "state": "ok"}]
    got = [(e["session_id"], e["tool"], e["summary"], e["error"]) for e in out["entries"]]
    assert got == [(SID, "Agent", "Agent", False), (SID, "Bash", "gh pr list", True),
                   (f"{SID}/agent-a02c5ad8", "Read", "/w/x.py", False)]
    assert out["counts"] == {"Agent": 1, "Bash": 1, "Read": 1}


def test_symlinked_subagent_dirs_are_not_followed(where, tmp_path):
    cwd, projects, folder = where
    put(folder, SID, [use("a1", "Agent", {})])
    real = tmp_path / "elsewhere"
    real.mkdir()
    put(real, "agent-x", [use("s1", "Bash", {"command": "hidden"})])
    (folder / SID).mkdir()
    (folder / SID / "subagents").symlink_to(real)
    out = ledger.build("wf-1", cwd, [SID], projects=projects)
    assert out["sessions"][1] == {"session_id": f"{SID}/subagents", "parent": SID, "state": "unreadable"}
    assert [e["summary"] for e in out["entries"]] == ["Agent"]
    (folder / SID / "subagents").unlink()
    (folder / SID).rmdir()
    (folder / SID).symlink_to(real.parent)                              # <sid> là liên kết mềm: cũng không theo
    out = ledger.build("wf-1", cwd, [SID], projects=projects)
    assert out["sessions"][1]["state"] == "unreadable" and len(out["entries"]) == 1


def test_subagent_names_outside_the_pattern_are_not_read(where, tmp_path):
    cwd, projects, folder = where
    put(folder, SID, [])
    d = sub(folder)
    for name in ("other", "agent-a.b", "agent-", "agent-" + "x" * 65):
        put(d, name, [use("s1", "Bash", {"command": f"from {name}"})])
    (d / "agent-x.jsonl.bak").write_text(json.dumps(use("s2", "Bash", {"command": "bak"})) + "\n")
    (d / "agent-dir.jsonl").mkdir()
    (d / "agent-link.jsonl").symlink_to(put(tmp_path, "real", [use("s3", "Bash", {"command": "linked"})]))
    out = ledger.build("wf-1", cwd, [SID], projects=projects)
    assert out["entries"] == []
    assert out["sessions"][1:] == [{"session_id": f"{SID}/agent-dir", "parent": SID, "state": "unreadable"},
                                   {"session_id": f"{SID}/agent-link", "parent": SID, "state": "unreadable"}]


def test_subagent_files_are_capped_at_50_in_sorted_order(where):
    cwd, projects, folder = where
    put(folder, SID, [])
    d = sub(folder)
    for i in range(51):
        put(d, f"agent-{i:02d}", [use(f"s{i}", "Bash", {"command": f"c{i}"})])
    out = ledger.build("wf-1", cwd, [SID], projects=projects)
    assert out["sessions"][0] == {"session_id": SID, "state": "ok", "note": "subagents_truncated"}
    assert len(out["sessions"]) == 1 + ledger.SUBAGENTS_MAX == 51
    assert [e["summary"] for e in out["entries"]] == [f"c{i}" for i in range(50)]


def test_odd_tool_names_cannot_wipe_the_ledger(where):
    """Phán quyết 3 (đầu vào của robust.py): tên có nửa cặp surrogate, ký tự điều khiển, dài vô hạn."""
    cwd, projects, folder = where
    lines = [b"[" * 1_000_000 + b"\n", b'\xff\xfe{"type":"assistant"}\n',
             json.dumps({"type": "assistant", "timestamp": "\ud800x", "message": {"content": [
                 {"type": "tool_use", "id": "a", "name": "Ba\ud800sh‮\n" + "N" * 5000,
                  "input": {"command": "echo \ud800 \u0000"}}]}}).encode() + b"\n",
             json.dumps({"type": "assistant", "message": {"content": [
                 {"type": "tool_use", "id": ["x"], "name": "Bash", "input": ["x"]}, "str", None,
                 {"type": "tool_use", "id": "b", "name": 7}]}}).encode() + b"\n",
             json.dumps({"type": "user", "message": {"content": [
                 {"type": "tool_result", "tool_use_id": {"a": 1}, "is_error": True},
                 {"type": "tool_result", "tool_use_id": "a", "is_error": "true",
                  "content": [{"type": "text", "text": 5}, None]}]}}).encode() + b"\n",
             b'{"type":"assistant","message":{"content":[{"type":"tool_use","id":"n","name":"Bash",'
             b'"input":{"command":NaN}}]}}\n']
    (folder / f"{SID}.jsonl").write_bytes(b"".join(lines))
    data = ledger.build("wf-1", cwd, [SID, SID, "x" * 10000], projects=projects)
    path = ledger.write("wf-1", data)
    text = path.read_text(encoding="utf-8")
    back = ledger.read("wf-1")
    assert back is not None and len(back["entries"]) == 3
    for e in back["entries"]:
        assert len(e["tool"]) <= ledger.TOOL_MAX and len(e["summary"]) <= ledger.SUMMARY_MAX
        assert all(c.isprintable() for c in e["tool"] + e["summary"] + (e["ts"] or ""))
    assert "\n" not in back["entries"][0]["tool"] and "\\ud800" in back["entries"][0]["tool"]
    assert "\\u202e" in text or "\\\\u202e" in text


def test_counts_fold_past_100_tool_names(where):
    cwd, projects, folder = where
    put(folder, SID, [use(f"t{i}", f"mcp__x__tool{i}", {}) for i in range(150)])
    counts = ledger.build("wf-1", cwd, [SID], projects=projects)["counts"]
    assert len(counts) == ledger.COUNTS_MAX + 1 and counts[ledger.OTHER] == 50 and sum(counts.values()) == 150


def test_many_unanswered_calls_keep_the_flags_of_the_kept_entries(where):
    """Phán quyết 4: by_id chỉ giữ tool_use chưa có kết quả, có trần; mục còn trong 2.000 mục cuối vẫn nhận cờ."""
    cwd, projects, folder = where
    lines = [use(f"t{i}", "Bash", {"command": f"c{i}"}) for i in range(5000)]
    lines += [res("t4999", "Exit code 1", is_error=True), res("t3000", "x", is_error=True)]
    put(folder, SID, lines)
    out = ledger.build("wf-1", cwd, [SID], projects=projects)
    e = {x["summary"]: x for x in out["entries"]}
    assert len(out["entries"]) == 2000 and out["counts"] == {"Bash": 5000}
    assert e["c4999"]["error"] is True and e["c3000"]["error"] is True and e["c3001"]["error"] is False


# ---------------------------------------------------------------- vòng sửa 2

S20 = "Q7rT9vX2kLmN4pZwA1b2"          # 20 ký tự, có chữ và số: luật chung phải che dù không luật có tên nào khớp
S = S20
J = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36P"
# 87 dạng do người soát đối kháng viết (t15r2adv/w/mask2.py), chép nguyên
GENERIC_FORMS = [
 f"git clone https://x-access-token:{S}@github.com/o/r.git",
 f"gh auth login --with-token <<< {S}",
 f"gh auth login --with-token <<< '{S}'",
 f"echo {S} | gh auth login --with-token",
 f"docker login -p {S} ghcr.io",
 f"docker login ghcr.io -u me --password {S}",
 f"docker login ghcr.io -u me --password-stdin <<< {S}",
 f"npm config set //registry.npmjs.org/:_authToken {S}",
 f"npm config set //registry.npmjs.org/:_authToken={S}",
 f"pip install --index-url https://u:{S}@pypi.example/simple pkg",
 f"export GITHUB_TOKEN={S}",
 f"PGPASSWORD={S} psql -h h -U u db",
 f"mysql -uroot -p{S} db",
 f"mysql -u root -p{S}",
 f"mysql --password={S}",
 f"curl --oauth2-bearer {S} https://x",
 f"aws configure set aws_secret_access_key {S}",
 f"kubectl --token {S} get pods",
 f"kubectl --token={S} get pods",
 f"""python -c "import requests;requests.get(u,headers={{'Authorization':'Bearer {S}'}})" """,
 f"""python3 -c 'import urllib.request as r;q=r.Request(u);q.add_header("Authorization","token {S}")'""",
 f"""node -e "fetch(u,{{headers:{{Authorization:'Bearer {S}'}}}})" """,
 f"""node -e "fetch(u,{{headers:{{'Authorization':`token {S}`}}}})" """,
 f"""python -c "h={{'Authorization': 'Basic ' + '{S}'}}" """,
 f"""curl -H "Authorization: Basic {S}" x""",
 f"""curl -H 'Authorization: token {S}' https://api.github.com""",
 f"echo {J}",
 f"curl -H 'Authorization: {J}' x",
 f"cat > key.pem <<'EOF'\n-----BEGIN RSA PRIVATE KEY-----\nMIIEow{S}AAAA\nAbCd{S}\n-----END RSA PRIVATE KEY-----\nEOF",
 f"cat > id <<EOF\n-----BEGIN OPENSSH PRIVATE KEY-----\nb3Bl{S}\nEOF",
 f"printf '%s' '{S}' > ~/.git-credentials",
 f"echo 'https://u:{S}@github.com' > ~/.git-credentials",
 f"git config --global credential.helper store && echo {S}",
 f"gh secret set X --body {S}",
 f"gh secret set X -b{S}",
 f"gh secret set X -b {S}",
 f"redis-cli -a {S} ping",
 f"sshpass -p {S} ssh h",
 f"htpasswd -b f user {S}",
 f"openssl enc -k {S}",
 f"openssl enc -pass pass:{S}",
 f"psql 'postgresql://u:{S}@h/db'",
 f"psql \"host=h password={S}\"",
 f"curl -H 'X-Vault-Token: {S}' x",
 f"vault login {S}",
 f"VAULT_TOKEN={S} vault read x",
 f"export AWS_SECRET_ACCESS_KEY={S}",
 f"aws configure set aws_session_token {S}",
 f"az login -p {S}",
 f"heroku config:set API_KEY={S}",
 f"kubectl create secret generic s --from-literal=password={S}",
 f"kubectl create secret generic s --from-literal=DB_PASS={S}",
 f"kubectl create secret generic s --from-literal=pw={S}",
 f"helm install x --set db.password={S}",
 f"helm install x --set auth.rootPassword={S}",
 f"curl -d 'client_secret={S}&grant_type=x' x",
 f"curl -d 'password={S}' x",
 f"curl --data-urlencode 'password={S}' x",
 f"echo \"{{\\\"password\\\": \\\"{S}\\\"}}\"",
 f"curl -H \"Authorization: Bearer $(echo {S})\" x",
 f"curl -H 'authorization:bearer {S}' x",
 f"git -c http.extraHeader=\"Authorization: Basic {S}\" clone x",
 f"wget --header='Authorization: Bearer {S}' x",
 f"wget --password={S} x",
 f"wget --http-password {S} x",
 f"ftp://u:{S}@h",
 f"rclone config create r s3 secret_access_key {S}",
 f"docker run -e POSTGRES_PASSWORD={S} pg",
 f"docker run --env TOKEN={S} pg",
 f"ssh-keygen -N {S}",
 f"export PASS={S}",
 f"export PW={S}",
 f"export DB_PWD={S}",
 f"export API_SECRET_KEY={S}",
 f"export ACCESS_KEY_ID={S}",
 f"twine upload -u __token__ -p {S} dist/*",
 f"twine upload -p {S}",
 f"poetry config pypi-token.pypi {S}",
 f"cargo login {S}",
 f"npm login --auth-type=legacy; npm config set _auth {S}",
 f"yarn config set npmAuthToken {S}",
 f"git push https://{S}@github.com/o/r",
 f"git remote set-url origin https://{S}@github.com/o/r",
 f"curl https://api.x.com/v1?access_token={S}",
 f"curl 'https://x/?apikey={S}'",
 f"curl 'https://x/?key={S}'",
 f"curl -H 'Authorization: Token token=\"{S}\"' x",
]


@pytest.mark.parametrize("command", GENERIC_FORMS)
def test_a_20_char_secret_is_masked_in_every_form(where, command):
    """Phán quyết 1 vòng 2: luật chung (dãy ≥ 20 ký tự có cả chữ và số) che bí mật trong cả 87 dạng, trên đĩa và
    ra MCP."""
    from agent_bridge import gateway
    cwd, projects, folder = where
    assert len(GENERIC_FORMS) == 87
    put(folder, SID, [use("t1", "Bash", {"command": command})])
    path = ledger.write("wf-1", ledger.build("wf-1", cwd, [SID], projects=projects))
    shown = json.dumps(gateway._clean(gateway._commands("wf-1", {})))
    for text in (path.read_text(), shown):
        assert S20 not in text and J[:30] not in text
        assert not [S20[i:i + 10] for i in range(len(S20) - 9) if S20[i:i + 10] in text]     # không che dở


@pytest.mark.parametrize("command", [
    "git status", "git log --oneline -5", "pytest tests/test_ledger.py -q",
    "ls /home/user/Documents/chalicelab-agent-bridge-wt-stage2/src",
    "cat .superpowers/sdd/2026-12-16-agent-bridge-stage2-policy-audit/task-15-brief.md",
    "git checkout feat/stage2-host-branch", "npm run build -- --outDir dist/app2026",
    "mkdir -p /home/user/Documents/chalicelab-agent-bridge-wt-stage2/.worktrees/t15"])
def test_paths_and_ordinary_commands_survive_the_generic_rule(where, command):
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": command})])
    assert ledger.build("wf-1", cwd, [SID], projects=projects)["entries"][0]["summary"] == command


def test_a_git_sha_is_masked_by_design(where):
    """Che thừa có chủ ý: SHA git 40 ký tự hex trông như một khoá; phía an toàn được chọn (phán quyết 1)."""
    cwd, projects, folder = where
    sha = "3f2a9c1e7b8d4f60a1b2c3d4e5f60718293a4b5c"
    put(folder, SID, [use("t1", "Bash", {"command": f"git show {sha}"})])
    assert ledger.build("wf-1", cwd, [SID], projects=projects)["entries"][0]["summary"] == "git show ***"


@pytest.mark.parametrize("command", [
    "curl -X POST https://hooks.example.com/services/3f1c2e4a-9b7d-4c1e-8f2a-1b2c3d4e5f60",
    "curl https://h/a/Q7rT9vX2kL.mN4pZwA1b2", "curl https://h/a/Q7rT9vX2kL-mN4pZwA1b2-xY7",
    "python3 scripts/put_secret.py wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",           # 40 ký tự, dạng khoá AWS
    "azcopy copy f 'https://a.blob.core.windows.net/c?sv=2026-01-01&se=x&sig=hR4k9Xq2Lm7Tz%2Bw3Np8Vb6Yc1Df5Gj0%2FKs'",
    "curl 'https://h/c?data=hR4k9Xq2Lm7Tz%2Bw3Np8Vb6Yc1Df5Gj0%2FKs'",          # `%`: giá trị mã hoá URL là một dãy
])
def test_secrets_in_paths_are_masked(where, command):
    """Vòng sửa 3 (phán quyết 2, 3): phần đường dẫn chỉ được giữ khi ngắn hay ghép từ mảnh ngắn hoặc không trộn chữ với
    số; khoá AWS 40 ký tự và chữ ký SAS mã hoá URL bị che."""
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": command})])
    out = ledger.build("wf-1", cwd, [SID], projects=projects)["entries"][0]["summary"]
    for secret in ("1b2c3d4e5f60", "mN4pZwA1b2", "bPxRfiCYEX", "Np8Vb6Yc1D"):
        assert secret not in out, out


@pytest.mark.parametrize("command", [
    "gh auth login --with-token <<< Hq7Zr2Lk9Wx4", "docker login -u me --password-stdin <<< Hq7Zr2Lk9Wx4",
    "python3 -c 'q.add_header(\"Authorization\",\"token Hq7Zr2Lk9Wx4\")'",
    "curl 'https://x/?sv=1&sig=Hq7Zr2Lk9Wx4'"])
def test_short_secrets_after_here_strings_and_header_pairs(where, command):
    """Vòng sửa 3 (phán quyết 4): bí mật 12 ký tự sau `--with-token <<<`, `--password-stdin <<<`, sau tên tiêu đề
    trong nháy rồi `,`, và `sig=`."""
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": command})])
    out = ledger.build("wf-1", cwd, [SID], projects=projects)["entries"][0]["summary"]
    assert "Hq7Zr2Lk9Wx4" not in out and "***" in out


def test_tool_names_are_cut_before_cleaning(monkeypatch):
    """Vòng sửa 2 (NAME_CUT): tên dài được cắt trước khi qua redact và các luật che."""
    seen = []
    monkeypatch.setattr(ledger, "redact", lambda t: seen.append(len(t)) or t)
    ledger._tool_cached.cache_clear()
    ledger._tool("x" * 100_000)
    assert seen == [ledger.NAME_CUT]


@pytest.mark.parametrize("command,kept", [
    ("gh auth login --with-token <<< abcSECRETxyz", "<<<"),                # (a) không che toán tử shell
    ("docker login --password-stdin < pw.txt", "< pw.txt"),
    ("tool --token | cat", "| cat"),
])
def test_long_flag_never_takes_a_shell_operator(where, command, kept):
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": command})])
    assert kept in ledger.build("wf-1", cwd, [SID], projects=projects)["entries"][0]["summary"]


@pytest.mark.parametrize("command,masked", [
    ("""curl -d '{"password":"SEKRETVALUE123"}' x""", """curl -d '{"password":***}' x"""),
    ('node -e "fetch(u,{headers:{Authorization:\'Bearer SEKRETVALUE123\'}})"',
     'node -e "fetch(u,{headers:{Authorization:***}})"'),
    ("""curl -H 'Authorization: Token token="SEKRETVALUE123"' x""", """curl -H 'Authorization: ***' x"""),
])
def test_one_masking_pass_keeps_the_closing_quotes(command, masked):
    """Vòng sửa 2: một lượt theo thứ tự đã che đủ; lượt thứ hai từng coi `***'` là giá trị mới và ăn dấu đóng."""
    assert ledger.mask_assignments(command) == masked

@pytest.mark.parametrize("command,secret", [
    ("curl -H 'Authorization: Token token=\"shortTok1\"' x", "shortTok1"),          # (b)
    ("curl -H \"Authorization: Bearer 'shortTok2'\" x", "shortTok2"),                # (b)
    ('curl -d "{\\"password\\":\\"shortTok3\\"}" https://x', "shortTok3"),    # (c)
    ("export DB_PASS=shortTok4", "shortTok4"),                                         # pass, không chỉ passw
    ("twine upload -u __token__ -p shortTok5 dist/*", "shortTok5"),                    # đoạn bắt đầu bằng twine
    ("cd x && sudo docker login -p shortTok6 ghcr.io", "shortTok6"),
    ("sshpass -p shortTok7 ssh h", "shortTok7"),
    ("redis-cli -a shortTok8 ping", "shortTok8"),
    ("gh secret set X --body shortTok9", "shortTok9"),
    ("gh secret set X -b shortTokA", "shortTokA"),
    ("aws configure set aws_secret_access_key shortTokB", "shortTokB"),
    ("aws configure set aws_session_token shortTokC", "shortTokC"),
    ("az login -u me -p shortTokD", "shortTokD"),
    ("npm config set //registry.npmjs.org/:_authToken shortTokE", "shortTokE"),
    ("yarn config set npmAuthToken shortTokF", "shortTokF"),
    ("poetry config pypi-token.pypi shortTokG", "shortTokG"),
    ("rclone config create r s3 secret_access_key shortTokH", "shortTokH"),
])
def test_short_secrets_in_named_forms(where, command, secret):
    """Bí mật ngắn hơn 20 ký tự: chỉ các luật có tên che được; mỗi lỗi (a)–(c) và mỗi dạng mới của phán quyết 1."""
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": command})])
    assert secret not in ledger.build("wf-1", cwd, [SID], projects=projects)["entries"][0]["summary"]


@pytest.mark.parametrize("command", ["mkdir -p a/b && ssh -p 22 h", "cp -a x y; gh secret list",
                                     "git push -u origin main", "docker ps -a"])
def test_segment_rules_leave_other_commands_alone(where, command):
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": command})])
    assert ledger.build("wf-1", cwd, [SID], projects=projects)["entries"][0]["summary"] == command


def test_masking_stays_linear_on_hostile_text():
    import time
    for text in ["docker login " * 3000, "sshpass " + "x " * 20000, "-p " * 20000, "config set " * 3000,
                 "config " + "tokentoken" * 3200, "a" * 19 + " " + ("Q7rT9vX2kLmN4pZw/" * 2000),
                 "x" * 40000, "\\\"" * 13000]:
        t = time.monotonic()
        ledger._clean_summary(text)
        assert time.monotonic() - t < 1.0, text[:30]


@pytest.mark.parametrize("unit", ['token=\\"x ', ' -p\\"x', 'token:\\"x '])
def test_escaped_quotes_never_make_masking_quadratic(unit):
    """Vòng sửa 3 (phán quyết 1): nháy có `\\` trước và không bao giờ đóng từng làm ba luật quét tới cuối dòng ở mỗi
    lần xuất hiện (bình phương: ~1 s cho 32 KB). Nháy không đóng giờ là giá trị tới cuối dòng."""
    import time
    text = (unit * 8000)[:ledger.INPUT_MAX]
    best = 1.0
    for _ in range(3):
        t = time.monotonic()
        out = ledger._clean_summary(text)
        best = min(best, time.monotonic() - t)
    assert best < 0.1 and '\\"x \\"x' not in out


def test_a_deadline_during_masking_leaves_no_unmasked_summary(where, monkeypatch):
    """Vòng sửa 3: hạn giờ được xem trước khi che mỗi mục; mục chưa kịp che mang tên công cụ, không bao giờ chữ thô."""
    import time
    cwd, projects, folder = where
    put(folder, SID, [use(f"t{i}", "Bash", {"command": f"export TOKEN=SEKRET{i} && run"}) for i in range(10)])
    real, mask, done = time.monotonic, ledger._clean_summary, []

    def counted(text):
        done.append(1)
        return mask(text)
    deadline = real() + 50              # đọc và phân tích xong trong hạn; hết hạn sau mục che thứ 3 (từ mới nhất)
    monkeypatch.setattr(ledger, "_clean_summary", counted)
    monkeypatch.setattr(ledger.time, "monotonic", lambda: real() + (100 if len(done) >= 3 else 0))
    out = ledger.build("wf-1", cwd, [SID], projects=projects, deadline=deadline)
    got = [e["summary"] for e in out["entries"]]
    assert out["budget"] == "time" and "SEKRET" not in json.dumps(out)
    assert got[:7] == ["Bash"] * 7 and got[7:] == ["export TOKEN=*** && run"] * 3     # vòng 4: mới nhất trước


def test_the_masking_char_cap_stops_masking(where, monkeypatch):
    cwd, projects, folder = where
    put(folder, SID, [use(f"t{i}", "Bash", {"command": f"echo {i:03d} password=SEKRET"}) for i in range(10)])
    monkeypatch.setattr(ledger, "MASK_CHARS", 3 * len("echo 000 password=SEKRET"))
    out = ledger.build("wf-1", cwd, [SID], projects=projects)
    got = [e["summary"] for e in out["entries"]]
    assert out["budget"] == "chars" and "SEKRET" not in json.dumps(out)
    assert set(got[:7]) == {"Bash"} and got[7:] == [f"echo {i:03d} password=***" for i in range(7, 10)]


def test_a_partial_token_at_the_input_cut_never_leaks():
    """Phán quyết 3 (cách tái hiện của người soát): khi chữ dài hơn INPUT_MAX, từ dở ở chỗ cắt bị bỏ trước khi che."""
    cmd = "auth: " + "a" * 31973 + "\necho ghp_" + "Q" * 36 + " done"
    out = ledger._clean_summary(ledger._raw_summary("Bash", {"command": cmd}))
    assert "QQQ" not in out and "ghp_" not in out


def test_budget_by_bytes_skips_later_files(where):
    cwd, projects, folder = where
    put(folder, SID, [use(f"a{i}", "Bash", {"command": f"a{i}"}) for i in range(50)])
    size = (folder / f"{SID}.jsonl").stat().st_size
    d = sub(folder)
    put(d, "agent-1", [use(f"b{i}", "Bash", {"command": f"b{i}"}) for i in range(50)])
    put(d, "agent-2", [use(f"c{i}", "Bash", {"command": f"c{i}"}) for i in range(50)])
    put(folder, SID2, [use("z", "Bash", {"command": "z"})])
    out = ledger.build("wf-1", cwd, [SID, SID2], projects=projects, total_bytes=size + size // 2)
    assert out["budget"] == "bytes"
    assert [(s["session_id"], s["state"]) for s in out["sessions"]] == [
        (SID, "ok"), (f"{SID}/agent-1", "truncated"), (f"{SID}/agent-2", "skipped"), (SID2, "skipped")]
    got = [e["summary"] for e in out["entries"]]
    assert got[:50] == [f"a{i}" for i in range(50)] and 0 < len(got) - 50 < 50 and "z" not in got


def test_a_deadline_in_the_past_reads_nothing(where):
    import time
    cwd, projects, folder = where
    put(folder, SID, [use("a", "Bash", {"command": "a"})])
    put(sub(folder), "agent-1", [use("b", "Bash", {"command": "b"})])
    out = ledger.build("wf-1", cwd, [SID, SID2], projects=projects, deadline=time.monotonic() - 1)
    assert out["budget"] == "time" and out["entries"] == []
    assert {s["state"] for s in out["sessions"]} == {"skipped"}
    full = ledger.build("wf-1", cwd, [SID], projects=projects)
    assert full["budget"] is None and len(full["entries"]) == 2


def test_the_deadline_is_checked_while_parsing(where, monkeypatch):
    import time
    cwd, projects, folder = where
    put(folder, SID, [{"type": "user"}] * 5000 + [use("late", "Bash", {"command": "late"})])
    clock = iter(range(10**6))
    monkeypatch.setattr(ledger.time, "monotonic", lambda: next(clock))
    out = ledger.build("wf-1", cwd, [SID], projects=projects, deadline=3)
    assert out["budget"] == "time" and out["sessions"][0]["state"] == "truncated" and out["entries"] == []


def test_short_cached_names_are_capped_too(where):
    cwd, projects, folder = where
    name = "mcp__" + "n" * 75
    put(folder, SID, [use("t1", name, {})])
    e = ledger.build("wf-1", cwd, [SID], projects=projects)["entries"][0]
    assert len(name) == 80 and e["tool"] == name[:ledger.TOOL_MAX] and e["summary"] == name[:ledger.TOOL_MAX]


def test_timestamps_are_cleaned(where):
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": "x"}, ts="2026-12-16T07:20:00Z\x01\nfake")])
    ledger.write("wf-1", ledger.build("wf-1", cwd, [SID], projects=projects))
    ts = ledger.read("wf-1")["entries"][0]["ts"]
    assert "\x01" not in ts and "\n" not in ts and ts.startswith("2026-12-16T07:20:00Z")


def test_write_survives_a_lone_surrogate_given_directly(where):
    ledger.write("wf-1", {"entries": [{"summary": "a\ud800b"}], "counts": {"x\udfff": 1}, "sessions": []})
    back = ledger.read("wf-1")
    assert back["entries"][0]["summary"] == "a?b" and back["counts"] == {"x?": 1}


@pytest.mark.parametrize("command", [
    "printf '%s' 'Kq7Zr2Lk9Wx4Tm/Hv8Np3Bc6Yd1Fg5Jq' | gh secret set DEPLOY_KEY",
    "htpasswd -bc .htpasswd admin Kq7Zr2Lk9Wx4Tm/Hv8Np3Bc6Yd1Fg5Jq"])
def test_base64_with_slashes_is_not_a_path(where, command):
    """Vòng sửa 4 (phán quyết 2): một phần dài ≥ 8 có chữ hoa, chữ thường và số không bao giờ là phần đường dẫn."""
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": command})])
    out = ledger.build("wf-1", cwd, [SID], projects=projects)["entries"][0]["summary"]
    assert "Kq7Zr2Lk9Wx4" not in out and "Hv8Np3Bc6Yd1Fg5Jq" not in out and "***" in out


def test_dirty_timestamps_never_overrun_the_deadline(where):
    """Vòng sửa 4 (phán quyết 1): dấu giờ được cắt trước khi thoát ký tự; ~1.200 mục có dấu giờ 32.000 ký tự DEL
    (mỗi ký tự thoát thành 6) trong tệp chính và tệp subagent vẫn xong trong hạn + 1 s."""
    import time
    cwd, projects, folder = where
    line = lambda k, i: json.dumps(use(f"t{k}-{i}", "Bash", {"command": "ls"}, ts="\x7f" * 32000),
                                   ensure_ascii=False) + "\n"
    (folder / f"{SID}.jsonl").write_text("".join(line(0, i) for i in range(600)))
    (sub(folder) / "agent-1.jsonl").write_text("".join(line(1, i) for i in range(600)))
    start = time.monotonic()
    out = ledger.build("wf-1", cwd, [SID], projects=projects, deadline=start + 0.5)
    assert time.monotonic() - start < 1.5
    assert out["entries"] and all(len(e["ts"]) <= ledger.NAME_MAX for e in out["entries"])


@pytest.mark.parametrize("command", [
    """python3 -c 'q.add_header("Authorization", f"token Hq7Zr2Lk9Wx4")'""",
    """python3 -c 'h.set("x-api-key", b"Hq7Zr2Lk9Wx4")'""",
    """python3 -c 'h.set("x-api-key", rb"Hq7Zr2Lk9Wx4")'""",
    """python3 -c "q.add_header(\\"Authorization\\",\\"token Hq7Zr2Lk9Wx4\\")" """,
    """python3 -c 'token = f"{p} Hq7Zr2Lk9Wx4"'""",
    """python3 -c 'API_KEY=b"pw Hq7Zr2Lk9Wx4"'""",
    "gh auth login --with-token<<<Hq7Zr2Lk9Wx4",
    "docker login -u me --password-stdin<<< Hq7Zr2Lk9Wx4"])
def test_string_prefixes_escaped_pairs_and_glued_here_strings(where, command):
    """Vòng sửa 4 (phán quyết 4): tiền tố chuỗi f/b/r/u trước giá trị trong nháy, cặp tiêu đề có nháy thoát `\\"`
    (trong `python3 -c "…"`), và `<<<` dính liền cờ dài."""
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": command})])
    out = ledger.build("wf-1", cwd, [SID], projects=projects)["entries"][0]["summary"]
    assert "Hq7Zr2Lk9Wx4" not in out and "***" in out, out


@pytest.mark.parametrize("unit", ['"auth", f"x ', '\\"auth\\",\\"x ', ' --token<<<', 'token=b"x '])
def test_round4_forms_stay_linear(unit):
    import time
    text = (unit * 8000)[:ledger.INPUT_MAX]
    best = 1.0
    for _ in range(3):
        t = time.monotonic()
        ledger._clean_summary(text)
        best = min(best, time.monotonic() - t)
    assert best < 0.1


def test_timestamps_are_cut_before_escaping(monkeypatch):
    """Vòng sửa 4 (phán quyết 1): `_short` chỉ thoát NAME_MAX ký tự, và `use` chỉ giữ NAME_MAX ký tự dấu giờ."""
    seen = []
    real = ledger.runs.plain_line
    monkeypatch.setattr(ledger.runs, "plain_line", lambda t: seen.append(len(t)) or real(t))
    assert len(ledger._short("\x7f" * 32000)) == ledger.NAME_MAX and seen == [ledger.NAME_MAX]
    book = ledger._Book(None, ledger.TOTAL_BYTES)
    book.use("s", "x" * 32000, "t1", "Bash", {"command": "ls"})
    assert len(book.entries[0]["ts"]) == ledger.NAME_MAX


def test_masking_keeps_an_earlier_bytes_budget(where, monkeypatch):
    """Vòng sửa 4 (mục 5): hết ngân sách byte khi đọc rồi hết trần ký tự khi che: `budget` vẫn là "bytes" (phiên bị bỏ
    qua phải còn thấy được), và việc che vẫn dừng."""
    cwd, projects, folder = where
    put(folder, SID, [use(f"t{i}", "Bash", {"command": f"echo {i:03d} password=SEKRET"}) for i in range(10)])
    put(folder, SID2, [use("z", "Bash", {"command": "z"})])
    monkeypatch.setattr(ledger, "MASK_CHARS", 3 * len("echo 000 password=SEKRET"))
    size = (folder / f"{SID}.jsonl").stat().st_size
    out = ledger.build("wf-1", cwd, [SID, SID2], projects=projects, total_bytes=size)
    got = [e["summary"] for e in out["entries"]]
    assert out["budget"] == "bytes" and "SEKRET" not in json.dumps(out)
    assert set(got[:7]) == {"Bash"} and got[7:] == [f"echo {i:03d} password=***" for i in range(7, 10)]


def test_a_signature_flag_is_masked(where):
    """Vòng sửa 4 (mục 6): `--signature v`, `--sig v` với v 12 ký tự."""
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": "tool upload --signature Hq7Zr2Lk9Wx4 f"}),
                      use("t2", "Bash", {"command": "tool upload --sig Hq7Zr2Lk9Wx4 f"})])
    got = [e["summary"] for e in ledger.build("wf-1", cwd, [SID], projects=projects)["entries"]]
    assert got == ["tool upload --signature *** f", "tool upload --sig *** f"]


def test_masking_stops_for_good_at_the_cap(where, monkeypatch):
    """Vòng sửa 4: khi trần ký tự dừng việc che, các mục cũ hơn (dù ngắn) cũng không được che nữa: chỉ các mục cũ
    nhất mang tên công cụ, không bao giờ một lỗ giữa chừng."""
    cwd, projects, folder = where
    put(folder, SID, [use("a", "Bash", {"command": "ls a"}), use("b", "Bash", {"command": "x" * 500}),
                      use("c", "Bash", {"command": "ls c"})])
    monkeypatch.setattr(ledger, "MASK_CHARS", 100)
    out = ledger.build("wf-1", cwd, [SID], projects=projects)
    assert [e["summary"] for e in out["entries"]] == ["Bash", "Bash", "ls c"] and out["budget"] == "chars"


# ---------------------------------------------------------------- vòng sửa 5

# ba loại bí mật: có ký hiệu, cụm từ không có số, ngắn. Một chuỗi dài toàn chữ và số che giấu lỗi (luật chung bắt nó).
SECRETS5 = ["xK9#mP2$vL5@nQ8!wR3^tY6z", "correct-horse-battery-staple", "Hq7Zr2Lk9Wx4"]
SQ, DQ = "'\\''", "'\"'\"'"       # hai cách viết một dấu ' trong kịch bản nằm trong '…'
QUOTE_FORMS = [                   # (lệnh, chữ sau giá trị phải còn thấy)
    ("python3 -c 'API_KEY = b" + SQ + "{s}" + SQ + "; run(API_KEY)' && git push origin main",
     " run(API_KEY)' && git push origin main"),
    ("python3 -c 'API_KEY = b" + DQ + "{s}" + DQ + "; run(API_KEY)' && git push origin main",
     " run(API_KEY)' && git push origin main"),
    ("ssh host 'export DB_PASS=" + SQ + "{s}" + SQ + " && ./run'", " && ./run'"),
    ("ssh host 'export DB_PASS=" + DQ + "{s}" + DQ + " && ./run'", " && ./run'"),
    *((f"python3 - <<'EOF'\nNAME_KEY = {p}{q}{{s}}{q} | x\nEOF", " | x")
      for p in ("", "r", "b", "f") for q in ('"""', "'''")),
    ("python3 - <<'EOF'\ntoken=f'{{p}}''{s}' | x\nEOF", " | x"),
    ("python3 - <<'EOF'\ntoken='{{p}}''{s}' | x\nEOF", " | x"),
    ("ssh h 'tool --password " + SQ + "{s}" + SQ + " db'", " db'"),
    ("ssh h 'tool --password " + DQ + "{s}" + DQ + " db'", " db'"),
    ("ssh h 'mysql -p" + SQ + "{s}" + SQ + " db'", " db'"),
    ("python3 -c 'd = {{\"password\": " + SQ + "{s}" + SQ + "}}; run(d)'", " run(d)'"),
    ("ssh h 'curl -u " + SQ + "me:{s}" + SQ + " https://x'", " https://x'"),
    # phần B: tiền tố chuỗi cùng nháy thoát, và sau `:`
    ('python3 -c "q.add_header(\\"Authorization\\", f\\"token {s}\\")" && git push origin main',
     " && git push origin main"),
    ('python3 -c "API_KEY=f\\"pw {s}\\"" && git push origin main', " && git push origin main"),
    ('python3 - <<\'EOF\'\nh = {{"Authorization": f"token {s}"}} | x\nEOF', "} | x"),
    ("python3 - <<'EOF'\nh = {{'password': r'{s}'}} | x\nEOF", "} | x"),
    ('python3 - <<\'EOF\'\nh = {{"X-Api-Key": b"{s}"}} | x\nEOF', "} | x"),
    ('python3 -c "h = {{\\"Authorization\\": f\\"token {s}\\"}}" && git push', " && git push"),
    ('python3 -c "q.add_header(\\"Authorization\\", f\\"token {s}\\"); run(q)"', '); run(q)"'),
    # giá trị có khoảng trắng: dạng nháy phải khớp trọn, phần dính liền (tới khoảng trắng) không đủ
    *((f"python3 -c 'API_KEY = {p}{q}token {{s}}{q} | x'", " | x'")
      for p in ("", "f") for q in (SQ, DQ, 3 * SQ, 3 * DQ, '"""')),
    ('python3 -c "API_KEY = f\'\'\'token {s}\'\'\' | x"', ' | x"'),
    ('python3 -c "API_KEY = rb\\"\\"\\"token {s}\\"\\"\\" | x"', ' | x"'),
    ('PASSWORD = """token {s}\nrest"""', "rest"),                              # nháy ba đóng ở dòng khác
    # tên cũng nằm trong nháy ghép
    ("python3 -c 'd = {{" + DQ + "password" + DQ + ": " + DQ + "token {s}" + DQ + "}} | x'", "} | x'"),
    ("python3 -c 'os.environ[" + DQ + "API_KEY" + DQ + "] = " + DQ + "token {s}" + DQ + " | x'", " | x'"),
    ("python3 -c 'q.add_header(" + SQ + "Authorization" + SQ + ", " + SQ + "token {s}" + SQ + ") | x'", ") | x'"),
    ("python3 -c 'q.add_header(" + DQ + "Authorization" + DQ + ", " + DQ + "token {s}" + DQ + ") | x'", ") | x'"),
]


def shown(where, command):
    """Tóm tắt trên đĩa và qua MCP của một lệnh Bash."""
    from agent_bridge import gateway
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": command})])
    path = ledger.write("wf-1", ledger.build("wf-1", cwd, [SID], projects=projects))
    return (json.loads(path.read_text())["entries"][0]["summary"],
            gateway._clean(gateway._commands("wf-1", {}))["commands"][0]["summary"])


@pytest.mark.parametrize("secret", SECRETS5)
@pytest.mark.parametrize("form,after", QUOTE_FORMS)
def test_spliced_and_prefixed_quotes_hide_the_whole_value(where, form, after, secret):
    """Vòng sửa 5 (phán quyết A, B): nháy ghép `'\\''`, `'"'"'`, nháy ba, chuỗi nối liền, tiền tố chuỗi cùng nháy thoát:
    cả giá trị bị che trên đĩa và qua MCP, chữ sau giá trị còn thấy."""
    for out in shown(where, form.format(s=secret)):
        assert secret not in out and secret[-6:] not in out and "***" in out, out
        assert after in out, out


@pytest.mark.parametrize("command,masked", [
    # nháy đóng của lớp ngoài không phải một mảnh giá trị nữa: không lặp qua các mảnh nháy dính liền
    ("""API_KEY="S"' && git push 'x'""", """API_KEY=***' && git push 'x'"""),
    ("""bash -c 'API_KEY="S"'; git push origin 'x'""", """bash -c 'API_KEY=***'; git push origin 'x'"""),
    ("""bash -c 'API_KEY="S"'&&git push origin x""", """bash -c 'API_KEY=***'&&git push origin x"""),
    ("""python3 -c 'API_KEY=b"S"';ls x""", """python3 -c 'API_KEY=***';ls x"""),
    ("""python3 -c 'API_KEY = r\"\"\"S\"\"\"'; git push origin main""",
     """python3 -c 'API_KEY = ***'; git push origin main"""),
    # `'\\''` hay nháy ba ở đây đóng một giá trị rỗng, không mở giá trị mới
    ("ssh h 'grep '\\''token='\\'' f && git push origin main'",
     "ssh h 'grep '\\''token=***' f && git push origin main'"),
    ("ssh h 'echo '\\''token='\\''; git push origin main'", "ssh h 'echo '\\''token=***'; git push origin main'"),
    ('bash -c "export TOKEN=""" && git push origin main', 'bash -c "export TOKEN=***" && git push origin main'),
    ('h.set("password", ab\\S)', 'h.set("password", ***)'),         # phần B: giá trị trần có `\\`
    # L1 (lượt soát cuối 17/12): nháy thường ngay sau `token=` hay `password: ` cũng là nháy đóng khi theo sau là
    # khoảng trắng hay mã: lệnh kế tiếp còn thấy
    ("grep -rn 'token=' src && git push origin main", "grep -rn 'token=' src && git push origin main"),
    ('grep -rn "password: " src | head; git push', 'grep -rn "password: ***" src | head; git push'),
    ("git log --grep='secret=' && git push", "git log --grep='secret=' && git push"),
    ("grep -c 'Authorization: ' a.log; rm -rf build", "grep -c 'Authorization: ***' a.log; rm -rf build"),
    ("grep -rn 'token=' src; rm -rf build; echo 'done'", "grep -rn 'token=' src; rm -rf build; echo 'done'"),
    # ... và không ghép với nháy mở của giá trị kế tiếp, nên mật khẩu ngắn sau đó vẫn được luật của nó che
    ('grep -rn "token=" src; mysql -p"Zq7xW" db', 'grep -rn "token=" src; mysql -p*** db'),
    ('grep -c "API_KEY=" .env; curl -u "me:Zq7xW" http://h', 'grep -c "API_KEY=" .env; curl -u *** http://h'),
    ('echo "password: "; docker login -p "Zq7xW pw" r', 'echo "password: ***"; docker login -p *** r'),
    ('bash -c "grep -rn \\"token=\\" src && git push origin main"',
     'bash -c "grep -rn \\"token=\\" src && git push origin main"'),
    # LE-1 (soát mã 19/12): nháy đóng có `\\` trước không rơi xuống dạng giá trị trần: lệnh kế tiếp còn nguyên
    ('bash -c "echo \\"token=\\";gh pr merge 5"', 'bash -c "echo \\"token=\\";gh pr merge 5"'),
    ('bash -c "grep -c \\"token=\\";git push origin main"', 'bash -c "grep -c \\"token=\\";git push origin main"'),
    # LE-2: nháy đóng rồi `;TÊN=` sát nháy mở của giá trị kế tiếp: vẫn là nháy đóng, và giá trị đó bị che
    ('echo "token=";password="Zq7xW" run', 'echo "token=";password=*** run'),
    ("grep -q 'API_KEY=';PGPASSWORD='Zq7xW' psql", "grep -q 'API_KEY=';PGPASSWORD=*** psql"),
])
def test_a_closing_quote_never_hides_the_next_command(command, masked):
    assert ledger.mask_assignments(command) == masked


@pytest.mark.parametrize("command,tail", [
    ('grep -rn "token=" src; mysql -p"Zq7xW" db', " db"),
    ('grep -c "API_KEY=" .env; curl -u "me:Zq7xW" http://h', " http://h"),
    ('echo "password: "; docker login -p "Zq7xW pw" r', " r"),
    ("grep -rn 'token=' src && git push origin main", " && git push origin main"),
    ('bash -c "echo \\"token=\\"; docker login -p Zq7xW r"', ' r"'),                    # LE-1
    ('bash -c "curl \\"$U?token=\\"|docker login -p Zq7xW r"', ' r"'),
    ('echo "token=";password="Zq7xW" run', " run"),                                     # LE-2
    ("grep -q 'API_KEY=';PGPASSWORD='Zq7xW' psql", " psql"),
    ("echo \"Password: \";echo 'session=';password='Zq7xW x' run && gh pr merge 5", " run && gh pr merge 5"),
])
def test_a_search_for_a_credential_name_never_shows_the_next_password(where, command, tail):
    """L1 trên đĩa và qua MCP. Trước đây nháy đóng của chuỗi tìm kiếm ghép với nháy mở của mật khẩu kế tiếp: phần ở
    giữa bị che, còn mật khẩu ngắn hiện nguyên văn."""
    for out in shown(where, command):
        assert "Zq7xW" not in out and out.endswith(tail), out


@pytest.mark.parametrize("command", ["token=' S3cretV'", "mysql -p ' S3cret'", "PASS=';abc def'", 'PASS=";x=" y'])
def test_known_cost_a_short_quoted_value_that_starts_like_code_is_shown(command):
    """Cái giá đã nhận của L1 (người soát ghi ngày 17/12): một giá trị ngắn trong nháy mở đầu bằng khoảng trắng, hay
    bằng một trong `;&|),]}` rồi chỉ có ký tự mã tới khoảng trắng, không còn được coi là giá trị. Vòng sửa 5 đã nhận cùng
    cái giá này cho nháy ghép và nháy ba; LE-2 thêm dạng dãy mã hết ở `=` ngay trước dấu nháy. Test ghim hành vi để ai
    đổi luật thấy nó đổi, không phải để giữ nó."""
    assert ledger.mask_assignments(command) == command


def test_a_long_secret_after_a_quote_that_looks_closing_is_still_masked():
    """Luật chung không phụ thuộc dấu nháy: bí mật ≥ 20 ký tự có cả chữ lẫn số vẫn bị che ở dạng trên."""
    assert ledger.mask_assignments(f"token=' {S20}' && ls") == "token=' ***' && ls"


@pytest.mark.parametrize("secret", [";kQ2#mW7pL!xR", "&kQ2mW7pLxRv", ")kQ2#mW7pL!xR"])
@pytest.mark.parametrize("form", ["DB_PASS=" + SQ + "{s}" + SQ, "DB_PASS=" + DQ + "{s}" + DQ, "DB_PASS='''{s}'''",
                                  "DB_PASS=f'{{p}}''{s}'", "DB_PASS='{{p}}''{s}'"])
def test_a_secret_that_starts_with_punctuation_is_not_code(form, secret):
    """Nháy theo sau là dấu câu chỉ là nháy đóng khi phần tới khoảng trắng giống mã (`';ls x`)."""
    command = "ssh h 'export " + form.format(s=secret) + " && ./run'"
    assert ledger.mask_assignments(command) == "ssh h 'export DB_PASS=*** && ./run'"


@pytest.mark.parametrize("command", [
    'requests.get(u,token=f"{a}",headers={"Authorization": "token Hq7Zr2Lk9Wx4"})',
    'connect(token=f"{a}",password = "Hq7Zr2Lk9Wx4")',
    'connect(token="a"\'b\',password= "Hq7Zr2Lk9Wx4")',
    """curl -H 'Authorization: Token token=f"a"'Hq7Zr2Lk9Wx4'' x"""])       # luật `:` sau luật `=` giữ dấu dính liền
def test_glued_text_never_swallows_the_next_name(command):
    """Phần dính liền sau một chuỗi có tiền tố bị che tới khoảng trắng, nhưng chỉ sau khi mọi luật có tên đã chạy: nếu
    không, tên của giá trị kế tiếp mất và giá trị đó lộ."""
    assert "Hq7Zr2Lk9Wx4" not in ledger.mask_assignments(command)


@pytest.mark.parametrize("unit", [
    "token='\\''x ", "token='\"'\"'x ", 'token="""x ', "token=b'''x ", "token=''", "token=f'a''b", '"auth": f\\"x ',
    '"auth", b\'\\\'\'x ', "token=''';", "-u '\\''a:", "token=\"\"'a=", "'\\''", "'\"'\"'", '"""', "f'",
    # L1: nháy thường theo sau là khoảng trắng hay mã (nhánh mới của hai dạng nháy thường)
    "token=' ", 'token=" ', 'token=\\" ', "token=';a ", 'token=";a', '"token=" ', "'token=' x ", 'password: " ',
    "-p ' ", '--token " ', 'bearer " ', "config token ' ", "'token',' ", "token=';", "' ", '";'])
def test_round5_forms_stay_linear(unit):
    import time
    for text in ((unit * 32000)[:ledger.INPUT_MAX], ("token=" + unit * 32000)[:ledger.INPUT_MAX]):
        best = 1.0
        for _ in range(3):
            t = time.monotonic()
            ledger._clean_summary(text)
            best = min(best, time.monotonic() - t)
        assert best < 0.1


def _tool_line(names):
    return json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": n} for n in names]}},
                      ensure_ascii=False) + "\n"


def test_the_deadline_holds_after_the_byte_budget_ran_out(where):
    """Vòng sửa 5 (phán quyết C): tệp cuối bị ngân sách byte cắt vẫn được xem hạn giờ khi đọc; lý do đầu tiên giữ."""
    import time
    cwd, projects, folder = where
    line = _tool_line(["\x7f" * 110])
    (folder / f"{SID}.jsonl").write_text("{}\n")
    (sub(folder) / "agent-1.jsonl").write_text(line * 40_000)
    start = time.monotonic()
    out = ledger.build("wf-1", cwd, [SID], projects=projects, deadline=start + 0.3,
                       total_bytes=len(line.encode()) * 39_000)
    took = time.monotonic() - start
    assert took < 1.3 and out["budget"] == "bytes" and out["sessions"][1]["state"] == "truncated", took
    assert 0 < sum(out["counts"].values()) < 39_000         # dừng giữa tệp vì hạn giờ, không phải vì hết dòng


@pytest.mark.parametrize("per_line", [1000, 99])
def test_the_deadline_is_checked_between_blocks(where, per_line):
    """Vòng sửa 5 (phán quyết C): nhiều khối tool_use mỗi dòng: hạn giờ được xem mỗi 100 khối, đếm qua các dòng (99 khối
    mỗi dòng cũng vậy), không chỉ mỗi 1.000 dòng."""
    import time
    cwd, projects, folder = where
    (folder / f"{SID}.jsonl").write_text(_tool_line(["\x7f" * 110] * per_line) * (40_000 // per_line))
    start = time.monotonic()
    out = ledger.build("wf-1", cwd, [SID], projects=projects, deadline=start + 0.3)
    took = time.monotonic() - start
    assert took < 1.3 and out["budget"] == "time" and out["sessions"][0]["state"] == "truncated", took
    assert 0 < sum(out["counts"].values()) < 39_000


def test_late_keeps_the_first_reason():
    book = ledger._Book(0.0, 10)
    book.budget = "bytes"
    assert book.late() is True and book.budget == "bytes"
    book = ledger._Book(0.0, 10)
    assert book.late() is True and book.budget == "time"
    assert ledger._Book(None, 10).late() is False


@pytest.mark.parametrize("part,masked", [
    ("Kq7Zr2Lk", True), ("Kq7Zr2Lk9W", True), ("Kq7Zr2Lk9Wx", True),           # 8, 10, 11 ký tự, đủ ba loại
    ("Kq7Zr2L", False),                                                        # 7 ký tự: dưới PIECE_MIN
    ("KQ7ZR2LK", False), ("RELEASE2026", False),                               # không có chữ thường: còn thấy
    ("kq7zr2lk", False), ("KqzZrxLkWx", False)])                               # không chữ hoa; không số
def test_base64_part_rule_is_pinned(part, masked):
    """Vòng sửa 5 (phán quyết E): một phần `/` dài ≥ 8 có đủ chữ hoa, chữ thường và số làm cả dãy bị che; thiếu một
    loại, hay ngắn hơn 8, thì là đường dẫn."""
    text = f"ls builds/out/{part}/v2/logs"
    assert ledger.mask_assignments(text) == ("ls ***" if masked else text)


def test_evidence_docstring_says_which_summaries_are_bare():
    """Vòng sửa 5 (phán quyết D): che mới nhất trước, nên các mục cũ nhất mang tên công cụ; "bytes" cũng có thể đi cùng
    việc ngừng che."""
    from agent_bridge import gateway
    doc = " ".join(gateway.get_execution_evidence.__doc__.split())
    assert "the oldest summaries are only the tool name" in doc and "last summaries" not in doc
    assert '"bytes"' in doc and "masking may also have stopped" in doc


# ---------------------------------------------------------------- gỡ hook (spec 18.2)

def test_a_ledger_stored_with_the_hook_flag_loads_without_it(where):
    """Sổ ghi trước ngày gỡ hook còn `hook_denied` trên mỗi mục: vẫn đọc được, và cờ không còn ở bản đọc lẫn qua MCP.
    Tệp trên đĩa không bị viết lại."""
    from agent_bridge import gateway
    old = {"source": ledger.SOURCE, "budget": None, "counts": {"Bash": 2},
           "sessions": [{"session_id": SID, "state": "ok"}],
           "entries": [{"ts": "2026-12-16T07:20:00.000Z", "session_id": SID, "tool": "Bash",
                        "summary": "gh pr create", "error": True, "hook_denied": True},
                       {"ts": None, "session_id": SID, "tool": "Bash", "summary": "git status", "error": False,
                        "hook_denied": False},
                       "not an entry"]}
    path = ledger.write("wf-1", old)
    before = path.read_bytes()
    back = ledger.read("wf-1")
    assert back is not None and back["entries"][2] == "not an entry"
    assert [set(e) for e in back["entries"][:2]] == [ENTRY_KEYS, ENTRY_KEYS]
    assert [(e["summary"], e["error"]) for e in back["entries"][:2]] == [("gh pr create", True), ("git status", False)]
    assert gateway._clean(gateway._commands("wf-1", {}))["commands"] == [
        {"ts": "2026-12-16T07:20:00.000Z", "session": 1, "tool": "Bash", "summary": "gh pr create", "error": True},
        {"ts": None, "session": 1, "tool": "Bash", "summary": "git status", "error": False}]
    assert path.read_bytes() == before and b"hook_denied" in before
