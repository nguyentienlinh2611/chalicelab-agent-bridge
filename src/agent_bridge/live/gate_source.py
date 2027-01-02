"""Nguồn thật đầu tiên của dashboard (AB-LIVE-2A): sổ việc của cổng (`hostexec.log_job`, một dòng JSON khi một việc KẾT THÚC)
→ sự kiện có kiểu. Chỉ đọc, ngoại tuyến. CHƯA NỐI VÀO ĐÂU: chỉ test gọi nó, và hai đường dẫn đều do người gọi đưa.

Một dòng nguồn sinh nhiều nhất một sự kiện. Từ dòng đó chỉ lấy giờ, việc, run, bước, mã thoát, số giây, và việc CÓ hay không có
`session_id`, `error_class`; không giá trị nào khác được chép. Dòng ngoài khuôn bị từ chối, chỉ để lại một số đếm.

Workspace lấy từ dòng sổ run (`runs.book_read`), cũng là dữ liệu không tin được: phải là run `host` và có trong danh sách cho phép
của `Hub`; workspace đầu tiên được nhận của một run là cố định.

Chỗ đã đọc (`schema.position`) nằm trong sổ Live, cùng lần ghi với sự kiện (`store.Log`), và gắn với đúng một tệp: dev, inode và băm
của mọi byte đã đọc. Tệp khác, ngắn đi hay phần đã đọc bị sửa thì dừng hẳn (`SourceStopped`), không đoán, không theo tệp mới.

Không bảo đảm: người làm chạy cùng uid nên thêm được dòng giả vào sổ cổng hay sửa sổ run, và không gì ở đây nhận ra điều đó. Chi
tiết và mô hình sập: docs/live.md."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
from pathlib import Path

from agent_bridge import runs

from . import adapter, schema
from .server import Hub, now_iso

JOBS = (*schema.GATE_JOBS, "scratch")
LINES, BATCH = 500, 256 << 10       # trần của một lượt đọc; BATCH phải lớn hơn LINE_MAX
LINE_MAX = 64 << 10
TAIL = 4096                         # byte cuối đã đọc, so lại mỗi lượt
_CORE = frozenset(("ts", "job", "run_id", "step", "exit", "seconds"))
_EXTRA = frozenset(("session_id", "claude_version", "terminal_id", "env", "settled", "settle_error", "sweep", "sweep_error",
                    "ended", "refused", "entry", "error_class", "scratch", "state", "free", "reason"))
_TS = schema.within(1_600_000_000, 4_100_000_000, (int, float))
_SECONDS = schema.within(0, 604_800, (int, float))
_JOB = schema.one_of(JOBS)


class SourceStopped(RuntimeError):
    """Nguồn không còn là tệp đã đọc, hay sổ Live không ghi được. `code` là một mã cố định, không mang đường dẫn."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _no_constant(_):
    raise ValueError("NaN and Infinity are not numbers here")


