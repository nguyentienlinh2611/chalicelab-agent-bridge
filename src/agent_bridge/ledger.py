"""Sổ lệnh của một run `host` (Task 15, spec 17.4): các lần gọi công cụ mà người làm tự ghi trong bản ghi phiên Claude
Code của nó, rút ra lúc chốt và che bí mật trước khi ghi `STATE/run/commands/<run_id>.json`.

Đây là lời tác tử tự ghi, không phải bằng chứng độc lập: bản ghi phiên nằm dưới ~/.claude của Linh, người làm chạy
cùng tài khoản nên sửa được nó (`SOURCE`). Phần quan sát độc lập là `github_writes_seen` của bảng chốt.

Đường đọc (không glob): thư mục dự án `<projects>/<thư mục dự án của cwd>` mở một lần (O_DIRECTORY | O_NOFOLLOW), rồi
tương đối với nó:
- `<session_id>.jsonl`: `session_id` phải là UUID chữ thường;
- `<session_id>/subagents/`, mỗi tầng mở O_DIRECTORY | O_NOFOLLOW, và trong đó chỉ các tệp tên
  `agent-[A-Za-z0-9_-]{1,64}.jsonl`, theo thứ tự tên, tối đa SUBAGENTS_MAX tệp (quá thì `note: subagents_truncated`
  trên mục của phiên). Claude Code ghi lời gọi công cụ của subagent (công cụ Agent/Task) vào đó, không vào tệp chính.
Mỗi tệp mở O_NOFOLLOW, phải là tệp thường, đọc tối đa `max_bytes` byte; quá thì `truncated` và chỉ đọc các dòng trọn.

Dạng bản ghi (đọc tên trường từ run `wf-20261216-071532-ca60`, 16/12/2026): mỗi dòng một JSON; dòng `assistant` mang
`message.content[]` có khối `tool_use` (`id`, `name`, `input`), dòng `user` mang khối `tool_result` (`tool_use_id`,
`is_error` có thể vắng, `content` là chuỗi hay danh sách khối chữ). Dòng `api-request-blob` chép lại các khối đó cho lời
gọi API sau: không đọc, nếu không mỗi lệnh bị đếm nhiều lần. Một `tool_use` id chỉ được tính một lần trong tệp chính và
các tệp subagent của nó. Lần bị hook chặn (exit 2) có `is_error` true và nội dung
"PreToolUse:Bash hook error: [<lệnh hook>]: Blocked by the agent bridge: …".

Bộ nhớ có trần: các mục giữ trong một deque 2.000 phần tử, số đếm tính dần, `tool_use` chờ kết quả giữ tối đa
ENTRIES_MAX (mục cũ hơn đã ra khỏi deque nên không cần cờ nữa)."""
from __future__ import annotations

import functools
import json
import os
import re
import stat
import tempfile
from collections import Counter, deque
from collections.abc import Iterator
from pathlib import Path

from agent_bridge import cao, runs
from agent_bridge.redact import redact

COMMANDS = cao.STATE / "run" / "commands"
SOURCE = ("self-reported: extracted from the executor's own session transcript, which runs under the same user "
          "account and could be altered by it")
