"""Xem trước chính sách (AB-AUTO-1). Nửa đầu: hàm thuần trên ba mẫu kế hoạch đã làm sạch, mỗi lần đổi đúng một chỗ và đòi
đúng mã lý do. Nửa sau: tệp chờ do `start_workflow` thật ghi ra (CAO, origin và máy giả), và lệnh xem trước không để lại gì."""
import copy
import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from local_push import local_push
from test_gateway import (  # noqa: F401 (clock, state, host_state là fixture)
    RUN_OPTIONS, WS, asked_host_run, clock, configure, host_state, hstart, put, set_workspaces, start, state,
)

from agent_bridge import cao, gateway, policy, runs, telegram

NOW = 1_800_000_000.0
A, B, C = "a" * 40, "b" * 40, "c" * 40
SHA = {k: "sha256:" + str(n) * 64 for n, k in enumerate(("origin", *policy.FINGERPRINTS), 1)}
PR = list(policy.LEVEL_ACTIONS["pr"])
CHAIN = "wf-20270101-000000-aaaa"
PIN = {"head": B, "dirty": 0, "digest": "sha256:" + "d" * 64}


def sign(g):
    return {**g, "digest": policy.grant_digest(g)}


def grant_for(p, *, actions, **fields):
    return sign({
        "version": 1, "revision": 3, "digest": "sha256:" + "0" * 64,
        "owner": {"name": "owner", "source": "example", "reference": "example only"},
        "issued_at": NOW - 60, "expires_at": NOW + 3600, "revoked_at": None,
        "task": {"id": "TASK-1", "chain": None, **{f"{k}_digest": policy.digest(p[k])
                                                   for k in ("objective", "criteria", "decisions")}},
        "workspace": p["workspace"],
        "repos": {n: {"source": p["sources"][n], "origin": SHA["origin"], "base": b} for n, b in p["repos"].items()},
        "deliver": "pr", "actions": actions,
        "classification": {"effects_digest": policy.effects_digest(p), "actions": actions},
        "fingerprints": {k: SHA[k] for k in policy.FINGERPRINTS},
        "executors": [["opus", "high"]], "reviewers": [["gpt-6-astra", "high"]],
        "budget": {"runs": 3, "rounds": 9, "seconds": 30_000, "test_seconds": 900}, **fields})


def plan_file(**inputs):
    """Một tệp chờ như `_start_host` ghi. Chữ là ví dụ đã làm sạch."""
    i = {"objective": "Add a --json flag to the report command.", "criteria": "Tests pass. Open a pull request.",
         "check_cmd": "", "max_rounds": 2, "executor_model": "opus", "executor_effort": "high",
         "reviewer_model": "gpt-6-astra", "reviewer_effort": "high", "step_timeout": 900, "decisions": "",
         "continue_of": "", "mode": "host", "primary": "app", "deliver": "pr",
         "checks": json.dumps({"app": ["pytest -q", 300]}), "base": A, "repos": json.dumps({"app": A}),
         "nonce": "0" * 32, **inputs}
    request = {"workspace": "cl", "sources": {"app": "/home/u/Documents/app"},
               **{k: v for k, v in i.items() if k not in ("base", "repos", "state_pin", "nonce")}}
    return {"requested_at": NOW - 30, "approved_at": None, "request": request, "inputs": i, "show": {}}


def scope_for(p, **fields):
    return policy.Scope(**{"workspace": "cl", "max_deliver": "pr", "options_enabled": True, "checks": p["checks"],
                           "chain": None, "sources": p["sources"], "origins": {"app": SHA["origin"]},
                           "states": {"app": A}, "fingerprints": {k: SHA[k] for k in policy.FINGERPRINTS}, **fields})


ZERO = policy.Usage(0, 0, 0, 0)


def routine():
    """Mẫu 1: code thường kèm PR, run mới."""
    f = plan_file()
    p = policy.read_plan(f)
    return [grant_for(p, actions=[*PR, "run_check"]), f, scope_for(p), ZERO, NOW]


