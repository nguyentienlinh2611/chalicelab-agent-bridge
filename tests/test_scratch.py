"""Scratch riêng cho lệnh kiểm (AB-PAR-0). Root, bảng mount, số đo phân vùng, sổ và cgroup đều là đồ giả dưới tmp_path;
lệnh kiểm là `/bin/sh` ngắn trong worktree tạm. Không test nào đọc gateway.json, sổ hay /tmp thật."""
import json
import os
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_hostexec import REPO, RUN, _fake_cgroup, _list, entry_patch, gate, git  # noqa: F401
from test_review_loop import wf  # noqa: F401

from agent_bridge import gateway, hostexec, runs, scratch

ASK = {"v": 1, "job": "check", "run_id": RUN, "repo": REPO}
NUMBERS = {"check_bytes": 1000, "check_inodes": 100, "reserve_bytes": 500, "reserve_inodes": 50}
SEVEN = {"exit_code", "output", "seconds", "timed_out", "ended", "head_before", "head_after"}


@pytest.fixture
def on(gate, tmp_path, monkeypatch):
    """`check_scratch` bật, với root riêng trên một phân vùng giả là ext4, và mọi lệnh kiểm thật sự được mở."""
    root = tmp_path / "s"
    root.mkdir(mode=0o700)
    dev = os.stat(root).st_dev
    mounts = tmp_path / "mountinfo"
    monkeypatch.setattr(scratch, "MOUNTINFO", mounts)
    monkeypatch.setattr(gateway, "CONFIG", tmp_path / "gateway.json")
    ran, real = [], subprocess.Popen

    class Spy(real):
        def __init__(self, args, *a, **kw):
            if args[0] == "/bin/sh":
                ran.append((args, kw))
            super().__init__(args, *a, **kw)
    monkeypatch.setattr(subprocess, "Popen", Spy)

    def fs(kind="ext4"):
        mounts.write_text(f"29 1 {os.major(dev)}:{os.minor(dev)} / / rw,relatime shared:1 - {kind} /dev/x rw\n")

    def config(**patch):
        gateway.CONFIG.write_text(json.dumps({"check_scratch": {"root": str(root), **NUMBERS, **patch}}))

    def space(monkey=monkeypatch, **patch):
        v = {"f_flag": 0, "f_frsize": 1, "f_blocks": 10**9, "f_bavail": 10**8, "f_files": 10**6, "f_favail": 10**5, **patch}
        monkey.setattr(os, "fstatvfs", lambda fd: SimpleNamespace(**v))
    fs(), config(), space()
    return SimpleNamespace(root=root, ran=ran, fs=fs, config=config, space=space, names=lambda: sorted(os.listdir(root)))


def scratch_log(gate) -> list[dict]:
    return [x for x in gate.log_lines() if x["job"] == "scratch"]


def never_approved(wf, r: dict, head: str, state: str) -> None:
    assert wf.check_state(r, head) == (state, False) and state not in wf.CHECK_OK
    assert wf.check_state({**r, "exit_code": 0}, head) == (state, False)


@pytest.mark.parametrize("patch, short", [({"f_favail": 149}, "inodes"), ({"f_bavail": 1499}, "bytes")])
def test_too_little_space_starts_nothing(gate, on, wf, patch, short):
    """Byte còn nhiều mà inode thiếu (ca của QA2B), và ngược lại: lệnh không được mở, không thư mục nào được tạo."""
    on.space(**patch)
    r = gate.ask(ASK)
    assert on.ran == [] and on.names() == [] and scratch_log(gate) == []
    assert r["refused"] == "resource_wait" and r["exit_code"] is None and short in r["output"]
    assert r["head_before"] == r["head_after"] == gate.head
    assert r["scratch"]["need"] == {"bytes": 1500, "inodes": 150}
    assert r["scratch"]["before"] == {"bytes": patch.get("f_bavail", 10**8), "inodes": patch.get("f_favail", 10**5)}
    assert str(on.root) not in json.dumps(r)
    assert [(x["job"], x["exit"], x["refused"]) for x in gate.log_lines()] == [("check", None, "resource_wait")]
    never_approved(wf, r, gate.head, "resource_wait")


