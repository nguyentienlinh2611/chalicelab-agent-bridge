"""AB-PAR-2H: khoá duyệt nguyên tử trước khi giao. Ngoại tuyến: câu trả lời của cổng và `transport` là hàm giả, mọi tệp ở tmp_path, và
`no_push` (dùng chung với test_delivery_ledger) làm hỏng test nào sinh ra lệnh push, fetch hay clone.

Các cuộc đua không dựa vào giờ: bên này chỉ đi tiếp khi kernel (`/proc/locks`) nói bên kia đang đứng chờ đúng khoá đó. `WAIT` chỉ là hạn
để một test hỏng thì dừng, không phải khoảng chờ."""
import contextlib
import fcntl
import inspect
import json
import os
import shutil
import signal
import threading
import time
from pathlib import Path

import pytest
from test_admission import NOW, plan
from test_delivery_ledger import (APP, LIB, NO, RUN, SECRET, TIMEOUT, YES, Refused, breaks, commit, git,  # noqa: F401
                                  make, no_push)
from test_review_evidence import Gate, says

from agent_bridge import admission as ad
from agent_bridge import delivery, gated_delivery, hostexec, review_store
from agent_bridge import delivery_ledger as dl
from agent_bridge import review_evidence as rv

TOP = Path(__file__).parents[1]
WAIT = 10                       # giây
REVIEW, ADMISSION, DELIVERY = "review-evidence", "admission", "delivery"
GUARD = "guard"                 # khoá riêng của run `wf-1` (AB-PAR-2I); ba tên kia là khoá của cả sổ
EvidenceError, LedgerError, AdmissionError = rv.ReviewEvidenceError, dl.DeliveryLedgerError, ad.AdmissionError


class Gated(Gate):
    """Cổng giả của test_review_evidence, giao qua cửa mới. `calls`: mọi lần `transport` thật sự được gọi."""

    def __init__(self, rig):
        super().__init__(rig)
        self.calls, self.states, self.wt = [], rig.states, rig.wt

    def approved(self, step="review-1"):
        t = self.issue(step)
        self.collect(t)
        return t

    def _args(self, t, kw):
        mine = {"grant": self.rig.grant, "entry": self.entry, "repo": APP, "step": t.step, "attempt": t.attempt} | kw
        return [self.root, *(mine[k] for k in ("grant", "entry", "repo", "step", "attempt"))]

    def record(self, t, **kw):
        return gated_delivery.record(*self._args(t, kw), now=NOW)

    def deliver(self, t, via=YES, **kw):
        def transport(argv, env, timeout):
            self.calls.append(argv[-1])
            return via(argv, env, timeout)
        return gated_delivery.deliver(*self._args(t, kw), transport=transport, now=NOW)

    def ledger(self, name) -> Path:
        return self.root / name / f"{name}.json"

    def artifact(self, t) -> Path:
        return hostexec.PRIVATE / review_store.ROOT / "cl" / RUN / t.step / t.attempt


@pytest.fixture
def g(make):  # noqa: F811
    return Gated(make())


@pytest.fixture
def two(make):  # noqa: F811
    return Gated(make(APP, LIB))


def refused(g, code, fn, *args, error=EvidenceError, **how):
    """Từ chối đúng kiểu và mã; ba sổ nguyên từng byte, `transport` không được gọi, lời từ chối không mang gì riêng."""
    files = [g.ledger(n) for n in (REVIEW, ADMISSION, DELIVERY)]
    before, calls = [f.read_bytes() if f.exists() else None for f in files], len(g.calls)
    with pytest.raises(error) as e:
        fn(*args, **how)
    assert getattr(e.value, "code", None) == code
    assert [f.read_bytes() if f.exists() else None for f in files] == before and len(g.calls) == calls
    assert not any(x in str(e.value) for x in ("://", "SECRET", g.rig.grant.token, str(g.root)))


def both(g, t, code, *, error=EvidenceError, **over):
    """Không giao được lần đã ghi (`app`), và không ghi được lần mới (`lib`)."""
    refused(g, code, g.deliver, t, error=error, **over)
    refused(g, code, g.record, t, error=error, **{"repo": LIB} | over)


# --- khoá, luồng và tiến trình --------------------------------------------------------------------------------------

