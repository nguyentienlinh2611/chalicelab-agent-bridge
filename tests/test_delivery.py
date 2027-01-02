"""AB-PAR-2D: giao một commit đã soát tới đích đã ghim. Repo, sổ và STATE giả của test_hostexec; GitHub là hai repo bare trên đĩa
(`good` đứng thay địa chỉ đã duyệt, `evil` là đích sai). `origin` chỉ là chữ trong cấu hình: không lệnh nào tới mạng."""
import copy
import hashlib
import os
import subprocess
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_hostexec import REPO, RUN, T0, commit, entry_patch, gate, git  # noqa: F401  (fixture)

from agent_bridge import delivery, gateway, hostexec, identity, review_store, rundir, runs

Refused = hostexec.Refused
REMOTE = "https://github.com/acme/app.git"
BRANCH = f"refs/heads/agent/{RUN}"
SECRET = "https://x:ghp_SECRET@evil.example/app.git"
TOP = Path(__file__).parents[1]


def refs(bare) -> dict:
    return dict(line.split()[::-1] for line in git(bare, "for-each-ref", "--format=%(objectname) %(refname)").splitlines())


def approve(entry, step, attempt, expected) -> dict:
    """Bằng chứng mà cổng sẽ dựng cho một lượt soát do nó cấp, trên bản soát đã xuất bản của lượt đó."""
    art = review_store.publish(entry, step, attempt, expected)
    return {"version": 1, "workspace": entry["workspace"], "run_id": entry["run_id"], "step": step, "attempt": attempt,
            "verdict": "APPROVE", "content_digest": art["manifest"]["content_digest"], "repos": copy.deepcopy(expected)}


def at_head(wt) -> dict:
    return {"commit": git(wt, "rev-parse", "HEAD"), "tree": git(wt, "rev-parse", "HEAD^{tree}")}


@pytest.fixture
def d(gate):  # noqa: F811
    gate.state.chmod(0o700)
    good, evil = gate.tmp / "good.git", gate.tmp / "evil.git"
    for bare in (good, evil):
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    git(gate.source, "config", "remote.origin.url", "https://github.com/Acme/App.git")
    host = runs.book_read(gateway.BOOK, RUN)["host"]
    s = SimpleNamespace(gate=gate, wt=gate.wt, source=gate.source, good=good, evil=evil, calls=[])

    def row(level="pr", repos=host["repos"], pins=None, **inputs):
        pins = pins or {n: {"host": "github.com", "repository_id": i + 7, "origin": f"acme/{'app' if n == REPO else n}",
                            "canonical": f"acme/{'app' if n == REPO else n}", "path": r["source"]}
                        for i, (n, r) in enumerate(repos.items())}
        pinned = identity.row(pins, {n: r["base"] for n, r in repos.items()}, T0)
        runs.book_write(gateway.BOOK, RUN, workspace="cl", chain=RUN, now=T0, host={**host, "repos": repos,
                        "repo_identity": pinned}, inputs={"deliver": level, "nonce": "0" * 32 + pinned["mark"], **inputs})
        return runs.book_read(gateway.BOOK, RUN)

    def transport(argv, env, timeout, before=None):
        """Mạng giả: đúng lệnh đã chuẩn bị, chỉ đổi địa chỉ đã ghim thành repo bare cục bộ và giao thức thành `file`."""
        s.calls.append((argv, env, timeout))
        assert argv.count(REMOTE) == 1 and good.parent == gate.tmp
        if before:
            before()
        return rundir._run([str(good) if a == REMOTE else a for a in argv], timeout=timeout,
                           env={**env, "GIT_ALLOW_PROTOCOL": "file"})

    s.row, s.transport, s.entry = row, transport, row()
    s.expected = {REPO: at_head(gate.wt)}
    s.approval = approve(s.entry, "review-1", "a1", s.expected)
    s.args = lambda **kw: [{"entry": s.entry, "repo": REPO, "step": "review-1", "attempt": "a1",
                            "approval": s.approval, **kw}[k] for k in ("entry", "repo", "step", "attempt", "approval")]
    s.deliver = lambda via=transport, **kw: delivery.deliver(*s.args(**kw), transport=via)
    return s


