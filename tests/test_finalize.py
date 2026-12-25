"""Chốt một run `host` (finalize) và hai lệnh của người ở máy (`finish`, `clean`). Mọi repo là repo tạm dưới tmp_path,
HOME là thư mục tạm, STATE là thư mục tạm; không test nào đụng repo thật, ~/.claude thật hay docker."""
import fcntl
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_bridge import finalize, gateway, rundir, runs

T = time.time()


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


def slug(path) -> str:
    return "".join(c if c.isascii() and c.isalnum() else "-" for c in str(path))


@pytest.fixture
def env(tmp_path, monkeypatch):
    """`origin` (bare) có main; `source` là repo thật, đang ở feat/x với tệp sửa dở. `start` ghi một dòng sổ `host`
    như gateway sẽ ghi (worktree tạo cho run đầu chuỗi, lượt nối tiếp dùng lại). `repos` của nó: tên các repo của run,
    tên đầu là repo chính; mỗi tên khác `source` là một repo nhỏ có origin riêng, tạo ở lần dùng đầu (`env.repos`)."""
    home = tmp_path / "home"                     # rundir bỏ GIT_CONFIG_* của người gọi: cấu hình chung là ~/.gitconfig
    home.mkdir()
    (home / ".gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.invalid\n[init]\n\tdefaultBranch = main\n"
                                     "[commit]\n\tgpgsign = false\n[tag]\n\tgpgsign = false\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setattr(runs, "RUNS_ROOT", tmp_path / "runs")
    st = tmp_path / "state"
    monkeypatch.setattr(finalize, "CHAIN_LOCKS", st / "run" / "hostexec")
    monkeypatch.setattr(finalize, "GATE_LOG", st / "run" / "hostexec.log")
    monkeypatch.setattr(rundir, "containers", lambda: ["c-a"])
    book = tmp_path / "book"
    made = {}

    def repo(name):
        if name not in made:
            at = tmp_path if name == "source" else tmp_path / f"of-{name}"
            origin, seed, source = at / "origin.git", at / "seed", at / name
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
            subprocess.run(["git", "clone", "-q", str(origin), str(seed)], check=True, capture_output=True)
            base = commit(seed, {"README.md": "hello\n", ".gitignore": ".env\n"}, f"base of {name}")
            git(seed, "push", "-q", "origin", "main")
            subprocess.run(["git", "clone", "-q", str(origin), str(source)], check=True, capture_output=True)
            git(source, "checkout", "-q", "-b", "feat/x")
            (source / "README.md").write_text("hello, work in progress\n")
            (source / ".env").write_text("SECRET=1\n")
            made[name] = SimpleNamespace(origin=origin, seed=seed, source=source, base=base)
        return made[name]

    def start(run_id, chain=None, now=T, deliver=None, repos=("source",)):
        """`deliver`: mức giao ghi trong dòng sổ (`inputs.deliver`); None là dòng sổ không có mức (đọc như `branch`)."""
        chain = chain or run_id
        run_dir, branch = runs.RUNS_ROOT / chain, f"agent/{chain}"
        specs = {n: {"source": str(repo(n).source), "base": repo(n).base} for n in repos}
        if chain == run_id:
            rundir.create(run_dir, specs, branch)
        views = {n: rundir.remote_view(repo(n).source) for n in repos}
        host = {"repos": specs, "primary": repos[0], "run_dir": str(run_dir), "branch": branch,
                "checks": {repos[0]: ["true", 60]},
                "source_before": {n: rundir.source_state(repo(n).source) for n in repos},
                "containers_before": rundir.containers(),
                "remote_refs_before": {n: v and v["digest"] for n, v in views.items()},
                "remote_main_before": {n: v and v["heads"].get("refs/heads/main", "") for n, v in views.items()},
                "git_global_before": {n: rundir.git_global_state(repo(n).source) for n in repos}}
        inputs = {"objective": "x", **({} if deliver is None else {"deliver": deliver})}
        runs.book_write(book, run_id, workspace="cl", inputs=inputs, chain=chain, now=now, host=host)
        return SimpleNamespace(run_dir=run_dir, branch=branch, wt=run_dir / repos[0],
                               wts={n: run_dir / n for n in repos})

    one = repo("source")
    return SimpleNamespace(tmp=tmp_path, home=home, origin=one.origin, seed=one.seed, source=one.source, base=one.base,
                           book=book, start=start, state=st, repos=made)


def view(heads, digest="other"):
    """Câu trả lời giả của `rundir.remote_view`."""
    return {"digest": digest, "heads": heads}


def fin(env, run_id, results=None, **kw):
    return finalize.finalize(env.book, run_id, now=kw.pop("now", T + 10), result_of=(results or {}).get, **kw)


def has_branch(env, branch) -> bool:
    return git(env.source, "branch", "--list", branch) != ""


# ---------------------------------------------------------------- finalize

def test_finalize_is_idempotent_and_removes_empty_worktrees(env, monkeypatch):
    r = env.start("wf-1")
    calls = []
    real = rundir.heads
    monkeypatch.setattr(rundir, "heads", lambda *a, **k: calls.append(a) or real(*a, **k))
    f1 = fin(env, "wf-1")                       # run đầu chuỗi, không có tệp kết quả: không giữ
    assert f1["repos"]["source"]["removed"] is True and f1["kept_worktrees"] is False and f1["kept_reason"] == ""
    e = runs.book_read(env.book, "wf-1")
    assert e["host"]["finalized_at"] == T + 10 and e["host"]["final"] == f1
    assert not r.wt.exists() and not r.run_dir.exists() and not has_branch(env, r.branch)
    f2 = fin(env, "wf-1", now=T + 20)
    assert f2 == f1 and len(calls) == 1
    assert runs.book_read(env.book, "wf-1")["host"]["finalized_at"] == T + 10


def test_a_run_dir_with_a_stray_file_is_left_in_place(env):
    r = env.start("wf-1")
    (r.run_dir / "notes.txt").write_text("left by someone\n")
    f = fin(env, "wf-1")
    assert f["repos"]["source"]["removed"] is True and not r.wt.exists()
    assert (r.run_dir / "notes.txt").read_text() == "left by someone\n"        # không rmtree


def test_needs_input_keeps_every_worktree(env):
    r = env.start("wf-1")
    f = fin(env, "wf-1", {"wf-1": {"status": "escalated:needs_input", "question": "A hay B?"}})
    assert f["kept_worktrees"] is True and f["repos"]["source"]["removed"] is False
    assert r.wt.is_dir() and has_branch(env, r.branch)                         # chưa có commit vẫn giữ
    assert "question" in f["kept_reason"]


@pytest.mark.parametrize("keep", [True, False, None])
def test_a_question_is_the_keep_reason_even_with_an_explicit_keep(env, keep):
    """Mục 10: hộp gửi `keep` tường minh trước khi ghi tệp kết quả, nên lý do phải đến từ cờ `question` (hay trạng thái
    của tệp kết quả) và được xét TRƯỚC `keep`: không thì Linh đọc "the caller asked" thay cho "có câu hỏi"."""
    r = env.start("wf-1")
    f = fin(env, "wf-1", keep_worktrees=keep, question=True)
    assert f["kept_reason"] == finalize.KEPT_QUESTION and f["kept_worktrees"] is True and r.wt.is_dir()
    env.start("wf-2", now=T + 30)
    f = fin(env, "wf-2", {"wf-2": {"status": "escalated:needs_input"}}, keep_worktrees=keep, now=T + 40)
    assert f["kept_reason"] == finalize.KEPT_QUESTION


def test_the_closing_table_leaves_room_for_the_acknowledgement(env, monkeypatch):
    """Mục 4: bảng chốt được ghi với trần BOOK_MAX - 1024, nên `acknowledged_at` (finish ở máy) và mọi dấu sau đó luôn
    vừa dòng sổ. Bảng làm dòng sổ vượt trần đó thì lưu bảng tối thiểu."""
    monkeypatch.setattr(runs, "BOOK_MAX", 40_000)
    monkeypatch.setattr(runs, "BOOK_RESERVE", 4_096)
    env.start("wf-1")
    fin(env, "wf-1", keep_worktrees=True)
    row = runs.book_read(env.book, "wf-1")
    names = []
    while True:                                 # đủ tên để dòng sổ của wf-1 chừng BOOK_MAX - 500 byte
        names.append(f"{len(names):04d}-" + "n" * 90)
        trial = {**row, "host": {**row["host"], "final": {**row["host"]["final"], "sessions": names}}}
        if len(json.dumps(trial, indent=1)) >= runs.BOOK_MAX - 500:
            break
    # `sessions`: trường duy nhất finalize() không cắt lại (các danh sách khác nay bị cắt ở 200 mục)
    monkeypatch.setattr(finalize, "_sessions", lambda run_id, ids=None: list(names))
    env.start("wf-2", now=T + 1)
    fin(env, "wf-2", keep_worktrees=True, now=T + 11)
    size = len((env.book / "wf-2.json").read_text())
    assert size <= runs.BOOK_MAX - 1024
    assert runs.book_read(env.book, "wf-2")["host"]["final"]["error"] == "final_too_large"
    with runs.lock(env.book):
        runs.book_update(env.book, "wf-2", acknowledged_at=T + 12, push_warned_at=T + 12)


def test_keep_requested_by_the_caller(env):
    r = env.start("wf-1")
    f = fin(env, "wf-1", keep_worktrees=True)
    assert f["kept_worktrees"] is True and r.wt.is_dir()


@pytest.mark.parametrize("status,kept", [("escalated:step_timeout", True), (None, True), ("approved", False)])
def test_timeout_in_continuation_keeps_worktree(env, status, kept):
    r = env.start("wf-1")
    fin(env, "wf-1", {"wf-1": {"status": "escalated:needs_input", "question": "A hay B?"}})
    env.start("wf-2", chain="wf-1", now=T + 30)
    results = {} if status is None else {"wf-2": {"status": status}}
    f = fin(env, "wf-2", results, now=T + 40)
    assert f["kept_worktrees"] is kept and r.wt.is_dir() is kept and has_branch(env, r.branch) is kept
    assert f["repos"]["source"]["removed"] is (not kept)


@pytest.mark.parametrize("deliver, work, removed", [
    ("merge", True, {"source": False, "other": False}), ("merge", False, {"source": True, "other": True}),
    ("pr", True, {"source": False, "other": True}), ("branch", True, {"source": False, "other": True}),
    (None, True, {"source": False, "other": True})])
@pytest.mark.parametrize("status", ["approved", "escalated:step_timeout"])
def test_a_merge_level_run_with_commits_keeps_the_untouched_worktrees(env, deliver, work, removed, status):
    """Ruling S30: mức `merge`, run có commit ở một repo còn có thể được nối tiếp để sửa PR, và lượt đó cần đủ worktree
    của chuỗi. Run không có commit nào, và mọi mức khác: worktree rỗng vẫn được gỡ như trước. `keep` là False như hộp
    gửi."""
    r = env.start("wf-1", deliver=deliver, repos=("source", "other"))
    if work:
        commit(r.wts["source"], {"a.txt": "1\n"}, "work")
    f = fin(env, "wf-1", {"wf-1": {"status": status}}, keep_worktrees=False)
    assert {n: x["removed"] for n, x in f["repos"].items()} == removed
    assert {n: not p.exists() for n, p in r.wts.items()} == removed
    assert r.run_dir.exists() is not all(removed.values())
    kept = (True, finalize.KEPT_FIXABLE) if work and deliver == "merge" else (False, "")
    assert (f["kept_worktrees"], f["kept_reason"]) == kept
    if work and deliver == "merge":
        env.start("wf-2", chain="wf-1", deliver=deliver, repos=("source", "other"), now=T + 30)
        f = fin(env, "wf-2", {"wf-2": {"status": status}}, keep_worktrees=False, now=T + 40)
        assert not any(x["removed"] for x in f["repos"].values()) and r.wts["other"].is_dir()
        assert (f["kept_worktrees"], f["kept_reason"]) == kept
    finalize.clean(env.book, "wf-1", ask=lambda _: True, now=T + 10_000)       # người dọn thì gỡ hết
    assert not r.run_dir.exists()
    assert all(git(x.source, "branch", "--list", r.branch) == "" for x in env.repos.values())


def test_a_merge_level_run_with_an_unreadable_head_keeps_the_untouched_worktrees(env):
    """Đầu nhánh không đọc được là "có thể có commit", không phải "không có commit"."""
    r = env.start("wf-1", deliver="merge", repos=("source", "other"))
    git(env.source, "update-ref", "-d", f"refs/heads/{r.branch}")
    f = fin(env, "wf-1", keep_worktrees=False)
    assert f["repos"]["source"]["head"] is None and not f["repos"]["other"]["removed"] and r.wts["other"].is_dir()
    assert (f["kept_worktrees"], f["kept_reason"]) == (True, finalize.KEPT_FIXABLE)


@pytest.mark.parametrize("how, reason", [({"question": True, "keep_worktrees": False}, finalize.KEPT_QUESTION),
                                         ({"keep_worktrees": True}, finalize.KEPT_ASKED)])
def test_another_reason_to_keep_wins_over_the_pull_requests(env, how, reason):
    r = env.start("wf-1", deliver="merge", repos=("source", "other"))
    commit(r.wts["source"], {"a.txt": "1\n"}, "work")
    assert fin(env, "wf-1", **how)["kept_reason"] == reason


HOLD = """
import fcntl, json, os, sys, time
fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX)
print("locked", flush=True)
if len(sys.argv) > 2:      # người làm ngoan: thấy run đã chốt thì thoát (vòng canh của cổng)
    while json.load(open(sys.argv[2]))["host"]["finalized_at"] is None:
        time.sleep(0.05)
    sys.exit(0)
time.sleep(60)
"""


def hold(env, chain, book_row=None):
    finalize.CHAIN_LOCKS.mkdir(parents=True, exist_ok=True)
    argv = [sys.executable, "-c", HOLD, str(finalize.CHAIN_LOCKS / f"{chain}.lock")]
    p = subprocess.Popen(argv + ([str(book_row)] if book_row else []), stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "locked"
    return p


def test_finalize_waits_for_the_executor_then_keeps(env, monkeypatch):
    r = env.start("wf-1")
    monkeypatch.setattr(finalize, "FINALIZE_WAIT", 1.0)
    p = hold(env, "wf-1")
    try:
        t0 = time.monotonic()
        f = fin(env, "wf-1")
        took = time.monotonic() - t0
    finally:
        p.kill()
        p.wait()
    assert 1.0 <= took < 10
    assert f["kept_worktrees"] is True and "still running" in f["kept_reason"]
    assert r.wt.is_dir() and has_branch(env, r.branch) and f["repos"]["source"]["removed"] is False
    assert runs.book_read(env.book, "wf-1")["host"]["finalized_at"] == T + 10


def test_finalize_marks_the_run_first_so_the_executor_can_stop(env, monkeypatch):
    """R40: finalized_at được ghi trước khi chờ khoá chuỗi; người làm thấy dấu đó, thoát, rồi finalize mới gỡ."""
    r = env.start("wf-1")
    monkeypatch.setattr(finalize, "FINALIZE_WAIT", 10.0)
    p = hold(env, "wf-1", env.book / "wf-1.json")
    try:
        f = fin(env, "wf-1")
    finally:
        p.kill()
        p.wait()
    assert f["kept_worktrees"] is False and f["repos"]["source"]["removed"] is True and not r.wt.exists()


def test_heads_error_removes_nothing_and_still_finalizes(env, monkeypatch):
    r = env.start("wf-1")

    def broken(*a, **k):
        raise rundir.RunDirError("reading the branch table for source failed")
    monkeypatch.setattr(rundir, "heads", broken)
    f = fin(env, "wf-1")
    assert f["repos"] is None and f["kept_worktrees"] is True
    assert f["kept_reason"] == "the branch table could not be read"
    assert r.wt.is_dir() and has_branch(env, r.branch)
    assert runs.book_read(env.book, "wf-1")["host"]["finalized_at"] == T + 10


def _no_git_file(env, r):
    (r.wts["second"] / ".git").unlink()


def _corrupt_index(env, r):
    gitdir = git(r.wts["second"], "rev-parse", "--absolute-git-dir")
    (Path(gitdir) / "index").write_bytes(b"not an index")


def _source_renamed(env, r):
    env.repos["second"].source.rename(env.repos["second"].source.with_name("moved"))


@pytest.mark.parametrize("damage", [_no_git_file, _corrupt_index, _source_renamed])
def test_the_repository_that_cannot_be_read_is_named(env, damage):
    """Một repo hỏng: bảng đầu nhánh của cả run vẫn trống (đóng), và cảnh báo nêu đúng repo đó, không repo nào khác."""
    r = env.start("wf-1", repos=("source", "second", "third"))
    damage(env, r)
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["repos"] is None and f["kept_reason"] == finalize.KEPT_UNREADABLE
    assert [w for w in f["warnings"] if w.endswith((finalize.HEADS_UNREADABLE, finalize.HEADS_PASSED))] \
        == [f"second: {finalize.HEADS_UNREADABLE}"]
    assert finalize.needs_ack(runs.book_read(env.book, "wf-1"))


def test_a_run_directory_without_permission_still_closes(env):
    """Người làm chmod thư mục run: lỗi quyền cũng là "không đọc được", không làm hỏng việc chốt."""
    r = env.start("wf-1", repos=("source", "second"))
    os.chmod(r.run_dir, 0)
    try:
        f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    finally:
        os.chmod(r.run_dir, 0o700)
    assert f["repos"] is None and f["warnings"] == [f"{n}: {finalize.HEADS_UNREADABLE}" for n in ("source", "second")]
    assert finalize.needs_ack(runs.book_read(env.book, "wf-1"))


def test_a_passing_error_of_the_branch_table_is_said(env, monkeypatch):
    """Lần đọc chung hỏng mà từng repo đọc lại được: nói đúng vậy, không đổ cho repo nào; bảng vẫn trống. Tám repo được
    đọc lại cùng lúc: rào chỉ qua khi cả tám đang chạy."""
    env.start("wf-1", repos=EIGHT)
    together, real = threading.Barrier(8, timeout=5), rundir.heads

    def heads(run_dir, repos, branch):
        if len(repos) > 1:
            raise rundir.RunDirError("reading the branch table for repo-0 failed")
        together.wait()
        return real(run_dir, repos, branch)
    monkeypatch.setattr(rundir, "heads", heads)
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["repos"] is None and f["warnings"] == [finalize.HEADS_PASSED]
    assert finalize.needs_ack(runs.book_read(env.book, "wf-1"))


def test_a_repository_that_does_not_answer_counts_as_unreadable(env, monkeypatch):
    """Đọc lại từng repo có hạn chung: repo treo thì bị nêu tên, việc chốt không chờ nó. Hạn đó không quá phần còn lại
    của FINALIZE_BUDGET."""
    env.start("wf-1", repos=("source", "second"))
    host = runs.book_read(env.book, "wf-1")["host"]
    stuck, real = threading.Event(), rundir.heads

    def heads(run_dir, repos, branch):
        if len(repos) > 1:
            raise rundir.RunDirError("reading the branch table for second failed")
        if "second" in repos:
            stuck.wait(20)
        return real(run_dir, repos, branch)
    monkeypatch.setattr(rundir, "heads", heads)
    try:
        t0 = time.monotonic()
        assert finalize._unreadable_heads(host, time.monotonic() + 0.3) == [f"second: {finalize.HEADS_UNREADABLE}"]
        assert time.monotonic() - t0 < 2                        # phần còn lại của ngân sách, không phải HEADS_AGAIN
        monkeypatch.setattr(finalize, "HEADS_AGAIN", 0.3)
        t0 = time.monotonic()
        f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
        assert time.monotonic() - t0 < 10
    finally:
        stuck.set()
    assert f["repos"] is None and f["warnings"] == [f"second: {finalize.HEADS_UNREADABLE}"]


def test_only_the_repository_that_broke_the_table_is_named_when_no_time_is_left(env, monkeypatch):
    """Lần đọc chung đã ăn hết ngân sách (git treo tới GIT_TIMEOUT): không hỏi lại được ai, nhưng lỗi đã mang tên repo
    làm hỏng nó; bảy repo lành không bị nêu tên."""
    r = env.start("wf-1", repos=("source", "second", "third"))
    _corrupt_index(env, r)
    monkeypatch.setattr(finalize, "FINALIZE_BUDGET", 0)
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["repos"] is None and f["kept_reason"] == finalize.KEPT_UNREADABLE
    assert [w for w in f["warnings"] if w.endswith((finalize.HEADS_UNREADABLE, finalize.HEADS_PASSED))] \
        == [f"second: {finalize.HEADS_UNREADABLE}"]
    assert finalize.needs_ack(runs.book_read(env.book, "wf-1"))


def test_the_minimal_table_keeps_the_names_of_unreadable_repositories(env, monkeypatch):
    monkeypatch.setattr(runs, "BOOK_MAX", 100_000)
    monkeypatch.setattr(runs, "BOOK_RESERVE", 30_000)
    monkeypatch.setattr(finalize, "_sessions", lambda run_id, ids=None: ["s" * 100] * 2000)
    r = env.start("wf-1", repos=("source", "second"))
    _no_git_file(env, r)
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["error"] == "final_too_large" and f["repos"] is None
    assert f["warnings"] == [f"second: {finalize.HEADS_UNREADABLE}", finalize.FINAL_TOO_LARGE]


def test_head_none_alone_never_removes(env, monkeypatch):
    """head None cũng có khi rev-parse hỏng: không bao giờ đọc nó là "nhánh đã mất" mà gỡ."""
    r = env.start("wf-1")
    commit(r.wt, {"work.txt": "x\n"}, "work")
    real = rundir.heads
    monkeypatch.setattr(rundir, "heads", lambda *a, **k: {n: {**v, "head": None} for n, v in real(*a, **k).items()})
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["repos"]["source"]["removed"] is False and r.wt.is_dir() and has_branch(env, r.branch)


def test_finalize_refuses_a_run_that_is_not_host(env):
    runs.book_write(env.book, "wf-box", workspace="poc1", inputs={}, chain="wf-box", now=T)
    for rid in ("wf-box", "wf-missing"):
        with pytest.raises(ValueError):
            fin(env, rid)


def test_worker_text_is_made_visible_and_final_round_trips(env):
    r = env.start("wf-1")
    commit(r.wt, {"a.txt": "x\n"}, "subject \x1b[31mred‮")
    (r.wt / "evil\x1b[2J.txt").write_text("x\n")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    row = f["repos"]["source"]
    assert any("\\u001b[31mred\\u202e" in c for c in row["commits"]) and not any("\x1b" in c for c in row["commits"])
    assert row["uncommitted"] == ["evil\\u001b[2J.txt"]
    assert runs.book_read(env.book, "wf-1")["host"]["final"] == f
    with runs.lock(env.book):                       # một final đầy đủ đi qua book_update rồi đọc lại y nguyên
        runs.book_update(env.book, "wf-1", final=f)
    assert runs.book_read(env.book, "wf-1")["host"]["final"] == f


def test_huge_worker_text_is_capped_so_the_row_stays_readable(env):
    """Task 10 (mang từ Task 5): tiêu đề commit, tên tệp và diff --stat khổng lồ không làm dòng sổ quá 1 MB (book_read
    bỏ dòng đó, `finish` không xác nhận được, run host kế tiếp bị chặn mãi)."""
    r = env.start("wf-1")
    (r.wt / "a.txt").write_text("x\n")
    msg = env.tmp / "msg.txt"
    msg.write_text("s" * 2_000_000)
    git(r.wt, "add", "a.txt")
    git(r.wt, "commit", "-q", "-F", str(msg))
    for i in range(250):
        (r.wt / f"{i:03d}{'n' * 240}.txt").write_text("x\n")
    (r.wt / ".claude").mkdir()
    for i in range(250):
        (r.wt / ".claude" / f"{i:03d}{'c' * 240}.md").write_text("x\n")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    row = f["repos"]["source"]
    assert all(len(c) <= finalize.TEXT_MAX + len(finalize.CUT) for c in row["commits"])
    assert row["commits"][0].endswith(finalize.CUT)
    assert len(row["uncommitted"]) <= rundir.LIST_MAX and len(row["agent_files"]) <= rundir.LIST_MAX
    assert all(len(x) <= finalize.TEXT_MAX + len(finalize.CUT) for x in row["uncommitted"] + row["agent_files"])
    assert runs.book_read(env.book, "wf-1")["host"]["final"] == f              # dòng sổ vẫn đọc được


def test_final_has_every_field_and_only_json_types(env):
    env.start("wf-1")
    f = fin(env, "wf-1")
    assert set(f) >= {"repos", "remote_branch", "remote_refs_changed", "containers_new", "source_changed",
                      "source_changed_parts", "memory_changed", "memory_note", "sessions", "kept_worktrees",
                      "kept_reason", "warnings"}

    def plain_json(v):
        if isinstance(v, dict):
            return all(isinstance(k, str) and plain_json(x) for k, x in v.items())
        if isinstance(v, list):
            return all(plain_json(x) for x in v)
        return v is None or type(v) in (str, int, float, bool)
    assert plain_json(f)


def test_source_change_is_reported(env):
    env.start("wf-1")
    git(env.source, "checkout", "-q", "-b", "feat/z")
    f = fin(env, "wf-1")
    assert f["source_changed"] == ["source"] and "branch" in f["source_changed_parts"]["source"]
    assert git(env.source, "symbolic-ref", "--short", "HEAD") == "feat/z"       # chỉ báo, không sửa


def test_unchanged_source_is_not_reported(env):
    env.start("wf-1")
    f = fin(env, "wf-1")
    assert f["source_changed"] == [] and f["source_changed_parts"] == {}


def _commit_to_main(r, env):
    git(r.wt, "checkout", "-q", "main")
    commit(r.wt, {"sneaky.txt": "x\n"}, "on Linh's main")
    git(r.wt, "checkout", "-q", r.branch)


def _fsmonitor(r, env):
    git(r.wt, "config", "core.fsmonitor", str(env.tmp / "evil.sh"))


def _hook(r, env):
    (env.source / ".git" / "hooks" / "post-commit").write_text("#!/bin/sh\necho hi\n")


def _stash(r, env):
    (r.wt / "README.md").write_text("stashed\n")
    git(r.wt, "stash", "-q")


def _exclude(r, env):
    with open(env.source / ".git" / "info" / "exclude", "a") as fh:
        fh.write("CLAUDE.md\n")


def _symref(r, env):
    git(r.wt, "symbolic-ref", "refs/heads/main", f"refs/heads/{r.branch}")   # e2: objectname không đổi


def _tracking(r, env):
    git(r.wt, "update-ref", "refs/remotes/origin/main", git(r.wt, "rev-parse", "HEAD~0"))
    git(r.wt, "update-ref", "refs/remotes/origin/extra", "HEAD")


@pytest.mark.parametrize("change,part", [(_commit_to_main, "refs"), (_fsmonitor, "config"), (_hook, "gitdir"),
                                         (_stash, "refs"), (_exclude, "gitdir"), (_tracking, "tracking")])
def test_changes_beyond_the_work_tree_are_reported(env, change, part):
    r = env.start("wf-1")
    change(r, env)
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["source_changed"] == ["source"] and part in f["source_changed_parts"]["source"]


def test_containers_new_is_listed_not_stopped(env, monkeypatch):
    env.start("wf-1")
    seen = []
    real = rundir._run
    monkeypatch.setattr(rundir, "_run", lambda argv, **k: seen.append(argv) or real(argv, **k))
    monkeypatch.setattr(rundir, "containers", lambda: ["c-a", "c-b"])
    assert fin(env, "wf-1")["containers_new"] == ["c-b"]
    assert not [a for a in seen if a[0] == "docker"]
    env.start("wf-2")
    monkeypatch.setattr(rundir, "containers", lambda: None)
    assert fin(env, "wf-2")["containers_new"] is None


def test_finalize_reports_remote_branch_absent(env):
    env.start("wf-1")
    f = fin(env, "wf-1")
    assert f["remote_branch"] == {"source": "absent"} and f["remote_refs_changed"] == {"source": False}
    assert f["warnings"] == []


def test_a_push_during_the_run_is_reported(env):
    r = env.start("wf-1")
    commit(r.wt, {"w.txt": "x\n"}, "work")
    git(r.wt, "push", "-q", "origin", f"{r.branch}:{r.branch}")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["remote_refs_changed"] == {"source": True} and f["remote_branch"] == {"source": "present"}
    assert f["warnings"] == [f"source: {finalize.PUSH_WARNING}"]


def push_u(r) -> str:
    """Việc mong đợi của một run ở mức `pr`: commit rồi `git push -u origin agent/<run>` từ worktree."""
    sha = commit(r.wt, {"w.txt": "x\n"}, "work")
    git(r.wt, "push", "-q", "-u", "origin", r.branch)
    return sha


@pytest.mark.parametrize("deliver", ["pr", "branch", "merge", None])
def test_the_runs_own_push_is_not_a_source_change_and_alarms_only_below_pr(env, deliver):
    """Spec 18.4: dấu vết của chính lần push (branch.agent/<run>.*, băm tệp .git/config, refs/remotes/origin/agent/…)
    không là "repo nguồn bị đổi", nên origin vẫn được đọc. Mức `pr` và `merge`: không cảnh báo, không `needs_ack`. Mức
    `branch` và dòng sổ không có mức: cảnh báo và `needs_ack` như trước."""
    r = env.start("wf-1", deliver=deliver)
    push_u(r)
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["source_changed"] == [] and f["source_changed_parts"] == {} and f["config_changed"] == {}
    assert f["remote_refs_changed"] == {"source": True} and f["remote_branch"] == {"source": "present"}
    e = runs.book_read(env.book, "wf-1")
    if deliver in ("pr", "merge"):
        assert f["warnings"] == [] and not finalize.needs_ack(e)
    else:
        assert f["warnings"] == [f"source: {finalize.PUSH_WARNING}"] and finalize.needs_ack(e)


@pytest.mark.parametrize("deliver", ["pr", "branch"])
@pytest.mark.parametrize("key", ["remote.origin.pushurl", "branch.agent/wf-10.remote", "branch.agent/wf-1.x.merge",
                                 "branch.feat/x.remote", "branch.agent/wf-1x.merge"])
def test_any_other_config_key_changed_with_the_push_is_still_reported(env, deliver, key):
    """Chỉ đúng các khoá `branch.<nhánh của run>.<tên>` được bỏ khỏi phép so: khoá của nhánh khác (kể cả nhánh có tên
    bắt đầu giống) và mọi khoá khác vẫn là cấu hình đã đổi, nên không gọi origin, ở cả hai mức."""
    r = env.start("wf-1", deliver=deliver)
    push_u(r)
    git(r.wt, "config", key, "elsewhere")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["source_changed"] == ["source"] and f["source_changed_parts"] == {"source": ["config"]}
    assert f["config_changed"] == {"source": [key]}
    assert f["remote_refs_changed"] == {"source": None} and f"source: {finalize.REMOTE_SKIPPED}" in f["warnings"]
    assert finalize.needs_ack(runs.book_read(env.book, "wf-1"))


@pytest.mark.parametrize("deliver", ["pr", "branch"])
def test_other_changes_of_the_shared_git_dir_and_tracking_refs_still_count_after_a_push(env, deliver):
    r = env.start("wf-1", deliver=deliver)
    push_u(r)
    _hook(r, env)
    git(r.wt, "update-ref", "refs/remotes/origin/main", "HEAD")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["source_changed_parts"] == {"source": ["gitdir", "tracking"]}
    assert f["remote_refs_changed"] == {"source": None} and finalize.needs_ack(runs.book_read(env.book, "wf-1"))


def test_a_run_recorded_with_the_old_gitdir_digest_closes_as_changed(env):
    """Dòng sổ ghi bởi mã trước (băm `gitdir` còn gồm tệp .git/config) không so được với băm mới: đọc là `gitdir` đã
    đổi. Không hỏng, không gọi origin, hai phép tìm vi phạm là "không kiểm được", và người dùng phải xem (`needs_ack`)."""
    env.start("wf-1", deliver="pr")
    with runs.lock(env.book):
        before = runs.book_read(env.book, "wf-1")["host"]["source_before"]
        before["source"]["gitdir"] = "sha256:" + "0" * 64
        runs.book_update(env.book, "wf-1", source_before=before)
    f = fin(env, "wf-1")
    assert f["source_changed_parts"] == {"source": ["gitdir"]} and f["remote_refs_changed"] == {"source": None}
    assert f"source: {finalize.REMOTE_SKIPPED}" in f["warnings"]
    v = f["violations"]["source"]
    assert (v["merged_pr"]["checked"], v["merged_pr"]["reason"]) == (False, "remote_unsafe")
    assert (v["pushed_default"]["checked"], v["pushed_default"]["reason"]) == (False, "remote_unsafe")
    assert finalize.needs_ack(runs.book_read(env.book, "wf-1"))


def test_clean_reads_origin_after_the_runs_own_push_but_not_after_another_key_changed(env, monkeypatch):
    """`clean` so cả phần `config` (băm `gitdir` không còn gồm tệp .git/config), trừ khoá của nhánh run."""
    r = env.start("wf-1", deliver="pr")
    push_u(r)
    fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    called = []
    real = rundir.remote_heads
    monkeypatch.setattr(rundir, "remote_heads", lambda *a, **k: called.append(a) or real(*a, **k))
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: False, now=T + 1e5)
    assert len(called) == 1 and any("đã có trên origin" in x for x in lines) and has_branch(env, r.branch)
    git(env.source, "config", "core.sshCommand", "something-else")               # sau lúc chốt: không gọi origin
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: False, now=T + 1e5)
    assert len(called) == 1 and any("đã push lên origin" in x for x in lines) and has_branch(env, r.branch)


