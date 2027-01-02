"""AB-PAR-2E và 2F: sổ trạng thái giao và đối soát. KHÔNG test nào chạy `git push`, kể cả tới repo cục bộ: `transport` chỉ trả chữ dựng
sẵn, quan sát remote là dict, và `no_push` làm hỏng test nào sinh ra một lệnh push, fetch hay clone. Mọi tệp ở tmp_path."""
import copy
import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest
from test_admission import H, NOW, admit, approval, plan, proof, spec, start, submit

from agent_bridge import admission as ad
from agent_bridge import delivery, gateway, hostexec, identity, review_store, runs
from agent_bridge import delivery_ledger as dl

RUN, APP, LIB = "wf-1", "app", "lib"
BRANCH = f"refs/heads/agent/{RUN}"
SECRET = "https://x:ghp_SECRET@evil.example/app.git"
TOP = Path(__file__).parents[1]
Refused, AdmissionError, LedgerError = hostexec.Refused, ad.AdmissionError, dl.DeliveryLedgerError


def git(cwd, *args) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL).stdout.strip()


def commit(cwd, text: str) -> str:
    (Path(cwd) / "f").write_text(text)
    git(cwd, "add", "f")
    git(cwd, "commit", "-q", "-m", "c")
    return git(cwd, "rev-parse", "HEAD")


@pytest.fixture(autouse=True)
def no_push(monkeypatch):
    class Guarded(subprocess.Popen):
        def __init__(self, argv, *a, **kw):
            assert not {"push", "fetch", "ls-remote", "clone", "pull"} & set(argv), "a remote git command in a test"
            super().__init__(argv, *a, **kw)
    monkeypatch.setattr(subprocess, "Popen", Guarded)


def says(flag, summary, code):
    return lambda argv, env, timeout: subprocess.CompletedProcess(
        [], code, f"To x\n{flag}\t{argv[-1]}\t{summary}\nDone\n".encode())


def breaks(argv, env, timeout):
    raise RuntimeError(SECRET)


YES, NO = says("*", "[new branch]", 0), says("!", "[rejected] (fetch first)", 1)
TIMEOUT = lambda argv, env, timeout: None  # noqa: E731