def until(ready):
    end = time.monotonic() + WAIT
    while not ready():
        assert time.monotonic() < end, "the other side never got there"
        time.sleep(0.002)


def lockfile(g, name) -> Path:
    return g.root / REVIEW / f"run-{RUN}.lock" if name == GUARD else g.root / name / rv.cp._LOCK


def waits(g, name) -> int:
    """Bao nhiêu bên đang đứng chờ khoá `name`, theo kernel."""
    inode = f":{lockfile(g, name).stat().st_ino}"
    return sum(ln.split()[1] == "->" and any(w.endswith(inode) for w in ln.split())
               for ln in Path("/proc/locks").read_text().splitlines())


@contextlib.contextmanager
def locked(g, name, how=fcntl.LOCK_EX):
    with open(lockfile(g, name), "rb") as f:
        fcntl.flock(f, how)
        yield


def free(g, name) -> bool:
    try:
        with locked(g, name, fcntl.LOCK_EX | fcntl.LOCK_NB):
            return True
    except BlockingIOError:
        return False


class Bg(threading.Thread):
    def __init__(self, fn, *args, **how):
        super().__init__(daemon=True)
        self.call, self.got, self.error = lambda: fn(*args, **how), None, None
        self.start()

    def run(self):
        try:
            self.got = self.call()
        except BaseException as e:  # noqa: BLE001 — `end` ném lại
            self.error = e

    def end(self):
        self.join(WAIT)
        assert not self.is_alive(), "deadlock"
        if self.error:
            raise self.error
        return self.got


class Issuer:
    """Tiến trình cổng thứ hai, sinh ra khi chưa ai giữ khoá nào. `go` thì nó cấp phiếu `review-2`, rồi thoát với mã là trạng thái của
    lần giao nó thấy ngay sau đó."""
    SEEN = ("pending", "attempted", "ambiguous", "delivered", "rejected")

    def __init__(self, g):
        self.g, self.code = g, None
        r, self.w = os.pipe()
        self.pid = os.fork()
        if self.pid == 0:
            code = 99
            try:
                os.close(self.w)
                if os.read(r, 1):
                    g.issue("review-2")
                    code = self.SEEN.index(g.states()[0])
            finally:
                os._exit(code)
        os.close(r)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        os.close(self.w)
        if not self.done():
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)

    def done(self) -> bool:
        if self.code is None and (got := os.waitpid(self.pid, os.WNOHANG))[0]:
            self.code = os.waitstatus_to_exitcode(got[1])
        return self.code is not None

    def go(self) -> bool:
        """Bảo nó cấp phiếu; True khi nó phải đứng chờ khoá của run, False khi nó đã cấp xong."""
        os.write(self.w, b"x")
        until(lambda: self.done() or waits(self.g, GUARD))
        return not self.done()

    def end(self) -> str:
        until(self.done)
        return self.SEEN[self.code]


# --- cửa giao -------------------------------------------------------------------------------------------------------

def test_neither_call_takes_an_approval_or_a_verdict():
    same = ["root", "grant", "entry", "repo", "step", "attempt"]
    assert list(inspect.signature(gated_delivery.record).parameters) == [*same, "handoff", "now"]
    assert list(inspect.signature(gated_delivery.deliver).parameters) == [*same, "transport", "now"]


def test_the_latest_approval_is_bound_and_sent_once(two):
    t = two.approved()
    b = two.record(t)["binding"]
    assert two.record(t)["binding"] == b and two.states() == ["pending"]
    assert b["approval"] == rv.cp.digest(rv.cp._dump(two.approval(t))) and (b["step"], b["attempt"]) == (t.step, t.attempt)
    assert {n: {k: r[k] for k in ("commit", "tree")} for n, r in b["repos"].items()} == two.rig.want
    r = two.deliver(t)
    sends = [e["send"] for e in r["events"]]
    assert dl.state_of(r) == "delivered" and sends[0] is None and sends[1] == sends[2] is not None
    assert two.calls == [f"{two.rig.want[APP]['commit']}:refs/heads/agent/{RUN}"]
    refused(two, "wrong_state", two.deliver, t, error=LedgerError)
    two.record(t, repo=LIB), two.deliver(t, repo=LIB)
    assert two.states() == ["delivered"] * 2 and len(two.calls) == 2


