"""AB-LIVE-1: dashboard chỉ đọc (agent_bridge.live). Không mạng ngoài, không CAO thật, không trạng thái Bridge."""
import http.client
import json
import socket
import threading
from pathlib import Path

import pytest

from agent_bridge.live import adapter, demo, schema, server, store

TS = "2027-01-02T05:00:00+00:00"


def status(run="r1", state="running", **more):
    return {"run_id": run, "type": "status", "ts": TS, "data": {"scope": "run", "state": state}, **more}


def message(text, run="r1"):
    return {"run_id": run, "type": "message", "ts": TS, "data": {"role": "executor", "text": text}}


# ---------------------------------------------------------------- schema

@pytest.mark.parametrize("bad", [
    {"run_id": "r1", "type": "shell", "ts": TS, "data": {}},                       # loại lạ
    {**status(), "env": {"A": "1"}},                                               # khoá lạ ở vỏ
    {"run_id": "r1", "type": "tool", "ts": TS, "data": {"name": "Bash", "phase": "started", "command": "ls"}},
    {"run_id": "r1", "type": "status", "ts": TS, "data": {"scope": "run", "state": "pending"}},   # trạng thái bước
    {"run_id": "../x", "type": "status", "ts": TS, "data": {"scope": "run", "state": "running"}},
    {**status(), "ts": "yesterday"},
    {"run_id": "r1", "type": "progress", "ts": TS, "data": {"done": True, "total": 3}},
    {"run_id": "r1", "type": "message", "ts": TS, "data": {"role": "executor", "text": 5}},
])
def test_anything_outside_the_schema_is_refused(bad):
    with pytest.raises(schema.Invalid):
        schema.event(bad)


def test_free_text_loses_secrets_links_paths_and_control_characters():
    raw = ("key sk-ant-" + "a" * 30 + " see https://evil.example/x?t=1 in /home/someone/.ssh/id_rsa \x1b[31mred\u202e "
           "<img src=x onerror=alert(1)>")
    out = schema.event(message(raw))["data"]["text"]
    for gone in ("sk-ant-", "evil.example", "/home/", "\x1b", "\u202e"):
        assert gone not in out
    assert "[link]" in out and "[path]" in out and "<img src=x onerror=alert(1)>" in out   # chữ thường, UI dùng textContent
    assert len(schema.event(message("x" * 9000))["data"]["text"]) <= 2000


@pytest.mark.parametrize("given", [TS, "2027-01-02T05:00:00Z", "2027-01-02T12:00:00.123456789+07:00",
                                   "2027-01-02T00:30:00-04:30"])
def test_timestamps_leave_in_one_utc_form(given):
    assert schema.event(status(ts=given))["ts"] == TS


@pytest.mark.parametrize("bad", [
    "2027-W01-1T05:00:00+00:00", "20270102T050000+0000", "2027-01-02X05:00:00+00:00", "2027-01-02 05:00:00+00:00",
    "2027-01-02T05:00+00:00", "2027-01-02T05:00:00", "2027-01-02T05:00:00+00:00:30", "2027-01-02T24:00:00+00:00",
    "2027-02-30T05:00:00+00:00", "0001-01-01T00:00:00+14:00", "\u0662\u0660\u0662\u0667-01-02T05:00:00Z",
])
def test_a_timestamp_the_browser_might_not_read_is_refused(bad):
    with pytest.raises(schema.Invalid):
        schema.event(status(ts=bad))


@pytest.mark.parametrize("submitted", [1e20, float("nan"), float("inf")])
def test_an_unusable_submit_time_is_left_out(submitted):
    assert "submitted_at" not in adapter.run_record(STATUS, {**BOOK, "submitted_at": submitted})


