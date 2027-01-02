"""AB-PAR-2I: khoá lời duyệt theo run. Hai run có workspace, repo và kế hoạch riêng, trên cùng ba sổ. Ngoại tuyến: câu trả lời của cổng
và `transport` là hàm giả, mọi tệp ở tmp_path, `no_push` làm hỏng test nào sinh ra lệnh push, fetch hay clone.

Bên nào có thể đứng chờ thì chạy ở tiến trình riêng (`Proc`), không ở luồng: test hỏng thì giết được nó, và nó không sống lâu hơn các
đường dẫn giả. Không có khoảng chờ nào: bên này đi tiếp khi bên kia đã báo qua ống, hay khi `/proc/locks` nói nó đang đứng chờ."""
import contextlib
import fcntl
import os
import select
import signal

import pytest
from test_admission import plan
from test_delivery_ledger import RUN, TIMEOUT, YES, make, no_push  # noqa: F401 — hai fixture dùng chung
from test_gated_delivery import (ADMISSION, DELIVERY, GUARD, REVIEW, WAIT, Gated, LedgerError, free, lockfile, refused, until,
                                 waits)
from test_review_evidence import says

from agent_bridge import admission as ad
from agent_bridge import delivery, review_store
from agent_bridge import delivery_ledger as dl

OTHER, SVC = "wf-2", "svc"


class Side(Gated):
    """Run thứ hai: cùng sổ với run đầu, không mở sổ mới."""

    def __init__(self, rig):
        self.rig, self.root, self.entry = rig, rig.root, rig.entry
        self.file = self.ledger(REVIEW)
        self.calls, self.states, self.wt = [], rig.states, rig.wt

    def _args(self, t, kw):
        return super()._args(t, {"repo": SVC} | kw)


@pytest.fixture
def g(make):  # noqa: F811
    return Gated(make())


@pytest.fixture
def b(g, make):  # noqa: F811
    return Side(make(SVC, nth=2))


class Proc:
    """Một tiến trình cổng khác. `end` trả "ok", hay mã của lỗi."""

    def __init__(self, fn, *args):
        self.out, w = os.pipe()
        self.pid, self.over = os.fork(), False
        if self.pid == 0:
            said = "died"
            try:
                fn(*args)
                said = "ok"
            except BaseException as e:  # noqa: BLE001 — kể lại cho tiến trình cha
                said = getattr(e, "code", None) or repr(e)
            finally:
                os.write(w, said.encode()[:4000])
                os._exit(0)
        os.close(w)

    def done(self) -> bool:
        self.over = self.over or os.waitpid(self.pid, os.WNOHANG)[0] == self.pid
        return self.over

    def end(self) -> str:
        until(self.done)
        return os.read(self.out, 4096).decode()

    def kill(self):
        if not self.done():
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
            self.over = True


@pytest.fixture
def run():
    with contextlib.ExitStack() as all_of_them:
        def start(fn, *args):
            p = Proc(fn, *args)
            all_of_them.callback(lambda: (p.kill(), os.close(p.out)))
            return p
        yield start


class Stop:
    """Chỗ dừng trong một tiến trình con: `here` báo đã tới rồi đứng lại tới khi có một `release`."""

    def __init__(self):
        (self.said, self.say), (self.wait, self.go) = os.pipe(), os.pipe()

    def here(self):
        os.write(self.say, b"x")
        os.read(self.wait, 1)

    def reached(self, within=WAIT) -> bool:
        return bool(select.select([self.said], [], [], within)[0]) and os.read(self.said, 1) == b"x"

    def release(self, times=1):
        os.write(self.go, b"x" * times)


@contextlib.contextmanager
def held(g, name):
    """Giữ một khoá; nhả bằng LOCK_UN, vì tiến trình con sinh ra trong lúc đó cũng mang bản sao của fd này."""
    with open(lockfile(g, name), "rb") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def whole(b, deliver=True):
    """Cả đường đi của một run, từ phiếu tới lần gửi."""
    t = b.approved()
    b.approval(t)
    if deliver:
        b.record(t), b.deliver(t)


