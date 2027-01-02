"""AB-PAR-2B: bản soát bất biến theo (workspace, run, bước, lượt). Dùng lại repo, sổ và STATE giả của test_hostexec;
hai "run" ở đây chỉ là hai nhánh và hai dòng sổ trên thư mục tạm, không có gì chạy song song thật."""
import json
import os
import shutil
import threading
from pathlib import Path

import pytest
from test_hostexec import REPO, RUN, commit, entry_patch, gate, git  # noqa: F401  (fixture)

from agent_bridge import gateway, hostexec, review_store, rundir, runs

Refused = hostexec.Refused


def expect(repo_dir) -> dict:
    return {REPO: {"commit": git(repo_dir, "rev-parse", "HEAD"), "tree": git(repo_dir, "rev-parse", "HEAD^{tree}")}}


@pytest.fixture
def one(gate):
    gate.state.chmod(0o700)         # như deploy/setup.sh; kho từ chối STATE mà người khác vào được
    return runs.book_read(gateway.BOOK, RUN)


def second_run(gate, one) -> tuple[dict, Path]:
    """Run thứ hai cùng workspace, cùng repo nguồn: nhánh và nội dung riêng."""
    run_dir = runs.RUNS_ROOT / "wf-2"
    rundir.create(run_dir, one["host"]["repos"], "agent/wf-2")
    commit(run_dir / REPO, {"NEW.md": "second run\n"}, "other work")
    return {**one, "run_id": "wf-2", "host": {**one["host"], "run_dir": str(run_dir),
                                              "branch": "agent/wf-2"}}, run_dir / REPO


def store() -> Path:
    return hostexec.PRIVATE / review_store.ROOT


def tree_of(path: Path) -> dict:
    """Mọi mục dưới `path`: inode, mtime và nội dung. Bằng nhau = không gì bị xoá, thêm hay ghi lại."""
    return {str(p.relative_to(path)): (p.lstat().st_ino, p.lstat().st_mtime_ns,
                                       p.read_bytes() if p.is_file() and not p.is_symlink() else None)
            for p in path.rglob("*")}


def test_two_runs_in_one_workspace_keep_both_exact_snapshots(gate, one):
    two, wt2 = second_run(gate, one)
    a = review_store.publish(one, "review-1", "a1", expect(gate.wt))
    b = review_store.publish(two, "review-1", "a1", expect(wt2))
    kept = tree_of(store())
    # đường cũ: `review/` chung vẫn như trước (run sau thay run trước) và không chạm tới kho mới
    assert gate.ask({"v": 1, "job": "snapshot", "run_id": RUN})["ok"] is True
    hostexec.snapshot(two, gate.ws)
    assert (gate.review / REPO / "NEW.md").read_text() == "second run\n"
    assert tree_of(store()) == kept
    assert (a["content"] / REPO / "NEW.md").read_text() == "new\n"
    assert (b["content"] / REPO / "NEW.md").read_text() == "second run\n"
    assert review_store.load(one, "review-1", "a1", expect(gate.wt)) == a
    assert review_store.load(two, "review-1", "a1", expect(wt2)) == b
    assert a["content"] == store() / "cl" / RUN / "review-1" / "a1" / "content"
    assert (a["content"] / f"{REPO}.diff").read_text().startswith("diff --git")
    assert (a["content"] / f"{REPO}.commits").read_text() == f"{gate.head} agent work\n"
    m = a["manifest"]
    assert (m["run_id"], m["step"], m["attempt"], m["workspace"]) == (RUN, "review-1", "a1", "cl")
    assert m["repos"][REPO] == {"source": str(gate.source), "base": gate.base, **expect(gate.wt)[REPO]}
    assert set(m) == {"version", "workspace", "run_id", "step", "attempt", "branch", "repos", "report",
                      "content_digest"}                             # không có VERDICT hay chấp thuận nào


