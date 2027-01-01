"""Khôi phục một lượt hỏi kỹ thuật bị ngắt (AB-QA2B), đi trọn đường: `gateway.start_workflow` lập kế hoạch, lượt duyệt, CAO
giả nhận đúng input đó, kịch bản `review_loop` thật chạy với input ấy và nói với cổng `hostexec.serve` thật qua socket unix;
mỗi bước người làm là một phiên thật (pty, nhóm tiến trình, khoá chuỗi). Giả: CAO, chữ của hai agent, chương trình `claude`
(một tệp sh) và cây cgroup."""
import errno
import json
import os
import shutil
import socket
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_bridge import advisory, finalize, gateway, hostexec, runs
from agent_bridge import checkpoint as cp
from agent_bridge import question_router as qr
from test_advisory import ADVISED, ASKED, Q, TIP, UNIT, YES, work
from test_gateway import RUN_OPTIONS, WS, cao_state, clock, host_state, put, set_workspaces, sh, state  # noqa: F401
from test_hostexec import BOX_PROMPT, SID, TID, _fake_cgroup, _list, read_frames
from test_review_loop import wf  # noqa: F401

PICKS = {"executor_model": "opus", "executor_effort": "high", "reviewer_model": "gpt-6-astra", "reviewer_effort": "high"}
ARGV = ["--permission-mode", "auto", "--session-id", SID, "--model", "opus", "--effort", "high",
        "--append-system-prompt-file", BOX_PROMPT]
SAYS = {"implement-1": ASKED, "advice-1": ADVISED}


class Killed(BaseException):
    """Kịch bản chết giữa chừng."""