def test_an_approval_extracted_earlier_is_worth_nothing_here(g):
    t = g.approved()
    g.record(t)
    old = g.approval(t)
    g.issue("review-2")
    refused(g, "superseded", g.deliver, t)
    assert g.states() == ["pending"]
    g.rig.approval = old        # đường cũ (chưa ai gọi) không đổi: nó vẫn nhận dict đó, và đây là khoảng hở mà cửa mới đóng
    assert dl.state_of(g.rig.deliver()) == "delivered"


def test_only_the_latest_approved_attempt_of_exactly_this_run_is_taken(two):
    t = two.approved()
    two.record(t)
    both(two, t, "unknown_attempt", step="review-2")
    for attempt in ("att-" + "0" * 32, "a1", None):             # `a1` có bản soát thật, nhưng không do sổ soát cấp
        both(two, t, "unknown_attempt", attempt=attempt)
    for over in ({"run_id": "wf-2"}, {"workspace": "other"}):
        both(two, t, "unknown_attempt", entry={**two.entry, **over})
    both(two, t, "invalid", entry=None)
    both(two, t, None, error=Refused, repo="nope")
    newer = two.issue("review-2")
    both(two, t, "superseded")
    both(two, newer, "not_approved")                            # chưa có câu trả lời
    two.collect(newer, says("REQUEST_CHANGES"))
    both(two, t, "superseded")
    both(two, newer, "not_approved")
    assert two.states() == ["pending"] and two.calls == []


def test_a_newer_approval_of_the_same_commit_does_not_take_over_the_record(g):
    """Giới hạn đã biết: lần giao đứng lại ở `pending` tới khi có lối ra của người vận hành. Không gửi gì."""
    t = g.approved()
    g.record(t)
    newer = g.approved("review-2")
    refused(g, "superseded", g.deliver, t)
    for step in (g.record, g.deliver):
        refused(g, "binding_conflict", step, newer, error=LedgerError)
    assert g.states() == ["pending"]


# --- mọi repo của run, xét trong khoá ngay trước khi ghi ------------------------------------------------------------

def _edit_manifest(g, t):
    f = g.artifact(t) / "manifest.json"
    f.write_text(json.dumps(json.loads(f.read_bytes()) | {"report": {}}, sort_keys=True))      # kho soát không thấy


def _edit_content(g, t):
    f = next(p for p in (g.artifact(t) / "content" / LIB).rglob("*") if p.is_file())
    f.chmod(0o600), f.write_bytes(b"other")


def _stage(g, t):
    (g.wt[LIB] / "new").write_text("x")
    git(g.wt[LIB], "add", "new")


# Luôn đổi `lib`, còn thứ được giao là `app`.
CHANGES = {
    "commit": (lambda g, t: commit(g.wt[LIB], "later\n"), None, Refused),
    "edited": (lambda g, t: (g.wt[LIB] / "f").write_text("x"), None, Refused),
    "untracked": (lambda g, t: (g.wt[LIB] / "new").write_text("x"), None, Refused),
    "staged": (_stage, None, Refused),
    "no worktree": (lambda g, t: shutil.rmtree(g.wt[LIB]), None, Refused),
    "content": (_edit_content, None, Refused),
    "manifest": (_edit_manifest, "artifact_changed", EvidenceError),
    "no artifact": (lambda g, t: g.artifact(t).rename(g.artifact(t).with_name("gone")), None, Refused),
    "no evidence": (lambda g, t: g.ledger(REVIEW).unlink(), "missing", EvidenceError),
}


@pytest.mark.parametrize("change", ["staged", "no worktree", "no artifact"])
def test_any_repository_that_changed_after_the_record_stops_every_other(two, change):
    t, (edit, code, error) = two.approved(), CHANGES[change]
    two.record(t)
    edit(two, t)
    both(two, t, code, error=error)


@pytest.mark.parametrize("op", ["record", "deliver"])
@pytest.mark.parametrize("lock, change", [(DELIVERY, c) for c in ("commit", "edited", "untracked", "content", "manifest", "no evidence")]
                         + [(ADMISSION, c) for c in ("commit", "edited")])