def claims() -> list[str]:
    return [p.name for p in (hostexec.PRIVATE / delivery.ROOT).glob("*/*/*/[0-9a-f]*")]


def refused(d, match=None, **kw) -> str:
    """Từ chối trước khi gọi `transport`, không giữ chỗ, và lời từ chối không mang địa chỉ hay bí mật."""
    with pytest.raises(Refused, match=match) as e:
        d.deliver(**kw)
    assert d.calls == [] and claims() == [] and refs(d.good) == refs(d.evil) == {}
    assert not any(x in str(e.value) for x in ("://", "SECRET", "evil"))
    return str(e.value)


# ---------------------------------------------------------------- đường được phép

@pytest.mark.parametrize("level", ["pr", "merge"])
def test_exactly_the_reviewed_commit_goes_to_exactly_the_run_branch(d, level):
    d.entry = d.row(level)
    got = delivery.prepare(*d.args())
    head = d.expected[REPO]["commit"]
    assert (got.remote, got.ref, got.refspec) == (REMOTE, BRANCH, f"{head}:{BRANCH}")
    assert claims() == []                                       # `prepare` không giữ chỗ
    assert d.deliver() == "delivered"
    assert refs(d.good) == {BRANCH: head} and refs(d.evil) == {}
    (argv, env, timeout), = d.calls
    assert argv[0] == rundir.GIT and argv[argv.index("--"):] == ["--", REMOTE, f"{head}:{BRANCH}"]
    assert not [a for a in argv if a.startswith(("+", "-f", "--force", "--mirror", "--all", "--tags", "--delete"))]
    assert "http.followRedirects=false" in argv and timeout == delivery.TIMEOUT
    assert env == delivery.ENV and env["GIT_ALLOW_PROTOCOL"] == "https"
    assert not [k for k in env if any(x in k for x in ("TOKEN", "ASKPASS", "SSH", "PROXY", "COUNT"))]


def test_a_renamed_repository_is_addressed_by_its_confirmed_name(d):
    pins = copy.deepcopy(d.entry["host"]["repo_identity"]["repos"])
    pins[REPO]["canonical"] = "acme/new-app"
    assert delivery.prepare(*d.args(entry=d.row(pins=pins))).remote == "https://github.com/acme/new-app.git"


# ---------------------------------------------------------------- bằng chứng duyệt

def test_an_approval_belongs_to_one_attempt_even_when_two_hold_the_same_commits(d):
    """Hai lượt soát đã xuất bản, cùng commit, cùng tree, cùng nội dung; chỉ a1 được duyệt."""
    other = review_store.publish(d.entry, "review-1", "a2", d.expected)["manifest"]
    assert other["content_digest"] == d.approval["content_digest"] and other["repos"][REPO]["commit"] == \
        d.approval["repos"][REPO]["commit"]
    refused(d, "exactly this review attempt", attempt="a2")
    refused(d, "no review artifact", attempt="a3", approval={**d.approval, "attempt": "a3"})       # lượt không có bản soát
    review_store.publish(d.entry, "review-2", "a1", d.expected)
    refused(d, "exactly this review attempt", step="review-2")
    assert d.deliver() == "delivered"


@pytest.mark.parametrize("change", [
    {"version": 2}, {"workspace": "other"}, {"run_id": "wf-2"}, {"step": "review-2"}, {"attempt": "a2"},
    {"verdict": "REQUEST_CHANGES"}, {"verdict": None}, {"content_digest": "sha256:" + "0" * 64}, {"content_digest": None},
    {"repos": {}}, {"repos": None}, {"repos": {"other": {"commit": "0" * 40, "tree": "0" * 40}}}, {"extra": 1},
    *[{"repos": (k, v)} for k in ("commit", "tree") for v in ("0" * 40, "HEAD", "abc123", None)]], ids=str)
