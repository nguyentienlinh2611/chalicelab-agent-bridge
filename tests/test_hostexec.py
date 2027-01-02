"""Cổng chạy lệnh (hostexec): bốn việc chỉ cho run `host` đã duyệt còn hạn. Cổng chạy trong một luồng trên
`socket.socketpair()`; STATE, HOME, repo và sổ đều là thư mục tạm. Không test nào mở systemd, CAO hay claude thật."""
import errno
import fcntl
import json
import os
import select
import signal
import socket
import struct
import subprocess
import sys
import termios
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from local_push import Unsafe, _git, _inside, _plain_repo, _source, local_push

from agent_bridge import finalize, gateway, hostexec, rundir, runs, telegram

T0 = 1_800_000_000.0
RUN = "wf-1"
REPO = "chalicelab-workspace"
SID = "3f1c2a4e-5b6d-4e7f-8a9b-0c1d2e3f4a5b"
TID = "ab12cd34"
CL = Path("/opt/claude/claude")
P = Path("/state/run/hostexec/wf-1.d/ab12cd34.prompt")
BOX_PROMPT = f"/home/agent/.aws/cli-agent-orchestrator/tmp/{TID}.prompt"
GOOD = ["--permission-mode", "auto", "--session-id", SID, "--model", "claude-opus-5-5", "--effort", "high",
        "--append-system-prompt-file", BOX_PROMPT]
# Đầu vào đã duyệt của run trong sổ: cổng ghim model, mức suy luận và số vòng của phiên người làm theo chúng.
INPUTS = {"objective": "x", "executor_model": "claude-opus-5-5", "executor_effort": "high", "max_rounds": 2}
PIN = {"model": "claude-opus-5-5", "effort": "high"}
_RUNS_ROOT: list[Path] = []      # thư mục run của test đang chạy, cho no_process_left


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


def no_process_left(r, wait: float = 3.0) -> bool:
    """Không tiến trình nào của người dùng này còn có cwd trong thư mục run của test (đọc /proc, không pgrep)."""
    roots = [str(x) for x in _RUNS_ROOT]
    deadline = time.monotonic() + wait
    while True:
        alive = []
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                cwd = os.readlink(f"/proc/{pid}/cwd")
            except OSError:
                continue
            if any(cwd == x or cwd.startswith(x + "/") for x in roots):
                alive.append(pid)
        if not alive:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def read_frames(data: bytes) -> list[tuple[bytes, bytes]]:
    out = []
    while data:
        kind, n = struct.unpack(">cI", data[:5])
        out.append((kind, data[5:5 + n]))
        data = data[5 + n:]
    return out


@pytest.fixture
def entry_patch():
    return {}


@pytest.fixture
def gate(tmp_path, monkeypatch, entry_patch):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.invalid\n[init]\n\tdefaultBranch = main\n"
                                     "[commit]\n\tgpgsign = false\n[tag]\n\tgpgsign = false\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    st = tmp_path / "state"
    st.mkdir()
    monkeypatch.setattr(hostexec, "STATE", st)
    monkeypatch.setattr(hostexec, "SOCK_DIR", st / "exec")
    monkeypatch.setattr(hostexec, "SOCK", st / "exec" / "exec.sock")
    for mod, log, priv in ((hostexec, "LOG", "PRIVATE"), (finalize, "GATE_LOG", "CHAIN_LOCKS")):
        monkeypatch.setattr(mod, log, st / "run" / "hostexec.log")
        monkeypatch.setattr(mod, priv, st / "run" / "hostexec")
    monkeypatch.setattr(gateway, "BOOK", st / "gateway" / "runs")
    monkeypatch.setattr(gateway, "RESULTS", st / "home" / "results")
    monkeypatch.setattr(runs, "RUNS_ROOT", tmp_path / "runs")
    monkeypatch.setattr(rundir, "containers", lambda: ["c-a"])
    _RUNS_ROOT[:] = [tmp_path / "runs"]
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", "-q", str(origin), str(seed)], check=True, capture_output=True)
    base = commit(seed, {"README.md": "hello\n", "src/app.py": "print(1)\n"}, "base")
    local_push(seed, tmp_path, "main")
    source = tmp_path / "source"
    subprocess.run(["git", "clone", "-q", str(origin), str(source)], check=True, capture_output=True)
    run_dir = runs.RUNS_ROOT / RUN
    repos = {REPO: {"source": str(source), "base": base}}
    rundir.create(run_dir, repos, f"agent/{RUN}")
    wt = run_dir / REPO
    head = commit(wt, {"NEW.md": "new\n"}, "agent work")
    ws = st / "workspaces" / "cl"
    ws.mkdir(parents=True)

    def book(**patch):
        if patch.get("mode") == "box":
            runs.book_write(gateway.BOOK, RUN, workspace="cl", inputs={"objective": "x"}, chain=RUN, now=T0 - 10)
            return
        inputs = {**INPUTS, **patch.pop("inputs", {})}      # mức giao của run nằm ở inputs.deliver
        host = {"repos": repos, "primary": REPO, "run_dir": str(run_dir), "branch": f"agent/{RUN}",
                "checks": {REPO: ["true", 60]}, "source_before": {REPO: rundir.source_state(source)},
                "containers_before": ["c-a"], "remote_refs_before": None, "git_global_before": None}
        runs.book_write(gateway.BOOK, RUN, workspace="cl", inputs=inputs, chain=RUN, now=T0 - 10,
                        host=host)
        if patch:
            with runs.lock(gateway.BOOK):
                runs.book_update(gateway.BOOK, RUN, **patch)

    def ask(header: dict, raw: bytes | None = None) -> dict:
        a, b = socket.socketpair()
        out: dict = {}
        t = threading.Thread(target=lambda: out.setdefault("rc", hostexec.serve(b, now=lambda: T0)))
        t.start()
        a.sendall(raw if raw is not None else (json.dumps(header) + "\n").encode())
        a.shutdown(socket.SHUT_WR)
        a.settimeout(60)
        data = b""
        while chunk := a.recv(65536):
            data += chunk
        a.close()
        t.join(60)
        assert not t.is_alive()
        if header.get("job") == "claude":
            frames = read_frames(data)
            errors = [p.decode() for k, p in frames if k == b"E"]
            return {"ok": not errors, "error": errors[0] if errors else None, "frames": frames, "rc": out["rc"]}
        return json.loads(data)

    review = ws / "review"

    def plant_symlink(where: str, target: Path) -> None:
        if where == "workspace":
            os.rmdir(ws)
            ws.symlink_to(target, target_is_directory=True)
            return
        if where == "review":
            review.symlink_to(target, target_is_directory=True)
            return
        review.mkdir(exist_ok=True)
        (ws / where).symlink_to(target)

    def log_lines() -> list[dict]:
        p = st / "run" / "hostexec.log"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    if entry_patch is not None:
        book(**entry_patch)
    return SimpleNamespace(tmp=tmp_path, home=home, state=st, origin=origin, source=source, base=base, head=head,
                           run_dir=run_dir, wt=wt, ws=ws, review=review, book=book, ask=ask,
                           plant_symlink=plant_symlink, log_lines=log_lines)


