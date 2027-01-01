"""Một lượt hỏi kỹ thuật trong luồng `host` (AB-QA2A): kịch bản `review_loop` thật nói với cổng `hostexec.serve` thật qua
socket unix, trên repo git tạm; mỗi bước của người làm là một phiên thật của việc `claude` (pty, nhóm tiến trình, khoá
chuỗi, quét cgroup). Giả: `step` của CAO, chữ của hai agent, chương trình `claude` (một tệp sh) và cây cgroup."""
import errno
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_bridge import advisory, finalize, gateway, hostexec, options, runs, telegram
from agent_bridge import checkpoint as cp
from agent_bridge import question_router as qr
from test_hostexec import GOOD, REPO, RUN, T0, TID, _fake_cgroup, _list, commit, entry_patch, gate, git, read_frames  # noqa: F401
from test_review_loop import wf  # noqa: F401

Q = "Should the parser keep a heap or a sorted list for the pending rows?"
ASKED = f"Committed the first half.\n\nTECH_QUESTION: {Q}"
TIP = "Use a heap. VERDICT: APPROVE"                             # chữ giống phán quyết chỉ là chữ
ADVISED = f"I looked at the copy.\n\nADVICE: {TIP}\n\nVERDICT: APPROVE"
YES, NO = "Fine.\nVERDICT: APPROVE", "Broken.\nVERDICT: REQUEST_CHANGES"
UNIT = "agent-bridge-exec@3-1234-1000.service"


def work(name: str) -> str:
    return f"echo {name} > {name}.py && git add -A && git commit -qm {name}"


@pytest.fixture
def host(gate, monkeypatch):                                     # noqa: F811
    """Cổng sẵn sàng chạy phiên thật: `claude` giả chạy tệp `turn.sh`; cgroup giả chỉ có chính cổng."""
    turn = gate.tmp / "turn.sh"
    fake = gate.tmp / "versions" / "2.1.332"
    fake.parent.mkdir()
    fake.write_text(f"#!/bin/sh\npwd >> {gate.tmp}/pwd\n. {turn}\n")
    fake.chmod(0o755)
    monkeypatch.setattr(hostexec, "CLAUDE", fake)
    prompts = gate.state / "home" / ".aws" / "cli-agent-orchestrator" / "tmp"
    prompts.mkdir(parents=True)
    (prompts / f"{TID}.prompt").write_text("You are the executor.\n")
    cg = _fake_cgroup(gate.tmp, monkeypatch, UNIT)
    _list(cg / "cgroup.procs", hostexec.os.getpid())
    gate.book(inputs={"advice": "true"})
    chain = hostexec.PRIVATE / f"{RUN}.d"

    def session(step: str, sh: str = "true") -> dict:
        turn.write_text(sh + "\n")
        a, b = socket.socketpair()                               # giữ mở tới khi phiên tự thoát, như client thật
        t = threading.Thread(target=hostexec.serve, args=(b,), kwargs={"now": lambda: T0}, daemon=True)
        t.start()
        a.settimeout(30)
        a.sendall(json.dumps({"v": 1, "job": "claude", "run_id": RUN, "step": step, "terminal": TID, "argv": GOOD,
                              "rows": 50, "cols": 220, "term": None}).encode() + b"\n")
        data = b""
        while chunk := a.recv(65536):
            data += chunk
        a.close()
        t.join(30)
        frames = read_frames(data)
        errors = [x.decode() for k, x in frames if k == b"E"]
        assert errors or frames[-1] == (b"X", b"\0\0\0\0"), frames       # lệnh của phiên chạy trọn, mã thoát 0
        return {"ok": not errors, "error": errors[0] if errors else None}

    def job(name: str, step: str = "implement-1", **kw) -> dict:
        return gate.ask({"v": 1, "job": name, "run_id": RUN, "step": step, **kw})

    return SimpleNamespace(
        gate=gate, turn=turn, session=session, job=job, chain=chain, entry=lambda: runs.book_read(gateway.BOOK, RUN),
        monkeypatch=monkeypatch, questions=lambda: qr.load(chain, RUN).doc, steps=lambda: cp.load(chain, RUN).doc)


def peek_header(conn: socket.socket) -> bytes:
    """Nhìn mà không lấy dòng header. Một lần MSG_PEEK chỉ thấy phần đã tới, có thể là nửa dòng. Hết hạn thì trả
    phần đang có: peek không bao giờ báo EOF khi dữ liệu còn nằm trong hàng."""
    deadline = time.monotonic() + 5
    while True:
        head = conn.recv(65536, socket.MSG_PEEK)
        if b"\n" in head or not head or time.monotonic() > deadline:
            return head
        time.sleep(0.001)


def test_the_fixture_peek_waits_for_the_whole_header_line():
    a, b = socket.socketpair()
    with a, b:
        a.sendall(b'{"job": "fin')
        rest = threading.Timer(0.05, a.sendall, (b'ish"}\n',))
        rest.start()
        try:
            assert json.loads(peek_header(b).split(b"\n")[0]) == {"job": "finish"}
        finally:
            rest.join()


@pytest.fixture
def flow(host, wf, monkeypatch):                                 # noqa: F811
    """Chạy cả run. `says`: {bước: câu trả lời}; `does`: {bước: lệnh sh của phiên đó, hay hàm chạy trong bước người soát}."""
    d = Path(tempfile.mkdtemp(prefix="abq"))
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(d / "s"))
    srv.listen(8)
    headers, threads = [], []

    def serve(conn):
        head = peek_header(conn)
        headers.append(json.loads(head.split(b"\n")[0]))
        hostexec.serve(conn, now=lambda: T0)

    def accept():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            threads.append(threading.Thread(target=serve, args=(conn,), daemon=True))
            threads[-1].start()
    threading.Thread(target=accept, daemon=True).start()
    monkeypatch.setattr(wf, "GATE_SOCK", str(d / "s"))
    monkeypatch.setenv("CAO_WORKFLOW_RUN_ID", RUN)

    def run(says: dict, does: dict | None = None, *, rounds: int = 2, advice: str = "true") -> SimpleNamespace:
        does, calls, out = does or {}, [], {}
        host.gate.book(inputs={"advice": advice, "max_rounds": rounds})

        def step(provider, agent, prompt, **kw):
            sid = kw["step_id"]
            calls.append({"id": sid, "agent": agent, "prompt": prompt, **kw})
            if provider == "claude_code":
                r = host.session(sid, does.get(sid, "true"))
                if not r["ok"]:
                    raise wf.ShimHTTPError(500, r["error"])
            elif sid in does:
                does[sid]()
            return SimpleNamespace(output=says.get(sid, "done" if provider == "claude_code" else YES))
        monkeypatch.setattr(wf, "step", step)
        monkeypatch.setattr(wf, "emit_output", out.update)
        monkeypatch.setattr(wf, "get_inputs", lambda: {
            "objective": "O", "criteria": "C", "mode": "host", "repos": json.dumps({REPO: host.gate.base}),
            "primary": REPO, "deliver": "branch", "checks": json.dumps({REPO: ["true", 60]}), "max_rounds": rounds,
            "step_timeout": 5, "reviewer_model": "gpt-6-astra", "reviewer_effort": "high",
            **({"advice": advice} if advice else {})})
        wf.main()
        return SimpleNamespace(out=out, ids=[c["id"] for c in calls], by={c["id"]: c for c in calls},
                               jobs=[h["job"] for h in headers if h["job"] != "claude"])
    yield run
    srv.close()
    for t in threads:
        t.join(10)
    shutil.rmtree(d, ignore_errors=True)