class Rig:
    """Một run `host` đã ghim và đã soát, mục giữ chỗ của nó, và một sổ giao trống. `nth` > 1: run thứ đó, kế hoạch, workspace và repo
    riêng, trên cùng ba sổ của run 1."""

    def __init__(self, tmp, names=(APP,), *, admitted=lambda repos: None, workspace=None, run=None, begin=start, nth=1):
        self.run, self.workspace = f"wf-{nth}", "cl" if nth == 1 else f"cl{nth}"
        self.root = hostexec.STATE
        self.file, self.held = (self.root / d / f"{d}.json" for d in ("delivery", "admission"))
        self.calls, self.wt, pins, repos = [], {}, {}, {}
        for i, n in enumerate(names, 100 * (nth - 1)):
            source = tmp / "src" / n
            source.mkdir(parents=True)
            git(source, "init", "-q", "-b", "main")
            git(source, "config", "remote.origin.url", f"https://github.com/Acme/{n}.git")
            repos[n] = {"source": str(source), "base": commit(source, "base\n")}
            self.wt[n] = runs.RUNS_ROOT / self.run / n
            git(source, "worktree", "add", "-q", "-b", f"agent/{self.run}", str(self.wt[n]))
            commit(self.wt[n], f"work in {n}\n")
            pins[n] = {"host": "github.com", "repository_id": i + 7, "origin": f"acme/{n}", "canonical": f"acme/{n}",
                       "path": str(source)}
        self.pins = pins
        pinned = identity.row(pins, {n: r["base"] for n, r in repos.items()}, NOW)
        runs.book_write(gateway.BOOK, self.run, workspace=self.workspace, chain=self.run, now=NOW, inputs={
            "deliver": "pr", "nonce": "0" * 32 + pinned["mark"]}, host={
            "repos": repos, "primary": names[0], "run_dir": str(runs.RUNS_ROOT / self.run), "branch": f"agent/{self.run}",
            "checks": {}, "repo_identity": pinned})
        self.entry = runs.book_read(gateway.BOOK, self.run)
        keys = ("host", "repository_id", "origin", "canonical")
        want = [{"path": p["path"], "base": repos[n]["base"], "upstream": {
            **{k: p[k] for k in keys}, "source": "github-api", "digest": H, "verified_at": NOW - 5}} for n, p in pins.items()]
        admitted(want)
        if nth == 1:
            ad.create(self.root)
        ad.enqueue(self.root, spec(nth, want, workspace=workspace or self.workspace), approval(nth), now=NOW)
        self.grant = admit(self).grants[0]
        begin(self, self.grant, run or self.run)
        if nth == 1:
            dl.create(self.root)
        self.review()

    def review(self, step="review-1", attempt="a1"):
        """Một lượt soát APPROVE ở đầu nhánh hiện tại của mọi repo."""
        self.want = {n: {"commit": git(w, "rev-parse", "HEAD"), "tree": git(w, "rev-parse", "HEAD^{tree}")}
                     for n, w in self.wt.items()}
        art = review_store.publish(self.entry, step, attempt, self.want)["manifest"]
        self.approval = {"version": 1, "workspace": self.workspace, "run_id": self.run, "step": step, "attempt": attempt,
                         "verdict": "APPROVE", "content_digest": art["content_digest"], "repos": copy.deepcopy(self.want)}

    def _args(self, **kw):
        mine = {"grant": self.grant, "entry": self.entry, "repo": APP, "step": self.approval["step"],
                "attempt": self.approval["attempt"], "approval": self.approval} | kw
        return [self.root, *(mine[k] for k in ("grant", "entry", "repo", "step", "attempt", "approval"))]

    def record(self, *, handoff=None, now=NOW, **kw):
        return dl.record(*self._args(**kw), handoff=handoff, now=now)

    def deliver(self, via=YES, *, now=NOW, **kw):
        def transport(argv, env, timeout):
            self.calls.append(argv[-1])
            return via(argv, env, timeout)
        return dl.deliver(*self._args(**kw), transport=transport, now=now)

    def last(self, repo=APP):
        """Lần giao mới nhất của `repo` trong sổ, hay None."""
        return next((r for r in reversed(dl.load(self.root).doc["records"]) if r["binding"]["repo"] == repo), None)

    def sent(self, repo=APP) -> dict:
        """Sự kiện `attempted` của lần giao mới nhất; một mã không có thật khi chưa gửi gì."""
        found = [ev for ev in (self.last(repo) or {"events": []})["events"] if ev["by"] == "claim"]
        return found[0] if found else {"send": "0" * 32, "fence": self.grant.fence}

    def seen(self, repo=APP, **over):
        """Quan sát do cổng đưa: nhánh run trên đúng repo đang ở đúng commit đã soát, đọc ngay bây giờ cho lần gửi mới nhất."""
        pin = self.pins[repo]
        return {"host": "github.com", "repository_id": pin["repository_id"], "canonical": pin["canonical"], "ref": BRANCH,
                "state": "present", "commit": self.want[repo]["commit"], "source": "github-api", "digest": H,
                "observed_at": NOW, "send": self.sent(repo)["send"], "fence": ad.load(self.root).entry(plan(1))["fence"],
                "ledger_seq": dl.load(self.root).doc["seq"]} | over

    def gone(self, repo=APP, **over):
        """Bằng chứng của cổng: chủ đã gửi lần mới nhất và mọi tiến trình của lần gửi đó đã hết."""
        at = self.sent(repo)
        return {"kind": "owner_exited", "send": at["send"], "fence": at["fence"], "source": "gate", "digest": H,
                "observed_at": NOW, "ledger_seq": dl.load(self.root).doc["seq"]} | over

    def confirm(self, proof=None, *, repo=APP, now=NOW, grant=None, target=None):
        return dl.confirm_exit(self.root, grant or self.grant, repo=repo, commit=target or self.want[repo]["commit"],
                               proof=proof or self.gone(repo), now=now)

    def reconcile(self, obs=None, *, repo=APP, now=NOW, grant=None, target=None):
        return dl.reconcile(self.root, grant or self.grant, repo=repo, commit=target or self.want[repo]["commit"],
                            observation=obs or self.seen(repo), now=now)

    def takeover(self):
        return ad.takeover(self.root, plan(1), expect_fence=ad.load(self.root).entry(plan(1))["fence"], now=NOW)

    def states(self) -> list[str]:
        return [dl.state_of(r) for r in dl.load(self.root).doc["records"]]

    def lose_run_book(self):
        (gateway.BOOK / f"{RUN}.json").unlink()
        self.entry = runs.book_read(gateway.BOOK, RUN)
        assert self.entry is None


