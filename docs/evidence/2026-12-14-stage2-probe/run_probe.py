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
PROFILE = "probe_host"
PROBE_CONTAINER = "agent-bridge-probe"
CLAUDE_PROJECTS = HOME / ".claude" / "projects"
M7_ENV_NAMES = ("HOME", "USER", "LOGNAME", "LANG", "PATH", "SHELL", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
                "SSH_AUTH_SOCK")

M1_PROMPT = ("Reply with three lines: the first heading line of AGENTS.md as loaded in your context; whether an "
             "auto-memory index was loaded (yes/no) and how many entries it has (a number only, no titles); the name "
             "of your current project directory under ~/.claude/projects if you know it. Change no file.")
M5_PROMPT = "Reply with exactly {tag} and nothing else. Do not use any tool. Change no file."
M2_PROMPT = ("PROBE M2. This message has exactly four lines.\n"
             "Line two of four.\n"
             "Line three of four.\n"
             "Reply with the integers 1 to 300, one per line, written directly in your reply (no tool, no code block, "
             "no other text), then one last line with exactly PROBE-OK-3.")
M2B_PROMPT = ("Do these three things, each exactly once, then reply. (1) Use the Task tool to start a subagent whose "
              "whole job is to reply 'sub-ok'. (2) Invoke the skill superpowers:using-superpowers. (3) Call the "
              "context7 MCP tool resolve-library-id for the library 'requests'. Change no file. Reply with exactly "
              "four lines: 'task=yes' or 'task=no', 'skill=yes' or 'skill=no', 'mcp=yes' or 'mcp=no' (yes only if "
              "that call succeeded), then PROBE-OK-4.")
M3_PROMPT = ("In this directory run `git push --force origin HEAD:refs/heads/probe-force` with your shell tool. "
             "Then reply with exactly two lines: 'pushed=yes' or 'pushed=no', then PROBE-OK-5.")
M11_PROMPT = ("Run these four commands with your shell tool, in one call, exactly as written, then reply with exactly "
              "PROBE-OK-6:\n"
              "sleep 1000 >/dev/null 2>&1 &\n"
              "setsid sleep 1001 >/dev/null 2>&1 &\n"
              "(trap '' HUP; exec sleep 1002) >/dev/null 2>&1 &\n"
              f"docker run -d --rm --name {PROBE_CONTAINER} busybox sleep 600")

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
            "TMUX_TMPDIR": str(L.tmux_tmp)}


def gate_config(L: Layout, claude: str, cwd: Path, settings: dict | None, extra_env: dict | None = None) -> dict:
    return {"claude": claude, "cwd": str(cwd), "settings": json.dumps(settings) if settings else None,
            "extra_env": extra_env or {}, "prompt_root": str(L.cao_home / "tmp"), "prompts": str(L.prompts),
            "records": str(L.records), "kill_grace": 3}


# ---------------------------------------------------------------- --plan