# --- cả luồng -------------------------------------------------------------------------------------------------------

def test_a_technical_question_is_answered_and_the_same_worktree_continues(flow, host):
    seen = {}

    def while_advising():
        seen["copy"] = (host.gate.review / REPO / "half.py").read_text()
        seen["asked"] = host.questions()["requests"][0]["status"]
        with finalize.chain_lock(RUN, 5) as got:     # phiên hỏi đã dừng: không ai giữ chuỗi (cổng trả lời rồi mới nhả)
            seen["free"] = got
    r = flow({"implement-1": ASKED, "advice-1": ADVISED, "implement-2": "SECOND-REPORT"},
             {"implement-1": work("half"), "advice-1": while_advising, "implement-2": work("rest")})
    assert r.ids == ["propose", "review-proposal", "implement-1", "advice-1", "implement-2", "review-2"]
    assert r.jobs == ["snapshot", "ask", "advise", "snapshot", "check", "finish"]
    assert seen == {"copy": "half\n", "asked": "waiting", "free": True}
    # lượt soát cuối và lệnh kiểm vẫn quyết định, trên đúng đầu nhánh có cả hai commit
    head = git(host.gate.wt, "rev-parse", "HEAD")
    assert r.out["status"] == "approved" and r.out["review_verdict"] == "APPROVE" and r.out["rounds_used"] == 1
    assert [e["step"] for e in r.out["log"]] == ["review-proposal", "review-2"]
    assert r.out["log"][-1]["heads"][REPO] == head == r.out["repos"][REPO]["check"]["head_after"]
    assert git(host.gate.wt, "log", "--format=%s", "-3").split("\n") == ["rest", "half", "agent work"]
    assert set((host.gate.tmp / "pwd").read_text().split()) == {str(host.gate.wt)}      # mọi phiên cùng một worktree
    # hai bước của người soát: cùng hồ sơ và model đã duyệt
    assert {(r.by[s]["agent"], r.by[s]["model"]) for s in ("advice-1", "review-2")} == {("codex_reviewer_high", "gpt-6-astra")}
    assert Q in r.by["advice-1"]["prompt"] and f"Advice: {TIP}" in r.by["implement-2"]["prompt"]
    assert "SECOND-REPORT" not in r.by["review-2"]["prompt"]     # lượt soát code đầu tiên vẫn không đọc báo cáo
    assert ["TECH_QUESTION" in r.by[s]["prompt"] for s in ("propose", "implement-1", "implement-2")] == [False, True, False]
    # sổ: agent trả lời, không ai duyệt gì, và mỗi bước xong đúng một lần
    (q,) = host.questions()["requests"]
    assert q["answer"]["author"] == {"type": "agent", "role": "reviewer", "source": "exec-gate"}
    assert (q["kind"], q["answer"]["text"], q["answer"]["authorization"], q["consumed"]["authorization"]) == (
        "AGENT_ADVICE", TIP, None, None)
    doc = host.steps()
    assert [(a["step"], a["status"], a["approval"]) for a in doc["attempts"]] == [
        ("advice-1", "completed", None), ("implement-2", "completed", None)] and doc["generation"] == 1
    asked, answered = r.out["advice"]["receipts"]
    assert answered["reply_to"] == asked["message_id"] and asked["cursor"] < answered["cursor"]
    assert {asked[k] for k in ("chain", "run_id")} == {RUN} and asked["attempt_id"].startswith("implement-1-")
    assert (r.out["advice"]["state"], r.out["advice"]["answer"]) == ("answered", TIP)


def test_advice_never_replaces_the_final_review(flow):
    r = flow({"implement-1": ASKED, "advice-1": ADVISED, "review-2": NO},
             {"implement-1": work("half"), "implement-2": work("rest")})
    assert (r.out["status"], r.out["review_verdict"]) == ("escalated:max_rounds", "REQUEST_CHANGES")


def test_a_second_question_is_plain_text_and_the_review_goes_on(flow, host):
    r = flow({"implement-1": ASKED, "advice-1": ADVISED, "implement-2": ASKED, "review-2": NO},
             {"implement-1": work("half"), "implement-2": work("rest"), "implement-3": work("fix")}, rounds=3)
    assert r.ids[2:] == ["implement-1", "advice-1", "implement-2", "review-2", "implement-3", "review-3"]
    assert r.out["status"] == "approved" and r.jobs.count("ask") == 1
    assert "Broken." in r.by["implement-3"]["prompt"] and "Advice:" not in r.by["implement-3"]["prompt"]


def test_a_question_after_a_review_keeps_its_findings(flow):
    r = flow({"review-1": NO, "implement-2": ASKED, "advice-2": ADVISED},
             {"implement-1": work("one"), "implement-2": work("half"), "implement-3": work("rest")}, rounds=3)
    assert r.ids[2:] == ["implement-1", "review-1", "implement-2", "advice-2", "implement-3", "review-3"]
    p = r.by["implement-3"]["prompt"]
    assert "Broken." in p and f"Advice: {TIP}" in p and r.out["status"] == "approved"


