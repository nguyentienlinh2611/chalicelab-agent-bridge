"""Tắt, bật lại và sửa một workspace đã đăng ký: chỉ nút Telegram duyệt được, một lượt duyệt một lần đổi, đua với
start_workflow và ask_agent, và gỡ lại khi hỏng. Repo tạm trên đĩa, CAO và Telegram giả; không hộp, không mạng."""
import json
import os
import subprocess
import threading
import time

import pytest

from agent_bridge import approver, cao, finalize, gateway, registry, rundir, runs, telegram
from test_approver import CONF, Bot, press
from test_gateway import audit, clock, git, plans, state  # noqa: F401 (clock, state là fixture)
from test_registry import BOX_PROFILE, CLONE, approved, ask, checkout, edit, listed, reg, sha  # noqa: F401

FILE = lambda: gateway.REGISTRY / registry.FILE  # noqa: E731


@pytest.fixture
def sent(monkeypatch):
    """Telegram giả đã ghi danh: mỗi tin về một lượt sửa là (chữ, nút)."""
    out = []
    monkeypatch.setattr(telegram, "notify_buttons", lambda text, buttons:
                        ("Sửa workspace" in text and out.append((text, buttons))) or True)
    return out


def made(profile="box", **kw):
    """Workspace `new` đã đăng ký, và hộp đã nạp nó."""
    approved(profile=profile, **kw)
    ask(profile=profile, **kw)
    if profile == "clone":      # bản clone của test có origin là đường dẫn trên đĩa
        git(registry.managed_root() / "new" / "app", "remote", "set-url", "origin", "https://github.com/acme/app.git")
    loaded()
    return entry()


def entry():
    return registry.load(gateway.REGISTRY)["new"]


def loaded():
    gateway.LOADED.parent.mkdir(exist_ok=True)
    gateway.LOADED.write_text(json.dumps([entry()["id"]]))


def update(**kw):
    return gateway.update_workspace(name="new", **kw)


def disable():
    return gateway.disable_workspace(name="new")


def tap(ref, kind="a"):
    approver.handle(press(ref, kind), CONF, api=Bot())


def planned(**kw):
    r = update(**kw)
    assert r["status"] == "approval_required", r
    return r


def tapped(**kw):
    r = planned(**kw)
    tap(r["plan_ref"])
    return r


def start(**kw):
    return gateway.start_workflow(workspace="new", objective="x", criteria="y", **kw)


def snapshot():
    """Mọi thứ một lượt sửa hỏng phải để nguyên."""
    ws = gateway.WS_ROOT / "new"
    return FILE().read_bytes(), ws.stat().st_ino, sorted(p.name for p in ws.iterdir())


def feature(reg, name="feat/x"):
    git(reg.up, "checkout", "-q", name), git(reg.up, "commit", "-q", "--allow-empty", "-m", "on feat")
    git(reg.up, "checkout", "-q", "main")
    return sha(reg.up, name)


# ---------------------------------------------------------------- tắt

def test_disable_blocks_new_work_and_keeps_everything(reg, sent):
    made()
    ws, before = gateway.WS_ROOT / "new", sha(gateway.WS_ROOT / "new")
    runs.book_write(gateway.BOOK, "r1", workspace="new", inputs={}, chain="r1", now=1.0)
    row = (gateway.BOOK / "r1.json").read_bytes()
    out = disable()
    assert (out["status"], out["readiness"], out["enabled"]) == ("disabled", "disabled", False)
    reg.state.calls.clear()
    for call in (start, lambda: gateway.start_workflow(workspace="new", continue_run="r1", answer="a"),
                 lambda: gateway.ask_agent(workspace="new", question="?")):
        with pytest.raises(gateway.Refused, match=r"not ready \(disabled\)"):
            call()
    assert reg.state.calls == []
    assert sha(ws) == before and gateway.read_workspace_file(workspace="new", path="a.txt")["text"] == "one\n"
    assert (gateway.BOOK / "r1.json").read_bytes() == row
    reg.state.fake.reply = lambda m, p, kw: {"run_id": "r1", "state": "completed", "steps": []}
    assert gateway.get_workflow_status(run_id="r1")["state"] == "completed"
    assert listed()["readiness"] == gateway.get_workspace_status(workspace="new")["readiness"] == "disabled"


def test_disable_again_changes_nothing(reg):
    made()
    disable()
    before = FILE().read_bytes()
    assert disable()["status"] == "disabled" and FILE().read_bytes() == before


def test_a_running_run_can_still_be_cancelled(reg):
    made()
    disable()
    states = iter(["running", "cancelled"])
    reg.state.fake.reply = lambda m, p, kw: {} if m == "POST" else {"run_id": "r1", "state": next(states), "steps": []}
    assert gateway.cancel_workflow(run_id="r1")["state"] == "cancelled"


@pytest.mark.parametrize("call", [lambda n: gateway.disable_workspace(name=n),
                                  lambda n: gateway.update_workspace(name=n, enable=True)])
