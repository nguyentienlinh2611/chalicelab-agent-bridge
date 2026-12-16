#!/usr/bin/python3 -I
"""Hook PreToolUse (matcher `Bash`) của phiên người làm `host`: từ chối lệnh Bash có `git push`, mọi `gh api`, và mọi
`gh pr|issue|release|repo` trừ các động từ chỉ đọc `gh issue view|list|status`, `gh pr view|list|diff|checks|status`,
`gh repo view`, `gh release view|list` (Linh quyết 15/12/2026, dòng H9: người làm cần đọc issue/PR). Xét MỌI lần
`gh` trong lệnh, không chỉ lần đầu (`gh pr list; gh pr merge 2` bị chặn). Giữa `gh` và lệnh con chỉ được có bộ chọn
repo/host đúng dạng (`-R x`, `-Rx`, `--repo x`, `--repo=x`, `--hostname x`, `--hostname=x`, `x` không có ngoặc, `$`,
dấu huyền, `(`, `)`, `;`); mọi tuỳ chọn khác ở đó bị chặn (`gh -b x pr merge 1`: cobra bỏ qua giá trị của tuỳ chọn lạ
rồi tìm lệnh con thật; `gh -b"x issue view" pr merge 1`). Từ ngay sau lệnh con phải bắt đầu bằng một động từ đọc, theo
sau là hết chuỗi, khoảng trắng hay một dấu như `,` `.` `;` `)` `:` (`view,` trong lời commit là `view`); theo sau là
chữ/số/`_`/`-`, ngoặc đơn/kép, dấu huyền, `$` hay `\\` thì không (`viewer`, `view-x`, `view'x'`, `view$(…)`). Thiếu từ,
hay từ bắt đầu bằng `-` (`gh issue --repo x view`): chặn. Sau một động từ đọc, việc tìm `gh` đi tiếp ngay sau động từ,
nên `gh issue view;gh issue close 1` vẫn bị chặn ở lần `gh` sau. Hook quét cả chữ trong ngoặc và thân heredoc (chạy
được qua `bash -c`), nên lời commit nhắc một lệnh ghi cũng bị chặn. Chỉ thư viện chuẩn. Cổng chạy lệnh đặt hook này
trong `--settings` của phiên (`hostexec.SETTINGS_JSON`); Task 7 cài tệp vào `STATE/run/hooks/`, nơi hộp không thấy.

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
# Một lần `gh` là một từ trọn vẹn `gh` theo sau là khoảng trắng. Sau nó: không hay nhiều bộ chọn đúng dạng (`SELECTOR`;
# giá trị không bắt đầu bằng `-` và hết ở khoảng trắng hay cuối chuỗi, nên mỗi bộ chọn chỉ có một cách khớp và
# `(?:…)*` không quay lui), rồi một từ (`WORD`, dừng ở khoảng trắng hay `;&|()<>` và dấu huyền). Từ đó bắt đầu bằng
# `-`: tuỳ chọn khác trước lệnh con, chặn. Là `pr|issue|api|release|repo`: xét động từ. Khác: lệnh gh khác (`gh run
# list`, `gh auth status`) hay chữ thường, cho qua như trước. Mỗi lần `gh` được xét riêng; tìm tiếp ngay sau dãy bộ chọn
# (giá trị bộ chọn không có ngoặc/`$`/dấu huyền/`;`, nên một `gh` nằm trong đó thấy đúng các từ sau mà lần ngoài thấy)
# hay ngay sau động từ đọc, nên mỗi ký tự chỉ được quét một số lần có hạn.
_SEL_VALUE = r"[^\s'\"$`();&|<>\\=-][^\s'\"$`();&|<>\\]*(?=\s|$)"     # không bắt đầu bằng `-` hay `=` (`-R=x`)
GH_AT = re.compile(r"(?<![\w-])gh(?=\s)")
SELECTORS = re.compile(r"(?:\s+(?:-R\s+|-R|--repo(?:\s+|=)|--hostname(?:\s+|=))" + _SEL_VALUE + r")*")
WORD = re.compile(r"\s+([^\s;&|()<>`]+)")
SUB = re.compile(r"(pr|issue|api|release|repo)(?![\w-])")
FLAG = re.compile(r"-+[^-='\"$`\\]*")                         # tên tuỳ chọn để in: `-b"x` → `-b`, `--body=x` → `--body`
GH_READS = {"issue": {"view", "list", "status"}, "pr": {"view", "list", "diff", "checks", "status"},
            "repo": {"view"}, "release": {"view", "list"}}           # `api` không có: nó ghi được bằng -X/-f
# Động từ đọc ở đầu từ, theo sau không là chữ/số/`_`/`-`, ngoặc, dấu huyền, `$` hay `\`.
READ_VERB = {sub: re.compile(r"(?:" + "|".join(sorted(verbs)) + r")(?![\w'\"`$\\-])") for sub, verbs in GH_READS.items()}
REASON = ("Blocked by the agent bridge: {what} is not allowed in this session. This run must not push or write to "
          "GitHub; leave the work as local commits on the run branch. Only these read-only gh commands are allowed: "
          "gh issue view|list|status, gh pr view|list|diff|checks|status, gh repo view, gh release view|list "
          "(with the verb right after the subcommand and nothing before the subcommand except -R/--repo/--hostname "
          "with a plain value; `gh api` is never allowed). The hook also reads quoted text and heredocs, so a commit "
          "message that names a gh write command is blocked too: reword the message or write it with "
          "`git commit -F <file>`; this does not make the denied command itself allowed.")


def denied(command: str) -> str:
    """Điều bị cấm đầu tiên tìm thấy, đã có dấu huyền để in (`` `git push` ``, `` `gh api` ``, `` `gh issue comment` ``,
    `` `gh -b` before the subcommand ``, `` `gh issue` `` khi thiếu động từ, …), hoặc "" khi không có. Bỏ trước các cặp
    `\\` + xuống dòng (nối dòng của shell), không thì `gh \\<xuống dòng> pr merge` và `git \\<xuống dòng> push` lọt vì
    `\\` không phải khoảng trắng."""
    command = command.replace("\\\n", "")
    if GIT_PUSH.search(command):
        return "`git push`"
    pos = 0
    while at := GH_AT.search(command, pos):
        sels = SELECTORS.match(command, at.end())
        word = WORD.match(command, sels.end())
        if word is None:
            if sels.end() > at.end():                         # `gh -R o/r` rồi hết: không tới lệnh con nào
                return f"`gh {command[at.end():sels.end()].split()[0]}` before the subcommand"
            pos = at.end()
            continue
        token = word.group(1)
        if token.startswith("-"):
            return f"`gh {FLAG.match(token).group()}` before the subcommand"
        sub = SUB.match(token)
        if sub is None:
            pos = sels.end()
            continue
        sub = sub.group(1)
        after = WORD.match(command, word.start(1) + len(sub))
        verb = after.group(1) if after else None
        read = READ_VERB[sub].match(verb) if sub in READ_VERB and verb else None
        if not read:
            return f"`gh {sub} {verb}`" if sub != "api" and verb and not verb.startswith("-") else f"`gh {sub}`"
        pos = after.start(1) + read.end()                     # tìm tiếp ngay sau động từ, không phải cuối từ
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