def test_exactly_enough_space_starts(gate, on):
    on.space(f_favail=150, f_bavail=1500)
    assert gate.ask(ASK)["exit_code"] == 0 and len(on.ran) == 1


def _mkdir(p: Path, mode=0o700) -> str:
    p.mkdir(mode=0o700, parents=True)
    p.chmod(mode)
    return str(p)


def _link(at: Path, to: Path) -> str:
    at.symlink_to(to, target_is_directory=True)
    return str(at)


BAD = {
    ("symlink root", "(NotADirectoryError)"): lambda g, on: on.config(root=_link(g.tmp / "l", on.root)),
    ("symlink parent", "(NotADirectoryError)"): lambda g, on: (_mkdir(g.tmp / "p" / "s"), on.config(root=_link(g.tmp / "l", g.tmp / "p") + "/s")),
    ("missing", "(FileNotFoundError)"): lambda g, on: on.config(root=str(g.tmp / "none")),
    ("a file", "(NotADirectoryError)"): lambda g, on: ((g.tmp / "f").write_text(""), on.config(root=str(g.tmp / "f"))),
    ("relative", "section is not valid"): lambda g, on: on.config(root="s"),
    ("dot dot", "section is not valid"): lambda g, on: on.config(root=f"{on.root}/../s"),
    ("too long", "section is not valid"): lambda g, on: on.config(root=_mkdir(g.tmp / ("a" * 64))),
    ("readable by others", "mode 0700"): lambda g, on: on.root.chmod(0o755),
    ("parent writable by others", "changed by another user"): lambda g, on: on.config(root=(_mkdir(g.tmp / "w" / "s"), (g.tmp / "w").chmod(0o777))[0]),
    ("holds a pytest tree", "did not create"): lambda g, on: (on.root / "pytest-0").mkdir(),
    ("holds a link named like ours", "did not create"): lambda g, on: _link(on.root / "c-0123456789ab", g.tmp),
    ("tmpfs", "disk filesystem"): lambda g, on: on.fs("tmpfs"),
    ("btrfs", "disk filesystem"): lambda g, on: on.fs("btrfs"),
    ("git checkout", "git checkout"): lambda g, on: on.config(root=_mkdir(g.source / "s")),
    ("the run folder", "own folders"): lambda g, on: on.config(root=_mkdir(runs.RUNS_ROOT / "s")),
    ("bridge state", "own folders"): lambda g, on: on.config(root=_mkdir(g.state / "s")),
    ("no inode count", "cannot be measured"): lambda g, on: on.space(f_files=0, f_favail=0),
    ("impossible figures", "cannot be measured"): lambda g, on: on.space(f_favail=10**7),
    ("read only", "cannot be measured"): lambda g, on: on.space(f_flag=os.ST_RDONLY),
    ("extra key", "section is not valid"): lambda g, on: on.config(reserve=1),
    ("bool", "section is not valid"): lambda g, on: on.config(check_inodes=True),
    ("zero", "section is not valid"): lambda g, on: on.config(check_bytes=0),
    ("negative", "section is not valid"): lambda g, on: on.config(reserve_inodes=-1),
    ("null section", "section is not valid"): lambda g, on: gateway.CONFIG.write_text('{"check_scratch": null}'),
    ("missing key", "section is not valid"): lambda g, on: gateway.CONFIG.write_text(json.dumps({"check_scratch": {"root": str(on.root)}})),
    ("not JSON", "section is not valid"): lambda g, on: gateway.CONFIG.write_text("{"),
    ("unreadable file", "section is not valid"): lambda g, on: (gateway.CONFIG.unlink(), gateway.CONFIG.mkdir()),
}