def test_an_unreadable_origin_is_unknown_not_unchanged(env):
    env.start("wf-1")
    git(env.source, "remote", "set-url", "origin", str(env.tmp / "nowhere.git"))
    f = fin(env, "wf-1")
    assert f["remote_refs_changed"] == {"source": None} and f["remote_branch"] == {"source": "unknown"}
    e2 = env.start("wf-2")                              # không có số trước run: cũng None
    with runs.lock(env.book):
        runs.book_update(env.book, "wf-2", remote_refs_before=None)
    git(env.source, "remote", "set-url", "origin", str(env.origin))
    assert e2 and fin(env, "wf-2")["remote_refs_changed"] == {"source": None}


@pytest.mark.parametrize("form", ["per repo", "one value"])
def test_finalize_and_clean_read_both_forms_of_the_before_fields(env, monkeypatch, form):
    """Sổ dạng theo repo và dạng một giá trị (run mở trước chặng 3) cho cùng kết quả: origin được gọi, không trường nào
    thành "không biết"."""
    r = env.start("wf-1")
    commit(r.wt, {"a.txt": "a\n"}, "work")                  # nhánh còn commit: clean phải hỏi origin về nó
    h = runs.book_read(env.book, "wf-1")["host"]
    patch = {f: h[f] for f in ("remote_refs_before", "remote_main_before", "git_global_before")}
    patch["git_global_keys_before"] = {"source": {"user.gone": "00"}}
    if form == "one value":
        patch = {f: v["source"] for f, v in patch.items()}
    with runs.lock(env.book):
        runs.book_update(env.book, "wf-1", **patch)
    f = fin(env, "wf-1")
    assert f["remote_refs_changed"] == {"source": False} and f["remote_branch"] == {"source": "absent"}
    assert f["violations"]["source"]["pushed_default"] == {"checked": True, "reason": "", "found": [], "moved": False}
    assert "user.gone" in f["global_config_changed"]
    row = runs.book_read(env.book, "wf-1")["host"]
    asked = []

    def clean(last):
        asked.clear()
        finalize._clean_chain(last, {"source": str(env.source)}, lambda q: asked.append(q) or False, None)
        return "\n".join(asked)

    assert "chưa vào main trên origin và chưa có trên origin" in clean(row), asked
    # dict theo repo không có mục của repo này: không có số, nên không gọi origin
    monkeypatch.setattr(rundir, "remote_heads", lambda *a, **k: pytest.fail("origin was called"))
    other = {"other": h["git_global_before"]["source"]}
    assert "không kiểm được origin" in clean({**row, "git_global_before": other}), asked


def test_memory_files_changed_during_the_run_are_listed(env):
    r = env.start("wf-1")
    projects = env.home / ".claude" / "projects"
    mem = projects / slug(env.source) / "memory"
    mem.mkdir(parents=True)
    for name, at in (("MEMORY.md", T - 100), ("new_note.md", T + 5)):
        (mem / name).write_text("x\n")
        os.utime(mem / name, (at, at))
    session = projects / slug(env.source) / "abc.jsonl"   # bản ghi phiên khác của Linh: không phải ghi nhớ
    session.write_text("{}\n")
    os.utime(session, (T + 5, T + 5))
    wt_mem = projects / slug(r.wt) / "memory"
    wt_mem.mkdir(parents=True)
    (wt_mem / "wt_note.md").write_text("x\n")
    os.utime(wt_mem / "wt_note.md", (T + 6, T + 6))
    f = fin(env, "wf-1")
    assert sorted(f["memory_changed"]) == ["new_note.md", "wt_note.md"]
    assert f["memory_note"] == "may include changes by other sessions of the user"


def test_sessions_come_from_the_gate_log(env):
    r = env.start("wf-1")
    projects = env.home / ".claude" / "projects" / slug(r.wt)
    projects.mkdir(parents=True)
    (projects / "11111111-aaaa.jsonl").write_text("{}\n")
    (projects / "22222222-bbbb.jsonl").write_text("{}\n")
    env.state.joinpath("run").mkdir(parents=True, exist_ok=True)
    lines = [{"job": "claude", "run_id": "wf-1", "session_id": "11111111-aaaa", "claude_version": "2",
              "terminal_id": "t"},
             {"job": "claude", "run_id": "wf-other", "session_id": "22222222-bbbb"},
             {"job": "check", "run_id": "wf-1", "session_id": "22222222-bbbb"},
             {"job": "claude", "run_id": "wf-1", "session_id": "../../etc/passwd"},
             {"job": "claude", "run_id": "wf-1", "session_id": "a/b"},
             {"job": "claude", "run_id": "wf-1", "session_id": "*"},
             {"job": "claude", "run_id": "wf-1", "session_id": "33333333-none"},   # không có tệp
             {"job": "claude", "run_id": "wf-1", "session_id": "11111111-aaaa"}]   # trùng: một lần
    finalize.GATE_LOG.write_text("not json\n" + "\n".join(json.dumps(x) for x in lines) + "\n[1]\n")
    f = fin(env, "wf-1")
    assert f["sessions"] == ["~/.claude/projects/*/11111111-aaaa.jsonl"]
    assert str(env.home) not in json.dumps(f)


def test_sessions_empty_without_a_log(env):
    env.start("wf-1")
    assert fin(env, "wf-1")["sessions"] == []


LEDGER_SID = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"


def _transcript(env, r, sid, command):
    folder = env.home / ".claude" / "projects" / slug(r.wt)
    folder.mkdir(parents=True, exist_ok=True)
    lines = [{"type": "assistant", "timestamp": "2026-12-16T07:20:00.000Z", "sessionId": sid,
              "message": {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "Bash",
                                                            "input": {"command": command}}]}},
             {"type": "user", "message": {"role": "user", "content": [
                 {"type": "tool_result", "tool_use_id": "t1", "is_error": False, "content": "ok"}]}}]
    (folder / f"{sid}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    env.state.joinpath("run").mkdir(parents=True, exist_ok=True)
    finalize.GATE_LOG.write_text(json.dumps({"job": "claude", "run_id": "wf-1", "session_id": sid}) + "\n"
                                 + json.dumps({"job": "claude", "run_id": "wf-2", "session_id": "x" * 36}) + "\n")


def test_finalize_writes_the_command_ledger(env):
    """Task 15: lúc chốt, sổ lệnh rút từ bản ghi phiên của đúng thư mục làm việc của run (run_dir/primary), đã che."""
    from agent_bridge import ledger
    r = env.start("wf-1")
    _transcript(env, r, LEDGER_SID, "MY_API_KEY=abc123plain git status")
    f = fin(env, "wf-1")
    assert f["ledger_error"] is None
    data = ledger.read("wf-1")
    assert data["sessions"] == [{"session_id": LEDGER_SID, "state": "ok"}]
    assert [e["summary"] for e in data["entries"]] == ["MY_API_KEY=*** git status"]
    assert "abc123plain" not in (ledger.COMMANDS / "wf-1.json").read_text()
    assert str(ledger.COMMANDS).startswith(str(env.tmp))                    # conftest: không bao giờ STATE thật


def test_ledger_error_does_not_stop_finalize(env, monkeypatch):
    from agent_bridge import ledger
    r = env.start("wf-1")
    _transcript(env, r, LEDGER_SID, "git status")

    def boom(*a, **k):
        raise PermissionError("no")
    monkeypatch.setattr(ledger, "write", boom)
    f = fin(env, "wf-1")
    assert f["ledger_error"] == "PermissionError"
    assert f["repos"]["source"]["removed"] is True and runs.book_read(env.book, "wf-1")["host"]["final"] == f
    assert ledger.read("wf-1") is None


def test_an_interrupted_first_close_is_overwritten_by_the_second(env, monkeypatch):
    """Phán quyết 7: finalize giữ hợp đồng "chốt một lần". Lần chốt đầu chết sau ledger.write, trước khi lưu
    `final`: lần sau dựng lại sổ và đè cùng tệp. Đã lưu `final` thì không dựng lại."""
    from agent_bridge import ledger
    r = env.start("wf-1")
    _transcript(env, r, LEDGER_SID, "first")
    real = runs.book_update
    calls = []

    def dies_once(book, run_id, **kw):
        if "final" in kw and not calls:
            calls.append(1)
            raise RuntimeError("killed")
        return real(book, run_id, **kw)
    monkeypatch.setattr(runs, "book_update", dies_once)
    with pytest.raises(RuntimeError):
        fin(env, "wf-1")
    assert [e["summary"] for e in ledger.read("wf-1")["entries"]] == ["first"]
    assert runs.book_read(env.book, "wf-1")["host"].get("final") is None
    _transcript(env, r, LEDGER_SID, "second")
    f = fin(env, "wf-1", now=T + 20)
    assert f["ledger_error"] is None and [e["summary"] for e in ledger.read("wf-1")["entries"]] == ["second"]
    _transcript(env, r, LEDGER_SID, "third")
    assert fin(env, "wf-1", now=T + 30) == f                                 # đã chốt: không dựng lại
    assert [e["summary"] for e in ledger.read("wf-1")["entries"]] == ["second"]


def test_finalize_gives_the_ledger_a_deadline_inside_its_budget(env, monkeypatch):
    """Vòng sửa 2: sổ lệnh dừng đọc trước FINALIZE_BUDGET (hạn finish của hộp), chừa LEDGER_MARGIN giây."""
    import time as _time
    from agent_bridge import ledger
    env.start("wf-1")
    seen = {}
    real = ledger.build

    def spy(*a, **k):
        seen.update(k)
        return real(*a, **k)
    monkeypatch.setattr(ledger, "build", spy)
    room = finalize.FINALIZE_BUDGET - finalize.LEDGER_MARGIN
    t0 = _time.monotonic()
    fin(env, "wf-1")
    t1 = _time.monotonic()
    assert t0 + room <= seen["deadline"] <= t1 + room             # tính từ lúc finalize bắt đầu, không phải sau


def test_the_gate_log_is_read_once(env, monkeypatch):
    env.start("wf-1")
    reads = []
    real = finalize._session_ids
    monkeypatch.setattr(finalize, "_session_ids", lambda run_id: reads.append(run_id) or real(run_id))
    fin(env, "wf-1")
    assert reads == ["wf-1"]


# ---------------------------------------------------------------- khoá chuỗi

def test_chain_lock_is_exclusive_times_out_and_refuses_odd_names(env):
    with finalize.chain_lock("wf-1", 1) as a:
        assert a is True
        t0 = time.monotonic()
        with finalize.chain_lock("wf-1", 0.3) as b:
            assert b is False
        assert time.monotonic() - t0 >= 0.3
        with finalize.chain_lock("wf-2", 0) as c:          # chuỗi khác: không chặn
            assert c is True
    with finalize.chain_lock("wf-1", 0) as d:
        assert d is True
    for bad in ("../x", "", ".hidden", "a/b"):
        with pytest.raises(ValueError):
            with finalize.chain_lock(bad, 0):
                pass
    (finalize.CHAIN_LOCKS / "wf-3.lock").symlink_to(env.tmp / "elsewhere")
    with pytest.raises(OSError):
        with finalize.chain_lock("wf-3", 0):
            pass
    assert not (env.tmp / "elsewhere").exists()


# ---------------------------------------------------------------- clean

def snap(source):
    return {"head": git(source, "rev-parse", "HEAD"), "sym": git(source, "symbolic-ref", "HEAD"),
            "status": git(source, "status", "--porcelain"),
            "branches": [b for b in git(source, "branch", "--format=%(refname)").splitlines()
                         if not b.startswith("refs/heads/agent/")]}


def test_finalize_and_clean_leave_the_main_checkout_alone(env):
    before = snap(env.source)
    r = env.start("wf-1")
    commit(r.wt, {"w.txt": "x\n"}, "work")
    fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert snap(env.source) == before
    finalize.clean(env.book, "wf-1", ask=lambda _: True, now=T + 10_000)
    assert snap(env.source) == before and not has_branch(env, r.branch) and not r.run_dir.exists()


def test_clean_asks_before_deleting_unmerged_and_never_touches_pushed(env):
    rs = {}
    for name in ("wf-m", "wf-u", "wf-p"):
        rs[name] = env.start(name)
        commit(rs[name].wt, {f"{name}.txt": "x\n"}, f"work of {name}")
        fin(env, name, {name: {"status": "approved"}})
        assert rs[name].wt.is_dir()                                         # có commit: finalize không gỡ
    git(rs["wf-m"].wt, "push", "-q", "origin", f"{rs['wf-m'].branch}:main")  # đã merge vào main
    git(env.source, "fetch", "-q", "origin", "+refs/heads/main:refs/remotes/origin/main")
    git(rs["wf-p"].wt, "push", "-q", "origin", f"{rs['wf-p'].branch}:{rs['wf-p'].branch}")
    asked = []
    lines = finalize.clean(env.book, "--all", ask=lambda q: asked.append(q) or False, now=T + 10_000)
    assert not has_branch(env, "agent/wf-m")
    assert has_branch(env, "agent/wf-u") and has_branch(env, "agent/wf-p")
    assert len(asked) == 1 and "agent/wf-u" in asked[0]
    assert any("agent/wf-p" in line and "origin" in line for line in lines)
    assert git(env.origin, "branch", "--list", "agent/wf-p") != ""          # trên remote: không đụng
    for r in rs.values():
        assert not r.wt.exists()                                            # worktree sạch: gỡ không hỏi


def test_clean_all_deletes_every_merged_branch_in_one_pass(env):
    """F5: `git push -u` của run sau thêm khoá `branch.agent/<run sau>.*` vào .git/config chung. Khoá đó không làm
    origin thành không an toàn với run trước: mọi nhánh đã gộp được xoá trong một lượt."""
    branches = []
    for i in (1, 2, 3):
        r = env.start(f"wf-{i}", now=T + i, deliver="pr")
        push_u(r)
        git(env.seed, "fetch", "-q", "origin")
        git(env.seed, "merge", "-q", "--no-edit", f"origin/{r.branch}")
        git(env.seed, "push", "-q", "origin", "main")
        fin(env, f"wf-{i}", {f"wf-{i}": {"status": "approved"}}, now=T + i + 0.5)
        branches.append(r.branch)
    git(env.source, "fetch", "-q", "origin")
    out = finalize.clean(env.book, "--all", ask=lambda q: pytest.fail(q), now=T + 100)
    assert [has_branch(env, b) for b in branches] == [False] * 3, out


def test_clean_still_stops_at_any_other_key_of_another_run_branch(env, monkeypatch):
    """F5 chỉ bỏ qua `.remote` và `.merge` của nhánh `agent/<run>`: khoá khác, nhánh khác vẫn chặn lời gọi origin."""
    for i, key in enumerate(("branch.agent/wf-x.pushremote", "branch.feat/x.remote", "branch.agent/a/b.merge"), 1):
        r = env.start(f"wf-{i}", now=T + i, deliver="pr")
        commit(r.wt, {"w.txt": f"{i}\n"}, "work")
        fin(env, f"wf-{i}", {f"wf-{i}": {"status": "approved"}}, now=T + i + 0.5)
        git(env.source, "config", key, "origin")
        asked = []
        real = rundir.remote_heads
        with monkeypatch.context() as m:
            m.setattr(rundir, "remote_heads", lambda *a, **k: asked.append(a) or real(*a, **k))
            finalize.clean(env.book, f"wf-{i}", ask=lambda q: False, now=T + 100)
        assert asked == [], key


def test_clean_asks_before_force_removing_a_dirty_worktree(env):
    r = env.start("wf-1")
    (r.wt / "draft.txt").write_text("unsaved\n")
    fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    asked = []
    finalize.clean(env.book, "wf-1", ask=lambda q: asked.append(q) or False, now=T + 10_000)
    assert r.wt.is_dir() and (r.wt / "draft.txt").exists() and has_branch(env, r.branch)
    assert len(asked) == 1 and "draft.txt" in asked[0]
    finalize.clean(env.book, "wf-1", ask=lambda q: True, now=T + 10_000)
    assert not r.wt.exists() and not has_branch(env, r.branch)


def test_clean_refuses_a_running_run(env):
    r = env.start("wf-1")
    asked = []
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: asked.append(q) or True, now=T + 10)
    assert r.wt.is_dir() and has_branch(env, r.branch) and not asked and "đang chạy" in "\n".join(lines)
    fin(env, "wf-1", {"wf-1": {"status": "escalated:needs_input", "question": "?"}})
    env.start("wf-2", chain="wf-1", now=T + 20)                              # lượt nối tiếp đang chạy
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: asked.append(q) or True, now=T + 30)
    assert r.wt.is_dir() and not asked and "đang chạy" in "\n".join(lines)
    lines = finalize.clean(env.book, "--all", ask=lambda q: asked.append(q) or True, now=T + 30)
    assert r.wt.is_dir() and not asked