@pytest.fixture
def b(host_state, state, wf, tmp_path, monkeypatch):  # noqa: F811
    hs, st = host_state, state.root
    cfg = json.loads((st / "gateway.json").read_text())
    cl = cfg["workspaces"]["cl"]
    cl["repos"][WS]["check_cmd"] = "true"
    (st / "gateway.json").write_text(json.dumps(cfg | {"run_options": RUN_OPTIONS}))
    set_workspaces(state, cl=cl | {"advice": True})
    for name, value in (("STATE", st), ("LOG", finalize.GATE_LOG), ("PRIVATE", finalize.CHAIN_LOCKS)):
        monkeypatch.setattr(hostexec, name, value)
    turn, ran = tmp_path / "turn.sh", tmp_path / "ran"
    ran.write_text("")
    fake = tmp_path / "versions" / "2.1.332"
    fake.parent.mkdir()
    fake.write_text(f"#!/bin/sh\npwd >> {ran}\n. {turn}\n")
    fake.chmod(0o755)
    monkeypatch.setattr(hostexec, "CLAUDE", fake)
    prompts = st / "home" / ".aws" / "cli-agent-orchestrator" / "tmp"
    prompts.mkdir(parents=True)
    (prompts / f"{TID}.prompt").write_text("You are the executor.\n")
    _list(_fake_cgroup(tmp_path, monkeypatch, UNIT) / "cgroup.procs", os.getpid())
    monkeypatch.setattr(wf, "RESULTS", gateway.RESULTS)
    d = Path(tempfile.mkdtemp(prefix="abr"))
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(d / "s"))
    srv.listen(8)
    monkeypatch.setattr(wf, "GATE_SOCK", str(d / "s"))
    threads, jobs = [], []

    def serve(conn):
        jobs.append(json.loads(conn.recv(65536, socket.MSG_PEEK).split(b"\n")[0])["job"])
        hostexec.serve(conn, now=lambda: hs.clock.now)

    def accept():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            threads.append(threading.Thread(target=serve, args=(conn,), daemon=True))
            threads[-1].start()
    threading.Thread(target=accept, daemon=True).start()

    def talk(header: dict) -> bytes:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(30)
            s.connect(str(d / "s"))
            s.sendall(json.dumps({"v": 1, **header}).encode() + b"\n")
            data = b""
            while chunk := s.recv(65536):
                data += chunk
        return data

    def session(run_id: str, step: str, sh_: str = "true") -> str | None:
        """Một phiên người làm; None khi chạy trọn, không thì lời từ chối của cổng."""
        turn.write_text(sh_ + "\n")
        frames = read_frames(talk({"job": "claude", "run_id": run_id, "step": step, "terminal": TID, "argv": ARGV,
                                   "rows": 50, "cols": 220, "term": None}))
        errors = [x.decode() for k, x in frames if k == b"E"]
        assert errors or frames[-1] == (b"X", b"\0\0\0\0"), frames
        return errors[0] if errors else None

    def ask_plan(**kw) -> dict:
        return gateway.start_workflow(workspace="cl", **kw)

    def go(via: str = "telegram", **kw) -> str:
        """Lập kế hoạch, duyệt đúng kế hoạch đó, gọi lại: trả mã run CAO đã nhận."""
        ref = ask_plan(**kw)["plan_ref"]
        assert gateway.approve_ref(ref, via=via) == "approved"
        hs.clock.now += 1
        out = ask_plan(**kw)
        assert out["status"] == "started", out
        return out["run_id"]

    def play(run_id: str, says: dict | None = None, does: dict | None = None, *, die: str = "", hard: bool = False):
        """Chạy kịch bản với đúng input CAO đã nhận. `die`: chết ở bước đó, hay ngay sau việc `ask`/`advise` của cổng.
        `hard`: chết hẳn, không cả `finish`."""
        says, does, calls, out, dead = SAYS if says is None else says, does or {}, [], {}, []
        inputs, first = {k: v for k, v in hs.c.submitted[-1].items() if k != "nonce"}, len(jobs)
        real = wf.gate

        def kill():
            dead.append(1)
            raise Killed

        def step(provider, agent, prompt, **kw):
            sid = kw["step_id"]
            calls.append({"id": sid, "agent": agent, "prompt": prompt, **kw})
            if sid == die:
                kill()
            if provider == "claude_code" and (error := session(run_id, sid, does.get(sid, "true"))):
                raise wf.ShimHTTPError(500, error)
            return SimpleNamespace(output=says.get(sid, "done" if provider == "claude_code" else YES))

        def gate(job, *a, **kw):
            if dead and hard:
                raise Killed
            reply = real(job, *a, **kw)
            return kill() if job == die else reply
        with monkeypatch.context() as m:
            m.setenv("CAO_WORKFLOW_RUN_ID", run_id)
            for name, fn in (("step", step), ("gate", gate), ("emit_output", out.update), ("get_inputs", lambda: inputs)):
                m.setattr(wf, name, fn)
            if die:
                with pytest.raises(Killed):
                    wf.main()
            else:
                wf.main()
        cao_state(hs, run_id, "failed" if die else "completed")
        hs.clock.now += 1
        return SimpleNamespace(out=out, ids=[c["id"] for c in calls], by={c["id"]: c for c in calls},
                               jobs=[j for j in jobs[first:] if j != "claude"], inputs=inputs)

    def interrupted(die: str, *, hard: bool = False, **kw) -> str:
        """Run đầu của chuỗi, chết ở `die` sau khi `implement-1` đã commit và hỏi."""
        rid = go(objective="O", criteria="C", **PICKS)
        play(rid, does={"implement-1": work("half")} | kw, die=die, hard=hard)
        me.chain = rid
        me.wt, me.dir = runs.RUNS_ROOT / rid / WS, hostexec.PRIVATE / f"{rid}.d"
        return rid

    def kept() -> dict:
        """Mọi thứ một lần từ chối không được đổi."""
        return {"head": sh(me.wt, "rev-parse", "HEAD"), "dirty": sh(me.wt, "status", "--porcelain"), "ran": ran.read_text(),
                "files": {str(p.relative_to(me.dir)): p.read_bytes() for p in sorted(me.dir.rglob("*")) if p.is_file()
                          and p.name not in (".lock", "HANDOFF.md")}}

    def refused(run_id: str, code: str) -> None:
        """Trạng thái nói không, kèm mã; start_workflow từ chối cùng mã; không gì đổi, không kế hoạch nào được lập."""
        before = kept()
        said = gateway.get_workflow_status(run_id=run_id)["advice_resume"]
        assert (said["can_continue"], said["reason"], said["state"]) == (False, code, None) and said["note"]
        with pytest.raises(gateway.Refused) as e:
            ask_plan(continue_run=run_id, resume_advice=True)
        assert f"({code})" in str(e.value) and "kept as they are" in str(e.value)
        assert not list(gateway.PENDING.glob("*.json")) and kept() == before

    me = SimpleNamespace(
        hs=hs, go=go, play=play, plan=ask_plan, interrupted=interrupted, session=session, kept=kept, refused=refused,
        monkeypatch=monkeypatch, ran=lambda: len(ran.read_text().split()), wts=lambda: set(ran.read_text().split()),
        job=lambda name, run_id, **kw: json.loads(talk({"job": name, "run_id": run_id, "step": "implement-1", **kw})),
        status=lambda rid: gateway.get_workflow_status(run_id=rid)["advice_resume"],
        questions=lambda: qr.load(me.dir, me.chain).doc["requests"][0], steps=lambda: cp.load(me.dir, me.chain).doc)
    yield me
    srv.close()
    for t in threads:
        t.join(10)
    shutil.rmtree(d, ignore_errors=True)


RESUME = {"resume_advice": True}


# --- hai điểm khôi phục, đi trọn đường ------------------------------------------------------------------------------