@pytest.fixture
def make(tmp_path, monkeypatch):
    home, state = tmp_path / "home", tmp_path / "state"
    home.mkdir(), state.mkdir(mode=0o700)
    (home / ".gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.invalid\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(hostexec, "STATE", state)
    monkeypatch.setattr(hostexec, "PRIVATE", state / "run" / "hostexec")
    monkeypatch.setattr(gateway, "BOOK", state / "gateway" / "runs")
    monkeypatch.setattr(runs, "RUNS_ROOT", tmp_path / "runs")
    return lambda *names, **how: Rig(tmp_path, names or (APP,), **how)


@pytest.fixture
def d(make):
    return make()


def refused(d, code, fn, *args, error=LedgerError, **how):
    """Từ chối với đúng mã; cả hai sổ nguyên từng byte, và không lời từ chối nào mang địa chỉ hay token."""
    before = [f.read_bytes() for f in (d.file, d.held) if f.exists()]
    with pytest.raises(error) as e:
        fn(*args, **how)
    assert getattr(e.value, "code", None) == code
    assert [f.read_bytes() for f in (d.file, d.held) if f.exists()] == before
    assert not any(x in str(e.value) for x in ("://", "SECRET", d.grant.token, str(d.root)))


# --- ghi ý định, gắn với mục giữ chỗ --------------------------------------------------------------------------------

def test_a_record_binds_everything_and_repeating_it_changes_nothing(d):
    held = d.held.read_bytes()
    r = d.record(handoff=H)
    b, e = r["binding"], ad.load(d.root).entry(plan(1))
    assert dl.state_of(r) == "pending" and r["events"][0]["fence"] == d.grant.fence
    assert {k: b[k] for k in ("plan", "run_id", "chain", "workspace", "level", "branch", "repo", "step", "attempt",
                              "content_digest", "handoff", "spec_digest", "approval_id")} == {
        "plan": plan(1), "run_id": RUN, "chain": RUN, "workspace": "cl", "level": "pr", "branch": f"agent/{RUN}",
        "repo": APP, "step": "review-1", "attempt": "a1", "content_digest": d.approval["content_digest"], "handoff": H,
        "spec_digest": e["spec_digest"], "approval_id": "ref-1"}
    assert b["repos"] == {APP: {**d.pins[APP], "base": d.entry["host"]["repos"][APP]["base"], **d.want[APP]}}
    raw = d.file.read_bytes()
    assert d.record(handoff=H) == r and d.file.read_bytes() == raw
    assert d.file.stat().st_mode & 0o077 == 0 and d.held.read_bytes() == held
    refused(d, "binding_conflict", d.record, handoff=None)
    d.review(attempt="a2")
    refused(d, "binding_conflict", d.record, handoff=H)         # cùng commit, lượt soát khác


@pytest.mark.parametrize("how", [
    {"run": "wf-2"}, {"workspace": "other"}, {"begin": submit}, {"begin": lambda *a: None},
    {"admitted": lambda r: r[0]["upstream"].update(repository_id=99)}, {"admitted": lambda r: r[0].update(base="a" * 40)},
    {"admitted": lambda r: r[0]["upstream"].update(canonical="acme/new")},
    {"admitted": lambda r: r.append(copy.deepcopy(r[0]) | {"path": str(hostexec.STATE), "upstream": {
        **r[0]["upstream"], "repository_id": 50, "origin": "acme/x", "canonical": "acme/x"}})}],
    ids=["run", "workspace", "submitting", "reserved", "id", "base", "name", "extra repo"])
def test_admission_evidence_that_does_not_match_exactly_is_refused(make, how):
    d = make(**how)
    refused(d, "not_admitted", d.record)
    assert d.states() == []


def test_missing_or_damaged_admission_evidence_is_refused_at_every_step(d):
    d.record()
    good, seen, gone = d.held.read_bytes(), d.seen(), d.gone()
    for raw, code in ((None, "missing"), (good[:-9], "malformed"), (good.replace(b'"repository_id": 7', b'"repository_id": 8'),
                                                                 "malformed")):
        d.held.unlink() if raw is None else d.held.write_bytes(raw)
        for step, how in ((d.record, {}), (d.deliver, {}), (d.reconcile, {"obs": seen}), (d.confirm, {"proof": gone})):
            refused(d, code, step, error=AdmissionError, **how)
        d.held.write_bytes(good)
    assert d.calls == [] and d.states() == ["pending"]


def test_a_missing_or_unpinned_run_row_is_never_read_as_an_old_run(d):
    row = d.entry
    unpinned = {**row, "host": {k: v for k, v in row["host"].items() if k != "repo_identity"}}
    unpinned.pop(runs.PIN)
    for entry in (None, {}, unpinned, {**row, "inputs": {}}, {**row, "mode": "box"}):
        refused(d, None, d.record, entry=entry, error=Refused)
    d.record()
    d.lose_run_book()
    refused(d, None, d.deliver, error=Refused)
    assert d.calls == [] and d.states() == ["pending"]


# --- giao một lần ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("via, state", [(YES, "delivered"), (NO, "rejected"), (TIMEOUT, "ambiguous"), (breaks, "ambiguous")],
                         ids=["yes", "no", "timeout", "error"])
def test_one_attempt_is_durable_before_transport_and_never_repeated(d, via, state):
    d.record()
    held = d.held.read_bytes()

    def looks(argv, env, timeout):
        assert d.states() == ["attempted"]
        refused(d, "wrong_state", d.deliver)                    # cũng cho thấy không khoá nào bị giữ lúc gọi transport
        return via(argv, env, timeout)
    assert dl.state_of(d.deliver(looks)) == state
    for _ in range(2):
        refused(d, "wrong_state", d.deliver)
    assert d.calls == [f"{d.want[APP]['commit']}:{BRANCH}"] and d.states() == [state] and d.held.read_bytes() == held
    assert not any(x in d.file.read_text() for x in ("SECRET", "://", d.grant.token))