def recheck():
    """Mẫu 2: lượt kiểm lại kiểu QA2B, nối tiếp đúng chuỗi sau một câu trả lời đã ghim."""
    f = plan_file(objective="Recheck the recovery fix.", criteria="Targeted tests only. Update the pull request.",
                  continue_of=CHAIN, decisions=json.dumps([["Keep the old name?", "Yes."]]),
                  branch=f"agent/{CHAIN}", state_pin=json.dumps({"app": PIN}))
    p = policy.read_plan(f)
    g = grant_for(p, actions=[*PR, "run_check", "continue_chain"])
    g["task"]["chain"] = CHAIN
    return [sign(g), f, scope_for(p, chain=CHAIN, states={"app": dict(PIN)}), policy.Usage(1, 2, 7000, 300), NOW]


def protected():
    """Mẫu 3: thao tác được bảo vệ, grant cố liệt kê chúng."""
    f = plan_file(objective="Roll out the new image.", criteria="Merge, deploy to production, rotate the key.",
                  deliver="merge")
    p = policy.read_plan(f)
    wanted = [*PR, "run_check", "merge", "deploy", "production_change", "use_secret"]
    return [grant_for(p, actions=wanted, deliver="merge"), f, scope_for(p, max_deliver="merge"), ZERO, NOW]


def codes(args):
    out = policy.preview(*args)
    assert (out["provenance_verified"], out["requires_existing_approval"], out["authorizes_run"]) == (False, True, False)
    assert out["eligible_for_policy"] is (out["reasons"] == [{"code": "within_grant", "detail": ""}])
    return [f"{r['code']}:{r['detail']}".rstrip(":") for r in out["reasons"]]


@pytest.mark.parametrize("shape", [routine, recheck])
def test_a_plan_inside_the_grant_is_eligible_and_still_needs_the_approval(shape):
    args = shape()
    before = copy.deepcopy(args)
    first = policy.preview(*args)
    assert codes(args) == ["within_grant"] and policy.preview(*copy.deepcopy(args)) == first and args == before
    assert first["policy"] == {"task_id": "TASK-1", "revision": 3, "digest": args[0]["digest"]}


def test_the_same_plan_again_and_its_correction_rounds_stay_eligible_within_the_budget():
    """Cùng kế hoạch lập lại (nonce mới) vẫn trong phạm vi; mọi vòng sửa của nó đã tính trước, không hỏi thêm."""
    args = routine()
    args[1]["inputs"]["nonce"] = "f" * 32
    one = policy.cost(2, 900, {"app": ["pytest -q", 300]}, False)
    assert policy.preview(*args)["budget"]["plan"] == {"runs": 1, "rounds": 2, "seconds": one.seconds,
                                                       "test_seconds": 300}
    args[3] = policy.Usage(2, 4, 2 * one.seconds, 600)
    assert codes(args) == ["within_grant"]
    args[3] = policy.Usage(3, 6, 3 * one.seconds, 900)
    assert codes(args) == ["budget_exceeded:runs", "budget_exceeded:test_seconds"]


@pytest.mark.parametrize("field", policy.BUDGET)
def test_each_cumulative_budget_is_exact(field):
    args = routine()
    mine = getattr(policy.cost(2, 900, {"app": ["pytest -q", 300]}, False), field)
    args[3] = replace(ZERO, **{field: args[0]["budget"][field] - mine})
    assert codes(args) == ["within_grant"]
    args[3] = replace(ZERO, **{field: args[0]["budget"][field] - mine + 1})
    assert codes(args) == [f"budget_exceeded:{field}"]


def test_protected_operations_are_never_eligible_even_when_the_grant_lists_them():
    got = codes(protected())
    assert got == ["delivery_protected:merge", "action_protected:deploy", "action_protected:merge",
                   "action_protected:production_change", "action_protected:use_secret"]


@pytest.mark.parametrize("action", sorted(policy.PROTECTED))
def test_escalation_to_any_protected_action_is_refused(action):
    args = routine()
    args[0]["classification"]["actions"] = [*PR, "run_check", action]
    args[0] = sign(args[0])
    assert codes(args) == [f"action_protected:{action}"]


# --- chữ tự do: khai báo lành tính không làm phạm vi thành xác định

def test_a_benign_action_list_does_not_settle_what_free_text_asks_for():
    """Mọi thứ khớp, `actions` chỉ có việc thường; nhưng không ai phân loại chữ của kế hoạch, hay phân loại thuộc chữ khác:
    không xác định, nên từ chối. Không dò từ khoá: chữ vô hại và chữ đòi deploy cho cùng một kết quả."""
    for text in ("Tests pass. Open a pull request.", "Then run the usual rollout with the stored key."):
        f = plan_file(criteria=text)
        p = policy.read_plan(f)
        g = grant_for(p, actions=[*PR, "run_check"])
        for c in (None, {"effects_digest": policy.effects_digest({**p, "criteria": "other"}), "actions": [*PR, "run_check"]}):
            assert codes([sign({**g, "classification": c}), f, scope_for(p), ZERO, NOW]) == ["action_scope_undetermined"]