@pytest.fixture(autouse=True)
def _long_paths(request, monkeypatch):
    """Trần ROOT_MAX tính trên đường dẫn thật mà tmp_path của pytest dài hơn: chỉ ca "too long" giữ trần thật."""
    if "too long" not in request.node.name:
        monkeypatch.setattr(scratch, "ROOT_MAX", 4096)


@pytest.mark.parametrize("case, why", BAD)
def test_an_unsafe_root_or_config_is_refused_before_the_command(gate, on, wf, case, why):
    BAD[case, why](gate, on)
    before = on.names()
    r = gate.ask(ASK)
    assert r["refused"] == "scratch_refused" and r["exit_code"] is None and on.ran == [] and on.names() == before
    assert why in r["output"]
    assert r["head_before"] == r["head_after"] == gate.head
    assert str(gate.tmp) not in json.dumps(r)
    never_approved(wf, r, gate.head, "scratch_refused")


def test_unreadable_figures_are_refused(gate, on, monkeypatch):
    def broken(fd):
        raise OSError(5, "EIO")
    monkeypatch.setattr(os, "fstatvfs", broken)
    assert gate.ask(ASK)["refused"] == "scratch_refused" and on.ran == []


def test_a_directory_that_already_exists_is_never_reused(gate, on, monkeypatch):
    (on.root / "c-0123456789ab").mkdir()
    (on.root / "c-0123456789ab" / "theirs").write_text("x")
    monkeypatch.setattr(scratch.secrets, "token_hex", lambda n: "0123456789ab")
    assert gate.ask(ASK)["refused"] == "scratch_refused" and on.ran == []
    assert (on.root / "c-0123456789ab" / "theirs").read_text() == "x"


@pytest.mark.parametrize("level", ["branch", "pr"])
def test_only_the_three_temp_variables_change(gate, on, level):
    cmd = 'printf "%s|" "$TMPDIR" "$TEMP" "$TMP"; stat -c %a "$TMPDIR"; mktemp'
    gate.book(checks={REPO: [cmd, 30]}, inputs={"deliver": level})
    r = gate.ask({**ASK, "check_scratch": {"root": "/"}, "TMPDIR": "/"})            # khoá của hộp bị bỏ qua
    path = f"{on.root}/{r['scratch']['name']}"
    assert r["exit_code"] == 0 and r["output"].startswith(f"{path}|{path}|{path}|700\n{path}/")
    (args, kw), = on.ran
    assert args == ["/bin/sh", "-c", cmd]                                            # đúng từng ký tự đã duyệt
    plain = hostexec.claude_env(os.environ, None, level)
    assert kw["env"] == {**plain, "TMPDIR": path, "TEMP": path, "TMP": path}
    assert ("GIT_CONFIG_COUNT" in kw["env"]) is (level == "branch")
    assert set(r) == SEVEN | {"ok", "scratch"} and set(r["scratch"]) == {"name", "need", "before", "after"}


def test_without_the_key_nothing_changes(gate, on):
    for text in ("{}", '{"workspaces": {}}', None):
        gateway.CONFIG.write_text(text) if text else gateway.CONFIG.unlink()
        on.ran.clear()
        gate.book(checks={REPO: ["echo t=$TMPDIR; : /tmp/x", 30]})
        r = gate.ask(ASK)
        assert set(r) == SEVEN | {"ok"} and r["exit_code"] == 0 and r["output"] == "t=\n" and on.names() == []
        assert on.ran[0][1]["env"] == hostexec.claude_env(os.environ, None, "branch")
    assert [x["job"] for x in gate.log_lines()] == ["check"] * 3