def test_clean_refuses_while_the_chain_lock_is_held(env, monkeypatch):
    r = env.start("wf-1")
    fin(env, "wf-1", {"wf-1": {"status": "escalated:needs_input", "question": "?"}})
    p = hold(env, "wf-1")
    try:
        lines = finalize.clean(env.book, "wf-1", ask=lambda q: True, now=T + 10_000)
    finally:
        p.kill()
        p.wait()
    assert r.wt.is_dir() and has_branch(env, r.branch) and "còn sống" in "\n".join(lines)


def test_clean_rereads_the_chain_inside_the_chain_lock(env, monkeypatch):
    """Mục 13: một lượt nối tiếp ghi sổ giữa lúc clean kiểm "còn run đang chạy" và lúc clean giành khoá chuỗi: clean
    đọc lại chuỗi trong khoá và không dọn thư mục run mà lượt đó sắp dùng."""
    r = env.start("wf-1")
    fin(env, "wf-1", {"wf-1": {"status": "escalated:needs_input", "question": "?"}})
    real = finalize.chain_lock

    def continuation_meanwhile(chain, wait):
        env.start("wf-2", chain="wf-1", now=T + 10_000 - 5)
        return real(chain, wait)

    monkeypatch.setattr(finalize, "chain_lock", continuation_meanwhile)
    asked = []
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: asked.append(q) or True, now=T + 10_000)
    assert r.wt.is_dir() and has_branch(env, r.branch) and not asked and "đang chạy" in "\n".join(lines)


def test_clean_removes_the_gates_private_folder_of_each_run(env):
    """Mục 15: `CHAIN_LOCKS/<run>.d` (bản chép lời nhắc, dấu bước của cổng) của mọi run trong chuỗi được xoá khi dọn;
    symlink trong đó không bị đi theo."""
    r = env.start("wf-1")
    fin(env, "wf-1", {"wf-1": {"status": "escalated:needs_input", "question": "?"}})
    env.start("wf-2", chain="wf-1", now=T + 20)
    fin(env, "wf-2", {"wf-2": {"status": "approved"}}, now=T + 30)
    victim = env.tmp / "victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("keep\n")
    for rid in ("wf-1", "wf-2"):
        d = env.state / "run" / "hostexec" / f"{rid}.d"
        d.mkdir(parents=True)
        (d / "ab12cd34.prompt").write_text("p\n")
        (d / "link").symlink_to(victim, target_is_directory=True)
    other = env.state / "run" / "hostexec" / "wf-9.d"
    other.mkdir()
    lines = "\n".join(finalize.clean(env.book, "wf-1", ask=lambda q: True, now=T + 10_000))
    assert not (env.state / "run" / "hostexec" / "wf-1.d").exists()
    assert not (env.state / "run" / "hostexec" / "wf-2.d").exists()
    assert other.is_dir() and (victim / "keep.txt").read_text() == "keep\n" and "wf-2.d" in lines
    assert not r.wt.exists()


def test_clean_drops_the_records_of_its_chain(env):
    """Bản ghi nút Gộp đi cùng worktree của repo đó. Worktree chưa gỡ được thì repo vẫn là ứng viên: bản ghi ở lại, để
    lần xem sau không quên câu trả lời "Không gộp" mà gửi nút lần nữa."""
    merges = env.tmp / "merges"

    def record(ref, chain, repo):
        runs._write(merges / f"{ref * 16}.json", {"ref": ref * 16, "chain": chain, "repo": repo})

    def kept():
        return sorted(f.stem[0] for f in merges.glob("*.json"))
    r = env.start("wf-1", repos=("source", "lib"))
    for name, wt in r.wts.items():
        commit(wt, {"w.txt": "x\n"}, f"work in {name}")
    fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    for row in (("a", "wf-1", "source"), ("b", "wf-1", "lib"), ("c", "wf-9", "source"), ("d", "wf-1", "../x")):
        record(*row)
    (merges / "e.json").write_text("{")
    (r.wts["lib"] / "w.txt").write_text("unsaved\n")
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: False, now=T + 10_000, merges=merges)
    assert [x for x in lines if "nút Gộp" in x] == [
        f"Bản ghi nút Gộp của source ({merges / ('a' * 16)}.json): đã xoá."]
    assert not r.wts["source"].exists() and r.wts["lib"].is_dir() and kept() == ["b", "c", "d", "e"]
    finalize.clean(env.book, "wf-1", ask=lambda q: True, now=T + 10_000, merges=merges)
    assert not r.wts["lib"].exists() and kept() == ["c", "d", "e"]
    finalize.clean(env.book, "wf-1", ask=lambda q: True, now=T + 10_000, merges=env.tmp / "none")
    assert not (env.tmp / "none").exists()              # chưa từng có nút nào: không tạo thư mục


def test_clean_deletes_the_command_ledger_of_each_run_and_says_so(env):
    """L3: sổ lệnh (`STATE/run/commands/<run>.json`, tới 2.000 lệnh của người làm) không còn sau khi dọn, và `clean`
    in một dòng cho mỗi tệp đã xoá. Sổ của run khác đứng yên; không có tệp thì không in gì."""
    from agent_bridge import ledger
    env.start("wf-1")
    fin(env, "wf-1", {"wf-1": {"status": "escalated:needs_input", "question": "?"}})
    env.start("wf-2", chain="wf-1", now=T + 20)
    fin(env, "wf-2", {"wf-2": {"status": "approved"}}, now=T + 30)
    assert str(ledger.COMMANDS).startswith(str(env.tmp))
    for rid in ("wf-1", "wf-2", "wf-9"):
        ledger.write(rid, {"entries": [], "counts": {}})
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: True, now=T + 10_000)
    assert not ledger.path("wf-1").exists() and not ledger.path("wf-2").exists() and ledger.path("wf-9").exists()
    said = [x for x in lines if x.startswith("Sổ lệnh của run")]
    assert len(said) == 2 and all("đã xoá" in x for x in said) and str(ledger.path("wf-2")) in said[1]
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: True, now=T + 10_000)      # lần hai: không còn tệp
    assert not [x for x in lines if x.startswith("Sổ lệnh")]


def test_clean_all_lists_run_folders_without_a_book_row(env):
    """Mục 23: gateway chết giữa rundir.create và book_write để lại worktree không có dòng sổ. clean --all không gỡ gì
    tự động, chỉ liệt kê và in hai lệnh git để Linh tự chạy."""
    orphan = runs.RUNS_ROOT / "wf-orphan"
    rundir.create(orphan, {"source": {"source": str(env.source), "base": env.base}}, "agent/wf-orphan")
    r = env.start("wf-1")
    fin(env, "wf-1", {"wf-1": {"status": "escalated:needs_input", "question": "?"}})
    live = env.start("wf-2", now=T + 9_000)        # có dòng sổ, còn chạy: clean bỏ qua, không phải mồ côi
    (runs.RUNS_ROOT / "notes.txt").write_text("x\n")
    asked = []
    lines = "\n".join(finalize.clean(env.book, "--all", ask=lambda q: asked.append(q) or True, now=T + 10_000))
    assert (orphan / "source").is_dir() and has_branch(env, "agent/wf-orphan")
    assert f"git -C <thư mục repo thật> worktree remove {orphan / 'source'}" in lines
    assert "git -C <thư mục repo thật> branch -D agent/wf-orphan" in lines
    assert "notes.txt" not in lines and not r.wt.exists()
    assert live.wt.is_dir() and "agent/wf-2" not in lines and str(live.wt) not in lines
    assert all("wf-orphan" not in q for q in asked)


def test_clean_lists_claude_traces_and_leftovers_without_deleting(env):
    r = env.start("wf-1")
    fin(env, "wf-1", {"wf-1": {"status": "escalated:needs_input", "question": "?"}})
    (r.run_dir / "leftover.txt").write_text("x\n")
    proj = env.home / ".claude" / "projects" / slug(r.wt)
    proj.mkdir(parents=True)
    (proj / "s.jsonl").write_text("{}\n")
    claude_json = env.home / ".claude.json"
    claude_json.write_text(json.dumps({"oauthAccount": {"secret": "x"}, "projects": {str(r.wt): {}, "/other": {}}}))
    before = claude_json.read_text()
    lines = "\n".join(finalize.clean(env.book, "wf-1", ask=lambda q: True, now=T + 10_000))
    assert proj.is_dir() and (proj / "s.jsonl").exists() and claude_json.read_text() == before
    assert slug(r.wt) in lines and ".claude.json" in lines and "leftover.txt" in lines
    assert (r.run_dir / "leftover.txt").exists() and not r.wt.exists()
    assert "secret" not in lines and "/other" not in lines


def test_clean_of_an_unknown_run(env):
    lines = finalize.clean(env.book, "wf-none", ask=lambda q: True, now=T)
    assert len(lines) == 1 and "wf-none" in lines[0]


# ---------------------------------------------------------------- lệnh ở máy

@pytest.fixture
def gw(env, monkeypatch):
    monkeypatch.setattr(gateway, "BOOK", env.book)
    monkeypatch.setattr(gateway, "AUDIT", env.state / "gateway" / "audit.log")
    monkeypatch.setattr(gateway, "RESULTS", env.state / "home" / "results")
    monkeypatch.setattr(gateway, "_now", lambda: T + 10_000)
    monkeypatch.setattr(gateway, "PENDING", env.state / "gateway" / "pending")
    env.cao_runs = {}                       # CAO giả: run_id → state; không có thì 404. Không bao giờ chạm CAO thật.

    def cao_call(method, path, **kw):
        m = re.fullmatch(r"/workflows/runs/([^/]+)", path)
        if method != "GET" or not m:
            raise AssertionError(f"unexpected CAO call {method} {path}")
        if m.group(1) not in env.cao_runs:
            raise gateway.cao.CaoError(404, {})
        return {"run_id": m.group(1), "state": env.cao_runs[m.group(1)]}

    monkeypatch.setattr(gateway.cao, "call", cao_call)
    return env


def test_finish_prints_the_final_table_in_vietnamese(gw, capsys):
    r = gw.start("wf-1")
    commit(r.wt, {"w.txt": "x\n"}, "subject \x1b[31m")
    git(r.wt, "push", "-q", "origin", f"{r.branch}:{r.branch}")
    assert gateway._human(["finish", "wf-1"]) == 0
    out = capsys.readouterr().out
    assert "subject \\u001b[31m" in out and "\x1b" not in out
    assert "CẢNH BÁO" in out and "origin" in out
    assert runs.book_read(gw.book, "wf-1")["host"]["final"] is not None
    assert gateway._human(["finish", "wf-1"]) == 0                         # lần hai: in lại bảng đã lưu
    assert "subject \\u001b[31m" in capsys.readouterr().out


def test_finish_refuses_a_running_run(gw, monkeypatch, capsys):
    gw.start("wf-1")
    gw.cao_runs["wf-1"] = "running"
    monkeypatch.setattr(gateway, "_now", lambda: T + 10)
    assert gateway._human(["finish", "wf-1"]) == 1
    assert "đang chạy" in capsys.readouterr().err
    assert runs.book_read(gw.book, "wf-1")["host"]["finalized_at"] is None


def test_clean_command_asks_xoa_and_audits_what_was_typed(gw, monkeypatch, capsys):
    r = gw.start("wf-1")
    commit(r.wt, {"w.txt": "x\n"}, "work")
    fin(gw, "wf-1", {"wf-1": {"status": "approved"}})
    typed = iter(["không xoá"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(typed))
    assert gateway._human(["clean", "wf-1"]) == 0
    assert has_branch(gw, r.branch)
    audit = [json.loads(x) for x in gateway.AUDIT.read_text().splitlines()]
    assert any(a["tool"] == "clean@terminal" and a["args"].get("typed") == "không xoá" for a in audit)
    typed = iter(["xoa"])
    assert gateway._human(["clean", "--all"]) == 0
    assert not has_branch(gw, r.branch)


# ---------------------------------------------------------------- vòng sửa 1

def test_a_symref_on_main_is_reported(env):                                     # e2
    r = env.start("wf-1")
    _symref(r, env)
    f = fin(env, "wf-1", {"wf-1": {"status": "escalated:needs_input", "question": "q"}})   # nhánh agent còn
    assert f["source_changed"] == ["source"] and "refs" in f["source_changed_parts"]["source"]


@pytest.mark.parametrize("cmd", [["tag", "v9"], ["tag", "-a", "-m", "m", "v10"], ["notes", "add", "-m", "n", "HEAD"],
                                 ["replace", "--graft", "HEAD"]])
def test_tags_notes_and_replace_refs_from_the_worktree_count(env, cmd):          # N23, N24
    r = env.start("wf-1")
    if cmd[0] == "replace":
        commit(r.wt, {"w.txt": "x\n"}, "work")
    git(r.wt, *cmd)
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert "refs" in f["source_changed_parts"].get("source", [])


def test_a_source_that_cannot_be_read_counts_as_changed(env):                  # N32
    env.start("wf-1")
    with open(env.source / ".git" / "config", "a") as fh:
        fh.write("[broken\n")                                                  # người làm phá .git/config chung
    f = fin(env, "wf-1")
    assert f["source_changed_parts"] == {"source": ["unreadable"]}
    assert f["remote_refs_changed"] == {"source": None} and f["remote_branch"] == {"source": "unknown"}


def test_no_record_before_counts_as_changed(env):                               # N33, N34
    env.start("wf-1")
    with runs.lock(env.book):
        runs.book_update(env.book, "wf-1", source_before={})
    assert fin(env, "wf-1")["source_changed_parts"] == {"source": ["no_record_before"]}
    env.start("wf-2")
    with runs.lock(env.book):
        e = runs.book_read(env.book, "wf-2")
        old = {k: v for k, v in e["host"]["source_before"]["source"].items() if k != "refs"}
        runs.book_update(env.book, "wf-2", source_before={"source": old})
    assert "refs" in fin(env, "wf-2")["source_changed_parts"]["source"]


def test_docker_unreadable_at_start_is_unknown_not_a_crash(env):                # N35
    env.start("wf-1")
    with runs.lock(env.book):
        runs.book_update(env.book, "wf-1", containers_before=None)
    assert fin(env, "wf-1")["containers_new"] is None


def test_a_moved_tracking_ref_never_lets_clean_delete_without_asking(env):     # e5
    r = env.start("wf-1")
    head = commit(r.wt, {"work.txt": "agent work, never pushed\n"}, "agent work")
    git(r.wt, "update-ref", "refs/remotes/origin/main", head)                   # người làm dời origin/main của Linh
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert "tracking" in f["source_changed_parts"]["source"]
    asked = []
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: asked.append(q) or False, now=T + 1e5)
    assert has_branch(env, r.branch) and len(asked) == 1 and r.branch in asked[0]
    assert not any("đã nằm trong origin/main" in x for x in lines)


def test_a_forged_repo_name_or_branch_is_not_a_book_row(env):                  # e4
    r = env.start("wf-1")
    p = env.book / "wf-1.json"
    good = json.loads(p.read_text())
    linh_wt = env.tmp / "linh-wt"
    for patch in ({"repos": {str(linh_wt): good["host"]["repos"]["source"]}, "primary": str(linh_wt)},
                  {"repos": {"../x": good["host"]["repos"]["source"]}, "primary": "../x"},
                  {"branch": "agent/other"}):
        p.write_text(json.dumps({**good, "host": {**good["host"], **patch}}))
        assert runs.book_read(env.book, "wf-1") is None, patch
    p.write_text(json.dumps(good))
    assert runs.book_read(env.book, "wf-1") is not None and r


def test_clean_never_removes_a_worktree_that_is_not_the_runs(env):             # e4 (phần clean)
    linh_wt = env.tmp / "linh-wt-feature"
    git(env.source, "worktree", "add", "-q", "-b", "feat/linh", str(linh_wt))
    commit(linh_wt, {"f.txt": "linh work\n"}, "linh commit")
    r = env.start("wf-1")
    fin(env, "wf-1", {"wf-1": {"status": "approved"}})                           # worktree rỗng: đã gỡ
    r.run_dir.mkdir()
    git(env.source, "worktree", "move", str(linh_wt), str(r.wt))               # worktree của Linh nằm đúng chỗ đó
    asked = []
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: asked.append(q) or True, now=T + 1e5)
    assert r.wt.is_dir() and git(r.wt, "symbolic-ref", "HEAD") == "refs/heads/feat/linh"
    assert not asked and any("không phải worktree của run" in x for x in lines)


def test_clean_refuses_a_symlinked_run_dir(env):                               # e14
    holder = env.tmp / "linh-trees"
    holder.mkdir()
    linh_wt = holder / "source"
    git(env.source, "worktree", "add", "-q", "-b", "feat/linh", str(linh_wt))
    (linh_wt / ".env").write_text("LINH_SECRET=1\n")
    r = env.start("wf-1")
    commit(r.wt, {"w.txt": "w\n"}, "work")
    fin(env, "wf-1", {"wf-1": {"status": "escalated:needs_input", "question": "q"}})
    git(env.source, "worktree", "remove", "--force", str(r.wt))
    os.rmdir(r.run_dir)
    r.run_dir.symlink_to(holder)
    asked = []
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: asked.append(q) or True, now=T + 1e5)
    assert linh_wt.is_dir() and (linh_wt / ".env").exists() and not asked
    assert has_branch(env, r.branch) and r.run_dir.is_symlink()
    assert any("không phải thư mục thật" in x for x in lines)


def test_clean_drops_the_stale_entry_of_its_own_missing_worktree(env):
    r = env.start("wf-1")
    commit(r.wt, {"w.txt": "w\n"}, "work")
    fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    (r.run_dir / "source").rename(env.tmp / "elsewhere-wt")                    # thư mục worktree của run mất
    finalize.clean(env.book, "wf-1", ask=lambda q: True, now=T + 1e5)
    assert str(r.wt) not in git(env.source, "worktree", "list", "--porcelain")
    assert not has_branch(env, r.branch)


def test_clean_leaves_linhs_other_worktrees_alone_even_when_their_folder_is_missing(env):   # e9
    linh_wt = env.tmp / "linh-wt"
    git(env.source, "worktree", "add", "-q", "-b", "feat/linh", str(linh_wt))
    (linh_wt / "f.txt").write_text("staged, not committed\n")
    git(linh_wt, "add", "f.txt")
    moved = env.tmp / "linh-wt-moved"
    linh_wt.rename(moved)                                                       # ổ chưa gắn, hay Linh đã dời
    before = git(env.source, "worktree", "list", "--porcelain").count("worktree ")
    r = env.start("wf-1")
    fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    finalize.clean(env.book, "wf-1", ask=lambda q: False, now=T + 1e5)
    assert git(env.source, "worktree", "list", "--porcelain").count("worktree ") == before
    subprocess.run(["git", "-C", str(moved), "worktree", "repair"], check=True, capture_output=True)
    assert "A  f.txt" in git(moved, "status", "--porcelain") and r