MAX_BYTES = 20_000_000      # byte đọc tối đa của một tệp bản ghi phiên (tệp chính hay một tệp subagent)
ENTRIES_MAX = 2000          # mục giữ lại (những mục cuối)
SUMMARY_MAX = 2000          # ký tự mỗi `summary`
TOOL_MAX = 64               # ký tự tên công cụ
NAME_MAX = 100              # ký tự mã phiên, dấu thời gian
ID_MAX = 200                # ký tự một tool_use id; dài hơn thì coi như không có id
COUNTS_MAX = 100            # tên công cụ khác nhau trong `counts`; tên mới sau đó đếm vào OTHER
OTHER = "[other tools]"
SUBAGENTS_MAX = 50          # tệp subagent đọc tối đa cho một phiên
SEEN_MAX = 200_000          # id đã gặp giữ để bỏ trùng giữa tệp chính và tệp subagent; quá thì bỏ trùng hết đảm bảo
READ_MAX = 64 << 20         # byte tối đa của tệp sổ khi đọc lại
# ký tự đầu vào xét trước khi che: đầu ra chỉ giữ SUMMARY_MAX ký tự đầu (plain_line chỉ làm chữ dài ra), nên phần sau
# INPUT_MAX không bao giờ ra ngoài; một bí mật bắt đầu trước SUMMARY_MAX vẫn nằm trọn trong phần được che
INPUT_MAX = 16 * SUMMARY_MAX
_SID = re.compile(r"[0-9a-f-]{36}")
_AGENT = re.compile(r"agent-[A-Za-z0-9_-]{1,64}\.jsonl")
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
# Dấu chặn của hook deploy/hooks/deny_remote_writes.py (REASON và hai câu lỗi đầu vào đều mở đầu như vậy). Claude Code
# đặt stderr của hook sau "]: " ở dòng đầu; chỉ nhận dấu ở đó hay ở đầu nội dung, để một lệnh lỗi thường in chữ này
# (chạy test của hook) không thành "bị chặn".
HOOK_MARK = "Blocked by the agent bridge"
_DENIED = re.compile(r"(?:^|\]: )" + re.escape(HOOK_MARK))
_FILE_TOOLS = ("Read", "Write", "Edit", "NotebookEdit")

# Che giá trị (mask_assignments). Chạy sau redact.redact (redact đã che phần người dùng:mật khẩu@ trong URL). Mỗi mẫu
# không vượt qua xuống dòng. Mọi tên chỉ được thử ở đầu một dãy ký tự tên (lookbehind) và dãy đó được đọc một lần
# (lượng từ chiếm hữu `++`): không vậy thì một dãy chữ dài không có dấu phân cách làm mẫu thử lại từ mọi vị trí (thời
# gian bình phương).
MASK = "***"
_WORDS = r"token|secret|passw|key|auth|cookie|session|credential"
_NAME = r"(?<![\w-])(?=[\w-]*?(?:" + _WORDS + r"))[\w-]++"
_QUOTED = r"\"(?:[^\"\\\n]|\\.)*+\"|'[^'\n]*+'"
_VALUE = r"(?:" + _QUOTED + r"|[^\s\"']\S*+|(?=\s|$))"
_WORD_VALUE = r"(?:" + _QUOTED + r"|[^\s\"']\S*+)"
# tên kiểu tiêu đề hay khoá, rồi `:`: giá trị là chuỗi trong nháy, hay phần còn lại tới dấu nháy hay hết dòng
_NAMED_COLON = re.compile(r"(?i)(" + _NAME + r"[\"'\]]{0,3}[ \t]*:[ \t]*)(?:" + _QUOTED + r"|[^\"'\n]*)")
# tên rồi `=` (gán trong shell, khoá dict, tham số URL `?token=`): giá trị là chuỗi trong nháy hay một từ
_NAMED_EQ = re.compile(r"(?i)(" + _NAME + r"[\"'\]]{0,3}[ \t]*=[ \t]*)" + _VALUE)
_BEARER = re.compile(r"(?i)(?<![\w-])(bearer[ \t]+)(?:" + _QUOTED + r"|[^\s\"']++)")
_LONG_FLAG = re.compile(r"(?i)(?<!\S)(--(?=[\w-]*?(?:token|api-?key|secret|passw|auth|credential))[\w-]++[ \t]+)(?!-)"
                        + _WORD_VALUE)
_USER = re.compile(r"(?<!\S)(-u[ \t]*|--user(?:=|[ \t]+))(" + _WORD_VALUE + ")")
_SHORT_P = re.compile(r"(?<!\S)-p(?=\S)" + _VALUE)


