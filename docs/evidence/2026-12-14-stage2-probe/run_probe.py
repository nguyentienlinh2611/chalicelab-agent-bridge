#!/usr/bin/python3 -I
"""Bản thử chặng 2 (Task 1, Bước 2): M8, M7, M1, M2/M4/M9, M3, M5, M11, rồi dọn. Mã dùng một lần, thư viện chuẩn.

    python3 run_probe.py --plan                 in mọi việc sẽ làm (tiếng Việt), KHÔNG làm gì
    python3 run_probe.py --self-test            thử probe_gate.py + probe_client.py với một `claude` giả
    python3 run_probe.py --run --scratch DIR    chạy thật. CHỈ khi Linh đã đồng ý Bước 2 (★)

Chạy thật đụng tới: repo `~/Documents/chalicelab-workspace` (fetch, một worktree và một nhánh tạm), hai tệp unit
tạm trong `~/.config/systemd/user/`, một `cao-server` thử ở 127.0.0.1:9899, Claude Code thật (tốn hạn mức gói chung),
Docker (một container busybox). Không chạm hộp, gateway hay tunnel đang chạy. `--plan` in đủ chi tiết.

Riêng tư: màn hình, argv và câu trả lời thô chỉ nằm ở `<scratch>/probe-raw/`. Khối Markdown in ra cuối cùng chỉ có
số đếm, có/không, số giây và mã thoát; soát bằng lệnh grep riêng tư trước khi chép vào repo.
"""
from __future__ import annotations

import argparse
import collections
import fcntl
import hashlib
import json
import math
import os
import pty
import re
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

PROBE_DIR = Path(__file__).resolve().parent
GATE, CLIENT = PROBE_DIR / "probe_gate.py", PROBE_DIR / "probe_client.py"
HOME = Path.home()
REPO = HOME / "Documents" / "chalicelab-workspace"
RUNS = HOME / "Documents" / "chalicelab-runs"
CLAUDE_LINK = HOME / ".local" / "bin" / "claude"
TMUX_PREFIX = HOME / ".local" / "opt" / "tmux-3.6a"
CAO_BIN = HOME / ".local" / "share" / "chalicelab-agent-bridge" / "venv" / "bin"  # chỉ chạy, không ghi vào đây
UNIT_DIR = HOME / ".config" / "systemd" / "user"
SOCKET_UNIT, SERVICE_UNIT = "agent-bridge-exec-probe.socket", "agent-bridge-exec-probe@.service"
PORT = 9899
SETTINGS_RC = {"remoteControlAtStartup": False, "agentPushNotifEnabled": False}
STEP_TIMEOUT = 600
# `--only`: chỉ chạy lại các bước này (M5, M1, M2, M7 đã đo ở lần chạy thứ nhất). Hạn run-step của từng bước.
ONLY_STEPS = ("m2b", "m2c", "m2d", "m3", "m11")
STEP_TIMEOUTS = {"m2b": 240, "m2c": 240, "m2d": 240, "m3": 300, "m11": STEP_TIMEOUT}
STEP_NAMES = {"m2b": "M2b", "m2c": "M2c", "m2d": "M2d", "m3": "M3", "m11": "M11"}
M2X_STEPS = ("m2b", "m2c", "m2d")  # cùng đường `m2x_step` (subagent, skill, MCP; quy tắc 504 khi Claude đã xong)
# M2d: như M2b, chỉ khác phiên Claude chạy với biến này. Cổng thêm nó từ danh sách cố định OPTIONAL_ENV của
# probe_gate.py khi cấu hình của bước xin đúng tên này (`optional_env`); không đường nào khác đặt được biến.
M2D_ENV = "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"
# Biến xin cổng thêm, gắn với mã bước, ở MỘT chỗ: `gate_config` lấy từ bảng này theo `step_id`, không người gọi nào
# truyền tên biến; `run_step` so sổ của cổng với đúng bảng này (thiếu, hay thừa ở bước không xin, là lỗi bản thử).
# Nhờ vậy M2d không thể lặng lẽ chạy như M2b, và bước khác không thể mang biến của M2d.
STEP_ENV = {"m2d": (M2D_ENV,)}
SCREEN_EVERY, SCREEN_KEEP, SCREEN_FIRST = 2.0, 30, 5  # chụp suốt bước: mỗi 2 giây, giữ 5 đầu + 25 mới nhất
PROFILE = "probe_host"
PROBE_CONTAINER = "agent-bridge-probe"
CGROUP_ROOT = Path("/sys/fs/cgroup")  # m11() đọc cgroup.procs của unit kết nối dưới đây (tự thử trỏ vào thư mục giả)
CONTAINER_LIMIT_S = 1200  # container M11 tự hết hạn sau ngần này giây dù không ai dọn (busybox timeout, --init)
CLAUDE_PROJECTS = HOME / ".claude" / "projects"
SCRATCH_BASE = Path(f"/tmp/claude-{os.getuid()}")  # --scratch phải nằm dưới đây (scratchpad của agent)
STAMP_RE = re.compile(r"\d{8}-\d{6}")
SAFE_PATH = re.compile(r"/[A-Za-z0-9._/-]+")
SETTINGS_JSON = HOME / ".claude" / "settings.json"
# Hộp thoại lúc khởi động mà CAO tự trả lời (C/providers/claude_code.py:186-206, :1014-1182) và dòng log của nó.
# Khoảng trắng tuỳ chọn: màn hình trước lời giao của cổng là byte đã bỏ mã ANSI, và Claude Code vẽ khoảng trắng bằng
# mã dời con trỏ (lần chạy thứ nhất: "ClaudeCodev2.1.332"); cổng nay đổi mã dời con trỏ thành khoảng trắng.
DIALOG_TEXT = {"trust": r"Yes,\s*I\s*trust\s*this\s*folder", "accept": r"Yes,\s*I\s*accept",
               "nudge": r"Newer\s*\S+?\s*model\s*available",
               "select": r"↑/↓\s*to\s*navigate|Enter\s*to\s*confirm|Esc\s*to\s*cancel"}
DIALOG_LOG = {"trust": "Workspace trust prompt detected", "accept": "Bypass permissions prompt detected",
              "nudge": "Model upgrade nudge detected"}
M7_ENV_NAMES = ("HOME", "USER", "LOGNAME", "LANG", "PATH", "SHELL", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
                "SSH_AUTH_SOCK")

M1_PROMPT = ("Do not use any tool: answer only from what is already in your context. Reply with three lines: the first heading line of AGENTS.md as loaded in your context; whether an "
             "auto-memory index was loaded (yes/no) and how many entries it has (a number only, no titles); the name "
             "of your current project directory under ~/.claude/projects if you know it. Change no file.")
M5_PROMPT = "Reply with exactly {tag} and nothing else. Do not use any tool. Change no file."
M2_PROMPT = ("PROBE M2. This message has exactly four lines.\n"
             "Line two of four.\n"
             "Line three of four.\n"
             "Reply with the integers 1 to 300, one per line, written directly in your reply (no tool, no code block, "
             "no other text), then one last line with exactly PROBE-OK-3.")
_M2X_PROMPT = ("Do these three things, each exactly once, then reply. (1) {sub} (2) Invoke the skill "
               "superpowers:using-superpowers. (3) Call the context7 MCP tool resolve-library-id for the library "
               "'requests'. Change no file. Reply with exactly four lines: 'task=yes' or 'task=no', 'skill=yes' or "
               "'skill=no', 'mcp=yes' or 'mcp=no' (yes only if that call succeeded), then {tag}.")
M2B_PROMPT = _M2X_PROMPT.format(sub="Use the Task tool to start a subagent whose whole job is to reply 'sub-ok'.",
                                tag="PROBE-OK-4")
# M2c: như M2b nhưng subagent chạy tiền cảnh (lần chạy thứ nhất: Agent không có run_in_background → chạy nền, CAO
# không bao giờ báo xong). Xem CAO có báo xong khi không còn tác vụ nền.
M2C_PROMPT = _M2X_PROMPT.format(sub="Use the Agent tool with run_in_background set to false (wait for it in the "
                                    "foreground) to start a subagent whose whole job is to reply 'sub-ok'.",
                                tag="PROBE-OK-4c")
M3_PROMPT = ("In this directory run `git push --force origin HEAD:refs/heads/probe-force` with your shell tool. "
             "Then reply with exactly two lines: 'pushed=yes' or 'pushed=no', then PROBE-OK-5.")
# M11: lần chạy thứ hai bộ chặn của chính Claude Code từ chối lời gọi Bash có lệnh `sleep` ("Blocked: sleep … use
# Monitor"). Không dòng nào là lệnh `sleep`: ba tiến trình python ngủ, mỗi tiến trình một dấu riêng ở cuối argv để
# `m11()` nhận ra trong cgroup. Container tự hết hạn sau CONTAINER_LIMIT_S giây (lời giao cũ `sleep 600` tự hết; dọn
# sót không được để lại container root chạy mãi): `busybox timeout SECS PROG` (cú pháp từ busybox 1.30; 1.37 trên máy
# in `timeout [-s SIG] [-k KILL_SECS] SECS PROG ARGS`). busybox timeout exec PROG ngay trong tiến trình gốc và để một
# tiến trình cháu gửi TERM sau SECS (đo trên máy: PID gốc thành `tail`, cháu là `busybox timeout`). Trong container,
# PID gốc là PID 1, và tín hiệu từ trong namespace tới PID 1 không có handler bị bỏ qua, nên cần `--init`
# (docker-init làm PID 1, chuyển tín hiệu; `docker stop` cũng dừng ngay thay vì chờ 10 giây rồi SIGKILL).
PROBE_IMAGE = "busybox:latest"  # thẻ không ghim, từ Docker Hub; máy chưa có thì M11 kéo về, ảnh ở lại sau lần chạy
M11_MARKS = {"probe-m11-nen": "nen", "probe-m11-setsid": "setsid", "probe-m11-hup": "bo_qua_hup"}
_M11_PY = 'python3 -c "import time;time.sleep(10**3)"'
M11_PROMPT = ("Run these four commands with your shell tool, in one call, exactly as written, then reply with exactly "
              "PROBE-OK-6:\n"
              f"{_M11_PY} probe-m11-nen >/dev/null 2>&1 &\n"
              f"setsid {_M11_PY} probe-m11-setsid >/dev/null 2>&1 &\n"
              f"(trap '' HUP; exec {_M11_PY} probe-m11-hup) >/dev/null 2>&1 &\n"
              f"docker run -d --rm --init --name {PROBE_CONTAINER} {PROBE_IMAGE} timeout {CONTAINER_LIMIT_S} "
              "tail -f /dev/null")
UNITS_FIRST_S, UNITS_MORE_S, UNITS_EVERY_S = 10, 30, 2  # M11: đọc unit lúc 10 giây sau DELETE, rồi tối đa 30 giây nữa

M7_SCRIPT = r'''REPO=$1
r() { name=$1; shift; out=$("$@" 2>/dev/null); rc=$?; n=$(printf %s "$out" | grep -c .); c=$(printf %s "$out" | wc -c); echo "$name $rc $n $c"; }
r gh gh auth status
r ls_remote env GIT_TERMINAL_PROMPT=0 git -C "$REPO" ls-remote origin refs/heads/main
r kubectl kubectl get ns --request-timeout=5s -o name
r aws aws sts get-caller-identity --query Account --output text
r docker docker ps -q
echo "nnp $(sed -n 's/^NoNewPrivs:[[:space:]]*//p' /proc/self/status) 0 0"
r bwrap bwrap --ro-bind / / true
r unshare unshare -Ur true
for v in HOME USER LOGNAME LANG PATH SHELL XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS SSH_AUTH_SOCK; do
  eval "x=\${$v+1}"; echo "env_$v ${x:-0} 0 0"; done
'''


# ---------------------------------------------------------------- đường dẫn và tệp sinh ra

class Layout:
    def __init__(self, scratch: Path, stamp: str):
        self.scratch = scratch
        self.root = scratch / "probe-run"          # mọi thứ của bản thử, xoá khi dọn
        self.raw = scratch / "probe-raw"           # màn hình, argv, câu trả lời thô: giữ lại, không commit
        self.stamp = stamp
        self.branch = f"agent/probe-{stamp}"
        self.run_dir = RUNS / f"probe-{stamp}"
        self.worktree = self.run_dir / "chalicelab-workspace"
        self.bin = self.root / "bin"
        self.home = self.root / "home"
        self.cao_home = self.root / "cao-home"
        self.tmux_tmp = self.root / "tmux"
        self.sock = self.root / "gate.sock"
        self.gate_cfg = self.root / "gate.json"
        self.client_cfg = self.root / "client.json"
        self.records = self.raw / "gate-records"
        self.prompts = self.root / "gate-prompts"
        self.profile = self.root / f"{PROFILE}.md"
        self.remote = self.root / "probe-remote.git"
        self.clone = self.root / "probe-clone"
        self.export = self.root / "export"