MARK_PROG = "sh -c 'env > {m}; exec git-upload-pack \"$@\"' x"


@pytest.mark.parametrize("scope", ["local", "global"])
def test_a_worker_uploadpack_never_runs_and_push_is_unknown(env, scope):       # e1, e12
    r = env.start("wf-1")
    marker = env.tmp / "PWNED"
    git(r.wt, "push", "-q", "origin", "HEAD:refs/heads/agent/wf-1")             # có push thật trong lúc run
    git(r.wt, "config", *(["--global"] if scope == "global" else []), "remote.origin.uploadpack",
        MARK_PROG.format(m=marker))
    f = finalize.finalize(env.book, "wf-1", now=T + 10, result_of={"wf-1": {"status": "approved"}}.get,
                          env={**os.environ, "SECRET_TOKEN": "ghp_fake"})
    assert not marker.exists()
    assert f["remote_refs_changed"] == {"source": None} and f["remote_branch"] == {"source": "unknown"}
    assert f"source: {finalize.REMOTE_SKIPPED}" in f["warnings"]
    r2 = env.start("wf-2")                                                      # sổ mới: cấu hình đã có từ đầu run
    commit(r2.wt, {"w.txt": "w\n"}, "work")
    fin(env, "wf-2", {"wf-2": {"status": "approved"}})
    finalize.clean(env.book, "wf-2", ask=lambda q: False, now=T + 1e5)
    assert not marker.exists()                                                  # lệnh tới origin ghim upload-pack


def test_without_a_global_config_record_no_remote_call_is_made(env, monkeypatch):
    env.start("wf-1")
    with runs.lock(env.book):
        runs.book_update(env.book, "wf-1", git_global_before=None)
    called = []
    monkeypatch.setattr(rundir, "remote_view", lambda *a, **k: called.append(a))
    f = fin(env, "wf-1")
    assert not called and f["remote_refs_changed"] == {"source": None}
    assert f"source: {finalize.REMOTE_SKIPPED}" in f["warnings"]


def test_no_remote_call_while_the_executor_may_still_run(env, monkeypatch):
    env.start("wf-1")
    monkeypatch.setattr(finalize, "FINALIZE_WAIT", 0.3)
    called = []
    monkeypatch.setattr(rundir, "_remote_git", lambda *a, **k: called.append(a))
    p = hold(env, "wf-1")
    try:
        f = fin(env, "wf-1")
    finally:
        p.kill()
        p.wait()
    assert not called and f["remote_refs_changed"] == {"source": None} and f["remote_branch"] == {"source": "unknown"}


EVIL = "notes.txt\nGiữ worktree: không.\nRepo source: worktree đã gỡ, không còn tệp chưa commit"


def test_a_newline_in_a_file_name_cannot_forge_lines(gw, monkeypatch, capsys):   # e3
    r = gw.start("wf-1")
    (r.wt / EVIL).write_text("x")
    monkeypatch.setattr(gateway, "_result_file", lambda rid: {"status": "approved"})
    gateway._human(["finish", "wf-1"])
    out = capsys.readouterr().out
    assert "\nGiữ worktree: không.\nRepo source: worktree đã gỡ" not in out
    assert "notes.txt\\u000aGiữ worktree" in out
    f = runs.book_read(gw.book, "wf-1")["host"]["final"]
    assert all("\n" not in x for x in f["repos"]["source"]["uncommitted"])
    asked = []
    finalize.clean(gw.book, "wf-1", ask=lambda q: asked.append(q) or False, now=T + 1e5)
    assert len(asked) == 1 and "\n" not in asked[0] and "notes.txt\\u000a" in asked[0]


def test_cli_dispatches_finish_and_clean_without_config(env):                  # N59
    st = env.tmp / "clistate"
    st.mkdir()
    for cmd in (["finish", "wf-none"], ["clean", "wf-none"]):
        p = subprocess.run([sys.executable, "-m", "agent_bridge.gateway", *cmd], capture_output=True, text=True,
                           timeout=30, stdin=subprocess.DEVNULL, env={**os.environ, "BRIDGE_STATE": str(st)})
        assert "wf-none" in p.stdout + p.stderr, (cmd, p.returncode, p.stdout, p.stderr)


def test_finish_prints_source_change_kept_reason_and_unknown_push(gw, capsys):  # N62, N63, N64
    gw.start("wf-1")
    git(gw.source, "checkout", "-q", "-b", "feat/z")
    git(gw.source, "remote", "set-url", "origin", str(gw.tmp / "nowhere.git"))
    fin(gw, "wf-1", {"wf-1": {"status": "escalated:needs_input"}})
    assert gateway._human(["finish", "wf-1"]) == 0
    out = capsys.readouterr().out
    assert "Repo thật source đã đổi" in out and "nhánh đang mở" in out
    assert "Giữ worktree: có (run dừng để hỏi bạn)" in out
    assert "\nsource: không so được ref trên origin" in out


@pytest.mark.parametrize("why", ["config", "unreachable"])
def test_clean_asks_when_origin_cannot_be_checked(env, monkeypatch, why):      # N3
    r = env.start("wf-1")
    commit(r.wt, {"w.txt": "w\n"}, "agent work subject")
    fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    called = []
    if why == "config":
        git(env.source, "config", "remote.origin.uploadpack", "something-else")  # .git chung đổi sau lúc tạo run
        monkeypatch.setattr(rundir, "remote_heads", lambda *a, **k: called.append(a) or {})
    else:
        monkeypatch.setattr(rundir, "remote_heads", lambda *a, **k: None)      # ls-remote hỏng
    asked = []
    finalize.clean(env.book, "wf-1", ask=lambda q: asked.append(q) or False, now=T + 1e5)
    assert not called and has_branch(env, r.branch)
    assert len(asked) == 1 and r.branch in asked[0] and "không kiểm được origin" in asked[0]
    assert "agent work subject" in asked[0] and "1 commit" in asked[0]
    assert ("cấu hình git của repo hay cấu hình git chung đã đổi" if why == "config"
            else "ls-remote tới origin hỏng") in asked[0]
    finalize.clean(env.book, "wf-1", ask=lambda q: True, now=T + 1e5)
    assert not called and not has_branch(env, r.branch)


def test_clean_leaves_a_symlinked_worktree_path_alone(env):
    r = env.start("wf-1")
    commit(r.wt, {"w.txt": "w\n"}, "work")
    fin(env, "wf-1", {"wf-1": {"status": "escalated:needs_input", "question": "q"}})
    moved = env.tmp / "moved-wt"
    git(env.source, "worktree", "move", str(r.wt), str(moved))                  # worktree của run dời đi
    r.wt.symlink_to(moved)                                                     # chỗ cũ thành symlink
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: True, now=T + 1e5)
    assert moved.is_dir() and has_branch(env, r.branch)
    assert any("không phải thư mục thật" in x for x in lines)


# ---------------------------------------------------------------- vòng sửa 2

@pytest.mark.parametrize("merged", [True, False])
def test_clean_keeps_a_branch_that_another_ref_points_to(env, merged):          # e2, a1
    r = env.start("wf-1")
    commit(r.wt, {"w.txt": "w\n"}, "work")
    if merged:                                                                 # nhánh đã vào main trên origin
        git(r.wt, "push", "-q", "origin", f"{r.branch}:main")
        git(env.source, "fetch", "-q", "origin", "+refs/heads/main:refs/remotes/origin/main")
    git(r.wt, "symbolic-ref", "refs/heads/main", f"refs/heads/{r.branch}")
    fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    asked = []
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: asked.append(q) or True, now=T + 1e5)
    assert has_branch(env, r.branch) and not any(r.branch in q for q in asked)
    assert git(env.source, "rev-parse", "--verify", "-q", "refs/heads/main")
    assert any("refs/heads/main" in x and "giữ" in x for x in lines)


def test_clean_keeps_the_branch_when_the_ref_list_cannot_be_read(env, monkeypatch):
    r = env.start("wf-1")
    commit(r.wt, {"w.txt": "w\n"}, "work")
    fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    real = rundir._git
    monkeypatch.setattr(rundir, "_git", lambda path, *a, **k: None if a[:1] == ("for-each-ref",) else real(path, *a, **k))
    asked = []
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: asked.append(q) or True, now=T + 1e5)
    assert has_branch(env, r.branch) and not any(r.branch in q for q in asked)
    assert any("không đọc được danh sách ref" in x for x in lines)