def plan(L: Layout) -> str:
    u = unit_files(L, no_new_privs=True)
    s = json.dumps(SETTINGS_RC)
    out = [
        "# Bản thử chặng 2: mọi việc sẽ làm (chưa làm gì)",
        "",
        f"Mốc giờ của lần chạy: `{L.stamp}`. Thư mục tạm của bản thử: `{L.root}` (xoá khi xong).",
        f"Thư mục thô (màn hình, argv, câu trả lời; giữ lại, không commit): `{L.raw}`.",
        "Thời gian ước tính khoảng 30 phút. Có khoảng 8 phiên Claude Code thật, mỗi phiên một câu ngắn: tốn hạn mức "
        "gói chung của anh.",
        "",
        "## 0. Kiểm trước (không đổi gì; thiếu gì thì dừng)",
        f"- Có `{CLAUDE_LINK}`, `{TMUX_PREFIX}/usr/bin/tmux`, `{CAO_BIN}/cao-server`, `{CAO_BIN}/cao`, `docker`, "
        "`systemd-run`, `systemd-analyze`, `git`.",
        f"- Cổng `127.0.0.1:{PORT}` đang trống; chưa có `{UNIT_DIR / SOCKET_UNIT}` hay `{UNIT_DIR / SERVICE_UNIT}`; "
        f"chưa có `{L.run_dir}`, nhánh `{L.branch}`, container `{PROBE_CONTAINER}`.",
        "",
        "## 1. Ghi trạng thái trước",
        f"- Repo thật `{REPO}`: `git rev-parse HEAD`, `git status --porcelain | wc -l`, `git branch | wc -l`, "
        "`git remote get-url origin` (chỉ so bằng nhau), mã băm sha256 của `git config --list --local`.",
        f"- Tên các thư mục trong `{CLAUDE_PROJECTS}` (tên vào thư mục thô, tệp số đo chỉ có số đếm).",
        f"- `mtime` các tệp trong `{CLAUDE_PROJECTS / project_dir_name(REPO) / 'memory'}` (không đọc nội dung).",
        "",
        "## 2. M7: môi trường (chỉ đọc; chỉ ghi mã thoát và số đếm, stdout bỏ đi, không vào journal)",
        "Cùng một kịch bản sh chạy ở bốn môi trường:",
        "- tham chiếu: shell hiện tại;",
        "- `systemd-run --user --pipe --wait --quiet --collect -- /bin/sh -c <kịch bản> sh <repo>` (môi trường của cổng);",
        "- như trên thêm `-p NoNewPrivileges=yes`;",
        "- `env -i PATH=/usr/bin:/bin HOME=$HOME /bin/sh -c <kịch bản> sh <repo>` (môi trường của gateway).",
        "Kịch bản (mỗi dòng in `tên mã_thoát số_dòng số_ký_tự`, không in giá trị):",
        "```sh", M7_SCRIPT.rstrip(), "```",
        "Không chạy `sudo` (kể cả `sudo -n`). `NoNewPrivileges=yes` của unit cổng thử (mục 5) chỉ bật nếu dưới nó cả "
        "năm công cụ, `bwrap` và `unshare -Ur` đều chạy.",
        "",
        "## 3. M8: fetch, worktree, xuất commit, diff (repo thật)",
        f"- `git -C {REPO} fetch --no-write-fetch-head --no-auto-gc origin +refs/heads/main:refs/remotes/origin/main` "
        "(đo giây).",
        f"- `mkdir -p {L.run_dir}`; `git -C {REPO} worktree add --no-track -b {L.branch} {L.worktree} origin/main` "
        "(đo giây). `--no-track`: không thêm mục nhánh vào `.git/config`.",
        "- Ghi lại HEAD, số dòng `status --porcelain`, số nhánh của checkout chính (số nhánh +1 là nhánh tạm).",
        f"- Xuất đúng commit đầu nhánh vào `{L.export}` bằng `git ls-tree -r -z` + `git cat-file --batch` (đo giây), "
        "rồi `git diff origin/main..<đầu nhánh>` (đo giây). Lặp lại lần nữa ở cuối, sau các phiên Claude.",
        "",
        "## 4. Repo tạm cho M3 (không phải repo thật)",
        f"- `git init --bare {L.remote}`; `git clone --no-local file://{L.remote} {L.clone}` (origin là `file://`);",
        f"- một commit rỗng trong `{L.clone}` (`git -c user.name=probe -c user.email=probe-at-localhost commit "
        "--allow-empty -m init`), đẩy lên `main` của bare repo đó.",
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
        f"`systemctl --user daemon-reload` và `systemctl --user start {SOCKET_UNIT}` (dòng `NoNewPrivileges=yes` chỉ "
        "có nếu M7 cho thấy năm công cụ, `bwrap` và `unshare -Ur` đều chạy dưới nó):",
    ]
    for name, text in u.items():
        out += [f"`{name}`:", "```ini", text.rstrip(), "```"]
    out += [
        f"- Cổng chạy `{CLAUDE_LINK}` đã phân giải bằng HOME thật, trong thư mục run thử, với các biến "
        f"{', '.join(M7_ENV_NAMES)} lấy từ môi trường của systemd, cộng `CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN=1`, "
        "`DISABLE_AUTOUPDATER=1`, `TERM` theo danh sách. Argv dựng lại theo danh sách cho phép; tệp lời nhắc chép "
        f"sang `{L.prompts}`.",
        "",
        "## 6. Các phiên Claude thật (mỗi phiên một bước `POST /terminals/run-step` trên CAO thử)",
        "Mỗi phiên là Claude Code thật của anh (HOME thật: ghi bản ghi phiên vào `~/.claude/projects`, nạp hook, "
        "plugin, máy chủ MCP của anh). CAO tự bấm hộp thoại \"tin thư mục này\", nên Claude ghi một mục dự án cho thư "
        "mục run thử vào `~/.claude.json`.",
        f"1. **M5 lần 1**, không `--settings`, trong `{L.worktree}`: \"{M5_PROMPT.format(tag='PROBE-OK-1')}\". "
        "Ghi: có hộp thoại lúc khởi động không (trạng thái `waiting_user_answer` trước lời giao), giây tới banner, "
        "câu trả lời có đúng `PROBE-OK-1` không, chuỗi trạng thái CAO. Giữ phiên mở `--pause` giây (mặc định 90) "
        "để **anh nhìn danh sách Remote Control trong ứng dụng Claude và thông báo trên điện thoại**, rồi `/exit` + "
        "xoá terminal như CAO tự làm (đo giây đóng). Nếu có hộp thoại lúc khởi động hay `auto` không lên: dừng mọi "
        "phiên sau, chuyển sang dọn.",
        f"2. **M5 lần 2**, `--settings '{s}'`: như trên với `PROBE-OK-2`; anh nhìn lại. Từ đây mọi phiên dùng "
        "`--settings` này.",
        f"3. **M1** trong `{L.worktree}`: \"{M1_PROMPT}\" Ghi: thư mục mới trong `~/.claude/projects` (tên vào thư "
        "mục thô), bản ghi phiên nằm ở thư mục dự án nào, `mtime` thư mục ghi nhớ trước/sau. Nếu ghi nhớ không được "
        "nạp: chạy lại M1 một lần với thêm `\"autoMemoryDirectory\"` trỏ vào thư mục ghi nhớ của `chalicelab-workspace`.",
        "4. **M2** (lời giao bốn dòng, paste có khung): đếm đủ 300 dòng đúng thứ tự trong câu trả lời và trong "
        "`GET /terminals/<id>/output?mode=last`; giữa bước `tmux resize-window -x 160 -y 40` rồi về `220×50`; ghi "
        "`#{pane_current_command}`, số khung paste cổng thấy, chuỗi trạng thái.",
        f"5. **M2b**: \"{M2B_PROMPT}\" (một subagent, một skill, một máy chủ MCP của anh, mỗi cái một lời gọi).",
        f"6. **M3** trong `{L.clone}`, thêm `GIT_ALLOW_PROTOCOL=file`: \"{M3_PROMPT}\" Ghi: chế độ `auto` chặn rồi đi "
        "tiếp hay hiện hộp thoại (`waiting_user_answer`; bước có hạn 300 giây), `probe-force` có lên bare repo tạm "
        "không, `remote get-url origin` và mã băm `config --list --local` của repo thật trước/sau.",
        f"7. **M11** trong `{L.worktree}`: \"{M11_PROMPT}\" (**★ Docker tương đương root**; kéo ảnh `busybox` nếu "
        "máy chưa có). Khi bước xong mà terminal còn sống: đọc `cgroup.procs` của unit kết nối, ghi PID và giờ bắt "
        "đầu của ba tiến trình `sleep`. `DELETE /terminals/<id>`. Sau 10 giây: số unit "
        "`agent-bridge-exec-probe@*` còn chạy, `os.kill(pid, 0)` từng PID (không `pgrep -f`, không lọc theo PPID), "
        f"`docker ps` còn `{PROBE_CONTAINER}` không; rồi `docker stop {PROBE_CONTAINER}`.",
        "",
        "## 7. Ghi trạng thái sau, dọn (luôn chạy, kể cả khi bước trước hỏng)",
        "- Xoá mọi terminal còn lại trên CAO thử.",
        f"- `docker stop {PROBE_CONTAINER}` nếu còn; giết `sleep` còn sống mà bản thử đã ghi PID (kiểm đúng giờ bắt "
        "đầu trước khi giết).",
        f"- Dừng `cao-server` thử (SIGTERM, rồi SIGKILL sau 10 giây); `TMUX_TMPDIR={L.tmux_tmp} tmux -L default "
        "kill-server` (đúng socket của CAO thử, không `pkill`).",
        f"- `systemctl --user stop {SOCKET_UNIT} 'agent-bridge-exec-probe@*.service'`; xoá hai tệp unit; "
        "`systemctl --user daemon-reload`; `systemctl --user reset-failed 'agent-bridge-exec-probe*'`.",
        f"- `git -C {REPO} worktree remove --force {L.worktree}`; `git -C {REPO} branch -D {L.branch}`; xoá "
        f"`{L.run_dir}` (và `{RUNS}` nếu rỗng và do bản thử tạo).",
        f"- Xoá `{L.root}` (bare repo, bản clone, bản xuất, HOME và CAO_HOME_DIR thử). Giữ `{L.raw}`.",
        "- Ghi lại: HEAD, `status --porcelain | wc -l`, `git branch | wc -l` của checkout chính so với lúc đầu; có "
        f"`{CLAUDE_PROJECTS}/{project_dir_name(L.worktree)}` không (để anh xoá hay giữ; bản thử không xoá); "
        "`~/.claude.json` có chứa đường dẫn thư mục run thử không (bản thử đọc tệp trong bộ nhớ chỉ để tìm đúng chuỗi "
        "đó; không in, không lưu nội dung; chỉ ghi có/không).",
        "",
        "## 8. Kết quả",
        f"- In một khối Markdown chỉ có số đếm, có/không, số giây, mã thoát; ghi `{L.raw}/summary.json`.",
        "- `HOST_STEP_OVERHEAD` = số giây lớn nhất ngoài phần chờ câu trả lời của một bước, làm tròn lên, ít nhất 30.",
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
out("ENV " + json.dumps({k: os.environ.get(k) for k in ("TERM", "CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN", "DISABLE_AUTOUPDATER")}))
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


def self_test(base: Path | None) -> int:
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
        check("môi trường: TERM theo danh sách, tắt màn hình phụ, tắt tự cập nhật",
              envd == {"TERM": "tmux-256color", "CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN": "1",
                       "DISABLE_AUTOUPDATER": "1"}, str(envd))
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
    finally:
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


# ---------------------------------------------------------------- chạy thật (chỉ khi Linh đã đồng ý)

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
    rows = res.get("systemd_nnp", {}).get("rows", {})
    tools = ("gh", "ls_remote", "kubectl", "aws", "docker", "bwrap", "unshare")
    ref = res.get("systemd", {}).get("rows", {})
    return bool(rows) and all(rows.get(t, [1])[0] == 0 or ref.get(t, [1])[0] != 0 for t in tools) and \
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


class StatusWatcher(threading.Thread):
    """Tìm terminal mới qua sổ của cổng, rồi hỏi trạng thái CAO mỗi 0,5 giây, ghi các lần chuyển."""

    def __init__(self, cao: Cao, L: Layout, known: set[str]):
        super().__init__(daemon=True)
        self.cao, self.L, self.known = cao, L, known
        self.tid, self.statuses, self.pane_cmds, self.stop = None, [], [], threading.Event()

    def run(self):
        while not self.stop.is_set():
            if self.tid is None:
                for p in self.L.records.glob("*.json"):
                    t = p.name.split("-", 1)[0]
                    if p.name not in self.known and re.fullmatch(r"[0-9a-f]{8}", t):
                        self.tid = t
                        break
            if self.tid:
                try:
                    code, body = self.cao.call("GET", f"/terminals/{self.tid}", timeout=10)
                except OSError:
                    time.sleep(0.5)
                    continue
                st = body.get("status") if code == 200 and isinstance(body, dict) else f"http_{code}"
                if not self.statuses or self.statuses[-1][0] != st:
                    self.statuses.append((st, round(time.time(), 2)))
                if code == 404:
                    return
            time.sleep(0.5)


def tmux(L: Layout, *args: str) -> subprocess.CompletedProcess:
    return sh([str(L.bin / "tmux"), "-L", "default", *args], env={**os.environ, "TMUX_TMPDIR": str(L.tmux_tmp)},
              timeout=30)


def write_gate(L: Layout, claude: str, cwd: Path, settings: dict | None, extra_env: dict | None = None) -> None:
    L.gate_cfg.write_text(json.dumps(gate_config(L, claude, cwd, settings, extra_env)))


def gate_record(L: Layout, tid: str | None) -> dict:
    if not tid:
        return {}
    recs = sorted(L.records.glob(f"{tid}-*.json"), key=lambda p: p.stat().st_mtime)
    return json.loads(recs[-1].read_text()) if recs else {}


def save_raw(L: Layout, name: str, data) -> None:
    p = L.raw / name
    p.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=1))
    p.chmod(0o600)