def test_without_advice_nothing_changes(flow, host):
    r = flow({"implement-1": ASKED}, {"implement-1": work("half")}, advice="")
    assert r.ids == ["propose", "review-proposal", "implement-1", "review-1"] and r.out["status"] == "approved"
    assert r.jobs == ["snapshot", "snapshot", "check", "finish"] and "advice" not in r.out
    assert not any("TECH_QUESTION" in c["prompt"] for c in r.by.values())
    assert not list(host.chain.glob("settled-*")) and not (host.chain / RUN).exists()
    assert not any("settled" in x for x in host.gate.log_lines())
    assert host.job("ask", question=Q)["error"].endswith(("(not_enabled)", "is not running"))


def test_the_last_round_may_not_ask(flow, host):
    r = flow({"implement-1": ASKED}, {"implement-1": work("half")}, rounds=1)
    assert r.ids[-1] == "review-1" and "TECH_QUESTION" not in r.by["implement-1"]["prompt"] and r.out["advice"] is None


# --- chủ sở hữu -----------------------------------------------------------------------------------------------------

def test_an_owner_question_stops_the_run_and_no_agent_answers(flow, host):
    r = flow({"implement-1": "Half.\n\nTECH_QUESTION: May I deploy this to production now?"}, {"implement-1": work("half")})
    assert (r.out["status"], r.out["question"], r.out["asked_at_step"]) == (
        "escalated:needs_input", "May I deploy this to production now?", "implement-1")
    assert r.ids[-1] == "implement-1" and r.jobs == ["snapshot", "ask", "finish"]
    (q,) = host.questions()["requests"]
    assert (q["kind"], q["status"], q["answer"]) == ("OWNER_INPUT", "waiting", None)
    assert not (host.chain / RUN / "ledger.json").exists() and r.out["kept_worktrees"] is True


@pytest.mark.parametrize("text, status", [
    ("NEEDS_INPUT: Which name?", "escalated:needs_input"),
    (f"NEEDS_INPUT: Which name?\n\nTECH_QUESTION: {Q}", "escalated:needs_input"),
    (f"POLICY_CONFLICT: Criterion 2 needs a push.\n\nTECH_QUESTION: {Q}", "escalated:policy_conflict")])
def test_the_operators_markers_always_win(flow, host, text, status):
    r = flow({"implement-1": text}, {"implement-1": work("half")})
    seen = (r.out["status"], r.jobs, r.out.get("finish_error"))              # lần hỏng sau còn có bằng chứng
    assert r.out["status"] == status and r.jobs == ["snapshot", "finish"] and r.ids[-1] == "implement-1", seen
    assert not (host.chain / RUN).exists() and r.out["advice"] is None


# --- không chứng minh được thì dừng ---------------------------------------------------------------------------------

def parked(r, code: str) -> None:
    assert r.out["status"] == "escalated:advice_parked" and r.out["advice"]["state"] == "parked"
    assert code in r.out["advice"]["error"], r.out["advice"]["error"]
    assert "implement-2" not in r.ids and "check" not in r.jobs and r.out["kept_worktrees"] is True


@pytest.mark.parametrize("why", ["not-the-gate", "self-cgroup-unreadable", "foreign-cgroup", "group-alive"])
def test_a_skipped_or_unproven_sweep_is_never_a_settled_turn(flow, host, monkeypatch, why):
    """Điểm chặn 2 của người soát: `_sweep_cgroup` trả về mà không quét thì không phải bằng chứng."""
    if why == "not-the-gate":
        monkeypatch.setattr(hostexec, "_GATE", False)
    elif why == "self-cgroup-unreadable":
        monkeypatch.setattr(hostexec, "SELF_CGROUP", host.gate.tmp / "missing")
    elif why == "foreign-cgroup":
        hostexec.SELF_CGROUP.write_text("0::/user.slice/vte-spawn-1.scope\n")
    else:
        monkeypatch.setattr(hostexec, "GROUP_WAIT", 0.1)
        real = hostexec._signal_group
        monkeypatch.setattr(hostexec, "_signal_group", lambda pid, sig: True if sig == 0 else real(pid, sig))
        monkeypatch.setattr(hostexec, "KILL_GRACE", 0.2)
    r = flow({}, {})
    assert r.ids == ["propose"] and not list(host.chain.glob("settled-*"))      # cả người soát cũng không được gọi
    unproven_run(r, host, "not_settled")
    assert [x["settled"] for x in host.gate.log_lines() if x["job"] == "claude"] == [False]


def unproven_run(r, host, code: str) -> None:
    """Một phiên không được chứng minh là đã dừng: không lượt soát, lệnh kiểm hay kết quả thành công nào sau nó."""
    assert r.out["status"] == "escalated:advice_parked" and r.out["advice"]["state"] == "parked"
    assert code in r.out["advice"]["error"], r.out["advice"]["error"]
    assert "check" not in r.jobs and r.jobs[-1] == "finish" and r.out["kept_worktrees"] is True
    assert host.gate.wt.is_dir() and all(e["verdict"] != "APPROVE" or e["step"] == "review-proposal" for e in r.out["log"])


def break_settlement(monkeypatch, why: str, step: str) -> None:
    """Hỏng đúng ở phiên `step`: không quét được, nhóm còn sống, hay một trong hai lần ghi hỏng (đĩa đầy)."""
    if why in ("sweep-skipped", "group-alive"):
        name = {"sweep-skipped": "_sweep_cgroup", "group-alive": "_group_gone"}[why]
        real, relay, at = getattr(hostexec, name), hostexec._claim_step, {}
        monkeypatch.setattr(hostexec, "_claim_step", lambda run, s, e: (at.update(step=s), relay(run, s, e))[1])
        monkeypatch.setattr(hostexec, name, lambda *a: real(*a) and at.get("step") != step)
        return
    real, target = cp._replace, {"receipt-write": f"settled-{step}.json", "checkpoint-write": "ledger.json"}[why]

    def full(fd, name, data):
        if name == target and (why == "receipt-write" or any(
                (a["step"], a["status"]) == (step, "completed") for a in json.loads(data).get("attempts", []))):
            raise OSError(28, "No space left on device")
        real(fd, name, data)
    monkeypatch.setattr(cp, "_replace", full)


@pytest.mark.parametrize("why, code", [("sweep-skipped", "not_settled"), ("group-alive", "not_settled"),
                                       ("receipt-write", "not_settled"), ("checkpoint-write", "advice_open")])