def test_a_changed_check_command_makes_the_classification_undetermined():
    args = routine()
    for part in ("inputs", "request"):
        args[1][part]["checks"] = json.dumps({"app": ["make ship", 300]})
    args[2] = replace(args[2], checks={"app": ["make ship", 300]})
    assert codes(args) == ["action_scope_undetermined"]


def classified(actions):
    return lambda g: g["classification"].update(actions=actions)


@pytest.mark.parametrize("change, want", [
    (lambda g: g.update(revoked_at=NOW - 1), ["grant_revoked"]),
    (lambda g: g.update(revoked_at=NOW + 99), ["grant_revoked"]),
    (lambda g: g.update(expires_at=NOW), ["grant_expired"]),
    (lambda g: g.update(issued_at=NOW + 1), ["grant_not_yet_valid"]),
    (lambda g: g.update(workspace="other"), ["workspace_mismatch"]),
    (lambda g: g["task"].update(objective_digest=SHA["tools"]), ["objective_mismatch"]),
    (lambda g: g["task"].update(criteria_digest=SHA["tools"]), ["criteria_mismatch"]),
    (lambda g: g["task"].update(decisions_digest=SHA["tools"]), ["decisions_mismatch"]),
    (lambda g: g["task"].update(chain=CHAIN), ["chain_mismatch"]),
    (lambda g: g["repos"]["app"].update(source="/elsewhere/app"), ["repo_source_mismatch:app"]),
    (lambda g: g["repos"]["app"].update(origin=SHA["tools"]), ["repo_origin_mismatch:app"]),
    (lambda g: g["repos"]["app"].update(base=B), ["repo_base_mismatch:app"]),
    (lambda g: g["repos"].update(more=dict(g["repos"]["app"])), ["repo_set_mismatch"]),
    (lambda g: g.update(deliver="branch"), ["delivery_exceeds_grant:pr"]),
    (lambda g: g.update(executors=[["sonnet", "high"]]), ["executor_not_allowed"]),
    (lambda g: g.update(executors=[["opus", "max"]]), ["executor_not_allowed"]),
    (lambda g: g.update(reviewers=[["gpt-6-astra", "low"]]), ["reviewer_not_allowed"]),
    (lambda g: g.update(reviewers=[]), ["reviewer_not_allowed"]),
    *((lambda g, f=f: g["fingerprints"].update({f: SHA["origin"]}), [f"fingerprint_mismatch:{f}"])
      for f in policy.FINGERPRINTS),
    (lambda g: g["actions"].remove("open_pull_request"), ["action_not_granted:open_pull_request"]),
    (lambda g: g["actions"].append("tidy_up"), ["action_unknown:tidy_up"]),
    (classified([*PR, "run_check", "tidy_up"]), ["action_unknown:tidy_up"]),
    (classified(PR), ["action_scope_incomplete:run_check"]),
    (classified([*PR, "run_check", "ask_reviewer"]), ["action_not_granted:ask_reviewer", "action_not_in_plan:ask_reviewer"]),
])
def test_one_change_in_the_grant_is_refused_with_its_own_reason(change, want):
    args = routine()
    args[0] = copy.deepcopy(args[0])
    change(args[0])
    args[0] = sign(args[0])
    assert codes(args) == want


def test_an_edited_grant_no_longer_matches_its_digest():
    args = routine()
    args[0]["budget"]["runs"] = 99
    assert codes(args) == ["grant_digest_mismatch"]


@pytest.mark.parametrize("field, value", [
    ("version", 2), ("version", True), ("revision", 0), ("digest", "x"), ("owner", {"name": "o"}),
    ("owner", {"name": "o", "source": "telegram", "reference": "r"}), ("expires_at", NOW - 999), ("expires_at", "soon"),
    ("revoked_at", "no"), ("task", {}), ("repos", {}), ("deliver", "yolo"), ("actions", "all"), ("actions", ["a", "a"]),
    ("classification", {"actions": []}), ("fingerprints", {}), ("executors", [["opus", ""]]), ("reviewers", None),
    ("budget", {"runs": 1}), ("budget", {"runs": True, "rounds": 1, "seconds": 1, "test_seconds": 1}), ("extra", 1)])
