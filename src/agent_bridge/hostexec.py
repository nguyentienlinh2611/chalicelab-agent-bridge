"""Cổng chạy lệnh ngoài hộp (chặng 2, workspace `host`). Một socket systemd --user, `Accept=yes`: mỗi kết nối là một
tiến trình `python -m agent_bridge.hostexec` với kết nối ở fd 0.

Hộp (CAO, người soát, kịch bản) chỉ chạm tới máy qua bảy việc cố định của cổng này, và chỉ cho một run `host` đã
duyệt còn đang chạy (dòng sổ của gateway, `runs.book_running`):
- `claude`: phiên người làm. Cổng dựng lại argv từ danh sách cho phép (`--model`/`--effort` chỉ nhận đúng giá trị đã
  duyệt), chép tệp lời nhắc không theo symlink, dựng môi trường từ môi trường của chính nó (không lấy biến nào của hộp),
  rồi chuyển pty qua kết nối (`_relay`). Mỗi run tối đa 1 + max_rounds phiên (`propose`, `implement-1..N` theo input đã
  duyệt), mỗi bước một lần (`_claim_step`). Đóng kết nối là giết cả nhóm tiến trình của phiên.
- `snapshot`: xuất đúng nội dung đã commit ở đầu nhánh run vào `review/` của workspace cho người soát chỉ đọc; tệp
  không thuộc git chỉ được liệt kê tên.
- `check`: chạy lệnh kiểm đã duyệt, lấy từ sổ run (`host.checks`), không bao giờ từ hộp; trả kèm đầu nhánh ngay trước
  và ngay sau lệnh, để kịch bản biết lệnh chạy đúng trên commit đã soát. Khi `gateway.json` có `check_scratch`, mỗi lần
  chạy có thư mục tạm riêng trên đĩa và chỉ bắt đầu khi còn đủ byte và inode (`scratch.py`, AB-PAR-0).
- `finish`: gọi `finalize.finalize` (vẫn phục vụ sau khi dấu "đang chạy" quá hạn, Quyết định R12), rồi, khi đã trả lời
  hộp, gửi các tin Telegram của bảng chốt (`gateway._warn_github`: vi phạm, lần ghi GitHub).
- `ask`, `advise` (AB-QA2A, `advisory.py`): chỉ cho run được duyệt với `advice`. `ask` ghi câu hỏi kỹ thuật của phiên
  người làm vừa kết thúc và xuất bản để soát; `advise` lưu lời khuyên và trả lại bản đã lưu. Cả hai cần biên nhận rằng
  phiên hỏi đã dừng thật (`run_claude`), và không việc nào cho ra VERDICT, chấp thuận hay quyền.
- `recover` (AB-QA2B): việc đầu tiên của run khôi phục một lượt hỏi bị ngắt, đúng bản ghim đã duyệt trong sổ run.

Phần không bị giới hạn của hộp (máy chủ CAO, tmux, kịch bản `review_loop`, phía khách của cổng) được tin cho một run
`host`: nó chọn lúc gọi các việc trên. Cổng chỉ giới hạn số phiên, bước, model và mức suy luận; nó không phân biệt
được một lời gọi hợp lệ với một lời gọi do phần đó bị chiếm.

Mọi thứ đến từ hộp là dữ liệu lạ: header chỉ được đọc qua các khoá đã kiểm, không bao giờ thành cờ, đường dẫn hay lệnh.
Chữ trả về hộp là câu tiếng Anh cố định (`Refused`); lỗi nội bộ chỉ ra "internal error; see the gate log", sổ của cổng
chỉ ghi tên lớp lỗi.

Khoá (Quyết định R40). Không bao giờ chờ khoá chuỗi trong lúc giữ khoá sổ (`runs.lock`): `finalize` giữ khoá chuỗi rồi
lấy khoá sổ. Cổng không bao giờ lấy khoá sổ khi đang giữ khoá chuỗi (đọc sổ không cần khoá: ghi bằng `os.replace`).
- `claude`, `snapshot`, `check`, `ask`, `advise`, `recover` giữ khoá chuỗi (`finalize.chain_lock`, chờ tối đa `CLAIM_WAIT`)
  trong lúc làm việc, rồi
  đọc lại sổ sau khi giành được khoá: `finalize` ghi `finalized_at` trước rồi chờ khoá chuỗi, nên nó chờ việc đang chạy
  xong, và việc nào giành khoá sau đó thấy run đã chốt. `snapshot` giữ khoá để không xuất khi phiên người làm của bước
  trước chưa chết hẳn; `check` giữ khoá vì nó chạy trong worktree mà `finalize` có thể gỡ.
- `finish` không giữ khoá chuỗi khi gọi `finalize`: `flock` gắn với tệp mở, nên `finalize` (mở tệp khoá lần nữa) sẽ chờ
  chính việc này. Run `advice` cần xác nhận bằng chứng trong khoá trước đó, nên `finish` tự ghi `finalized_at` TRƯỚC, rồi
  giành khoá (tối đa `FINISH_WAIT`), xác nhận, nhả: ai giành khoá sau đó đều thấy run đã chốt, nên bằng chứng không cũ đi.
- Trước khi nhả khoá chuỗi, tiến trình cổng (chỉ nó, `main()`) SIGKILL mọi tiến trình khác trong cgroup của unit mình
  tới khi trống (`_sweep_cgroup`): tiến trình tự tách nhóm sống qua killpg, và `KillMode` chỉ giết chúng sau khi khoá
  đã nhả.

Mức giao của run (spec 18.3) là `inputs.deliver` của dòng sổ, thứ gateway ghi lúc người vận hành duyệt; cổng không bao
giờ lấy mức từ header của hộp (`deliver_level`). Cầu nối không còn xét từng lệnh của người làm (hook PreToolUse đã gỡ,
spec 18.2): lớp xét lệnh duy nhất là `--permission-mode auto` của Claude Code, mà `build_argv` bắt buộc.
- Mức `branch` (mặc định, và mọi dòng sổ không đọc được mức): một lớp chặn push LÁCH ĐƯỢC, không phải ranh giới
  (người làm chạy bằng uid của người vận hành, xem docstring của `finalize`): `remote.origin.pushurl` trỏ vào đường
  dẫn không có, đặt qua `GIT_CONFIG_*` trong môi trường (`.git/config` không bị sửa; người làm thêm một pushurl khác
  hay đổi remote là lách). Áp cho cả phiên người làm lẫn lệnh kiểm.
- Mức `pr` và `merge`: không có lớp đó; người làm được push nhánh của run. Việc cấm gộp và cấm push vào nhánh khác chỉ
  là luật trong lời dặn, phát hiện sau khi đã xảy ra ở `finalize`.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import pty
import re
import secrets
import select
import selectors
import signal
import socket
import stat
import struct
import subprocess
import sys
import termios
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from agent_bridge import advisory, cao, finalize, gateway, options, rundir, runs, scratch
from agent_bridge.checkpoint import CheckpointError
from agent_bridge.question_router import QuestionError

STATE = cao.STATE
SOCK_DIR = STATE / "exec"
SOCK = SOCK_DIR / "exec.sock"
LOG = finalize.GATE_LOG             # STATE/run/hostexec.log; finalize đọc `session_id` ở đây
PRIVATE = finalize.CHAIN_LOCKS      # STATE/run/hostexec: khoá chuỗi, thư mục riêng của từng run; hộp không thấy
CLAUDE = Path("~/.local/bin/claude")    # M6: chạy đúng tệp mà đường dẫn này phân giải tới, lúc chạy

HEADER_MAX = 65536
HEADER_TIMEOUT = 30         # giây cho CẢ dòng header (một hạn, không phải mỗi recv: chống gửi nhỏ giọt) và chờ gửi trả lời
PROMPT_MAX = 262144
CLAIM_WAIT = 30
FINISH_WAIT = 5             # `finish` của run `advice` chờ khoá chuỗi; cộng finalize.FINALIZE_BUDGET vẫn dưới 60 giây của hộp
KILL_GRACE = 5
WATCH_EVERY = 5
EXECUTOR_STEP = re.compile(r"propose|implement-[0-9]{1,2}")
TERMINAL = re.compile(r"[0-9a-f]{8}")
STEP = re.compile(r"[a-z0-9-]{1,40}")       # tên bước chỉ để ghi sổ, như gateway.STEP
TERMS = {"tmux-256color", "screen-256color", "xterm-256color"}
JOBS = ("claude", "snapshot", "check", "finish", "ask", "advise", "recover")
# M7: chín tên đủ cho gh, git, kubectl, aws, docker dưới systemd --user. Giá trị lấy từ môi trường của cổng.
ENV_NAMES = ("HOME", "USER", "LOGNAME", "LANG", "PATH", "SHELL", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
             "SSH_AUTH_SOCK")
# CLAUDE_CODE_DISABLE_BACKGROUND_TASKS (M2b, M2d): subagent chạy nền để lại dòng "Waiting for N background agent" trên
# màn hình cuối, nên CAO giữ `processing` tới hết hạn bước (504).
FIXED_ENV = {"DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN": "1",
             "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"}
# Lớp chặn push LÁCH ĐƯỢC, chỉ ở mức `branch`: cấu hình dòng lệnh qua môi trường, không sửa .git/config. pushurl nhiều
# giá trị: một pushurl người làm thêm vào cấu hình repo thì git đẩy tới cả hai.
PUSH_BLOCK = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "remote.origin.pushurl",
              "GIT_CONFIG_VALUE_0": "/nonexistent/agent-bridge-no-push"}
# Khoá cuối của `permissions` là lớp chặn thêm, phòng khi một bước đổi chế độ quyền giữa phiên. Không có khoá `hooks`
# (spec 18.2): cầu nối không cài hook nào vào phiên người làm.
SETTINGS_JSON = json.dumps({
    "remoteControlAtStartup": False,
    "agentPushNotifEnabled": False,
    "permissions": {"disableBypassPermissionsMode": "disable"},
}, separators=(",", ":"))
BOX_PROMPT_DIR = "/home/agent/.aws/cli-agent-orchestrator/tmp"     # CAO_HOME_DIR/tmp trong hộp (M9)
SNAPSHOT_MAX_FILES = 50_000                 # mỗi repo
SNAPSHOT_MAX_BYTES = 200 * 1024 * 1024      # nội dung blob mỗi repo
DIFF_MAX = 5 * 1024 * 1024
OUTPUT_TAIL = 4000                          # ký tự cuối của đầu ra lệnh kiểm
HEAD_TIMEOUT = 4                            # giây mỗi lần đọc đầu nhánh quanh lệnh kiểm (hai lần, trong CHECK_EXTRA)
INTERNAL = "internal error; see the gate log"
FRAME = struct.Struct(">cI")
FRAME_MAX = 1 << 20                         # byte tối đa của một khung từ client
BUF_CAP = 1 << 20                           # byte đệm mỗi chiều; đầy thì ngừng đọc phía nguồn (không chặn vòng canh)
DRAIN_QUIET = 0.05                          # claude thoát: đọc nốt màn hình tới khi im lặng chừng này giây ...
DRAIN_MAX = 1.0                             # ... nhưng không quá chừng này
END_SEND = 1.0                              # giây gửi nốt màn hình + khung E khi run chốt hay khung sai
SWEEP_MAX = 5.0                             # quét cgroup lâu hơn chừng này thì ghi sổ sớm (vẫn giữ khoá, quét tiếp)
GROUP_WAIT = 1.0                            # giây chờ nhóm của phiên được gặt hết, sau khi cgroup đã trống
CGROUP_ROOT = Path("/sys/fs/cgroup")
SELF_CGROUP = Path("/proc/self/cgroup")
UNIT_CGROUP = re.compile(r"agent-bridge-exec@[^/]+\.service")     # chỉ quét cgroup của chính unit cổng
_GATE = False                               # True chỉ trong tiến trình cổng (`main()`): chỉ nó được quét cgroup
REAP_EVERY = 0.1                            # giây giữa hai lần hỏi claude đã thoát chưa (pidfd_open không có ở mọi
                                            # bản Python, và tín hiệu SIGCHLD chỉ nhận được ở luồng chính)
_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){1,3}")
# Không có `--fallback-model`: kế hoạch không có ô duyệt cho model dự phòng (mục 1 của review cuối).
_VALUE_FLAGS = ("--permission-mode", "--session-id", "--model", "--effort", "--append-system-prompt-file")
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_RM_DEPTH = 256


class Refused(Exception):
    """Lời từ chối; chữ của nó là thứ duy nhất ra khỏi cổng (câu tiếng Anh cố định)."""


# ---------------------------------------------------------------- sổ run, argv, môi trường

def authorise(run_id: str, job: str, now: float) -> dict:
    """Dòng sổ của một run `host` được phục vụ việc `job`, hoặc `Refused`."""
    entry = runs.book_read(gateway.BOOK, run_id) if isinstance(run_id, str) else None
    if entry is None:
        raise Refused("unknown run")
    if entry.get("mode") != "host":
        raise Refused("not a host run")
    if job != "finish" and not runs.book_running(entry, now):
        raise Refused("run is not running")
    return entry


def _deny(token: str) -> Refused:
    return Refused("flag not allowed: " + runs.plain_line(token)[:40])


def _value_ok(flag: str, value: str, terminal_id: str, model: str, effort: str) -> bool:
    if flag == "--permission-mode":
        return value == "auto"
    if flag == "--session-id":
        try:
            u = uuid.UUID(value)
        except ValueError:
            return False
        return u.version == 4 and str(u) == value
    if flag == "--model":       # đúng giá trị đã duyệt; đã duyệt rỗng thì không được có cờ
        return bool(model) and value == model and not value.startswith("-") and bool(options.MODEL.fullmatch(value))
    if flag == "--effort":
        return bool(effort) and value == effort and value in options.EFFORTS["executor"]
    return value == f"{BOX_PROMPT_DIR}/{terminal_id}.prompt"       # --append-system-prompt-file


def build_argv(argv: list[str], *, claude: Path, prompt_copy: Path, terminal_id: str, model: str,
               effort: str, add_dirs: Sequence[Path] = ()) -> list[str]:
    """Argv của phiên người làm, dựng lại từ argv CAO gửi qua hộp. Chỉ nhận từng cặp cờ-giá trị trong danh sách cho
    phép, mỗi cờ một lần; `--permission-mode auto` bắt buộc. Thiếu `--session-id` thì cổng tự sinh. Đường dẫn lời nhắc
    luôn là bản chép của cổng, `--settings` luôn là `SETTINGS_JSON`. `--model`/`--effort`, nếu có, phải đúng bằng
    `model`/`effort` đã duyệt (`executor_model`/`executor_effort` trong sổ); đã duyệt rỗng thì cờ đó bị từ chối.
    `add_dirs` là các worktree ngoài repo chính, do cổng lấy từ sổ (hộp gửi `--add-dir` thì bị từ chối như cờ lạ).
    Cờ này nhận nhiều giá trị nên đứng cuối cùng: không gì được nối sau nó."""
    if not isinstance(terminal_id, str) or not TERMINAL.fullmatch(terminal_id):
        raise Refused("terminal not allowed")
    if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
        raise Refused("bad request")
    for a in argv:      # ở mọi vị trí, kể cả làm giá trị của một cờ được phép
        if "bypassPermissions" in a or a.startswith(("--dangerously", "--allow-dangerously")):
            raise _deny(a)
    seen: dict[str, str] = {}
    i = 0
    while i < len(argv):
        flag = argv[i]
        if flag not in _VALUE_FLAGS or flag in seen or i + 1 >= len(argv):
            raise _deny(flag)               # --x=y, cờ lạ, lặp lại, thiếu giá trị, chữ đứng riêng
        value = argv[i + 1]
        if not _value_ok(flag, value, terminal_id, model, effort):
            raise _deny(f"{flag} {value}")
        seen[flag] = value
        i += 2
    if "--permission-mode" not in seen:                 # giá trị đã kiểm ở trên: chỉ `auto`
        raise Refused("flag not allowed: missing --permission-mode auto")
    out = [str(claude), "--permission-mode", "auto", "--session-id", seen.get("--session-id") or str(uuid.uuid4())]
    for flag in ("--model", "--effort"):
        if flag in seen:
            out += [flag, seen[flag]]
    out += ["--append-system-prompt-file", str(prompt_copy), "--settings", SETTINGS_JSON]
    for d in add_dirs:
        out += ["--add-dir", str(d)]
    return out


def deliver_level(entry: object) -> str:
    """Mức giao của run theo dòng sổ: `inputs.deliver` mà gateway ghi lúc duyệt. Chỉ đúng chữ `pr` hay `merge` là mức
    đó; thiếu, sai kiểu hay bất kỳ giá trị nào khác tính là `branch`."""
    inputs = entry.get("inputs") if isinstance(entry, dict) else None
    level = inputs.get("deliver") if isinstance(inputs, dict) else None
    return level if isinstance(level, str) and level in ("pr", "merge") else "branch"


def claude_env(base: Mapping[str, str], term: str | None, level: object = "branch") -> dict:
    """Môi trường của phiên người làm và của lệnh kiểm: chỉ các tên trong `ENV_NAMES` lấy từ `base` (môi trường của
    CỔNG, không bao giờ của hộp), cộng các giá trị cố định. `term` lạ thì `xterm-256color`. `level` là kết quả của
    `deliver_level`: URL push chết (`PUSH_BLOCK`) được đặt ở mọi mức trừ đúng `pr` và `merge`."""
    env = {k: base[k] for k in ENV_NAMES if isinstance(base.get(k), str)}
    env.update(FIXED_ENV)
    if not (isinstance(level, str) and level in ("pr", "merge")):
        env.update(PUSH_BLOCK)
    env["TERM"] = term if isinstance(term, str) and term in TERMS else "xterm-256color"
    return env


# ---------------------------------------------------------------- đường dẫn không theo symlink

def _open_owned(name: str | Path, dir_fd: int | None = None) -> int:
    """Mở một thư mục: không đi theo symlink ở cấp này, phải là thư mục của chính người dùng này."""
    fd = os.open(name, _DIR, dir_fd=dir_fd)
    if os.fstat(fd).st_uid != os.getuid():
        os.close(fd)
        raise PermissionError("not owned by this user")
    return fd


def _walk(root: Path, parts: tuple[str, ...]) -> int:
    """fd của `root/parts…`, mở từng cấp bằng `_open_owned` (O_NOFOLLOW ở mọi cấp từ `root` trở xuống)."""
    fd = _open_owned(root)
    for part in parts:
        try:
            nfd = _open_owned(part, fd)
        finally:
            os.close(fd)
        fd = nfd
    return fd


def _remove_tree(parent_fd: int, name: str, depth: int = 0, dev: int | None = None) -> bool:
    """Xoá `name` dưới `parent_fd`: symlink và tệp bị unlink (không bao giờ đi theo), thư mục mở bằng O_NOFOLLOW. Cây
    sâu quá `_RM_DEPTH` cấp hay lỗi thì để lại phần còn (trong PRIVATE, hộp không thấy) và trả False. Có `dev` thì không
    bước sang phân vùng khác (một chỗ gắn FUSE trong cây là dữ liệu của nơi khác)."""
    try:
        st = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        if dev is not None and st.st_dev != dev:
            return False
        if not stat.S_ISDIR(st.st_mode):
            os.unlink(name, dir_fd=parent_fd)
            return True
        if depth >= _RM_DEPTH:
            return False
        fd = os.open(name, _DIR, dir_fd=parent_fd)
        try:
            if dev is not None and os.fstat(fd).st_dev != dev:
                return False
            ok = all([_remove_tree(fd, child, depth + 1, dev) for child in os.listdir(fd)])
        finally:
            os.close(fd)
        if ok:
            os.rmdir(name, dir_fd=parent_fd)
        return ok
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _run_private(run_id: str) -> int:
    """fd của `PRIVATE/<run>.d` (tạo khi chưa có). Hậu tố `.d` để tên không bao giờ trùng tệp khoá `<chuỗi>.lock`."""
    PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    pfd = _open_owned(PRIVATE)
    try:
        try:
            os.mkdir(f"{run_id}.d", 0o700, dir_fd=pfd)
        except FileExistsError:
            pass
        return _open_owned(f"{run_id}.d", pfd)
    finally:
        os.close(pfd)


def _write_new(dir_fd: int, name: str, data: bytes, mode: int = 0o644) -> None:
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode, dir_fd=dir_fd)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
    finally:
        os.close(fd)


def copy_prompt(state: Path, terminal_id: str, dest_dir: Path) -> Path:
    """Chép `state/home/.aws/cli-agent-orchestrator/tmp/<terminal_id>.prompt` (do hộp ghi) sang
    `dest_dir/<terminal_id>.prompt`, quyền 600. Không đi theo symlink ở cấp nào; chỉ tệp thường của người dùng này, tối
    đa `PROMPT_MAX` byte. Không đọc được thì `Refused` và không ghi gì."""
    if not isinstance(terminal_id, str) or not TERMINAL.fullmatch(terminal_id):
        raise Refused("terminal not allowed")
    name = f"{terminal_id}.prompt"
    try:
        d = _walk(Path(state), ("home", ".aws", "cli-agent-orchestrator", "tmp"))
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=d)
        finally:
            os.close(d)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_size > PROMPT_MAX:
                raise Refused("the prompt file cannot be read")
            data = b""
            while len(data) <= PROMPT_MAX and (chunk := os.read(fd, PROMPT_MAX + 1 - len(data))):
                data += chunk
        finally:
            os.close(fd)
    except OSError:
        raise Refused("the prompt file cannot be read") from None
    if len(data) > PROMPT_MAX:                  # tệp lớn lên giữa fstat và đọc
        raise Refused("the prompt file cannot be read")
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    dfd = os.open(dest_dir, _DIR)
    tmp = f".{name}.{secrets.token_hex(4)}.tmp"
    try:
        _write_new(dfd, tmp, data, 0o600)
        os.replace(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd)
    finally:
        try:
            os.unlink(tmp, dir_fd=dfd)
        except FileNotFoundError:
            pass
        os.close(dfd)
    return dest_dir / name


# ---------------------------------------------------------------- snapshot

def _tree_size(source: Path, head: str) -> tuple[int, int]:
    """(số tệp, tổng byte blob) của commit `head`, đọc bằng `ls-tree -l`."""
    p = rundir._git(source, "ls-tree", "-r", "-z", "-l", "--full-tree", head)
    if not rundir._ok(p):
        raise rundir.RunDirError("listing the commit failed")
    files = size = 0
    for rec in p.stdout.split(b"\0"):
        if not rec:
            continue
        meta = rec.partition(b"\t")[0].split()
        if len(meta) == 4 and meta[1] == b"blob":
            files += 1
            size += int(meta[3])
    return files, size


def _review_fd(ws_dir: Path) -> int:
    """fd của `ws_dir/review`, đi từng cấp từ STATE: STATE → workspaces → <workspace> → review. Hộp ghi được cả
    `STATE/workspaces`, nên mỗi cấp mở không theo symlink và phải thuộc người dùng này. `review` chưa có thì tạo."""
    try:
        fd = _walk(ws_dir.parent.parent, (ws_dir.parent.name, ws_dir.name))
        try:
            try:
                os.mkdir("review", 0o755, dir_fd=fd)
            except FileExistsError:
                pass
            return _open_owned("review", fd)
        finally:
            os.close(fd)
    except OSError:
        raise Refused("the workspace directory is not safe") from None


def _git_out(source: Path, *args: str) -> bytes:
    p = rundir._git(source, *args)
    if not rundir._ok(p):
        raise rundir.RunDirError("reading the run branch failed")
    return p.stdout


def _swap(item: str, new_fd: int, review_fd: int, priv: int, trash: list[str]) -> None:
    """Dời `review/<item>` cũ (bất kể loại: thư mục, tệp, symlink) sang PRIVATE, rồi đổi tên bản mới vào chỗ. Đổi tên
    bản mới hỏng thì trả bản cũ về chỗ (cố gắng), để `review/` không mất mục đó."""
    old = f"old-{secrets.token_hex(8)}"
    try:
        os.rename(item, old, src_dir_fd=review_fd, dst_dir_fd=priv)
    except FileNotFoundError:
        old = ""
    try:
        os.rename(item, item, src_dir_fd=new_fd, dst_dir_fd=review_fd)
    except OSError:
        if old:
            try:
                os.rename(old, item, src_dir_fd=priv, dst_dir_fd=review_fd)
                old = ""
            except OSError:
                pass
        raise
    finally:
        if old:
            trash.append(old)


def _drop_others(review_fd: int, keep: set[str], priv: int, trash: list[str]) -> None:
    """Dời mọi mục của `review/` ngoài `keep` sang PRIVATE (rename không đi theo symlink). Dời hết những gì dời được
    rồi mới báo mục không dời được: tên các mục đó vào sổ cổng (`log_extra`), không vào câu trả lời cho hộp."""
    stuck = []
    for item in os.listdir(review_fd):
        if item in keep:
            continue
        old = f"old-{secrets.token_hex(8)}"
        try:
            os.rename(item, old, src_dir_fd=review_fd, dst_dir_fd=priv)
        except FileNotFoundError:
            continue
        except OSError:
            stuck.append(item)
        else:
            trash.append(old)
    if stuck:
        e = Refused("an old review copy could not be removed")
        e.log_extra = {"entry": runs.plain_line(", ".join(stuck))[:200]}
        raise e


def snapshot(entry: dict, ws_dir: Path) -> dict:
    """Ghi `review/<repo>/` (nội dung đúng commit đầu nhánh run), `review/<repo>.diff` (base..head, tối đa `DIFF_MAX`
    byte rồi dòng `[cut]`) và `review/<repo>.commits` (tối đa `rundir.LIST_MAX` commit mới nhất; chạm trần thì thêm dòng
    `[cut]`: có thể còn nữa) cho mọi repo của run.

    Mọi thứ được dựng trong `PRIVATE/<run>.d/export-<ngẫu nhiên>` trước; chỉ khi cả bộ dựng xong mới đổi chỗ vào
    `review/`: bản cũ đổi tên sang PRIVATE (rename không đi theo symlink: một symlink chỉ bị dời đi) rồi mới bị xoá ở
    đó, bản mới đổi tên vào chỗ (R28). Hỏng hay quá trần giữa chừng: `review/` như cũ, bản dựng dở bị xoá.

    Sau khi bản mới đã vào chỗ, mọi mục khác trong `review/` (bản của repo ngoài run này) cũng dời đi như vậy. Mục
    không dời được thì việc hỏng: người soát không được đọc nó như bản hiện tại."""
    host, run_id = entry["host"], entry["run_id"]
    if not isinstance(entry.get("workspace"), str) or not rundir._NAME.fullmatch(entry["workspace"]):
        raise Refused("the workspace directory is not safe")
    table = rundir.heads(Path(host["run_dir"]), host["repos"], host["branch"])
    plan = []
    for name, spec in host["repos"].items():
        row, source = table[name], Path(spec["source"])
        if row["head"] is None:
            raise Refused(f"the run branch is missing in {name}")
        files, size = _tree_size(source, row["head"])
        if files > SNAPSHOT_MAX_FILES or size > SNAPSHOT_MAX_BYTES:
            raise Refused(f"snapshot too large in {name}")
        plan.append((name, source, row))
    priv = _run_private(run_id)
    work = f"export-{secrets.token_hex(8)}"
    trash: list[str] = []
    try:
        os.mkdir(work, 0o700, dir_fd=priv)
        wfd = _open_owned(work, priv)
        try:
            repos = {}
            for name, source, row in plan:
                base, head = row["base"], row["head"]
                os.mkdir(name, 0o755, dir_fd=wfd)
                tfd = _open_owned(name, wfd)
                try:
                    exported = rundir.export_tree(source, head, tfd)
                finally:
                    os.close(tfd)
                diff = _git_out(source, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/",
                                "--dst-prefix=b/", base, head)
                if len(diff) > DIFF_MAX:
                    diff = diff[:DIFF_MAX] + b"\n[cut]\n"
                _write_new(wfd, f"{name}.diff", diff)
                changed = _git_out(source, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only",
                                   "-z", base, head)
                commits = [runs.plain_line(c) for c in row["commits"]]
                if len(commits) >= rundir.LIST_MAX:
                    commits.append("[cut]")
                _write_new(wfd, f"{name}.commits", "".join(c + "\n" for c in commits).encode())
                repos[name] = {"base": base, "head": head,
                               "files_changed": sum(1 for f in changed.split(b"\0") if f),
                               "uncommitted": [runs.plain_line(f) for f in row["uncommitted"]],
                               "symlinks": [runs.plain_line(f) for f in exported["symlinks"]][:rundir.LIST_MAX],
                               "submodules": [runs.plain_line(f) for f in exported["submodules"]][:rundir.LIST_MAX]}
            rfd = _review_fd(ws_dir)
            try:
                mine = [item for name, _, _ in plan for item in (name, f"{name}.diff", f"{name}.commits")]
                for item in mine:
                    _swap(item, wfd, rfd, priv, trash)
                _drop_others(rfd, set(mine), priv, trash)
            finally:
                os.close(rfd)
        finally:
            os.close(wfd)
    finally:
        for leftover in [work, *trash]:
            _remove_tree(priv, leftover)
        os.close(priv)
    return {"repos": repos}


# ---------------------------------------------------------------- check

def _signal_group(pgid: int, sig: int) -> bool:
    """Gửi `sig` cho nhóm; False khi nhóm không còn ai."""
    try:
        os.killpg(pgid, sig)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _end_group(pgid: int, reap: Callable[[], object], first: int, grace: float) -> None:
    """Gửi `first` cho cả nhóm `pgid`, chờ tới `grace` giây cho nhóm trống, rồi SIGKILL phần còn lại. `reap` gặt
    trưởng nhóm (con của cổng) mà không chặn: tiến trình xác sống vẫn tính là thành viên. Nhóm giữ nguyên mã của nó
    chừng nào còn thành viên, nên mã đó không bị dùng lại cho ai khác. Tiến trình tự tách nhóm (`setsid`) không bị
    với tới ở đây: việc `claude` quét chúng bằng `_sweep_cgroup` trước khi nhả khoá chuỗi."""
    if not _signal_group(pgid, first):
        reap()
        return
    end = time.monotonic() + grace
    while time.monotonic() < end:
        reap()
        if not _signal_group(pgid, 0):
            return
        time.sleep(0.05)
    _signal_group(pgid, signal.SIGKILL)


def _stop_group(p: subprocess.Popen, grace: float) -> None:
    """SIGTERM cả nhóm của `p`, chờ tới `grace` giây, rồi SIGKILL phần còn lại (`_end_group`)."""
    _end_group(p.pid, p.poll, signal.SIGTERM, grace)
    p.wait()


def _pump(sel: selectors.BaseSelector, fd: int, tail: bytearray, timeout: float) -> bool:
    """Đọc phần có sẵn của ống ra vào `tail` (chỉ giữ phần cuối). False khi ống đã đóng."""
    for _ in sel.select(max(0.0, timeout)):
        try:
            chunk = os.read(fd, 65536)
        except BlockingIOError:
            return True
        if not chunk:
            sel.unregister(fd)
            return False
        tail += chunk
        del tail[:-OUTPUT_TAIL * 4]
    return True


def _checked_head(worktree: Path, branch: str) -> str | None:
    """Commit mà worktree đang đứng, chỉ khi đó cũng là đầu nhánh `branch` của run; mọi trường hợp khác (worktree rời
    nhánh, nhánh mất, git hỏng hay quá hạn) là None: không biết lệnh kiểm chạy trên commit nào."""
    p = rundir._git(worktree, "rev-parse", "HEAD", f"refs/heads/{branch}", timeout=HEAD_TIMEOUT)
    shas = p.stdout.decode("ascii", "replace").split() if rundir._ok(p) else []
    return shas[0] if len(shas) == 2 and shas[0] == shas[1] and rundir._HEX40.fullmatch(shas[0]) else None


def _new_scratch(entry: dict, cmd: str) -> scratch.Scratch | None:
    """Thư mục tạm riêng của lần chạy này, None khi `check_scratch` không được bật, hay `scratch.Refusal`. Cấu hình không
    đọc được là từ chối: không biết người vận hành có bật hay không. Dòng sổ ghi ngay khi tạo, để cổng chết giữa chừng
    vẫn có dấu vết của thư mục bị bỏ lại."""
    try:
        p = scratch.policy(gateway._raw_config())
    except (OSError, ValueError, RecursionError):
        raise scratch.Refusal("scratch_refused", "gateway.json or its check_scratch section is not valid") from None
    if p is None:
        return None
    s = scratch.allocate(p, cmd, (STATE, runs.RUNS_ROOT))
    log_job("scratch", entry["run_id"], "", None, 0.0, scratch=s.name, state="allocated", free=s.before)
    return s


def _settle_scratch(s: scratch.Scratch, run_id: str, step: str, swept: bool) -> None:
    """Xoá thư mục tạm của đúng lần chạy này, chỉ khi lệnh trả 0, nhóm của nó đã hết, cgroup của unit được chứng minh là
    trống (`swept`) và tên vẫn là đúng thư mục đã tạo. Mọi trường hợp khác giữ lại, kèm lý do trong sổ. Chạy SAU khi nhả
    khoá chuỗi: `finalize` chỉ chờ khoá đó một lúc. Xoá qua fd giữ từ lúc tạo, nên không chạm được thư mục nào khác."""
    t0, why = time.monotonic(), None
    try:
        if not s.passed:
            why = "check_not_passed"
        elif not swept or not _group_gone(s.pid):
            why = "processes_not_proven_gone"
        elif not s.in_place():
            why = "directory_replaced"
        else:
            dev = os.fstat(s.fd).st_dev
            if all([_remove_tree(s.fd, name, 1, dev) for name in os.listdir(s.fd)]):
                os.rmdir(s.name, dir_fd=s.root_fd)
            else:
                why = "removal_incomplete"
    except OSError:
        why = "removal_incomplete"
    finally:
        s.close()
    log_job("scratch", run_id, step, None, round(time.monotonic() - t0, 3), scratch=s.name,
            state="kept" if why else "removed", **({"reason": why} if why else {}))


def _free(s: scratch.Scratch) -> dict | None:
    try:
        return scratch.free(s.fd)
    except (OSError, ValueError):
        return None


def check(entry: dict, repo: str, still: Callable[[], bool] = lambda: True,
          held: list[scratch.Scratch] | None = None) -> dict:
    """Chạy lệnh kiểm đã duyệt của `repo` (sổ run, `host.checks`, Quyết định R14) bằng `/bin/sh -c` trong worktree,
    nhóm tiến trình riêng, env `claude_env` theo mức giao của run (`deliver_level`). Quá hạn: SIGTERM cả nhóm, SIGKILL
    sau `KILL_GRACE`. Như `_relay`, mỗi `WATCH_EVERY` giây hỏi `still()` (run còn chạy, client còn nối); sai thì dừng
    nhóm như quá hạn và trả `ended: True`, để `finalize` (đang chờ khoá chuỗi) không chốt khi lệnh còn chạy. Xong (hay quá hạn) thì mọi tiến trình còn lại của nhóm cũng bị dừng như vậy; tiến trình tự tách
    nhóm chỉ được chờ thêm một giây để lấy đầu ra. Đầu ra qua `runs.plain` (giữ xuống dòng) trước khi về hộp.
    `head_before`, `head_after`: `_checked_head` ngay trước và ngay sau lệnh, dưới cùng khoá chuỗi.

    Khi `check_scratch` được bật, lệnh chạy với TMPDIR, TEMP, TMP là thư mục riêng, và trả lời có thêm `scratch` (chỗ cần,
    chỗ trống trước và sau; hiệu hai số không phải đỉnh đã dùng). Không đủ chỗ hay không hợp lệ thì lệnh KHÔNG chạy: trả
    lời có `refused` và `exit_code` null. Thư mục được đưa vào `held` cho người gọi dọn (`_settle_scratch`)."""
    host = entry["host"]
    if not isinstance(repo, str) or repo not in host["repos"]:
        raise Refused("unknown repository")
    if repo not in host["checks"]:
        raise Refused("no check command for this repository")
    cmd, timeout = host["checks"][repo]
    worktree = Path(host["run_dir"]) / repo
    head_before = _checked_head(worktree, host["branch"])
    t0 = time.monotonic()
    env = claude_env(os.environ, None, deliver_level(entry))
    try:
        own = _new_scratch(entry, cmd)
    except scratch.Refusal as e:
        return {"exit_code": None, "output": f"{e}; the check did not start", "seconds": round(time.monotonic() - t0, 3),
                "timed_out": False, "ended": False, "head_before": head_before,
                "head_after": _checked_head(worktree, host["branch"]), "refused": e.code, "scratch": e.figures}
    if own is not None:
        env.update(dict.fromkeys(scratch.ENV, own.path))
        if held is not None:
            held.append(own)
        t0 = time.monotonic()                   # hạn của lệnh không trả cho phép đo
    p = subprocess.Popen(["/bin/sh", "-c", cmd], cwd=worktree, env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    fd = p.stdout.fileno()
    os.set_blocking(fd, False)
    sel = selectors.DefaultSelector()
    sel.register(fd, selectors.EVENT_READ)
    tail = bytearray()
    open_, timed_out, ended = True, False, False
    try:
        deadline, next_watch = t0 + timeout, t0 + WATCH_EVERY
        while p.poll() is None:
            left = deadline - time.monotonic()
            if left <= 0:
                timed_out = True
                break
            if time.monotonic() >= next_watch:
                if not still():
                    ended = True
                    break
                next_watch = time.monotonic() + WATCH_EVERY
            left = min(left, max(0.0, next_watch - time.monotonic()))
            if open_:
                open_ = _pump(sel, fd, tail, min(left, 0.5))
            else:
                time.sleep(min(left, 0.05))
        code = p.returncode
        _stop_group(p, KILL_GRACE)
        end = time.monotonic() + 1.0
        while open_ and time.monotonic() < end:
            open_ = _pump(sel, fd, tail, end - time.monotonic())
    finally:
        sel.close()
        p.stdout.close()
        if p.poll() is None:
            _signal_group(p.pid, signal.SIGKILL)
            p.wait()
    output = runs.plain(tail.decode("utf-8", "replace"))[-OUTPUT_TAIL:]   # ESC, BEL, đảo chiều chữ hiện thành \\uXXXX
    reply = {"exit_code": None if timed_out or ended else code, "output": output,
             "seconds": round(time.monotonic() - t0, 3), "timed_out": timed_out, "ended": ended,
             "head_before": head_before, "head_after": _checked_head(worktree, host["branch"])}
    if own is not None:
        own.pid, own.passed = p.pid, reply["exit_code"] == 0
        reply["scratch"] = {"name": own.name, "need": own.need, "before": own.before, "after": _free(own)}
    return reply


# ---------------------------------------------------------------- finish, claude

def finish_args(header: dict) -> tuple[bool | None, bool]:
    """(`keep`, `question`) của header finish: `keep` là bool hay vắng, `question` là bool hay vắng (vắng = False)."""
    keep, question = header.get("keep"), header.get("question", False)
    if (keep is not None and type(keep) is not bool) or type(question) is not bool:
        raise Refused("bad request")
    return keep, question


def finish(entry: dict, keep: bool | None, now: float | None = None, question: bool = False) -> dict:
    """`finalize.finalize` của run, trả bảng rút gọn như ra ChatGPT (`gateway._host_final`: không đường dẫn bản ghi
    phiên, tệp ghi nhớ chỉ còn số, khoá cấu hình chỉ còn tên đã lọc), vì trả lời này vào ~/results và tới người soát.
    Bảng đủ nằm trong sổ cho `finish` ở máy. Gọi `finalize` KHÔNG giữ khoá chuỗi (xem docstring module).

    Run được duyệt với `advice` có thêm `writer_settled`: sai khi một phiên chưa được chứng minh là đã dừng, lượt hỏi còn
    dở, bằng chứng chưa bền, hay còn ai giữ khoá chuỗi. Khi đó vẫn chốt, luôn giữ worktree, và kịch bản không được coi run
    là `approved`. `finalized_at` được ghi trước khi xác nhận: không phiên nào bắt đầu được giữa lúc xác nhận và lúc chốt."""
    now = time.time() if now is None else now
    settled = True
    if advisory.enabled(entry):
        with runs.lock(gateway.BOOK):
            row = runs.book_read(gateway.BOOK, entry["run_id"])
            if row is not None and row["host"].get("finalized_at") is None:
                runs.book_update(gateway.BOOK, entry["run_id"], finalized_at=now)
        with finalize.chain_lock(entry["chain"], FINISH_WAIT) as got:
            try:
                if not got:
                    raise Refused("an executor session of this run is still running")
                _advice(lambda: advisory.pending(PRIVATE, entry))
            except Refused:
                settled, keep = False, True
    final = gateway._host_final(finalize.finalize(gateway.BOOK, entry["run_id"], keep_worktrees=keep, now=now,
                                                  result_of=gateway._result_file, question=question))
    return final | ({"writer_settled": settled} if advisory.enabled(entry) else {})


def _size(v: object) -> bool:
    return type(v) is int and 1 <= v <= 65535


class _BadFrame(Exception):
    """Khung sai dạng từ client: phiên kết thúc."""


def _set_size(fd: int, rows: int, cols: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def _spawn(session: dict) -> tuple[int, int]:
    """`pty.fork()`: con là trưởng phiên và trưởng nhóm, pty là terminal điều khiển của nó. Kích thước đặt TRONG con
    trước `execve`, nên claude thấy đúng kích thước ngay từ đầu. Python bỏ qua SIGPIPE và SIGXFSZ; trả về mặc định để
    claude không thừa hưởng. Con đóng mọi fd từ 3 trở lên trước `execve`: kết nối systemd đưa ở fd 3 (LISTEN_FDS)
    không có O_CLOEXEC, và claude không được giữ nó (giả khung `X` tới hộp) hay khoá chuỗi."""
    pid, master = pty.fork()
    if pid == 0:                                        # con: không bao giờ quay lại mã của cổng
        try:
            for sig in (signal.SIGPIPE, signal.SIGXFSZ):
                signal.signal(sig, signal.SIG_DFL)
            _set_size(0, session["rows"], session["cols"])
            os.chdir(session["cwd"])
            os.closerange(3, os.sysconf("SC_OPEN_MAX"))
            os.execve(session["argv"][0], session["argv"], session["env"])
        except BaseException:   # noqa: BLE001
            pass
        os._exit(127)
    return pid, master


def _frames(inbuf: bytearray, to_pty: bytearray, master: int) -> None:
    """Tách các khung trọn vẹn trong `inbuf`: `D` vào `to_pty`, `W` đổi kích thước pty. Khung khác loại, `W` sai cỡ
    hay khung quá `FRAME_MAX` là `_BadFrame`."""
    while len(inbuf) >= FRAME.size:
        kind, n = FRAME.unpack_from(inbuf)
        if n > FRAME_MAX:
            raise _BadFrame
        if len(inbuf) < FRAME.size + n:
            return
        payload = bytes(inbuf[FRAME.size:FRAME.size + n])
        del inbuf[:FRAME.size + n]
        if kind == b"D":
            to_pty += payload
        elif kind == b"W" and n == 4:
            rows, cols = struct.unpack(">HH", payload)
            if rows and cols:
                _set_size(master, rows, cols)
        else:
            raise _BadFrame


def _want(sel: selectors.BaseSelector, obj, mask: int) -> None:
    try:
        key = sel.get_key(obj)
    except KeyError:
        if mask:
            sel.register(obj, mask)
        return
    if not mask:
        sel.unregister(obj)
    elif key.events != mask:
        sel.modify(obj, mask)


def _send_all(conn: socket.socket, data: bytes, seconds: float) -> None:
    """Gửi hết `data` trong tối đa `seconds` giây; client không đọc thì bỏ (cổng không bao giờ treo vì client)."""
    try:
        conn.settimeout(seconds)
        conn.sendall(data)
    except OSError:
        pass


def _drain(master: int, to_conn: bytearray) -> None:
    """Đọc nốt màn hình sau khi claude thoát: tới khi pty im `DRAIN_QUIET` giây, đóng, hay quá `DRAIN_MAX` giây (một
    tiến trình nền còn giữ pty và in mãi không giữ được phiên)."""
    end = time.monotonic() + DRAIN_MAX
    while (left := end - time.monotonic()) > 0:
        try:
            ready, _, _ = select.select([master], [], [], min(left, DRAIN_QUIET))
            if not ready:
                return
            data = os.read(master, 65536)
        except BlockingIOError:
            continue
        except OSError:                                 # EIO: không còn ai giữ đầu pty kia
            return
        if not data:
            return
        to_conn += _frame(b"D", data)


def _closed(conn: socket.socket) -> bool:
    """Client đã đóng hẳn kết nối (POLLHUP/POLLERR). Đóng riêng chiều gửi (POLLRDHUP) không tính: client được phép gửi
    xong yêu cầu rồi chỉ chờ trả lời."""
    p = select.poll()
    p.register(conn, 0)
    return any(ev & (select.POLLHUP | select.POLLERR) for _, ev in p.poll(0))


def _hung_up(conn: socket.socket) -> bool:
    """Client đã đóng (hay đóng chiều gửi) dù còn chữ chưa đọc trong socket: POLLRDHUP/POLLHUP/POLLERR, không chờ."""
    p = select.poll()
    p.register(conn, select.POLLRDHUP)
    return any(ev & (select.POLLRDHUP | select.POLLHUP | select.POLLERR) for _, ev in p.poll(0))


def _unit_cgroup() -> Path | None:
    """Thư mục cgroup v2 của tiến trình này, chỉ khi nó CHÍNH LÀ cổng (`_GATE`, do `main()` đặt) và nằm trong một instance
    `agent-bridge-exec@*.service`; khác thì None. Mọi con cháu của cổng (lệnh kiểm, Bash của người làm, kể cả bộ test
    này chạy trong đó) cũng nằm trong cgroup ấy, nên chỉ tên cgroup thì không đủ: chúng sẽ giết chính cổng."""
    if not _GATE:
        return None
    try:
        lines = SELF_CGROUP.read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        if line.startswith("0::/") and UNIT_CGROUP.fullmatch(line.rsplit("/", 1)[-1]):
            return CGROUP_ROOT / line[4:]
    return None


def _cgroup_others(cg: Path, me: int) -> list[int]:
    """Mọi pid khác `me` trong cgroup `cg` VÀ mọi cgroup con của nó (cgroup v2 chỉ liệt kê pid ở cgroup của chính nó;
    người dùng sở hữu cây `user@.service` nên tạo được cgroup con). Không đọc được thì ném lỗi (OSError, ValueError)."""
    files = [cg / "cgroup.procs", *(f for f in cg.rglob("cgroup.procs") if f.parent != cg)]
    return sorted({int(x) for f in files for x in f.read_text().split()} - {me})


def _sweep_cgroup(info: dict, late: Callable[[], None]) -> bool:
    """True: đã đọc được cgroup của unit cổng (và mọi cgroup con) và nó chỉ còn cổng. False: KHÔNG quét gì (không phải
    cổng, không phải unit, hay `/proc/self/cgroup` không đọc được), nên không chứng minh được gì; trả về ngay.

    SIGKILL mọi tiến trình khác rồi đọc lại mỗi 0,05 s. Tiến trình tự tách nhóm (`setsid`, fork kép) sống qua
    killpg của `_relay`, còn `KillMode` của unit chỉ giết chúng SAU khi cổng thoát, tức là sau khi khoá chuỗi đã nhả
    (R40); nên người gọi giữ khoá trong lúc quét. Không bao giờ bỏ cuộc: thoát cũng nhả flock. Quá `SWEEP_MAX` thì gọi
    `late()` một lần (ghi dòng sổ của cổng để finalize vẫn thấy phiên) rồi quét tiếp; `RuntimeMaxSec` của unit chặn
    trên, và finalize thôi chờ ở `FINALIZE_WAIT` với kết quả "người làm còn chạy". `cgroup.procs` không đọc được thì
    coi là CHƯA trống (ghi tên lớp lỗi vào `info`)."""
    cg = _unit_cgroup()
    if cg is None:
        return False
    me, end, warned = os.getpid(), time.monotonic() + SWEEP_MAX, False
    while True:
        try:
            others: list[int] | None = _cgroup_others(cg, me)
        except (OSError, ValueError) as e:
            info.setdefault("sweep_error", type(e).__name__)
            others = None
        if others == []:
            return True
        if not warned and time.monotonic() >= end:
            warned = True
            info["sweep"] = "late"
            late()
        for pid in others or ():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.05)


def _relay(conn: socket.socket, session: dict, *, now: Callable[[], float]) -> int:
    """Chạy claude trên một pty và chuyển khung hai chiều tới khi một trong bốn việc xảy ra:
    - claude thoát: gửi nốt màn hình, khung `X` (mã thoát), rồi dừng phần còn lại của nhóm;
    - client đóng kết nối (EOF hay lỗi): dừng cả nhóm;
    - mỗi `WATCH_EVERY` giây đọc lại dòng sổ (không lấy khoá sổ): run đã chốt, quá `running_until` hay dòng sổ mất thì
      gửi khung `E` "the run has ended" rồi dừng cả nhóm;
    - khung sai dạng: khung `E` "bad request", dừng cả nhóm.
    "Dừng cả nhóm": SIGHUP, chờ `KILL_GRACE`, SIGKILL (`_end_group`). Hàm chỉ trả về khi nhóm đã trống (hay đã
    SIGKILL); tiến trình đã tự tách nhóm thì `run_claude` quét bằng `_sweep_cgroup` trước khi nhả khoá chuỗi. Khi đầu
    vào cho claude đầy (`BUF_CAP`), cổng thôi đọc kết nối nhưng vẫn hỏi poll xem client đã đóng chưa. Trả mã thoát của
    claude (âm: chết vì tín hiệu)."""
    pid, master = _spawn(session)
    session["pid"] = pid
    status: list[int] = []

    def reap(block: bool = False) -> None:
        if status:
            return
        try:
            done, st = os.waitpid(pid, 0 if block else os.WNOHANG)
        except ChildProcessError:
            status.append(-signal.SIGKILL)
            return
        if done:
            status.append(os.waitstatus_to_exitcode(st))

    sel = selectors.DefaultSelector()
    try:
        os.set_blocking(master, False)
        conn.setblocking(False)
        inbuf, to_pty, to_conn = bytearray(session.get("pending", b"")), bytearray(), bytearray()
        master_open, end = True, ""
        next_watch = time.monotonic() + WATCH_EVERY
        while not end:
            try:
                _frames(inbuf, to_pty, master)
            except _BadFrame:
                end = "bad"
                break
            _want(sel, conn, (selectors.EVENT_READ if len(to_pty) < BUF_CAP else 0)
                  | (selectors.EVENT_WRITE if to_conn else 0))
            _want(sel, master, ((selectors.EVENT_READ if len(to_conn) < BUF_CAP else 0)
                                | (selectors.EVENT_WRITE if to_pty else 0)) if master_open else 0)
            if len(to_pty) >= BUF_CAP and _hung_up(conn):     # không đọc nữa thì EOF không bao giờ tới recv
                end = "client"
                break
            for key, ev in sel.select(max(0.0, min(next_watch - time.monotonic(), REAP_EVERY))):
                if key.fileobj is conn:
                    if ev & selectors.EVENT_READ:
                        try:
                            data = conn.recv(65536)
                        except BlockingIOError:
                            data = None
                        except OSError:
                            data = b""
                        if data == b"":
                            end = end or "client"
                        elif data:
                            inbuf += data
                    if ev & selectors.EVENT_WRITE and to_conn:
                        try:
                            del to_conn[:conn.send(to_conn)]
                        except BlockingIOError:
                            pass
                        except OSError:
                            end = end or "client"
                else:                                   # master
                    if ev & selectors.EVENT_READ:
                        try:
                            data = os.read(master, 65536)
                        except BlockingIOError:
                            data = None
                        except OSError:                 # EIO: claude và con của nó đã đóng pty
                            data = b""
                        if data == b"":
                            master_open = False
                        elif data:
                            to_conn += _frame(b"D", data)
                    if ev & selectors.EVENT_WRITE and to_pty and master_open:
                        try:
                            del to_pty[:os.write(master, to_pty)]
                        except BlockingIOError:
                            pass
                        except OSError:
                            master_open = False
            reap()
            if status:
                end = "exited"
            if not end and time.monotonic() >= next_watch:
                try:
                    authorise(session["run_id"], "claude", now())
                except Refused:
                    end = "ended"
                next_watch = time.monotonic() + WATCH_EVERY
        if end == "exited":
            if master_open:
                _drain(master, to_conn)
            _send_all(conn, bytes(to_conn) + _frame(b"X", struct.pack(">i", status[0])), KILL_GRACE)
        elif end in ("ended", "bad"):                  # phần màn hình còn đợi đi trước: không cắt đôi một khung D
            why = b"the run has ended" if end == "ended" else b"bad request"
            _send_all(conn, bytes(to_conn) + _frame(b"E", why), END_SEND)
    finally:
        sel.close()
        _end_group(pid, reap, signal.SIGHUP, KILL_GRACE)
        reap(block=True)
        os.close(master)
        try:
            conn.settimeout(HEADER_TIMEOUT)
        except OSError:
            pass
    return status[0] if status else -signal.SIGKILL


def _group_gone(pid: object) -> bool:
    """Nhóm tiến trình của phiên không còn thành viên nào. Tiến trình vừa bị SIGKILL cần một lúc để được gặt."""
    end = time.monotonic() + GROUP_WAIT
    while type(pid) is int:
        if not _signal_group(pid, 0):
            return True
        if time.monotonic() >= end:
            break
        time.sleep(0.05)
    return False


def _advice(work: Callable[[], object]) -> object:
    """Mọi lời từ chối của lượt hỏi ra hộp là một câu cố định cùng mã của nó."""
    try:
        return work()
    except (CheckpointError, QuestionError) as e:
        raise Refused(f"the advice turn was refused ({e.code})") from None
    except advisory.AdviceError as e:
        raise Refused(f"the advice turn was refused ({e.args[0]})") from None


def advice_job(entry: dict, header: dict, ws_dir: Path) -> dict:
    """Việc `ask`, `advise` hay `recover`. Header chỉ có bước và chữ (`recover`: chỉ bước): vai, attempt, chuỗi,
    generation, digest đều do cổng đặt, nên khoá lạ (một vai hay quyền tự khai) làm cả yêu cầu bị từ chối."""
    if header["job"] == "recover":
        if header.keys() != {"v", "job", "run_id", "step"}:
            raise Refused("bad request")
        return _advice(lambda: advisory.recover(PRIVATE, entry, header["step"], lambda: snapshot(entry, ws_dir)))
    key = "question" if header["job"] == "ask" else "text"
    if header.keys() != {"v", "job", "run_id", "step", key} or not isinstance(header[key], str):
        raise Refused("bad request")
    if key == "question":
        return _advice(lambda: advisory.ask(PRIVATE, entry, header["step"], header[key], lambda: snapshot(entry, ws_dir)))
    return _advice(lambda: advisory.advise(PRIVATE, entry, header["step"], header[key]))


def _claim_step(run_id: str, step: str, entry: dict) -> None:
    """I3: mỗi run tối đa 1 (`propose`) + `max_rounds` đã duyệt (`implement-1..N`) phiên người làm, mỗi bước một lần.
    Hộp (không bị giới hạn khi run là `host`) gõ được mọi thứ vào phiên người làm thay Linh, nên số phiên nó mở được
    phải là số bước Linh đã duyệt. Bước được ghi bằng một tệp tạo O_EXCL trong `PRIVATE/<run>.d` (hộp không thấy),
    trong khoá chuỗi, ngay trước khi phiên chạy: không đua, và không đọc sổ của cổng (sổ chỉ ghi sau khi nhả khoá).
    Run khôi phục một lượt hỏi (AB-QA2B) để dấu ở thư mục của CHUỖI, nơi run đầu đã để: mỗi bước một phiên trên cả chuỗi.

    Chỉ trả về khi dấu đã bền (AB-QA2A-R2): fsync tệp, thư mục của nó và mọi thư mục cha tới STATE (gốc tin cậy), rồi
    mọi tên trên đường đó vẫn trỏ đúng thứ đã fsync. Hỏng thì từ chối và không mở phiên; dấu đã tạo thì để nguyên, không
    xoá, không thử lại. Cái giá: một bước chết sau khi có dấu không chạy lại được (CAO `resume` một run host không được
    dùng, xem tài liệu)."""
    rounds = (entry.get("inputs") or {}).get("max_rounds")
    allowed = {"propose"} | ({f"implement-{n}" for n in range(1, rounds + 1)} if type(rounds) is int else set())
    if step not in allowed:
        raise Refused("step is outside the approved rounds")
    home = entry["chain"] if advisory.enabled(entry) else run_id        # run đầu của chuỗi: hai mã là một
    os.close(_run_private(home))                                # tạo các thư mục khi chưa có
    names = (*(PRIVATE / f"{home}.d").relative_to(STATE).parts, f"step-{step}.claimed")
    fds: list[int] = []                                         # STATE, từng thư mục dưới nó, rồi tệp dấu
    try:
        fds.append(_open_owned(STATE))
        for name in names[:-1]:
            fds.append(_open_owned(name, fds[-1]))
        try:
            fds.append(os.open(names[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600,
                               dir_fd=fds[-1]))
        except FileExistsError:
            raise Refused("this step already had an executor session") from None
        for fd in reversed(fds):
            os.fsync(fd)
        for parent, name, fd in zip(fds, names, fds[1:]):
            named, held = os.stat(name, dir_fd=parent, follow_symlinks=False), os.fstat(fd)
            if (named.st_dev, named.st_ino) != (held.st_dev, held.st_ino):
                raise OSError("claim path changed")
        if not stat.S_ISREG(named.st_mode) or named.st_uid != os.getuid() or named.st_nlink != 1 or named.st_mode & 0o077:
            raise OSError("claim is not a private regular file")
    except OSError:
        raise Refused("the step claim is not durable; no session was started") from None
    finally:
        for fd in fds:
            os.close(fd)


def run_claude(conn: socket.socket, header: dict, entry: dict, *, now: Callable[[], float], info: dict,
               pending: bytes = b"", late: Callable[[int | None], None] = lambda code: None) -> int:
    """Phần kiểm của việc `claude`, rồi `_relay`. Kiểm header, bước, terminal và argv trước (không tác dụng phụ); rồi
    giành khoá chuỗi (một phiên người làm mỗi chuỗi, R40), đọc lại sổ, chép lời nhắc, dựng môi trường. Khoá chỉ nhả khi
    nhóm của phiên đã chết VÀ cgroup của unit chỉ còn cổng (`_sweep_cgroup`, không bao giờ bỏ cuộc; `late(mã thoát)`
    ghi dòng sổ sớm khi quét lâu). `info` nhận các trường cho sổ của cổng.

    Chỉ khi run được duyệt với `advice`: phiên kết thúc mà cả hai điều đó được CHỨNG MINH thì có biên nhận
    (`advisory.record_settled`), ghi trước khi nhả khoá; `settled` trong sổ cổng nói có hay không. Không có thì mã thoát
    của phiên vẫn như thường (khung `X` đã gửi), nhưng `advisory.pending` chặn mọi phiên, `snapshot` và `check` sau nó. Chuỗi
    đang có lượt hỏi dở thì chỉ nhận đúng phiên nối tiếp của nó."""
    argv, rows, cols, term = header.get("argv"), header.get("rows"), header.get("cols"), header.get("term")
    if not (isinstance(argv, list) and all(isinstance(a, str) for a in argv) and _size(rows) and _size(cols)
            and (term is None or isinstance(term, str))):
        raise Refused("bad request")
    step, terminal = header.get("step"), header.get("terminal")
    if not isinstance(step, str) or not EXECUTOR_STEP.fullmatch(step):
        raise Refused("step not allowed")
    if not isinstance(terminal, str) or not TERMINAL.fullmatch(terminal):
        raise Refused("terminal not allowed")
    binary = CLAUDE.expanduser().resolve()
    if not binary.is_file():
        raise Refused("claude is not installed")
    run_id = entry["run_id"]
    prompt_dir = PRIVATE / f"{run_id}.d"
    approved = entry.get("inputs") if isinstance(entry.get("inputs"), dict) else {}
    host = entry["host"]     # repo và thư mục run không đổi sau khi ghi sổ, nên đọc trước khoá là đủ
    others = [Path(host["run_dir"]) / n for n in sorted(host["repos"]) if n != host["primary"]]
    full = build_argv(argv, claude=binary, prompt_copy=prompt_dir / f"{terminal}.prompt", terminal_id=terminal,
                      model=str(approved.get("executor_model") or ""), effort=str(approved.get("executor_effort") or ""),
                      add_dirs=others)
    with finalize.chain_lock(entry["chain"], CLAIM_WAIT) as got:
        if not got:
            raise Refused("another executor session of this run is still alive")
        entry = authorise(run_id, "claude", now())
        copy_prompt(STATE, terminal, prompt_dir)
        answered = _advice(lambda: advisory.pending(PRIVATE, entry, step))
        _claim_step(run_id, step, entry)
        entry = authorise(run_id, "claude", now())      # fsync dấu có thể lâu: `finish` chen vào thì không mở phiên
        attempt = _advice(lambda: advisory.attempt_id(entry, step)) or f"{step}-{secrets.token_hex(8)}"
        owner = _advice(lambda: advisory.resume(PRIVATE, entry, step, answered, attempt)) if answered else None
        env = claude_env(os.environ, term, deliver_level(entry))    # dòng sổ vừa đọc lại trong khoá chuỗi
        sid = full[full.index("--session-id") + 1]
        version = binary.name if _VERSION.fullmatch(binary.name) else "unknown"
        info.update(session_id=sid, claude_version=version, terminal_id=terminal, env=sorted(env))
        host = entry["host"]
        session = {"argv": full, "env": env, "cwd": Path(host["run_dir"]) / host["primary"],
                   "rows": rows, "cols": cols, "session_id": sid, "terminal_id": terminal,
                   "claude_version": version, "run_id": run_id, "chain": entry["chain"], "pending": pending}
        rc, swept = None, False
        try:
            rc = _relay(conn, session, now=now)
        finally:
            swept = _sweep_cgroup(info, lambda: late(rc))
        if advisory.enabled(entry):
            info["settled"] = False
            if swept and _group_gone(session.get("pid")):
                # Hỏng thì tệp mới có thể đã nhìn thấy được mà chưa bền; `settle_error` chỉ để đọc. `advisory.pending` tự
                # xác nhận lại trước mọi việc sau, và chặn khi không xác nhận được.
                try:
                    proof = advisory.record_settled(PRIVATE, entry, step, attempt)
                    if owner:
                        advisory.complete(PRIVATE, entry, owner, proof)
                    info["settled"] = True
                except (OSError, CheckpointError) as e:
                    info["settle_error"] = type(e).__name__
        return rc


# ---------------------------------------------------------------- giao thức

def log_job(job: str, run_id: str, step: str, exit: int | None, seconds: float, **extra) -> None:
    """Một dòng JSON vào `LOG` (O_APPEND, O_NOFOLLOW, quyền 600). Không bao giờ ghi argv, giá trị môi trường, lệnh kiểm
    hay chữ của lỗi. Không ghi được thì báo ra stderr (journal) và đi tiếp."""
    line = {"ts": round(time.time(), 3), "job": job, "run_id": run_id, "step": step, "exit": exit,
            "seconds": seconds, **extra}
    data = (json.dumps(line, separators=(",", ":")) + "\n").encode()
    try:
        LOG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            if stat.S_ISREG(os.fstat(fd).st_mode):
                os.write(fd, data)
        finally:
            os.close(fd)
    except OSError:
        print("hostexec: the gate log could not be written", file=sys.stderr)


def _read_header(conn: socket.socket) -> tuple[dict, bytes]:
    """Dòng header (tối đa `HEADER_MAX` byte, cả dòng trong `HEADER_TIMEOUT` giây) và phần đã đọc quá dòng đó (khung
    đầu của việc `claude`)."""
    deadline = time.monotonic() + HEADER_TIMEOUT
    buf = bytearray()
    while b"\n" not in buf:
        left = deadline - time.monotonic()
        if len(buf) > HEADER_MAX or left <= 0:
            raise Refused("bad request")
        conn.settimeout(left)
        try:
            chunk = conn.recv(HEADER_MAX + 1 - len(buf))
        except TimeoutError:
            raise Refused("bad request") from None
        if not chunk:
            raise Refused("bad request")
        buf += chunk
    line, _, rest = bytes(buf).partition(b"\n")      # dòng tối đa HEADER_MAX byte: buf dừng ở HEADER_MAX + 1
    try:
        header = json.loads(line)
    except (ValueError, RecursionError):
        raise Refused("bad request") from None
    if not isinstance(header, dict):
        raise Refused("bad request")
    if type(header.get("v")) is not int or header["v"] != 1:
        raise Refused("unsupported protocol version")
    if header.get("job") not in JOBS:
        raise Refused("unknown job")
    if not isinstance(header.get("run_id"), str) or not runs._REF.fullmatch(header["run_id"]):
        raise Refused("bad request")
    return header, rest


def _frame(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">cI", kind, len(payload)) + payload


def _send_error(conn: socket.socket, job: str, text: str) -> None:
    try:
        if job == "claude":
            conn.sendall(_frame(b"E", text.encode()))
        else:
            conn.sendall(json.dumps({"ok": False, "error": text}).encode() + b"\n")
    except OSError:
        pass


def _with_chain(entry: dict, job: str, now: Callable[[], float], work: Callable[[dict], dict], *, info: dict,
                late: Callable[[int | None], None]) -> tuple[dict, bool]:
    """`work(dòng sổ đọc lại)` trong khoá chuỗi; không giành được trong `CLAIM_WAIT` thì từ chối. Như phiên người làm,
    khoá chỉ nhả khi cgroup của unit chỉ còn cổng (`_sweep_cgroup`): con tự tách phiên của lệnh kiểm sống qua killpg.
    `work` tự gửi câu trả lời, nên client không chờ việc quét. `snapshot` và `check` chỉ chạy khi mọi phiên trước đó của
    run `advice` được chứng minh là đã dừng (`ask`, `advise`, `recover` tự kiểm phần của chúng). Trả (câu trả lời, cgroup
    đã được chứng minh là trống hay chưa)."""
    with finalize.chain_lock(entry["chain"], CLAIM_WAIT) as got:
        if not got:
            raise Refused("an executor session of this run is still running")
        reply = None
        try:
            entry = authorise(entry["run_id"], job, now())
            if job in ("snapshot", "check"):
                _advice(lambda: advisory.pending(PRIVATE, entry))
            reply = work(entry)
        finally:
            swept = _sweep_cgroup(info, lambda: late(reply.get("exit_code", 0) if reply is not None else None))
        return reply, swept


def serve(conn: socket.socket, *, now: Callable[[], float] = time.time) -> int:
    """Xử lý một kết nối: header, kiểm run, một việc, một dòng sổ. Trả 0 khi việc xong (hay mã của phiên `claude`),
    1 khi bị từ chối hay lỗi. Luôn đóng kết nối."""
    t0 = time.monotonic()
    job = run_id = step = ""
    exit_code: int | None = None
    extra: dict = {}
    rc = 1
    logged: list[bool] = []

    def log_once(code: int | None) -> None:
        if not logged:
            logged.append(True)
            log_job(job, run_id, step, code, round(time.monotonic() - t0, 3), **extra)

    def answer(reply: dict) -> dict:
        try:
            conn.sendall(json.dumps({"ok": True, **reply}).encode() + b"\n")
        except OSError:
            if not reply.get("ended"):                  # client đã đi khi lệnh kiểm bị dừng vì nó: không phải lỗi
                raise
        return reply

    try:
        conn.settimeout(HEADER_TIMEOUT)
        header, pending = _read_header(conn)
        job, run_id = header["job"], header["run_id"]
        s = header.get("step")
        step = s if isinstance(s, str) and STEP.fullmatch(s) else ""
        entry = authorise(run_id, job, now())
        if job == "claude":
            rc = exit_code = run_claude(conn, header, entry, now=now, info=extra, pending=pending, late=log_once)
        else:
            if job == "snapshot":
                _with_chain(entry, job, now, lambda e: answer(snapshot(e, STATE / "workspaces" / e["workspace"])),
                            info=extra, late=log_once)
                exit_code = 0
            elif job in ("ask", "advise", "recover"):
                _with_chain(entry, job, now, lambda e: answer(
                    advice_job(e, header, STATE / "workspaces" / e["workspace"])), info=extra, late=log_once)
                exit_code = 0
            elif job == "check":
                def still() -> bool:
                    try:
                        authorise(run_id, job, now())
                    except Refused:
                        return False
                    return not _closed(conn)

                held: list[scratch.Scratch] = []
                swept = False
                try:
                    reply, swept = _with_chain(entry, job, now,
                                               lambda e: answer(check(e, header.get("repo"), still, held)),
                                               info=extra, late=log_once)
                finally:
                    for s in held:
                        _settle_scratch(s, run_id, step, swept)
                exit_code = reply["exit_code"]
                if reply["ended"]:
                    extra["ended"] = True
                if "refused" in reply:
                    extra["refused"] = reply["refused"]
            else:
                keep, question = finish_args(header)
                answer(finish(entry, keep, now(), question))
                exit_code = 0
                log_once(0)
                # tin Telegram của bảng vừa chốt, sau khi đã trả lời: gửi chậm không ăn vào hạn 60 giây của hộp
                with contextlib.suppress(Exception):
                    gateway._warn_github(run_id)
            rc = 0
    except Refused as e:
        extra.update(getattr(e, "log_extra", {}), error_class="Refused")
        _send_error(conn, job, str(e))
    except Exception as e:      # noqa: BLE001 — lỗi nội bộ: chữ của nó không ra khỏi cổng, kể cả vào sổ
        extra["error_class"] = type(e).__name__
        _send_error(conn, job, INTERNAL)
    finally:
        log_once(exit_code)
        _close(conn)
    return rc


def _close(conn: socket.socket) -> None:
    """Đóng sau khi đã gửi: chữ chưa đọc còn trong ống làm `close` thành RST, và client mất câu trả lời. Nên đóng
    chiều gửi trước, đọc bỏ tới `HEADER_MAX` byte hay một giây (một hạn cho cả lượt: client nhỏ giọt không giữ được
    cổng), rồi mới đóng."""
    try:
        conn.shutdown(socket.SHUT_WR)
        end, left = time.monotonic() + 1.0, HEADER_MAX
        while left > 0 and (wait := end - time.monotonic()) > 0:      # một hạn cho cả lượt đọc bỏ
            conn.settimeout(wait)
            if not (chunk := conn.recv(min(left, 65536))):
                break
            left -= len(chunk)
    except OSError:
        pass
    try:
        conn.close()
    except OSError:
        pass


def main() -> int:
    """systemd `Accept=yes`, `StandardInput=socket`: kết nối là fd 0. Mã thoát của tiến trình là mã của việc khi nó
    nằm trong 0–255, ngoài ra 1 (claude chết vì tín hiệu: mã âm)."""
    global _GATE
    _GATE = True
    rc = serve(socket.socket(fileno=0))
    return rc if isinstance(rc, int) and 0 <= rc <= 255 else 1


if __name__ == "__main__":
    sys.exit(main())
