"""Sổ giữ chỗ và hàng chờ (AB-PAR-1). Mọi số đo, lượt duyệt, ID repo và bằng chứng ở đây là fixture: không test nào đo máy,
gọi CAO, mạng hay hộp. Các tiến trình đua nhau và chết giữa chừng là tiến trình thật trên một sổ tạm."""
import copy
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_bridge import admission as ad
from agent_bridge import checkpoint as cp

SRC = Path(__file__).resolve().parents[1] / "src"
NOW = 1_800_000_000
GB = 10**9
H = cp.digest(b"evidence")


def plan(n) -> str:
    return "plan-v2:" + hashlib.sha256(str(n).encode()).hexdigest()


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    ad.create(root)
    return SimpleNamespace(root=root, src=tmp_path / "src", file=root / "admission" / "admission.json")


def repo(e, name, rid, *, origin=None, canonical=None, path=None) -> dict:
    path = path or e.src / name
    path.mkdir(parents=True, exist_ok=True)
    origin = origin or f"acme/{name}"
    return {"path": str(path), "base": "a" * 40,
            "upstream": {"host": "github.com", "repository_id": rid, "origin": origin, "canonical": canonical or origin,
                         "source": "github-api", "digest": H, "verified_at": NOW - 5}}


def spec(n, repos, *, workspace=None, backend="cao", model="claude-opus-5-6", effort="high", account="main", quota=1,
         cpu=1000, mem=GB, procs=50, disk=GB, inodes=100_000, fs="fs-root", reserve=(0, 0)) -> dict:
    return {"plan_digest": plan(n), "workspace": workspace or f"ws{n}", "backend": backend, "repos": repos,
            "sessions": [{"role": "executor", "provider": "claude", "account": account, "model": model,
                          "effort": effort, "quota_units": quota}],
            "demand": {"cpu_millis": cpu, "memory_bytes": mem, "processes": procs, "disks": {
                fs: {"bytes": disk, "inodes": inodes, "reserve_bytes": reserve[0], "reserve_inodes": reserve[1]}}}}


def approval(n, **over) -> dict:
    return {"approval_id": f"ref-{n}", "source": "telegram", "plan_digest": plan(n), "approved_at": NOW - 10,
            "expires_at": NOW + 1800} | over


def add(e, n, *repos, **how) -> str:
    """Xếp kế hoạch `n`; không đưa repo nào thì nó có một repo của riêng nó."""
    ad.enqueue(e.root, spec(n, list(repos) or [repo(e, f"r{n}", 1000 + int(n))], **how), approval(n), now=NOW)
    return plan(n)


def seen(e, *, at=NOW) -> dict:
    out = {}
    for x in ad.load(e.root).doc["entries"]:
        for r in x["spec"]["repos"]:
            out[r["path"]] = {"repository_id": r["upstream"]["repository_id"], "origin": r["upstream"]["origin"],
                              "base": r["base"]}
    return {"taken_at": at, "repos": out}


def snap(e, *, at=NOW, cpu=10**6, mem=1000 * GB, procs=10**5, disk=1000 * GB, inodes=10**9, limit=500, other=0,
         quota=10**6) -> dict:
    return seen(e, at=at) | {
        "ledger_seq": ad.load(e.root).seq, "host": {"cpu_millis": cpu, "memory_bytes": mem, "processes": procs},
        "disks": {"fs-root": {"bytes": disk, "inodes": inodes}},
        "backends": {"cao": {"ready": True, "drive_limit": limit, "other_active": other}},
        "providers": {"claude/main": {"ready": True, "quota_units": quota, "models": {
            "claude-opus-5-6": ["high"], "claude-sonnet-5-6": ["high"]}}}}


def admit(e, snapshot=None, **how) -> ad.Admission:
    return ad.admit(e.root, snapshot or snap(e), **({"now": NOW} | how))


def states(e) -> list[str]:
    return [x["state"] for x in ad.load(e.root).doc["entries"]]


def codes(got: ad.Admission, p: str) -> set[str]:
    return {b["code"] for b in got.blocked.get(p, [])}


def proof(grant, kind, run_id=None, **over) -> dict:
    extra = {"run_state": "completed", "processes": "gone"} if kind == "finished" else {}
    return {"kind": kind, "run_id": run_id, "fence": grant.fence, "source": "cao", "digest": H,
            "observed_at": NOW} | extra | over


def refused(code, fn, *args, **how):
    with pytest.raises(ad.AdmissionError) as err:
        fn(*args, **({"now": NOW} | how))
    assert err.value.code == code