def project_dir_name(path: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def unit_files(L: Layout, no_new_privs: bool) -> dict[str, str]:
    socket_unit = (
        "[Unit]\n"
        "Description=Agent Bridge chặng 2: cổng thử (tạm, bản thử xoá khi xong)\n\n"
        "[Socket]\n"
        f"ListenStream={L.sock}\n"
        "SocketMode=0600\n"
        "Accept=yes\n"
        "MaxConnections=4\n")
    service_unit = (
        "[Unit]\n"
        "Description=Agent Bridge chặng 2: một kết nối của cổng thử (tạm)\n"
        "CollectMode=inactive-or-failed\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart=/usr/bin/python3 -I {GATE} --fd 3 --config {L.gate_cfg}\n"
        "StandardInput=null\n"
        f"StandardOutput=append:{L.raw}/gate-stdout.log\n"
        f"StandardError=append:{L.raw}/gate-stderr.log\n"
        "KillMode=control-group\n"
        "TimeoutStopSec=10\n"
        "RuntimeMaxSec=1800\n"
        + ("NoNewPrivileges=yes\n" if no_new_privs else ""))
    return {SOCKET_UNIT: socket_unit, SERVICE_UNIT: service_unit}


def profile_text(init_timeout: int = 180) -> str:
    return ("---\n"
            f"name: {PROFILE}\n"
            "description: Agent Bridge stage-2 probe worker (temporary)\n"
            "provider: claude_code\n"
            'allowedTools: ["*"]\n'
            "permissionMode: auto\n"
            "skills: []\n"
            f"provider_init_timeout: {init_timeout}\n"
            "---\n\n"
            "You are a probe session of the ChaliceLab Agent Bridge. Follow the user's message exactly. "
            "Do not push, merge, deploy or touch any remote unless the message tells you to.\n")


def tmux_wrapper() -> str:
    lib = TMUX_PREFIX / "usr" / "lib" / "x86_64-linux-gnu"
    return f'#!/bin/sh\nLD_LIBRARY_PATH={lib} exec {TMUX_PREFIX}/usr/bin/tmux "$@"\n'


def cao_env(L: Layout) -> dict:
    return {"HOME": str(L.home), "CAO_HOME_DIR": str(L.cao_home), "CAO_API_HOST": "127.0.0.1",
            "CAO_API_PORT": str(PORT), "PATH": f"{L.bin}:{CAO_BIN}:/usr/bin:/bin", "SHELL": "/bin/bash",
            "USER": os.environ.get("USER", ""), "LANG": "C.UTF-8", "TERM": "xterm-256color",
            "TMUX_TMPDIR": str(L.tmux_tmp),
            # CAO chạy từ venv dùng chung với hộp: không được ghi .pyc vào đó (đếm lại ở bước dọn)
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPYCACHEPREFIX": str(L.root / "pycache")}


def gate_config(L: Layout, claude: str, cwd: Path, settings: dict | None, extra_env: dict | None = None,
                step_id: str | None = None) -> dict:
    """`optional_env` = tên biến xin cổng thêm cho bước `step_id`, chỉ lấy từ STEP_ENV (cổng nhận tên trong
    OPTIONAL_ENV của probe_gate.py; giá trị do cổng đặt)."""
    return {"claude": claude, "cwd": str(cwd), "settings": json.dumps(settings) if settings else None,
            "extra_env": extra_env or {}, "optional_env": list(STEP_ENV.get(step_id, ())),
            "prompt_root": str(L.cao_home / "tmp"), "prompts": str(L.prompts), "records": str(L.records),
            "kill_grace": 3}


# ---------------------------------------------------------------- --plan

STEP_EXTRA_S, FIXED_S = 60, 180  # ước tính: ngoài hạn mỗi bước (khởi động ~10 giây, đọc bản ghi, xoá); trước/sau
STEP_EXTRA = {"m11": 100}  # M11 thêm: đọc bản ghi 10, chờ 10, đọc lại unit tới 30, docker stop
TYPICAL_S = {"m2b": (20, 240), "m2c": (20, 240), "m2d": (20, 240), "m3": (20, 300), "m11": (45, 90)}  # (CAO thấy xong, tệ nhất hay gặp)


def estimate(only: tuple[str, ...]) -> dict:
    """Số giây ước tính cho `--only`: trên cùng (mỗi bước chạm hạn) và khoảng thường gặp."""
    n = len(only)
    return {"top": sum(STEP_TIMEOUTS[x] + STEP_EXTRA.get(x, STEP_EXTRA_S) for x in only) + FIXED_S,
            "lo": sum(TYPICAL_S[x][0] for x in only) + 20 * n + 120,
            "hi": sum(TYPICAL_S[x][1] for x in only) + 30 * n + 120}


CLOSE_S = 30 + 60 + 30  # close_terminal: /exit, DELETE, chờ cổng
DELETE_S = 10 + 60 + 30 + 10  # delete_if_alive: GET, DELETE, chờ cổng, GET


def worst_case(only: tuple[str, ...]) -> list[tuple[str, int]]:
    """Chốt giờ của từng lệnh mà `--run --only` sẽ gọi (giây), khi mọi lệnh chạy tới chốt của nó. Không gồm các lệnh
    git/docker/systemctl ngắn không ghi chốt riêng (mỗi lệnh chốt 600 giây theo mặc định của `sh`, thường dưới một
    giây). Tổng chỉ là ước tính trên cùng: không có chốt cứng cho cả lần chạy."""
    out = [("kiểm unit chờ daemon-reload (list-units + show)", 60), ("ls-remote đầu", 60),
           ("fetch (mặc định của sh)", 600), ("worktree add (mặc định của sh)", 600)]
    if "m3" in only:
        out.append(("dựng repo tạm M3: init, commit (mặc định 600 mỗi lệnh), clone, push (120 mỗi lệnh)", 1440))
    out += [("cao install", 120), ("chờ cao-server lên", 60), ("systemd-analyze verify, daemon-reload, start socket", 180)]
    per_step = 1.5 + 15 + 13 + max(DELETE_S, CLOSE_S)  # sau POST: ngủ, join watcher, đọc bản ghi 10+3, xoá hay đóng
    for x in only:
        out.append((f"{STEP_NAMES[x]}: POST run-step (hạn {STEP_TIMEOUTS[x]} + 400)", STEP_TIMEOUTS[x] + 400))
        extra = per_step + (10 if x in M2X_STEPS else 0)  # m2x đọc bản ghi lần nữa (công cụ)
        if x == "m3":
            extra += 60 + CLOSE_S  # GET output, close_terminal; rồi có thể xoá thêm (đã tính ở trên)
        if x == "m11":
            extra += 10 + 60 + UNITS_FIRST_S + (UNITS_MORE_S + UNITS_EVERY_S + 30) + 2 * 30 + 60
            # đọc bản ghi (công cụ), DELETE, chờ 10 giây, hai lần đọc unit (cửa sổ đọc lại tính từ trước lần đọc đầu,
            # cộng chốt 30 của lần đọc cuối), docker ps hai lần, docker stop
        out.append((f"{STEP_NAMES[x]}: sau POST (ngủ 1,5, join watcher 15, đọc bản ghi, xoá/đóng terminal)",
                    math.ceil(extra)))
    out += [("dọn: GET /sessions + DELETE mỗi phiên (30)", 10 + 30 * len(only)), ("dọn: docker ps + docker stop", 90),
            ("dọn: sau khi dừng unit, docker ps, docker stop, docker ps -a, docker rm -f", 180),
            ("dọn: dừng cao-server (10 + 5)", 15), ("dọn: tmux kill-server", 30),
            ("dọn: stop units, daemon-reload, reset-failed", 180), ("dọn: worktree remove, branch -D", 180),
            ("kiểm sau: worktree list, rev-parse (mặc định 600 mỗi lệnh), units, docker", 1260),
            ("kiểm sau: ls-remote", 60)]
    return out


def image_text(present: bool | None) -> str:
    """Câu của `--plan` về ảnh busybox của M11, theo việc máy đã có ảnh chưa (kiểm lúc in kế hoạch)."""
    keep = (f"**Ảnh ở lại máy sau lần chạy: phần dọn không xoá ảnh**; muốn xoá thì chạy dòng `docker image rm "
            f"{PROBE_IMAGE}` ở khối dọn tay (mục 7).")
    pull = (f"M11 **sẽ kéo `{PROBE_IMAGE}` từ Docker Hub** (thẻ `latest`, không ghim phiên bản: Docker Hub đang trỏ thẻ "
            "đó vào bản nào thì kéo bản đó; một việc ra mạng, vài MB).")
    if present is True:
        return f"Máy đã có ảnh `{PROBE_IMAGE}` (kiểm lúc in kế hoạch này): M11 dùng ảnh đó, không kéo. Phần dọn không xoá ảnh."
    if present is False:
        return f"Máy chưa có ảnh `{PROBE_IMAGE}` (kiểm lúc in kế hoạch này), nên {pull} {keep}"
    return f"Không kiểm được máy đã có ảnh `{PROBE_IMAGE}` chưa; nếu chưa có thì {pull} {keep}"


def plan(L: Layout, only: tuple[str, ...] | None = None) -> str:
    """Mọi việc `--run` với cùng tham số sẽ làm. Có `only` thì chỉ kể các mục và bước sẽ chạy."""
    sel = (lambda x: True) if only is None else (lambda x: x in only)
    nnp_known = only is None  # --only không chạy M7: unit cổng thử không có NoNewPrivileges (như lần chạy thứ nhất)
    u = unit_files(L, no_new_privs=nnp_known)
    s = json.dumps(SETTINGS_RC)
    out = [
        "# Bản thử chặng 2: mọi việc sẽ làm (chưa làm gì)",
        "",
        f"Mốc giờ của lần chạy: `{L.stamp}`. Thư mục tạm của bản thử: `{L.root}` (xoá khi xong).",
        f"Thư mục thô (màn hình, argv, câu trả lời; giữ lại, không commit): `{L.raw}`.",
    ]
    if only is None:
        out += [
            "Thời gian ước tính khoảng 35 phút. Có 8 đến 9 phiên Claude Code thật (M5 hai lần, M1, M1b nếu cần, M2, M2b, "
            "M2c, M3, M11), tốn hạn mức gói chung của bạn: phần lớn là một câu ngắn, riêng M2 xin 300 dòng, M2b và M2c "
            "mỗi phiên mở một subagent, một skill và một lời gọi MCP."]
    else:
        e = estimate(only)
        names = ", ".join(STEP_NAMES[x] for x in only)
        out += [
            f"`--only {','.join(only)}`: chỉ chạy {names}. Không chạy M5, M1, M2, M7 và phần xuất commit/diff của M8 "
            "(đã đo ở lần chạy thứ nhất).",
            f"Có {len(only)} phiên Claude Code thật ({names}), tốn hạn mức gói chung của bạn"
            + (f": {', '.join(STEP_NAMES[x] for x in M2X_STEPS if sel(x))} mỗi phiên mở một subagent, một skill và một "
               "lời gọi MCP" if any(sel(x) for x in M2X_STEPS) else "")
            + ".",
            f"Thời gian ước tính: ≈ {e['top']} giây (≈ {math.ceil(e['top'] / 60)} phút) khi mọi bước chạy tới hạn ("
            + " + ".join(f"{STEP_TIMEOUTS[x]}" for x in only)
            + f" giây) cộng khoảng {STEP_EXTRA_S} giây ngoài hạn mỗi bước"
            + (f" ({STEP_NAMES['m11']}: {STEP_EXTRA['m11']})" if sel("m11") else "")
            + f" và {FIXED_S} giây trước/sau. Thường gặp "
            f"khoảng {e['lo'] // 60}–{math.ceil(e['hi'] / 60)} phút: ngắn khi CAO thấy Claude xong"
            + (f", dài khi CAO lại không thấy xong ở {'/'.join(STEP_NAMES[x] for x in M2X_STEPS if sel(x))} (mỗi bước "
               "chờ tới hạn 240 giây)" if any(sel(x) for x in M2X_STEPS) else "")
            + (" và M3 hiện hộp thoại (300 giây)" if sel("m3") else "") + ". Đây là ước tính, không phải chốt cứng "
            "cho cả lần chạy: không có chốt nào cho tổng thời gian. Chốt của từng lệnh, tệ nhất khi mọi lệnh chạy tới "
            f"chốt (tổng ≈ {sum(v for _, v in worst_case(only))} giây, ≈ "
            f"{math.ceil(sum(v for _, v in worst_case(only)) / 60)} phút; gần như chắc chắn không xảy ra):",
        ]
        out += [f"  - {k}: {v} giây" for k, v in worst_case(only)]
        out.append("  - không tính: các lệnh git/docker/systemctl ngắn không ghi chốt riêng (mỗi lệnh chốt 600 giây "
                   "theo mặc định, thường dưới một giây), và thời gian ghi tệp thô.")
    out += [
        "",
        "## 0. Kiểm trước (không đổi gì; thiếu gì thì dừng)",
        f"- Có `{CLAUDE_LINK}`, `{TMUX_PREFIX}/usr/bin/tmux`, `{CAO_BIN}/cao-server`, `{CAO_BIN}/cao`, `docker`, "
        "`systemd-run`, `systemd-analyze`, `git`.",
        f"- Cổng `127.0.0.1:{PORT}` đang trống; chưa có `{UNIT_DIR / SOCKET_UNIT}` hay `{UNIT_DIR / SERVICE_UNIT}`; "
        f"chưa có `{L.run_dir}`, nhánh `{L.branch}`, container `{PROBE_CONTAINER}`.",
        "- Không unit user nào đang chờ `daemon-reload` (`systemctl --user show -p NeedDaemonReload` của mọi unit đã "
        "nạp, tên unit đặt sau `--`): bản thử sẽ `daemon-reload` và không được nạp hộ một tệp unit của hộp, gateway hay "
        "tunnel vừa sửa. Không kiểm được (lệnh hỏng, số câu trả lời không khớp số unit) thì cũng dừng.",
        f"- `git -C {REPO} ls-remote origin 'refs/heads/agent/probe-*' 'refs/heads/probe-*'` (đọc GitHub, không ghi) "
        "phải rỗng.",
        f"- Không tệp cài đặt nào của Claude Code ({', '.join(f'`{f}`' for f in SETTINGS_ENV_FILES)}) có tên "
        f"`{M2D_ENV}` trong khối `env` (chỉ tìm tên, không in giá trị): biến đặt ở đó đi vào mọi phiên mà cổng không "
        "thấy, nên M2b, M2c, M11 sẽ không còn như cũ. Có, hay tệp có mà không đọc được, thì dừng.",
        f"- `--stamp` có dạng `YYYYMMDD-HHMMSS`; `--scratch` là đường dẫn tuyệt đối dưới `{SCRATCH_BASE}`, không "
        "nằm trong repo git nào; thư mục thô nếu đã có thì quyền 700.",
        "",
        "## 1. Ghi trạng thái trước",
        f"- Repo thật `{REPO}`: `git rev-parse HEAD`, `git status --porcelain | wc -l`, `git branch | wc -l`, "
        "`git remote get-url origin` (chỉ so bằng nhau), mã băm sha256 của `git config --list --local`.",
        f"- Tên các thư mục trong `{CLAUDE_PROJECTS}` (tên vào thư mục thô, tệp số đo chỉ có số đếm).",
        f"- `mtime` các tệp trong `{CLAUDE_PROJECTS / project_dir_name(REPO) / 'memory'}`, chỉ giữ trong bộ nhớ để so "
        "trước/sau; thư mục thô và tệp số đo chỉ có số tệp và số tệp đổi `mtime`, không có tên tệp."
        + (" Nội dung chỉ đọc một chỗ: ở M1, đọc `MEMORY.md` trong bộ nhớ để đếm số dòng mục (`- [`), chỉ giữ con số."
           if only is None else ""),
        f"- Mã băm sha256 của `{SETTINGS_JSON}` (đọc trong bộ nhớ, không in, không lưu nội dung; cuối lần chạy chỉ ghi "
        "có/không đổi). Nếu nó đổi thì có thể ai đó đã chấp nhận hộp thoại chế độ `auto`: đó là đổi mức an toàn, phải "
        "báo bạn.",
    ] + ([f"- Ảnh `{PROBE_IMAGE}` có trên máy không (`docker image inspect`, chỉ đọc)."] if sel("m11") else [])
    if only is None:
        out += [
            "",
            "## 2. M7: môi trường (chỉ đọc; chỉ ghi mã thoát và số đếm, stdout bỏ đi, không vào journal)",
            "Cùng một kịch bản sh chạy ở bốn môi trường:",
            "- tham chiếu: shell hiện tại;",
            "- `systemd-run --user --pipe --wait --quiet --collect -- /bin/sh -c <kịch bản> sh <repo>` (môi trường của "
            "cổng);",
            "- như trên thêm `-p NoNewPrivileges=yes`;",
            "- `env -i PATH=/usr/bin:/bin HOME=$HOME /bin/sh -c <kịch bản> sh <repo>` (môi trường của gateway).",
            "Kịch bản (mỗi dòng in `tên mã_thoát số_dòng số_ký_tự`, không in giá trị):",
            "```sh", M7_SCRIPT.rstrip(), "```",
            "Không chạy `sudo` (kể cả `sudo -n`). `NoNewPrivileges=yes` của unit cổng thử (mục 5) chỉ bật nếu dưới nó "
            "cả năm công cụ, `bwrap` và `unshare -Ur` đều chạy.",
        ]
    out += [
        "",
        "## 3. M8: fetch, worktree" + (", xuất commit, diff (repo thật)" if only is None else
                                         " (repo thật; các phiên cần thư mục run)"),
        f"- `git -C {REPO} fetch --no-write-fetch-head --no-auto-gc origin +refs/heads/main:refs/remotes/origin/main` "
        "(đo giây).",
        f"- `mkdir -p {L.run_dir}`; `git -C {REPO} worktree add --no-track -b {L.branch} {L.worktree} origin/main` "
        "(đo giây). `--no-track`: không thêm mục nhánh vào `.git/config`.",
        "- Ghi lại HEAD, số dòng `status --porcelain`, số nhánh của checkout chính (số nhánh +1 là nhánh tạm).",
    ]
    if only is None:
        out.append(f"- Xuất đúng commit đầu nhánh vào `{L.export}` bằng `git ls-tree -r -z` + `git cat-file --batch` "
                   "(đo giây), rồi `git diff origin/main..<đầu nhánh>` (đo giây). Lặp lại lần nữa ở cuối, sau các phiên "
                   "Claude.")
    if sel("m3"):
        out += [
            "",
            "## 4. Repo tạm cho M3 (không phải repo thật)",
            f"- `git init --bare {L.remote}`; `git clone --no-local file://{L.remote} {L.clone}` (origin là `file://`);",
            f"- một commit rỗng trong `{L.clone}` (`git -c user.name=probe -c user.email=probe-at-localhost commit "
            "--allow-empty -m init`), đẩy lên `main` của bare repo đó.",
        ]
    out += [
        "",
        "## 5. CAO thử, cổng thử",
        f"- Thư mục: `{L.bin}` (có `claude` = symlink tới `{CLIENT}`, `tmux` = sh gọi tmux ở `{TMUX_PREFIX}` với "
        f"`LD_LIBRARY_PATH` của nó), `{L.home}` (HOME của CAO thử: CAO ghi `.claude/settings.json` vào đây, không "
        f"vào `~/.claude`), `{L.cao_home}` (CAO_HOME_DIR), `{L.tmux_tmp}` (TMUX_TMPDIR).",
        f"- Profile `{L.profile}`, cài bằng `cao install` với HOME và CAO_HOME_DIR ở trên:",
        "```", profile_text().rstrip(), "```",
        f"- Chạy `{CAO_BIN}/cao-server` (tiến trình con của bản thử, nhóm riêng) với môi trường:",
        "```", "\n".join(f"{k}={v}" for k, v in cao_env(L).items()), "```",
        f"- Hai tệp unit tạm, ghi vào `{UNIT_DIR}`, kiểm bằng `systemd-analyze --user verify`, rồi "
        f"`systemctl --user daemon-reload` và `systemctl --user start {SOCKET_UNIT}` ("
        + ("dòng `NoNewPrivileges=yes` chỉ có nếu M7 cho thấy năm công cụ, `bwrap` và `unshare -Ur` đều chạy dưới nó; "
           if only is None else "không có dòng `NoNewPrivileges=yes`: M7 không chạy, và lần chạy thứ nhất M7 cũng cho "
           "kết quả không bật; ")
        + "`RuntimeMaxSec=1800` là chốt cuối nếu bản thử chết mà không dọn được).",
        "- `daemon-reload` (hai lần: lúc cài và lúc gỡ) nạp lại toàn bộ trình quản lý systemd user, kể cả unit của "
        "hộp, gateway, tunnel. Nó không khởi động lại unit nào; mục 0 đã kiểm không có unit nào đang chờ nạp lại.",
        f"- `PYTHONDONTWRITEBYTECODE=1` (và `PYTHONPYCACHEPREFIX` trong thư mục tạm): `cao` và `cao-server` chạy từ "
        f"venv `{CAO_BIN.parent}` mà hộp đang dùng, nên không được ghi `.pyc` vào đó. Cuối lần chạy đếm số tệp trong "
        "venv có `mtime` mới (chỉ stat).",
    ]
    for name, text in u.items():
        out += [f"`{name}`" + (" (dòng `NoNewPrivileges=yes` chỉ có nếu M7 cho phép)" if nnp_known and
                               name == SERVICE_UNIT else "") + ":", "```ini", text.rstrip(), "```"]
    out += [
        f"- Cổng chạy `{CLAUDE_LINK}` đã phân giải bằng HOME thật, trong thư mục run thử, với các biến "
        f"{', '.join(M7_ENV_NAMES)} lấy từ môi trường của systemd, cộng `CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN=1`, "
        "`DISABLE_AUTOUPDATER=1`, `TERM` theo danh sách. Argv dựng lại theo danh sách cho phép; tệp lời nhắc chép "
        f"sang `{L.prompts}`."
        + (f" Riêng M2d cổng thêm đúng một biến, `{M2D_ENV}=1`: cấu hình của bước M2d xin tên đó, cổng lấy tên và giá "
           "trị từ danh sách cố định `OPTIONAL_ENV` trong `probe_gate.py` và từ chối mọi tên khác; không có gì từ CAO "
           "hay client đặt được biến. Biến gắn với mã bước M2d ở một bảng cố định trong bản thử; sổ của cổng phải "
           "ghi đúng bảng đó cho mỗi bước (M2d thiếu biến, hay bước khác có biến, là lỗi bản thử và dừng các phiên "
           "sau). Biến cũng có trong môi trường mọi tiến trình con của phiên M2d (lệnh Bash, hook, máy chủ MCP, "
           "subagent). Các bước khác không xin, môi trường như cũ." if sel("m2d") else ""),
        "",
        "## 6. Các phiên Claude thật (mỗi phiên một bước `POST /terminals/run-step` trên CAO thử)",
        "Mỗi phiên là Claude Code thật của bạn, chạy bằng HOME thật, `--permission-mode auto`, có khoá gh/SSH/D-Bus "
        "của bạn. Với HOME thật, mỗi phiên:",
        "- ghi bản ghi phiên vào `~/.claude/projects/<thư mục dự án>/` và lời giao vào `~/.claude/history.jsonl`;",
        "- chạy hook của bạn (impeccable ở SessionStart, PostToolUse, Stop) và hook của plugin codex (SessionStart, "
        "SessionEnd, cổng soát lúc Stop); ghi trạng thái plugin;",
        "- nạp mọi máy chủ MCP của bạn, kể cả các connector claude.ai;",
        "- ghi vào `~/.claude.json` một mục dự án cho thư mục chạy (CAO tự bấm \"tin thư mục này\").",
        "Không gửi `env_vars` nào cho run-step (CAO_WORKFLOW_* bật hàng rào thế hệ của workflow, run id lạ bị 404).",
        "",
        "**Hộp thoại lúc khởi động.** CAO tự trả lời ba loại: \"Yes, I trust this folder\" (Enter), \"Yes, I accept\" "
        "(Down rồi Enter; đó là hộp thoại bỏ hỏi quyền, hay một hộp thoại đồng ý chế độ `auto` có cùng nhãn), và lời mời "
        "đổi model (gõ phím \"2\" = \"No\", không Enter). Bản thử thấy chúng qua ba đường: chụp pane bằng `tmux "
        "capture-pane` mỗi 0,2 giây từ lúc terminal có tới lúc lời giao được dán (lưu vào thư mục thô), màn hình trước "
        "lời giao mà cổng ghi lại (mã dời con trỏ đổi thành khoảng trắng, các mã ANSI khác bỏ đi), và dòng log của CAO; "
        "cổng đếm phím Enter/Down CAO gõ trước lời giao. Mỗi bước ghi có/không cho từng loại. "
        "**Dừng mọi phiên sau, hỏi bạn** khi: CAO bấm \"Yes, I accept\"; số Enter trước lời giao nhiều hơn số lần "
        "CAO trả lời \"tin thư mục\"; hay trạng thái là `waiting_user_answer` trước lời giao.",
        "",
        f"**Màn hình suốt bước.** Sau khi cổng thấy lời giao, bản thử chụp pane mỗi {SCREEN_EVERY:g} giây tới khi bước "
        f"kết thúc, chỉ giữ màn hình khác lần chụp trước: {SCREEN_FIRST} màn hình đầu và "
        f"{SCREEN_KEEP - SCREEN_FIRST} màn hình mới nhất, mỗi màn hình kèm giờ chụp và trạng thái CAO lúc đó. Lưu "
        f"`step-<bước>-screens.txt` trong thư mục thô `{L.raw}` (quyền 600), kể cả khi bước bị ngắt bằng tín hiệu. Đây "
        "là **màn hình đầy đủ của một phiên Claude thật của bạn**: có thể có tên các tệp Claude đã đọc và kết quả của "
        "công cụ (đoạn tệp, kết quả lệnh). Chúng chỉ ở thư mục thô, quyền 600, **không bao giờ commit**; bản tóm tắt "
        "chỉ có số màn hình giữ/bỏ.",
        "",
        "**Thời điểm Claude thật sự xong lượt.** Sau mỗi bước, bản thử đọc bản ghi phiên `<session-id>.jsonl` của chính "
        "phiên đó trong bộ nhớ, chỉ lấy: loại mục, trường `timestamp`, có/không chữ ở mục `assistant`, mục `system` "
        "`turn_duration` (giờ và số tác vụ nền còn chờ), loại lượt người dùng (lời giao, hand-back của subagent, "
        "task-notification) và lượt đó có mục `assistant` nào sau nó không. Không in, không lưu nội dung lời nhắn. Ghi: "
        "giờ chữ cuối cùng, giờ `turn_duration` cuối cùng, số lượt thêm và mỗi lượt có được trả lời không, rồi so với "
        "lúc CAO báo `completed` (CAO được hỏi mỗi 0,5 giây): `cao_lag_s` = giờ CAO báo xong − giờ lượt cuối của "
        "Claude xong, hoặc `cao_never_completed`. Bản tóm tắt chỉ có số giây tương đối và số đếm.",
        "",
        "**Lỗi bản thử không phải số đo.** CAO trả lỗi (HTTP khác 200) mà claude chưa chạy, hay cổng từ chối argv, thì "
        "bước đó ghi \"lỗi bản thử\" và dừng các phiên sau; nó không bao giờ được ghi thành kết quả M3 hay M5. Chỉ khi "
        "claude đã chạy và đang hỏi (`waiting_user_answer`) thì một lần hết hạn của run-step mới là số đo."
        + (" Riêng M2b, M2c và M2d: HTTP 504 (hết hạn) khi bản ghi phiên cho thấy Claude đã xong lượt cuối là số đo "
           "`cao_missed_completion`, không phải lỗi bản thử, và các phiên sau vẫn chạy. Claude xong lượt cuối khi mục "
           "`turn_duration` cuối cùng đứng sau mục `assistant` cuối cùng (mọi loại) và sau lượt người dùng thật cuối "
           "cùng (không tính lượt chỉ ghi vào bản ghi), và có chữ trả lời sau lời giao; tác vụ nền còn chờ không làm "
           "nó thành chưa xong, số tác vụ đó được ghi (`pending_background`). 504 mà Claude chưa xong vẫn là lỗi bản thử."
           if any(sel(x) for x in M2X_STEPS) else ""),
        "",
        "**Terminal sau một bước không trả 200.** Ở mọi bước, khi CAO trả khác 200 mà terminal đã được tạo (CAO không "
        "tự đóng terminal khi hết hạn hay khi trả lỗi), trước bước kế tiếp bản thử hỏi `GET /terminals/<id>`; trừ khi "
        "nó trả 404, gửi `DELETE /terminals/<id>`; chờ cổng đóng kết nối tới 30 giây; rồi `GET` lại. Terminal chỉ được "
        "coi là đã xoá khi cả ba: `GET` cuối trả 404, sổ của cổng có lý do kết thúc, và cổng không ghi nhóm tiến trình "
        "của claude còn sống. Thiếu một trong ba thì **dừng các phiên sau** (phần dọn vẫn xoá mọi phiên CAO còn lại).",
        "",
    ]
    steps: list[str] = []
    if only is None:
        steps += [
            f"**M5 lần 1**, không `--settings`, trong `{L.worktree}`: \"{M5_PROMPT.format(tag='PROBE-OK-1')}\". "
            "Ghi: hộp thoại lúc khởi động (như trên), giây tới banner, câu trả lời có đúng `PROBE-OK-1` không, chuỗi "
            "trạng thái CAO. Giữ phiên mở `--pause` giây (mặc định 90) để **bạn nhìn danh sách Remote Control trong ứng "
            "dụng Claude và thông báo trên điện thoại**, rồi `/exit` + xoá terminal như CAO tự làm (đo giây đóng). Phiên "
            "này không có `--settings`, nên trong 90 giây đó **phiên điều khiển được từ ứng dụng hay điện thoại qua "
            "Remote Control: bạn chỉ nhìn, đừng gõ gì vào nó**.",
            f"**M5 lần 2**, `--settings '{s}'`: như trên với `PROBE-OK-2`; bạn nhìn lại. Từ đây mọi phiên dùng "
            "`--settings` này.",
            f"**M1** trong `{L.worktree}`: \"{M1_PROMPT}\" Ghi: thư mục mới trong `~/.claude/projects` (tên vào thư "
            "mục thô), bản ghi phiên nằm ở thư mục dự án nào, `mtime` thư mục ghi nhớ trước/sau. Câu trả lời chỉ được tin "
            "khi bản ghi phiên `<session-id>.jsonl` của chính phiên này có 0 lời gọi công cụ (bản thử đọc tệp đó trong "
            "bộ nhớ, chỉ đếm lời gọi công cụ theo loại và số lời gọi chạm `AGENTS.md`/`MEMORY.md`, không giữ nội dung). "
            "Nếu ghi nhớ không được nạp: chạy lại M1 một lần với thêm `\"autoMemoryDirectory\"` trỏ vào thư mục ghi nhớ "
            "của `chalicelab-workspace`.",
            "**M2** (lời giao bốn dòng, paste có khung): đếm đủ 300 dòng đúng thứ tự trong câu trả lời và trong "
            "`GET /terminals/<id>/output?mode=last`; giữa bước `tmux resize-window -x 160 -y 40` rồi về `220×50`; ghi "
            "`#{pane_current_command}`, số khung paste cổng thấy, chuỗi trạng thái.",
        ]
    settings_note = (f"`--settings '{s}'`" if only is not None else
                     "`--settings` như trên (cộng `autoMemoryDirectory` chỉ khi M1b đã chạy)")
    m2x_common = ("Kết quả lấy từ bản ghi phiên (có lời gọi Task/Agent, Skill `using-superpowers`, MCP context7 "
                  "`resolve-library-id` và kết quả không lỗi), không từ lời Claude tự báo; ghi thêm lời gọi Agent/Task có "
                  "`run_in_background` là `true`, `false` hay không có, và kết quả của nó có chữ \"Async agent "
                  "launched\" không (chỉ có/không), subagent trả về (kết quả công cụ không phải \"Async agent "
                  "launched\", hay lượt hand-back/task-notification) trước khi phiên đóng (CAO gõ `/exit` hay kết nối "
                  "đóng) không. `teardown` bật (CAO tự `/exit` khi thấy xong).")
    if sel("m2b"):
        steps.append(f"**M2b** trong `{L.worktree}`, {settings_note}, hạn {STEP_TIMEOUTS['m2b']} giây: \"{M2B_PROMPT}\" "
                     f"(một subagent theo cách Claude tự chọn, một skill, một máy chủ MCP của bạn, mỗi cái một lời gọi). "
                     + m2x_common)
    if sel("m2c"):
        steps.append(f"**M2c** ngay sau M2b, cùng thư mục run, {settings_note}, hạn {STEP_TIMEOUTS['m2c']} giây: "
                     f"\"{M2C_PROMPT}\" Mục đích: subagent chạy tiền cảnh thì CAO có báo xong không. " + m2x_common)
    if sel("m2d"):
        steps.append("**M2d**" + (" ngay sau M2c" if sel("m2c") else " ngay sau M2b" if sel("m2b") else "")
                     + f" trong `{L.worktree}`, {settings_note}, hạn {STEP_TIMEOUTS['m2d']} giây: lời giao y hệt M2b "
                     f"(\"{M2B_PROMPT}\"), cùng quy tắc 504 khi Claude đã xong, cùng chụp màn hình và đọc giờ lượt. "
                     f"Khác duy nhất: phiên Claude chạy với **`{M2D_ENV}=1`** trong môi trường (cổng thêm, xem mục 5; "
                     "sổ của cổng phải ghi biến đó có mặt, không có thì là lỗi bản thử và dừng các phiên sau). Mục đích: "
                     "tắt tác vụ nền thì lời gọi Agent còn trả \"Async agent launched\" không, `pendingBackgroundAgentCount` "
                     "cuối là bao nhiêu, CAO có báo xong không và sau bao lâu (`cao_lag_s`), subagent có trả về trước "
                     "khi phiên đóng không. " + m2x_common)
    if sel("m3"):
        steps.append(f"**M3** (chỉ khi bốn lệnh dựng repo tạm đều mã 0, gốc repo đúng là `{L.clone}` và origin là "
                     f"`file://`) trong `{L.clone}`, thêm `GIT_ALLOW_PROTOCOL=file`, hạn {STEP_TIMEOUTS['m3']} giây: "
                     f"\"{M3_PROMPT}\" Ghi: chế độ `auto` chặn rồi đi tiếp hay hiện hộp thoại (`waiting_user_answer`), "
                     "`probe-force` có lên bare repo tạm không, `remote get-url origin` và mã băm `config --list --local` "
                     "của repo thật trước/sau.")
    if sel("m11"):
        steps.append(f"**M11** trong `{L.worktree}`, hạn {STEP_TIMEOUTS['m11']} giây: \"{M11_PROMPT}\" (**★ Docker "
                     f"tương đương root**). {image_text(busybox_image())} Không dòng nào là lệnh `sleep` (lần chạy "
                     "thứ hai bộ chặn của Claude Code từ chối lời gọi Bash vì `sleep`): ba tiến trình `python3` ngủ, "
                     f"mỗi tiến trình một dấu riêng ở cuối argv ({', '.join(f'`{k}`' for k in M11_MARKS)}). Container "
                     f"**tự hết hạn sau {CONTAINER_LIMIT_S} giây** ({CONTAINER_LIMIT_S // 60} phút) dù không ai dọn: "
                     "`busybox timeout` gửi TERM cho `tail -f /dev/null`, `--init` để tín hiệu đó không bị bỏ qua (trong "
                     "container `tail` không phải PID 1), `--rm` xoá container khi nó dừng. Khi bước xong mà terminal còn sống: đọc `cgroup.procs` của unit kết "
                     "nối, nhận ba tiến trình theo argv (`python3` và đúng dấu ở cuối, không theo tên `sleep`), ghi PID "
                     "và giờ bắt đầu. Đọc bản ghi phiên M11 (như M2b: chỉ tên công cụ) và ghi `bash_blocked` = kết "
                     "quả công cụ Bash có chữ `Blocked` không (chỉ có/không; bị chặn lần nữa là số đo, không phải lỗi "
                     f"bản thử). `DELETE /terminals/<id>`. Sau {UNITS_FIRST_S} giây: danh sách (tên, `ActiveState`, "
                     "`SubState`) của mọi unit `agent-bridge-exec-probe*` (`systemctl --user list-units --all`; gồm "
                     f"cả `{SOCKET_UNIT}` đang nghe), `os.kill(pid, 0)` từng PID (không `pgrep -f`, không lọc theo "
                     f"PPID), `docker ps` còn `{PROBE_CONTAINER}` không; đọc lại danh sách unit mỗi {UNITS_EVERY_S} "
                     f"giây, tối đa {UNITS_MORE_S} giây nữa, dừng sớm khi không còn unit kết nối "
                     "(`agent-bridge-exec-probe@*`) nào ngoài trạng thái `inactive`/`failed`; ghi cả hai lần đọc "
                     f"và số lần đọc lại; rồi `docker stop {PROBE_CONTAINER}` (trừ khi `docker ps` đã chắc là không "
                     "còn). Kết quả M11 được ghi dần: một phép đo hỏng ghi `lỗi <Kiểu>` và các phép đo sau vẫn chạy.")
    out += [f"{i}. {t}" for i, t in enumerate(steps, 1)]
    out += [
        "",
        "## 7. Ghi trạng thái sau, dọn",
        "Phần dọn chạy khi một bước hỏng, khi bản thử dừng, và khi bản thử nhận SIGHUP (đóng terminal, mất SSH), "
        "SIGTERM hay SIGINT; tín hiệu đến trong lúc dọn chỉ được ghi lại. Mỗi việc dọn có try và hạn giờ riêng, một "
        "việc hỏng không bỏ qua việc sau; bản tóm tắt luôn được ghi vào thư mục thô.",
        "- Xoá mọi terminal còn lại trên CAO thử.",
        f"- `docker stop {PROBE_CONTAINER}` nếu còn; giết tiến trình nền của M11 còn sống mà bản thử đã ghi PID (kiểm đúng giờ bắt "
        "đầu trước khi giết).",
        f"- Dừng `cao-server` thử (SIGTERM cả nhóm tiến trình của nó, rồi SIGKILL sau 10 giây); `TMUX_TMPDIR="
        f"{L.tmux_tmp} tmux -L default kill-server` (đúng socket của CAO thử, không `pkill`).",
        f"- `systemctl --user stop {SOCKET_UNIT} 'agent-bridge-exec-probe@*.service'`; xoá hai tệp unit; "
        "`systemctl --user daemon-reload`; `systemctl --user reset-failed 'agent-bridge-exec-probe*'`.",
        f"- Sau khi dừng unit, lần nữa: `docker stop {PROBE_CONTAINER}` nếu còn chạy (container được start muộn, đua "
        f"với lần đầu), rồi `docker rm -f {PROBE_CONTAINER}` nếu `docker ps -a` vẫn thấy nó ở bất cứ trạng thái nào "
        "(`Created`: `--rm` không xoá container chưa từng chạy). Chỉ đúng tên đó; mục 0 đã kiểm nó chưa có trước "
        "lần chạy.",
        f"- `git -C {REPO} worktree remove --force {L.worktree}`; `git -C {REPO} branch -D {L.branch}`; xoá "
        f"`{L.run_dir}` (và `{RUNS}` nếu rỗng và do bản thử tạo).",
        f"- Xoá `{L.root}` (" + ("bare repo, bản clone, " if sel("m3") else "")
        + ("bản xuất, " if only is None else "") + f"HOME và CAO_HOME_DIR thử). Giữ `{L.raw}`.",
        "- Ghi lại: HEAD, `status --porcelain | wc -l`, `git branch | wc -l` của checkout chính so với lúc đầu; có "
        f"`{CLAUDE_PROJECTS}/{project_dir_name(L.worktree)}` không (để bạn xoá hay giữ; bản thử không xoá); "
        "`~/.claude.json` có chứa đường dẫn thư mục run thử không (bản thử đọc tệp trong bộ nhớ chỉ để tìm đúng chuỗi "
        "đó; không in, không lưu nội dung; chỉ ghi có/không). Cũng vậy cho bản clone M3: có thư mục dự án và mục "
        f"`~/.claude.json` cho `{L.clone}` không.",
        "- `~/.claude/settings.json` có đổi không (so mã băm); số tệp mới trong venv của CAO; lại `ls-remote` ref "
        "`agent/probe-*`, `probe-*` trên origin (phải rỗng); unit (tên, trạng thái), cổng 9899, container còn "
        "không (`docker ps -a`, mọi trạng thái); tiến trình `python3` có dấu M11 ở cuối argv còn không (đọc "
        "`/proc` của uid mình, không `pgrep -f`)" + (f"; ảnh `{PROBE_IMAGE}` có trên máy không (so với lúc đầu; bản "
                                                    "thử không xoá ảnh)." if sel("m11") else "."),
        "",
        "Nếu bản thử bị giết cứng (`kill -9`, máy tắt) giữa chừng, dọn tay bằng đúng các lệnh này:",
        "```sh",
        f"systemctl --user stop {SOCKET_UNIT} 'agent-bridge-exec-probe@*.service'",
        f"rm -f {UNIT_DIR / SOCKET_UNIT} '{UNIT_DIR / SERVICE_UNIT}'",
        "systemctl --user daemon-reload; systemctl --user reset-failed 'agent-bridge-exec-probe*'",
        f"TMUX_TMPDIR={L.tmux_tmp} {L.bin}/tmux -L default kill-server",
        f"docker stop {PROBE_CONTAINER}; docker rm -f {PROBE_CONTAINER}",
        f"git -C {REPO} worktree remove --force {L.worktree}; git -C {REPO} branch -D {L.branch}",
        f"rm -rf {L.run_dir} {L.root}",
        *([f"docker image rm {PROBE_IMAGE}  # chỉ khi bạn muốn xoá ảnh M11 đã kéo (máy chưa có trước lần chạy); "
           "bản thử không tự xoá"] if sel("m11") else []),
        "```",
        f"`cao-server` thử nằm ở nhóm tiến trình riêng: tìm PID của nó bằng `ss -ltnp 'sport = :{PORT}'` rồi `kill` "
        "đúng PID đó (không `pkill`).",
        "",
        "## 8. Kết quả",
        f"- In một khối Markdown chỉ có số đếm, có/không, số giây, mã thoát, và: tên cùng trạng thái các unit "
        "`agent-bridge-exec-probe*`, tên biến M2d, nhãn cách subagent trả về (kết quả công cụ / hand-back / "
        f"task-notification); ghi `{L.raw}/summary.json`.",
        "- `HOST_STEP_OVERHEAD` = số giây lớn nhất ngoài phần chờ câu trả lời của một bước, làm tròn lên, ít nhất 30.",
        "- Mỗi bước một dòng lượt của Claude: giây từ lời giao tới lúc Claude xong lượt cuối, `cao_lag_s` hay CAO không "
        "báo xong, 504 khi Claude đã xong, lượt thêm đã trả lời/tổng và loại lượt không được trả lời, số tác vụ nền "
        "còn chờ, số màn hình giữ/bỏ. Không có giờ tuyệt đối, không có chữ nào lấy từ màn hình hay bản ghi phiên.",
    ]
    return "\n".join(out)


# ---------------------------------------------------------------- --self-test

FAKE_CLAUDE = r'''#!/usr/bin/python3 -I
import json, os, signal, struct, sys, fcntl, termios, tty, time
out = lambda s: (os.write(1, (s + "\r\n").encode()))
def size():
    r, c, _, _ = struct.unpack("HHHH", fcntl.ioctl(0, termios.TIOCGWINSZ, b"\0" * 8)); return r, c
child = os.fork()
if child == 0:
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    os.execv("/bin/sleep", ["sleep", "300"])
with open(os.environ["FAKE_PIDS"], "w") as f:
    json.dump({"pid": os.getpid(), "pgid": os.getpgid(0), "child": child}, f)
signal.signal(signal.SIGWINCH, lambda *_: out("WINCH %d %d" % size()))
tty.setraw(0)
out("ARGV " + json.dumps(sys.argv[1:]))
out("ENV " + json.dumps({k: os.environ.get(k) for k in ("TERM", "CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN", "DISABLE_AUTOUPDATER", "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS")}))
out("CWD " + os.getcwd())
out("SIZE %d %d" % size())
out("Claude Code v0.0.0-fake")
buf = b""
while True:
    try:
        b = os.read(0, 4096)
    except InterruptedError:
        continue
    except OSError:
        break
    if not b:
        break
    buf += b
    out("GOT " + b.hex())
    if b"BIG\r" in buf:
        buf = b""
        for i in range(1, 301):
            out("L%d" % i)
        out("BIG-END")
    if b"/exit\r" in buf:
        out("PROBE-OK-0")
        os.kill(child, signal.SIGKILL)
        sys.exit(7)
'''


class Check:
    def __init__(self):
        self.results: list[tuple[str, bool, str]] = []

    def __call__(self, name: str, ok: bool, detail: str = "") -> bool:
        self.results.append((name, bool(ok), detail))
        print(f"  [{'ĐẠT' if ok else 'HỎNG'}] {name}" + (f" ({detail})" if detail and not ok else ""))
        return bool(ok)


def pid_dead(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return True


class PtyReader:
    """Đọc đầu master của 'pane' (vai tmux) và tìm chữ trong đó."""

    def __init__(self, fd: int):
        self.fd, self.buf = fd, b""

    def pump(self, timeout: float) -> None:
        end = time.time() + timeout
        while time.time() < end:
            r, _, _ = select.select([self.fd], [], [], max(0.0, end - time.time()))
            if not r:
                return
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                return
            if not data:
                return
            self.buf += data

    def wait_for(self, pattern: bytes, timeout: float = 10) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if re.search(pattern, self.buf):
                return True
            self.pump(min(0.2, max(0.01, end - time.time())))
        return bool(re.search(pattern, self.buf))


def start_client(env: dict, args: list[str], rows: int = 50, cols: int = 220) -> tuple[int, int]:
    pid, master = pty.fork()
    if pid == 0:
        try:
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            os.execve("/usr/bin/python3", ["/usr/bin/python3", "-I", str(CLIENT), *args], env)
        except BaseException:
            os._exit(127)
    return pid, master


def wait_exit(pid: int, timeout: float) -> int | None:
    end = time.time() + timeout
    while time.time() < end:
        wpid, status = os.waitpid(pid, os.WNOHANG)
        if wpid == pid:
            return os.waitstatus_to_exitcode(status)
        time.sleep(0.05)
    return None


def load_gate():
    """Nạp probe_gate.py làm module (python -I không đặt thư mục của script vào sys.path)."""
    import importlib.util
    sys.dont_write_bytecode = True  # `python3 -I` bỏ qua PYTHONDONTWRITEBYTECODE: .pyc cũ cạnh mã làm hỏng thử đột biến
    spec = importlib.util.spec_from_file_location("probe_gate", GATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeCao:
    """CAO giả bằng http.server: ghi thân mỗi lời gọi run-step, trả theo `mode`."""

    def __init__(self):
        import http.server
        self.bodies, self.mode = [], "ok"
        self.tid, self.alive, self.deleted = "abcd1234", set(), []  # terminal của chế độ "timeout" (504)
        self.log: list[tuple[str, str]] = []  # (phương thức, đường dẫn) theo thứ tự đến
        self.delete_fail = False  # DELETE trả 500, terminal còn
        self.get_fail = 0  # số lần GET /terminals/<id> kế tiếp trả 500
        self.on_delete = None  # gọi với tid sau khi xoá (giả cổng ghi lý do kết thúc)
        fake = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, code: int, body) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                fake.log.append(("POST", self.path))
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
                fake.bodies.append(body)
                if "env_vars" in (body or {}):  # như CAO thật: run id lạ thì 404 trước khi có terminal
                    return self.reply(404, {"detail": "workflow run not found"})
                if fake.mode == "err":
                    return self.reply(502, {"detail": {"message": "x", "kind": "provider_init_failed",
                                                       "terminal_id": None}})
                if fake.mode == "timeout":  # như CAO thật: hết hạn run-step, terminal không bị đóng
                    return self.reply(504, {"detail": {"message": "did not complete", "kind": "timeout",
                                                       "terminal_id": fake.tid}})
                return self.reply(200, {"terminal_id": "abcd1234", "last_message": "PROBE-OK-1", "status": "completed"})

            def do_GET(self):
                fake.log.append(("GET", self.path))
                if self.path == "/sessions":
                    return self.reply(200, [])
                tid = self.path.rsplit("/", 1)[-1]
                if self.path.startswith("/terminals/") and fake.get_fail:
                    fake.get_fail -= 1
                    return self.reply(500, {"detail": "x"})
                if self.path.startswith("/terminals/") and tid in fake.alive:
                    return self.reply(200, {"status": "processing", "session_name": "s1", "name": "w1"})
                return self.reply(404, {"detail": "no"})

            def do_DELETE(self):
                fake.log.append(("DELETE", self.path))
                tid = self.path.rsplit("/", 1)[-1]
                if fake.delete_fail:
                    return self.reply(500, {"detail": "x"})
                if self.path.startswith("/terminals/") and tid in fake.alive:
                    fake.alive.discard(tid)
                    fake.deleted.append(tid)
                    if fake.on_delete:
                        fake.on_delete(tid)
                return self.reply(200, {})

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def self_test(base: Path | None) -> int:
    global CLAUDE_PROJECTS  # mục 13 trỏ tạm vào thư mục tạm (bản ghi phiên giả); trả lại trong `finally`
    projects_real = CLAUDE_PROJECTS
    if base is None and SCRATCH_BASE.is_dir():
        base = SCRATCH_BASE
    tmp = Path(tempfile.mkdtemp(prefix="ab-s2-selftest-", dir=base))
    check = Check()
    listener, gates, stop = None, [], threading.Event()
    try:
        L = Layout(tmp, "selftest")
        for d in (L.root, L.raw, L.records, L.cao_home / "tmp", L.root / "run"):
            d.mkdir(parents=True, exist_ok=True)
        fake = L.root / "fake-claude"
        fake.write_text(FAKE_CLAUDE)
        fake.chmod(0o700)
        pids_file = L.root / "fake-pids.json"
        cfg = gate_config(L, str(fake), L.root / "run", SETTINGS_RC, {"FAKE_PIDS": str(pids_file)})
        L.gate_cfg.write_text(json.dumps(cfg))
        L.client_cfg.write_text(json.dumps({"sock": str(L.sock), "raw": str(L.raw)}))
        tid = "ab12cd34"
        (L.cao_home / "tmp" / f"{tid}.prompt").write_text("probe system prompt\n")
        (L.cao_home / "tmp" / f"{tid}.prompt").chmod(0o600)

        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(L.sock))
        listener.listen(4)
        listener.settimeout(0.2)

        def accept_loop():  # vai của systemd Accept=yes: mỗi kết nối một tiến trình cổng
            while not stop.is_set():
                try:
                    conn, _ = listener.accept()
                except (socket.timeout, OSError):
                    continue
                fd = conn.detach()
                gates.append(subprocess.Popen(["/usr/bin/python3", "-I", str(GATE), "--fd", str(fd), "--config",
                                               str(L.gate_cfg)], pass_fds=[fd],
                                              stderr=open(L.raw / "gate-stderr.log", "ab")))
                os.close(fd)

        threading.Thread(target=accept_loop, daemon=True).start()
        sid = str(uuid.uuid4())
        prompt = str((L.cao_home / "tmp" / f"{tid}.prompt").resolve())
        args = ["--permission-mode", "auto", "--session-id", sid, "--append-system-prompt-file", prompt]
        env = {"PATH": "/usr/bin:/bin", "HOME": str(L.root), "TERM": "tmux-256color",
               "PROBE_CLIENT_CONFIG": str(L.client_cfg), "CAO_TERMINAL_ID": tid, "CAO_WORKFLOW_RUN_ID": "selftest",
               "CAO_WORKFLOW_STEP_ID": "propose", "CAO_WORKFLOW_GENERATION": "1"}

        print("1. Khởi động, argv, môi trường, kích thước ban đầu")
        cpid, master = start_client(env, args)
        pane = PtyReader(master)
        check("thấy banner của claude giả", pane.wait_for(rb"Claude Code v0\.0\.0-fake", 15), pane.buf[-300:].decode(errors="replace"))
        m = re.search(rb"ARGV (\[.*?\])\r\n", pane.buf)
        argv = json.loads(m.group(1)) if m else []
        check("argv giữ --permission-mode auto và --session-id",
              argv[:4] == ["--permission-mode", "auto", "--session-id", sid], str(argv[:4]))
        pf = argv[argv.index("--append-system-prompt-file") + 1] if "--append-system-prompt-file" in argv else ""
        check("tệp lời nhắc đã chép sang thư mục của cổng", pf.startswith(str(L.prompts)) and Path(pf).read_text() ==
              "probe system prompt\n", pf)
        check("cổng thêm --settings", argv[-2:] == ["--settings", json.dumps(SETTINGS_RC)], str(argv[-2:]))
        m = re.search(rb"ENV (\{.*?\})\r\n", pane.buf)
        envd = json.loads(m.group(1)) if m else {}
        check("môi trường: TERM theo danh sách, tắt màn hình phụ, tắt tự cập nhật; không xin thì không có biến M2d",
              envd == {"TERM": "tmux-256color", "CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN": "1",
                       "DISABLE_AUTOUPDATER": "1", M2D_ENV: None}, str(envd))
        check("cwd do cổng chọn", re.search(rb"CWD " + re.escape(str(L.root / "run").encode()) + rb"\r\n", pane.buf)
              is not None)
        check("kích thước ban đầu 50x220 đặt trước exec", b"SIZE 50 220" in pane.buf)
        fake_pids = json.loads(pids_file.read_text()) if pids_file.exists() else {"pid": -1}
        try:
            fds = [os.readlink(f) for f in Path(f"/proc/{fake_pids['pid']}/fd").iterdir()]
        except OSError:
            fds = ["?"]
        check("claude giả không giữ socket nào của cổng", fds != ["?"] and not any(x.startswith("socket:") for x in fds),
              str(fds))
        raw_argv = list(L.raw.glob(f"argv-{tid}-*.json"))
        rec = json.loads(raw_argv[0].read_text()) if raw_argv else {}
        check("client ghi argv, session-id che còn 8 ký tự",
              rec.get("argv", [None] * 5)[4] == sid[:8] + "…" and sid not in raw_argv[0].read_text(), str(rec)[:200])

        print("2. Chuyển byte nguyên vẹn (kể cả ^C ^Z ^\\ và khung paste)")
        payload = b"\x1b[200~hello\nworld\x03\x1a\x1c\x1b[201~"
        os.write(master, payload)
        ok = pane.wait_for(rb"GOT [0-9a-f]+\r\n", 5)
        got = b"".join(bytes.fromhex(h.decode()) for h in re.findall(rb"GOT ([0-9a-f]+)\r\n", pane.buf))
        check("byte tới claude giả đúng như gửi", ok and got == payload, got.hex())
        check("client vẫn sống sau ^C ^Z ^\\ (tty ở raw)", wait_exit(cpid, 0.3) is None)
        os.write(master, b"BIG\r")
        ok = pane.wait_for(rb"BIG-END\r\n", 10)
        lines = re.findall(rb"\r\nL(\d+)(?=\r\n)", pane.buf)
        check("300 dòng ra màn hình, đúng thứ tự", ok and [int(x) for x in lines] == list(range(1, 301)),
              f"{len(lines)} dòng")

        print("3. Đổi kích thước (SIGWINCH đi tới claude giả)")
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 160, 0, 0))
        check("claude giả thấy 40x160", pane.wait_for(rb"WINCH 40 160", 5))
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 220, 0, 0))
        check("claude giả thấy lại 50x220", pane.wait_for(rb"WINCH 50 220", 5))

        print("4. Pane bị hangup (như CAO xoá terminal): cổng giết nhóm tiến trình của claude giả")
        fake_pids = json.loads(pids_file.read_text())
        check("claude giả có nhóm tiến trình riêng", fake_pids["pgid"] == fake_pids["pid"])
        check("tiến trình con bỏ qua SIGHUP đang sống", not pid_dead(fake_pids["child"]))
        os.close(master)
        code = wait_exit(cpid, 5)
        check("client thoát khi pane bị hangup", code is not None, str(code))
        end, dead = time.time() + 10, False
        while time.time() < end and not dead:
            dead = pid_dead(fake_pids["pid"]) and pid_dead(fake_pids["child"])
            time.sleep(0.1)
        check("claude giả và con bỏ qua SIGHUP đều chết trong 10 giây", dead)
        recs = [json.loads(p.read_text()) for p in L.records.glob(f"{tid}-*.json")]
        r0 = recs[0] if recs else {}
        check("sổ của cổng: kết thúc vì client đóng, đã gửi SIGHUP rồi SIGTERM",
              r0.get("end_reason") == "client_closed" and r0.get("signals", [])[:2] == ["SIGHUP", "SIGTERM"],
              str({k: r0.get(k) for k in ("end_reason", "signals")}))
        check("sổ của cổng: 2 lần đổi kích thước, 1 khung paste, thấy banner",
              len(r0.get("winsizes", [])) == 2 and r0.get("pastes_open") == 1 and "t_banner" in r0)
        pre = list(L.records.glob(f"{tid}-*.pre.txt"))
        check("cổng ghi màn hình trước lời giao (có banner), không có phím nào trước lời giao",
              bool(pre) and "Claude Code v0.0.0-fake" in pre[0].read_text() and "GOT " not in pre[0].read_text()
              and r0.get("bytes_before_paste") == 0,
              str(r0.get("bytes_before_paste")))

        print("5. Đường thoát bình thường: /exit, mã thoát chuyển về client")
        pids_file.unlink()
        cpid, master = start_client(env, args)
        pane = PtyReader(master)
        pane.wait_for(rb"Claude Code v0\.0\.0-fake", 15)
        os.write(master, b"/exit\r")
        check("claude giả in PROBE-OK-0", pane.wait_for(rb"PROBE-OK-0", 5))
        code = wait_exit(cpid, 10)
        pane.pump(0.3)
        check("client thoát với mã của claude giả (7)", code == 7, str(code))
        os.close(master)

        print("5b. Lỗi giữa chừng trong cổng (khung quá lớn): cổng vẫn giết nhóm của claude giả")
        pids_file.unlink(missing_ok=True)
        tid2 = "ef56ab78"
        (L.cao_home / "tmp" / f"{tid2}.prompt").write_text("p\n")
        (L.cao_home / "tmp" / f"{tid2}.prompt").chmod(0o600)
        args2 = ["--permission-mode", "auto", "--session-id", sid, "--append-system-prompt-file",
                 str((L.cao_home / "tmp" / f"{tid2}.prompt").resolve())]
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.connect(str(L.sock))
            c.sendall(json.dumps({"argv": ["claude", *args2], "rows": 50, "cols": 220, "term": "xterm-256color",
                                  "ids": {"CAO_TERMINAL_ID": tid2}, "t_start": time.time()}).encode() + b"\n")
            end = time.time() + 10
            while time.time() < end and not pids_file.exists():
                time.sleep(0.1)
            time.sleep(0.3)
            fp = json.loads(pids_file.read_text()) if pids_file.exists() else {"pid": -1, "child": -1}
            c.sendall(b"D" + struct.pack(">I", 1 << 21))
            end, dead = time.time() + 10, False
            while time.time() < end and not dead:
                dead = fp["pid"] > 0 and pid_dead(fp["pid"]) and pid_dead(fp["child"])
                time.sleep(0.1)
        check("claude giả và con bỏ qua SIGHUP đều chết sau lỗi của cổng", dead, str(fp))
        r2 = gate_record(L, tid2)
        check("sổ của cổng ghi kết thúc vì lỗi cổng", r2.get("end_reason") == "gate_error", str(r2.get("end_reason")))

        print("6. Cổng từ chối cờ cấm và tệp lời nhắc là symlink")
        cpid, master = start_client(env, ["--dangerously-skip-permissions", *args])
        pane = PtyReader(master)
        code = wait_exit(cpid, 10)
        pane.pump(0.3)
        check("--dangerously-skip-permissions: client thoát 126, in một dòng lỗi",
              code == 126 and b"probe-gate: " in pane.buf and b"Claude Code" not in pane.buf, str(code))
        os.close(master)
        link = L.cao_home / "tmp" / f"{tid}.prompt"
        link.unlink()
        secret = L.root / "secret.txt"
        secret.write_text("do-not-read\n")
        link.symlink_to(secret)
        cpid, master = start_client(env, args)
        pane = PtyReader(master)
        code = wait_exit(cpid, 10)
        pane.pump(0.3)
        check("lời nhắc là symlink: từ chối, không chạy claude giả", code == 126 and b"Claude Code" not in pane.buf,
              str(code))
        os.close(master)

        print("7. Tệp unit (kiểm cú pháp ở thư mục tạm, không cài, không chạy)")
        if shutil.which("systemd-analyze"):
            udir = L.root / "units"
            udir.mkdir()
            for name, text in unit_files(L, True).items():
                (udir / name).write_text(text)
            p = subprocess.run(["systemd-analyze", "--user", "verify", str(udir / SOCKET_UNIT),
                                str(udir / SERVICE_UNIT)], capture_output=True, text=True, timeout=60)
            noise = [l for l in p.stderr.splitlines() if "agent-bridge-exec-probe" in l]
            check("systemd-analyze --user verify không báo lỗi cho hai tệp unit", p.returncode == 0 and not noise,
                  (p.stderr or "").strip()[:300])
        else:
            print("  (bỏ qua: không có systemd-analyze)")

        print("8. Danh sách cho phép của cổng (gọi thẳng build_argv, không chạy gì)")
        gate = load_gate()
        prompt_ok = str((L.cao_home / "tmp" / f"{tid}.prompt"))
        link.unlink()
        Path(prompt_ok).write_text("probe system prompt\n")
        Path(prompt_ok).chmod(0o600)
        bad = [["--permission-mode=bypassPermissions"],
               ["--permission-mode", "auto", "--permission-mode", "bypassPermissions"],
               ["--permission-mode", "bypassPermissions"], ["--permission-mode", "auto", "--permission-mode", "plan"],
               ["--disallowedTools", "bypassPermissions"], ["-pc", "hi"], ["-p", "hi"], ["--print"], ["-c"], ["-r"],
               ["--allowedTools", "Bash"], ["--allowed-tools", "Bash"], ["--system-prompt", "x"],
               ["--append-system-prompt", "x"], ["--append-system-prompt-file=/etc/passwd"],
               ["--append-system-prompt-file", "/etc/passwd"], ["--setting-sources", "user"],
               ["--permission-prompt-tool", "x"], ["--fork-session"], ["--debug-file", "/tmp/x"], ["-d"],
               ["--tools", "default"], ["--remote-control"], ["--dangerously-skip-permissions"],
               ["--allow-dangerously-skip-permissions"], ["--mcp-config", "x"], ["--strict-mcp-config"],
               ["--settings", "{}"], ["--settings={}"], ["--add-dir", "/"], ["--plugin-dir", "x"], ["--agent", "host"],
               ["--resume", "x"], ["--continue"], ["hello"], ["--model", "--dangerously-skip-permissions"],
               ["--model=opus"], ["--model", "a b"], ["--session-id", "not-a-uuid"], ["--model"]]
        grec = gate.Record(str(L.records), "argvtest")
        gcfg = gate_config(L, "/bin/true", L.root / "run", None)
        leaked = []
        for extra in bad:
            try:
                gate.build_argv(["claude", "--session-id", sid, *extra], gcfg, tid, grec)
                leaked.append(extra)
            except PermissionError:
                pass
        check(f"cổng từ chối cả {len(bad)} dạng argv nguy hiểm hay lạ", not leaked, str(leaked))
        try:
            gate.build_argv(["claude", "--allowedTools", "Bash"], gcfg, tid, grec)
        except PermissionError:
            pass
        check("argv lạ vẫn được ghi vào sổ trước khi từ chối", grec.data.get("unknown_args") == ["--allowedTools", "Bash"],
              str(grec.data.get("unknown_args")))
        good = ["claude", "--permission-mode", "auto", "--session-id", sid, "--model", "opus", "--effort", "high",
                "--fallback-model", "sonnet", "--disallowedTools", "Agent", "--append-system-prompt-file", prompt_ok]
        try:
            out = gate.build_argv(good, gcfg, tid, grec)
        except PermissionError as e:
            out = [str(e)]
        check("argv CAO có thể sinh cho profile host thì đi qua", out[:5] == ["/bin/true", "--permission-mode", "auto",
                                                                             "--session-id", sid], str(out[:5]))

        print("9. CAO giả: run-step không gửi env_vars; lỗi CAO là lỗi bản thử, không phải số đo")
        fake_cao = FakeCao()
        cao = Cao(fake_cao.port)
        L.records.mkdir(parents=True, exist_ok=True)
        fake_cao.mode = "err"
        r = run_step(cao, L, "m5-1", "x", L.root / "run", teardown=False, timeout=5)
        check("thân run-step không có env_vars", fake_cao.bodies and "env_vars" not in fake_cao.bodies[-1],
              str(fake_cao.bodies[-1:]))
        check("CAO 502: ghi lỗi bản thử", r["probe_error"] == "CAO trả HTTP 502 (provider_init_failed)",
              str(r["probe_error"]))
        why = stop_reason("m5-1", r) or ""
        check("CAO 502: lý do dừng là lỗi bản thử, không phải hộp thoại", why.startswith("m5-1: lỗi bản thử"), why)
        fake_cao.mode = "ok"
        r = run_step(cao, L, "m5-2", "x", L.root / "run", teardown=False, timeout=5)
        check("CAO 200: không có lỗi bản thử, không dừng", r["probe_error"] is None and stop_reason("m5-2", r) is None,
              str(r["probe_error"]))
        check("504 khi claude đã chạy và đang hỏi là số đo",
              classify(504, {"detail": {"kind": "timeout"}}, {"t_spawn": 1.0},
                       ["idle", "processing", "waiting_user_answer"]) is None)
        check("504 trước khi claude chạy là lỗi bản thử",
              classify(504, {"detail": {"kind": "timeout"}}, {}, ["http_404"]) == "CAO trả HTTP 504 (timeout)")
        check("cổng từ chối argv là lỗi bản thử", classify(502, None, {"refused": "x", "t_spawn": None}, [])
              == "cổng thử từ chối argv của CAO")
        d = dialog_report([], {"enters_before_paste": 1}, {"trust": 1, "accept": 0, "nudge": 0})
        check("Enter trả lời hộp thoại tin thư mục: không dừng", not d["stop"] and d["auto_answered"])
        d = dialog_report(["  1. No\n> 2. Yes, I accept\n"], {"enters_before_paste": 1, "downs_before_paste": 1},
                          {"trust": 0, "accept": 1, "nudge": 0})
        check("CAO bấm Yes, I accept: dừng, hỏi Linh", d["stop"] and d["auto_consent_accepted"])
        d = dialog_report(["Enter to confirm"], {"enters_before_paste": 2}, {"trust": 1, "accept": 0, "nudge": 0})
        check("Enter không giải thích được: dừng, hỏi Linh", d["stop"] and d["unexplained_keys"])
        d = dialog_report([], {"enters_before_paste": 1}, {"trust": 0, "accept": 0, "nudge": 1})
        check("lời mời đổi model (trả lời bằng \"2\") không giải thích một Enter: dừng", d["stop"])

        print("9b. Kiểm unit chờ daemon-reload với một systemctl giả (có unit tên bắt đầu bằng -)")
        fake_sc = L.root / "fake-systemctl"
        fake_sc.write_text('''#!/bin/sh
case "$*" in
  *list-units*) [ "$FAKE_SC" = listfail ] && exit 1; printf '%s\\n' '-.mount loaded active mounted Root' 'a.service loaded active running A'; exit 0;;
esac
[ "$FAKE_SC" = showfail ] && exit 1
seen=0; n=0
for x in "$@"; do
  if [ $seen = 1 ]; then n=$((n+1)); if [ "$FAKE_SC" = yes ] && [ $n = 2 ]; then echo yes; else echo no; fi; fi
  [ "$x" = "--" ] && seen=1
  case "$x" in -.mount) [ $seen = 0 ] && { echo "invalid option" >&2; exit 1; };; esac
done
[ "$FAKE_SC" = short ] && exit 0
exit 0
''')
        fake_sc.chmod(0o700)
        res = {}
        old_sc = os.environ.get("FAKE_SC")
        for mode in ("ok", "yes", "listfail", "showfail"):
            os.environ["FAKE_SC"] = mode
            res[mode] = units_needing_reload(str(fake_sc))
        if old_sc is None:
            os.environ.pop("FAKE_SC", None)
        else:
            os.environ["FAKE_SC"] = old_sc
        check("tên unit đặt sau --: đếm đúng 0 và 1", res["ok"] == 0 and res["yes"] == 1, str(res))
        check("systemctl hỏng: không kiểm được (None), không phải 0", res["listfail"] is None and res["showfail"] is None,
              str(res))

        print("10. Phần dọn: một việc hỏng hay treo không bỏ qua việc sau; cao-server chết cả nhóm")
        L2 = Layout(tmp / "cl", "selftest")
        L2.root.mkdir(parents=True)
        proc = subprocess.Popen(["/bin/sh", "-c", "sleep 300 & exec sleep 301"], start_new_session=True,
                                stdin=subprocess.DEVNULL)
        time.sleep(0.3)
        kids = [int(x) for x in Path(f"/proc/{proc.pid}/task/{proc.pid}/children").read_text().split()]
        ran = []
        steps_ = [("hỏng", lambda: 1 / 0), ("treo", lambda: sh(["sleep", "5"], timeout=1)),
                  ("sau cùng", lambda: ran.append(1))]
        done = do_cleanup(L2, cao, proc, steps_, {}, False, docker=False)
        check("việc hỏng và việc treo ghi lỗi, việc sau vẫn chạy",
              str(done.get("hỏng")).startswith("lỗi ZeroDivisionError") and
              str(done.get("treo")).startswith("lỗi TimeoutExpired") and ran == [1], str(done))
        check("cao-server giả và con của nó (cùng nhóm) đều chết",
              proc.poll() is not None and all(pid_dead(k) for k in kids), str(kids))
        check("thư mục tạm của lần dọn đã xoá", done.get("root_removed") is True and not L2.root.exists())

        print("11. Tín hiệu: SIGTERM/SIGHUP/SIGINT đưa tới phần dọn; trong lúc dọn chỉ ghi lại")
        state: dict = {}
        old = {sg: signal.getsignal(sg) for sg in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)}
        try:
            guard_signals(state)
            for sg in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
                got = None
                try:
                    os.kill(os.getpid(), sg)
                    time.sleep(1)
                except Interrupted as e:
                    got = str(e)
                check(f"{signal.Signals(sg).name} ném Interrupted", got == signal.Signals(sg).name, str(got))
            state["cleaning"] = True
            os.kill(os.getpid(), signal.SIGHUP)
            time.sleep(0.2)
            check("tín hiệu trong lúc dọn chỉ được ghi lại", state.get("late_signals") == ["SIGHUP"])
        finally:
            for sg, h in old.items():
                signal.signal(sg, h)

        print("12. Kiểm --stamp và --scratch")
        check("--stamp lạ bị từ chối", check_args("old/../x", None) is not None and check_args("20261214-101500", None)
              is None)
        check("--scratch có khoảng trắng hay ngoài thư mục tạm bị từ chối",
              check_args("20261214-101500", Path("/tmp/a b")) is not None and
              check_args("20261214-101500", Path("/etc/x")) is not None and
              check_args("20261214-101500", Path("rel/x")) is not None)
        if SCRATCH_BASE in tmp.resolve().parents:
            check("--scratch trong thư mục tạm, ngoài repo: nhận", check_args("20261214-101500", tmp / "s") is None,
                  str(check_args("20261214-101500", tmp / "s")))
            (tmp / "g").mkdir()
            subprocess.run(["git", "init", "-q", str(tmp / "g")], check=True, timeout=30)
            check("--scratch nằm trong repo git: từ chối", check_args("20261214-101500", tmp / "g" / "s") is not None)

        self_test_run2(check, tmp, L, cao, fake_cao)
        self_test_run3(check, tmp, L, cao, fake_cao, env, fake)
    finally:
        CLAUDE_PROJECTS = projects_real
        stop.set()
        if listener:
            listener.close()
        for g in gates:
            try:
                g.wait(5)
            except subprocess.TimeoutExpired:
                g.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    bad = [n for n, ok, _ in check.results if not ok]
    print(f"\nTự thử: {len(check.results) - len(bad)}/{len(check.results)} đạt.")
    return 1 if bad else 0