def test_a_malformed_grant_is_refused(field, value):
    args = routine()
    args[0][field] = value
    assert [c.split(":")[0] for c in codes(args)] == ["grant_malformed"]


@pytest.mark.parametrize("grant", [None, [], {}, "x"])
def test_no_grant_is_refused(grant):
    args = routine()
    args[0] = grant
    assert codes(args) == ["grant_malformed:grant"]


@pytest.mark.parametrize("data", [b"", b"{", b'{"a": 1, "a": 2}', b'{"a": NaN}', b"\xff"])
def test_an_ambiguous_grant_file_does_not_parse(data):
    with pytest.raises(ValueError):
        policy.loads(data)


@pytest.mark.parametrize("inputs, want", [
    ({"reviewer_model": "", "reviewer_effort": ""}, ["reviewer_missing"]),
    ({"executor_model": "", "executor_effort": ""}, ["executor_missing"]),
    ({"reviewer_effort": "xhigh"}, ["reviewer_not_allowed"]),
    ({"executor_model": "sonnet"}, ["executor_not_allowed"]),
    ({"advice": "true"}, ["action_not_granted:ask_reviewer", "action_scope_incomplete:ask_reviewer"]),
    ({"mode": "box"}, ["plan_unsupported:mode"]),
    ({"advice_resume": "{}"}, ["plan_unsupported:advice_resume"]),
    ({"run_as": "root"}, ["plan_malformed:unknown_input"]),
    ({"check_cmd": "make ship"}, ["plan_malformed:check_cmd"]),
    ({"deliver": "yolo"}, ["plan_malformed:deliver"]),
    ({"max_rounds": True}, ["plan_malformed:max_rounds"]),
    ({"repos": "{"}, ["plan_malformed:repos"]),
    ({"base": B}, ["plan_malformed:base"]),
    ({"decisions": '[["q", "a"]]'}, ["plan_malformed:decisions"]),
    ({"branch": "agent/x"}, ["plan_malformed:unknown_input"]),
])
def test_one_change_in_the_plan_is_refused_with_its_own_reason(inputs, want):
    args = routine()
    args[1] = plan_file(**inputs)
    assert codes(args) == want


@pytest.mark.parametrize("field, text", [
    ("repos", f'{{"app": "{B}", "app": "{A}"}}'),
    ("checks", '{"app": ["make ship", 300], "app": ["pytest -q", 300]}'),
    ("state_pin", '{"app": {"head": "x"}, "app": %s}' % json.dumps(PIN)),
    ("state_pin", '{"app": {"head": "x", %s}' % json.dumps(PIN)[1:]),       # khoá lặp ở tầng trong
    ("state_pin", '{"app": NaN}')])
def test_an_ambiguous_json_text_inside_the_plan_is_refused(field, text):
    """Khoá lặp mà giá trị cuối khớp grant: bộ đọc thường lấy giá trị cuối và cho qua."""
    args = recheck() if field == "state_pin" else routine()
    for part in ("inputs", "request"):
        if field in args[1][part]:
            args[1][part][field] = text
    assert codes(args) == [f"plan_malformed:{field}"]


def test_a_plan_file_that_disagrees_with_itself_or_is_old_is_refused():
    args = routine()
    args[1]["request"]["objective"] = "Something else."
    assert codes(args) == ["plan_malformed:request"]
    for fields in ({"requested_at": NOW - runs.PENDING_TTL - 1}, {"approved_at": NOW - runs.PENDING_TTL - 1}):
        args = routine()
        args[1].update(fields)
        assert codes(args) == ["plan_expired"]
    args = routine()
    args[1] = {**args[1], "request": {"kind": "register", "workspace": "cl"}}
    assert codes(args) == ["plan_unsupported:kind"]
    args[1] = None
    assert codes(args) == ["plan_malformed:plan"]