def test_the_same_key_returns_the_same_artifact_even_after_the_branch_moved(gate, one):
    want = expect(gate.wt)
    first = review_store.publish(one, "review-1", "a1", want)
    kept = tree_of(store())
    commit(gate.wt, {"NEW.md": "later\n"}, "later")
    assert review_store.publish(one, "review-1", "a1", want) == first
    assert tree_of(store()) == kept


@pytest.mark.parametrize("change", ["attempt", "step", "commit", "tree", "run"])
def test_a_mismatched_read_or_republish_is_refused(gate, one, change):
    want = expect(gate.wt)
    review_store.publish(one, "review-1", "a1", want)
    kept = tree_of(store())
    entry, step, attempt = one, "review-1", "a1"
    if change == "attempt":
        attempt = "a2"
    elif change == "step":
        step = "advice-1"
    elif change == "run":
        entry = {**one, "run_id": "wf-2"}
    else:
        want = {REPO: {**want[REPO], change: "0" * 40}}
    with pytest.raises(Refused):
        review_store.load(entry, step, attempt, want)
    if change in ("commit", "tree"):                    # cùng khoá, khác danh tính: không ghi đè
        with pytest.raises(Refused, match="another identity"):
            review_store.publish(entry, step, attempt, want)
    assert tree_of(store()) == kept


@pytest.mark.parametrize("wrong", ["commit", "tree", "branch", "size"])
def test_nothing_is_published_unless_the_branch_is_exactly_as_expected(gate, one, monkeypatch, wrong):
    want = expect(gate.wt)
    if wrong == "branch":
        commit(gate.wt, {"NEW.md": "moved\n"}, "moved")
    elif wrong == "size":
        monkeypatch.setattr(hostexec, "SNAPSHOT_MAX_FILES", 0)
    else:
        want = {REPO: {**want[REPO], wrong: "0" * 40}}
    with pytest.raises(Refused):
        review_store.publish(one, "review-1", "a1", want)
    assert [p for p in store().rglob("*") if p.is_file()] == []


@pytest.mark.parametrize("field, value", [
    ("attempt", "../x"), ("attempt", "a/b"), ("attempt", ""), ("attempt", ".."), ("attempt", ".stage-1"),
    ("attempt", "a1\n"), ("attempt", None), ("step", "implement-1"), ("step", "review-0"), ("step", "review-1/.."),
    ("step", "propose"), ("run_id", ".."), ("run_id", "a/b"), ("workspace", "../cl"), ("expected", {}),
    ("expected", {"other": {"commit": "0" * 40, "tree": "0" * 40}}), ("expected", {REPO: {"commit": "0" * 40}}),
    ("expected", {REPO: {"commit": "HEAD", "tree": "0" * 40}})])
def test_a_bad_identifier_is_refused_before_the_store_is_touched(gate, one, field, value):
    call = {"step": "review-1", "attempt": "a1", "expected": expect(gate.wt)}
    entry = one
    if field in call:
        call[field] = value
    else:
        entry = {**one, field: value}
    for fn in (review_store.publish, review_store.load):
        with pytest.raises(Refused):
            fn(entry, **call)
    assert not store().exists()


@pytest.mark.parametrize("level", ["", "cl", f"cl/{RUN}", f"cl/{RUN}/review-1", f"cl/{RUN}/review-1/a1",
                                   f"cl/{RUN}/review-1/a1/content", f"cl/{RUN}/review-1/a1/manifest.json",
                                   f"cl/{RUN}/review-1/a1/content/{REPO}/NEW.md"])
def test_a_symlink_at_any_level_is_refused(gate, one, level):
    want = expect(gate.wt)
    review_store.publish(one, "review-1", "a1", want)
    victim = store() / level
    moved = gate.tmp / "moved"
    victim.rename(moved)
    victim.symlink_to(moved, target_is_directory=moved.is_dir())
    before = tree_of(moved) if moved.is_dir() else moved.read_bytes()
    for fn in (review_store.load, review_store.publish):
        with pytest.raises(Refused):
            fn(one, "review-1", "a1", want)
    assert (tree_of(moved) if moved.is_dir() else moved.read_bytes()) == before