def test_what_changes_while_the_call_waits_for_a_ledger_is_seen(two, op, lock, change):
    """Phép kiểm chạy SAU khi có đủ khoá: người gọi đã đứng chờ, `lib` đổi, rồi khoá mới được nhả."""
    t, (edit, code, error) = two.approved(), CHANGES[change]
    if op == "deliver":
        two.record(t)
    with locked(two, lock):
        call = Bg(getattr(two, op), t)
        until(lambda: waits(two, lock))
        edit(two, t)
    with pytest.raises(error) as e:
        call.end()
    assert getattr(e.value, "code", None) == code
    assert two.states() == ["pending"] * (op == "deliver") and two.calls == []


@pytest.mark.parametrize("change", ["commit", "edited", "no evidence"])
def test_what_changes_between_the_claim_and_the_transport_sends_nothing(two, monkeypatch, change):
    """`attempted` đã bền, repo bare riêng đã dựng: vẫn nhìn lại lần cuối. Không gửi, không thử lại, không nhả."""
    t, edit, real = two.approved(), CHANGES[change][0], delivery._claim
    two.record(t)
    monkeypatch.setattr(delivery, "_claim", lambda *a: (real(*a), edit(two, t)))
    assert dl.state_of(two.deliver(t)) == "ambiguous" and two.calls == []
    assert two.rig.last()["events"][1]["by"] == "claim"
    with pytest.raises((Refused, EvidenceError)):
        two.deliver(t)
    assert two.calls == [] and two.states() == ["ambiguous"]


def _claim_of_another(field):
    """Sổ vẫn hợp lệ và vẫn `attempted`, nhưng lần gửi trong đó mang mã hay fence khác."""
    def edit(f, before):
        doc = dl._parse(f.read_bytes())
        first, claim = doc["records"][0]["events"]
        claim[field] = {"send": "0" * 32, "fence": first["fence"]}[field]
        f.write_bytes(dl._bytes(doc))
    return edit


@pytest.mark.parametrize("edit, code, left", [
    (lambda f, before: f.unlink(), "missing", None),
    (lambda f, before: f.write_bytes(f.read_bytes()[:-9]), "malformed", None),
    (lambda f, before: f.write_bytes(before), "wrong_state", "pending"),
    (_claim_of_another("send"), "wrong_state", "attempted"),
    (_claim_of_another("fence"), None, "ambiguous"),            # bước ghi kết quả chỉ so mã lần gửi, nên ghi được là không rõ
], ids=["lost", "damaged", "put back to before the claim", "another send", "another fence"])
def test_a_delivery_ledger_that_lost_this_claim_before_the_transport_sends_nothing(g, monkeypatch, edit, code, left):
    """`attempted` đã bền và repo bare riêng đã dựng, rồi sổ giao mất, hỏng hay không còn giữ đúng lần gửi này."""
    t, f, real, seen = g.approved(), g.ledger(DELIVERY), delivery._claim, []
    g.record(t)
    before, new = f.read_bytes(), g.rig.takeover()

    def then_edit(*args):
        real(*args)
        seen.append(g.states())
        edit(f, before)
    monkeypatch.setattr(delivery, "_claim", then_edit)
    with pytest.raises(LedgerError) if code else contextlib.nullcontext() as e:
        g.deliver(t, grant=new)
    assert g.calls == [] and seen == [["attempted"]] and (code is None or e.value.code == code)
    assert f.exists() == (code != "missing") and (left is None or g.states() == [left])
    monkeypatch.setattr(delivery, "_claim", real)
    if left == "pending":                                       # sổ đã quên, nhưng dấu giữ chỗ của `delivery.py` thì không
        assert dl.state_of(g.deliver(t, grant=new)) == "ambiguous"
    else:
        refused(g, code or "wrong_state", g.deliver, t, error=LedgerError, grant=new)
    assert g.calls == []


def test_a_lost_or_damaged_ledger_of_any_kind_stops_both(two):
    t = two.approved()
    two.record(t)
    for name, error in ((REVIEW, EvidenceError), (ADMISSION, AdmissionError), (DELIVERY, LedgerError)):
        f = two.ledger(name)
        good = f.read_bytes()
        f.write_bytes(good[:-9])
        both(two, t, "malformed", error=error)
        f.unlink()
        both(two, t, "missing", error=error)
        f.write_bytes(good), f.chmod(0o600)
    assert two.states() == ["pending"] and dl.state_of(two.deliver(t)) == "delivered"


# --- phiếu mới và lần gửi: luôn có thứ tự ---------------------------------------------------------------------------