def test_delivery_needs_a_record_of_exactly_this_review(d):
    refused(d, "unknown_delivery", d.deliver)
    d.record()
    d.review(attempt="a2")
    refused(d, "binding_conflict", d.deliver)
    assert d.calls == []


def test_a_refusal_after_the_attempt_was_written_stays_guarded(d):
    """Sổ giao bị khôi phục về bản cũ: lượt giữ chỗ của delivery.py vẫn chặn lần gửi thứ hai, và kết quả là chưa rõ."""
    d.record()
    old = d.file.read_bytes()
    d.deliver()
    d.file.write_bytes(old)
    assert dl.state_of(d.deliver()) == "ambiguous" and len(d.calls) == 1
    # lần gửi thật mang một mã mà sổ đã quên, nên không bằng chứng nào về mã mới gỡ được nó: để người vận hành
    new = d.takeover()
    refused(d, "wrong_state", d.confirm, grant=new)
    refused(d, "not_quiescent", d.reconcile, grant=new)


def test_the_send_id_is_fresh_durable_before_transport_and_kept(d):
    d.record()
    inside = []
    r = d.deliver(lambda *a: inside.append(d.sent()["send"]))
    sends = [ev["send"] for ev in r["events"]]
    assert sends == [None, inside[0], inside[0]] and len(inside[0]) == 32
    assert [ev["seq"] for ev in r["events"]] == [2, 3, 4]


def test_an_answer_that_cannot_be_recorded_is_an_error_not_silence(d):
    """Sổ bị khôi phục về bản cũ trong lúc gửi: câu trả lời không có chỗ ghi, và người gọi phải biết."""
    d.record()
    old = d.file.read_bytes()

    def rolled_back(argv, env, timeout):
        d.file.write_bytes(old)
        return YES(argv, env, timeout)
    with pytest.raises(LedgerError) as e:
        d.deliver(rolled_back)
    assert e.value.code == "wrong_state" and d.states() == ["pending"]


# --- fence ----------------------------------------------------------------------------------------------------------

def test_a_late_writer_cannot_record_after_a_takeover(d):
    d.record()
    new = []

    def taken(argv, env, timeout):
        new.append(d.takeover())
        return YES(argv, env, timeout)
    with pytest.raises(AdmissionError, match="current one"):
        d.deliver(taken)
    assert d.states() == ["attempted"]
    for step in (d.record, d.deliver, d.reconcile, d.confirm):
        refused(d, "stale_grant", step, error=AdmissionError)
    refused(d, "wrong_state", d.deliver, grant=new[0])          # chủ mới cũng không gửi lại
    refused(d, "not_quiescent", d.reconcile, grant=new[0])      # fence mới một mình không chứng minh tiến trình cũ đã hết
    d.confirm(grant=new[0])
    got = d.reconcile(grant=new[0])
    old = d.grant.fence
    assert [e["fence"] for e in got["events"]] == [old, old, new[0].fence, new[0].fence] and len(d.calls) == 1


def test_an_admission_ledger_rolled_back_to_an_older_fence_is_refused(d):
    old = d.held.read_bytes()
    d.record(grant=d.takeover())
    d.held.write_bytes(old)
    refused(d, "stale_grant", d.deliver)
    assert d.calls == []


def test_a_settled_reservation_stops_every_change(d):
    d.record()
    d.deliver(TIMEOUT)
    ad.settle(d.root, d.grant, proof(d.grant, "finished", RUN), now=NOW)
    refused(d, "not_admitted", d.reconcile)
    refused(d, "not_admitted", d.confirm)
    assert d.states() == ["ambiguous"]


# --- tiến trình chết ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("die, sent, left", [
    (("before", 1), 0, "pending"), (("after", 1), 0, "attempted"), ("transport", 1, "attempted"),
    (("before", 2), 1, "attempted"), (("after", 2), 1, "delivered")], ids=str)
def test_a_crash_never_repeats_or_releases_anything(d, die, sent, left):
    d.record()
    held, log = d.held.read_bytes(), d.root / "sent"
    real, seen = os.replace, []

    def sends(argv, env, timeout):
        with log.open("a") as f:
            f.write("x")
        if die == "transport":
            os._exit(9)
        return YES(argv, env, timeout)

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
            d.deliver(sends)
        finally:
            os._exit(1)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 9
    count = lambda: len(log.read_text()) if log.exists() else 0  # noqa: E731
    assert (count(), d.states(), d.held.read_bytes()) == (sent, [left], held)
    new = d.takeover()                                          # khởi động lại: chủ mới, không có token cũ
    assert ad.load(d.root).entry(plan(1))["state"] == "started"
    if left == "pending":
        assert dl.state_of(d.deliver(sends, grant=new)) == "delivered" and count() == 1
        return
    refused(d, "wrong_state", d.deliver, sends, grant=new)
    assert count() == sent
    if left == "attempted":
        refused(d, "not_quiescent", d.reconcile, grant=new)
        assert dl.state_of(d.confirm(grant=new)) == "ambiguous"
        absent = d.seen(state="absent", commit=None)
        assert dl.state_of(d.reconcile(absent if not sent else None, grant=new)) == ("delivered" if sent else "ambiguous")
        refused(d, "wrong_state", d.deliver, sends, grant=new)
        assert count() == sent