def test_only_managed_workspaces(reg, call):
    made()
    config = gateway.CONFIG.read_bytes()
    for name, why in (("demo", "configured by the user"), ("nope", "unknown workspace"), ("../x", "invalid name")):
        with pytest.raises(gateway.Refused, match=why):
            call(name)
    assert gateway.CONFIG.read_bytes() == config
    edit(workspaces={"new": {"write": False}})
    with pytest.raises(gateway.Refused, match="configured by the user"):
        call("new")


def test_disable_drops_waiting_and_approved_plans(reg, clock, sent):  # noqa: F811
    """Lượt duyệt một run có từ trước khi tắt không chạy được sau khi bật lại."""
    made()
    c = plans(reg.state)
    ref = start()["plan_ref"]
    assert gateway.approve_ref(ref, via="telegram") == "approved"
    disable()
    assert not list(gateway.PENDING.glob("*.json"))
    tapped(enable=True)
    assert update(enable=True)["readiness"] == "ready"
    assert start()["status"] == "approval_required" and c.submitted == []


def test_failed_registry_write_says_not_disabled(reg, monkeypatch):
    made()
    with monkeypatch.context() as m:
        m.setattr(runs, "_write", lambda *a, **kw: (_ for _ in ()).throw(OSError("SECRET")))
        with pytest.raises(gateway.Refused, match="was not disabled") as e:
            disable()
    assert "SECRET" not in str(e.value) and listed()["readiness"] == "ready"


# ---------------------------------------------------------------- mục cũ

def test_entries_from_before_this_feature_still_work(reg, sent):
    made()
    assert set(entry()) == {"id", "repository", "ref", "commit", "profile", "config", "registered_at"}   # khuôn cũ
    assert listed()["readiness"] == "ready" and listed()["enabled"] is True
    disable()
    assert entry()["revision"] == 1 and entry()["registered_at"]


@pytest.mark.parametrize("bad", [{"revision": "1"}, {"revision": -1}, {"revision": True}, {"disabled_at": "now"},
                                 {"disabled_at": None}, {"updating": 1}])
def test_a_wrong_new_field_is_a_damaged_registry(reg, bad):
    e = made()
    FILE().write_text(json.dumps({"new": {**e, **bad}}))
    with pytest.raises(registry.RegistryError):
        registry.load(gateway.REGISTRY)
    with pytest.raises(gateway.Refused, match="cannot be read"):
        disable()
    with pytest.raises(gateway.Refused, match="unknown workspace"):
        start()


# ---------------------------------------------------------------- duyệt

def test_reenable_needs_the_telegram_button(reg, sent):
    old = made()
    disable()
    r = planned(enable=True)
    assert entry()["disabled_at"] and "nonce" not in json.dumps(r)
    text, buttons = sent[-1]
    assert buttons == [("Duyệt", f"a:{r['plan_ref']}"), ("Từ chối", f"d:{r['plan_ref']}")]
    assert "ĐỔI — Trạng thái: đang tắt → đang bật" in text and "github.com/acme/app" in text and old["commit"] in text
    assert planned(enable=True)["plan_ref"] == r["plan_ref"] and len(sent) == 1     # chưa duyệt: cùng kế hoạch, chưa đổi gì
    assert "disabled_at" in entry()
    tap(r["plan_ref"])
    out = update(enable=True)
    assert (out["status"], out["readiness"]) == ("updated", "ready")    # mã không đổi: hộp không phải nạp lại
    assert entry()["id"] == old["id"] and update(enable=True)["status"] == "unchanged"


def test_terminal_cannot_approve_an_update(reg, sent, monkeypatch, capsys):
    made()
    disable()
    ref = planned(enable=True)["plan_ref"]
    assert gateway.approve_ref(ref, via="terminal") == "telegram_only"
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("must not ask"))
    assert gateway._human(["approve", ref]) == 1
    seen = capsys.readouterr()
    assert "chỉ duyệt được bằng nút" in seen.err and "đang tắt → đang bật" in seen.out
    assert update(enable=True)["status"] == "approval_required" and "disabled_at" in entry()
    assert [r["error"] for r in audit() if r["tool"] == "approve@terminal" and "error" in r] == ["telegram_only"]
    tap(ref)
    assert gateway.approve_ref(ref, via="terminal") == "telegram_only"
    assert update(enable=True)["status"] == "updated"


def test_terminal_still_approves_a_registration(reg):
    assert gateway.approve_ref(ask()["plan_ref"], via="terminal") == "approved"


def test_no_plan_waits_when_telegram_cannot_be_reached(reg):
    made()
    disable()
    with pytest.raises(gateway.Refused, match="could not be sent to the user's Telegram"):
        update(enable=True)
    assert not list(gateway.PENDING.glob("*.json")) and "disabled_at" in entry()


def test_one_approval_makes_one_change(reg, sent):
    made()
    disable()
    first = tapped(enable=True)
    assert update(enable=True)["status"] == "updated"
    disable()
    again = planned(enable=True)        # lượt duyệt cũ không bật lại lần hai
    assert again["plan_ref"] != first["plan_ref"] and "disabled_at" in entry()
    tap(first["plan_ref"])
    assert update(enable=True)["status"] == "approval_required"


