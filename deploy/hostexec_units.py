#!/usr/bin/env python3
"""Cài, gỡ, xem cổng chạy lệnh (workspace `host`) dưới `systemd --user`.

    python3 deploy/hostexec_units.py install     ghi hai unit, bật socket
    python3 deploy/hostexec_units.py uninstall   tắt socket, dừng mọi phiên còn chạy, rồi mới xoá unit
    python3 deploy/hostexec_units.py status      trạng thái socket và các phiên

Không `sudo`, không `loginctl enable-linger` (Quyết định R29): socket sống theo phiên đăng nhập của người dùng.
Cầu nối không còn cài bộ chặn lệnh nào vào phiên người làm (spec 18.2); `install` xoá bản cũ mà các bản cài trước để
lại trong thư mục trạng thái. Tắt socket không dừng các phiên đang chạy (mỗi kết nối là một dịch vụ riêng), nên
`uninstall` dừng chúng và kiểm danh sách rỗng trước khi xoá tệp.
"""
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HERE = REPO / "deploy"
STATE = Path(os.environ.get("BRIDGE_STATE", "~/.local/share/chalicelab-agent-bridge")).expanduser()
PY = REPO / ".venv" / "bin" / "python"          # có gói `mcp` mà agent_bridge.gateway cần
UNIT_DIR = Path("~/.config/systemd/user").expanduser()
SOCKET = "agent-bridge-exec.socket"
SERVICE = "agent-bridge-exec@.service"
INSTANCES = "agent-bridge-exec@*"
LEFTOVER = STATE / "run" / "hooks" / "deny_remote_writes.py"    # bộ chặn lệnh các bản cài cũ để lại; `install` xoá
# Giá trị thay vào unit: không khoảng trắng, không `%` (chỉ định của systemd), không `\`, `"`, `'` hay `;`.
_SAFE = re.compile(r"/[A-Za-z0-9._/+@:-]*")


def systemctl(*args: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", "--user", *args], check=check, capture_output=capture, text=True,
                          stdin=subprocess.DEVNULL)


def render(name: str) -> str:
    values = {"@STATE@": str(STATE), "@REPO@": str(REPO), "@PY@": str(PY)}
    for k, v in values.items():
        if not _SAFE.fullmatch(v):
            sys.exit(f"{k[1:-1]} = {v!r}: đường dẫn có ký tự systemd đọc sai; dùng đường dẫn khác")
    text = (HERE / "systemd" / name).read_text()
    for k, v in values.items():
        text = text.replace(k, v)
    if re.search(r"@[A-Z]+@", text):
        sys.exit(f"{name}: còn chỗ thay chưa có giá trị")
    return text


def _write(dir_fd: int, name: str, data: bytes, mode: int) -> None:
    """Ghi tệp tạm cạnh đích rồi `os.replace`: không bao giờ ghi xuyên qua một symlink có sẵn ở đích."""
    tmp = f".{name}.{secrets.token_hex(4)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode, dir_fd=dir_fd)
    try:
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
        finally:
            os.close(fd)
        os.replace(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    finally:
        try:
            os.unlink(tmp, dir_fd=dir_fd)
        except FileNotFoundError:
            pass


def _open_dir(path: Path, mode: int) -> int:
    path.mkdir(mode=mode, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    if os.fstat(fd).st_uid != os.getuid():
        os.close(fd)
        sys.exit(f"{path}: không thuộc người dùng này")
    return fd


def remove_leftover() -> None:
    """Xoá `LEFTOVER` nếu còn, rồi thư mục của nó nếu rỗng. Symlink ở chỗ tệp thì chỉ gỡ symlink. Không xoá được thì
    báo và cài tiếp: không còn gì đọc tệp đó. Thư mục của nó là symlink thì không đụng gì: bản cài cũ không bao giờ
    tạo symlink ở đó, và xoá qua nó là xoá tệp ở nơi khác."""
    if LEFTOVER.parent.is_symlink():
        return
    try:
        LEFTOVER.unlink()
        print(f"Đã xoá bộ chặn lệnh của bản cài cũ: {LEFTOVER}")
    except FileNotFoundError:
        pass
    except OSError as e:
        print(f"Không xoá được {LEFTOVER} ({type(e).__name__}); xoá tay nếu muốn.", file=sys.stderr)
    try:
        LEFTOVER.parent.rmdir()
    except OSError:
        pass


def install() -> int:
    texts = {name: render(name) for name in (SOCKET, SERVICE)}  # kiểm giá trị trước khi ghi gì
    if not PY.exists():
        sys.exit(f"thiếu {PY}: chạy `uv sync` trong repo trước")
    remove_leftover()
    fd = _open_dir(UNIT_DIR, 0o755)
    try:
        for name, text in texts.items():
            _write(fd, name, text.encode(), 0o644)
    finally:
        os.close(fd)
    systemctl("daemon-reload")
    systemctl("enable", "--now", SOCKET)
    print(f"Đã cài: {UNIT_DIR / SOCKET}, {UNIT_DIR / SERVICE}")
    return 0


def uninstall() -> int:
    systemctl("disable", "--now", SOCKET, check=False)           # chưa cài thì lỗi: không sao
    systemctl("stop", f"{INSTANCES}.service", check=False)
    left = systemctl("list-units", INSTANCES, "--no-legend", capture=True).stdout.strip()
    if left:
        sys.exit("còn phiên chạy, chưa xoá unit:\n" + left)
    for name in (SOCKET, SERVICE):
        (UNIT_DIR / name).unlink(missing_ok=True)
    systemctl("daemon-reload")
    print("Đã gỡ unit. Thư mục riêng của cổng (khoá chuỗi, bản chép lời nhắc của từng run) để lại ở "
          + str(STATE / "run" / "hostexec") + "; xoá tay nếu muốn, sau khi đã dọn các run.")
    return 0


def status() -> int:
    systemctl("status", SOCKET, "--no-pager", check=False)
    r = systemctl("list-units", INSTANCES, "--no-legend", check=False, capture=True)
    print(r.stdout.strip() or "không có phiên nào đang chạy")
    return 0


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "install":
        return install()
    if cmd == "uninstall":
        return uninstall()
    if cmd == "status":
        return status()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