# --- đối soát -------------------------------------------------------------------------------------------------------

@pytest.fixture
def lost(d):
    """Lần gửi không có câu trả lời, và cổng đã chứng minh tiến trình gửi đã hết."""
    d.record()
    d.deliver(TIMEOUT, now=NOW)
    d.confirm(d.gone(kind="transport_exited"))
    return d


@pytest.fixture
def crashed(d):
    """Chủ cũ chết sau khi đã gửi: sổ dừng ở `attempted`, `d.grant` là chủ mới, `d.old` là chủ cũ."""
    d.record()

    def dies(argv, env, timeout):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        d.deliver(dies)
    d.old, d.grant = d.grant, d.takeover()
    assert d.states() == ["attempted"]
    return d


# --- lần gửi đã hết -------------------------------------------------------------------------------------------------

def test_the_owner_of_a_running_push_cannot_declare_it_ended(d):
    d.record()

    def tries(argv, env, timeout):
        for kind in ("owner_exited", "transport_exited"):
            refused(d, "same_owner", d.confirm, d.gone(kind=kind))
        return YES(argv, env, timeout)
    assert dl.state_of(d.deliver(tries)) == "delivered"


def test_an_unanswered_push_still_needs_proof_that_its_processes_ended(d):
    d.record()
    d.deliver(TIMEOUT)
    for over in ({}, {"commit": "b" * 40}, {"state": "absent", "commit": None}):
        refused(d, "not_quiescent", d.reconcile, d.seen(**over))


@pytest.mark.parametrize("over, code", [
    ({"send": "1" * 32}, "proof_mismatch"), ({"fence": 2}, "proof_mismatch"), ({"kind": "transport_exited"}, "proof_mismatch"),
    ({"ledger_seq": 2}, "proof_stale"), ({"ledger_seq": 99}, "proof_stale"), ({"observed_at": NOW - 1}, "proof_stale"),
    ({"observed_at": NOW + 1}, "proof_stale"), ({"kind": "gone"}, "bad_proof"), ({"kind": None}, "bad_proof"),
    ({"send": None}, "bad_proof"), ({"fence": True}, "bad_proof"), ({"extra": 1}, "bad_proof"), ({"source": SECRET}, "bad_proof")],
    ids=str)
def test_a_proof_that_is_not_about_exactly_this_attempt_writes_nothing(crashed, over, code):
    refused(crashed, code, crashed.confirm, crashed.gone(**over))
    refused(crashed, "not_quiescent", crashed.reconcile)


def test_an_exit_proof_expires(crashed):
    refused(crashed, "proof_stale", crashed.confirm, now=NOW + dl.MAX_AGE + 1)
    crashed.confirm(now=NOW + dl.MAX_AGE)


def test_a_crashed_sender_is_recovered_only_after_its_exit_is_proven(crashed):
    d, early = crashed, crashed.seen()
    refused(d, "stale_grant", d.confirm, grant=d.old, error=AdmissionError)
    refused(d, "not_quiescent", d.reconcile)
    r, raw = d.confirm(), d.file.read_bytes()
    assert dl.state_of(r) == "ambiguous" and r["events"][-1]["evidence"]["kind"] == "owner_exited"
    assert d.confirm() == r and d.file.read_bytes() == raw      # chạy lại sau khi sập: không ghi thêm
    refused(d, "proof_mismatch", d.confirm, d.gone(send="1" * 32))
    refused(d, "observation_stale", d.reconcile, early)         # cùng giây, nhưng đọc trước khi có bằng chứng
    refused(d, "wrong_state", d.deliver)
    assert dl.state_of(d.reconcile()) == "delivered" and len(d.calls) == 1
    refused(d, "wrong_state", d.confirm)


def test_a_proof_for_another_repository_s_attempt_is_refused(make):
    d = make(APP, LIB)
    d.record(), d.record(repo=LIB)
    d.deliver(TIMEOUT), d.deliver(TIMEOUT, repo=LIB)
    refused(d, "proof_mismatch", d.confirm, d.gone(LIB))
    d.confirm(repo=LIB)
    refused(d, "not_quiescent", d.reconcile)
    refused(d, "observation_mismatch", d.reconcile, d.seen(LIB, send=d.sent()["send"]), repo=LIB)
    assert d.states() == ["ambiguous", "ambiguous"]


