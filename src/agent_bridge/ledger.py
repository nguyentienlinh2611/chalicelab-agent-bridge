"""Sổ lệnh của một run `host` (Task 15, spec 17.4): các lần gọi công cụ mà người làm tự ghi trong bản ghi phiên Claude
Code của nó, rút ra lúc chốt và che bí mật trước khi ghi `STATE/run/commands/<run_id>.json`.

Đây là lời tác tử tự ghi, không phải bằng chứng độc lập: bản ghi phiên nằm dưới ~/.claude của Linh, người làm chạy
cùng tài khoản nên sửa được nó (`SOURCE`). Phần quan sát độc lập là `github_writes_seen` của bảng chốt.

Chỉ mở đúng `<projects>/<thư mục dự án của cwd>/<session_id>.jsonl` (không glob), `session_id` phải là UUID chữ
thường, mở bằng O_NOFOLLOW và phải là tệp thường, đọc tối đa `max_bytes` byte. Dạng bản ghi (đọc tên trường từ run
`wf-20261216-071532-ca60`, 16/12/2026): mỗi dòng một JSON; dòng `assistant` mang `message.content[]` có khối
`tool_use` (`id`, `name`, `input`), dòng `user` mang khối `tool_result` (`tool_use_id`, `is_error` có thể vắng,
`content` là chuỗi hay danh sách khối chữ). Dòng `api-request-blob` chép lại các khối đó cho lời gọi API sau: không
đọc, nếu không mỗi lệnh bị đếm nhiều lần. Lần bị hook chặn (exit 2) có `is_error` true và nội dung
"PreToolUse:Bash hook error: [<lệnh hook>]: Blocked by the agent bridge: …"."""
from __future__ import annotations

import json
import os
import re
import stat
import tempfile
from collections import Counter
from pathlib import Path

from agent_bridge import cao, runs
from agent_bridge.redact import redact

COMMANDS = cao.STATE / "run" / "commands"
SOURCE = ("self-reported: extracted from the executor's own session transcript, which runs under the same user "
          "account and could be altered by it")
MAX_BYTES = 20_000_000      # byte đọc tối đa của một bản ghi phiên
ENTRIES_MAX = 2000          # mục giữ lại (những mục cuối)
SUMMARY_MAX = 2000          # ký tự mỗi `summary`
NAME_MAX = 100              # ký tự tên công cụ, mã phiên, dấu thời gian
COUNTS_MAX = 100            # tên công cụ khác nhau trong `counts`; phần còn lại gộp vào OTHER
OTHER = "[other tools]"
READ_MAX = 64 << 20         # byte tối đa của tệp sổ khi đọc lại
# ký tự đầu vào xét trước khi che: đầu ra chỉ giữ SUMMARY_MAX ký tự đầu (plain_line chỉ làm chữ dài ra), nên phần sau
# INPUT_MAX không bao giờ ra ngoài; một bí mật bắt đầu trước SUMMARY_MAX vẫn nằm trọn trong phần được che
INPUT_MAX = 16 * SUMMARY_MAX
_SID = re.compile(r"[0-9a-f-]{36}")
# Dấu chặn của hook deploy/hooks/deny_remote_writes.py (REASON và hai câu lỗi đầu vào đều mở đầu như vậy). Claude Code
# đặt stderr của hook sau "]: " ở dòng đầu; chỉ nhận dấu ở đó hay ở đầu nội dung, để một lệnh lỗi thường in chữ này
# (chạy test của hook) không thành "bị chặn".
HOOK_MARK = "Blocked by the agent bridge"
_DENIED = re.compile(r"(?:^|\]: )" + re.escape(HOOK_MARK))
_FILE_TOOLS = ("Read", "Write", "Edit", "NotebookEdit")

# Che giá trị (mask_assignments). Chạy sau redact.redact; mỗi mẫu không vượt qua xuống dòng.
_KEYWORD = re.compile(r"(?i)token|secret|passw|key|auth|cookie|session")
_VALUE = r"(?:\"(?:[^\"\\\n]|\\.)*\"|'[^'\n]*'|[^\s\"']\S*|(?=\s|$))"
# NAME là một dãy ký tự từ, chỉ bắt đầu ở đầu dãy: không có lookbehind này, một dãy chữ dài không có "=" được thử lại
# từ mọi vị trí (thời gian bình phương). `--auth-token=x`, `cfg.secret=x` cho tên là phần cuối (`token`, `secret`).
_ASSIGN = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)=(" + _VALUE + ")")
_AUTH_HEADER = re.compile(r"(?i)(authorization\s*:\s*)[^\"'\n]*")
_SHORT_P = re.compile(r"(?<!\S)-p(?=\S)" + _VALUE)
_LONG_PASSWORD = re.compile(r"(?<!\S)(--password(?:=|[ \t]+))(?!-)" + _VALUE)
MASK = "***"


def project_name(cwd: Path | str) -> str:
    """Tên thư mục dự án của Claude Code cho một thư mục làm việc (`finalize._project_dir`)."""
    from agent_bridge import finalize      # finalize nhập module này lúc nạp: nhập muộn tránh vòng
    return finalize._project_dir(cwd).name