def test_two_checks_at_once_get_their_own_directory(gate, on):
    gate.book(checks={REPO: ['echo mine > "$TMPDIR/f"; while [ $(ls "$TMPDIR/.." | wc -l) -lt 2 ]; do sleep 0.02; done', 20]})
    entry, got = runs.book_read(gateway.BOOK, RUN), []

    def one():
        held = []
        got.append((hostexec.check(entry, REPO, held=held), held))
    threads = [threading.Thread(target=one) for _ in range(2)]
    [t.start() for t in threads], [t.join(30) for t in threads]
    (a, (x,)), (b, (y,)) = got
    assert a["exit_code"] == b["exit_code"] == 0 and sorted([x.name, y.name]) == on.names() and x.name != y.name
    hostexec._settle_scratch(x, RUN, "", True)                                       # dọn của mình, không chạm của bên kia
    assert on.names() == [y.name] and (on.root / y.name / "f").read_text() == "mine\n"
    hostexec._settle_scratch(y, RUN, "", False)
    assert on.names() == [y.name]


def swept_unit(gate, monkeypatch) -> None:
    cg = _fake_cgroup(gate.tmp, monkeypatch, "agent-bridge-exec@7-1234-1000.service")
    _list(cg / "cgroup.procs", os.getpid())


def test_a_passed_and_settled_check_removes_only_its_own_directory(gate, on, monkeypatch):
    swept_unit(gate, monkeypatch)
    other = on.root / "c-00000000000a"
    other.mkdir()
    (other / "f").write_text("x")
    outside = gate.tmp / "outside"
    outside.mkdir()
    (outside / "f").write_text("x")
    gate.book(checks={REPO: ['mkdir -p "$TMPDIR/a/b"; echo 1 > "$TMPDIR/a/b/c"; ln -s "$TMPDIR/../c-00000000000a" '
                             '"$TMPDIR/l"; ln -s "$HOME/../outside" "$TMPDIR/m"', 30]})
    r = gate.ask(ASK)
    assert r["exit_code"] == 0 and on.names() == [other.name]
    assert (other / "f").read_text() == (outside / "f").read_text() == "x"
    first, last = scratch_log(gate)
    assert (first["state"], last["state"]) == ("allocated", "removed") and first["scratch"] == last["scratch"] == r["scratch"]["name"]
    assert first["free"] == r["scratch"]["before"] and str(on.root) not in json.dumps([first, last])


@pytest.mark.parametrize("cmd, limit, swept, reason", [
    ("exit 3", 30, True, "check_not_passed"), ("sleep 30", 1, True, "check_not_passed"),
    ("true", 30, False, "processes_not_proven_gone"),
    ('mv "$TMPDIR" "$TMPDIR/../c-00000000000b"; mkdir "$TMPDIR"', 30, True, "directory_replaced")])
def test_anything_less_keeps_the_directory(gate, on, monkeypatch, cmd, limit, swept, reason):
    if swept:
        swept_unit(gate, monkeypatch)
    gate.book(checks={REPO: [f'echo kept > "$TMPDIR/f"; {cmd}', limit]})
    r = gate.ask(ASK)
    assert (scratch_log(gate)[-1]["state"], scratch_log(gate)[-1]["reason"]) == ("kept", reason)
    assert r["scratch"]["name"] in on.names() and [p.read_text() for p in on.root.glob("*/f")] == ["kept\n"]


def test_a_cancelled_check_and_a_live_group_keep_the_directory(gate, on, monkeypatch):
    monkeypatch.setattr(hostexec, "WATCH_EVERY", 0.05)
    monkeypatch.setattr(hostexec, "GROUP_WAIT", 0.1)
    gate.book(checks={REPO: ["sleep 30", 30]})
    held = []
    r = hostexec.check(runs.book_read(gateway.BOOK, RUN), REPO, lambda: False, held)
    assert r["ended"] is True and r["exit_code"] is None
    hostexec._settle_scratch(held[0], RUN, "", True)
    gate.book(checks={REPO: ["true", 30]})
    held = []
    hostexec.check(runs.book_read(gateway.BOOK, RUN), REPO, held=held)
    held[0].pid = os.getpgrp()                                                       # một nhóm còn sống
    hostexec._settle_scratch(held[0], RUN, "", True)
    assert [x["reason"] for x in scratch_log(gate) if x["state"] == "kept"] == ["check_not_passed", "processes_not_proven_gone"]
    assert len(on.names()) == 2