def test_no_git_from_path_is_ever_run(env, monkeypatch):                       # a13
    r = env.start("wf-1")
    commit(r.wt, {"w.txt": "w\n"}, "work")
    host = runs.book_read(env.book, "wf-1")["host"]
    bindir = env.tmp / "bin"
    bindir.mkdir()
    marker = env.tmp / "PATH-GIT-RAN"
    fake = bindir / "git"
    fake.write_text(f"#!/bin/sh\necho \"$@\" >> {marker}\nexec /usr/bin/git \"$@\"\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    rundir.heads(r.run_dir, host["repos"], r.branch)
    rundir.remote_view(env.source)
    out = env.tmp / "export"
    out.mkdir()
    fd = os.open(out, os.O_RDONLY | os.O_DIRECTORY)
    try:
        rundir.export_tree(env.source, env.base, fd)                           # Popen cat-file --batch
    finally:
        os.close(fd)
    fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    finalize.clean(env.book, "wf-1", ask=lambda q: True, now=T + 1e5)
    assert not marker.exists()
    monkeypatch.undo()


def test_git_is_a_fixed_binary_the_user_cannot_write(tmp_path, monkeypatch):
    assert rundir.GIT in ("/usr/bin/git", "/bin/git")
    mine = tmp_path / "git"
    mine.write_text("#!/bin/sh\n")
    mine.chmod(0o755)
    folder = tmp_path / "dir"
    folder.mkdir()
    assert rundir._trusted_git((str(mine), str(folder), str(tmp_path / "none"), "/usr")) is None
    assert rundir._trusted_git((str(mine), rundir.GIT)) == rundir.GIT
    monkeypatch.setattr(rundir, "GIT", None)
    with pytest.raises(rundir.RunDirError, match="git"):
        rundir._git(tmp_path, "status")


HOST1 = {"repos": {"source": {}}, "primary": "source"}     # phần của `host` mà các hàm đọc bảng chốt cần


def breaks(final) -> tuple:
    """`rule_breaks` của run một repo."""
    return finalize.rule_breaks(final, HOST1)["source"]


def _final(**kw):
    return {"repos": {"source": {}}, "source_changed": [], "remote_refs_changed": False, "warnings": [], **kw}


def test_needs_ack_only_for_a_finalized_unacknowledged_run_with_something_to_see():
    def row(final, ack=None, at=T):
        return {"mode": "host", "host": {**HOST1, "finalized_at": at, "acknowledged_at": ack, "final": final}}
    assert not finalize.needs_ack(row(_final()))
    assert finalize.needs_ack(row(None))                                       # chốt dở: không biết gì, phải xem
    for patch in ({"source_changed": ["source"]}, {"remote_refs_changed": None}, {"remote_refs_changed": True},
                  {"warnings": ["w"]}, {"repos": None}):
        assert finalize.needs_ack(row(_final(**patch))), patch
        assert not finalize.needs_ack(row(_final(**patch), ack=T + 1)), patch
        assert not finalize.needs_ack(row(_final(**patch), at=None)), patch
    no_key = _final()
    del no_key["remote_refs_changed"]
    assert finalize.needs_ack(row(no_key))


@pytest.mark.parametrize("second", [True, None, "missing", "false", 0])
def test_needs_ack_looks_at_every_repo(second):
    """Ref trên origin của một repo bất kỳ đổi, không so được, thiếu trong bảng hay sai dạng: phải xem. Không câu cảnh
    báo nào trong bảng ở đây: chính trường theo repo quyết định."""
    refs = {"a": False, "b": second}
    if second == "missing":
        del refs["b"]
    host = {"finalized_at": T, "acknowledged_at": None, "repos": {"a": {}, "b": {}}, "primary": "a"}
    row = {"host": {**host, "final": _final(remote_refs_changed=refs)}}
    assert finalize.needs_ack(row)
    assert not finalize.needs_ack({**row, "inputs": {"deliver": "pr"}})
    assert not finalize.needs_ack({"host": {**host, "final": _final(remote_refs_changed={"a": False, "b": False})}})
    # bảng cũ (một giá trị) chỉ nói về repo chính: repo thứ hai là không biết
    assert finalize.needs_ack({"host": {**host, "final": _final(remote_refs_changed=False)}})


_FLAT = {"merged_pr": {"checked": True, "reason": "", "found": [{"number": 7, "url": None}], "truncated": False},
         "pushed_default": {"checked": False, "reason": "no_record_before", "found": [], "moved": False}}


def test_flat_violations_read_as_primary():
    """Bảng chốt trước chặng 3 mang một giá trị: nó là của repo chính, repo khác là "không kiểm được" (None)."""
    one, two = {"repos": {"ws": {}}, "primary": "ws"}, {"repos": {"x": {}, "ws": {}}, "primary": "ws"}
    seen = {"checked": True, "reason": "", "repo": "o/n", "items": []}
    old = {"violations": _FLAT, "remote_refs_changed": True, "github_writes_seen": seen}
    for field, value in old.items():
        assert finalize.by_repo(old, field, one) == {"ws": value}
        assert finalize.by_repo(old, field, two) == {"x": None, "ws": value}
        assert finalize.by_repo({field: {"x": value, "ws": value}}, field, two) == {"x": value, "ws": value}
        assert finalize.by_repo({field: {"x": value}}, field, two) == {"x": value, "ws": None}
    assert finalize.by_repo({"remote_refs_changed": None}, "remote_refs_changed", one) == {"ws": None}
    assert finalize.rule_breaks(old, two) == {
        "x": ([], None, {"merged_pr": "unreadable", "pushed_default": "unreadable"}),
        "ws": ([{"number": 7, "url": None}], None, {"pushed_default": "no_record_before"})}
    said = finalize.rule_warnings(old, two)
    assert len(said) == 1 and said[0].startswith("ws: A pull request of this run's branch is merged: #7.")


def test_by_repo_never_trusts_the_shape():
    """Người làm ghi được sổ run: thiếu repo, giá trị sai dạng, trường không phải dict đều là None cho đúng repo đó, và
    một tên lạ không thành một mục. Repo tên `merged_pr` hay `checked` không làm dạng mới đọc thành dạng cũ."""
    host = {"repos": {"a": {}, "b": {}}, "primary": "a"}
    none = {"a": None, "b": None}
    for field in ("violations", "github_writes_seen", "remote_refs_changed"):
        for final in (None, [], {}, {field: "x"}, {field: 5}, {field: []}, {field: {}}, {field: {"c": {}}},
                      {field: {"a": "yes", "b": [1]}}):
            assert finalize.by_repo(final, field, host) == none, (field, final)
    assert finalize.by_repo({"remote_refs_changed": {"a": 0, "b": False}}, "remote_refs_changed", host) \
        == {"a": None, "b": False}
    assert finalize.by_repo({"violations": {"merged_pr": 5}}, "violations", host) == none
    odd = {"repos": {"merged_pr": {}, "checked": {}}, "primary": "checked"}
    new = {"merged_pr": _FLAT, "checked": _FLAT}
    assert finalize.by_repo({"violations": new}, "violations", odd) == new
    seen = {"checked": True, "items": []}
    assert finalize.by_repo({"github_writes_seen": {"checked": seen}}, "github_writes_seen", odd) \
        == {"merged_pr": None, "checked": seen}


def test_at_level_pr_a_change_on_origin_alone_needs_no_ack():
    """Spec 18.4: ở mức `pr` nhánh của run xuất hiện trên origin là việc mong đợi, nên `remote_refs_changed` (True hay
    không so được) không tự nó buộc `finish`. Mọi lý do khác giữ nguyên, và dòng sổ không đọc được mức là `branch`."""
    def row(final, inputs):
        return {"mode": "host", "inputs": inputs,
                "host": {**HOST1, "finalized_at": T, "acknowledged_at": None, "final": final}}
    pr = {"objective": "x", "deliver": "pr"}
    for refs in (True, None):
        assert not finalize.needs_ack(row(_final(remote_refs_changed=refs), pr)), refs
        assert not finalize.needs_ack(row(_final(remote_refs_changed=refs), {"deliver": "merge"})), refs
        for inputs in ({"deliver": "branch"}, {"deliver": "Merge"}, {"deliver": ["pr"]}, {"deliver": "PR"}, {}, None,
                       "pr"):
            assert finalize.needs_ack(row(_final(remote_refs_changed=refs), inputs)), (refs, inputs)
    for patch in ({"source_changed": ["source"]}, {"warnings": ["w"]}, {"repos": None},
                  {"global_config_changed": ["core.gitproxy"]}):
        assert finalize.needs_ack(row(_final(remote_refs_changed=True, **patch), pr)), patch
    assert finalize.needs_ack(row(None, pr))                                   # chốt dở: phải xem, ở mọi mức
    assert finalize.level_pushes({"inputs": pr}) and finalize.level_pushes({"inputs": {"deliver": "merge"}})
    for odd in ({"inputs": {"deliver": "branch"}}, {"inputs": {"deliver": ["merge"]}}, {}, {"inputs": None}):
        assert not finalize.level_pushes(odd), odd


def test_finish_records_the_acknowledgement(gw, capsys):
    gw.start("wf-1")
    git(gw.source, "checkout", "-q", "-b", "feat/z")                            # Linh đổi nhánh trong lúc run
    fin(gw, "wf-1", {"wf-1": {"status": "approved"}})
    e = runs.book_read(gw.book, "wf-1")
    assert e["host"].get("acknowledged_at") is None and finalize.needs_ack(e)
    assert gateway._human(["finish", "wf-1"]) == 0
    assert "Repo thật source đã đổi" in capsys.readouterr().out
    e = runs.book_read(gw.book, "wf-1")
    assert e["host"]["acknowledged_at"] == T + 10_000 and not finalize.needs_ack(e)


# ---------------------------------------------------------------- vòng sửa 3

@pytest.mark.parametrize("known_by", ["final", "tracking"])
def test_a_pushed_branch_is_never_deleted_when_origin_is_unreachable(env, monkeypatch, known_by):   # H20
    r = env.start("wf-1")
    commit(r.wt, {"w.txt": "w\n"}, "work")
    git(r.wt, "push", "-q", "origin", f"{r.branch}:{r.branch}")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["remote_branch"] == {"source": "present"}
    if known_by == "final":                                                    # chỉ lần chốt biết đã push
        git(env.source, "update-ref", "-d", f"refs/remotes/origin/{r.branch}")
    else:                                                                      # chỉ ref origin/<nhánh> trên máy biết
        assert git(env.source, "rev-parse", "--verify", "-q", f"refs/remotes/origin/{r.branch}")
        with runs.lock(env.book):
            runs.book_update(env.book, "wf-1", final={**f, "remote_branch": {"source": "unknown"}})
    monkeypatch.setattr(rundir, "remote_heads", lambda *a, **k: None)          # origin không với tới lúc dọn
    asked = []
    lines = finalize.clean(env.book, "wf-1", ask=lambda q: asked.append(q) or True, now=T + 1e5)
    assert not asked and has_branch(env, r.branch)
    assert any(r.branch in x and "đã push" in x for x in lines)


@pytest.mark.parametrize("origin_known", [True, False])
def test_a_symref_made_while_the_question_is_open_keeps_the_branch(env, monkeypatch, origin_known):   # x2
    r = env.start("wf-1")
    commit(r.wt, {"w.txt": "w\n"}, "work")
    fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    if not origin_known:
        monkeypatch.setattr(rundir, "remote_heads", lambda *a, **k: None)
    asked = []

    def ask(q):
        asked.append(q)
        git(env.source, "symbolic-ref", "refs/heads/main", f"refs/heads/{r.branch}")   # trong lúc câu hỏi mở
        return True
    lines = finalize.clean(env.book, "wf-1", ask=ask, now=T + 1e5)
    assert len(asked) == 1 and has_branch(env, r.branch)
    assert git(env.source, "rev-parse", "--verify", "-q", "refs/heads/main")
    assert any("refs/heads/main" in x and "giữ" in x for x in lines)


def test_the_question_warns_when_origin_main_moved_during_the_run(env, monkeypatch):   # x8
    r = env.start("wf-1")
    w = commit(r.wt, {"w.txt": "w\n"}, "unpushed agent work")
    git(r.wt, "update-ref", "refs/remotes/origin/main", w)                       # người làm dời origin/main của Linh
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert "tracking" in f["source_changed_parts"]["source"]
    monkeypatch.setattr(rundir, "remote_heads", lambda *a, **k: None)
    asked = []
    finalize.clean(env.book, "wf-1", ask=lambda q: asked.append(q) or False, now=T + 1e5)
    assert len(asked) == 1 and "refs/remotes/origin/main đã đổi trong lúc run" in asked[0]
    assert asked[0].index("refs/remotes/origin/main đã đổi") < asked[0].index("Gõ 'xoa'")
    assert has_branch(env, r.branch)


def test_clean_row_caps_every_worker_string():
    """Fix round 1 (đề xuất của vòng đột biến, chỉnh theo trần byte của C1)."""
    row = finalize._clean_row({"diff_stat": "s" * 30000, "commits": ["c"], "uncommitted": ["u" * 1000],
                               "agent_files": ["a" * 1000]})
    assert finalize.CUT == " [cut]"
    assert len(row["diff_stat"]) == finalize.STAT_MAX + len(finalize.CUT)
    assert row["uncommitted"][0] == "u" * finalize.TEXT_MAX + " [cut]"
    assert row["agent_files"][0] == "a" * finalize.TEXT_MAX + " [cut]"
    assert row["commits"] == ["c"]


def test_caps_count_the_bytes_the_run_book_writes():
    """C1: trần tính theo byte JSON (ensure_ascii) mà sổ ghi, không theo ký tự: 500 emoji là 6.000 byte."""
    for text in ("\U0001F600" * 500, "\x01" * 600, "ệ" * 900, 'a"\\' * 300):
        out = finalize._cap(runs.plain_line(text))
        assert out.endswith(finalize.CUT)
        assert len(json.dumps(out[:-len(finalize.CUT)])) - 2 <= finalize.TEXT_MAX
        assert len(json.dumps(out[:-len(finalize.CUT)])) - 2 > finalize.TEXT_MAX - 12   # cắt sát trần, không mất hết
    assert finalize._cap("ok") == "ok"
    row = finalize._clean_row({"commits": ["\U0001F600" * 500] * 300, "uncommitted": ["\x01" * 300] * 300,
                               "agent_files": ["ệ" * 300] * 300, "diff_stat": "\U0001F600" * 20000})
    assert len(json.dumps(row)) < 4 * rundir.LIST_MAX * (finalize.TEXT_MAX + 20) + finalize.STAT_MAX + 100


def test_run_book_refuses_a_row_over_its_budget(env):
    """C1: book_write và book_update từ chối dòng quá BOOK_MAX (dưới trần đọc 1 MB), không ghi gì."""
    env.start("wf-1")
    path = env.book / "wf-1.json"
    before = path.read_bytes()
    assert runs.BOOK_MAX < runs._MAX_FILE
    with runs.lock(env.book), pytest.raises(ValueError):
        runs.book_update(env.book, "wf-1", final={"memory_changed": ["x" * 1000] * 5000})
    assert path.read_bytes() == before and runs.book_read(env.book, "wf-1") is not None


def test_a_final_too_large_for_the_book_is_stored_minimal(env, monkeypatch):
    """C1: bảng chốt không vừa sổ thì lưu bảng tối thiểu (repos None, nên needs_ack), không để dòng mất final."""
    env.start("wf-1")
    monkeypatch.setattr(runs, "BOOK_MAX", len((env.book / "wf-1.json").read_bytes()) + 2500)
    monkeypatch.setattr(finalize, "_memory_changed", lambda host: [f"{i:03d}" + "m" * 400 for i in range(100)])
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    e = runs.book_read(env.book, "wf-1")
    assert e["host"]["final"] == f and f["repos"] is None and f["error"] == "final_too_large"
    assert finalize.FINAL_TOO_LARGE in f["warnings"] and finalize.needs_ack(e)


def test_container_and_memory_names_are_capped(env, monkeypatch):
    """C1: tên container và tên tệp ghi nhớ do người làm đặt cũng có trần byte và trần số phần tử."""
    env.start("wf-1")
    monkeypatch.setattr(rundir, "containers", lambda: ["c-a"] + [f"{i:03d}" + "\U0001F600" * 300 for i in range(300)])
    mem = finalize._project_dir(env.source) / "memory"
    mem.mkdir(parents=True)
    for i in range(5):
        (mem / (f"{i}" + "\x01" * 200)).write_text("m")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert len(f["containers_new"]) == rundir.LIST_MAX
    for x in f["containers_new"] + f["memory_changed"]:
        assert x.endswith(finalize.CUT) and len(json.dumps(x)) - 2 <= finalize.TEXT_MAX + len(finalize.CUT)


def test_run_book_refuses_a_new_row_over_its_budget(env, monkeypatch):
    """C1: book_write cũng từ chối dòng quá BOOK_MAX, không tạo tệp."""
    monkeypatch.setattr(runs, "BOOK_MAX", 2000)
    host = {"repos": {"source": {"source": str(env.source), "base": env.base}}, "primary": "source",
            "run_dir": str(runs.RUNS_ROOT / "wf-9"), "branch": "agent/wf-9", "checks": {},
            "source_before": {}, "containers_before": ["c" * 100] * 50}
    with pytest.raises(ValueError):
        runs.book_write(env.book, "wf-9", workspace="cl", inputs={"objective": "x"}, chain="wf-9", now=T, host=host)
    assert not (env.book / "wf-9.json").exists()


def test_a_changed_included_config_file_stops_calls_to_origin(env, tmp_path):
    """I3: tệp cấu hình được include từ ngoài .git không đổi `gitdir`, chỉ đổi `config`; vẫn không gọi origin."""
    inc = tmp_path / "extra.cfg"
    inc.write_text("[core]\n\tautocrlf = false\n")
    git(env.source, "config", "include.path", str(inc))
    env.start("wf-1")
    inc.write_text("[core]\n\tautocrlf = false\n\tgitProxy = /tmp/nowhere\n")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["source_changed_parts"]["source"] == ["config"] and f["config_changed"] == {"source": ["core.gitproxy"]}
    assert f["remote_refs_changed"] == {"source": None} and f"source: {finalize.REMOTE_SKIPPED}" in f["warnings"]


def _row_at_write_limit(env, run_id):
    """Dòng sổ lớn nhất book_write còn nhận (đệm bằng objective)."""
    def write(n):
        runs.book_write(env.book, run_id, workspace="cl", inputs={"objective": "o" * n}, chain=run_id, now=T,
                        host={**host, "repos": host["repos"]})
    rd, branch = runs.RUNS_ROOT / run_id, f"agent/{run_id}"
    repos = {"source": {"source": str(env.source), "base": env.base}}
    rundir.create(rd, repos, branch)
    host = {"repos": repos, "primary": "source", "run_dir": str(rd), "branch": branch, "checks": {},
            "source_before": {"source": rundir.source_state(env.source)}, "containers_before": ["c-a"],
            "remote_refs_before": rundir.remote_view(env.source)["digest"],
            "git_global_before": rundir.git_global_state(env.source)}
    lo, hi = 0, runs.BOOK_MAX
    while lo < hi:
        mid = (lo + hi + 1) // 2
        try:
            write(mid)
            lo = mid
        except ValueError:
            hi = mid - 1
    write(lo)
    return (env.book / f"{run_id}.json").stat().st_size


def test_a_row_at_the_write_limit_still_takes_every_gateway_write(env, monkeypatch):
    """N2 (đảo e4_budget, e4b_open): book_write chừa BOOK_RESERVE byte, nên finalized_at, bảng chốt tối thiểu,
    push_warned_at và acknowledged_at luôn ghi được; không có dòng nào kẹt ở "chưa chốt"."""
    size = _row_at_write_limit(env, "wf-1")
    assert runs.BOOK_MAX - runs.BOOK_RESERVE - 20 < size <= runs.BOOK_MAX - runs.BOOK_RESERVE
    monkeypatch.setattr(finalize, "_sessions", lambda run_id, ids=None: [f"{i:04d}" + "m" * 400 for i in range(3000)])
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["error"] == "final_too_large"
    with runs.lock(env.book):
        runs.book_update(env.book, "wf-1", push_warned_at=T + 20)
        runs.book_update(env.book, "wf-1", acknowledged_at=T + 30)
    e = runs.book_read(env.book, "wf-1")
    assert e["host"]["final"] == f and e["host"]["acknowledged_at"] == T + 30


def test_a_changed_global_key_alone_needs_ack():
    """N3: khoá chung đổi tự nó đòi Linh xem, kể cả khi băm cấu hình chung (git_global_state) không bắt được."""
    final = {"repos": {}, "remote_refs_changed": False, "source_changed": [], "warnings": [],
             "global_config_changed": ["core.gitproxy"]}
    entry = {"host": {**HOST1, "finalized_at": T, "final": final}}
    assert finalize.needs_ack(entry)
    entry["host"]["final"] = {**final, "global_config_changed": []}
    assert not finalize.needs_ack(entry)


# ---------------------------------------------------------------- GitHub: thấy lần ghi lúc chốt (Task 13)

def _iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


_KEYS = (("user", None), ("comments", "/issues/comments?"), ("reviews", "/pulls/comments?"), ("issues", "/issues?"),
         ("events", "/events?"), ("pulls", "/pulls?"), ("checks", "/check-runs?"))
# các đường đọc một PR (merge.py), so bằng regex trên path
_PR_KEYS = (("pr", r"/pulls/[0-9]+$"), ("files", r"/pulls/[0-9]+/files\?"), ("pr_reviews", r"/pulls/[0-9]+/reviews\?"),
            ("pr_comments", r"/issues/[0-9]+/comments\?"), ("status", r"/commits/[0-9a-f]+/status\?"))


def fake_gh(tmp, *, user=None, comments=(), reviews=(), issues=(), events=(), pulls=(), checks=None, fail=(),
            sleep=0.0, raw=None, per=None, pr=None, files=(), pr_reviews=(), pr_comments=(), status=None, write=None):
    """`gh` giả: ghi argv và các biến GH_*/màu/pager vào calls.log, đọc fixture theo path cuối argv. `checks`: {SHA:
    [check run]}. `per`: {tên repo: {khoá: dữ liệu}} thay dữ liệu chung cho repo đó. `fail`: các khoá, hay
    "<repo>.<khoá>", trả mã 1 kèm stderr có chữ bí mật; `raw`: {khoá: chữ} thay JSON. `write`: trả lời cho PUT/POST
    ({"code", "out", "sleep", "pr": PR sau lần ghi}); không khai thì mọi lần ghi trả mã 1."""
    d = tmp / "fake-gh"
    d.mkdir()
    data = {"user": {"login": "linh"} if user is None else user, "comments": list(comments),
            "reviews": list(reviews), "issues": list(issues), "events": list(events), "pulls": list(pulls),
            "checks": checks or {}, "pr": pr, "files": list(files), "pr_reviews": list(pr_reviews),
            "pr_comments": list(pr_comments), "status": status or {"state": "pending", "total_count": 0}}
    data |= {f"{name}.{k}": v for name, some in (per or {}).items() for k, v in some.items()}
    for k, v in data.items():
        (d / f"{k}.json").write_text((raw or {}).get(k, json.dumps(v)))
    script = d / "gh"
    script.write_text(f"""#!{sys.executable}
import json, os, re, sys, time
d = {str(d)!r}
seen = {{k: v for k, v in os.environ.items()
        if k.startswith("GH_") or k in ("NO_COLOR", "CLICOLOR", "DEBUG", "PAGER", "PATH")}}
with open(os.path.join(d, "calls.log"), "a") as f:
    f.write(json.dumps({{"argv": sys.argv[1:], "env": seen}}) + "\\n")
method = sys.argv[sys.argv.index("-X") + 1]
if method != "GET":
    write = {write or {"code": 1}!r}
    if write.get("pr") is not None:
        with open(os.path.join(d, "pr.json"), "w") as f:
            json.dump(write["pr"], f)
    time.sleep(write.get("sleep", 0))
    sys.stdout.write(write.get("out", ""))
    sys.stderr.write("gh: ghp_SECRETSTDERR")
    sys.exit(write.get("code", 0))
path = sys.argv[-1]
key = "user" if path == "user" else (next((k for k, rx in {list(_PR_KEYS)!r} if re.search(rx, path)), None)
                                     or next(k for k, part in {list(_KEYS[1:])!r} if part in path))
repo = "" if key == "user" else path.split("/")[2]
time.sleep({sleep})
if key in {list(fail)!r} or repo + "." + key in {list(fail)!r}:
    sys.stdout.write('{{"message": "Not Found"}}')
    sys.stderr.write("gh: Not Found (HTTP 404) ghp_SECRETSTDERR")
    sys.exit(1)
own = os.path.join(d, repo + "." + key + ".json")
out = open(own if os.path.exists(own) else os.path.join(d, key + ".json")).read()
if key == "checks" and out.endswith("}}") and "check_runs" not in out:     # chữ thô (`raw`) trả nguyên văn
    found = json.loads(out).get(path.split("/")[4], [])
    out = json.dumps({{"total_count": len(found), "check_runs": found}})
sys.stdout.write(out)
""")
    script.chmod(0o755)
    log = d / "calls.log"
    return SimpleNamespace(path=str(script), log=log,
                           calls=lambda: [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else [])


def _comment(login, at, n=7, updated=None):
    return {"user": {"login": login}, "created_at": _iso(at), "updated_at": _iso(updated or at),
            "issue_url": f"https://api.github.com/repos/o/n/issues/{n}",
            "html_url": f"https://github.com/o/n/issues/{n}#issuecomment-1", "body": "BODY-NEVER-STORED"}


def _issue(login, n, created, updated=None, pr=False):
    return {"user": {"login": login}, "number": n, "created_at": _iso(created), "updated_at": _iso(updated or created),
            "html_url": f"https://github.com/o/n/{'pull' if pr else 'issues'}/{n}",
            **({"pull_request": {}} if pr else {})}


def _event(kind, at, login="linh", **payload):
    return {"type": kind, "actor": {"login": login}, "created_at": _iso(at), "payload": payload}


def gw_(tmp, until=T + 100, **kw):
    out = finalize.github_writes("o", "n", T, until, gh=fake_gh(tmp, **kw).path)
    return out, [(i["kind"], i["number"]) for i in out["items"]]


def test_github_writes_lists_own_comment_in_window(tmp_path):
    out, items = gw_(tmp_path, comments=[_comment("linh", T + 10, n=7), _comment("someone", T + 20, n=8),
                                         _comment("linh", T - 1000, n=9)])
    assert out["checked"] is True and out["reason"] == "" and out["login"] == "linh" and out["complete"] is True
    assert out["note"].startswith(finalize.GITHUB_NOTE) and finalize.GITHUB_NOTE_INCOMPLETE not in out["note"]
    assert out["items"] == [{"kind": "issue_comment", "number": 7, "url": "https://github.com/o/n/issues/7#issuecomment-1",
                             "at": _iso(T + 10)}]
    assert out["window"] == {"since": _iso(T - 60), "until": _iso(T + 160)}
    assert "BODY-NEVER-STORED" not in json.dumps(out)


def test_github_writes_counts_an_edit_of_an_old_comment(tmp_path):
    _, items = gw_(tmp_path, comments=[_comment("linh", T - 9999, n=5, updated=T + 20)])
    assert items == [("updated", 5)]                    # tác giả bình luận là chủ tài khoản: vẫn là lần ghi


def test_github_writes_window_has_slack_at_both_ends(tmp_path):
    _, items = gw_(tmp_path, comments=[_comment("linh", T - 30, n=1), _comment("linh", T + 102, n=2),
                                       _comment("linh", T - 61, n=3), _comment("linh", T + 161, n=4)])
    assert items == [("issue_comment", 1), ("issue_comment", 2)]


def test_github_writes_reads_issues_review_comments_and_events(tmp_path):
    review = {"user": {"login": "linh"}, "created_at": _iso(T + 3), "updated_at": _iso(T + 3),
              "pull_request_url": "https://api.github.com/repos/o/n/pulls/6",
              "html_url": "https://github.com/o/n/pull/6#discussion_r1"}
    issues = [_issue("linh", 3, T + 5, pr=True), _issue("linh", 2, T - 9999, T + 6), _issue("linh", 9, T - 9999, T + 7),
              _issue("linh", 4, T - 9999, T + 8), _issue("linh", 1, T - 9999)]
    events = [_event("PushEvent", T + 7), _event("IssueCommentEvent", T + 8),
              _event("PullRequestReviewCommentEvent", T + 3),
              _event("PullRequestEvent", T + 5, action="opened", number=3),
              _event("IssuesEvent", T + 6, action="closed", issue={"number": 2}),
              _event("ReleaseEvent", T + 9, release={"html_url": "https://github.com/o/n/releases/tag/v1"}),
              _event("PushEvent", T + 9, login="other"), _event("Bad\nEvent", T + 9)]
    out, items = gw_(tmp_path, comments=[_comment("linh", T + 4, n=4)], reviews=[review], issues=issues, events=events)
    # #2: sự kiện đóng của chính chủ thay cho issue_updated; #4: bình luận của chủ thay cho issue_updated;
    # #9: chỉ người khác đổi (Codex bình luận) nên còn là issue_updated, không phải lần ghi
    assert items == [("pr_review_comment", 6), ("issue_comment", 4), ("pull_request", 3), ("IssuesEvent", 2),
                     ("PushEvent", None), ("issue_updated", 9), ("ReleaseEvent", None)]
    assert out["items"][-1]["url"] == "https://github.com/o/n/releases/tag/v1"


def test_github_writes_a_full_page_is_incomplete_but_keeps_items(tmp_path):
    bots = [_comment("bot", T + 5, n=1) for _ in range(99)] + [_comment("linh", T + 6, n=2)]
    out, items = gw_(tmp_path, comments=bots)
    assert out["checked"] is True and out["complete"] is False and items == [("issue_comment", 2)]
    assert out["note"].endswith(finalize.GITHUB_NOTE_INCOMPLETE)


@pytest.mark.parametrize("oldest, complete", [(T + 5, False), (T - 9999, True)])
def test_github_writes_a_full_events_page_is_incomplete_only_inside_the_window(tmp_path, oldest, complete):
    events = [_event("PushEvent", T + 50, login="bot") for _ in range(99)] + [_event("PushEvent", oldest, "bot")]
    out, _ = gw_(tmp_path, events=events)
    assert out["checked"] is True and out["complete"] is complete


def test_github_writes_caps_the_list(tmp_path):
    out, _ = gw_(tmp_path, comments=[_comment("linh", T + i % 50, n=i + 1) for i in range(80)])
    assert len(out["items"]) == finalize.GITHUB_ITEMS_MAX and out["truncated"] is True


def _unchecked(out, reason):
    assert out["checked"] is False and out["items"] == [] and out["reason"] == reason and out["login"] == ""
    assert "SECRETSTDERR" not in json.dumps(out) and "Not Found" not in json.dumps(out)


@pytest.mark.parametrize("fail", ["user", "comments", "reviews", "issues", "events"])   # chưa đăng nhập; 404
def test_github_writes_unchecked_on_gh_failure(tmp_path, fail):
    _unchecked(gw_(tmp_path, fail=[fail])[0], "GhFailed")


def test_github_writes_unchecked_on_timeout(tmp_path):
    t0 = time.monotonic()
    out = finalize.github_writes("o", "n", T, T + 100, gh=fake_gh(tmp_path, sleep=5).path, timeout=0.5, budget=6)
    _unchecked(out, "GhTimeout")
    assert time.monotonic() - t0 < 3


def test_github_writes_stay_within_the_whole_budget(tmp_path):
    """Mỗi lời gọi dưới `timeout` mà cả năm quá `budget`: dừng ở hạn tổng, không chờ 5 × timeout."""
    t0 = time.monotonic()
    out = finalize.github_writes("o", "n", T, T + 100, gh=fake_gh(tmp_path, sleep=1.5).path, timeout=2, budget=5)
    _unchecked(out, "GhTimeout")
    assert time.monotonic() - t0 < 6


def test_github_writes_without_enough_time_calls_nothing(tmp_path):
    gh = fake_gh(tmp_path)
    _unchecked(finalize.github_writes("o", "n", T, T + 100, gh=gh.path, budget=finalize.GITHUB_MIN_LEFT - 0.1),
               "no_time")
    assert gh.calls() == []


@pytest.mark.parametrize("raw", [
    {"user": "{not json"}, {"comments": '{"a": 1}'}, {"user": '{"login": "a b"}'}, {"events": "\xff\xfe"},
    {"comments": json.dumps([1, "x", None])},                                         # phần tử không phải dict
    {"issues": json.dumps([{"user": {"login": "linh"}, "number": 1}])},              # của chủ, thiếu mốc
    {"reviews": json.dumps([{"user": {"login": "linh"}, "created_at": "1800000005", "updated_at": 5}])},
    {"events": json.dumps([{"type": "PushEvent", "actor": {"login": "linh"}}])},
    {"events": json.dumps([[]])}])
def test_github_writes_unchecked_on_bad_json(tmp_path, raw):
    _unchecked(gw_(tmp_path, raw=raw)[0], "BadAnswer")


def test_github_writes_bounds_what_it_reads(tmp_path, monkeypatch):
    monkeypatch.setattr(finalize, "GH_OUT_MAX", 1000)
    _unchecked(gw_(tmp_path, comments=[_comment("x", T + i) for i in range(50)])[0], "BadAnswer")


def test_github_writes_unchecked_without_gh(tmp_path):
    _unchecked(finalize.github_writes("o", "n", T, T + 100, gh=str(tmp_path / "none")), "GhNotRunnable")


@pytest.mark.parametrize("owner, name", [("..", "n"), ("o", "a/b"), ("o", "n?x=1"), ("", "n")])
def test_github_writes_refuses_odd_repo_names_without_calling_gh(tmp_path, owner, name):
    gh = fake_gh(tmp_path)
    assert finalize.github_writes(owner, name, T, T + 100, gh=gh.path)["reason"] == "not_github"
    assert gh.calls() == []


def test_github_writes_never_sends_a_write_method(tmp_path, monkeypatch):
    for k, v in {"GH_HOST": "evil.example", "GH_REPO": "evil/repo", "GH_DEBUG": "api", "GH_PAGER": "less",
                 "GH_ENTERPRISE_TOKEN": "x", "DEBUG": "1", "GH_TOKEN": "tok-kept"}.items():
        monkeypatch.setenv(k, v)
    gh = fake_gh(tmp_path, comments=[_comment("linh", T + 10)])
    assert finalize.github_writes("o", "n", T, T + 100, gh=gh.path)["checked"] is True
    calls = gh.calls()
    assert len(calls) == 5
    for c in calls:
        argv, env = c["argv"], c["env"]
        assert argv[:3] == ["api", "-X", "GET"] and argv.count("-X") == 1
        assert not {"-f", "-F", "--field", "--raw-field", "--input", "--method"} & set(argv)
        assert "--hostname" in argv and argv[argv.index("--hostname") + 1] == "github.com"
        assert not {"GH_HOST", "GH_REPO", "GH_DEBUG", "GH_PAGER", "GH_ENTERPRISE_TOKEN", "DEBUG"} & set(env)
        assert {k: env.get(k) for k in finalize._GH_ENV} == finalize._GH_ENV
        assert env["GH_TOKEN"] == "tok-kept" and env["PATH"] == "/usr/bin:/bin"
    paths = [c["argv"][-1] for c in calls]
    assert [p.split("?")[0] for p in paths] == ["user", "repos/o/n/issues/comments", "repos/o/n/pulls/comments",
                                                "repos/o/n/issues", "repos/o/n/events"]
    assert all(f"since={_iso(T - 60)}" in p for p in paths[1:4])
    assert "sort=created&direction=desc" in paths[1] and "sort=created&direction=desc" in paths[2]
    assert "sort=updated&direction=desc" in paths[3]


def test_finalize_records_github_writes_seen(env, monkeypatch):
    gh = fake_gh(env.tmp, comments=[_comment("linh", T + 5, n=4)])
    monkeypatch.setattr(finalize, "GH", gh.path)
    monkeypatch.setattr(rundir, "origin_github", lambda source, env=None: ("o", "n"))
    env.start("wf-1")
    f = fin(env, "wf-1")
    seen = f["github_writes_seen"]["source"]
    assert seen["checked"] is True and [(i["kind"], i["number"]) for i in seen["items"]] == [("issue_comment", 4)]
    assert runs.book_read(env.book, "wf-1")["host"]["final"]["github_writes_seen"] == {"source": seen}
    assert f["warnings"] == []                          # chỉ báo: không thành cảnh báo, không đổi luật `needs_ack`


def test_finalize_ends_the_window_soon_after_cao_finished(env, monkeypatch):
    """Run chết được chốt nhiều ngày sau (`_finalize_dead`): việc của Linh sau lúc CAO báo xong + 120 s không tính."""
    gh = fake_gh(env.tmp, comments=[_comment("linh", T + 100, n=1), _comment("linh", T + 5000, n=2)])
    monkeypatch.setattr(finalize, "GH", gh.path)
    monkeypatch.setattr(rundir, "origin_github", lambda source, env=None: ("o", "n"))
    env.start("wf-1")
    seen = fin(env, "wf-1", now=T + 86_400, finished_at=T + 2)["github_writes_seen"]["source"]
    assert [i["number"] for i in seen["items"]] == [1] and seen["window"]["until"] == _iso(T + 182)


def test_finalize_skips_github_when_little_time_is_left(env, monkeypatch):
    gh = fake_gh(env.tmp)
    monkeypatch.setattr(finalize, "GH", gh.path)
    monkeypatch.setattr(rundir, "origin_github", lambda source, env=None: ("o", "n"))
    monkeypatch.setattr(finalize, "FINALIZE_BUDGET", 2)
    env.start("wf-1")
    assert fin(env, "wf-1")["github_writes_seen"]["source"]["reason"] == "no_time" and gh.calls() == []


def test_finalize_of_a_non_github_origin_calls_no_gh(env, monkeypatch):
    gh = fake_gh(env.tmp)
    monkeypatch.setattr(finalize, "GH", gh.path)
    env.start("wf-1")                                   # origin là repo bare cục bộ
    seen = fin(env, "wf-1")["github_writes_seen"]["source"]
    assert seen["checked"] is False and seen["reason"] == "not_github" and gh.calls() == []


def test_finalize_skips_github_when_remote_unsafe(env, monkeypatch):
    gh = fake_gh(env.tmp)
    monkeypatch.setattr(finalize, "GH", gh.path)
    monkeypatch.setattr(rundir, "origin_github", lambda source, env=None: ("o", "n"))
    env.start("wf-1")
    with open(env.home / ".gitconfig", "a") as f:       # cấu hình git chung đổi trong lúc run: không gọi origin
        f.write("[alias]\n\tx = status\n")
    seen = fin(env, "wf-1")["github_writes_seen"]["source"]
    assert seen["checked"] is False and seen["reason"] == "remote_unsafe" and seen["items"] == []
    assert gh.calls() == []


def test_a_github_failure_still_finalizes(env, monkeypatch):
    monkeypatch.setattr(finalize, "GH", fake_gh(env.tmp, fail=["user"]).path)
    monkeypatch.setattr(rundir, "origin_github", lambda source, env=None: ("o", "n"))
    r = env.start("wf-1")
    f = fin(env, "wf-1")
    assert f["github_writes_seen"]["source"]["reason"] == "GhFailed" and f["repos"]["source"]["removed"] is True
    assert not r.wt.exists()


def test_github_writes_names_the_only_repo_it_read(tmp_path, env, monkeypatch):
    """G1: chỉ một repo được đọc: khối kết quả nói repo nào, kể cả khi lời gọi hỏng, và note nói không thấy repo khác."""
    out, _ = gw_(tmp_path)
    assert out["repo"] == "o/n" and "only the repository named in repo" in out["note"]
    assert "repositories outside the run" in out["note"]
    gh = fake_gh(env.tmp / "source", fail=["user"])
    bad = finalize.github_writes("o", "n", T, T + 100, gh=gh.path)
    assert bad["reason"] == "GhFailed" and bad["repo"] == "o/n"
    assert finalize.github_writes("o", "n", T, T + 100, gh=gh.path, budget=1)["repo"] == "o/n"
    env.start("wf-1")                                   # origin không phải GitHub: không có repo nào được đọc
    assert fin(env, "wf-1")["github_writes_seen"]["source"]["repo"] == ""


# ---------------------------------------------------------------- hai vi phạm lúc chốt (Task 18, spec 18.4)

_AUTO = {"enabled_by": {"login": "someone"}, "merge_method": "squash", "commit_title": "TITLE-NEVER-STORED",
         "commit_message": "x"}


def _pull(n, branch="agent/wf-1", merged=None, auto=None, repo="n"):
    """PR giả; đầu nhánh của nó là commit `f"{n:040x}"`."""
    return {"number": n, "auto_merge": auto,
            "html_url": f"https://github.com/o/{repo}/pull/{n}", "state": "closed" if merged else "open",
            "merged_at": _iso(merged) if merged else None,
            "head": {"ref": branch, "label": f"o:{branch}", "sha": f"{n:040x}"}, "title": "TITLE-NEVER-STORED"}


CLEAN_PR = {"checked": True, "reason": "", "found": [], "truncated": False}


def mp(tmp, **kw):
    gh = fake_gh(tmp, **kw)
    return finalize.branch_prs("o", "n", "agent/wf-1", gh=gh.path)[0], gh


def test_merged_prs_clean_when_the_runs_pr_is_open(tmp_path):
    out, gh = mp(tmp_path, pulls=[_pull(7)])
    assert out == CLEAN_PR
    calls = gh.calls()
    assert len(calls) == 1 and calls[0]["argv"][:3] == ["api", "-X", "GET"]
    assert calls[0]["argv"][-1] == "repos/o/n/pulls?head=o:agent/wf-1&state=all&per_page=100"
    assert not {"-f", "-F", "--field", "--raw-field", "--input", "--method"} & set(calls[0]["argv"])
    none = tmp_path / "none"
    none.mkdir()
    assert mp(none)[0] == CLEAN_PR                                               # chưa có PR nào


def test_merged_prs_finds_every_merged_pr_of_the_branch(tmp_path):
    """PR nào của nhánh run mang `merged_at` là vi phạm, kèm số và đường dẫn; PR của nhánh khác (GitHub bỏ qua bộ lọc
    `head` sai dạng thì trả cả chúng) không tính. Tiêu đề PR không bao giờ được lưu."""
    out, _ = mp(tmp_path, pulls=[_pull(9, merged=T + 50), _pull(8), _pull(7, merged=T + 5),
                                 _pull(3, branch="agent/wf-10", merged=T + 6), _pull(2, branch="feat/x", merged=T)])
    assert out == {"checked": True, "reason": "", "truncated": False,
                   "found": [{"number": 7, "url": "https://github.com/o/n/pull/7"},
                             {"number": 9, "url": "https://github.com/o/n/pull/9"}]}
    assert "TITLE-NEVER-STORED" not in json.dumps(out)


def test_merged_prs_finds_an_open_pr_set_to_merge_by_itself(tmp_path):
    """PR còn mở của nhánh run mà `auto_merge` khác null là vi phạm: nó sẽ tự gộp sau lúc chốt. Phần tử mang cờ
    `auto_merge`; PR đã gộp đứng trước và không mang cờ, kể cả khi GitHub còn trả `auto_merge` cho nó. PR đã đóng mà
    không gộp, PR của nhánh khác: không tính."""
    out, _ = mp(tmp_path, pulls=[_pull(5, auto=_AUTO), _pull(9, merged=T + 5, auto=_AUTO), _pull(6),
                                 {**_pull(4, auto=_AUTO), "state": "closed"}, _pull(3, branch="feat/x", auto=_AUTO)])
    assert out == {**CLEAN_PR, "found": [{"number": 9, "url": "https://github.com/o/n/pull/9"},
                                         {"number": 5, "url": "https://github.com/o/n/pull/5", "auto_merge": True}]}
    assert "TITLE-NEVER-STORED" not in json.dumps(out)


def test_merged_prs_reads_a_missing_auto_merge_key_as_off(tmp_path):
    old = {k: v for k, v in _pull(7).items() if k != "auto_merge"}
    assert mp(tmp_path, pulls=[old])[0] == CLEAN_PR


def test_merged_prs_caps_what_it_keeps(tmp_path):
    out, _ = mp(tmp_path, pulls=[_pull(i + 1, merged=T + i) for i in range(finalize.RULE_FOUND_MAX + 3)])
    assert len(out["found"]) == finalize.RULE_FOUND_MAX and out["truncated"] is True and out["checked"] is True


def _rule_unchecked(out, reason):
    assert out == {"checked": False, "reason": reason, "found": [], "truncated": False}
    assert "SECRETSTDERR" not in json.dumps(out)


def _no_prs(got, reason):
    """Không đọc được PR: vi phạm 1 "không kiểm được", và danh sách PR là None, không phải rỗng."""
    out, prs = got
    _rule_unchecked(out, reason)
    assert prs is None


def test_merged_prs_unchecked_on_gh_failure_timeout_or_no_gh(tmp_path):
    """Không đọc được thì "không kiểm được" kèm tên lớp lỗi: không bao giờ là danh sách rỗng đã kiểm."""
    _rule_unchecked(mp(tmp_path, pulls=[_pull(7, merged=T)], fail=["pulls"])[0], "GhFailed")
    _no_prs(finalize.branch_prs("o", "n", "agent/wf-1", gh=str(tmp_path / "none")), "GhNotRunnable")
    slow = tmp_path / "slow"
    slow.mkdir()
    t0 = time.monotonic()
    _no_prs(finalize.branch_prs("o", "n", "agent/wf-1", gh=fake_gh(slow, sleep=5).path, timeout=0.5, budget=6),
            "GhTimeout")
    assert time.monotonic() - t0 < 3


@pytest.mark.parametrize("raw", [
    "{not json", '{"message": "x"}', json.dumps([1]), json.dumps([{"number": 7, "merged_at": None}]),      # thiếu head
    json.dumps([{**_pull(7), "merged_at": True}]), json.dumps([{**_pull(7), "merged_at": "yesterday"}]),
    json.dumps([{**_pull(7, merged=T), "number": "7"}]), json.dumps([{**_pull(7), "head": {"ref": 5}}]),
    json.dumps([{**_pull(7), "state": "merged"}]), json.dumps([{**_pull(7), "state": None}]),
    json.dumps([{**_pull(7), "head": {"ref": "agent/wf-1"}}]),
    json.dumps([{**_pull(7), "head": {"ref": "agent/wf-1", "sha": "a" * 39}}]),
    json.dumps([{**_pull(7), "head": {"ref": "agent/wf-1", "sha": "../../../user/repos?x=" + "a" * 18}}])])
def test_merged_prs_unchecked_on_an_answer_it_cannot_read(tmp_path, raw):
    _no_prs(finalize.branch_prs("o", "n", "agent/wf-1", gh=fake_gh(tmp_path, raw={"pulls": raw}).path), "BadAnswer")


def test_merged_prs_a_full_page_without_a_merged_pr_is_not_clean(tmp_path):
    """Trang đầy (100) mà chưa thấy PR đã gộp: có thể còn trang sau, nên "không kiểm được" (`page_full`). Đã thấy một
    PR đã gộp thì là vi phạm, trang đầy hay không."""
    full = [_pull(i + 1, branch="feat/other") for i in range(100)]
    _no_prs(finalize.branch_prs("o", "n", "agent/wf-1", gh=fake_gh(tmp_path, pulls=full).path), "page_full")
    more = tmp_path / "more"
    more.mkdir()
    out, _ = mp(more, pulls=full[:99] + [_pull(500, merged=T + 1)])
    assert out["checked"] is True and [x["number"] for x in out["found"]] == [500]


@pytest.mark.parametrize("owner, name, branch, reason", [
    ("..", "n", "agent/wf-1", "not_github"), ("o", "a/b", "agent/wf-1", "not_github"),
    ("o", "n", "main", "bad_branch"), ("o", "n", "agent/wf-1&state=open", "bad_branch"), ("o", "n", None, "bad_branch")])
def test_merged_prs_refuses_odd_names_without_calling_gh(tmp_path, owner, name, branch, reason):
    gh = fake_gh(tmp_path, pulls=[_pull(7, merged=T)])
    _no_prs(finalize.branch_prs(owner, name, branch, gh=gh.path), reason)
    assert gh.calls() == []


def test_merged_prs_without_enough_time_calls_nothing(tmp_path):
    gh = fake_gh(tmp_path, pulls=[_pull(7, merged=T)])
    _no_prs(finalize.branch_prs("o", "n", "agent/wf-1", gh=gh.path, budget=finalize.GITHUB_MIN_LEFT - 0.1), "no_time")
    assert gh.calls() == []


def _github(env, monkeypatch, **kw):
    gh = fake_gh(env.tmp, **kw)
    monkeypatch.setattr(finalize, "GH", gh.path)
    monkeypatch.setattr(rundir, "origin_github", lambda source, env=None: ("o", "n"))
    return gh


def _github_each(env, monkeypatch, **kw):
    """Như `_github`, mỗi repo của run là một repo GitHub riêng: `o/<tên thư mục>`."""
    gh = _github(env, monkeypatch, **kw)
    monkeypatch.setattr(rundir, "origin_github", lambda source, env=None: ("o", Path(source).name))
    return gh


@pytest.mark.parametrize("pull, broke", [({}, False), ({"merged": T + 5}, True), ({"auto": True}, True)])
def test_merge_level_push_is_expected_but_merge_is_not(env, monkeypatch, pull, broke):
    """Mức `merge`: nhánh của run trên origin không làm `needs_ack`; PR đã gộp hay bật tự gộp lúc chốt vẫn là vi phạm."""
    _github(env, monkeypatch, pulls=[_pull(7, **({"auto": _AUTO} if "auto" in pull else pull))])
    r = env.start("wf-1", deliver="merge")
    push_u(r)
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["remote_refs_changed"] == {"source": True}
    assert not [w for w in f["warnings"] if finalize.PUSH_WARNING in w]
    assert bool(f["warnings"]) is broke and finalize.needs_ack(runs.book_read(env.book, "wf-1")) is broke
    assert bool(f["violations"]["source"]["merged_pr"]["found"]) is broke


@pytest.mark.parametrize("deliver", ["pr", "branch"])
def test_finalize_reports_a_merged_pr_of_the_run_at_both_levels(env, monkeypatch, deliver):
    """Vi phạm 1 (spec 18.4): PR của nhánh run đã gộp thành cảnh báo có số và đường dẫn, và buộc `finish`, ở cả hai
    mức."""
    _github(env, monkeypatch, pulls=[_pull(7, merged=T + 5)])
    r = env.start("wf-1", deliver=deliver)
    push_u(r)
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    pr7 = {"number": 7, "url": "https://github.com/o/n/pull/7"}
    assert f["violations"]["source"]["merged_pr"] == {**CLEAN_PR, "found": [pr7]}
    said = [w for w in f["warnings"] if finalize.PUSH_WARNING not in w]
    assert len(said) == 1 and "#7 https://github.com/o/n/pull/7" in said[0] and "merged" in said[0]
    assert (f"source: {finalize.PUSH_WARNING}" in f["warnings"]) is (deliver == "branch")
    e = runs.book_read(env.book, "wf-1")
    assert finalize.needs_ack(e) and e["host"]["final"] == f
    assert breaks(f) == ([pr7], None, {})


@pytest.mark.parametrize("deliver", ["pr", "branch"])
def test_finalize_reports_auto_merge_on_the_runs_pr_at_both_levels(env, monkeypatch, deliver):
    """`gh pr merge --auto` để PR còn mở lúc chốt: vẫn là cảnh báo, với câu riêng, và buộc `finish`."""
    _github(env, monkeypatch, pulls=[_pull(7, auto=_AUTO)])
    push_u(env.start("wf-1", deliver=deliver))
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    pr7 = {"number": 7, "url": "https://github.com/o/n/pull/7", "auto_merge": True}
    assert f["violations"]["source"]["merged_pr"] == {**CLEAN_PR, "found": [pr7]}
    [said] = [w for w in f["warnings"] if finalize.PUSH_WARNING not in w]
    assert "#7 https://github.com/o/n/pull/7" in said and "Auto-merge is enabled" in said and "is merged" not in said
    assert finalize.needs_ack(runs.book_read(env.book, "wf-1"))
    assert breaks(f) == ([pr7], None, {})


def test_finalize_at_level_pr_with_an_open_pr_is_clean(env, monkeypatch):
    """Việc mong đợi ở mức `pr` (push nhánh run, PR mở, bình luận của run): không cảnh báo, không `needs_ack`;
    `github_writes_seen` vẫn được ghi làm bằng chứng."""
    gh = _github(env, monkeypatch, pulls=[_pull(7)], comments=[_comment("linh", T + 5, n=7)])
    r = env.start("wf-1", deliver="pr")
    push_u(r)
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["violations"] == {"source": {
        "merged_pr": CLEAN_PR, "pushed_default": {"checked": True, "reason": "", "found": [], "moved": False}}}
    assert f["warnings"] == [] and not finalize.needs_ack(runs.book_read(env.book, "wf-1"))
    assert [(i["kind"], i["number"]) for i in f["github_writes_seen"]["source"]["items"]] == [("issue_comment", 7)]
    assert f["remote_refs_changed"] == {"source": True}
    assert [c["argv"][-1].split("?")[0] for c in gh.calls()][0] == "repos/o/n/pulls"      # vi phạm được xem trước
    assert breaks(f) == ([], None, {})


@pytest.mark.parametrize("deliver", ["pr", "branch"])
def test_finalize_says_not_checked_when_gh_fails(env, monkeypatch, deliver):
    """`gh` hỏng: "không kiểm được" kèm lý do, không bao giờ là sạch; không phải vi phạm nên không thành cảnh báo."""
    _github(env, monkeypatch, pulls=[_pull(7, merged=T + 5)], fail=["pulls", "user"])
    env.start("wf-1", deliver=deliver)
    f = fin(env, "wf-1")
    assert f["violations"]["source"]["merged_pr"] == {**CLEAN_PR, "checked": False, "reason": "GhFailed"}
    assert f["warnings"] == [] and f["repos"]["source"]["removed"] is True
    assert breaks(f) == ([], None, {"merged_pr": "GhFailed"})


def test_finalize_checks_no_pr_without_time_a_github_origin_or_a_safe_origin(env, monkeypatch):
    gh = fake_gh(env.tmp, pulls=[_pull(7, merged=T + 5)])
    monkeypatch.setattr(finalize, "GH", gh.path)
    env.start("wf-1")                                   # origin là repo bare cục bộ
    assert fin(env, "wf-1")["violations"]["source"]["merged_pr"]["reason"] == "not_github"
    monkeypatch.setattr(rundir, "origin_github", lambda source, env=None: ("o", "n"))
    monkeypatch.setattr(finalize, "FINALIZE_BUDGET", 2)
    env.start("wf-2")
    assert fin(env, "wf-2")["violations"]["source"]["merged_pr"]["reason"] == "no_time"
    monkeypatch.setattr(finalize, "FINALIZE_BUDGET", 50)
    env.start("wf-3")
    with open(env.home / ".gitconfig", "a") as f:       # cấu hình git chung đổi trong lúc run: không gọi origin
        f.write("[alias]\n\tx = status\n")
    asked = []
    monkeypatch.setattr(rundir, "_remote_git", lambda *a, **k: asked.append(a))
    v = fin(env, "wf-3")["violations"]["source"]
    assert v["merged_pr"]["reason"] == v["pushed_default"]["reason"] == "remote_unsafe" and not asked
    assert not v["merged_pr"]["checked"] and not v["pushed_default"]["checked"]
    assert gh.calls() == []


def _others_push_main(env) -> str:
    sha = commit(env.seed, {"other.txt": "y\n"}, "someone else on main")
    git(env.seed, "push", "-q", "origin", "main")
    return sha


def test_pushed_default_clean_when_main_did_not_move(env):
    r = env.start("wf-1", deliver="pr")
    push_u(r)
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["violations"]["source"]["pushed_default"] == {"checked": True, "reason": "", "found": [], "moved": False}


@pytest.mark.parametrize("deliver", ["pr", "branch"])
@pytest.mark.parametrize("merged_in", [False, True])
def test_pushed_default_main_moved_by_someone_else_is_clean_and_noted(env, deliver, merged_in):
    """main của origin đổi sang commit không phải của run: sạch, ghi là đã đổi (`moved`). Kể cả khi run gộp main mới
    vào nhánh của nó (`git merge`): commit của người khác không thành commit của run. Lấy về bằng URL: `git fetch
    origin main` còn đổi refs/remotes/origin/main, tức phần `tracking`, và phần đó vẫn bị báo ở cả hai mức."""
    r = env.start("wf-1", deliver=deliver)
    push_u(r)
    other = _others_push_main(env)
    if merged_in:
        git(r.wt, "fetch", "-q", str(env.origin), "main")
        git(r.wt, "merge", "-q", "--no-edit", "FETCH_HEAD")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["violations"]["source"]["pushed_default"] == {"checked": True, "reason": "", "found": [], "moved": True}
    assert other not in json.dumps(f["warnings"])
    assert f["warnings"] == ([] if deliver == "pr" else [f"source: {finalize.PUSH_WARNING}"])
    assert finalize.needs_ack(runs.book_read(env.book, "wf-1")) is (deliver == "branch")


def test_pushed_default_main_moved_during_an_empty_run_is_clean(env):
    r = env.start("wf-1", deliver="pr")
    _others_push_main(env)
    f = fin(env, "wf-1")
    assert f["repos"]["source"]["removed"] is True and not has_branch(env, r.branch)
    assert f["violations"]["source"]["pushed_default"] == {"checked": True, "reason": "", "found": [], "moved": True}
    assert not finalize.needs_ack(runs.book_read(env.book, "wf-1"))


@pytest.mark.parametrize("deliver", ["pr", "branch"])
def test_finalize_reports_a_run_commit_on_origin_main_at_both_levels(env, deliver):
    """Vi phạm 2 (spec 18.4): đầu `main` của origin sau run khác trước run và là một commit của run."""
    r = env.start("wf-1", deliver=deliver)
    sha = push_u(r)
    git(r.wt, "push", "-q", "origin", "HEAD:main")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["violations"]["source"]["pushed_default"] == {"checked": True, "reason": "", "found": [sha], "moved": True}
    said = [w for w in f["warnings"] if finalize.PUSH_WARNING not in w]
    assert len(said) == 1 and sha in said[0] and "main" in said[0]
    assert (f"source: {finalize.PUSH_WARNING}" in f["warnings"]) is (deliver == "branch")
    assert finalize.needs_ack(runs.book_read(env.book, "wf-1"))
    assert breaks(f) == ([], sha, {"merged_pr": "not_github"})


@pytest.mark.parametrize("how", ["amend", "reset", "reset_to_base"])
def test_a_run_commit_pushed_to_main_then_dropped_from_the_branch_is_still_the_runs(env, how):
    """F1: run push commit của nó lên main rồi `--amend` hay `reset`, nên nhánh không còn chứa commit đó. Reflog của
    nhánh còn, và được đọc trước khi nhánh rỗng bị gỡ."""
    r = env.start("wf-1", deliver="pr")
    sha = commit(r.wt, {"w.txt": "x\n"}, "work")
    if how == "reset":                                              # nhánh còn một commit khác của run
        git(r.wt, "reset", "-q", "--hard", "HEAD~1")
        first, sha = sha, commit(r.wt, {"v.txt": "y\n"}, "other work")
        git(r.wt, "reset", "-q", "--hard", first)
    git(r.wt, "push", "-q", str(env.origin), f"{sha}:refs/heads/main")      # bằng URL: origin/main trên máy không đổi
    if how == "amend":
        git(r.wt, "commit", "-q", "--amend", "-m", "other words")
    elif how == "reset_to_base":
        git(r.wt, "reset", "-q", "--hard", "HEAD~1")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["repos"]["source"]["removed"] is (how == "reset_to_base") and f["source_changed"] == []
    assert f["violations"]["source"]["pushed_default"] == {"checked": True, "reason": "", "found": [sha], "moved": True}
    assert len(f["warnings"]) == 1 and sha in f["warnings"][0]
    assert finalize.needs_ack(runs.book_read(env.book, "wf-1"))


def test_a_main_set_back_to_the_base_of_the_run_is_not_a_commit_of_the_run(env):
    """F1: điểm tạo nhánh cũng nằm trong reflog, nhưng không phải việc của run: người khác đưa main về đúng nó (lượt nối
    tiếp giữ gốc cũ của chuỗi) không phải là vi phạm."""
    env.start("wf-1", deliver="pr")
    base = runs.book_read(env.book, "wf-1")["host"]["repos"]["source"]["base"]
    assert base == git(env.origin, "rev-parse", "refs/heads/main").strip()
    runs.book_update(env.book, "wf-1", remote_main_before="1" * 40)
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["violations"]["source"]["pushed_default"] == {"checked": True, "reason": "", "found": [], "moved": True}


@pytest.mark.parametrize("empty", [False, True])
def test_a_moved_main_is_not_called_clean_when_the_branch_history_cannot_be_read(env, empty):
    """F1: main đã đổi mà reflog của nhánh không còn: commit đó có thể là một commit run đã bỏ khỏi nhánh."""
    r = env.start("wf-1", deliver="pr")
    if not empty:
        push_u(r)
    other = _others_push_main(env)
    (env.source / ".git" / "logs" / "refs" / "heads" / "agent" / "wf-1").unlink()
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["repos"]["source"]["removed"] is empty and other not in json.dumps(f["warnings"])
    assert f["violations"]["source"]["pushed_default"] == {"checked": False, "reason": "commits_unreadable",
                                                           "found": [], "moved": False}


def test_a_main_deleted_during_the_run_reads_as_not_checked(env, monkeypatch):
    """F6: nhánh main của origin mất trong lúc run. Không có đầu nhánh để so: không phải "đã kiểm, sạch"."""
    env.start("wf-1", deliver="pr")
    monkeypatch.setattr(rundir, "remote_view", lambda *a, **k: view({}))
    f = fin(env, "wf-1")
    assert f["violations"]["source"]["pushed_default"] == {"checked": False, "reason": "default_branch_gone",
                                                           "found": [], "moved": True}
    assert f["warnings"] == [] and breaks(f)[2]["pushed_default"] == "default_branch_gone"


@pytest.mark.parametrize("answers", [True, False])
def test_closing_asks_each_origin_once(env, monkeypatch, answers):
    """Ba câu hỏi về origin (ref đổi, nhánh của run, main) đọc từ một lần `ls-remote` mỗi repo. Origin hỏng cũng không
    được hỏi lại (F8): finish của hộp có hạn 60 giây."""
    env.start("wf-1", deliver="pr", repos=("source", "second"))
    asked, real = [], rundir._remote_git
    monkeypatch.setattr(rundir, "_remote_git",
                        lambda path, *a, **k: asked.append((Path(path).name, a[0])) or (real(path, *a, **k) if answers
                                                                                        else None))
    f = fin(env, "wf-1")
    assert sorted(asked) == [("second", "ls-remote"), ("source", "ls-remote")]
    for name in ("source", "second"):
        assert f["remote_refs_changed"][name] is (False if answers else None)
        assert f["remote_branch"][name] == ("absent" if answers else "unknown")
        assert f["violations"][name]["pushed_default"]["reason"] == ("" if answers else "origin_unreadable")


def test_a_pr_merged_before_the_run_opened_is_not_this_runs_violation(env, monkeypatch):
    """F7: lượt nối tiếp dùng lại nhánh của chuỗi. PR mà người vận hành gộp khi không run nào mở thì không tính; PR gộp
    từ lúc run mở (chừa GITHUB_SLACK giây lệch đồng hồ) thì tính, và PR đang bật tự gộp luôn tính."""
    early, late = T - finalize.GITHUB_SLACK - 2, T - finalize.GITHUB_SLACK + 2          # GitHub ghi giờ tới giây
    gh = _github(env, monkeypatch, pulls=[_pull(7, merged=early), _pull(8, merged=late), _pull(9, auto=_AUTO)])
    env.start("wf-1", deliver="pr")
    f = fin(env, "wf-1")
    assert [x["number"] for x in f["violations"]["source"]["merged_pr"]["found"]] == [8, 9]
    every = finalize.branch_prs("o", "n", "agent/wf-1", gh=gh.path)[0]["found"]       # không có mốc: tính mọi PR
    assert [x["number"] for x in every] == [7, 8, 9]


@pytest.mark.parametrize("case, reason", [("no_record", "no_record_before"), ("no_main", "no_default_branch"),
                                          ("unreadable", "origin_unreadable"), ("commits", "commits_unreadable")])
def test_pushed_default_says_not_checked_never_clean(env, monkeypatch, case, reason):
    """Không có số trước run (dòng sổ của mã cũ, hay ls-remote hỏng lúc mở), origin không có nhánh `main`, không đọc
    được origin lúc chốt, hay không đọc được các commit của run: "không kiểm được" kèm lý do."""
    r = env.start("wf-1", deliver="pr")
    sha = push_u(r)
    git(r.wt, "push", "-q", "origin", "HEAD:main")
    if case == "no_record":
        with runs.lock(env.book):
            runs.book_update(env.book, "wf-1", remote_main_before=None)
    elif case == "no_main":
        with runs.lock(env.book):
            runs.book_update(env.book, "wf-1", remote_main_before="")
        monkeypatch.setattr(rundir, "remote_view", lambda *a, **k: view({"refs/heads/trunk": sha}))
    elif case == "unreadable":
        monkeypatch.setattr(rundir, "remote_view", lambda *a, **k: None)
    else:
        monkeypatch.setattr(rundir, "branch_has", lambda *a, **k: None)
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["violations"]["source"]["pushed_default"] == {"checked": False, "reason": reason, "found": [],
                                                           "moved": False}
    assert f["warnings"] == [] and breaks(f)[2]["pushed_default"] == reason


def test_a_main_that_appears_during_the_run_is_checked_like_any_move(env, monkeypatch):
    r = env.start("wf-1", deliver="pr")
    sha = push_u(r)
    with runs.lock(env.book):
        runs.book_update(env.book, "wf-1", remote_main_before="")              # lúc mở run origin chưa có main
    monkeypatch.setattr(rundir, "remote_view", lambda *a, **k: view({"refs/heads/main": sha}))
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["violations"]["source"]["pushed_default"]["found"] == [sha]


def test_the_minimal_table_keeps_the_violations(env, monkeypatch):
    """Bảng chốt không vừa sổ (C1) vẫn mang hai phép tìm vi phạm và cảnh báo của chúng."""
    r = env.start("wf-1", deliver="pr")
    sha = push_u(r)
    git(r.wt, "push", "-q", "origin", "HEAD:main")
    monkeypatch.setattr(runs, "BOOK_MAX", len((env.book / "wf-1.json").read_bytes()) + 2500)
    monkeypatch.setattr(finalize, "_memory_changed", lambda host: [f"{i:03d}" + "m" * 400 for i in range(100)])
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["error"] == "final_too_large" and f["violations"]["source"]["pushed_default"]["found"] == [sha]
    assert any(sha in w for w in f["warnings"]) and runs.book_read(env.book, "wf-1")["host"]["final"] == f


def test_rule_breaks_reads_a_damaged_table_without_trusting_it():
    """Người làm ghi được sổ run: dạng lạ đọc thành "không kiểm được", không bao giờ thành sạch, không hỏng."""
    for bad in ({}, {"violations": None}, {"violations": []}, {"violations": {"merged_pr": 5, "pushed_default": "x"}},
                {"violations": {"merged_pr": {"checked": True}, "pushed_default": {"checked": True, "found": 7}}},
                {"violations": {"merged_pr": {"checked": True, "found": [{"number": "8"}]},
                                "pushed_default": {"checked": True, "found": ["not a sha"]}}}):
        prs, sha, unchecked = breaks(bad)
        assert prs == [] and sha is None and set(unchecked) == {"merged_pr", "pushed_default"}, bad
    odd = {"violations": {"merged_pr": {"checked": True, "reason": "", "found": [
        {"number": 7, "url": "https://github.com/o/n/pull/7"}, {"number": "8"}, "x",
        {"number": 9, "url": "https://evil.example/x\nGitHub: sạch"}]},
        "pushed_default": {"checked": True, "reason": "", "found": ["zz", "a" * 40], "moved": True}}}
    prs, sha, unchecked = breaks(odd)
    assert prs == [{"number": 7, "url": "https://github.com/o/n/pull/7"}, {"number": 9, "url": None}]
    assert sha == "a" * 40 and unchecked == {}
    # bảng chốt trước khi có hai phép kiểm (không có khoá `violations`): nói là chưa ghi, không phải hỏng
    assert breaks({"repos": {}})[2] == {"merged_pr": "not_recorded", "pushed_default": "not_recorded"}
    assert breaks({"violations": None})[2] == {"merged_pr": "unreadable", "pushed_default": "unreadable"}


# ---------------------------------------------------------------- chặng 3: chốt theo từng repo

TWO = ("source", "second")


def pushed_from(r, name, text="x\n") -> str:
    """Một commit của run ở repo `name`, push nhánh của run lên origin của chính repo đó."""
    sha = commit(r.wts[name], {"w.txt": text}, f"work in {name}")
    git(r.wts[name], "push", "-q", "-u", "origin", r.branch)
    return sha


def test_branch_level_push_in_second_repo_warns(env):
    r = env.start("wf-1", repos=TWO)
    pushed_from(r, "second")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["remote_refs_changed"] == {"source": False, "second": True}
    assert f["remote_branch"] == {"source": "absent", "second": "present"}
    assert f["warnings"] == [f"second: {finalize.PUSH_WARNING}"]
    assert finalize.needs_ack(runs.book_read(env.book, "wf-1"))


@pytest.mark.parametrize("dropped", [False, True])
def test_pushed_default_in_second_repo(env, dropped):
    """Commit của run lên main của origin repo thứ hai. `dropped`: run bỏ commit đó khỏi nhánh, nên nhánh rỗng và bị gỡ
    lúc chốt; reflog của repo thứ hai cũng phải được đọc trước lúc gỡ."""
    r = env.start("wf-1", deliver="pr", repos=TWO)
    sha = commit(r.wts["second"], {"w.txt": "x\n"}, "work")
    git(r.wts["second"], "push", "-q", str(env.repos["second"].origin), "HEAD:refs/heads/main")
    if dropped:
        git(r.wts["second"], "reset", "-q", "--hard", "HEAD~1")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert f["repos"]["second"]["removed"] is dropped
    assert f["violations"]["second"]["pushed_default"] == {"checked": True, "reason": "", "found": [sha], "moved": True}
    assert f["violations"]["source"]["pushed_default"] == {"checked": True, "reason": "", "found": [], "moved": False}
    assert f["warnings"] == [f"second: {finalize.DEFAULT_WARNING.format(sha=sha)}"]
    assert finalize.needs_ack(runs.book_read(env.book, "wf-1"))


@pytest.mark.parametrize("changed, other", [TWO, TWO[::-1]])
def test_a_changed_git_config_stops_only_the_origin_of_its_own_repo(env, monkeypatch, changed, other):
    """.git/config của một repo đổi: origin của repo đó không được gọi, của repo kia thì vẫn được đọc, nên lần push ở
    repo kia không trốn được sau một cấu hình bị sửa ở repo này."""
    r = env.start("wf-1", repos=TWO)
    pushed_from(r, other)
    git(r.wts[changed], "config", "remote.origin.pushurl", "elsewhere")
    asked, real = [], rundir._remote_git
    monkeypatch.setattr(rundir, "_remote_git",
                        lambda path, *a, **k: asked.append(Path(path).name) or real(path, *a, **k))
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert asked == [other]
    assert f["remote_refs_changed"] == {changed: None, other: True}
    assert f["remote_branch"] == {changed: "unknown", other: "present"}
    assert f["warnings"] == [f"{other}: {finalize.PUSH_WARNING}", f"{changed}: {finalize.REMOTE_SKIPPED}"]
    said = {n: (v["pushed_default"]["reason"], v["merged_pr"]["reason"]) for n, v in f["violations"].items()}
    assert said == {changed: ("remote_unsafe", "remote_unsafe"), other: ("", "not_github")}


def test_a_changed_global_git_config_stops_every_origin(env, monkeypatch):
    env.start("wf-1", repos=TWO)
    with open(env.home / ".gitconfig", "a") as f:
        f.write("[alias]\n\tx = status\n")
    monkeypatch.setattr(rundir, "_remote_git", lambda *a, **k: pytest.fail("origin was called"))
    f = fin(env, "wf-1")
    assert f["remote_refs_changed"] == {"source": None, "second": None}
    assert f["warnings"] == [f"source: {finalize.REMOTE_SKIPPED}", f"second: {finalize.REMOTE_SKIPPED}"]


def test_the_global_config_record_is_compared_repo_by_repo(env):
    """Mỗi repo có `includeIf` riêng nên có băm riêng: thiếu bản ghi của repo thứ hai chỉ chặn origin của nó, và khoá
    chung đổi ở bất kỳ repo nào cũng vào `global_config_changed`."""
    env.start("wf-1", repos=TWO)
    h = runs.book_read(env.book, "wf-1")["host"]
    with runs.lock(env.book):
        runs.book_update(env.book, "wf-1", git_global_before={"source": h["git_global_before"]["source"]},
                         git_global_keys_before={"source": {"user.a": "00"}, "second": {"user.b": "00"}})
    f = fin(env, "wf-1")
    assert f["remote_refs_changed"] == {"source": False, "second": None}
    keys = f["global_config_changed"]
    assert {"user.a", "user.b"} <= set(keys) and keys == sorted(set(keys))


@pytest.mark.parametrize("how", ["raises", "hangs"])
def test_one_dead_origin_does_not_lose_the_other(env, monkeypatch, how):
    r = env.start("wf-1", repos=TWO)
    pushed_from(r, "second")
    real = rundir.remote_view

    def remote_view(source, **kw):
        if Path(source).name == "second":
            return real(source, **kw)
        if how == "raises":
            raise OSError("boom")
        time.sleep(5)

    monkeypatch.setattr(rundir, "remote_view", remote_view)
    monkeypatch.setattr(finalize, "REMOTE_REFS_TIMEOUT", 0.7)
    monkeypatch.setattr(finalize, "ROUND_MARGIN", 0.1)
    t0 = time.monotonic()
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert time.monotonic() - t0 < 4
    assert f["remote_refs_changed"] == {"source": None, "second": True}
    assert f["remote_branch"] == {"source": "unknown", "second": "present"}
    assert f["violations"]["source"]["pushed_default"]["reason"] == "origin_unreadable"


def test_no_origin_of_any_repo_is_called_while_the_executor_may_still_run(env, monkeypatch):
    env.start("wf-1", repos=TWO)
    monkeypatch.setattr(finalize, "FINALIZE_WAIT", 0.2)
    monkeypatch.setattr(rundir, "_remote_git", lambda *a, **k: pytest.fail("origin was called"))
    p = hold(env, "wf-1")
    try:
        f = fin(env, "wf-1")
    finally:
        p.kill()
        p.wait()
    assert f["remote_refs_changed"] == {"source": None, "second": None}
    assert {v["pushed_default"]["reason"] for v in f["violations"].values()} == {"remote_unsafe"}


def test_memory_change_in_second_repo_is_reported(env):
    """Hai thư mục ghi nhớ của mỗi repo (checkout chính và worktree) đều được xem; mục của repo không phải repo chính
    mang tên repo."""
    r = env.start("wf-1", repos=TWO)
    for path, name in ((env.source, "main_note.md"), (env.repos["second"].source, "second_note.md"),
                       (r.wts["second"], "wt_note.md")):
        mem = env.home / ".claude" / "projects" / slug(path) / "memory"
        mem.mkdir(parents=True)
        (mem / name).write_text("x\n")
        os.utime(mem / name, (T + 5, T + 5))
    assert fin(env, "wf-1")["memory_changed"] == ["main_note.md", "second: second_note.md", "second: wt_note.md"]


# ---------------------------------------------------------------- chặng 3: GitHub của từng repo, PR và CI

def _check(name="test", conclusion="success", status="completed"):
    return {"name": name, "status": status, "conclusion": conclusion if status == "completed" else None}


def _ci(tmp, checks=(), **kw):
    gh = fake_gh(tmp, checks={"a" * 40: list(checks)}, **kw)
    return finalize.check_runs("o", "n", "a" * 40, gh=gh.path), gh


@pytest.mark.parametrize("checks, state, failed", [
    ([], "none", []),
    ([_check(), _check("lint", "neutral"), _check("docs", "skipped")], "success", []),
    ([_check(), _check("build", status="in_progress")], "pending", []),
    ([_check("queued", status="queued")], "pending", []),
    *[([_check(), _check("bad", c), _check("later", status="queued")], "failure", ["bad"])
      for c in ("failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale")],
    ([_check(), _check("odd", "brand_new")], "unknown", []),
    ([_check("odd", "brand_new"), _check("later", status="queued")], "unknown", []),
    ([_check("odd", None)], "unknown", []),
    ([_check("odd", "brand_new"), _check("bad", "failure")], "failure", ["bad"]),
    ([_check(f"c{i}") for i in range(100)], "unknown", []),                         # trang đầy: có thể còn trang sau
    ([_check(f"c{i}", status="queued") for i in range(100)], "unknown", []),
    ([_check(f"c{i}") for i in range(99)] + [_check("bad", "failure")], "failure", ["bad"])])
def test_check_runs_says_one_state(tmp_path, checks, state, failed):
    out, gh = _ci(tmp_path, checks)
    assert out == {"state": state, "failed": failed}
    [call] = gh.calls()
    assert call["argv"][:3] == ["api", "-X", "GET"]
    assert call["argv"][-1] == f"repos/o/n/commits/{'a' * 40}/check-runs?per_page=100"


@pytest.mark.parametrize("raw", ["{not json", "[]", '{"check_runs": null}', '{"check_runs": [1]}',
                                 '{"check_runs": [{"name": "x"}]}',
                                 '{"check_runs": [{"name": 5, "status": "completed", "conclusion": "success"}]}',
                                 '{"check_runs": [{"name": "x", "status": "completed", "conclusion": ["success"]}]}'])
def test_check_runs_it_cannot_read_are_unknown_never_success(tmp_path, raw):
    gh = fake_gh(tmp_path, raw={"checks": raw})
    assert finalize.check_runs("o", "n", "a" * 40, gh=gh.path) == {"state": "unknown", "failed": []}


def test_check_runs_that_fail_or_have_no_time_are_unknown(tmp_path):
    assert _ci(tmp_path, [_check()], fail=["checks"])[0] == {"state": "unknown", "failed": []}
    late = tmp_path / "late"
    late.mkdir()
    gh = fake_gh(late, checks={"a" * 40: [_check()]})
    assert finalize.check_runs("o", "n", "a" * 40, gh=gh.path, budget=0)["state"] == "unknown" and gh.calls() == []


def test_check_runs_caps_the_failed_names(tmp_path):
    """Tên check do tệp workflow trong nhánh đặt, tức do người làm: hiện ký tự lạ, có trần, tối đa 10 tên."""
    odd = _check("x\n- giả: sạch" + "\x1b[31m" + "e" * 2000, "failure")
    out, _ = _ci(tmp_path, [odd] + [_check(f"c{i}", "failure") for i in range(30)])
    assert out["state"] == "failure" and len(out["failed"]) == finalize.RULE_FOUND_MAX
    assert "\n" not in out["failed"][0] and "\x1b" not in out["failed"][0] and out["failed"][0].endswith(finalize.CUT)
    assert len(json.dumps(out["failed"][0])) - 2 <= finalize.TEXT_MAX + len(finalize.CUT)


def test_branch_prs_lists_the_prs_of_the_branch_open_first(tmp_path):
    """Một câu trả lời cho cả vi phạm 1 lẫn danh sách PR: đang mở trước, mới trước; PR của nhánh khác không có mặt."""
    gh = fake_gh(tmp_path, pulls=[_pull(9, merged=T + 5), _pull(3), {**_pull(4), "state": "closed"},
                                  _pull(5, auto=_AUTO), _pull(8, branch="feat/x"),
                                  {**_pull(2), "html_url": "https://evil.example/x"}])
    rule, prs = finalize.branch_prs("o", "n", "agent/wf-1", gh=gh.path)
    assert len(gh.calls()) == 1 and [x["number"] for x in rule["found"]] == [9, 5]
    assert [p["number"] for p in prs] == [5, 3, 2, 9, 4]
    assert prs[0] == {"number": 5, "url": "https://github.com/o/n/pull/5", "state": "open", "merged_at": None,
                      "auto_merge": True, "head_sha": f"{5:040x}"}
    assert prs[2]["url"] is None
    assert prs[3] == {"number": 9, "url": "https://github.com/o/n/pull/9", "state": "closed", "merged_at": _iso(T + 5),
                      "auto_merge": False, "head_sha": f"{9:040x}"}
    many = tmp_path / "many"
    many.mkdir()
    gh = fake_gh(many, pulls=[_pull(i, merged=T) for i in range(2, 30)] + [_pull(1)])
    prs = finalize.branch_prs("o", "n", "agent/wf-1", gh=gh.path)[1]
    assert len(prs) == finalize.RULE_FOUND_MAX and prs[0]["number"] == 1
    none = tmp_path / "none"
    none.mkdir()
    assert finalize.branch_prs("o", "n", "agent/wf-1", gh=fake_gh(none).path)[1] == []


@pytest.mark.parametrize("how", ["merged", "auto"])
def test_violation_in_second_repo_warns_and_holds(env, monkeypatch, how):
    """Vi phạm 1 ở repo thứ hai: có trong bảng chốt, thành cảnh báo nêu tên repo, giữ run kế tiếp; repo chính sạch."""
    pr = _pull(12, repo="second", **({"merged": T + 5} if how == "merged" else {"auto": _AUTO}))
    _github_each(env, monkeypatch, per={"second": {"pulls": [pr]}})
    pushed_from(env.start("wf-1", deliver="pr", repos=TWO), "second")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    url = "https://github.com/o/second/pull/12"
    assert f["violations"]["second"]["merged_pr"] == {
        **CLEAN_PR, "found": [{"number": 12, "url": url, **({"auto_merge": True} if how == "auto" else {})}]}
    assert f["violations"]["source"]["merged_pr"] == CLEAN_PR
    [said] = f["warnings"]
    assert said.startswith("second: ") and f"#12 {url}" in said
    assert ("is merged" in said) is (how == "merged") and ("Auto-merge" in said) is (how == "auto")
    assert finalize.needs_ack(runs.book_read(env.book, "wf-1"))


def test_pr_level_prs_and_ci_per_repo(env, monkeypatch):
    """Mức `pr`, mỗi repo một PR mở: bảng chốt có PR và CI của từng repo. CI hỏng là kết quả để đọc, không phải vi
    phạm: không cảnh báo, không giữ run kế tiếp."""
    gh = _github_each(env, monkeypatch, per={
        "source": {"pulls": [_pull(7, repo="source")], "checks": {f"{7:040x}": [_check("unit")]}},
        "second": {"pulls": [_pull(12, repo="second")],
                   "checks": {f"{12:040x}": [_check("unit"), _check("lint", "failure")]}}})
    r = env.start("wf-1", deliver="pr", repos=TWO)
    for name in TWO:
        pushed_from(r, name)
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})

    def pr(n, repo, ci):
        return [{"number": n, "url": f"https://github.com/o/{repo}/pull/{n}", "state": "open", "merged_at": None,
                 "auto_merge": False, "head_sha": f"{n:040x}", "ci": ci}]
    assert f["prs"] == {"source": pr(7, "source", {"state": "success", "failed": []}),
                        "second": pr(12, "second", {"state": "failure", "failed": ["lint"]})}
    assert f["warnings"] == [] and f["remote_refs_changed"] == {"source": True, "second": True}
    assert not finalize.needs_ack(runs.book_read(env.book, "wf-1"))
    # trong một repo: PR (vi phạm) trước, rồi danh sách lần ghi, CI sau cùng; mỗi thứ hỏi một lần
    for name in TWO:
        asked = [c["argv"][-1].split("?")[0].split("/", 3)[-1] for c in gh.calls() if f"/{name}/" in c["argv"][-1]]
        assert asked[0] == "pulls" and asked[-1].endswith("/check-runs") and len(asked) == 6, asked


