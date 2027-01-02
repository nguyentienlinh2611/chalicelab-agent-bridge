"""AB-LIVE-2A: sổ việc của cổng → Live (agent_bridge.live.gate_source). Chỉ dữ liệu giả dưới tmp_path: không mạng ngoài
loopback, không trạng thái Bridge, không CAO."""
import http.client
import json
import os
import threading
import time
from pathlib import Path

import pytest

import agent_bridge
from agent_bridge import gateway, hostexec, runs
from agent_bridge.live import gate_source, schema, server, store
from agent_bridge.live.gate_source import Exporter, SourceStopped

# venv dùng chung trỏ tới checkout chính: không kiểm thì bộ test có thể xanh trên mã khác
assert Path(agent_bridge.__file__).resolve() == Path(__file__).resolve().parents[1] / "src/agent_bridge/__init__.py"

R1, R2, R3 = "wf-20270102-050000-0a1b", "wf-20270102-050100-0a1c", "wf-20270102-050200-0a1d"
T = 1_798_866_000
PROSE = "correct horse battery staple"      # không mẫu che nào bắt được: chỉ danh sách cho phép mới chặn
WORD = "zebra-7741-kumquat"                 # lọt khuôn tên bước của cổng


def line(job="snapshot", run=R1, step="implement-1", exit=0, seconds=1.5, ts=T, **extra) -> bytes:
    d = {"ts": ts, "job": job, "run_id": run, "step": step, "exit": exit, "seconds": seconds, **extra}
    return json.dumps(d, separators=(",", ":")).encode() + b"\n"


BAD = line(job="shell")


class World:
    """Một thư mục nguồn (sổ cổng), một sổ run và một thư mục Live, đều giả."""

    def __init__(self, root):
        self.src, self.book, self.live = root / "src", root / "book", root / "live"
        for d in (self.src, self.live):
            d.mkdir(mode=0o700)
        self.log, self.file, self.hub, self.x = self.src / "hostexec.log", self.live / "e.jsonl", None, None

    def row(self, run=R1, ws="w", host=True, now=None):
        h = {"run_dir": str(runs.RUNS_ROOT / run), "branch": f"agent/{run}", "primary": "repo", "checks": {},
             "repos": {"repo": {"source": f"/srv/{WORD}", "base": "a" * 40}}}
        runs.book_write(self.book, run, workspace=ws, inputs={"objective": PROSE, "executor_model": WORD}, chain=run,
                        now=time.time() if now is None else now, host=h if host else None)

    def write(self, *lines):
        with open(self.log, "ab") as f:
            f.write(b"".join(lines))
        self.log.chmod(0o600)

    def open(self, keep=2000, workspaces=("w", "v")):
        self.hub = server.Hub(store.Log(self.file, keep=keep, gate=True), mode="gate", workspaces=list(workspaces))
        self.x = Exporter(self.hub, self.log, self.book)
        return self.x

    def close(self):
        if self.hub:
            self.hub.log.close()
        self.hub = self.x = None

    def restart(self, **kw):
        self.close()
        return self.open(**kw)

    def drain(self):
        while self.x.poll():
            pass

    def data(self, run=None):
        """Sự kiện trừ trạng thái của cả run."""
        return [e["data"] for e in self.hub.log.all()
                if (run is None or e["run_id"] == run) and e["data"].get("scope") != "run"]

    def public(self) -> str:
        h = self.hub
        return json.dumps([h.snapshot(archived="all", limit=100), h.log.all(), h.log.since(h.log.base),
                           [h.log.history(r) for r in h.runs]], ensure_ascii=False)


@pytest.fixture
def w(tmp_path):
    made = World(tmp_path)
    yield made
    made.close()


def tool(job, ok, step="implement-1"):
    return {**({"step": step} if step else {}), "name": f"gate.{job}", "phase": "finished", "ok": ok}


# ---------------------------------------------------------------- hợp đồng với cổng