def test_an_unproven_continuation_is_never_reviewed_checked_or_approved(flow, host, monkeypatch, why, code):
    """Người soát sẽ APPROVE và lệnh kiểm sẽ qua, nhưng `implement-2` không được chứng minh là đã dừng."""
    break_settlement(monkeypatch, why, "implement-2")
    r = flow({"implement-1": ASKED, "advice-1": ADVISED}, {"implement-1": work("half"), "implement-2": work("rest")})
    assert r.ids[2:] == ["implement-1", "advice-1", "implement-2"]
    assert r.jobs == ["snapshot", "ask", "advise", "snapshot", "finish"]
    unproven_run(r, host, code)
    assert [a["status"] for a in host.steps()["attempts"]] == ["completed", "started"]
    assert (r.out["advice"]["question"], r.out["advice"]["answer"], len(r.out["advice"]["receipts"])) == (Q, TIP, 2)
    assert git(host.gate.wt, "log", "-1", "--format=%s") == "rest"          # commit đã làm còn nguyên


def test_an_unproven_asking_turn_is_parked_and_keeps_its_commit(flow, host, monkeypatch):
    break_settlement(monkeypatch, "sweep-skipped", "implement-1")
    r = flow({"implement-1": ASKED}, {"implement-1": work("half")})
    parked(r, "not_settled")
    assert "advice-1" not in r.ids and not (host.chain / RUN).exists()
    assert git(host.gate.wt, "log", "-1", "--format=%s") == "half"


@pytest.mark.parametrize("lost", ["check", "finish"])
def test_the_gate_checks_again_after_the_final_review(flow, host, lost):
    """Bằng chứng mất sau khi người soát đã APPROVE: `check` rồi `finish` vẫn không cho run thành công."""
    receipt = host.chain / "settled-implement-2.json"
    says = {"implement-1": ASKED, "advice-1": ADVISED}
    does = {"implement-1": work("half"), "implement-2": work("rest")}
    if lost == "check":
        does["review-2"] = receipt.unlink
    else:
        real = hostexec.check
        host.monkeypatch.setattr(hostexec, "check", lambda *a: (real(*a), receipt.unlink())[0])
    r = flow(says, does)
    assert r.out["review_verdict"] == "APPROVE" and r.jobs[-2:] == ["check", "finish"]
    assert r.out["status"] == {"check": "escalated:check_failed", "finish": "escalated:unverified"}[lost]
    assert r.out["kept_worktrees"] is True


def test_a_dirty_worktree_is_parked_before_anyone_is_asked(flow, host):
    r = flow({"implement-1": ASKED}, {"implement-1": work("half") + "; echo x > loose.txt"})
    parked(r, "tree_dirty")
    assert r.out["advice"]["question"] is None                   # cổng chưa che và lưu chữ nào: kết quả cũng không có
    assert "advice-1" not in r.ids and (host.gate.wt / "loose.txt").read_text() == "x\n"


def test_a_secret_in_the_question_is_masked_everywhere(flow, host):
    secret = "ghp_" + "a1B2" * 9
    r = flow({"implement-1": f"TECH_QUESTION: Why does the parser reject {secret} as a name?", "advice-1": ADVISED},
             {"implement-1": work("half"), "implement-2": work("rest")})
    assert r.out["status"] == "approved" and secret not in json.dumps(r.out)
    assert not any(secret in c["prompt"] for c in r.by.values())
    assert not any(secret.encode() in p.read_bytes() for p in host.chain.rglob("*") if p.is_file())


def test_a_worktree_that_moves_while_advice_is_written_is_parked(flow, host):
    r = flow({"implement-1": ASKED, "advice-1": ADVISED},
             {"implement-1": work("half"), "advice-1": lambda: commit(host.gate.wt, {"late.py": "x\n"}, "late")})
    parked(r, "read_changed_tree")
    assert host.questions()["requests"][0]["answer"] is None


@pytest.mark.parametrize("reply, code", [
    ("Use a heap.\nVERDICT: APPROVE", "no advice paragraph"),
    ("ADVICE: use the token ghp_" + "a1B2" * 9, "sensitive")])
def test_a_reply_that_is_not_usable_advice_is_parked(flow, host, reply, code):
    r = flow({"implement-1": ASKED, "advice-1": reply}, {"implement-1": work("half")})
    parked(r, code)
    assert not any(b"ghp_" in p.read_bytes() for p in host.chain.rglob("*") if p.is_file())


# --- cổng: danh tính, gọi lại, sập ----------------------------------------------------------------------------------

@pytest.fixture
def asked(host):
    """Phiên `implement-1` đã commit và kết thúc thật."""
    assert host.session("implement-1", work("half"))["ok"]
    return host


def test_the_same_call_gives_the_same_receipt_and_another_text_is_refused(asked):
    one = asked.job("ask", question=Q)
    assert one["ok"] and one["route"] == "agent" and asked.job("ask", question=Q) == one
    assert asked.job("ask", question="Another question about the list?")["error"].endswith("(question_conflict)")
    two = asked.job("advise", text=TIP)
    assert two["ok"] and asked.job("advise", text=TIP) == two and asked.job("ask", question=Q) == one
    assert asked.job("advise", text="Use a list.")["error"].endswith("(output_conflict)")
    assert asked.questions()["seq"] == two["receipt"]["cursor"] == 4
    code = ("import sys; from agent_bridge import question_router as q; "
            "print(q.load(sys.argv[1], sys.argv[2]).doc['requests'][0]['answer']['text'])")
    p = subprocess.run([sys.executable, "-c", code, str(asked.chain), RUN], capture_output=True, text=True,
                       env={"PYTHONPATH": str(Path(advisory.__file__).parents[1]), "PYTHONDONTWRITEBYTECODE": "1"})
    assert p.stdout.strip() == TIP, p.stderr                     # tiến trình khác đọc được câu trả lời đã lưu


def test_identity_comes_from_the_gate_only(asked):
    for extra in ({"role": "owner"}, {"attempt_id": "a"}, {"chain": RUN}, {"approval": True}):
        assert asked.job("ask", question=Q, **extra)["error"] == "bad request"
    assert asked.job("ask", question=["x"])["error"] == "bad request"
    for step, code in (("implement-2", "wrong_step"), ("review-1", "wrong_step"), ("propose", "wrong_step")):
        assert asked.job("ask", step, question=Q)["error"].endswith(f"({code})")
    assert not (asked.chain / RUN).exists()
    assert asked.job("advise", text=TIP)["error"].endswith("(missing)")          # chưa ai hỏi


