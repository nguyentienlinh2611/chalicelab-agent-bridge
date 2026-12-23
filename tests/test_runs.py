"""Tệp chờ duyệt và cỡ input của một run: hàm thuần trên một thư mục, không gọi CAO."""
import fcntl
import json
import os
import stat
from pathlib import Path

import pytest

from agent_bridge import runs

PLAN = "plan-v2:" + "0123456789abcdef" * 4
REQUEST = {"workspace": "demo", "objective": "x", "criteria": "y", "max_rounds": 3, "base": "a" * 40}
T0 = 1_000_000.0


def write(root, request=REQUEST, plan=PLAN, now=T0):
    return runs.pending_write(root, plan, request=request, inputs={**request, "nonce": "0" * 32},
                              show={"plan_ref": plan[8:24], "objective": request["objective"]}, now=now)


def test_pending_roundtrip_expiry_and_marking(tmp_path):
    ref = write(tmp_path)
    found = runs.pending_find(tmp_path, dict(REQUEST), T0 + 1800)                # đúng 30 phút: vẫn còn
    assert ref == PLAN[8:24] and found["plan_id"] == PLAN and found["plan_ref"] == ref and found["approved_at"] is None
    assert found["inputs"] == {**REQUEST, "nonce": "0" * 32} and found["show"]["plan_ref"] == ref
    runs.pending_mark(tmp_path, ref, T0 + 1000)
    assert runs.pending_load(tmp_path, ref, T0 + 2800)["approved_at"] == T0 + 1000   # đã duyệt: tính từ lúc duyệt
    assert runs.pending_load(tmp_path, ref, T0 + 2801) is None and not list(tmp_path.iterdir())   # hết hạn: xoá
    ref = write(tmp_path)
    runs.pending_mark(tmp_path, ref, T0 + 1000)
    runs.pending_mark(tmp_path, ref, None)                                         # bỏ dấu: lại tính từ lúc yêu cầu
    assert runs.pending_load(tmp_path, ref, T0 + 1801) is None
    write(tmp_path)
    assert runs.pending_find(tmp_path, REQUEST, T0 + 1801) is None and not list(tmp_path.iterdir())  # chờ quá 30 phút
    ref = write(tmp_path, now=T0 + 1801)                                           # đồng hồ đã lùi quá 30 phút
    assert runs.pending_load(tmp_path, ref, T0) is None                            # không tệp nào sống mãi
    ref = write(tmp_path)
    runs.pending_drop(tmp_path, ref)
    assert not list(tmp_path.iterdir())


def test_find_needs_the_whole_request_to_match(tmp_path):
    write(tmp_path)
    assert runs.pending_find(tmp_path, dict(REQUEST), T0)["plan_id"] == PLAN
    for other in ({**REQUEST, "criteria": "z"}, {**REQUEST, "criteria": "y "}, {**REQUEST, "workspace": "ro"},
                  {**REQUEST, "max_rounds": 2}, {k: v for k, v in REQUEST.items() if k != "base"},
                  {**REQUEST, "decisions": ""}):
        assert runs.pending_find(tmp_path, other, T0) is None
    assert len(list(tmp_path.glob("*.json"))) == 1                                 # không khớp thì không xoá


def test_input_bytes_counts_like_the_orchestrator():
    assert runs.input_bytes({"a": "ố"}) == len('{"a":"\\u1ed1"}') and runs.INPUT_BUDGET == 32256


def test_files_not_in_the_right_shape_are_dropped(tmp_path):
    root = tmp_path / "pending"
    ref = write(root)
    good = json.loads((root / f"{ref}.json").read_text())
    for bad in ("{", "[]", "null", {**good, "plan_id": "plan-v2:xyz"}, {**good, "plan_ref": "ffffffffffffffff"},
                {**good, "requested_at": "x"}, {**good, "requested_at": float("nan")}, {**good, "approved_at": True},
                {**good, "request": []}, {**good, "request": {"objective": "x"}}, {**good, "show": "x"},
                {k: v for k, v in good.items() if k != "inputs"}):
        (root / f"{ref}.json").write_text(bad if isinstance(bad, str) else json.dumps(bad))
        assert runs.pending_load(root, ref, T0) is None and not (root / f"{ref}.json").exists(), bad
    outside = tmp_path / "x.json"                                                  # tệp hợp lệ nằm ngoài thư mục
    outside.write_text(json.dumps(good))
    (root / f"{ref}.json").symlink_to(outside)                                     # liên kết: không đi theo
    assert runs.pending_load(root, ref, T0) is None and not (root / f"{ref}.json").is_symlink()
    for name in ("../x", "", ".x", "a/b"):                                         # tên lạ không thành đường dẫn
        assert runs.pending_load(root, name, T0) is None
        runs.pending_drop(root, name)
    assert json.loads(outside.read_text()) == good