def one(e, n=1, *repos, **how) -> ad.Grant:
    add(e, n, *repos, **how)
    return admit(e).grants[0]


def submit(e, g, run="wf-1"):
    return ad.begin_submit(e.root, g, run_id=run, observed=seen(e), now=NOW)


def start(e, g, run="wf-1"):
    submit(e, g, run)
    return ad.mark_started(e.root, g, proof(g, "accepted", run), now=NOW)


# --- nhiều run cùng lúc ---------------------------------------------------------------------------------------------

def test_disjoint_jobs_are_reserved_together_with_no_built_in_cap(env):
    plans = [add(env, n) for n in range(40)]
    got = admit(env)
    assert [g.plan_digest for g in got.grants] == plans and got.blocked == {}
    assert set(states(env)) == {"reserved"} and len({g.fence for g in got.grants}) == 40


def test_the_drive_limit_comes_from_the_backend_and_the_operator_cap_is_optional(env):
    plans = [add(env, n) for n in range(15)]
    got = admit(env, snap(env, limit=12, other=2), max_active=None)
    assert [g.plan_digest for g in got.grants] == plans[:10]
    assert got.blocked[plans[10]] == [{"code": "short", "resource": "backend:cao:drives"}]
    capped = admit(env, max_active=11)
    assert len(capped.grants) == 1 and capped.blocked[plans[11]] == [{"code": "short", "resource": "cap"}]
    refused("invalid", ad.admit, env.root, snap(env), max_active=0)


# --- cùng một repo, dưới tên hay đường dẫn nào -----------------------------------------------------------------------

@pytest.mark.parametrize("old, new", [
    ({"origin": "acme/old-name"}, {"origin": "acme/new-name"}),             # không bên nào biết đã đổi tên: chỉ ID nối
    ({"origin": "acme/old-name", "canonical": "acme/new-name"}, {"origin": "acme/new-name"}),
    ({"origin": "acme/old-name"}, {"origin": "new-owner/new-name"}),        # chuyển cả chủ
], ids=["names share nothing", "rename known", "transferred"])
def test_a_renamed_repository_in_a_second_clone_never_gets_a_second_reservation(env, old, new):
    """Điểm chặn của người soát: tên cũ và tên mới, hai đường dẫn không lồng nhau, hai workspace."""
    first, second = add(env, 1, repo(env, "clone-old", 77, **old)), add(env, 2, repo(env, "clone-new", 77, **new))
    got = admit(env)
    assert [g.plan_digest for g in got.grants] == [first] and codes(got, second) == {"locked"}
    start(env, got.grants[0])
    assert codes(admit(env), second) == {"locked"}
    ad.settle(env.root, got.grants[0], proof(got.grants[0], "finished", "wf-1"), now=NOW)
    assert [g.plan_digest for g in admit(env).grants] == [second]


def test_an_unresolved_or_unnormalized_identity_is_never_queued(env):
    for change in ({"repository_id": None}, None):
        r = repo(env, "r", 7)
        r["upstream"] = change and r["upstream"] | change
        refused("identity_unresolved", ad.enqueue, env.root, spec(1, [r]), approval(1))
    missing = repo(env, "r", 7)
    del missing["upstream"]["repository_id"]
    refused("identity_unresolved", ad.enqueue, env.root, spec(1, [missing]), approval(1))
    for bad in ({"origin": "Acme/r"}, {"canonical": "acme/r.git"}, {"origin": "acme/.."}, {"host": "gitlab.com"},
                {"repository_id": "7"}, {"repository_id": True}, {"repository_id": 0}):
        r = repo(env, "r", 7)
        r["upstream"] |= bad
        refused("invalid", ad.enqueue, env.root, spec(1, [r]), approval(1))
    assert states(env) == []


def test_contradicting_identities_fail_closed(env):
    """Cùng tên mà hai ID (tên cũ bị người khác lấy lại, hay phân giải sai): tên cũng là khoá."""
    add(env, 1, repo(env, "a", 1, origin="acme/x"))
    second = add(env, 2, repo(env, "b", 2, origin="acme/y", canonical="acme/x"))
    assert codes(admit(env), second) == {"locked"}