def test_lines_written_by_the_real_gate_become_typed_events(w, monkeypatch):
    monkeypatch.setattr(hostexec, "LOG", w.log)
    w.row()
    for job in hostexec.JOBS:
        hostexec.log_job(job, R1, "implement-1", 0, 1.25)
    hostexec.log_job("claude", R1, "implement-1", -1, 2.0, session_id="s", claude_version="2.1", terminal_id="ab12cd34",
                     env=["HOME"], settled=True)
    hostexec.log_job("check", R1, "", 4, 3.0)
    hostexec.log_job("check", R1, "", None, 3.0, refused="resource_wait")
    hostexec.log_job("snapshot", R1, "review-1", None, 0.1, error_class="Refused", entry="x")
    hostexec.log_job("scratch", R1, "", None, 0.0, scratch="c-1", state="kept", reason="check_not_passed")
    w.open()
    w.drain()
    assert w.data() == [
        *(tool(j, True) if j != "check" else {"step": "implement-1", "kind": "check", "exit_code": 0}
          for j in hostexec.JOBS),
        {"scope": "step", "state": "unknown", "step": "implement-1", "elapsed_ms": 2000},
        {"kind": "check", "exit_code": 4}, tool("check", False, ""), tool("snapshot", False, "review-1")]
    assert (w.x.at["rejected"], w.x.at["ignored"]) == (0, 1)
    assert w.hub.detail(R1)["state"] == "running" and w.hub.detail(R1)["steps"][0]["role"] == "executor"


def test_the_contract_covers_every_gate_job_and_run_id():
    assert set(gate_source.JOBS) == {*hostexec.JOBS, "scratch"}
    made = gateway._new_run_id()
    assert schema.gate_event({"run_id": made, "type": "status", "ts": "2027-01-02T05:00:00Z",
                              "data": {"scope": "run", "state": "running"}})["run_id"] == made


def test_a_line_outside_the_input_contract_is_rejected_and_the_next_one_still_counts(w):
    good = line()
    bad = [b"not json\n", b"\n", b"[1]\n", b'"x"\n', b"\xff\xfe\n", b"[" * 50_000 + b"\n", BAD, line(new_key=1),
           good.replace(b'"step":"implement-1",', b""), line(run="wf-1"), line(run="../x"), line(run=WORD), line(run=None),
           line(step=None), line(step=5), line(exit=True), line(exit=1.0), line(exit="0"), line(exit=256), line(exit=-256),
           good.replace(b'"exit":0', b'"exit":' + b"9" * 5000), line(ts=True), line(ts="1"), line(ts=float("nan")),
           line(ts=1_599_999_999), line(ts=4_100_000_001), line(seconds=None), line(seconds=True), line(seconds=-0.001),
           line(seconds=604_800.5), line(seconds=float("inf")), line(entry="x" * 70_000)]
    edge = [line(ts=1_600_000_000), line(ts=4_100_000_000), line(seconds=0), line(seconds=604_800),
            line("check", exit=255), line("check", exit=-255)]
    w.row()
    w.write(*(b + good for b in bad), *edge)
    w.open()
    w.drain()
    assert w.x.at["rejected"] == w.hub.rejected == len(bad)
    assert w.data() == [tool("snapshot", True)] * (len(bad) + 4) + [
        {"step": "implement-1", "kind": "check", "exit_code": n} for n in (255, -255)]


# ---------------------------------------------------------------- không lộ

