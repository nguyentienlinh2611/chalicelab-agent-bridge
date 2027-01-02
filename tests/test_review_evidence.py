"""AB-PAR-2F: bằng chứng duyệt do cổng cấp. Câu trả lời của cổng là hàm giả, `transport` chỉ trả chữ dựng sẵn, mọi tệp ở tmp_path;
fixture `no_push` (dùng chung với test_delivery_ledger) làm hỏng test nào sinh ra lệnh push, fetch hay clone."""
import copy
import json
import os
import threading
from dataclasses import asdict, replace
from pathlib import Path

import pytest
from test_admission import H, NOW
from test_delivery_ledger import (APP, LIB, RUN, SECRET, YES, commit, make, no_push,  # noqa: F401 — hai fixture dùng chung
                                  Refused)

from agent_bridge import delivery, hostexec, review_store
from agent_bridge import delivery_ledger as dl
from agent_bridge import review_evidence as rv

TOP = Path(__file__).parents[1]


def says(verdict="APPROVE", **over):
    """Cổng giả: câu trả lời của đúng phiếu được hỏi, trừ các trường trong `over`."""
    return lambda ticket: rv.GateResult(replace(ticket, **over), verdict, "gate", H)


class Gate:
    def __init__(self, rig):
        self.rig, self.root, self.entry = rig, rig.root, rig.entry
        self.file = self.root / "review-evidence" / "review-evidence.json"
        rv.create(self.root)

    def issue(self, step="review-1", **kw):
        return rv.issue(self.root, kw.get("entry", self.entry), step, kw.get("expected", self.rig.want), now=NOW)

    def collect(self, ticket, answer=None, **kw):
        return rv.collect(self.root, kw.get("entry", self.entry), getattr(ticket, "attempt", ticket),
                          result_of=answer or says(), now=NOW)

    def approval(self, ticket, **kw):
        return rv.approval(self.root, kw.get("entry", self.entry), kw.get("step", ticket.step), ticket.attempt)

    def rows(self):
        return rv.load(self.root).doc["attempts"]

    def artifacts(self, step="review-1"):
        return {p.name for p in (hostexec.PRIVATE / review_store.ROOT / "cl" / RUN / step).glob("att-*")}


@pytest.fixture
def g(make):  # noqa: F811
    return Gate(make())


@pytest.fixture
def two(make):  # noqa: F811
    return Gate(make(APP, LIB))


def refused(g, code, fn, *args, error=rv.ReviewEvidenceError, **how):
    before = g.file.read_bytes() if g.file.exists() else None
    with pytest.raises(error) as e:
        fn(*args, **how)
    assert getattr(e.value, "code", None) == code
    assert (g.file.read_bytes() if g.file.exists() else None) == before
    assert not any(x in str(e.value) for x in ("://", "SECRET", str(g.root)))


# --- đường đúng -----------------------------------------------------------------------------------------------------

def test_an_approved_attempt_gives_exactly_what_delivery_takes(two):
    t = two.issue()
    art = review_store.load(two.entry, "review-1", t.attempt, two.rig.want)["manifest"]
    assert asdict(t) == {"run_id": RUN, "workspace": "cl", "step": "review-1", "attempt": t.attempt, "repos": two.rig.want,
                         "manifest": rv.cp.digest(rv.cp._dump(art)), "content_digest": art["content_digest"]}
    refused(two, "not_approved", two.approval, t)
    two.collect(t)
    got = two.approval(t)
    assert got == {"version": 1, "workspace": "cl", "run_id": RUN, "step": "review-1", "attempt": t.attempt,
                   "verdict": "APPROVE", "content_digest": art["content_digest"], "repos": two.rig.want}
    assert delivery.prepare(two.entry, LIB, t.step, t.attempt, got).commit == two.rig.want[LIB]["commit"]
    d = two.rig
    d.approval = got
    d.record()
    assert dl.state_of(d.deliver(YES)) == "delivered" and len(d.calls) == 1
    assert two.file.stat().st_mode & 0o077 == 0


def test_the_gate_allocates_the_attempt_and_it_is_never_reused(g):
    a, b = g.issue(), g.issue()
    assert a.attempt != b.attempt and g.artifacts() == {a.attempt, b.attempt} == {r["attempt"] for r in g.rows()}


