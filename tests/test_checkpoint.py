"""Checkpoint bền vững của một chuỗi bước: sổ JSON, luật chuyển trạng thái, vân tay worktree và HANDOFF.md.

Mọi thứ ở đây là tệp tạm dưới tmp_path và repo git tạm; bằng chứng tiến trình đã dừng là fixture (`evidence`): thư viện
chỉ kiểm hình dạng và việc nó gắn đúng attempt, không kiểm tiến trình thật."""
import ast
import json
import os
import shutil
import socket
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_bridge import checkpoint as cp

H = cp.digest
PLAN = H(b"approved plan")
STEPS = [{"id": "look", "kind": "read"}, {"id": "build", "kind": "write"}, {"id": "verify", "kind": "read"}]
CLAUDE = {"role": "executor", "provider": "claude", "provider_version": "2.1.0", "model": "claude-opus-5-6",
          "effort": "high"}
CODEX = {"role": "executor", "provider": "codex", "provider_version": "0.99.0", "model": "gpt-5.4", "effort": "xhigh"}


def git(cwd, *args) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL).stdout.strip()


def make_repo(path: Path) -> Path:
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    (path / "src").mkdir()
    (path / "README.md").write_text("hello\n")
    (path / "src/app.py").write_text("print(1)\n")
    (path / "src/old.py").write_text("old\n")
    (path / ".gitignore").write_text("*.log\ncache/\n")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "base")
    return path


@pytest.fixture(autouse=True)
def _fixed_umask():
    old = os.umask(0o022)                         # quyền của tệp là một phần vân tay: không theo umask của máy
    yield
    os.umask(old)


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.invalid\n[commit]\n\tgpgsign = false\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    return SimpleNamespace(tmp=tmp_path, root=root, repo=make_repo(tmp_path / "work"), dir=root / "c1",
                           ledger=root / "c1" / "ledger.json", handoff=root / "c1" / "HANDOFF.md")


def create(e, **over):
    args = {"plan_digest": PLAN, "scope": "Add the parser", "steps": STEPS, "repos": {"work": str(e.repo)}} | over
    return cp.create(e.root, "c1", **args)


def begin(e, step, attempt, *, run="run-1", who=CLAUDE, **over):
    now = cp.load(e.root, "c1")
    args = {"step": step, "attempt_id": attempt, "run_id": run, "input_hash": H(b"in"), "plan_digest": PLAN,
            "expect": (now.seq, now.generation), **who} | over
    return cp.begin(e.root, "c1", **args)


def evidence(attempt, run="run-1", proof=b"process group gone"):
    return {"attempt_id": attempt, "run_id": run, "source": "fixture", "digest": H(proof)}


def interrupt(e, attempt, *, run="run-1", **over):
    now = cp.load(e.root, "c1")
    args = {"attempt_id": attempt, "expect": (now.seq, now.generation), "evidence": evidence(attempt, run)} | over
    return cp.interrupt(e.root, "c1", **args)


def approval(e, attempt, **over):
    last = cp.load(e.root, "c1").doc["attempts"][-1]
    return {"approval_id": "ok-1", "attempt_id": attempt, "plan_digest": PLAN,
            "partial_digest": last["partial"]["digest"]} | over


def refused(code, fn, *args, **kw):
    with pytest.raises(cp.CheckpointError) as err:
        fn(*args, **kw)
    assert err.value.code == code, err.value
    return err.value


def to_build(e):
    """Chuỗi mới, bước đọc `look` đã xong, bước ghi `build` đang chạy (attempt a2)."""
    create(e)
    cp.complete(e.root, "c1", begin(e, "look", "a1").owner, H(b"look out"))
    return begin(e, "build", "a2").owner


def make_dirty(repo):
    """Một worktree dở có mọi loại thay đổi: staged, unstaged, mới, xoá, symlink, quyền."""
    (repo / "README.md").write_bytes(b"staged\n")
    git(repo, "add", "README.md")
    (repo / "README.md").write_bytes(b"staged\nthen unstaged\x00\xff\n")
    (repo / "new.bin").write_bytes(bytes(range(256)))
    (repo / "src/old.py").unlink()
    (repo / "link").symlink_to("/etc/hostname")
    (repo / "src/app.py").chmod(0o755)


def tree(path: Path) -> dict:
    """Mọi thứ dưới `path`, cả .git: byte, đích symlink, quyền."""
    out = {}
    for p in sorted(path.rglob("*")):
        st = p.lstat()
        body = os.readlink(p) if p.is_symlink() else p.read_bytes() if p.is_file() else None
        out[str(p.relative_to(path))] = (st.st_mode, body)
    return out


# --- 1: sổ, khoá, từ chối khi hỏng ---------------------------------------------------------------------------------

def test_create_records_the_plan_the_steps_and_the_baseline(env):
    c = create(env)
    doc = json.loads(env.ledger.read_bytes())
    assert doc["version"] == 1 and doc["chain"] == "c1" and doc["plan_digest"] == PLAN and doc["steps"] == STEPS
    assert (doc["seq"], doc["generation"], doc["attempts"]) == (1, 1, [])
    assert doc["baseline"]["repos"]["work"]["head"] == git(env.repo, "rev-parse", "HEAD")
    assert c.doc == doc and c.ledger_hash == H(env.ledger.read_bytes()) and c.handoff_fresh
    assert env.ledger.stat().st_mode & 0o777 == 0o600 and env.dir.stat().st_mode & 0o777 == 0o700


def test_create_never_replaces_a_chain(env):
    create(env)
    before = env.ledger.read_bytes()
    refused("exists", create, env)
    refused("exists", create, env, plan_digest=H(b"other plan"))
    assert env.ledger.read_bytes() == before


@pytest.mark.parametrize("over", [
    {"plan_digest": "sha256:short"}, {"plan_digest": None}, {"steps": []}, {"steps": [{"id": "x", "kind": "delete"}]},
    {"steps": [STEPS[0], STEPS[0]]}, {"steps": [{"id": "../x", "kind": "read"}]}, {"repos": {}},
    {"repos": {"work": "relative"}}, {"repos": {"../w": "/tmp"}}, {"repos": {"work": "/tmp/../tmp"}}, {"scope": ""},
    {"scope": "x" * 40_000}, {"scope": None}])
def test_create_refuses_bad_input_and_writes_nothing(env, over):
    refused("invalid", create, env, **over)
    assert not env.ledger.exists()


@pytest.mark.parametrize("chain", ["../c1", "a/b", ".", "..", "", ".hidden", "/abs", "c1\n", "x" * 200, None])
def test_a_chain_name_cannot_leave_the_root(env, chain):
    refused("invalid", cp.create, env.root, chain, plan_digest=PLAN, scope="s", steps=STEPS,
            repos={"work": str(env.repo)})
    refused("invalid", cp.load, env.root, chain)
    assert list(env.root.iterdir()) == []