def test_source_prose_and_private_fields_never_leave(w):
    extras = {k: PROSE for k in ("session_id", "claude_version", "terminal_id", "env", "settled", "settle_error", "sweep",
                                 "sweep_error", "ended", "refused", "entry", "scratch", "state", "free", "reason")}
    w.row()
    w.write(line("claude", **extras), line("claude", step=WORD, **extras), line(step=WORD),
            line("finish", step="", error_class=PROSE, **extras), line(run=WORD), line(PROSE), line("scratch", **extras))
    w.open()
    w.drain()
    assert w.data() == [{"scope": "step", "state": "unknown", "step": "implement-1", "elapsed_ms": 1500},
                        {"name": "gate.claude", "phase": "finished"}, tool("snapshot", True, ""), tool("finish", False, "")]
    srv = server.make_server(w.hub, authorize=server.loopback_demo, heartbeat=0.05)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=3)
        c.request("GET", f"/api/v1/stream?cursor={w.hub.log.epoch}.0")
        r, sse = c.getresponse(), ""
        while sse.count("event: bridge") < 5 or not sse.endswith("\n\n"):
            sse += r.fp.readline().decode()
        r.close()
        c.close()
    finally:
        srv.close()
    public, raw = w.public() + sse, w.file.read_text()
    for secret in (PROSE, WORD, "session_id", "terminal_id", "error_class"):
        assert secret not in public and secret not in raw
    assert '"src"' in raw and [k for k in ("src", "ws", "mark", "sha", "ino", "off") if f'"{k}"' in public] == []


# ---------------------------------------------------------------- con trỏ riêng

def test_a_missing_source_is_waited_for(w):
    w.row()
    w.open()
    assert w.x.poll() == 0 == w.x.poll()
    w.write(line())
    w.drain()
    assert w.data() == [tool("snapshot", True)]


@pytest.mark.parametrize("skipped, count", [(BAD, "rejected"), (line("scratch"), "ignored")])
def test_lines_without_an_event_are_consumed_durably(w, monkeypatch, skipped, count):
    w.write(skipped * 3)
    w.open()
    assert w.x.poll() == 3 and w.hub.log.all() == []
    assert len(w.file.read_bytes().splitlines()) == 2           # đầu sổ và một dấu cho cả lượt, không phải ba
    size = w.log.stat().st_size
    w.restart()
    assert (w.x.at["off"], w.x.at[count]) == (size, 3) and w.hub.rejected == w.x.at["rejected"]
    monkeypatch.setattr(gate_source, "parse", lambda raw: pytest.fail("read again"))
    assert w.x.poll() == 0


def test_a_restart_after_every_line_repeats_and_loses_nothing(w, monkeypatch):
    monkeypatch.setattr(gate_source, "LINES", 1)
    w.row()
    w.write(line(), BAD, line("check", exit=2), line("scratch"), line("finish"), line("claude", session_id="s"))
    w.open()
    seen = []
    while w.x.poll():
        ids = [e["id"] for e in w.hub.log.all()]
        assert ids[:len(seen)] == seen
        seen = ids
        w.restart()
    assert [e["seq"] for e in w.hub.log.all()] == [1, 2, 3, 4, 5]
    assert w.data() == [tool("snapshot", True), {"step": "implement-1", "kind": "check", "exit_code": 2},
                        tool("finish", True), {"scope": "step", "state": "unknown", "step": "implement-1", "elapsed_ms": 1500}]
    assert (w.x.at["rejected"], w.x.at["ignored"]) == (1, 1)


def test_an_unfinished_line_waits_and_an_endless_one_is_dropped_once(w):
    w.row()
    w.write(line(), line()[:20])
    w.open()
    w.drain()
    at = w.x.at["off"]
    assert at == len(line()) and w.x.poll() == 0 and w.x.at["rejected"] == 0
    w.write(line()[20:], b"x" * 70_000)
    w.drain()
    assert len(w.data()) == 2 and w.x.at["skip"] is True and w.x.at["rejected"] == 1
    w.restart()
    w.write(b"y" * 600_000)
    w.drain()
    w.restart()
    assert w.x.at["skip"] is True and w.x.at["off"] == w.log.stat().st_size
    w.write(b"z\n", line("finish"))
    w.drain()
    assert w.data()[2:] == [tool("finish", True)] and w.x.at["rejected"] == 1 and w.x.at["skip"] is False