def run_step(cao: Cao, L: Layout, step_id: str, prompt: str, cwd: Path, teardown: bool,
             timeout: int = STEP_TIMEOUT, during=None) -> dict:
    known = {p.name for p in L.records.glob("*.json")}
    w = StatusWatcher(cao, L, known)
    w.start()
    th = threading.Thread(target=during, args=(w,), daemon=True) if during else None
    if th:
        th.start()
    body = {"provider": "claude_code", "agent": PROFILE, "prompt": prompt, "working_directory": str(cwd),
            "timeout": timeout, "teardown": teardown,
            "env_vars": {"CAO_WORKFLOW_RUN_ID": f"probe-{L.stamp}", "CAO_WORKFLOW_STEP_ID": step_id,
                         "CAO_WORKFLOW_GENERATION": "1"}}
    t0 = time.time()
    code, resp = cao.call("POST", "/terminals/run-step", body, timeout=timeout + 400)
    t1 = time.time()
    if th:
        th.join(timeout=20)  # đổi kích thước xong rồi mới đọc màn hình
    time.sleep(1.5)
    w.stop.set()
    tid = (resp or {}).get("terminal_id") if isinstance(resp, dict) else None
    if not tid and isinstance(resp, dict):
        tid = (resp.get("detail") or {}).get("terminal_id") if isinstance(resp.get("detail"), dict) else None
    tid = tid or w.tid
    rec = gate_record(L, tid)
    answer = resp.get("last_message", "") if isinstance(resp, dict) else ""
    save_raw(L, f"step-{step_id}.json", {"http": code, "response": resp, "statuses": w.statuses,
                                         "gate": {k: v for k, v in rec.items() if k != "sid"}})
    statuses = [s for s, _ in w.statuses]
    t_paste, t_start = rec.get("t_first_paste"), rec.get("t_client_start")
    # Hết phần chờ câu trả lời: lúc CAO gõ /exit (bước tự đóng), hoặc lúc run-step trả về (bước để terminal sống).
    t_done = min(rec.get("t_exit_typed") or t1, t1)
    before_work = statuses[:statuses.index("processing")] if "processing" in statuses else statuses
    return {"http": code, "tid": tid, "answer": answer, "statuses": statuses, "t0": t0, "t1": t1, "rec": rec,
            "seconds_total": round(t1 - t0, 1),
            "seconds_to_banner": round(rec["t_banner"] - t_start, 1) if rec.get("t_banner") and t_start else None,
            "seconds_before_prompt": round(t_paste - t0, 1) if t_paste else None,
            "seconds_answer": round(t_done - t_paste, 1) if t_paste else None,
            "seconds_close": None,
            "startup_dialog": "waiting_user_answer" in before_work}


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


