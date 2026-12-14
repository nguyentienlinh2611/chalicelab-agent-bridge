"""Tệp chờ duyệt và cỡ input của một run: hàm thuần trên một thư mục, không gọi CAO."""
import fcntl
import json
import os
import stat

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