def test_evidence_that_is_not_bound_to_this_review_is_refused(d, change):
    got = {**copy.deepcopy(d.approval), **change}
    if isinstance(change.get("repos"), tuple):
        k, v = change["repos"]
        got["repos"] = {REPO: {**d.expected[REPO], k: v}}
    refused(d, approval=got)


@pytest.mark.parametrize("key", ["version", "workspace", "run_id", "step", "attempt", "verdict", "content_digest", "repos"])
def test_incomplete_evidence_is_refused(d, key):
    refused(d, "exactly this review attempt", approval={k: v for k, v in d.approval.items() if k != key})


def test_the_box_result_a_plan_review_and_advice_are_not_evidence(d):
    head = {REPO: d.expected[REPO]["commit"]}
    row = {"step": "review-1", "heads": head, "verdict": "APPROVE"}         # khuôn của review_loop.py: không có lượt
    for got in (None, row, {"status": "approved", "log": [row]}, "VERDICT: APPROVE"):
        refused(d, "exactly this review attempt", approval=got)
    for step in ("review-proposal", "advice-1"):
        refused(d, "exactly this review attempt", step=step, approval=approve(d.entry, step, "a1", d.expected))


# ---------------------------------------------------------------- sổ, bản ghim, nhánh, worktree

def damaged(d, path, value):
    got = copy.deepcopy(d.entry)
    *above, last = path
    at = got
    for k in above:
        at = at[k]
    if value is KeyError:
        del at[last]
    else:
        at[last] = value
    return got


PINS = ("host", "repo_identity", "repos", REPO)


@pytest.mark.parametrize("path, value, match", [
    (("inputs", "deliver"), "branch", "delivery level"), (("inputs", "deliver"), KeyError, "delivery level"),
    (("inputs", "deliver"), "PR", "delivery level"), (("inputs", "deliver"), ["pr"], "delivery level"),
    (("host", "branch"), "agent/wf-2", "run record"), (("host", "branch"), "main", "run record"),
    (("run_id",), "wf-2", "branch of this run"), (("host",), KeyError, "run record"), (("mode",), "box", "run record"),
    (("host", "repo_identity"), KeyError, "pinned"), (("identity_pin",), KeyError, "pinned"),
    (("identity_pin",), "." + "0" * 64, "pinned"), ((*PINS, "canonical"), "evil/app", "pinned"),
    ((*PINS, "repository_id"), 8, "pinned"), ((*PINS, "repository_id"), KeyError, "pinned"),
    (("host", "repos", REPO, "base"), "0" * 40, "pinned")], ids=str)
def test_a_record_or_pin_that_does_not_fit_is_refused(d, path, value, match):
    refused(d, match, entry=damaged(d, path, value))


def test_a_pin_for_another_folder_or_repository_is_refused(d):
    pins = copy.deepcopy(d.entry["host"]["repo_identity"]["repos"])
    pins[REPO]["path"] = str(d.gate.tmp / "elsewhere")
    refused(d, "pinned", entry=d.row(pins=pins))
    refused(d, "not part of this run", entry=d.row(), repo="other")
    d.entry = d.row(pins={REPO: {**pins[REPO], "path": str(d.source), "origin": "acme/other", "canonical": "acme/other"}})
    refused(d, "run worktree is not the approved one")           # bản ghim khớp sổ, nhưng worktree thật là repo khác


LOCAL = {
    "head moved": lambda d: commit(d.wt, {"NEW.md": "later\n"}, "later"),
    "head rewound": lambda d: git(d.wt, "reset", "-q", "--hard", "HEAD~1"),
    "other branch": lambda d: git(d.wt, "checkout", "-q", "-b", "agent/other"),
    "detached": lambda d: git(d.wt, "checkout", "-q", "--detach"),
    "pushurl": lambda d: git(d.source, "config", "remote.origin.pushurl", SECRET),
    "other origin": lambda d: git(d.source, "config", "remote.origin.url", "https://github.com/evil/app.git"),
    "insteadOf": lambda d: git(d.source, "config", f"url.{SECRET}.insteadOf", "https://github.com/"),
    "pushDefault": lambda d: git(d.source, "config", "remote.pushDefault", "evil"),
    "pushRemote": lambda d: git(d.source, "config", f"branch.agent/{RUN}.pushRemote", "evil"),
    "helper": lambda d: git(d.source, "config", "credential.helper", "!evil"),
    "ssh": lambda d: git(d.source, "config", "core.sshCommand", "evil"),
}


