"""Luật chuyển bước của workflow: tất định, có trần vòng, không tin riêng lời agent."""
import importlib.util
import sys
import types
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "deploy/box/workflows/review_loop.py"


@pytest.fixture
def wf(tmp_path, monkeypatch):
    stub = types.ModuleType("cao_workflow")
    stub.emit_output = stub.get_inputs = stub.step = lambda *a, **k: None
    monkeypatch.setitem(sys.modules, "cao_workflow", stub)
    spec = importlib.util.spec_from_file_location("review_loop", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "RESULTS", tmp_path)
    monkeypatch.setenv("CAO_WORKFLOW_RUN_ID", "t1")
    return m


def run(wf, monkeypatch, reviews, *, check_exit=0, max_rounds=5, commits=True, late_commit=False):
    """Chạy main() với reviewer trả lần lượt `reviews` (phần tử đầu là review kế hoạch)."""
    calls, out, replies = [], {}, iter(reviews)

    def step(provider, agent, prompt, **kw):
        calls.append({"provider": provider, "agent": agent, "prompt": prompt, **kw})
        text = next(replies) if provider == "codex" else f"EXECUTOR-REPORT-{kw['step_id']}"
        return types.SimpleNamespace(output=text)

    monkeypatch.setattr(wf, "step", step)
    monkeypatch.setattr(wf, "get_inputs", lambda: {"objective": "O", "criteria": "C", "check_cmd": "check",
                                                    "max_rounds": max_rounds, "step_timeout": 5})
    cmds = []

    def sh(cmd, timeout=300, env=None):  # HEAD đổi sau mỗi lần executor làm, trừ khi commits=False
        cmds.append(cmd)
        n = sum(c["provider"] == "claude_code" for c in calls) if commits else 0
        late = sum(c["provider"] == "codex" for c in calls) if late_commit else ""  # HEAD đổi cả sau mỗi lần soát
        return {"exit_code": check_exit if cmd[-1] == "check" else 0, "output": f"head{n}{late}\n"}

    monkeypatch.setattr(wf, "sh", sh)
    out["_cmds"] = cmds
    monkeypatch.setattr(wf, "emit_output", out.update)
    wf.main()
    return out, calls


def test_verdict_takes_last_exact_line(wf):
    assert wf.verdict("VERDICT: APPROVE\nmore\n  VERDICT: REQUEST_CHANGES  ") == "REQUEST_CHANGES"
    assert wf.verdict("• VERDICT: APPROVE") == "APPROVE"
    assert wf.verdict("end with VERDICT: APPROVE or VERDICT: REQUEST_CHANGES.") is None  # nhắc lại đề bài không tính
    assert wf.verdict("looks good to me") is None and wf.verdict("") is None


def test_approve_in_round_two(wf, monkeypatch):
    out, calls = run(wf, monkeypatch, ["VERDICT: APPROVE", "bug\nVERDICT: REQUEST_CHANGES", "VERDICT: APPROVE"])
    assert (out["status"], out["rounds_used"]) == ("approved", 2)
    assert [c["step_id"] for c in calls] == ["propose", "review-proposal", "implement-1", "review-1", "implement-2", "review-2"]
    assert "bug" in calls[4]["prompt"]                       # executor nhận đúng phát hiện của reviewer
    assert (wf.RESULTS / "t1.json").exists()


def test_round_one_review_never_sees_executor_report(wf, monkeypatch):
    _, calls = run(wf, monkeypatch, ["VERDICT: APPROVE", "VERDICT: APPROVE"])
    assert "EXECUTOR-REPORT" not in calls[3]["prompt"]       # reviewer vòng 1 chỉ có repo, không có lời kể


def test_stops_at_max_rounds_and_clamps_to_five(wf, monkeypatch):
    out, calls = run(wf, monkeypatch, ["VERDICT: APPROVE"] + ["VERDICT: REQUEST_CHANGES"] * 9, max_rounds=99)
    assert (out["status"], out["rounds_used"], out["max_rounds"]) == ("escalated:max_rounds", 5, 5)
    assert sum(c["provider"] == "claude_code" for c in calls) == 6  # 1 kế hoạch + 5 lần làm, không hơn


def test_missing_verdict_escalates(wf, monkeypatch):
    out, _ = run(wf, monkeypatch, ["VERDICT: APPROVE", "I think it is fine."])
    assert out["status"] == "escalated:no_verdict"


def test_agreement_is_not_enough_when_check_fails(wf, monkeypatch):
    out, _ = run(wf, monkeypatch, ["VERDICT: APPROVE", "VERDICT: APPROVE"], check_exit=1)
    assert out["status"] == "escalated:check_failed"


def test_implement_steps_never_rerun_silently(wf, monkeypatch):
    _, calls = run(wf, monkeypatch, ["VERDICT: APPROVE", "VERDICT: APPROVE"])
    assert {c["step_id"]: c["recovery"] for c in calls}["implement-1"] == "manual"


def test_no_new_commit_and_still_rejected_escalates_early(wf, monkeypatch):
    out, calls = run(wf, monkeypatch, ["VERDICT: APPROVE"] + ["VERDICT: REQUEST_CHANGES"] * 5, commits=False)
    assert (out["status"], out["rounds_used"]) == ("escalated:stalled", 2)  # reviewer đã xem lời phản bác một lần
    assert [c["step_id"] for c in calls][-1] == "review-2"



def test_commit_after_the_last_review_is_not_approved(wf, monkeypatch):
    out, _ = run(wf, monkeypatch, ["VERDICT: APPROVE", "VERDICT: APPROVE"], late_commit=True)
    assert out["status"] == "escalated:head_moved"


def test_every_command_on_the_repo_is_confined(wf, monkeypatch):
    """Kịch bản chạy ngoài Landlock: không lệnh nào của nó được chạm repo bằng quyền của chính nó."""
    out, _ = run(wf, monkeypatch, ["VERDICT: APPROVE", "VERDICT: APPROVE"])
    for cmd in out["_cmds"]:
        assert isinstance(cmd, list)                                    # không bao giờ shell=True
        if cmd[-1] == "check":                                          # lệnh kiểm: quyền của executor
            assert cmd[0] == "/opt/box/landlock.py" and "--no-unix" in cmd and cmd[cmd.index("--connect") + 1] == "8118"
            assert [cmd[i + 1] for i, a in enumerate(cmd) if a == "--rw"] == ["/dev", "/tmp", wf.os.getcwd()]
            assert not [a for a in cmd if "secrets" in a or ".codex" in a or ".claude" in a]   # không token, không phiên
        else:                                                           # git: bản chỉ đọc
            assert cmd[:3] == ["/opt/box/confined/git", "--no-optional-locks", "--no-replace-objects"]
    assert sum(c[-1] == "check" for c in out["_cmds"]) == 1