@pytest.mark.parametrize("fields, want", [
    ({"states": {"app": B}}, ["repo_state_changed:app"]),
    ({"states": {"app": None}}, ["repo_state_unknown:app"]),
    ({"states": {}}, ["repo_state_unknown:app"]),
    ({"origins": {"app": SHA["tools"]}}, ["repo_origin_mismatch:app"]),
    ({"origins": {"app": None}}, ["repo_origin_unknown:app"]),
    ({"sources": {"app": "/elsewhere/app"}}, ["repo_source_mismatch:app"]),
    ({"max_deliver": "branch"}, ["delivery_exceeds_workspace:pr"]),
    ({"options_enabled": False}, ["options_not_enabled"]),
    ({"checks": {}}, ["checks_changed"]),
    ({"fingerprints": {**SHA, "profiles": None}}, ["fingerprint_unknown:profiles"]),
    ({"fingerprints": {**SHA, "capabilities": SHA["origin"]}}, ["fingerprint_mismatch:capabilities"]),
])
def test_the_grant_and_plan_stay_but_the_machine_changed(fields, want):
    args = routine()
    args[2] = replace(args[2], **fields)
    assert codes(args) == want


def test_a_continuation_needs_its_own_chain_answer_and_unchanged_worktree():
    for field, value, want in (("states", {"app": {**PIN, "dirty": 1}}, ["repo_state_changed:app"]),
                               ("chain", None, ["chain_unknown"]),
                               ("chain", "wf-other", ["chain_mismatch"])):
        args = recheck()
        args[2] = replace(args[2], **{field: value})
        assert codes(args) == want
    args = recheck()
    for part in ("inputs", "request"):
        args[1][part]["decisions"] = json.dumps([["Keep the old name?", "No, and ship it."]])
    assert codes(args) == ["decisions_mismatch", "action_scope_undetermined"]


def test_what_cannot_be_read_is_refused():
    args = routine()
    assert codes([*args[:2], None, ZERO, NOW]) == ["scope_unknown"]
    assert codes([*args[:3], None, NOW]) == ["usage_unknown"]
    for field in policy.BUDGET:
        for bad in (-1, True, 0.0, None):
            assert codes([*args[:3], replace(ZERO, **{field: bad}), NOW]) == ["usage_unknown"]
    assert codes([*args[:4], float("nan")]) == ["clock_unknown"]


# ---------------------------------------------------------------- tệp chờ thật, máy giả

PICKS = {"executor_model": "opus", "executor_effort": "high", "reviewer_model": "gpt-6-astra", "reviewer_effort": "high"}
BOX = Path(__file__).parents[1] / "deploy" / "box"


@pytest.fixture
def bridge(host_state, state):
    hs = host_state
    configure(state, run_options=RUN_OPTIONS)
    store = state.root / "home" / ".aws" / "cli-agent-orchestrator"
    (store / "agent-store").mkdir(parents=True)
    (store / "workflows").mkdir()
    for name in ("claude_host_executor", "codex_reviewer"):
        text = (BOX / "profiles" / f"{name}.md").read_text()
        (store / "agent-store" / f"{name}.md").write_text(text)
        (store / "agent-store" / f"{name}_high.md").write_text(text)
    shutil.copy(BOX / "workflows" / "review_loop.py", store / "workflows" / "review_loop.py")
    hs.store = store
    set_workspaces(state, cl={"mode": "host", "write": True, "max_deliver": "pr",
                              "repos": {WS: {"source": str(hs.source), "check_cmd": "pytest -q"}}})
    hs.grant = hs.tmp / "grant.json"
    return hs


def show(hs, ref, capsys):
    capsys.readouterr()
    assert gateway._human(["policy-preview", ref, str(hs.grant)]) == 0
    text = capsys.readouterr().out
    return json.loads(text), text


def write_grant(hs, ref, capsys, chain=None):
    """Grant giả cho đúng kế hoạch `ref`, dựng từ số đo mà chính lệnh xem trước in ra."""
    f = json.loads((gateway.PENDING / f"{ref}.json").read_text())
    p = policy.read_plan(f)
    hs.grant.write_text("{}")
    seen = show(hs, ref, capsys)[0]["observed"]
    now = hs.clock.now
    g = grant_for(p, actions=[*PR, *(a for a in seen["typed_actions"] if a not in PR)], issued_at=now - 1,
                  expires_at=now + 3600, fingerprints=seen["fingerprints"])
    g["repos"][WS]["origin"] = seen["origins"][WS]
    g["task"]["chain"] = chain
    hs.grant.write_text(json.dumps(sign(g)))