def test_overlapping_paths_and_shared_workspaces_are_exclusive(env):
    add(env, 1, repo(env, "top", 1))
    inside = add(env, 2, repo(env, "in", 2, path=env.src / "top" / "sub"))
    sibling = add(env, 3, repo(env, "top-2", 3))                    # cùng tiền tố chữ, không lồng nhau
    shared = add(env, 4, workspace="ws3")                           # một bản soát review/ cho mỗi workspace
    got = admit(env)
    assert [g.plan_digest for g in got.grants] == [plan(1), sibling]
    assert got.blocked[inside] == [{"code": "locked", "resource": f"path:{env.src}/top/sub"}]
    assert got.blocked[shared] == [{"code": "locked", "resource": "workspace:ws3"}]


def test_a_plan_cannot_name_one_repository_twice_or_a_linked_path(env):
    for pair in ([repo(env, "a", 1), repo(env, "b", 1)], [repo(env, "a", 1), repo(env, "x", 2, path=env.src / "a/x")]):
        refused("overlap", ad.enqueue, env.root, spec(1, pair), approval(1))
    (env.src / "link").symlink_to(env.src / "a")
    for path in (env.src / "link", env.src / "gone"):
        r = repo(env, "a", 1) | {"path": str(path)}
        refused("path_changed", ad.enqueue, env.root, spec(1, [r]), approval(1))


def test_a_multi_repo_plan_takes_all_or_nothing_and_is_not_starved(env):
    a, b, c = (lambda: repo(env, "a", 1)), (lambda: repo(env, "b", 2)), (lambda: repo(env, "c", 3))
    first = one(env, 1, a())
    both, late, free = add(env, 2, a(), b()), add(env, 3, b()), add(env, 4, c())
    got = admit(env)
    assert [g.plan_digest for g in got.grants] == [free]            # việc rời nhau không phải đợi
    assert codes(got, both) == {"locked"} and codes(got, late) == {"behind_older"}
    assert ad.load(env.root).entry(both)["fence"] is None           # không giữ một phần nào
    ad.settle(env.root, first, proof(first, "not_submitted"), now=NOW)
    got = admit(env)
    assert [g.plan_digest for g in got.grants] == [both] and codes(got, late) == {"locked"}


# --- tài nguyên -----------------------------------------------------------------------------------------------------

def test_inodes_block_even_when_bytes_are_plenty(env):
    plans = [add(env, n, reserve=(0, 50_000)) for n in range(4)]
    got = admit(env, snap(env, inodes=260_000))                     # 2 × 100.000 + chừa 50.000; lượt thứ ba không vừa
    assert [g.plan_digest for g in got.grants] == plans[:2]
    assert got.blocked[plans[2]] == [{"code": "short", "resource": "disk:fs-root:inodes"}]


@pytest.mark.parametrize("fit, resource", [
    ({"cpu": 2500}, "host:cpu_millis"), ({"mem": 2 * GB}, "host:memory_bytes"), ({"procs": 149}, "host:processes"),
    ({"disk": 2 * GB}, "disk:fs-root:bytes"), ({"quota": 2}, "provider:claude/main:quota")])
def test_every_resource_is_deducted_for_each_hold_across_passes(env, fit, resource):
    plans = [add(env, n) for n in range(3)]
    got = admit(env, snap(env, **fit))
    assert [g.plan_digest for g in got.grants] == plans[:2]
    again = admit(env, snap(env, **fit))                            # chỗ đã giữ vẫn bị trừ ở lượt sau
    assert again.grants == [] and again.blocked[plans[2]] == [{"code": "short", "resource": resource}]


def test_two_filesystems_are_counted_apart_and_the_largest_reserve_wins(env):
    add(env, 1, disk=10, reserve=(50, 0))
    small, other = add(env, 2, disk=10), add(env, 3, disk=10, fs="fs-data")
    s = snap(env, disk=69)
    s["disks"]["fs-data"] = {"bytes": 10, "inodes": 10**9}
    got = admit(env, s)
    assert codes(got, small) == {"short"} and [g.plan_digest for g in got.grants] == [plan(1), other]


def unknowns():
    def put(*path):
        def edit(s):
            *way, last = path
            for k in way:
                s = s[k]
            s[last] = None
        return edit

    def drop(*path):
        def edit(s):
            *way, last = path
            for k in way:
                s = s[k]
            del s[last]
        return edit
    return [(put("host", k), "capacity_unknown") for k in ad._HOST] + [
        (put("disks", "fs-root", "bytes"), "capacity_unknown"), (put("disks", "fs-root", "inodes"), "capacity_unknown"),
        (drop("disks", "fs-root"), "capacity_unknown"), (put("backends", "cao", "drive_limit"), "capacity_unknown"),
        (put("backends", "cao", "other_active"), "capacity_unknown"), (put("backends", "cao", "ready"), "backend_unknown"),
        (drop("backends", "cao"), "backend_unknown"), (put("providers", "claude/main", "ready"), "provider_unknown"),
        (put("providers", "claude/main", "models"), "provider_unknown"),
        (put("providers", "claude/main", "quota_units"), "capacity_unknown"),
        (drop("providers", "claude/main"), "provider_unknown")]