def test_a_run_record_keeps_only_its_own_fields():
    good = {"run_id": "r1", "workspace": "w", "state": "queued", "steps": [{"id": "propose", "role": "executor",
                                                                            "state": "pending"}]}
    assert schema.run(good)["steps"][0]["state"] == "pending"
    for bad in ({**good, "objective": "x"}, {**good, "state": "busy"},
                {**good, "steps": [{**good["steps"][0], "terminal_id": "ab"}]}):
        with pytest.raises(schema.Invalid):
            schema.run(bad)


# ---------------------------------------------------------------- durable log

def filled(path, n=3, **kw):
    log = store.Log(path, **kw)
    for i in range(n):
        log.append(schema.event(message(f"m{i}", run="r1" if i % 2 == 0 else "r2")))
    return log


def test_ids_survive_a_restart_and_order_is_kept_per_run(tmp_path):
    log = filled(tmp_path / "e.jsonl")
    first, cursor = [e["id"] for e in log.since(0)], log.cursor()
    log.close()
    log = store.Log(tmp_path / "e.jsonl")
    assert [e["id"] for e in log.since(0)] == first and log.cursor() == cursor
    log.append(schema.event(message("after")))
    assert [e["run_seq"] for e in log.since(0) if e["run_id"] == "r1"] == [1, 2, 3]
    assert [e["seq"] for e in log.since(0)] == [1, 2, 3, 4]


def test_resume_replays_only_newer_and_names_why_a_cursor_is_useless(tmp_path):
    log = filled(tmp_path / "e.jsonl", 20, keep=8)
    epoch, last = log.cursor().split(".")
    assert last == "20" and log.resync(f"{epoch}.19") is None and [e["seq"] for e in log.since(19)] == [20]
    assert log.resync(f"{epoch}.1") == "expired"
    assert log.resync(f"{epoch}.99") == "ahead"
    assert log.resync("deadbeef.3") == "epoch"
    for junk in ("", "x", f"{epoch}.-1", f"{epoch}.1.2", f"{epoch}.{'9' * 40}"):
        assert log.resync(junk) == "invalid"


def test_compaction_keeps_per_run_counters_across_restart(tmp_path):
    log = store.Log(tmp_path / "e.jsonl", keep=4)
    for _ in range(11):
        log.append(schema.event(status()))
    log.close()
    log = store.Log(tmp_path / "e.jsonl", keep=4)
    assert log.append(schema.event(status()))["run_seq"] == 12
    assert 4 <= len(log.since(log.base)) <= 6 and len((tmp_path / "e.jsonl").read_bytes().splitlines()) <= 8


def test_torn_last_line_is_dropped_but_anything_else_refuses_to_open(tmp_path):
    p = tmp_path / "e.jsonl"
    filled(p).close()
    whole = p.read_bytes()
    p.write_bytes(whole + b'{"v":1,"seq":4,"ru')
    log = store.Log(p)
    assert log.cursor().endswith(".3") and p.read_bytes() == whole
    log.close()
    lines = whole.splitlines(keepends=True)
    for broken in (lines[0] + b"not json\n" + b"".join(lines[2:]),                  # dòng giữa hỏng
                   lines[0] + b"".join(lines[2:]),                                  # mất một số thứ tự
                   whole.replace(b'"role":"executor"', b'"role":"executor","cmd":"rm"', 1),   # khoá lạ
                   b"{}\n" + b"".join(lines[1:])):
        p.write_bytes(broken)
        with pytest.raises(store.Corrupt):
            store.Log(p)


def test_only_one_writer(tmp_path):
    log = filled(tmp_path / "e.jsonl")
    with pytest.raises(store.Corrupt):
        store.Log(tmp_path / "e.jsonl")
    log.close()
    assert oct((tmp_path / "e.jsonl").stat().st_mode)[-3:] == "600"


# ---------------------------------------------------------------- hub và HTTP

def record(run_id="r1", state="queued", workspace="w", **more):
    return {"run_id": run_id, "workspace": workspace, "state": state,
            "steps": [{"id": "propose", "role": "executor", "state": "pending"}], **more}