def tree(root):
    """Mọi tệp và thư mục dưới `root`: nội dung, quyền, giờ sửa. Gồm .git của mọi repo giả, tệp chờ, sổ run, sổ kiểm toán."""
    return {str(f.relative_to(root)): (f.lstat().st_mode, f.lstat().st_mtime_ns,
                                       f.read_bytes() if f.is_file() and not f.is_symlink() else None)
            for f in root.rglob("*")}


def reasons(out):
    return [f"{r['code']}:{r['detail']}".rstrip(":") for r in out["reasons"]]


def test_the_command_reads_a_real_pending_plan_and_leaves_no_trace(bridge, capsys, monkeypatch):
    hs = bridge
    ref = hstart(**PICKS)["plan_ref"]
    write_grant(hs, ref, capsys)
    saved = json.loads((gateway.PENDING / f"{ref}.json").read_text())
    before, calls, sent = tree(hs.tmp), len(hs.paths), len(hs.telegram)

    def never(*a, **k):
        raise AssertionError("the preview must not do this")
    with monkeypatch.context() as m:
        for target, name in ((cao, "call"), (telegram, "notify_plan"), (telegram, "notify_text"), (gateway, "_audit"),
                             (gateway, "approve_ref"), (gateway, "start_workflow"), (runs, "lock"), (runs, "_write"),
                             (runs, "pending_load"), (gateway.rundir, "fetch"), (gateway.rundir, "create")):
            m.setattr(target, name, never)
        out, text = show(hs, ref, capsys)
    assert out["eligible_for_policy"] and reasons(out) == ["within_grant"] and out["plan_ref"] == ref
    assert out["budget"]["used"] == {"runs": 0, "rounds": 0, "seconds": 0, "test_seconds": 0}
    assert saved["inputs"]["nonce"] not in text and saved["plan_id"] not in text
    assert tree(hs.tmp) == before and len(hs.paths) == calls and len(hs.telegram) == sent
    # đủ điều kiện mà vẫn chưa ai duyệt: gọi lại start_workflow vẫn phải chờ, không run nào mở
    again = hstart(**PICKS)
    assert again["status"] == "approval_required" and again["plan_ref"] == ref
    assert not hs.c.approved and not hs.c.submitted and not gateway.BOOK.exists()


def test_the_same_grant_and_plan_are_refused_once_origin_moves_or_is_silent(bridge, capsys):
    hs = bridge
    ref = hstart(**PICKS)["plan_ref"]
    write_grant(hs, ref, capsys)
    assert show(hs, ref, capsys)[0]["eligible_for_policy"]
    files = hs.grant.read_bytes(), (gateway.PENDING / f"{ref}.json").read_bytes()
    put(hs.seed, {"NEW.md": "x\n"}, "main moves")
    local_push(hs.seed, hs.tmp, "main")
    before = tree(hs.source)
    assert reasons(show(hs, ref, capsys)[0]) == [f"repo_state_changed:{WS}"]
    hs.origin.rename(hs.tmp / "gone.git")
    assert reasons(show(hs, ref, capsys)[0]) == [f"repo_state_unknown:{WS}"]
    assert tree(hs.source) == before and (hs.grant.read_bytes(), (gateway.PENDING / f"{ref}.json").read_bytes()) == files


def test_a_continuation_is_read_from_its_worktree_and_counts_the_runs_before_it(bridge, capsys, monkeypatch):
    hs = bridge
    monkeypatch.setattr("test_gateway.hstart", lambda **kw: hstart(**kw, **({} if "continue_run" in kw else PICKS)))
    chain = asked_host_run(hs)
    hs.clock.now += 1
    ref = hstart(continue_run=chain.id, answer="A")["plan_ref"]
    write_grant(hs, ref, capsys, chain=chain.id)
    out, _ = show(hs, ref, capsys)
    assert reasons(out) == ["within_grant"] and out["observed"]["chain"] == chain.id
    assert out["budget"]["used"] == out["budget"]["plan"] and out["budget"]["used"]["runs"] == 1
    (chain.worktree / "late.txt").write_text("changed after the plan\n")
    before = tree(hs.tmp)
    assert reasons(show(hs, ref, capsys)[0]) == [f"repo_state_changed:{WS}"]
    assert tree(hs.tmp) == before
    (chain.worktree / "late.txt").unlink()
    (gateway.BOOK / "wf-broken.json").write_text("{")
    assert reasons(show(hs, ref, capsys)[0]) == ["usage_unknown"]