def test_timestamps_must_be_plain_times_in_range(tmp_path):
    ref = write(tmp_path)
    path = tmp_path / f"{ref}.json"
    good = json.loads(path.read_text())
    path.write_text(json.dumps({**good, "requested_at": T0 - 7200, "approved_at": T0}))
    assert runs.pending_load(tmp_path, ref, T0)["approved_at"] == T0               # đã duyệt: hạn chỉ tính từ lúc duyệt
    for bad in (float("nan"), float("inf"), 1e300, -1e300, 10**400, -1, True, "1"):
        for field in ("requested_at", "approved_at"):                              # số nguyên quá cỡ float không làm sập
            path.write_text(json.dumps({**good, "requested_at": T0, "approved_at": T0, field: bad}))
            assert runs.pending_find(tmp_path, REQUEST, T0) is None and not path.exists(), (field, bad)


def test_a_file_that_cannot_be_deleted_is_skipped_but_never_consumed(tmp_path):
    ref = write(tmp_path)
    (tmp_path / "ffffffffffffffff.json").write_text("{")
    tmp_path.chmod(0o500)
    try:
        assert runs.pending_find(tmp_path, REQUEST, T0)["plan_ref"] == ref         # tệp hỏng không xoá được: bỏ qua
        with pytest.raises(PermissionError):
            runs.pending_drop(tmp_path, ref)                                       # không lấy được tệp: báo, không im
    finally:
        tmp_path.chmod(0o700)


def test_one_file_one_consumer(tmp_path):
    ref = write(tmp_path)
    assert runs.pending_mark(tmp_path, ref, T0) is True
    runs.pending_drop(tmp_path, ref)                                               # tiến trình thứ nhất lấy được
    with pytest.raises(FileNotFoundError):
        runs.pending_drop(tmp_path, ref)                                           # tiến trình thứ hai: không
    assert runs.pending_mark(tmp_path, ref, T0) is False and not list(tmp_path.iterdir())  # đánh dấu không hồi sinh


def test_the_lock_is_exclusive_and_never_follows_a_link(tmp_path):
    root = tmp_path / "pending"
    with runs.lock(root):
        lock = root / ".lock"
        assert stat.S_IMODE(lock.stat().st_mode) == 0o600 and stat.S_IMODE(root.stat().st_mode) == 0o700
        fd = os.open(lock, os.O_RDWR)                                              # như một tiến trình khác
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
    fd = os.open(lock, os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)                                 # đã nhả
    os.close(fd)
    ref = write(root)
    assert runs.pending_find(root, REQUEST, T0)["plan_ref"] == ref and lock.exists()   # .lock không phải kế hoạch
    lock.unlink()
    lock.symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OSError):
        with runs.lock(root):
            pass
    assert not (tmp_path / "elsewhere").exists()


def entry(run_id, chain, at, workspace="demo"):
    return {"run_id": run_id, "workspace": workspace, "submitted_at": at, "chain": chain, "inputs": {}}


def asked(q="Giữ tên cũ hay đổi?", step="implement-1"):
    return {"status": "escalated:needs_input", "question": q, "asked_at_step": step}


@pytest.mark.parametrize("results, want", [
    ({"a": asked()}, "a"),
    ({"a": asked(), "b": {"status": "escalated:step_timeout"}}, "a"),      # lượt nối tiếp hỏng không đóng câu hỏi (H30)
    ({"a": asked(), "b": None}, "a"),                                      # lượt nối tiếp bị giết, không có kết quả
    ({"a": asked(), "b": asked("Câu mới?")}, "b"),                         # câu hỏi mới thay câu cũ
    ({"a": asked(), "b": {"status": "approved"}}, None),                   # duyệt xong thì đóng
    ({"a": {"status": "escalated:needs_input", "question": 7}}, None),     # tệp kết quả sai dạng: không phải câu hỏi
    ({"a": {"status": "escalated:needs_input", "question": " \n "}}, None),
    ({"a": {"status": ["escalated:needs_input"], "question": "x?"}}, None),
    ({"a": {"status": "approved"}}, None), ({}, None)])