def test_an_issue_that_came_first_stops_the_older_send(g, monkeypatch):
    t, real = g.approved(), review_store.publish
    g.record(t)
    inside, go = threading.Event(), threading.Event()

    def slow(*args):
        inside.set()
        assert go.wait(WAIT)
        return real(*args)
    monkeypatch.setattr(review_store, "publish", slow)
    issue = Bg(g.issue, "review-2")
    assert inside.wait(WAIT)                                    # phiếu mới đang được cấp, chưa vào sổ
    send = Bg(g.deliver, t)
    until(lambda: waits(g, GUARD))
    go.set()
    issue.end()
    with pytest.raises(EvidenceError) as e:
        send.end()
    assert e.value.code == "superseded" and g.calls == [] and g.states() == ["pending"]


@pytest.mark.parametrize("stage", ["claim", "transport", "outcome"])
def test_an_issue_that_came_second_waits_until_the_send_is_settled(g, stage):
    """Tiến trình cổng khác xin phiếu mới khi lần gửi đang chờ ghi `attempted`, đang ở trong `transport`, hay đang chờ ghi kết quả."""
    t = g.approved()
    g.record(t)
    had_to_wait = []
    with Issuer(g) as other, contextlib.ExitStack() as ledger:
        def via(*args):
            if stage == "transport":
                had_to_wait.append(other.go())
            if stage == "outcome":
                ledger.enter_context(locked(g, DELIVERY))
            return YES(*args)
        if stage == "claim":
            ledger.enter_context(locked(g, DELIVERY))
        send = Bg(g.deliver, t, via)
        if stage != "transport":
            until(lambda: waits(g, DELIVERY))
            had_to_wait.append(other.go())
            ledger.close()
        assert dl.state_of(send.end()) == "delivered" and len(g.calls) == 1
        assert had_to_wait == [True] and other.end() == "delivered"
    refused(g, "superseded", g.deliver, t)


def test_a_sender_that_is_killed_lets_the_issue_in_and_is_never_replayed(g):
    t = g.approved()
    g.record(t)
    r, w = os.pipe()
    with Issuer(g) as other:
        pid = os.fork()
        if pid == 0:
            try:
                g.deliver(t, lambda *a: (os.write(w, b"x"), signal.pause()))
            finally:
                os._exit(1)
        try:
            os.close(w)
            assert os.read(r, 1) == b"x"                        # đang ở trong `transport`
            assert other.go()
        finally:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0), os.close(r)
        assert other.end() == "attempted"                       # kernel nhả khoá, sổ vẫn nhớ
    refused(g, "superseded", g.deliver, t)
    new = g.rig.takeover()
    refused(g, "superseded", g.deliver, t, grant=new)
    assert g.states() == ["attempted"] and ad.load(g.root).entry(plan(1))["state"] == "started"


def test_the_same_delivery_asked_for_at_the_same_time_is_sent_once(g):
    t, start = g.approved(), threading.Barrier(3)
    g.record(t)
    calls = [Bg(lambda: (start.wait(WAIT), g.deliver(t))[1]) for _ in range(3)]
    ends = []
    for c in calls:
        try:
            ends.append(dl.state_of(c.end()))
        except LedgerError as e:
            ends.append(e.code)
    assert sorted(ends) == ["delivered", "wrong_state", "wrong_state"] and len(g.calls) == 1


# --- trong callback -------------------------------------------------------------------------------------------------

def test_the_transport_runs_under_the_guard_of_its_run_only_and_cannot_come_back_in(g):
    t, seen = g.approved(), {}
    g.record(t)

    def via(*args):
        seen["free"] = [free(g, n) for n in (GUARD, REVIEW, ADMISSION, DELIVERY)]
        seen["state"] = g.states()                              # đọc không khoá thì được: cổng cần mã lần gửi
        seen["rows"] = len(g.rows())
        for fn in (g.approval, g.record, g.deliver, lambda _: g.issue("review-2"), g.collect):
            try:
                fn(t)
                seen.setdefault("codes", []).append("no error")
            except Exception as e:  # noqa: BLE001
                seen.setdefault("codes", []).append(getattr(e, "code", repr(e)))
        return YES(*args)
    assert dl.state_of(Bg(g.deliver, t, via).end()) == "delivered"
    assert seen == {"free": [False, True, True, True], "state": ["attempted"], "rows": 1, "codes": ["reentrant"] * 5}
    assert len(g.calls) == 1 and len(g.rows()) == 1