def test_one_poll_is_bounded_and_saved(w, monkeypatch):
    monkeypatch.setattr(gate_source, "LINES", 5)
    w.write(BAD * 12)
    w.open()
    assert w.x.poll() == 5
    w.restart()
    assert w.x.at["rejected"] == 5 and [w.x.poll() for _ in range(3)] == [5, 2, 0]


# ---------------------------------------------------------------- đúng tệp nguồn

def replace(w):
    (new := w.src / "new").write_bytes(w.log.read_bytes())      # y hệt từng byte, khác inode
    new.chmod(0o600)
    os.replace(new, w.log)


def rotate(w):
    os.rename(w.log, w.src / "old")
    w.write(line())


def missing(w):
    os.rename(w.log, w.src / "old")


def symlink(w):
    missing(w)
    w.log.symlink_to(w.src / "old")


def truncate(w):
    os.truncate(w.log, w.log.stat().st_size - 1)


def regrow(w):
    size = w.log.stat().st_size
    os.truncate(w.log, 0)
    w.write(b"#" * size + b"\n")


def writable(w):
    w.log.chmod(0o620)


@pytest.mark.parametrize("live", [True, False], ids=["running", "restart"])
@pytest.mark.parametrize("change, code", [
    (replace, "source_replaced"), (rotate, "source_replaced"), (missing, "source_missing"), (symlink, "source_unusable"),
    (truncate, "source_truncated"), (regrow, "source_changed"), (writable, "source_unusable")])
def test_another_source_file_stops_the_exporter(w, change, code, live):
    w.row()
    w.write(line(), line("finish"))
    w.open()
    w.drain()
    before = w.hub.log.cursor()
    if not live:
        w.close()
    change(w)
    with pytest.raises(SourceStopped) as e:
        w.x.poll() if live else w.open()
    assert e.value.code == code and w.hub.log.cursor() == before
    assert w.hub.detail(R1)["workspace"] == "w"                 # lịch sử cũ vẫn đọc được
    if live:
        w.write(line())
        with pytest.raises(SourceStopped):
            w.x.poll()
        assert w.hub.log.cursor() == before


def test_an_edit_early_in_the_consumed_part_is_found_at_restart(w):
    w.row()
    w.write(*[line()] * 60)                                     # quá 4 KiB cuối mà mỗi lượt so
    w.open()
    w.drain()
    w.close()
    with open(w.log, "r+b") as f:
        f.seek(6)
        f.write(b"2")
    with pytest.raises(SourceStopped) as e:
        w.open()
    assert e.value.code == "source_changed"


def test_an_oversized_source_stops(w, monkeypatch):
    w.write(BAD * 3)
    w.open()
    monkeypatch.setattr(schema, "SOURCE_MAX", 10)
    with pytest.raises(SourceStopped) as e:
        w.x.poll()
    assert e.value.code == "source_too_large"


# ---------------------------------------------------------------- ghi hỏng

class Broken:
    """Tệp thô của sổ: ghi `n` byte rồi trả số đó (ghi thiếu) hay ném lỗi."""

    def __init__(self, f, n, fail):
        self.f, self.n, self.fail = f, n, fail

    def write(self, b):
        self.f.write(b[:self.n])
        if self.fail:
            raise OSError("disk")
        return self.n

    def fileno(self):
        return self.f.fileno()

    def close(self):
        self.f.close()


def boom(*a, **k):
    raise OSError("disk")