def project_name(cwd: Path | str) -> str:
    """Tên thư mục dự án của Claude Code cho một thư mục làm việc (`finalize._project_dir`)."""
    from agent_bridge import finalize      # finalize nhập module này lúc nạp: nhập muộn tránh vòng
    return finalize._project_dir(cwd).name


def mask_assignments(text: str) -> str:
    """Che giá trị của:
    - tên kiểu tiêu đề hay khoá chứa token/secret/passw/key/auth/cookie/session/credential, theo sau là `:` hay `=`
      (có thể có nháy, `]`, khoảng trắng): `X-Api-Key: v`, `Cookie: v`, `token = "v"`, `os.environ['X_TOKEN']='v'`,
      `"Authorization": "Bearer v"`, `{"password":"v"}`, `?token=v`, `&api_key=v`, `GH_TOKEN=v`;
    - `Bearer v` ở bất cứ đâu;
    - cờ dài có các từ đó, viết cách: `--token v`, `--api-key v`, `--password v`, `--auth-token v`;
    - `-u`/`--user` khi giá trị có `:` (`curl -u user:pass`, `-uuser:pass`);
    - `-p<v>` dính liền.
    Che thừa hơn che thiếu: `--author x`, `mykey: v` cũng bị che."""
    text = _NAMED_COLON.sub(lambda m: m[1] + MASK, text)
    text = _NAMED_EQ.sub(lambda m: m[1] + MASK, text)
    text = _BEARER.sub(lambda m: m[1] + MASK, text)
    text = _LONG_FLAG.sub(lambda m: m[1] + MASK, text)
    text = _USER.sub(lambda m: m[1] + MASK if ":" in m[2] else m[0], text)
    return _SHORT_P.sub("-p" + MASK, text)


def _short(v: object, limit: int = NAME_MAX) -> str:
    return runs.plain_line(str(v))[:limit]


def _clean(text: str, limit: int) -> str:
    """Mọi chuỗi ghi vào sổ từ bản ghi phiên: redact → che → một dòng trơn (nửa cặp surrogate, ký tự điều khiển và
    định dạng thành \\uXXXX) → trần."""
    return runs.plain_line(mask_assignments(redact(text[:INPUT_MAX])))[:limit]


def _clean_summary(text: str) -> str:
    return _clean(text, SUMMARY_MAX)


@functools.lru_cache(maxsize=1024)
def _tool_cached(name: str) -> str:
    return _clean(name, TOOL_MAX)


def _tool(name: str) -> str:
    """Tên công cụ đã làm sạch; tên ngắn (gần như mọi tên thật) được nhớ để không chạy redact cho mỗi lần gọi."""
    return _tool_cached(name) if len(name) <= NAME_MAX else _clean(name, TOOL_MAX)


def _raw_summary(name: str, inp: object) -> str | None:
    """Chữ thô làm `summary` (cắt INPUT_MAX, chưa che), hay None khi chỉ còn tên công cụ. Chỉ giữ chuỗi này, không
    giữ cả `input` (Write mang cả nội dung tệp). Che lúc dựng xong, chỉ cho các mục còn giữ."""
    inp = inp if isinstance(inp, dict) else {}
    field = {"Bash": "command", "WebFetch": "url", "WebSearch": "query"}.get(name)
    if name in _FILE_TOOLS:
        field = "file_path"
    if field:
        v = inp.get(field)
        return v[:INPUT_MAX] if isinstance(v, str) and v else None
    if name in ("Glob", "Grep"):
        parts = [p[:INPUT_MAX] for p in (inp.get("pattern"), inp.get("path")) if isinstance(p, str) and p]
        return " ".join(parts) if parts else None
    return None


def _text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content
                         if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
    return ""


def _read_at(dir_fd: int, name: str, max_bytes: int) -> tuple[str, bytes]:
    try:
        fd = os.open(name, _FILE, dir_fd=dir_fd)
    except FileNotFoundError:
        return "missing", b""
    except OSError:
        return "unreadable", b""
    try:
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return "unreadable", b""
            raw = f.read(max_bytes + 1)
    except OSError:
        return "unreadable", b""
    if len(raw) > max_bytes:
        raw = raw[:max_bytes]
        return "truncated", raw[:raw.rfind(b"\n") + 1]        # chỉ các dòng trọn trong giới hạn
    return "ok", raw