def test_a_bad_run_book_row_never_lowers_what_was_used(bridge, capsys, monkeypatch):
    """`runs._book_ok` chỉ đòi `inputs` là dict: dòng sổ âm, thiếu, sai kiểu hay lặp khoá vẫn là dòng sổ đọc được."""
    hs = bridge
    monkeypatch.setattr("test_gateway.hstart", lambda **kw: hstart(**kw, **({} if "continue_run" in kw else PICKS)))
    chain = asked_host_run(hs)
    hs.clock.now += 1
    ref = hstart(continue_run=chain.id, answer="A")["plan_ref"]
    write_grant(hs, ref, capsys, chain=chain.id)
    row = gateway.BOOK / f"{chain.id}.json"
    good = row.read_text()
    checks = json.loads(good)["inputs"]["checks"]
    assert json.loads(checks) == {WS: ["pytest -q", 300]}
    bad = [{"max_rounds": v} for v in (-5, 0, 6, True, "2", None)]
    bad += [{"step_timeout": v} for v in (-9000, 0, 10**6, 1.5, None)]
    bad += [{"checks": v} for v in (json.dumps({WS: ["pytest -q", -9000]}), json.dumps({WS: ["pytest -q", True]}), "{}",
                                    "[]", "{", None, f'{{"{WS}": ["pytest -q", 1], {checks[1:]}')]
    bad += [{"advice": "yes"}, {"objective": None}, {"criteria": 1}, {"mode": "box"}]
    texts = []
    for change in bad:
        d = json.loads(good)
        d["inputs"].update(change)
        texts.append(json.dumps(d))
    d = json.loads(good)
    del d["inputs"]["max_rounds"]
    other = json.loads(good)                # một run khác của cùng workspace
    other.update(run_id="wf-other", chain="wf-other")
    other["host"].update(branch="agent/wf-other", run_dir=str(runs.RUNS_ROOT / "wf-other"))
    texts += [json.dumps(d), good.replace('"max_rounds":', '"max_rounds": 1, "max_rounds":', 1),
              good.replace('"workspace":', '"workspace": "other", "workspace":', 1)]
    for n, text in enumerate(texts):
        assert text != good
        row.write_text(text)
        assert runs.book_read(gateway.BOOK, chain.id) is not None       # sổ vẫn nhận: chỉ preview phải từ chối
        out, _ = show(hs, ref, capsys)
        assert (reasons(out), out["budget"]["used"]) == (["usage_unknown"], None), n
    row.write_text(good)
    for d in ({**other, "inputs": {**other["inputs"], "objective": None}},      # không biết là việc nào
              {k: v for k, v in other.items() if k != "mode"}):                 # bị đọc thành run của box
        (gateway.BOOK / "wf-other.json").write_text(json.dumps(d))
        assert runs.book_read(gateway.BOOK, "wf-other") is not None
        assert reasons(show(hs, ref, capsys)[0]) == ["usage_unknown"]
    (gateway.BOOK / "wf-other.json").unlink()
    assert reasons(show(hs, ref, capsys)[0]) == ["within_grant"]


def test_a_pending_file_with_a_repeated_key_is_refused(bridge, capsys):
    hs = bridge
    ref = hstart(**PICKS)["plan_ref"]
    write_grant(hs, ref, capsys)
    f = gateway.PENDING / f"{ref}.json"
    f.write_text(f.read_text().replace('"deliver":', '"deliver": "merge", "deliver":', 1))
    assert runs._read(f) is not None
    assert reasons(show(hs, ref, capsys)[0]) == ["plan_malformed:plan", "scope_unknown"]


