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

    pinned, book = {}, gate.book

    def booked(**patch):
        """Dòng sổ như lúc nhận run: chính sách đang ghim nằm ở cả inputs lẫn host."""
        book(**{**pinned, **patch, "inputs": {**pinned, **patch.get("inputs", {})}})
    gate.book = booked

    def pin(text):
        pinned["check_scratch"] = text
        booked()

    def config(**patch):
        section = {"root": str(root), **NUMBERS, **patch}
        gateway.CONFIG.write_text(json.dumps({"check_scratch": section}))
        pin(json.dumps(section, sort_keys=True))

    def space(monkey=monkeypatch, **patch):
        v = {"f_flag": 0, "f_frsize": 1, "f_blocks": 10**9, "f_bavail": 10**8, "f_files": 10**6, "f_favail": 10**5, **patch}
        monkey.setattr(os, "fstatvfs", lambda fd: SimpleNamespace(**v))
    fs(), config(), space()
    return SimpleNamespace(root=root, ran=ran, fs=fs, config=config, pin=pin, pinned=pinned, book=book, space=space, names=lambda: sorted(os.listdir(root)))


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
    ("relative", "is not valid"): lambda g, on: on.config(root="s"),
    ("dot dot", "is not valid"): lambda g, on: on.config(root=f"{on.root}/../s"),
    ("too long", "is not valid"): lambda g, on: on.config(root=_mkdir(g.tmp / ("a" * 64))),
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
    ("extra key", "is not valid"): lambda g, on: on.config(reserve=1),
    ("bool", "is not valid"): lambda g, on: on.config(check_inodes=True),
    ("zero", "is not valid"): lambda g, on: on.config(check_bytes=0),
    ("negative", "is not valid"): lambda g, on: on.config(reserve_inodes=-1),
    ("null section", "is not valid"): lambda g, on: on.pin("null"),
    ("missing key", "is not valid"): lambda g, on: on.pin(json.dumps({"root": str(on.root)})),
    ("not JSON", "is not valid"): lambda g, on: on.pin("{"),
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


def test_a_run_admitted_without_scratch_never_reads_the_config(gate, on, monkeypatch):
    """Run cũ hay lúc tắt: tệp cấu hình hỏng, không đọc được hay mới bật về sau đều không đụng tới lệnh kiểm."""
    def broken():
        raise OSError(13, "EACCES")
    monkeypatch.setattr(gateway, "_raw_config", broken)
    on.pinned.clear()
    gate.book(checks={REPO: ["echo t=$TMPDIR; : /tmp/x", 30]})
    r = gate.ask({**ASK, "check_scratch": {"root": str(on.root)}})
    assert set(r) == SEVEN | {"ok"} and r["exit_code"] == 0 and r["output"] == "t=\n" and on.names() == []
    assert on.ran[0][1]["env"] == hostexec.claude_env(os.environ, None, "branch")
    assert [x["job"] for x in gate.log_lines()] == ["check"]


def test_the_pinned_policy_outlives_a_config_change(gate, on):
    gateway.CONFIG.write_text("{")
    assert "scratch" in gate.ask(ASK) and len(on.names()) == 1
    gateway.CONFIG.write_text("{}")
    assert "scratch" in gate.ask(ASK) and len(on.names()) == 2


GOOD = json.dumps({"root": "/var/tmp/x", **NUMBERS})


@pytest.mark.parametrize("inputs, host", [
    ({"check_scratch": GOOD}, {}), ({}, {"check_scratch": GOOD}),
    ({"check_scratch": GOOD}, {"check_scratch": GOOD + " "}), ({"check_scratch": GOOD}, {"check_scratch": None}),
    ({"check_scratch": None}, {"check_scratch": None}), ({"check_scratch": ""}, {"check_scratch": ""}),
    ({"check_scratch": {}}, {"check_scratch": {}}), ({"check_scratch": "[" * 20000}, {"check_scratch": "[" * 20000})])
