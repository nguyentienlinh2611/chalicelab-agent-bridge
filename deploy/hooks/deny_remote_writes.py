#!/usr/bin/python3 -I
"""Hook PreToolUse (matcher `Bash`) của phiên người làm `host`: từ chối lệnh Bash có `git push`, `gh pr`, `gh issue`,
`gh api`, `gh release` hay `gh repo`. Chỉ thư viện chuẩn. Cổng chạy lệnh đặt hook này trong `--settings` của phiên
(`hostexec.SETTINGS_JSON`); Task 7 cài tệp vào `STATE/run/hooks/`, nơi hộp không thấy.

LỚP NÀY LÁCH ĐƯỢC, KHÔNG PHẢI RANH GIỚI. Người làm chạy bằng uid của Linh: nó viết được một script gọi `git push`,
dùng `git "push"`, `$(echo git) push`, một alias git, Python, hay `curl` tới API của GitHub; nó cũng sửa được tệp
này. Hook chỉ chặn lệnh gõ thẳng, do nhầm. Phát hiện chắc chắn (sau khi đã xảy ra) nằm ở `finalize`
(`remote_refs_changed`). Lớp `remote.origin.pushurl` trong môi trường của phiên cũng lách được như vậy.

Hợp đồng của Claude Code (docs code.claude.com/docs/en/hooks, đọc 15/12/2026): JSON của lời gọi công cụ đến trên
stdin (`tool_name`, `tool_input.command`); thoát 2 là chặn, chữ trên stderr là lý do Claude thấy; thoát 0 không in gì
là không quyết định (luồng quyền thường đi tiếp). Hook đặt `onFailure: "block"`, nên hook hỏng cũng chặn.
"""
import json
import re
import sys

# Từ trọn vẹn: trước `git`/`gh` không phải chữ, số, `_` hay `-`; sau lệnh con cũng vậy. Giữa `git` và `push` chỉ được
# có tuỳ chọn của git (`-C <dir>`, `-c <k=v>`, `--git-dir <dir>`, `--no-pager`, …), nên `git stash push` hay
# `git log --grep push` không bị chặn. Gán biến môi trường đứng trước (`FOO=1 git push`) khớp vì mẫu tìm ở mọi chỗ.
# Giá trị của `-C`/`-R`… không được bắt đầu bằng `-`: mỗi từ chỉ có một cách khớp, nên `git -C -C -C …` không làm mẫu
# quay lui theo hàm mũ (đo trước khi sửa: 34 từ `-C` mất 2,7 giây).
_VALUE = r"\s+[^\s-]\S*"
GIT_PUSH = re.compile(r"(?<![\w-])git(?:\s+-[Cc]" + _VALUE
                      + r"|\s+--(?:git-dir|work-tree|namespace|config-env|exec-path)" + _VALUE
                      + r"|\s+-\S+)*\s+(push)(?![\w-])")
GH_WRITE = re.compile(r"(?<![\w-])gh(?:\s+(?:-R|--repo|--hostname)" + _VALUE + r"|\s+-\S+)*"
                      r"\s+(pr|issue|api|release|repo)(?![\w-])")
REASON = ("Blocked by the agent bridge: `{what}` is not allowed in this session. This run must not push or write to "
          "GitHub; leave the work as local commits on the run branch.")


def denied(command: str) -> str:
    """Lệnh con bị cấm đầu tiên tìm thấy (`git push`, `gh pr`, …), hoặc "" khi không có."""
    m = GIT_PUSH.search(command)
    if m:
        return "git push"
    m = GH_WRITE.search(command)
    return f"gh {m.group(1)}" if m else ""


def main() -> int:
    try:
        data = json.loads(sys.stdin.buffer.read(1_000_000))
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        print("Blocked by the agent bridge: the hook input could not be read.", file=sys.stderr)
        return 2
    if data.get("tool_name") != "Bash":
        return 0
    tool_input = data.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        print("Blocked by the agent bridge: the Bash command could not be read.", file=sys.stderr)
        return 2
    what = denied(command)
    if what:
        print(REASON.format(what=what), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
