"""Lớp git của thư mục run: fetch chỉ đổi origin/main, worktree trên nhánh agent/<run>, ghim trạng thái mà không ghi gì
vào repo thật. Mọi repo ở đây là repo tạm dưới tmp_path; cấu hình git toàn cục của máy không được đọc."""
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_bridge import rundir


def git(cwd, *args) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL).stdout.strip()


def commit(cwd, files: dict, msg: str) -> str:
    for name, text in files.items():
        p = Path(cwd) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        git(cwd, "add", "--", name)
    git(cwd, "commit", "-q", "-m", msg)
    return git(cwd, "rev-parse", "HEAD")


def mtime(path) -> int:
    return os.stat(path).st_mtime_ns


@pytest.fixture
def origin_and_source(tmp_path, monkeypatch):
    """`origin`: bare repo có main. `source`: bản clone làm repo thật, đang ở nhánh feat/x, có tệp sửa dở và tệp ngoài
    git (.env, bị .gitignore)."""
    cfg = tmp_path / "gitconfig"
    cfg.write_text("[user]\n\tname = T\n\temail = t@example.invalid\n[init]\n\tdefaultBranch = main\n"
                   "[commit]\n\tgpgsign = false\n[tag]\n\tgpgsign = false\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", "-q", str(origin), str(seed)], check=True, capture_output=True)
    base = commit(seed, {"README.md": "hello\n", "src/app.py": "print(1)\n", ".gitignore": ".env\n*.log\n"}, "base")
    git(seed, "push", "-q", "origin", "main")
    source = tmp_path / "source"
    subprocess.run(["git", "clone", "-q", str(origin), str(source)], check=True, capture_output=True)
    git(source, "checkout", "-q", "-b", "feat/x")
    (source / "README.md").write_text("hello, work in progress\n")
    (source / ".env").write_text("SECRET=1\n")
    return SimpleNamespace(tmp=tmp_path, origin=origin, seed=seed, source=source, base=base)


def snapshot(source):
    return {"head": git(source, "symbolic-ref", "HEAD"), "status": git(source, "status", "--porcelain"),
            "heads": git(source, "for-each-ref", "refs/heads"), "tags": git(source, "for-each-ref", "refs/tags"),
            "worktrees": git(source, "worktree", "list", "--porcelain")}


def test_fetch_moves_only_origin_main(origin_and_source):
    o = origin_and_source
    new = commit(o.seed, {"NEW.md": "x\n"}, "new on main")
    git(o.seed, "tag", "v-new")
    git(o.seed, "push", "-q", "origin", "main", "v-new")
    before = snapshot(o.source)
    assert rundir.fetch(o.source) == new
    assert snapshot(o.source) == before                                   # nhánh mở, chữ status, nhánh, tag: y nguyên
    assert git(o.source, "symbolic-ref", "HEAD") == "refs/heads/feat/x"
    assert not (o.source / ".git" / "FETCH_HEAD").exists()
    assert git(o.source, "rev-parse", "refs/remotes/origin/main") == new


def test_fetch_failure_is_an_error_not_an_old_base(origin_and_source):
    o = origin_and_source
    git(o.source, "remote", "set-url", "origin", str(o.tmp / "nowhere.git"))
    with pytest.raises(rundir.RunDirError) as e:
        rundir.fetch(o.source)
    assert str(e.value) == "fetching source failed; the run is refused"
    assert o.base not in str(e.value) and str(o.tmp) not in str(e.value)


def test_create_puts_a_worktree_on_a_new_branch_from_base(origin_and_source):
    o = origin_and_source
    run_dir = o.tmp / "runs" / "wf-1"
    rundir.create(run_dir, {"source": {"source": str(o.source), "base": o.base}}, "agent/wf-1")
    wt = run_dir / "source"
    assert git(wt, "symbolic-ref", "HEAD") == "refs/heads/agent/wf-1"
    assert git(wt, "rev-parse", "HEAD") == o.base
    assert not (wt / ".env").exists() and (wt / "README.md").read_text() == "hello\n"
    assert git(o.source, "symbolic-ref", "HEAD") == "refs/heads/feat/x"   # checkout chính không đổi nhánh
    with pytest.raises(rundir.RunDirError):                                # run_dir đã có thì từ chối
        rundir.create(run_dir, {"source": {"source": str(o.source), "base": o.base}}, "agent/wf-2")