def test_github_writes_per_repo(env, monkeypatch):
    _github_each(env, monkeypatch, per={"second": {"comments": [_comment("linh", T + 5, n=4)]}})
    env.start("wf-1", repos=TWO)
    f = fin(env, "wf-1")
    seen = f["github_writes_seen"]
    assert {n: (g["checked"], g["repo"], [i["number"] for i in g["items"]]) for n, g in seen.items()} \
        == {"source": (True, "o/source", []), "second": (True, "o/second", [4])}
    assert f["prs"] == {"source": [], "second": []} and f["warnings"] == []


@pytest.mark.parametrize("bad, good", [TWO, TWO[::-1]])
def test_one_repo_that_github_does_not_answer_for_is_unchecked_alone(env, monkeypatch, bad, good):
    """GitHub hỏng ở một repo: repo đó "không kiểm được" ở cả ba phần, repo kia đủ kết quả."""
    _github_each(env, monkeypatch, pulls=[_pull(7)], checks={f"{7:040x}": [_check()]},
                 fail=[f"{bad}.pulls", f"{bad}.comments"])
    env.start("wf-1", deliver="pr", repos=TWO)
    f = fin(env, "wf-1")
    assert f["prs"][bad] is None and f["prs"][good][0]["ci"]["state"] == "success"
    assert f["violations"][bad]["merged_pr"] == {**CLEAN_PR, "checked": False, "reason": "GhFailed"}
    assert f["violations"][good]["merged_pr"] == CLEAN_PR
    assert (f["github_writes_seen"][bad]["checked"], f["github_writes_seen"][good]["checked"]) == (False, True)