def test_open_question_of_a_chain(results, want):
    entries = [entry(r, "a", n) for n, r in enumerate(results)]
    got = runs.open_question(entries, results.get)
    assert (got or {}).get("run_id") == want


def test_only_the_latest_chain_on_a_workspace_can_have_an_open_question():
    entries = [entry("a", "a", 1), entry("z", "z", 2)]                     # run z ngoài chuỗi, nộp sau
    assert runs.open_question(entries, {"a": asked(), "z": {"status": "approved"}}.get) is None
    assert runs.open_question(entries[:1], {"a": asked()}.get)["question"] == "Giữ tên cũ hay đổi?"


def test_book_roundtrip_skips_garbage_and_other_workspaces(tmp_path):
    root = tmp_path / "book"
    runs.book_write(root, "wf-1", workspace="demo", inputs={"objective": "x", "nonce": "f" * 32}, chain="wf-1", now=T0 + 2)
    runs.book_write(root, "wf-0", workspace="demo", inputs={"objective": "y"}, chain="wf-0", now=T0 + 1)
    runs.book_write(root, "wf-2", workspace="other", inputs={}, chain="wf-2", now=T0)
    assert stat.S_IMODE((root / "wf-1.json").stat().st_mode) == 0o600
    assert runs.book_read(root, "wf-1") == {"run_id": "wf-1", "workspace": "demo", "submitted_at": T0 + 2,
                                            "chain": "wf-1", "inputs": {"objective": "x"}}   # không có nonce
    assert "f" * 32 not in (root / "wf-1.json").read_text()
    assert [d["run_id"] for d in runs.book_of(root, "demo")] == ["wf-0", "wf-1"]               # sắp theo giờ nộp
    good = json.loads((root / "wf-1.json").read_text())
    for name, content in {"junk": "{not json", "list": "[]", "wf-3": json.dumps({**good, "run_id": "wf-9"}),
                          "wf-4": json.dumps({**good, "run_id": "wf-4", "submitted_at": float("nan")}),
                          "wf-5": json.dumps({**good, "run_id": "wf-5", "submitted_at": True}),
                          "wf-6": json.dumps({**good, "run_id": "wf-6", "chain": "../x"}),
                          "wf-7": json.dumps({**good, "run_id": "wf-7", "inputs": []}),
                          "wf-8": json.dumps({**good, "run_id": "wf-8", "workspace": 3})}.items():
        (root / f"{name}.json").write_text(content)
    (root / "wf-link.json").symlink_to(root / "wf-1.json")
    assert [d["run_id"] for d in runs.book_of(root, "demo")] == ["wf-0", "wf-1"]
    assert runs.book_of(tmp_path / "missing", "demo") == [] and runs.book_read(root, "../wf-1") is None
    with pytest.raises(ValueError):
        runs.book_write(root, "../evil", workspace="demo", inputs={}, chain="wf-1", now=T0)


HOST = {"run_dir": str(runs.RUNS_ROOT / "wf-1"), "branch": "agent/wf-1", "primary": "chalicelab-workspace",
        "repos": {"chalicelab-workspace": {"source": "/home/u/Documents/chalicelab-workspace", "base": "a" * 40}},
        "checks": {"chalicelab-workspace": ["make test", 600]}, "containers_before": None,
        "source_before": {"chalicelab-workspace": {"head": "a" * 40}}}


def host_book(root, run_id="wf-1", **patch):
    runs.book_write(root, run_id, workspace="cl", inputs={"nonce": "n", "x": 1}, chain="wf-1", now=T0, host=HOST)
    return runs.book_read(root, run_id)


def write_raw(root, run_id, d):
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{run_id}.json").write_text(json.dumps({**d, "run_id": run_id}))