def test_create_failure_leaves_nothing_behind(origin_and_source):
    o = origin_and_source
    other = o.tmp / "other"
    subprocess.run(["git", "clone", "-q", str(o.origin), str(other)], check=True, capture_output=True)
    old = commit(other, {"old.txt": "old\n"}, "an old agent branch")
    git(other, "branch", "agent/wf-1", old)
    git(other, "checkout", "-q", "main")
    before = {"a": snapshot(o.source), "b": snapshot(other)}
    run_dir = o.tmp / "runs" / "wf-1"
    with pytest.raises(rundir.RunDirError):
        rundir.create(run_dir, {"a": {"source": str(o.source), "base": o.base},       # repo đầu tạo được
                                "b": {"source": str(other), "base": o.base}}, "agent/wf-1")  # repo sau: nhánh đã có
    assert not run_dir.exists()
    assert snapshot(o.source) == before["a"]                               # worktree và nhánh vừa tạo đã gỡ
    assert snapshot(other) == before["b"]
    assert git(other, "rev-parse", "refs/heads/agent/wf-1") == old         # nhánh có sẵn ở đúng commit cũ


def test_state_digest_changes_on_edit_and_untracked_not_on_ignored_and_writes_nothing(origin_and_source):
    o = origin_and_source
    run_dir = o.tmp / "runs" / "wf-1"
    rundir.create(run_dir, {"source": {"source": str(o.source), "base": o.base}}, "agent/wf-1")
    wt = run_dir / "source"
    index = git(wt, "rev-parse", "--path-format=absolute", "--git-path", "index")
    os.utime(wt / "src" / "app.py", ns=(1, 1))      # thông tin stat cũ: git status thường sẽ muốn ghi lại index
    m0 = mtime(index)
    s0 = rundir.state(wt, o.base)
    assert s0["head"] == o.base and s0["dirty"] == 0 and s0["digest"].startswith("sha256:") and len(s0["digest"]) == 71
    assert rundir.state(wt, o.base) == s0
    (wt / "README.md").write_text("edited\n")
    s1 = rundir.state(wt, o.base)
    assert s1["digest"] != s0["digest"] and s1["dirty"] == 1
    (wt / "README.md").write_text("edited again\n")                        # sửa tiếp tệp đã dở: vẫn thấy
    s2 = rundir.state(wt, o.base)
    assert s2["digest"] != s1["digest"] and s2["dirty"] == 1
    (wt / "notes.txt").write_text("new\n")
    s3 = rundir.state(wt, o.base)
    assert s3["digest"] != s2["digest"] and s3["dirty"] == 2
    (wt / "debug.log").write_text("ignored\n")
    assert rundir.state(wt, o.base) == s3
    (wt / "src" / "app.py").unlink()                                       # tệp đã xoá
    s4 = rundir.state(wt, o.base)
    assert s4["digest"] != s3["digest"] and s4["dirty"] == 3
    os.symlink("/etc/passwd", wt / "link")                                 # symlink: băm chữ, không đi theo
    s5 = rundir.state(wt, o.base)
    assert s5["digest"] != s4["digest"] and s5["dirty"] == 4
    assert mtime(index) == m0


def test_remove_if_empty_keeps_commits_and_dirty(origin_and_source):
    o = origin_and_source
    spec = {"source": {"source": str(o.source), "base": o.base}}
    wts = {}
    for case in ("empty", "commit", "dirty"):
        rundir.create(o.tmp / "runs" / case, spec, f"agent/{case}")
        wts[case] = o.tmp / "runs" / case / "source"
    commit(wts["commit"], {"work.txt": "done\n"}, "work")
    (wts["dirty"] / "half.txt").write_text("half\n")
    assert rundir.remove_if_empty(o.source, wts["empty"], o.base, "agent/empty") is True
    assert not wts["empty"].exists()
    assert git(o.source, "branch", "--list", "agent/empty") == ""
    for case in ("commit", "dirty"):
        assert rundir.remove_if_empty(o.source, wts[case], o.base, f"agent/{case}") is False
        assert wts[case].is_dir() and git(o.source, "branch", "--list", f"agent/{case}") != ""
    assert git(o.source, "symbolic-ref", "HEAD") == "refs/heads/feat/x"