def hold_chain_lock(gate, chain: str = RUN, seconds: float = 30) -> subprocess.Popen:
    """Một tiến trình khác giữ khoá chuỗi (flock theo tệp mở: phải là tiến trình hay tệp mở khác)."""
    lock = gate.state / "run" / "hostexec" / f"{chain}.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    code = ("import fcntl,os,sys,time\n"
            "fd=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT,0o600)\n"
            "fcntl.flock(fd,fcntl.LOCK_EX)\n"
            "sys.stdout.write('held\\n');sys.stdout.flush()\n"
            "time.sleep(float(sys.argv[2]))\n")
    p = subprocess.Popen([sys.executable, "-c", code, str(lock), str(seconds)], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline() == "held\n"
    return p


# ---------------------------------------------------------------- authorise

@pytest.mark.parametrize("entry_patch, job, error", [
    (None, "snapshot", "unknown run"),                               # không có trong sổ (H7)
    ({"mode": "box"}, "claude", "not a host run"),
    ({"running_until": T0 - 1}, "check", "run is not running"),      # quá hạn đồng hồ
    ({"finalized_at": T0 - 1}, "claude", "run is not running"),
])
def test_jobs_refuse_unknown_box_expired_and_finalized_runs(gate, entry_patch, job, error):
    assert gate.ask({"v": 1, "job": job, "run_id": "wf-1", "repo": "r"})["error"].startswith(error)


def test_finish_is_served_after_the_mark_expired(gate):     # nhưng chỉ finish
    gate.book(running_until=T0 - 1)
    assert gate.ask({"v": 1, "job": "finish", "run_id": "wf-1"})["ok"] is True


@pytest.mark.parametrize("raw", [b"not json\n", b"[1]\n", b'{"v": 2, "job": "finish", "run_id": "wf-1"}\n',
                                 b'{"v": 1, "job": "shell", "run_id": "wf-1"}\n',
                                 b'{"v": 1, "job": "finish", "run_id": "../x"}\n',
                                 b'{"v": 1, "job": "finish", "run_id": "wf-1", "pad": "' + b"x" * 70000 + b'"}\n',
                                 b'{"v": true, "job": "finish", "run_id": "wf-1"}\n',
                                 b'{"v": 1, "job": "finish", "run_id": "wf-1"}'])  # không có dòng mới
def test_a_bad_header_is_refused_without_touching_the_run(gate, raw):
    r = gate.ask({"job": "finish"}, raw=raw)
    assert r["ok"] is False and r["error"] in ("bad request", "unknown job", "unsupported protocol version")
    assert runs.book_read(gateway.BOOK, RUN)["host"]["finalized_at"] is None


def test_header_has_one_deadline_for_the_whole_line(gate, monkeypatch):
    """Slowloris: một byte mỗi 0,1 giây không kéo dài hạn đọc header; hạn tính cho cả dòng, không cho từng recv."""
    monkeypatch.setattr(hostexec, "HEADER_TIMEOUT", 0.6)
    a, b = socket.socketpair()
    out: dict = {}
    t = threading.Thread(target=lambda: out.setdefault("rc", hostexec.serve(b, now=lambda: T0)), daemon=True)
    t0 = time.monotonic()
    t.start()
    try:
        for byte in b'{"v": 1, "job": "finish", "run_id": "wf-1"':
            if not t.is_alive():
                break
            try:
                a.sendall(bytes([byte]))
            except OSError:
                break
            time.sleep(0.1)
        t.join(5)
        took = time.monotonic() - t0
        a.settimeout(5)
        data = b""
        try:
            while chunk := a.recv(65536):
                data += chunk
        except ConnectionResetError:    # còn một byte chưa đọc khi `serve` đóng: câu trả lời vẫn tới trước lỗi này
            pass
    finally:
        a.close()
    assert not t.is_alive() and took < 2.0, took
    assert json.loads(data) == {"ok": False, "error": "bad request"} and out["rc"] == 1
    assert runs.book_read(gateway.BOOK, RUN)["host"]["finalized_at"] is None


# ---------------------------------------------------------------- argv, lời nhắc, môi trường

@pytest.mark.parametrize("argv", [
    ["--dangerously-skip-permissions"], ["--permission-mode", "bypassPermissions"], ["--permission-mode=auto"],
    ["--permission-mode", "acceptEdits"], ["--mcp-config", "/x"], ["--agent", "a"], ["--resume", "s"],
    ["--settings", "{}"], ["--add-dir", "/"], ["-p", "x"], ["--model", "opus;id"], ["--disallowedTools", "Bash"],
    ["--append-system-prompt-file", "/home/agent/.ssh/id"], [],                      # thiếu --permission-mode auto
])
def test_claude_argv_is_rebuilt_from_an_allowlist(argv):
    with pytest.raises(hostexec.Refused):
        hostexec.build_argv(["--permission-mode", "auto", *argv] if argv[:1] != ["--permission-mode"] and argv
                            else argv, claude=CL, prompt_copy=P, terminal_id="ab12cd34", **PIN)
    ok = hostexec.build_argv(GOOD, claude=CL, prompt_copy=P, terminal_id="ab12cd34", **PIN)
    assert ok[-2:] == ["--settings", hostexec.SETTINGS_JSON] and "bypassPermissions" not in " ".join(ok)
    assert ok[ok.index("--append-system-prompt-file") + 1] == str(P)


def good_without(flag: str) -> list[str]:
    out = list(GOOD)
    if flag in out:
        i = out.index(flag)
        del out[i:i + 2]
    return out


@pytest.mark.parametrize("bad", [
    ["--dangerously-skip-permissions"], ["--allow-dangerously-skip-permissions"], ["bypassPermissions"],
    ["--permission-mode=bypassPermissions"], ["--model=claude-opus-5-5"], ["--mcp-config", "/x"],
    ["--strict-mcp-config"], ["--agent", "host"], ["--resume", SID], ["--settings", "{}"], ["--add-dir", "/"],
    ["-p", "x"], ["--print"], ["hello"], ["--disallowedTools", "Bash"], ["--effort", "ultra"],
    ["--permission-mode", "acceptEdits"], ["--permission-mode", "default"],
    ["--fallback-model", "a b"], ["--model", "x" * 65], ["--session-id", "not-a-uuid"],
    ["--session-id", "3F1C2A4E-5B6D-4E7F-8A9B-0C1D2E3F4A5B"],                           # không phải dạng chuẩn
    ["--session-id", "3f1c2a4e-5b6d-1e7f-8a9b-0c1d2e3f4a5b"],                           # uuid1
    ["--append-system-prompt-file", BOX_PROMPT + "x"], ["--model"],                     # thiếu giá trị
    ["--fallback-model", "bypassPermissions"], ["--fallback-model", "--dangerously-skip-permissions"],  # khớp MODEL
    ["--fallback-model", "xbypassPermissions"], ["--model", "bypassPermissions-x"],   # chữ con, không chỉ nguyên chữ
    ["--fallback-model", "--allow-dangerously-skip-permissions"],
    ["--fallback-model", "claude-x"],                   # không có ô duyệt cho model dự phòng: luôn từ chối
    ["--model", "claude-other"], ["--effort", "low"],   # khác giá trị đã duyệt
    ["--model", "-claude-opus-5-5"],
])
def test_each_bad_part_is_refused_on_its_own(bad):
    """Mỗi ca là GOOD bỏ đúng cờ đó (nếu có) rồi thêm phần sai: lời từ chối đến từ chính phần sai, không từ việc lặp
    cờ. Bỏ phần sai thì argv qua."""
    if bad[0] != "--permission-mode":                   # cờ bắt buộc: bỏ nó đi thì argv không qua
        hostexec.build_argv(good_without(bad[0]), claude=CL, prompt_copy=P, terminal_id=TID, **PIN)
    with pytest.raises(hostexec.Refused) as e:
        hostexec.build_argv(good_without(bad[0]) + bad, claude=CL, prompt_copy=P, terminal_id=TID, **PIN)
    assert str(e.value).startswith("flag not allowed: ") and len(str(e.value)) <= len("flag not allowed: ") + 40


@pytest.mark.parametrize("flag", ["--permission-mode", "--session-id", "--model", "--effort",
                                  "--append-system-prompt-file"])
def test_a_flag_given_twice_is_refused(flag):
    i = GOOD.index(flag)
    with pytest.raises(hostexec.Refused, match="flag not allowed"):
        hostexec.build_argv(GOOD + GOOD[i:i + 2], claude=CL, prompt_copy=P, terminal_id=TID, **PIN)


def test_argv_order_and_defaults():
    out = hostexec.build_argv(["--permission-mode", "auto"], claude=CL, prompt_copy=P, terminal_id=TID,
                              model="", effort="")
    assert out[:3] == [str(CL), "--permission-mode", "auto"] and out[3] == "--session-id"
    import uuid
    assert uuid.UUID(out[4]).version == 4                       # CAO không gửi: cổng tự sinh
    assert out[5:] == ["--append-system-prompt-file", str(P), "--settings", hostexec.SETTINGS_JSON]
    full = hostexec.build_argv(GOOD, claude=CL, prompt_copy=P, terminal_id=TID, **PIN)
    assert full == [str(CL), "--permission-mode", "auto", "--session-id", SID, "--model", "claude-opus-5-5",
                    "--effort", "high", "--append-system-prompt-file", str(P), "--settings", hostexec.SETTINGS_JSON]
    for tid in ("../../x", "AB12CD34", "ab12cd3"):       # không có cờ lời nhắc: chỉ kiểm terminal mới chặn được
        with pytest.raises(hostexec.Refused, match="terminal not allowed"):
            hostexec.build_argv(["--permission-mode", "auto"], claude=CL, prompt_copy=P, terminal_id=tid, **PIN)


@pytest.mark.parametrize("model, effort", [("", ""), ("claude-opus-5-5", ""), ("", "high"),
                                           ("claude-sonnet-5", "high"), ("claude-opus-5-5", "max")])
def test_model_and_effort_are_pinned_to_the_approved_inputs(model, effort):
    """Mục 1: `--model`/`--effort` phải đúng bằng giá trị đã duyệt, và vắng mặt khi giá trị đã duyệt rỗng. Hộp không
    đổi được model hay mức suy luận mà Linh đã duyệt (chi phí và hạn mức)."""
    with pytest.raises(hostexec.Refused, match="flag not allowed"):
        hostexec.build_argv(GOOD, claude=CL, prompt_copy=P, terminal_id=TID, model=model, effort=effort)
    out = hostexec.build_argv(["--permission-mode", "auto", *(["--model", model] if model else []),
                               *(["--effort", effort] if effort else [])],
                              claude=CL, prompt_copy=P, terminal_id=TID, model=model, effort=effort)
    assert (model in out) == bool(model) and (effort in out) == bool(effort)


def state_with(tmp: Path, make: str) -> Path:
    st = tmp / "st"
    d = st / "home" / ".aws" / "cli-agent-orchestrator" / "tmp"
    if make == "dir_symlink_in_path":
        real = tmp / "elsewhere" / "cli-agent-orchestrator" / "tmp"
        real.mkdir(parents=True)
        (real / f"{TID}.prompt").write_text("hijacked")
        (st / "home").mkdir(parents=True)
        (st / "home" / ".aws").symlink_to(tmp / "elsewhere", target_is_directory=True)
        return st
    d.mkdir(parents=True, exist_ok=True)
    if make == "symlink_to_secret":
        (tmp / "secret").write_text("TOKEN=x")
        (d / f"{TID}.prompt").symlink_to(tmp / "secret")
    elif make == "fifo":
        os.mkfifo(d / f"{TID}.prompt")
    elif make == "too_big":
        (d / f"{TID}.prompt").write_bytes(b"x" * (hostexec.PROMPT_MAX + 1))
    elif make == "ok":
        (d / f"{TID}.prompt").write_text("You are the executor.\n")
    return st


@pytest.mark.parametrize("make", ["symlink_to_secret", "fifo", "too_big", "dir_symlink_in_path", "missing"])
def test_prompt_file_is_copied_without_following_links(tmp_path, make):   # Review Focus 1
    with pytest.raises(hostexec.Refused):
        hostexec.copy_prompt(state_with(tmp_path, make), "ab12cd34", tmp_path / "out")
    assert not (tmp_path / "out" / "ab12cd34.prompt").exists()


def test_prompt_file_copy_is_private(tmp_path):
    out = hostexec.copy_prompt(state_with(tmp_path, "ok"), TID, tmp_path / "out")
    assert out == tmp_path / "out" / f"{TID}.prompt" and out.read_text() == "You are the executor.\n"
    assert os.stat(out).st_mode & 0o777 == 0o600
    out2 = hostexec.copy_prompt(state_with(tmp_path, "ok"), TID, tmp_path / "out")     # lần hai ghi đè, không hỏng
    assert out2 == out and sorted(os.listdir(tmp_path / "out")) == [f"{TID}.prompt"]


def test_claude_env_is_built_by_the_gate_not_the_box():
    env = hostexec.claude_env({"HOME": "/h", "PATH": "/p", "LD_PRELOAD": "x", "CLAUDE_CODE_OAUTH_TOKEN": "t"}, "evil")
    assert env["HOME"] == "/h" and "LD_PRELOAD" not in env and "CLAUDE_CODE_OAUTH_TOKEN" not in env
    assert env["TERM"] == "xterm-256color" and env["CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN"] == "1"


BLOCK_KEYS = {"GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0"}


def test_claude_env_has_the_fixed_values():
    base = {n: f"v-{n}" for n in hostexec.ENV_NAMES} | {"GIT_CONFIG_COUNT": "5", "GIT_CONFIG_KEY_0": "x",
                                                        "TERM": "dumb"}
    env = hostexec.claude_env(base, "tmux-256color")
    assert {k: env[k] for k in hostexec.ENV_NAMES} == {n: f"v-{n}" for n in hostexec.ENV_NAMES}
    assert env["TERM"] == "tmux-256color" and env["DISABLE_AUTOUPDATER"] == "1"
    assert env["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"] == "1"
    assert env["GIT_CONFIG_COUNT"] == "1" and env["GIT_CONFIG_KEY_0"] == "remote.origin.pushurl"
    assert env["GIT_CONFIG_VALUE_0"] == "/nonexistent/agent-bridge-no-push"
    fixed = set(hostexec.ENV_NAMES) | {"TERM", "DISABLE_AUTOUPDATER", "CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN",
                                       "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"}
    assert set(env) == fixed | BLOCK_KEYS
    assert hostexec.claude_env(base, "tmux-256color", "branch") == env              # mặc định là mức branch
    assert "XDG_RUNTIME_DIR" not in hostexec.claude_env({"HOME": "/h"}, None)        # thiếu thì không bịa
    # mức pr (spec 18.3): không còn URL push chết, và các biến GIT_CONFIG_* của cổng cũng không lọt sang
    pr = hostexec.claude_env(base, "tmux-256color", "pr")
    assert set(pr) == fixed and {k: v for k, v in env.items() if k not in BLOCK_KEYS} == pr


@pytest.mark.parametrize("level", ["Merge", "PR", "pr ", "", None, 1, True, ["pr"], {"pr": 1}])
def test_claude_env_blocks_the_push_for_every_level_but_pr_and_merge(level):
    assert BLOCK_KEYS <= set(hostexec.claude_env({"HOME": "/h"}, None, level))


@pytest.mark.parametrize("entry, level", [
    ({"inputs": {"deliver": "pr"}}, "pr"), ({"inputs": {"deliver": "branch"}}, "branch"),
    ({"inputs": {}}, "branch"), ({}, "branch"), ({"inputs": None}, "branch"), ({"inputs": "pr"}, "branch"),
    ({"inputs": ["deliver", "pr"]}, "branch"), ({"deliver": "pr"}, "branch"), ({"host": {"deliver": "pr"}}, "branch"),
    ({"inputs": {"deliver": "merge"}}, "merge"), ({"inputs": {"deliver": "PR"}}, "branch"),
    ({"inputs": {"deliver": "Merge"}}, "branch"), ({"inputs": {"deliver": ["merge"]}}, "branch"),
    ({"inputs": {"deliver": " pr"}}, "branch"), ({"inputs": {"deliver": ["pr"]}}, "branch"),
    ({"inputs": {"deliver": None}}, "branch"), ({"inputs": {"deliver": True}}, "branch"),
    ({"inputs": {"max_deliver": "pr"}}, "branch"), (None, "branch"), ("pr", "branch"),
])
def test_the_level_comes_from_the_approved_inputs_of_the_book_entry(entry, level):
    """Mức giao là `inputs.deliver` của dòng sổ run (thứ gateway ghi lúc Linh duyệt). Chỉ đúng chữ `pr` hay `merge` mới
    bỏ URL push chết; thiếu, sai kiểu hay mức khác đều tính là `branch`."""
    assert hostexec.deliver_level(entry) == level


def test_merge_level_lifts_the_dead_push_url():
    assert not BLOCK_KEYS & set(hostexec.claude_env({"HOME": "/h"}, None, "merge"))


def push_with(gate, env: dict, ref: str) -> subprocess.CompletedProcess:
    """`git push` thật từ worktree của run tới remote `file://`, bằng đúng môi trường cổng dựng. Mọi lệnh git xác minh
    trước push chạy bằng chính env đó: env của tiến trình pytest (có thể mang `PUSH_BLOCK`) không nói gì về đích của lệnh
    được kiểm. Không bỏ biến nào khỏi `env`, chỉ thêm hai giới hạn. Không chứng minh được đích là bare repo của test hay
    URL chết của lớp chặn thì `Unsafe`, không push."""
    git(gate.source, "remote", "set-url", "origin", gate.origin.as_uri())
    limits = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_ALLOW_PROTOCOL": "file"}
    env = {**env, **limits}
    block = hostexec.PUSH_BLOCK if any(k in env for k in hostexec.PUSH_BLOCK) else {}
    if env.get("HOME") != str(gate.home) or {k: v for k, v in env.items() if k.startswith("GIT_")} != limits | block:
        raise Unsafe("not an isolated test environment")
    _source(_inside(str(gate.wt), gate.tmp), gate.tmp, env)
    bare = _inside(str(gate.origin), gate.tmp)
    _plain_repo(bare)
    seen = _git(f"--git-dir={bare}", "rev-parse", "--is-bare-repository", "--path-format=absolute",
                "--absolute-git-dir", "--git-common-dir", env=env).splitlines()
    if os.path.lexists(bare / ".git") or seen != ["true", str(bare), str(bare)]:
        raise Unsafe(f"not a bare repository: {bare}")
    url = block.get("GIT_CONFIG_VALUE_0", bare.as_uri())
    urls = _git("-C", str(gate.wt), "remote", "get-url", "--push", "--all", "origin", env=env).splitlines()
    if urls != [url] or (block and os.path.lexists(url)):
        raise Unsafe(f"unexpected push destination: {urls}")
    return subprocess.run(["git", "-C", str(gate.wt), "push", "origin", f"HEAD:refs/heads/{ref}"],
                          env=env, capture_output=True, stdin=subprocess.DEVNULL)


def test_push_from_the_claude_env_fails_at_branch_and_works_at_pr(gate):
    before = git(gate.origin, "for-each-ref")
    base = {"HOME": str(gate.home), "PATH": "/usr/bin:/bin"}
    dead = hostexec.PUSH_BLOCK["GIT_CONFIG_VALUE_0"].encode()
    for level in ((), ("branch",), ("Pr",)):                       # mặc định, branch và một mức sai
        p = push_with(gate, hostexec.claude_env(base, "xterm-256color", *level), "pushed")
        assert p.returncode != 0 and dead in p.stderr and git(gate.origin, "for-each-ref") == before, p.stderr
    for level in ("pr", "merge"):
        ok = push_with(gate, hostexec.claude_env(base, "xterm-256color", level), f"agent/{level}")
        assert ok.returncode == 0, ok.stderr
        assert git(gate.origin, "rev-parse", f"refs/heads/agent/{level}") == gate.head      # bài thử có cắn


@pytest.mark.parametrize("ambient", [{}, hostexec.PUSH_BLOCK], ids=["ordinary", "inherited"])
def test_the_push_fixture_ignores_the_block_of_the_parent_process(tmp_path, ambient):
    """Lệnh kiểm của mức `branch` chạy pytest với `PUSH_BLOCK` trong env. Chạy lại test push ở trên trong tiến trình con,
    env dựng tường minh, có và không có lớp chặn: env của tiến trình pytest này không bị sửa."""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), **ambient}
    node = f"{__file__}::test_push_from_the_claude_env_fails_at_branch_and_works_at_pr"
    p = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        f"--basetemp={tmp_path / 'child'}", node], env=env, cwd=Path(__file__).parents[1],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30)
    assert p.returncode == 0, p.stdout + p.stderr


