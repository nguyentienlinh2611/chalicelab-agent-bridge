"""Đăng ký workspace qua MCP: kiểm tham số, duyệt một lần, dựng có gỡ lại, chỉ chạy được sau khi hộp nạp. Mọi repo là
repo tạm trên đĩa, HOME và STATE giả, CAO và Telegram giả; không mở hộp, không gọi mạng."""
import asyncio
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest
from mcp import Client

from agent_bridge import approver, cao, gateway, registry, rundir, runs, telegram
from test_approver import CONF, Bot, press
from test_gateway import audit, clock, git, state  # noqa: F401 (clock, state là fixture)

BOX = Path(__file__).parents[1] / "deploy/box.py"
BOX_PROFILE = {"mode": "box", "write": True, "check_cmd": "pytest -q", "step_timeout": 600}
CLONE = {"mode": "host", "source": "clone", "write": True, "max_deliver": "pr"}
CHECKOUT = {"mode": "host", "source": "checkout", "write": True}


def sha(repo, rev="HEAD"):
    return subprocess.run(["git", "-C", str(repo), "rev-parse", rev], capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture
def reg(state, clock, tmp_path, monkeypatch):  # noqa: F811
    """STATE của test_gateway cộng HOME giả, ba profile, cổng chạy lệnh giả và một "GitHub" là repo acme/app trên đĩa."""
    home = tmp_path.resolve() / "home"
    (home / "Documents").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(runs, "RUNS_ROOT", home / "Documents" / "chalicelab-runs")
    monkeypatch.setattr(gateway, "REGISTRY", state.root / "gateway" / "registry")
    monkeypatch.setattr(gateway, "LOADED", state.root / "run" / "loaded-workspaces.json")
    hub = tmp_path / "hub"
    up = hub / "acme" / "app"
    up.mkdir(parents=True)
    git(up, "init", "-q", "-b", "main")
    (up / "a.txt").write_text("one\n")
    git(up, "add", "."), git(up, "commit", "-qm", "first")
    git(up, "branch", "feat/x")
    monkeypatch.setattr(registry, "url_of", lambda r: str(hub / r))
    monkeypatch.chdir(tmp_path)     # đường dẫn socket unix tối đa 108 byte: bind bằng tên ngắn
    sock = socket.socket(socket.AF_UNIX)
    sock.bind("e.sock")
    monkeypatch.setattr(gateway, "EXEC_SOCK", tmp_path / "e.sock")
    cfg = json.loads(gateway.CONFIG.read_text())
    cfg["register_profiles"] = {"box": BOX_PROFILE, "clone": CLONE, "checkout": CHECKOUT}
    gateway.CONFIG.write_text(json.dumps(cfg))
    yield types.SimpleNamespace(up=up, home=home, root=state.root, state=state)
    sock.close()


def ask(profile="box", name="new", repository="acme/app", ref="main"):
    return gateway.register_workspace(name=name, repository=repository, ref=ref, profile=profile)


def approved(**kw):
    r = ask(**kw)
    assert r["status"] == "approval_required"
    assert gateway.approve_ref(r["plan_ref"], via="terminal") == "approved"
    return r


def edit(**top):
    cfg = json.loads(gateway.CONFIG.read_text())
    cfg.update(top)
    gateway.CONFIG.write_text(json.dumps(cfg))


def nothing_made(reg):
    assert not os.path.lexists(gateway.WS_ROOT / "new") and registry.load(gateway.REGISTRY) == {}
    assert not os.path.lexists(registry.managed_root() / "new") and not (gateway.REGISTRY / "staging").exists()


def load_box(root, monkeypatch):
    (root / "venv" / "bin").mkdir(parents=True, exist_ok=True)
    if not (root / "venv/bin/python").is_symlink():
        (root / "venv" / "bin" / "python").symlink_to(sys.executable)
    monkeypatch.setenv("BRIDGE_STATE", str(root))
    spec = importlib.util.spec_from_file_location("box_for_registry", BOX)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def box_up(root, monkeypatch, during, building=lambda: None):
    """`box.py up` với bwrap, proxy và socket giả: `building` chạy lúc dựng mount, `during` chạy khi hộp "đang chạy"."""
    mod = load_box(root, monkeypatch)
    monkeypatch.setattr(mod, "start_proxy", lambda sock: None)
    monkeypatch.setattr(mod, "listen", lambda path: types.SimpleNamespace(fileno=lambda: 0))
    monkeypatch.setattr(mod, "bwrap", lambda sock: building() or [])
    monkeypatch.setattr(mod, "signal", types.SimpleNamespace(signal=lambda *_: None, SIGTERM=15))
    monkeypatch.setattr(mod, "subprocess", types.SimpleNamespace(
        DEVNULL=None, Popen=lambda *a, **k: types.SimpleNamespace(wait=lambda: during() or 0)))
    monkeypatch.setattr(mod.sys, "argv", ["box.py", "up"])
    assert mod.main() == 0


# ---------------------------------------------------------------- tham số và profile

def test_mcp_call_takes_name_repository_ref_profile(reg):
    """Gọi qua lớp MCP, như ChatGPT: đúng bốn tham số đã chốt, đều bắt buộc; `workspace` không phải tên tham số."""
    args = {"name": "new", "repository": "acme/app", "ref": "main", "profile": "box"}

    async def go():
        async with Client(gateway.mcp) as c:
            schema = next(t for t in (await c.list_tools()).tools if t.name == "register_workspace").input_schema
            old = await c.call_tool("register_workspace", {"workspace": "new", **{k: args[k] for k in list(args)[1:]}})
            return schema, old, await c.call_tool("register_workspace", args)
    schema, old, made = asyncio.run(go())
    assert set(schema["properties"]) == set(schema["required"]) == set(args)
    assert old.is_error and not made.is_error
    plan = json.loads(made.content[0].text)
    assert (plan["status"], plan["plan"]["workspace"]) == ("approval_required", "new")
    nothing_made(reg)


@pytest.mark.parametrize("repository", ["", "app", "acme/app/x", "https://github.com/acme/app", "acme/..", "../app",
                                        "acme/app.git", "-x/app", "acme/-app", "acme/app\n", "git@github.com:acme/app",
                                        "/etc/passwd", "acme/a b", "acme-/app"])
def test_bad_repository(reg, repository):
    with pytest.raises(gateway.Refused, match="repository must be owner/name"):
        ask(repository=repository)


@pytest.mark.parametrize("ref", ["", "-x", "a..b", "a//b", "/a", "a/", "refs/heads/main", "HEAD", "main~1", "a@{1}",
                                 "a.lock", "a/.b", "a b", "main\n", "0" * 40, "x:y", "+main"])
def test_bad_ref(reg, ref):
    with pytest.raises(gateway.Refused, match="ref must be the plain name of a branch"):
        ask(ref=ref)


@pytest.mark.parametrize("name", ["", ".x", "../x", "a/b", "a b", "x" * 81])
def test_bad_name(reg, name):
    with pytest.raises(gateway.Refused, match="invalid name"):
        ask(name=name)


def test_profile_must_be_listed_and_enabled(reg):
    with pytest.raises(gateway.Refused, match=r"profile must be one of \['box', 'checkout', 'clone'\]"):
        ask(profile="root")
    edit(register_profiles=None)
    with pytest.raises(gateway.Refused, match="not enabled"):
        ask()
    assert gateway.list_workspaces()["register_profiles"] == {}


@pytest.mark.parametrize("raw, why", [
    ({}, "mode must be"), ({"mode": "box", "path": "/x"}, "unknown key path"), ({"mode": "box", "source": "clone"}, "unknown key"),
    ({"mode": "box", "write": 1}, "write must be"), ({"mode": "box", "check_cmd": 3}, "check_cmd must be"),
    ({"mode": "box", "step_timeout": True}, "step_timeout must be"), ({"mode": "box", "step_timeout": 8000}, "over the"),
    ({"mode": "box", "step_timeout": 900, "step_timeout_max": 60}, "step_timeout_max must be"),
    ({"mode": "host"}, "source must be"), ({**CLONE, "max_deliver": "merge"}, "max_deliver must be one of"),
    ({**CLONE, "max_rounds": 6}, "max_rounds must be"), ({**CLONE, "check_timeout": 1801}, "check_timeout must be"),
])
def test_bad_profile_is_refused_at_startup_and_at_call(reg, raw, why):
    with pytest.raises(ValueError, match=why):
        registry.profile(raw)
    edit(register_profiles={"box": raw})
    with pytest.raises(SystemExit, match="register_profiles: profile box"):
        gateway._check_config()
    with pytest.raises(gateway.Refused, match="register_profiles in the server configuration is not valid"):
        ask()
    assert "not valid" in gateway.list_workspaces()["register_profiles_error"]


def test_operator_entry_wins(reg):
    with pytest.raises(gateway.Refused, match="already exists"):
        ask(name="demo")
    with pytest.raises(gateway.Refused, match="a directory for workspace 'unlisted' already exists"):
        ask(name="unlisted")       # thư mục có sẵn mà chưa ai liệt kê: không dùng lại
    approved()
    assert ask()["readiness"] == "restart_required"
    edit(workspaces={"new": {"write": False}})
    assert gateway._config() == {"new": {"write": False}} and gateway._managed() == {}
    assert gateway.get_workspace_status(workspace="new") == {
        "workspace": "new", "status": "configured", "managed": False, "mode": "box"}


def test_a_name_with_old_runs_is_refused(reg):
    runs.book_write(gateway.BOOK, "r1", workspace="new", inputs={}, chain="r1", now=1.0)
    with pytest.raises(gateway.Refused, match="still has runs"):
        ask()


# ---------------------------------------------------------------- duyệt

def test_first_call_only_makes_a_plan(reg):
    r = ask()
    p = r["plan"]
    assert (p["repository"], p["ref"], p["commit"], p["profile"], p["mode"]) == ("acme/app", "main", sha(reg.up), "box", "box")
    assert r["plan_ref"] == p["plan_ref"] and "nonce" not in json.dumps(r)
    assert r["telegram"].startswith("not sent") and reg.state.calls == []
    nothing_made(reg)
    again = ask()       # chưa duyệt: cùng kế hoạch, không dựng gì
    assert again["plan_ref"] == r["plan_ref"] and "at most once" in again["telegram"]
    assert gateway.get_workspace_status(workspace="new")["status"] == "approval_required"
    nothing_made(reg)


def test_terminal_approval_then_registration(reg, monkeypatch, capsys):
    ref = ask()["plan_ref"]
    assert gateway._human(["pending"]) == 0 and "acme/app" in capsys.readouterr().out
    monkeypatch.setattr("builtins.input", lambda _: "duyet")
    assert gateway._human(["approve", ref]) == 0
    out = capsys.readouterr().out
    assert "Đăng ký workspace mới: new" in out and sha(reg.up) in out and "Gọi lại register_workspace" in out
    assert reg.state.calls == []            # CAO không biết kế hoạch này
    assert gateway.get_workspace_status(workspace="new")["status"] == "approved"
    r = ask()
    assert (r["status"], r["readiness"], r["commit"]) == ("registered", "restart_required", sha(reg.up))
    assert not list(gateway.PENDING.glob("*.json"))


def test_telegram_button_approves_and_message_says_what(reg, monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, "notify_buttons", lambda text, buttons: sent.append((text, buttons)) or True)
    r = ask(profile="clone")
    text, buttons = sent[0]
    assert "telegram" not in r and buttons == [("Duyệt", f"a:{r['plan_ref']}"), ("Từ chối", f"d:{r['plan_ref']}")]
    for part in ("github.com/acme/app", sha(reg.up), "Profile clone", "NGOÀI hộp", "Mức giao cao nhất: pr"):
        assert part in text
    bot = Bot()
    approver.handle(press(r["plan_ref"]), CONF, api=bot)
    assert "Đã duyệt" in bot.body("sendMessage")["text"] and reg.state.calls == []
    assert ask(profile="clone")["status"] == "registered" and len(sent) == 1


def test_denied_plan_makes_nothing(reg):
    ref = ask()["plan_ref"]
    approver.handle(press(ref, "d"), CONF, api=Bot())
    assert gateway.approve_ref(ref, via="terminal") == "gone"
    assert ask()["plan_ref"] != ref
    nothing_made(reg)


def test_expired_approval_makes_nothing(reg, clock):  # noqa: F811
    ref = approved()["plan_ref"]
    clock.now += runs.PENDING_TTL + 1
    r = ask()
    assert r["status"] == "approval_required" and r["plan_ref"] != ref
    nothing_made(reg)


def test_moved_branch_needs_a_new_plan(reg):
    old = approved()["plan_ref"]
    git(reg.up, "commit", "-q", "--allow-empty", "-m", "second")
    r = ask()
    assert r["status"] == "approval_required" and r["plan"]["commit"] == sha(reg.up) and r["note"] == gateway.REGISTER_CHANGED
    assert gateway.approve_ref(old, via="terminal") == "gone"
    nothing_made(reg)


@pytest.mark.parametrize("approve", [True, False])
def test_changed_profile_needs_a_new_plan(reg, approve):
    old = (approved() if approve else ask())["plan_ref"]
    edit(register_profiles={"box": {**BOX_PROFILE, "check_cmd": "make test"}})
    r = ask()
    assert r["status"] == "approval_required" and r["plan_ref"] != old and r["plan"]["check_cmd"] == "make test"
    nothing_made(reg)


def test_an_approval_does_not_fit_other_arguments(reg):
    approved()
    for kw in ({"name": "other"}, {"ref": "feat/x"}, {"profile": "clone"}):
        assert ask(**kw)["status"] == "approval_required"
    nothing_made(reg)


def test_one_approval_makes_one_workspace(reg):
    approved()
    first = ask()
    again = ask()
    assert first["status"] == again["status"] == "registered" and len(registry.load(gateway.REGISTRY)) == 1
    with pytest.raises(gateway.Refused, match="already registered with another"):
        ask(ref="feat/x")


def test_concurrent_call_is_refused_without_waiting(reg, monkeypatch):
    approved()
    inside, go, got, real = threading.Event(), threading.Event(), [], registry.provision

    def slow(*a, **kw):
        inside.set()
        assert go.wait(10)
        return real(*a, **kw)
    monkeypatch.setattr(registry, "provision", slow)
    t = threading.Thread(target=lambda: got.append(ask()))
    t.start()
    assert inside.wait(10)
    with pytest.raises(gateway.Refused, match="still running"):
        ask()
    go.set()
    t.join(20)
    assert got[0]["status"] == "registered" and ask()["status"] == "registered"


# ---------------------------------------------------------------- dựng

def test_box_workspace_has_the_branch_and_no_remote(reg):
    git(reg.up, "checkout", "-q", "feat/x"), git(reg.up, "commit", "-q", "--allow-empty", "-m", "on feat")
    approved(ref="feat/x")
    ask(ref="feat/x")
    ws = gateway.WS_ROOT / "new"
    assert sha(ws) == sha(reg.up, "feat/x") and (ws / "a.txt").read_text() == "one\n"
    show = subprocess.run(["git", "-C", str(ws), "for-each-ref", "--format=%(refname)"], capture_output=True, text=True)
    assert show.stdout.split() == ["refs/heads/feat/x"] and str(reg.up) not in (ws / ".git/config").read_text()
    assert not list((ws / ".git").glob("hooks/*")) and not (gateway.REGISTRY / "staging").exists()
    assert gateway._config()["new"] == {**BOX_PROFILE, "step_timeout_max": 600}


def test_clone_workspace(reg):
    approved(profile="clone")
    ask(profile="clone")
    src = reg.home / "Documents/chalicelab-managed/new/app"
    h = gateway._host_config("new", gateway._config()["new"])
    assert h["repos"]["app"]["source"] == src and h["max_deliver"] == "pr" and list((gateway.WS_ROOT / "new").iterdir()) == []
    git(reg.up, "commit", "-q", "--allow-empty", "-m", "later")
    assert rundir.fetch(src) == sha(reg.up)         # run `host` bắt đầu từ origin/main lúc đó
    assert registry.load(gateway.REGISTRY)["new"]["commit"] != sha(reg.up)


def checkout(reg, origin="https://github.com/Acme/app.git"):
    path = reg.home / "Documents" / "app"
    subprocess.run(["git", "clone", "-q", str(reg.up), str(path)], check=True, capture_output=True)
    git(path, "remote", "set-url", "origin", origin)
    return path


def test_checkout_workspace_leaves_the_checkout_alone(reg, monkeypatch):
    path, seen = checkout(reg), []
    monkeypatch.setattr(rundir, "branch_head", lambda src, branch, remote, **kw: seen.append((src, branch, remote)) or sha(reg.up))
    before = rundir.source_state(path)
    approved(profile="checkout")
    assert ask(profile="checkout")["status"] == "registered"
    assert set(seen) == {(path, "main", "origin")} and rundir.source_state(path) == before
    assert gateway._config()["new"]["repos"]["app"]["source"] == str(path)
    assert gateway._config()["new"]["max_deliver"] == "branch"


@pytest.mark.parametrize("how, why", [
    ("missing", "needs an existing main checkout"), ("symlink", "needs an existing main checkout"),
    ("worktree", "needs an existing main checkout"), ("other origin", "is not that GitHub repository"),
    ("other host", "is not that GitHub repository"), ("risky", "could run a program")])
def test_checkout_must_be_the_real_matching_one(reg, how, why):
    if how != "missing":
        path = checkout(reg, {"other origin": "https://github.com/evil/app.git",
                              "other host": "https://example.com/acme/app.git"}.get(how, "https://github.com/acme/app.git"))
        if how == "symlink":
            path.rename(reg.home / "real"), path.symlink_to(reg.home / "real")
        elif how == "worktree":
            path.rename(reg.home / "main-one")
            git(reg.home / "main-one", "worktree", "add", "-q", "--detach", str(path))
        elif how == "risky":
            git(path, "config", "core.gitProxy", "/tmp/x")
    with pytest.raises(gateway.Refused, match=why):
        ask(profile="checkout")
    assert not list(gateway.PENDING.glob("*.json"))


@pytest.mark.parametrize("profile", ["clone", "checkout"])
def test_host_works_on_main_only(reg, profile):
    with pytest.raises(gateway.Refused, match="works on main only"):
        ask(profile=profile, ref="feat/x")


def test_host_needs_the_exec_gate(reg, monkeypatch, tmp_path):
    monkeypatch.setattr(gateway, "EXEC_SOCK", tmp_path / "none")
    with pytest.raises(gateway.Refused, match="exec gate is not installed"):
        ask(profile="clone")


def test_unknown_repository_and_branch(reg):
    with pytest.raises(gateway.Refused, match="could not be read on GitHub"):
        ask(repository="acme/none")
    with pytest.raises(gateway.Refused, match="branch does not exist"):
        ask(ref="nope")


@pytest.mark.parametrize("profile", ["box", "clone"])
@pytest.mark.parametrize("stage", ["clone", "rename", "check", "registry"])
def test_failure_at_any_stage_rolls_back(reg, monkeypatch, profile, stage):
    approved(profile=profile)

    def boom(*a, **kw):
        raise OSError("SECRET-PATH")
    with monkeypatch.context() as m:
        if stage == "clone":
            m.setattr(rundir, "_remote_git", lambda *a, **kw: None if "fetch" in a else real(*a, **kw))
        elif stage == "rename":
            m.setattr(registry.os, "rename", boom)
        elif stage == "check":
            m.setattr(registry, "config_of", boom)
        else:
            m.setattr(runs, "_write", boom)
        with pytest.raises(gateway.Refused, match="nothing was registered") as e:
            ask(profile=profile)
    assert "SECRET" not in str(e.value)
    nothing_made(reg)
    assert ask(profile=profile)["status"] == "approval_required"        # lượt duyệt đã tiêu


real = rundir._remote_git


def test_branch_that_moves_during_the_download(reg, monkeypatch):
    approved()

    def moving(path, cmd, *a, **kw):
        if cmd == "fetch":
            git(reg.up, "commit", "-q", "--allow-empty", "-m", "raced")
        return real(path, cmd, *a, **kw)
    monkeypatch.setattr(rundir, "_remote_git", moving)
    with pytest.raises(gateway.Refused, match="branch moved after the plan was approved"):
        ask()
    nothing_made(reg)


@pytest.mark.parametrize("name", registry.PINNED)
def test_repo_that_would_stop_the_box_is_refused(reg, name):
    (reg.up / name).symlink_to("/etc")
    git(reg.up, "add", "."), git(reg.up, "commit", "-qm", "link")
    approved()
    with pytest.raises(gateway.Refused, match="the sandbox could not start"):
        ask()
    nothing_made(reg)


def test_leftover_staging_is_cleared_and_foreign_directory_kept(reg):
    left = gateway.REGISTRY / "staging" / "dead"
    left.mkdir(parents=True)
    approved()
    assert ask()["status"] == "registered" and not left.exists()
    (gateway.WS_ROOT / "mine").mkdir()
    with pytest.raises(gateway.Refused, match="already exists"):
        ask(name="mine")
    assert (gateway.WS_ROOT / "mine").is_dir()


def test_damaged_registry_is_never_overwritten(reg):
    approved()
    ask()
    path = gateway.REGISTRY / registry.FILE
    assert path.stat().st_mode & 0o777 == 0o600
    path.write_text("{broken")
    with pytest.raises(gateway.Refused, match="registry on the server cannot be read"):
        ask(name="two")
    out = gateway.list_workspaces()
    assert "registry_error" in out and {w["name"] for w in out["workspaces"]} == {"demo", "ro"}
    gateway._check_config()             # gateway vẫn khởi động
    assert path.read_text() == "{broken"


# ---------------------------------------------------------------- sẵn sàng

def listed(name="new"):
    return next(w for w in gateway.list_workspaces()["workspaces"] if w["name"] == name)


@pytest.mark.parametrize("profile", ["box", "clone"])
def test_start_is_refused_until_the_box_loaded_the_workspace(reg, monkeypatch, profile):
    approved(profile=profile)
    ask(profile=profile)
    start = lambda: gateway.start_workflow(workspace="new", objective="x", criteria="y")  # noqa: E731
    with pytest.raises(gateway.Refused, match=r"not ready \(restart_required\)"):
        start()
    if profile == "box":
        with pytest.raises(gateway.Refused, match=r"not ready \(restart_required\)"):
            gateway.ask_agent(workspace="new", question="?")
    assert reg.state.calls == [] and listed()["readiness"] == "restart_required"
    seen = []

    def during():
        assert listed()["readiness"] == gateway.get_workspace_status(workspace="new")["readiness"] == "ready"
        reg.state.fake.reply = lambda m, p, kw: (_ for _ in ()).throw(cao.CaoError(418, {}))
        with pytest.raises(gateway.Refused, match="orchestrator error 418"):    # qua được cổng, tới CAO
            start()
        seen.append(True)
    box_up(reg.root, monkeypatch, during)
    assert seen and listed()["readiness"] == "restart_required"         # hộp tắt: không còn gì đã nạp


def test_registration_while_the_box_starts_is_not_ready(reg, monkeypatch):
    approved()
    states = []
    box_up(reg.root, monkeypatch, lambda: states.append(listed()["readiness"]), building=lambda: ask() and None)
    assert states == ["restart_required"]


def test_box_reads_the_registry_and_the_operator_wins(reg, monkeypatch):
    approved(profile="clone")
    ask(profile="clone")
    entry = registry.load(gateway.REGISTRY)["new"]
    mod = load_box(reg.root, monkeypatch)
    assert mod.host_workspaces() == ["new"] and mod.managed_ids() == [entry["id"]]
    edit(workspaces={"new": {"mode": "box"}})
    assert mod.host_workspaces() == [] and mod.managed_ids() == []
    (gateway.REGISTRY / registry.FILE).write_text("[1")
    assert mod.managed() == {} and mod.host_workspaces() == []


def test_a_broken_managed_entry_is_unavailable_not_fatal(reg):
    approved(profile="clone")
    ask(profile="clone")
    shutil.rmtree(registry.managed_root() / "new")
    gateway._check_config()
    assert listed()["readiness"] == gateway.get_workspace_status(workspace="new")["readiness"] == "unavailable"
    with pytest.raises(gateway.Refused, match=r"not ready \(unavailable\)"):
        gateway.start_workflow(workspace="new", objective="x", criteria="y")


def test_list_and_status_say_what_was_approved(reg):
    approved()
    ask()
    w = listed()
    assert (w["managed"], w["repository"], w["ref"], w["commit"], w["profile"]) == (True, "acme/app", "main", sha(reg.up), "box")
    out = gateway.list_workspaces()
    assert out["register_profiles"]["clone"] == {"mode": "host", "source": "clone", "write": True, "max_deliver": "pr"}
    assert "pytest" not in json.dumps(out) and "managed" not in listed("demo")
    with pytest.raises(gateway.Refused, match="unknown workspace"):
        gateway.get_workspace_status(workspace="nope")
    assert [r["tool"] for r in audit()].count("register_workspace") == 2