# --- chỉ lượt soát mã, chỉ đúng nội dung ----------------------------------------------------------------------------

@pytest.mark.parametrize("step", ["review-proposal", "advice-1", "propose", "implement-1", "review-0", "review-100", "review-1\n",
                                  "../review-1", None, 1])
def test_only_a_code_review_step_gets_an_attempt(g, step):
    refused(g, "not_code_review", g.issue, step)
    assert g.rows() == []


def test_an_attempt_is_bound_to_the_commit_and_tree_of_every_repository(two):
    good = two.rig.want
    for bad in ({APP: good[APP]}, {APP: good[LIB], LIB: good[APP]}, {**good, "x": good[APP]},
                {**good, LIB: {**good[LIB], "tree": good[APP]["tree"]}}, {**good, LIB: {**good[LIB], "commit": "a" * 40}}, None):
        refused(two, None, two.issue, expected=bad, error=Refused)
    commit(two.rig.wt[LIB], "later\n")
    refused(two, None, two.issue, error=Refused)
    assert two.rows() == []


def test_a_run_row_that_is_not_a_valid_host_run_is_refused(g):
    for entry in (None, {}, {**g.entry, "mode": "box"}, {**g.entry, "host": {}}):
        refused(g, "invalid", g.issue, entry=entry)


# --- chỉ câu trả lời của cổng cho đúng phiếu ------------------------------------------------------------------------

def test_only_a_typed_gate_result_is_read(g):
    t = g.issue()
    ready = {"version": 1, "workspace": "cl", "run_id": RUN, "step": t.step, "attempt": t.attempt, "verdict": "APPROVE",
             "content_digest": t.content_digest, "repos": t.repos}

    class Lookalike(rv.GateResult):
        pass

    def breaks(ticket):
        raise RuntimeError(SECRET)
    for answer, code in ((ready, "bad_result"), ("VERDICT: APPROVE", "bad_result"), (True, "bad_result"),
                         (asdict(says()(t)), "bad_result"), (Lookalike(t, "APPROVE", "gate", H), "bad_result"),
                         (rv.GateResult(asdict(t), "APPROVE", "gate", H), "result_mismatch"), (None, "no_result")):
        refused(g, code, g.collect, t, lambda ticket, a=answer: a)
    refused(g, "no_result", g.collect, t, breaks)
    for over in ({"verdict": "approve"}, {"verdict": None}, {"verdict": "VERDICT: APPROVE"}, {"source": SECRET}, {"digest": "x"}):
        refused(g, "bad_result", g.collect, t, lambda ticket, o=over: replace(says()(ticket), **o))
    refused(g, "not_approved", g.approval, t)
    g.collect(t)                                                # không câu nào ở trên dùng mất lượt


@pytest.mark.parametrize("over", [
    {"run_id": "wf-2"}, {"workspace": "other"}, {"step": "review-2"}, {"step": "review-proposal"}, {"attempt": "att-" + "0" * 32},
    {"manifest": H}, {"content_digest": H}, {"repos": {}}, {"repos": {APP: {"commit": "a" * 40, "tree": "b" * 40}}}], ids=str)
def test_a_result_for_anything_else_is_refused(g, over):
    t = g.issue()
    refused(g, "result_mismatch", g.collect, t, says(**over))
    refused(g, "not_approved", g.approval, t)


def test_a_result_for_other_content_of_one_repository_is_refused(two):
    t = two.issue()
    for field in ("commit", "tree"):
        repos = copy.deepcopy(t.repos)
        repos[LIB][field] = "a" * 40
        refused(two, "result_mismatch", two.collect, t, says(repos=repos))

    def edits(ticket):                                          # sửa chính phiếu được đưa cũng không đổi được sổ
        ticket.repos[LIB]["commit"] = "a" * 40
        return says()(ticket)
    refused(two, "result_mismatch", two.collect, t, edits)


def test_an_attempt_of_another_run_or_workspace_is_unknown(g):
    t = g.issue()
    for entry in ({**g.entry, "run_id": "wf-2"}, {**g.entry, "workspace": "other"}):
        refused(g, "unknown_attempt", g.collect, t, entry=entry)
        refused(g, "unknown_attempt", g.approval, t, entry=entry)
    for attempt in ("a1", "att-" + "0" * 32, None):             # `a1` có bản soát thật, nhưng không do sổ này cấp
        refused(g, "unknown_attempt", g.collect, attempt)
    g.collect(t)
    refused(g, "unknown_attempt", g.approval, t, step="review-2")
    refused(g, "invalid", g.issue, entry={**g.entry, "workspace": "other"})


