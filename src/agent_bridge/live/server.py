"""Backend chỉ đọc: `Hub` (trạng thái hiện tại dựng từ sổ sự kiện) và HTTP + SSE trên 127.0.0.1.

    python -m agent_bridge.live --demo [--port 8765] [--state DIR]

Không có đường ghi nào: chỉ GET. Quyền mặc định là từ chối hết (`deny`); chỉ `--demo` mở, chỉ cho loopback. Chưa có chế
độ nối cầu nối thật, vì chưa có xác thực chủ sở hữu nào được kiểm chứng (docs/live.md)."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import adapter, schema, store

LIMIT_MAX = 100
_RUN_PATH = re.compile(r"/api/v1/runs/([A-Za-z0-9][A-Za-z0-9._-]{0,79})(/events)?")
_STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
           "/app.css": ("app.css", "text/css")}
_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Hub:
    def __init__(self, log: store.Log, *, mode: str, workspaces: list[str]):
        if (mode == "gate") != log.gate:
            raise ValueError("gate mode and a gate event log go together")
        if mode != "demo" and any(schema.PROSE & e["data"].keys() for e in log.all()):
            raise ValueError("this event log holds free text, which only demo mode may show")
        self.log, self.mode, self.workspaces = log, mode, [schema.ident(w) for w in workspaces]
        self.runs: dict[str, dict] = {}
        self.rejected = 0
        self.observed_at = now_iso()                 # lần cuối nguồn cho biết nó còn sống
        self._lock = threading.RLock()

    def add(self, raw: dict) -> dict:
        run = schema.run(raw)
        if run["workspace"] not in self.workspaces:
            raise schema.Invalid("unknown workspace")
        if self.mode != "demo" and schema.PROSE & (run.keys() | run.get("needs_you", {}).keys()):
            raise schema.Invalid("free text outside demo mode")
        with self._lock:
            self.runs[run["run_id"]] = run
        return run

    def publish(self, raw: dict, **private) -> dict | None:
        """Một sự kiện từ nguồn. Ngoài khuôn hay cho run không có trong danh mục: bỏ, đếm, không lưu. Chữ tự do chỉ qua được
        ở chế độ DEMO. `private`: `src` và `ws` của sổ cổng (`store.Log.append`)."""
        with self._lock:
            try:
                e = (schema.gate_event if self.log.gate else schema.event)(raw)
                if e["run_id"] not in self.runs:
                    raise schema.Invalid("unknown run")
                if self.mode != "demo" and schema.PROSE & e["data"].keys():
                    raise schema.Invalid("free text outside demo mode")
            except schema.Invalid:
                self.rejected += 1
                return None
            out = self.log.append(e, **private)
            self._apply(out)
            self.observed_at = now_iso()
            return out

    def ingest(self, record: dict, ts: str) -> None:
        """Bản ghi run mới đọc từ nguồn: phát phần khác so với lần trước rồi lấy bản mới làm chuẩn."""
        with self._lock:
            try:
                new = schema.run(record)
                old = self.runs.get(new["run_id"])
                self.add(new)
            except schema.Invalid:
                self.rejected += 1
                return
            for e in adapter.changes(old, new, ts):
                self.publish(e)
            self.runs[new["run_id"]] = new
            self.observed_at = now_iso()

    def replay(self) -> None:
        with self._lock:
            for e in self.log.all():
                if e["run_id"] in self.runs:
                    self._apply(e)

    def _apply(self, e: dict) -> None:
        run = {**self.runs[e["run_id"]]}
        run["steps"] = [{**s} for s in run["steps"]]
        d, kind, ts = e["data"], e["type"], e["ts"]
        step = next((s for s in run["steps"] if s["id"] == d.get("step")), None)
        run["updated_at"] = ts
        if kind == "status" and d["scope"] == "run":
            run["state"] = d["state"]
            if d["state"] != "queued":
                run.pop("queue_position", None)
            if d["state"] == "running":
                run.setdefault("started_at", ts)
            elif d["state"] in ("completed", "failed", "cancelled"):
                run.setdefault("finished_at", ts)
        elif kind == "status":
            if step is None and len(run["steps"]) < 40:
                step = {"id": d["step"], "role": adapter.role_of(d["step"]), "state": d["state"]}
                run["steps"].append(step)
            if step is not None:
                step.update({k: d[k] for k in ("state", "attempt", "elapsed_ms") if k in d})
                if d["state"] == "running":
                    step.setdefault("started_at", ts)
        elif kind == "result" and d["kind"] == "verdict" and step is not None and "verdict" in d:
            step["verdict"] = d["verdict"]
        elif kind == "result" and "outcome" in d:
            run["outcome"] = d["outcome"]
        elif kind == "needs_you":
            if d["reason"] == "cleared":
                run.pop("needs_you", None)
            else:
                run["needs_you"] = dict(d)
        self.runs[run["run_id"]] = run

    def detail(self, run_id: str) -> dict | None:
        with self._lock:
            return self.runs.get(run_id)

    def snapshot(self, *, workspace: str = "", state: str = "", q: str = "", archived: str = "no",
                 offset: int = 0, limit: int = 50) -> dict:
        limit, offset, q = max(1, min(limit, LIMIT_MAX)), max(0, offset), q[:80].casefold()
        with self._lock:
            every = list(self.runs.values())
            cursor = self.log.cursor()

        def wanted(r):
            return ((archived == "all" or bool(r.get("archived")) is (archived == "only"))
                    and (not workspace or r["workspace"] == workspace) and (not state or r["state"] == state)
                    and (not q or q in f"{r['run_id']} {r.get('title', '')} {r['workspace']}".casefold()))

        rows = sorted((r for r in every if wanted(r)),
                      key=lambda r: (r.get("updated_at") or r.get("submitted_at") or "", r["run_id"]), reverse=True)
        # đang chạy trước, rồi hàng đợi theo thứ tự, rồi phần còn lại; trong mỗi nhóm giữ thứ tự mới nhất trước
        rows.sort(key=lambda r: ({"running": 0, "queued": 1}.get(r["state"], 2),
                                 r.get("queue_position", 10**12) if r["state"] == "queued" else 0))
        live = [r for r in every if not r.get("archived")]
        return {
            "schema": schema.SCHEMA, "mode": self.mode, "generated_at": now_iso(), "observed_at": self.observed_at,
            "cursor": cursor, "rejected": self.rejected,
            "workspaces": [{"id": w, **{k: sum(r["workspace"] == w and r["state"] == k for r in live)
                                        for k in ("running", "queued")},
                            "needs_you": sum(r["workspace"] == w and "needs_you" in r for r in live)}
                           for w in self.workspaces],
            "needs_you": [{"run_id": r["run_id"], "workspace": r["workspace"], "title": r.get("title", ""),
                           **r["needs_you"]} for r in live if "needs_you" in r][:LIMIT_MAX],
            "runs": rows[offset:offset + limit], "total": len(rows), "offset": offset, "limit": limit,
        }


# ---------------------------------------------------------------- HTTP

def deny(handler) -> bool:
    return False


def loopback_demo(handler) -> bool:
    """Chỉ cho dữ liệu DEMO: mọi tiến trình và người dùng trên máy đều đọc được cổng loopback."""
    return handler.client_address[0] == "127.0.0.1"


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version, timeout = "ab-live", "", 15

    def log_message(self, *args):
        pass

    def _send(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        for k, v in {**_HEADERS, "Content-Type": f"{kind}; charset=utf-8", "Content-Length": str(len(body))}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, value: object, status: int = 200) -> None:
        self._send(status, json.dumps(value, ensure_ascii=False).encode(), "application/json")

    def _refuse(self, status: int) -> None:
        self._json({"error": status}, status)

    def do_POST(self):
        self._refuse(405)

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = do_POST

    def do_GET(self):
        port = self.server.server_address[1]
        host = self.headers.get("Host", "")
        # Host đúng loopback (chống DNS rebinding); dữ liệu thì thêm: chỉ từ chính trang này
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}") or not self.server.authorize(self):
            return self._refuse(403)
        try:
            url = urlsplit(self.path)                       # "http://[" làm nó ném ValueError
        except ValueError:
            return self._refuse(400)
        if url.path.startswith("/api/") and (self.headers.get("Origin") not in (None, f"http://{host}")
                                             or self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none")):
            return self._refuse(403)
        if url.path in _STATIC:
            name, kind = _STATIC[url.path]
            return self._send(200, (Path(__file__).parent / "static" / name).read_bytes(), kind)
        query = {k: v[0] for k, v in parse_qs(url.query[:2000]).items()}
        hub = self.server.hub
        try:
            if url.path == "/api/v1/snapshot":
                picks = {k: query[k] for k in ("workspace", "state", "q", "archived") if k in query}
                numbers = {k: int(query[k]) for k in ("offset", "limit") if k in query}
                return self._json({**hub.snapshot(**picks, **numbers), "heartbeat": self.server.heartbeat})
            if url.path == "/api/v1/stream":
                return self._stream(self.headers.get("Last-Event-ID") or query.get("cursor") or hub.log.cursor())
            if (m := _RUN_PATH.fullmatch(url.path)) and (run := hub.detail(m[1])) is not None:
                if not m[2]:
                    return self._json(run)
                before = int(query["before"]) if "before" in query else None
                events, older = hub.log.history(m[1], before, max(1, min(int(query.get("limit", 50)), LIMIT_MAX)))
                return self._json({"events": events, "older": older})
        except ValueError:
            return self._refuse(400)
        return self._refuse(404)

    def _frame(self, kind: str, data: object, event_id: str | None = None) -> None:
        head = f"id: {event_id}\n" if event_id else ""
        self.wfile.write(f"{head}event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode())
        self.wfile.flush()

    def _stream(self, cursor: str) -> None:
        if not self.server.slots.acquire(blocking=False):
            return self._refuse(503)
        try:
            self.send_response(200)
            for k, v in {**_HEADERS, "Content-Type": "text/event-stream; charset=utf-8",
                         "X-Accel-Buffering": "no"}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b"retry: 2000\n\n")
            hub, log, beat = self.server.hub, self.server.hub.log, self.server.heartbeat
            if reason := log.resync(cursor):
                return self._frame("resync", {"reason": reason})
            seq, due = int(cursor.split(".")[1]), 0.0
            while not self.server.stopping.is_set():
                if time.monotonic() >= due:
                    self._frame("heartbeat", {"ts": now_iso(), "observed_at": hub.observed_at})
                    due = time.monotonic() + beat
                batch = log.since(seq)
                if batch is None:                   # client đọc chậm hơn phần lịch sử còn giữ
                    return self._frame("resync", {"reason": "expired"})
                for e in batch:
                    self._frame("bridge", e, e["id"])
                    seq = e["seq"]
                if not batch:
                    with log.changed:
                        if not log.since(seq) and not self.server.stopping.is_set():
                            log.changed.wait(max(0.0, due - time.monotonic()))
        except OSError:                             # client đã đi (hay đọc quá chậm: hạn `timeout`)
            pass
        finally:
            self.server.slots.release()


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, hub: Hub, port: int, authorize, heartbeat: float, max_streams: int):
        super().__init__(("127.0.0.1", port), Handler)          # không có tuỳ chọn địa chỉ: không bao giờ công khai
        self.hub, self.authorize, self.heartbeat = hub, authorize, heartbeat
        self.slots = threading.BoundedSemaphore(max_streams)
        self.stopping = threading.Event()

    def handle_error(self, request, client_address):             # chỉ tên lớp lỗi: traceback có thể mang dữ liệu
        print(f"request failed: {type(sys.exc_info()[1]).__name__}", file=sys.stderr)

    def close(self) -> None:
        self.stopping.set()
        with self.hub.log.changed:
            self.hub.log.changed.notify_all()
        self.shutdown()
        self.server_close()


def make_server(hub: Hub, *, port: int = 0, authorize=deny, heartbeat: float = 5.0, max_streams: int = 8) -> Server:
    return Server(hub, port, authorize, heartbeat, max_streams)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m agent_bridge.live", description="Read-only Agent Bridge dashboard")
    ap.add_argument("--demo", action="store_true", help="fixture data only, served on 127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--state", type=Path, help="directory for the demo event log (default: a new temporary one)")
    ap.add_argument("--tick", type=float, default=3.0, help="seconds between demo events, 0 to stop them")
    args = ap.parse_args(argv)
    if not args.demo:
        print("Live mode is disabled: no verified owner authentication exists yet (docs/live.md). Use --demo.",
              file=sys.stderr)
        return 2
    from . import demo
    state = args.state or Path(tempfile.mkdtemp(prefix="ab-live-demo-"))
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state.stat().st_uid != os.getuid():
        print(f"{state} belongs to another user", file=sys.stderr)
        return 2
    hub = demo.build(store.Log(state / "events.jsonl"))
    srv = make_server(hub, port=args.port, authorize=loopback_demo)
    if args.tick > 0:
        def run():
            ticks = demo.ticker(hub)
            while not srv.stopping.wait(args.tick):
                next(ticks)
        threading.Thread(target=run, daemon=True).start()
    print(f"DEMO dashboard: http://127.0.0.1:{srv.server_address[1]}/  (events in {state})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.stopping.set()
        srv.server_close()
    return 0