@pytest.mark.parametrize("level", ["", "cl", f"cl/{RUN}/review-1/a1", f"cl/{RUN}/review-1/a1/manifest.json",
                                   f"cl/{RUN}/review-1/a1/content/{REPO}/NEW.md"])
def test_a_widened_mode_is_refused(gate, one, level):
    want = expect(gate.wt)
    review_store.publish(one, "review-1", "a1", want)
    (store() / level).chmod(0o777)
    with pytest.raises(Refused):
        review_store.load(one, "review-1", "a1", want)


@pytest.mark.parametrize("root", ["STATE", "PRIVATE"])
@pytest.mark.parametrize("mode", [0o777, 0o770, 0o702])
def test_a_widened_root_above_the_store_is_refused(gate, one, root, mode):
    """Ai ghi được một thư mục phía trên kho thì đổi tên được kho, và đường dẫn đã trả ra trỏ sang chỗ khác."""
    want = expect(gate.wt)
    review_store.publish(one, "review-1", "a1", want)
    kept = tree_of(store())
    getattr(hostexec, root).chmod(mode)
    for fn in (review_store.load, review_store.publish):
        with pytest.raises(Refused, match="not safe"):
            fn(one, "review-1", "a1", want)
    assert tree_of(store()) == kept


@pytest.mark.parametrize("level", ["run", "run/hostexec"])
def test_a_symlink_above_the_store_is_refused(gate, one, level):
    want = expect(gate.wt)
    review_store.publish(one, "review-1", "a1", want)
    victim, moved = gate.state / level, gate.tmp / "moved"
    victim.rename(moved)
    victim.symlink_to(moved, target_is_directory=True)
    kept = tree_of(moved)
    for fn in (review_store.load, review_store.publish):
        with pytest.raises(Refused, match="not safe"):
            fn(one, "review-1", "a1", want)
    assert tree_of(moved) == kept


def test_another_owner_is_refused(gate, one, monkeypatch):
    want = expect(gate.wt)
    review_store.publish(one, "review-1", "a1", want)
    uid = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: uid + 1)
    with pytest.raises(Refused):
        review_store.load(one, "review-1", "a1", want)


@pytest.mark.parametrize("damage", ["changed", "extra", "missing", "beside", "hardlink", "garbage", "other_run"])
def test_a_damaged_or_aliased_artifact_is_refused_and_left_alone(gate, one, damage):
    want = expect(gate.wt)
    art = review_store.publish(one, "review-1", "a1", want)["content"].parent
    repo = art / "content" / REPO
    entry = one
    if damage == "changed":
        (repo / "NEW.md").write_text("tampered")
    elif damage == "extra":
        (repo / "planted").write_text("x")
    elif damage == "missing":
        (repo / "NEW.md").unlink()
    elif damage == "beside":
        (art / "planted").write_text("x")
    elif damage == "hardlink":
        os.link(repo / "NEW.md", gate.tmp / "alias")
    elif damage == "garbage":
        (art / "manifest.json").write_text("[")
    else:                                               # bản của run này đặt vào khoá của run khác
        entry = {**one, "run_id": "wf-2"}
        shutil.copytree(store() / "cl" / RUN, store() / "cl" / "wf-2", symlinks=True)
    kept = tree_of(store())
    for fn in (review_store.load, review_store.publish):
        with pytest.raises(Refused):
            fn(entry, "review-1", "a1", want)
    assert tree_of(store()) == kept