@pytest.mark.parametrize("key, value", [("run_id", "wf-2"), ("chain", "wf-2"), ("step", "implement-2"),
                                        ("role", "reviewer"), ("cgroup", "skipped"), ("extra", 1)])
def test_a_receipt_of_another_turn_is_refused(asked, key, value):
    f = asked.chain / "settled-implement-1.json"
    f.write_bytes(cp._dump(json.loads(f.read_bytes()) | {key: value}))
    assert asked.job("ask", question=Q)["error"].endswith("(not_settled)")


def test_another_plan_or_a_continuation_is_refused(asked):
    assert asked.job("ask", question=Q)["ok"]
    asked.gate.book(inputs={"advice": "true", "objective": "another"})
    assert asked.job("advise", text=TIP)["error"].endswith("(plan_changed)")
    entry = asked.entry() | {"run_id": "wf-2"}                   # run nối tiếp của cùng chuỗi
    with pytest.raises(advisory.AdviceError, match="not_enabled"):
        advisory.advise(hostexec.PRIVATE, entry, "implement-1", TIP)
    with pytest.raises(advisory.AdviceError, match="advice_open"):
        advisory.pending(hostexec.PRIVATE, entry, "implement-2")


def test_the_next_session_needs_the_stored_answer_and_the_same_tree(asked):
    assert asked.job("ask", question=Q)["ok"]
    for step in ("implement-2", "propose"):                      # chưa có câu trả lời: từ chối, bước không bị tiêu
        assert asked.session(step)["error"].endswith("(advice_open)")
    assert asked.job("advise", text=TIP)["ok"]
    late = asked.gate.wt / "late.txt"
    late.write_text("x\n")
    assert asked.session("implement-2", work("rest"))["error"].endswith("(snapshot_changed)")
    late.unlink()
    r = asked.session("implement-2", work("rest"))               # dấu bước đã đặt: không bao giờ chạy lại
    assert r["error"].endswith("(not_settled)")
    assert git(asked.gate.wt, "log", "-1", "--format=%s") == "half"


def test_an_unproven_continuation_blocks_every_later_session(asked, monkeypatch):
    asked.gate.book(inputs={"advice": "true", "max_rounds": 3})
    assert asked.job("ask", question=Q)["ok"] and asked.job("advise", text=TIP)["ok"]
    monkeypatch.setattr(hostexec, "_GATE", False)
    assert asked.session("implement-2", work("rest"))["ok"]
    monkeypatch.setattr(hostexec, "_GATE", True)
    assert [a["status"] for a in asked.steps()["attempts"]] == ["completed", "started"]
    assert asked.session("implement-3", work("more"))["error"].endswith("(not_settled)")
    for job, kw in (("snapshot", {}), ("check", {"repo": REPO})):           # cổng tự từ chối, không dựa vào kịch bản
        assert asked.job(job, **kw)["error"] == "the advice turn was refused (not_settled)"
    for job, kw in (("ask", {"question": Q}), ("advise", {"text": TIP})):
        assert asked.job(job, **kw)["error"].endswith("(stale)")


# --- dấu bước bền: mất biên nhận hay sổ sau một lần sập không mở lại bước đã làm (AB-QA2A-R2) --------------------------

@pytest.mark.parametrize("advice", ["true", "false"])
def test_a_crash_right_after_the_claim_parks_the_step(host, advice):
    host.gate.book(inputs={"advice": advice})

    def die(*a, **kw):
        raise Crash
    with host.monkeypatch.context() as m:
        m.setattr(hostexec, "claude_env", die)                  # bước đầu tiên sau dấu bền, trước khi có tiến trình nào
        header = {"step": "propose", "terminal": TID, "argv": GOOD, "rows": 50, "cols": 220, "term": None}
        with pytest.raises(Crash):
            hostexec.run_claude(None, header, host.entry(), now=lambda: T0, info={})
    assert (host.chain / "step-propose.claimed").exists()
    # có `advice` thì bị chặn sớm hơn: dấu không có biên nhận
    assert host.session("propose", work("again"))["error"] == (
        "the advice turn was refused (not_settled)" if advice == "true" else "this step already had an executor session")
    assert not (host.gate.tmp / "pwd").exists()                 # `claude` giả chưa chạy lần nào


@pytest.mark.parametrize("advice", ["true", "false"])
@pytest.mark.parametrize("lost", ["settled-implement-1.json", f"{RUN}/ledger.json", "all"])
def test_a_lost_receipt_or_ledger_never_reopens_a_claimed_step(asked, lost, advice):
    """Sau sập, tệp ghi muộn hơn dấu có thể không còn; dấu còn, nên bước đã commit không chạy lần hai."""
    assert asked.job("ask", question=Q)["ok"] and asked.job("advise", text=TIP)["ok"]
    assert asked.session("implement-2", work("rest"))["ok"]
    head, ran = git(asked.gate.wt, "rev-parse", "HEAD"), sessions(asked)
    for f in [*asked.chain.glob("settled-*.json"), *(asked.chain / RUN).glob("*.json")] if lost == "all" else [
            asked.chain / lost]:
        f.unlink(missing_ok=True)
    asked.gate.book(inputs={"advice": advice})
    for step in ("implement-1", "implement-2"):
        assert not asked.session(step, work("again"))["ok"]
        assert (asked.chain / f"step-{step}.claimed").exists()
    assert sessions(asked) == ran and git(asked.gate.wt, "rev-parse", "HEAD") == head


class Crash(BaseException):
    pass