def mask_assignments(text: str) -> str:
    """Che giá trị của `NAME=value` khi NAME chứa token/secret/passw/key/auth/cookie/session, của `Authorization: …`
    (tới dấu nháy hay hết dòng), của `-p<v>` và `--password[= ]v`. Che thừa hơn che thiếu: `--author=x` cũng bị che."""
    text = _ASSIGN.sub(lambda m: f"{m[1]}={MASK}" if _KEYWORD.search(m[1]) else m[0], text)
    text = _AUTH_HEADER.sub(lambda m: m[1] + MASK, text)
    text = _LONG_PASSWORD.sub(lambda m: m[1] + MASK, text)
    return _SHORT_P.sub("-p" + MASK, text)


def _short(v: object, limit: int = NAME_MAX) -> str:
    return runs.plain_line(str(v))[:limit]


def _clean_summary(text: str) -> str:
    return runs.plain_line(mask_assignments(redact(text[:INPUT_MAX])))[:SUMMARY_MAX]


def _summary(name: str, inp: object) -> str:
    inp = inp if isinstance(inp, dict) else {}
    field = {"Bash": "command", "WebFetch": "url", "WebSearch": "query"}.get(name)
    if name in _FILE_TOOLS:
        field = "file_path"
    if field:
        v = inp.get(field)
        return _clean_summary(v) if isinstance(v, str) and v else name
    if name in ("Glob", "Grep"):
        parts = [inp.get(k) for k in ("pattern", "path")]
        parts = [p for p in parts if isinstance(p, str) and p]
        return _clean_summary(" ".join(parts)) if parts else name
    return name


def _text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content
                         if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
    return ""


def _read(path: Path, max_bytes: int) -> tuple[str, bytes]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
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


def _session(sid: str, raw: bytes) -> list[dict]:
    entries: list[dict] = []
    by_id: dict[str, dict] = {}
    for line in raw.splitlines():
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
        ts = d.get("timestamp")
        for b in content:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and d["type"] == "assistant":
                tid, name = b.get("id"), b.get("name")
                if not isinstance(name, str) or not name or (isinstance(tid, str) and tid in by_id):
                    continue
                e = {"ts": _short(ts) if isinstance(ts, str) else None, "session_id": sid, "tool": _short(name),
                     "summary": _summary(name, b.get("input")), "error": False, "hook_denied": False}
                entries.append(e)
                if isinstance(tid, str):
                    by_id[tid] = e
            elif b.get("type") == "tool_result" and d["type"] == "user":
                e = by_id.get(b.get("tool_use_id")) if isinstance(b.get("tool_use_id"), str) else None
                if e is None:
                    continue
                e["error"] = b.get("is_error") is True
                e["hook_denied"] = e["error"] and bool(_DENIED.search(_text(b.get("content")).split("\n", 1)[0]))
    return entries


def build(run_id: str, cwd: Path, session_ids: list[str], *, projects: Path | None = None,
          max_bytes: int = MAX_BYTES) -> dict:
    """Sổ lệnh của run từ bản ghi phiên của các `session_ids` (theo thứ tự cho, bỏ trùng). `projects` mặc định
    ~/.claude/projects (đọc HOME lúc gọi). Mỗi phiên một `state`: ok, missing, unreadable (mã không phải UUID, liên
    kết mềm, không phải tệp thường, lỗi đọc) hay truncated (quá `max_bytes`: chỉ các dòng trọn trong giới hạn)."""
    projects = Path.home() / ".claude" / "projects" if projects is None else Path(projects)
    folder = projects / project_name(cwd)
    sessions, entries, seen = [], [], set()
    for sid in session_ids:
        if not isinstance(sid, str) or sid in seen:
            continue
        seen.add(sid)
        if not _SID.fullmatch(sid):
            sessions.append({"session_id": _short(sid), "state": "unreadable"})
            continue
        state, raw = _read(folder / f"{sid}.jsonl", max_bytes)
        sessions.append({"session_id": sid, "state": state})
        entries += _session(sid, raw)
    counts = Counter(e["tool"] for e in entries)
    if len(counts) > COUNTS_MAX:
        top = dict(counts.most_common(COUNTS_MAX))
        top[OTHER] = sum(counts.values()) - sum(top.values())
        counts = Counter(top)
    return {"source": SOURCE, "sessions": sessions, "entries": entries[-ENTRIES_MAX:], "counts": dict(counts)}


def path(run_id: str) -> Path:
    if not isinstance(run_id, str) or not runs._REF.fullmatch(run_id):
        raise ValueError("invalid run_id")
    return COMMANDS / f"{run_id}.json"


def write(run_id: str, data: dict) -> Path:
    """Ghi sổ: thư mục 700, tệp 600, ghi tệp tạm cùng thư mục rồi `os.replace` (ghi lại thì đè)."""
    target = path(run_id)
    COMMANDS.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(COMMANDS, 0o700)
    fd, tmp = tempfile.mkstemp(dir=COMMANDS, prefix=f".{run_id}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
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