@pytest.mark.parametrize("via", ["env", "config"])
def test_the_push_fixture_refuses_another_destination(gate, via):
    """Đích khác bare repo của test, dù đến từ env hay từ config của repo: không push."""
    other = gate.tmp / "other.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(other)], check=True)
    env = hostexec.claude_env({"HOME": str(gate.home), "PATH": "/usr/bin:/bin"}, "xterm-256color", "pr")
    if via == "env":
        env |= {**hostexec.PUSH_BLOCK, "GIT_CONFIG_VALUE_0": str(other)}
    else:
        git(gate.source, "config", "remote.origin.pushurl", str(other))
    with pytest.raises(Unsafe):
        push_with(gate, env, "pushed")
    assert not git(other, "for-each-ref")


def test_settings_json_has_no_hook_left():
    """Spec 18.2: cầu nối không còn xét từng lệnh. Còn lại: tắt điều khiển từ xa, tắt thông báo đẩy và khoá chế độ bỏ
    qua quyền (`--permission-mode auto` do `build_argv` bắt buộc)."""
    assert json.loads(hostexec.SETTINGS_JSON) == {"remoteControlAtStartup": False, "agentPushNotifEnabled": False,
                                                  "permissions": {"disableBypassPermissionsMode": "disable"}}
    assert not hasattr(hostexec, "HOOK")


# ---------------------------------------------------------------- snapshot

@pytest.fixture
def worktree(gate):
    return gate.wt


def test_snapshot_exports_only_committed_content(gate, worktree):        # H10, 6.5
    (worktree / ".env").write_text("TOKEN=x")                            # không thuộc git
    out = gate.ask({"v": 1, "job": "snapshot", "run_id": "wf-1"})
    assert not (gate.review / "chalicelab-workspace" / ".env").exists()
    assert out["repos"]["chalicelab-workspace"]["uncommitted"] == [".env"]
    assert (gate.review / "chalicelab-workspace.diff").read_text().startswith("diff --git")
    row = out["repos"][REPO]
    assert out["ok"] is True and row["base"] == gate.base and row["head"] == gate.head and row["files_changed"] == 1
    assert row["symlinks"] == [] and row["submodules"] == []
    assert (gate.review / REPO / "NEW.md").read_text() == "new\n"
    assert (gate.review / REPO / "src" / "app.py").read_text() == "print(1)\n"
    assert (gate.review / f"{REPO}.commits").read_text() == f"{gate.head} agent work\n"
    assert os.listdir(gate.state / "run" / "hostexec" / f"{RUN}.d") == []          # không còn bản dựng hay bản cũ


def test_snapshot_replaces_the_previous_one(gate):
    gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})
    (gate.review / REPO / "planted.txt").write_text("box wrote this")
    git(gate.wt, "rm", "-q", "NEW.md")
    git(gate.wt, "commit", "-q", "-m", "drop new")
    out = gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})
    assert out["ok"] is True and not (gate.review / REPO / "NEW.md").exists()
    assert not (gate.review / REPO / "planted.txt").exists()
    assert len((gate.review / f"{REPO}.commits").read_text().splitlines()) == 2
    assert os.listdir(gate.state / "run" / "hostexec" / f"{RUN}.d") == []


@pytest.mark.parametrize("where", ["review", "review/chalicelab-workspace", "review/chalicelab-workspace.diff",
                                   "workspace"])                       # "workspace": STATE/workspaces/cl là symlink
def test_snapshot_never_writes_through_a_symlink(gate, tmp_path, where):  # Review Focus 1
    linh = tmp_path / "linh-home"; linh.mkdir(); (linh / "keep.txt").write_text("k"); before = sorted(linh.rglob("*"))
    gate.plant_symlink(where, linh)
    out = gate.ask({"v": 1, "job": "snapshot", "run_id": "wf-1"})
    assert sorted(linh.rglob("*")) == before                            # không ghi, không xoá gì ở đích
    assert (linh / "keep.txt").read_text() == "k"
    assert out["ok"] is False or where.startswith("review/")            # cấp dưới review bị dời đi, không bị đi theo
    if where.startswith("review/"):
        assert out["ok"] is True and not (gate.ws / where).is_symlink()
        assert os.listdir(gate.state / "run" / "hostexec" / f"{RUN}.d") == []       # symlink cũ đã gỡ, đích còn


def test_snapshot_refuses_a_workspace_dir_that_is_a_file(gate):
    (gate.ws / "review").write_text("not a dir")
    out = gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})
    assert out == {"ok": False, "error": "the workspace directory is not safe"}


def test_failed_export_leaves_no_partial_tree(gate, monkeypatch):
    (gate.review / REPO).mkdir(parents=True)
    (gate.review / REPO / "OLD").write_text("old")
    real = rundir.export_tree

    def broken(source, head, dest_fd):
        fd = os.open("half.txt", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644, dir_fd=dest_fd)
        os.close(fd)
        os.mkdir("deep", 0o755, dir_fd=dest_fd)
        raise rundir.RunDirError("writing the export failed")

    monkeypatch.setattr(rundir, "export_tree", broken)
    out = gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})
    assert out == {"ok": False, "error": "internal error; see the gate log"}
    assert sorted(os.listdir(gate.review)) == [REPO] and os.listdir(gate.review / REPO) == ["OLD"]
    assert os.listdir(gate.state / "run" / "hostexec" / f"{RUN}.d") == []
    monkeypatch.setattr(rundir, "export_tree", real)
    assert gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})["ok"] is True


def test_a_failed_swap_puts_the_old_entry_back(gate, monkeypatch):
    gate.review.mkdir()
    (gate.review / f"{REPO}.diff").write_text("old diff")
    real = os.rename

    def rename(src, dst, **kw):
        if src == dst == f"{REPO}.diff":            # bản mới vào review/: hỏng như khác ổ đĩa
            raise OSError(18, "cross-device")
        return real(src, dst, **kw)

    monkeypatch.setattr(hostexec.os, "rename", rename)
    out = gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})
    monkeypatch.setattr(hostexec.os, "rename", real)
    assert out == {"ok": False, "error": "internal error; see the gate log"}
    assert (gate.review / f"{REPO}.diff").read_text() == "old diff"
    assert os.listdir(gate.state / "run" / "hostexec" / f"{RUN}.d") == []


@pytest.mark.parametrize("cap, over, at", [("SNAPSHOT_MAX_FILES", 2, 3), ("SNAPSHOT_MAX_BYTES", 18, 19)])
def test_snapshot_over_the_cap_keeps_the_old_one(gate, monkeypatch, cap, over, at):
    (gate.review / REPO).mkdir(parents=True)
    (gate.review / REPO / "OLD").write_text("old")
    monkeypatch.setattr(hostexec, cap, over)                     # cây có 3 tệp, 19 byte
    out = gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})
    assert out == {"ok": False, "error": f"snapshot too large in {REPO}"}
    assert os.listdir(gate.review / REPO) == ["OLD"] and not (gate.review / f"{REPO}.diff").exists()
    monkeypatch.setattr(hostexec, cap, at)
    assert gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})["ok"] is True          # đúng trần thì qua


def test_diff_is_cut_at_the_cap(gate, monkeypatch):
    monkeypatch.setattr(hostexec, "DIFF_MAX", 40)
    gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})
    text = (gate.review / f"{REPO}.diff").read_bytes()
    assert text.startswith(b"diff --git") and text.endswith(b"\n[cut]\n") and len(text) == 40 + len(b"\n[cut]\n")


@pytest.mark.parametrize("more, cut", [(1, False), (2, True), (3, True)])
def test_a_commit_list_that_may_be_cut_says_so(gate, monkeypatch, more, cut):
    """rundir giữ tối đa LIST_MAX commit và không nói có cắt không: chạm trần là có thể còn nữa. Run có sẵn một commit."""
    monkeypatch.setattr(rundir, "LIST_MAX", 3)
    for i in range(more):
        git(gate.wt, "commit", "-q", "--allow-empty", "-m", f"c{i}")
    gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})
    lines = (gate.review / f"{REPO}.commits").read_text().splitlines()
    assert (lines[-1] == "[cut]") is cut and lines[0].endswith(f" c{more - 1}")
    assert len(lines) == min(more + 1, 3) + cut and lines.count("[cut]") == cut


def test_a_missing_run_branch_is_refused_by_repository(gate):
    git(gate.wt, "checkout", "-q", "--detach")
    git(gate.source, "branch", "-D", f"agent/{RUN}")
    out = gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})
    assert out == {"ok": False, "error": f"the run branch is missing in {REPO}"}


def test_worker_text_is_shown_plain(gate):
    commit(gate.wt, {"b.txt": "b\n"}, "evil \x1b[31mred\x1b[0m ‮subject")
    (gate.wt / "new\nline.txt").write_text("x")
    out = gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})
    commits = (gate.review / f"{REPO}.commits").read_text()
    assert "\x1b" not in commits and "\\u001b[31mred" in commits and "\\u202e" in commits
    assert out["repos"][REPO]["uncommitted"] == ["new\\u000aline.txt"]


# ---------------------------------------------------------------- check

def test_check_runs_the_approved_command_from_the_book(gate):
    gate.book(checks={"chalicelab-workspace": ["echo ran-$PWD; exit 3", 300]})
    r = gate.ask({"v": 1, "job": "check", "run_id": "wf-1", "repo": "chalicelab-workspace", "cmd": "rm -rf /"})
    assert r["exit_code"] == 3 and "ran-" in r["output"]          # khoá "cmd" của hộp bị bỏ qua
    gate.book(checks={"chalicelab-workspace": ["sleep 30 & sleep 30", 1]})
    r = gate.ask({"v": 1, "job": "check", "run_id": "wf-1", "repo": "chalicelab-workspace"})
    assert r["timed_out"] and no_process_left(r)


@pytest.mark.parametrize("cmd, before, after", [
    ("true", "head", "head"),
    ("git commit -q --allow-empty -m by-check", "head", "new"),      # chính lệnh kiểm commit thêm
    ("git checkout -q --detach HEAD~1", "head", None),               # worktree rời đầu nhánh
    ("git checkout -q --detach; git update-ref -d refs/heads/agent/wf-1", "head", None),       # nhánh mất
    ("exit 3", "head", "head")])
def test_check_reports_the_head_around_the_command(gate, cmd, before, after):
    gate.book(checks={REPO: [cmd, 30]})
    r = gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": REPO})
    want = {"head": gate.head, None: None}
    if after == "new":
        want["new"] = git(gate.wt, "rev-parse", f"refs/heads/agent/{RUN}")
        assert want["new"] != gate.head
    assert (r["head_before"], r["head_after"]) == (want[before], want[after]), r["output"]


def test_check_on_a_worktree_off_the_branch_has_no_head_before(gate):
    git(gate.wt, "checkout", "-q", "--detach", "HEAD~1")
    r = gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": REPO})
    assert r["exit_code"] == 0 and r["head_before"] is None and r["head_after"] is None


@pytest.mark.parametrize("code", [None, 128])
def test_check_head_is_unknown_when_git_does_not_answer(gate, monkeypatch, code):
    real, out = rundir._git, f"{gate.head}\n{gate.head}\n".encode()
    bad = None if code is None else subprocess.CompletedProcess([], code, out)      # None: quá hạn hay không chạy được
    monkeypatch.setattr(rundir, "_git", lambda p, *a, **k: bad if a[0] == "rev-parse" else real(p, *a, **k))
    r = gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": REPO})
    assert r["exit_code"] == 0 and r["head_before"] is None and r["head_after"] is None