def test_denied_and_expired_approvals_do_nothing(reg, sent, clock):  # noqa: F811
    made()
    disable()
    ref = planned(enable=True)["plan_ref"]
    tap(ref, "d")
    tap(ref)
    second = tapped(enable=True)["plan_ref"]
    assert second != ref
    clock.now += runs.PENDING_TTL + 1
    assert planned(enable=True)["plan_ref"] != second and "disabled_at" in entry()


@pytest.mark.parametrize("change", ["other workspace", "profile", "branch"])
def test_an_approval_goes_stale(reg, sent, change):
    made()
    edit(register_profiles={"box": BOX_PROFILE, "two": {**BOX_PROFILE, "check_cmd": "make"}})
    kw = {"ref": "main"} if change == "branch" else {"profile": "two"}
    if change == "branch":
        git(reg.up, "commit", "-q", "--allow-empty", "-m", "second")
    old = tapped(**kw)
    if change == "other workspace":
        approved(name="other"), ask(name="other")
    elif change == "profile":
        edit(register_profiles={"box": BOX_PROFILE, "two": {**BOX_PROFILE, "check_cmd": "make all"}})
    else:
        git(reg.up, "commit", "-q", "--allow-empty", "-m", "third")
    before = snapshot()
    r = update(**kw)
    assert (r["status"], r["note"]) == ("approval_required", gateway.UPDATE_CHANGED) and r["plan_ref"] != old["plan_ref"]
    assert snapshot() == before
    tap(old["plan_ref"])
    assert update(**kw)["status"] == "approval_required"


def test_an_approval_does_not_fit_other_arguments(reg, sent):
    made()
    edit(register_profiles={"box": BOX_PROFILE, "two": {**BOX_PROFILE, "check_cmd": "make"}})
    disable()
    tapped(enable=True)
    assert update(profile="two", enable=True)["status"] == "approval_required" and "disabled_at" in entry()


# ---------------------------------------------------------------- tham số

def test_values_that_are_refused(reg, sent):
    made()
    git(reg.up, "tag", "v1")
    for kw, why in (({"profile": "clone"}, "cannot switch"), ({"profile": "nope"}, "profile must be one of"),
                    ({"ref": "a..b"}, "plain name of a branch"), ({"ref": "v1"}, "branch does not exist"),
                    ({"enable": 1}, "true or false")):
        with pytest.raises(gateway.Refused, match=why):
            update(**kw)
    assert sent == [] and update()["status"] == update(ref="main", profile="box", enable=True)["status"] == "unchanged"


@pytest.mark.parametrize("profile, other", [("clone", "checkout"), ("checkout", "clone")])
def test_host_source_and_ref_are_fixed(reg, sent, monkeypatch, profile, other):
    checkout(reg)
    monkeypatch.setattr(rundir, "branch_head", lambda *a, **kw: sha(reg.up))
    made(profile)
    for kw, why in (({"profile": other}, "cannot switch"), ({"profile": "box"}, "cannot switch"),
                    ({"ref": "feat/x"}, "works on main only")):
        with pytest.raises(gateway.Refused, match=why):
            update(**kw)
    assert update(ref="main")["status"] == "unchanged" and sent == []


def test_profile_edit_changes_settings_only(reg, sent):
    old = made()
    long = "make " + "x" * 300
    edit(register_profiles={"box": {**BOX_PROFILE, "check_cmd": long + "1"}})
    disable()
    tapped(profile="box")
    assert f"ĐỔI — Lệnh kiểm: pytest -q → {long}1" in sent[-1][0]
    out = update(profile="box")
    assert (out["status"], out["readiness"]) == ("updated", "disabled")     # không xin bật thì vẫn tắt
    new = entry()
    assert new["config"]["check_cmd"] == long + "1" and {k: new[k] for k in ("id", "repository", "ref", "commit")} == \
        {k: old[k] for k in ("id", "repository", "ref", "commit")}


def test_an_edit_drops_run_plans_made_with_the_old_settings(reg, sent):
    made()
    c = plans(reg.state)
    edit(register_profiles={"box": {**BOX_PROFILE, "step_timeout_max": 700}})   # không đổi gì trong kế hoạch của run
    assert gateway.approve_ref(start()["plan_ref"], via="telegram") == "approved"
    tapped(profile="box")
    assert update(profile="box")["status"] == "updated"
    assert start()["status"] == "approval_required" and c.submitted == []


def test_host_profile_edit_keeps_the_source(reg, sent):
    old = made("clone")
    edit(register_profiles={"clone": {**CLONE, "max_deliver": "branch", "max_rounds": 1}})
    tapped(profile="clone")
    assert "NGOÀI hộp" in sent[-1][0] and "ĐỔI — Mức giao cao nhất: pr → branch" in sent[-1][0]
    assert update(profile="clone")["readiness"] == "ready"
    new = entry()["config"]
    assert (new["max_deliver"], new["max_rounds"]) == ("branch", 1)
    assert new["repos"]["app"]["source"] == old["config"]["repos"]["app"]["source"]


@pytest.mark.parametrize("how, why", [("origin", "is not that GitHub repository"), ("config", "could run a program"),
                                      ("gate", "exec gate"), ("gone", "no longer valid")])