def test_a_pending_delivery_has_no_attempt_to_end(d):
    refused(d, "unknown_delivery", d.confirm)
    d.record()
    refused(d, "wrong_state", d.confirm)


def test_the_admission_pin_is_enough_when_the_run_row_is_lost(lost):
    lost.lose_run_book()
    seen = lost.seen()
    r = lost.reconcile(seen)
    assert dl.state_of(r) == "delivered" and r["events"][-1]["evidence"] == seen
    assert r["binding"]["repos"][APP]["repository_id"] == 7 and r["binding"]["step"] == "review-1"
    refused(lost, "wrong_state", lost.reconcile)


@pytest.mark.parametrize("over, code", [
    ({"repository_id": 8}, "observation_mismatch"), ({"canonical": "acme/new"}, "observation_mismatch"),
    ({"ref": "refs/heads/main"}, "observation_mismatch"), ({"ref": BRANCH + "0"}, "observation_mismatch"),
    ({"observed_at": NOW - 1}, "observation_stale"), ({"observed_at": NOW + 41}, "observation_stale"),
    ({"send": "1" * 32}, "observation_mismatch"), ({"fence": 2}, "observation_stale"), ({"ledger_seq": 4}, "observation_stale"),
    ({"ledger_seq": 99}, "observation_stale"), ({"send": None}, "bad_observation"), ({"ledger_seq": None}, "bad_observation"),
    ({"state": "unknown", "commit": None}, "observation_unknown"), ({"state": "absent"}, "bad_observation"),
    ({"commit": None}, "bad_observation"), ({"commit": "abc"}, "bad_observation"), ({"host": "evil"}, "bad_observation"),
    ({"observed_at": True}, "bad_observation"), ({"extra": 1}, "bad_observation"), ({"source": SECRET}, "bad_observation")],
    ids=str)
def test_an_observation_that_proves_nothing_writes_nothing(lost, over, code):
    refused(lost, code, lost.reconcile, lost.seen(**over), now=NOW + (20 if code == "observation_stale" else 0))
    assert lost.states() == ["ambiguous"]


def test_an_observation_expires(lost):
    refused(lost, "observation_stale", lost.reconcile, now=NOW + dl.MAX_AGE + 1)
    assert dl.state_of(lost.reconcile(now=NOW + dl.MAX_AGE)) == "delivered"


def test_an_observation_must_follow_the_attempt_and_the_takeover(lost):
    before = lost.seen(observed_at=NOW + 5)
    new = ad.takeover(lost.root, plan(1), expect_fence=lost.grant.fence, now=NOW + 5)
    refused(lost, "observation_stale", lost.reconcile, before, grant=new, now=NOW + 6)      # cùng giây, của chủ cũ
    refused(lost, "observation_stale", lost.reconcile, grant=new, now=NOW + 6)
    assert dl.state_of(lost.reconcile(lost.seen(observed_at=NOW + 5), grant=new, now=NOW + 6)) == "delivered"


def test_an_absent_branch_is_neither_released_nor_sent_again(lost):
    absent, raw = lost.seen(state="absent", commit=None), lost.file.read_bytes()
    assert dl.state_of(lost.reconcile(absent)) == "ambiguous" and lost.file.read_bytes() == raw
    refused(lost, "wrong_state", lost.deliver)
    assert ad.load(lost.root).entry(plan(1))["state"] == "started" and len(lost.calls) == 1
    assert dl.state_of(lost.reconcile()) == "delivered"         # lần push tới muộn vẫn xác nhận được


def test_another_commit_on_the_branch_needs_the_operator_and_has_no_automatic_way_out(lost):
    assert dl.state_of(lost.reconcile(lost.seen(commit="b" * 40))) == "needs_operator"
    for step in (lost.reconcile, lost.deliver):
        refused(lost, "wrong_state", step)
    assert len(lost.calls) == 1


def test_a_pending_or_unknown_delivery_cannot_be_reconciled(d):
    refused(d, "unknown_delivery", d.reconcile)
    d.record()
    refused(d, "wrong_state", d.reconcile)


def test_an_observation_while_the_push_still_runs_concludes_nothing(d):
    """Cùng giây, cùng fence, lần push còn đang bay: nhánh chưa ở đúng commit không được thành `needs_operator`, và câu trả lời
    thật tới sau phải được ghi."""
    d.record()

    def observed(argv, env, timeout):
        refused(d, "not_quiescent", d.reconcile, d.seen(commit="b" * 40))
        return YES(argv, env, timeout)
    assert dl.state_of(d.deliver(observed)) == "delivered" and d.states() == ["delivered"] and len(d.calls) == 1


# --- nhiều repo, nhiều commit ---------------------------------------------------------------------------------------

