"""AB-PAR-2A: ID GitHub ổn định của mỗi repo `host`, ghim vào kế hoạch đã duyệt. Repo git thật trên đĩa; GitHub giả ở đúng ranh
giới đã có (`finalize._gh_get`), một test đi qua `gh` giả để soi argv."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from local_push import local_push
from test_admission import SRC
from test_gateway import (WS, approve_all, asked_host_run, cao_state, clock, git_snapshot, home_repo,  # noqa: F401
                          host_state, host_state_multi, hstart, put, result, sh, state, submitted_inputs)
from test_review_loop import wf  # noqa: F401

from agent_bridge import admission, finalize, gateway, hostexec, identity, policy, rundir, runs

WORKFLOW = Path(__file__).parents[1] / "deploy/box/workflows/review_loop.py"
DOWN = finalize.GhFailed()
REAL_TARGET = getattr(rundir, "origin_target", None)      # bản thật, trước khi `on` thay
URL, OTHER = "https://github.com/Acme/App.git", "https://github.com/other/repo.git"


class Hub:
    """GitHub giả: {tên viết thường: (id, full_name) | JSON thô | ngoại lệ}. Ghi mọi path; không bao giờ được gọi trong khoá."""
    def __init__(self):
        self.repos, self.calls = {}, []

    def get(self, path, gh, timeout, deadline, env):
        assert not gateway._START.locked(), "GitHub được đọc khi đang giữ khoá duyệt"
        assert timeout <= finalize.GITHUB_TIMEOUT
        self.calls.append(path)
        got = self.repos.get(path.removeprefix("repos/"), DOWN)
        if isinstance(got, BaseException):
            raise got
        return {"id": got[0], "full_name": got[1]} if isinstance(got, tuple) else got


@pytest.fixture
def hub(monkeypatch):
    h = Hub()
    monkeypatch.setattr(finalize, "_gh_get", h.get)
    return h


def turn(on):
    cfg = json.loads(gateway.CONFIG.read_text())
    cfg.pop("repo_identity", None)
    gateway.CONFIG.write_text(json.dumps(cfg | ({} if on is None else {"repo_identity": on})))


@pytest.fixture
def on(host_state, hub, monkeypatch):  # noqa: F811
    """`host_state` với khoá bật; `origin` của checkout đọc thành Acme/App, ID 7."""
    host_state.names = {str(host_state.source): ("Acme", "App")}
    monkeypatch.setattr(rundir, "origin_target",        # worktree của run dùng chung cấu hình với checkout cùng tên thư mục
                        lambda source, env=None: "/".join(host_state.names.get(
                            str(host_state.source.parent / Path(source).name)) or ()).lower(), raising=False)
    hub.repos["acme/app"] = (7, "Acme/App")
    host_state.hub = hub
    turn(True)
    return host_state


def pending():
    return [json.loads(p.read_text()) for p in sorted(gateway.PENDING.glob("*.json"))]


def put_result(hs, run_id):
    """Run đã dừng để hỏi và đã chốt, như `asked_host_run` cho run đầu."""
    result(run_id, status="escalated:needs_input", question="Nữa?", asked_at_step="implement-1")
    cao_state(hs, run_id, "completed")
    finalize.finalize(gateway.BOOK, run_id, now=hs.clock.now, result_of=gateway._result_file)


def planned(hs, **kw):
    out = hstart(**kw)
    assert out["status"] == "approval_required", out
    approve_all()
    hs.clock.now += 1
    return out


def refused(hs, match, *, kept, **kw):
    """Lời gọi bị từ chối mà không nộp, không worktree, không nhánh, không dòng sổ; lượt duyệt còn hay mất như `kept`."""
    before, tried = git_snapshot(hs), len(hs.attempts)
    with pytest.raises(gateway.Refused, match=match) as e:
        hstart(**kw)
    assert git_snapshot(hs) == before and len(hs.attempts) == tried
    left = pending()
    assert [p["approved_at"] is not None for p in left] == ([True] if kept else [])
    return str(e.value)


# ---------------------------------------------------------------- đọc ID

def repo_at(path, url="https://github.com/Acme/App.git"):
    path.mkdir(parents=True)
    sh(path, "init", "-q")
    sh(path, "remote", "add", "origin", url)
    return path.resolve()


def test_aliases_of_one_repository_get_the_same_id(hub, tmp_path):
    """Checkout mang tên cũ và checkout mang tên mới: một ID. Tên mới được hỏi lại trước khi tin là đổi tên."""
    hub.repos |= {"acme/app": (7, "Acme/New-App"), "acme/new-app": (7, "Acme/New-App")}
    old = identity.resolve({"r": repo_at(tmp_path / "a")})["r"]
    assert hub.calls == ["repos/acme/app", "repos/acme/new-app"]
    new = identity.resolve({"r": repo_at(tmp_path / "b", "git@github.com:acme/New-App.git")})["r"]
    assert (old["origin"], old["canonical"], new["origin"]) == ("acme/app", "acme/new-app", "acme/new-app")
    assert identity.ids({"r": old}) == identity.ids({"r": new}) == {"r": ("github.com", 7)}


@pytest.mark.parametrize("answer, code", [
    (DOWN, "unavailable"), (finalize.GhTimeout(), "unavailable"), (finalize.GhNotRunnable(), "unavailable"),
    (RuntimeError("ghp_SECRET"), "unavailable"), (finalize.BadAnswer(), "invalid"),
    ([], "invalid"), (None, "invalid"), ({}, "invalid"), ({"full_name": "Acme/App"}, "invalid"),
    *[((v, "Acme/App"), "invalid") for v in (True, False, 0, -7, 7.0, "7", None, 2**63)],
    *[((7, v), "invalid") for v in (None, 7, "", "App", "Acme/App/x", "Acme/..", "Acme/App.git", "../App", "Acme/A pp",
                                    "https://github.com/Acme/App", "Acme/App\n", "Ac\u212ae/App")],
    ((7, "Acme/Gone"), "unavailable")])       # đổi tên mà tên mới không đọc được
def test_an_unusable_answer_is_never_an_identity(hub, tmp_path, answer, code):
    hub.repos["acme/app"] = answer
    with pytest.raises(identity.IdentityError) as e:
        identity.resolve({"r": repo_at(tmp_path / "a")})
    assert (e.value.code, e.value.repo, str(e.value)) == (code, "r", code)


@pytest.mark.parametrize("second", [(8, "Acme/New"), (7, "Acme/Newer")])
def test_a_rename_github_does_not_confirm_is_ambiguous(hub, tmp_path, second):
    hub.repos |= {"acme/app": (7, "Acme/New"), "acme/new": second}
    with pytest.raises(identity.IdentityError, match="^ambiguous$"):
        identity.resolve({"r": repo_at(tmp_path / "a")})


@pytest.mark.parametrize("url", ["https://gitlab.com/acme/app", "https://x:y@github.com/acme/app", "/srv/app.git",
                                 "ssh://git@github.com/acme/app", "https://github.com/acme/..", "https://github.com/a_b/c"])
def test_an_origin_that_is_not_allowed_asks_github_nothing(hub, tmp_path, url):
    with pytest.raises(identity.IdentityError, match="^not_allowed$"):
        identity.resolve({"r": repo_at(tmp_path / "a", url)})
    with pytest.raises(identity.IdentityError, match="^not_allowed$"):      # đúng dạng, nhưng không phải repo đã đăng ký
        identity.resolve({"r": repo_at(tmp_path / "b")}, "acme/other")
    assert hub.calls == []
    hub.repos["acme/app"] = (7, "Acme/App")
    assert identity.resolve({"r": tmp_path.resolve() / "b"}, "Acme/APP")["r"]["repository_id"] == 7


def test_the_local_checkout_must_be_plain_and_safe(hub, tmp_path):
    real = repo_at(tmp_path / "a")
    (tmp_path / "link").symlink_to(real)
    for bad in (tmp_path.resolve() / "link", tmp_path / "none"):
        with pytest.raises(identity.IdentityError, match="^path$"):
            identity.resolve({"r": bad})
    sh(real, "config", "url.https://evil.example/.insteadOf", "https://github.com/")
    with pytest.raises(identity.IdentityError, match="^unsafe$"):
        identity.resolve({"r": real})
    assert hub.calls == []


@pytest.mark.parametrize("second, answer, inner", [
    ("acme/app", (7, "Acme/App"), False),       # hai bản clone của một repo
    ("acme/old", (7, "Acme/App"), False),       # tên cũ và tên mới của một repo
    ("acme/b", (8, "Acme/B"), True)])           # hai repo, thư mục lồng nhau
def test_conflicting_repositories_of_one_plan(hub, tmp_path, second, answer, inner):
    hub.repos |= {"acme/app": (7, "Acme/App"), second: answer}
    a = repo_at(tmp_path / "a")
    with pytest.raises(identity.IdentityError, match="^conflict$"):
        identity.resolve({"x": a, "y": repo_at((a if inner else tmp_path) / "b", f"https://github.com/{second}")})


def test_one_name_with_two_ids_is_a_conflict():
    """Tên đang dùng của repo này là tên chính thức của repo kia, khác ID: câu trả lời mâu thuẫn."""
    pin = {"host": "github.com", "repository_id": 7, "origin": "a/x", "canonical": "a/y", "path": "/p"}
    with pytest.raises(identity.IdentityError, match="^conflict$"):
        identity._no_clash({"x": pin, "y": pin | {"repository_id": 8, "origin": "a/y", "path": "/q"}})


def test_the_read_is_the_existing_get_only_call(tmp_path, monkeypatch):
    """Qua `gh` giả thật: GET, host ghim, không trường nào; lỗi của gh (kèm chữ bí mật ở stderr) không lộ ra."""
    gh = tmp_path / "gh"
    gh.write_text(f"#!{sys.executable}\nimport json, sys\nopen({str(tmp_path / 'log')!r}, 'a').write(json.dumps(sys.argv[1:]))\n"
                  "print(json.dumps({'id': 7, 'full_name': 'Acme/App'}))\n")
    gh.chmod(0o755)
    monkeypatch.setattr(finalize, "GH", str(gh))
    src = repo_at(tmp_path / "a")
    assert identity.resolve({"r": src})["r"]["repository_id"] == 7
    assert json.loads((tmp_path / "log").read_text()) == ["api", "-X", "GET", "--hostname", "github.com", "repos/acme/app"]
    gh.write_text("#!/bin/sh\necho ghp_SECRETSTDERR >&2\nexit 1\n")
    with pytest.raises(identity.IdentityError, match="^unavailable$"):
        identity.resolve({"r": src})


def test_the_pin_fits_the_admission_contract():
    """Bước sau đưa bản ghim này vào `admission`: cùng luật tên và ID (module đó chưa được nhập ở src)."""
    names = ["acme/app", "Acme/app", "a/b.git", "a/..", "a/.", "a/...", "a_b/c", "-a/b", "a/b/c", "a/" + "x" * 101, "a/b\n", ""]
    assert [identity._is_name(n) for n in names] == [bool(admission._repo_name(n)) for n in names]
    for v in (1, 0, -1, True, 1.0, "1", None, 2**63 - 1, 2**63):
        assert identity._is_id(v) == bool(admission._UPSTREAM["repository_id"](v))
    assert "admission" not in (SRC / "agent_bridge/identity.py").read_text()


# ---------------------------------------------------------------- tắt: như cũ, kể cả lượt duyệt đang chờ

@pytest.mark.parametrize("value", [None, False])
def test_off_makes_no_github_call_and_adds_nothing(on, value):
    turn(value)
    out = planned(on)
    p, = pending()
    assert re.fullmatch("[0-9a-f]{32}", p["inputs"]["nonce"])
    assert not [k for d in (out["plan"], p["show"], p["inputs"], p["request"]) for k in d if "identity" in k]
    rid = hstart()["run_id"]
    assert "repo_identity" not in runs.book_read(gateway.BOOK, rid)["host"] and on.hub.calls == []
    assert "ID " not in on.telegram[-1]


def test_an_approval_given_before_the_upgrade_still_starts(on):
    """Nhận xét của người soát: `plan_id` của CAO băm cả mã kịch bản và input. CAO giả băm đúng tệp `review_loop.py` đang có
    (`baseline`). Kế hoạch viết trước khi có khoá này, đã duyệt, vẫn chạy bằng đúng lượt duyệt đó; sửa kịch bản thì mất."""
    on.c.baseline = hashlib.sha256(WORKFLOW.read_bytes()).hexdigest()
    turn(None)
    planned(on)
    path, = gateway.PENDING.glob("*.json")
    legacy = json.loads(path.read_text())
    # đúng các khoá mà bản 9a7e1ab ghi
    assert legacy["inputs"].keys() == {"objective", "criteria", "check_cmd", "max_rounds", "step_timeout", "executor_model",
                                       "executor_effort", "reviewer_model", "reviewer_effort", "decisions", "continue_of",
                                       "mode", "primary", "deliver", "checks", "base", "repos", "nonce"}
    assert legacy["request"].keys() == legacy["inputs"].keys() - {"base", "repos", "nonce"} | {"workspace", "sources"}
    # bật khoá: kế hoạch cũ không được chạy như đã xác thực, nhưng cũng không mất
    turn(True)
    assert hstart()["status"] == "approval_required" and json.loads(path.read_text()) == legacy
    turn(None)
    assert hstart()["status"] == "started" and submitted_inputs(on) == legacy["inputs"]


def test_editing_the_workflow_source_is_what_voids_an_approval(on):
    """Đối chứng của test trên: CAO giả thật sự gắn lượt duyệt với mã kịch bản."""
    on.c.baseline = hashlib.sha256(WORKFLOW.read_bytes()).hexdigest()
    turn(None)
    planned(on)
    on.c.baseline = hashlib.sha256(WORKFLOW.read_bytes() + b"\n").hexdigest()
    with pytest.raises(AssertionError, match="approval_required"):
        assert hstart()["status"] == "started"
    assert runs.book_of(gateway.BOOK, "cl") == []


def test_the_pin_needs_no_new_workflow_input(on, wf, monkeypatch):  # noqa: F811
    """CAO từ chối input không khai. Bản ghim đi trong `nonce` đã khai sẵn, và kịch bản nhận input đó như mọi run."""
    planned(on)
    rid = hstart()["run_id"]
    sent = submitted_inputs(on)
    assert sent.keys() <= wf.INPUTS.keys() and wf.INPUTS["nonce"]["type"] == "string"
    assert not [k for k in wf.INPUTS if "identity" in k]
    monkeypatch.setenv("CAO_WORKFLOW_RUN_ID", rid)
    assert wf.host_inputs(sent, "")["repos"] == {WS: on.origin_main}
    assert WORKFLOW.read_text().count("nonce") == 1       # chỉ dòng khai: không gì trong hộp đọc nó


@pytest.mark.parametrize("value", [1, 0, "true", None, {}])
def test_a_wrong_switch_is_refused(on, value):
    cfg = json.loads(gateway.CONFIG.read_text())
    gateway.CONFIG.write_text(json.dumps(cfg | {"repo_identity": value}))
    with pytest.raises(SystemExit, match="repo_identity must be true or false"):
        gateway._check_config()
    with pytest.raises(gateway.Refused, match="repo_identity in the server configuration is not valid"):
        hstart()
    assert on.hub.calls == [] and pending() == []


def test_box_runs_never_look(on):
    out = gateway.start_workflow(workspace="demo", objective="x", criteria="y")
    approve_all()
    on.clock.now += 1
    assert gateway.start_workflow(workspace="demo", objective="x", criteria="y")["status"] == "started"
    assert on.hub.calls == [] and "repo_identity" not in json.dumps(out)


# ---------------------------------------------------------------- bật: ghim, hiện, đọc lại

def test_identity_is_shown_pinned_and_written_to_the_run_row(on):
    out = planned(on)
    seen = {"host": "github.com", "repository_id": 7, "origin": "acme/app", "canonical": "acme/app"}
    assert out["plan"]["repo_identity"] == {WS: seen} and str(on.source) not in json.dumps(out)
    assert f"GitHub của {WS}: acme/app, ID 7" in on.telegram[-1]
    p, = pending()
    pins = {WS: seen | {"path": str(on.source)}}
    assert p["inputs"]["nonce"][32:] == identity.mark(pins, {WS: on.origin_main})
    assert len(p["inputs"]["nonce"]) == 97
    rid = hstart()["run_id"]
    row = runs.book_read(gateway.BOOK, rid)
    assert row["host"]["repo_identity"] == {"repos": pins, "mark": p["inputs"]["nonce"][32:], "verified_at": on.clock.now}
    assert submitted_inputs(on) == p["inputs"] and p["inputs"]["nonce"] not in json.dumps(row)
    assert on.hub.calls == ["repos/acme/app"] * 2        # lúc lập và ngay trước khi chạy


def test_a_renamed_repository_is_shown_with_both_names(on):
    on.hub.repos |= {"acme/app": (7, "Acme/New"), "acme/new": (7, "Acme/New")}
    planned(on)
    assert f"GitHub của {WS}: acme/new, ID 7 (tên đã đổi: origin ghi acme/app)" in on.telegram[-1]
    assert hstart()["status"] == "started"


@pytest.mark.parametrize("answer", [DOWN, (True, "Acme/App"), (7, "nope")])
def test_no_plan_without_an_identity(on, answer):
    on.hub.repos["acme/app"] = answer
    with pytest.raises(gateway.Refused, match="no plan was made"):
        hstart()
    assert pending() == [] and on.attempts == [] and on.fetches == 0


@pytest.mark.parametrize("answer, why", [
    (DOWN, "GitHub could not be read"), (finalize.GhTimeout(), "GitHub could not be read"),
    ((True, "Acme/App"), "no usable repository id"), ((7, "Acme"), "no usable repository id"),
    ((7, "Acme/New"), "GitHub could not be read")])
def test_uncertainty_keeps_the_approval_and_starts_nothing(on, answer, why):
    planned(on)
    good, on.hub.repos["acme/app"] = on.hub.repos["acme/app"], answer
    refused(on, why, kept=True)
    on.hub.repos["acme/app"] = good
    assert hstart()["status"] == "started"      # cùng lượt duyệt, khi GitHub trả lời lại


def test_a_reused_name_is_a_different_repository(on):
    planned(on)
    on.hub.repos["acme/app"] = (8, "Acme/App")
    assert "the id changed" in refused(on, "approved plan no longer matches", kept=False)
    again = hstart()        # kế hoạch mới, ID mới trước mắt người duyệt; không dùng lại lượt duyệt cũ
    assert again["status"] == "approval_required" and again["plan"]["repo_identity"][WS]["repository_id"] == 8


def test_a_rename_after_the_plan_needs_a_new_approval(on):
    planned(on)
    on.hub.repos |= {"acme/app": (7, "Acme/New"), "acme/new": (7, "Acme/New")}
    assert "same id, new name" in refused(on, "approved plan no longer matches", kept=False)


def test_a_moved_main_needs_a_new_approval(on, monkeypatch):
    planned(on)
    real = rundir.remote_view
    monkeypatch.setattr(rundir, "remote_view", lambda *a, **k: None)
    refused(on, "main on origin could not be read", kept=True)
    monkeypatch.setattr(rundir, "remote_view", real)
    new = put(on.seed, {"LATER.md": "x\n"}, "later")
    local_push(on.seed, on.tmp, "main")
    refused(on, "main on origin is no longer the approved base", kept=False)
    assert hstart()["plan"]["repos"][0]["base"] == new


def test_an_origin_changed_after_the_plan(on):
    """Cùng ID dưới một tên khác vẫn là đổi phạm vi; origin không còn là GitHub cũng vậy."""
    on.hub.repos["acme/fork"] = (7, "Acme/Fork")
    for name in (("Acme", "Fork"), None):
        on.names[str(on.source)] = ("Acme", "App")
        planned(on)
        on.names[str(on.source)] = name
        refused(on, "approved plan no longer matches", kept=False)


def test_the_local_origin_is_read_again_inside_the_lock(on, monkeypatch):
    """Origin đổi giữa lúc đọc GitHub (ngoài khoá) và lúc tiêu lượt duyệt."""
    planned(on)
    real = gateway._busy_in_lock

    def busy():
        on.names[str(on.source)] = ("Acme", "Other")
        real()
    monkeypatch.setattr(gateway, "_busy_in_lock", busy)
    refused(on, "its origin now names another address", kept=False)


def test_a_reading_that_is_missing_or_old_keeps_the_approval(on, monkeypatch):
    hstart()
    find, seen = runs.pending_find, []

    def approve_in_between(*a):
        found = find(*a)
        if not seen:
            seen.append(1)
            approve_all()
        return found
    with monkeypatch.context() as m:        # được duyệt sau lần đọc thử, trước khoá: chưa ai đọc lại GitHub
        m.setattr(runs, "pending_find", approve_in_between)
        refused(on, "was not read just before this start", kept=True)
    with monkeypatch.context() as m:
        m.setattr(identity, "MAX_AGE", -1)
        refused(on, "was not read just before this start", kept=True)
    assert hstart()["status"] == "started"


@pytest.mark.parametrize("damage", [
    lambda d: d["show"]["repo_identity"][WS].update(repository_id=8), lambda d: d["show"].pop("repo_identity"),
    lambda d: d["inputs"].update(nonce=d["inputs"]["nonce"][:32]), lambda d: d["inputs"].update(repos="{}")])
def test_a_stored_plan_that_is_not_what_was_hashed_never_starts(on, damage):
    planned(on)
    path, = gateway.PENDING.glob("*.json")
    d = json.loads(path.read_text())
    damage(d)
    path.write_text(json.dumps(d))
    refused(on, "stored repository identity is damaged", kept=False)


def test_an_expired_approval_is_not_revived(on):
    planned(on)
    on.clock.now += runs.PENDING_TTL + 1
    assert hstart()["status"] == "approval_required" and runs.book_of(gateway.BOOK, "cl") == []


def test_switching_it_on_or_off_is_a_new_plan(on):
    planned(on)
    turn(None)
    assert hstart()["status"] == "approval_required" and len(pending()) == 2
    assert runs.book_of(gateway.BOOK, "cl") == []


def test_every_repository_is_pinned_and_one_bad_one_stops_all(host_state_multi, hub, monkeypatch):  # noqa: F811
    hs = host_state_multi(3)
    monkeypatch.setattr(rundir, "origin_target", lambda source, env=None: f"acme/{Path(source).name}".lower(),
                        raising=False)
    for i, n in enumerate(hs.repos):
        hub.repos[f"acme/{n}"] = (i + 1, f"Acme/{n}")
    turn(True)
    assert {n: p["repository_id"] for n, p in planned(hs)["plan"]["repo_identity"].items()} == {
        n: i + 1 for i, n in enumerate(hs.repos)}
    last = list(hs.repos)[-1]
    hub.repos[f"acme/{last}"] = DOWN
    refused(hs, f"repository {last}: GitHub could not be read", kept=True)


def test_a_registered_workspace_may_use_only_its_approved_repository(on, monkeypatch):
    """Mục đăng ký mang tên repo Linh đã duyệt: origin khác thì không hỏi GitHub."""
    sources = {WS: on.source}
    monkeypatch.setattr(gateway, "_managed", lambda: {"reg": {"repository": "acme/other"}})
    with pytest.raises(identity.IdentityError, match="^not_allowed$"):
        gateway._identities("reg", sources)
    assert on.hub.calls == []
    monkeypatch.setattr(gateway, "_managed", lambda: {"reg": {"repository": "ACME/app"}})
    assert gateway._identities("reg", sources)[WS]["repository_id"] == 7
    with pytest.raises(gateway.Refused, match="unknown workspace"):
        gateway._identities("gone", sources)


# ---------------------------------------------------------------- lượt nối tiếp

def test_a_pinned_chain_stays_verified_after_the_switch_is_off(on):
    chain = asked_host_run(on)
    turn(None)
    put(on.seed, {"LATER.md": "x\n"}, "later")       # main đi tiếp: chuỗi giữ gốc của nó
    local_push(on.seed, on.tmp, "main")
    on.clock.now += 1
    kw = {"continue_run": chain.id, "answer": "A"}
    out = planned(on, **kw)
    assert out["plan"]["repo_identity"][WS]["repository_id"] == 7 and "repo_identity_from_now" not in out["plan"]
    assert (out["plan"]["deliver"], out["plan"]["repos"][0]["base"]) == ("branch", on.first_base)
    on.hub.repos["acme/app"] = (8, "Acme/App")
    refused(on, "the id changed", kept=False, **kw)
    with pytest.raises(gateway.Refused, match="belongs to a different GitHub repository"):
        hstart(**kw)        # khác repo thì không có kế hoạch nối tiếp nào, kể cả để duyệt
    on.hub.repos |= {"acme/app": (7, "Acme/New"), "acme/new": (7, "Acme/New")}
    planned(on, **kw)       # cùng ID, tên mới: kế hoạch mới nói rõ tên cũ
    assert "trước đây chuỗi này ghim acme/app" in on.telegram[-1]
    rid = hstart(**kw)["run_id"]
    row = runs.book_read(gateway.BOOK, rid)
    assert row["host"]["repo_identity"]["repos"][WS]["canonical"] == "acme/new" and row["chain"] == chain.id


def test_a_legacy_chain(on):
    """Chuỗi mở khi tắt: còn tắt thì nối tiếp như cũ; bật thì ghim từ run này và nói rõ run đầu chưa được xác thực."""
    turn(None)
    chain = asked_host_run(on)
    on.hub.calls.clear()        # lượt chốt run có các lời đọc GitHub riêng của nó, như trước
    on.clock.now += 1
    kw = {"continue_run": chain.id, "answer": "A"}
    plain = planned(on, **kw)
    assert "repo_identity" not in plain["plan"] and on.hub.calls == []
    turn(True)
    out = hstart(**kw)
    assert out["status"] == "approval_required" and out["plan"]["repo_identity_from_now"] is True
    assert "chỉ được xác thực từ run này" in on.telegram[-1]
    turn(None)
    assert hstart(**kw)["status"] == "started" and on.hub.calls == ["repos/acme/app"]     # lượt duyệt cũ còn nguyên


@pytest.mark.parametrize("damage", [lambda p: p.update(repos={}), lambda p: p.update(mark=".x"), lambda p: p.clear(),
                                    lambda p: p["repos"][WS].update(repository_id=8)])
def test_a_damaged_chain_pin_is_not_read_as_unpinned(on, damage):
    chain = asked_host_run(on)
    path = gateway.BOOK / f"{chain.id}.json"
    d = json.loads(path.read_text())
    damage(d["host"]["repo_identity"])
    path.write_text(json.dumps(d))
    on.clock.now += 1
    with pytest.raises(gateway.Refused, match="damaged repository identity"):
        hstart(continue_run=chain.id, answer="A")


def test_the_plan_is_not_eligible_for_automatic_approval(on):
    """policy.py chưa biết bản ghim này: kế hoạch có nó không được tự duyệt."""
    planned(on)
    with pytest.raises(policy.Malformed, match="request"):
        policy.read_plan(pending()[0])
    turn(None)
    gateway.PENDING.joinpath(f"{pending()[0]['plan_ref']}.json").unlink()
    planned(on)
    assert policy.read_plan(pending()[0])["mode"] == "host"


# ---------------------------------------------------------------- origin: địa chỉ fetch VÀ push, git thật trên đĩa

def cfg_set(repo, *pairs):
    for key, value in pairs:
        sh(repo, "config", "--add", key, value)


@pytest.mark.parametrize("pairs", [
    [("remote.origin.pushurl", "git@github.com:acme/app")],                # alias https/ssh của cùng repo
    [("remote.origin.pushurl", "https://github.com/ACME/APP")]])
def test_one_fetch_and_one_push_address_of_one_repository(tmp_path, pairs):
    src = repo_at(tmp_path / "a")
    cfg_set(src, *pairs)
    assert identity.local(src, "acme/app") == "acme/app"


@pytest.mark.parametrize("pairs", [
    [("remote.origin.pushurl", OTHER)],                                    # push đi repo khác
    [("remote.origin.url", OTHER)],                                        # hai địa chỉ: push tới cả hai
    [("remote.origin.url", URL)],                                          # hai địa chỉ giống nhau vẫn là hai
    [("remote.origin.pushurl", URL), ("remote.origin.pushurl", URL)],
    [("remote.origin.pushurl", URL), ("remote.origin.pushurl", OTHER)],
    [("remote.origin.pushurl", "https://ghp_SECRET@github.com/acme/app")],
    [("remote.origin.pushurl", "/srv/app.git")],
    [("remote.origin.pushurl", URL + "\n" + OTHER)]])
def test_any_other_fetch_or_push_address_is_not_allowed(hub, tmp_path, pairs):
    src = repo_at(tmp_path / "a")
    cfg_set(src, *pairs)
    with pytest.raises(identity.IdentityError) as e:
        identity.resolve({"r": src})
    assert (str(e.value), hub.calls) == ("not_allowed", [])


@pytest.mark.parametrize("key", ["url.https://evil.example/.pushInsteadOf", "url.https://evil.example/.insteadOf"])
def test_a_local_rewrite_is_unsafe(tmp_path, key):
    src = repo_at(tmp_path / "a")
    cfg_set(src, (key, "https://github.com/"))
    with pytest.raises(identity.IdentityError, match="^unsafe$"):
        identity.local(src)


def test_a_global_push_rewrite_is_seen_in_the_effective_address(tmp_path, monkeypatch):
    src = repo_at(tmp_path / "a")
    (tmp_path / ".gitconfig").write_text('[url "https://github.com/other/"]\n\tpushInsteadOf = https://github.com/Acme/\n')
    monkeypatch.setenv("HOME", str(tmp_path))                  # `rundir` bỏ mọi biến GIT_CONFIG_*
    with pytest.raises(identity.IdentityError, match="^not_allowed$"):
        identity.local(src)


@pytest.mark.parametrize("broken", ["get-url", "config"])
def test_a_git_failure_is_unknown_not_allowed_through(tmp_path, monkeypatch, broken):
    src = repo_at(tmp_path / "a")
    if broken == "config":
        (src / ".git" / "config").write_text("[remote\n")
    else:
        real = rundir._git
        monkeypatch.setattr(rundir, "_git", lambda path, *a, **k: None if "--push" in a else real(path, *a, **k))
    with pytest.raises(identity.IdentityError, match="^unsafe$"):
        identity.local(src)


@pytest.fixture
def live(on, monkeypatch):
    """`on` nhưng đọc origin bằng git thật; checkout trỏ github.com, còn fetch và ls-remote giả nên không ra mạng."""
    view = rundir.remote_view(on.source)
    monkeypatch.setattr(rundir, "remote_view", lambda *a, **k: view)
    monkeypatch.setattr(rundir, "fetch", lambda *a, **k: on.origin_main)
    monkeypatch.setattr(rundir, "origin_target", REAL_TARGET)
    sh(on.source, "config", "remote.origin.url", URL)
    return on


@pytest.mark.parametrize("key", ["remote.origin.pushurl", "remote.origin.url"])
@pytest.mark.parametrize("when", ["before the call", "inside the lock"])
def test_a_target_changed_after_the_plan_never_starts(live, monkeypatch, key, when):
    planned(live)
    if when == "inside the lock":
        real = gateway._busy_in_lock
        monkeypatch.setattr(gateway, "_busy_in_lock", lambda: (cfg_set(live.source, (key, OTHER)), real()))
    else:
        cfg_set(live.source, (key, OTHER))
    said = refused(live, "approved plan no longer matches", kept=False)
    assert "other/repo" not in said             # `refused` đã kiểm: không nộp thêm


def test_a_failed_address_read_keeps_the_approval(live, monkeypatch):
    planned(live)
    with monkeypatch.context() as m:
        m.setattr(rundir, "origin_target", lambda *a, **k: None, raising=False)
        refused(live, "could not be read", kept=True)
    assert hstart()["status"] == "started"


def test_two_push_addresses_make_no_plan(live):
    cfg_set(live.source, ("remote.origin.pushurl", URL), ("remote.origin.pushurl", OTHER))
    with pytest.raises(gateway.Refused, match="no plan was made"):
        hstart()
    assert pending() == [] and live.attempts == []


# ---------------------------------------------------------------- dấu ghim trong dòng sổ

def edit_row(run_id, change):
    path = gateway.BOOK / f"{run_id}.json"
    d = json.loads(path.read_text())
    change(d)
    path.write_text(json.dumps(d))


def two_pinned(on):
    """Chuỗi hai run đã ghim; run sau cũng dừng để hỏi."""
    first = asked_host_run(on)
    on.clock.now += 1
    kw = {"continue_run": first.id, "answer": "A"}
    planned(on, **kw)
    second = hstart(**kw)["run_id"]
    return SimpleNamespace(first=first.id, second=second)


def test_the_marker_is_written_beside_the_identity_without_the_nonce(on):
    planned(on)
    p, = pending()
    row = runs.book_read(gateway.BOOK, hstart()["run_id"])
    assert row["identity_pin"] == row["host"]["repo_identity"]["mark"] == p["inputs"]["nonce"][32:]
    assert p["inputs"]["nonce"][:32] not in json.dumps(row)


def pinned_rows(tmp_path):
    """Hai dòng sổ tối thiểu của một chuỗi, đúng thứ `of_chain` đọc."""
    pins = {"r": {"host": "github.com", "repository_id": 7, "origin": "a/x", "canonical": "a/x", "path": "/p"}}
    repos = {"r": {"base": "a" * 40}}
    mark = identity.mark(pins, {"r": "a" * 40})
    row = {"mode": "host", "identity_pin": mark,
           "host": {"repos": repos, "repo_identity": {"repos": pins, "mark": mark, "verified_at": 1}}}
    return json.loads(json.dumps([row, row])), {"mode": "host", "host": {"repos": repos}}, pins


@pytest.mark.parametrize("damage", [
    lambda d: d.pop("identity_pin"), lambda d: d["host"].pop("repo_identity"),
    lambda d: (d.pop("identity_pin"), d["host"].pop("repo_identity")),
    lambda d: d.update(identity_pin=None), lambda d: d.update(identity_pin="." + "0" * 64),
    lambda d: d["host"].update(repo_identity=None), lambda d: d.pop("mode"),
    lambda d: (d.pop("mode"), d.pop("host"), d.pop("identity_pin"))])
@pytest.mark.parametrize("at", [0, 1])
def test_either_copy_missing_or_wrong_is_damage(tmp_path, damage, at):
    rows, legacy, pins = pinned_rows(tmp_path)
    assert identity.of_chain([legacy, *rows]) == pins          # phần đầu chưa ghim thì hợp lệ
    damage(rows[at])
    bare = "identity_pin" not in rows[at] and "repo_identity" not in rows[at].get("host", {})
    if at == 0 and bare:                                        # dòng trần đứng TRƯỚC run ghim đầu tiên là legacy
        assert identity.of_chain(rows) == pins
    else:
        with pytest.raises(ValueError):
            identity.of_chain(rows)


@pytest.mark.parametrize("damage", [
    lambda d: d.pop("identity_pin"), lambda d: d["host"].pop("repo_identity"),
    lambda d: (d.pop("identity_pin"), d["host"].pop("repo_identity")),
    lambda d: (d.pop("identity_pin"), d.pop("mode"))])
def test_a_later_run_without_its_pin_cannot_be_continued_even_when_off(on, damage):
    chain = two_pinned(on)
    put_result(on, chain.second)
    turn(None)
    edit_row(chain.second, damage)
    before, tried = git_snapshot(on), len(on.attempts)
    with pytest.raises(gateway.Refused, match="damaged repository identity|cannot be continued"):
        hstart(continue_run=chain.second, answer="B")     # mất `mode` ở chính run được nối tiếp thì bị chặn sớm hơn
    assert (git_snapshot(on), len(on.attempts), pending()) == (before, tried, [])


def test_a_legacy_chain_pinned_once_never_goes_back(on):
    turn(None)
    first = asked_host_run(on)
    turn(True)
    on.clock.now += 1
    kw = {"continue_run": first.id, "answer": "A"}
    planned(on, **kw)
    second = hstart(**kw)["run_id"]
    assert "identity_pin" not in runs.book_read(gateway.BOOK, first.id)
    assert runs.book_read(gateway.BOOK, second)["identity_pin"]
    put_result(on, second)
    turn(None)
    on.clock.now += 1
    assert hstart(continue_run=second, answer="B")["plan"]["repo_identity"][WS]["repository_id"] == 7
    edit_row(second, lambda d: d.pop("identity_pin"))
    with pytest.raises(gateway.Refused, match="damaged repository identity"):
        hstart(continue_run=second, answer="B")


@pytest.mark.parametrize("damaged", [False, True])
def test_a_chain_pinned_while_a_legacy_approval_was_being_used(on, monkeypatch, damaged):
    turn(None)
    first = asked_host_run(on)
    on.clock.now += 1
    kw = {"continue_run": first.id, "answer": "A"}
    planned(on, **kw)
    row = pinned_rows(None)[0][0]

    def change(d):
        pins = {WS: row["host"]["repo_identity"]["repos"]["r"]}
        mark = identity.mark(pins, {n: r["base"] for n, r in d["host"]["repos"].items()})
        d["host"]["repo_identity"] = {"repos": pins, "mark": mark, "verified_at": 1}
        if not damaged:
            d["identity_pin"] = mark
    real = gateway._busy_in_lock
    monkeypatch.setattr(gateway, "_busy_in_lock", lambda: (edit_row(first.id, change), real()))
    refused(on, "damaged repository identity" if damaged else "changed while this call", kept=True, **kw)


# ---------------------------------------------------------------- worktree thật của run (AB-PAR-2C), git thật, không mạng

SECRET = "https://ghp_SECRET@github.com/other/repo.git"
GONE = "approved plan no longer matches: .*run worktree"
KEPT = "could not verify it again: .*plain git push"


def include(at, *pairs, when="onbranch:agent/**"):
    """Tệp cấu hình chỉ có hiệu lực theo `when`; trả cặp khoá để đặt vào cấu hình."""
    at.write_text("")
    for key, value in pairs:
        sh(at.parent, "config", "--file", str(at), "--add", key, value)
    return f"includeIf.{when}.path", str(at)


def wt_set(repo, *pairs):
    """Như `cfg_set`, vào `config.worktree` của riêng `repo`."""
    sh(repo, "config", "extensions.worktreeConfig", "true")
    for key, value in pairs:
        sh(repo, "config", "--worktree", "--add", key, value)


@pytest.fixture
def real(live, monkeypatch):
    """`live`, và mọi lệnh git tới remote đều hỏng test."""
    monkeypatch.setattr(rundir, "_remote_git", lambda *a, **k: pytest.fail("a git command went to a remote"))
    return live


@pytest.fixture
def chain(on, request):
    """Chuỗi đã ghim, đã dừng để hỏi; sau đó checkout và worktree đọc origin bằng git thật. `chain.kw` nối tiếp nó."""
    run = asked_host_run(on)
    run.hs = request.getfixturevalue("real")
    on.clock.now += 1
    run.kw = {"continue_run": run.id, "answer": "A"}
    return run


def seen_nowhere(said):
    """Không địa chỉ nào trong lời từ chối hay sổ kiểm toán."""
    text = said + (gateway.AUDIT.read_text() if gateway.AUDIT.is_file() else "")
    assert not [x for x in ("ghp_SECRET", "other/repo", "evil") if x in text]


@pytest.mark.parametrize("how", ["onbranch", "config.worktree", "remote.pushDefault", "pushRemote", "branch.remote"])
def test_git_really_pushes_elsewhere_while_the_checkout_looks_right(tmp_path, monkeypatch, how):
    """Lý do của cả phần này, đo bằng `git push` thật giữa các repo trên đĩa. Luôn chạy dưới lớp chặn push của mức `branch`."""
    for key in [k for k in os.environ if k.startswith("GIT_")]:     # GIT_DIR, GIT_CONFIG, GIT_TEMPLATE_DIR, GIT_TRACE…
        monkeypatch.delenv(key)
    home, template, config = tmp_path / "home", tmp_path / "template", tmp_path / "gitconfig"
    home.mkdir()
    template.mkdir()                                                # mẫu rỗng: repo thử không có hook nào
    config.write_text("")
    alone = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(config)}      # không cấu hình của máy
    own = {"HOME": str(home), "XDG_CONFIG_HOME": str(tmp_path / "xdg"), "GIT_TEMPLATE_DIR": str(template),
           "GIT_ALLOW_PROTOCOL": "file"}
    for key, value in (hostexec.PUSH_BLOCK | alone | own).items():
        monkeypatch.setenv(key, value)
    good, evil, src, wt = (tmp_path / n for n in ("good.git", "evil.git", "src", "wt"))
    for bare in (good, evil):
        sh(tmp_path, "init", "-q", "--bare", str(bare))
    sh(tmp_path, "init", "-q", "-b", "main", str(src))
    cfg_set(src, ("user.name", "T"), ("user.email", "t@example.invalid"), ("push.default", "current"),
            ("remote.origin.url", str(good)), ("remote.evil.url", str(evil)))
    put(src, {"a": "1\n"}, "base")
    if how == "onbranch":
        cfg_set(src, include(tmp_path / "inc", ("remote.origin.pushurl", str(evil))))
    sh(src, "worktree", "add", "-q", "-b", "agent/x", str(wt))
    if how == "config.worktree":
        wt_set(wt, ("remote.origin.pushurl", str(evil)))
    elif how != "onbranch":
        cfg_set(src, ({"pushRemote": "branch.agent/x.pushRemote", "branch.remote": "branch.agent/x.remote"}.get(how, how),
                      "evil"))
    where = ("remote", "get-url", "--push", "--all", "origin")
    assert sh(src, *where) == hostexec.PUSH_BLOCK["GIT_CONFIG_VALUE_0"]         # env của tiến trình vẫn bị chặn
    # Chỉ hai lệnh dưới bỏ GIT_CONFIG_*: lớp chặn push của lệnh kiểm là một pushurl, nó che đúng thứ đang đo
    env = rundir._env(None) | alone             # `_env` bỏ GIT_CONFIG_*: đặt lại phần cô lập, không đặt lại lớp chặn
    seen = subprocess.run(["git", "-C", str(src), *where], env=env, check=True, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL).stdout
    assert seen.splitlines() == [str(good)]
    subprocess.run(["git", "-C", str(wt), "push", "-q"], env=env, check=True, capture_output=True, stdin=subprocess.DEVNULL)
    assert sh(evil, "for-each-ref", "--format=%(refname)") == "refs/heads/agent/x"
    assert sh(good, "for-each-ref") == ""


# {tên: (đặt ở đâu, các khoá, mã)}; `onbranch` thì checkout (đang ở feat/x) không thấy gì.
FRESH = {
    "push address": ("onbranch", [("remote.origin.pushurl", SECRET)], "run worktree"),
    "second address": ("onbranch", [("remote.origin.url", OTHER)], "run worktree"),
    "template config.worktree": ("worktree", [("remote.origin.pushurl", SECRET)], "run worktree"),
    "pushDefault": ("onbranch", [("remote.pushDefault", "evil")], "plain git push"),
    "matching": ("onbranch", [("push.default", "matching")], "plain git push"),
    "rewrite": ("onbranch", [("url.https://ghp_SECRET@evil.example/.insteadOf", "https://github.com/")], "redirect origin"),
    "global rewrite": ("global", [("url.https://github.com/other/.pushInsteadOf", "https://github.com/Acme/")],
                       "run worktree"),
    "global helper": ("global", [("credential.helper", "!evil")], "redirect origin"),
    "global pushDefault": ("global", [("remote.pushDefault", "evil")], "plain git push"),
}


@pytest.mark.parametrize("case", FRESH)
def test_a_fresh_worktree_that_differs_from_the_checkout_is_removed_unsubmitted(real, case):
    """Checkout đọc ra đúng repo đã duyệt ở cả hai lần đọc; chỉ worktree mới tạo mới cho thấy đích khác."""
    where, pairs, why = FRESH[case]
    key = include(real.tmp / "inc", *pairs)
    if where == "global":
        sh(real.tmp, "config", "--global", *key)
    elif where == "worktree":
        wt_set(real.source, key)
    else:
        cfg_set(real.source, key)
    planned(real)
    said = refused(real, f"was not started: repository {WS}: .*{why}", kept=False)
    assert "used up" in said
    seen_nowhere(said)


def test_a_fresh_worktree_is_checked_after_creation_and_before_the_row_and_submission(real, monkeypatch):
    planned(real)
    tried, seen, check = len(real.attempts), [], identity.worktree

    def spy(wt, source, branch, origin):
        assert wt.is_dir() and pending() == [] and runs.book_of(gateway.BOOK, "cl") == [] and len(real.attempts) == tried
        seen.append((wt, source, branch, origin))
        return check(wt, source, branch, origin)
    monkeypatch.setattr(identity, "worktree", spy)
    rid = hstart()["run_id"]
    assert seen == [(runs.RUNS_ROOT / rid / WS, real.source, f"agent/{rid}", "acme/app")]


OWN = "branch.{b}."
CONTINUED = {
    "push address": (wt_set, [("remote.origin.pushurl", SECRET)], GONE, False),
    "second address": (wt_set, [("remote.origin.url", OTHER)], GONE, False),
    "onbranch": ("include", [("remote.origin.pushurl", SECRET)], GONE, False),
    "rewrite": (wt_set, [("url.https://evil.example/.insteadOf", "https://github.com/")], "redirect origin", True),
    "pushDefault": (wt_set, [("remote.pushDefault", "evil")], KEPT, True),
    "pushDefault of the repo": (cfg_set, [("remote.pushDefault", "evil")], KEPT, True),
    "pushRemote": (cfg_set, [(OWN + "pushRemote", SECRET)], KEPT, True),
    "branch remote": (cfg_set, [(OWN + "remote", "evil")], KEPT, True),
    "main as upstream": (cfg_set, [(OWN + "remote", "origin"), (OWN + "merge", "refs/heads/main")], KEPT, True),
    "push refspec": (cfg_set, [("remote.origin.push", "HEAD:refs/heads/main")], KEPT, True),
    "mirror": (cfg_set, [("remote.origin.mirror", "true")], KEPT, True),
    "matching": (wt_set, [("push.default", "matching")], KEPT, True),
    "ssh program": (wt_set, [("core.sshCommand", "evil")], KEPT, True),
}


def spoil(chain, case):
    how, pairs, _, _ = CONTINUED[case]
    pairs = [(k.format(b=chain.branch), v) for k, v in pairs]
    if how == "include":
        cfg_set(chain.hs.source, include(chain.hs.tmp / "inc", *pairs))
    else:
        how(chain.worktree, *pairs)


@pytest.mark.parametrize("case", CONTINUED)
def test_a_continued_worktree_is_checked_before_the_approval_is_used(chain, case):
    planned(chain.hs, **chain.kw)
    spoil(chain, case)
    head = sh(chain.worktree, "rev-parse", "HEAD")
    said = refused(chain.hs, CONTINUED[case][2], kept=CONTINUED[case][3], **chain.kw)
    seen_nowhere(said)
    assert sh(chain.worktree, "rev-parse", "HEAD") == head       # việc của chuỗi còn nguyên


@pytest.mark.parametrize("case", ["push address", "pushRemote"])
def test_a_continued_worktree_that_is_already_wrong_gets_no_plan(chain, case):
    spoil(chain, case)
    tried = len(chain.hs.attempts)
    with pytest.raises(gateway.Refused, match="no plan was made") as e:
        hstart(**chain.kw)
    seen_nowhere(str(e.value))
    assert pending() == [] and len(chain.hs.attempts) == tried


def test_a_setting_changed_inside_the_lock_is_seen_and_fixing_it_keeps_the_approval(chain, monkeypatch):
    planned(chain.hs, **chain.kw)
    busy, key = gateway._busy_in_lock, f"branch.{chain.branch}.pushRemote"
    with monkeypatch.context() as m:
        m.setattr(gateway, "_busy_in_lock", lambda: (cfg_set(chain.hs.source, (key, "evil")), busy()))
        refused(chain.hs, KEPT, kept=True, **chain.kw)
    sh(chain.hs.source, "config", "--unset", key)
    assert hstart(**chain.kw)["status"] == "started"


def test_a_continued_worktree_is_checked_under_the_chain_lock_with_the_approval_still_there(chain, monkeypatch):
    planned(chain.hs, **chain.kw)
    seen, check = [], identity.worktree

    def spy(*a):
        with finalize.chain_lock(chain.id, 0) as held:
            seen.append((a, held, [p["approved_at"] is not None for p in pending()]))
        return check(*a)
    monkeypatch.setattr(identity, "worktree", spy)
    assert hstart(**chain.kw)["status"] == "started"
    assert seen == [((chain.worktree, chain.hs.source, chain.branch, "acme/app"), False, [True])]


def other_branch(chain):
    sh(chain.worktree, "checkout", "-q", "-b", "agent/other")


def detached(chain):
    sh(chain.worktree, "checkout", "-q", "--detach")


def another_repository(chain):
    sh(chain.hs.tmp, "clone", "-q", "--no-local", str(chain.worktree), str(chain.hs.tmp / "copy"))
    shutil.copyfile(chain.hs.source / ".git/config", chain.hs.tmp / "copy/.git/config")
    (chain.worktree / ".git").write_text(f"gitdir: {chain.hs.tmp / 'copy/.git'}\n")


def another_worktree(chain):
    twin = chain.hs.tmp / "twin"
    sh(chain.hs.source, "worktree", "add", "-q", "--detach", str(twin), chain.branch)
    sh(twin, "symbolic-ref", "HEAD", f"refs/heads/{chain.branch}")
    shutil.copyfile(twin / ".git", chain.worktree / ".git")


@pytest.mark.parametrize("swap", [other_branch, detached, another_repository, another_worktree])
def test_the_folder_must_still_be_the_worktree_of_this_run(chain, swap):
    """Cùng commit, không tệp dở, nên `state_pin` không thấy gì."""
    planned(chain.hs, **chain.kw)
    swap(chain)
    refused(chain.hs, GONE, kept=False, **chain.kw)


def test_an_unreadable_worktree_link_keeps_the_approval(chain, monkeypatch):
    planned(chain.hs, **chain.kw)
    git = rundir._git
    monkeypatch.setattr(rundir, "_git", lambda path, *a, **k: None if "--absolute-git-dir" in a else git(path, *a, **k))
    refused(chain.hs, "could not be read", kept=True, **chain.kw)


def test_a_damaged_identity_stops_a_continuation_before_its_worktree_is_read(chain, monkeypatch):
    planned(chain.hs, **chain.kw)
    path, = gateway.PENDING.glob("*.json")
    d = json.loads(path.read_text())
    d["show"]["repo_identity"][WS].pop("repository_id")
    path.write_text(json.dumps(d))
    monkeypatch.setattr(identity, "worktree", lambda *a: pytest.fail("read"))
    refused(chain.hs, "stored repository identity is damaged", kept=False, **chain.kw)


def test_what_a_normal_push_leaves_behind_is_accepted(chain):
    """`git push -u origin <nhánh>` và alias ssh của cùng repo; cấu hình nhánh riêng của người vận hành không liên quan."""
    cfg_set(chain.hs.source, (f"branch.{chain.branch}.remote", "origin"),
            (f"branch.{chain.branch}.merge", f"refs/heads/{chain.branch}"), ("remote.pushDefault", "origin"),
            ("branch.feat/x.pushRemote", "fork"), ("push.default", "simple"))
    wt_set(chain.worktree, ("remote.origin.pushurl", "git@github.com:acme/app.git"))
    planned(chain.hs, **chain.kw)
    assert hstart(**chain.kw)["status"] == "started"


def test_a_redirect_the_checkout_already_shows_makes_no_plan(real):
    cfg_set(real.source, ("remote.pushDefault", "evil"))
    with pytest.raises(gateway.Refused, match="no plan was made: .*plain git push") as e:
        hstart()
    seen_nowhere(str(e.value))
    assert pending() == [] and real.attempts == []


def test_one_bad_worktree_of_three_stops_the_run_and_leaves_nothing(host_state_multi, hub, monkeypatch):  # noqa: F811
    hs = host_state_multi(3)
    bases = {r.source: r.base for r in hs.repos.values()}
    monkeypatch.setattr(rundir, "fetch", lambda source, **k: bases[source])
    monkeypatch.setattr(rundir, "remote_view", lambda source, **k: {"digest": "0" * 64,
                                                                   "heads": {"refs/heads/main": bases[source]}})
    monkeypatch.setattr(rundir, "_remote_git", lambda *a, **k: pytest.fail("a git command went to a remote"))
    for i, (n, r) in enumerate(hs.repos.items()):
        sh(r.source, "config", "remote.origin.url", f"https://github.com/Acme/{n}.git")
        hub.repos[f"acme/{n}"] = (i + 1, f"Acme/{n}")
    turn(True)
    bad = list(hs.repos)[1]
    key = include(hs.tmp / "inc", ("remote.origin.pushurl", f"https://github.com/Acme/{WS}.git"))    # repo khác CÙNG kế hoạch
    cfg_set(hs.repos[bad].source, key)
    planned(hs)
    assert WS not in refused(hs, f"was not started: repository {bad}: .*run worktree", kept=False)
    for r in hs.repos.values():
        assert "agent/" not in sh(r.source, "for-each-ref") + sh(r.source, "worktree", "list")
    sh(hs.repos[bad].source, "config", "--unset", key[0])
    planned(hs)
    seen, check = [], identity.worktree
    monkeypatch.setattr(identity, "worktree", lambda *a: (seen.append((a[0].name, a[1].name, a[3])), check(*a)))
    assert hstart()["status"] == "started"
    assert seen == [(n, n, f"acme/{n}") for n in sorted(hs.repos)]


@pytest.mark.parametrize("value", [None, False])
def test_off_never_looks_at_a_worktree(real, monkeypatch, value):
    """Cùng cấu hình xấu, khoá tắt: run mới và lượt nối tiếp chạy như trước, không lời gọi mới nào."""
    turn(value)
    for name in ("worktree", "local"):
        monkeypatch.setattr(identity, name, lambda *a: pytest.fail("called while off"))
    cfg_set(real.source, include(real.tmp / "inc", ("remote.origin.pushurl", OTHER), ("remote.pushDefault", "evil")))
    monkeypatch.setattr(rundir, "_remote_git", lambda *a, **k: None)      # lúc chốt: origin không đọc được
    run = asked_host_run(real)
    wt_set(run.worktree, ("push.default", "matching"))
    real.clock.now += 1
    kw = {"continue_run": run.id, "answer": "A"}
    planned(real, **kw)
    assert hstart(**kw)["status"] == "started"


def test_relative_worktree_links_are_read_like_absolute_ones(tmp_path):
    src = repo_at(tmp_path / "src")
    cfg_set(src, ("user.name", "T"), ("user.email", "t@example.invalid"), ("worktree.useRelativePaths", "true"))
    put(src, {"a": "1\n"}, "base")
    wt = tmp_path.resolve() / "wt"
    sh(src, "worktree", "add", "-q", "-b", "agent/x", str(wt))
    assert not (src / ".git/worktrees/wt/gitdir").read_text().startswith("/")
    identity.worktree(wt, src, "agent/x", "acme/app")
    (tmp_path / "link").symlink_to(wt)
    for folder, branch in ((tmp_path.resolve() / "link", "agent/x"), (src, "agent/x"), (wt, "agent/y"), (wt, "main")):
        with pytest.raises(identity.IdentityError, match="^worktree$"):
            identity.worktree(folder, src, branch, "acme/app")