def parse(raw: bytes) -> dict:
    """Một dòng nguồn đúng khuôn, hay `schema.Invalid`. Chỉ trả phần được dùng."""
    try:
        d = json.loads(raw, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise schema.Invalid("not a gate log line") from None
    if not (isinstance(d, dict) and _CORE <= d.keys() <= _CORE | _EXTRA and isinstance(d["step"], str)):
        raise schema.Invalid("not a gate log line")
    try:
        step = schema.gate_step(d["step"])
    except schema.Invalid:
        step = None                 # bước do hộp đặt: lạ thì bỏ bước, việc vẫn là thật
    return {"ts": _TS(d["ts"]), "job": _JOB(d["job"]), "run_id": schema.gate_run(d["run_id"]), "step": step,
            "exit": None if d["exit"] is None else schema.gate_exit(d["exit"]), "seconds": _SECONDS(d["seconds"]),
            "session": "session_id" in d, "refused": "error_class" in d}


def event(d: dict) -> dict:
    """Sự kiện của một dòng đã qua `parse` (trừ `scratch`)."""
    job, where = d["job"], {"step": d["step"]} if d["step"] else {}
    ended = job == "claude" and d["session"] and not d["refused"]
    if ended and where:
        # đóng terminal là giết phiên, nên mã thoát không phân biệt được xong với quá hạn: cổng không biết bước ra sao
        kind, data = "status", {"scope": "step", "state": "unknown", "elapsed_ms": round(d["seconds"] * 1000)}
    elif job == "check" and d["exit"] is not None and not d["refused"]:
        kind, data = "result", {"kind": "check", "exit_code": d["exit"]}
    else:
        kind, data = "tool", {"name": f"gate.{job}", "phase": "finished",
                              **({} if ended else {"ok": d["exit"] == 0 and not d["refused"]})}
    return schema.gate_event({"run_id": d["run_id"], "type": kind, "ts": adapter._epoch(d["ts"]), "data": {**where, **data}})


class Exporter:
    def __init__(self, hub: Hub, log_path: Path, book: Path):
        """Dựng lại `hub` từ sổ Live trước, rồi mới kiểm nguồn: nguồn hỏng thì lịch sử đã có vẫn xem được."""
        self.hub, self.path, self.book = hub, Path(log_path), Path(book)
        self.stopped = ""
        self.at = hub.log.source
        self._sha, self._tail = hashlib.sha256(), b""
        for run_id, ws in hub.log.spaces.items():
            hub.add(self._record(run_id, ws, self._row(run_id)))
        hub.replay()
        hub.rejected = self.at["rejected"] if self.at else 0
        self._end_runs()
        if self.at:
            self._verify()

    # ---- nguồn

    def _open(self) -> int | None:
        """fd của tệp nguồn đúng là tệp đã đọc. None: chưa có tệp, và chưa từng đọc gì."""
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        except FileNotFoundError:
            if self.at is None:
                return None
            raise SourceStopped("source_missing") from None
        except OSError:
            raise SourceStopped("source_unusable") from None
        try:
            s = os.fstat(fd)
            if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o022:
                raise SourceStopped("source_unusable")
            if self.at is None:
                self.at = {"dev": s.st_dev, "ino": s.st_ino, "off": 0, "skip": False, "sha": self._sha.hexdigest(),
                           "rejected": 0, "ignored": 0}
            if (s.st_dev, s.st_ino) != (self.at["dev"], self.at["ino"]):
                raise SourceStopped("source_replaced")
            if s.st_size < self.at["off"]:
                raise SourceStopped("source_truncated")
            if s.st_size > schema.SOURCE_MAX:
                raise SourceStopped("source_too_large")
        except BaseException:
            os.close(fd)
            raise
        return fd

    def _verify(self) -> None:
        """Băm lại cả phần đã đọc (không quá SOURCE_MAX) một lần lúc mở."""
        fd = self._open()
        try:
            at = 0
            while at < self.at["off"]:
                piece = os.pread(fd, min(1 << 20, self.at["off"] - at), at)
                if not piece:
                    raise SourceStopped("source_truncated")
                self._read(piece)
                at += len(piece)
        finally:
            os.close(fd)
        if self._sha.hexdigest() != self.at["sha"]:
            raise SourceStopped("source_changed")

    def _read(self, piece: bytes) -> None:
        self._sha.update(piece)
        self._tail = (self._tail + piece)[-TAIL:]

    def _advance(self, piece: bytes, **change) -> None:
        self._read(piece)
        self.at = {**self.at, "off": self.at["off"] + len(piece), "sha": self._sha.hexdigest(), **change}

    # ---- run

    def _row(self, run_id: str) -> dict | None:
        """Dòng sổ của run `host`. Mã run đã qua khuôn là thứ duy nhất chọn tệp."""
        try:
            row = runs.book_read(self.book, run_id)
        except (TypeError, ValueError, KeyError, AttributeError, OverflowError):    # dòng sai dạng lồng nhau
            return None
        return row if row is not None and row.get("mode") == "host" else None

    def _workspace(self, run_id: str, row: dict | None) -> str | None:
        ws = next((x for x in self.hub.workspaces if row is not None and x == row["workspace"]), None)
        return ws if self.hub.log.spaces.get(run_id, ws) == ws else None

    def _record(self, run_id: str, ws: str, row: dict | None) -> dict:
        row = row if row is not None and row["workspace"] == ws else None
        out = {"run_id": run_id, "workspace": ws, "steps": [],
               "state": "running" if row is not None and runs.book_running(row, time.time()) else "unknown"}
        try:
            # `book_write` ghi cùng một giờ cho lúc nộp và lúc bắt đầu
            out["submitted_at"] = out["started_at"] = adapter._epoch(_TS(row["submitted_at"])) if row else None
        except schema.Invalid:
            pass
        return out

    def _status(self, run_id: str, state: str, ts: str) -> None:
        self._publish({"run_id": run_id, "type": "status", "ts": ts, "data": {"scope": "run", "state": state}},
                      self.hub.runs[run_id]["workspace"])

    def _publish(self, e: dict, ws: str) -> None:
        if self.hub.publish(e, src=self.at, ws=ws) is None:
            raise RuntimeError("an event built here did not pass the schema")

    def _end_runs(self) -> None:
        """Run đang ghi là chạy mà sổ run nói không còn: `unknown`. Đạt hay hỏng thì cổng không biết."""
        for run_id, run in list(self.hub.runs.items()):
            if run["state"] == "running" and self._record(run_id, run["workspace"], self._row(run_id))["state"] != "running":
                self._status(run_id, "unknown", now_iso())

    # ---- một lượt đọc

    def poll(self) -> int:
        """Đọc tiếp nhiều nhất LINES dòng hay BATCH byte; trả số dòng (hay mẩu của dòng quá dài) đã qua. Lỗi nào cũng dừng
        hẳn: gọi lại chỉ nhận `SourceStopped`."""
        if self.stopped:
            raise SourceStopped(self.stopped)
        try:
            return self._poll()
        except SourceStopped as e:
            self.stopped = e.code
            raise
        except BaseException:
            self.stopped = "failed"
            raise

    def _poll(self) -> int:
        self._end_runs()
        fd = self._open()
        done = 0
        if fd is not None:
            try:
                off = self.at["off"]
                if os.pread(fd, len(self._tail), off - len(self._tail)) != self._tail:
                    raise SourceStopped("source_changed")
                chunk = os.pread(fd, BATCH, off)
            finally:
                os.close(fd)
            done = self._consume(chunk)
        self.hub.rejected = self.at["rejected"] if self.at else 0
        self.hub.observed_at = now_iso()
        return done

    def _consume(self, chunk: bytes) -> int:
        pos = done = 0
        saved, rows = True, {}              # `rows`: mỗi run đọc sổ run một lần mỗi lượt
        while pos < len(chunk) and done < LINES:
            newline = chunk.find(b"\n", pos)
            end = newline + 1 if newline >= 0 else len(chunk)
            piece = chunk[pos:end]
            if self.at["skip"]:                                 # phần còn lại của một dòng quá dài, đã đếm rồi
                self._advance(piece, skip=newline < 0)
                saved = False
            elif len(piece) > LINE_MAX:
                self._advance(piece, skip=newline < 0, rejected=self.at["rejected"] + 1)
                saved = False
            elif newline < 0:                                   # dòng đang ghi dở: đợi
                break
            else:
                saved = self._line(piece, rows)
            pos, done = end, done + 1
        if not saved:
            self.hub.log.mark(self.at)
        return done

    def _line(self, raw: bytes, rows: dict) -> bool:
        """Qua một dòng. True khi nó sinh sự kiện, tức là chỗ đọc đã được ghi cùng sự kiện đó."""
        try:
            d = parse(raw)
            if d["job"] == "scratch":
                self._advance(raw, ignored=self.at["ignored"] + 1)
                return False
            run_id = d["run_id"]
            if run_id not in rows:
                rows[run_id] = self._row(run_id)
            ws = self._workspace(run_id, rows[run_id])
            if ws is None:
                raise schema.Invalid("no usable run book row")
            e = event(d)
        except schema.Invalid:
            self._advance(raw, rejected=self.at["rejected"] + 1)
            return False
        if run_id not in self.hub.runs:     # ghi trước khi qua dòng này: sập ở giữa thì dòng được đọc lại, run đã có
            self._status(run_id, self.hub.add(self._record(run_id, ws, rows[run_id]))["state"], e["ts"])
        self._advance(raw)
        self._publish(e, ws)
        return True