def test_a_command_that_cannot_start_keeps_its_empty_directory(gate, on, monkeypatch):
    spy = subprocess.Popen

    def broken(args, *a, **kw):
        if args[0] == "/bin/sh":
            raise OSError(12, "ENOMEM")
        return spy(args, *a, **kw)
    monkeypatch.setattr(hostexec.subprocess, "Popen", broken)
    monkeypatch.setattr(hostexec.rundir, "_git", lambda *a, **k: None)
    assert gate.ask(ASK) == {"ok": False, "error": hostexec.INTERNAL}
    assert len(on.names()) == 1 and scratch_log(gate)[-1]["reason"] == "check_not_passed"


def test_removal_never_crosses_into_another_filesystem(tmp_path):
    (tmp_path / "m").mkdir()
    (tmp_path / "m" / "f").write_text("x")
    fd = os.open(tmp_path, os.O_RDONLY)
    try:
        dev = os.fstat(fd).st_dev
        assert hostexec._remove_tree(fd, "m", 0, dev + 1) is False and (tmp_path / "m" / "f").exists()
        assert hostexec._remove_tree(fd, "m", 0, dev) is True and not (tmp_path / "m").exists()
    finally:
        os.close(fd)


@pytest.mark.parametrize("cmd", [
    "pytest --basetemp=/tmp/x", "cd /var/tmp && make", "TMPDIR=/data make", "export TMP=x; make", "unset TMPDIR; make",
    "env -u TMPDIR make", "env -i make", "env A=1 - make", "pytest --basetemp=var/t", "pytest --basetemp $TMPDIR",
    "pytest --basetemp=$TMPDIR/../x", 'T=x; pytest --basetemp="$T/b"', "ls '/dev/shm'", "echo ${X:-/tmp}"])
def test_a_command_with_its_own_temp_is_refused(gate, on, cmd):
    gate.book(checks={REPO: [cmd, 30]})
    r = gate.ask(ASK)
    assert r["refused"] == "scratch_refused" and "check command" in r["output"] and on.ran == [] and on.names() == []


@pytest.mark.parametrize("cmd", [
    "", ".venv/bin/python -m pytest -q", 'pytest --basetemp="$TMPDIR/b"', "pytest --basetemp ${TMPDIR}/b", "ls src/tmp ./tmp ~/tmp",
    "T=$(mktemp -d); make", "ls ${TMPDIR:-/tmp}", "env A=1 make -i", "echo $TMP $TEMP", "ls /tmpl /var/tmpx", "MY_TMP=1 make"])
def test_other_commands_are_left_alone(cmd):
    assert scratch.own_temp(cmd) is None


def test_the_gateway_checks_the_section_at_startup(gate, on, monkeypatch):
    gateway._check_config()
    docs = gate.home / "Documents" / "r"
    docs.mkdir(parents=True)
    git(docs, "init", "-q")
    cfg = json.loads(gateway.CONFIG.read_text())

    def host(cmd):
        cfg["workspaces"] = {"cl": {"mode": "host", "repos": {"r": {"source": str(docs), "check_cmd": cmd}}}}
        gateway.CONFIG.write_text(json.dumps(cfg))
    host("pytest -q")
    gateway._check_config()
    host("pytest --basetemp=/tmp/x")
    with pytest.raises(SystemExit, match="repo r: the check command names a shared temporary directory"):
        gateway._check_config()
    del cfg["check_scratch"]
    host("pytest --basetemp=/tmp/x")
    gateway._check_config()                                                          # tắt: lệnh như trước vẫn được
    for patch in ({"root": str(gate.tmp / "none")}, {"check_inodes": 0}):
        on.config(**patch)
        with pytest.raises(SystemExit, match="^check_scratch: "):
            gateway._check_config()