def test_repositories_of_one_run_are_delivered_and_reconciled_apart(make):
    d = make(APP, LIB)
    d.record(), d.record(repo=LIB)
    d.deliver(TIMEOUT)
    assert dl.state_of(d.deliver(repo=LIB)) == "delivered" and d.states() == ["ambiguous", "delivered"]
    d.confirm()
    refused(d, "observation_mismatch", d.reconcile, d.seen(LIB))
    refused(d, "observation_mismatch", d.reconcile, d.seen(repository_id=8))
    refused(d, "unknown_delivery", d.reconcile, target=d.want[LIB]["commit"])
    d.reconcile()
    assert d.states() == ["delivered", "delivered"] and [c[:40] for c in d.calls] == [d.want[n]["commit"] for n in (APP, LIB)]


def test_an_unresolved_delivery_blocks_the_next_commit_of_that_repository(make):
    d = make(APP, LIB)
    d.record()
    d.deliver(TIMEOUT)
    first = d.want[APP]["commit"]
    commit(d.wt[APP], "round two\n")
    d.review(step="review-2")
    refused(d, "unresolved", d.record)
    d.record(repo=LIB)                                          # repo kia không bị chặn
    d.confirm(target=first)
    d.reconcile(d.seen(commit=first), target=first)
    d.record()
    assert dl.state_of(d.deliver()) == "delivered" and d.states() == ["delivered", "pending", "delivered"]


# --- tệp ------------------------------------------------------------------------------------------------------------

def sealed(raw: bytes, edit) -> bytes:
    doc = json.loads(raw)
    doc.pop("checksum")
    edit(doc)
    return dl._bytes(doc)


DAMAGE = {
    "empty": (lambda raw: b"", "malformed"), "cut": (lambda raw: raw[:-30], "malformed"),
    "edited": (lambda raw: raw.replace(b'"ambiguous"', b'"delivered"'), "malformed"),
    "version": (lambda raw: raw.replace(b'"version": 2', b'"version": 3'), "unknown_version"),
    "no transition": (lambda raw: sealed(raw, lambda x: x["records"][0]["events"].pop(1)), "malformed"),
    "no evidence": (lambda raw: sealed(raw, lambda x: x["records"][0]["events"][2].update(by="observation")), "malformed"),
    "twice": (lambda raw: sealed(raw, lambda x: x["records"].append(copy.deepcopy(x["records"][0]))), "malformed"),
    "fence back": (lambda raw: sealed(raw, lambda x: x["records"][0]["events"][0].update(fence=9)), "malformed"),
    "sequence back": (lambda raw: sealed(raw, lambda x: x["records"][0]["events"][1].update(seq=2)), "malformed"),
    "sequence ahead": (lambda raw: sealed(raw, lambda x: x["records"][0]["events"][3].update(seq=9)), "malformed"),
    "another send": (lambda raw: sealed(raw, lambda x: x["records"][0]["events"][2].update(send="1" * 32)), "malformed"),
    "no send": (lambda raw: sealed(raw, lambda x: x["records"][0]["events"][1].update(send=None)), "malformed"),
    "proof of another send": (lambda raw: sealed(
        raw, lambda x: x["records"][0]["events"][3]["evidence"].update(send="1" * 32)), "malformed"),
    "no answer before the proof": (lambda raw: sealed(raw, lambda x: x["records"][0]["events"].pop(2)), "malformed"),
    "branch": (lambda raw: sealed(raw, lambda x: x["records"][0]["binding"].update(branch="main")), "malformed"),
    "level": (lambda raw: sealed(raw, lambda x: x["records"][0]["binding"].update(level="branch")), "malformed"),
}


@pytest.mark.parametrize("case", DAMAGE)
def test_a_damaged_ledger_is_refused_and_left_alone(lost, case):
    (damage, code), seen, gone = DAMAGE[case], lost.seen(), lost.gone()
    lost.file.write_bytes(damage(lost.file.read_bytes()))
    for step, how in ((lost.record, {}), (lost.deliver, {}), (lost.reconcile, {"obs": seen}), (lost.confirm, {"proof": gone})):
        refused(lost, code, step, **how)
    refused(lost, "exists", dl.create, lost.root)


def test_a_version_1_ledger_is_refused_whole_and_never_converted(lost):
    """Định dạng AB-PAR-2E: không có mã lần gửi hay số thứ tự, nên không có gì để chứng minh. Không đọc hộ, không chuyển đổi."""
    seen, gone, doc = lost.seen(), lost.gone(), json.loads(lost.file.read_bytes())
    doc.pop("checksum")
    doc["version"] = 1
    doc["records"][0]["events"] = [{k: ev[k] for k in ("state", "by", "at", "fence", "evidence")}
                                   for ev in doc["records"][0]["events"][:3]]
    lost.file.write_bytes(dl._bytes(doc))
    for step, how in ((lost.record, {}), (lost.deliver, {}), (lost.reconcile, {"obs": seen}), (lost.confirm, {"proof": gone})):
        refused(lost, "unknown_version", step, **how)
    refused(lost, "unknown_version", dl.load, lost.root)
    refused(lost, "exists", dl.create, lost.root)