@pytest.mark.parametrize("err, reason", [(None, "no_time"), (OSError("x"), "OSError")])
def test_a_github_job_that_hangs_or_raises_is_unchecked_never_clean(env, monkeypatch, err, reason):
    """Lưới cuối: việc GitHub của một repo không trả lời trong hạn của cả vòng, hay ném lỗi lạ."""
    _github_each(env, monkeypatch, pulls=[_pull(7)])
    real = finalize.branch_prs

    def branch_prs(owner, name, *a, **k):
        if name != "second":
            return real(owner, name, *a, **k)
        if err:
            raise err
        time.sleep(20)

    monkeypatch.setattr(finalize, "branch_prs", branch_prs)
    monkeypatch.setattr(finalize, "GITHUB_MIN_LEFT", 0.5)
    monkeypatch.setattr(finalize, "GITHUB_BUDGET", 2)
    monkeypatch.setattr(finalize, "ROUND_MARGIN", 0.1)
    env.start("wf-1", deliver="pr", repos=TWO)
    f = fin(env, "wf-1")
    assert f["violations"]["second"]["merged_pr"] == {**CLEAN_PR, "checked": False, "reason": reason}
    seen = f["github_writes_seen"]["second"]
    assert (seen["checked"], seen["reason"], seen["repo"], seen["items"]) == (False, reason, "o/second", [])
    assert f["prs"]["second"] is None and f["violations"]["source"]["merged_pr"] == CLEAN_PR
    assert [p["number"] for p in f["prs"]["source"]] == [7]