def finishes(g, p) -> bool:
    """True khi `p` xong; False ngay khi kernel nói nó đang đứng chờ khoá chung của sổ soát."""
    until(lambda: p.done() or waits(g, REVIEW))
    return p.done()


def state(g, run) -> list[str]:
    return [dl.state_of(r) for r in dl.load(g.root).doc["records"] if r["binding"]["run_id"] == run]


def verdicts(g, run) -> list:
    return [r["result"] and r["result"]["verdict"] for r in g.rows() if r["run_id"] == run]


# --- hai run không chặn nhau ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("stage", ["publish", "waiting for the delivery ledger", "claimed", "transport"])
def test_another_run_finishes_while_this_one_is_stopped(g, b, run, monkeypatch, stage):
    """Run 2 đi từ phiếu tới APPROVE (và tới lần gửi, trừ khi chính test giữ sổ giao) trong lúc run 1 đứng yên ở `stage`."""
    t, stop, publish, claim = g.approved(), Stop(), review_store.publish, delivery._claim
    g.record(t)
    ledger = stage.startswith("waiting")

    def first():
        if stage == "publish":
            monkeypatch.setattr(review_store, "publish", lambda *a: (stop.here(), publish(*a))[1])
            return g.issue("review-2")
        if stage == "claimed":
            monkeypatch.setattr(delivery, "_claim", lambda *a: (claim(*a), stop.here()))
        return g.deliver(t, lambda *a: (stop.here() if stage == "transport" else None, YES(*a))[1])
    with held(g, DELIVERY) if ledger else contextlib.nullcontext():
        one = run(first)
        until(lambda: waits(g, DELIVERY)) if ledger else None
        assert ledger or stop.reached()
        two = run(whole, b, not ledger)
        assert finishes(g, two), "the other run is blocked by this one"
        assert two.end() == "ok" and verdicts(g, OTHER) == ["APPROVE"] and not one.done()
    stop.release()
    assert one.end() == "ok"
    assert verdicts(g, OTHER) == ["APPROVE"] and verdicts(g, RUN) == ["APPROVE"] + [None] * (stage == "publish")
    assert state(g, RUN) == ["pending" if stage == "publish" else "delivered"]
    assert state(g, OTHER) == ([] if ledger else ["delivered"])


@pytest.mark.parametrize("how, left", [("timeout", "ambiguous"), ("killed", "attempted")])
def test_a_send_that_times_out_or_dies_stays_unresolved_and_the_other_run_goes_on(g, b, run, how, left):
    t, stop = g.approved(), Stop()
    g.record(t)
    one = run(g.deliver, t, lambda *a: (stop.here(), TIMEOUT(*a))[1])
    assert stop.reached()
    two = run(whole, b)
    assert finishes(g, two), "the other run is blocked by this one"
    assert two.end() == "ok" and state(g, RUN) == ["attempted"]
    if how == "killed":
        one.kill()
    else:
        stop.release()
        assert one.end() == "ok"
    assert state(g, RUN) == [left] and state(g, OTHER) == ["delivered"]
    refused(g, "wrong_state", g.deliver, t, error=LedgerError)
    refused(g, "wrong_state", g.deliver, t, error=LedgerError, grant=g.rig.takeover())
    assert ad.load(g.root).entry(plan(1))["state"] == "started"     # không nhả chỗ
    assert run(g.issue, "review-2").end() == "ok" and verdicts(g, OTHER) == ["APPROVE"]


# --- thứ tự khoá, gọi lại -------------------------------------------------------------------------------------------