@pytest.mark.parametrize("second", [line("check", exit=3), BAD], ids=["event", "mark"])
@pytest.mark.parametrize("kind", ["short", "error", "nothing", "fsync"])
def test_a_failed_write_closes_the_log_until_it_is_reopened(w, monkeypatch, kind, second):
    w.row()
    w.write(line())
    w.open()
    w.drain()
    first = [e["id"] for e in w.hub.log.all()]
    w.write(second)
    with monkeypatch.context() as m:
        if kind == "fsync":
            m.setattr(store.os, "fsync", boom)
        else:
            w.hub.log._file = Broken(w.hub.log._file, 0 if kind == "nothing" else 9, kind != "short")
        with pytest.raises(OSError):
            w.x.poll()
    size = w.file.stat().st_size
    w.write(line("finish"))
    with pytest.raises(SourceStopped):
        w.x.poll()
    with pytest.raises(store.Corrupt):
        w.hub.log.mark(w.hub.log.source)
    with pytest.raises(store.Corrupt):
        w.hub.publish({"run_id": R1, "type": "tool", "ts": "2027-01-02T05:00:00Z", "data": tool("finish", True)},
                      src=w.hub.log.source, ws="w")
    w.close()
    assert w.file.stat().st_size == size                        # đóng không ghi nốt gì
    w.open()
    w.drain()
    event = second != BAD
    assert w.data() == [tool("snapshot", True), *([{"step": "implement-1", "kind": "check", "exit_code": 3}] if event else []),
                        tool("finish", True)]
    ids = [e["id"] for e in w.hub.log.all()]
    assert ids[:2] == first and len(set(ids)) == len(ids) == 3 + event and w.x.at["rejected"] == (not event)


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_failed_compaction_loses_and_repeats_nothing(w, monkeypatch, when):
    w.row()
    w.write(line(), line())
    w.open(keep=2)
    w.drain()                                                   # 3 sự kiện: chưa dọn
    w.write(line("finish"))
    real = os.fsync
    with monkeypatch.context() as m:
        if when == "before":
            m.setattr(store.os, "replace", boom)
        else:                                                   # tên đã đổi, fsync thư mục hỏng
            m.setattr(store.os, "fsync", lambda fd: boom() if os.path.isdir(f"/proc/self/fd/{fd}") else real(fd))
        with pytest.raises(OSError):
            w.x.poll()
    w.write(line("check", exit=1))
    with pytest.raises(SourceStopped):
        w.x.poll()
    w.restart(keep=2)
    w.drain()
    assert w.hub.log.cursor().endswith(".5") and w.data()[-2:] == [
        tool("finish", True), {"step": "implement-1", "kind": "check", "exit_code": 1}]


# ---------------------------------------------------------------- sổ Live

def test_one_writer_a_torn_tail_and_nothing_else(w):
    w.row()
    w.write(line(), BAD)
    w.open()
    w.drain()
    with pytest.raises(store.Corrupt):
        store.Log(w.file, gate=True)
    at, events = w.x.at, w.hub.log.all()
    w.close()
    whole = w.file.read_bytes()
    w.file.write_bytes(whole + b'{"v":1,"mark":{"dev"')
    w.open()
    assert w.x.at == at and w.hub.log.all() == events
    w.close()
    lines = whole.splitlines(keepends=True)
    for broken in (lines[0] + b"x\n" + b"".join(lines[1:]), lines[0] + lines[-1] + b"".join(lines[1:-1]),
                   whole.replace(b'"ws":"w"', b'"ws":"v"', 1), whole.replace(b'"rejected":1', b'"rejected":-1'),
                   whole.replace(b'"mark":', b'"why":"x","mark":')):
        assert broken != whole
        w.file.write_bytes(broken)
        with pytest.raises(store.Corrupt):
            store.Log(w.file, gate=True)
    w.live.chmod(0o755)
    w.file.write_bytes(whole)
    with pytest.raises(store.Corrupt):
        store.Log(w.file, gate=True)


def test_marks_alone_are_compacted_and_keep_the_position(w, monkeypatch):
    monkeypatch.setattr(gate_source, "LINES", 1)
    w.write(BAD * 10)
    w.open(keep=3)
    w.drain()
    assert len(w.file.read_bytes().splitlines()) <= 4
    w.restart(keep=3)
    assert w.x.at["rejected"] == 10 and w.x.at["off"] == w.log.stat().st_size