@pytest.fixture
def hub(tmp_path):
    h = server.Hub(store.Log(tmp_path / "e.jsonl", keep=50), mode="demo", workspaces=["w", "v"])
    h.add(record())
    h.add(record("r2", "running", "v", title="Sửa đối soát"))
    h.add(record("r3", "completed", "w", archived=True))
    yield h
    h.log.close()


def test_events_for_unknown_runs_or_outside_the_schema_are_dropped_and_counted(hub):
    assert hub.publish(status("ghost")) is None and hub.publish({**status(), "env": {}}) is None
    assert hub.rejected == 2 and hub.log.since(0) == []


def test_queued_stays_queued_until_the_source_says_running(hub):
    hub.publish(message("đang chờ"))
    hub.publish({"run_id": "r1", "type": "tool", "ts": TS, "data": {"name": "Bash", "phase": "started"}})
    assert hub.detail("r1")["state"] == "queued"
    hub.publish(status(state="running"))
    hub.publish({"run_id": "r1", "type": "status", "ts": TS, "data": {"scope": "step", "step": "propose",
                                                                       "state": "running", "attempt": 1}})
    d = hub.detail("r1")
    assert d["state"] == "running" and d["steps"][0]["state"] == "running" and d["steps"][0]["attempt"] == 1


def test_needs_you_is_raised_and_cleared_by_events(hub):
    hub.publish({"run_id": "r2", "type": "needs_you", "ts": TS, "data": {"reason": "question", "text": "Chọn A hay B?"}})
    assert hub.snapshot()["needs_you"][0]["run_id"] == "r2"
    hub.publish({"run_id": "r2", "type": "needs_you", "ts": TS, "data": {"reason": "cleared"}})
    assert hub.snapshot()["needs_you"] == [] and "needs_you" not in hub.detail("r2")


def test_snapshot_filters_and_paginates_within_bounds(hub):
    ids = lambda **q: [r["run_id"] for r in hub.snapshot(**q)["runs"]]
    assert set(ids()) == {"r1", "r2"} and ids(archived="only") == ["r3"] and len(ids(archived="all")) == 3
    assert ids(workspace="v") == ["r2"] and ids(state="queued") == ["r1"] and ids(q="đối soát") == ["r2"]
    page = hub.snapshot(limit=1, offset=1)
    assert page["total"] == 2 and len(page["runs"]) == 1 and hub.snapshot(limit=10**9)["limit"] == 100
    w = {x["id"]: x for x in page["workspaces"]}
    assert w["v"] == {"id": "v", "running": 1, "queued": 0, "needs_you": 0} and w["w"]["queued"] == 1


def test_running_comes_first_then_the_queue_in_order_then_the_newest(hub):
    hub.add(record("q2", queue_position=2, updated_at="2027-01-02T09:00:00+00:00"))
    hub.add(record("q1", queue_position=1, updated_at="2027-01-02T08:00:00+00:00"))
    hub.add(record("old", "completed", updated_at="2027-01-02T01:00:00+00:00"))
    hub.add(record("new", "failed", updated_at="2027-01-02T07:00:00+00:00"))
    assert [r["run_id"] for r in hub.snapshot()["runs"]] == ["r2", "q1", "q2", "r1", "new", "old"]


@pytest.fixture
def web(hub):
    made = []

    def start(**kw):
        kw.setdefault("authorize", server.loopback_demo)
        s = server.make_server(hub, port=0, **kw)
        threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        made.append(s)
        return s.server_address[1]
    yield start
    for s in made:
        s.close()