@pytest.mark.parametrize("edit, code", unknowns())
def test_anything_unknown_keeps_the_plan_queued_and_writes_nothing(env, edit, code):
    p = add(env, 1)
    s, before = snap(env), env.file.read_bytes()
    edit(s)
    got = admit(env, s)
    assert got.grants == [] and code in codes(got, p) and env.file.read_bytes() == before


def test_an_unready_side_or_a_missing_model_waits_and_is_never_replaced(env):
    p, other = add(env, 1), add(env, 2, model="claude-haiku-5-5")
    s = snap(env)
    s["backends"]["cao"]["ready"] = False
    assert codes(admit(env, s), p) == {"backend_unready"}
    s = snap(env)
    s["providers"]["claude/main"]["ready"] = False
    assert codes(admit(env, s), p) == {"provider_unready"}
    got = admit(env)
    assert got.blocked[other] == [{"code": "model_unavailable", "resource": "claude/main:claude-haiku-5-5@high"}]
    assert ad.load(env.root).entry(other)["spec"]["sessions"][0]["model"] == "claude-haiku-5-5"


def test_a_stale_snapshot_admits_nothing(env):
    p = add(env, 1)
    for at in (NOW - ad.MAX_AGE - 1, NOW + 1):
        assert codes(admit(env, snap(env, at=at)), p) == {"snapshot_stale"}
    assert len(admit(env, snap(env, at=NOW - ad.MAX_AGE)).grants) == 1


def test_space_freed_by_a_finished_run_needs_a_measurement_taken_after_it(env):
    g, waiting = one(env, 1), add(env, 2)
    old = snap(env)
    ad.settle(env.root, g, proof(g, "not_submitted"), now=NOW)
    assert codes(admit(env, old), waiting) == {"snapshot_stale"}
    assert [x.plan_digest for x in admit(env).grants] == [waiting]
    refused("bad_snapshot", ad.admit, env.root, snap(env) | {"ledger_seq": 10**6})      # bản chụp của một sổ khác


def test_bad_numbers_and_extra_fields_are_refused(env):
    base = spec(1, [repo(env, "r", 1)])
    for key, bad in (("cpu_millis", 0), ("cpu_millis", 1.5), ("memory_bytes", float("inf")), ("processes", True),
                     ("disks", {}), ("processes", 2**63)):
        s = copy.deepcopy(base)
        s["demand"][key] = bad
        refused("invalid", ad.enqueue, env.root, s, approval(1))
    refused("invalid", ad.enqueue, env.root, base | {"note": "x"}, approval(1))
    refused("invalid", ad.enqueue, env.root, base, approval(1, source="chatgpt"))
    s = snap(env)
    s["host"]["cpu_millis"] = -1
    refused("bad_snapshot", ad.admit, env.root, s)


# --- thứ tự ---------------------------------------------------------------------------------------------------------

def test_a_large_waiting_plan_is_passed_a_bounded_number_of_times(env):
    first = one(env, 1, mem=6 * GB)
    big = add(env, 2, mem=8 * GB)
    small = [add(env, n) for n in range(3, 9)]
    got = admit(env, snap(env, mem=12 * GB), max_passes=3)
    assert [g.plan_digest for g in got.grants] == small[:3]         # kể cả trong một lượt duyệt
    assert codes(got, big) == {"short"} and codes(got, small[3]) == {"kept_for_older"}
    assert admit(env, snap(env, mem=12 * GB), max_passes=3).grants == []
    for g in (first, *got.grants):
        ad.settle(env.root, g, proof(g, "not_submitted"), now=NOW)
    assert [g.plan_digest for g in admit(env, snap(env, mem=12 * GB)).grants][:1] == [big]


def test_a_plan_larger_than_the_machine_reserves_no_priority(env):
    shared = repo(env, "a", 1)
    big, same, free = add(env, 1, shared, mem=100 * GB), add(env, 2, shared), add(env, 3)
    got = admit(env, snap(env, mem=10 * GB), max_passes=0)
    assert codes(got, big) == {"exceeds_capacity"} and [g.plan_digest for g in got.grants] == [same, free]


