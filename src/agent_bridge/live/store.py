"""Sổ sự kiện bền của dashboard (JSONL, một người ghi) và trạng thái hiện tại dựng từ nó.

Mã sự kiện `<epoch>.<seq>`: seq liền nhau, sống qua khởi động lại; epoch đổi khi sổ được tạo mới. `run_seq` đếm trong
từng run. Dòng cuối dở (chết giữa lúc ghi) thì bỏ; sai ở bất kỳ chỗ nào khác thì `Corrupt`, không đoán.
Lịch sử có trần: giữ ít nhất `keep` sự kiện, dọn khi quá 1,5 lần; con trỏ cũ hơn phần còn giữ thì `expired`.

Sổ của cổng (`gate=True`, AB-LIVE-2A) còn giữ chỗ đã đọc trong tệp nguồn, trong CÙNG tệp và cùng lần ghi:
- dòng sự kiện mang thêm `src` (chỗ đọc sau dòng nguồn đó) và `ws` (workspace của run, lần đầu là cố định);
- dòng `{"v", "mark"}` chỉ là chỗ đọc, cho những dòng nguồn không sinh sự kiện nào.
Ba thứ đó không bao giờ ra khỏi lớp này qua `since`, `history` hay `all`. Mở sổ của cổng là ghi lại cả tệp (fsync, đổi tên):
sau một lần fsync hỏng, dòng nhìn thấy được chưa chắc đã bền. Sổ DEMO giữ nguyên từng byte của định dạng cũ.

Ghi hỏng ở bất kỳ đâu thì sổ đóng đường ghi (`failed`) tới khi được mở lại."""
from __future__ import annotations