def test_remove_drops_worktree_and_branch_and_refuses_other_branches(origin_and_source):
    o = origin_and_source
    rundir.create(o.tmp / "runs" / "wf-9", {"source": {"source": str(o.source), "base": o.base}}, "agent/wf-9")
    with pytest.raises(rundir.RunDirError):                                # chỉ gỡ nhánh agent/
        rundir.remove(o.source, o.tmp / "runs" / "wf-9" / "source", "feat/x")
    assert git(o.source, "branch", "--list", "feat/x") != ""
    rundir.remove(o.source, o.tmp / "runs" / "wf-9" / "source", "agent/wf-9")
    assert not (o.tmp / "runs" / "wf-9" / "source").exists()
    assert git(o.source, "branch", "--list", "agent/wf-9") == ""


def test_heads_lists_agent_files(origin_and_source):
    o = origin_and_source
    run_dir = o.tmp / "runs" / "wf-1"
    repos = {"source": {"source": str(o.source), "base": o.base}}
    rundir.create(run_dir, repos, "agent/wf-1")
    wt = run_dir / "source"
    head = commit(wt, {"docs/AGENTS.md": "rules\n", ".claude/settings.json": "{}\n", "src/app.py": "print(2)\n"},
                  "touch agent files")
    (wt / "draft.txt").write_text("wip\n")
    h = rundir.heads(run_dir, repos, "agent/wf-1")["source"]
    assert h["base"] == o.base and h["head"] == head
    assert h["commits"] == [f"{head} touch agent files"]
    assert "3 files changed" in h["diff_stat"]
    assert h["uncommitted"] == ["draft.txt"]
    assert sorted(h["agent_files"]) == [".claude/settings.json", "docs/AGENTS.md"]


def test_export_tree_is_the_commit_exactly(origin_and_source):
    o = origin_and_source
    run_dir = o.tmp / "runs" / "wf-1"
    rundir.create(run_dir, {"source": {"source": str(o.source), "base": o.base}}, "agent/wf-1")
    wt = run_dir / "source"
    commit(wt, {".gitattributes": "secret.txt export-ignore\n", "secret.txt": "kept\n", "deep/a/b.txt": "b\n"}, "x")
    os.symlink("/home/x/.ssh/id", wt / "abs")
    os.symlink("../../outside", wt / "deep" / "rel")
    git(wt, "add", "abs", "deep/rel")
    git(wt, "update-index", "--add", "--cacheinfo", f"160000,{o.base},vendor/sub")   # một submodule
    git(wt, "commit", "-q", "-m", "links")
    head = git(wt, "rev-parse", "HEAD")
    (wt / "uncommitted.txt").write_text("no\n")
    dest = o.tmp / "export" / "dest"
    dest.mkdir(parents=True)
    outside_before = sorted(p for p in o.tmp.rglob("*") if dest not in p.parents and p != dest)
    fd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY)
    try:
        out = rundir.export_tree(o.source, head, fd)
    finally:
        os.close(fd)
    assert (dest / "secret.txt").read_text() == "kept\n"                   # export-ignore không có tác dụng
    assert (dest / "deep" / "a" / "b.txt").read_text() == "b\n"
    for path, target in (("abs", "/home/x/.ssh/id"), ("deep/rel", "../../outside")):
        assert not (dest / path).is_symlink() and (dest / path).read_text() == f"[symlink] -> {target}"
    assert sorted(out["symlinks"]) == ["abs", "deep/rel"] and out["submodules"] == ["vendor/sub"]
    assert not (dest / "vendor").exists() and not (dest / "uncommitted.txt").exists()
    assert out["files"] == len([p for p in dest.rglob("*") if p.is_file()]) == 8
    assert sorted(p for p in o.tmp.rglob("*") if dest not in p.parents and p != dest) == outside_before