def test_host_is_checked_again_before_reenabling(reg, sent, monkeypatch, tmp_path, how, why):
    made("clone")
    disable()
    tapped(enable=True)
    src = registry.managed_root() / "new" / "app"
    if how == "origin":
        git(src, "remote", "set-url", "origin", "https://github.com/evil/app.git")
    elif how == "config":
        git(src, "config", "core.gitProxy", "/tmp/x")
    elif how == "gate":
        monkeypatch.setattr(gateway, "EXEC_SOCK", tmp_path / "none")
    else:
        src.rename(src.with_name("away"))
    with pytest.raises(gateway.Refused, match=why):
        update(enable=True)
    assert "disabled_at" in entry()


# ---------------------------------------------------------------- đổi nhánh

def test_ref_change_swaps_the_checkout_and_keeps_the_old_one(reg, sent):
    old, new_sha = made(), feature(reg)
    tapped(ref="feat/x")
    assert "ĐỔI — Nhánh: main → feat/x" in sent[-1][0] and new_sha in sent[-1][0]
    out = update(ref="feat/x")
    assert (out["status"], out["readiness"], out["ref"], out["commit"]) == ("updated", "restart_required", "feat/x", new_sha)
    ws, kept = gateway.WS_ROOT / "new", gateway.REGISTRY / "retired" / f"new-{old['id']}"
    assert sha(ws) == new_sha and sha(kept) == old["commit"] and entry()["repository"] == "acme/app"
    assert entry()["id"] != old["id"] and "updating" not in entry()
    assert not (gateway.REGISTRY / "staging").exists() and not list(gateway.REGISTRY.glob("*.before"))
    with pytest.raises(gateway.Refused, match="restart_required"):
        start()
    assert update(ref="feat/x")["status"] == "unchanged"


def dirty_tree(ws):
    (ws / "a.txt").write_text("edited\n")


def hidden(ws):
    git(ws, "update-index", "--assume-unchanged", "a.txt"), dirty_tree(ws)


def ignored(ws):
    (ws / ".git/info").mkdir(exist_ok=True)
    (ws / ".git/info/exclude").write_text("out\n"), (ws / "out").write_text("x")


def stashed(ws):
    dirty_tree(ws), git(ws, "stash")


WORK = {"modified": dirty_tree, "hidden": hidden, "ignored": ignored, "stash": stashed,
        "untracked": lambda ws: (ws / "n.txt").write_text("x"),
        "commit": lambda ws: git(ws, "commit", "-q", "--allow-empty", "-m", "mine"),
        "branch": lambda ws: git(ws, "branch", "mine"), "tag": lambda ws: git(ws, "tag", "mine"),
        "worktree": lambda ws: git(ws, "worktree", "add", "-q", "--detach", str(ws.parent.parent / "wt"))}


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("work", WORK)
def test_a_checkout_with_work_is_never_replaced(reg, sent, work, late):
    """Việc có sẵn lúc xin, và việc xuất hiện trong lúc bản clone mới đang tải (sau khi đã duyệt)."""
    made(), feature(reg)
    ws = gateway.WS_ROOT / "new"
    if late:
        tapped(ref="feat/x")
        real = registry._clone_box
        with pytest.MonkeyPatch.context() as m:
            m.setattr(registry, "_clone_box", lambda *a, **kw: (real(*a, **kw), WORK[work](ws)))
            with pytest.raises(gateway.Refused, match="were not in the approved commit"):
                update(ref="feat/x")
    else:
        WORK[work](ws)
        with pytest.raises(gateway.Refused, match="were not in the approved commit"):
            update(ref="feat/x")
        assert sent == []
    assert entry()["ref"] == "main" and not (gateway.REGISTRY / "retired").exists()


@pytest.mark.parametrize("row", ["finished", "unreadable"])
def test_a_workspace_with_runs_keeps_its_checkout(reg, sent, row):
    made(), feature(reg)
    gateway.BOOK.mkdir(parents=True, exist_ok=True)
    if row == "finished":
        runs.book_write(gateway.BOOK, "r1", workspace="new", inputs={}, chain="r1", now=1.0)
    else:
        (gateway.BOOK / "r1.json").write_text("{")
    with pytest.raises(gateway.Refused, match="run book"):
        update(ref="feat/x")
    disable()
    assert planned(enable=True)         # bật lại không chạm checkout nên không bị chặn


# ---------------------------------------------------------------- đua

@pytest.mark.parametrize("kw", [{"ref": "feat/x"}, {"profile": "two"}])
def test_an_edit_is_refused_while_a_run_is_active(reg, sent, kw):
    made(), feature(reg)
    edit(register_profiles={"box": BOX_PROFILE, "two": {**BOX_PROFILE, "check_cmd": "make"}})
    tapped(**kw)
    before = snapshot()
    reg.state.fake.reply = lambda m, p, k: [{"run_id": "wf-1", "state": "running"}] if p == "/workflows/runs" else []
    with pytest.raises(gateway.Refused, match="already running: wf-1"):
        update(**kw)
    reg.state.fake.reply = lambda m, p, k: (_ for _ in ()).throw(ConnectionRefusedError())
    with pytest.raises(gateway.Refused, match="not reachable"):
        update(**kw)
    assert snapshot() == before
    reg.state.fake.reply = None
    assert update(**kw)["status"] == "updated"      # từ chối trước khi tiêu lượt duyệt: duyệt vẫn còn