def test_compaction_keeps_cursor_counters_and_workspace(w):
    w.row()
    w.write(BAD, *[line()] * 9)
    w.open(keep=2)
    w.drain()
    w.close()
    (w.book / f"{R1}.json").unlink()                            # dòng sổ run mất: chỗ của run vẫn giữ
    w.open(keep=2)
    assert (w.x.at["off"], w.x.at["rejected"]) == (w.log.stat().st_size, 1) and w.hub.log.base > 0
    assert (w.hub.detail(R1)["workspace"], w.hub.detail(R1)["state"]) == ("w", "unknown")


# ---------------------------------------------------------------- run và workspace

def test_duplicates_are_two_records_and_interleaved_runs_keep_their_own_order(w):
    w.row()
    w.row(R2, "v")
    w.write(line(), line(), line(run=R2), line("finish"), line("finish", run=R2))
    w.open()
    w.drain()
    assert w.data(R1) == [tool("snapshot", True)] * 2 + [tool("finish", True)]
    for run, n, ws in ((R1, 4, "w"), (R2, 3, "v")):
        assert [e["run_seq"] for e in w.hub.log.all() if e["run_id"] == run] == list(range(1, n + 1))
        assert w.hub.detail(run)["workspace"] == ws


def test_a_run_needs_a_host_row_in_an_allowed_workspace(w):
    w.row(R1, "elsewhere")
    w.row(R2, host=False)
    w.book.joinpath(f"{R3}.json").write_text('{"run_id": 5, "mode": ["host"]}')
    w.write(line(), line(run=R2), line(run=R3), line(run="wf-20270102-050300-0a1e"))
    w.open()
    w.drain()
    assert w.hub.runs == {} and w.hub.log.all() == [] and w.x.at["rejected"] == 4
    assert "elsewhere" not in w.public() + w.file.read_text()


def test_the_first_workspace_of_a_run_wins(w):
    w.row()
    w.write(line())
    w.open()
    w.drain()
    w.row(R1, "v")
    w.write(line("finish"))
    w.drain()
    assert w.data() == [tool("snapshot", True)] and w.x.at["rejected"] == 1
    w.restart()
    assert w.hub.detail(R1)["workspace"] == "w"
    w.close()
    with pytest.raises(schema.Invalid):                         # danh sách cho phép hẹp lại: không mở
        w.open(workspaces=("v",))


def test_a_run_is_running_only_while_the_book_says_so(w):
    w.row()
    w.write(line())
    w.open()
    w.drain()
    assert w.hub.detail(R1)["state"] == "running"
    runs.book_update(w.book, R1, finalized_at=time.time())
    w.drain()
    assert w.hub.detail(R1)["state"] == "unknown"
    n = len(w.hub.log.all())
    w.restart()
    w.drain()
    assert w.hub.detail(R1)["state"] == "unknown" and len(w.hub.log.all()) == n


def test_a_run_that_ended_while_the_exporter_was_down_is_not_shown_running(w):
    w.row()
    w.write(line())
    w.open()
    w.drain()
    w.close()
    runs.book_update(w.book, R1, finalized_at=time.time())
    w.open()
    assert w.hub.detail(R1)["state"] == "unknown"


# ---------------------------------------------------------------- DEMO và chữ tự do

DEMO = ('{"v":1,"epoch":"0123abcd","base":0,"runs":{}}\n'
        '{"v":1,"id":"0123abcd.1","seq":1,"run_seq":1,"run_id":"demo-a","type":"message",'
        '"ts":"2027-01-02T05:00:00+00:00","data":{"role":"executor","text":"Xin chào"}}\n').encode()