@pytest.mark.parametrize("via, state", [(breaks, "ambiguous"), (TIMEOUT, "ambiguous"), (NO, "rejected"), (KeyboardInterrupt, "attempted")],
                         ids=["error", "timeout", "rejected", "interrupted"])
def test_a_transport_that_fails_is_never_called_again_and_frees_the_lock(g, via, state):
    t = g.approved()
    g.record(t)

    def stops(*args):
        if via is KeyboardInterrupt:
            raise KeyboardInterrupt
        return via(*args)
    with pytest.raises(KeyboardInterrupt) if via is KeyboardInterrupt else contextlib.nullcontext():
        g.deliver(t, stops)
    assert g.states() == [state] and len(g.calls) == 1
    refused(g, "wrong_state", g.deliver, t, error=LedgerError)
    events = g.rig.last()["events"]
    assert len({e["send"] for e in events[1:]}) == 1 and {e["fence"] for e in events} == {g.rig.grant.fence}
    assert SECRET not in g.ledger(DELIVERY).read_text()
    g.issue("review-2")                                         # cùng luồng này: không khoá hay dấu nào còn lại


# --- chủ cũ, tiến trình chết ----------------------------------------------------------------------------------------

def test_a_stale_fence_can_neither_record_nor_send(two):
    t = two.approved()
    two.record(t)
    new = two.rig.takeover()
    both(two, t, "stale_grant", error=AdmissionError)
    assert dl.state_of(two.deliver(t, grant=new)) == "delivered" and len(two.calls) == 1


@pytest.mark.parametrize("when, calls", [("before the transport", 0), ("in the transport", 1)])
def test_a_grant_lost_after_the_claim_leaves_the_attempt_unresolved(g, monkeypatch, when, calls):
    t, real, new = g.approved(), delivery._claim, []
    g.record(t)
    take = lambda: new.append(g.rig.takeover())  # noqa: E731
    if calls == 0:
        monkeypatch.setattr(delivery, "_claim", lambda *a: (real(*a), take()))
    with pytest.raises(AdmissionError) as e:
        g.deliver(t, lambda *a: (take(), YES(*a))[1])
    assert e.value.code == "stale_grant" and len(g.calls) == calls and g.states() == ["attempted"]
    refused(g, "wrong_state", g.deliver, t, error=LedgerError, grant=new[0])


@pytest.mark.parametrize("op, die, left", [
    ("record", ("before", 1), []), ("record", ("after", 1), ["pending"]), ("deliver", ("before", 1), ["pending"]),
    ("deliver", ("after", 1), ["attempted"]), ("deliver", ("before", 2), ["attempted"])], ids=str)
def test_a_crash_at_a_write_frees_the_lock_and_repeats_nothing(g, op, die, left):
    t, real, seen = g.approved(), os.replace, []
    if op == "deliver":
        g.record(t)

    def dying(*args, **how):
        seen.append(1)
        if die == ("after", len(seen)):
            real(*args, **how)
        if len(seen) == die[1]:
            os._exit(9)
        return real(*args, **how)
    pid = os.fork()
    if pid == 0:
        os.replace = dying
        try:
            getattr(g, op)(t)
        finally:
            os._exit(1)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 9
    assert g.states() == left and all(free(g, n) for n in (GUARD, REVIEW, ADMISSION, DELIVERY))
    if left == ["attempted"]:
        refused(g, "wrong_state", g.deliver, t, error=LedgerError)
    else:                                                       # chưa từng có `attempted`: chưa gửi gì, làm tiếp được
        g.record(t)
        assert dl.state_of(g.deliver(t)) == "delivered"


# --- chưa nối -------------------------------------------------------------------------------------------------------

def test_nothing_uses_this_module():
    """Mặc định tắt: bước nối vào luồng thật (docs/architecture.md, AB-PAR-2H) bỏ test này."""
    users = [str(p.relative_to(TOP)) for top in ("src", "deploy") for p in (TOP / top).rglob("*")
             if p.is_file() and "__pycache__" not in p.parts and p.name != "gated_delivery.py"
             and b"gated_delivery" in p.read_bytes()]
    assert users == []