def test_an_edit_is_refused_while_a_host_run_is_open(reg, sent, monkeypatch):
    made("clone")
    edit(register_profiles={"clone": {**CLONE, "max_rounds": 1}})
    monkeypatch.setattr(finalize, "_host_rows", lambda book: [
        {"run_id": "wf-h", "mode": "host", "host": {"finalized_at": None, "running_until": gateway._now() + 99}}])
    with pytest.raises(gateway.Refused, match="host run is still open: wf-h"):
        update(profile="clone")


def test_a_run_that_appears_while_cloning_stops_the_swap(reg, sent, monkeypatch):
    made(), feature(reg)
    tapped(ref="feat/x")
    before, real = snapshot(), registry._clone_box

    def slow(*a, **kw):
        real(*a, **kw)
        reg.state.fake.reply = lambda m, p, k: [{"run_id": "wf-2", "state": "running"}]
    monkeypatch.setattr(registry, "_clone_box", slow)
    with pytest.raises(gateway.Refused, match="already running: wf-2"):
        update(ref="feat/x")
    assert snapshot() == before and not (gateway.REGISTRY / "staging").exists()


@pytest.mark.parametrize("what", ["registry", "profile"])
def test_registry_or_profile_changed_while_cloning(reg, sent, monkeypatch, what):
    made(), feature(reg)
    kw = {"ref": "feat/x", "profile": "box"}
    tapped(**kw)
    real = registry._clone_box

    def slow(*a, **k):
        real(*a, **k)
        if what == "registry":      # Linh sửa tay: khoá đăng ký không cản được
            FILE().write_text(json.dumps({"new": {**entry(), "revision": 7}}))
        else:
            edit(register_profiles={"box": {**BOX_PROFILE, "check_cmd": "evil"}})
    monkeypatch.setattr(registry, "_clone_box", slow)
    with pytest.raises(gateway.Refused, match="changed while the update was being prepared"):
        update(**kw)
    assert entry()["ref"] == "main" and not (gateway.REGISTRY / "retired").exists()


def test_two_calls_at_once_make_one_change(reg, sent, monkeypatch):
    made(), feature(reg)
    tapped(ref="feat/x")
    inside, go, got, real = threading.Event(), threading.Event(), [], registry._clone_box

    def slow(*a, **kw):
        inside.set()
        assert go.wait(10)
        return real(*a, **kw)
    monkeypatch.setattr(registry, "_clone_box", slow)
    t = threading.Thread(target=lambda: got.append(update(ref="feat/x")))
    t.start()
    assert inside.wait(10)
    for call in (lambda: update(ref="feat/x"), disable, lambda: ask(name="other")):
        with pytest.raises(gateway.Refused, match="still running"):
            call()
    go.set()
    t.join(20)
    assert got[0]["status"] == "updated" and entry()["revision"] == 1


@pytest.mark.parametrize("profile", ["box", "clone"])
@pytest.mark.parametrize("change", ["disable", "profile"])
def test_a_change_during_start_workflow_wins(reg, sent, monkeypatch, profile, change):
    """Lời gọi đã qua phép kiểm đầu; tắt hay sửa xong trước khi nó vào khoá nộp."""
    made(profile)
    block = {"box": BOX_PROFILE, "clone": CLONE}[profile]
    edit(register_profiles={profile: {**block, "check_cmd": "make new"}})
    if change == "profile":
        tapped(profile=profile)
    if profile == "clone":
        monkeypatch.setattr(gateway, "_fetch_all", lambda sources: {n: sha(reg.up) for n in sources})
    done, real = [], runs.input_bytes      # điểm ngay trước khi lấy khoá, chung cho cả hai đường

    def between(inputs):
        if not done:
            done.append(True)
            done.append(disable() if change == "disable" else update(profile=profile))
        return real(inputs)
    monkeypatch.setattr(runs, "input_bytes", between)
    with pytest.raises(gateway.Refused, match=r"not ready \(disabled\)" if change == "disable" else "changed during this call"):
        start()
    assert done[1]["status"] in ("disabled", "updated")
    assert not [c for c in reg.state.calls if c[1] == "/workflows/runs:submit"] and not list(gateway.PENDING.glob("*.json"))