def test_check_details(gate):
    gate.book(checks={REPO: ["pwd; printf 'x%.0s' $(seq 1 5000); echo; env | sort; sleep 60 & exit 0", 30]})
    t = time.monotonic()
    r = gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": REPO})
    assert time.monotonic() - t < 10                              # tiến trình nền không giữ việc kiểm tới 60 giây
    assert r["ok"] is True and r["exit_code"] == 0 and r["timed_out"] is False and len(r["output"]) == 4000
    assert "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1" in r["output"]
    assert "GIT_CONFIG_VALUE_0=/nonexistent/agent-bridge-no-push" in r["output"]
    assert no_process_left(r)
    assert r["timed_out"] is False and isinstance(r["seconds"], float)


@pytest.mark.parametrize("deliver, pushed", [("pr", True), ("branch", False), (None, False), ("merge", True),
                                             (["pr"], False)])
def test_check_env_follows_the_level_of_the_run(gate, deliver, pushed):
    """Lệnh kiểm chạy bằng môi trường của cổng theo mức của run trong sổ: một `git push` thật tới remote `file://`
    chỉ qua ở mức `pr`. Dòng sổ không có mức đọc được tính là `branch`."""
    git(gate.source, "remote", "set-url", "origin", gate.origin.as_uri())
    before = git(gate.origin, "for-each-ref")
    gate.book(checks={REPO: [f"env | sort; git push origin HEAD:refs/heads/agent/{RUN} 2>&1", 30]},
              **({} if deliver is None else {"inputs": {"deliver": deliver}}))
    r = gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": REPO, "deliver": "pr"})   # khoá của hộp bị bỏ qua
    assert ("GIT_CONFIG_VALUE_0=/nonexistent/agent-bridge-no-push" in r["output"]) is not pushed
    assert ("GIT_CONFIG_" in r["output"]) is not pushed
    assert (r["exit_code"] == 0) is pushed, r["output"]
    assert (git(gate.origin, "for-each-ref") != before) is pushed
    if pushed:
        assert git(gate.origin, "rev-parse", f"refs/heads/agent/{RUN}") == gate.head


def test_check_output_is_plain_text(gate):
    gate.book(checks={REPO: [r"printf '\033[31mred \342\200\256rev\033]52;c;aGk=\007\nline2\n'", 30]})
    out = gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": REPO})["output"]
    assert "\x1b" not in out and "\u202e" not in out and "\x07" not in out
    assert "\\u001b[31mred \\u202erev\\u001b]52;c;aGk=\\u0007\nline2\n" == out


def test_check_honours_the_booked_timeout(gate):
    gate.book(checks={REPO: ["sleep 30", 1]})
    r = gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": REPO})
    assert r["timed_out"] is True and r["seconds"] < 1.9


@pytest.mark.parametrize("how", ["finalized_at", "running_until", "missing"])
def test_check_stops_when_the_run_ends(gate, monkeypatch, how):
    """Huỷ run giữa lệnh kiểm: cổng đọc lại sổ mỗi `WATCH_EVERY` giây như phiên người làm, dừng cả nhóm của lệnh rồi
    mới nhả khoá chuỗi, không chờ tới hạn của lệnh (tới 1.800 giây)."""
    monkeypatch.setattr(hostexec, "WATCH_EVERY", 0.2)
    gate.book(checks={REPO: ["sleep 60 & echo started; wait", 60]})

    def end():
        time.sleep(0.5)
        with runs.lock(gateway.BOOK):
            if how == "missing":
                runs.book_drop(gateway.BOOK, RUN)
            else:
                runs.book_update(gateway.BOOK, RUN, **{how: T0 - 1})

    threading.Thread(target=end).start()
    t = time.monotonic()
    r = gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": REPO})
    assert time.monotonic() - t < 10
    assert r["ok"] is True and r["ended"] is True and r["exit_code"] is None and r["timed_out"] is False
    assert "started" in r["output"] and no_process_left(r)


def test_check_stops_when_the_client_hangs_up(gate, monkeypatch):
    monkeypatch.setattr(hostexec, "WATCH_EVERY", 0.2)
    gate.book(checks={REPO: ["sleep 60", 60]})
    a, b = socket.socketpair()
    t = threading.Thread(target=hostexec.serve, args=(b,), kwargs={"now": lambda: T0})
    t.start()
    a.sendall((json.dumps({"v": 1, "job": "check", "run_id": RUN, "repo": REPO}) + "\n").encode())
    time.sleep(0.5)
    a.close()
    t.join(10)
    assert not t.is_alive()


def test_check_sends_sigterm_before_sigkill(gate):
    gate.book(checks={REPO: ["trap 'echo got-term; exit 0' TERM; sleep 30 & wait", 1]})
    r = gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": REPO})
    assert r["timed_out"] is True and "got-term" in r["output"]


def test_check_output_includes_stderr(gate):
    gate.book(checks={REPO: ["echo to-stderr >&2", 30]})
    assert "to-stderr" in gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": REPO})["output"]


def test_check_output_shows_the_worktree(gate):
    gate.book(checks={REPO: ["pwd", 30]})
    r = gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": REPO})
    assert r["output"].strip() == str(gate.wt)


@pytest.mark.parametrize("repo, checks, error", [
    ("other", {REPO: ["true", 60]}, "unknown repository"),
    (REPO, {}, "no check command for this repository"),
    (None, {REPO: ["true", 60]}, "unknown repository"),
])
def test_check_refuses_unknown_repos(gate, repo, checks, error):
    gate.book(checks=checks)
    assert gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": repo}) == {"ok": False, "error": error}


# ---------------------------------------------------------------- finish và thứ tự khoá

def test_finish_does_not_hold_the_chain_lock_itself(gate):
    r = gate.ask({"v": 1, "job": "finish", "run_id": RUN, "keep": True})
    assert r["ok"] is True and r["kept_reason"] == finalize.KEPT_ASKED and gate.wt.is_dir()


def test_finish_reports_a_live_executor(gate, monkeypatch):
    monkeypatch.setattr(finalize, "FINALIZE_WAIT", 0.5)
    p = hold_chain_lock(gate)
    try:
        r = gate.ask({"v": 1, "job": "finish", "run_id": RUN})
    finally:
        p.kill()
        p.wait()
    assert r["ok"] is True and r["kept_reason"] == "executor still running" and gate.wt.is_dir()


def test_finish_without_a_live_executor_removes_the_empty_worktree(gate):
    git(gate.wt, "reset", "-q", "--hard", gate.base)                 # nhánh về base: run rỗng
    git(gate.source, "update-ref", f"refs/heads/agent/{RUN}", gate.base)
    r = gate.ask({"v": 1, "job": "finish", "run_id": RUN})
    assert r["ok"] is True and r["kept_reason"] == "" and r["repos"][REPO]["removed"] is True
    assert r["remote_refs_changed"] == {REPO: None} and r["remote_branch"] == {REPO: "unknown"}      # theo repo


def test_finish_sends_the_violation_message_after_it_has_answered(gate, monkeypatch):
    """F4: cổng chốt run trên đường thường, nên nó cũng gửi tin "CẢNH BÁO"; không chờ ChatGPT đọc kết quả. Gửi SAU khi đã
    trả lời hộp: một Telegram chậm không ăn vào hạn 60 giây của hộp, và lỗi lúc gửi không đổi câu trả lời."""
    pr7 = {"checked": True, "reason": "", "found": [{"number": 7, "url": None}], "truncated": False}
    monkeypatch.setattr(finalize, "_github_round", lambda host, at, *a: {
        n: {"merged_pr": pr7, "prs": [], "github_writes_seen": finalize._github_unchecked("not_github")} for n in at})
    a, b = socket.socketpair()
    answered, sent = [], []

    def notify(text):
        a.settimeout(5)
        answered.append(a.recv(65536))                              # câu trả lời đã nằm trong ống lúc gửi tin
        sent.append(text)
        raise RuntimeError("telegram down")

    monkeypatch.setattr(telegram, "notify_text", notify)
    a.sendall(json.dumps({"v": 1, "job": "finish", "run_id": RUN}).encode() + b"\n")
    a.shutdown(socket.SHUT_WR)
    assert hostexec.serve(b, now=lambda: T0) == 0
    assert len(sent) == 1 and sent[0].startswith(f"CẢNH BÁO: run {RUN}") and "PR #7" in sent[0]
    assert json.loads(answered[0])["ok"] is True and answered[0].endswith(b"\n") and a.recv(65536) == b""
    a.close()


def test_a_crash_while_warning_never_changes_the_finish_answer(gate, monkeypatch):
    def crash(run_id):
        raise RuntimeError("x")
    monkeypatch.setattr(gateway, "_warn_github", crash)
    assert gate.ask({"v": 1, "job": "finish", "run_id": RUN})["ok"] is True
    assert "error_class" not in json.loads(hostexec.LOG.read_text().splitlines()[-1])


@pytest.mark.parametrize("keep", ["yes", 1, [], {}])
def test_finish_refuses_a_bad_keep(gate, keep):
    assert gate.ask({"v": 1, "job": "finish", "run_id": RUN, "keep": keep}) == {"ok": False, "error": "bad request"}
    assert gate.ask({"v": 1, "job": "finish", "run_id": RUN, "question": keep}) == {"ok": False, "error": "bad request"}


def test_finish_with_a_question_says_so(gate):
    r = gate.ask({"v": 1, "job": "finish", "run_id": RUN, "keep": True, "question": True})
    assert r["ok"] is True and r["kept_reason"] == finalize.KEPT_QUESTION and gate.wt.is_dir()


def test_finish_reply_to_the_box_is_the_reduced_table(gate, monkeypatch):
    """Mục 6: tên tệp ghi nhớ của Linh, đường dẫn bản ghi phiên và tiểu mục khoá cấu hình (có thể mang mật khẩu) không
    ra hộp (rồi vào ~/results và tới người soát Codex). Sổ vẫn giữ bảng đủ cho `finish` ở máy."""
    memory = ["/home/linh/.claude/projects/-x/memory/private-plans.md"]
    monkeypatch.setattr(finalize, "_memory_changed", lambda host: memory)
    monkeypatch.setattr(finalize, "_sessions",
                        lambda run_id, ids=None: ["/home/linh/.claude/projects/-x/" + SID + ".jsonl"])

    def changes(host, config):
        config[REPO] = ["url.https://bob:hunter2@git.example/.insteadof"]
        return {}

    monkeypatch.setattr(finalize, "_source_changes", changes)
    r = gate.ask({"v": 1, "job": "finish", "run_id": RUN, "keep": True})
    text = json.dumps(r)
    assert r["ok"] is True and "sessions" not in r and r["memory_changed"] == 1
    assert "private-plans" not in text and SID not in text and "hunter2" not in text
    full = runs.book_read(gateway.BOOK, RUN)["host"]["final"]
    assert full["memory_changed"] == memory and full["sessions"] and full["config_changed"][REPO]


@pytest.mark.parametrize("job, extra", [("snapshot", {}), ("check", {"repo": REPO})])
def test_snapshot_and_check_wait_for_the_chain_lock(gate, monkeypatch, job, extra):
    monkeypatch.setattr(hostexec, "CLAIM_WAIT", 0.3)
    p = hold_chain_lock(gate)
    try:
        r = gate.ask({"v": 1, "job": job, "run_id": RUN, **extra})
    finally:
        p.kill()
        p.wait()
    assert r == {"ok": False, "error": "an executor session of this run is still running"}
    assert not gate.review.exists()


@pytest.mark.parametrize("job, extra", [("snapshot", {}), ("check", {"repo": REPO})])
def test_a_run_finalized_while_waiting_for_the_lock_is_refused(gate, monkeypatch, job, extra):
    real = finalize.chain_lock

    def finalize_meanwhile(chain, wait):
        with runs.lock(gateway.BOOK):
            runs.book_update(gateway.BOOK, RUN, finalized_at=T0 - 1)
        return real(chain, wait)

    monkeypatch.setattr(finalize, "chain_lock", finalize_meanwhile)
    gate.book(checks={REPO: ["touch ran", 30]})
    r = gate.ask({"v": 1, "job": job, "run_id": RUN, **extra})
    assert r == {"ok": False, "error": "run is not running"}
    assert not gate.review.exists() and not (gate.wt / "ran").exists()


# ---------------------------------------------------------------- claude: phần kiểm

@pytest.fixture
def claude_ready(gate, monkeypatch):
    binary = gate.tmp / "versions" / "2.1.332"
    binary.parent.mkdir()
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    link = gate.tmp / "bin" / "claude"
    link.parent.mkdir()
    link.symlink_to(binary)
    monkeypatch.setattr(hostexec, "CLAUDE", link)
    tmpd = gate.state / "home" / ".aws" / "cli-agent-orchestrator" / "tmp"
    tmpd.mkdir(parents=True)
    (tmpd / f"{TID}.prompt").write_text("You are the executor.\n")
    seen = {}

    def relay(conn, session, **kw):
        seen.update(session)
        return 0

    monkeypatch.setattr(hostexec, "_relay", relay)
    return SimpleNamespace(binary=binary, seen=seen,
                           header={"v": 1, "job": "claude", "run_id": RUN, "step": "implement-1", "terminal": TID,
                                   "argv": GOOD, "rows": 50, "cols": 220, "term": "tmux-256color"})