def test_the_review_ledger_lock_is_innermost_and_short(g, monkeypatch):
    """Mỗi lần xin một khoá, mọi khoá đang giữ đều đứng trước nó. Không git, băm bản soát hay lời gọi ra ngoài nào chạy trong khoá sổ soát."""
    order, real, digest, taken, outside = [GUARD, ADMISSION, DELIVERY, REVIEW], fcntl.flock, review_store._digest, [], []

    def watched(fd, how):
        if how == fcntl.LOCK_EX:
            path = os.readlink(f"/proc/self/fd/{fd}")
            name = next((n for n in order if str(lockfile(g, n)) == path), path)
            taken.append((name, [n for n in order if lockfile(g, n).exists() and not free(g, n)]))
        return real(fd, how)
    monkeypatch.setattr(fcntl, "flock", watched)
    monkeypatch.setattr(review_store, "_digest", lambda *a, **k: (outside.append(free(g, REVIEW)), digest(*a, **k))[1])
    t = g.issue()
    g.collect(t, lambda ticket: (outside.append(all(free(g, n) for n in order)), says()(ticket))[1])
    g.approval(t), g.record(t)
    g.deliver(t, lambda *a: (outside.append(free(g, REVIEW)), YES(*a))[1])
    assert [x for x in taken if any(order.index(h) >= order.index(x[0]) for h in x[1])] == []
    assert {name for name, _ in taken} == set(order) and len(outside) >= 5 and all(outside)


def test_a_transport_cannot_enter_any_run_and_no_second_callback_runs(g, b):
    t, tb, asked, codes = g.approved(), b.issue(), [], []
    g.record(t)

    def via(*args):
        for side, ticket in ((g, t), (b, tb)):
            for fn in (lambda x, s=side: s.issue("review-2"), lambda x, s=side: s.collect(x, asked.append), side.approval,
                       side.record, side.deliver):
                try:
                    codes.append(fn(ticket))
                except Exception as e:  # noqa: BLE001
                    codes.append(getattr(e, "code", repr(e)))
        return YES(*args)
    assert dl.state_of(g.deliver(t, via)) == "delivered"
    assert asked == [] and codes == ["reentrant"] * 10
    assert len(g.calls) == 1 and b.calls == [] and len(g.rows()) == 2
    b.collect(tb), b.record(tb), b.deliver(tb)                  # dấu đã được xoá


# --- tệp khoá của run -----------------------------------------------------------------------------------------------

def test_first_issues_at_the_same_time_share_one_guard_that_never_changes(g, run, monkeypatch):
    stop, publish = Stop(), review_store.publish
    guards = lambda: [(p.name, p.stat().st_ino) for p in g.file.parent.glob("run-*")]  # noqa: E731
    assert guards() == []
    monkeypatch.setattr(review_store, "publish", lambda *a: (stop.here(), publish(*a))[1])
    all_three = [run(g.issue) for _ in range(3)]
    assert stop.reached()
    first = guards()
    until(lambda: waits(g, GUARD) == 2)
    assert not stop.reached(within=0), "a second writer of the same run"
    stop.release(3)
    assert [p.end() for p in all_three] == ["ok"] * 3 and len(g.rows()) == 3
    monkeypatch.setattr(review_store, "publish", publish)
    t = g.approved("review-2")
    g.record(t), g.deliver(t)
    st = lockfile(g, GUARD).stat()
    assert guards() == first == [(f"run-{RUN}.lock", st.st_ino)] and (st.st_mode & 0o7777, st.st_size) == (0o600, 0)


def _instead(f, make_it):
    f.unlink()
    make_it(f)


DAMAGE = {
    "missing": lambda f, aside: f.unlink(),
    "symlink": lambda f, aside: (f.rename(aside), f.symlink_to(aside)),
    "hard link": lambda f, aside: os.link(f, aside),
    "directory": lambda f, aside: _instead(f, lambda p: p.mkdir(0o700)),
    "fifo": lambda f, aside: _instead(f, lambda p: os.mkfifo(p, 0o600)),
    "not empty": lambda f, aside: f.write_text("x"),
    "readable by others": lambda f, aside: f.chmod(0o644),
}