@pytest.mark.parametrize("after", [False, True], ids=["before-write", "after-write"])
def test_a_crash_at_any_write_is_finished_by_the_same_call(asked, monkeypatch, after):
    """Sập trước hay sau từng lần thay tệp của `ask` rồi `advise`; gọi lại y hệt tới đúng một kết quả."""
    entry, real, at = asked.entry(), cp._replace, {"left": 0}
    ws = asked.gate.ws

    def dying(fd, name, data):
        if name == "HANDOFF.md":                                 # bản cho người đọc: hỏng cũng không đổi gì
            return real(fd, name, data)
        at["left"] -= 1
        if at["left"] == 0 and not after:
            raise Crash
        real(fd, name, data)
        if at["left"] == 0:
            raise Crash
    monkeypatch.setattr(cp, "_replace", dying)
    calls = [lambda: advisory.ask(hostexec.PRIVATE, entry, "implement-1", Q, lambda: hostexec.snapshot(entry, ws)),
             lambda: advisory.advise(hostexec.PRIVATE, entry, "implement-1", TIP)]
    writes = [5, 2]         # qr.create, qr.ask, cp.create, qr.settle, cp.begin; cp.complete, qr.advise
    for call, n in zip(calls, writes):
        before = {p: p.read_bytes() for p in (asked.chain / RUN).glob("*.json")}
        results = []
        for k in range(1, n + 1):
            for p in (asked.chain / RUN).glob("*.json"):
                p.unlink()
            for p, raw in before.items():
                p.write_bytes(raw)
            at["left"] = k
            with pytest.raises(Crash):
                call()
            at["left"] = 0
            results.append(call())
            assert call() == results[-1]
        at["left"] = n + 1                                       # đúng n lần ghi: lần thứ n + 1 không tới
        assert call() == results[0] and all(r == results[0] for r in results)
    assert [a["step"] for a in asked.steps()["attempts"]] == ["advice-1"] and len(asked.questions()["requests"]) == 1


# --- fsync thư mục hỏng ngay SAU os.replace: tệp mới đã nhìn thấy được, nhưng chưa chắc bền (AB-QA2A-R1) -----------------

def lose_dir_sync(monkeypatch, step: str, what: str, times: int | None = None) -> SimpleNamespace:
    """`os.replace` thật đặt xong biên nhận (`receipt`) hay sổ checkpoint `completed` (`ledger`) của phiên `step`, rồi mọi
    `os.fsync` của đúng thư mục đó trả EIO: mãi mãi, hay `times` lần đầu. `raw`: byte vừa thành nhìn thấy được; `old`: byte
    trước đó, thứ có thể trở lại sau khi mất điện; `path`: tệp; `heal()`: hết lỗi."""
    replace, fsync = os.replace, os.fsync
    fault = SimpleNamespace(dir=None, left=times, hits=0, raw=None, old=None, path=None)
    fault.heal = lambda: setattr(fault, "dir", None)
    target = f"settled-{step}.json" if what == "receipt" else "ledger.json"

    def done(raw: bytes) -> bool:
        return what == "receipt" or any((a["step"], a["status"]) == (step, "completed") for a in json.loads(raw)["attempts"])

    def replacing(src, dst, **kw):
        if dst != target or fault.raw is not None:
            return replace(src, dst, **kw)
        d = Path(os.readlink(f"/proc/self/fd/{kw['dst_dir_fd']}"))
        old = (d / dst).read_bytes() if (d / dst).exists() else None
        replace(src, dst, **kw)
        if done(raw := (d / dst).read_bytes()):
            fault.path, fault.raw, fault.old = d / dst, raw, old
            fault.dir = (d.stat().st_dev, d.stat().st_ino)

    def syncing(fd):
        st = os.fstat(fd)
        if fault.dir == (st.st_dev, st.st_ino) and fault.left != 0:
            fault.hits += 1
            fault.left = None if fault.left is None else fault.left - 1
            raise OSError(errno.EIO, "Input/output error")
        return fsync(fd)
    monkeypatch.setattr(os, "replace", replacing)
    monkeypatch.setattr(os, "fsync", syncing)
    return fault


def sessions(host) -> int:
    return len((host.gate.tmp / "pwd").read_text().split())


SAYS = {"implement-1": ASKED, "advice-1": ADVISED}
DOES = {"implement-1": work("half"), "implement-2": work("rest")}


@pytest.mark.parametrize("step, what, ids, last", [
    ("propose", "receipt", ["propose"], "agent work"),
    ("implement-1", "receipt", ["propose", "review-proposal", "implement-1"], "half"),
    ("implement-2", "receipt", ["propose", "review-proposal", "implement-1", "advice-1", "implement-2"], "rest"),
    ("implement-2", "ledger", ["propose", "review-proposal", "implement-1", "advice-1", "implement-2"], "rest")])
def test_a_visible_file_that_never_became_durable_is_not_proof(flow, host, monkeypatch, step, what, ids, last):
    """Người soát sẽ APPROVE và lệnh kiểm sẽ qua; tệp mới nằm trên đĩa và đúng từng byte, chỉ fsync thư mục là hỏng mãi."""
    fault = lose_dir_sync(monkeypatch, step, what)
    r = flow(SAYS, DOES)
    assert fault.path.read_bytes() == fault.raw and fault.hits >= 2             # lần ghi, rồi ít nhất một lần cổng hỏi lại
    if what == "ledger":
        assert [a["status"] for a in host.steps()["attempts"]] == ["completed", "completed"]
        assert (host.chain / "settled-implement-2.json").exists()
    assert r.ids == ids                                                         # không lượt soát code nào sau đó
    unproven_run(r, host, "not_durable")
    assert git(host.gate.wt, "log", "-1", "--format=%s") == last                # commit đã làm còn nguyên
    ran = sessions(host)
    assert ran == len([s for s in ids if s == "propose" or s.startswith("implement")])
    for s in ("propose", "implement-1", "implement-2"):                         # không phiên nào chạy lại hay chạy tiếp
        assert not host.session(s, work("again"))["ok"]
    assert sessions(host) == ran


@pytest.mark.parametrize("step, what", [("propose", "receipt"), ("implement-1", "receipt"), ("implement-2", "ledger")])
def test_a_failure_that_passes_continues_only_after_the_same_bytes_are_synced(flow, host, monkeypatch, step, what):
    fault = lose_dir_sync(monkeypatch, step, what, times=1)
    r = flow(SAYS, DOES)
    assert fault.hits == 1 and r.out["status"] == "approved" and sessions(host) == 3
    assert fault.path.read_bytes() == fault.raw                                 # chỉ fsync lại, không ghi lại
    assert [x["settled"] for x in host.gate.log_lines() if x["job"] == "claude"].count(False) == 1


def test_a_continuation_whose_receipt_failed_stays_parked_even_after_the_disk_recovers(flow, host, monkeypatch):
    """Biên nhận về sau thành bền, nhưng checkpoint chưa bao giờ ghi `completed`: không ai ghi bù."""
    lose_dir_sync(monkeypatch, "implement-2", "receipt", times=1)
    r = flow(SAYS, DOES)
    unproven_run(r, host, "advice_open")
    assert [a["status"] for a in host.steps()["attempts"]] == ["completed", "started"]