def test_claude_job_needs_no_hook_file(gate, claude_ready):
    """Spec 18.2: không còn tệp hook nào phải có trước khi phiên chạy, và argv không mang hook."""
    assert not (gate.state / "run" / "hooks").exists()
    r = gate.ask(claude_ready.header)
    assert r["ok"] is True and r["rc"] == 0
    settings = json.loads(claude_ready.seen["argv"][claude_ready.seen["argv"].index("--settings") + 1])
    assert "hooks" not in settings and "disableAllHooks" not in settings
    assert settings["permissions"] == {"disableBypassPermissionsMode": "disable"}
    assert claude_ready.seen["argv"][1:3] == ["--permission-mode", "auto"]


def test_gate_adds_dirs_for_other_worktrees_only(gate, claude_ready):
    """Chặng 3: phiên người làm đứng ở repo chính; mỗi worktree còn lại là một cặp `--add-dir <đường dẫn tuyệt đối>`
    cuối argv, theo tên. Đường dẫn lấy từ sổ run; run một repo không có cờ này."""
    gate.ask({**claude_ready.header, "step": "propose"})
    assert "--add-dir" not in claude_ready.seen["argv"]
    spec = runs.book_read(gateway.BOOK, RUN)["host"]["repos"][REPO]
    gate.book(repos={n: spec for n in ("chalicelab-trading", REPO, "chalicelab-admin")})     # không theo thứ tự tên
    r = gate.ask(claude_ready.header)
    assert r["ok"] is True, r["error"]
    argv = claude_ready.seen["argv"]
    assert argv[-4:] == ["--add-dir", str(gate.run_dir / "chalicelab-admin"),
                         "--add-dir", str(gate.run_dir / "chalicelab-trading")]
    assert argv.count("--add-dir") == 2 and argv[-6:-4] == ["--settings", hostexec.SETTINGS_JSON]
    assert claude_ready.seen["cwd"] == gate.run_dir / REPO
    # repo chính nằm giữa thứ tự tên: "bỏ cái đầu" hay "bỏ cái cuối" không qua được
    gate.book(repos={n: spec for n in ("chalicelab-zulu", REPO, "chalicelab-admin")})
    r = gate.ask({**claude_ready.header, "step": "implement-2"})
    assert r["ok"] is True, r["error"]
    assert claude_ready.seen["argv"][-4:] == ["--add-dir", str(gate.run_dir / "chalicelab-admin"),
                                              "--add-dir", str(gate.run_dir / "chalicelab-zulu")]


def test_box_add_dir_is_refused(gate, claude_ready):
    """Cờ `--add-dir` chỉ do cổng dựng: argv của hộp mang nó là cờ lạ."""
    r = gate.ask({**claude_ready.header, "argv": [*GOOD, "--add-dir", str(gate.home)]})
    assert r["ok"] is False and r["error"].startswith("flag not allowed: --add-dir") and claude_ready.seen == {}


@pytest.mark.parametrize("deliver, pushed", [("pr", True), ("branch", False), (None, False), ("merge", True),
                                             ("Pr", False), (1, False)])
def test_claude_session_env_follows_the_level_of_the_run(gate, claude_ready, deliver, pushed):
    """Phiên người làm: URL push chết chỉ còn ở mức `branch`. Mức lấy từ dòng sổ đọc lại trong khoá chuỗi, không từ
    header của hộp. Một `git push` thật tới remote `file://` bằng môi trường của phiên chỉ qua ở mức `pr`."""
    gate.book(**({} if deliver is None else {"inputs": {"deliver": deliver}}))
    before = git(gate.origin, "for-each-ref")
    r = gate.ask({**claude_ready.header, "deliver": "pr", "inputs": {"deliver": "pr"}})
    assert r["ok"] is True
    env = claude_ready.seen["env"]
    assert (BLOCK_KEYS <= set(env)) is not pushed and (not BLOCK_KEYS & set(env)) is pushed
    p = push_with(gate, env, f"agent/{RUN}")
    assert (p.returncode == 0) is pushed, p.stderr
    assert (hostexec.PUSH_BLOCK["GIT_CONFIG_VALUE_0"].encode() in p.stderr) is not pushed, p.stderr
    assert (git(gate.origin, "for-each-ref") != before) is pushed
    (line,) = [x for x in gate.log_lines() if x["job"] == "claude"]
    assert ("GIT_CONFIG_COUNT" in line["env"]) is not pushed          # sổ của cổng ghi tên biến: thấy được mức đã áp


def test_claude_job_builds_the_session_from_the_book(gate, claude_ready):
    r = gate.ask(claude_ready.header)
    s = claude_ready.seen
    assert r["ok"] is True and r["rc"] == 0
    assert s["argv"][0] == str(claude_ready.binary) and s["argv"][s["argv"].index("--session-id") + 1] == SID
    copy = Path(s["argv"][s["argv"].index("--append-system-prompt-file") + 1])
    assert copy.parent == gate.state / "run" / "hostexec" / f"{RUN}.d" and copy.read_text() == "You are the executor.\n"
    assert s["cwd"] == gate.wt and s["env"]["TERM"] == "tmux-256color" and s["rows"] == 50 and s["cols"] == 220


@pytest.mark.parametrize("patch, error", [
    ({"step": "review-1"}, "step not allowed"), ({"step": "implement-100"}, "step not allowed"),
    ({"terminal": "../../x"}, "terminal not allowed"), ({"terminal": "AB12CD34"}, "terminal not allowed"),
    ({"argv": ["--permission-mode", "auto", "--dangerously-skip-permissions"]}, "flag not allowed"),
    ({"argv": "--permission-mode auto"}, "bad request"), ({"rows": "50"}, "bad request"),
    ({"rows": 0}, "bad request"), ({"cols": 70000}, "bad request"),
])
def test_claude_job_refuses_bad_headers(gate, claude_ready, patch, error):
    r = gate.ask({**claude_ready.header, **patch})
    assert r["ok"] is False and r["error"].startswith(error) and claude_ready.seen == {}


def test_claude_jobs_per_run_are_capped_at_propose_plus_the_approved_rounds(gate, claude_ready):
    """I3: tối đa 1 (propose) + max_rounds (implement-1..N) phiên người làm mỗi run, theo đầu vào đã duyệt, và mỗi
    (run, bước) chỉ một lần. Hộp không mở thêm phiên người làm (gõ thay Linh) ngoài số bước Linh đã duyệt."""
    ok = [s for s in ("propose", "implement-1", "implement-2")
          if gate.ask({**claude_ready.header, "step": s})["ok"]]
    assert ok == ["propose", "implement-1", "implement-2"]              # INPUTS: max_rounds 2
    for step, error in (("implement-3", "step is outside the approved rounds"),
                        ("implement-0", "step is outside the approved rounds"),
                        ("implement-01", "step is outside the approved rounds"),     # không có hai tên cho vòng 1
                        ("propose", "this step already had an executor session"),
                        ("implement-1", "this step already had an executor session")):
        claude_ready.seen.clear()
        r = gate.ask({**claude_ready.header, "step": step})
        assert r["error"] == error and claude_ready.seen == {}, step
    assert len([x for x in gate.log_lines() if x["job"] == "claude" and x["exit"] == 0]) == 3


def test_a_step_whose_prompt_cannot_be_read_is_not_spent(gate, claude_ready):
    """Bước chỉ bị tính khi phiên sắp chạy: lời nhắc chưa đọc được thì lần gọi lại của cùng bước vẫn chạy."""
    prompt = gate.state / "home" / ".aws" / "cli-agent-orchestrator" / "tmp" / f"{TID}.prompt"
    prompt.rename(prompt.with_suffix(".away"))
    assert gate.ask(claude_ready.header)["error"] == "the prompt file cannot be read"
    prompt.with_suffix(".away").rename(prompt)
    assert gate.ask(claude_ready.header)["ok"] is True


# --- dấu bước phải bền TRƯỚC khi có phiên người làm (AB-QA2A-R2) -----------------------------------------------------

NOT_DURABLE = "the step claim is not durable; no session was started"


def claim_paths(gate) -> dict:
    priv = gate.state / "run" / "hostexec"
    return {"file": priv / f"{RUN}.d" / "step-implement-1.claimed", "run-dir": priv / f"{RUN}.d",
            "hostexec": priv, "run": gate.state / "run", "state": gate.state}


def inode(p) -> tuple[int, int]:
    st = os.stat(p) if not isinstance(p, int) else os.fstat(p)
    return st.st_dev, st.st_ino


@pytest.mark.parametrize("where", ["file", "run-dir", "hostexec", "run", "state", "renamed", "mode"])
def test_a_claim_that_is_not_durable_opens_no_writer_and_is_never_replayed(gate, claude_ready, monkeypatch, where):
    """EIO giả ở fsync của tệp dấu hay một thư mục trên đường tới STATE; tên đổi sang tệp khác trong lúc fsync; dấu mở
    quyền cho người khác. Dấu vẫn thấy được, không có phiên, và gọi lại bị từ chối kể cả khi đĩa đã hết lỗi."""
    paths, real, broken = claim_paths(gate), os.fsync, [True]

    def syncing(fd):
        if broken[0] and where in paths and paths[where].exists() and inode(fd) == inode(paths[where]):
            raise OSError(errno.EIO, "Input/output error")
        if broken[0] and where == "renamed" and paths["file"].exists() and inode(fd) == inode(paths["file"]):
            paths["file"].rename(paths["file"].with_suffix(".gone"))
            paths["file"].touch(0o600)
        if broken[0] and where == "mode" and paths["file"].exists() and inode(fd) == inode(paths["file"]):
            os.fchmod(fd, 0o640)
        return real(fd)
    monkeypatch.setattr(os, "fsync", syncing)
    r = gate.ask(claude_ready.header)
    assert r["ok"] is False and r["error"] == NOT_DURABLE and r["rc"] == 1
    assert claude_ready.seen == {} and paths["file"].exists() and not [k for k, _ in r["frames"] if k == b"X"]
    broken[0] = False
    assert gate.ask(claude_ready.header)["error"] == "this step already had an executor session"
    assert claude_ready.seen == {}


def test_the_claim_and_every_directory_to_the_state_are_synced_before_the_writer(gate, claude_ready, monkeypatch):
    paths, real, synced, at_writer = claim_paths(gate), os.fsync, [], []
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(inode(fd)), real(fd))[1])
    monkeypatch.setattr(hostexec, "_relay", lambda conn, session, **kw: at_writer.extend(synced) or 0)
    assert gate.ask(claude_ready.header)["ok"] is True
    assert at_writer == [inode(p) for p in paths.values()]


def test_a_run_finalized_while_the_claim_syncs_opens_no_writer(gate, claude_ready, monkeypatch):
    real = os.fsync

    def finalize_meanwhile(fd):
        with runs.lock(gateway.BOOK):
            runs.book_update(gateway.BOOK, RUN, finalized_at=T0 - 1)
        monkeypatch.setattr(os, "fsync", real)          # `book_update` cũng fsync
        return real(fd)
    path = claim_paths(gate)["file"]
    monkeypatch.setattr(os, "fsync",
                        lambda fd: finalize_meanwhile(fd) if path.exists() and inode(fd) == inode(path) else real(fd))
    assert gate.ask(claude_ready.header)["error"] == "run is not running"
    assert claude_ready.seen == {} and path.exists()


def test_claude_job_refuses_while_another_session_holds_the_chain(gate, claude_ready, monkeypatch):
    monkeypatch.setattr(hostexec, "CLAIM_WAIT", 0.3)
    p = hold_chain_lock(gate)
    try:
        r = gate.ask(claude_ready.header)
    finally:
        p.kill()
        p.wait()
    assert r["error"] == "another executor session of this run is still alive" and claude_ready.seen == {}


def test_claude_job_rereads_the_book_after_the_lock(gate, claude_ready, monkeypatch):
    real = finalize.chain_lock

    def finalize_meanwhile(chain, wait):
        with runs.lock(gateway.BOOK):
            runs.book_update(gateway.BOOK, RUN, finalized_at=T0 - 1)
        return real(chain, wait)

    monkeypatch.setattr(finalize, "chain_lock", finalize_meanwhile)
    r = gate.ask(claude_ready.header)
    assert r["error"] == "run is not running" and claude_ready.seen == {}
    assert not (gate.state / "run" / "hostexec" / f"{RUN}.d" / f"{TID}.prompt").exists()


def test_gate_log_names_the_fixed_env_for_every_claude_job(gate, claude_ready):
    other = {**claude_ready.header, "terminal": "cd34ab12", "step": "propose",
             "argv": GOOD[:-1] + [GOOD[-1].replace(TID, "cd34ab12")]}
    gate.ask(claude_ready.header)
    assert gate.ask(other)["error"] == "the prompt file cannot be read"
    (tmpd := gate.state / "home" / ".aws" / "cli-agent-orchestrator" / "tmp" / "cd34ab12.prompt").write_text("p")
    assert gate.ask(other)["ok"] is True
    lines = [x for x in gate.log_lines() if x["job"] == "claude"]
    assert len(lines) == 3
    started = [x for x in lines if x.get("session_id")]
    assert len(started) == 2
    for x in started:
        assert "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS" in x["env"] and x["session_id"] == SID
        assert x["claude_version"] == "2.1.332" and x["terminal_id"] in (TID, "cd34ab12")
        assert all(isinstance(n, str) and "=" not in n for n in x["env"])
    text = (gate.state / "run" / "hostexec.log").read_text()
    assert str(gate.home) not in text and "You are the executor" not in text and "--permission-mode" not in text
    assert finalize._sessions(RUN) == []                       # bản ghi phiên chưa có: finalize đọc được dòng sổ
    proj = gate.home / ".claude" / "projects" / "-x"
    proj.mkdir(parents=True)
    (proj / f"{SID}.jsonl").write_text("{}\n")
    assert finalize._sessions(RUN) == [f"~/.claude/projects/*/{SID}.jsonl"]
    assert tmpd.exists()