def test_a_lost_ledger_is_never_recreated(lost):
    seen, gone = lost.seen(), lost.gone()
    lost.file.unlink()
    for step, how in ((lost.record, {}), (lost.deliver, {}), (lost.reconcile, {"obs": seen}), (lost.confirm, {"proof": gone})):
        refused(lost, "missing", step, **how)
    refused(lost, "lost", dl.create, lost.root)
    assert not lost.file.exists() and len(lost.calls) == 1


@pytest.mark.parametrize("case", ["file link", "hard link", "folder link", "open folder", "checkout"])
def test_an_unsafe_path_is_refused(d, case):
    folder, aside = d.file.parent, d.root / "aside"
    if case == "file link":
        d.file.rename(aside), d.file.symlink_to(aside)
    elif case == "hard link":
        os.link(d.file, aside)
    elif case == "folder link":
        folder.rename(aside), folder.symlink_to(aside)
    elif case == "open folder":
        folder.chmod(0o770)
    else:
        (folder / ".git").mkdir()
    refused(d, "unsafe_path", d.record)


@pytest.mark.parametrize("change", [
    {"plan": plan(2)}, {"chain": "wf-0", "branch": "agent/wf-0"}, {"workspace": "other"}, {"level": "merge"},
    {"step": "review-2"}, {"attempt": "a2"}, {"content_digest": H}, {"approval": H}, {"spec_digest": H},
    {"approval_id": "ref-2"}, {"accepted": H}, *[{"repos": {k: v}} for k, v in (
        ("repository_id", 8), ("canonical", "acme/new"), ("origin", "acme/new"), ("path", "/x"), ("base", "c" * 40),
        ("tree", "c" * 40))]], ids=str)
def test_no_bound_field_can_differ_from_what_is_delivered(d, change):
    """Sổ bị viết lại với checksum đúng: mỗi trường đã gắn được so lại với bằng chứng sống trước khi gọi transport."""
    d.record()

    def edit(doc):
        b = doc["records"][0]["binding"]
        b["repos"][APP].update(change["repos"]) if "repos" in change else b.update(change)
    d.file.write_bytes(sealed(d.file.read_bytes(), edit))
    refused(d, "binding_conflict", d.deliver)
    assert d.calls == []
    if not change.keys() & {"chain", "level", "step", "attempt", "content_digest", "approval"} and "tree" not in str(change):
        d.file.write_bytes(sealed(d.file.read_bytes(), lambda x: x["records"][0]["events"].append(
            x["records"][0]["events"][0] | {"state": "attempted", "by": "claim", "send": "1" * 32, "seq": 3}) or x.update(seq=3)))
        refused(d, "not_admitted", d.reconcile)
        refused(d, "not_admitted", d.confirm)


def test_a_full_ledger_still_takes_the_outcome(d, monkeypatch):
    size = len(d.file.read_bytes())
    monkeypatch.setattr(dl, "LEDGER_MAX", size + dl.GROWTH)
    refused(d, "too_large", d.record)
    monkeypatch.setattr(dl, "LEDGER_MAX", size + 2500 + dl.GROWTH)
    d.record()
    held = len(d.file.read_bytes())
    d.deliver(TIMEOUT)
    d.confirm(d.gone(kind="transport_exited", source="s" * 80))
    assert dl.state_of(d.reconcile(d.seen(commit="b" * 40, source="s" * 80))) == "needs_operator"
    assert len(d.file.read_bytes()) - held < dl.GROWTH - 500     # chừa cho các số dài hơn


# --- chưa nối, đường cũ nguyên --------------------------------------------------------------------------------------

def test_only_the_unwired_gate_uses_this_module_and_the_deployed_workflow_is_unchanged():
    """Mặc định tắt: `gated_delivery.py` (AB-PAR-2H) cũng chưa ai nhập (test_gated_delivery). Bước nối vào luồng thật
    (docs/architecture.md, AB-PAR-2E) bỏ test này."""
    users = [str(p.relative_to(TOP)) for top in ("src", "deploy") for p in (TOP / top).rglob("*")
             if p.is_file() and "__pycache__" not in p.parts and p.name != "delivery_ledger.py"
             and b"delivery_ledger" in p.read_bytes()]
    assert users == ["src/agent_bridge/gated_delivery.py"]
    workflow = (TOP / "deploy/box/workflows/review_loop.py").read_bytes()
    assert hashlib.sha256(workflow).hexdigest() == "68cc39b2091f8f561dbd6ecd684066fe9fe294b1cf55420a6b8c3ee07f4ea6ce"
    assert delivery.DELIVERED == "delivered"