@pytest.mark.parametrize("hard, first", [(False, work("half")), (True, "true")], ids=["finish-ran", "killed-without-a-commit"])
def test_stored_advice_reaches_exactly_one_new_writer(b, hard, first):
    r1 = b.interrupted("advise", hard=hard, **{"implement-1": first})
    if hard:                                                     # chưa ai chốt run chết: trạng thái chỉ đọc, không tự chốt
        assert b.status(r1)["reason"] == "not_closed"
        with pytest.raises(gateway.Refused, match="max 1000 chars"):
            b.plan(continue_run=r1)
    else:
        assert (b.status(r1)["can_continue"], b.status(r1)["state"]) == (True, "resolved")
    head, ran = sh(b.wt, "rev-parse", "HEAD"), b.ran()
    shown = b.plan(continue_run=r1, **RESUME)
    assert runs.book_read(gateway.BOOK, r1)["host"]["final"]["kept_worktrees"] is True and b.wt.is_dir()
    assert shown["plan"]["advice_resume"] == {"state": "resolved", "step": "implement-1", "question": Q, "advice": TIP}
    assert TIP in b.hs.telegram[-1] and Q in b.hs.telegram[-1] and "không phải duyệt" in b.hs.telegram[-1]
    r2 = b.go(continue_run=r1, **RESUME)
    assert b.ran() == ran and not b.questions()["consumed"]      # tới đây chưa gì được tiêu
    r = b.play(r2, does={"implement-2": work("rest")})
    # không bước nào đã xong chạy lại; lượt soát cuối và lệnh kiểm quyết định, trên đúng đầu nhánh
    assert r.ids == ["implement-2", "review-2"] and r.jobs == ["recover", "snapshot", "check", "finish"]
    assert b.ran() == ran + 1 and b.wts() == {str(b.wt)}
    now = sh(b.wt, "rev-parse", "HEAD")
    assert r.out["status"] == "approved" and sh(b.wt, "rev-parse", "HEAD~1") == head
    assert r.out["log"] == [{"step": "review-2", "heads": {WS: now}, "verdict": "APPROVE"}]
    assert r.out["repos"][WS]["check"]["head_after"] == now == r.out["repos"][WS]["head"]
    # cùng việc, model, vòng, nhánh; lời khuyên không vào quyết định của chủ sở hữu
    old = runs.book_read(gateway.BOOK, r1)["inputs"]
    assert {k: r.inputs[k] for k in (*PICKS, "objective", "criteria", "max_rounds", "deliver", "step_timeout")} == {
        k: old[k] for k in (*PICKS, "objective", "criteria", "max_rounds", "deliver", "step_timeout")}
    assert (r.by["implement-2"]["model"], r.by["review-2"]["model"]) == ("opus", "gpt-6-astra")
    assert r.inputs["decisions"] == "" and "advice" not in r.inputs and "DECISIONS BY THE OPERATOR" not in r.by["implement-2"]["prompt"]
    assert f"Advice: {TIP}" in r.by["implement-2"]["prompt"] and "TECH_QUESTION" not in r.by["implement-2"]["prompt"]
    # sổ: đúng attempt đã duyệt, chấp thuận của chủ sở hữu gắn đúng digest của nó
    q, linked = b.questions(), json.loads(r.inputs["advice_resume"])["linked"]
    assert q["consumed"]["linked"] == linked and (linked["run_id"], linked["chain"]) == (r2, r1)
    assert linked["parent_attempt_id"] == q["origin"]["attempt_id"] and linked["answer_digest"] == q["answer"]["digest"]
    assert q["consumed"]["authorization"] == {
        "authorization_id": shown["plan_ref"], "source": "telegram", "question_digest": q["digest"], "action": "continue",
        "content_digest": qr.linked_digest(linked)}
    assert [(a["step"], a["run_id"], a["status"]) for a in b.steps()["attempts"]] == [
        ("advice-1", r1, "completed"), ("implement-2", r2, "completed")]
    assert "advice_resume" not in gateway.get_workflow_status(run_id=r2)
    assert b.status(r1)["reason"] == "superseded"                # một lần: không run nào khôi phục được nữa
    for rid in (r1, r2):
        with pytest.raises(gateway.Refused):
            b.plan(continue_run=rid, **RESUME)