def _lines(raw: bytes) -> Iterator[bytes]:
    pos = 0
    while pos < len(raw):
        nl = raw.find(b"\n", pos)
        end = len(raw) if nl < 0 else nl
        yield raw[pos:end]
        pos = end + 1


class _Book:
    """Trạng thái dựng sổ: các mục cuối, số đếm (trước khi cắt), và cho một phiên cùng các tệp subagent của nó: id đã
    gặp (bỏ trùng) và tool_use chờ kết quả."""

    def __init__(self) -> None:
        self.entries: deque[dict] = deque(maxlen=ENTRIES_MAX)
        self.counts: Counter[str] = Counter()
        self.group()

    def group(self) -> None:
        self.seen: set[int] = set()
        self.pending: dict[str, dict] = {}

    def use(self, label: str, ts: object, tid: object, name: str, inp: object) -> None:
        tid = tid if isinstance(tid, str) and len(tid) <= ID_MAX else None
        if tid is not None:
            h = hash(tid)
            if h in self.seen:
                return
            if len(self.seen) < SEEN_MAX:
                self.seen.add(h)
        tool = _tool(name)
        e = {"ts": ts[:INPUT_MAX] if isinstance(ts, str) else None, "session_id": label, "tool": tool,
             "summary": _raw_summary(name, inp), "error": False, "hook_denied": False}
        self.entries.append(e)
        self.counts[tool if tool in self.counts or len(self.counts) < COUNTS_MAX + (OTHER in self.counts)
                    else OTHER] += 1
        if tid is not None:
            self.pending[tid] = e
            if len(self.pending) > ENTRIES_MAX:     # mục cũ nhất đã ra khỏi deque: không cần nhận cờ nữa
                del self.pending[next(iter(self.pending))]

    def result(self, tid: object, is_error: object, content: object) -> None:
        e = self.pending.pop(tid, None) if isinstance(tid, str) else None
        if e is not None:
            e["error"] = is_error is True
            e["hook_denied"] = e["error"] and bool(_DENIED.search(_text(content).split("\n", 1)[0]))

    def parse(self, label: str, raw: bytes) -> None:
        for line in _lines(raw):
            try:
                d = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(d, dict) or d.get("type") not in ("assistant", "user"):
                continue
            msg = d.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if not isinstance(content, list):
                continue
            for b in content:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use" and d["type"] == "assistant":
                    if isinstance(b.get("name"), str) and b["name"]:
                        self.use(label, d.get("timestamp"), b.get("id"), b["name"], b.get("input"))
                elif b.get("type") == "tool_result" and d["type"] == "user":
                    self.result(b.get("tool_use_id"), b.get("is_error"), b.get("content"))


def _subagents(book: _Book, folder: int, sid: str, item: dict, max_bytes: int) -> list[dict]:
    """Các tệp `<sid>/subagents/agent-*.jsonl`, mỗi tệp một mục `sessions` có `parent`."""
    unreadable = [{"session_id": f"{sid}/subagents", "parent": sid, "state": "unreadable"}]
    try:
        top = os.open(sid, _DIR, dir_fd=folder)
    except FileNotFoundError:
        return []
    except OSError:
        return unreadable
    try:
        try:
            sub = os.open("subagents", _DIR, dir_fd=top)
        except FileNotFoundError:
            return []
        except OSError:
            return unreadable
    finally:
        os.close(top)
    out = []
    try:
        try:
            names = sorted(n for n in os.listdir(sub) if _AGENT.fullmatch(n))
        except OSError:
            return unreadable
        if len(names) > SUBAGENTS_MAX:
            item["note"] = "subagents_truncated"
            names = names[:SUBAGENTS_MAX]
        for n in names:
            label = f"{sid}/{n[:-len('.jsonl')]}"
            state, raw = _read_at(sub, n, max_bytes)
            out.append({"session_id": label, "parent": sid, "state": state})
            book.parse(label, raw)
            del raw
    finally:
        os.close(sub)
    return out