def asking(reg, hook):
    """CAO giả có phiên: `hook(method, path)` chạy trước mỗi câu trả lời. Trả tập phiên còn mở.

    Như CAO 2.6.0 thật: nhận câu hỏi xong nó vẫn báo trạng thái của lượt trước, bao lâu cũng vậy, tới khi lượt mới in ra
    màn hình. `POST …/input` trả `dispatch_boundary`; `GET /terminals/<id>` trả `status_generation`, và số này chỉ vượt
    mốc của lần gửi khi trạng thái có được từ chữ in ra sau lần gửi đó (`answered`)."""
    live = {"cao-ask-old": "idle"}
    gen = reg.state.fake.gen = {"output": 7, "status": 7}      # lượt trước đóng dấu ở chữ mới nhất: mốc của lần gửi kế bằng nó

    def reply(m, p, kw):
        hook(m, p)
        if (m, p) == ("GET", "/sessions"):
            return [{"name": n} for n in live]
        if p.endswith("/terminals"):
            return [{"id": "0a1b2c3d", "status": live[p.split("/")[2]]}]    # danh sách không kèm thế hệ, như CAO thật
        if (m, p) == ("GET", "/terminals/0a1b2c3d"):
            if not live:
                raise cao.CaoError(404, {})
            return {"id": "0a1b2c3d", "session_name": next(iter(live)), "status": next(iter(live.values())),
                    "status_generation": gen["status"], "output_generation": gen["output"]}
        if (m, p) == ("POST", "/sessions"):
            live["cao-" + kw["params"]["session_name"]] = "idle"
            return {"id": "0a1b2c3d"}
        if p.endswith("/input"):
            return {"success": True, "dispatch_boundary": gen["output"]}
        if m == "DELETE":
            del live[p.removeprefix("/sessions/")]
        return []
    reg.state.fake.reply = reply
    return live


def answered(reg, live, status="completed"):
    """Lượt vừa gửi đã in câu trả lời: CAO đóng dấu lại trạng thái ở một thế hệ sau mốc của lần gửi."""
    gen = reg.state.fake.gen
    gen["output"] += 4
    gen["status"] = gen["output"]
    for name in live:
        live[name] = status


@pytest.mark.parametrize("at, opened", [(("GET", "/sessions"), 0), (("DELETE", "/sessions/cao-ask-old"), 0),
                                        (("POST", "/sessions"), 1)])
def test_disable_during_ask_agent(reg, at, opened):
    """disable tới giữa lúc ask_agent mở phiên: trước khi tạo thì không phiên nào được tạo, sau thì phiên bị đóng; câu
    hỏi không bao giờ được gửi; và disable chỉ trả lời khi không còn phiên nào đang mở dở."""
    made()
    got, threads = [], []

    def hook(m, p):
        if (m, p) == at and not threads:
            threads.append(threading.Thread(target=lambda: got.append((disable(), sorted(live)))))
            threads[0].start()
            end = time.time() + 10
            while "disabled_at" not in entry() and time.time() < end:
                time.sleep(0.01)
            assert "disabled_at" in entry() and got == []       # đã có hiệu lực, còn chờ ask_agent
    live = asking(reg, hook)
    with pytest.raises(gateway.Refused, match=r"not ready \(disabled\)"):
        gateway.ask_agent(workspace="new", question="?")
    threads[0].join(10)
    calls = [(m, p) for m, p, _ in reg.state.calls]
    assert calls.count(("POST", "/sessions")) == opened and not [p for _, p in calls if p.endswith("/input")]
    assert got[0][0]["status"] == "disabled" and got[0][1] in ([], ["cao-ask-old"]) and sorted(live) == got[0][1]


def test_a_session_that_will_not_close_is_audited(reg):
    made()

    def hook(m, p):
        if (m, p) == ("POST", "/sessions"):
            registry.disable(gateway.REGISTRY, "new", now=1.0)
        if m == "DELETE" and p != "/sessions/cao-ask-old":
            raise cao.CaoError(409, {})
    asking(reg, hook)
    with pytest.raises(gateway.Refused, match=r"not ready \(disabled\)"):
        gateway.ask_agent(workspace="new", question="?")
    assert [r["error"] for r in audit() if r["tool"] == "ask_agent:close"] == ["CaoError"]


def test_ask_agent_still_works(reg):
    made()
    live = asking(reg, lambda m, p: None)
    assert gateway.ask_agent(workspace="new", question="?")["conversation_id"] == "0a1b2c3d"
    assert len(live) == 1 and "cao-ask-old" not in live and reg.state.calls[-1][1] == "/terminals/0a1b2c3d/input"


def test_ref_change_waits_for_ask_agent_and_respects_a_busy_one(reg, sent):
    made(), feature(reg)
    live = asking(reg, lambda m, p: None)
    live["cao-ask-old"] = "processing"
    tapped(ref="feat/x")
    before = snapshot()
    with pytest.raises(gateway.Refused, match="still being answered"):
        update(ref="feat/x")
    assert snapshot() == before and "cao-ask-old" in live
    live["cao-ask-old"] = "completed"
    tapped(ref="feat/x")
    got = []
    with gateway._ask_turn():       # ask_agent đang mở phiên: checkout chưa bị chuyển
        t = threading.Thread(target=lambda: got.append(update(ref="feat/x")))
        t.start()
        time.sleep(0.5)
        assert snapshot() == before and got == []
    t.join(20)
    assert got[0]["status"] == "updated" and live == {}


def follow_up():
    return gateway.send_agent_message(conversation_id="0a1b2c3d", message="và?")


def inputs(reg):
    return [p for _, p, _ in reg.state.calls if p.endswith("/input")]