@pytest.mark.parametrize("die, hard", [("ask", True), ("advice-1", False)], ids=["killed-after-ask", "reader-interrupted"])
def test_an_unanswered_question_is_asked_again_and_its_answer_needs_a_second_approval(b, die, hard):
    r1 = b.interrupted(die, hard=hard)
    ran, head = b.ran(), sh(b.wt, "rev-parse", "HEAD")
    r2 = b.go(continue_run=r1, **RESUME)
    assert "Chưa có góp ý nào được lưu" in b.hs.telegram[-1] and "kế hoạch thứ hai" in b.hs.telegram[-1]
    assert json.loads(b.hs.c.submitted[-1]["advice_resume"])["linked"] is None
    assert "advice_authorization" not in runs.book_read(gateway.BOOK, r2)["host"]
    r = b.play(r2)
    # run thứ hai chỉ đọc: người soát trả lời, không phiên người làm, không lượt soát, không lệnh kiểm
    assert r.ids == ["advice-1"] and r.jobs == ["recover", "advise", "finish"] and b.ran() == ran
    assert (r.out["status"], r.out["advice"]["state"], r.out["advice"]["answer"]) == ("escalated:advice_parked", "answered", TIP)
    assert Q in r.by["advice-1"]["prompt"] and r.by["advice-1"]["model"] == "gpt-6-astra"
    assert b.session(r2, "implement-2", work("rest")) == "run is not running"
    assert not b.questions()["consumed"] and sh(b.wt, "rev-parse", "HEAD") == head
    assert (b.status(r2)["can_continue"], b.status(r2)["state"]) == (True, "resolved")
    r3 = b.go(via="terminal", continue_run=r2, **RESUME)
    assert TIP in b.hs.telegram[-1]
    last = b.play(r3, does={"implement-2": work("rest")})
    assert last.ids == ["implement-2", "review-2"] and last.out["status"] == "approved" and b.ran() == ran + 1
    # hai hàng rào: checkpoint đếm lần ngắt bước ĐỌC; sổ hỏi đáp giữ generation của phiên đã hỏi
    doc, q = b.steps(), b.questions()
    assert [(a["step"], a["run_id"], a["status"], a["generation"]) for a in doc["attempts"]] == [
        ("advice-1", r1, "interrupted", 1), ("advice-1", r2, "completed", 2), ("implement-2", r3, "completed", 2)]
    assert doc["generation"] == 2 and q["settled"]["generation"] == q["consumed"]["linked"]["generation"] == 1
    assert q["consumed"]["authorization"]["source"] == "terminal" and q["consumed"]["linked"]["run_id"] == r3


def test_a_recovery_that_dies_while_reading_can_be_planned_again(b):
    r1 = b.interrupted("advice-1")
    r2 = b.go(continue_run=r1, **RESUME)
    b.play(r2, die="advice-1", hard=True)
    b.hs.clock.now += 1
    r3 = b.go(continue_run=r2, **RESUME)
    assert b.play(r3).out["advice"]["answer"] == TIP
    assert [(a["run_id"], a["status"]) for a in b.steps()["attempts"]] == [
        (r1, "interrupted"), (r2, "interrupted"), (r3, "completed")] and b.steps()["generation"] == 3


def test_a_recovery_that_dies_before_its_writer_leaves_the_advice_for_a_new_plan(b):
    """Lượt duyệt đã tiêu mà người làm chưa bắt đầu: đi tiếp được, nhưng bằng một lượt duyệt mới cho attempt mới."""
    r1 = b.interrupted("advise")
    r2 = b.go(continue_run=r1, **RESUME)
    old = json.loads(b.hs.c.submitted[-1]["advice_resume"])["linked"]
    b.play(r2, die="implement-2", hard=True)
    b.hs.clock.now += 1
    assert not b.questions()["consumed"]
    r3 = b.go(continue_run=r2, **RESUME)
    new = json.loads(b.hs.c.submitted[-1]["advice_resume"])["linked"]
    assert (new["run_id"], old["run_id"]) == (r3, r2) and new["attempt_id"] != old["attempt_id"]
    assert b.session(r2, "implement-2", work("old")) == "run is not running"
    assert b.play(r3, does={"implement-2": work("rest")}).out["status"] == "approved"
    assert b.questions()["consumed"]["linked"] == new


def test_the_final_review_still_decides(b):
    r2 = b.go(continue_run=b.interrupted("advise"), **RESUME)
    r = b.play(r2, {"review-2": "Broken.\nVERDICT: REQUEST_CHANGES"}, {"implement-2": work("rest")})
    assert r.out["status"] == "escalated:max_rounds" and "check" not in r.jobs[:2]
    b.refused(r2, "writer_claimed")


# --- duyệt ----------------------------------------------------------------------------------------------------------

def test_nothing_runs_before_the_user_approves_and_a_changed_worktree_needs_a_new_plan(b):
    r1 = b.interrupted("advise")
    first, sent, before = b.plan(continue_run=r1, **RESUME), len(b.hs.c.submitted), b.kept()
    again = b.plan(continue_run=r1, **RESUME)                    # gọi lại: vẫn đúng kế hoạch đó, vẫn chờ
    assert (again["status"], again["plan_ref"]) == ("approval_required", first["plan_ref"])
    assert len(b.hs.c.submitted) == sent and b.kept() == before
    assert len(list(gateway.BOOK.glob("*.json"))) == 1
    assert gateway.approve_ref(first["plan_ref"], via="telegram") == "approved"
    (b.wt / "late.txt").write_text("x\n")
    with pytest.raises(gateway.Refused, match="tree_changed"):
        b.plan(continue_run=r1, **RESUME)
    (b.wt / "late.txt").unlink()
    assert len(b.hs.c.submitted) == sent and not b.questions()["consumed"]