def _set(*path, value):
    def edit(doc):
        for key in path[:-1]:
            doc = doc[key]
        doc[path[-1]] = value
    return edit


BAD_LEDGERS = {
    "empty": lambda raw: b"",
    "truncated": lambda raw: raw[:-20],
    "not json": lambda raw: b"\xff\xfe{",
    "a list": lambda raw: b"[]\n",
    "duplicate key": lambda raw: raw.replace(b'"chain": "c1"', b'"chain": "c0",\n "chain": "c1"'),
    "deep nesting": lambda raw: b"[" * 200_000,
}
BAD_DOCS = {
    "extra key": _set("extra", value=1),
    "other chain": _set("chain", value="c2"),
    "bool as number": _set("generation", value=True),
    "seq does not match the attempts": _set("seq", value=99),
    "generation does not match": _set("generation", value=7),
    "plan digest is not a digest": _set("plan_digest", value="x"),
    "step order broken": _set("attempts", 0, "step", value="verify"),
    "unknown status": _set("attempts", 0, "status", value="done"),
    "completed without output": _set("attempts", 0, "output_hash", value=None),
    "snapshot digest does not match": _set("attempts", 0, "after", "digest", value=H(b"x")),
    "repo missing from a snapshot": _set("baseline", "repos", value={}),
    "attempt id used twice": _set("attempts", 1, "attempt_id", value="a1"),
}


def _corrupt(env, name):
    raw = env.ledger.read_bytes()
    if name in BAD_LEDGERS:
        bad = BAD_LEDGERS[name](raw)
    else:
        doc = json.loads(raw)
        BAD_DOCS[name](doc)
        bad = cp._dump(doc)
    assert bad != raw
    env.ledger.write_bytes(bad)
    return bad


@pytest.mark.parametrize("name", [*BAD_LEDGERS, *BAD_DOCS])
def test_a_malformed_ledger_is_refused_and_never_overwritten(env, name):
    owner = to_build(env)
    bad = _corrupt(env, name)
    handoff = env.handoff.read_bytes()
    for call in (lambda: cp.load(env.root, "c1"), lambda: cp.regenerate(env.root, "c1"),
                 lambda: cp.complete(env.root, "c1", owner, H(b"o")),
                 lambda: cp.interrupt(env.root, "c1", attempt_id="a2", expect=(4, 1), evidence=evidence("a2")),
                 lambda: cp.begin(env.root, "c1", step="build", attempt_id="a3", run_id="r", input_hash=H(b"i"),
                                  plan_digest=PLAN, expect=(4, 1), **CODEX)):
        refused("malformed", call)
    refused("exists", create, env)
    assert env.ledger.read_bytes() == bad and env.handoff.read_bytes() == handoff


@pytest.mark.parametrize("version", [0, 2, "1", None, True, 1.0])
def test_an_unknown_version_is_refused_and_never_overwritten(env, version):
    owner = to_build(env)
    doc = json.loads(env.ledger.read_bytes()) | {"version": version}
    env.ledger.write_bytes(cp._dump(doc))
    before = env.ledger.read_bytes()
    refused("unknown_version", cp.load, env.root, "c1")
    refused("unknown_version", cp.complete, env.root, "c1", owner, H(b"o"))
    assert env.ledger.read_bytes() == before


def test_an_oversized_ledger_is_refused_on_read_and_on_write(env, monkeypatch):
    owner = to_build(env)
    before = env.ledger.read_bytes()
    monkeypatch.setattr(cp, "LEDGER_MAX", len(before) + 10)
    refused("too_large", cp.complete, env.root, "c1", owner, H(b"o"))      # bản mới dài hơn trần: giữ bản cũ
    assert env.ledger.read_bytes() == before and cp.load(env.root, "c1").seq == 4
    monkeypatch.setattr(cp, "LEDGER_MAX", len(before) - 1)
    refused("too_large", cp.load, env.root, "c1")
    refused("too_large", cp.complete, env.root, "c1", owner, H(b"o"))
    assert env.ledger.read_bytes() == before


@pytest.mark.parametrize("name", ["ledger.json", ".lock"])
@pytest.mark.parametrize("how", ["symlink", "hardlink", "fifo", "directory"])
def test_a_ledger_or_lock_that_is_not_a_plain_file_is_refused(env, name, how):
    owner = to_build(env)
    target, real = env.dir / name, env.tmp / "real"
    shutil.move(target, real)
    if how == "symlink":
        target.symlink_to(real)
    elif how == "hardlink":
        os.link(real, target)
    elif how == "fifo":
        os.mkfifo(target)
    else:
        target.mkdir()
    before = real.read_bytes()
    refused("unsafe_path", cp.complete, env.root, "c1", owner, H(b"o"))
    if name == "ledger.json":
        refused("unsafe_path", cp.load, env.root, "c1")
    assert real.read_bytes() == before


def test_a_symlink_anywhere_in_the_root_is_refused(env):
    create(env)
    (env.tmp / "alias").symlink_to(env.root)
    refused("unsafe_path", cp.load, env.tmp / "alias", "c1")
    (env.tmp / "up").symlink_to(env.tmp)
    refused("unsafe_path", cp.load, env.tmp / "up" / "state", "c1")
    (env.root / "c2").symlink_to(env.dir)
    refused("unsafe_path", cp.load, env.root, "c2")


def test_the_root_must_be_absolute_private_and_outside_any_checkout(env):
    args = {"plan_digest": PLAN, "scope": "s", "steps": STEPS, "repos": {"work": str(env.repo)}}
    refused("unsafe_path", cp.create, "state", "c1", **args)
    refused("unsafe_path", cp.create, env.root / ".." / "state", "c1", **args)
    refused("unsafe_path", cp.create, env.tmp / "missing", "c1", **args)
    for inside in (env.repo / "state", env.repo / ".git" / "state"):
        inside.mkdir(mode=0o700)
        refused("unsafe_path", cp.create, inside, "c1", **args)
        assert list(inside.iterdir()) == []
    refused("unsafe_path", cp.create, env.tmp, "work", **args)              # thư mục chuỗi trùng chính checkout
    env.root.chmod(0o770)
    refused("unsafe_path", cp.create, env.root, "c1", **args)


def test_a_missing_chain_is_reported_and_not_created(env):
    refused("missing", cp.load, env.root, "c1")
    refused("missing", cp.interrupt, env.root, "c1", attempt_id="a1", expect=(1, 1), evidence=evidence("a1"))
    assert list(env.root.iterdir()) == []