def build(run_id: str, cwd: Path, session_ids: list[str], *, projects: Path | None = None,
          max_bytes: int = MAX_BYTES) -> dict:
    """Sổ lệnh của run từ bản ghi phiên của các `session_ids` (theo thứ tự cho, bỏ trùng) và các tệp subagent của
    chúng. `projects` mặc định ~/.claude/projects (đọc HOME lúc gọi). Mỗi tệp một mục `sessions` với `state`: ok,
    missing, unreadable (mã không phải UUID, liên kết mềm, không phải tệp thường, lỗi đọc) hay truncated (quá
    `max_bytes`: chỉ các dòng trọn trong giới hạn)."""
    projects = Path.home() / ".claude" / "projects" if projects is None else Path(projects)
    book, sessions, done = _Book(), [], set()
    try:
        folder: int | None = os.open(projects / project_name(cwd), _DIR)
        folder_state = "ok"
    except FileNotFoundError:
        folder, folder_state = None, "missing"
    except OSError:
        folder, folder_state = None, "unreadable"
    try:
        for sid in session_ids:
            if not isinstance(sid, str) or sid in done:
                continue
            done.add(sid)
            if not _SID.fullmatch(sid):
                sessions.append({"session_id": _short(sid), "state": "unreadable"})
                continue
            if folder is None:
                sessions.append({"session_id": sid, "state": folder_state})
                continue
            book.group()
            state, raw = _read_at(folder, f"{sid}.jsonl", max_bytes)
            item = {"session_id": sid, "state": state}
            sessions.append(item)
            book.parse(sid, raw)
            del raw
            sessions += _subagents(book, folder, sid, item, max_bytes)
    finally:
        if folder is not None:
            os.close(folder)
    entries = list(book.entries)
    for e in entries:           # che chỉ các mục còn giữ (≤ ENTRIES_MAX)
        e["ts"] = None if e["ts"] is None else _short(e["ts"])
        e["summary"] = e["tool"] if e["summary"] is None else _clean_summary(e["summary"])
    return {"source": SOURCE, "sessions": sessions, "entries": entries, "counts": dict(book.counts)}


def path(run_id: str) -> Path:
    if not isinstance(run_id, str) or not runs._REF.fullmatch(run_id):
        raise ValueError("invalid run_id")
    return COMMANDS / f"{run_id}.json"


def write(run_id: str, data: dict) -> Path:
    """Ghi sổ: thư mục 700, tệp 600, ghi tệp tạm cùng thư mục rồi `os.replace` (ghi lại thì đè). Một nửa cặp
    surrogate còn sót thành `?` khi mã hoá, nên ghi không bao giờ hỏng vì chữ."""
    target = path(run_id)
    body = json.dumps(data, ensure_ascii=False).encode("utf-8", "replace")
    COMMANDS.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(COMMANDS, 0o700)
    fd, tmp = tempfile.mkstemp(dir=COMMANDS, prefix=f".{run_id}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return target


def read(run_id: str) -> dict | None:
    """Sổ đã ghi, hay None khi không có, không đọc được hay sai dạng (không bao giờ ném lỗi vì tệp)."""
    try:
        fd = os.open(path(run_id), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except (OSError, ValueError):
        return None
    try:
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return None
            raw = f.read(READ_MAX + 1)
        data = json.loads(raw) if len(raw) <= READ_MAX else None
    except (OSError, ValueError, RecursionError):
        return None
    ok = (isinstance(data, dict) and isinstance(data.get("entries"), list) and isinstance(data.get("counts"), dict)
          and isinstance(data.get("sessions"), list))
    return data if ok else None