@pytest.mark.parametrize("change", ["claimed", "another-turn"])
def test_the_turn_is_read_again_under_the_lock_before_the_approval_is_used(b, change):
    r1 = b.interrupted("advise")
    ref = b.plan(continue_run=r1, **RESUME)["plan_ref"]
    assert gateway.approve_ref(ref, via="telegram") == "approved"
    real, sent = gateway._ack_gate, len(b.hs.c.submitted)
    look = advisory.inspect

    def meanwhile(*a):
        if change == "claimed":
            (b.dir / "step-implement-2.claimed").touch()
        else:       # vẫn khôi phục được, nhưng không còn là thứ đã duyệt
            b.monkeypatch.setattr(advisory, "inspect", lambda *x: ({**look(*x)[0], "ledger_hash": cp.digest(b"x")}, Q, TIP))
        return real(*a)
    b.monkeypatch.setattr(gateway, "_ack_gate", meanwhile)
    with pytest.raises(gateway.Refused, match="changed after the plan was made"):
        b.plan(continue_run=r1, **RESUME)
    assert len(b.hs.c.submitted) == sent and not list(gateway.PENDING.glob("*.json")) and len(list(gateway.BOOK.glob("*.json"))) == 1


def test_an_approval_of_unknown_origin_starts_nothing(b):
    r1 = b.interrupted("advise")
    ref = b.plan(continue_run=r1, **RESUME)["plan_ref"]
    gateway.approve_ref(ref, via="somewhere")
    with pytest.raises(gateway.Refused, match="changed after the plan was made"):
        b.plan(continue_run=r1, **RESUME)
    assert len(list(gateway.BOOK.glob("*.json"))) == 1


@pytest.mark.parametrize("change", ["missing", "other-content", "other-attempt"])
def test_the_gate_needs_the_exact_authorization(b, change):
    """Chấp thuận thiếu, hay cho nội dung khác, không mở phiên nào, kể cả khi mọi thứ khác đúng."""
    r2, ran = b.go(continue_run=b.interrupted("advise"), **RESUME), b.ran()
    f = gateway.BOOK / f"{r2}.json"
    row = json.loads(f.read_text())
    if change == "missing":
        del row["host"]["advice_authorization"]
    elif change == "other-content":
        row["host"]["advice_authorization"]["content_digest"] = cp.digest(b"x")
    else:
        pin = json.loads(row["inputs"]["advice_resume"])
        pin["linked"]["attempt_id"] = "implement-2-ffffffffffffffff"
        row["inputs"]["advice_resume"] = json.dumps(pin)
    f.write_text(json.dumps(row))
    error = b.session(r2, "implement-2", work("rest"))
    assert error.endswith("(authorization_required)" if change == "missing" else "(authorization_mismatch)")
    assert b.ran() == ran and not b.questions()["consumed"]


# --- không chứng minh được thì đóng ---------------------------------------------------------------------------------

def damage(b, what: str) -> None:
    ledger, questions = b.dir / b.chain / "ledger.json", b.dir / b.chain / "questions.json"
    if what == "writer_claimed":
        (b.dir / "step-implement-2.claimed").touch()
    elif what == "not_settled":
        (b.dir / "settled-implement-1.json").unlink()
    elif what == "foreign_receipt":
        f = b.dir / "settled-implement-1.json"
        f.write_bytes(cp._dump(json.loads(f.read_bytes()) | {"run_id": "wf-other"}))
    elif what == "tree_changed":
        put(b.wt, {"late.py": "x\n"}, "late")
    elif what == "missing_ledger":
        ledger.unlink()
    elif what == "malformed":
        questions.write_bytes(questions.read_bytes().replace(TIP[:5].encode(), b"Avoid"))
    elif what == "plan_changed":
        f = gateway.BOOK / f"{b.chain}.json"
        row = json.loads(f.read_text())
        row["inputs"]["objective"] = "another"
        f.write_text(json.dumps(row))


@pytest.mark.parametrize("what, code", [
    ("writer_claimed", "writer_claimed"), ("not_settled", "not_settled"), ("foreign_receipt", "not_settled"),
    ("tree_changed", "tree_changed"), ("missing_ledger", "question_incomplete"), ("malformed", "malformed"),
    ("plan_changed", "plan_changed")])
def test_an_unproven_turn_is_never_continued(b, what, code):
    r1 = b.interrupted("advise")
    damage(b, what)
    b.refused(r1, code)


def test_every_reason_has_its_own_sentence(b):
    r1 = b.interrupted("advise")
    real, st = os.fsync, (b.dir / b.chain).stat()

    def syncing(fd):
        now = os.fstat(fd)
        if (now.st_dev, now.st_ino) == (st.st_dev, st.st_ino):
            raise OSError(errno.EIO, "Input/output error")
        return real(fd)
    with b.monkeypatch.context() as m:
        m.setattr(os, "fsync", syncing)
        b.refused(r1, "not_durable")
    with finalize.chain_lock(b.chain, 0) as got:
        assert got
        b.refused(r1, "busy")
    assert b.status(r1)["can_continue"] is True
    assert len(set(gateway.ADVICE_WHY.values())) == len(gateway.ADVICE_WHY)


