"""`local_push` (chỉ cho fixture): push được vào bare repo tạm dưới lớp chặn thật, và từ chối mọi đích khác."""
import os
import subprocess
from types import SimpleNamespace

import pytest

import local_push as helper
from agent_bridge.hostexec import PUSH_BLOCK
from local_push import Unsafe, local_push

DEAD = PUSH_BLOCK["GIT_CONFIG_VALUE_0"]


def git(cwd, *args) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL).stdout.strip()


def bare(path):
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(path)], check=True)
    return path


@pytest.fixture(params=["guarded", "plain"])
def repos(request, tmp_path, monkeypatch):
    """`root` là phạm vi cho helper; `tmp_path / "outside.git"` là một bare repo ngoài phạm vi."""
    for k in [k for k in os.environ if k.startswith("GIT_CONFIG")]:
        monkeypatch.delenv(k)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    root = tmp_path / "root"
    root.mkdir()
    origin, source = bare(root / "origin.git"), root / "source"
    subprocess.run(["git", "init", "-q", "-b", "main", str(source)], check=True)
    git(source, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "base")
    git(source, "remote", "add", "origin", str(origin))
    guarded = request.param == "guarded"
    if guarded:
        for k, v in PUSH_BLOCK.items():
            monkeypatch.setenv(k, v)
    return SimpleNamespace(root=root, origin=origin, source=source, outside=bare(tmp_path / "outside.git"),
                           guarded=guarded)


@pytest.fixture
def pushes(monkeypatch):
    """Mọi lệnh `git push` mà helper chạy."""
    seen, run = [], subprocess.run

    def record(cmd, *a, **kw):
        if "push" in cmd:
            seen.append(cmd)
        return run(cmd, *a, **kw)
    monkeypatch.setattr(helper.subprocess, "run", record)
    return seen