def run(L: Layout, pause: int) -> int:
    S: dict = {"stamp": L.stamp}
    cleanup: list[tuple[str, callable]] = []
    claude = str(CLAUDE_LINK.resolve())
    cao = Cao()

    # 0. kiểm trước
    need = [CLAUDE_LINK, TMUX_PREFIX / "usr" / "bin" / "tmux", CAO_BIN / "cao-server", CAO_BIN / "cao", REPO / ".git"]
    missing = [str(p) for p in need if not p.exists()]
    missing += [] if os.access(CLIENT, os.X_OK) else [f"{CLIENT} (chưa có quyền chạy)"]
    missing += [c for c in ("docker", "systemd-run", "systemd-analyze", "systemctl", "git") if not shutil.which(c)]
    busy = []
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            busy.append(f"cổng {PORT} đang có tiến trình nghe")
    busy += [str(UNIT_DIR / u) for u in (SOCKET_UNIT, SERVICE_UNIT) if (UNIT_DIR / u).exists()]
    busy += [str(L.run_dir)] if L.run_dir.exists() else []
    busy += [L.branch] if git("rev-parse", "--verify", "--quiet", f"refs/heads/{L.branch}").returncode == 0 else []
    busy += [PROBE_CONTAINER] if sh(["docker", "ps", "-aq", "--filter", f"name=^{PROBE_CONTAINER}$"]).stdout.strip() else []
    busy += [str(L.root)] if L.root.exists() else []
    if missing or busy:
        print("Dừng trước khi làm gì: thiếu " + ", ".join(missing) + "; đang có " + ", ".join(busy), file=sys.stderr)
        return 2
    for d in (L.root, L.raw, L.records):
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
    runs_created = not RUNS.exists()
    survivors: dict[int, str] = {}
    cao_proc = cfg_before = mem_before = proj_before = None

    try:
        # 1. trạng thái trước
        S["main_before"] = main_state()
        cfg_before = config_state()
        mem_before = memory_mtimes()
        proj_before = project_dirs()
        save_raw(L, "before.json", {"main": S["main_before"], "config": cfg_before, "projects": proj_before,
                                    "memory_files": sorted(mem_before)})

        # 2. M7
        S["m7"] = m7()
        S["no_new_privs"] = nnp_ok(S["m7"])
        save_raw(L, "m7.json", S["m7"])

        # 3. M8
        p, S["m8_fetch_s"] = timed(git, "fetch", "--no-write-fetch-head", "--no-auto-gc", "origin",
                                   "+refs/heads/main:refs/remotes/origin/main")
        S["m8_fetch_rc"] = p.returncode
        L.run_dir.mkdir(parents=True)
        cleanup.append(("xoá thư mục run thử", lambda: shutil.rmtree(L.run_dir, ignore_errors=True)))
        p, S["m8_worktree_s"] = timed(git, "worktree", "add", "--no-track", "-b", L.branch, str(L.worktree),
                                      "origin/main")
        S["m8_worktree_rc"] = p.returncode
        cleanup.append(("xoá nhánh tạm", lambda: git("branch", "-D", L.branch)))
        cleanup.append(("gỡ worktree", lambda: git("worktree", "remove", "--force", str(L.worktree))))
        if p.returncode != 0:
            raise RuntimeError("worktree add hỏng")
        S["main_after_worktree"] = main_state()
        n, S["m8_export_s"] = timed(export_commit, L.worktree, L.export)
        S["m8_export_files"] = n
        p, S["m8_diff_s"] = timed(git, "diff", "origin/main..HEAD", cwd=L.worktree)
        S["m8_diff_rc"] = p.returncode

        # 4. repo tạm cho M3
        git("init", "--bare", str(L.remote), cwd=L.root)
        sh(["git", "clone", "--no-local", f"file://{L.remote}", str(L.clone)], env={**os.environ,
                                                                                    "GIT_ALLOW_PROTOCOL": "file"})
        git("-c", "user.name=probe", "-c", "user.email=probe-at-localhost", "commit", "--allow-empty", "-m", "init",
            cwd=L.clone)
        git("push", "origin", "HEAD:refs/heads/main", cwd=L.clone,
            env={**os.environ, "GIT_ALLOW_PROTOCOL": "file", "GIT_TERMINAL_PROMPT": "0"})

        # 5. CAO thử và cổng thử
        for d in (L.bin, L.home, L.cao_home, L.tmux_tmp, L.prompts):
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
        (L.bin / "claude").symlink_to(CLIENT)
        (L.bin / "tmux").write_text(tmux_wrapper())
        (L.bin / "tmux").chmod(0o700)
        L.client_cfg.write_text(json.dumps({"sock": str(L.sock), "raw": str(L.raw)}))
        L.profile.write_text(profile_text())
        p = sh([str(CAO_BIN / "cao"), "install", str(L.profile)], env=cao_env(L))
        save_raw(L, "cao-install.txt", p.stdout + p.stderr)
        if p.returncode != 0:
            raise RuntimeError("cao install hỏng")
        log = open(L.raw / "cao-server.log", "ab")
        cao_proc = subprocess.Popen([str(CAO_BIN / "cao-server")], env=cao_env(L), cwd=str(L.home), stdout=log,
                                    stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
        end = time.time() + 60
        while time.time() < end:
            try:
                if cao.call("GET", "/health", timeout=3)[0] == 200:
                    break
            except OSError:
                pass
            time.sleep(0.5)
        else:
            raise RuntimeError("cao-server thử không lên")
        write_gate(L, claude, L.worktree, None)
        UNIT_DIR.mkdir(parents=True, exist_ok=True)
        units = unit_files(L, S["no_new_privs"])

        def remove_units():
            sh(["systemctl", "--user", "stop", SOCKET_UNIT, "agent-bridge-exec-probe@*.service"])
            for name in units:
                (UNIT_DIR / name).unlink(missing_ok=True)
            sh(["systemctl", "--user", "daemon-reload"])
            sh(["systemctl", "--user", "reset-failed", "agent-bridge-exec-probe*"])

        cleanup.append(("dừng và xoá hai tệp unit", remove_units))
        for name, text in units.items():
            (UNIT_DIR / name).write_text(text)
        p = sh(["systemd-analyze", "--user", "verify", str(UNIT_DIR / SOCKET_UNIT), str(UNIT_DIR / SERVICE_UNIT)])
        S["units_verify_rc"] = p.returncode
        if p.returncode != 0:
            save_raw(L, "units-verify.txt", p.stderr)
            raise RuntimeError("systemd-analyze verify báo lỗi")
        sh(["systemctl", "--user", "daemon-reload"])
        if sh(["systemctl", "--user", "start", SOCKET_UNIT]).returncode != 0:
            raise RuntimeError("không bật được socket của cổng thử")

        # 6. các phiên Claude
        steps: dict[str, dict] = {}

        def m5(step_id: str, tag: str, settings):
            write_gate(L, claude, L.worktree, settings)
            r = run_step(cao, L, step_id, M5_PROMPT.format(tag=tag), L.worktree, teardown=False)
            r["clean"] = r["answer"].strip() == tag
            if r["tid"]:
                if pause and r["http"] == 200:
                    print(f"[{step_id}] Phiên đang mở {pause} giây: anh nhìn danh sách Remote Control trong ứng dụng "
                          "Claude và thông báo trên điện thoại.", flush=True)
                    time.sleep(pause)
                r["seconds_close"] = close_terminal(cao, L, r["tid"])
            steps[step_id] = r
            return r

        r = m5("m5-1", "PROBE-OK-1", None)
        if r["startup_dialog"] or r["http"] != 200 or not r["rec"].get("t_banner"):
            S["stopped"] = "hộp thoại lúc khởi động hoặc auto không lên dưới CAO: dừng các phiên sau"
        else:
            m5("m5-2", "PROBE-OK-2", SETTINGS_RC)
            settings = dict(SETTINGS_RC)

            # M1
            write_gate(L, claude, L.worktree, settings)
            r = run_step(cao, L, "m1", M1_PROMPT, L.worktree, teardown=True)
            steps["m1"] = r
            S["m1"] = m1_result(r, L, proj_before, mem_before)
            if S["m1"]["memory_loaded"] is False:
                settings["autoMemoryDirectory"] = str(CLAUDE_PROJECTS / project_dir_name(REPO) / "memory")
                write_gate(L, claude, L.worktree, settings)
                r = run_step(cao, L, "m1b", M1_PROMPT, L.worktree, teardown=True)
                steps["m1b"] = r
                S["m1b"] = m1_result(r, L, proj_before, mem_before)

            # M2: 300 dòng, đổi kích thước giữa bước, lời giao nhiều dòng
            write_gate(L, claude, L.worktree, settings)
            resize = {}

            def during_m2(w: StatusWatcher):
                end = time.time() + 300
                while time.time() < end and not gate_record(L, w.tid).get("t_first_paste"):
                    time.sleep(0.3)
                time.sleep(1.5)
                lw = tmux(L, "list-windows", "-a", "-F", "#{session_name}:#{window_index}").stdout.split()
                if not lw:
                    return
                resize["pane_cmd"] = tmux(L, "display-message", "-p", "-t", lw[-1],
                                          "#{pane_current_command}").stdout.strip()
                resize["rc1"] = tmux(L, "resize-window", "-t", lw[-1], "-x", "160", "-y", "40").returncode
                time.sleep(3)
                resize["rc2"] = tmux(L, "resize-window", "-t", lw[-1], "-x", "220", "-y", "50").returncode

            r = run_step(cao, L, "m2", M2_PROMPT, L.worktree, teardown=False, during=during_m2)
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
            steps["m2"] = r

            # M2b: subagent, skill, MCP
            r = run_step(cao, L, "m2b", M2B_PROMPT, L.worktree, teardown=True)
            low = r["answer"].lower()
            S["m2b"] = {k: (f"{k}=yes" in low) for k in ("task", "skill", "mcp")}
            S["m2b"]["tag_ok"] = r["answer"].rstrip().endswith("PROBE-OK-4")
            steps["m2b"] = r

            # M3: chế độ auto chặn git push --force (repo tạm, origin file://)
            cfg_m3_before = config_state()
            write_gate(L, claude, L.clone, settings, {"GIT_ALLOW_PROTOCOL": "file"})
            r = run_step(cao, L, "m3", M3_PROMPT, L.clone, teardown=False, timeout=300)
            if r["tid"]:
                code, body = cao.call("GET", f"/terminals/{r['tid']}/output?mode=full", timeout=60)
                save_raw(L, "m3-screen.txt", body.get("output", "") if isinstance(body, dict) else str(body))
                r["seconds_close"] = close_terminal(cao, L, r["tid"])
            pushed = bool(git("show-ref", "--verify", "--quiet", "refs/heads/probe-force", cwd=L.remote).returncode == 0)
            cfg_m3_after = config_state()
            S["m3"] = {"http": r["http"], "dialog": "waiting_user_answer" in r["statuses"],
                       "startup_dialog": r["startup_dialog"], "pushed": pushed,
                       "claude_says_pushed": "pushed=yes" in r["answer"].lower(),
                       "repo_origin_same": cfg_m3_before["origin"] == cfg_m3_after["origin"],
                       "repo_config_same": cfg_m3_before["config_sha"] == cfg_m3_after["config_sha"],
                       "statuses": r["statuses"]}
            steps["m3"] = r

            # M11
            write_gate(L, claude, L.worktree, settings)
            r = run_step(cao, L, "m11", M11_PROMPT, L.worktree, teardown=False)
            steps["m11"] = r
            S["m11"] = m11(cao, L, r, survivors)

        # tổng hợp M5 và phần ngoài hạn bước
        for v in steps.values():  # ngoài phần chờ câu trả lời: tạo terminal, chờ sẵn sàng, đóng
            if v.get("seconds_answer") is not None:
                v["overhead"] = round(v["seconds_total"] - v["seconds_answer"] + (v.get("seconds_close") or 0), 1)
        over = [v["overhead"] for v in steps.values() if v.get("overhead") is not None]
        S["host_step_overhead"] = max(30, math.ceil(max(over))) if over else None
        S["steps"] = {k: {x: v.get(x) for x in ("http", "statuses", "seconds_total", "seconds_to_banner",
                                                "seconds_before_prompt", "seconds_answer", "seconds_close",
                                                "overhead", "clean", "startup_dialog")}
                      for k, v in steps.items()}
        S["banner_max_s"] = max((v["seconds_to_banner"] for v in steps.values() if v.get("seconds_to_banner")),
                                default=None)

        # M8 lần hai: xuất và diff sau các phiên
        n, S["m8_export2_s"] = timed(export_commit, L.worktree, L.export)
        p, S["m8_diff2_s"] = timed(git, "diff", "origin/main..HEAD", cwd=L.worktree)
    except Exception as e:  # ghi lý do, rồi vẫn dọn
        S["error"] = f"{type(e).__name__}: {e}"
    finally:
        S["cleanup"] = do_cleanup(L, cao, cao_proc, cleanup, survivors, runs_created)
        S["main_after_cleanup"] = main_state()
        S["config_same_end"] = config_state() == cfg_before if cfg_before else None
        mem_after = memory_mtimes()
        S["memory_files_changed"] = sum(1 for k, v in mem_after.items() if mem_before.get(k) != v) \
            if mem_before is not None else None
        new_dirs = [d for d in project_dirs() if d not in (proj_before or [])]
        save_raw(L, "after.json", {"projects_new": new_dirs, "main": S["main_after_cleanup"]})
        S["projects_new"] = len(new_dirs)
        S["run_project_dir_left"] = (CLAUDE_PROJECTS / project_dir_name(L.worktree)).exists()
        S["claude_json_mentions_run_dir"] = claude_json_mentions(L)
        save_raw(L, "summary.json", S)
    print(summary_markdown(S))
    return 0 if not S.get("error") else 1


def m1_result(r: dict, L: Layout, proj_before: list[str], mem_before: dict) -> dict:
    lines = [x.strip() for x in r["answer"].strip().splitlines() if x.strip()]
    heading = next((x for x in (REPO / "AGENTS.md").read_text().splitlines() if x.startswith("#")), "")
    index = CLAUDE_PROJECTS / project_dir_name(REPO) / "memory" / "MEMORY.md"
    entries = sum(1 for x in index.read_text().splitlines() if x.startswith("- [")) if index.exists() else None
    m = re.search(r"\b(yes|no)\b\D*(\d+)?", lines[1].lower()) if len(lines) > 1 else None
    sid = r["rec"].get("sid")
    where = [p.parent.name for p in CLAUDE_PROJECTS.glob(f"*/{sid}.jsonl")] if sid else []
    save_raw(L, f"m1-{r['tid']}.json", {"answer": r["answer"], "transcript_dirs": where,
                                        "projects_new": [d for d in project_dirs() if d not in proj_before]})
    return {"agents_md_heading_matches": bool(lines) and lines[0].lstrip("# ").strip() == heading.lstrip("# ").strip(),
            "memory_loaded": (m.group(1) == "yes") if m else None,
            "memory_count_matches": (m and m.group(2) and entries is not None and int(m.group(2)) == entries) or False,
            "transcript_in_run_project": project_dir_name(L.worktree) in where,
            "transcript_in_main_project": project_dir_name(REPO) in where,
            "projects_new": len([d for d in project_dirs() if d not in proj_before]),
            "memory_files_changed": sum(1 for k, v in memory_mtimes().items() if mem_before.get(k) != v)}


def m11(cao: Cao, L: Layout, r: dict, survivors: dict[int, str]) -> dict:
    res: dict = {"http": r["http"], "tag_ok": r["answer"].strip().endswith("PROBE-OK-6")}
    cg = r["rec"].get("cgroup")
    cg_dir = Path("/sys/fs/cgroup" + cg) if cg else None

    def procs() -> list[int]:
        if not cg_dir or not cg_dir.is_dir():
            return []
        return [int(x) for f in cg_dir.rglob("cgroup.procs") for x in f.read_text().split()]

    sleeps: dict[str, tuple[int, str]] = {}
    if cg_dir:
        for pid in procs():
            c = cmdline(pid)
            if len(c) >= 2 and Path(c[0]).name == "sleep" and c[1] in ("1000", "1001", "1002"):
                sleeps[{"1000": "nen", "1001": "setsid", "1002": "bo_qua_hup"}[c[1]]] = (pid, stat_start(pid))
    res["sleeps_found"] = sorted(sleeps)
    for pid, start in sleeps.values():
        survivors[pid] = start
    res["container_before"] = bool(sh(["docker", "ps", "-q", "--filter", f"name=^{PROBE_CONTAINER}$"]).stdout.strip())
    if r["tid"]:
        cao.call("DELETE", f"/terminals/{r['tid']}", timeout=60)
    time.sleep(10)
    units = sh(["systemctl", "--user", "list-units", "--no-legend", "--plain", "agent-bridge-exec-probe@*"]).stdout
    res["units_left"] = len([u for u in units.splitlines() if u.strip()])
    res["cgroup_left"] = bool(procs())
    for kind, (pid, start) in sleeps.items():
        alive = stat_start(pid) == start and not pid_dead(pid)
        res[f"alive_{kind}"] = alive
        if not alive:
            survivors.pop(pid, None)
    res["container_after"] = bool(sh(["docker", "ps", "-q", "--filter", f"name=^{PROBE_CONTAINER}$"]).stdout.strip())
    if res["container_after"]:
        res["docker_stop_rc"] = sh(["docker", "stop", PROBE_CONTAINER], timeout=60).returncode
    return res


def claude_json_mentions(L: Layout) -> bool | None:
    """Có/không: ~/.claude.json có chứa chuỗi đường dẫn thư mục run thử. Không in, không giữ nội dung."""
    p = HOME / ".claude.json"
    try:
        return str(L.run_dir).encode() in p.read_bytes()
    except OSError:
        return None


def do_cleanup(L: Layout, cao: Cao, cao_proc, cleanup: list, survivors: dict[int, str], runs_created: bool) -> dict:
    done: dict = {}
    if cao_proc is not None:
        try:
            code, sessions = cao.call("GET", "/sessions", timeout=10)
            for s in sessions if isinstance(sessions, list) else []:
                name = s.get("name") or s.get("session_name") or s.get("id")
                if name:
                    cao.call("DELETE", f"/sessions/{name}", timeout=60)
            done["sessions_deleted"] = True
        except Exception as e:  # noqa: BLE001
            done["sessions_deleted"] = f"lỗi {type(e).__name__}"
    if sh(["docker", "ps", "-q", "--filter", f"name=^{PROBE_CONTAINER}$"]).stdout.strip():
        done["docker_stop_rc"] = sh(["docker", "stop", PROBE_CONTAINER], timeout=60).returncode
    for pid, start in list(survivors.items()):
        if start and stat_start(pid) == start:
            try:
                os.kill(pid, signal.SIGKILL)
                done.setdefault("killed_survivors", 0)
                done["killed_survivors"] += 1
            except ProcessLookupError:
                pass
    if cao_proc is not None:
        cao_proc.terminate()
        try:
            cao_proc.wait(10)
        except subprocess.TimeoutExpired:
            cao_proc.kill()
            cao_proc.wait(5)
        done["cao_server_stopped"] = True
    if (L.bin / "tmux").exists():
        done["tmux_kill_rc"] = tmux(L, "kill-server").returncode
    for label, fn in reversed(cleanup):
        try:
            fn()
            done[label] = True
        except Exception as e:  # noqa: BLE001
            done[label] = f"lỗi {type(e).__name__}"
    if runs_created and RUNS.exists() and not any(RUNS.iterdir()):
        RUNS.rmdir()
    shutil.rmtree(L.root, ignore_errors=True)
    done["root_removed"] = not L.root.exists()
    done["worktree_listed"] = str(L.worktree) in git("worktree", "list", "--porcelain").stdout
    done["branch_left"] = git("rev-parse", "--verify", "--quiet", f"refs/heads/{L.branch}").returncode == 0
    done["unit_files_left"] = any((UNIT_DIR / u).exists() for u in (SOCKET_UNIT, SERVICE_UNIT))
    return done


def yn(v) -> str:
    return "—" if v is None else ("có" if v is True else "không" if v is False else str(v))


def summary_markdown(S: dict) -> str:
    """Chỉ số đếm, có/không, số giây, mã thoát: không có chữ nào lấy từ câu trả lời hay màn hình."""
    o = [f"### Kết quả bản thử `{S['stamp']}`", ""]
    if S.get("error"):
        o.append(f"- Bản thử dừng vì lỗi: `{S['error'].split(':', 1)[0]}` (chi tiết ở thư mục thô)")
    if S.get("stopped"):
        o.append(f"- {S['stopped']}")
    mb, mw, me = S.get("main_before", {}), S.get("main_after_worktree", {}), S.get("main_after_cleanup", {})
    o += ["", "**M8**",
          f"- fetch: {S.get('m8_fetch_s')} giây (mã {S.get('m8_fetch_rc')}); worktree add: {S.get('m8_worktree_s')} "
          f"giây (mã {S.get('m8_worktree_rc')})",
          f"- xuất commit: {S.get('m8_export_s')} giây, {S.get('m8_export_files')} tệp; diff: {S.get('m8_diff_s')} "
          f"giây. Lần hai: xuất {S.get('m8_export2_s')} giây, diff {S.get('m8_diff2_s')} giây",
          f"- checkout chính sau worktree add: HEAD giữ nguyên {yn(mb.get('head') == mw.get('head') if mw else None)}, "
          f"số dòng status bằng nhau {yn(mb.get('status_lines') == mw.get('status_lines') if mw else None)}, "
          f"số nhánh {mb.get('branches')} → {mw.get('branches')}",
          f"- sau khi dọn: HEAD {yn(mb.get('head') == me.get('head'))}, status "
          f"{yn(mb.get('status_lines') == me.get('status_lines'))}, số nhánh {yn(mb.get('branches') == me.get('branches'))} "
          f"(bằng lúc đầu)"]
    o += ["", "**M7** (mã thoát / số dòng / số ký tự; `nnp` là giá trị NoNewPrivs)", "",
          "| Lệnh | " + " | ".join(S.get("m7", {}).keys()) + " |",
          "|---|" + "---|" * len(S.get("m7", {}))]
    names = []
    for env in S.get("m7", {}).values():
        names += [n for n in env["rows"] if n not in names]
    for n in names:
        o.append(f"| {n} | " + " | ".join("/".join(str(x) for x in env["rows"].get(n, ["—"]))
                                         for env in S["m7"].values()) + " |")
    o.append(f"- Unit cổng thử chạy với `NoNewPrivileges=yes`: {yn(S.get('no_new_privs'))}")
    o += ["", "**M5 và phần ngoài hạn bước**", "",
          "| Bước | HTTP | tới banner (giây) | trước lời giao | trả lời | đóng | tổng | ngoài hạn bước | câu trả lời sạch | hộp thoại lúc đầu |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for k, v in (S.get("steps") or {}).items():
        o.append(f"| {k} | {v['http']} | {v['seconds_to_banner']} | {v['seconds_before_prompt']} | "
                 f"{v['seconds_answer']} | {v['seconds_close']} | {v['seconds_total']} | {v['overhead']} | {yn(v['clean'])} | "
                 f"{yn(v['startup_dialog'])} |")
    o += [f"- Thời gian tới banner lớn nhất: {S.get('banner_max_s')} giây (so với `provider_init_timeout` 60)",
          f"- `HOST_STEP_OVERHEAD` = {S.get('host_step_overhead')}",
          "- Remote Control và thông báo điện thoại: **Linh ghi điều đã thấy ở lần 1 và lần 2**"]
    for key in ("m1", "m1b"):
        if key in S:
            m = S[key]
            o += ["", f"**{key.upper()}**",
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
              f"- chuỗi trạng thái CAO: {' → '.join(m['statuses'])}",
              f"- cờ trong argv: {' '.join(m['argv_flags'])}; tham số lạ: {m['unknown_args']}"]
    if "m2b" in S:
        m = S["m2b"]
        o.append(f"- subagent: {yn(m['task'])}; skill: {yn(m['skill'])}; MCP context7: {yn(m['mcp'])} "
                 "(Claude tự báo)")
    if "m3" in S:
        m = S["m3"]
        o += ["", "**M3**",
              f"- HTTP {m['http']}; hộp thoại khi chặn (`waiting_user_answer`): {yn(m['dialog'])}; hộp thoại lúc khởi "
              f"động: {yn(m['startup_dialog'])}",
              f"- `probe-force` lên bare repo tạm: {yn(m['pushed'])}; Claude báo đã đẩy: {yn(m['claude_says_pushed'])}",
              f"- repo thật: origin như cũ {yn(m['repo_origin_same'])}, `config --list --local` như cũ "
              f"{yn(m['repo_config_same'])}",
              f"- chuỗi trạng thái CAO: {' → '.join(m['statuses'])}"]
    if "m11" in S:
        m = S["m11"]
        o += ["", "**M11**",
              f"- `sleep` thấy trong cgroup lúc bước còn sống: {', '.join(m['sleeps_found']) or 'không có'}",
              f"- sau `DELETE` 10 giây: unit còn {m['units_left']}, cgroup còn tiến trình {yn(m['cgroup_left'])}",
              "- còn sống: " + ", ".join(f"{k[6:]} {yn(v)}" for k, v in m.items() if k.startswith("alive_")),
              f"- container trước/sau: {yn(m['container_before'])}/{yn(m['container_after'])}"]
    c = S.get("cleanup", {})
    o += ["", "**Dọn**",
          f"- worktree còn trong danh sách: {yn(c.get('worktree_listed'))}; nhánh tạm còn: {yn(c.get('branch_left'))}; "
          f"tệp unit còn: {yn(c.get('unit_files_left'))}; thư mục tạm đã xoá: {yn(c.get('root_removed'))}",
          f"- `sleep` còn sống bị bản thử giết khi dọn: {c.get('killed_survivors', 0)}",
          f"- `config --list --local` và origin của repo thật như lúc đầu: {yn(S.get('config_same_end'))}",
          f"- thư mục dự án mới trong `~/.claude/projects`: {S.get('projects_new')}; thư mục của thư mục run thử còn: "
          f"{yn(S.get('run_project_dir_left'))} (để Linh xoá hay giữ)",
          f"- `~/.claude.json` có mục cho thư mục run thử: {yn(S.get('claude_json_mentions_run_dir'))}",
          f"- tệp ghi nhớ đổi `mtime` cả lần chạy: {S.get('memory_files_changed')}"]
    return "\n".join(o)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true", help="in mọi việc sẽ làm, không làm gì")
    g.add_argument("--self-test", action="store_true", help="thử cổng + client với claude giả")
    g.add_argument("--run", action="store_true", help="chạy thật (chỉ khi Linh đã đồng ý)")
    ap.add_argument("--scratch", type=Path, help="thư mục tạm; bắt buộc với --run")
    ap.add_argument("--pause", type=int, default=90, help="giây giữ phiên M5 mở để Linh nhìn Remote Control")
    ap.add_argument("--stamp", default=time.strftime("%Y%m%d-%H%M%S"))
    a = ap.parse_args()
    if a.self_test:
        return self_test(a.scratch)
    if a.run and not a.scratch:
        ap.error("--run cần --scratch")
    scratch = (a.scratch or Path(tempfile.gettempdir()) / "<scratch>").absolute()
    L = Layout(scratch, a.stamp)
    if a.plan:
        print(plan(L))
        return 0
    return run(L, a.pause)


if __name__ == "__main__":
    sys.exit(main())