@pytest.mark.parametrize("job, name, when, code", [("ask", "questions.json", 3, "question_incomplete"),
                                                   ("advise", "questions.json", 1, "advice_incomplete")])
def test_a_crash_between_the_two_ledgers_is_reported_not_guessed(b, job, name, when, code):
    """Cổng chết giữa hai lần ghi: câu hỏi chưa `settled`, hay bước đọc đã `completed` mà chữ trả lời chưa lưu."""
    real, seen, armed = cp._replace, [], []
    work_ = getattr(advisory, job)

    def dying(fd, target, data):
        if armed and target == name:
            seen.append(1)
            if len(seen) == when:
                raise OSError(errno.EIO, "Input/output error")
        real(fd, target, data)
    b.monkeypatch.setattr(cp, "_replace", dying)
    b.monkeypatch.setattr(advisory, job, lambda *a: (armed.append(1), work_(*a))[1])
    r1 = b.go(objective="O", criteria="C", **PICKS)
    r = b.play(r1, does={"implement-1": work("half")})
    assert r.out["status"] == "escalated:advice_parked"
    b.monkeypatch.setattr(cp, "_replace", real)
    b.chain, b.wt, b.dir = r1, runs.RUNS_ROOT / r1 / WS, hostexec.PRIVATE / f"{r1}.d"
    b.refused(r1, code)
    assert sh(b.wt, "log", "-1", "--format=%s") == "half"


# --- cổng: gọi trùng, run khác, dấu bước ----------------------------------------------------------------------------

def test_the_gate_serves_a_recovery_once_and_only_to_its_own_run(b):
    r1 = b.interrupted("advice-1")
    assert b.job("recover", r1)["error"] == "run is not running"
    r2, ran = b.go(continue_run=r1, **RESUME), b.ran()
    for extra in ({"role": "owner"}, {"state": "resolved"}, {"text": "x"}):
        assert b.job("recover", r2, **extra)["error"] == "bad request"
    assert b.job("recover", r2, step="implement-2")["error"].endswith("(wrong_step)")
    assert b.job("advise", r2, text=TIP)["error"].endswith("(wrong_step)")       # attempt đọc còn thuộc run cũ
    assert b.job("ask", r2, question=Q)["error"].endswith("(not_enabled)")
    first = b.job("recover", r2)
    assert first["ok"] and first["state"] == "pending" and first["question"] == Q and WS in first["repos"]
    before = b.kept()
    assert b.job("recover", r2)["error"].endswith("(stale)") and b.kept() == before
    assert b.session(r2, "implement-2").endswith("(advice_open)")
    assert b.job("advise", r2, text=TIP)["ok"]
    for step in ("propose", "implement-1", "implement-2"):       # duyệt cho `pending` không mở phiên người làm nào
        assert b.session(r2, step).endswith("(advice_open)")
    assert b.ran() == ran and not (b.dir / "step-implement-2.claimed").exists()


def test_a_completed_step_is_never_run_again_by_the_recovery(b):
    r2, ran = b.go(continue_run=b.interrupted("advise"), **RESUME), b.ran()
    assert b.job("recover", r2) == b.job("recover", r2)          # câu trả lời đã lưu: chỉ đọc, gọi lại ra y hệt
    for step in ("propose", "implement-1"):
        assert b.session(r2, step).endswith("(advice_open)")
    assert b.session(r2, "implement-2", work("rest")) is None
    for step in ("propose", "implement-1"):
        assert b.session(r2, step, work("again")).endswith("(wrong_step)")     # hai sổ nói trước cả dấu bước
    assert b.session(r2, "implement-2", work("again")).endswith("(writer_claimed)")     # hai sổ nói trước cả dấu bước
    assert b.ran() == ran + 1 and sh(b.wt, "log", "-1", "--format=%s") == "rest"


def test_a_claim_that_is_not_durable_opens_no_session_and_ends_the_recovery(b):
    r2, ran, real = b.go(continue_run=b.interrupted("advise"), **RESUME), b.ran(), os.fsync

    def syncing(fd):
        if os.readlink(f"/proc/self/fd/{fd}").endswith("step-implement-2.claimed"):
            raise OSError(errno.EIO, "Input/output error")
        return real(fd)
    with b.monkeypatch.context() as m:
        m.setattr(os, "fsync", syncing)
        assert b.session(r2, "implement-2", work("rest")) == "the step claim is not durable; no session was started"
    assert b.ran() == ran
    assert b.session(r2, "implement-2", work("rest")).endswith("(not_settled)")
    cao_state(b.hs, r2, "failed")
    b.hs.clock.now += 1
    finalize.finalize(gateway.BOOK, r2, now=b.hs.clock.now, result_of=gateway._result_file)
    b.refused(r2, "writer_claimed")