def test_a_missing_or_unsafe_guard_stops_every_step_and_is_left_alone(g):
    f, aside, t = lockfile(g, GUARD), g.root / "aside", g.issue()

    def each(*steps):
        for name, damage in DAMAGE.items():
            damage(f, aside)
            for fn, *args in steps:
                refused(g, "guard_lost" if name == "missing" else "unsafe_path", fn, *args)
            assert f.exists() == (name != "missing"), name
            f.rmdir() if f.is_dir() else f.unlink(missing_ok=True)
            aside.unlink(missing_ok=True), f.touch(0o600)
    each((g.issue,), (g.collect, t))
    g.collect(t), g.record(t)
    each((g.issue, "review-2"), (g.approval, t), (g.record, t), (g.deliver, t))
    assert dl.state_of(g.deliver(t)) == "delivered" and len(g.calls) == 1


@pytest.mark.parametrize("module, name, new", [(delivery, "_claim", False), (dl, "_still_claimed", True)],
                         ids=["gone after the claim", "replaced at the last look"])
def test_a_guard_lost_before_the_transport_sends_nothing(g, monkeypatch, module, name, new):
    """Tệp khoá mất thì bên khác có thể đã vào: lần gửi đang giữ tệp cũ không được đi tiếp, không thử lại, không nhả."""
    t, f, real = g.approved(), lockfile(g, GUARD), getattr(module, name)
    g.record(t)
    monkeypatch.setattr(module, name, lambda *a: (real(*a), f.unlink(), f.touch(0o600) if new else None))
    assert dl.state_of(g.deliver(t)) == "ambiguous" and g.calls == []
    monkeypatch.setattr(module, name, real)
    if new:
        refused(g, "wrong_state", g.deliver, t, error=LedgerError)
    else:
        refused(g, "guard_lost", g.deliver, t)
    assert g.states() == ["ambiguous"]


def test_a_guard_replaced_while_waiting_or_publishing_writes_nothing(g, b, run, monkeypatch):
    f, publish = lockfile(g, GUARD), review_store.publish
    g.issue()
    with held(g, GUARD):
        late = run(g.issue)
        until(lambda: waits(g, GUARD))
        _instead(f, lambda p: p.touch(0o600))
    assert late.end() == "guard_lost" and len(g.rows()) == 1
    for side, lock in ((g, f), (b, f.with_name(f"run-{OTHER}.lock"))):      # run 2 chưa có phiếu nào: lần đầu của nó
        monkeypatch.setattr(review_store, "publish", lambda *a, p=lock: (publish(*a), p.unlink())[0])
        refused(side, "guard_lost", side.issue)
    monkeypatch.setattr(review_store, "publish", publish)
    refused(g, "guard_lost", g.issue)                           # đã có phiếu: không tự tạo lại
    b.issue()
    assert len(g.rows()) == 2


def test_only_a_valid_run_reaches_a_guard_and_an_alias_gets_nothing(g, b):
    t, tb = g.approved(), b.approved()
    there = sorted(os.listdir(g.file.parent))
    assert [n for n in there if n.startswith("run-")] == [f"run-{RUN}.lock", f"run-{OTHER}.lock"]
    for over in ({"run_id": f"../{RUN}"}, {"run_id": f"{RUN}/"}, {"run_id": ".x"}, {"run_id": "x" * 81}, {"run_id": None},
                 {"workspace": "../cl"}):
        entry = g.entry | over
        for fn, arg in ((g.issue, "review-2"), (g.collect, t), (g.approval, t), (g.record, t), (g.deliver, t)):
            refused(g, "invalid", fn, arg, entry=entry)
    for fn in (g.approval, g.record, g.deliver):
        refused(g, "unknown_attempt", fn, tb)                   # phiếu của run kia
        for over in ({"workspace": "cl2"}, {"run_id": OTHER}, {"run_id": "wf-3"}):
            refused(g, "unknown_attempt", fn, t, entry=g.entry | over)
    for over in ({"workspace": "cl2"}, {"run_id": OTHER}):
        refused(g, "invalid", g.issue, "review-2", entry=g.entry | over)
    assert sorted(os.listdir(g.file.parent)) == there