# ---------------------------------------------------------------- claude: chuyển pty

# `claude` giả: tự đặt tty thô như Claude Code thật (TCSANOW: không bỏ chữ đã gõ sẵn), in kích thước, TERM, argv, pid
# của nó và của một `sleep` con cùng nhóm; in lại từng dòng nhận được; `SIZE rxc` khi có SIGWINCH. Dòng `exit N` thì
# thoát N; dòng `ignore-hup` thì nó (không phải `sleep`) bỏ qua SIGHUP; dòng `stubborn` bật thêm một con cùng nhóm bỏ
# qua SIGHUP (không chết theo SIGHUP mà kernel gửi khi trưởng phiên thoát; chỉ SIGKILL của cổng giết được); dòng
# `escape` bật một con tự tách phiên (`setsid`) bỏ qua SIGHUP và SIGTERM: killpg của cổng không với tới; dòng `deaf`
# thì thôi đọc đầu vào; dòng `flood N` in N byte rồi `FLOODED`. Đầu phiên in thêm thư mục làm việc, biến `GATE_ONLY_PROBE` và các fd
# ≥ 3 nó thừa hưởng.
FAKE_CLAUDE = r'''#!@PY@
import fcntl, json, os, signal, struct, subprocess, sys, termios, time, tty
fds = []
for fd in range(3, 1024):
    try:
        os.fstat(fd)
        fds.append(str(fd))
    except OSError:
        pass
tty.setraw(0, termios.TCSANOW)
def size():
    r, c = struct.unpack("HHHH", fcntl.ioctl(0, termios.TIOCGWINSZ, bytes(8)))[:2]
    return "%dx%d" % (r, c)
def out(s):
    os.write(1, (s + "\n").encode())
out("START " + size() + " TERM=" + os.environ.get("TERM", ""))
signal.signal(signal.SIGWINCH, lambda *a: out("SIZE " + size()))
child = subprocess.Popen(["sleep", "300"])
out("ARGV " + json.dumps(sys.argv[1:]))
out("PIDS %d %d" % (os.getpid(), child.pid))
out("CWD " + os.getcwd())
out("LEAK " + os.environ.get("GATE_ONLY_PROBE", "-"))
out("FDS " + (" ".join(fds) or "-"))
buf = b""
while True:
    data = os.read(0, 4096)
    if not data:
        break
    buf += data
    while True:
        cuts = [i for i in (buf.find(b"\r"), buf.find(b"\n")) if i >= 0]
        if not cuts:
            break
        line, buf = buf[:min(cuts)], buf[min(cuts) + 1:]
        if line.startswith(b"exit "):
            os._exit(int(line[5:]))
        if line == b"ignore-hup":
            signal.signal(signal.SIGHUP, signal.SIG_IGN)
        if line == b"stubborn":
            p = subprocess.Popen(["sh", "-c", "trap '' HUP; exec sleep 300"])
            out("STUBBORN %d" % p.pid)
        if line == b"escape":
            p = subprocess.Popen(["sh", "-c", "trap '' HUP TERM; exec sleep 300"], start_new_session=True)
            out("ESCAPEE %d" % p.pid)
        if line == b"deaf":
            out("DEAF")
            time.sleep(300)
        if line.startswith(b"flood "):
            os.write(1, b"F" * int(line[6:]))
            out("FLOODED")
        out("GOT " + repr(line))
'''