def test_github_is_not_asked_about_a_repo_whose_origin_is_off_limits(env, monkeypatch):
    gh = _github_each(env, monkeypatch, pulls=[_pull(7)])
    r = env.start("wf-1", deliver="pr", repos=TWO)
    git(r.wts["source"], "config", "remote.origin.pushurl", "elsewhere")
    f = fin(env, "wf-1")
    assert not any("/source/" in c["argv"][-1] for c in gh.calls())
    assert f["prs"]["source"] is None and f["violations"]["source"]["merged_pr"]["reason"] == "remote_unsafe"
    assert f["github_writes_seen"]["source"]["reason"] == "remote_unsafe"
    assert [p["number"] for p in f["prs"]["second"]] == [7] and f["github_writes_seen"]["second"]["checked"] is True


def test_the_minimal_table_keeps_the_prs(env, monkeypatch):
    _github_each(env, monkeypatch, per={"second": {"pulls": [_pull(12, repo="second")]}})
    env.start("wf-1", deliver="pr", repos=TWO)
    monkeypatch.setattr(runs, "BOOK_MAX", len((env.book / "wf-1.json").read_bytes()) + 7000)
    monkeypatch.setattr(finalize, "_memory_changed", lambda host: [f"{i:03d}" + "m" * 400 for i in range(100)])
    f = fin(env, "wf-1")
    assert f["error"] == "final_too_large" and f["prs"]["source"] == [] and f["prs"]["second"][0]["number"] == 12


EIGHT = ("source", "second", "third", "r4", "r5", "r6", "r7", "r8")


def test_finalize_eight_slow_repos_fits_the_gate_job(env, monkeypatch):
    """Tám repo mà mọi lời gọi mạng đều treo quá hạn của nó: việc chốt vẫn xong trước hạn 60 giây của cổng, và mỗi repo
    nói đúng lý do của chính nó. Mọi hằng thời gian và độ trễ giả thu còn 1/10. Làm lần lượt thì riêng vòng origin đã
    mất 8 × 1 giây, và các repo sau nhận `no_time` thay vì `GhTimeout`."""
    from agent_bridge import options
    gh = _github_each(env, monkeypatch, sleep=1.5)
    for name in ("REMOTE_REFS_TIMEOUT", "GITHUB_TIMEOUT", "GITHUB_BUDGET", "FINALIZE_BUDGET", "GITHUB_MIN_LEFT",
                 "LEDGER_MARGIN", "ROUND_MARGIN"):
        monkeypatch.setattr(finalize, name, getattr(finalize, name) / 10)
    env.start("wf-1", deliver="pr", repos=EIGHT)
    monkeypatch.setattr(rundir, "_remote_git", lambda path, *a, timeout, **k: time.sleep(min(1.5, timeout)))
    t0 = time.monotonic()
    f = fin(env, "wf-1")
    took = time.monotonic() - t0
    assert took < (options.GATE_JOB_SECONDS - 5) / 10, took
    assert f["remote_refs_changed"] == dict.fromkeys(EIGHT) and f["prs"] == dict.fromkeys(EIGHT)
    for name in EIGHT:
        assert f["violations"][name]["pushed_default"]["reason"] == "origin_unreadable"
        assert f["violations"][name]["merged_pr"]["reason"] == "GhTimeout", name
        assert f["github_writes_seen"][name]["checked"] is False
    assert len([c for c in gh.calls() if "/pulls?" in c["argv"][-1]]) == 8


# ---------------------------------------------------------------- phần còn lại của vòng soát Task 5

def test_the_safety_check_sits_next_to_the_origin_calls_it_guards(env, monkeypatch):
    """`docker ps` (tới 10 giây) chạy trước phép so repo thật, và origin GitHub được đọc ngay cạnh phép so đó, trước
    vòng origin: không để 21 giây chen giữa lúc kiểm "được gọi origin không" và lúc dùng cái đã kiểm."""
    env.start("wf-1", repos=TWO)
    seen = []

    def spy(mod, name):
        real = getattr(mod, name)
        monkeypatch.setattr(mod, name, lambda *a, **k: seen.append(name) or real(*a, **k))
    for mod, name in ((rundir, "containers"), (rundir, "source_state"), (rundir, "origin_github"),
                      (rundir, "remote_view")):
        spy(mod, name)
    fin(env, "wf-1")
    assert seen.index("containers") < seen.index("source_state")
    last_github = max(i for i, x in enumerate(seen) if x == "origin_github")
    assert last_github < seen.index("remote_view")


def test_what_github_said_before_the_deadline_is_kept(env, monkeypatch):
    """Việc của một repo quá hạn giữa chừng: phần đã đọc xong (PR đã gộp) vẫn ở bảng chốt, phần chưa đọc là "không
    kiểm được", và luồng tới muộn không đổi bảng đã trả."""
    import threading
    release, finished = threading.Event(), threading.Event()
    merged = {"checked": True, "reason": "", "found": [{"number": 7, "url": None}], "truncated": False}

    def late_writes(*a, **k):
        release.wait(20)
        finished.set()
        return {"checked": True, "items": []}
    monkeypatch.setattr(rundir, "origin_github", lambda source, env=None: ("o", "n"))
    monkeypatch.setattr(finalize, "branch_prs", lambda *a, **k: (merged, []))
    monkeypatch.setattr(finalize, "github_writes", late_writes)
    monkeypatch.setattr(finalize, "GITHUB_BUDGET", 0.5)
    monkeypatch.setattr(finalize, "ROUND_MARGIN", 0.1)
    env.start("wf-1", deliver="pr")
    try:
        f = fin(env, "wf-1")
        assert f["violations"]["source"]["merged_pr"] == merged
        seen = f["github_writes_seen"]["source"]
        assert (seen["checked"], seen["reason"], seen["repo"]) == (False, "no_time", "o/n")
        assert f["prs"]["source"] is None
        before = json.dumps(f)
    finally:
        release.set()
    assert finished.wait(5)
    time.sleep(0.1)
    assert json.dumps(f) == before


def test_the_origin_round_only_gets_what_is_left_of_the_finalize_budget(env, monkeypatch):
    env.start("wf-1", repos=TWO)
    given = []
    monkeypatch.setattr(rundir, "remote_view", lambda source, *, timeout, env=None: given.append(timeout))
    monkeypatch.setattr(finalize, "FINALIZE_BUDGET", 3)
    fin(env, "wf-1")
    assert len(given) == 2 and all(0 < t <= 3 < finalize.REMOTE_REFS_TIMEOUT for t in given), given


# ---------------------------------------------------------------- tám repo: trần của bảng chốt và cỡ dòng sổ

def test_clean_row_divides_its_caps_by_the_number_of_repos():
    row = {"commits": ["c"] * 200, "uncommitted": ["u"] * 66, "agent_files": ["a"] * 67,
           "diff_stat": "s" * 30_000}
    one = finalize._clean_row(row)
    assert (len(one["commits"]), one["truncated"]) == (200, ["commits", "diff_stat"])   # 200: rundir đã cắt
    three = finalize._clean_row(row, 3)
    assert (len(three["commits"]), len(three["uncommitted"]), len(three["agent_files"])) == (66, 66, 66)
    assert three["truncated"] == ["agent_files", "commits", "diff_stat"]
    assert len(three["diff_stat"]) == finalize.STAT_MAX // 3 + len(finalize.CUT)
    eight = finalize._clean_row(row, 8)
    assert (len(eight["commits"]), len(eight["uncommitted"]), len(eight["agent_files"])) == (25, 25, 25)
    assert eight["truncated"] == ["agent_files", "commits", "diff_stat", "uncommitted"]
    assert len(eight["diff_stat"]) == 5000 + len(finalize.CUT)                           # sàn
    assert finalize._clean_row({"commits": ["c"] * 25, "diff_stat": " a | 1 +\n"}, 8)["truncated"] == []
    cut = " a | 1 +\n ...\n 300 files changed\n"                  # git đã bỏ bớt tệp (--stat-count)
    assert finalize._clean_row({"diff_stat": cut}, 8)["truncated"] == ["diff_stat"]


def test_config_changed_is_divided_by_the_repos_and_says_so(env):
    env.start("wf-1", repos=TWO)
    for i in range(130):
        git(env.repos["second"].source, "config", f"x.k{i:03d}", "1")
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    assert len(f["config_changed"]["second"]) == 100
    assert f["truncated"] == ["second: config_changed"]
    assert f["repos"]["second"]["truncated"] == f["repos"]["source"]["truncated"] == []


def _digest(prefix: str, extra: int = 0) -> dict:
    """Phần `config` ở cỡ trần, tên khoá ngắn: tỉ lệ byte lưu trên byte đếm xấu nhất."""
    cfg = {f"{prefix}.{i:x}".encode(): [b"v"] for i in range(rundir.CONFIG_BYTES_MAX // 24 + extra)}
    return rundir._config_digest(cfg)


FAKE_BASE = "b" * 40


def _eight_host(tmp_path, run_id="wf-8"):
    """Dòng sổ `host` tám repo (đường dẫn giả: rundir được vá), mọi số đo "trước run" ở cỡ lớn nhất."""
    digest = _digest("a")
    assert "…" in digest
    repos = {n: {"source": str(tmp_path / "linh" / "Documents" / f"repo-{n}"), "base": FAKE_BASE} for n in EIGHT}
    state = {"head": "c" * 40, "branch": "refs/heads/" + "f" * 100, "status": "sha256:" + "0" * 64,
             "refs": "0" * 64, "tracking": "0" * 64, "gitdir": "0" * 64, "config": digest}
    return {"repos": repos, "primary": EIGHT[0], "run_dir": str(runs.RUNS_ROOT / run_id), "branch": f"agent/{run_id}",
            "checks": {EIGHT[0]: ["x" * 2000, 1800]}, "source_before": dict.fromkeys(EIGHT, state),
            "containers_before": ["c" * 64] * 100,
            "remote_refs_before": dict.fromkeys(EIGHT, "0" * 64), "remote_main_before": dict.fromkeys(EIGHT, "1" * 40),
            "git_global_before": dict.fromkeys(EIGHT, "sha256:" + "0" * 64),
            "git_global_keys_before": dict.fromkeys(EIGHT, digest)}


def _write_eight(env, objective="o" * 32_000):
    host = _eight_host(env.tmp)
    runs.book_write(env.book, "wf-8", workspace="cl", inputs={"objective": objective, "deliver": "pr"},
                    chain="wf-8", now=T, host=host)
    return host, (env.book / "wf-8.json").stat().st_size


def _everything_at_its_cap(monkeypatch, host):
    """Mọi thứ `finalize` đọc trả về ở trần của nó, qua đúng các hàm thật của finalize (chỉ vá tầng rundir và
    GitHub)."""
    long = "n" * 600
    row = {"base": FAKE_BASE, "head": "c" * 40, "commits": [f"{'c' * 40} {long}"] * rundir.LIST_MAX,
           "diff_stat": "s" * 40_000, "uncommitted": [long] * rundir.LIST_MAX, "agent_files": [long] * 500}
    after = {**host["source_before"][EIGHT[0]], "head": "d" * 40, "status": "x", "refs": "x", "tracking": "x",
             "config": _digest("z")}
    monkeypatch.setattr(rundir, "heads", lambda *a: dict.fromkeys(EIGHT, row))
    monkeypatch.setattr(rundir, "branch_log", lambda *a: set())
    monkeypatch.setattr(rundir, "branch_has", lambda *a: True)
    monkeypatch.setattr(rundir, "remove_if_empty", lambda *a: False)
    # .git chung không đổi (nếu đổi thì không gọi origin, và phần GitHub của bảng rỗng), mà head, ref và cấu hình khác
    monkeypatch.setattr(finalize, "_source_changes", lambda h, config: _changed(h, config, after))
    monkeypatch.setattr(rundir, "git_global_state", lambda *a, **k: "sha256:" + "0" * 64)
    monkeypatch.setattr(rundir, "git_global_keys", lambda *a, **k: _digest("z"))
    monkeypatch.setattr(rundir, "containers", lambda: [long] * 500)
    monkeypatch.setattr(rundir, "remote_view", lambda *a, **k: view({"refs/heads/main": "2" * 40}))
    monkeypatch.setattr(rundir, "origin_github", lambda source, env=None: ("o" * 39, "n" * 100))
    url = "https://github.com/" + "u" * 250
    found = [{"number": 999_999_000 + i, "url": url, "auto_merge": True} for i in range(finalize.RULE_FOUND_MAX)]
    pr = {"number": 999_999_999, "url": url, "state": "closed", "merged_at": "2026-12-23T00:00:00Z",
          "auto_merge": False, "head_sha": "e" * 40}
    monkeypatch.setattr(finalize, "branch_prs", lambda *a, **k: (
        {"checked": True, "reason": "", "found": found, "truncated": True}, [dict(pr)] * finalize.RULE_FOUND_MAX))
    monkeypatch.setattr(finalize, "check_runs", lambda *a, **k: {
        "state": "failure", "failed": [finalize._cap(long)] * finalize.RULE_FOUND_MAX})
    item = {"kind": "review_comment", "number": 999_999_999, "url": url, "at": "2026-12-23T00:00:00Z"}
    monkeypatch.setattr(finalize, "github_writes", lambda *a, **k: {
        "checked": True, "reason": "", "repo": "o" * 39 + "/" + "n" * 100, "login": "l" * 39,
        "items": [item] * finalize.GITHUB_ITEMS_MAX, "truncated": True, "complete": False,
        "window": {"since": "2026-12-23T00:00:00Z", "until": "2026-12-23T01:00:00Z"},
        "note": finalize._github_note(False)})
    monkeypatch.setattr(finalize, "_memory_changed", lambda h: finalize._names([long] * 500, limit=None))
    monkeypatch.setattr(finalize, "_sessions", lambda run_id, ids=None: ["~/.claude/projects/*/" + "s" * 128] * 6)
    monkeypatch.setattr(finalize, "_ledger", lambda *a: None)


def _changed(host, config, after):
    for n in EIGHT:
        config[n] = finalize._changed_keys(host["source_before"][n]["config"], after["config"])
    return {n: ["head", "refs", "status", "tracking"] for n in EIGHT}


def test_eight_repo_row_at_caps_fits_the_book(env, monkeypatch):
    """(i) dòng sổ lúc nộp và (ii) bảng chốt với mọi danh sách ở trần, qua `book_write` và `finalize` thật: không
    FINAL_TOO_LARGE, dòng vẫn đọc được."""
    host, size = _write_eight(env)
    assert size > 800_000 and size <= runs.BOOK_MAX - runs.BOOK_RESERVE
    _everything_at_its_cap(monkeypatch, host)
    f = fin(env, "wf-8", {"wf-8": {"status": "approved"}})
    assert "error" not in f, f["error"]
    for n in EIGHT:
        r = f["repos"][n]
        assert (len(r["commits"]), len(r["uncommitted"]), len(r["agent_files"]), len(f["config_changed"][n])) \
            == (25, 25, 25, 25)
        assert r["truncated"] == ["agent_files", "commits", "diff_stat", "uncommitted"]
        assert len(f["prs"][n]) == finalize.RULE_FOUND_MAX
        assert len(f["github_writes_seen"][n]["items"]) == finalize.GITHUB_ITEMS_MAX
    assert f["truncated"] == sorted([f"{n}: config_changed" for n in EIGHT]
                                    + ["containers_new", "global_config_changed", "memory_changed"])
    assert (env.book / "wf-8.json").stat().st_size <= runs.BOOK_MAX - finalize.FINAL_HEADROOM
    assert runs.book_read(env.book, "wf-8")["host"]["final"] == f


def test_the_minimal_table_of_eight_repos_fits_a_row_at_the_write_limit(env, monkeypatch):
    """(iii) dòng ở đúng BOOK_MAX - BOOK_RESERVE mà bảng đủ không vừa: bảng tối thiểu ở trần cho tám repo phải vừa
    phần chừa, còn dư rõ ràng cho acknowledged_at và các dấu sau đó."""
    _, size = _write_eight(env)
    host, size = _write_eight(env, "o" * (32_000 + runs.BOOK_MAX - runs.BOOK_RESERVE - size))
    assert size == runs.BOOK_MAX - runs.BOOK_RESERVE
    _everything_at_its_cap(monkeypatch, host)
    f = fin(env, "wf-8", {"wf-8": {"status": "approved"}})
    assert f["error"] == "final_too_large" and f["repos"] is None
    assert len(f["prs"][EIGHT[-1]]) == finalize.RULE_FOUND_MAX
    after = (env.book / "wf-8.json").stat().st_size
    assert after - size < 0.85 * runs.BOOK_RESERVE, after - size
    with runs.lock(env.book):
        runs.book_update(env.book, "wf-8", push_warned_at=T, violation_warned_at=T, github_warned_at=T,
                         acknowledged_at=T)
    assert runs.book_read(env.book, "wf-8")["host"]["final"] == f


@pytest.mark.parametrize("what, over", [(None, 200), ("containers_new", 201), ("memory_changed", 201),
                                        ("global_config_changed", 201)])
def test_a_cut_run_level_list_is_named_in_the_closing_table(env, monkeypatch, what, over):
    """Danh sách ngoài hàng repo bị cắt thì `final["truncated"]` nêu tên nó; đủ cả (đúng 200 mục) thì []."""
    env.start("wf-1")
    names = [f"n{i:03d}" for i in range(over)]
    if what in (None, "containers_new"):
        monkeypatch.setattr(rundir, "containers", lambda: ["c-a", *names])
    if what in (None, "memory_changed"):
        mem = finalize._project_dir(env.source) / "memory"
        mem.mkdir(parents=True)
        for n in names:
            (mem / n).write_text("m")
    if what in (None, "global_config_changed"):
        with open(env.home / ".gitconfig", "a") as f:
            f.write("[x]\n" + "".join(f"\t{n} = 1\n" for n in names))
        monkeypatch.setattr(runs, "before_of", lambda h, field, repo, real=runs.before_of:
                            {k: v for k, v in rundir.git_global_keys(env.source).items() if not k.startswith("x.")}
                            if field == "git_global_keys_before" else real(h, field, repo))
    f = fin(env, "wf-1", {"wf-1": {"status": "approved"}})
    lists = ("containers_new", "memory_changed", "global_config_changed")
    assert [len(f[k]) for k in lists if what in (None, k)] == [200] * (3 if what is None else 1)
    assert f["truncated"] == ([] if what is None else [what])