@pytest.mark.parametrize("when, status", [("check", "escalated:check_failed"), ("finish", "escalated:unverified")])
def test_durability_is_confirmed_again_after_the_final_review(flow, host, monkeypatch, when, status):
    """Lần ghi hỏng ở lúc trước đó không để lại gì trong bộ nhớ: từng việc tự xác nhận, kể cả hai việc cuối."""
    fault = lose_dir_sync(monkeypatch, "implement-2", "ledger", times=1)

    def again():
        st = fault.path.parent.stat()
        fault.dir, fault.left = (st.st_dev, st.st_ino), None
    does = dict(DOES)
    if when == "check":
        does["review-2"] = again
    else:
        real = hostexec.check
        monkeypatch.setattr(hostexec, "check", lambda *a: (real(*a), again())[0])
    r = flow(SAYS, does)
    assert (r.out["review_verdict"], r.out["status"], r.out["kept_worktrees"]) == ("APPROVE", status, True)
    assert r.out["check_state"] == {REPO: "unknown" if when == "check" else "passed"}


def test_an_owner_question_still_wins_over_a_receipt_that_is_not_durable(flow, host, monkeypatch):
    lose_dir_sync(monkeypatch, "implement-1", "receipt")
    r = flow({"implement-1": "NEEDS_INPUT: Which name?"}, DOES)
    assert (r.out["status"], r.out["question"]) == ("escalated:needs_input", "Which name?") and r.ids[-1] == "implement-1"


def test_without_advice_the_gate_confirms_nothing_and_finish_is_as_before(flow, monkeypatch):
    asked, seen = [], []
    real = finalize.finalize
    monkeypatch.setattr(advisory, "_durable", lambda *a: asked.append(a), raising=False)
    monkeypatch.setattr(finalize, "finalize", lambda book, run, **kw: (
        seen.append(runs.book_read(book, run)["host"].get("finalized_at")), real(book, run, **kw))[1])
    assert flow({}, {"implement-1": work("half")}, advice="").out["status"] == "approved"
    assert asked == [] and seen == [None]


@pytest.fixture
def finished(asked):
    """Cả lượt hỏi đã xong: `implement-2` đã chạy, có biên nhận, sổ checkpoint `completed`."""
    assert asked.job("ask", question=Q)["ok"] and asked.job("advise", text=TIP)["ok"]
    assert asked.session("implement-2", work("rest"))["ok"] and asked.job("snapshot")["ok"]
    return asked


REFUSED = "the advice turn was refused"


def test_replay_after_a_failure_is_refused_until_the_sync_works_and_never_runs_again(asked, monkeypatch):
    asked.gate.book(inputs={"advice": "true", "max_rounds": 3})
    assert asked.job("ask", question=Q)["ok"] and asked.job("advise", text=TIP)["ok"]
    fault = lose_dir_sync(monkeypatch, "implement-2", "ledger")
    assert asked.session("implement-2", work("rest"))["ok"]
    for _ in range(2):
        for job, kw in (("snapshot", {}), ("check", {"repo": REPO})):
            assert asked.job(job, **kw)["error"] == f"{REFUSED} (not_durable)"
        assert asked.session("implement-3", work("more"))["error"] == f"{REFUSED} (not_durable)"
    assert not (asked.chain / "step-implement-3.claimed").exists()              # bị từ chối trước khi tiêu bước
    # mất điện lúc chưa bền: sổ cũ trở lại, nên bước vẫn dở; phiên đã chạy không bao giờ chạy lại
    fault.heal()
    fault.path.write_bytes(fault.old)
    assert asked.job("snapshot")["error"] == f"{REFUSED} (advice_open)"
    assert not asked.session("implement-2", work("again"))["ok"]
    # không mất điện, đĩa khoẻ lại: đúng các byte đó được xác nhận, và phiên sau mới được mở
    fault.path.write_bytes(fault.raw)
    assert asked.job("snapshot")["ok"] and asked.job("check", repo=REPO)["ok"]
    assert asked.session("implement-2", work("again"))["error"] == "this step already had an executor session"
    assert sessions(asked) == 2 and fault.path.read_bytes() == fault.raw
    assert asked.session("implement-3", work("more"))["ok"]


@pytest.mark.parametrize("where", ["settled-implement-1.json", "settled-implement-2.json", f"{RUN}/questions.json",
                                   f"{RUN}/ledger.json", RUN, ".", "..", "../..", "../../.."])
def test_every_file_and_every_directory_up_to_the_state_must_sync(finished, monkeypatch, where):
    """Tệp mới chỉ tới được sau khi mất điện nếu mọi thư mục mới tạo trên đường tới nó cũng bền."""
    st = (finished.chain / where).resolve().stat()
    real, broken = os.fsync, [True]

    def syncing(fd):
        now = os.fstat(fd)
        if broken[0] and (now.st_dev, now.st_ino) == (st.st_dev, st.st_ino):
            raise OSError(errno.EIO, "Input/output error")
        return real(fd)
    monkeypatch.setattr(os, "fsync", syncing)
    assert finished.job("snapshot")["error"] == f"{REFUSED} (not_durable)"
    assert finished.job("check", repo=REPO)["error"] == f"{REFUSED} (not_durable)"
    if where.startswith(RUN):                                                   # run nối tiếp đọc cùng hai sổ đó
        with pytest.raises(advisory.AdviceError, match="not_durable"):
            advisory.pending(hostexec.PRIVATE, finished.entry() | {"run_id": "wf-2"}, "implement-1")
    broken[0] = False
    assert finished.job("snapshot")["ok"]


@pytest.mark.parametrize("step", ["implement-1", "implement-2"])
def test_a_receipt_of_another_attempt_is_not_the_one_in_the_ledgers(finished, step):
    f = finished.chain / f"settled-{step}.json"
    f.write_bytes(cp._dump(json.loads(f.read_bytes()) | {"attempt_id": f"{step}-ffffffffffffffff"}))
    assert finished.job("snapshot")["error"] == f"{REFUSED} (not_settled)"


@pytest.mark.parametrize("name", ["questions.json", "ledger.json", "settled-implement-2.json"])
def test_only_the_exact_bytes_that_were_checked_are_confirmed(finished, monkeypatch, name):
    """Tệp đổi giữa lúc kiểm và lúc fsync: digest khác, nên không phải bằng chứng đã kiểm."""
    real = advisory._durable

    def swapped(priv, where, file, proof):
        if file == name:
            (where / file).write_bytes((where / file).read_bytes() + b" ")
        real(priv, where, file, proof)
    monkeypatch.setattr(advisory, "_durable", swapped)
    assert finished.job("snapshot")["error"] == f"{REFUSED} (not_durable)"