def test_pushes_into_the_local_bare_and_leaves_the_guard_in_place(repos):
    before = dict(os.environ)
    local_push(repos.source, repos.root, "main", set_upstream=True)
    assert git(repos.origin, "rev-parse", "main") == git(repos.source, "rev-parse", "main")
    assert git(repos.source, "rev-parse", "origin/main") == git(repos.source, "rev-parse", "main")
    local_push(repos.source, repos.root, "main:refs/heads/by-path", remote=repos.origin)
    assert git(repos.origin, "rev-parse", "by-path")
    assert dict(os.environ) == before
    plain = subprocess.run(["git", "-C", str(repos.source), "push", "origin", "main:refs/heads/plain"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert (plain.returncode != 0) is repos.guarded
    assert (DEAD in plain.stderr) is repos.guarded


@pytest.mark.parametrize("url", ["https://example.invalid/r.git", "git@example.invalid:r.git", "file://{root}/origin.git",
                                 "ext::sh -c true", "../origin.git", "{root}/../outside.git", "{outside}",
                                 "{root}/link.git", "{root}/nowhere.git", "{root}/source"])
def test_refuses_a_destination_that_is_not_a_local_bare_repo_in_scope(repos, pushes, url):
    (repos.root / "link.git").symlink_to(repos.outside)
    url = url.format(root=repos.root, outside=repos.outside)
    git(repos.source, "remote", "set-url", "origin", url)
    with pytest.raises((Unsafe, subprocess.CalledProcessError)):
        local_push(repos.source, repos.root, "main")
    assert not pushes and not git(repos.outside, "for-each-ref")


@pytest.mark.parametrize("config", [
    ("remote.origin.pushurl", "{outside}"), ("remote.other.url", "{origin}"),
    ("url.{outside}.insteadOf", "{origin}"), ("url.{outside}.pushInsteadOf", "{origin}")])
def test_refuses_extra_remotes_and_url_rewrites(repos, pushes, config):
    key, value = (x.format(origin=repos.origin, outside=repos.outside) for x in config)
    if key == "remote.origin.pushurl":                      # hai pushurl: git đẩy tới cả hai
        git(repos.source, "config", "--add", key, str(repos.origin))
    git(repos.source, "config", "--add", key, value)
    with pytest.raises(Unsafe):
        local_push(repos.source, repos.root, "main")
    assert not pushes


@pytest.mark.parametrize("case", ["no refspec", "option", "remote", "source", "root", "objects", "alternates", "env"])
def test_refuses_bad_input(repos, pushes, monkeypatch, case):
    source, root, refs, remote = repos.source, repos.root, ("main",), "origin"
    if case == "no refspec":
        refs = ()
    elif case == "option":
        refs = ("--mirror",)
    elif case == "remote":
        remote = "upstream"
    elif case == "source":
        root = repos.root / "origin.git"                    # repo nguồn ngoài phạm vi
    elif case == "root":
        root = root.parent / "root" / ".." / "root"
    elif case == "objects":
        (repos.origin / "objects").rename(repos.outside.parent / "objects")
        (repos.origin / "objects").symlink_to(repos.outside.parent / "objects")
    elif case == "alternates":
        (repos.origin / "objects" / "info" / "alternates").write_text(f"{repos.outside}/objects\n")
    else:
        monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(repos.outside / "objects"))
    with pytest.raises(Unsafe):
        local_push(source, root, *refs, remote=remote)
    assert not pushes


@pytest.mark.parametrize("change", [{"GIT_CONFIG_VALUE_0": "/nonexistent/other"}, {"GIT_CONFIG_KEY_0": "core.x"}])
def test_keeps_config_variables_that_are_not_the_known_guard(repos, pushes, monkeypatch, change):
    for k, v in {**PUSH_BLOCK, **change}.items():
        monkeypatch.setenv(k, v)
    if "GIT_CONFIG_VALUE_0" in change:                      # URL chết lạ: là một pushurl thật, không trong phạm vi
        with pytest.raises(Unsafe):
            local_push(repos.source, repos.root, "main")
        assert not pushes
        return
    envs, run = [], subprocess.run
    monkeypatch.setattr(helper.subprocess, "run", lambda cmd, **kw: (envs.append(kw.get("env")), run(cmd, **kw))[1])
    local_push(repos.source, repos.root, "main")
    assert {k: envs[-1][k] for k in PUSH_BLOCK} == {**PUSH_BLOCK, **change}
    assert envs[-1]["GIT_ALLOW_PROTOCOL"] == "file"


def test_refuses_git_config_variable_that_hides_a_rewrite(repos, pushes, monkeypatch):
    """`GIT_CONFIG` chỉ đổi tệp mà `git config` (bước xác minh) đọc; `git push` vẫn theo config thường."""
    git(repos.source, "config", f"url.{repos.outside}.insteadOf", str(repos.origin))
    empty = repos.root / "empty"
    empty.write_text("")
    monkeypatch.setenv("GIT_CONFIG", str(empty))
    with pytest.raises(Unsafe):
        local_push(repos.source, repos.root, "main", remote=repos.origin)
    assert not pushes and not git(repos.outside, "for-each-ref")


def linked(repos):
    """Linked worktree `root/wt` trên nhánh `side` và thư mục git riêng của nó."""
    git(repos.source, "worktree", "add", "-q", "-b", "side", str(repos.root / "wt"))
    return repos.root / "wt", repos.source / ".git" / "worktrees" / "wt"


def test_pushes_from_a_linked_worktree_in_scope(repos):
    wt, _ = linked(repos)
    before = dict(os.environ)
    local_push(wt, repos.root, "side", set_upstream=True)
    assert git(repos.origin, "rev-parse", "side") == git(wt, "rev-parse", "HEAD")
    assert git(wt, "rev-parse", "--abbrev-ref", "side@{upstream}") == "origin/side"
    assert git(wt, "rev-parse", "side@{upstream}") == git(wt, "rev-parse", "HEAD")
    assert dict(os.environ) == before


@pytest.mark.parametrize("case", ["outside", "outside relative", "dot git symlink", "gitdir symlink",
                                  "commondir symlink"])
def test_refuses_linked_worktree_metadata_out_of_scope_or_behind_a_symlink(repos, pushes, case):
    """Common dir luôn nằm trong `root`; chỉ metadata riêng của worktree hay đường dẫn tới nó là sai."""
    wt, meta = linked(repos)
    link = repos.root / "link"
    if case.startswith("outside"):
        moved = repos.root.parent / "meta"
        meta.rename(moved)
        (moved / "commondir").write_text(f"{repos.source / '.git'}\n")
        (wt / ".git").write_text(f"gitdir: {'../../meta' if case.endswith('relative') else moved}\n")
    elif case == "dot git symlink":
        (wt / ".git").rename(repos.root.parent / "dotgit")
        (wt / ".git").symlink_to(repos.root.parent / "dotgit")
    elif case == "gitdir symlink":
        link.symlink_to(meta)
        (wt / ".git").write_text(f"gitdir: {link}\n")
    else:
        link.symlink_to(repos.source / ".git")
        (meta / "commondir").write_text(f"{link}\n")
    assert git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir") == str(repos.source / ".git")
    before = dict(os.environ)
    with pytest.raises(Unsafe):
        local_push(wt, repos.root, "side")
    assert not pushes and not git(repos.origin, "for-each-ref")
    assert dict(os.environ) == before


def test_refuses_a_bare_destination_with_its_own_dot_git(repos, pushes):
    """receive-pack thử `<đích>/.git` trước chính `<đích>`: gitfile ở đó chuyển push ra ngoài `root`."""
    (repos.origin / ".git").write_text(f"gitdir: {repos.outside}\n")
    before = dict(os.environ)
    with pytest.raises(Unsafe):
        local_push(repos.source, repos.root, "main")
    assert not pushes and not git(repos.outside, "for-each-ref")
    assert dict(os.environ) == before