def test_a_writer_that_was_not_proven_to_stop_is_not_reviewed_or_continued(b):
    r2 = b.go(continue_run=b.interrupted("advise"), **RESUME)
    real = advisory.record_settled

    def full(*a):
        raise OSError(errno.ENOSPC, "No space left on device")
    b.monkeypatch.setattr(advisory, "record_settled", full)
    r = b.play(r2, does={"implement-2": work("rest")})
    b.monkeypatch.setattr(advisory, "record_settled", real)
    assert r.out["status"] == "escalated:advice_parked" and r.ids == ["implement-2"] and "check" not in r.jobs
    assert sh(b.wt, "log", "-1", "--format=%s") == "rest"        # commit còn nguyên
    b.refused(r2, "writer_claimed")


def lose(b, what: str) -> None:
    """Bằng chứng đã ghim mất sau khi kế hoạch được duyệt."""
    if what == "chain-folder":
        shutil.rmtree(b.dir)
        return
    shutil.rmtree(b.dir / b.chain)
    if what == "empty-ledger":          # sổ hợp lệ, đúng kế hoạch, nhưng chưa ai hỏi gì
        qr.create(b.dir, b.chain, mode="host", advice_roles=[advisory.REVIEWER],
                  plan_digest=advisory.plan_digest(runs.book_read(gateway.BOOK, b.chain)))