def test_an_unservable_plan_does_not_hold_up_younger_ones(env):
    shared = repo(env, "a", 1)
    ad.enqueue(env.root, spec(1, [shared]), approval(1, expires_at=NOW + 5), now=NOW)
    younger = add(env, 2, shared)
    got = admit(env, snap(env, at=NOW + 5), now=NOW + 5)
    assert codes(got, plan(1)) == {"approval_expired"} and [g.plan_digest for g in got.grants] == [younger]


def test_an_uncertain_run_blocks_its_own_repository_but_not_the_queue(env):
    a, b = repo(env, "a", 1), repo(env, "b", 2)
    g = one(env, 1, a, mem=5 * GB)
    submit(env, g)
    ad.mark_uncertain(env.root, g, now=NOW)
    both, after, big = add(env, 2, a, b), add(env, 3, b), add(env, 4, mem=8 * GB)
    got = admit(env, snap(env, mem=10 * GB), max_passes=0)
    assert codes(got, both) == codes(got, big) == {"held_uncertain"}
    assert [x.plan_digest for x in got.grants] == [after]


# --- cùng một kế hoạch, lượt duyệt, commit nền ----------------------------------------------------------------------

def test_the_same_plan_is_one_entry_forever(env):
    g = one(env)
    same = spec(1, [repo(env, "r1", 1001)])
    again = ad.enqueue(env.root, same, approval(1), now=NOW)
    assert not again.changed and states(env) == ["reserved"]
    refused("plan_conflict", ad.enqueue, env.root, same | {"workspace": "elsewhere"}, approval(1))
    start(env, g)
    ad.settle(env.root, g, proof(g, "finished", "wf-1"), now=NOW)
    assert not ad.enqueue(env.root, same, approval(1), now=NOW).changed
    assert admit(env).grants == [] and states(env) == ["settled"]


def test_an_approval_belongs_to_one_plan_and_an_expired_one_can_be_renewed(env):
    s = spec(1, [repo(env, "r", 1)])
    refused("approval_mismatch", ad.enqueue, env.root, s, approval(2))
    refused("approval_expired", ad.enqueue, env.root, s, approval(1), now=NOW + 1800)
    refused("approval_expired", ad.enqueue, env.root, s, approval(1, approved_at=NOW + 1))
    g = one(env)
    refused("approval_used", ad.enqueue, env.root, spec(2, [repo(env, "q", 2)]), approval(2, approval_id="ref-1"))
    late = NOW + 1800
    refused("approval_expired", ad.begin_submit, env.root, g, run_id="wf-1", observed=seen(env, at=late), now=late)
    refused("approval_mismatch", ad.renew, env.root, plan(1), approval(2))
    ad.renew(env.root, plan(1), approval(1, approval_id="ref-1b", expires_at=late + 60), now=late)
    ad.begin_submit(env.root, g, run_id="wf-1", observed=seen(env, at=late), now=late)
    refused("wrong_state", ad.renew, env.root, plan(1), approval(1, approval_id="ref-1c"))


@pytest.mark.parametrize("change, code", [
    ({"base": "b" * 40}, "base_changed"), ({"base": None}, "base_unknown"),
    ({"repository_id": 9}, "identity_changed"), ({"origin": "acme/other"}, "identity_changed"),
    ({"repository_id": None}, "identity_unknown"), (None, "base_unknown")])
def test_a_changed_or_unknown_head_or_identity_stops_both_admission_and_submit(env, change, code):
    p = add(env, 1)

    def changed(view):
        for path in list(view["repos"]):
            view["repos"] = {path: view["repos"][path] | change} if change else {}
        return view
    assert code in codes(admit(env, changed(snap(env))), p)
    g = admit(env).grants[0]
    first = "identity_unknown" if change is None else code
    refused(first, ad.begin_submit, env.root, g, run_id="wf-1", observed=changed(seen(env)))
    assert states(env) == ["reserved"]


def test_submit_needs_an_observation_newer_than_the_reservation(env):
    add(env, 1)
    g = admit(env, now=NOW + 5).grants[0]
    how = {"run_id": "wf-1", "now": NOW + 6}
    refused("snapshot_stale", ad.begin_submit, env.root, g, observed=seen(env, at=NOW + 4), **how)
    path = Path(ad.load(env.root).entry(plan(1))["spec"]["repos"][0]["path"])
    path.rename(path.with_name("moved"))
    path.symlink_to(path.with_name("moved"))
    refused("path_changed", ad.begin_submit, env.root, g, observed=seen(env, at=NOW + 6), **how)