DEMO_NEXT = (b'{"v":1,"id":"0123abcd.2","seq":2,"run_seq":2,"run_id":"demo-a","type":"status",'
             b'"ts":"2027-01-02T05:00:00+00:00","data":{"scope":"run","state":"running"}}\n')


def test_demo_files_keep_their_format_and_are_not_rewritten(w):
    w.file.write_bytes(DEMO)
    inode = w.file.stat().st_ino
    log = store.Log(w.file)
    assert w.file.read_bytes() == DEMO
    log.append(schema.event({"run_id": "demo-a", "type": "status", "ts": "2027-01-02T05:00:00Z",
                             "data": {"scope": "run", "state": "running"}}))
    log.close()
    assert w.file.read_bytes() == DEMO + DEMO_NEXT and w.file.stat().st_ino == inode
    store.Log(w.file).close()
    assert w.file.read_bytes() == DEMO + DEMO_NEXT
    with pytest.raises(store.Corrupt):
        store.Log(w.file, gate=True)


def test_gate_logs_and_gate_mode_belong_together(w):
    w.open()
    w.close()
    with pytest.raises(store.Corrupt):
        store.Log(w.file)
    for gate, mode in ((True, "demo"), (True, "adapter"), (False, "gate")):
        log = store.Log(w.live / f"{gate}.jsonl", gate=gate)
        with pytest.raises(ValueError):
            server.Hub(log, mode=mode, workspaces=["w"])
        log.close()


def test_free_text_is_refused_on_every_path_outside_demo(w):
    w.file.write_bytes(DEMO)
    log = store.Log(w.file)
    with pytest.raises(ValueError):                             # sổ cũ có chữ: không đọc ngoài DEMO
        server.Hub(log, mode="adapter", workspaces=["w"])
    log.close()
    log = store.Log(w.live / "new.jsonl")
    hub = server.Hub(log, mode="adapter", workspaces=["w"])
    run = {"run_id": R1, "workspace": "w", "state": "running", "steps": []}
    hub.add(run)
    for bad in ({**run, "title": PROSE}, {**run, "needs_you": {"reason": "question", "text": PROSE}}):
        with pytest.raises(schema.Invalid):
            hub.add(bad)
    ts = "2027-01-02T05:00:00Z"
    for kind, data in (("message", {"role": "executor", "text": PROSE}), ("progress", {"done": 1, "total": 2, "label": PROSE}),
                       ("error", {"code": "x", "text": PROSE})):
        assert hub.publish({"run_id": R1, "type": kind, "ts": ts, "data": data}) is None
    assert hub.rejected == 3 and log.all() == []
    log.close()


@pytest.mark.parametrize("kind, data", [
    ("message", {"role": "executor", "text": PROSE}), ("tool", {"name": WORD, "phase": "finished"}),
    ("tool", {"step": WORD, "name": "gate.finish", "phase": "finished"}), ("error", {"code": "zebra"}),
    ("status", {"scope": "run", "state": "completed"}), ("result", {"kind": "check", "exit_code": 1, "seconds": 2})])
def test_a_gate_log_holding_anything_else_does_not_open(w, kind, data):
    """Các dòng này đúng khuôn chung của dashboard; chỉ danh sách riêng của sổ cổng mới từ chối."""
    w.row()
    w.write(line())
    w.open()
    w.drain()
    log = w.hub.log
    last = json.loads(w.file.read_bytes().splitlines()[-1])
    raw = {"run_id": R1, "type": kind, "ts": last["ts"], "data": data}
    assert schema.event(raw)["data"] == data
    assert w.hub.publish(raw, src=log.source, ws="w") is None
    extra = {**last, "id": f"{log.epoch}.{last['seq'] + 1}", "seq": last["seq"] + 1, "run_seq": last["run_seq"] + 1, **raw}
    w.close()
    with open(w.file, "ab") as f:
        f.write(json.dumps(extra).encode() + b"\n")
    with pytest.raises(store.Corrupt):
        store.Log(w.file, gate=True)