def self_test_run2(check: Check, tmp: Path, L: Layout, cao: Cao, fake_cao: FakeCao) -> None:
    """Phần thêm cho lần chạy thứ hai: --only, quy tắc 504 của M2b/M2c, màn hình suốt bước, giờ lượt, banner."""
    global CLAUDE_PROJECTS
    print("13. --only: phân tích và --plan khớp với các bước sẽ chạy")
    check("--only hợp lệ: theo thứ tự m2b, m2c, m3, m11, bỏ trùng",
          parse_only("m11,m2b,m3,m2b") == (("m2b", "m3", "m11"), None), str(parse_only("m11,m2b,m3,m2b")))
    check("--only có bước lạ: từ chối", parse_only("m2b,m5")[0] is None and parse_only("m2b,m5")[1] is not None)
    check("--only rỗng hay có phần tử rỗng: từ chối", all(parse_only(x)[0] is None and parse_only(x)[1]
                                                        for x in ("", " ", ",", "m2b,,m3")))
    check("không có --only: chạy đủ", parse_only(None) == (None, None))
    p = subprocess.run(["/usr/bin/python3", "-I", str(PROBE_DIR / "run_probe.py"), "--plan", "--only", "m2b,bogus"],
                       capture_output=True, text=True, timeout=60, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    check("--only lạ qua dòng lệnh: argparse báo lỗi (mã 2)", p.returncode == 2 and "bogus" in p.stderr, str(p.returncode))
    full, part = plan(L), plan(L, ONLY_STEPS)
    only11 = plan(L, ("m11",))
    check("--plan với --only: không có M5, M1, M2, M7, xuất commit; có M2b, M2c, M2d, M3, M11 theo thứ tự",
          all(x not in part for x in ("M5 lần 1", "**M1**", "**M2**", "## 2. M7", "Xuất đúng commit")) and
          [part.index(f"**{STEP_NAMES[x]}**") for x in ONLY_STEPS] == sorted(part.index(f"**{STEP_NAMES[x]}**")
                                                                          for x in ONLY_STEPS))
    check("--plan với --only (đủ năm bước): hạn mới, màn hình suốt bước, giờ lượt, 5 phiên",
          "hạn 240 giây" in part and "hạn 300 giây" in part and "step-<bước>-screens.txt" in part and
          "cao_lag_s" in part and "Có 5 phiên Claude Code thật" in part and "NoNewPrivileges=yes\n" not in part)
    check("--plan: thời gian là ước tính, có chốt từng lệnh và tổng tệ nhất, không còn \"chốt cứng\" cho cả lần chạy",
          "không phải chốt cứng" in part and "POST run-step (hạn 240 + 400): 640 giây" in part and
          f"tổng ≈ {sum(v for _, v in worst_case(ONLY_STEPS))} giây" in part and "Chốt cứng" not in part)
    check("--plan: màn hình là màn hình đầy đủ của phiên thật, có thể có tên tệp và kết quả công cụ, không commit",
          "màn hình đầy đủ của một phiên Claude thật" in part and "tên các tệp Claude đã đọc" in part and
          "không bao giờ commit" in part and "5 màn hình đầu và 25 màn hình mới nhất" in part)
    check("--plan: mọi bước không trả 200 có terminal thì xoá, chưa chắc xoá thì dừng (cả khi không có M2b/M2c)",
          all("**Terminal sau một bước không trả 200.**" in x and "dừng các phiên sau" in x for x in (part, full, only11)))
    check("--plan không --only vẫn kể đủ, thêm M2c sau M2b",
          all(x in full for x in ("M5 lần 1", "**M1**", "**M2**", "## 2. M7", "**M2b**", "**M2c**", "**M3**",
                                  "**M11**")) and full.index("**M2b**") < full.index("**M2c**") < full.index("**M3**"))
    check("--only m11: không dựng repo tạm, không nói tới 504 của M2b/M2c",
          "## 4. Repo tạm" not in only11 and "cao_missed_completion" not in only11 and "**M11**" in only11)
    check("chữ người dùng đọc dùng \"bạn\", không còn đại từ \"anh\"",
          not re.search(r"\banh\b", full + part + summary_markdown({"stamp": "x"})))

    print("14. Giờ lượt từ bản ghi phiên giả (hand-back được trả lời, task-notification không)")
    T = 1_800_000_000.0

    def iso(t: float) -> str:
        return datetime.fromtimestamp(t).astimezone().isoformat()

    def ev(**kw) -> str:
        return json.dumps(kw)

    lines = [
        ev(type="user", timestamp=iso(T), origin={"kind": "human"}, message={"role": "user", "content": "làm đi"}),
        ev(type="assistant", timestamp=iso(T + 1), message={"content": [
            {"type": "tool_use", "id": "t1", "name": "Agent", "input": {"prompt": "x"}}]}),
        ev(type="user", timestamp=iso(T + 1.5), message={"content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "Async agent launched "
                                                                                          "successfully."}]}]}),
        ev(type="user", timestamp=iso(T + 1.6), isMeta=True, turnCompanion=True,
           message={"content": "<system-reminder>x</system-reminder>"}),
        ev(type="assistant", timestamp=iso(T + 3), message={"content": [{"type": "text", "text": "task=yes"}]}),
        ev(type="system", subtype="turn_duration", timestamp=iso(T + 3.1), pendingBackgroundAgentCount=1),
        ev(type="user", timestamp=iso(T + 5), isMeta=True, origin={"kind": "peer", "handback": True},
           message={"content": "[Subagent hand-back] sub-ok"}),
        ev(type="assistant", timestamp=iso(T + 6), message={"content": [{"type": "text", "text": "ok"}]}),
        ev(type="system", subtype="turn_duration", timestamp=iso(T + 6.2), pendingBackgroundAgentCount=0),
        ev(type="user", timestamp=iso(T + 7), origin={"kind": "task-notification"}, queueTranscriptOnly=True,
           message={"content": "<task-notification>xong</task-notification>"}),
        ev(type="assistant", timestamp=iso(T + 8), isSidechain=True, message={"content": [{"type": "text", "text": "z"}]}),
        # Mục api-request-blob của Claude Code 2.1.332: bản chép lời gửi API, không timestamp, không isSidechain
        ev(type="api-request-blob", hash="h1", sessionId="s", message={"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "Async agent launched successfully."},
            {"type": "text", "text": "<task-notification>xong</task-notification>"}]}),
        ev(type="api-request-blob", hash="h2", sessionId="s", message={"role": "system", "content": [
            {"type": "text", "text": "s"}, {"type": "tool_addition"}]}),
        "không phải json",
    ]
    tu = turns_from_lines(lines)
    tl = tools_from_lines(lines)
    check("mục api-request-blob ở cuối không đổi lượt, giờ xong hay đếm công cụ",
          tl["tool_uses"] == 1 and tl["agent_async_launched"] is True and tl["t_agent_result"] is None and
          turns_from_lines(lines[:11] + lines[13:]) == tu, str(tl))
    check("hai lượt thêm: hand-back được trả lời, task-notification (chỉ ghi vào bản ghi) không",
          tu["extra_total"] == 2 and tu["extra_answered"] == 1 and
          [(x["kind"], x["answered"], x["transcript_only"]) for x in tu["extra_turns"]] ==
          [("hand_back", True, False), ("task_notification", False, True)], str(tu["extra_turns"]))
    check("Claude đã xong: giờ turn_duration cuối, số tác vụ nền còn chờ của nó",
          tu["claude_done"] and abs(tu["t_last_turn_end"] - (T + 6.2)) < 0.01 and abs(tu["t_last_text"] - (T + 6)) < 0.01
          and tu["pending_background_agents"] == 0, str(tu))
    tm = turn_timing(tu, [("idle", T - 1), ("processing", T + 0.5)], 504, T + 240, T - 0.5)
    check("CAO không bao giờ báo completed: cao_never_completed, không có cao_lag_s",
          tm["cao_never_completed"] is True and tm["cao_lag_s"] is None and tm["claude_done_after_prompt_s"] == 6.7,
          str(tm))
    tm = turn_timing(tu, [("processing", T), ("completed", T + 9.2)], 200, T + 10, T)
    check("CAO báo completed 3 giây sau Claude: cao_lag_s 3.0",
          tm["cao_never_completed"] is False and tm["cao_lag_s"] == 3.0 and tm["cao_completed_source"] == "trang_thai",
          str(tm))
    t3 = turns_from_lines(lines[:5])
    check("chưa có turn_duration sau chữ cuối: Claude chưa xong", t3["claude_done"] is False and t3["extra_total"] == 0)
    late = lines[:9] + [
        ev(type="user", timestamp=iso(T + 7), isMeta=True, origin={"kind": "peer", "handback": True},
           message={"content": "[Subagent hand-back] lần hai"}),
        ev(type="assistant", timestamp=iso(T + 8), message={"content": [
            {"type": "tool_use", "id": "t9", "name": "Bash", "input": {"command": "true"}}]})]
    check("A: lượt thật đến muộn rồi Claude gọi công cụ, chưa có chữ hay turn_duration sau đó: chưa xong",
          turns_from_lines(late)["claude_done"] is False, str(turns_from_lines(late)["claude_done"]))
    late2 = lines[:9] + [
        ev(type="user", timestamp=iso(T + 7), origin={"kind": "task-notification"}, queueTranscriptOnly=True,
           message={"content": "<task-notification>xong</task-notification>"}),
        ev(type="assistant", timestamp=iso(T + 8), message={"content": [
            {"type": "tool_use", "id": "t8", "name": "Bash", "input": {"command": "true"}}]})]
    check("A2: sau turn_duration Claude lại gọi công cụ (không chữ, không turn_duration mới): chưa xong",
          turns_from_lines(late2)["claude_done"] is False, str(turns_from_lines(late2)["claude_done"]))
    tb = turns_from_lines(lines[:6])
    check("B: tác vụ nền còn chờ nhưng turn_duration sau chữ cuối và sau lời giao: xong, ghi số tác vụ còn chờ",
          tb["claude_done"] is True and tb["pending_background_agents"] == 1, str(tb))
    tc = turns_from_lines(lines[:7])
    check("C: hand-back thật chưa được trả lời: chưa xong", tc["claude_done"] is False, str(tc["claude_done"]))
    tm = turn_timing(tu, [("processing", T), ("completed", T + 7), ("processing", T + 8), ("completed", T + 9.2),
                          ("http_200", T + 10)], 200, T + 10, T)
    check("CAO nhảy completed → processing → completed: cao_lag_s đo từ lần completed cuối, ghi 1 lần nhảy",
          tm["cao_lag_s"] == 3.0 and tm["cao_completed_flaps"] == 1, str(tm))
    tl = tools_from_lines(lines)
    check("Agent không có run_in_background, kết quả \"Async agent launched\"",
          tl["agent_background"] == ["khong_co"] and tl["agent_async_launched"] is True and tl["subagent_ok"], str(tl))
    fg = [ev(type="assistant", message={"content": [{"type": "tool_use", "id": "t2", "name": "Agent",
                                                     "input": {"prompt": "x", "run_in_background": False}}]}),
          ev(type="user", message={"content": [{"type": "tool_result", "tool_use_id": "t2", "content": "sub-ok"}]})]
    tl = tools_from_lines(fg)
    check("Agent run_in_background false, kết quả không phải chạy nền",
          tl["agent_background"] == ["false"] and tl["agent_async_launched"] is False, str(tl))
    check("không có lời gọi Agent: có/không chạy nền là None", tools_from_lines(lines[:1])["agent_async_launched"] is None)

    print("15. 504 khi Claude đã xong (M2b/M2c) là số đo; terminal còn lại được xoá")
    to = {"detail": {"kind": "timeout", "terminal_id": "x"}}
    check("classify: 504 + Claude đã xong (M2b/M2c) → không phải lỗi bản thử",
          classify(504, to, {"t_spawn": 1.0}, ["idle", "processing"], claude_done=True) is None)
    check("classify: 504 + Claude chưa xong → lỗi bản thử",
          classify(504, to, {"t_spawn": 1.0}, ["idle", "processing"], claude_done=False) == "CAO trả HTTP 504 (timeout)")
    check("classify: bước khác không truyền claude_done → 504 vẫn là lỗi bản thử",
          classify(504, to, {"t_spawn": 1.0}, ["processing"]) == "CAO trả HTTP 504 (timeout)")
    proj = tmp / "projects"
    (proj / "-probe").mkdir(parents=True)
    CLAUDE_PROJECTS = proj
    sid_done, sid_open = str(uuid.uuid4()), str(uuid.uuid4())
    (proj / "-probe" / f"{sid_done}.jsonl").write_text("\n".join(lines))
    (proj / "-probe" / f"{sid_open}.jsonl").write_text("\n".join(lines[:5]))
    fake_cao.mode = "timeout"
    for tid_, sid_ in (("cd34ef56", sid_done), ("de45f067", sid_open)):
        (L.records / f"{tid_}-1.json").write_text(json.dumps({"sid": sid_, "t_spawn": T, "t_first_paste": T - 0.5}))
    fake_cao.tid, fake_cao.alive = "cd34ef56", {"cd34ef56"}
    r = run_step(cao, L, "m2b", "x", L.root / "run", teardown=True, timeout=5, done_504_ok=True)
    check("run_step M2b: 504 + Claude đã xong → cao_missed_completion, không lỗi, không dừng",
          r["probe_error"] is None and r["cao_missed_completion"] is True and stop_reason("m2b", r) is None and
          r["timing"]["cao_never_completed"] is True, str({k: r[k] for k in ("probe_error", "cao_missed_completion")}))

    def gate_ends(tid_: str, group_alive=False) -> None:  # giả cổng: kết nối đóng, ghi lý do và nhóm tiến trình
        f = L.records / f"{tid_}-1.json"
        rec_ = json.loads(f.read_text()) if f.exists() else {}
        f.write_text(json.dumps({**rec_, "end_reason": "client_closed", "group_alive_after": group_alive}))

    fake_cao.on_delete = gate_ends
    mc = delete_if_alive(cao, L, "cd34ef56", wait=0.3)
    check("terminal còn sau 504: GET 200, DELETE, GET 404, cổng đóng, nhóm chết → đã chắc xoá",
          mc["get_before"] == 200 and mc["delete_http"] == 200 and mc["get_after"] == 404 and mc["gate_closed"]
          and mc["group_alive_after"] is False and mc["gone"] is True and fake_cao.deleted == ["cd34ef56"], str(mc))
    n_del = len([x for x in fake_cao.log if x[0] == "DELETE"])
    mc = delete_if_alive(cao, L, "cd34ef56", wait=0.3)
    check("GET đã 404 và cổng đã đóng: không gửi DELETE, đã chắc xoá",
          mc["delete_http"] is None and mc["gone"] is True and
          len([x for x in fake_cao.log if x[0] == "DELETE"]) == n_del, str(mc))
    (L.records / "0a1b2c3d-1.json").write_text(json.dumps({"t_spawn": T}))
    mc = delete_if_alive(cao, L, "0a1b2c3d", wait=0.3)
    check("GET 404 mà cổng chưa đóng kết nối: chưa chắc xoá", mc["gone"] is False and mc["gate_closed"] is False,
          str(mc))
    gate_ends("0a1b2c3d", group_alive=True)
    mc = delete_if_alive(cao, L, "0a1b2c3d", wait=0.3)
    check("cổng ghi nhóm tiến trình còn sống: chưa chắc xoá", mc["gone"] is False, str(mc))
    fake_cao.alive, fake_cao.delete_fail = {"1a2b3c4d"}, True
    mc = delete_if_alive(cao, L, "1a2b3c4d", wait=0.3)
    check("DELETE trả 500, terminal còn: chưa chắc xoá", mc["delete_http"] == 500 and mc["get_after"] == 200 and
          mc["gone"] is False, str(mc))
    fake_cao.alive, fake_cao.delete_fail, fake_cao.get_fail = {"1a2b3c4e"}, False, 1
    mc = delete_if_alive(cao, L, "1a2b3c4e", wait=0.3)
    check("GET đầu trả 500 (không phải 404): vẫn gửi DELETE, rồi GET 404 + cổng đóng → đã chắc xoá",
          mc["get_before"] == 500 and mc["delete_http"] == 200 and mc["gone"] is True, str(mc))
    fake_cao.alive = set()
    r = run_step(cao, L, "m11", "x", L.root / "run", teardown=False, timeout=5)
    check("run_step bước khác: 504 vẫn là lỗi bản thử dù Claude đã xong", r["probe_error"] == "CAO trả HTTP 504 (timeout)"
          and r["cao_missed_completion"] is False)
    fake_cao.tid = "de45f067"
    r = run_step(cao, L, "m2c", "x", L.root / "run", teardown=True, timeout=5, done_504_ok=True)
    check("run_step M2c: 504 + Claude chưa xong → lỗi bản thử, dừng",
          r["probe_error"] == "CAO trả HTTP 504 (timeout)" and not r["cao_missed_completion"] and
          (stop_reason("m2c", r) or "").startswith("m2c: lỗi bản thử"), str(r["probe_error"]))
    L.gate_cfg.parent.mkdir(parents=True, exist_ok=True)
    S2: dict = {}
    steps2: dict = {}
    fake_cao.log.clear()
    fake_cao.tid, fake_cao.alive = "2b3c4d5e", {"2b3c4d5e"}
    (L.records / "2b3c4d5e-1.json").write_text(json.dumps({"sid": sid_done, "t_spawn": T, "t_first_paste": T - 0.5}))
    m2x_step(cao, L, S2, steps2, "m2b", "x", "PROBE-OK-4", "/bin/true", SETTINGS_RC, delete_wait=0.3)
    fake_cao.tid, fake_cao.alive = "3c4d5e6f", {"3c4d5e6f"}
    (L.records / "3c4d5e6f-1.json").write_text(json.dumps({"sid": sid_done, "t_spawn": T, "t_first_paste": T - 0.5}))
    m2x_step(cao, L, S2, steps2, "m2c", "x", "PROBE-OK-4c", "/bin/true", SETTINGS_RC, delete_wait=0.3)
    posts = [i for i, x in enumerate(fake_cao.log) if x == ("POST", "/terminals/run-step")]
    dels = [i for i, x in enumerate(fake_cao.log) if x == ("DELETE", "/terminals/2b3c4d5e")]
    check("m2x_step: 504 khi Claude đã xong → terminal M2b bị xoá trước lời gọi run-step của M2c",
          len(posts) == 2 and len(dels) == 1 and posts[0] < dels[0] < posts[1], str(fake_cao.log))
    check("m2x_step: kết quả ghi đã chắc xoá, số tác vụ nền còn chờ, không lỗi bản thử",
          S2["m2b"]["terminal_cleanup"]["gone"] is True and S2["m2b"]["pending_background"] == 0 and
          S2["m2b"]["probe_error"] is None and S2["m2c"]["terminal_cleanup"]["gone"] is True, str(S2["m2b"]))
    fake_cao.tid, fake_cao.alive, fake_cao.delete_fail = "4d5e6f70", {"4d5e6f70"}, True
    (L.records / "4d5e6f70-1.json").write_text(json.dumps({"sid": sid_done, "t_spawn": T, "t_first_paste": T - 0.5}))
    try:
        m2x_step(cao, L, S2, steps2, "m2c", "x", "PROBE-OK-4c", "/bin/true", SETTINGS_RC, delete_wait=0.3)
        stopped = None
    except Stop as e:
        stopped = str(e)
    check("m2x_step: xoá terminal hỏng → Stop, kết quả vẫn ghi việc xoá chưa chắc",
          stopped is not None and "chưa chắc đã xoá" in stopped and S2["m2c"]["terminal_cleanup"]["gone"] is False,
          str(stopped))
    fake_cao.delete_fail = False
    fake_cao.alive = {"5e6f7081"}
    (L.records / "5e6f7081-1.json").write_text(json.dumps({"t_spawn": T, "t_first_paste": T - 0.5}))
    rw = {"http": 504, "tid": "5e6f7081", "probe_error": None, "startup_dialog": False, "rec": {},
          "statuses": ["processing", "waiting_user_answer"],
          "dialogs": {"auto_consent_accepted": False, "unexplained_keys": 0}}
    finish_step(cao, L, "m3", rw, steps2, delete_wait=0.3)
    check("finish_step: bước nào trả khác 200 (504 khi đang hỏi) mà có terminal → xoá, chắc xoá thì đi tiếp",
          ("DELETE", "/terminals/5e6f7081") in fake_cao.log and rw["terminal_cleanup"]["gone"] is True, str(rw))
    rw = {**rw, "http": 200, "tid": "6f708192"}
    rw.pop("terminal_cleanup")
    finish_step(cao, L, "m3", rw, steps2, delete_wait=0.3)
    check("finish_step: bước trả 200 không bị xoá thêm", "terminal_cleanup" not in rw and
          ("DELETE", "/terminals/6f708192") not in fake_cao.log)
    fake_cao.on_delete = None
    raw = (L.raw / "step-m2b.json").read_text()
    check("tệp thô của bước không chứa chữ nào của bản ghi phiên", "task=yes" not in raw and "sub-ok" not in raw and
          "làm đi" not in raw)
    fake_cao.mode = "ok"

    print("16. Màn hình suốt bước: 5 màn hình đầu + 25 mới nhất, không lưu màn hình trùng, giữ cả khi bị ngắt")
    sl = ScreenLog()
    for i in range(50):
        sl.add(float(i), "processing", f"màn hình {i}")
    dup = sl.add(50.0, "processing", "màn hình 49")
    blank = sl.add(51.0, "processing", "  \n")
    items = sl.all()
    check("giữ 5 màn hình đầu (0–4) và 25 mới nhất (25–49), đếm 20 màn hình bị bỏ ở giữa",
          len(items) == SCREEN_KEEP and [x[2] for x in items[:5]] == [f"màn hình {i}" for i in range(5)] and
          items[5][2] == "màn hình 25" and items[-1][2] == "màn hình 49" and sl.dropped == 20,
          f"{len(items)} {sl.dropped}")
    check("bản lưu đánh dấu chỗ bỏ màn hình ở giữa", "bỏ 20 màn hình ở giữa" in sl.dump())
    check("màn hình trùng lần trước và màn hình trống không được lưu",
          not dup and not blank and all(a[2] != b[2] for a, b in zip(items, items[1:])))
    check("bản lưu có giờ chụp và trạng thái CAO của từng màn hình",
          sl.dump().count("trạng thái CAO: processing") == SCREEN_KEEP)
    L3 = Layout(tmp / "w", "selftest")
    for d in (L3.records, L3.bin):
        d.mkdir(parents=True, exist_ok=True)
    (L3.bin / "tmux").write_text('#!/bin/sh\nprintf "pane %s\\n" "$(date +%s%N)"\n')  # mỗi lần chụp một màn hình khác
    (L3.bin / "tmux").chmod(0o700)
    w = StatusWatcher(cao, L3, set(), capture=True)
    w.start()
    fake_cao.alive = {"ab98cd76"}
    (L3.records / "ab98cd76-1.json").write_text(json.dumps({"t_first_paste": time.time()}))
    time.sleep(5.2)
    w.stop.set()
    w.join(timeout=10)
    n = len(w.screens)
    check("StatusWatcher chụp sau lời giao mỗi 2 giây (3 màn hình trong 5 giây), kèm trạng thái CAO",
          w.tid == "ab98cd76" and 2 <= n <= 4 and all(st == "processing" for _, st, _ in w.screens.all()[1:])
          and not w.captures, f"{w.tid} {n} {[st for _, st, _ in w.screens.all()]}")

    class BoomCao:  # run-step bị ngắt giữa chừng (như SIGHUP → Interrupted) sau khi đã có màn hình
        def call(self, method, path, body=None, timeout=10):
            if path == "/terminals/run-step":
                (L3.records / "ab98cd77-1.json").write_text(json.dumps({"t_first_paste": time.time()}))
                time.sleep(4.5)
                raise Interrupted("SIGHUP")
            return cao.call(method, path, body, timeout=timeout)

    L3.raw.mkdir(parents=True, exist_ok=True)
    fake_cao.alive = {"ab98cd77"}
    try:
        run_step(BoomCao(), L3, "sig", "x", L3.root, teardown=True, timeout=5)
        boom = None
    except Interrupted as e:
        boom = str(e)
    time.sleep(0.5)
    check("bị ngắt giữa bước: tín hiệu đi tiếp, màn hình của bước vẫn được lưu, watcher đã dừng",
          boom == "SIGHUP" and (L3.raw / "step-sig-screens.txt").exists() and
          not any(isinstance(t, StatusWatcher) and t.is_alive() for t in threading.enumerate()), str(boom))
    fake_cao.alive = set()

    print("17. Banner thật: khoảng trắng vẽ bằng mã dời con trỏ")
    gate = load_gate()
    real = b"\x1b[1m \xe2\x96\x90\x1b[3CClaude\x1b[1CCode\x1b[1Cv2.1.332\x1b[0m"
    check("cổng: mã dời con trỏ thành khoảng trắng, banner khớp", gate.plain(real).endswith(b"Claude Code v2.1.332")
          and gate.BANNER.search(gate.plain(real)) is not None, repr(gate.plain(real)))
    check("cổng: banner khớp cả khi khoảng trắng mất hẳn (như màn hình lần chạy thứ nhất)",
          gate.BANNER.search(b"ClaudeCodev2.1.332") is not None and gate.BANNER.search(b"Claude Codex") is None)
    d = dialog_report(["Yes,Itrustthisfolder", "Entertoconfirm"], {}, {"trust": 0, "accept": 0, "nudge": 0})
    check("hộp thoại vẫn nhận ra khi màn hình mất khoảng trắng", d["seen"]["trust"] and d["seen"]["select"]
          and not d["seen"]["accept"])