def test_a_follow_up_never_lands_between_the_check_and_the_close(reg, sent):
    """Câu hỏi tiếp tới đúng lúc phiên vừa được xem là rảnh: nó chờ, rồi bị từ chối vì phiên đã đóng; không bao giờ được
    gửi vào một phiên sắp bị xoá."""
    made(), feature(reg)
    got, threads = [], []

    def late():
        try:
            got.append(follow_up())
        except gateway.Refused as e:
            got.append(str(e))

    def hook(m, p):
        if (m, p) == ("GET", "/sessions/cao-ask-old/terminals"):
            threads.append(threading.Thread(target=late))
            threads[0].start()
            threads[0].join(0.5)
            assert got == [] and inputs(reg) == []
    live = asking(reg, hook)
    tapped(ref="feat/x")
    assert update(ref="feat/x")["status"] == "updated" and live == {}
    threads[0].join(10)
    assert got == ["unknown or closed conversation"] and inputs(reg) == []


def test_a_change_waits_for_a_follow_up_being_sent_and_then_leaves_it_alone(reg, sent):
    """Chiều ngược lại. CAO giả giữ trạng thái `idle` của lượt trước sau khi nhận câu hỏi, như CAO thật lúc đầu lượt."""
    made(), feature(reg)
    got, threads = [], []

    def change():
        try:
            got.append(update(ref="feat/x"))
        except gateway.Refused as e:
            got.append(str(e))

    def hook(m, p):
        if p.endswith("/input"):
            threads.append(threading.Thread(target=change))
            threads[0].start()
            threads[0].join(0.5)
            assert got == [] and "cao-ask-old" in live
    live = asking(reg, hook)
    tapped(ref="feat/x")
    before = snapshot()
    assert follow_up()["status"] == "processing"
    threads[0].join(10)
    assert "still being answered" in got[0] and "cao-ask-old" in live and snapshot() == before


def refused_as_unanswered(live):
    """Một lượt đổi nhánh đã duyệt bị từ chối, và cả phiên lẫn workspace còn nguyên."""
    open_now = dict(live)
    tapped(ref="feat/x")
    before = snapshot()
    with pytest.raises(gateway.Refused, match="still being answered"):
        update(ref="feat/x")
    assert live == open_now and snapshot() == before


@pytest.mark.parametrize("how", ["question", "follow-up"])
def test_a_ready_status_from_before_the_last_message_is_never_trusted(reg, sent, clock, how):  # noqa: F811
    """CAO báo `idle` của lượt trước cho một câu hỏi nó đã nhận. Chờ bao lâu thì trạng thái đó vẫn không nói gì về lượt
    mới: chỉ khi nó có được sau lần gửi (câu trả lời đã in ra) phiên mới được đóng."""
    made(), feature(reg)
    live = asking(reg, lambda m, p: None)
    if how == "question":
        gateway.ask_agent(workspace="new", question="?")
    else:
        follow_up()
    assert list(live.values()) == ["idle"]
    refused_as_unanswered(live)
    clock.now += 3600
    refused_as_unanswered(live)
    answered(reg, live)
    tapped(ref="feat/x")
    assert update(ref="feat/x")["status"] == "updated" and live == {}


def test_a_message_that_may_have_arrived_keeps_the_conversation_until_a_later_one_is_answered(reg, sent, clock):  # noqa: F811
    """Lời gọi gửi hết giờ: có thể CAO đã nhận, và không có mốc nào để so. Trạng thái rảnh sau đó, kể cả một trạng thái
    mới, không chứng minh được câu ấy đã trả lời xong; gửi lại được thì có mốc của lần gửi lại."""
    made(), feature(reg)

    def hook(m, p):
        if lost and p.endswith("/input"):
            raise TimeoutError
    lost = [True]
    live = asking(reg, hook)
    with pytest.raises(Exception):
        follow_up()
    refused_as_unanswered(live)
    clock.now += 3600
    answered(reg, live)
    refused_as_unanswered(live)
    lost.clear()
    follow_up()
    refused_as_unanswered(live)
    answered(reg, live)
    tapped(ref="feat/x")
    assert update(ref="feat/x")["status"] == "updated" and live == {}


def test_an_idle_status_earned_after_the_last_message_does_not_prove_an_answer(reg, sent):
    """CAO báo `idle` cả cho một câu hỏi đã hiện trên màn hình mà chưa có chữ trả lời nào (và cho một lượt kết thúc bằng
    ô lỗi). Với terminal vừa nhận câu hỏi, chỉ `completed` có sau lần gửi mới là đã trả lời xong."""
    made(), feature(reg)
    live = asking(reg, lambda m, p: None)
    follow_up()
    answered(reg, live, "idle")
    refused_as_unanswered(live)
    answered(reg, live)
    tapped(ref="feat/x")
    assert update(ref="feat/x")["status"] == "updated" and live == {}


def test_a_conversation_that_never_got_a_message_is_closed_when_idle(reg, sent):
    """Câu gần nhất đã gửi vào một terminal khác (phiên ấy đã đóng): phiên còn lại chưa nhận câu nào, rảnh là đóng được."""
    made(), feature(reg)
    live = asking(reg, lambda m, p: None)
    with gateway._ask_turn():
        gateway._ask_send("ffffffff", "?")
    tapped(ref="feat/x")
    assert update(ref="feat/x")["status"] == "updated" and live == {}