# --- nộp, không rõ kết quả, nhả chỗ ---------------------------------------------------------------------------------

def test_the_whole_way_and_every_repeat_is_harmless(env):
    g = one(env)
    submit(env, g)
    refused("wrong_state", ad.begin_submit, env.root, g, run_id="wf-1", observed=seen(env))     # chỉ nộp một lần
    accepted, done = proof(g, "accepted", "wf-1"), proof(g, "finished", "wf-1")
    assert ad.mark_started(env.root, g, accepted, now=NOW).changed
    assert not ad.mark_started(env.root, g, accepted, now=NOW).changed
    led = ad.settle(env.root, g, done, now=NOW)
    assert led.doc["released_seq"] == led.seq and not ad.settle(env.root, g, done, now=NOW).changed
    refused("settle_conflict", ad.settle, env.root, g, done | {"run_state": "failed"})


def test_an_uncertain_submit_holds_everything_until_there_is_proof(env):
    g, blocked = one(env, 1, repo(env, "a", 1)), add(env, 2, repo(env, "a", 1))
    submit(env, g)
    refused("bad_evidence", ad.settle, env.root, g, proof(g, "absent", "wf-1"))     # lời nộp có thể còn đang bay
    ad.mark_uncertain(env.root, g, now=NOW)
    later = NOW + 365 * 86400                                                       # không bao giờ tự nhả theo giờ
    ad.renew(env.root, blocked, approval(2, approval_id="ref-2b", expires_at=later + 60), now=NOW)
    got = admit(env, snap(env, at=later), now=later)
    assert codes(got, blocked) == {"held_uncertain"} and got.grants == []
    for kind in ("not_submitted", "finished", "timeout"):
        refused("bad_evidence", ad.settle, env.root, g, proof(g, kind, "wf-1"))
    ad.settle(env.root, g, proof(g, "absent", "wf-1"), now=NOW)
    assert [x.plan_digest for x in admit(env).grants] == [blocked]


def test_an_uncertain_submit_can_turn_out_to_be_running(env):
    g = one(env)
    submit(env, g)
    ad.mark_uncertain(env.root, g, now=NOW)
    ad.mark_started(env.root, g, proof(g, "accepted", "wf-1"), now=NOW)
    assert states(env) == ["started"]


@pytest.mark.parametrize("over", [
    {"processes": "unknown"}, {"run_state": "running"}, {"run_id": "wf-2"}, {"fence": 99}, {"observed_at": NOW - 1},
    {"observed_at": NOW + 1}, {"kind": "rejected"}, {"digest": "none"}])
def test_a_started_run_is_released_only_by_proof_that_it_ended_and_left_nothing(env, over):
    g = one(env)
    start(env, g)
    refused("bad_evidence", ad.settle, env.root, g, proof(g, "finished", "wf-1") | over)
    only_cao = {k: v for k, v in proof(g, "finished", "wf-1").items() if k not in ("run_state", "processes")}
    refused("bad_evidence", ad.settle, env.root, g, only_cao)
    assert states(env) == ["started"]


def test_a_stale_owner_can_do_nothing_after_a_takeover(env):
    old = one(env)
    refused("stale_grant", ad.takeover, env.root, plan(1), expect_fence=old.fence + 1)
    new = ad.takeover(env.root, plan(1), expect_fence=old.fence, now=NOW)
    assert new.fence > old.fence and states(env) == ["reserved"] and old.token not in repr(old)
    forged = ad.Grant(old.plan_digest, new.fence, old.token)
    for g in (old, forged):
        refused("stale_grant", ad.begin_submit, env.root, g, run_id="wf-1", observed=seen(env))
        refused("stale_grant", ad.settle, env.root, g, proof(g, "not_submitted"))
    start(env, new)
    newest = ad.takeover(env.root, plan(1), expect_fence=new.fence, now=NOW)
    refused("stale_grant", ad.settle, env.root, new, proof(new, "finished", "wf-1"))
    refused("bad_evidence", ad.settle, env.root, newest, proof(new, "finished", "wf-1"))    # bằng chứng của fence cũ
    ad.settle(env.root, newest, proof(newest, "finished", "wf-1"), now=NOW)
    refused("wrong_state", ad.takeover, env.root, plan(1), expect_fence=newest.fence)
    assert new.token not in env.file.read_text()