def test_concurrent_publishers_of_one_key_get_one_artifact(gate, one, monkeypatch):
    want = expect(gate.wt)
    both, real = threading.Barrier(2, timeout=20), hostexec._export_review

    def export(plan, fd):
        out = real(plan, fd)
        both.wait()                                     # cả hai đã dựng xong trước khi ai đổi tên
        return out

    monkeypatch.setattr(hostexec, "_export_review", export)
    got = []
    threads = [threading.Thread(target=lambda: got.append(review_store.publish(one, "review-1", "a1", want)))
               for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(got) == 2 and got[0] == got[1]
    step = store() / "cl" / RUN / "review-1"
    assert sorted(p.name.split("-")[0] for p in step.iterdir()) == [".stage", "a1"]    # bản thua ở lại


def test_a_lost_race_with_other_content_is_refused(gate, one, monkeypatch):
    want, real = expect(gate.wt), hostexec._export_review
    winner = {}

    def export(plan, fd):
        out = real(plan, fd)
        monkeypatch.setattr(hostexec, "_export_review", real)
        commit(gate.wt, {"NEW.md": "winner\n"}, "winner")
        winner.update(review_store.publish(one, "review-1", "a1", expect(gate.wt)), want=expect(gate.wt))
        return out

    monkeypatch.setattr(hostexec, "_export_review", export)
    with pytest.raises(Refused, match="another identity"):
        review_store.publish(one, "review-1", "a1", want)
    got = review_store.load(one, "review-1", "a1", winner.pop("want"))
    assert got == winner and (got["content"] / REPO / "NEW.md").read_text() == "winner\n"


@pytest.mark.parametrize("failure", ["crash_before_rename", "export_error"])
def test_a_partial_publish_is_never_read_and_a_retry_leaves_it_alone(gate, one, monkeypatch, failure):
    want, real = expect(gate.wt), hostexec._export_review

    def crash(*a, **k):
        raise KeyboardInterrupt                         # tiến trình chết: không khối dọn nào được chạy

    def broken(plan, fd):
        real(plan, fd)
        raise rundir.RunDirError("writing the export failed")

    with monkeypatch.context() as m:
        if failure == "crash_before_rename":
            m.setattr(os, "rename", crash)
            with pytest.raises(KeyboardInterrupt):
                review_store.publish(one, "review-1", "a1", want)
        else:
            m.setattr(hostexec, "_export_review", broken)
            with pytest.raises(rundir.RunDirError):
                review_store.publish(one, "review-1", "a1", want)
    step = store() / "cl" / RUN / "review-1"
    stage, = step.iterdir()
    left = tree_of(stage)
    assert stage.name.startswith(".stage-") and left
    with pytest.raises(Refused, match="no review artifact"):
        review_store.load(one, "review-1", "a1", want)
    got = review_store.publish(one, "review-1", "a1", want)
    assert (got["content"] / REPO / "NEW.md").read_text() == "new\n"
    assert tree_of(stage) == left and len(list(step.iterdir())) == 2


def test_a_read_of_an_empty_store_creates_nothing(gate, one):
    with pytest.raises(Refused, match="no review artifact"):
        review_store.load(one, "review-1", "a1", expect(gate.wt))
    assert not store().exists()


def shape(top: Path) -> dict:
    """Cả `top` lẫn mọi mục dưới nó: inode, quyền, mtime, nội dung hay đích symlink. Bằng nhau = không gì bị ghi."""
    out = {}
    for p in (top, *top.rglob("*")):
        st = p.lstat()
        body = os.readlink(p) if p.is_symlink() else p.read_bytes() if p.is_file() else None
        out[str(p.relative_to(top))] = (st.st_ino, st.st_mode, st.st_mtime_ns, body)
    return out


def fresh_state(gate) -> Path:
    """STATE riêng tư chưa có `run/`: chưa lượt nào tạo gì phía trên kho."""
    shutil.rmtree(gate.state / "run", ignore_errors=True)
    return gate.state


def victim_dir(gate) -> Path:
    victim = gate.tmp / "victim"            # không có `hostexec` bên trong
    victim.mkdir(mode=0o700)
    (victim / "keep").write_text("keep")
    return victim


def moved_away(path: Path, gate) -> Path:
    return path.rename(gate.tmp / "moved")


UNSAFE = {
    "run_symlink": lambda st, gate: (st / "run").symlink_to(victim_dir(gate)),
    "run_dangling": lambda st, gate: (st / "run").symlink_to(gate.tmp / "nowhere"),
    "run_file": lambda st, gate: (st / "run").write_text("x"),
    "run_world_writable": lambda st, gate: ((st / "run").mkdir(), (st / "run").chmod(0o777)),
    "run_other_writable": lambda st, gate: ((st / "run").mkdir(), (st / "run").chmod(0o702)),
    "private_symlink": lambda st, gate: ((st / "run").mkdir(), (st / "run" / "hostexec").symlink_to(victim_dir(gate))),
    "private_open": lambda st, gate: ((st / "run" / "hostexec").mkdir(parents=True),
                                      (st / "run" / "hostexec").chmod(0o770)),
    "store_open": lambda st, gate: (store().mkdir(mode=0o700, parents=True), store().chmod(0o770)),
    "state_symlink": lambda st, gate: st.symlink_to(moved_away(st, gate)),
    "state_group": lambda st, gate: st.chmod(0o750),
    "state_others": lambda st, gate: st.chmod(0o701),
    "state_missing": lambda st, gate: moved_away(st, gate),
    "state_file": lambda st, gate: (moved_away(st, gate), st.write_text("x")),
}


@pytest.mark.parametrize("case", UNSAFE)
def test_an_unsafe_path_above_a_new_store_is_refused_before_anything_is_written(gate, one, case):
    want = expect(gate.wt)
    UNSAFE[case](fresh_state(gate), gate)
    before = shape(gate.tmp)
    for fn in (review_store.load, review_store.publish):
        with pytest.raises(Refused):
            fn(one, "review-1", "a1", want)
        assert shape(gate.tmp) == before


def test_another_owner_of_state_is_refused_before_anything_is_written(gate, one, monkeypatch):
    want, uid = expect(gate.wt), os.getuid()
    fresh_state(gate)
    before = shape(gate.tmp)
    monkeypatch.setattr(os, "getuid", lambda: uid + 1)
    for fn in (review_store.load, review_store.publish):
        with pytest.raises(Refused, match="not safe"):
            fn(one, "review-1", "a1", want)
        assert shape(gate.tmp) == before


@pytest.mark.parametrize("run_mode", [None, 0o775])
def test_a_private_state_gets_a_private_path_to_the_store(gate, one, run_mode):
    """`run/` chưa có thì tạo riêng tư; `run/` mà deploy/setup.sh tạo theo umask 002 thì vẫn nhận và để nguyên."""
    want, state = expect(gate.wt), fresh_state(gate)
    if run_mode:
        (state / "run").mkdir()
        (state / "run").chmod(run_mode)
    before = shape(gate.tmp)
    with pytest.raises(Refused, match="no review artifact"):
        review_store.load(one, "review-1", "a1", want)
    assert shape(gate.tmp) == before
    got = review_store.publish(one, "review-1", "a1", want)
    assert (got["content"] / REPO / "NEW.md").read_text() == "new\n"
    assert review_store.load(one, "review-1", "a1", want) == got
    assert (state / "run").stat().st_mode & 0o777 == (run_mode or 0o700)
    for path in (got["content"].parent, *got["content"].parent.parents):
        if path == state / "run":
            break
        assert path.stat().st_mode & 0o777 == 0o700, path


def test_only_delivery_uses_the_store():
    """Chưa nối: `delivery.py` và `review_evidence.py` cũng chưa ai nhập (test_delivery, test_review_evidence). Bước nối vào luồng thật (docs/architecture.md) bỏ test này."""
    top = Path(__file__).parents[1]
    users = [str(p.relative_to(top)) for d in ("src", "deploy") for p in (top / d).rglob("*")
             if p.is_file() and "__pycache__" not in p.parts and p.name != "review_store.py"
             and b"review_store" in p.read_bytes()]
    assert sorted(users) == ["src/agent_bridge/delivery.py", "src/agent_bridge/review_evidence.py"]