def test_an_unreadable_mark_of_the_last_message_closes_nothing(reg, sent):
    made(), feature(reg)
    live = asking(reg, lambda m, p: None)
    follow_up()
    answered(reg, live)
    (gateway.REGISTRY / "asks" / "sent").write_text("{")
    refused_as_unanswered(live)


# ---------------------------------------------------------------- hỏng giữa chừng

def failing(monkeypatch, stage, error=OSError("SECRET-PATH")):
    """Làm hỏng đúng một bước của lượt đổi nhánh; mọi lần ghi sau bước ghi hỏng cũng hỏng (đĩa đầy)."""
    count = {"rename": 0, "write": 0}
    reals = {"rename": os.rename, "write": runs._write}

    def step(kind, *a, **kw):
        count[kind] += 1
        if stage[0] == kind and (count[kind] == stage[1] or kind == "write" and count[kind] > stage[1]):
            raise error
        return reals[kind](*a, **kw)
    monkeypatch.setattr(registry.os, "rename", lambda *a, **kw: step("rename", *a, **kw))
    monkeypatch.setattr(runs, "_write", lambda path, *a, **kw: step("write", path, *a, **kw)
                        if path.name == registry.FILE else reals["write"](path, *a, **kw))


@pytest.mark.parametrize("stage", [("clone", 1), ("write", 1), ("rename", 1), ("rename", 2), ("write", 2)])
def test_failure_at_any_stage_puts_everything_back(reg, sent, monkeypatch, stage):
    made(), feature(reg)
    tapped(ref="feat/x")
    before = snapshot()
    with monkeypatch.context() as m:
        if stage[0] == "clone":
            real = rundir._remote_git
            m.setattr(rundir, "_remote_git", lambda *a, **kw: None if "fetch" in a else real(*a, **kw))
        else:
            failing(m, stage)
        with pytest.raises(gateway.Refused, match="left as it was") as e:
            update(ref="feat/x")
    assert "SECRET" not in str(e.value) and snapshot() == before
    assert not (gateway.REGISTRY / "staging").exists() and not list((gateway.REGISTRY / "retired").glob("*"))
    assert listed()["readiness"] == "ready"
    assert planned(ref="feat/x")        # lượt duyệt đã tiêu
    disable()                           # sổ còn ghi được


def test_failed_settings_write_changes_nothing(reg, sent, monkeypatch):
    made()
    disable()
    tapped(enable=True)
    before = snapshot()
    with monkeypatch.context() as m:
        failing(m, ("write", 1))
        with pytest.raises(gateway.Refused, match="left as it was"):
            update(enable=True)
    assert snapshot() == before


def test_branch_that_moves_during_the_download(reg, sent, monkeypatch):
    made(), feature(reg)
    tapped(ref="feat/x")
    before, real = snapshot(), rundir._remote_git

    def moving(path, cmd, *a, **kw):
        if cmd == "fetch":
            feature(reg)
        return real(path, cmd, *a, **kw)
    monkeypatch.setattr(rundir, "_remote_git", moving)
    with pytest.raises(gateway.Refused, match="moved after the plan was approved.*Call update_workspace again"):
        update(ref="feat/x")
    assert snapshot() == before


def test_a_power_cut_in_the_middle_leaves_it_unavailable_with_the_old_checkout(reg, sent, monkeypatch):
    """Máy tắt giữa hai lần chuyển: không bước gỡ nào chạy. Mục không dùng được, checkout cũ còn nguyên ở retired/."""
    old, _ = made(), feature(reg)
    tapped(ref="feat/x")
    if (pid := os.fork()) == 0:     # tiến trình con chết ngay ở lần chuyển thứ hai, như bị SIGKILL
        try:
            real, seen = os.rename, []
            monkeypatch.setattr(registry.os, "rename", lambda *a: (seen.append(a), os._exit(9) if len(seen) == 2 else real(*a)))
            update(ref="feat/x")
        finally:
            os._exit(1)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 9
    kept = gateway.REGISTRY / "retired" / entry()["updating"]
    assert sha(kept) == old["commit"] and listed()["readiness"] == "unavailable"
    for call in (start, lambda: update(enable=True), lambda: update(ref="feat/x")):
        with pytest.raises(gateway.Refused):
            call()
    disable()
    kept.rename(gateway.WS_ROOT / "new")                                    # cách sửa tay ghi trong README
    FILE().write_text(json.dumps({"new": {k: v for k, v in entry().items() if k != "updating"}}))
    tapped(enable=True)
    assert update(enable=True)["readiness"] == "ready"


def test_a_rollback_that_fails_says_so(reg, sent, monkeypatch):
    made(), feature(reg)
    tapped(ref="feat/x")
    with monkeypatch.context() as m:
        failing(m, ("rename", 2))
        real = os.replace
        m.setattr(registry.os, "replace", lambda a, b: (_ for _ in ()).throw(OSError("x"))
                  if str(a).endswith(".before") else real(a, b))
        with pytest.raises(gateway.Refused, match="unavailable until the user repairs it"):
            update(ref="feat/x")
    assert listed()["readiness"] == "unavailable"