def test_an_inconsistent_or_malformed_pin_starts_nothing(gate, on, wf, inputs, host):
    on.book(inputs=inputs, **host)
    r = gate.ask(ASK)
    assert r["refused"] == "scratch_refused" and "pinned" in r["output"] and on.ran == [] and on.names() == []
    never_approved(wf, r, gate.head, "scratch_refused")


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
    for s in (x, y):
        hostexec._keep_scratch(s, RUN, "")
    assert [(on.root / n / "f").read_text() for n in on.names()] == ["mine\n"] * 2


def swept_unit(gate, monkeypatch) -> None:
    cg = _fake_cgroup(gate.tmp, monkeypatch, "agent-bridge-exec@7-1234-1000.service")
    _list(cg / "cgroup.procs", os.getpid())


def test_work_handed_to_an_outside_service_still_has_its_scratch(gate, on, monkeypatch):
    """Lệnh trả 0, nhóm và cgroup của cổng đều trống, nhưng việc đã giao cho một dịch vụ ngoài (như dockerd hay systemd;
    ở đây là một tiến trình của test, nhận đường dẫn qua fifo) vẫn dùng scratch: cổng không thấy nó nên không được xoá."""
    swept_unit(gate, monkeypatch)
    other = on.root / "c-00000000000a"
    other.mkdir()
    (other / "f").write_text("x")
    os.mkfifo(gate.tmp / "q")
    service = subprocess.Popen(["sh", "-c", 'read -r d < "$0"; read -r go; echo late > "$d/late"', str(gate.tmp / "q")],
                               stdin=subprocess.PIPE, text=True, start_new_session=True)
    try:
        gate.book(checks={REPO: ['echo "$TMPDIR" > "$HOME/../q"', 5]})
        r = gate.ask(ASK)
        assert r["exit_code"] == 0
        service.communicate("go\n", timeout=3)
    finally:
        service.kill()
        service.wait()
    mine = on.root / r["scratch"]["name"]
    assert service.returncode == 0 and (mine / "late").read_text() == "late\n"
    assert on.names() == sorted([other.name, mine.name]) and (other / "f").read_text() == "x"
    first, last = scratch_log(gate)
    assert (first["state"], last["state"], last["reason"]) == ("allocated", "kept", "outside_work_not_ruled_out")
    assert first["scratch"] == last["scratch"] == mine.name and first["free"] == r["scratch"]["before"]
    assert str(on.root) not in json.dumps([first, last])


@pytest.mark.parametrize("cmd, limit, reason", [
    ("exit 3", 30, "check_not_passed"), ("sleep 30", 1, "check_not_passed"), ("true", 30, "outside_work_not_ruled_out"),
    ('mv "$TMPDIR" "$TMPDIR/../c-00000000000b"; mkdir "$TMPDIR"', 30, "directory_replaced")])
def test_every_directory_is_kept_with_its_reason(gate, on, cmd, limit, reason):
    gate.book(checks={REPO: [f'echo kept > "$TMPDIR/f"; {cmd}', limit]})
    r = gate.ask(ASK)
    assert (scratch_log(gate)[-1]["state"], scratch_log(gate)[-1]["reason"]) == ("kept", reason)
    assert r["scratch"]["name"] in on.names() and [p.read_text() for p in on.root.glob("*/f")] == ["kept\n"]


def test_a_cancelled_check_keeps_the_directory(gate, on, monkeypatch):
    monkeypatch.setattr(hostexec, "WATCH_EVERY", 0.05)
    gate.book(checks={REPO: ["sleep 30", 30]})
    held = []
    r = hostexec.check(runs.book_read(gateway.BOOK, RUN), REPO, lambda: False, held)
    assert r["ended"] is True and r["exit_code"] is None
    hostexec._keep_scratch(held[0], RUN, "")
    assert scratch_log(gate)[-1]["reason"] == "check_not_passed" and on.names() == [held[0].name]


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
