"""Sổ lệnh (Task 15, spec 17.4): rút các lần gọi công cụ từ bản ghi phiên của người làm, che bí mật trước khi ghi.

Mọi bản ghi phiên ở đây là tệp giả, cùng dạng với bản ghi thật của Claude Code (đọc tên trường từ run
`wf-20261216-071532-ca60`): dòng `assistant` mang `message.content[]` có `tool_use` (`id`, `name`, `input`, `caller`),
dòng `user` mang `tool_result` (`tool_use_id`, `is_error` có thể vắng, `content` là chuỗi), dòng `api-request-blob`
chép lại các khối đó cho lời gọi API sau và không được đếm lần nữa. Lần bị hook chặn: `is_error` true, `content` là
"PreToolUse:Bash hook error: [<lệnh hook>]: Blocked by the agent bridge: …"."""
import json
import os
import stat
from pathlib import Path

import pytest

from agent_bridge import ledger

SID = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
SID2 = "11111111-2222-3333-4444-555555555555"
DENIAL = ("PreToolUse:Bash hook error: [python3 /home/u/.local/lib/deny_remote_writes.py]: Blocked by the agent "
          "bridge: gh pr create is not allowed in this session. This run must not push or write to GitHub.")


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
    got = [(e["tool"], e["summary"], e["error"], e["hook_denied"]) for e in out["entries"]]
    assert got == [("Bash", "git status", False, False), ("Read", "/w/a.py", False, False),
                   ("Write", "/w/b.py", False, False), ("Edit", "/w/c.py", True, False),
                   ("NotebookEdit", "/w/n.ipynb", False, False), ("WebFetch", "https://example.com/p", False, False),
                   ("WebSearch", "cobra flags", False, False), ("Grep", "def x src", False, False),
                   ("Glob", "**/*.py", False, False), ("TodoWrite", "TodoWrite", False, False)]
    assert out["entries"][1]["ts"] == "2026-12-16T07:21:00.000Z"
    assert all(e["session_id"] == SID for e in out["entries"])
    assert out["counts"] == {"Bash": 1, "Read": 1, "Write": 1, "Edit": 1, "NotebookEdit": 1, "WebFetch": 1,
                             "WebSearch": 1, "Grep": 1, "Glob": 1, "TodoWrite": 1}
    assert "secret body" not in json.dumps(out) and "private plan" not in json.dumps(out)


def test_hook_denial_is_marked(where):
    cwd, projects, folder = where
    put(folder, SID, [use("t1", "Bash", {"command": "gh pr create"}), res("t1", DENIAL, is_error=True),
                      # chữ của dấu trong một kết quả lỗi thường (chạy test của hook) không phải lần bị chặn
                      use("t2", "Bash", {"command": "pytest"}),
                      res("t2", "Exit code 1\nE  Blocked by the agent bridge: x", is_error=True),
                      # dấu trong kết quả không lỗi: không bị chặn
                      use("t3", "Bash", {"command": "cat hook.py"}), res("t3", DENIAL, is_error=False),
                      # nội dung dạng danh sách khối chữ
                      use("t4", "Bash", {"command": "git push"}),
                      res("t4", [{"type": "text", "text": DENIAL}], is_error=True),
                      # không có kết quả: không lỗi, không bị chặn
                      use("t5", "Bash", {"command": "sleep 1"})])
    e = ledger.build("wf-1", cwd, [SID], projects=projects)["entries"]
    assert [(x["error"], x["hook_denied"]) for x in e] == [(True, True), (True, False), (False, False),
                                                          (True, True), (False, False)]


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