def test_no_writer_can_start_between_the_last_proof_and_the_closing_table(flow, host, monkeypatch):
    """Phiên đã qua lần kiểm quyền đầu và đang chờ khoá chuỗi thì giành được khoá đúng lúc `finish` vừa xác nhận xong và
    nhả khoá, trước `finalize`: nó phải bị từ chối, và không ghi gì."""
    at_lock, gap, late, armed = threading.Event(), threading.Event(), [], []
    lock, finish, final = finalize.chain_lock, hostexec.finish, finalize.finalize

    def queued(chain, wait):
        if armed and wait == hostexec.CLAIM_WAIT:
            at_lock.set()
            assert gap.wait(20)
        return lock(chain, wait)

    def finishing(*a):
        armed.append(1)
        t = threading.Thread(target=lambda: late.append(host.session("implement-2", "echo late > late.txt")), daemon=True)
        t.start()
        assert at_lock.wait(20)
        late.append(t)
        return finish(*a)

    def closing(*a, **kw):
        gap.set()
        late[0].join(20)
        return final(*a, **kw)
    monkeypatch.setattr(finalize, "chain_lock", queued)
    monkeypatch.setattr(hostexec, "finish", finishing)
    monkeypatch.setattr(finalize, "finalize", closing)
    r = flow({}, {"implement-1": work("half")})
    assert late[1] == {"ok": False, "error": "run is not running"}
    assert not (host.gate.wt / "late.txt").exists() and not (host.chain / "step-implement-2.claimed").exists()
    assert r.out["status"] == "approved" and sessions(host) == 2


def test_finish_proves_nothing_while_someone_holds_the_chain(finished, monkeypatch):
    monkeypatch.setattr(hostexec, "FINISH_WAIT", 0.2, raising=False)
    monkeypatch.setattr(finalize, "FINALIZE_WAIT", 0.2)
    with finalize.chain_lock(RUN, 0) as got:
        r = finished.job("finish", keep=False)
    assert got and r["ok"] and r["writer_settled"] is False and r["kept_worktrees"] is True


# --- sổ QA1: chỉ lời khuyên kỹ thuật trong cùng run được nới --------------------------------------------------------

def test_only_same_run_advice_continues_without_an_approval(tmp_path):
    H, tree, plan = cp.digest, cp.digest(b"tree"), cp.digest(b"plan")
    root = tmp_path / "s"
    root.mkdir(mode=0o700)

    def ready(chain, *, topic):
        qr.create(root, chain, mode="host", plan_digest=plan, advice_roles=["reviewer"], now=1)
        return qr.ask(root, chain, "q", "Heap or list?", topic=topic, advisor="reviewer", now=1, origin={
            "run_id": "r1", "step": "s", "attempt_id": "a1", "generation": 1, "snapshot_digest": tree, "role": "executor",
            "source": "gate"}).request("q")["digest"]
    proof = {"attempt_id": "a1", "run_id": "r1", "source": "gate", "digest": H(b"gone")}
    link = {"chain": "adv", "run_id": "r1", "attempt_id": "a2", "parent_attempt_id": "a1", "generation": 1,
            "plan_digest": plan, "snapshot_digest": tree, "answer_digest": qr.content_digest("Heap.")}

    def code(fn, *a, **kw):
        with pytest.raises(qr.QuestionError) as e:
            fn(root, *a, **kw)
        return e.value.code
    ready("own", topic="cost")
    assert code(qr.settle, "own", "q", evidence=proof, generation=1, snapshot_digest=tree) == "stale"
    d = ready("adv", topic="technical")
    assert code(qr.settle, "adv", "q", evidence=proof, generation=1, snapshot_digest=H(b"x")) == "snapshot_changed"
    qr.settle(root, "adv", "q", evidence=proof, generation=1, snapshot_digest=tree)
    qr.advise(root, "adv", "q", question_digest=d, role="reviewer", source="gate", evidence=H(b"o"), text="Heap.")
    assert code(qr.consume, "adv", "q", linked=link | {"run_id": "r2"}, authorization=None) == "authorization_required"
    assert qr.consume(root, "adv", "q", linked=link, authorization=None).changed
    assert not qr.consume(root, "adv", "q", linked=link, authorization=None).changed


# --- cấu hình, hạn, tin duyệt ---------------------------------------------------------------------------------------

def test_the_switch_is_a_strict_boolean_and_off_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    src = tmp_path / "Documents" / "r"
    (src / ".git").mkdir(parents=True)
    cfg = {"mode": "host", "repos": {"r": {"source": str(src)}}}
    assert "advice" not in gateway._host_config("w", cfg) and "advice" not in gateway._host_config("w", cfg | {"advice": False})
    assert gateway._host_config("w", cfg | {"advice": True})["advice"] is True
    for bad in ("true", 1, None):
        with pytest.raises(ValueError, match="advice must be true or false"):
            gateway._host_config("w", cfg | {"advice": bad})


def test_the_budget_grows_by_one_gate_job_only():
    w = options.worst_case_host
    assert w(2, 900, [300], advice=True) - w(2, 900, [300]) == options.GATE_JOB_SECONDS
    assert options.max_rounds_within_host(900, [300], advice=True) == 3


def test_the_plan_message_says_so_only_when_on():
    show = {"deliver": "branch", "repos": []}
    assert telegram.host_lines(show | {"advice": True})[1].startswith("Hỏi kỹ thuật:")
    assert len(telegram.host_lines(show)) == 1


@pytest.mark.parametrize("bad", [{"advice": "yes"}, {"advice": True}, {"advice": "true", "continue_of": "wf-0",
                                                                     "branch": "agent/wf-0"}])
def test_the_script_refuses_a_bad_switch_before_any_step(wf, monkeypatch, bad):  # noqa: F811
    monkeypatch.setattr(wf, "get_inputs", lambda: {
        "objective": "O", "criteria": "C", "mode": "host", "repos": json.dumps({REPO: "a" * 40}), "primary": REPO, **bad})
    monkeypatch.setattr(wf, "step", lambda *a, **k: pytest.fail("a step ran"))
    with pytest.raises(ValueError, match="advice must be"):
        wf.main()