def test_cancel_touches_only_its_own_queued_entry(env):
    g = one(env)
    add(env, 2), add(env, 3)
    before = copy.deepcopy(ad.load(env.root).doc)
    after = ad.cancel(env.root, plan(2), now=NOW).doc
    assert [after["entries"][i] == before["entries"][i] for i in range(3)] == [True, False, True]
    assert (after["fence"], after["released_seq"]) == (before["fence"], before["released_seq"])
    assert not ad.cancel(env.root, plan(2), now=NOW).changed
    for step in (lambda: None, lambda: submit(env, g), lambda: ad.mark_uncertain(env.root, g, now=NOW)):
        step()
        refused("wrong_state", ad.cancel, env.root, plan(1))
    refused("unknown_plan", ad.cancel, env.root, plan(9))
    assert states(env) == ["uncertain", "settled", "queued"]


def test_a_run_id_is_used_once(env):
    add(env, 1), add(env, 2)
    a, b = admit(env).grants
    submit(env, a)
    refused("run_reused", ad.begin_submit, env.root, b, run_id="wf-1", observed=seen(env))


# --- tệp, tiến trình chết, tiến trình đua nhau ----------------------------------------------------------------------

def _resealed(doc: dict) -> bytes:
    doc.pop("checksum")
    return ad._bytes(doc)


@pytest.mark.parametrize("damage, code", [
    (lambda raw: b"", "malformed"), (lambda raw: raw[:-40], "malformed"), (lambda raw: b"[]", "malformed"),
    (lambda raw: raw.replace(b'"passed": 0', b'"passed": 1', 1), "malformed"),
    (lambda raw: raw.replace(b'"version": 1', b'"version": 2'), "unknown_version"),
    (lambda raw: _resealed(_set(raw, 0, state="queued")), "malformed"),         # băm đúng, nội dung tự mâu thuẫn
    (lambda raw: _resealed(_set(raw, 1, state="reserved", fence=2, token_digest=H)), "malformed"),
    (lambda raw: _resealed(_set(raw, 1, spec=json.loads(raw)["entries"][0]["spec"])), "malformed"),
], ids=["empty", "cut", "list", "edited", "version", "state", "two holders", "twice"])
def test_a_damaged_or_contradictory_ledger_is_refused_and_left_alone(env, damage, code):
    shared = repo(env, "a", 1)
    add(env, 1, shared), add(env, 2, shared)
    admit(env)
    s = snap(env)
    env.file.write_bytes(bad := damage(env.file.read_bytes()))
    with pytest.raises(ad.AdmissionError) as err:
        ad.load(env.root)
    assert err.value.code == code
    refused(code, ad.admit, env.root, s)
    refused(code, ad.enqueue, env.root, spec(3, [repo(env, "z", 3)]), approval(3))
    with pytest.raises(ad.AdmissionError, match="left as it is"):
        ad.create(env.root)
    assert env.file.read_bytes() == bad


def _set(raw: bytes, i: int, **fields) -> dict:
    doc = json.loads(raw)
    doc["entries"][i] |= fields
    doc["fence"] = max(doc["fence"], fields.get("fence", 0))
    return doc


def test_a_lost_ledger_is_never_recreated(env):
    env.file.unlink()
    refused("missing", ad.enqueue, env.root, spec(1, [repo(env, "r", 1)]), approval(1))
    with pytest.raises(ad.AdmissionError) as err:
        ad.create(env.root)
    assert err.value.code == "lost" and not env.file.exists()


def test_a_full_ledger_still_lets_the_open_plans_finish(env, monkeypatch):
    long = "n" * 80
    g = one(env)
    size = len(env.file.read_bytes())
    monkeypatch.setattr(ad, "LEDGER_MAX", size + ad.GROWTH)
    refused("too_large", ad.enqueue, env.root, spec(2, [repo(env, "q", 2)]), approval(2))
    ad.renew(env.root, plan(1), approval(1, approval_id="m" * 80), now=NOW)
    submit(env, g, long)
    ad.mark_started(env.root, g, proof(g, "accepted", long, source=long), now=NOW)
    ad.settle(env.root, g, proof(g, "finished", long, source=long), now=NOW)
    assert states(env) == ["settled"]