@pytest.mark.parametrize("what", ["both-ledgers", "chain-folder", "empty-ledger"])
def test_a_recovery_whose_evidence_is_gone_opens_no_session(b, what):
    """Mất hai sổ không phải là "chưa từng hỏi": không phiên, không dấu bước, không soát, không kiểm."""
    r2 = b.go(continue_run=b.interrupted("advise"), **RESUME)
    ran, head = b.ran(), sh(b.wt, "rev-parse", "HEAD")
    assert b.job("recover", r2)["advice"] == TIP
    lose(b, what)
    for step in ("implement-2", "implement-1", "propose"):
        assert b.session(r2, step, work("rest")).endswith("(evidence_lost)")
    assert not (b.dir / "step-implement-2.claimed").exists()
    for job in ("snapshot", "check"):
        assert b.job(job, r2)["error"].endswith("(evidence_lost)")
    assert b.ran() == ran and sh(b.wt, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("when", ["before-the-writer", "during-the-writer"])
def test_a_recovery_that_loses_its_evidence_is_never_approved_and_keeps_its_worktree(b, wf, when):  # noqa: F811
    r2 = b.go(continue_run=b.interrupted("advise"), **RESUME)
    ran, real, does = b.ran(), wf.gate, work("rest")

    def gate(job, *a, **kw):
        reply = real(job, *a, **kw)
        if job == "recover":
            lose(b, "both-ledgers")
        return reply
    wrote = when == "during-the-writer"
    if wrote:
        r = b.play(r2, does={"implement-2": does + f"\nrm -rf {b.dir / b.chain}"})
        assert r.out["status"] == "escalated:advice_parked" and r.ids == ["implement-2"] and "check" not in r.jobs
    else:                               # cổng không cho mở phiên: bước hỏng, và run hỏng theo
        b.monkeypatch.setattr(wf, "gate", gate)
        with pytest.raises(wf.ShimHTTPError, match="evidence_lost"):
            b.play(r2, does={"implement-2": does})
        cao_state(b.hs, r2, "failed")
        b.hs.clock.now += 1
    b.refused(r2, "evidence_lost")
    assert b.ran() == ran + wrote and sh(b.wt, "log", "-1", "--format=%s") == ("rest" if wrote else "half")
    assert runs.book_read(gateway.BOOK, r2)["host"]["final"]["kept_worktrees"] is True


def test_a_finished_recovery_is_not_run_again_when_only_its_claim_is_gone(b):
    """Hai sổ nói người làm đã xong mà dấu bước mất: không mở lại. Bước sau của run vẫn được."""
    r2 = b.go(continue_run=b.interrupted("advise"), **RESUME)
    assert b.session(r2, "implement-2", work("rest")) is None
    ran = b.ran()
    assert b.job("snapshot", r2)["ok"]
    (b.dir / "step-implement-2.claimed").unlink()
    assert b.session(r2, "implement-2", work("again")).endswith("(writer_claimed)")
    assert b.ran() == ran and not (b.dir / "step-implement-2.claimed").exists()
    f = gateway.BOOK / f"{r2}.json"                              # người làm đã xong không phải attempt được duyệt
    row = json.loads(f.read_text())
    pin = json.loads(row["inputs"]["advice_resume"])
    pin["linked"]["attempt_id"] = "implement-2-ffffffffffffffff"
    row["inputs"]["advice_resume"] = json.dumps(pin)
    f.write_text(json.dumps(row))
    assert b.job("snapshot", r2)["error"].endswith("(stale)")


def test_no_writer_the_chain_already_had_is_opened_again_after_the_recovery(b, wf):  # noqa: F811
    """AB-QA2B-R1: dấu bước mất mà biên nhận còn thì `propose`, `implement-1` và mọi người làm đã xong vẫn không mở lại."""
    r1 = b.go(objective="O", criteria="C", max_rounds=3, **PICKS)
    b.play(r1, does={"implement-1": work("half")}, die="advise")
    b.chain, b.wt, b.dir = r1, runs.RUNS_ROOT / r1 / WS, hostexec.PRIVATE / f"{r1}.d"
    r2 = b.go(continue_run=r1, **RESUME)
    real, checked = wf.gate, []

    def replay(done: list[str]) -> None:
        for step in done:
            (b.dir / f"step-{step}.claimed").unlink(missing_ok=True)
        before = b.kept()
        for step in done:
            error = b.session(r2, step, work("again"))
            assert error and error.endswith("(writer_claimed)" if step in ("implement-2", "implement-3") else "(wrong_step)")
        assert b.kept() == before                                # không dấu mới, không phiên, worktree y nguyên
        for name, code in (("settled-implement-1.json", "(not_settled)"), (f"{r1}/ledger.json", "(missing)")):
            f = b.dir / name
            f.rename(f.with_name("gone"))
            assert b.session(r2, "implement-1", work("again")).startswith("the advice turn was refused")
            assert b.job("snapshot", r2)["error"].endswith(code)
            f.with_name("gone").rename(f)
        assert b.kept() == before

    def gate(job, *a, **kw):
        if job == "snapshot":                                    # ngay sau mỗi người làm, run còn chạy
            checked.append(job)
            replay(["implement-1", "propose", *(f"implement-{n}" for n in range(2, 2 + len(checked)))])
        return real(job, *a, **kw)
    b.monkeypatch.setattr(wf, "gate", gate)
    r = b.play(r2, {"review-2": "Broken.\nVERDICT: REQUEST_CHANGES"},
               {"implement-2": work("rest"), "implement-3": work("fix")})
    assert r.ids == ["implement-2", "review-2", "implement-3", "review-3"] and len(checked) == 2
    assert r.out["status"] == "approved" and r.jobs[-2:] == ["check", "finish"]
    assert sh(b.wt, "log", "-1", "--format=%s") == "fix"


# --- mọi đường cũ ---------------------------------------------------------------------------------------------------

def test_an_owner_question_still_needs_the_owners_answer(b):
    r1 = b.go(objective="O", criteria="C", **PICKS)
    r = b.play(r1, {"implement-1": "NEEDS_INPUT: Which name?"}, {"implement-1": work("half")})
    assert r.out["status"] == "escalated:needs_input" and b.status(r1)["reason"] == "no_question"
    with pytest.raises(gateway.Refused, match="open question of this work"):
        b.plan(continue_run=r1, **RESUME)
    for bad in ({"answer": "A"}, {"objective": "x"}):
        with pytest.raises(gateway.Refused):
            b.plan(continue_run=r1, **RESUME, **bad)
    with pytest.raises(gateway.Refused):
        b.plan(objective="O", criteria="C", **RESUME)
    r2 = b.go(continue_run=r1, answer="Keep it.")
    assert "advice_resume" not in b.hs.c.submitted[-1] and "Keep it." in b.hs.c.submitted[-1]["decisions"]
    assert b.play(r2, {}, {"implement-1": work("rest")}).ids[:3] == ["propose", "review-proposal", "implement-1"]


def test_a_box_workspace_and_a_run_without_advice_know_nothing_of_this(b, state):  # noqa: F811
    with pytest.raises(gateway.Refused, match="only available on host workspaces"):
        gateway.start_workflow(workspace="demo", continue_run="wf-1", **RESUME)
    cfg = json.loads((state.root / "gateway.json").read_text())["workspaces"]["cl"]
    set_workspaces(state, cl={k: v for k, v in cfg.items() if k != "advice"})
    r1 = b.go(objective="O", criteria="C", **PICKS)
    assert not {"advice", "advice_resume"} & b.hs.c.submitted[-1].keys()
    r = b.play(r1, does={"implement-1": work("half")}, says={"review-1": "Hm."})
    assert r.out["status"] == "escalated:no_verdict" and "advice" not in r.out
    assert "advice_resume" not in gateway.get_workflow_status(run_id=r1)


@pytest.mark.parametrize("bad", [{"advice_resume": "x"}, {"advice_resume": "[]"},
                                 {"advice_resume": '{"state": "done", "step": "implement-1"}'},
                                 {"advice_resume": '{"state": "resolved", "step": "propose"}'},
                                 {"advice_resume": '{"state": "resolved", "step": "implement-1"}', "continue_of": "", "branch": ""}])
def test_the_script_refuses_a_bad_pin_before_any_step(wf, monkeypatch, bad):  # noqa: F811
    monkeypatch.setattr(wf, "get_inputs", lambda: {
        "objective": "O", "criteria": "C", "mode": "host", "repos": json.dumps({WS: "a" * 40}), "primary": WS,
        "continue_of": "wf-0", "branch": "agent/wf-0", **bad})
    for name in ("step", "gate"):
        monkeypatch.setattr(wf, name, lambda *a, **k: pytest.fail("something ran"))
    with pytest.raises(ValueError, match="advice_resume"):
        wf.main()