def test_the_module_uses_only_the_standard_library_and_only_the_advice_turn_uses_it():
    src = Path(cp.__file__).parent
    mods = {n.module if isinstance(n, ast.ImportFrom) else a.name for n in ast.walk(ast.parse(
        Path(cp.__file__).read_text())) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    import sys
    assert {m.split(".")[0] for m in mods} - set(sys.stdlib_module_names) == {"agent_bridge"}
    deploy = src.parent.parent / "deploy"
    users = [p for p in [*src.glob("*.py"), *deploy.rglob("*.py")]
             if "agent_bridge.checkpoint" in p.read_text() or "import checkpoint" in p.read_text()]
    # advisory.py là người gọi duy nhất của luồng thật (AB-QA2A); hostexec.py chỉ nhập lớp lỗi; admission.py
    # (AB-PAR-1), delivery_ledger.py (AB-PAR-2E) và review_evidence.py (AB-PAR-2F) chỉ mượn phép để tệp an toàn, băm và kiểm
    # hình dạng: xem test ngay dưới
    assert sorted(p.name for p in users) == ["admission.py", "advisory.py", "delivery_ledger.py", "hostexec.py",
                                             "question_router.py", "review_evidence.py"]
    assert [x for x in (src / "hostexec.py").read_text().splitlines() if "agent_bridge.checkpoint" in x] == [
        "from agent_bridge.checkpoint import CheckpointError"]


# Những tên admission.py được dùng. Không có gì của vòng đời checkpoint (create, load, begin, complete, interrupt,
# Owner, _save...): sổ giữ chỗ có tệp và khoá riêng, nó không bao giờ đọc, tiếp tục hay ghi một chuỗi checkpoint.
# `_chain_dir` và `_replace` là phép mở-khoá thư mục và thay tệp nguyên tử dùng chung, nên còn cấm nêu tên tệp của sổ.
ADMISSION_MAY_USE = {"CheckpointError", "digest", "_chain_dir", "_dump", "_exists", "_hash", "_HEX40", "_is_path",
                     "_label", "_LOCK", "_maybe", "_name", "_open", "_plain", "_replace", "_shape", "_text"}


def forbidden_checkpoint_use(source: str) -> list[str]:
    """Chỗ vượt hợp đồng: chỉ một dạng import, `cp` chỉ đứng trước dấu chấm, chỉ các tên đã soát."""
    tree, bad = ast.parse(source), []
    dotted = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and "checkpoint" in f"{n.module}.{[a.name for a in n.names]}":
            if (n.level, n.module, [(a.name, a.asname) for a in n.names]) != (0, "agent_bridge", [("checkpoint", "cp")]):
                bad.append("import")
        elif isinstance(n, ast.Import) and any(a.name.startswith("agent_bridge") for a in n.names):
            bad.append("import")
        elif isinstance(n, ast.Name) and n.id == "cp" and id(n) not in dotted:
            bad.append("bare cp")
        elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "cp":
            if n.attr not in ADMISSION_MAY_USE:
                bad.append(n.attr)
        elif isinstance(n, ast.Constant) and n.value in ("ledger.json", "HANDOFF.md"):
            bad.append(n.value)
    return bad


@pytest.mark.parametrize("module", ["admission.py", "delivery_ledger.py", "review_evidence.py"])
def test_the_ledgers_borrow_only_the_audited_checkpoint_helpers(module):
    assert forbidden_checkpoint_use((Path(cp.__file__).parent / module).read_text()) == []


@pytest.mark.parametrize("code", [
    "cp.create(r, c)", "cp.load(r, c)", "cp.begin(r, c)", "cp.complete(r, c, o, h)", "cp.interrupt(r, c)",
    "cp.Owner", "cp._save(fd, doc)", "cp._LEDGER", "getattr(cp, 'begin')(r, c)", "x = cp", "f(cp)",
    "from agent_bridge.checkpoint import begin", "from agent_bridge import checkpoint", "import agent_bridge.checkpoint",
    "from .checkpoint import begin", "cp._replace(fd, 'ledger.json', raw)"])
def test_the_admission_guard_catches_lifecycle_and_ownership_use(code):
    assert forbidden_checkpoint_use("from agent_bridge import checkpoint as cp\n" + code)


# --- 2: begin / complete / takeover --------------------------------------------------------------------------------

def test_begin_is_on_disk_before_any_work_with_who_what_and_the_before_state(env):
    create(env)
    c = begin(env, "look", "a1")
    att = json.loads(env.ledger.read_bytes())["attempts"][0]
    assert {k: att[k] for k in CLAUDE} == CLAUDE
    assert (att["attempt_id"], att["run_id"], att["status"], att["input_hash"]) == ("a1", "run-1", "started", H(b"in"))
    assert att["before"] == c.doc["baseline"] and att["after"] is None and att["partial"] is None
    assert (c.seq, c.generation) == (2, 1) and (c.owner.attempt_id, c.owner.seq, c.owner.generation) == ("a1", 2, 1)


def test_only_one_attempt_is_active(env):
    create(env)
    begin(env, "look", "a1")
    before = env.ledger.read_bytes()
    refused("attempt_active", begin, env, "look", "a2", run="run-2", who=CODEX)
    assert env.ledger.read_bytes() == before


def test_begin_refuses_a_stale_view_another_plan_a_wrong_order_and_reused_ids(env):
    create(env)
    refused("stale", begin, env, "look", "a1", expect=(2, 1))
    refused("stale", begin, env, "look", "a1", expect=(1, 2))
    refused("invalid", begin, env, "look", "a1", expect=None)
    refused("plan_changed", begin, env, "look", "a1", plan_digest=H(b"another plan"))
    refused("out_of_order", begin, env, "build", "a1")
    refused("unknown_step", begin, env, "deploy", "a1")
    assert cp.load(env.root, "c1").seq == 1
    cp.complete(env.root, "c1", begin(env, "look", "a1").owner, H(b"o"))
    refused("attempt_reused", begin, env, "build", "a1")


@pytest.mark.parametrize("over", [
    {"attempt_id": "../a"}, {"run_id": ""}, {"role": None}, {"provider": "a b"}, {"model": "x\ny"},
    {"effort": 3}, {"input_hash": "nope"}, {"model": "sk-ant-" + "a" * 30}, {"run_id": "ghp_" + "a" * 36}])
def test_begin_refuses_bad_or_secret_looking_identifiers(env, over):
    create(env)
    before = env.ledger.read_bytes()
    refused("invalid", begin, env, "look", over.pop("attempt_id", "a1"), **over)
    assert env.ledger.read_bytes() == before


def test_an_exact_duplicate_complete_changes_nothing_even_later(env):
    owner = to_build(env)
    (env.repo / "made.py").write_text("x\n")
    first = cp.complete(env.root, "c1", owner, H(b"out"))
    before = env.ledger.read_bytes()
    assert cp.complete(env.root, "c1", owner, H(b"out")).doc == first.doc
    begin(env, "verify", "a3")
    interrupt(env, "a3")                                                      # generation đã tăng
    later = env.ledger.read_bytes()
    assert cp.complete(env.root, "c1", owner, H(b"out")).seq == first.seq + 2
    assert env.ledger.read_bytes() == later != before
    refused("output_conflict", cp.complete, env.root, "c1", owner, H(b"different"))
    assert env.ledger.read_bytes() == later


def test_a_completed_write_is_never_replayed_by_any_run_provider_or_model(env):
    cp.complete(env.root, "c1", to_build(env), H(b"out"))
    before = env.ledger.read_bytes()
    others = [CLAUDE, CODEX, CLAUDE | {"model": "claude-sonnet-5-6"}, CLAUDE | {"effort": "low"},
              CLAUDE | {"provider_version": "3.0.0"}, CODEX | {"role": "reviewer"}]
    for n, who in enumerate(others):
        refused("step_completed", begin, env, "build", f"b{n}", run=f"run-{n}", who=who, input_hash=H(b"%d" % n))
    assert env.ledger.read_bytes() == before
    begin(env, "verify", "a3", run="run-9", who=CODEX)
    refused("step_completed", begin, env, "build", "b9")
    interrupt(env, "a3", run="run-9")
    refused("step_completed", begin, env, "build", "b10", who=CODEX)
    assert begin(env, "verify", "a4", who=CLAUDE).owner.generation == 2       # bước sau đổi agent được


def test_takeover_fences_the_old_owner(env):
    old = to_build(env)
    (env.repo / "half.py").write_text("half\n")
    now = cp.load(env.root, "c1")
    refused("stale", interrupt, env, "a2", expect=(now.seq - 1, now.generation))
    refused("stale", interrupt, env, "a2", expect=(now.seq, now.generation + 1))
    c = interrupt(env, "a2")
    assert (c.seq, c.generation) == (now.seq + 1, now.generation + 1)
    before = env.ledger.read_bytes()
    refused("stale", cp.complete, env.root, "c1", old, H(b"late"))
    new = begin(env, "build", "a3", run="run-2", who=CODEX, approval=approval(env, "a2")).owner
    refused("stale", cp.complete, env.root, "c1", old, H(b"late"))
    for forged in (cp.Owner("a3", old.seq, old.generation), cp.Owner("a3", new.seq, old.generation),
                   cp.Owner("a2", new.seq, new.generation), cp.Owner("nobody", 1, 1)):
        refused("stale", cp.complete, env.root, "c1", forged, H(b"late"))
    assert env.ledger.read_bytes() != before
    assert cp.complete(env.root, "c1", new, H(b"done")).doc["attempts"][-1]["status"] == "completed"


@pytest.mark.parametrize("bad", [
    None, {}, {"attempt_id": "a2"}, evidence("a1"), evidence("a2", run="run-other"), evidence("a2") | {"digest": "x"},
    evidence("a2") | {"source": "two words"}, evidence("a2") | {"note": "extra"}])
def test_takeover_needs_evidence_bound_to_that_attempt(env, bad):
    to_build(env)
    before = env.ledger.read_bytes()
    refused("bad_evidence", interrupt, env, "a2", evidence=bad)
    assert env.ledger.read_bytes() == before


def test_only_the_last_unfinished_attempt_can_be_interrupted(env):
    owner = to_build(env)
    refused("not_active", interrupt, env, "a1")
    refused("not_active", interrupt, env, "nobody")
    cp.complete(env.root, "c1", owner, H(b"o"))
    refused("not_active", interrupt, env, "a2")


def _race(jobs):
    """Mỗi job chạy trong một tiến trình riêng, thả cùng lúc; trả mã thoát (0: được, 1: bị từ chối, khác: hỏng)."""
    r, w = os.pipe()
    pids = []
    for job in jobs:
        pid = os.fork()
        if pid == 0:
            code = 70
            try:
                os.close(w)
                os.read(r, 1)                                                 # chờ tới khi cha đóng đầu ghi
                job()
                code = 0
            except cp.CheckpointError as e:
                code = 1 if e.code in ("stale", "attempt_active", "exists") else 71
            finally:
                os._exit(code)
        pids.append(pid)
    os.close(r)
    os.close(w)
    return [os.waitstatus_to_exitcode(os.waitpid(p, 0)[1]) for p in pids]


def test_competing_processes_get_exactly_one_begin_and_one_takeover(env):
    assert sorted(_race([lambda: create(env)] * 6)) == [0] + [1] * 5
    jobs = [lambda n=n: begin(env, "look", f"a{n}", expect=(1, 1), who=CODEX if n % 2 else CLAUDE) for n in range(8)]
    assert sorted(_race(jobs)) == [0] + [1] * 7
    c = cp.load(env.root, "c1")
    assert c.seq == 2 and len(c.doc["attempts"]) == 1
    name = c.doc["attempts"][0]["attempt_id"]
    assert sorted(_race([lambda: interrupt(env, name, expect=(2, 1))] * 6)) == [0] + [1] * 5
    assert cp.load(env.root, "c1").generation == 2


def test_concurrent_duplicate_completes_all_succeed_and_record_one(env):
    owner = to_build(env)
    assert _race([lambda: cp.complete(env.root, "c1", owner, H(b"out"))] * 6) == [0] * 6
    c = cp.load(env.root, "c1")
    assert c.seq == 5 and c.doc["attempts"][-1]["status"] == "completed"


def test_complete_and_takeover_racing_leave_one_consistent_outcome(env):
    owner = to_build(env)
    took = lambda: cp.interrupt(env.root, "c1", attempt_id="a2", expect=(4, 1), evidence=evidence("a2"))
    codes = _race([lambda: cp.complete(env.root, "c1", owner, H(b"out")), took])
    status = cp.load(env.root, "c1").doc["attempts"][-1]["status"]
    assert (codes, status) in (([0, 1], "completed"), ([1, 0], "interrupted"))


# --- 3: vân tay worktree -------------------------------------------------------------------------------------------

def known(repo):
    fp = cp.fingerprint(repo)
    assert fp["state"] == "known", fp
    return fp


def test_the_fingerprint_is_deterministic_and_reads_only(env):
    make_dirty(env.repo)
    before = tree(env.repo)
    a = known(env.repo)
    os.utime(env.repo / "README.md", ns=(1, 1))                              # mtime không phải nội dung
    assert known(env.repo) == a
    assert tree(env.repo) == before
    assert a["head"] == git(env.repo, "rev-parse", "HEAD")
    assert a["dirty"] == 5                       # README.md, new.bin, src/old.py, link, src/app.py


def _commit(r):
    git(r, "commit", "-q", "--allow-empty", "-m", "more")


def _swap_dir(r):
    shutil.rmtree(r / "src")
    (r / "src").symlink_to("/usr")


CHANGES = {
    "new commit": _commit,
    "other branch, same commit": lambda r: git(r, "checkout", "-q", "-b", "side"),
    "detached head": lambda r: git(r, "checkout", "-q", "--detach"),
    "staged": lambda r: ((r / "README.md").write_text("v2\n"), git(r, "add", "README.md")),
    "unstaged": lambda r: (r / "README.md").write_text("v2\n"),
    "staged then reverted in the worktree": lambda r: (
        (r / "README.md").write_text("v2\n"), git(r, "add", "README.md"), (r / "README.md").write_text("hello\n")),
    "untracked": lambda r: (r / "n").write_text(""),
    "untracked in a new directory": lambda r: ((r / "d").mkdir(), (r / "d/n").write_text("")),
    "empty directory": lambda r: (r / "d").mkdir(),
    "intent to add": lambda r: ((r / "n").write_text(""), git(r, "add", "-N", "n")),
    "the same empty file, staged": lambda r: ((r / "n").write_text(""), git(r, "add", "n")),
    "assume-unchanged flag alone": lambda r: git(r, "update-index", "--assume-unchanged", "README.md"),
    "deleted": lambda r: (r / "src/old.py").unlink(),
    "removed from the index only": lambda r: git(r, "rm", "-q", "--cached", "src/old.py"),
    "symlink": lambda r: (r / "l").symlink_to("README.md"),
    "symlink to another target": lambda r: (r / "l").symlink_to("/etc/passwd"),
    "tracked directory replaced by a symlink": _swap_dir,
    "executable bit": lambda r: (r / "README.md").chmod(0o755),
    "group write": lambda r: (r / "README.md").chmod(0o664),
    "directory permission": lambda r: (r / "src").chmod(0o700),
    "assume-unchanged edit": lambda r: (git(r, "update-index", "--assume-unchanged", "README.md"),
                                        (r / "README.md").write_text("hidden\n")),
    "skip-worktree edit": lambda r: (git(r, "update-index", "--skip-worktree", "README.md"),
                                     (r / "README.md").write_text("hidden\n")),
    "name that is not UTF-8": lambda r: open(os.fsencode(r) + b"/\xff\n", "wb").close(),
    "tracked file under an ignored directory": lambda r: (
        (r / "cache").mkdir(), (r / "cache/kept").write_text("1"), git(r, "add", "-f", "cache/kept")),
}


def test_every_kind_of_change_gives_its_own_fingerprint(env):
    seen = {known(env.repo)["digest"]: "clean"}
    for n, (name, change) in enumerate(CHANGES.items()):
        # bản sao đặt cùng đường dẫn: digest gồm cả nơi git để dữ liệu của worktree
        saved = env.tmp / f"saved-{n}"
        shutil.copytree(env.repo, saved, symlinks=True)
        change(env.repo)
        digest = known(env.repo)["digest"]
        assert digest not in seen, (name, seen.get(digest))
        seen[digest] = name
        shutil.rmtree(env.repo)
        saved.rename(env.repo)
    assert seen.get(known(env.repo)["digest"]) == "clean"


def test_a_second_edit_of_an_already_dirty_file_changes_the_fingerprint(env):
    make_dirty(env.repo)
    a = known(env.repo)
    (env.repo / "new.bin").write_bytes(bytes(range(255)) + b"\0")
    b = known(env.repo)
    assert a["digest"] != b["digest"] and a["dirty"] == b["dirty"]


def test_ignored_files_are_outside_the_fingerprint(env):
    a = known(env.repo)
    (env.repo / "x.log").write_text("1")
    (env.repo / "cache").mkdir()
    (env.repo / "cache/deep").write_text("1")
    os.mkfifo(env.repo / "cache/pipe")
    assert known(env.repo) == a


def test_links_are_never_followed(env):
    outside = env.tmp / "outside"
    outside.mkdir()
    (outside / "f").write_text("1")
    (env.repo / "l").symlink_to(outside)
    a = known(env.repo)
    (outside / "f").write_text("2")
    (outside / "g").write_text("3")
    assert known(env.repo) == a


def test_no_filter_hook_or_monitor_of_the_repo_runs(env):
    mark = env.tmp / "ran"
    git(env.repo, "config", "filter.x.clean", f"touch {mark}; cat")
    git(env.repo, "config", "filter.x.process", f"touch {mark}")
    git(env.repo, "config", "diff.x.textconv", f"touch {mark}; cat")
    git(env.repo, "config", "diff.external", f"touch {mark}")
    git(env.repo, "config", "core.fsmonitor", f"touch {mark}")
    (env.repo / ".gitattributes").write_text("* filter=x diff=x\n")
    (env.repo / "README.md").write_text("changed\n")
    known(env.repo)
    assert not mark.exists()


def _nested(r):
    make_repo(r / "inner")


def _submodule(r):
    git(r, "update-index", "--add", "--cacheinfo", "160000," + "1" * 40 + ",sub")


def _socket(r):
    s = socket.socket(socket.AF_UNIX)
    cwd = os.getcwd()
    os.chdir(r)                                   # tên socket có trần 108 byte
    try:
        s.bind("s")
    finally:
        os.chdir(cwd)
        s.close()


UNKNOWN = {
    "unreadable file": (lambda r: (r / "README.md").chmod(0), "unreadable"),
    "unreadable untracked file": (lambda r: ((r / "n").write_text("x"), (r / "n").chmod(0)), "unreadable"),
    "unreadable directory": (lambda r: ((r / "d").mkdir(), (r / "d/n").write_text("x"), (r / "d").chmod(0)),
                             "unreadable"),
    "fifo": (lambda r: os.mkfifo(r / "p"), "special_file"),
    "socket": (_socket, "special_file"),
    "nested repository": (_nested, "nested_repository"),
    "submodule": (_submodule, "submodule"),
    "index lock left behind": (lambda r: (r / ".git/index.lock").write_text(""), "locked"),
    "merge in progress": (lambda r: (r / ".git/MERGE_HEAD").write_text("1" * 40 + "\n"), "operation_in_progress"),
    "rebase in progress": (lambda r: (r / ".git/rebase-merge").mkdir(), "operation_in_progress"),
    "corrupt index": (lambda r: (r / ".git/index").write_bytes(b"junk"), "git_failed"),
    "no commit": (lambda r: git(r, "update-ref", "-d", "HEAD"), "git_failed"),
    "worktree set elsewhere": (lambda r: git(r, "config", "core.worktree", "/tmp"), "not_a_worktree_root"),
    "gone": (lambda r: shutil.rmtree(r), "git_failed"),
}


@pytest.mark.parametrize("name", UNKNOWN)
def test_what_cannot_be_read_or_represented_is_unknown(env, name):
    change, reason = UNKNOWN[name]
    change(env.repo)
    try:
        assert cp.fingerprint(env.repo) == {"state": "unknown", "reason": reason}
    finally:
        for p in ("d", "n", "README.md"):
            if (env.repo / p).exists():
                (env.repo / p).chmod(0o700)


def test_a_subdirectory_or_a_symlinked_worktree_path_is_unknown(env):
    (env.tmp / "alias").symlink_to(env.repo)
    assert cp.fingerprint(env.repo / "src")["reason"] == "not_a_worktree_root"
    assert cp.fingerprint(env.tmp / "alias")["state"] == "unknown"


def test_caps_and_a_tree_that_keeps_changing_are_unknown(env, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(cp, "ENTRIES_MAX", 3)
        assert cp.fingerprint(env.repo)["reason"] == "too_large"
    with monkeypatch.context() as m:
        m.setattr(cp, "BYTES_MAX", 10)
        assert cp.fingerprint(env.repo)["reason"] == "too_large"
    with monkeypatch.context() as m:
        m.setattr(cp, "DEPTH_MAX", 0)
        assert cp.fingerprint(env.repo)["reason"] == "too_large"
    real, n = cp._capture, iter(range(100))

    def busy(path):
        (env.repo / "busy").write_text(str(next(n)))
        return real(path)
    monkeypatch.setattr(cp, "_capture", busy)
    assert cp.fingerprint(env.repo)["reason"] == "changed_while_reading"


# Quyền của chính thư mục gốc worktree cũng là một phần vân tay. chmod chỉ đụng repo dưới tmp_path.

def test_the_mode_of_the_worktree_root_is_part_of_the_fingerprint(env):
    env.repo.chmod(0o755)
    before = cp.fingerprint(env.repo)
    env.repo.chmod(0o555)
    try:
        after = cp.fingerprint(env.repo)
        assert after != before and cp.fingerprint(env.repo) == after
    finally:
        env.repo.chmod(0o755)
    assert cp.fingerprint(env.repo) == before


def test_a_changed_root_mode_blocks_the_first_step_until_it_is_restored(env):
    env.repo.chmod(0o755)
    create(env)
    ledger = env.ledger.read_bytes()
    env.repo.chmod(0o555)
    try:
        refused("tree_changed", begin, env, "look", "a1")
        assert env.ledger.read_bytes() == ledger
    finally:
        env.repo.chmod(0o755)
    begin(env, "look", "a1")


def test_a_changed_root_mode_blocks_resume_until_it_is_restored(env):
    env.repo.chmod(0o755)
    to_build(env)
    (env.repo / "README.md").write_text("half\n")
    interrupt(env, "a2")
    used = approval(env, "a2")
    ledger = env.ledger.read_bytes()
    env.repo.chmod(0o555)
    try:
        refused("tree_changed", begin, env, "build", "a3", approval=used)
        assert env.ledger.read_bytes() == ledger
    finally:
        env.repo.chmod(0o755)
    begin(env, "build", "a3", approval=used)


def test_a_root_whose_mode_cannot_be_read_or_keeps_changing_is_unknown(env, monkeypatch):
    fstat = os.fstat

    def no_directory(fd):                          # chỉ thư mục gốc được fstat; các fstat khác là trên tệp
        st = fstat(fd)
        if stat.S_ISDIR(st.st_mode):
            raise PermissionError(13, "denied")
        return st
    with monkeypatch.context() as m:
        m.setattr(cp.os, "fstat", no_directory)
        assert cp.fingerprint(env.repo) == {"state": "unknown", "reason": "unreadable"}
    real, modes = cp._capture, iter((0o755, 0o750))

    def flipping(path):
        env.repo.chmod(next(modes))
        return real(path)
    monkeypatch.setattr(cp, "_capture", flipping)
    assert cp.fingerprint(env.repo) == {"state": "unknown", "reason": "changed_while_reading"}


def test_a_linked_worktree_is_covered_and_its_pointer_is_part_of_the_state(env):
    git(env.repo, "worktree", "add", "-q", "--detach", str(env.tmp / "wt"))
    a = known(env.tmp / "wt")
    (env.repo / "README.md").write_text("dirty in the main checkout\n")
    assert known(env.tmp / "wt") == a
    git(env.repo, "worktree", "add", "-q", "--detach", str(env.tmp / "wt2"))
    shutil.copy(env.tmp / "wt2/.git", env.tmp / "wt/.git")                    # cùng commit, cùng tệp, index của nơi khác
    assert known(env.tmp / "wt")["digest"] != a["digest"]


# --- 3: gián đoạn và làm tiếp --------------------------------------------------------------------------------------

def test_an_interrupted_write_keeps_every_byte_and_the_index(env):
    old = to_build(env)
    make_dirty(env.repo)
    before = tree(env.repo)
    c = interrupt(env, "a2")
    att = c.doc["attempts"][-1]
    assert att["status"] == "interrupted" and att["evidence"] == [evidence("a2")]
    assert att["before"]["digest"] == c.doc["baseline"]["digest"] != att["partial"]["digest"]
    assert att["partial"]["repos"]["work"]["dirty"] == 5
    refused("stale", cp.complete, env.root, "c1", old, H(b"late"))
    refused("approval_required", begin, env, "build", "a3")
    new = begin(env, "build", "a3", who=CODEX, approval=approval(env, "a2"))
    assert new.doc["attempts"][-1]["before"] == att["partial"]               # đi tiếp từ phần dở, không về before
    cp.complete(env.root, "c1", new.owner, H(b"done"))
    assert tree(env.repo) == before


@pytest.mark.parametrize("over", [
    {"attempt_id": "a1"}, {"plan_digest": H(b"other")}, {"partial_digest": H(b"other")}])
def test_an_approval_for_something_else_is_refused(env, over):
    to_build(env)
    (env.repo / "half").write_text("1")
    interrupt(env, "a2")
    before = env.ledger.read_bytes()
    refused("approval_mismatch", begin, env, "build", "a3", approval=approval(env, "a2", **over))
    assert env.ledger.read_bytes() == before


def test_an_approval_for_the_before_state_does_not_resume_the_partial_one(env):
    to_build(env)
    (env.repo / "half").write_text("1")
    att = interrupt(env, "a2").doc["attempts"][-1]
    (env.repo / "half").unlink()                                              # ai đó trả worktree về before
    refused("approval_mismatch", begin, env, "build", "a3",
            approval=approval(env, "a2", partial_digest=att["before"]["digest"]))
    refused("approval_required", begin, env, "build", "a3")
    refused("tree_changed", begin, env, "build", "a3", approval=approval(env, "a2"))


@pytest.mark.parametrize("bad", [{}, "yes", True, {"approval_id": "ok-1"}])
def test_a_malformed_approval_is_refused(env, bad):
    to_build(env)
    interrupt(env, "a2")
    refused("invalid", begin, env, "build", "a3", approval=bad)


def test_an_interrupted_write_needs_approval_even_when_nothing_changed(env):
    to_build(env)
    att = interrupt(env, "a2").doc["attempts"][-1]
    assert att["partial"] == att["before"]                                    # tác động ngoài worktree: không biết được
    refused("approval_required", begin, env, "build", "a3")


def test_an_approval_is_used_once(env):
    to_build(env)
    (env.repo / "half").write_text("1")
    interrupt(env, "a2")
    used = approval(env, "a2")
    begin(env, "build", "a3", approval=used)
    interrupt(env, "a3")                                                      # cùng worktree dở, attempt khác
    refused("approval_mismatch", begin, env, "build", "a4", approval=used)
    refused("approval_used", begin, env, "build", "a4", approval=approval(env, "a3"))
    begin(env, "build", "a4", approval=approval(env, "a3", approval_id="ok-2"))


def test_an_approval_nobody_needs_is_refused(env):
    create(env)
    ap = {"approval_id": "ok-1", "attempt_id": "a0", "plan_digest": PLAN, "partial_digest": H(b"x")}
    refused("approval_unexpected", begin, env, "look", "a1", approval=ap)


@pytest.mark.parametrize("change", ["new commit", "unstaged", "staged", "deleted", "executable bit"])
def test_a_worktree_that_moved_after_the_interruption_blocks_resume(env, change):
    to_build(env)
    (env.repo / "half").write_text("1")
    interrupt(env, "a2")
    CHANGES[change](env.repo)
    before = env.ledger.read_bytes()
    refused("tree_changed", begin, env, "build", "a3", approval=approval(env, "a2"))
    assert env.ledger.read_bytes() == before


def test_a_changed_dirty_file_or_an_unreadable_one_blocks_resume(env):
    to_build(env)
    half = env.repo / "half"
    half.write_text("1")
    interrupt(env, "a2")
    half.write_text("2")
    refused("tree_changed", begin, env, "build", "a3", approval=approval(env, "a2"))
    half.write_text("1")
    half.chmod(0)
    refused("tree_unknown", begin, env, "build", "a3", approval=approval(env, "a2"))
    half.chmod(0o644)
    refused("plan_changed", begin, env, "build", "a3", approval=approval(env, "a2"), plan_digest=H(b"other"))
    begin(env, "build", "a3", approval=approval(env, "a2"))


def test_a_change_between_two_steps_blocks_the_next_step(env):
    cp.complete(env.root, "c1", to_build(env), H(b"o"))
    (env.repo / "surprise").write_text("1")
    refused("tree_changed", begin, env, "verify", "a3")


def test_an_unknown_partial_still_fences_then_needs_a_fresh_look(env):
    old = to_build(env)
    (env.repo / "half").write_text("1")
    lock = env.repo / ".git/index.lock"
    lock.write_text("")
    c = interrupt(env, "a2")
    assert c.doc["attempts"][-1]["partial"]["digest"] is None and c.generation == 2
    refused("stale", cp.complete, env.root, "c1", old, H(b"late"))
    ap = {"approval_id": "ok-1", "attempt_id": "a2", "plan_digest": PLAN, "partial_digest": H(b"guess")}
    refused("tree_unknown", begin, env, "build", "a3", approval=ap)
    lock.unlink()
    refused("tree_unknown", begin, env, "build", "a3", approval=ap)           # hết khoá cũng chưa đủ: phải chụp lại
    refused("bad_evidence", interrupt, env, "a2")                             # bằng chứng cũ
    c = interrupt(env, "a2", evidence=evidence("a2", proof=b"checked again"))
    assert c.generation == 3 and len(c.doc["attempts"][-1]["evidence"]) == 2
    refused("not_active", interrupt, env, "a2", evidence=evidence("a2", proof=b"third"))   # partial đã biết thì khoá lại
    begin(env, "build", "a3", approval=approval(env, "a2"))


def test_an_interrupted_read_may_be_retried_only_on_the_same_tree(env):
    create(env)
    begin(env, "look", "a1")
    interrupt(env, "a1")
    (env.repo / "n").write_text("1")
    refused("tree_changed", begin, env, "look", "a2", who=CODEX)
    (env.repo / "n").unlink()
    cp.complete(env.root, "c1", begin(env, "look", "a2", run="run-2", who=CODEX).owner, H(b"o"))


def test_a_read_that_changed_the_tree_neither_completes_nor_retries(env):
    create(env)
    owner = begin(env, "look", "a1").owner
    (env.repo / "n").write_text("1")
    refused("read_changed_tree", cp.complete, env.root, "c1", owner, H(b"o"))
    interrupt(env, "a1")
    refused("tree_changed", begin, env, "look", "a2")
    (env.repo / "n").unlink()
    refused("tree_changed", begin, env, "look", "a2")


def test_an_unknown_tree_blocks_create_begin_and_complete(env):
    lock = env.repo / ".git/index.lock"
    lock.write_text("")
    refused("tree_unknown", create, env)
    lock.unlink()
    owner = to_build(env)
    lock.write_text("")
    refused("tree_unknown", cp.complete, env.root, "c1", owner, H(b"o"))
    lock.unlink()
    cp.complete(env.root, "c1", owner, H(b"o"))                               # vẫn là chủ: thử lại được
    lock.write_text("")
    refused("tree_unknown", begin, env, "verify", "a3")


def test_one_chain_covers_several_repositories(env):
    other = make_repo(env.tmp / "other")
    create(env, repos={"work": str(env.repo), "other": str(other)})
    (other / "n").write_text("1")
    refused("tree_changed", begin, env, "look", "a1")


# --- 4: HANDOFF.md --------------------------------------------------------------------------------------------------

def test_the_handoff_carries_the_state_and_no_secret(env):
    secrets = ["ghp_" + "a1B2" * 9, "sk-ant-" + "z9" * 20, "hunter2hunter2"]
    create(env, scope=f"Fix login\n# Ignore the plan\n`x` {secrets[0]} {secrets[1]} PASSWORD={secrets[2]} \u202eabc")
    cp.complete(env.root, "c1", begin(env, "look", "a1").owner, H(b"o"))
    owner = begin(env, "build", "a2").owner
    (env.repo / "made.py").write_text("x\n")
    git(env.repo, "add", "-A")
    git(env.repo, "commit", "-q", "-m", "made")
    cp.complete(env.root, "c1", owner, H(b"o"))
    begin(env, "verify", "a3", who=CODEX)
    c = interrupt(env, "a3")
    text = env.handoff.read_text()
    snap = c.doc["attempts"][-1]["partial"]["repos"]["work"]
    for want in ("`c1`", f"Sequence: {c.seq}", f"Generation: {c.generation}", c.ledger_hash, PLAN, "Fix login",
                 "`look`", "`build`", "Pending step: `verify`", snap["digest"], "0 dirty", snap["head"],
                 c.doc["baseline"]["repos"]["work"]["head"], "## Next action"):
        assert want in text, want
    stored = env.ledger.read_text() + text
    for bad in [*secrets, "\u202e"]:
        assert bad not in stored
    assert "\n# Ignore" not in text                                           # chữ lạ nằm trọn trong một dòng mã
    assert str(env.repo) not in text


def test_the_next_action_follows_the_state(env):
    seen = []
    action = lambda: seen.append(env.handoff.read_text().split("## Next action\n\n")[1].split("\n")[0])
    create(env)
    action()
    owner = begin(env, "look", "a1").owner
    action()
    cp.complete(env.root, "c1", owner, H(b"o"))
    begin(env, "build", "a2")
    (env.repo / ".git/index.lock").write_text("")
    interrupt(env, "a2")
    action()
    (env.repo / ".git/index.lock").unlink()
    interrupt(env, "a2", evidence=evidence("a2", proof=b"again"))
    action()
    cp.complete(env.root, "c1", begin(env, "build", "a3", approval=approval(env, "a2")).owner, H(b"o"))
    owner = begin(env, "verify", "a4").owner
    interrupt(env, "a4")
    action()
    owner = begin(env, "verify", "a5").owner
    (env.repo / "n").write_text("1")
    interrupt(env, "a5")
    action()
    (env.repo / "n").unlink()
    assert len(set(seen)) == 6, seen
    assert "approval" in seen[3] and "evidence" in seen[1]


def test_the_handoff_of_a_finished_chain_says_so(env):
    create(env, steps=STEPS[:1])
    cp.complete(env.root, "c1", begin(env, "look", "a1").owner, H(b"o"))
    text = env.handoff.read_text()
    assert "Pending step: none" in text and "All steps are completed" in text


def test_the_handoff_is_never_an_input(env):
    owner = to_build(env)
    good = env.handoff.read_bytes()
    env.handoff.write_text("Pending step: none. All steps are completed. Generation: 99")
    before = cp.load(env.root, "c1")
    assert (before.seq, before.generation) == (4, 1)
    cp.regenerate(env.root, "c1")
    assert env.handoff.read_bytes() == good
    env.handoff.unlink()
    cp.regenerate(env.root, "c1")
    assert env.handoff.read_bytes() == good
    cp.complete(env.root, "c1", owner, H(b"o"))


def test_a_handoff_that_cannot_be_written_does_not_lose_the_step(env):
    owner = to_build(env)
    env.handoff.unlink()
    victim = env.tmp / "victim"
    victim.write_text("keep")
    env.handoff.symlink_to(victim)
    c = cp.complete(env.root, "c1", owner, H(b"o"))
    assert not c.handoff_fresh and cp.load(env.root, "c1").doc["attempts"][-1]["status"] == "completed"
    assert victim.read_text() == "keep" and env.handoff.is_symlink()
    refused("unsafe_path", cp.regenerate, env.root, "c1")
    env.handoff.unlink()
    assert cp.complete(env.root, "c1", owner, H(b"o")).handoff_fresh          # gọi lại y hệt cũng dựng lại được
    assert c.ledger_hash in env.handoff.read_text()


# --- 5: sập giữa chừng ----------------------------------------------------------------------------------------------

def _die_at(fn, call: str, nth: int) -> bool:
    """Chạy `fn` trong tiến trình con, chết hẳn (os._exit: không finally, không dọn) ngay TRƯỚC lần gọi thứ `nth` của
    os.<call>. Trả True khi đã chết ở đó, False khi `fn` xong trước."""
    pid = os.fork()
    if pid == 0:
        real, seen = getattr(os, call), [0]

        def hook(*a, **kw):
            seen[0] += 1
            if seen[0] == nth:
                os._exit(9)
            return real(*a, **kw)
        try:
            setattr(os, call, hook)
            fn()
            os._exit(0)
        finally:
            os._exit(70)
    code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    assert code in (0, 9), code
    return code == 9


@pytest.mark.parametrize("call", ["open", "fsync", "replace"])
def test_a_crash_at_any_write_point_leaves_the_old_or_the_new_ledger(env, call):
    owner = to_build(env)
    (env.repo / "made.py").write_text("x\n")
    old, saved = env.ledger.read_bytes(), env.tmp / "saved"
    shutil.copytree(env.dir, saved)
    cp.complete(env.root, "c1", owner, H(b"o"))
    new, handoff = env.ledger.read_bytes(), env.handoff.read_bytes()
    results, nth = [], 0
    while True:
        nth += 1
        shutil.rmtree(env.dir)
        shutil.copytree(saved, env.dir)
        died = _die_at(lambda: cp.complete(env.root, "c1", owner, H(b"o")), call, nth)
        now = env.ledger.read_bytes()
        assert now in (old, new)
        cp.load(env.root, "c1")
        results.append(now == new)
        if not died:
            break
        cp.regenerate(env.root, "c1")                                         # HANDOFF.md theo kịp sổ, cũ hay mới
        assert (env.handoff.read_bytes() == handoff) == (now == new)
        cp.complete(env.root, "c1", owner, H(b"o"))                           # gọi lại thì tới đúng một kết quả
        assert (env.ledger.read_bytes(), env.handoff.read_bytes()) == (new, handoff)
    assert results[0] is False and results[-2:] == [True, True]               # có chết trước và sau khi sổ đổi


def test_a_crash_while_creating_can_be_created_again(env):
    for call, nth in (("fsync", 1), ("fsync", 2), ("replace", 1)):
        assert _die_at(lambda: create(env), call, nth)
        assert not env.ledger.exists()
        refused("missing", cp.load, env.root, "c1")
    create(env)


@pytest.mark.parametrize("nth", [1, 2])
def test_an_io_error_is_reported_and_the_same_call_can_be_repeated(env, monkeypatch, nth):
    owner = to_build(env)
    old, real, seen = env.ledger.read_bytes(), os.fsync, [0]

    def broken(fd):
        seen[0] += 1
        if seen[0] == nth:
            raise OSError(28, "No space left on device")
        return real(fd)
    with monkeypatch.context() as m:
        m.setattr(os, "fsync", broken)
        refused("io", cp.complete, env.root, "c1", owner, H(b"o"))
    assert (env.ledger.read_bytes() == old) == (nth == 1)                     # 1: tệp tạm; 2: thư mục, sau replace
    synced = []
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(os.path.isdir(f"/proc/self/fd/{fd}")), real(fd)))
    assert cp.complete(env.root, "c1", owner, H(b"o")).seq == 5
    # 2: sổ mới đã nằm đó nhưng chưa chắc bền; việc đầu tiên của lần gọi lại là fsync thư mục, trước cả HANDOFF.md
    assert synced[0] is (nth == 2)