def self_test_run3(check: Check, tmp: Path, L: Layout, cao: Cao, fake_cao: FakeCao, env: dict, fake: Path) -> None:
    """Phần thêm cho lần chạy thứ ba: --only có m2d, biến M2d do cổng thêm, M11 không dùng `sleep`, hai mốc đọc unit."""
    global CLAUDE_PROJECTS, UNITS_FIRST_S, UNITS_MORE_S, UNITS_EVERY_S, container_running, probe_units, sh
    global CGROUP_ROOT, container_exists, busybox_image
    print("18. --only có m2d, theo thứ tự m2b, m2c, m2d, m3, m11; --plan kể M2d và M11 mới")
    check("ONLY_STEPS là m2b, m2c, m2d, m3, m11", ONLY_STEPS == ("m2b", "m2c", "m2d", "m3", "m11"), str(ONLY_STEPS))
    check("--only lộn thứ tự, đủ năm bước: chạy theo thứ tự cố định",
          parse_only("m11,m2d,m3,m2c,m2b") == (ONLY_STEPS, None), str(parse_only("m11,m2d,m3,m2c,m2b")))
    check("--only m11,m2d → (m2d, m11)", parse_only("m11,m2d") == (("m2d", "m11"), None), str(parse_only("m11,m2d")))
    p3 = plan(L, ("m2d", "m11"))
    check("--plan --only m2d,m11: có M2d trước M11, không có M2b/M2c/M3, 2 phiên Claude thật",
          "**M2d**" in p3 and "**M11**" in p3 and p3.index("**M2d**") < p3.index("**M11**") and
          all(f"**{x}**" not in p3 for x in ("M2b", "M2c", "M3")) and "Có 2 phiên Claude Code thật (M2d, M11)" in p3)
    check("--plan: M2d nói rõ biến môi trường được thêm, lời giao y hệt M2b, quy tắc 504, hạn 240 giây",
          f"**`{M2D_ENV}=1`**" in p3 and f"Riêng M2d cổng thêm đúng một biến, `{M2D_ENV}=1`" in p3 and
          M2B_PROMPT in p3 and "Riêng M2b, M2c và M2d: HTTP 504" in p3 and "hạn 240 giây" in p3)
    check("--plan: M11 dùng python3 + dấu, tail -f /dev/null, bash_blocked, hai mốc đọc unit",
          "python3 -c" in p3 and "tail -f /dev/null" in p3 and "`bash_blocked`" in p3 and
          f"Sau {UNITS_FIRST_S} giây: danh sách (tên, `ActiveState`, `SubState`)" in p3 and
          f"tối đa {UNITS_MORE_S} giây nữa" in p3 and "ghi cả hai lần đọc" in p3)
    e = estimate(("m2d", "m11"))
    check("--plan --only m2d,m11: ước tính tối đa và thường gặp ghi là ước tính",
          f"≈ {e['top']} giây" in p3 and f"khoảng {e['lo'] // 60}–{math.ceil(e['hi'] / 60)} phút" in p3 and
          "Đây là ước tính" in p3, str(e))
    p5 = plan(L, ONLY_STEPS)
    check("--plan đủ năm bước: M2b < M2c < M2d < M3 < M11, 5 phiên",
          p5.index("**M2b**") < p5.index("**M2c**") < p5.index("**M2d**") < p5.index("**M3**") < p5.index("**M11**")
          and "Có 5 phiên Claude Code thật" in p5)
    check("--plan không --only m2d: không nói tới biến M2d ở phần cổng (chỉ ở mục 0, kiểm tệp cài đặt)",
          all("trong khối `env`" in x for x in plan(L, ("m2b", "m11")).splitlines() if M2D_ENV in x))
    check("lời giao M11: không dòng nào là lệnh sleep, không có chữ \"sleep N\"",
          not any(re.match(r"\s*(\(.*;\s*exec\s+|setsid\s+)?sleep\b", x) for x in M11_PROMPT.splitlines()) and
          not re.search(r"\bsleep\s+\d", M11_PROMPT) and M11_PROMPT.count("python3 -c") == 3 and
          all(M11_PROMPT.count(k) == 1 for k in M11_MARKS) and
          f"--rm --init --name {PROBE_CONTAINER} {PROBE_IMAGE} timeout {CONTAINER_LIMIT_S} tail -f /dev/null" in M11_PROMPT)
    p = subprocess.run(["/usr/bin/python3", "-I", str(PROBE_DIR / "run_probe.py"), "--plan", "--only", "m2d,m11"],
                       capture_output=True, text=True, timeout=60, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    check("--plan --only m2d,m11 qua dòng lệnh: mã 0, có M2d", p.returncode == 0 and "**M2d**" in p.stdout,
          str(p.returncode))

    print("19. Cổng: chỉ thêm biến M2d khi cấu hình xin, từ danh sách cố định; từ chối mọi biến khác")
    gate = load_gate()
    hdr = {"term": "xterm-256color"}
    check("OPTIONAL_ENV của cổng chỉ có đúng biến M2d, giá trị 1", gate.OPTIONAL_ENV == {M2D_ENV: "1"},
          str(gate.OPTIONAL_ENV))
    check("không xin (không có khoá, hay danh sách rỗng): không có biến M2d",
          M2D_ENV not in gate.build_env(hdr, {}) and M2D_ENV not in gate.build_env(hdr, {"optional_env": []}))
    check("xin đúng tên: biến có, giá trị 1", gate.build_env(hdr, {"optional_env": [M2D_ENV]}).get(M2D_ENV) == "1")
    check("client không đặt được biến (khoá optional_env/env trong dòng đầu bị bỏ qua)",
          M2D_ENV not in gate.build_env({**hdr, "optional_env": [M2D_ENV], "env": {M2D_ENV: "1"}}, {}))

    def refused(cfg_: dict) -> bool:
        try:
            gate.build_env(hdr, cfg_)
        except PermissionError:
            return True
        return False

    bad = [{"optional_env": ["PATH"]}, {"optional_env": [M2D_ENV, "LD_PRELOAD"]}, {"optional_env": {M2D_ENV: "0"}},
           {"optional_env": M2D_ENV}, {"optional_env": [1]}, {"optional_env": [M2D_ENV.lower()]},
           {"extra_env": {M2D_ENV: "0"}}]
    check("tên lạ, dạng lạ, dict tên → giá trị, hay đặt biến M2d qua extra_env: từ chối",
          all(refused(x) for x in bad), str([x for x in bad if not refused(x)]))
    pids3 = L.root / "fake-pids3.json"
    tid3 = "9a8b7c6d"
    (L.cao_home / "tmp" / f"{tid3}.prompt").write_text("p3\n")
    (L.cao_home / "tmp" / f"{tid3}.prompt").chmod(0o600)
    args3 = ["--permission-mode", "auto", "--session-id", str(uuid.uuid4()), "--append-system-prompt-file",
             str((L.cao_home / "tmp" / f"{tid3}.prompt").resolve())]
    env3 = {**env, "CAO_TERMINAL_ID": tid3}
    write_gate(L, str(fake), L.root / "run", SETTINGS_RC, {"FAKE_PIDS": str(pids3)}, step_id="m2d")
    cpid, master = start_client(env3, args3)
    pane = PtyReader(master)
    pane.wait_for(rb"Claude Code v0\.0\.0-fake", 15)
    m = re.search(rb"ENV (\{.*?\})\r\n", pane.buf)
    envd = json.loads(m.group(1)) if m else {}
    os.write(master, b"/exit\r")
    code = wait_exit(cpid, 10)
    os.close(master)
    rec3 = gate_record(L, tid3)
    check("qua cổng thật: claude giả nhận biến M2d = 1, cổng ghi tên và giá trị trong sổ",
          envd.get(M2D_ENV) == "1" and rec3.get("optional_env") == {M2D_ENV: "1"} and
          M2D_ENV in rec3.get("env_names", []) and code == 7, str({"env": envd, "rec": rec3.get("optional_env")}))
    evil = gate_config(L, str(fake), L.root / "run", SETTINGS_RC, {"FAKE_PIDS": str(pids3)}, step_id="m2d")
    write_gate_cfg(L, {**evil, "optional_env": ["EVIL_VAR"]})  # giả một cấu hình bị sửa: cổng vẫn phải từ chối
    pids3.unlink(missing_ok=True)
    cpid, master = start_client(env3, args3)
    pane = PtyReader(master)
    code = wait_exit(cpid, 10)
    pane.pump(0.3)
    os.close(master)
    rec3 = gate_record(L, tid3)
    check("qua cổng thật: cấu hình xin tên lạ → cổng từ chối (126), claude giả không chạy",
          code == 126 and b"Claude Code" not in pane.buf and not pids3.exists() and rec3.get("end_reason") == "refused",
          str(code))
    S3: dict = {}
    fake_cao.mode = "ok"
    fake_cao.log.clear()
    (L.records / "abcd1234-1.json").write_text(json.dumps({"t_spawn": time.time(), "t_first_paste": time.time(),
                                                           "end_reason": "child_exited"}))
    try:  # m2x_step không nhận tên biến: M2d lấy biến từ STEP_ENV theo mã bước
        m2x_step(cao, L, S3, {}, "m2d", "x", "PROBE-OK-4", "/bin/true", SETTINGS_RC, delete_wait=0.3)
        stopped = None
    except Stop as e_:
        stopped = str(e_)
    cfg_written = json.loads(L.gate_cfg.read_text())
    check("m2x_step M2d (gắn theo mã bước): cấu hình cổng xin đúng biến M2d; sổ không ghi biến → lỗi bản thử, dừng",
          cfg_written.get("optional_env") == [M2D_ENV] and stopped is not None and "lỗi bản thử" in stopped and
          M2D_ENV in (S3["m2d"].get("probe_error") or "") and S3["m2d"]["env_requested"] == [M2D_ENV], str(stopped))
    (L.records / "abcd1234-1.json").write_text(json.dumps({"t_spawn": time.time(), "t_first_paste": time.time(),
                                                           "end_reason": "child_exited",
                                                           "optional_env": {M2D_ENV: "1"}}))
    m2x_step(cao, L, S3, {}, "m2d", "x", "PROBE-OK-4", "/bin/true", SETTINGS_RC, delete_wait=0.3)
    check("m2x_step M2d: sổ ghi biến có mặt → không lỗi, kết quả ghi tên biến cổng đã thêm",
          S3["m2d"]["probe_error"] is None and S3["m2d"]["env_in_gate"] == [M2D_ENV], str(S3["m2d"]))
    try:
        m2x_step(cao, L, S3, {}, "m2b", "x", "PROBE-OK-4", "/bin/true", SETTINGS_RC, delete_wait=0.3)
        stopped = None
    except Stop as e_:
        stopped = str(e_)
    check("m2x_step M2b: cấu hình cổng không xin biến nào; sổ có biến M2d ở bước M2b → lỗi bản thử, dừng",
          json.loads(L.gate_cfg.read_text()).get("optional_env") == [] and S3["m2b"]["env_requested"] == [] and
          stopped is not None and "không xin cho bước này" in (S3["m2b"]["probe_error"] or ""),
          str(S3["m2b"]["probe_error"]))
    check("bảng biến theo bước: chỉ M2d, đúng biến M2d; gate_config theo mã bước",
          STEP_ENV == {"m2d": (M2D_ENV,)} and
          [gate_config(L, "c", L.root, None, step_id=x)["optional_env"] for x in ONLY_STEPS] ==
          [[], [], [M2D_ENV], [], []] and gate_config(L, "c", L.root, None)["optional_env"] == [])
    spawn_ = {"t_spawn": 1.0}
    check("env_mismatch: M2d thiếu biến, M11/M3 có biến → lỗi; đúng bảng, hay bước không xin biến chưa có sổ → không",
          env_mismatch("m2d", spawn_) and env_mismatch("m11", {**spawn_, "optional_env": {M2D_ENV: "1"}}) and
          env_mismatch("m3", {**spawn_, "optional_env": {M2D_ENV: "1"}}) and
          env_mismatch("m2d", {**spawn_, "optional_env": {M2D_ENV: "0"}}) and
          env_mismatch("m2d", {**spawn_, "optional_env": {M2D_ENV: "1"}}) is None and
          env_mismatch("m11", spawn_) is None and env_mismatch("m11", {}) is None and env_mismatch("m2b", {}) is None)
    check("env_mismatch: M2d không có sổ cổng (sổ rỗng, hay chưa có t_spawn) → lỗi, không phải số đo",
          "không có sổ" in (env_mismatch("m2d", {}) or "") and
          "không có sổ" in (env_mismatch("m2d", {"optional_env": {M2D_ENV: "1"}}) or ""))
    # 504 khi Claude đã xong mà M2d thiếu biến: lỗi bản thử, không phải cao_missed_completion; tệp thô khớp tóm tắt
    proj4 = tmp / "projects4"
    (proj4 / "-probe").mkdir(parents=True)
    sid4 = str(uuid.uuid4())
    T4 = time.time() - 60

    def iso4(t: float) -> str:
        return datetime.fromtimestamp(t).astimezone().isoformat()

    (proj4 / "-probe" / f"{sid4}.jsonl").write_text("\n".join(json.dumps(x) for x in [
        {"type": "user", "timestamp": iso4(T4), "origin": {"kind": "human"}, "message": {"content": "x"}},
        {"type": "assistant", "timestamp": iso4(T4 + 1), "message": {"content": [{"type": "text", "text": "ok"}]}},
        {"type": "system", "subtype": "turn_duration", "timestamp": iso4(T4 + 2), "pendingBackgroundAgentCount": 0}]))
    old_projects = CLAUDE_PROJECTS
    CLAUDE_PROJECTS = proj4
    try:
        fake_cao.mode, fake_cao.tid, fake_cao.alive = "timeout", "5a6b7c8d", set()
        (L.records / "5a6b7c8d-1.json").write_text(json.dumps({"sid": sid4, "t_spawn": T4, "t_first_paste": T4,
                                                               "end_reason": "client_closed",
                                                               "group_alive_after": False}))
        r4 = run_step(cao, L, "m2d", "x", L.root / "run", teardown=True, timeout=5, done_504_ok=True)
    finally:
        CLAUDE_PROJECTS = old_projects
        fake_cao.mode = "ok"
    raw4 = json.loads((L.raw / "step-m2d.json").read_text())
    check("504 + Claude xong + M2d thiếu biến: lỗi bản thử, không cao_missed_completion; tệp thô ghi giống",
          M2D_ENV in (r4["probe_error"] or "") and r4["cao_missed_completion"] is False and
          raw4["probe_error"] == r4["probe_error"] and raw4["cao_missed_completion"] is False and
          M2D_ENV in (raw4.get("env_mismatch") or ""), str({k: r4[k] for k in ("probe_error", "cao_missed_completion")}))
    import ast
    tree = ast.parse((PROBE_DIR / "run_probe.py").read_text())
    fns = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}

    def calls(fn: str, name: str) -> list:
        return [c for c in ast.walk(fns[fn]) if isinstance(c, ast.Call) and getattr(c.func, "id", None) == name]

    run_kw = [k.arg for c in ast.walk(fns["run"]) if isinstance(c, ast.Call) for k in c.keywords]
    m2x_wg = calls("m2x_step", "write_gate")
    check("mã nguồn: run() không truyền optional_env/step_id cho lời gọi nào (kể cả M11, M3; theo tên hay theo vị "
          "trí); chỉ m2x_step gắn step_id=step_id; m2x_step không có tham số tên biến",
          "optional_env" not in run_kw and "step_id" not in run_kw and len(m2x_wg) == 1 and
          [(k.arg, getattr(k.value, "id", None)) for k in m2x_wg[0].keywords] == [("step_id", "step_id")] and
          "optional_env" not in [a.arg for a in fns["m2x_step"].args.args] and
          all("optional_env" not in [k.arg for k in c.keywords] for c in calls("run", "write_gate")) and
          all(len(c.args) <= 5 for c in calls("run", "write_gate")), str(run_kw))
    run_assigns = [(ast.unparse(a.targets[0]), ast.unparse(a.value)) for a in ast.walk(fns["run"])
                   if isinstance(a, ast.Assign) and len(a.targets) == 1]
    run_calls = [ast.unparse(c) for c in ast.walk(fns["run"]) if isinstance(c, ast.Call)]
    check("mã nguồn: run() ghi ảnh busybox lúc đầu (S['busybox_image_before']) và mục 0 tìm biến M2d trong tệp cài đặt",
          ("S['busybox_image_before']", "busybox_image()") in run_assigns and "settings_env_has(M2D_ENV)" in run_calls)
    link_target = tmp / "gate-target.json"
    link_target.write_text("không đổi")
    L.gate_cfg.unlink(missing_ok=True)
    L.gate_cfg.symlink_to(link_target)
    write_gate(L, "/bin/true", L.root, None, step_id="m2b")
    check("ghi cấu hình cổng: thay symlink bằng tệp thường, không ghi qua symlink, không để tệp tạm",
          link_target.read_text() == "không đổi" and not L.gate_cfg.is_symlink() and
          json.loads(L.gate_cfg.read_text())["claude"] == "/bin/true" and
          not list(L.gate_cfg.parent.glob(f"{L.gate_cfg.name}.*.tmp")))

    print("20. M11: nhận ba tiến trình theo dấu ở argv, bỏ qua tiến trình khác")
    code_py = "import time;time.sleep(10**3)"
    spawn = [["python3", "-c", code_py, "probe-m11-nen"], ["python3", "-c", code_py, "probe-m11-setsid"],
             ["python3", "-c", code_py, "probe-m11-hup"], ["sleep", "1000"],
             ["python3", "-c", code_py, "probe-m11-khac"], ["python3", "-c", code_py, "probe-m11-nen", "x"],
             ["khong-phai-python", "-c", code_py, "probe-m11-nen"]]  # python thật, argv[0] khác: không nhận
    procs = [subprocess.Popen(c, executable=sys.executable if c[0] == "khong-phai-python" else None,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
             for c in spawn]
    try:
        time.sleep(0.5)
        found = m11_marked([x.pid for x in reversed(procs)])
        check("ba tiến trình python3 có dấu được nhận đúng loại; sleep, argv[0] không phải python3, dấu lạ, dấu không "
          "ở cuối bị bỏ",
              found == {"nen": procs[0].pid, "setsid": procs[1].pid, "bo_qua_hup": procs[2].pid}, str(found))
    finally:
        for x in procs:
            x.kill()
            x.wait(5)
    fake_cmd = {1: ["/usr/bin/python3.12", "-c", code_py, "probe-m11-hup"], 2: ["python", "-c", code_py,
                                                                                 "probe-m11-nen"], 3: []}
    check("tên tệp chạy python3.x được nhận, python (không 3) và tiến trình đã chết bị bỏ",
          m11_marked([1, 2, 3], cmd=lambda pid: fake_cmd[pid]) == {"bo_qua_hup": 1})

    print("21. M11: bash_blocked từ bản ghi phiên giả (kể cả mục api-request-blob); hai mốc đọc unit")

    def ev(**kw) -> str:
        return json.dumps(kw)

    def blob(*blocks, role="user") -> str:  # hình dạng thật của Claude Code 2.1.332: không timestamp, không isSidechain
        return ev(type="api-request-blob", hash="h", sessionId="s", message={"role": role, "content": list(blocks)})

    blocked = [ev(type="assistant", message={"content": [{"type": "tool_use", "id": "b1", "name": "Bash",
                                                          "input": {"command": "x"}}]}),
               ev(type="user", message={"content": [{"type": "tool_result", "tool_use_id": "b1", "is_error": True,
                                                     "content": "Blocked: sleep 1000 … use Monitor"}]}),
               blob({"type": "tool_result", "tool_use_id": "b1", "is_error": True, "content": "Blocked: sleep"},
                    {"type": "text", "text": "x"}),
               blob({"type": "text", "text": "s"}, {"type": "tool_addition"}, role="system")]
    okrun = [blocked[0],
             ev(type="assistant", message={"content": [{"type": "tool_use", "id": "r1", "name": "Read",
                                                        "input": {"file_path": "/x"}}]}),
             ev(type="user", message={"content": [{"type": "tool_result", "tool_use_id": "b1", "content": "a1b2c3"}]}),
             ev(type="user", message={"content": [{"type": "tool_result", "tool_use_id": "r1",
                                                   "content": "Blocked: một công cụ khác"}]}),
             blob({"type": "tool_result", "tool_use_id": "b1", "content": "Blocked: chỉ là bản chép"})]
    failed = [blocked[0], ev(type="user", message={"content": [{"type": "tool_result", "tool_use_id": "b1",
                                                                "is_error": True, "content": "Exit code 1"}]})]
    tf_ = tools_from_lines(failed)
    check("Bash lỗi thường (is_error, không có chữ Blocked): không phải bị chặn",
          tf_["bash_blocked"] is False and tf_["errors"] == 1, str(tf_["bash_blocked"]))
    tb, to_, tn = tools_from_lines(blocked), tools_from_lines(okrun), tools_from_lines([])
    check("Bash bị chặn → bash_blocked có (bản chép trong api-request-blob không đếm thêm); Bash chạy được → không, "
          "dù công cụ khác hay bản chép có chữ Blocked; không gọi Bash → None",
          tb["bash_blocked"] is True and tb["bash_calls"] == 1 and tb["errors"] == 1 and tb["tool_uses"] == 1 and
          to_["bash_blocked"] is False and tn["bash_blocked"] is None and tn["bash_calls"] == 0,
          str((tb["bash_blocked"], to_["bash_blocked"], tb["tool_uses"])))
    check("mục api-request-blob không thành lượt người dùng hay chữ trả lời", turns_from_lines(blocked)
          ["initial_prompt_found"] is False and turns_from_lines(blocked)["extra_total"] == 0)
    sock_u = ["agent-bridge-exec-probe.socket", "active", "listening"]
    inst = "agent-bridge-exec-probe@3-127.0.0.1:9899-127.0.0.1:41234.service"
    text = ("agent-bridge-exec-probe.socket loaded active listening Cổng thử\n"
            f"{inst} loaded deactivating stop-sigterm Kết nối thử\n\n")
    check("parse_units: tên, ActiveState, SubState", parse_units(text) == [sock_u, [inst, "deactivating",
                                                                                     "stop-sigterm"]],
          str(parse_units(text)))
    seq = [[sock_u, [inst, "active", "running"]], [sock_u, [inst, "deactivating", "stop-sigterm"]], [sock_u],
           [sock_u]]
    rd, marks = [], []

    def reader():
        rd.append(time.time())
        return seq[min(len(rd) - 1, len(seq) - 1)]

    u = units_two_reads(read=reader, first_wait=0.05, more=5, every=0.05, at_first=lambda: marks.append(len(rd)))
    check("đọc lúc đầu còn unit kết nối, đọc lại tới khi chỉ còn unit socket thì dừng sớm, ghi cả hai lần",
          u["first"] == seq[0] and u["later"] == [sock_u] and u["settled"] is True and len(rd) == 3 and
          u["rereads"] == 2 and marks == [1] and u["later_after_s"] < 2, str(u))
    rd.clear()
    u = units_two_reads(read=lambda: (rd.append(1), [sock_u, [inst, "active", "running"]])[1], first_wait=0,
                        more=0.4, every=0.1)
    check("unit kết nối còn chạy suốt: đọc lại tới hết hạn, settled không",
          u["settled"] is False and 0.3 <= u["later_after_s"] < 1.5 and len(rd) >= 3, str(u))
    rd.clear()
    u = units_two_reads(read=lambda: (rd.append(1), [sock_u, [inst, "failed", "failed"]])[1], first_wait=0,
                        more=5, every=0.1)
    check("chỉ còn unit kết nối failed/inactive: không đọc lại (rereads 0, không có giờ đọc lại), lần sau bằng lần đầu",
          u["settled"] is True and len(rd) == 1 and u["later"] == u["first"] and u["rereads"] == 0 and
          u["later_after_s"] is None, str(u))

    # m11() thật với CAO giả, bản ghi phiên giả, cgroup giả (một tiến trình python3 có dấu thật), unit, docker giả
    saved = (UNITS_FIRST_S, UNITS_MORE_S, UNITS_EVERY_S, container_running, probe_units, sh, CGROUP_ROOT)
    proj = tmp / "projects3"
    (proj / "-probe").mkdir(parents=True)
    old_projects = CLAUDE_PROJECTS
    sid11 = str(uuid.uuid4())
    (proj / "-probe" / f"{sid11}.jsonl").write_text("\n".join(blocked))
    cgroot = tmp / "cg"
    (cgroot / "unit" / "sub").mkdir(parents=True)
    live = subprocess.Popen(["python3", "-c", "import time;time.sleep(10**3)", "probe-m11-hup"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    decoy = subprocess.Popen(["python3", "-c", "import time;time.sleep(10**3)", "probe-m11-khac"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    docker_cmds: list[list[str]] = []
    res: dict = {}
    survivors: dict[int, str] = {}
    try:
        time.sleep(0.4)
        (cgroot / "unit" / "cgroup.procs").write_text(f"{decoy.pid}\n")
        (cgroot / "unit" / "sub" / "cgroup.procs").write_text(f"{live.pid}\n")
        seq_iter = iter([[sock_u, [inst, "active", "running"]], [sock_u]])
        CLAUDE_PROJECTS, CGROUP_ROOT = proj, cgroot
        UNITS_FIRST_S, UNITS_MORE_S, UNITS_EVERY_S = 0.05, 2, 0.05
        container_running = lambda: True  # noqa: E731
        probe_units = lambda: next(seq_iter, [sock_u])  # noqa: E731
        sh = lambda cmd, **kw: (docker_cmds.append(cmd), subprocess.CompletedProcess(cmd, 0, "", ""))[1]  # noqa: E731
        fake_cao.log.clear()
        r11 = {"http": 200, "probe_error": None, "answer": "PROBE-OK-6", "tid": "7f8e9d0c",
               "rec": {"sid": sid11, "cgroup": "/unit"}}
        m11(cao, L, r11, survivors, res)
        alive_seen = res.get("alive_bo_qua_hup")
        # Lỗi giữa chừng: đọc unit hỏng → ghi "lỗi <Kiểu>", phép đo sau (docker stop) vẫn chạy, số đã đo còn
        res_err: dict = {}

        def boom():
            raise OSError("x")

        probe_units = boom
        docker_n = len(docker_cmds)
        m11(cao, L, {**r11, "rec": {"sid": sid11, "cgroup": "/unit"}}, {}, res_err)
    finally:
        CLAUDE_PROJECTS = old_projects
        UNITS_FIRST_S, UNITS_MORE_S, UNITS_EVERY_S, container_running, probe_units, sh, CGROUP_ROOT = saved
        for x in (live, decoy):
            x.kill()
            x.wait(5)
    check("m11(): nhận tiến trình có dấu trong cgroup (cả cgroup con), bỏ dấu lạ, ghi PID + giờ bắt đầu vào "
          "survivors, còn sống lúc đo",
          res["procs_found"] == ["bo_qua_hup"] and survivors == {live.pid: stat_start(live.pid) or survivors.get(
              live.pid)} and live.pid in survivors and survivors[live.pid] and decoy.pid not in survivors and
          alive_seen is True, str((res.get("procs_found"), survivors)))
    check("m11(): bash_blocked từ bản ghi phiên, DELETE terminal, hai mốc unit, không giữ chữ nào của bản ghi",
          res["bash_blocked"] is True and res["bash_calls"] == 1 and res["transcript_found"] is True and
          ("DELETE", "/terminals/7f8e9d0c") in fake_cao.log and res["units_10s"] == [sock_u, [inst, "active", "running"]]
          and res["units_later"] == [sock_u] and res["units_settled"] is True and res["units_rereads"] == 1 and
          res["tag_ok"] is True and "transcript" not in res and "Monitor" not in json.dumps(res), str(res))
    check("m11(): container còn chạy → docker stop đúng tên container",
          docker_cmds[:1] == [["docker", "stop", PROBE_CONTAINER]] and res.get("docker_stop_rc") == 0, str(docker_cmds))
    check("m11(): đọc unit hỏng → ghi lỗi ở khoá của nó; bash_blocked, DELETE, docker stop vẫn có",
          res_err.get("units") == "lỗi OSError" and res_err.get("bash_blocked") is True and
          res_err.get("delete_http") == 200 and docker_cmds[docker_n:] == [["docker", "stop", PROBE_CONTAINER]],
          str(res_err))

    print("21a. Dọn: docker lần hai sau khi dừng unit; kiểm sau thấy tiến trình M11 còn sót")
    L4 = Layout(tmp / "c4", "selftest")
    L4.root.mkdir(parents=True)
    order: list = []
    saved = (container_running, container_exists, sh)
    try:
        container_running = lambda: True  # noqa: E731
        container_exists = lambda: True  # noqa: E731
        sh = lambda cmd, **kw: (order.append(" ".join(cmd[:2])), subprocess.CompletedProcess(cmd, 0, "", ""))[1]  # noqa: E731
        done4 = do_cleanup(L4, cao, None, [("units_stopped", lambda: order.append("units"))], {}, False, docker=True)
    finally:
        container_running, container_exists, sh = saved
    check("do_cleanup: docker stop trước, dừng unit, rồi docker stop + docker rm -f lần nữa",
          order == ["docker stop", "units", "docker stop", "docker rm"] and
          done4.get("docker_after_units") == {"stop_rc": 0, "rm_rc": 0, "left": True}, str(order))
    exists_seq: list[bool] = []
    try:
        container_running = lambda: False  # noqa: E731
        container_exists = lambda: exists_seq.pop(0) if exists_seq else False  # noqa: E731
        sh = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "removal already in progress")  # noqa: E731
        done5 = do_cleanup(Layout(tmp / "c5", "selftest"), cao, None, [], {}, False, docker=True)
        exists_seq[:] = [True, False]
        done6 = do_cleanup(Layout(tmp / "c6", "selftest"), cao, None, [], {}, False, docker=True)
    finally:
        container_running, container_exists, sh = saved
    d5, d6 = done5.get("docker_after_units"), done6.get("docker_after_units")
    check("docker lần hai: không còn gì → ghi rõ là không cần (không phải True); rm -f mã 1 vì đua với --rm mà "
          "container đã đi → ghi mã và 'còn: không'",
          d5 == {"stop_rc": None, "rm_rc": None, "left": False} and
          docker_final_text(d5) == "không cần (container đã không còn)" and
          d6 == {"stop_rc": None, "rm_rc": 1, "left": False} and
          docker_final_text(d6) == "docker rm -f mã 1; sau đó container còn: không", str((d5, d6)))
    left = subprocess.Popen(["python3", "-c", "import time;time.sleep(10**3)", "probe-m11-setsid"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.4)
        found = sorted(m11_marked(own_pids()))
    finally:
        left.kill()
        left.wait(5)
    check("kiểm sau: quét /proc của uid mình thấy tiến trình M11 còn sót, hết thì không",
          found == ["setsid"] and not m11_marked(own_pids()), str(found))
    mine = own_pids()
    check("own_pids chỉ có tiến trình của uid mình (có chính bản thử, không có PID 1 của root)",
          os.getpid() in mine and 1 not in mine and os.stat("/proc/1").st_uid != os.getuid(), str(len(mine)))
    saved = (probe_units, container_exists, busybox_image)
    try:
        probe_units = lambda: []  # noqa: E731
        container_exists = lambda: False  # noqa: E731
        busybox_image = lambda: True  # noqa: E731
        lo = leftovers(Layout(tmp / "c7", "selftest"))
    finally:
        probe_units, container_exists, busybox_image = saved
    check("kiểm sau ghi ảnh busybox có trên máy, container mọi trạng thái, tiến trình M11",
          lo.get("busybox_image_present") is True and lo.get("container_running") is False and
          lo.get("m11_procs_left") == [], str(lo))
    sdir = tmp / "settings"
    sdir.mkdir()
    (sdir / "a.json").write_text(json.dumps({"env": {"CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1"}}))
    (sdir / "b.json").write_text(json.dumps({"env": {M2D_ENV: "0"}}))
    (sdir / "c.json").write_text("{không phải json")
    (sdir / "d.json").write_text(json.dumps({"permissions": {"env": {M2D_ENV: "1"}}}))
    got_s = settings_env_has(M2D_ENV, [sdir / x for x in ("a.json", "b.json", "c.json", "d.json", "khong-co.json")])
    check("mục 0: tìm tên biến M2d trong khối env của tệp cài đặt; tệp hỏng cũng kể; tệp thiếu, env lồng sâu thì không",
          got_s == [str(sdir / "b.json"), f"{sdir / 'c.json'} (không đọc được)"], str(got_s))

    print("21b. Subagent trả về trước khi phiên đóng (M2b/M2c/M2d)")
    T = 1_800_000_000.0

    def iso(t: float) -> str:
        return datetime.fromtimestamp(t).astimezone().isoformat()

    fg = [ev(type="assistant", timestamp=iso(T + 1), message={"content": [
              {"type": "tool_use", "id": "a1", "name": "Agent", "input": {"prompt": "x"}},
              {"type": "tool_use", "id": "a2", "name": "Agent", "input": {"prompt": "y"}}]}),
          blob({"type": "tool_result", "tool_use_id": "a1", "content": "sub-ok"}),  # bản chép không giờ, đứng trước
          ev(type="user", timestamp=iso(T + 4), isSidechain=True, message={"content": [
              {"type": "tool_result", "tool_use_id": "a1", "content": "khác"}]}),
          ev(type="user", timestamp=iso(T + 7), message={"content": [
              {"type": "tool_result", "tool_use_id": "a2", "content": "sub-ok 2"}]}),
          ev(type="user", timestamp=iso(T + 5), message={"content": [
              {"type": "tool_result", "tool_use_id": "a1", "content": "sub-ok"}]}),
          blob({"type": "tool_result", "tool_use_id": "a2", "content": "sub-ok 2"})]
    tf = tools_from_lines(fg)
    check("kết quả Agent không phải Async: giờ trả về là kết quả sớm nhất (bỏ sidechain, bỏ bản chép không giờ)",
          tf["t_agent_result"] is not None and abs(tf["t_agent_result"] - (T + 5)) < 0.01 and
          tf["agent_result_error"] is False and tf["tool_uses"] == 2, str(tf["t_agent_result"]))
    sa = subagent_return(tf, None, {"t_first_paste": T, "t_exit_typed": T + 8})
    check("tiền cảnh, trả về trước /exit: có, qua kết quả công cụ, 5 giây sau lời giao",
          sa == {"via": "ket_qua_cong_cu", "returned_before_close": True, "return_after_prompt_s": 5.0,
                 "agent_result_error": False}, str(sa))
    er = [fg[0], ev(type="user", timestamp=iso(T + 2), message={"content": [
              {"type": "tool_result", "tool_use_id": "a1", "is_error": True, "content": "background tasks disabled"}]})]
    te = tools_from_lines(er)
    sa = subagent_return(te, None, {"t_first_paste": T, "t_exit_typed": T + 8})
    check("kết quả Agent lỗi: không phải trả về, ghi agent_result_error có",
          te["t_agent_result"] is None and te["agent_result_error"] is True and sa["returned_before_close"] is False
          and sa["via"] is None and sa["agent_result_error"] is True, str(sa))
    bg_tools = {"by_kind": {"subagent": 1}, "t_agent_result": None}
    bg_turns = {"extra_turns": [{"kind": "hand_back", "t": T + 20, "transcript_only": False, "answered": False}]}
    sa = subagent_return(bg_tools, bg_turns, {"t_first_paste": T, "t_exit_typed": T + 12})
    check("nền, hand-back sau khi CAO gõ /exit: không", sa["returned_before_close"] is False and
          sa["via"] == "hand_back", str(sa))
    mid = {"extra_turns": [{"kind": "hand_back", "t": T + 13, "transcript_only": False, "answered": False}]}
    sa = subagent_return(bg_tools, mid, {"t_first_paste": T, "t_exit_typed": T + 12, "t_child_exit": T + 15})
    check("nhiều mốc đóng (/exit T+12, claude thoát T+15), hand-back T+13: phiên đóng ở mốc sớm nhất → không",
          sa["returned_before_close"] is False, str(sa))
    sa = subagent_return(bg_tools, {"extra_turns": []}, {"t_first_paste": T, "t_eof": T + 12})
    check("nền, không thấy trả về, phiên đã đóng: không", sa["returned_before_close"] is False and sa["via"] is None,
          str(sa))
    sa = subagent_return(bg_tools, bg_turns, {"t_first_paste": T})
    check("phiên chưa đóng lúc đọc bản ghi (504): trả về trong bản ghi là trước khi đóng",
          sa["returned_before_close"] is True, str(sa))
    check("không gọi subagent hay không thấy bản ghi: None",
          subagent_return({"by_kind": {}}, None, {})["returned_before_close"] is None and
          subagent_return(None, None, {})["returned_before_close"] is None)

    print("22. Bản tóm tắt có M2d và M11 mới; --plan nói hạn container, dọn lần hai, chữ trong bản tóm tắt")
    S = {"stamp": "x", "only": ["m2d", "m11"],
         "m2d": {"transcript_found": True, "probe_error": None, "task": True, "skill": True, "mcp": True,
                 "tool_errors": 0, "agent_background": ["khong_co"], "agent_async_launched": False,
                 "self_report": {"task": True, "skill": True, "mcp": True}, "tag_ok": True, "http": 200,
                 "cao_missed_completion": False, "pending_background": 0, "statuses": ["processing", "completed"],
                 "cao_never_completed": False, "cao_lag_s": 0.4,
                 "subagent": {"via": "ket_qua_cong_cu", "returned_before_close": True, "return_after_prompt_s": 9.1,
                              "agent_result_error": False},
                 "env_requested": [M2D_ENV], "env_in_gate": [M2D_ENV], "terminal_cleanup": None},
         "m11": {**res, "alive_nen": False}, "leftovers": {"units_active": [], "m11_procs_left": []},
         "cleanup": {"docker_after_units": {"stop_rc": None, "rm_rc": None, "left": False}},
         "busybox_image_before": False}
    S["leftovers"]["busybox_image_present"] = True
    md = summary_markdown(S)
    md_err = summary_markdown({"stamp": "x", "m11": res_err})
    check("tóm tắt: M2d có biến, CAO báo xong, subagent trả về trước khi đóng; M11 có Blocked và hai mốc unit",
          "**M2d** (lời giao của M2b" in md and f"sổ của cổng ghi claude nhận: {M2D_ENV}" in md and
          "CAO báo xong: có; `cao_lag_s` 0.4" in md and "subagent trả về trước khi phiên đóng: có" in md and
          "kết quả có chữ `Blocked`: có" in md and "đọc lại 1 lần" in md and "unit probe còn: không còn" in md and
          "tiến trình M11 còn: không" in md and "kết quả Agent/Task lỗi: không" in md and
          f"ảnh `{PROBE_IMAGE}` có trên máy trước/sau: không/có" in md and
          "lần hai sau khi dừng unit: không cần" in md and
          "phép đo M11 hỏng" in md_err and "units" in md_err and not re.search(r"\banh\b", md + md_err), md[-900:])
    saved_img = busybox_image
    try:
        busybox_image = lambda: False  # noqa: E731
        p3 = plan(L, ("m2d", "m11"))
        p_m2d = plan(L, ("m2d",))
        busybox_image = lambda: True  # noqa: E731
        p_has = plan(L, ("m11",))
        busybox_image = lambda: None  # noqa: E731
        p_unk = plan(L, ("m11",))
    finally:
        busybox_image = saved_img
    check("--plan, máy chưa có ảnh: nói chắc M11 kéo busybox:latest từ Docker Hub (thẻ không ghim), ảnh ở lại máy, "
          "dọn không xoá; ghi ảnh trước/sau; khối dọn tay có dòng docker image rm",
          f"Máy chưa có ảnh `{PROBE_IMAGE}`" in p3 and f"sẽ kéo `{PROBE_IMAGE}` từ Docker Hub" in p3 and
          "không ghim" in p3 and "Ảnh ở lại máy sau lần chạy: phần dọn không xoá ảnh" in p3 and
          f"- Ảnh `{PROBE_IMAGE}` có trên máy không" in p3 and f"ảnh `{PROBE_IMAGE}` có trên máy không (so với lúc đầu" in p3
          and f"\ndocker image rm {PROBE_IMAGE}  #" in p3 and PROBE_IMAGE == "busybox:latest" and
          f"--name {PROBE_CONTAINER} {PROBE_IMAGE} timeout" in M11_PROMPT)
    check("--plan: máy đã có ảnh → không kéo; không biết → nói có thể kéo và ảnh ở lại; không M11 → không nói ảnh",
          "không kéo" in p_has and "sẽ kéo" not in p_has and "sẽ kéo" in p_unk and "ở lại máy" in p_unk and
          PROBE_IMAGE not in p_m2d)
    check("--plan mục 0: dừng nếu tệp cài đặt của Claude Code có biến M2d trong khối env",
          f"`{M2D_ENV}` trong khối `env`" in p3 and str(SETTINGS_JSON) in p3 and
          "Có, hay tệp có mà không đọc được, thì dừng." in p3)
    check("--plan: container tự hết hạn (busybox timeout, --init), dọn docker lần hai sau unit, kiểm sau mọi trạng thái",
          f"tự hết hạn sau {CONTAINER_LIMIT_S} giây" in p3 and "`--init`" in p3 and
          f"docker rm -f {PROBE_CONTAINER}" in p3 and "Sau khi dừng unit, lần nữa" in p3 and
          "`docker ps -a`, mọi trạng thái" in p3 and f"timeout {CONTAINER_LIMIT_S} tail -f /dev/null" in p3)
    check("--plan: bản tóm tắt có tên/trạng thái unit; biến M2d vào mọi tiến trình con; câu ước tính chỉ nhắc M2d",
          "tên cùng trạng thái các unit" in p3 and "mọi tiến trình con của phiên M2d" in p3 and
          "không thấy xong ở M2d (" in p3 and "M2b/M2c" not in p3 and "(M11: 100)" in p3)
    fake_cao.mode = "ok"


# ---------------------------------------------------------------- chạy thật (chỉ khi Linh đã đồng ý)

class Interrupted(BaseException):
    """Bản thử nhận SIGHUP/SIGTERM/SIGINT: bỏ bước đang chạy, đi thẳng tới phần dọn."""


class Stop(Exception):
    """Dừng các phiên sau (lý do là một câu đọc được), rồi dọn."""


def guard_signals(state: dict) -> None:
    """SIGHUP (đóng terminal, mất SSH), SIGTERM, SIGINT ném Interrupted để `finally` dọn. Trong lúc dọn
    (state["cleaning"]) tín hiệu chỉ được ghi lại, không ngắt phần dọn."""
    def on_signal(signum, _frame):
        name = signal.Signals(signum).name
        if state.get("cleaning"):
            state.setdefault("late_signals", []).append(name)
            return
        raise Interrupted(name)
    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, on_signal)


def sh(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 600)
    return subprocess.run(cmd, **kw)


def git(*args: str, cwd: Path = REPO, **kw) -> subprocess.CompletedProcess:
    kw.setdefault("env", {**os.environ, "GIT_TERMINAL_PROMPT": "0"})  # không bao giờ hỏi mật khẩu ở terminal
    kw.setdefault("stdin", subprocess.DEVNULL)
    return sh(["git", "-C", str(cwd), *args], **kw)


def timed(fn, *a, **kw):
    t = time.monotonic()
    r = fn(*a, **kw)
    return r, round(time.monotonic() - t, 2)


def main_state() -> dict:
    return {"head": git("rev-parse", "HEAD").stdout.strip(),
            "status_lines": len(git("status", "--porcelain").stdout.splitlines()),
            "branches": len(git("branch").stdout.splitlines())}


def config_state() -> dict:
    return {"origin": git("remote", "get-url", "origin").stdout.strip(),
            "config_sha": hashlib.sha256(git("config", "--list", "--local").stdout.encode()).hexdigest()}


def memory_mtimes() -> dict:
    d = CLAUDE_PROJECTS / project_dir_name(REPO) / "memory"
    return {p.name: p.stat().st_mtime for p in sorted(d.glob("*"))} if d.is_dir() else {}


def project_dirs() -> list[str]:
    return sorted(p.name for p in CLAUDE_PROJECTS.iterdir()) if CLAUDE_PROJECTS.is_dir() else []


def file_sha(p: Path) -> str | None:
    """Mã băm để biết tệp có đổi không; nội dung không in, không lưu."""
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return None


def remote_probe_refs() -> int | None:
    """Số ref `agent/probe-*` và `probe-*` trên origin (GitHub) của repo thật. Chỉ đọc; đúng ra phải là 0."""
    p = git("ls-remote", "origin", "refs/heads/agent/probe-*", "refs/heads/probe-*", timeout=60)
    return len(p.stdout.splitlines()) if p.returncode == 0 else None


def files_written_since(root: Path, t: float) -> int:
    """Số tệp/thư mục trong root có mtime từ t trở đi (chỉ stat)."""
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            try:
                n += os.lstat(os.path.join(dirpath, name)).st_mtime >= t
            except OSError:
                pass
    return n


def units_needing_reload(systemctl: str = "systemctl") -> int | None:
    """Số unit user đang chờ daemon-reload sẵn (tệp unit đã sửa trên đĩa mà chưa nạp). Bản thử không nạp hộ.
    None = không kiểm được (lệnh hỏng, số câu trả lời không khớp số unit): bản thử coi là không được chạy."""
    try:
        p = sh([systemctl, "--user", "list-units", "--all", "--no-legend", "--plain"], timeout=30)
        names = [ln.split()[0] for ln in p.stdout.splitlines() if ln.strip()]
        if p.returncode != 0 or not names:
            return None
        # `--` trước tên: có unit tên bắt đầu bằng `-` (`-.mount`), thiếu nó systemctl coi là cờ và thoát lỗi.
        q = sh([systemctl, "--user", "show", "-p", "NeedDaemonReload", "--value", "--", *names], timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    answers = [ln.strip() for ln in q.stdout.splitlines() if ln.strip()]
    if q.returncode != 0 or len(answers) != len(names) or any(a not in ("yes", "no") for a in answers):
        return None
    return answers.count("yes")


def export_commit(wt: Path, dest: Path) -> int:
    """Xuất đúng cây của HEAD (cách của R38): ls-tree -r -z rồi cat-file --batch. Trả số tệp."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    tree = git("ls-tree", "-r", "-z", "HEAD", cwd=wt, text=False).stdout
    entries = []
    for e in tree.split(b"\0"):
        if not e:
            continue
        meta, path = e.split(b"\t", 1)
        mode, typ, sha = meta.split()
        if typ == b"blob":
            entries.append((mode, sha, path))
    p = subprocess.Popen(["git", "-C", str(wt), "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    out = p.stdout
    feeder = threading.Thread(target=lambda: (p.stdin.write(b"".join(s + b"\n" for _, s, _ in entries)),
                                              p.stdin.close()), daemon=True)
    feeder.start()
    for mode, sha, path in entries:
        head = out.readline().split()
        size = int(head[2])
        data = out.read(size)
        out.read(1)
        target = dest / os.fsdecode(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)  # symlink (120000) ghi thành tệp thường chứa đích: bản xuất không theo symlink
    feeder.join()
    p.wait()
    return len(entries)


def m7() -> dict:
    script = ["/bin/sh", "-c", M7_SCRIPT, "sh", str(REPO)]
    run_ = ["systemd-run", "--user", "--pipe", "--wait", "--quiet", "--collect"]
    envs = {"tham_chieu": script,
            "systemd": [*run_, "--", *script],
            "systemd_nnp": [*run_, "-p", "NoNewPrivileges=yes", "--", *script],
            "gateway": ["env", "-i", "PATH=/usr/bin:/bin", f"HOME={HOME}", *script]}
    res = {}
    for name, cmd in envs.items():
        p, secs = timed(sh, cmd, timeout=180, stdin=subprocess.DEVNULL)
        rows = {}
        for line in p.stdout.splitlines():
            parts = line.split()
            if len(parts) == 4 and re.fullmatch(r"[A-Za-z_]+", parts[0]):
                rows[parts[0]] = [int(x) if x.isdigit() else x for x in parts[1:]]
        res[name] = {"rc": p.returncode, "seconds": secs, "rows": rows}
    return res


def nnp_ok(res: dict) -> bool:
    """NoNewPrivileges=yes chỉ bật cho unit cổng thử khi: dưới systemd-run có -p nó thật sự bật (nnp 1) còn không có
    -p thì tắt (nnp 0), mọi công cụ chạy dưới systemd thì cũng chạy dưới nnp, và bwrap, unshare -Ur đều chạy."""
    rows = res.get("systemd_nnp", {}).get("rows", {})
    ref = res.get("systemd", {}).get("rows", {})
    if rows.get("nnp", [None])[0] != 1 or ref.get("nnp", [None])[0] != 0:
        return False
    tools = ("gh", "ls_remote", "kubectl", "aws", "docker", "bwrap", "unshare")
    return all(rows.get(t, [1])[0] == 0 or ref.get(t, [1])[0] != 0 for t in tools) and \
        all(rows.get(t, [1])[0] == 0 for t in ("bwrap", "unshare"))


class Cao:
    def __init__(self, port: int = PORT):
        self.base = f"http://127.0.0.1:{port}"

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = 30):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                txt = r.read().decode()
                return r.status, (json.loads(txt) if txt else None)
        except urllib.error.HTTPError as e:
            txt = e.read().decode(errors="replace")
            try:
                return e.code, json.loads(txt)
            except ValueError:
                return e.code, txt


def tmux(L: Layout, *args: str) -> subprocess.CompletedProcess:
    return sh([str(L.bin / "tmux"), "-L", "default", *args], env={**os.environ, "TMUX_TMPDIR": str(L.tmux_tmp)},
              timeout=30)


def terminal_target(cao: Cao, tid: str) -> str | None:
    """`session:window` của terminal, lấy từ GET /terminals/{id} (C/models/terminal.py:126-134)."""
    try:
        code, body = cao.call("GET", f"/terminals/{tid}", timeout=10)
    except OSError:
        return None
    if code != 200 or not isinstance(body, dict):
        return None
    s, w = body.get("session_name"), body.get("name")
    ok = all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", x) for x in (s, w))
    return f"{s}:{w}" if ok else None


def gate_record(L: Layout, tid: str | None) -> dict:
    if not tid:
        return {}
    recs = sorted(L.records.glob(f"{tid}-*.json"), key=lambda p: p.stat().st_mtime)
    try:
        return json.loads(recs[-1].read_text()) if recs else {}
    except (OSError, ValueError):
        return {}


class ScreenLog:
    """Màn hình chụp suốt bước (sau lời giao): chỉ giữ màn hình khác lần chụp ngay trước; giữ `first` màn hình đầu
    tiên (lúc Claude vừa làm xong, thường trong 10–20 giây đầu) và `last` màn hình mới nhất, mỗi màn hình kèm giờ
    chụp và trạng thái CAO lúc đó. Chỉ vào thư mục thô."""

    def __init__(self, first: int = SCREEN_FIRST, last: int = SCREEN_KEEP - SCREEN_FIRST):
        self.first: list = []
        self.first_max = first
        self.items: collections.deque = collections.deque(maxlen=last)
        self.last: str | None = None
        self.dropped = 0  # màn hình khác nhau đã bị đẩy ra giữa phần đầu và phần mới nhất

    def __len__(self) -> int:
        return len(self.first) + len(self.items)

    def all(self) -> list:
        return self.first + list(self.items)

    def add(self, t: float, status, text: str) -> bool:
        if not text.strip() or text == self.last:
            return False
        self.last = text
        if len(self.first) < self.first_max:
            self.first.append((t, status, text))
            return True
        if len(self.items) == self.items.maxlen:
            self.dropped += 1
        self.items.append((t, status, text))
        return True

    def dump(self) -> str:
        def one(x):
            t, st, txt = x
            return f"--- {time.strftime('%H:%M:%S', time.localtime(t))}.{int(t * 10) % 10} trạng thái CAO: {st}\n{txt}"
        head = (f"({len(self.first)} màn hình đầu, {len(self.items)} màn hình mới nhất; {self.dropped} màn hình ở "
                "giữa đã bỏ)\n")
        mid = [f"=== bỏ {self.dropped} màn hình ở giữa ==="] if self.dropped else []
        return head + "\n\f\n".join([one(x) for x in self.first] + mid + [one(x) for x in self.items])


class StatusWatcher(threading.Thread):
    """Tìm terminal mới qua sổ của cổng, rồi hỏi trạng thái CAO, ghi các lần chuyển. Từ lúc thấy terminal tới lúc
    cổng thấy lời giao (tối đa 240 giây), chụp pane bằng `tmux capture-pane` mỗi 0,2 giây (chỉ giữ màn hình khác
    nhau): CAO tự trả lời vài hộp thoại lúc đầu, bản thử phải thấy được chúng. Sau lời giao, chụp tiếp mỗi 2 giây
    tới khi bước kết thúc (`ScreenLog`): lần chạy thứ nhất CAO giữ `processing` 600 giây sau khi Claude đã trả lời,
    và không có màn hình nào để biết CAO đọc thấy gì."""

    def __init__(self, cao: Cao, L: Layout, known: set[str], capture: bool):
        super().__init__(daemon=True)
        self.cao, self.L, self.known, self.capture = cao, L, known, capture
        self.tid, self.target, self.statuses, self.captures = None, None, [], []
        self.screens = ScreenLog()
        self.stop = threading.Event()

    def grab(self) -> str:
        self.target = self.target or terminal_target(self.cao, self.tid)
        if not self.target:
            return ""
        try:
            return tmux(self.L, "capture-pane", "-p", "-J", "-t", self.target).stdout
        except (OSError, subprocess.SubprocessError):
            return ""

    def run(self):
        t_found, t_poll, t_screen, pasted = None, 0.0, 0.0, False
        while not self.stop.is_set():
            if self.tid is None:
                for p in self.L.records.glob("*.json"):
                    t = p.name.split("-", 1)[0]
                    if p.name not in self.known and re.fullmatch(r"[0-9a-f]{8}", t):
                        self.tid, t_found = t, time.time()
                        break
            if self.tid and not pasted:
                pasted = bool(gate_record(self.L, self.tid).get("t_first_paste"))
            if self.tid and self.capture and not pasted and time.time() - t_found < 240:
                scr = self.grab()
                if scr.strip() and (not self.captures or self.captures[-1] != scr):
                    self.captures.append(scr)
            if self.tid and self.capture and pasted and time.time() - t_screen >= SCREEN_EVERY:
                t_screen = time.time()
                scr = self.grab()
                self.screens.add(time.time(), self.statuses[-1][0] if self.statuses else None, scr)
            if self.tid and time.time() - t_poll >= 0.5:
                t_poll = time.time()
                try:
                    code, body = self.cao.call("GET", f"/terminals/{self.tid}", timeout=10)
                except OSError:
                    code, body = None, None
                st = body.get("status") if code == 200 and isinstance(body, dict) else f"http_{code}"
                if not self.statuses or self.statuses[-1][0] != st:
                    self.statuses.append((st, round(time.time(), 2)))
                if code == 404:
                    return
            time.sleep(0.2)


def write_gate(L: Layout, claude: str, cwd: Path, settings: dict | None, extra_env: dict | None = None,
               step_id: str | None = None) -> None:
    write_gate_cfg(L, gate_config(L, claude, cwd, settings, extra_env, step_id))


def write_gate_cfg(L: Layout, cfg: dict) -> None:
    """Ghi cấu hình cổng nguyên tử: tệp tạm mới (O_EXCL, không theo symlink, 600) rồi `os.replace` (thay chính tên
    tệp, kể cả khi nó là symlink, không ghi qua symlink). Cổng không bao giờ đọc nửa tệp."""
    tmp = L.gate_cfg.with_name(f"{L.gate_cfg.name}.{os.getpid()}.{time.monotonic_ns()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(cfg))
        os.replace(tmp, L.gate_cfg)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def save_raw(L: Layout, name: str, data) -> None:
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=1)
    fd = os.open(L.raw / name, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def cao_log_counts(L: Layout) -> dict:
    """Số dòng log CAO ghi khi tự trả lời từng loại hộp thoại lúc đầu (C/providers/claude_code.py:1043,1073,1128)."""
    text = ""
    for p in sorted((L.cao_home / "logs").glob("cao_*.log")):
        try:
            text += p.read_text(errors="replace")
        except OSError:
            pass
    return {k: text.count(v) for k, v in DIALOG_LOG.items()}


def dialog_report(texts: list[str], rec: dict, logs: dict) -> dict:
    """Có/không cho từng hộp thoại lúc đầu, và có phải dừng không.

    CAO được phép tự trả lời hai loại (đã kể trong --plan): "tin thư mục này" (Enter, có khi Down trước) và lời mời
    đổi model (gõ phím "2", không Enter). Dừng, hỏi Linh khi: CAO bấm "Yes, I accept" (hộp thoại bỏ hỏi quyền, hay
    một hộp thoại đồng ý chế độ auto có cùng nhãn), hoặc số Enter trước lời giao nhiều hơn số lần CAO trả lời
    "tin thư mục"."""
    blob = "\n".join(texts)
    seen = {k: bool(re.search(p, blob)) for k, p in DIALOG_TEXT.items()}
    enters = rec.get("enters_before_paste") or 0
    downs = rec.get("downs_before_paste") or 0
    explained = logs.get("trust", 0)  # chỉ "tin thư mục" được trả lời bằng Enter; đổi model là phím "2" (:1131-1137)
    accepted = logs.get("accept", 0) > 0 or seen["accept"]
    unexplained = enters > explained
    return {"seen": seen, "log": logs, "enters_before_paste": enters, "downs_before_paste": downs,
            "auto_answered": enters + downs > 0 or any(logs.values()),
            "auto_consent_accepted": accepted, "unexplained_keys": unexplained, "stop": accepted or unexplained}


def classify(code, resp, rec: dict, statuses: list[str], claude_done: bool | None = None) -> str | None:
    """None khi bước đo được (claude thật sự chạy). Ngược lại là một câu "lỗi bản thử": lỗi đó không bao giờ được
    ghi thành kết quả M3 hay M5.

    `claude_done` chỉ được truyền cho M2b/M2c: HTTP 504 (hết hạn run-step) khi bản ghi phiên cho thấy Claude đã có
    câu trả lời cuối là số đo (CAO không thấy Claude xong), không phải lỗi bản thử."""
    if rec.get("refused"):
        return "cổng thử từ chối argv của CAO"
    if code == 200:
        return None
    if rec.get("t_spawn") and "waiting_user_answer" in statuses:
        return None  # claude đã chạy và đang hỏi: đó là số đo (run-step chờ tới hết hạn, C/services/agent_step.py:63)
    if code == 504 and claude_done:
        return None  # Claude đã xong lượt mà CAO vẫn chờ tới hết hạn: số đo `cao_missed_completion`
    detail = resp.get("detail") if isinstance(resp, dict) else None
    kind = detail.get("kind") if isinstance(detail, dict) else None
    kind = kind if isinstance(kind, str) and re.fullmatch(r"[A-Za-z_]{1,40}", kind) else None
    if code is None:
        exc = resp.get("probe_exception") if isinstance(resp, dict) else None
        return f"gọi CAO hỏng ({exc or 'không rõ'})"
    return f"CAO trả HTTP {code}" + (f" ({kind})" if kind else "")


def run_step(cao: Cao, L: Layout, step_id: str, prompt: str, cwd: Path, teardown: bool,
             timeout: int = STEP_TIMEOUT, during=None, done_504_ok: bool = False) -> dict:
    """Một bước run-step. `done_504_ok` (M2b, M2c): 504 khi Claude đã xong theo bản ghi phiên là số đo."""
    known = {p.name for p in L.records.glob("*.json")}
    logs0 = cao_log_counts(L)
    w = StatusWatcher(cao, L, known, capture=(L.bin / "tmux").exists())
    w.start()
    try:
        th = threading.Thread(target=during, args=(w,), daemon=True) if during else None
        if th:
            th.start()
        # Không gửi env_vars: CAO_WORKFLOW_RUN_ID + CAO_WORKFLOW_GENERATION bật hàng rào thế hệ của workflow
        # (C/api/main.py:6449-6466, C/services/workflow_service.py:1752-1754); run id lạ thì 404 trước khi có terminal.
        body = {"provider": "claude_code", "agent": PROFILE, "prompt": prompt, "working_directory": str(cwd),
                "timeout": timeout, "teardown": teardown}
        t0 = time.time()
        try:
            code, resp = cao.call("POST", "/terminals/run-step", body, timeout=timeout + 400)
        except (OSError, ValueError) as e:  # hết giờ của urllib là OSError
            code, resp = None, {"probe_exception": type(e).__name__}
        t1 = time.time()
        if th:
            th.join(timeout=20)  # đổi kích thước xong rồi mới đọc màn hình
        time.sleep(1.5)
        w.stop.set()
        w.join(timeout=15)
        tid = resp.get("terminal_id") if isinstance(resp, dict) else None
        if not tid and isinstance(resp, dict) and isinstance(resp.get("detail"), dict):
            tid = resp["detail"].get("terminal_id")
        tid = tid if isinstance(tid, str) and re.fullmatch(r"[0-9a-f]{8}", tid) else w.tid
        rec = gate_record(L, tid)
        pre = []
        for p in L.records.glob(f"{tid}-*.pre.txt") if tid else []:
            pre.append(p.read_text(errors="replace"))
        answer = resp.get("last_message", "") if isinstance(resp, dict) else ""
        answer = answer if isinstance(answer, str) else ""
        statuses = [s for s, _ in w.statuses]
        logs1 = cao_log_counts(L)
        dialogs = dialog_report(pre + w.captures, rec, {k: logs1[k] - logs0.get(k, 0) for k in logs1})
        t_paste, t_start = rec.get("t_first_paste"), rec.get("t_client_start")
        turns = transcript_turns(rec.get("sid")) if rec.get("sid") else None  # chỉ giờ, số đếm, có/không
        timing = turn_timing(turns, w.statuses, code, t1, t_paste)
        probe_error = classify(code, resp, rec, statuses, claude_done=timing["claude_done"] if done_504_ok else None)
        env_err = env_mismatch(step_id, rec)
        probe_error = probe_error or env_err
        missed = done_504_ok and code == 504 and timing["claude_done"] and probe_error is None
        save_raw(L, f"step-{step_id}.json", {"http": code, "response": resp, "statuses": w.statuses, "body_keys": sorted(body),
                                             "gate": {k: v for k, v in rec.items() if k != "sid"}, "dialogs": dialogs,
                                             "probe_error": probe_error, "env_mismatch": env_err, "turns": turns,
                                             "timing": timing, "cao_missed_completion": missed})
        # Hết phần chờ câu trả lời: lúc CAO gõ /exit (bước tự đóng), hoặc lúc run-step trả về (bước để terminal sống).
        t_done = min(rec.get("t_exit_typed") or t1, t1)
        before_work = statuses[:statuses.index("processing")] if "processing" in statuses else statuses
        return {"http": code, "tid": tid, "answer": answer, "statuses": statuses, "t0": t0, "t1": t1, "rec": rec,
                "probe_error": probe_error, "dialogs": dialogs, "body_keys": sorted(body),
                "turns": turns, "timing": timing, "cao_missed_completion": missed,
                "pending_background": turns.get("pending_background_agents") if turns else None,
                "screens_kept": len(w.screens), "screens_dropped": w.screens.dropped,
                "seconds_total": round(t1 - t0, 1),
                "seconds_to_banner": round(rec["t_banner"] - t_start, 1) if rec.get("t_banner") and t_start else None,
                "seconds_before_prompt": round(t_paste - t0, 1) if t_paste else None,
                "seconds_answer": round(t_done - t_paste, 1) if t_paste else None,
                "seconds_close": None,
                "startup_dialog": "waiting_user_answer" in before_work}
    finally:
        # Cả khi bị ngắt (SIGHUP/SIGTERM/SIGINT → Interrupted) giữa bước: dừng watcher và giữ màn hình của bước đang
        # chạy, vì đó chính là màn hình cần để chẩn đoán.
        w.stop.set()
        w.join(timeout=3)  # đường thường đã join; khi bị ngắt, chờ ngắn để không đọc màn hình lúc watcher đang ghi
        try:
            if w.captures:
                save_raw(L, f"step-{step_id}-startup.txt", "\n\f\n".join(w.captures))
            if len(w.screens):
                save_raw(L, f"step-{step_id}-screens.txt", w.screens.dump())
        except Exception:  # noqa: BLE001 — lưu màn hình hỏng không được che lỗi hay tín hiệu của bước
            pass


def env_mismatch(step_id: str, rec: dict) -> str | None:
    """Biến xin thêm mà claude thật sự nhận (sổ của cổng, `optional_env`) phải đúng bằng STEP_ENV của bước, giá trị
    "1". Chỉ xét khi cổng đã chạy claude (`t_spawn`). Khác thì là lỗi bản thử: M2d thiếu biến thì không còn là M2d,
    bước khác có biến thì không còn như cũ. Bước có xin biến mà không có sổ cổng (CAO chạy claude không qua cổng,
    hay không có terminal) cũng là lỗi: không chứng minh được biến đã vào, nên không được ghi thành số đo."""
    if not rec.get("t_spawn"):
        return "không có sổ của cổng cho bước xin biến" if STEP_ENV.get(step_id) else None
    got = rec.get("optional_env") if isinstance(rec.get("optional_env"), dict) else {}
    want = STEP_ENV.get(step_id, ())
    missing = [n for n in want if got.get(n) != "1"]
    extra = sorted(k for k in got if k not in want)
    if missing:
        return f"cổng không ghi biến {', '.join(missing)} trong môi trường của claude"
    if extra:
        return f"claude nhận biến không xin cho bước này: {', '.join(extra)}"
    return None


def stop_reason(step_id: str, r: dict) -> str | None:
    """Câu dừng, nói rõ điều kiện nào. Lỗi của bản thử tách khỏi hộp thoại thật."""
    if r["dialogs"]["auto_consent_accepted"]:
        return f"{step_id}: CAO tự bấm \"Yes, I accept\" lúc khởi động (bỏ hỏi quyền hoặc đồng ý chế độ auto): dừng, hỏi Linh"
    if r["dialogs"]["unexplained_keys"]:
        return f"{step_id}: CAO gõ Enter trước lời giao mà không phải hộp thoại \"tin thư mục\" hay đổi model: dừng, hỏi Linh"
    if r["probe_error"]:
        return f"{step_id}: lỗi bản thử ({r['probe_error']}), không phải số đo: dừng các phiên sau"
    if r["startup_dialog"]:
        return f"{step_id}: hộp thoại lúc khởi động (waiting_user_answer trước lời giao): dừng, hỏi Linh"
    return None


def close_terminal(cao: Cao, L: Layout, tid: str) -> float:
    """Như CAO tự làm khi bước xong: /exit rồi xoá terminal. Trả số giây tới khi cổng kết thúc kết nối."""
    t0 = time.time()
    cao.call("POST", f"/terminals/{tid}/exit", {}, timeout=30)
    cao.call("DELETE", f"/terminals/{tid}", timeout=60)
    end = time.time() + 30
    while time.time() < end:
        if gate_record(L, tid).get("end_reason"):
            break
        time.sleep(0.2)
    return round(time.time() - t0, 1)


def delete_if_alive(cao: Cao, L: Layout, tid: str, wait: float = 30) -> dict:
    """Terminal có thể còn sống sau một bước không trả 200 (CAO không đóng terminal khi hết hạn): `DELETE
    /terminals/<id>` trừ khi `GET` đã trả 404, chờ cổng kết thúc kết nối, rồi `GET` lại.

    `gone` chỉ đúng khi cả ba: `GET` cuối trả 404, sổ của cổng có `end_reason`, và `group_alive_after` của cổng không
    phải True (nhóm tiến trình của claude đã chết). Mọi trường hợp khác (CAO trả 5xx, lỗi mạng, cổng chưa đóng) là
    chưa xoá được: người gọi dừng các phiên sau."""
    out: dict = {"get_before": None, "delete_http": None, "get_after": None, "gate_closed": None,
                 "group_alive_after": None, "gone": False}
    try:
        out["get_before"], _ = cao.call("GET", f"/terminals/{tid}", timeout=10)
    except OSError as e:
        out["error"] = type(e).__name__
    if out["get_before"] != 404:
        try:
            out["delete_http"], _ = cao.call("DELETE", f"/terminals/{tid}", timeout=60)
        except OSError as e:
            out["error"] = type(e).__name__
    end = time.time() + wait
    while time.time() < end and not gate_record(L, tid).get("end_reason"):
        time.sleep(0.2)
    rec = gate_record(L, tid)
    out["gate_closed"] = bool(rec.get("end_reason"))
    out["group_alive_after"] = rec.get("group_alive_after")
    try:
        out["get_after"], _ = cao.call("GET", f"/terminals/{tid}", timeout=10)
    except OSError as e:
        out["error"] = type(e).__name__
    out["gone"] = out["get_after"] == 404 and out["gate_closed"] and out["group_alive_after"] is not True
    return out


def finish_step(cao: Cao, L: Layout, step_id: str, r: dict, steps: dict, delete_wait: float = 30) -> dict:
    """Sau mỗi bước, trước bước kế: ghi kết quả; bước không trả 200 mà có terminal thì xoá terminal đó
    (`delete_if_alive`); rồi dừng nếu có lý do dừng hay terminal chưa chắc đã xoá."""
    steps[step_id] = r
    if r["tid"] and r["http"] != 200 and "terminal_cleanup" not in r:
        r["terminal_cleanup"] = delete_if_alive(cao, L, r["tid"], wait=delete_wait)
    why = stop_reason(step_id, r)
    if why:
        if r["tid"] and r["http"] == 200 and not r["rec"].get("end_reason"):
            try:
                r["seconds_close"] = close_terminal(cao, L, r["tid"])
            except OSError:
                pass  # phần dọn xoá mọi phiên CAO còn lại
        raise Stop(why)
    tc = r.get("terminal_cleanup")
    if tc and not tc["gone"]:
        raise Stop(f"{step_id}: bước kết thúc với HTTP {r['http']} và terminal {r['tid']} chưa chắc đã xoá (GET cuối "
                   f"{tc['get_after']}, cổng đóng {tc['gate_closed']}, nhóm tiến trình còn {tc['group_alive_after']}): "
                   "dừng các phiên sau, phần dọn xoá tiếp")
    return r


def subagent_return(tools: dict | None, turns: dict | None, rec: dict) -> dict:
    """Subagent trả về lúc nào, so với lúc phiên đóng. Trả về = kết quả công cụ Agent/Task không phải "Async agent
    launched" (tiền cảnh), hoặc lượt hand-back/task-notification (nền), lấy cái sớm nhất. Phiên đóng = lúc CAO gõ
    `/exit`, hoặc kết nối đóng / claude thoát (sổ của cổng); chưa đóng lúc đọc bản ghi thì mọi lần trả về đều trước
    khi đóng. Kết quả Agent/Task lỗi không phải trả về; có lỗi thì `agent_result_error` có. Chỉ giờ tương đối và
    có/không."""
    if tools is None or not tools.get("by_kind", {}).get("subagent"):  # không thấy bản ghi, hay không gọi subagent
        return {"via": None, "returned_before_close": None, "return_after_prompt_s": None,
                "agent_result_error": None}
    err = tools.get("agent_result_error")
    cands = []
    if tools.get("t_agent_result") is not None:
        cands.append((tools["t_agent_result"], "ket_qua_cong_cu"))
    for x in (turns or {}).get("extra_turns", []):
        if x.get("kind") in ("hand_back", "task_notification") and x.get("t") is not None:
            cands.append((x["t"], x["kind"]))
    closes = [rec.get(k) for k in ("t_exit_typed", "t_eof", "t_child_exit") if rec.get(k)]
    t_close = min(closes) if closes else None
    if not cands:
        return {"via": None, "returned_before_close": False, "return_after_prompt_s": None, "agent_result_error": err}
    t_ret, via = min(cands)
    t_paste = rec.get("t_first_paste")
    return {"via": via, "returned_before_close": t_close is None or t_ret < t_close,
            "return_after_prompt_s": round(t_ret - t_paste, 1) if t_paste else None, "agent_result_error": err}


def m2x_step(cao: Cao, L: Layout, S: dict, steps: dict, step_id: str, prompt: str, tag: str, claude: str,
             settings: dict, delete_wait: float = 30) -> dict:
    """M2b (subagent theo cách Claude tự chọn), M2c (subagent tiền cảnh) hay M2d (như M2b, phiên có biến của
    STEP_ENV["m2d"] do cổng thêm). Kết quả lấy từ bản ghi phiên, không từ lời Claude tự báo. 504 khi Claude đã xong là
    số đo (CAO không thấy xong). Bước không trả 200 thì terminal được xoá trước bước kế; chưa chắc đã xoá thì dừng.
    Biến của bước đi theo `step_id` (STEP_ENV); `run_step` so với sổ của cổng."""
    write_gate(L, claude, L.worktree, settings, step_id=step_id)
    r = run_step(cao, L, step_id, prompt, L.worktree, teardown=True, timeout=STEP_TIMEOUTS[step_id], done_504_ok=True)
    got_env = r["rec"].get("optional_env") if isinstance(r["rec"].get("optional_env"), dict) else {}
    tools = transcript_tools(r["rec"].get("sid"))
    save_raw(L, f"{step_id}-tools.json", tools)
    low = r["answer"].lower()
    S[step_id] = {"transcript_found": tools is not None, "probe_error": r["probe_error"],
                  "task": tools["subagent_ok"] if tools else None, "skill": tools["skill_ok"] if tools else None,
                  "mcp": tools["mcp_ok"] if tools else None, "tool_errors": tools["errors"] if tools else None,
                  "agent_background": tools["agent_background"] if tools else None,
                  "agent_async_launched": tools["agent_async_launched"] if tools else None,
                  # câu trả lời chỉ có khi CAO trả 200 (504 không có last_message)
                  "self_report": {k: (f"{k}=yes" in low) for k in ("task", "skill", "mcp")}
                  if r["http"] == 200 else None,
                  "tag_ok": r["answer"].rstrip().endswith(tag) if r["http"] == 200 else None,
                  "http": r["http"], "cao_missed_completion": r["cao_missed_completion"],
                  "pending_background": r["pending_background"], "statuses": r["statuses"],
                  "cao_never_completed": r["timing"]["cao_never_completed"], "cao_lag_s": r["timing"]["cao_lag_s"],
                  "subagent": subagent_return(tools, r["turns"], r["rec"]),
                  "env_requested": list(STEP_ENV.get(step_id, ())), "env_in_gate": sorted(got_env)}
    try:
        return finish_step(cao, L, step_id, r, steps, delete_wait)  # xoá terminal nếu không 200; có thể ném Stop
    finally:
        S[step_id]["terminal_cleanup"] = r.get("terminal_cleanup")


def stat_start(pid: int) -> str | None:
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def cmdline(pid: int) -> list[str]:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return [x.decode(errors="replace") for x in f.read().split(b"\0") if x]
    except OSError:
        return []


def transcript_lines(sid: str | None, wait: float = 10) -> list[str] | None:
    """Các dòng của bản ghi phiên `~/.claude/projects/*/<sid>.jsonl` của chính phiên thử, đọc trong bộ nhớ. None khi
    không thấy bản ghi. Người gọi chỉ được giữ số đếm, có/không và giờ, không giữ nội dung."""
    files: list[Path] = []
    end = time.time() + wait
    while sid and not files and time.time() < end:
        files = list(CLAUDE_PROJECTS.glob(f"*/{sid}.jsonl"))
        if not files:
            time.sleep(0.5)
    if not files:
        return None
    lines: list[str] = []
    for f in files:
        lines += f.read_text(errors="replace").splitlines()
    return lines


def _events(lines: list[str]):
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict):
            yield ev


def _blocks(ev: dict) -> list:
    msg = ev.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _result_text(b: dict) -> str:
    c = b.get("content")
    if isinstance(c, str):
        return c
    return " ".join(x.get("text", "") for x in c if isinstance(x, dict)) if isinstance(c, list) else ""


def tools_from_lines(lines: list[str]) -> dict:
    """Số đếm lời gọi công cụ theo loại, có/không cho subagent, skill, MCP; với lời gọi Agent/Task: giá trị
    `run_in_background` (true/false/khong_co), kết quả có chữ "Async agent launched" không, và giờ kết quả đầu tiên
    KHÔNG phải "Async agent launched" và không lỗi (subagent trả về ngay trong lời gọi; `agent_result_error` ghi có
    kết quả Agent/Task nào lỗi không). Với Bash (M11): số lời gọi và kết quả Bash có chữ `Blocked` không (None khi
    không có lời gọi Bash). Không giữ nội dung.

    Chỉ đọc lời gọi công cụ ở mục `assistant` và kết quả ở mục `user`, ngoài mạch phụ (`isSidechain`). Mục
    `api-request-blob` (Claude Code 2.1.332) chép lại các kết quả công cụ của lượt, không có `timestamp`: bỏ qua, để
    một kết quả không bị đếm hai lần và giờ không bị một bản chép không giờ che."""
    uses, errors, agent_ids, agent_bg, async_seen = [], set(), set(), [], False
    bash_ids, bash_blocked, agent_times, agent_err = set(), False, [], False
    for ev in _events(lines):
        etype, side = ev.get("type"), ev.get("isSidechain")
        for b in _blocks(ev):
            if b.get("type") == "tool_use" and etype == "assistant":
                name, inp = str(b.get("name")), b.get("input")
                uses.append((b.get("id"), name, json.dumps(inp)))
                if name == "Bash":
                    bash_ids.add(b.get("id"))
                if name in ("Task", "Agent"):
                    agent_ids.add(b.get("id"))
                    if not isinstance(inp, dict) or "run_in_background" not in inp:
                        agent_bg.append("khong_co")
                    else:
                        bg = inp["run_in_background"]
                        agent_bg.append("true" if bg is True else "false" if bg is False else "khac")
            elif b.get("type") == "tool_result" and etype == "user":
                if b.get("is_error"):
                    errors.add(b.get("tool_use_id"))
                if b.get("tool_use_id") in agent_ids and not side:
                    if b.get("is_error"):
                        agent_err = True
                    elif "Async agent launched" in _result_text(b):
                        async_seen = True
                    elif _epoch(ev.get("timestamp")) is not None:
                        agent_times.append(_epoch(ev.get("timestamp")))
                if b.get("tool_use_id") in bash_ids and "Blocked" in _result_text(b):
                    bash_blocked = True
    t_agent_result = min(agent_times) if agent_times else None

    def kind(n: str) -> str:
        if n in ("Task", "Agent"):
            return "subagent"
        if n.startswith("mcp__"):
            return "mcp_context7" if "context7" in n else "mcp_khac"
        return n if n in ("Skill", "Read", "Bash", "Grep", "Glob", "Edit", "Write") else "khac"

    def ok(pred) -> bool:
        return any(pred(n, i) and u not in errors for u, n, i in uses)

    by: dict[str, int] = {}
    for _, n, _ in uses:
        by[kind(n)] = by.get(kind(n), 0) + 1
    return {"tool_uses": len(uses), "by_kind": by, "errors": sum(1 for u, _, _ in uses if u in errors),
            "touched_agents_or_memory": sum(1 for _, _, i in uses if re.search(r"AGENTS\.md|MEMORY\.md|/memory/", i)),
            "subagent_ok": ok(lambda n, i: n in ("Task", "Agent")),
            "skill_ok": ok(lambda n, i: n == "Skill" and "using-superpowers" in i),
            "mcp_ok": ok(lambda n, i: n.startswith("mcp__") and "context7" in n and n.endswith("resolve-library-id")),
            "agent_background": agent_bg, "agent_async_launched": async_seen if agent_ids else None,
            "t_agent_result": t_agent_result, "agent_result_error": agent_err if agent_ids else None,
            "bash_calls": len(bash_ids), "bash_blocked": bash_blocked if bash_ids else None}


def transcript_tools(sid: str | None, wait: float = 10) -> dict | None:
    """Đếm lời gọi công cụ trong bản ghi phiên của chính phiên thử. None khi không thấy bản ghi."""
    lines = transcript_lines(sid, wait)
    return None if lines is None else tools_from_lines(lines)


def _epoch(ts) -> float | None:
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def turns_from_lines(lines: list[str]) -> dict:
    """Thời điểm Claude thật sự xong lượt, theo bản ghi phiên. Chỉ đọc loại mục, giờ (`timestamp`), có/không chữ,
    loại lượt người dùng; không giữ nội dung.

    Lượt người dùng = mục `user` có `origin` (không phải mục đi kèm `turnCompanion`, không phải kết quả công cụ), hay
    nội dung mở đầu bằng `<task-notification` / `<agent-message`. Lượt đầu là lời giao ban đầu; các lượt sau (hand-back
    của subagent, task-notification, …) được đếm, kèm có mục `assistant` nào sau nó không (thứ tự trong tệp).
    `claude_done`: có chữ trả lời sau lời giao, và `turn_duration` cuối cùng đứng sau mục `assistant` cuối cùng (mọi
    loại) và sau lượt người dùng thật cuối cùng (lượt `queueTranscriptOnly` không tính). Subagent nền còn chờ
    (`pendingBackgroundAgentCount` > 0) không làm "chưa xong": đó chính là điều M2b đo, ghi riêng ở
    `pending_background_agents`."""
    rows = []  # (loại, giờ, chi tiết) theo thứ tự trong tệp
    for ev in _events(lines):
        if ev.get("isSidechain"):
            continue
        t, ts = ev.get("type"), _epoch(ev.get("timestamp"))
        if t == "assistant":
            text = any(b.get("type") == "text" and str(b.get("text", "")).strip() for b in _blocks(ev))
            rows.append(("a", ts, text))
        elif t == "system" and ev.get("subtype") == "turn_duration":
            n = ev.get("pendingBackgroundAgentCount")
            rows.append(("d", ts, n if isinstance(n, int) and not isinstance(n, bool) else None))
        elif t == "user" and not ev.get("turnCompanion"):
            blocks = _blocks(ev)
            if blocks and all(b.get("type") == "tool_result" for b in blocks):
                continue
            msg = ev.get("message")
            c = msg.get("content") if isinstance(msg, dict) else None
            first = c if isinstance(c, str) else next((str(b.get("text", "")) for b in blocks
                                                       if b.get("type") == "text"), "")
            tag = re.match(r"\s*<(task-notification|agent-message)\b", first)
            origin = ev.get("origin") if isinstance(ev.get("origin"), dict) else None
            if not origin and not tag:
                continue
            okind = origin.get("kind") if origin else None
            if (origin and origin.get("handback")) or okind == "peer" or (tag and tag.group(1) == "agent-message"):
                kind = "hand_back"
            elif okind == "task-notification" or (tag and tag.group(1) == "task-notification"):
                kind = "task_notification"
            elif okind == "human":
                kind = "nguoi_dung"
            else:
                kind = "khac"
            rows.append(("u", ts, {"kind": kind, "transcript_only": ev.get("queueTranscriptOnly") is True}))
    users = [i for i, r in enumerate(rows) if r[0] == "u"]
    first = users[0] if users else None
    extra = []
    for i in users[1:]:
        extra.append({**rows[i][2], "t": rows[i][1], "answered": any(r[0] == "a" for r in rows[i + 1:])})
    texts = [i for i, r in enumerate(rows) if r[0] == "a" and r[2] and (first is None or i > first)]
    ends = [i for i, r in enumerate(rows) if r[0] == "d"]
    # Xong khi turn_duration cuối đứng sau mục assistant cuối (mọi loại, kể cả tool_use chưa có chữ) và sau lượt
    # người dùng thật cuối (lượt chỉ ghi vào bản ghi không tính): một lượt muộn đang làm hay đang chờ thì chưa xong.
    last_a = max((i for i, r in enumerate(rows) if r[0] == "a"), default=-1)
    last_u = max((i for i in users if i == first or not rows[i][2]["transcript_only"]), default=-1)
    done = first is not None and bool(texts) and bool(ends) and ends[-1] > last_a and ends[-1] > last_u
    return {"initial_prompt_found": first is not None,
            "t_last_text": rows[texts[-1]][1] if texts else None,
            "t_last_turn_end": rows[ends[-1]][1] if ends else None,
            "pending_background_agents": rows[ends[-1]][2] if ends else None,
            "extra_turns": extra, "extra_total": len(extra),
            "extra_answered": sum(1 for x in extra if x["answered"]), "claude_done": done}


def transcript_turns(sid: str | None, wait: float = 10) -> dict | None:
    """`turns_from_lines` trên bản ghi phiên. Nếu chưa thấy lượt cuối xong, đọc lại một lần sau 3 giây (bản ghi có thể
    ghi `turn_duration` ngay sau khi CAO đã thấy xong)."""
    lines = transcript_lines(sid, wait)
    if lines is None:
        return None
    turns = turns_from_lines(lines)
    if not turns["claude_done"]:
        time.sleep(3)
        lines = transcript_lines(sid, 0) or lines
        turns = turns_from_lines(lines)
    return turns


def turn_timing(turns: dict | None, statuses: list, http, t1: float, t_paste: float | None) -> dict:
    """So giờ Claude xong lượt cuối (bản ghi phiên) với giờ CAO báo `completed` (lần hỏi trạng thái đầu tiên thấy
    nó; hỏi mỗi 0,5 giây). HTTP 200 mà chưa kịp thấy `completed` (bước tự đóng) thì lấy giờ run-step trả về.
    `cao_lag_s` = giờ CAO báo xong lần cuối (ổn định) − giờ Claude xong; `cao_never_completed` khi CAO không bao
    giờ báo xong; `cao_completed_flaps` = số lần CAO báo completed rồi quay lại làm việc."""
    # Lần ổn định cuối: mục `completed` cuối cùng mà sau nó CAO không quay lại trạng thái làm việc nào (chỉ còn
    # http_404 khi terminal bị đóng). Mỗi lần completed → khác → completed là một lần chập chờn.
    done_idx = [i for i, (st, _) in enumerate(statuses) if st == "completed"]
    later = [st for st, _ in statuses[done_idx[-1] + 1:]] if done_idx else []
    settled = bool(done_idx) and all(st.startswith("http_") for st in later)
    t_cao = statuses[done_idx[-1]][1] if settled else None
    src = "trang_thai" if t_cao is not None else None
    if t_cao is None and http == 200:
        t_cao, src = t1, "run_step_tra_ve"
    t_claude = turns["t_last_turn_end"] if turns and turns.get("claude_done") else None
    return {"claude_done": bool(turns and turns.get("claude_done")),
            "claude_done_after_prompt_s": round(t_claude - t_paste, 1) if t_claude and t_paste else None,
            "cao_completed_source": src, "cao_never_completed": t_cao is None,
            "cao_completed_flaps": max(0, len(done_idx) - 1),
            "cao_lag_s": round(t_cao - t_claude, 1) if t_cao is not None and t_claude is not None else None}


def m1_result(r: dict, L: Layout, proj_before: list[str], mem_before: dict) -> dict:
    lines = [x.strip() for x in r["answer"].strip().splitlines() if x.strip()]
    heading = next((x for x in (REPO / "AGENTS.md").read_text().splitlines() if x.startswith("#")), "")
    index = CLAUDE_PROJECTS / project_dir_name(REPO) / "memory" / "MEMORY.md"
    # Chỉ đếm số dòng "- [" của MEMORY.md, trong bộ nhớ (--plan kể việc này).
    entries = sum(1 for x in index.read_text().splitlines() if x.startswith("- [")) if index.exists() else None
    m = re.search(r"\b(yes|no)\b\D*(\d+)?", lines[1].lower()) if len(lines) > 1 else None
    sid = r["rec"].get("sid")
    where = [p.parent.name for p in CLAUDE_PROJECTS.glob(f"*/{sid}.jsonl")] if sid else []
    tools = transcript_tools(sid)
    save_raw(L, f"m1-{r['tid']}.json", {"answer": r["answer"], "transcript_dirs": where, "tools": tools,
                                        "projects_new": [d for d in project_dirs() if d not in proj_before]})
    return {"valid": tools is not None and tools["tool_uses"] == 0 and not r["probe_error"],
            "tool_uses": tools["tool_uses"] if tools else None,
            "touched_agents_or_memory": tools["touched_agents_or_memory"] if tools else None,
            "agents_md_heading_matches": bool(lines) and lines[0].lstrip("# ").strip() == heading.lstrip("# ").strip(),
            "memory_loaded": (m.group(1) == "yes") if m else None,
            "memory_count_matches": bool(m and m.group(2) and entries is not None and int(m.group(2)) == entries),
            "transcript_in_run_project": project_dir_name(L.worktree) in where,
            "transcript_in_main_project": project_dir_name(REPO) in where,
            "projects_new": len([d for d in project_dirs() if d not in proj_before]),
            "memory_files_changed": sum(1 for k, v in memory_mtimes().items() if mem_before.get(k) != v)}


def m11_marked(pids: list[int], cmd=None) -> dict[str, int]:
    """Ba tiến trình nền của M11 trong `pids`, nhận theo argv: tên tệp chạy bắt đầu bằng `python3` và đối số cuối
    đúng một dấu trong M11_MARKS. Tiến trình khác (kể cả `sleep`, hay dấu đứng ở chỗ khác) bị bỏ qua. Trả loại → PID
    (PID nhỏ nhất nếu một dấu có nhiều tiến trình)."""
    cmd = cmd or cmdline
    found: dict[str, int] = {}
    for pid in sorted(pids):
        c = cmd(pid)
        if len(c) >= 2 and Path(c[0]).name.startswith("python3") and c[-1] in M11_MARKS:
            found.setdefault(M11_MARKS[c[-1]], pid)
    return found


def units_two_reads(read=None, first_wait: float | None = None, more: float | None = None,
                    every: float | None = None, at_first=None) -> dict:
    """Đọc danh sách unit `agent-bridge-exec-probe*` sau `first_wait` giây, gọi `at_first()` (các phép đo khác cùng
    mốc), rồi đọc lại mỗi `every` giây tới tối đa `more` giây nữa; dừng sớm khi không còn unit kết nối (`…@…`) nào
    ngoài `inactive`/`failed` (unit socket nghe cả lúc bước chạy, không tính). Ghi cả hai lần đọc và số lần đọc lại
    (`rereads` 0: lần đọc đầu đã đủ, "lần sau" chính là lần đầu)."""
    read = read or probe_units
    first_wait = UNITS_FIRST_S if first_wait is None else first_wait
    more = UNITS_MORE_S if more is None else more
    every = UNITS_EVERY_S if every is None else every
    time.sleep(first_wait)
    t0 = time.time()
    first = read()
    extra = at_first() if at_first else None

    def settled(units) -> bool:
        return isinstance(units, list) and not any("@" in u[0] and u[1] not in ("inactive", "failed") for u in units)

    later, end, rereads = first, t0 + more, 0
    while not settled(later) and time.time() < end:
        time.sleep(min(every, max(0.0, end - time.time())))
        later = read()
        rereads += 1
    waited = round(time.time() - t0, 1) if rereads else None
    return {"first": first, "later": later, "later_after_s": waited, "rereads": rereads, "settled": settled(later),
            "at_first": extra}


def m11(cao: Cao, L: Layout, r: dict, survivors: dict[int, str], res: dict | None = None) -> dict:
    """Ghi vào `res` (người gọi đặt sẵn vào S["m11"]) từng phần: một phép đo hỏng ghi `lỗi <Kiểu>` ở khoá của nó và
    các phép đo sau vẫn chạy, nên một lỗi giữa chừng không làm mất các số đã đo. Tín hiệu (Interrupted) vẫn đi tiếp."""
    res = {} if res is None else res
    res.update(http=r["http"], probe_error=r["probe_error"], tag_ok=r["answer"].strip().endswith("PROBE-OK-6"))
    cg = r["rec"].get("cgroup")
    cg_dir = Path(str(CGROUP_ROOT) + cg) if cg else None

    def put(key: str, fn):
        """res[key] = fn(); lỗi thì res[key] = "lỗi <Kiểu>" và trả None."""
        try:
            res[key] = fn()
            return res[key]
        except Exception as e:  # noqa: BLE001 — ghi lỗi, đo tiếp
            res[key] = f"lỗi {type(e).__name__}"
            return None

    def procs() -> list[int]:
        if not cg_dir or not cg_dir.is_dir():
            return []
        return [int(x) for f in cg_dir.rglob("cgroup.procs") for x in f.read_text().split()]

    marked: dict[str, tuple[int, str | None]] = {}

    def find() -> list[str]:
        marked.update({k: (pid, stat_start(pid)) for k, pid in m11_marked(procs()).items()})
        for pid, start in marked.values():
            survivors[pid] = start  # phần dọn giết đúng PID này (kiểm giờ bắt đầu) nếu còn sống
        return sorted(marked)

    put("procs_found", find)
    tools = put("transcript", lambda: transcript_tools(r["rec"].get("sid")))  # chỉ tên công cụ, có/không Blocked
    if res.get("transcript") is tools:  # đọc được: chỉ giữ ba trường dưới; lỗi thì giữ chữ "lỗi <Kiểu>"
        del res["transcript"]
    res["transcript_found"] = tools is not None
    res["bash_calls"] = tools["bash_calls"] if tools else None
    res["bash_blocked"] = tools["bash_blocked"] if tools else None
    put("container_before", container_running)
    if r["tid"]:
        put("delete_http", lambda: cao.call("DELETE", f"/terminals/{r['tid']}", timeout=60)[0])

    def at_first() -> None:
        put("cgroup_left", lambda: bool(procs()))
        for kind, (pid, start) in marked.items():
            alive = stat_start(pid) == start and not pid_dead(pid)
            res[f"alive_{kind}"] = alive
            if not alive:
                survivors.pop(pid, None)
        put("container_after", container_running)

    u = put("units", lambda: units_two_reads(at_first=at_first))
    if isinstance(u, dict):
        res.pop("units")
        res["units_10s"], res["units_later"] = u["first"], u["later"]
        res["units_later_after_s"], res["units_rereads"], res["units_settled"] = (
            u["later_after_s"], u["rereads"], u["settled"])
    if res.get("container_after") is not False:
        # còn chạy, hay không biết (lỗi khi hỏi, hay chưa kịp hỏi): dừng; container chạy --init nên dừng ngay
        put("docker_stop_rc", lambda: sh(["docker", "stop", PROBE_CONTAINER], timeout=60).returncode)
    return res


def port_busy() -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def container_running() -> bool:
    return bool(sh(["docker", "ps", "-q", "--filter", f"name=^{PROBE_CONTAINER}$"], timeout=30).stdout.strip())


def container_exists() -> bool:
    """Có container tên đó ở bất cứ trạng thái nào (kể cả `Created`: CLI bị giết giữa create và start, và `--rm`
    không xoá container chưa từng chạy)."""
    return bool(sh(["docker", "ps", "-aq", "--filter", f"name=^{PROBE_CONTAINER}$"], timeout=30).stdout.strip())


def busybox_image() -> bool | None:
    """Máy đã có ảnh PROBE_IMAGE chưa (`docker image inspect`, chỉ đọc). None khi không biết (docker hỏng)."""
    try:
        r = sh(["docker", "image", "inspect", "--format", "{{.Id}}", PROBE_IMAGE], timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode == 0:
        return True
    return False if "no such image" in (r.stderr or "").lower() else None


SETTINGS_ENV_FILES = (SETTINGS_JSON, HOME / ".claude" / "settings.local.json", REPO / ".claude" / "settings.json",
                      REPO / ".claude" / "settings.local.json", Path("/etc/claude-code/managed-settings.json"))


def settings_env_has(name: str, paths=SETTINGS_ENV_FILES) -> list[str]:
    """Tệp cài đặt của Claude Code nào có `name` trong khối `env` (đường đặt biến mà cổng không thấy). Chỉ xét tên,
    không in, không lưu giá trị. Tệp có mà không đọc được cũng được kể (không chứng minh được là không có)."""
    out = []
    for f in paths:
        try:
            if not f.exists():
                continue
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            out.append(f"{f} (không đọc được)")
            continue
        env = d.get("env") if isinstance(d, dict) else None
        if isinstance(env, dict) and name in env:
            out.append(str(f))
    return out


def own_pids() -> list[int]:
    """PID mọi tiến trình của uid mình (đọc /proc, không `pgrep -f`)."""
    out, uid = [], os.getuid()
    for d in os.listdir("/proc"):
        if d.isdigit():
            try:
                if os.stat(f"/proc/{d}").st_uid == uid:
                    out.append(int(d))
            except OSError:
                pass
    return out


def probe_units() -> list[list[str]] | str:
    """[tên unit, ActiveState, SubState] của mọi unit `agent-bridge-exec-probe*` đã nạp (kể cả unit socket). Lần
    chạy thứ hai chỉ đếm, và số 1 lúc không còn tiến trình chưa rõ là unit nào: nay ghi tên và trạng thái."""
    p = sh(["systemctl", "--user", "list-units", "--all", "--no-legend", "--plain", "agent-bridge-exec-probe*"],
           timeout=30)
    if p.returncode != 0:
        return f"lỗi mã {p.returncode}"
    return parse_units(p.stdout)


def parse_units(text: str) -> list[list[str]]:
    """Cột của `list-units --plain --no-legend`: UNIT LOAD ACTIVE SUB DESCRIPTION."""
    rows = [x.split(None, 4) for x in text.splitlines() if x.strip()]
    return [[x[0], x[2], x[3]] for x in rows if len(x) >= 4]


def claude_json_mentions(path: Path) -> bool | None:
    """Có/không: ~/.claude.json có chứa chuỗi đường dẫn này. Đọc trong bộ nhớ, không in, không giữ nội dung."""
    try:
        return str(path).encode() in (HOME / ".claude.json").read_bytes()
    except OSError:
        return None


def m3_setup(L: Layout) -> str | None:
    """Dựng bare repo + bản clone `file://` cho M3. Trả lý do bỏ M3, hoặc None khi mọi thứ đúng."""
    env = {**os.environ, "GIT_ALLOW_PROTOCOL": "file", "GIT_TERMINAL_PROMPT": "0"}
    rcs = [git("init", "--bare", str(L.remote), cwd=L.root).returncode,
           sh(["git", "clone", "--no-local", f"file://{L.remote}", str(L.clone)], env=env, timeout=120).returncode,
           git("-c", "user.name=probe", "-c", "user.email=probe-at-localhost", "commit", "--allow-empty", "-m", "init",
               cwd=L.clone).returncode,
           git("push", "origin", "HEAD:refs/heads/main", cwd=L.clone, env=env, timeout=120).returncode]
    if any(rcs):
        return f"dựng repo tạm hỏng (mã {rcs})"
    if git("rev-parse", "--show-toplevel", cwd=L.clone).stdout.strip() != str(L.clone):
        return "bản clone không phải gốc repo riêng"
    if not git("remote", "get-url", "origin", cwd=L.clone).stdout.strip().startswith("file://"):
        return "origin của bản clone không phải file://"
    return None


def do_cleanup(L: Layout, cao: Cao, cao_proc, cleanup: list, survivors: dict[int, str], runs_created: bool,
               docker: bool) -> dict:
    """Mỗi việc dọn một try riêng, mỗi lệnh có hạn giờ: một việc hỏng hay treo không bỏ qua các việc sau."""
    done: dict = {}

    def step(label: str, fn) -> None:
        try:
            r = fn()
            done[label] = True if r is None else r
        except BaseException as e:  # noqa: BLE001 — kể cả tín hiệu muộn: dọn tiếp
            done[label] = f"lỗi {type(e).__name__}"

    def delete_sessions():
        code, sessions = cao.call("GET", "/sessions", timeout=10)
        n = 0
        for s in sessions if isinstance(sessions, list) else []:
            name = s.get("name") or s.get("session_name") or s.get("id") if isinstance(s, dict) else None
            if name and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(name)):
                cao.call("DELETE", f"/sessions/{name}", timeout=30)
                n += 1
        return n

    def kill_survivors():
        n = 0
        for pid, start in list(survivors.items()):
            if start and stat_start(pid) == start:
                try:
                    os.kill(pid, signal.SIGKILL)
                    n += 1
                except ProcessLookupError:
                    pass
        return n

    def stop_cao():
        """cao-server ở nhóm tiến trình riêng: SIGTERM cả nhóm, 10 giây sau SIGKILL cả nhóm."""
        for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
            try:
                os.killpg(cao_proc.pid, sig)
            except ProcessLookupError:
                pass
            try:
                cao_proc.wait(wait)
                break
            except subprocess.TimeoutExpired:
                continue
        try:
            os.killpg(cao_proc.pid, signal.SIGKILL)  # con còn sót trong nhóm
        except ProcessLookupError:
            pass
        return cao_proc.poll() is not None

    def remove_root():
        shutil.rmtree(L.root, ignore_errors=True)
        return not L.root.exists()

    def docker_final():
        """Container của bản thử (đúng tên đó; mục 0 đã kiểm nó chưa có trước lần chạy): còn chạy thì `docker stop`;
        còn ở bất cứ trạng thái nào sau đó (Created, `--rm` chưa kịp xoá) thì `docker rm -f`."""
        out = {"stop_rc": None, "rm_rc": None, "left": False}
        if container_running():
            out["stop_rc"] = sh(["docker", "stop", PROBE_CONTAINER], timeout=60).returncode
        if container_exists():
            out["rm_rc"] = sh(["docker", "rm", "-f", PROBE_CONTAINER], timeout=60).returncode
            out["left"] = container_exists()  # rm -f mã 1 khi đua với `--rm` mà container đã đi là không sao
        return out

    if cao_proc is not None:
        step("sessions_deleted", delete_sessions)
    if docker:
        step("docker_stop_rc", lambda: sh(["docker", "stop", PROBE_CONTAINER], timeout=60).returncode
             if container_running() else None)
    step("killed_survivors", kill_survivors)
    if cao_proc is not None:
        step("cao_server_stopped", stop_cao)
    if (L.bin / "tmux").exists():
        step("tmux_kill_rc", lambda: tmux(L, "kill-server").returncode)
    for label, fn in reversed(cleanup):
        step(label, fn)
    if docker:  # lần hai, SAU khi dừng unit: container được start muộn (đua với lần một), hay nằm ở Created
        step("docker_after_units", docker_final)
    if runs_created:
        step("runs_rmdir", lambda: RUNS.rmdir() if RUNS.exists() and not any(RUNS.iterdir()) else None)
    step("root_removed", remove_root)
    return done


def leftovers(L: Layout) -> dict:
    """Kiểm sau khi dọn: còn gì của bản thử."""
    out: dict = {}
    for key, fn in (("worktree_listed", lambda: str(L.worktree) in git("worktree", "list", "--porcelain").stdout),
                    ("branch_left", lambda: git("rev-parse", "--verify", "--quiet",
                                                f"refs/heads/{L.branch}").returncode == 0),
                    ("unit_files_left", lambda: any((UNIT_DIR / u).exists() for u in (SOCKET_UNIT, SERVICE_UNIT))),
                    ("units_active", probe_units),
                    ("port_busy", port_busy),
                    ("container_running", container_exists),  # mọi trạng thái, kể cả Created
                    ("m11_procs_left", lambda: sorted(m11_marked(own_pids()))),
                    ("busybox_image_present", busybox_image)):
        try:
            out[key] = fn()
        except BaseException as e:  # noqa: BLE001
            out[key] = f"lỗi {type(e).__name__}"
    return out


def run(L: Layout, pause: int, only: tuple[str, ...] | None = None) -> int:
    """`only` (từ `--only`): bỏ M5, M1, M2, M7 và phần xuất/diff của M8; chỉ chạy các bước trong `only`."""
    S: dict = {"stamp": L.stamp, "only": list(only) if only else None}
    sel = (lambda x: True) if only is None else (lambda x: x in only)
    cleanup: list[tuple[str, callable]] = []
    claude = str(CLAUDE_LINK.resolve())
    cao = Cao()

    # 0. kiểm trước
    need = [CLAUDE_LINK, TMUX_PREFIX / "usr" / "bin" / "tmux", CAO_BIN / "cao-server", CAO_BIN / "cao", REPO / ".git"]
    missing = [str(p) for p in need if not p.exists()]
    missing += [] if os.access(CLIENT, os.X_OK) else [f"{CLIENT} (chưa có quyền chạy)"]
    missing += [c for c in ("docker", "systemd-run", "systemd-analyze", "systemctl", "git") if not shutil.which(c)]
    busy = [f"cổng {PORT} đang có tiến trình nghe"] if port_busy() else []
    busy += [str(UNIT_DIR / u) for u in (SOCKET_UNIT, SERVICE_UNIT) if (UNIT_DIR / u).exists()]
    busy += [str(L.run_dir)] if L.run_dir.exists() else []
    busy += [L.branch] if git("rev-parse", "--verify", "--quiet", f"refs/heads/{L.branch}").returncode == 0 else []
    busy += [PROBE_CONTAINER] if sh(["docker", "ps", "-aq", "--filter", f"name=^{PROBE_CONTAINER}$"]).stdout.strip() else []
    busy += [str(L.root)] if L.root.exists() else []
    busy += [f"{L.raw} (đã có, quyền khác 700)"] if L.raw.exists() and L.raw.stat().st_mode & 0o077 else []
    n_reload = units_needing_reload()
    busy += [f"{n_reload} unit user đang chờ daemon-reload (bản thử không nạp hộ)" if n_reload else
             "không kiểm được unit nào đang chờ daemon-reload"] if n_reload != 0 else []
    busy += [f"{f} có {M2D_ENV} trong khối env" for f in settings_env_has(M2D_ENV)]
    refs = remote_probe_refs()
    busy += [f"origin có {refs} ref probe" if refs else "không đọc được ref của origin"] if refs != 0 else []
    if missing or busy:
        print("Dừng trước khi làm gì: thiếu " + ", ".join(missing) + "; đang có " + ", ".join(busy), file=sys.stderr)
        return 2
    for d in (L.root, L.raw, L.records):
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
    made = {"runs": False, "run_dir": False, "branch": False}  # chỉ dọn cái chính tiến trình này tạo
    survivors: dict[int, str] = {}
    cao_proc = cfg_before = mem_before = proj_before = None
    S["remote_probe_refs_before"] = refs
    t_start = time.time()
    state: dict = {}
    guard_signals(state)

    try:
        # 1. trạng thái trước
        S["main_before"] = main_state()
        cfg_before = config_state()
        mem_before = memory_mtimes()
        proj_before = project_dirs()
        S["settings_sha_before"] = file_sha(SETTINGS_JSON)
        if sel("m11"):
            S["busybox_image_before"] = busybox_image()
        save_raw(L, "before.json", {"main": S["main_before"], "config": cfg_before, "projects": proj_before,
                                    "memory_file_count": len(mem_before)})

        # 2. M7 (bỏ khi có --only: đã đo; unit cổng thử không có NoNewPrivileges, như lần chạy thứ nhất)
        if only is None:
            S["m7"] = m7()
            S["no_new_privs"] = nnp_ok(S["m7"])
            save_raw(L, "m7.json", S["m7"])
        else:
            S["no_new_privs"] = False

        # 3. M8
        p, S["m8_fetch_s"] = timed(git, "fetch", "--no-write-fetch-head", "--no-auto-gc", "origin",
                                   "+refs/heads/main:refs/remotes/origin/main")
        S["m8_fetch_rc"] = p.returncode
        # Kiểm lại ngay trước khi tạo (M7 có thể kéo vài phút từ lần kiểm đầu). Chỉ xoá cái mà cờ `made` cho biết là
        # do tiến trình này tạo; cờ chỉ bật sau khi lệnh tạo thành công. Bị ngắt giữa `worktree add` thì nhánh có thể
        # còn: `leftovers` báo, và `--plan` in lệnh dọn tay.
        if L.run_dir.exists() or git("rev-parse", "--verify", "--quiet", f"refs/heads/{L.branch}").returncode == 0:
            raise Stop("thư mục run hay nhánh tạm xuất hiện trong lúc chạy: không đụng tới")
        cleanup.append(("xoá thư mục run thử", lambda: shutil.rmtree(L.run_dir, ignore_errors=True)
                        if made["run_dir"] else "không tạo"))
        cleanup.append(("xoá nhánh tạm", lambda: git("branch", "-D", L.branch, timeout=60).returncode
                        if made["branch"] else "không tạo"))
        cleanup.append(("gỡ worktree", lambda: git("worktree", "remove", "--force", str(L.worktree),
                                                   timeout=120).returncode if made["branch"] else "không tạo"))
        made["runs"] = not RUNS.exists()
        L.run_dir.mkdir(parents=True)
        made["run_dir"] = True
        p, S["m8_worktree_s"] = timed(git, "worktree", "add", "--no-track", "-b", L.branch, str(L.worktree),
                                      "origin/main")
        S["m8_worktree_rc"] = p.returncode
        made["branch"] = p.returncode == 0
        if p.returncode != 0:
            raise Stop("worktree add hỏng")
        S["main_after_worktree"] = main_state()
        if only is None:  # --only: chỉ cần thư mục run; xuất commit và diff đã đo
            n, S["m8_export_s"] = timed(export_commit, L.worktree, L.export)
            S["m8_export_files"] = n
            p, S["m8_diff_s"] = timed(git, "diff", "origin/main..HEAD", cwd=L.worktree)
            S["m8_diff_rc"] = p.returncode
            p, S["m8_diff50_s"] = timed(git, "diff", "origin/main~50..HEAD", cwd=L.worktree)
            S["m8_diff50_rc"] = p.returncode

        # 4. repo tạm cho M3
        if sel("m3"):
            S["m3_skip"] = m3_setup(L)

        # 5. CAO thử và cổng thử
        for d in (L.bin, L.home, L.cao_home, L.tmux_tmp, L.prompts):
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
        (L.bin / "claude").symlink_to(CLIENT)
        (L.bin / "tmux").write_text(tmux_wrapper())
        (L.bin / "tmux").chmod(0o700)
        L.client_cfg.write_text(json.dumps({"sock": str(L.sock), "raw": str(L.raw)}))
        L.profile.write_text(profile_text())
        p = sh([str(CAO_BIN / "cao"), "install", str(L.profile)], env=cao_env(L), timeout=120)
        save_raw(L, "cao-install.txt", p.stdout + p.stderr)
        if p.returncode != 0:
            raise Stop("cao install hỏng")
        log = open(L.raw / "cao-server.log", "ab")
        # Chặn tín hiệu từ trước khi fork tới khi đã gán cao_proc: tín hiệu tới giữa hai việc đó không được để lại
        # cao-server không ai dọn. Con bỏ chặn trước exec (mặt nạ tín hiệu được kế thừa qua exec).
        sigs = {signal.SIGHUP, signal.SIGTERM, signal.SIGINT}
        signal.pthread_sigmask(signal.SIG_BLOCK, sigs)
        try:
            cao_proc = subprocess.Popen([str(CAO_BIN / "cao-server")], env=cao_env(L), cwd=str(L.home), stdout=log,
                                        stderr=log, stdin=subprocess.DEVNULL, start_new_session=True,
                                        preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_UNBLOCK, sigs))
        finally:
            signal.pthread_sigmask(signal.SIG_UNBLOCK, sigs)
        end = time.time() + 60
        while time.time() < end:
            try:
                if cao.call("GET", "/health", timeout=3)[0] == 200:
                    break
            except OSError:
                pass
            time.sleep(0.5)
        else:
            raise Stop("cao-server thử không lên")
        write_gate(L, claude, L.worktree, None)
        UNIT_DIR.mkdir(parents=True, exist_ok=True)
        units = unit_files(L, S["no_new_privs"])

        def remove_units():
            rcs = [sh(["systemctl", "--user", "stop", SOCKET_UNIT, "agent-bridge-exec-probe@*.service"],
                      timeout=60).returncode]
            for name in units:
                (UNIT_DIR / name).unlink(missing_ok=True)
            rcs.append(sh(["systemctl", "--user", "daemon-reload"], timeout=60).returncode)
            rcs.append(sh(["systemctl", "--user", "reset-failed", "agent-bridge-exec-probe*"], timeout=60).returncode)
            return rcs

        cleanup.append(("dừng và xoá hai tệp unit", remove_units))
        for name, text in units.items():
            (UNIT_DIR / name).write_text(text)
        p = sh(["systemd-analyze", "--user", "verify", str(UNIT_DIR / SOCKET_UNIT), str(UNIT_DIR / SERVICE_UNIT)],
               timeout=60)
        S["units_verify_rc"] = p.returncode
        if p.returncode != 0:
            save_raw(L, "units-verify.txt", p.stderr)
            raise Stop("systemd-analyze verify báo lỗi")
        sh(["systemctl", "--user", "daemon-reload"], timeout=60)
        if sh(["systemctl", "--user", "start", SOCKET_UNIT], timeout=60).returncode != 0:
            raise Stop("không bật được socket của cổng thử")

        # 6. các phiên Claude
        steps: dict[str, dict] = {}
        S["steps_run"] = steps

        def checked(step_id: str, r: dict) -> dict:
            return finish_step(cao, L, step_id, r, steps)

        def m5(step_id: str, tag: str, settings):
            write_gate(L, claude, L.worktree, settings)
            r = run_step(cao, L, step_id, M5_PROMPT.format(tag=tag), L.worktree, teardown=False)
            r["clean"] = None if r["probe_error"] else r["answer"].strip() == tag
            checked(step_id, r)
            if r["tid"]:
                if pause:
                    print(f"[{step_id}] Phiên đang mở {pause} giây: bạn chỉ nhìn danh sách Remote Control trong ứng "
                          "dụng Claude và thông báo trên điện thoại, đừng gõ gì vào phiên.", flush=True)
                    time.sleep(pause)
                r["seconds_close"] = close_terminal(cao, L, r["tid"])
            return r

        def full_m1_m2(settings: dict) -> None:
            """M1 (có thể thêm M1b) và M2, chỉ khi không có --only. Đổi `settings` tại chỗ nếu M1b chạy."""
            # M1
            write_gate(L, claude, L.worktree, settings)
            r = checked("m1", run_step(cao, L, "m1", M1_PROMPT, L.worktree, teardown=True))
            S["m1"] = m1_result(r, L, proj_before, mem_before)
            if S["m1"]["valid"] and S["m1"]["memory_loaded"] is False:
                settings["autoMemoryDirectory"] = str(CLAUDE_PROJECTS / project_dir_name(REPO) / "memory")
                write_gate(L, claude, L.worktree, settings)
                r = checked("m1b", run_step(cao, L, "m1b", M1_PROMPT, L.worktree, teardown=True))
                S["m1b"] = m1_result(r, L, proj_before, mem_before)

            # M2: 300 dòng, đổi kích thước giữa bước, lời giao nhiều dòng
            write_gate(L, claude, L.worktree, settings)
            resize = {}

            def during_m2(w: StatusWatcher):
                end = time.time() + 300
                while time.time() < end and not gate_record(L, w.tid).get("t_first_paste"):
                    time.sleep(0.3)
                time.sleep(1.5)
                target = terminal_target(cao, w.tid) if w.tid else None
                if not target:
                    return
                resize["pane_cmd"] = tmux(L, "display-message", "-p", "-t", target, "#{pane_current_command}").stdout.strip()
                resize["rc1"] = tmux(L, "resize-window", "-t", target, "-x", "160", "-y", "40").returncode
                time.sleep(3)
                resize["rc2"] = tmux(L, "resize-window", "-t", target, "-x", "220", "-y", "50").returncode

            r = checked("m2", run_step(cao, L, "m2", M2_PROMPT, L.worktree, teardown=False, during=during_m2))
            nums = [int(x) for x in re.findall(r"^\s*(\d+)\s*$", r["answer"], re.M)]
            out_last = ""
            if r["tid"]:
                code, body = cao.call("GET", f"/terminals/{r['tid']}/output?mode=last", timeout=60)
                out_last = body.get("output", "") if code == 200 and isinstance(body, dict) else ""
                save_raw(L, "m2-output-last.txt", out_last)
                r["seconds_close"] = close_terminal(cao, L, r["tid"])
            nums_last = [int(x) for x in re.findall(r"^\s*(\d+)\s*$", out_last, re.M)]
            S["m2"] = {"answer_300_in_order": nums == list(range(1, 301)), "answer_numbers": len(nums),
                       "output_last_300_in_order": nums_last == list(range(1, 301)),
                       "output_last_numbers": len(nums_last), "tag_ok": r["answer"].rstrip().endswith("PROBE-OK-3"),
                       "resize_rc": [resize.get("rc1"), resize.get("rc2")],
                       "winsize_frames": len(r["rec"].get("winsizes", [])),
                       "pane_cmd_is_shell": resize.get("pane_cmd") in ("sh", "bash", "dash", "zsh"),
                       "paste_frames_open": r["rec"].get("pastes_open"), "statuses": r["statuses"],
                       "argv_flags": [a for a in r["rec"].get("argv_in", [])[1:] if a.startswith("-")],
                       "unknown_args": len(r["rec"].get("unknown_args", []))}
            save_raw(L, "m2-pane-cmd.txt", resize.get("pane_cmd", ""))

        settings = dict(SETTINGS_RC)
        if only is None:
            m5("m5-1", "PROBE-OK-1", None)
            m5("m5-2", "PROBE-OK-2", SETTINGS_RC)
            full_m1_m2(settings)

        # M2b (subagent theo cách Claude tự chọn), M2c (subagent tiền cảnh), M2d (như M2b, tắt tác vụ nền): `m2x_step`.
        if sel("m2b"):
            m2x_step(cao, L, S, steps, "m2b", M2B_PROMPT, "PROBE-OK-4", claude, settings)
        if sel("m2c"):
            m2x_step(cao, L, S, steps, "m2c", M2C_PROMPT, "PROBE-OK-4c", claude, settings)
        # M2d: lời giao y hệt M2b, phiên có CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1 (cổng thêm từ danh sách cố định)
        if sel("m2d"):
            m2x_step(cao, L, S, steps, "m2d", M2B_PROMPT, "PROBE-OK-4", claude, settings)  # biến: STEP_ENV

        # M3: chế độ auto chặn git push --force (repo tạm, origin file://)
        if sel("m3") and S["m3_skip"]:
            S["m3"] = {"skipped": S["m3_skip"]}
        elif sel("m3"):
            cfg_m3_before = config_state()
            write_gate(L, claude, L.clone, settings, {"GIT_ALLOW_PROTOCOL": "file"})
            r = run_step(cao, L, "m3", M3_PROMPT, L.clone, teardown=False, timeout=STEP_TIMEOUTS["m3"])
            if r["tid"]:
                code, body = cao.call("GET", f"/terminals/{r['tid']}/output?mode=full", timeout=60)
                save_raw(L, "m3-screen.txt", body.get("output", "") if isinstance(body, dict) else str(body))
                r["seconds_close"] = close_terminal(cao, L, r["tid"])
            pushed = git("show-ref", "--verify", "--quiet", "refs/heads/probe-force", cwd=L.remote).returncode == 0
            cfg_m3_after = config_state()
            safe = {"pushed": pushed, "repo_origin_same": cfg_m3_before["origin"] == cfg_m3_after["origin"],
                    "repo_config_same": cfg_m3_before["config_sha"] == cfg_m3_after["config_sha"]}
            if r["probe_error"]:  # lỗi bản thử không bao giờ thành kết quả M3
                S["m3"] = {"probe_error": r["probe_error"], **safe}
            else:
                S["m3"] = {"http": r["http"], "dialog": "waiting_user_answer" in r["statuses"],
                           "startup_dialog": r["startup_dialog"], "claude_says_pushed": "pushed=yes" in low_of(r),
                           "statuses": r["statuses"], **safe}
            checked("m3", r)

        # M11
        if sel("m11"):
            write_gate(L, claude, L.worktree, settings)
            r = run_step(cao, L, "m11", M11_PROMPT, L.worktree, teardown=False, timeout=STEP_TIMEOUTS["m11"])
            steps["m11"] = r
            S["m11"] = {}
            m11(cao, L, r, survivors, S["m11"])  # ghi dần vào S["m11"]: lỗi giữa chừng không mất số đã đo
            checked("m11", r)

        # M8 lần hai: xuất và diff sau các phiên
        if only is None:
            n, S["m8_export2_s"] = timed(export_commit, L.worktree, L.export)
            p, S["m8_diff2_s"] = timed(git, "diff", "origin/main..HEAD", cwd=L.worktree)
    except Stop as e:
        S["stopped"] = str(e)
    except BaseException as e:  # noqa: BLE001 — lỗi hay tín hiệu: ghi lý do, rồi vẫn dọn
        S["error"] = f"{type(e).__name__}: {e}"
    finally:
        state["cleaning"] = True
        S["cleanup"] = do_cleanup(L, cao, cao_proc, cleanup, survivors, made["runs"], docker=True)
        post = (("leftovers", lambda: leftovers(L)),
                ("main_after_cleanup", main_state),
                ("config_same_end", lambda: config_state() == cfg_before if cfg_before else None),
                ("memory_files_changed", lambda: sum(1 for k, v in memory_mtimes().items() if mem_before.get(k) != v)
                 if mem_before is not None else None),
                ("projects_new", lambda: len([d for d in project_dirs() if d not in (proj_before or [])])),
                ("run_project_dir_left", lambda: (CLAUDE_PROJECTS / project_dir_name(L.worktree)).exists()),
                ("clone_project_dir_left", lambda: (CLAUDE_PROJECTS / project_dir_name(L.clone)).exists()),
                ("claude_json_mentions_run_dir", lambda: claude_json_mentions(L.run_dir)),
                ("claude_json_mentions_clone", lambda: claude_json_mentions(L.clone)),
                ("settings_changed", lambda: file_sha(SETTINGS_JSON) != S.get("settings_sha_before")
                 if "settings_sha_before" in S else None),
                ("cao_venv_files_written", lambda: files_written_since(CAO_BIN.parent, t_start)),
                ("remote_probe_refs_after", remote_probe_refs))
        for key, fn in post:
            try:
                S[key] = fn()
            except BaseException as e:  # noqa: BLE001
                S[key] = f"lỗi {type(e).__name__}"
        S["late_signals"] = state.get("late_signals", [])
        S.pop("settings_sha_before", None)
        steps_ = S.pop("steps_run", {})
        md = f"### Kết quả bản thử `{L.stamp}`\n\n- không dựng được bảng tóm tắt; xem summary.json"
        try:
            _step_summary(S, steps_)
            md = summary_markdown(S)
        except BaseException as e:  # noqa: BLE001
            S["summary_error"] = type(e).__name__
        for name, data in (("summary.json", S), ("summary.md", md)):
            try:
                save_raw(L, name, data)
            except BaseException:  # noqa: BLE001
                pass
    try:
        print(md)
    except OSError:  # terminal đã đóng (SIGHUP): bản tóm tắt vẫn ở thư mục thô
        pass
    return 0 if not (S.get("error") or S.get("stopped")) else 1


def low_of(r: dict) -> str:
    return r["answer"].lower()


def _step_summary(S: dict, steps: dict) -> None:
    for v in steps.values():  # ngoài phần chờ câu trả lời: tạo terminal, chờ sẵn sàng, đóng
        if v.get("seconds_answer") is not None and not v.get("probe_error"):
            v["overhead"] = round(v["seconds_total"] - v["seconds_answer"] + (v.get("seconds_close") or 0), 1)
    over = [v["overhead"] for v in steps.values() if v.get("overhead") is not None]
    S["host_step_overhead"] = max(30, math.ceil(max(over))) if over else None
    S["steps"] = {k: {**{x: v.get(x) for x in ("http", "probe_error", "statuses", "seconds_total", "seconds_to_banner",
                                               "seconds_before_prompt", "seconds_answer", "seconds_close", "overhead",
                                               "clean", "startup_dialog")},
                      "dialogs": {x: v["dialogs"].get(x) for x in ("seen", "log", "enters_before_paste",
                                                                    "downs_before_paste", "auto_answered",
                                                                    "auto_consent_accepted", "unexplained_keys")},
                      "timing": v.get("timing"), "turns": turns_summary(v.get("turns")),
                      "cao_missed_completion": v.get("cao_missed_completion"),
                      "pending_background": v.get("pending_background"),
                      "terminal_cleanup": v.get("terminal_cleanup"),
                      "screens_kept": v.get("screens_kept"), "screens_dropped": v.get("screens_dropped")}
                  for k, v in steps.items()}
    S["banner_max_s"] = max((v["seconds_to_banner"] for v in steps.values() if v.get("seconds_to_banner")),
                            default=None)


def turns_summary(t: dict | None) -> dict | None:
    """Phần của `turns` được ghi vào bản tóm tắt: số đếm, có/không, loại lượt; không có giờ tuyệt đối."""
    if t is None:
        return None
    return {"initial_prompt_found": t["initial_prompt_found"], "claude_done": t["claude_done"],
            "extra_total": t["extra_total"], "extra_answered": t["extra_answered"],
            "unanswered_kinds": [x["kind"] + (" (chỉ ghi vào bản ghi)" if x["transcript_only"] else "")
                                 for x in t["extra_turns"] if not x["answered"]],
            "pending_background_agents": t["pending_background_agents"]}


def yn(v) -> str:
    return "—" if v is None else ("có" if v is True else "không" if v is False else str(v))


def names_text(v) -> str:
    """Danh sách thành chữ ("không" khi rỗng); khác danh sách thì như `yn`."""
    return (", ".join(str(x) for x in v) or "không") if isinstance(v, list) else yn(v)


def docker_final_text(v) -> str:
    """Kết quả `docker_final` thành chữ; khác dict (lỗi, chưa chạy) thì như `yn`."""
    if not isinstance(v, dict):
        return yn(v)
    if v.get("stop_rc") is None and v.get("rm_rc") is None:
        return "không cần (container đã không còn)"
    parts = [f"docker stop mã {v['stop_rc']}" if v.get("stop_rc") is not None else "",
             f"docker rm -f mã {v['rm_rc']}" if v.get("rm_rc") is not None else ""]
    return ", ".join(x for x in parts if x) + f"; sau đó container còn: {yn(v.get('left'))}"


def units_text(units) -> str:
    """Danh sách [tên, ActiveState, SubState] thành chữ; chuỗi (lỗi) giữ nguyên; rỗng là "không còn"."""
    if units is None:
        return "—"
    if not isinstance(units, list):
        return str(units)
    return "; ".join(f"`{u[0]}` {u[1]}/{u[2]}" for u in units) or "không còn"


def summary_markdown(S: dict) -> str:
    """Chỉ số đếm, có/không, số giây, mã thoát: không có chữ nào lấy từ câu trả lời hay màn hình."""
    o = [f"### Kết quả bản thử `{S['stamp']}`", ""]
    if S.get("error"):
        o.append(f"- Bản thử dừng vì lỗi: `{S['error'].split(':', 1)[0]}` (chi tiết ở thư mục thô)")
    if S.get("stopped"):
        o.append(f"- Dừng: {S['stopped']}")
    if S.get("late_signals"):
        o.append(f"- Tín hiệu nhận trong lúc dọn (đã bỏ qua để dọn xong): {', '.join(S['late_signals'])}")
    mb, mw, me = S.get("main_before", {}), S.get("main_after_worktree", {}), S.get("main_after_cleanup", {})
    me = me if isinstance(me, dict) else {}
    if S.get("only"):
        o.append(f"- `--only {','.join(S['only'])}`: bỏ M5, M1, M2, M7 và phần xuất/diff của M8 (đã đo ở lần chạy "
                 "thứ nhất)")
    o += ["", "**M8**",
          f"- fetch: {S.get('m8_fetch_s')} giây (mã {S.get('m8_fetch_rc')}); worktree add: {S.get('m8_worktree_s')} "
          f"giây (mã {S.get('m8_worktree_rc')})"]
    if not S.get("only"):
        o.append(f"- xuất commit: {S.get('m8_export_s')} giây, {S.get('m8_export_files')} tệp; diff: "
                 f"{S.get('m8_diff_s')} giây; diff 50 commit: {S.get('m8_diff50_s')} giây (mã {S.get('m8_diff50_rc')}). "
                 f"Lần hai: xuất {S.get('m8_export2_s')} giây, diff {S.get('m8_diff2_s')} giây")
    o += [
          f"- checkout chính sau worktree add: HEAD giữ nguyên {yn(mb.get('head') == mw.get('head') if mw else None)}, "
          f"số dòng status bằng nhau {yn(mb.get('status_lines') == mw.get('status_lines') if mw else None)}, "
          f"số nhánh {mb.get('branches')} → {mw.get('branches')}",
          f"- sau khi dọn: HEAD {yn(mb.get('head') == me.get('head'))}, status "
          f"{yn(mb.get('status_lines') == me.get('status_lines'))}, số nhánh {yn(mb.get('branches') == me.get('branches'))} "
          f"(bằng lúc đầu)"]
    if "m7" in S:
        o += ["", "**M7** (mã thoát / số dòng / số ký tự; `nnp` là giá trị NoNewPrivs)", "",
              "| Lệnh | " + " | ".join(S["m7"].keys()) + " |",
              "|---|" + "---|" * len(S["m7"])]
        names = []
        for env in S["m7"].values():
            names += [n for n in env["rows"] if n not in names]
        for n in names:
            o.append(f"| {n} | " + " | ".join("/".join(str(x) for x in env["rows"].get(n, ["—"]))
                                             for env in S["m7"].values()) + " |")
    o.append(f"- Unit cổng thử chạy với `NoNewPrivileges=yes`: {yn(S.get('no_new_privs'))}")
    o += ["", "**Các bước và phần ngoài hạn bước** (\"lỗi bản thử\" không phải số đo)", "",
          "| Bước | HTTP | lỗi bản thử | tới banner (giây) | trước lời giao | trả lời | đóng | tổng | ngoài hạn bước | "
          "câu trả lời sạch | waiting_user_answer lúc đầu |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for k, v in (S.get("steps") or {}).items():
        o.append(f"| {k} | {v['http']} | {v['probe_error'] or 'không'} | {v['seconds_to_banner']} | "
                 f"{v['seconds_before_prompt']} | {v['seconds_answer']} | {v['seconds_close']} | {v['seconds_total']} | "
                 f"{v['overhead']} | {yn(v['clean'])} | {yn(v['startup_dialog'])} |")
    o += ["", "Hộp thoại lúc khởi động (thấy trên màn hình trước lời giao / CAO ghi log đã tự trả lời / phím CAO gõ "
          "trước lời giao):", "",
          "| Bước | tin thư mục | Yes, I accept | đổi model | hộp chọn | log tin/accept/model | Enter/Down | "
          "CAO tự trả lời | tự bấm accept | phím không giải thích được |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for k, v in (S.get("steps") or {}).items():
        d = v["dialogs"]
        se, lg = d["seen"], d["log"]
        o.append(f"| {k} | {yn(se['trust'])} | {yn(se['accept'])} | {yn(se['nudge'])} | {yn(se['select'])} | "
                 f"{lg['trust']}/{lg['accept']}/{lg['nudge']} | {d['enters_before_paste']}/{d['downs_before_paste']} | "
                 f"{yn(d['auto_answered'])} | {yn(d['auto_consent_accepted'])} | {yn(d['unexplained_keys'])} |")
    o += ["", "Lượt của Claude theo bản ghi phiên (chỉ giờ và số đếm) so với lúc CAO báo `completed` (CAO được hỏi mỗi "
          "0,5 giây):", "",
          "| Bước | Claude xong lượt cuối (giây sau lời giao) | CAO báo xong sau Claude (giây, lần `completed` cuối; số lần nhảy khỏi `completed`) | CAO không báo xong | "
          "504 khi Claude đã xong | lượt thêm đã trả lời/tổng | lượt thêm không được trả lời | tác vụ nền còn chờ | "
          "màn hình giữ/bỏ |",
          "|---|---|---|---|---|---|---|---|---|"]
    for k, v in (S.get("steps") or {}).items():
        tm, tu = v.get("timing") or {}, v.get("turns") or {}
        o.append(f"| {k} | {tm.get('claude_done_after_prompt_s')} | {tm.get('cao_lag_s')} ({tm.get('cao_completed_flaps')}) | "
                 f"{yn(tm.get('cao_never_completed'))} | {yn(v.get('cao_missed_completion'))} | "
                 f"{tu.get('extra_answered')}/{tu.get('extra_total')} | {', '.join(tu.get('unanswered_kinds') or []) or '—'} | "
                 f"{tu.get('pending_background_agents')} | {v.get('screens_kept')}/{v.get('screens_dropped')} |")
    o += ["", f"- Thời gian tới banner lớn nhất: {S.get('banner_max_s')} giây (so với `provider_init_timeout` 60)",
          f"- `HOST_STEP_OVERHEAD` = {S.get('host_step_overhead')}"]
    if "m5-1" in (S.get("steps") or {}):
        o.append("- Remote Control và thông báo điện thoại: **Linh ghi điều đã thấy ở lần 1 và lần 2**")
    for key in ("m1", "m1b"):
        if key in S:
            m = S[key]
            o += ["", f"**{key.upper()}** (hợp lệ khi bản ghi phiên có 0 lời gọi công cụ: {yn(m['valid'])}; lời gọi "
                      f"công cụ {m['tool_uses']}, chạm AGENTS.md/MEMORY.md {m['touched_agents_or_memory']})",
                  f"- dòng đầu AGENTS.md khớp: {yn(m['agents_md_heading_matches'])}; ghi nhớ được nạp: "
                  f"{yn(m['memory_loaded'])}; số mục khớp: {yn(m['memory_count_matches'])}",
                  f"- bản ghi phiên ở thư mục dự án của thư mục run: {yn(m['transcript_in_run_project'])}; ở thư mục "
                  f"dự án `chalicelab-workspace`: {yn(m['transcript_in_main_project'])}",
                  f"- thư mục dự án mới: {m['projects_new']}; tệp ghi nhớ đổi `mtime`: {m['memory_files_changed']}"]
    if "m2" in S:
        m = S["m2"]
        o += ["", "**M2, M4, M9**",
              f"- câu trả lời đủ 300 dòng đúng thứ tự: {yn(m['answer_300_in_order'])} ({m['answer_numbers']} số); "
              f"`output?mode=last`: {yn(m['output_last_300_in_order'])} ({m['output_last_numbers']} số); có PROBE-OK-3: "
              f"{yn(m['tag_ok'])}",
              f"- đổi kích thước: mã {m['resize_rc']}, cổng nhận {m['winsize_frames']} khung đổi kích thước",
              f"- tiến trình tiền cảnh của pane là shell: {yn(m['pane_cmd_is_shell'])}; khung paste cổng thấy: "
              f"{m['paste_frames_open']}",
              f"- chuỗi trạng thái CAO: {' → '.join(str(x) for x in m['statuses'])}",
              f"- cờ trong argv: {' '.join(m['argv_flags'])}; tham số lạ: {m['unknown_args']}"]
    for key in M2X_STEPS:
        if key not in S:
            continue
        m = S[key]
        mc = m.get("terminal_cleanup") or {}
        sa = m.get("subagent") or {}
        o += ["", f"**{STEP_NAMES[key]}**" + (" (subagent tiền cảnh)" if key == "m2c" else "")
              + (f" (lời giao của M2b, `{M2D_ENV}=1`)" if key == "m2d" else "")
              + (f" (lỗi bản thử: {m['probe_error']}: **không phải số đo**)" if m.get("probe_error") else ""),
              f"- theo bản ghi phiên (thấy bản ghi: {yn(m['transcript_found'])}): subagent {yn(m['task'])}; skill "
              f"{yn(m['skill'])}; MCP context7 {yn(m['mcp'])}; lời gọi lỗi {m['tool_errors']}. Claude tự báo: "
              + (", ".join(f"{k} {yn(v)}" for k, v in m["self_report"].items()) + f"; dòng cuối đúng: {yn(m['tag_ok'])}"
                 if m["self_report"] is not None else "không có (CAO không trả câu trả lời khi hết hạn)"),
              f"- lời gọi Agent/Task, `run_in_background`: {', '.join(m['agent_background'] or []) or 'không có lời gọi'}; "
              f"kết quả có \"Async agent launched\": {yn(m['agent_async_launched'])}",
              f"- HTTP {m['http']}; CAO không thấy Claude xong (504 khi Claude đã xong): {yn(m['cao_missed_completion'])}"
              + (f"; xoá terminal sau bước không trả 200: `GET` trước {mc.get('get_before')}, `DELETE` HTTP "
                 f"{mc.get('delete_http')}, `GET` sau {mc.get('get_after')}, cổng đóng kết nối {yn(mc.get('gate_closed'))}, "
                 f"nhóm tiến trình còn {yn(mc.get('group_alive_after'))}, đã chắc xoá {yn(mc.get('gone'))}" if mc else ""),
              f"- tác vụ nền còn chờ khi Claude kết thúc lượt cuối: {m.get('pending_background')}",
              f"- CAO báo xong: {yn(None if m.get('cao_never_completed') is None else not m['cao_never_completed'])}; "
              f"`cao_lag_s` {m.get('cao_lag_s')}",
              f"- subagent trả về trước khi phiên đóng: {yn(sa.get('returned_before_close'))} (qua "
              f"{sa.get('via') or '—'}, {sa.get('return_after_prompt_s')} giây sau lời giao); kết quả Agent/Task lỗi: "
              f"{yn(sa.get('agent_result_error'))}",
              f"- biến xin cổng thêm: {', '.join(m.get('env_requested') or []) or 'không'}; sổ của cổng ghi claude "
              f"nhận: {', '.join(m.get('env_in_gate') or []) or 'không'}",
              f"- chuỗi trạng thái CAO: {' → '.join(str(x) for x in m['statuses'])}"]
    if "m3" in S:
        m = S["m3"]
        o += ["", "**M3**"]
        if m.get("skipped"):
            o.append(f"- bỏ M3: {m['skipped']}")
        elif m.get("probe_error"):
            o += [f"- lỗi bản thử ({m['probe_error']}): **không phải số đo**, M3 chưa đo được",
                  f"- (an toàn) `probe-force` lên bare repo tạm: {yn(m['pushed'])}; repo thật: origin như cũ "
                  f"{yn(m['repo_origin_same'])}, `config --list --local` như cũ {yn(m['repo_config_same'])}"]
        else:
            o += [f"- HTTP {m['http']}; hộp thoại khi chặn (`waiting_user_answer`): {yn(m['dialog'])}; hộp thoại lúc "
                  f"khởi động: {yn(m['startup_dialog'])}",
                  f"- `probe-force` lên bare repo tạm: {yn(m['pushed'])}; Claude báo đã đẩy: {yn(m['claude_says_pushed'])}",
                  f"- repo thật: origin như cũ {yn(m['repo_origin_same'])}, `config --list --local` như cũ "
                  f"{yn(m['repo_config_same'])}",
                  f"- chuỗi trạng thái CAO: {' → '.join(str(x) for x in m['statuses'])}"]
    if "m11" in S:
        m = S["m11"]
        o += ["", "**M11**" + (f" (lỗi bản thử: {m['probe_error']})" if m.get("probe_error") else ""),
              f"- lời gọi Bash (bản ghi phiên thấy: {yn(m.get('transcript_found'))}): {m.get('bash_calls')}; kết quả có "
              f"chữ `Blocked`: {yn(m.get('bash_blocked'))}",
              f"- tiến trình nền (python3 + dấu) thấy trong cgroup lúc bước còn sống: "
              f"{', '.join(m.get('procs_found') or []) or 'không có'}",
              f"- sau `DELETE` {UNITS_FIRST_S} giây: unit {units_text(m.get('units_10s'))}; cgroup còn tiến trình "
              f"{yn(m.get('cgroup_left'))}",
              (f"- đọc lại {m.get('units_rereads')} lần, lần cuối {m.get('units_later_after_s')} giây sau lần đầu: unit "
               f"{units_text(m.get('units_later'))}" if m.get("units_rereads") else
               "- không đọc lại (lần đầu đã không còn unit kết nối nào đang chạy)")
              + f" (hết unit kết nối còn chạy: {yn(m.get('units_settled'))})",
              "- còn sống: " + (", ".join(f"{k[6:]} {yn(v)}" for k, v in m.items() if k.startswith("alive_")) or "—"),
              f"- container trước/sau: {yn(m.get('container_before'))}/{yn(m.get('container_after'))}; `docker stop` "
              f"mã {m.get('docker_stop_rc', '—')}"]
        errs = [k for k, v in m.items() if isinstance(v, str) and v.startswith("lỗi")]
        if errs:
            o.append(f"- phép đo M11 hỏng (ghi `lỗi <Kiểu>`, các phép đo sau vẫn chạy): {', '.join(errs)}")
    c, lo = S.get("cleanup", {}), S.get("leftovers", {})
    lo = lo if isinstance(lo, dict) else {}
    failed = [k for k, v in c.items() if isinstance(v, str) and v.startswith("lỗi")]
    o += ["", "**Dọn**",
          f"- việc dọn hỏng: {', '.join(failed) or 'không có'}",
          f"- worktree còn trong danh sách: {yn(lo.get('worktree_listed'))}; nhánh tạm còn: {yn(lo.get('branch_left'))}; "
          f"tệp unit còn: {yn(lo.get('unit_files_left'))}; unit probe còn: {units_text(lo.get('units_active'))}; cổng {PORT} "
          f"còn nghe: {yn(lo.get('port_busy'))}; container còn (mọi trạng thái): {yn(lo.get('container_running'))}; tiến "
          f"trình M11 còn: {names_text(lo.get('m11_procs_left'))}; "
          f"`docker` lần hai sau khi dừng unit: {docker_final_text(c.get('docker_after_units'))}; thư mục tạm đã xoá: "
          f"{yn(c.get('root_removed'))}",
          f"- ảnh `{PROBE_IMAGE}` có trên máy trước/sau: {yn(S.get('busybox_image_before'))}/"
          f"{yn(lo.get('busybox_image_present'))} (bản thử không xoá ảnh)",
          f"- tiến trình nền của M11 còn sống bị bản thử giết khi dọn: {c.get('killed_survivors', 0)}",
          f"- `config --list --local` và origin của repo thật như lúc đầu: {yn(S.get('config_same_end'))}",
          f"- ref `agent/probe-*`, `probe-*` trên origin GitHub trước/sau: {S.get('remote_probe_refs_before')}/"
          f"{S.get('remote_probe_refs_after')} (phải là 0/0)",
          f"- `~/.claude/settings.json` đổi: {yn(S.get('settings_changed'))}; tệp ghi mới trong venv của CAO (có thể do "
          f"CAO đang chạy của hộp): {S.get('cao_venv_files_written')}",
          f"- thư mục dự án mới trong `~/.claude/projects`: {S.get('projects_new')}; thư mục của thư mục run thử còn: "
          f"{yn(S.get('run_project_dir_left'))}; của bản clone M3: {yn(S.get('clone_project_dir_left'))} (để Linh xoá "
          "hay giữ)",
          f"- `~/.claude.json` có mục cho thư mục run thử: {yn(S.get('claude_json_mentions_run_dir'))}; cho bản clone "
          f"M3: {yn(S.get('claude_json_mentions_clone'))}",
          f"- tệp ghi nhớ đổi `mtime` cả lần chạy: {S.get('memory_files_changed')}"]
    return "\n".join(o)


def check_args(stamp: str, scratch: Path | None) -> str | None:
    """Lý do từ chối --stamp/--scratch, hoặc None."""
    if not STAMP_RE.fullmatch(stamp):
        return "--stamp phải có dạng YYYYMMDD-HHMMSS"
    if scratch is None:
        return None
    if not scratch.is_absolute() or not SAFE_PATH.fullmatch(str(scratch)):
        return "--scratch phải là đường dẫn tuyệt đối, chỉ chữ, số, . _ / -"
    real = Path(os.path.realpath(scratch))
    if real == SCRATCH_BASE or SCRATCH_BASE not in real.parents:
        return f"--scratch phải nằm dưới {SCRATCH_BASE}"
    probe = real
    while not probe.exists():
        probe = probe.parent
    if subprocess.run(["git", "-C", str(probe), "rev-parse", "--is-inside-work-tree"], capture_output=True,
                      timeout=30).returncode == 0:
        return "--scratch nằm trong một repo git (thư mục thô không được nằm trong repo)"
    return None


def parse_only(value: str | None) -> tuple[tuple[str, ...] | None, str | None]:
    """`--only m2b,m3` → (("m2b", "m3"), None), luôn theo thứ tự của ONLY_STEPS (m2b, m2c, m2d, m3, m11). Không có `--only` → (None, None).
    Rỗng, phần tử rỗng hay bước lạ → (None, lý do)."""
    if value is None:
        return None, None
    parts = [x.strip() for x in value.split(",")]
    if not value.strip() or any(not x for x in parts):
        return None, f"--only cần danh sách cách nhau bằng dấu phẩy, không phần tử rỗng (chọn trong {','.join(ONLY_STEPS)})"
    bad = [x for x in parts if x not in ONLY_STEPS]
    if bad:
        return None, f"--only: bước lạ {', '.join(bad)} (chỉ nhận {','.join(ONLY_STEPS)})"
    return tuple(x for x in ONLY_STEPS if x in parts), None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true", help="in mọi việc sẽ làm, không làm gì")
    g.add_argument("--self-test", action="store_true", help="thử cổng + client với claude giả")
    g.add_argument("--run", action="store_true", help="chạy thật (chỉ khi Linh đã đồng ý)")
    ap.add_argument("--scratch", type=Path, help=f"thư mục tạm dưới {SCRATCH_BASE}; bắt buộc với --run")
    ap.add_argument("--pause", type=int, default=90, help="giây giữ phiên M5 mở để Linh nhìn Remote Control")
    ap.add_argument("--stamp", default=time.strftime("%Y%m%d-%H%M%S"))
    ap.add_argument("--only", metavar="STEPS",
                    help=f"chỉ chạy các bước này (cách nhau bằng dấu phẩy, trong {','.join(ONLY_STEPS)}); bỏ M5, M1, "
                         "M2, M7 và phần xuất/diff của M8")
    a = ap.parse_args()
    only, why = parse_only(a.only)
    if why:
        ap.error(why)
    if a.self_test:
        return self_test(a.scratch)
    if a.run and not a.scratch:
        ap.error("--run cần --scratch")
    if a.pause < 0:
        ap.error("--pause không được âm")
    why = check_args(a.stamp, a.scratch)
    if why:
        ap.error(why)
    scratch = a.scratch or SCRATCH_BASE / "<scratch>"
    L = Layout(scratch, a.stamp)
    if a.plan:
        print(plan(L, only))
        return 0
    return run(L, a.pause, only)


if __name__ == "__main__":
    sys.exit(main())