def test_book_keeps_host_fields_and_rejects_damaged_ones(tmp_path):
    e = host_book(tmp_path)
    assert e["mode"] == "host" and e["host"]["repos"]["chalicelab-workspace"]["base"] == "a" * 40
    assert "nonce" not in e["inputs"] and e["host"]["finalized_at"] is None and e["host"]["final"] is None
    assert e["host"]["running_until"] == T0 + runs.options.CAO_KILL_SECONDS and e["host"]["started_at"] == T0
    write_raw(tmp_path, "wf-ok", {**e, "host": {**e["host"], "remote_refs_before": "ab"}})
    assert runs.book_read(tmp_path, "wf-ok") is not None
    h = e["host"]
    repo = h["repos"]["chalicelab-workspace"]
    for bad in ({"repos": {"chalicelab-workspace": {**repo, "base": "HEAD"}}}, {"run_dir": "rel/path"},
                {"run_dir": str(Path.home() / "Documents")}, {"run_dir": str(runs.RUNS_ROOT / "other")},
                {"repos": {"chalicelab-workspace": {**repo, "source": "rel"}}},
                {"branch": "main"}, {"branch": "agent/"}, {"running_until": float("nan")},
                {"started_at": True}, {"finalized_at": "x"}, {"checks": {"a": ["c", 0]}},
                {"checks": {"a": ["c", 1801]}}, {"checks": {"a": ["c", 1.5]}}, {"primary": "zz"}):
        write_raw(tmp_path, "wf-2", {**e, "host": {**h, **bad}})
        assert runs.book_read(tmp_path, "wf-2") is None, bad
    write_raw(tmp_path, "wf-3", {**e, "mode": "other"})
    assert runs.book_read(tmp_path, "wf-3") is None


def test_running_mark_expires_by_clock_and_by_finalize(tmp_path):
    e = host_book(tmp_path)
    ru = e["host"]["running_until"]
    assert runs.book_running(e, ru - 1) and not runs.book_running(e, ru)
    with runs.lock(tmp_path):
        got = runs.book_update(tmp_path, "wf-1", finalized_at=T0 + 1)
    assert got["host"]["finalized_at"] == T0 + 1
    assert not runs.book_running(runs.book_read(tmp_path, "wf-1"), T0 + 2)
    assert runs.book_update(tmp_path, "nope", finalized_at=1) is None
    assert not runs.book_running(entry("a", "a", 1), T0)                           # sổ box không có dấu đang chạy
    with runs.lock(tmp_path):
        runs.book_drop(tmp_path, "wf-1")
        runs.book_drop(tmp_path, "wf-1")                                           # đã mất: không lỗi
    assert runs.book_read(tmp_path, "wf-1") is None


def test_open_questions_lists_every_chain():
    entries = [entry("wf-a1", "wf-a1", 1), entry("wf-a2", "wf-a1", 2), entry("wf-b1", "wf-b1", 3),
               entry("wf-c1", "wf-c1", 4)]
    results = {"wf-a1": {"status": "escalated:step_timeout"}, "wf-a2": asked(), "wf-b1": asked("Câu khác?"),
               "wf-c1": {"status": "approved"}}
    got = runs.open_questions(entries, results.get)
    assert [q["run_id"] for q in got] == ["wf-a2", "wf-b1"] and runs.open_questions([], results.get) == []


def test_book_write_refuses_a_row_it_could_not_read_back(tmp_path):
    host_book(tmp_path)
    before = (tmp_path / "wf-1.json").read_text()
    bad = {**HOST, "checks": {"a": ["c", 3600]}}
    with pytest.raises(ValueError):
        runs.book_write(tmp_path, "wf-1", workspace="cl", inputs={}, chain="wf-1", now=T0 + 5, host=bad)
    assert (tmp_path / "wf-1.json").read_text() == before and runs.book_read(tmp_path, "wf-1") is not None
    with pytest.raises(ValueError):
        runs.book_write(tmp_path, "wf-new", workspace="cl", inputs={}, chain="wf-1", now=T0, host=bad)
    assert not (tmp_path / "wf-new.json").exists()


def test_book_update_refuses_a_row_it_could_not_read_back(tmp_path):
    host_book(tmp_path)
    before = runs.book_read(tmp_path, "wf-1")
    for bad in ({"final": "done"}, {"running_until": None}, {"run_dir": "rel"}):
        with runs.lock(tmp_path):
            with pytest.raises(ValueError):
                runs.book_update(tmp_path, "wf-1", **bad)
        assert runs.book_read(tmp_path, "wf-1") == before