# --- lượt mới nhất, một kết quả -------------------------------------------------------------------------------------

def test_an_older_attempt_can_neither_be_answered_nor_used(g):
    a, b = g.issue(), g.issue()
    refused(g, "superseded", g.collect, a)
    g.collect(b)
    g.approval(b)
    c = g.issue("review-2")                                     # cùng commit: lượt cũ vẫn hết giá trị
    refused(g, "superseded", g.approval, b)
    refused(g, "not_approved", g.approval, c)


def test_a_result_that_arrives_after_a_newer_attempt_is_late(g):
    a, newer = g.issue(), []

    def slow(ticket):
        newer.append(g.issue())
        return says()(ticket)
    with pytest.raises(rv.ReviewEvidenceError) as e:
        g.collect(a, slow)
    assert e.value.code == "superseded" and [r["result"] for r in g.rows()] == [None, None]
    g.collect(newer[0])


@pytest.mark.parametrize("first, then", [("APPROVE", "APPROVE"), ("APPROVE", "REQUEST_CHANGES"), ("REQUEST_CHANGES", "APPROVE")])
def test_the_first_result_stays_and_every_other_is_refused(g, first, then):
    t = g.issue()

    def overtaken(ticket):                                      # hai câu trả lời cùng đang bay
        g.collect(t, says(first))
        return says(then)(ticket)
    with pytest.raises(rv.ReviewEvidenceError) as e:
        g.collect(t, overtaken)
    assert e.value.code == "already_recorded" and g.rows()[0]["result"]["verdict"] == first
    asked = []
    refused(g, "already_recorded", g.collect, t, asked.append)
    assert asked == []
    if first == "APPROVE":
        assert g.approval(t)["verdict"] == "APPROVE"
    else:
        refused(g, "not_approved", g.approval, t)


def test_nobody_can_ask_again_until_it_says_yes(g):
    g.collect(g.issue("review-2"), says("REQUEST_CHANGES"))
    for step in ("review-2", "review-1"):
        refused(g, "step_closed", g.issue, step)
    assert g.artifacts() == set() and len(g.artifacts("review-2")) == 1     # bị từ chối thì không xuất bản gì
    g.collect(g.issue("review-10"))                             # so theo số, không theo chữ


def test_attempts_issued_at_the_same_time_leave_one_latest(g):
    got = []
    threads = [threading.Thread(target=lambda: got.append(g.issue())) for _ in range(3)]
    [t.start() for t in threads], [t.join() for t in threads]
    last = g.rows()[-1]["attempt"]
    assert len(got) == len(g.rows()) == 3
    for t in got:
        g.collect(t) if t.attempt == last else refused(g, "superseded", g.collect, t)


# --- bản soát và sổ bị hỏng, tiến trình chết ------------------------------------------------------------------------

def test_an_approval_needs_the_artifact_it_was_given_for(g):
    t = g.issue()
    g.collect(t)
    art = hostexec.PRIVATE / review_store.ROOT / "cl" / RUN / "review-1" / t.attempt
    manifest = art / "manifest.json"
    good, doc = manifest.read_bytes(), json.loads(manifest.read_bytes())
    doc["report"] = {}                                          # kho không thấy: danh tính và nội dung vẫn khớp
    manifest.write_bytes(json.dumps(doc, sort_keys=True).encode())
    refused(g, "artifact_changed", g.approval, t)
    manifest.write_bytes(good)
    g.approval(t)
    f = next(p for p in (art / "content").rglob("*") if p.is_file())
    f.chmod(0o600), f.write_bytes(b"other")
    refused(g, None, g.approval, t, error=Refused)
    art.rename(art.with_name("gone"))
    refused(g, None, g.approval, t, error=Refused)


def sealed(raw, edit):
    doc = json.loads(raw)
    doc.pop("checksum")
    edit(doc["attempts"], doc)
    return rv._bytes(doc)


