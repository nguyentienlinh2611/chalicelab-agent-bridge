#!/usr/bin/python3 -I
"""Hook PreToolUse (matcher `Bash`) của phiên người làm `host`: từ chối lệnh Bash có `git push`, mọi `gh api`, và mọi
`gh pr|issue|release|repo` trừ các động từ chỉ đọc `gh issue view|list|status`, `gh pr view|list|diff|checks|status`,
`gh repo view`, `gh release view|list` (Linh quyết 15/12/2026, dòng H9: người làm cần đọc issue/PR). Xét MỌI lần
`gh` trong lệnh, không chỉ lần đầu (`gh pr list; gh pr merge 2` bị chặn). Từ ngay sau lệnh con phải đúng một động từ
đọc, theo sau là hết chuỗi, khoảng trắng hay một ký tự không phải chữ/số/`_`/`-` (`view,` `view.` `view)` `view"` là
`view`; `viewer`, `view-x`, `view_x`, `'view'` thì không). Thiếu từ, hay từ bắt đầu bằng `-` (`gh issue --repo x view`):
chặn. Sau một động từ đọc, việc tìm `gh` đi tiếp ngay sau động từ đó, nên `gh issue view;gh issue close 1` hay
`gh pr view$(gh pr merge 1)` vẫn bị chặn ở lần `gh` sau. Chỉ thư viện chuẩn. Cổng chạy lệnh đặt hook này trong
`--settings` của phiên (`hostexec.SETTINGS_JSON`); Task 7 cài tệp vào `STATE/run/hooks/`, nơi hộp không thấy.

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
# Nhóm 2 là từ ngay sau lệnh con, dừng ở khoảng trắng hay dấu điều khiển của shell (`;&|()<>` và dấu huyền), None
# khi không có. Ngoặc đơn/kép hay `\\` ở đầu từ (`'view'`, `"view"`) hay giữa động từ (`vi\\ew`) làm từ không phải
# động từ đọc nào, nên bị chặn.
# Từ là động từ đọc khi nó BẮT ĐẦU bằng động từ đó và sau động từ không là chữ/số/`_`/`-` (`READ_VERB`): `view,`
# trong lời commit là `view`. Khi đó tìm tiếp ngay sau động từ (không phải cuối từ), nên `view,gh pr merge` hay
# `view$(gh pr merge 1)` vẫn cho `gh pr merge`. Một `gh` khác chỉ lọt vào phần đã khớp khi dính liền không trắng trong
# một từ tuỳ chọn; khi đó lệnh con và động từ của nó chính là lệnh con và động từ của lần khớp ngoài (tuỳ chọn không
# nuốt được từ không bắt đầu bằng `-`), nên vẫn bị xét.
GH = re.compile(r"(?<![\w-])gh(?:\s+(?:-R|--repo|--hostname)" + _VALUE + r"|\s+-\S+)*"
                r"\s+(pr|issue|api|release|repo)(?![\w-])(?:\s+([^\s;&|()<>`]+))?")
GH_READS = {"issue": {"view", "list", "status"}, "pr": {"view", "list", "diff", "checks", "status"},
            "repo": {"view"}, "release": {"view", "list"}}           # `api` không có: nó ghi được bằng -X/-f
READ_VERB = {sub: re.compile(r"(?:" + "|".join(sorted(verbs)) + r")(?![\w-])") for sub, verbs in GH_READS.items()}
REASON = ("Blocked by the agent bridge: `{what}` is not allowed in this session. This run must not push or write to "
          "GitHub; leave the work as local commits on the run branch. Only these read-only gh commands are allowed: "
          "gh issue view|list|status, gh pr view|list|diff|checks|status, gh repo view, gh release view|list "
          "(with the verb right after the subcommand; `gh api` is never allowed).")


def denied(command: str) -> str:
    """Lệnh bị cấm đầu tiên tìm thấy (`git push`, `gh api`, `gh issue comment`, `gh issue` khi thiếu động từ, …),
    hoặc "" khi không có. Bỏ trước các cặp `\\` + xuống dòng (nối dòng của shell), không thì `gh \\<xuống dòng> pr merge`
    và `git \\<xuống dòng> push` lọt vì `\\` không phải khoảng trắng."""
    command = command.replace("\\\n", "")
    if GIT_PUSH.search(command):
        return "git push"
    pos = 0
    while m := GH.search(command, pos):
        sub, verb = m.group(1), m.group(2)
        read = READ_VERB[sub].match(verb) if sub in READ_VERB and verb else None
        if not read:
            return f"gh {sub} {verb}" if sub != "api" and verb and not verb.startswith("-") else f"gh {sub}"
        pos = m.start(2) + read.end()                         # tìm tiếp ngay sau động từ, không phải cuối từ
    return ""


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