def gone(pid: int) -> bool:
    """Tiến trình không còn: kill(pid, 0) ném ProcessLookupError (hay chỉ còn xác chờ người khác gặt)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except (OSError, IndexError):
        return True


def wait_gone(pids, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if all(gone(p) for p in pids):
            return True
        time.sleep(0.02)
    return all(gone(p) for p in pids)


def kill_leftovers() -> list[int]:
    """SIGKILL mọi tiến trình còn cwd trong thư mục run của test (dọn sau test hỏng); trả danh sách đã gặp."""
    roots = [str(x) for x in _RUNS_ROOT]
    found = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            continue
        if any(cwd == x or cwd.startswith(x + "/") for x in roots):
            found.append(int(pid))
            try:
                os.kill(int(pid), signal.SIGKILL)
            except OSError:
                pass
    return found


class Live:
    """Một kết nối `claude` tới cổng chạy trong luồng; phía test là client đọc khung."""

    def __init__(self, header: dict, pending: bytes = b""):
        self.a, b = socket.socketpair()
        self.out: dict = {}
        self.t = threading.Thread(target=lambda: self.out.setdefault("rc", hostexec.serve(b, now=lambda: T0)),
                                  daemon=True)
        self.t.start()
        self.a.sendall((json.dumps(header) + "\n").encode() + pending)
        self.raw = b""
        self.eof = False

    @property
    def frames(self) -> list[tuple[bytes, bytes]]:
        out, data = [], self.raw
        while len(data) >= 5:
            kind, n = struct.unpack(">cI", data[:5])
            if len(data) < 5 + n:
                break
            out.append((kind, data[5:5 + n]))
            data = data[5 + n:]
        return out

    @property
    def screen(self) -> bytes:
        return b"".join(p for k, p in self.frames if k == b"D")

    def kinds(self, kind: bytes) -> list[bytes]:
        return [p for k, p in self.frames if k == kind]

    def pump(self, until: Callable[["Live"], bool], seconds: float = 10) -> "Live":
        end = time.monotonic() + seconds
        while not until(self):
            left = end - time.monotonic()
            assert left > 0 and not self.eof, (self.frames, self.eof)
            self.a.settimeout(min(left, 0.2))
            try:
                chunk = self.a.recv(65536)
            except TimeoutError:
                continue
            except OSError:
                chunk = b""
            if not chunk:
                self.eof = True
            self.raw += chunk
        return self

    def line(self, prefix: bytes, seconds: float = 10) -> bytes:
        """Dòng đầu tiên của màn hình bắt đầu bằng `prefix` (chờ tới khi có)."""
        def found(s):
            return any(x.startswith(prefix) for x in s.screen.split(b"\n")[:-1])
        self.pump(found, seconds)
        return next(x for x in self.screen.split(b"\n")[:-1] if x.startswith(prefix))

    def pids(self) -> list[int]:
        return [int(x) for x in self.line(b"PIDS ").split()[1:]]

    def send(self, data: bytes) -> None:
        self.a.sendall(struct.pack(">cI", b"D", len(data)) + data)

    def winch(self, rows: int, cols: int) -> None:
        self.a.sendall(struct.pack(">cI", b"W", 4) + struct.pack(">HH", rows, cols))

    def wait_end(self, seconds: float = 10) -> "Live":
        self.pump(lambda s: s.eof, seconds)
        self.t.join(seconds)
        assert not self.t.is_alive()
        return self

    def close(self) -> None:
        try:
            self.a.close()
        except OSError:
            pass


@pytest.fixture
def live(gate, monkeypatch):
    """Cổng thật tới `_relay` thật, với `claude` giả; hạn nhỏ để test nhanh. Dọn mọi tiến trình sót khi test xong."""
    fake = gate.tmp / "versions" / "claude-fake"
    fake.parent.mkdir()
    fake.write_text(FAKE_CLAUDE.replace("@PY@", sys.executable))
    fake.chmod(0o755)
    link = gate.tmp / "bin" / "claude"
    link.parent.mkdir()
    link.symlink_to(fake)
    monkeypatch.setattr(hostexec, "CLAUDE", link)
    tmpd = gate.state / "home" / ".aws" / "cli-agent-orchestrator" / "tmp"
    tmpd.mkdir(parents=True)
    (tmpd / f"{TID}.prompt").write_text("You are the executor.\n")
    monkeypatch.setattr(hostexec, "KILL_GRACE", 1.0)
    monkeypatch.setattr(hostexec, "WATCH_EVERY", 0.3)
    monkeypatch.setattr(hostexec, "CLAIM_WAIT", 1.0)
    sessions: list[Live] = []
    header = {"v": 1, "job": "claude", "run_id": RUN, "step": "implement-1", "terminal": TID, "argv": GOOD,
              "rows": 50, "cols": 220, "term": "tmux-256color"}

    def start(pending: bytes = b"", **patch) -> Live:
        s = Live({**header, **patch}, pending)
        sessions.append(s)
        return s

    yield SimpleNamespace(start=start, header=header)
    for s in sessions:
        s.close()
    for s in sessions:
        s.t.join(10)
    left = kill_leftovers()
    assert all(not s.t.is_alive() for s in sessions) and left == [], left


def test_relay_carries_bytes_and_window_size(live):
    s = live.start()
    first = s.line(b"START ")
    assert first == b"START 50x220 TERM=tmux-256color"             # kích thước của header có trước dòng đầu tiên
    assert s.screen.startswith(b"START 50x220")
    argv = json.loads(s.line(b"ARGV ")[5:])
    assert argv[:2] == ["--permission-mode", "auto"] and argv[-2] == "--settings"
    s.pids()
    s.winch(40, 160)
    assert s.line(b"SIZE ") == b"SIZE 40x160"
    s.send(b"hello\r")
    s.send(b"\x1b[200~pasted text\x1b[201~\x03 tail\r")           # nguyên byte: \x03 không thành tín hiệu ở cổng
    assert s.line(b"GOT b'hello'") == b"GOT b'hello'"
    assert s.line(b"GOT b'\\x1b") == b"GOT b'\\x1b[200~pasted text\\x1b[201~\\x03 tail'"


def test_pending_bytes_reach_the_relay(live):
    """Chữ client gửi ngay sau header (trước khi pty có) không mất."""
    s = live.start(pending=struct.pack(">cI", b"D", 11) + b"early line\r")
    assert s.line(b"GOT ") == b"GOT b'early line'"


def test_closing_the_connection_kills_the_session_group(live):
    s = live.start()
    pids = s.pids()
    assert not any(gone(p) for p in pids)
    t0 = time.monotonic()
    s.close()
    assert wait_gone(pids, hostexec.KILL_GRACE + 1), pids
    s.t.join(5)
    assert not s.t.is_alive() and time.monotonic() - t0 < hostexec.KILL_GRACE + 2
    assert no_process_left(None, 1.0)


def test_a_session_that_ignores_sighup_is_killed_after_the_grace(live, monkeypatch):
    """SIGHUP cả nhóm trước (`sleep` chết ngay), chờ KILL_GRACE, rồi SIGKILL (tiến trình bỏ qua SIGHUP cũng chết)."""
    monkeypatch.setattr(hostexec, "KILL_GRACE", 1.5)
    s = live.start()
    script, sleeper = s.pids()
    s.send(b"ignore-hup\r")
    s.line(b"GOT b'ignore-hup'")
    s.close()
    assert wait_gone([sleeper], 0.6)                    # SIGHUP tới cả nhóm, không đợi hết hạn
    time.sleep(0.3)
    assert not gone(script)                             # chưa SIGKILL trước KILL_GRACE
    assert wait_gone([script], 1.5 + 1)
    s.t.join(5)
    assert not s.t.is_alive()


def test_claude_exit_code_reaches_the_client(live, gate):
    s = live.start()
    pids = s.pids()
    s.send(b"stubborn\r")
    stubborn = int(s.line(b"STUBBORN ").split()[1])
    s.send(b"exit 7\r")
    s.wait_end(hostexec.KILL_GRACE + 5)                 # luồng của cổng chỉ xong khi cả nhóm đã chết
    assert s.kinds(b"X") == [struct.pack(">i", 7)] and s.kinds(b"E") == []
    assert s.frames[-1][0] == b"X" and s.out["rc"] == 7
    assert wait_gone(pids + [stubborn], 0.5)            # phần còn lại của nhóm chết trước khi khoá được nhả
    (line,) = [x for x in gate.log_lines() if x["job"] == "claude"]
    assert line["exit"] == 7 and line["session_id"] == SID


def test_one_executor_session_per_chain(live, gate):
    first = live.start()
    first.pids()
    t0 = time.monotonic()
    second = live.start().pump(lambda s: s.kinds(b"E"), 5)        # cùng run
    waited = time.monotonic() - t0                       # tới lúc khung E tới, không tới lúc luồng xong (_close chờ 1 s)
    second.wait_end(5)
    assert second.kinds(b"E") == [b"another executor session of this run is still alive"]
    assert waited >= hostexec.CLAIM_WAIT - 0.1 and b"START" not in second.screen
    host = runs.book_read(gateway.BOOK, RUN)["host"]
    runs.book_write(gateway.BOOK, "wf-2", workspace="cl", inputs=INPUTS, chain=RUN, now=T0 - 5,
                    host={k: host[k] for k in ("repos", "primary", "run_dir", "branch", "checks", "source_before",
                                               "containers_before", "remote_refs_before", "git_global_before")})
    nxt = live.start(run_id="wf-2").wait_end(5)          # lượt nối tiếp cùng chuỗi
    assert nxt.kinds(b"E") == [b"another executor session of this run is still alive"]
    first.close()
    first.t.join(5)
    third = live.start(step="implement-2")               # nhóm đã chết, khoá đã nhả: phiên mới (bước khác) chạy
    assert third.line(b"START ").startswith(b"START 50x220")


@pytest.mark.parametrize("how", ["finalized_at", "running_until", "missing"])
def test_run_claude_stops_when_run_finalized(live, how):
    s = live.start()
    pids = s.pids()
    if how == "missing":
        with runs.lock(gateway.BOOK):
            runs.book_drop(gateway.BOOK, RUN)
    else:
        with runs.lock(gateway.BOOK):
            runs.book_update(gateway.BOOK, RUN, **{how: T0 - 1})
    t0 = time.monotonic()
    s.wait_end(hostexec.WATCH_EVERY + hostexec.KILL_GRACE + 1)
    assert s.kinds(b"E") == [b"the run has ended"] and s.kinds(b"X") == []
    assert time.monotonic() - t0 < hostexec.WATCH_EVERY + hostexec.KILL_GRACE + 1
    assert wait_gone(pids, 1)


@pytest.mark.parametrize("frame", [struct.pack(">cI", b"Q", 1) + b"x", struct.pack(">cI", b"W", 3) + b"abc",
                                   struct.pack(">cI", b"D", (1 << 20) + 1)], ids=["unknown-kind", "short-W", "oversized"])
def test_a_bad_frame_ends_the_session(live, frame):
    s = live.start()
    pids = s.pids()
    s.a.sendall(frame)
    s.wait_end()
    assert s.kinds(b"E") == [b"bad request"] and wait_gone(pids, 1)


def test_session_runs_in_the_run_dir_with_only_the_gate_env_and_no_extra_fd(live, gate, monkeypatch):
    """claude chạy trong run_dir/<primary>, chỉ với môi trường cổng dựng (không có biến nào khác của cổng), và không
    thừa hưởng fd nào ngoài 0–2: kết nối systemd đưa ở fd 3 (LISTEN_FDS) không có CLOEXEC."""
    monkeypatch.setenv("GATE_ONLY_PROBE", "leaked")
    r, w = os.pipe()
    try:
        saved = os.dup(3)
    except OSError:
        saved = None
    os.dup2(w, 3, inheritable=True)                 # đúng chỗ systemd đặt kết nối
    try:
        s = live.start()
        assert s.line(b"CWD ") == b"CWD " + str(gate.wt).encode()
        assert s.line(b"LEAK ") == b"LEAK -"
        assert s.line(b"FDS ") == b"FDS -"
    finally:
        if saved is None:
            os.close(3)
        else:
            os.dup2(saved, 3, inheritable=False)
            os.close(saved)
        os.close(r)
        os.close(w)


def test_client_close_is_seen_while_input_to_claude_is_full(live, monkeypatch):
    """claude thôi đọc, đầu vào dồn tới BUF_CAP nên cổng ngừng đọc kết nối; client đóng vẫn phải giết phiên."""
    monkeypatch.setattr(hostexec, "BUF_CAP", 1 << 16)
    s = live.start()
    pids = s.pids()
    s.send(b"deaf\r")
    s.line(b"DEAF")
    s.a.settimeout(5)
    for _ in range(4):
        s.send(b"x" * 50_000)                       # quá BUF_CAP + đệm pty: cổng thôi đọc, phần còn lại nằm ở socket
    time.sleep(0.3)
    assert not any(gone(p) for p in pids)
    s.close()
    assert wait_gone(pids, hostexec.KILL_GRACE + 1), pids
    s.t.join(5)
    assert not s.t.is_alive()


def test_the_end_frame_follows_the_pending_screen(live, monkeypatch):
    """Run chốt khi client chưa đọc kịp màn hình: phần màn hình cổng đã đọc từ pty (còn trong to_conn) đi hết, khung E
    đi nguyên vẹn sau nó."""
    monkeypatch.setattr(hostexec, "END_SEND", 3.0)
    s = live.start()
    s.pids()
    s.send(b"flood 600000\r")                        # < BUF_CAP: claude in xong, phần socket không chứa nằm ở to_conn
    time.sleep(0.5)                                  # client không đọc
    with runs.lock(gateway.BOOK):
        runs.book_update(gateway.BOOK, RUN, finalized_at=T0 - 1)
    time.sleep(hostexec.WATCH_EVERY + 1.5)           # cổng đã thấy run chốt, đang gửi khung E quá 1 s
    s.wait_end(10)
    frames = s.frames
    assert sum(5 + len(x) for _, x in frames) == len(s.raw)
    assert frames[-1] == (b"E", b"the run has ended") and s.kinds(b"E") == [b"the run has ended"]
    assert b"F" * 600000 + b"FLOODED\n" in s.screen


def test_the_gate_lets_go_of_the_chain_before_finalize_gives_up():
    """Run chốt: vòng canh thấy trong WATCH_EVERY, gửi khung E (END_SEND), dừng nhóm (KILL_GRACE), quét cgroup
    (SWEEP_MAX); hay claude vừa thoát: đọc nốt màn hình (DRAIN_MAX), gửi khung X (KILL_GRACE), dừng nhóm, quét. Tổng
    (cộng các nhịp chờ 0,05 s) phải dưới FINALIZE_WAIT, nếu không finalize bỏ cuộc khi phiên đáng lẽ đã chết."""
    poll = 0.05 * 2
    ended = hostexec.WATCH_EVERY + hostexec.REAP_EVERY + hostexec.END_SEND + hostexec.KILL_GRACE + hostexec.SWEEP_MAX
    exited = hostexec.REAP_EVERY + hostexec.DRAIN_MAX + 2 * hostexec.KILL_GRACE + hostexec.SWEEP_MAX
    assert max(ended, exited) + poll < finalize.FINALIZE_WAIT


def _fake_cgroup(tmp: Path, monkeypatch, name: str) -> Path:
    """`/proc/self/cgroup` và cây cgroup giả; cổng (luồng của pytest) nằm trong `name` và đóng vai tiến trình cổng
    (`_GATE`, chỉ `main()` đặt). Trả thư mục cgroup của unit."""
    me = tmp / "self-cgroup"
    me.write_text(f"0::/user.slice/user-1000.slice/user@1000.service/app.slice/{name}\n")
    cg = tmp / "cgroup" / "user.slice" / "user-1000.slice" / "user@1000.service" / "app.slice" / name
    cg.mkdir(parents=True)
    monkeypatch.setattr(hostexec, "SELF_CGROUP", me)
    monkeypatch.setattr(hostexec, "CGROUP_ROOT", tmp / "cgroup")
    monkeypatch.setattr(hostexec, "_GATE", True)
    return cg


def _list(f: Path, *pids: int) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("".join(f"{p}\n" for p in pids))


class CgroupPlay:
    """Vai cgroup thật trong một luồng: pid nào trong các `cgroup.procs` đã chết thì 0,3 s sau bỏ khỏi danh sách. Khi
    có pid khác cổng được liệt kê, thử `chain_lock(RUN, 0)` liên tục; lần đầu giành được thì ghi lại cảnh lúc đó."""

    def __init__(self, cg: Path):
        self.cg, self.seen, self.listed = cg, {}, set()
        self.stop = threading.Event()
        self.t = threading.Thread(target=self.run, daemon=True)
        self.t.start()

    def files(self) -> list[Path]:
        return sorted(self.cg.rglob("cgroup.procs"))

    def run(self) -> None:
        me, died = os.getpid(), {}
        while not self.stop.is_set():
            for f in self.files():
                try:
                    pids = [int(x) for x in f.read_text().split()]
                except (OSError, ValueError):
                    continue
                for pid in pids:
                    if pid != me:
                        self.listed.add(pid)
                        if pid not in died and gone(pid):
                            died[pid] = time.monotonic()
                keep = [p for p in pids if p == me or p not in died or time.monotonic() - died[p] < 0.3]
                if keep != pids:
                    _list(f, *keep)
            if self.listed:
                with finalize.chain_lock(RUN, 0) as got:
                    if got:
                        now = time.monotonic()
                        self.seen = {"alive": [p for p in self.listed if not gone(p)],
                                     "listed": [p for f in self.files() for p in map(int, f.read_text().split())
                                                if p != me],
                                     "late": all(p in died and now - died[p] > 0.3 for p in self.listed)}
                        return
            time.sleep(0.01)

    def result(self, seconds: float = 15) -> dict:
        self.t.join(seconds)
        self.stop.set()
        return self.seen


@pytest.mark.parametrize("where", ["unit", "sub-cgroup"])
def test_chain_lock_is_kept_until_the_unit_cgroup_is_empty(live, gate, monkeypatch, where):
    """Tiến trình tự tách phiên (killpg không tới) bỏ qua SIGTERM: cổng SIGKILL mọi tiến trình khác trong cgroup của
    unit mình, kể cả cgroup con (cgroup v2 chỉ liệt kê pid ở cgroup của chính nó, và người dùng tạo được cgroup con),
    và chỉ nhả khoá chuỗi khi mọi `cgroup.procs` chỉ còn chính nó."""
    cg = _fake_cgroup(gate.tmp, monkeypatch, "agent-bridge-exec@3-1234-1000.service")
    _list(cg / "cgroup.procs", os.getpid())
    s = live.start()
    s.pids()
    s.send(b"escape\r")
    esc = int(s.line(b"ESCAPEE ").split()[1])
    if where == "unit":
        _list(cg / "cgroup.procs", os.getpid(), esc)
    else:
        _list(cg / "x" / "y" / "cgroup.procs", esc)
    play = CgroupPlay(cg)
    s.close()
    s.t.join(10)
    assert play.result() == {"alive": [], "listed": [], "late": True}


def test_a_check_escapee_is_swept_before_the_chain_lock_is_released(gate, monkeypatch):
    """`check` (và `snapshot`) giữ khoá chuỗi như phiên người làm: con tự tách phiên của lệnh kiểm cũng bị quét."""
    cg = _fake_cgroup(gate.tmp, monkeypatch, "agent-bridge-exec@5-1234-1000.service")
    procs = cg / "cgroup.procs"
    _list(procs, os.getpid())
    pidfile = gate.tmp / "esc.pid"
    gate.book(checks={REPO: [f"setsid sh -c \"trap '' HUP TERM; exec sleep 300\" </dev/null >/dev/null 2>&1 & "
                             f"echo $! >> {procs}; echo $! > {pidfile}; echo started", 30]})
    play = CgroupPlay(cg)
    try:
        r = gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": REPO})
        assert r["exit_code"] == 0 and "started" in r["output"]
        assert play.result() == {"alive": [], "listed": [], "late": True}
    finally:
        try:
            os.kill(int(pidfile.read_text()), signal.SIGKILL)
        except (OSError, ValueError):
            pass


def test_a_foreign_cgroup_is_never_swept(live, gate, monkeypatch):
    """cgroup không phải `agent-bridge-exec@*.service` (pytest, shell của dev): cổng không gửi tín hiệu cho ai."""
    cg = _fake_cgroup(gate.tmp, monkeypatch, "vte-spawn-1234.scope")
    s = live.start()
    s.pids()
    s.send(b"escape\r")
    esc = int(s.line(b"ESCAPEE ").split()[1])
    _list(cg / "cgroup.procs", os.getpid(), esc)
    s.close()
    s.t.join(10)
    try:
        assert not s.t.is_alive() and not gone(esc)
    finally:
        os.kill(esc, signal.SIGKILL)
        assert wait_gone([esc], 2)


class Reads:
    """Thay `SELF_CGROUP`: ghi lại mọi lần đọc; nội dung là cgroup của một unit cổng thật."""

    def __init__(self):
        self.n = 0

    def read_text(self) -> str:
        self.n += 1
        return "0::/user.slice/user-1000.slice/user@1000.service/app.slice/agent-bridge-exec@7-1-1000.service\n"


def test_only_the_gate_process_ever_sweeps(live, gate, monkeypatch):
    """Bộ test này chạy được BÊN TRONG một unit cổng (lệnh kiểm đã duyệt, Bash của người làm): serve() hay
    run_claude gọi không qua main() không bao giờ đọc cgroup của mình, nên không bao giờ quét tiến trình của unit."""
    reads = Reads()
    monkeypatch.setattr(hostexec, "SELF_CGROUP", reads)
    root = gate.tmp / "cgroup"
    bystander = subprocess.Popen(["sleep", "300"])
    _list(root / "user.slice/user-1000.slice/user@1000.service/app.slice/agent-bridge-exec@7-1-1000.service"
          / "cgroup.procs", os.getpid(), bystander.pid)
    monkeypatch.setattr(hostexec, "CGROUP_ROOT", root)
    try:
        s = live.start()
        s.pids()
        s.close()
        s.t.join(10)
        gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": REPO})
        assert reads.n == 0 and bystander.poll() is None
    finally:
        bystander.kill()
        bystander.wait()


def test_main_marks_the_process_as_the_gate(monkeypatch):
    monkeypatch.setattr(hostexec, "_GATE", False)
    seen = []
    monkeypatch.setattr(hostexec.socket, "socket", lambda fileno: ("conn", fileno))
    monkeypatch.setattr(hostexec, "serve", lambda conn: seen.append((conn, hostexec._GATE)) or 0)
    assert hostexec.main() == 0 and seen == [(("conn", 0), True)]


@pytest.mark.parametrize("why", ["never-empties", "unreadable"])
def test_a_cgroup_that_will_not_empty_keeps_the_lock_and_logs_once(live, gate, monkeypatch, why):
    """Hết SWEEP_MAX mà cgroup chưa trống (tiến trình SIGKILL không gỡ được) hay `cgroup.procs` không đọc được: cổng
    ghi dòng sổ của phiên ngay (finalize vẫn thấy session_id) rồi vẫn giữ khoá và quét tiếp; không bao giờ coi là
    trống. Khi cgroup trống thì nhả khoá, không ghi dòng sổ thứ hai."""
    cg = _fake_cgroup(gate.tmp, monkeypatch, "agent-bridge-exec@4-1234-1000.service")
    monkeypatch.setattr(hostexec, "SWEEP_MAX", 0.3)
    procs = cg / "cgroup.procs"
    if why == "never-empties":
        _list(procs, os.getpid(), 999999999)          # pid không có: kill báo ESRCH, danh sách không đổi
    s = live.start()
    s.pids()
    s.close()
    end = time.monotonic() + 5
    while not [x for x in gate.log_lines() if x["job"] == "claude"] and time.monotonic() < end:
        time.sleep(0.05)
    time.sleep(0.5)
    with finalize.chain_lock(RUN, 0) as got:
        assert not got                                 # đã quá SWEEP_MAX: khoá vẫn giữ
    (line,) = [x for x in gate.log_lines() if x["job"] == "claude"]
    assert line["session_id"] == SID and line["sweep"] == "late"
    if why == "unreadable":
        assert line["sweep_error"] == "FileNotFoundError"
    assert s.t.is_alive()
    _list(procs, os.getpid())                          # cgroup trống: cổng nhả
    s.t.join(5)
    assert not s.t.is_alive()
    with finalize.chain_lock(RUN, 0) as got:
        assert got
    assert len([x for x in gate.log_lines() if x["job"] == "claude"]) == 1


# ---------------------------------------------------------------- client trong hộp (deploy/box/hostexec_client.py)

CLIENT = Path(__file__).resolve().parents[1] / "deploy" / "box" / "hostexec_client.py"
LAUNCH = ("import importlib.util, sys\n"
          "spec = importlib.util.spec_from_file_location('hostexec_client', sys.argv[1])\n"
          "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
          "m.SOCK = sys.argv[2]\n"
          "sys.exit(m.main(sys.argv[3:]))\n")


class Client:
    """Client thật, chạy như tiến trình con trên một pty (terminal của tmux), nối tới một cổng thật trong luồng."""

    def __init__(self, tmp: Path, argv: list[str], env: dict, rows: int = 50, cols: int = 220):
        self.path = tmp / "gate.sock"
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(str(self.path))
        self.srv.listen(1)
        self.srv.settimeout(10)
        self.out: dict = {}

        def accept():
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            self.out["rc"] = hostexec.serve(conn, now=lambda: T0)

        self.t = threading.Thread(target=accept, daemon=True)
        self.t.start()
        self.master, slave = os.openpty()
        self.resize(rows, cols)
        self.p = subprocess.Popen([sys.executable, "-c", LAUNCH, str(CLIENT), str(self.path), *argv],
                                  stdin=slave, stdout=slave, stderr=slave, env=env, start_new_session=True)
        os.close(slave)
        self.seen = b""

    def resize(self, rows: int, cols: int) -> None:
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def until(self, want: bytes, seconds: float = 10) -> bytes:
        end = time.monotonic() + seconds
        while want not in self.seen:
            left = end - time.monotonic()
            assert left > 0, self.seen
            if select.select([self.master], [], [], min(left, 0.2))[0]:
                try:
                    self.seen += os.read(self.master, 65536)
                except OSError:
                    assert want in self.seen, self.seen
        return self.seen

    def type(self, data: bytes) -> None:
        os.write(self.master, data)

    def finish(self, seconds: float = 10) -> int:
        rc = self.p.wait(seconds)
        try:
            while True:
                if not select.select([self.master], [], [], 0.2)[0]:
                    break
                chunk = os.read(self.master, 65536)
                if not chunk:
                    break
                self.seen += chunk
        except OSError:
            pass
        return rc

    def close(self) -> None:
        if self.p.poll() is None:
            self.p.kill()
            self.p.wait(5)
        os.close(self.master)
        self.srv.close()
        self.t.join(10)


@pytest.fixture
def client(live, gate):
    made: list[Client] = []
    env = {"PATH": "/usr/bin:/bin", "TERM": "tmux-256color", "CAO_WORKFLOW_RUN_ID": RUN,
           "CAO_WORKFLOW_STEP_ID": "implement-1", "CAO_TERMINAL_ID": TID}

    def start(argv=None, **patch) -> Client:
        c = Client(gate.tmp, ["claude", *(GOOD if argv is None else argv)], {**env, **patch})
        made.append(c)
        return c

    yield start
    for c in made:
        c.close()


def test_client_relays_a_whole_session(client):
    c = client()
    c.until(b"START 50x220 TERM=tmux-256color")
    c.until(b"PIDS ")
    c.type(b"hello\r")                                  # terminal của client ở chế độ thô: \r đi nguyên
    c.until(b"GOT b'hello'")
    c.resize(40, 160)
    os.kill(c.p.pid, signal.SIGWINCH)
    c.until(b"SIZE 40x160")
    c.type(b"exit 7\r")
    assert c.finish() == 7 and b"bridge: claude exited code 7" in c.seen
    c.t.join(10)
    assert c.out["rc"] == 7


def test_client_hangup_ends_the_session(client):
    c = client()
    c.until(b"PIDS ")
    line = next(x for x in c.seen.split(b"\n") if x.startswith(b"PIDS "))
    pids = [int(x) for x in line.split()[1:]]
    os.kill(c.p.pid, signal.SIGHUP)
    assert c.finish() == 129
    assert wait_gone(pids, hostexec.KILL_GRACE + 1)


def test_client_reports_a_refusal(client):
    c = client(CAO_WORKFLOW_STEP_ID="review-1")
    assert c.finish() == 66 and b"bridge: step not allowed" in c.seen


def test_client_outside_a_workflow_step(client):
    c = client(CAO_WORKFLOW_RUN_ID="")
    assert c.finish() == 66 and b"bridge: not a workflow step" in c.seen and "rc" not in c.out


# ---------------------------------------------------------------- sổ của cổng, lỗi nội bộ

def test_every_job_writes_one_log_line(gate):
    gate.book(checks={REPO: ["echo secret-output; exit 4", 30]})
    gate.ask({"v": 1, "job": "snapshot", "run_id": RUN, "step": "review-1"})
    gate.ask({"v": 1, "job": "check", "run_id": RUN, "repo": REPO, "cmd": "rm -rf /"})
    gate.ask({"v": 1, "job": "claude", "run_id": RUN, "argv": ["--dangerously-skip-permissions"]})
    gate.ask({"v": 1, "job": "finish", "run_id": RUN})
    lines = gate.log_lines()
    assert [x["job"] for x in lines] == ["snapshot", "check", "claude", "finish"]
    for x in lines:
        assert x["run_id"] == RUN and isinstance(x["seconds"], float) and "argv" not in x and "cmd" not in x
        assert set(x) >= {"ts", "job", "run_id", "step", "exit", "seconds"}
    assert lines[0]["step"] == "review-1" and lines[0]["exit"] == 0 and lines[1]["exit"] == 4
    assert lines[2]["exit"] is None and lines[2]["error_class"] == "Refused"
    text = (gate.state / "run" / "hostexec.log").read_text()
    assert "rm -rf" not in text and "secret-output" not in text and "dangerously" not in text
    assert str(gate.home) not in text and "echo" not in text


def test_internal_errors_hide_their_text(gate, monkeypatch):
    def boom(*a, **k):
        raise OSError("secret path /home/linh/.ssh/id")

    monkeypatch.setattr(rundir, "heads", boom)
    r = gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})
    assert r == {"ok": False, "error": "internal error; see the gate log"}
    (line,) = gate.log_lines()
    assert line["error_class"] == "OSError" and "secret" not in json.dumps(line)


def test_log_is_not_written_through_a_symlink(gate, tmp_path):
    target = tmp_path / "elsewhere.log"
    target.write_text("")
    (gate.state / "run").mkdir(exist_ok=True)
    (gate.state / "run" / "hostexec.log").symlink_to(target)
    r = gate.ask({"v": 1, "job": "finish", "run_id": RUN, "keep": True})
    assert r["ok"] is True and target.read_text() == ""


def test_paths_are_under_state():
    assert hostexec.LOG == finalize.GATE_LOG and hostexec.PRIVATE == finalize.CHAIN_LOCKS
    assert hostexec.SOCK == hostexec.SOCK_DIR / "exec.sock"
    assert hostexec.EXECUTOR_STEP.fullmatch("implement-12") and not hostexec.EXECUTOR_STEP.fullmatch("review-1")
    assert hostexec.TERMINAL.fullmatch("ab12cd34") and not hostexec.TERMINAL.fullmatch("ab12cd345")


def test_client_sets_raw_mode_and_restores_the_terminal(client):
    c = client()
    before = termios.tcgetattr(c.master)
    c.until(b"PIDS ")
    c.type(b"a\x03b\r")                                  # thô: \x03 không thành SIGINT, \r không thành \n
    c.until(b"GOT b'a\\x03b'")
    c.type(b"exit 0\r")
    assert c.finish() == 0
    assert termios.tcgetattr(c.master) == before


DOCS = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("doc, phrases", [
    ("docs/threat-model.md", ["1 (`propose`) +\n  `max_rounds`", "không có công tắc nào tắt chế độ shell",
                              "cho hành động của chính người làm"]),
    ("README.vi.md", ["1 + `max_rounds`", "không có công tắc nào tắt chế độ shell",
                      "cho hành động của chính người làm", "Không bao giờ `resume` một run `host`"]),
    ("README.md", ["1 + `max_rounds`", "no switch\n  that turns off that shell mode",
                   "only automatic check on the executor's own actions", "Never `resume` a host run"]),
    ("docs/architecture.md", ["1 + `max_rounds`", "Không bao giờ `resume` một run `host`"]),
    ("docs/cao-integration.md", ["không bao giờ\n  `resume` một run `host`"]),
])
def test_docs_say_the_box_is_trusted_and_the_gate_caps_sessions(doc, phrases):
    # I3: tài liệu phải nói đúng thứ cổng giới hạn (số phiên, bước) và không hứa một công tắc tắt shell không có.
    text = (DOCS / doc).read_text()
    for p in phrases:
        assert p in text, (doc, p)


def test_snapshot_removes_review_copies_of_other_repos(gate, tmp_path):
    """Chặng 3: `review/` chỉ còn thứ của các repo trong run này; bản của repo khác (run trước) không để người soát
    đọc nhầm là hiện tại. Không đi theo symlink."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("k")
    old = gate.review / "old-repo"
    old.mkdir(parents=True)
    (old / "a.py").write_text("stale")
    (old / "link").symlink_to(outside, target_is_directory=True)
    for name in ("old-repo.diff", "old-repo.commits", "stray.txt"):
        (gate.review / name).write_text("stale")
    (gate.review / "linked").symlink_to(outside, target_is_directory=True)
    (gate.review / "linked.diff").symlink_to(outside / "keep.txt")
    assert gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})["ok"] is True
    assert sorted(os.listdir(gate.review)) == [REPO, f"{REPO}.commits", f"{REPO}.diff"]
    assert os.listdir(outside) == ["keep.txt"] and (outside / "keep.txt").read_text() == "k"
    assert os.listdir(gate.state / "run" / "hostexec" / f"{RUN}.d") == []


def test_a_review_leftover_that_cannot_be_removed_fails_the_snapshot(gate, monkeypatch):
    for name in ("old\nrepo", "other.diff"):
        (gate.review / name).mkdir(parents=True)
    real = os.rename

    def rename(src, dst, **kw):
        if src == "old\nrepo":
            raise PermissionError(13, "denied")
        return real(src, dst, **kw)
    monkeypatch.setattr(hostexec.os, "rename", rename)
    out = gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})
    assert out == {"ok": False, "error": "an old review copy could not be removed"}
    assert not (gate.review / "other.diff").exists()                  # thứ dời được thì vẫn dời
    # bản mới đã vào chỗ TRƯỚC khi dọn mục lạ: một mục kẹt không để `review/` thiếu bản của run này
    assert {REPO, f"{REPO}.diff", f"{REPO}.commits"} <= set(os.listdir(gate.review))
    [line] = [json.loads(x) for x in hostexec.LOG.read_text().splitlines()]
    assert line["job"] == "snapshot" and line["entry"] == "old\\u000arepo"      # sổ cổng nói mục nào kẹt