def test_host_row_names_and_branch_must_be_the_runs(tmp_path):
    e = host_book(tmp_path)
    h = e["host"]
    repo = h["repos"]["chalicelab-workspace"]
    for bad in ({"repos": {"/home/u/linh-wt": repo}, "primary": "/home/u/linh-wt",
                 "checks": {}}, {"repos": {"../x": repo}, "primary": "../x", "checks": {}},
                {"repos": {".hidden": repo}, "primary": ".hidden", "checks": {}},
                {"branch": "agent/other"}, {"git_global_before": 3}, {"acknowledged_at": "yes"},
                {"acknowledged_at": True}):
        write_raw(tmp_path, "wf-2", {**e, "host": {**h, **bad}})
        assert runs.book_read(tmp_path, "wf-2") is None, bad
    write_raw(tmp_path, "wf-2", {**e, "host": {**h, "git_global_before": "sha256:ab", "acknowledged_at": 1e6}})
    assert runs.book_read(tmp_path, "wf-2") is not None


BEFORE = ("remote_refs_before", "remote_main_before", "git_global_before")


def two_repos(h):
    return {**h["repos"], "chalicelab-trading": {"source": "/home/u/Documents/chalicelab-trading", "base": "b" * 40}}


def test_host_book_accepts_per_repo_before_fields(tmp_path):
    e = host_book(tmp_path)
    h = {**e["host"], "repos": two_repos(e["host"])}
    w, t = "chalicelab-workspace", "chalicelab-trading"
    good = {**{f: {w: "abc", t: None} for f in BEFORE}, "git_global_keys_before": {w: {"user.name": "1f"}, t: None}}
    write_raw(tmp_path, "wf-ok", {**e, "host": {**h, **good, "remote_main_before": {w: "", t: None}}})
    got = runs.book_read(tmp_path, "wf-ok")["host"]
    assert [runs.before_of(got, "remote_refs_before", n) for n in (w, t, "other")] == ["abc", None, None]
    assert [runs.before_of(got, "remote_main_before", n) for n in (w, t)] == ["", None]   # "" khác None
    assert runs.before_of(got, "git_global_before", w) == "abc"
    assert [runs.before_of(got, "git_global_keys_before", n) for n in (w, t)] == [{"user.name": "1f"}, None]
    bad = [{f: v} for f in BEFORE for v in ({"không có trong repos": "x"}, 123, {w: 3}, ["x"])]
    bad += [{"git_global_keys_before": v} for v in ({"không có trong repos": None}, {w: 3}, 123, "x")]
    bad += [{"checks": {"not-a-repo": ["c", 60]}}]
    for patch in bad:
        write_raw(tmp_path, "wf-2", {**e, "host": {**h, **patch}})
        assert runs.book_read(tmp_path, "wf-2") is None, patch


def test_stage2_book_row_still_reads(tmp_path):
    e = host_book(tmp_path)
    h = {**e["host"], "repos": two_repos(e["host"])}
    w, t = "chalicelab-workspace", "chalicelab-trading"
    # Khoá git chung của chặng 2 đã là dict ({khoá: băm}); khoá trùng tên repo cũng không đổi cách đọc.
    for keys in ({"user.name": "1f", "…": "2e"}, {t: "1f"}, {}, None):
        old = {**{f: "abc" for f in BEFORE}, "git_global_keys_before": keys}
        write_raw(tmp_path, "wf-old", {**e, "host": {**h, **old}})
        got = runs.book_read(tmp_path, "wf-old")["host"]
        for f in BEFORE:
            assert runs.before_of(got, f, w) == "abc" and runs.before_of(got, f, t) is None
        assert runs.before_of(got, "git_global_keys_before", w) == keys
        assert runs.before_of(got, "git_global_keys_before", t) is None
    write_raw(tmp_path, "wf-none", {**e, "host": h})                      # dòng không có trường nào trong bốn
    got = runs.book_read(tmp_path, "wf-none")["host"]
    assert all(runs.before_of(got, f, w) is None for f in (*BEFORE, "git_global_keys_before"))