def get(port, path, headers=None, method="GET"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request(method, path, headers=headers or {})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r, body


def test_access_is_denied_unless_a_policy_allows_it(web):
    port = web(authorize=server.deny)
    for path in ("/", "/api/v1/snapshot", "/api/v1/stream"):
        assert get(port, path)[0].status == 403


def test_only_same_origin_loopback_reads_are_served(web):
    port = web()
    r, body = get(port, "/api/v1/snapshot")
    assert r.status == 200 and json.loads(body)["schema"] == 1 and r.headers["Cache-Control"] == "no-store"
    assert "default-src 'none'" in r.headers["Content-Security-Policy"]
    assert get(port, "/", {"Host": "evil.example"})[0].status == 403                       # DNS rebinding
    assert get(port, "/api/v1/snapshot", {"Origin": "http://evil.example"})[0].status == 403
    assert get(port, "/api/v1/snapshot", {"Sec-Fetch-Site": "cross-site"})[0].status == 403
    for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
        assert get(port, "/api/v1/snapshot", method=method)[0].status == 405
    for path in ("/../store.py", "/static/../server.py", "/api/v1/runs/ghost", "/api/v1/runs/r1/events?before=x", "/nope"):
        assert get(port, path)[0].status in (400, 404)
    assert get(port, "/")[0].status == 200 and get(port, "/app.js")[0].status == 200


def test_a_malformed_absolute_url_is_answered_not_dropped(web):
    port = web()
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(f"GET http://[ HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode())
        assert b" 400 " in s.makefile("rb").readline()


def test_history_pages_backwards_per_run(web, hub):
    for i in range(5):
        hub.publish(message(f"m{i}"))
    port = web()
    page = json.loads(get(port, "/api/v1/runs/r1/events?limit=2")[1])
    assert [e["data"]["text"] for e in page["events"]] == ["m3", "m4"] and page["older"]
    page = json.loads(get(port, f"/api/v1/runs/r1/events?limit=5&before={page['events'][0]['run_seq']}")[1])
    assert [e["data"]["text"] for e in page["events"]] == ["m0", "m1", "m2"] and not page["older"]


class Stream:
    def __init__(self, port, path="/api/v1/stream", headers=None):
        self.c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.c.request("GET", path, headers=headers or {})
        self.r = self.c.getresponse()

    def frame(self):
        out = {}
        while True:
            line = self.r.fp.readline().decode().rstrip("\n")
            if not line:
                if "event" in out:
                    return out
                assert out or not self.r.isclosed()
                out = {}
                continue
            key, _, value = line.partition(": ")
            out[key] = value

    def next(self, kind):
        while (f := self.frame())["event"] != kind:
            pass
        return f

    def close(self):
        self.r.close()
        self.c.close()


def test_stream_resumes_after_disconnect_without_repeating(web, hub):
    port = web(heartbeat=0.05)
    cursor = hub.snapshot()["cursor"]
    hub.publish(message("một"))
    s = Stream(port, f"/api/v1/stream?cursor={cursor}")
    first = s.next("bridge")
    assert json.loads(first["data"])["data"]["text"] == "một" and s.next("heartbeat")
    s.close()
    hub.publish(message("hai"))
    # EventSource nối lại với URL cũ và Last-Event-ID mới: header thắng
    s = Stream(port, f"/api/v1/stream?cursor={cursor}", {"Last-Event-ID": first["id"]})
    assert json.loads(s.next("bridge")["data"])["data"]["text"] == "hai"
    hub.publish(message("ba"))
    assert json.loads(s.next("bridge")["data"])["data"]["text"] == "ba"
    s.close()


@pytest.mark.parametrize("cursor, reason", [("deadbeef.0", "epoch"), ("zzz", "invalid")])
def test_stream_says_resync_and_ends_on_a_useless_cursor(web, cursor, reason):
    s = Stream(web(heartbeat=0.05), f"/api/v1/stream?cursor={cursor}")
    assert json.loads(s.next("resync")["data"]) == {"reason": reason}
    assert s.r.fp.read() == b""
    s.close()


def test_stream_slots_are_bounded(web):
    port = web(heartbeat=0.05, max_streams=1)
    one = Stream(port)
    one.next("heartbeat")
    assert Stream(port).r.status == 503
    one.close()


# ---------------------------------------------------------------- adapter (khuôn lấy từ get_workflow_status, không gọi thật)

STATUS = {"run_id": "wf-1", "state": "running", "current_step": "review-1", "started_at": "2027-01-02T04:00:00Z",
          "finished_at": None, "result_ready": False, "steps": [
              {"step": "propose", "state": "completed", "attempts": 1},
              {"step": "review-proposal", "state": "completed", "attempts": 1, "verdict": "REQUEST_CHANGES"},
              {"step": "implement-1", "state": "failed", "attempts": 2,
               "error": "exit 1 in /home/u/secret.env ghp_" + "a" * 36},
              {"step": "review-1", "state": "running", "attempts": 1},
              {"step": "advice-1", "state": "rerun_authorized", "attempts": 0}]}
BOOK = {"workspace": "w", "submitted_at": 1798862000.5,
        "inputs": {"executor_model": "opus", "executor_effort": "high", "reviewer_model": "gpt-6-astra",
                   "objective": "NEVER", "check_cmd": "NEVER"}}


def test_bridge_status_becomes_a_run_record_without_free_input_text():
    r = adapter.run_record(STATUS, BOOK)
    assert r["state"] == "running" and r["workspace"] == "w" and "NEVER" not in json.dumps(r)
    by = {s["id"]: s for s in r["steps"]}
    assert (by["propose"]["role"], by["propose"]["model"], by["propose"]["effort"]) == ("executor", "opus", "high")
    assert by["review-1"]["role"] == "reviewer" and by["review-1"]["model"] == "gpt-6-astra"
    assert "effort" not in by["review-1"] and by["advice-1"]["state"] == "unknown"
    for odd in ("pending", "queued", None, "weird"):
        assert adapter.run_record({**STATUS, "state": odd}, BOOK)["state"] == "unknown"      # không đoán


def test_needs_you_comes_only_from_the_question_fields():
    q = {"needs_input": {"question": "Dùng cách nào? https://x.example", "asked_at_step": "implement-1", "note": "n"}}
    assert adapter.run_record({**STATUS, **q}, BOOK)["needs_you"] == {
        "reason": "question", "step": "implement-1"}                     # chỉ lý do và bước, không chép câu hỏi
    assert adapter.run_record({**STATUS, "host_note": "x"}, BOOK)["needs_you"]["reason"] == "not_closed"


# Giống bí mật nhưng không khớp mẫu che nào: chỉ danh sách cho phép mới chặn được
PROSE = ("correct horse battery staple", "Zebra-7741-kumquat", "psql -W hunter2 khach_hang_Minh")


def test_source_prose_never_reaches_the_dashboard(tmp_path):
    a, b, c = PROSE
    odd = {"step": b, "state": "failed", "attempts": 1, "error": a}          # mã bước cũng là chữ của nguồn
    status = {**STATUS, "host_note": a, "note": c, "steps": [{**s, "error": c} for s in STATUS["steps"]] + [odd],
              "needs_input": {"question": a, "asked_at_step": b, "note": c}, "policy_conflict": {"text": b}}
    book = {**BOOK, "inputs": {"executor_model": b, "executor_effort": b, "reviewer_model": b, "reviewer_effort": b,
                               "objective": a, "check_cmd": c}}
    hub = server.Hub(store.Log(tmp_path / "e.jsonl"), mode="adapter", workspaces=["w"])
    run = adapter.run_record(status, book, {"status": "escalated:needs_input", "reason": a, "summary": c})
    hub.ingest(run, TS)
    evidence = {"commands": [{"tool": b, "ts": TS, "summary": c, "args": a}],
                "check": {"repo": {"exit_code": 1, "output": a, "cmd": c}}}
    for e in adapter.evidence_events("wf-1", evidence, TS):
        hub.publish(e)
    only_conflict = adapter.run_record({**STATUS, "policy_conflict": {"text": a}}, book)
    out = json.dumps([run, only_conflict, hub.snapshot(), hub.log.all()], ensure_ascii=False)
    assert [p for p in PROSE if p in out] == []
    assert run["needs_you"] == {"reason": "question"} and only_conflict["needs_you"] == {"reason": "policy_conflict"}
    assert hub.rejected == 0 and {e["type"] for e in hub.log.all()} >= {"status", "error", "needs_you", "tool", "result"}
    hub.log.close()


def test_successive_snapshots_become_status_result_and_error_events(tmp_path):
    hub = server.Hub(store.Log(tmp_path / "e.jsonl"), mode="adapter", workspaces=["w"])
    first = adapter.run_record({**STATUS, "steps": STATUS["steps"][:1]}, BOOK)
    hub.ingest(first, TS)
    n = len(hub.log.since(0))
    hub.ingest(first, TS)
    assert len(hub.log.since(0)) == n                                     # không đổi thì không có sự kiện
    hub.ingest(adapter.run_record(STATUS, BOOK), TS)
    kinds = [(e["type"], e["data"].get("step"), e["data"].get("state") or e["data"].get("verdict"))
             for e in hub.log.since(n)]
    assert ("status", "review-1", "running") in kinds and ("result", "review-proposal", "REQUEST_CHANGES") in kinds
    error, = [e for e in hub.log.since(n) if e["type"] == "error"]
    assert error["data"] == {"step": "implement-1", "code": "step_failed"}
    assert hub.rejected == 0
    hub.log.close()


def test_evidence_gives_tool_names_and_check_exit_codes_only():
    evidence = {"commands": [{"tool": "Bash", "ts": "2027-01-02T04:00:01Z", "error": True, "summary": "cat .env"},
                             {"tool": "not a name!", "ts": TS, "summary": "x"}],
                "check": {"repo": {"exit_code": 123, "seconds": 114.9, "output": "SECRET OUTPUT", "timed_out": False}}}
    events = adapter.evidence_events("wf-1", evidence, TS)
    assert [e["type"] for e in events] == ["tool", "tool", "result"] and events[1]["data"]["name"] == "other"
    assert events[0]["data"] == {"name": "Bash", "phase": "finished", "ok": False}
    assert events[2]["data"] == {"kind": "check", "exit_code": 123, "seconds": 114.9}
    assert all(schema.event(e) for e in events) and "cat .env" not in json.dumps(events)


# ---------------------------------------------------------------- DEMO và CLI

def test_demo_data_is_valid_covers_every_state_and_survives_a_restart(tmp_path):
    def build():
        return demo.build(store.Log(tmp_path / "e.jsonl"))
    hub = build()
    snap = hub.snapshot(archived="all", limit=100)
    assert snap["mode"] == "demo" and hub.rejected == 0 and snap["needs_you"]
    assert {r["state"] for r in snap["runs"]} >= {"queued", "running", "completed", "failed"}
    assert any(r.get("archived") for r in snap["runs"])
    kinds = {e["type"] for e in hub.log.all()}
    assert kinds >= {"status", "progress", "message", "tool", "result", "error", "needs_you"}
    tick = demo.ticker(hub)
    for _ in range(40):
        next(tick)
    assert hub.rejected == 0
    n = len(hub.log.all())
    hub.log.close()
    again = build()
    assert len(again.log.all()) == n and again.rejected == 0               # không gieo lại
    again.log.close()


def test_without_demo_there_is_no_server(capsys):
    assert server.main([]) == 2
    assert "authentication" in capsys.readouterr().err


def test_ui_never_builds_markup_from_data():
    static = Path(server.__file__).parent / "static"
    js = (static / "app.js").read_text()
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert sink not in js
    html = (static / "index.html").read_text()
    assert "http://" not in html and "https://" not in html and "<script>" not in html and "DEMO" in html