CHILD = """
import json, os, sys, time
from agent_bridge import admission as ad, checkpoint as cp
a = json.loads(sys.argv[1])
real = os.replace
def dying(*args, **how):
    if a["die"] == "after": real(*args, **how)
    os._exit(9)
if a["die"]: cp.os.replace = dying
print("ready", flush=True)
sys.stdin.readline()
if a["do"] == "admit":
    got = ad.admit(a["root"], a["snapshot"], now=a["now"])
    print(json.dumps([g.plan_digest for g in got.grants]))
else:
    ad.begin_submit(a["root"], ad.Grant(**a["grant"]), run_id="wf-1", observed=a["snapshot"], now=a["now"])
"""


def child(e, do, *, die=None, **more) -> subprocess.Popen:
    args = {"root": str(e.root), "do": do, "die": die, "now": NOW} | more
    return subprocess.Popen([sys.executable, "-B", "-c", CHILD, json.dumps(args)], stdin=subprocess.PIPE, text=True,
                            stdout=subprocess.PIPE, env={"PYTHONPATH": str(SRC), "PATH": os.defpath})


def test_processes_racing_for_the_same_queue_never_share_a_claim(env):
    shared = repo(env, "shared", 1)
    plans = [add(env, 1, shared), add(env, 2, shared)] + [add(env, n) for n in range(3, 9)]
    s = snap(env, mem=5 * GB)                                       # đủ cho năm trong bảy mục rời nhau
    kids = [child(env, "admit", snapshot=s) for _ in range(6)]
    for k in kids:
        assert k.stdout.readline() == "ready\n"
    for k in kids:                                                  # mọi tiến trình đã nạp xong rồi mới cùng chạy
        k.stdin.write("go\n")
        k.stdin.flush()
    won = [p for k in kids for p in json.loads(k.communicate(timeout=20)[0])]
    assert all(k.returncode == 0 for k in kids)
    assert sorted(won) == sorted([plans[0], *plans[2:6]])           # mỗi mục đúng một chủ
    assert states(env).count("reserved") == 5 and states(env)[1] == "queued"


@pytest.mark.parametrize("die, after", [("before", "reserved"), ("after", "submitting")])
def test_a_crash_around_the_submit_record_never_allows_a_second_submit(env, die, after):
    g = one(env)
    k = child(env, "submit", die=die, snapshot=seen(env),
              grant={"plan_digest": g.plan_digest, "fence": g.fence, "token": g.token})
    k.communicate("go\n", timeout=20)
    assert k.returncode == 9 and states(env) == [after]
    if die == "before":                                             # chưa ghi thì chắc chắn chưa nộp: đi tiếp được
        submit(env, g)
        return
    refused("wrong_state", ad.begin_submit, env.root, g, run_id="wf-1", observed=seen(env))
    new = ad.takeover(env.root, plan(1), expect_fence=g.fence, now=NOW)
    assert states(env) == ["uncertain"]
    refused("wrong_state", ad.begin_submit, env.root, new, run_id="wf-2", observed=seen(env))


@pytest.mark.parametrize("die, held", [("before", 0), ("after", 3)])
def test_a_crash_while_admitting_leaves_all_or_nothing(env, die, held):
    plans = [add(env, n) for n in range(3)]
    k = child(env, "admit", die=die, snapshot=snap(env))
    k.communicate("go\n", timeout=20)
    assert k.returncode == 9 and states(env).count("reserved") == held
    if held:                                                        # token mất theo tiến trình; chỗ thì không
        assert admit(env).grants == []
        fence = ad.load(env.root).entry(plans[0])["fence"]
        submit(env, ad.takeover(env.root, plans[0], expect_fence=fence, now=NOW))
    else:
        assert len(admit(env).grants) == 3


# --- chưa nối vào đâu -----------------------------------------------------------------------------------------------

def test_only_the_unwired_delivery_ledger_uses_this_module():
    """AB-PAR-1 không mở chạy song song. `delivery_ledger.py` (AB-PAR-2E) và `gated_delivery.py` (AB-PAR-2H) cũng chưa ai gọi
    (test_delivery_ledger, test_gated_delivery). Bước nối sổ vào gateway bỏ test này."""
    top = SRC.parent
    users = [str(p.relative_to(top)) for d in ("src", "deploy") for p in (top / d).rglob("*.py")
             if p.name != "admission.py" and re.search(r"\badmission\b", p.read_text())]
    assert sorted(users) == ["src/agent_bridge/delivery_ledger.py", "src/agent_bridge/gated_delivery.py"]
    assert "_busy_in_lock()" in (SRC / "agent_bridge/gateway.py").read_text()