import contextlib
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
    def __init__(self, path: Path, keep: int = 2000, gate: bool = False):
        self.path, self.keep, self.gate = Path(path), keep, gate
        self.failed = False
        self.source: dict | None = None                 # chỗ đã đọc (`schema.position`), chỉ sổ của cổng
        self.spaces: dict[str, str] = {}                # {run_id: workspace}, chỉ sổ của cổng
        self._marks = 0
        if gate:
            home = os.stat(self.path.parent)
            if home.st_uid != os.getuid() or home.st_mode & 0o077:
                raise Corrupt("the directory of a gate event log must be private")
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
            private = {"kind", "src", "ws"} if self.gate else set()
            if not (head.keys() == {"v", "epoch", "base", "runs"} | private and head["v"] == schema.SCHEMA
                    and (not self.gate or head["kind"] == "gate")
                    and re.fullmatch(r"[0-9a-f]{8}", head["epoch"]) and type(head["base"]) is int):
                raise Corrupt("bad header")
            self.epoch, self.base = head["epoch"], head["base"]
            self._before = {schema.ident(k): schema.count(v) for k, v in head["runs"].items()}
            self._head = dict(self._before)
            if self.gate:
                self.spaces = {schema.gate_run(k): schema.ident(v) for k, v in head["ws"].items()}
                self.source = None if head["src"] is None else schema.position(head["src"])
            check = schema.gate_event if self.gate else schema.event
            for line in lines[1:]:
                e = json.loads(line)
                if self.gate and "mark" in e:
                    if e.keys() != {"v", "mark"} or e["v"] != schema.SCHEMA:
                        raise Corrupt("bad mark")
                    self.source = self._moved(e["mark"])
                    continue
                src, ws = (e.pop("src", None), e.pop("ws", None)) if self.gate else (None, None)
                clean = check({k: e[k] for k in ("run_id", "type", "ts", "data")})
                if src is not None:
                    self.source = self._moved(src)
                    self.spaces[clean["run_id"]] = self._space(clean["run_id"], ws)
                elif self.gate:                         # dòng đã qua một lần ghi lại: chỗ đọc và workspace ở đầu sổ
                    self._space(clean["run_id"], self.spaces[clean["run_id"]] if ws is None else None)
                run_seq = self._head.get(clean["run_id"], 0)
                seq = self.base + len(self._events) + 1
                want = self._envelope(clean, seq, run_seq + 1)
                if e != want:
                    raise Corrupt(f"event {seq} does not read back")
                self._head[clean["run_id"]] = run_seq + 1
                self._events.append(e)
        except (ValueError, TypeError, KeyError, AttributeError, IndexError) as e:
            raise Corrupt(f"event log cannot be read ({type(e).__name__})") from None
        if self.gate:
            self._rewrite()
            return
        if len(whole) != len(raw):
            os.truncate(self.path, len(whole))
        self._file = open(self.path, "ab", buffering=0)

    def _moved(self, src: object) -> dict:
        """Chỗ đọc mới: cùng tệp nguồn, không lùi."""
        new, old = schema.position(src), self.source
        if old and ((new["dev"], new["ino"]) != (old["dev"], old["ino"])
                    or any(new[k] < old[k] for k in ("off", "rejected", "ignored"))):
            raise schema.Invalid("the source position went back")
        return new

    def _space(self, run_id: str, ws: object) -> str:
        if self.spaces.get(run_id, ws) != schema.ident(ws):
            raise schema.Invalid("the workspace of a run does not change")
        return ws

    def _envelope(self, e: dict, seq: int, run_seq: int) -> dict:
        return {"v": schema.SCHEMA, "id": f"{self.epoch}.{seq}", "seq": seq, "run_seq": run_seq, **e}

    def _rewrite(self) -> None:
        tmp = Path(f"{self.path}.new")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(_line({"v": schema.SCHEMA, "epoch": self.epoch, "base": self.base, "runs": self._before,
                           **({"kind": "gate", "src": self.source, "ws": self.spaces} if self.gate else {})}))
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
        self._file = open(self.path, "ab", buffering=0)
        self._marks = 0

    @contextlib.contextmanager
    def _writing(self):
        """Mọi lần ghi đi qua đây. Hỏng giữa chừng thì không ai biết trên đĩa có gì: không ghi thêm nữa."""
        try:
            yield
        except BaseException:
            self.failed = True
            raise

    def _usable(self) -> None:
        if self.failed:
            raise Corrupt("an earlier write to this event log failed; open it again")

    def _put(self, d: dict) -> None:
        line = _line(d)
        if self._file.write(line) != len(line):         # tệp thô: không có phần đệm nào để ghi nốt về sau
            raise OSError("short write to the event log")
        os.fsync(self._file.fileno())

    def append(self, e: dict, src: dict | None = None, ws: str | None = None) -> dict:
        """`e` là kết quả của `schema.event`. Sổ của cổng đòi thêm chỗ đọc `src` và workspace `ws`, ghi trong cùng dòng."""
        with self.changed:
            self._usable()
            private = {}
            if self.gate:
                e = schema.gate_event(e)
                private = {"src": self._moved(src), "ws": self._space(e["run_id"], ws)}
            elif src is not None or ws is not None:
                raise schema.Invalid("only a gate log keeps a source position")
            run_seq = self._head.get(e["run_id"], 0)
            out = self._envelope(e, self.base + len(self._events) + 1, run_seq + 1)
            with self._writing():
                self._put({**out, **private})
                self._head[e["run_id"]] = run_seq + 1
                self._events.append(out)
                if private:
                    self.source, self.spaces[e["run_id"]] = private["src"], ws
                if len(self._events) > self.keep + self.keep // 2:
                    for old in self._events[:-self.keep]:
                        self._before[old["run_id"]] = old["run_seq"]
                    self.base = self._events[-self.keep - 1]["seq"]
                    self._events = self._events[-self.keep:]
                    self._rewrite()
            self.changed.notify_all()
            return out

    def mark(self, src: dict) -> None:
        """Ghi bền chỗ đã đọc khi các dòng nguồn vừa qua không sinh sự kiện. Không có mã, không tới người xem."""
        with self.changed:
            self._usable()
            if not self.gate:
                raise schema.Invalid("only a gate log keeps a source position")
            src = self._moved(src)
            with self._writing():
                self._put({"v": schema.SCHEMA, "mark": src})
                self.source = src
                self._marks += 1
                if self._marks > self.keep:
                    self._rewrite()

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