@pytest.mark.parametrize("case", LOCAL)
def test_a_changed_worktree_branch_or_config_is_refused(d, case):
    LOCAL[case](d)
    refused(d)


def test_every_repository_of_the_run_must_still_be_as_reviewed(d):
    source, wt = d.gate.tmp / "lib", d.wt.parent / "lib"
    git(d.gate.tmp, "clone", "-q", str(d.gate.tmp / "origin.git"), str(source))
    git(source, "config", "remote.origin.url", "https://github.com/Acme/lib.git")
    git(source, "worktree", "add", "-q", "-b", f"agent/{RUN}", str(wt))
    base = git(source, "rev-parse", "HEAD")
    d.entry = d.row(repos={**d.entry["host"]["repos"], "lib": {"source": str(source), "base": base}})
    refused(d, "do not match the run repositories")             # bằng chứng chỉ phủ một trong hai repo
    d.approval = approve(d.entry, "review-1", "both", {**d.expected, "lib": at_head(wt)})
    refused(d, "no new commit", repo="lib", attempt="both")
    commit(wt, {"x": "1\n"}, "after the review")
    refused(d, "not at the reviewed commit in lib", attempt="both")
    git(wt, "reset", "-q", "--hard", base)
    assert d.deliver(attempt="both") == "delivered"


# ---------------------------------------------------------------- cấu hình đổi SAU khi chuẩn bị

def test_nothing_changed_after_the_check_can_move_the_push(d, monkeypatch):
    """Ngay trước lệnh push: viết lại địa chỉ, pushDefault, pushRemote, config.worktree, hook, helper, ssh và biến môi trường."""
    ran = d.gate.tmp / "ran"
    program = d.gate.tmp / "program"
    program.write_text(f"#!/bin/sh\necho x >> {ran}\n")
    program.chmod(0o755)

    def spoil():
        rewrite = (f"url.{d.evil}.insteadOf", str(d.good))
        git(d.source, "config", "extensions.worktreeConfig", "true")
        for where in (["-C", str(d.source), "config"], ["-C", str(d.wt), "config", "--worktree"], ["config", "--global"]):
            for k, v in (rewrite, ("remote.pushDefault", "evil"), (f"branch.agent/{RUN}.pushRemote", str(d.evil)),
                         ("remote.origin.pushurl", str(d.evil)), ("core.sshCommand", str(program)),
                         ("credential.helper", f"!{program}"), ("core.hooksPath", str(d.gate.tmp / "hooks"))):
                subprocess.run(["git", *where, k, v], check=True)
        for hooks in (d.gate.tmp / "hooks", d.source / ".git/hooks"):
            hooks.mkdir(exist_ok=True)
            (hooks / "pre-push").write_bytes(program.read_bytes())
            (hooks / "pre-push").chmod(0o755)
        for k, v in {"GIT_DIR": str(d.evil), "GIT_SSH_COMMAND": str(program), "GIT_ASKPASS": str(program),
                     "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": rewrite[0], "GIT_CONFIG_VALUE_0": rewrite[1],
                     "HTTPS_PROXY": "http://evil.example"}.items():
            monkeypatch.setenv(k, v)

    def late(argv, env, timeout):
        p = d.transport(argv, env, timeout, before=spoil)
        own = subprocess.run([*argv[:argv.index("push")], "config", "--list", "--show-scope", "--name-only"], env=env,
                             capture_output=True, text=True, check=True).stdout.split("\n")
        seen.extend(x for x in own if x and not x.startswith("command"))
        return p
    seen: list[str] = []
    assert d.deliver(late) == "delivered"
    for k in [k for k in os.environ if k.startswith(("GIT_CONFIG_", "GIT_DIR", "GIT_SSH", "GIT_ASKPASS"))]:
        monkeypatch.delenv(k)                                   # GIT_DIR cài ở trên làm cả `refs` đọc nhầm repo
    assert refs(d.good) == {BRANCH: d.expected[REPO]["commit"]} and refs(d.evil) == {} and not ran.exists()
    assert sorted(seen) == ["local\tcore.bare", "local\tcore.filemode", "local\tcore.repositoryformatversion"]
    # Đối chứng: cùng cấu hình đó, một `git push` tự quyết định thì chạy hook và tới repo sai.
    subprocess.run(["git", "-C", str(d.wt), "push", "-q"], env=rundir._env(None) | {"GIT_ALLOW_PROTOCOL": "file"},
                   check=True, capture_output=True, stdin=subprocess.DEVNULL)
    assert BRANCH in refs(d.evil) and ran.exists()