def test_export_tree_refuses_a_non_empty_destination(origin_and_source):
    o = origin_and_source
    dest = o.tmp / "dest"
    dest.mkdir()
    (dest / "planted.txt").write_text("not from the commit\n")             # tên không có trong commit
    fd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(rundir.RunDirError):
            rundir.export_tree(o.source, o.base, fd)
    finally:
        os.close(fd)
    assert [p.name for p in dest.iterdir()] == ["planted.txt"]             # không ghi gì thêm


def test_source_state_sees_branch_switch_and_edit(origin_and_source):
    o = origin_and_source
    index = o.source / ".git" / "index"
    os.utime(o.source / "src" / "app.py", ns=(1, 1))
    m0 = mtime(index)
    s0 = rundir.source_state(o.source)
    assert s0["branch"] == "feat/x" and s0["head"] == o.base and s0["status"].startswith("sha256:")
    assert rundir.source_state(o.source) == s0
    (o.source / "src" / "app.py").write_text("print(3)\n")
    s1 = rundir.source_state(o.source)
    assert s1["status"] != s0["status"] and s1["branch"] == "feat/x"
    assert mtime(index) == m0
    git(o.source, "checkout", "-q", "-b", "feat/y")
    s2 = rundir.source_state(o.source)
    assert s2["branch"] == "feat/y" and s2 != s1
    git(o.source, "checkout", "-q", "--detach")
    assert rundir.source_state(o.source)["branch"] == ""


def test_remote_refs_changes_when_origin_moves_and_is_stable_otherwise(origin_and_source):
    o = origin_and_source
    r0 = rundir.remote_refs(o.source)
    assert r0 is not None and len(r0) == 64 and int(r0, 16) >= 0 and r0 == r0.lower()
    assert rundir.remote_refs(o.source) == r0
    git(o.seed, "push", "-q", "origin", "main:refs/heads/agent/pushed")
    r1 = rundir.remote_refs(o.source)
    assert r1 is not None and r1 != r0


def test_remote_refs_is_none_when_origin_is_unreachable(origin_and_source):
    o = origin_and_source
    git(o.source, "remote", "set-url", "origin", str(o.tmp / "nowhere.git"))
    assert rundir.remote_refs(o.source) is None


def test_remote_branch_absent_present_unknown(origin_and_source):
    o = origin_and_source
    git(o.seed, "push", "-q", "origin", "main:refs/heads/x/agent/wf-1")   # đuôi trùng, không phải nhánh đó
    assert rundir.remote_branch(o.source, "agent/wf-1") == "absent"
    git(o.seed, "push", "-q", "origin", "main:refs/heads/agent/wf-1")
    assert rundir.remote_branch(o.source, "agent/wf-1") == "present"
    git(o.source, "remote", "set-url", "origin", str(o.tmp / "nowhere.git"))
    assert rundir.remote_branch(o.source, "agent/wf-1") == "unknown"


def test_containers_lists_ids_or_none(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    assert rundir.containers() is None                                    # không có docker
    fake = bin_dir / "docker"
    fake.write_text("#!/bin/sh\n[ \"$*\" = 'ps -q --no-trunc' ] || exit 3\nprintf 'aaa\\nbbb\\n'\n")
    fake.chmod(0o755)
    assert rundir.containers() == ["aaa", "bbb"]
    fake.write_text("#!/bin/sh\nexit 1\n")
    assert rundir.containers() is None


def test_a_hung_remote_times_out_and_leaves_no_process(origin_and_source):
    o = origin_and_source
    ssh = o.tmp / "slow-ssh"
    pid_file = o.tmp / "ssh.pid"
    ssh.write_text(f"#!/bin/sh\necho $$ > {pid_file}\nexec sleep 30\n")
    ssh.chmod(0o755)
    git(o.source, "remote", "set-url", "origin", "ssh://example.invalid/repo.git")
    env = {**os.environ, "GIT_SSH_COMMAND": str(ssh)}
    t0 = time.monotonic()
    with pytest.raises(rundir.RunDirError):
        rundir.fetch(o.source, timeout=1, env=env)
    assert rundir.remote_refs(o.source, timeout=1, env=env) is None
    assert time.monotonic() - t0 < 10
    pid = int(pid_file.read_text())
    for _ in range(40):                                                     # cả nhóm tiến trình đã bị giết
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("the ssh child of git survived the timeout")
