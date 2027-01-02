"""Sổ sự kiện bền của dashboard (JSONL, một người ghi) và trạng thái hiện tại dựng từ nó.

Mã sự kiện `<epoch>.<seq>`: seq liền nhau, sống qua khởi động lại; epoch đổi khi sổ được tạo mới. `run_seq` đếm trong
từng run. Dòng cuối dở (chết giữa lúc ghi) thì bỏ; sai ở bất kỳ chỗ nào khác thì `Corrupt`, không đoán.
Lịch sử có trần: giữ ít nhất `keep` sự kiện, dọn khi quá 1,5 lần; con trỏ cũ hơn phần còn giữ thì `expired`."""
from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import threading
from pathlib import Path

from . import schema

_CURSOR = re.compile(r"([0-9a-f]{8})\.([0-9]{1,12})")


class Corrupt(RuntimeError):
    pass


def _line(d: dict) -> bytes:
    return json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


class Log:
    def __init__(self, path: Path, keep: int = 2000):
        self.path, self.keep = Path(path), keep
        self.changed = threading.Condition()
        self._lock_fd = os.open(f"{self.path}.lock", os.O_WRONLY | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._load()
        except BlockingIOError:
            os.close(self._lock_fd)
            raise Corrupt("another process is writing this event log") from None
        except BaseException:
            os.close(self._lock_fd)
            raise

    def _load(self) -> None:
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            raw = b""
        self._events: list[dict] = []
        if not raw:
            self.epoch, self.base = secrets.token_hex(4), 0
            self._before: dict = {}                     # {run_id: run_seq} trước sự kiện còn giữ đầu tiên
            self._head: dict = {}
            self._rewrite()
            return
        whole = raw[:raw.rfind(b"\n") + 1]              # đuôi không có xuống dòng là lần ghi dở
        lines = whole.split(b"\n")[:-1]
        try:
            head = json.loads(lines[0])
            if not (head.keys() == {"v", "epoch", "base", "runs"} and head["v"] == schema.SCHEMA
                    and re.fullmatch(r"[0-9a-f]{8}", head["epoch"]) and type(head["base"]) is int):
                raise Corrupt("bad header")
            self.epoch, self.base = head["epoch"], head["base"]
            self._before = {schema.ident(k): schema.count(v) for k, v in head["runs"].items()}
            self._head = dict(self._before)
            for line in lines[1:]:
                e = json.loads(line)
                clean = schema.event({k: e[k] for k in ("run_id", "type", "ts", "data")})
                run_seq = self._head.get(clean["run_id"], 0)
                seq = self.base + len(self._events) + 1
                want = self._envelope(clean, seq, run_seq + 1)
                if e != want:
                    raise Corrupt(f"event {seq} does not read back")
                self._head[clean["run_id"]] = run_seq + 1
                self._events.append(e)
        except (ValueError, TypeError, KeyError, AttributeError, IndexError) as e:
            raise Corrupt(f"event log cannot be read ({type(e).__name__})") from None
        if len(whole) != len(raw):
            os.truncate(self.path, len(whole))
        self._file = open(self.path, "ab")

    def _envelope(self, e: dict, seq: int, run_seq: int) -> dict:
        return {"v": schema.SCHEMA, "id": f"{self.epoch}.{seq}", "seq": seq, "run_seq": run_seq, **e}

    def _rewrite(self) -> None:
        tmp = Path(f"{self.path}.new")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(_line({"v": schema.SCHEMA, "epoch": self.epoch, "base": self.base, "runs": self._before}))
            f.writelines(_line(e) for e in self._events)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        parent = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)                            # để lần đổi tên cũng sống qua mất điện
        finally:
            os.close(parent)
        if getattr(self, "_file", None):
            self._file.close()
        self._file = open(self.path, "ab")

    def append(self, e: dict) -> dict:
        """`e` là kết quả của `schema.event`."""
        with self.changed:
            run_seq = self._head.get(e["run_id"], 0)
            out = self._envelope(e, self.base + len(self._events) + 1, run_seq + 1)
            self._file.write(_line(out))
            self._file.flush()
            os.fsync(self._file.fileno())
            self._head[e["run_id"]] = run_seq + 1
            self._events.append(out)
            if len(self._events) > self.keep + self.keep // 2:
                for old in self._events[:-self.keep]:
                    self._before[old["run_id"]] = old["run_seq"]
                self.base = self._events[-self.keep - 1]["seq"]
                self._events = self._events[-self.keep:]
                self._rewrite()
            self.changed.notify_all()
            return out

    def cursor(self) -> str:
        with self.changed:
            return f"{self.epoch}.{self.base + len(self._events)}"

    def resync(self, cursor: str) -> str | None:
        """Vì sao không phát tiếp được từ `cursor`, hay None."""
        m = _CURSOR.fullmatch(cursor or "")
        if not m:
            return "invalid"
        with self.changed:
            if m[1] != self.epoch:
                return "epoch"
            if int(m[2]) < self.base:
                return "expired"
            return "ahead" if int(m[2]) > self.base + len(self._events) else None

    def since(self, seq: int, limit: int = 500) -> list[dict] | None:
        """Sự kiện sau `seq`; None khi phần đó đã bị dọn."""
        with self.changed:
            return None if seq < self.base else self._events[seq - self.base:seq - self.base + limit]

    def history(self, run_id: str, before: int | None = None, limit: int = 50) -> tuple[list[dict], bool]:
        """Tối đa `limit` sự kiện mới nhất của run có `run_seq` < `before`, và còn cũ hơn trong sổ hay không."""
        with self.changed:
            rows = [e for e in self._events if e["run_id"] == run_id and (before is None or e["run_seq"] < before)]
        return rows[-limit:], len(rows) > limit

    def all(self) -> list[dict]:
        with self.changed:
            return list(self._events)

    def close(self) -> None:
        self._file.close()
        os.close(self._lock_fd)