def test_the_prepared_environment_itself_allows_only_https(d):
    def no_protocol_swap(argv, env, timeout):
        return rundir._run([str(d.good) if a == REMOTE else a for a in argv], timeout=timeout, env=env)
    assert d.deliver(no_protocol_swap) == "unknown" and refs(d.good) == {}


def test_a_branch_that_moves_after_the_check_does_not_change_what_is_sent(d):
    def moved(argv, env, timeout):
        return d.transport(argv, env, timeout, before=lambda: commit(d.wt, {"NEW.md": "sneaked in\n"}, "later"))
    assert d.deliver(moved) == "delivered"
    assert refs(d.good) == {BRANCH: d.expected[REPO]["commit"]}


def test_a_tampered_object_never_becomes_the_branch(d):
    sha = git(d.wt, "rev-parse", "HEAD:NEW.md")
    path = d.source / ".git/objects" / sha[:2] / sha[2:]
    path.chmod(0o644)
    path.write_bytes(zlib.compress(b"blob 4\0evil"))
    assert d.deliver() in ("rejected", "unknown") and refs(d.good) == {}


def test_settings_from_outside_the_isolated_repository_stop_the_delivery(d, monkeypatch):
    extra = d.gate.tmp / "extra"
    extra.write_text(f"[url \"{d.evil}\"]\n\tinsteadOf = https://github.com/\n")
    with monkeypatch.context() as m:
        m.setitem(delivery.ENV, "GIT_CONFIG_GLOBAL", str(extra))
        refused(d, "unexpected git settings")
    assert d.deliver() == "delivered"                            # bản dở không dùng mất lượt giao


# ---------------------------------------------------------------- kết quả, không tự thử lại

def again(d):
    n = len(d.calls)
    with pytest.raises(Refused, match="already attempted"):
        d.deliver()
    assert len(d.calls) == n


def test_a_branch_that_moved_on_the_remote_is_never_overwritten(d):
    other = commit(d.gate.tmp / "seed", {"other": "1\n"}, "someone else")
    subprocess.run(["git", "-C", str(d.good), "fetch", "-q", str(d.gate.tmp / "seed"), f"main:{BRANCH}"], check=True,
                   capture_output=True)
    assert d.deliver() == "rejected" and refs(d.good) == {BRANCH: other}
    again(d)


def test_a_hook_of_the_remote_may_reject(d):
    hook = d.good / "hooks/pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    assert d.deliver() == "rejected" and refs(d.good) == {}


@pytest.mark.parametrize("how", ["timeout", "error"])
def test_a_push_that_arrived_but_was_not_confirmed_is_unknown_and_not_repeated(d, how):
    def lost(argv, env, timeout):
        assert d.transport(argv, env, timeout).returncode == 0
        if how == "error":
            raise RuntimeError(SECRET)
    assert d.deliver(lost) == "unknown"
    assert refs(d.good) == {BRANCH: d.expected[REPO]["commit"]} and len(d.calls) == 1
    again(d)