DAMAGE = {
    "empty": (lambda raw: b"", "malformed"), "cut": (lambda raw: raw[:-30], "malformed"),
    "edited": (lambda raw: raw.replace(b"REQUEST_CHANGES", b"APPROVE"), "malformed"),
    "version": (lambda raw: raw.replace(b'"version": 1', b'"version": 2'), "unknown_version"),
    "twice": (lambda raw: sealed(raw, lambda a, d: a.append(copy.deepcopy(a[1]))), "malformed"),
    "older answered": (lambda raw: sealed(raw, lambda a, d: a[0].update(result=a[1]["result"])), "malformed"),
    "answer before issue": (lambda raw: sealed(raw, lambda a, d: a[1]["result"].update(seq=1)), "malformed"),
    "ahead": (lambda raw: sealed(raw, lambda a, d: a[1]["result"].update(seq=99)), "malformed"),
    "step back": (lambda raw: sealed(raw, lambda a, d: a[0].update(step="review-9")), "malformed"),
    "proposal": (lambda raw: sealed(raw, lambda a, d: a[1].update(step="review-proposal")), "malformed"),
    "two workspaces": (lambda raw: sealed(raw, lambda a, d: a[0].update(workspace="x")), "malformed"),
    "no repository": (lambda raw: sealed(raw, lambda a, d: a[1].update(repos={})), "malformed"),
}


def test_a_damaged_or_missing_ledger_is_refused_and_left_alone(g):
    g.issue()
    t = g.issue()
    g.collect(t, says("REQUEST_CHANGES"))
    good = g.file.read_bytes()
    for name, (damage, code) in DAMAGE.items():
        g.file.write_bytes(damage(good))
        assert g.file.read_bytes() != good, name
        for step, args in ((g.issue, ["review-2"]), (g.collect, [t]), (g.approval, [t])):
            refused(g, code, step, *args)
        refused(g, "exists", rv.create, g.root)
    g.file.unlink()
    for step, args in ((g.issue, ["review-2"]), (g.collect, [t]), (g.approval, [t])):
        refused(g, "missing", step, *args)
    refused(g, "lost", rv.create, g.root)
    (g.root / "aside").write_bytes(good)
    g.file.symlink_to(g.root / "aside")
    refused(g, "unsafe_path", g.approval, t)


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("step", ["issue", "collect"])
def test_a_crash_leaves_the_old_or_the_new_ledger_and_can_be_replayed(g, step, when):
    t = g.issue() if step == "collect" else None
    real = os.replace

    def dying(*args, **how):
        if when == "after":
            real(*args, **how)
        os._exit(9)
    pid = os.fork()
    if pid == 0:
        os.replace = dying
        try:
            g.collect(t) if t else g.issue()
        finally:
            os._exit(1)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 9
    if step == "issue":
        assert len(g.artifacts()) == 1 and len(g.rows()) == (when == "after")      # bản soát mồ côi không phải lượt đã cấp
        lost = next(iter(g.artifacts()))
        t = g.issue()
        refused(g, "superseded" if when == "after" else "unknown_attempt", g.collect, lost)
        g.collect(t)
    elif when == "before":
        refused(g, "not_approved", g.approval, t)
        g.collect(t)
    else:
        refused(g, "already_recorded", g.collect, t, says("REQUEST_CHANGES"))
    assert g.approval(t)["attempt"] == t.attempt


def test_a_full_ledger_still_takes_the_result_of_an_issued_attempt(g, monkeypatch):
    size = len(g.file.read_bytes())
    monkeypatch.setattr(rv, "RESERVE", 2_000)
    monkeypatch.setattr(rv, "LEDGER_MAX", size + 3_000)
    t = g.issue()
    refused(g, "too_large", g.issue)
    g.collect(t)
    g.approval(t)


# --- chưa nối -------------------------------------------------------------------------------------------------------

def test_only_the_unwired_gate_uses_this_module():
    """Mặc định tắt: `gated_delivery.py` (AB-PAR-2H) cũng chưa ai nhập (test_gated_delivery). Bước nối vào luồng thật
    (docs/architecture.md, AB-PAR-2F) bỏ test này."""
    users = [str(p.relative_to(TOP)) for top in ("src", "deploy") for p in (TOP / top).rglob("*")
             if p.is_file() and "__pycache__" not in p.parts and p.name != "review_evidence.py"
             and b"review_evidence" in p.read_bytes()]
    assert users == ["src/agent_bridge/gated_delivery.py"]