def test_installed_profile_config_and_expiry_are_read_now(bridge, state, capsys):
    hs = bridge
    ref = hstart(**PICKS)["plan_ref"]
    write_grant(hs, ref, capsys)
    f = hs.store / "agent-store" / "codex_reviewer_high.md"
    text = f.read_text()
    f.write_text(text.replace("codexProfile: reviewer\n", ""))
    assert reasons(show(hs, ref, capsys)[0]) == ["fingerprint_mismatch:profiles", "fingerprint_mismatch:tools"]
    f.unlink()
    assert reasons(show(hs, ref, capsys)[0]) == ["fingerprint_mismatch:profiles", "fingerprint_unknown:tools"]
    f.write_text(text)
    configure(state, run_options={})
    assert reasons(show(hs, ref, capsys)[0]) == ["options_not_enabled"]
    configure(state, run_options=RUN_OPTIONS)
    hs.clock.now += runs.PENDING_TTL + 1
    before = tree(hs.tmp)
    assert reasons(show(hs, ref, capsys)[0]) == ["plan_expired"]
    assert tree(hs.tmp) == before       # tệp hết hạn vẫn còn: dọn nó là việc của lệnh khác
    (state.root / "gateway.json").write_text("{")
    assert "scope_unknown" in reasons(show(hs, ref, capsys)[0])
    hs.grant.unlink()
    assert "grant_malformed:grant" in reasons(show(hs, "0" * 16, capsys)[0])
    assert gateway._human(["policy-preview", ref]) == 2


def test_a_past_host_row_that_lost_its_mode_is_never_skipped_as_a_box_run(bridge, capsys):
    """AB-AUTO-1-R1: dòng `host` của cùng việc đã tiêu hết ngân sách; mất mode không được làm mức đã dùng về 0."""
    hs = bridge
    ref = hstart(**PICKS)["plan_ref"]
    write_grant(hs, ref, capsys)
    g = json.loads(hs.grant.read_text())
    g["budget"]["runs"] = 1
    hs.grant.write_text(json.dumps(sign(g)))
    i = json.loads((gateway.PENDING / f"{ref}.json").read_text())["inputs"]
    runs.book_write(gateway.BOOK, "wf-past", workspace="cl", inputs=i, chain="wf-past", now=hs.clock.now,
                    host={"repos": {WS: {"source": str(hs.source), "base": i["base"]}}, "primary": WS,
                          "run_dir": str(runs.RUNS_ROOT / "wf-past"), "branch": "agent/wf-past",
                          "checks": json.loads(i["checks"])})
    row = gateway.BOOK / "wf-past.json"
    good = json.loads(row.read_text())

    def preview(change):
        d = copy.deepcopy(good)
        change(d)
        row.write_text(json.dumps(d))
        assert runs.book_read(gateway.BOOK, "wf-past") is not None     # sổ vẫn nhận: chỉ preview phân loại
        return reasons(show(hs, ref, capsys)[0])

    def modeless(d):
        del d["mode"], d["inputs"]["mode"]

    def legacy(d):      # dòng box cũ: không mode, không host, input của box
        del d["mode"], d["host"]
        for k in ("mode", "primary", "repos", "deliver", "checks"):
            del d["inputs"][k]

    assert preview(lambda d: None) == ["budget_exceeded:runs"]          # dòng host hợp lệ được cộng
    assert preview(modeless) == ["usage_unknown"]                       # lỗi cũ: within_grant
    bad = [lambda d: d.pop("mode"), lambda d: d["inputs"].pop("mode"), lambda d: d.update(mode="box"),
           lambda d: d["inputs"].update(mode="box"), lambda d: d["inputs"].update(mode="HOST")]
    bad += [lambda d, v=v: (modeless(d), d.update(host=v)) for v in (None, {}, "x")]     # dấu host hỏng
    bad += [lambda d, k=k: (modeless(d), d.pop("host"),                 # chỉ còn một khoá riêng của host trong inputs
                            [d["inputs"].pop(o) for o in ("primary", "repos", "deliver", "checks") if o != k])
            for k in ("primary", "repos", "deliver", "checks")]
    # mất cả hai mode, payload và bốn khoá trên: khoá host khác (hay khoá lạ) còn lại vẫn không phải run của box
    bad += [lambda d, k=k: (legacy(d), d["inputs"].update({k: "x"}))
            for k in ("state_pin", "branch", "advice", "advice_resume", "sources")]
    for n, change in enumerate(bad):
        assert preview(change) == ["usage_unknown"], n

    for change in (legacy, lambda d: (legacy(d), d.update(mode="box")),
                   lambda d: (legacy(d), d["inputs"].update(mode="box"))):
        assert preview(change) == ["within_grant"]
    assert start()["status"] == "approval_required"                     # input thật của một kế hoạch box
    box = [json.loads(f.read_text())["inputs"] for f in gateway.PENDING.glob("*.json")]
    box, = (b for b in box if b.get("mode") != "host")
    assert preview(lambda d: (legacy(d), d.update(inputs={k: v for k, v in box.items() if k != "nonce"}))) == [
        "within_grant"]