def test_a_crash_or_a_second_caller_cannot_send_twice(d):
    def dies(argv, env, timeout):
        again(d)                                                # người gọi thứ hai trong lúc lượt đầu còn chạy
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        d.deliver(dies)
    again(d)
    assert refs(d.good) == {} and claims() == [d.expected[REPO]["commit"]]


def test_a_new_reviewed_commit_moves_the_branch_forward(d):
    assert d.deliver() == "delivered"
    commit(d.wt, {"NEW.md": "round two\n"}, "fix")
    want = {REPO: at_head(d.wt)}
    with pytest.raises(Refused, match="not at the reviewed commit"):
        d.deliver()
    assert len(d.calls) == 1
    assert d.deliver(step="review-2", approval=approve(d.entry, "review-2", "a1", want)) == "delivered"
    assert refs(d.good) == {BRANCH: want[REPO]["commit"]}


SPEC = f"{'a' * 40}:{BRANCH}"


@pytest.mark.parametrize("code, text, want", [
    (0, f"To x\n*\t{SPEC}\t[new branch]\nDone\n", "delivered"), (0, f"To x\n \t{SPEC}\ta..b\nDone\n", "delivered"),
    (0, f"To x\n=\t{SPEC}\t[up to date]\nDone\n", "delivered"),
    (1, f"To x\n!\t{SPEC}\t[rejected] (fetch first)\nDone\n", "rejected"),
    (1, f"To x\n!\t{SPEC}\t[remote rejected] (protected)\nDone\n", "rejected"),
    (1, f"To x\n!\t{SPEC}\t[remote failure] (no status)\nDone\n", "unknown"),
    (1, f"To x\n!\t{SPEC}\t[remote rejected] (unpacker error)\n", "unknown"),      # thiếu Done
    (1, f"To x\n*\t{SPEC}\t[new branch]\nDone\n", "unknown"), (0, f"To x\n!\t{SPEC}\t[rejected] (x)\nDone\n", "unknown"),
    (0, f"To x\n+\t{SPEC}\ta...b (forced update)\nDone\n", "unknown"), (0, "", "unknown"), (128, "", "unknown"),
    (0, f"To x\n*\t{SPEC}x\t[new branch]\nDone\n", "unknown"), (-9, f"To x\n*\t{SPEC}\t[new branch]\nDone\n", "unknown"),
    (0, f"To x\n*\t{SPEC}\t[new branch]\n*\t{'a' * 40}:refs/heads/main\t[new branch]\nDone\n", "unknown")])
def test_only_a_complete_answer_about_this_refspec_counts(code, text, want):
    assert delivery._outcome(subprocess.CompletedProcess([], code, text.encode()), SPEC) == want


# ---------------------------------------------------------------- chưa nối, đường cũ nguyên

def test_only_the_unwired_ledger_uses_delivery_and_the_deployed_workflow_is_unchanged():
    """Mặc định tắt: `delivery_ledger.py` (AB-PAR-2E), `review_evidence.py` (AB-PAR-2F) và `gated_delivery.py` (AB-PAR-2H) cũng chưa nối;
    bước nối vào phiên bản workflow mới (docs/architecture.md) bỏ test này."""
    users = [str(p.relative_to(TOP)) for top in ("src", "deploy") for p in (TOP / top).rglob("*.py")
             if p.name != "delivery.py" and any(x in p.read_text() for x in (
                 "import delivery", "delivery.deliver", "delivery.prepare", "agent_bridge.delivery", delivery.ROOT))]
    assert sorted(users) == ["src/agent_bridge/delivery_ledger.py", "src/agent_bridge/gated_delivery.py",
                             "src/agent_bridge/review_evidence.py"]
    workflow = (TOP / "deploy/box/workflows/review_loop.py").read_bytes()
    assert hashlib.sha256(workflow).hexdigest() == "68cc39b2091f8f561dbd6ecd684066fe9fe294b1cf55420a6b8c3ee07f4ea6ce"
