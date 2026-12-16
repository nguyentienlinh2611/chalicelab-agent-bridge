#!/usr/bin/python3 -I
"""Hook PreToolUse (matcher `Bash`) của phiên người làm `host`: từ chối lệnh Bash có `git push`, `git send-pack`, `git
http-push`, `git subtree push`, `git lfs push`, và với `gh` thì dùng danh sách cho phép: mọi lệnh gh đã biết (danh sách
lệnh gốc của gh 2.107 trong `KNOWN`) bị chặn, trừ `gh issue view|list|status`, `gh pr view|list|diff|checks|status`, `gh
repo view|list`, `gh release view|list`, `gh run view|list`, `gh workflow view|list`, `gh label list`, `gh search …`,
`gh status`, `gh auth status` (Linh quyết 15/12/2026, dòng H9: người làm cần đọc issue/PR; controller mở rộng 16/12).
`gh api` luôn bị chặn. Một từ sau `gh` không phải lệnh gh đã biết (chữ thường như `gh fix`) cho qua: gh tự báo lệnh lạ,
còn alias và extension (`gh alias set`, `gh extension install`) đã bị chặn. Xét MỌI lần `gh` trong lệnh, không chỉ lần
đầu (`gh pr list; gh pr merge 2` bị chặn). Chuyển hướng của bash (`2>/dev/null`, `2>&1`, `&>x`, `<<<x`, …) bị bỏ qua khi
tìm lệnh con, động từ và `push`, vì bash bỏ nó khỏi argv (`gh 2>&1 pr merge 1` chạy `gh pr merge 1`); đích có ngoặc hay
`$` thì không đọc được và bị chặn trước lệnh con. Giữa `gh` và lệnh con ngoài chuyển hướng chỉ được có bộ chọn repo/host
đúng dạng (`-R x`, `-Rx`, `--repo x`, `--repo=x`, `--hostname x`, `--hostname=x`, `x` không có ngoặc, `$`, dấu huyền,
`(`, `)`, `;`, ngoặc nhọn hay `*?[`); mọi tuỳ chọn khác ở đó bị chặn (`gh -b x pr merge 1`: cobra bỏ qua giá trị của tuỳ
chọn lạ rồi tìm lệnh con thật), trừ `gh --version`/`gh --help` khi không còn gì sau. Từ ở chỗ lệnh con có ngoặc nhọn hay
`*?[` bị chặn (`gh {pr,merge} 1`). Từ ngay sau lệnh con phải bắt đầu bằng một động từ đọc, theo sau là hết chuỗi, khoảng
trắng hay một dấu như `,` `.` `;` `)` `:` (`view,` trong lời commit là `view`), hay một dấu ngoặc mà sau nó là khoảng
trắng, `)` hay hết chuỗi (`-m "đọc bằng gh issue view"`), hay `'s` (`view's`); theo sau là chữ/số/`_`/`-`, dấu huyền,
`$`, `\\` hay ngoặc dính thêm chữ thì không (`viewer`, `view-x`, `view'x'`, `view$(…)`). Thiếu từ, hay từ bắt đầu bằng
`-` (`gh issue --repo x view`): chặn. Sau một động từ đọc, việc tìm `gh` đi tiếp ngay sau động từ, nên `gh issue view;gh
issue close 1` vẫn bị chặn ở lần `gh` sau. Hook quét cả chữ trong ngoặc và thân heredoc (chạy được qua `bash -c`), nên
lời commit nhắc một lệnh ghi cũng bị chặn. Chỉ thư viện chuẩn. Cổng chạy lệnh đặt hook này trong `--settings` của phiên
(`hostexec.SETTINGS_JSON`); Task 7 cài tệp vào `STATE/run/hooks/`, nơi hộp không thấy.

LỚP NÀY LÁCH ĐƯỢC, KHÔNG PHẢI RANH GIỚI. Người làm chạy bằng uid của Linh: nó viết được một script gọi `git push`, dùng
`git "push"`, `$(echo git) push`, một alias git, Python, hay `curl` tới API của GitHub; nó cũng sửa được tệp này. Ghép
từ của gh/git bằng ngoặc, ngoặc nhọn hay `\\` (`gh p"r" merge`, `{gh,pr,merge}`, `gh\\ pr merge` qua `eval`, `git -c x
'push'`) vẫn lọt, cùng loại với `git "push"`: ngoài phạm vi. Hook chỉ chặn lệnh gõ thẳng, do nhầm. Phát hiện chắc chắn
(sau khi đã xảy ra) nằm ở `finalize` (`remote_refs_changed`). Lớp `remote.origin.pushurl` trong môi trường của phiên
cũng lách được như vậy.

Hợp đồng của Claude Code (docs code.claude.com/docs/en/hooks, đọc 15/12/2026): JSON của lời gọi công cụ đến trên
stdin (`tool_name`, `tool_input.command`); thoát 2 là chặn, chữ trên stderr là lý do Claude thấy; thoát 0 không in gì
là không quyết định (luồng quyền thường đi tiếp). Hook đặt `onFailure: "block"`, nên hook hỏng cũng chặn.
"""
import json
import re
import sys

# Một từ "trơn": không khoảng trắng, ngoặc, `$`, dấu huyền, `();&|<>`, `\`, ngoặc nhọn hay ký tự khớp tên tệp (`*?[`).
_PLAIN = r"[^\s'\"$`();&|<>\\{}*?\[]"
# Chuyển hướng của bash (`2>x`, `2>&1`, `&>x`, `>>x`, `>|x`, `<x`, `<<<x`, `<<x`, `<&-`): bash bỏ nó khỏi argv dù nó
# đứng ở đâu, nên `gh 2>&1 pr merge 1` chạy `gh pr merge 1`. Hook bỏ qua nó khi tìm lệnh con, động từ và `push`. Đích
# phải là từ trơn; đích có ngoặc hay `$` (`2>"$LOG"`) không đọc được, nên trước lệnh con thì chặn (`BAD_REDIR`).
_REDIR = (r"\s*\d*(?:[<>]&(?:\d+-?|-)(?![^\s;&|()])"
          r"|(?:&>>?|>>|>\||>&|<<<|<<-?|<>|[<>])\s*" + _PLAIN + r"+)")
REDIR = re.compile(_REDIR)
BAD_REDIR = re.compile(r"\s*(\d*(?:&>|[<>]))")

# git: giữa `git` và lệnh con chỉ được có tuỳ chọn của git (`-C <dir>`, `-c <k=v>`, `--git-dir <dir>`, `--no-pager`, …)
# và chuyển hướng, nên `git stash push` hay `git log --grep push` không bị chặn. Giá trị có thể nằm trong ngoặc
# (`-c 'core.sshCommand=ssh -i k'`, `-c x='a b'`). Giá trị của tuỳ chọn nhận giá trị không bắt đầu bằng `-`, và mỗi
# mảnh của một từ bắt đầu bằng một ký tự khác nhau, nên mỗi từ chỉ có một cách khớp; mỗi vòng là nhóm nguyên tử và vòng
# lặp không nhả (`*+`), nên mẫu không quay lui (đo trước vòng 3: 34 từ `-C` mất 2,7 giây). Gán biến môi trường đứng
# trước (`FOO=1 git push`) khớp vì mẫu tìm ở mọi chỗ. Bị chặn: `push`, `send-pack`, `http-push`, `subtree push`,
# `lfs push` (tuỳ chọn giữa `subtree`/`lfs` và `push` được bỏ qua như trên).
_PIECES = r"(?:'[^']*'|\"[^\"]*\"|[^\s'\"])"
_VALUE = r"\s+(?=[^\s-])" + _PIECES + "+"


def _opts(with_value: str) -> str:
    return r"(?:(?>\s+(?:" + with_value + ")" + _VALUE + r"|\s+-" + _PIECES + "*|" + _REDIR + "))*+"


_GIT_VALUED = r"-[Cc]|--(?:git-dir|work-tree|namespace|config-env|exec-path|attr-source)"
GIT_PUSH = re.compile(r"(?<![\w-])git" + _opts(_GIT_VALUED)
                      + r"\s+(push|send-pack|http-push|subtree" + _opts(r"-[Pmb]|--(?:prefix|message|onto|branch)")
                      + r"\s+push|lfs" + _opts("(?!)") + r"\s+push)(?![\w-])")

# gh: một lần `gh` là từ trọn vẹn `gh` theo sau là khoảng trắng, `<`, `>` hay `&`. Sau nó: bộ chọn đúng dạng (`-R x`,
# `-Rx`, `--repo x`, `--repo=x`, `--hostname x`, `--hostname=x`, `x` là từ trơn) và chuyển hướng, rồi một từ (`WORD`,
# dừng ở khoảng trắng, `;&|()<>` và dấu huyền). Từ đó bắt đầu bằng `-`: tuỳ chọn khác trước lệnh con, chặn (cobra bỏ
# qua giá trị của tuỳ chọn lạ rồi tìm lệnh con thật: `gh -b x pr merge 1`), trừ `--version`/`--help` khi không còn gì
# sau. Có ngoặc nhọn hay `*?[`: bash dựng ra lệnh con khác (`gh {pr,merge} 1`), chặn. Là một lệnh gh đã biết (`KNOWN`):
# chỉ qua khi theo sau là một động từ đọc trong `GH_READS` (hay lệnh nằm trong `GH_FREE`); `api` không bao giờ qua.
# Từ khác (chữ thường như `gh fix`): cho qua, gh tự báo "unknown command" (alias và extension bị chặn ở trên). Mỗi lần
# `gh` được xét riêng; tìm tiếp ngay sau dãy bộ chọn hay ngay sau động từ đọc, nên mỗi ký tự chỉ được quét một số lần
# có hạn.
_SEL_VALUE = r"[^\s'\"$`();&|<>\\{}*?\[=-]" + _PLAIN + r"*(?=[\s<>]|$)"   # không bắt đầu bằng `-` hay `=` (`-R=x`)
GH_AT = re.compile(r"(?<![\w-])gh(?=[\s<>&])")
SELECTOR = re.compile(r"\s+(?:-R\s+|-R|--repo(?:\s+|=)|--hostname(?:\s+|=))" + _SEL_VALUE)
WORD = re.compile(r"\s+([^\s;&|()<>`]+)")
KNOWN = ("auth browse codespace discussion gist issue org pr project release repo skill cache run workflow co "
         "agent-task alias api attestation completion config copilot event extension gpg-key label licenses preview "
         "ruleset search secret ssh-key status variable").split()                       # gh 2.107
SUB = re.compile(r"(" + "|".join(sorted(KNOWN, key=len, reverse=True)) + r")(?![\w-])")
GLOB = re.compile(r"[{}*?\[]")
FLAG = re.compile(r"-+[^-='\"$`\\]*")                         # tên tuỳ chọn để in: `-b"x` → `-b`, `--body=x` → `--body`
BARE_FLAG = re.compile(r"--(?:version|help)(?=[ \t]*(?:$|[\n;&|)])|['\"](?:[\s)]|$))")
GH_READS = {"issue": {"view", "list", "status"}, "pr": {"view", "list", "diff", "checks", "status"},
            "repo": {"view", "list"}, "release": {"view", "list"}, "run": {"view", "list"},
            "workflow": {"view", "list"}, "label": {"list"}, "auth": {"status"}}    # `api` không có: ghi được bằng -X/-f
GH_FREE = {"search", "status"}                                # `gh search …`, `gh status`: chỉ đọc, không cần động từ
# Động từ đọc ở đầu từ, theo sau không là chữ/số/`_`/`-`, dấu huyền, `$` hay `\`; ngoặc đơn/kép chỉ được khi sau nó là
# khoảng trắng, `)` hay hết chuỗi, hay là `'s` hết từ (`-m "đọc bằng gh issue view"`, `gh pr view's output` qua;
# `view'x'`, `view""`, `view"x"gh …` không). Dính thêm gì thì gh chỉ thấy một lệnh lạ (`views`), không phải lệnh ghi.
_END = r"(?![\w'\"`$\\-])"
READ_VERB = {sub: re.compile(r"(?:" + "|".join(sorted(verbs)) + r")(?![\w`$\\-]|\"(?![\s)]|$)|'(?![\s)]|$|s" + _END
                             + "))") for sub, verbs in GH_READS.items()}
REASON = ("Blocked by the agent bridge: {what} is not allowed in this session. This run must not push or write to "
          "GitHub; leave the work as local commits on the run branch. Only these read-only gh commands are allowed: "
          "gh issue view|list|status, gh pr view|list|diff|checks|status, gh repo view|list, gh release view|list, "
          "gh run view|list, gh workflow view|list, gh label list, gh search ..., gh status, gh auth status "
          "(with the verb right after the subcommand and nothing before the subcommand except -R/--repo/--hostname "
          "with a plain value; put -R/--repo after the verb instead, e.g. gh pr view 1 --repo \"$R\"; `gh api` is "
          "never allowed). The hook also reads quoted text and heredocs, so a commit message that names a gh write "
          "command is blocked too: reword the message, or write it to a file with the Write tool (not a Bash "
          "heredoc, which the hook also reads) and commit with `git commit -F <file>`; this does not make the denied "
          "command itself allowed.")


def _skip(command: str, i: int, selectors: bool) -> tuple[int, str]:
    """Bỏ qua chuyển hướng (và bộ chọn nếu `selectors`) bắt đầu ở `i`; trả vị trí sau đó và bộ chọn đầu tiên ("" khi
    không có). Mỗi vòng ăn ít nhất một ký tự không phải khoảng trắng."""
    first = ""
    while True:
        m = (SELECTOR.match(command, i) if selectors else None) or REDIR.match(command, i)
        if m is None:
            return i, first
        if not first and m.re is SELECTOR:
            first = m.group().split()[0]
        i = m.end()


def denied(command: str) -> str:
    """Điều bị cấm đầu tiên tìm thấy, đã có dấu huyền để in (`` `git push` ``, `` `gh api` ``, `` `gh issue comment` ``,
    `` `gh -b` before the subcommand ``, `` `gh issue` `` khi thiếu động từ, …), hoặc "" khi không có. Bỏ trước các cặp
    `\\` + xuống dòng (nối dòng của shell), không thì `gh \\<xuống dòng> pr merge` và `git \\<xuống dòng> push` lọt vì
    `\\` không phải khoảng trắng."""
    command = command.replace("\\\n", "")
    if git := GIT_PUSH.search(command):
        words = git.group(1).split()                          # `push`, `send-pack`, `subtree -P x push`, …
        return f"`git {words[0]}{' push' if len(words) > 1 else ''}`"
    pos = 0
    while at := GH_AT.search(command, pos):
        i, sel = _skip(command, at.end(), selectors=True)
        if bad := BAD_REDIR.match(command, i):               # chuyển hướng không đọc được (`2>"$LOG"`, `<(…)`)
            return f"`gh {bad.group(1)}` before the subcommand"
        word = WORD.match(command, i)
        if word is None:
            if sel:                                           # `gh -R o/r` rồi hết: không tới lệnh con nào
                return f"`gh {sel}` before the subcommand"
            pos = at.end()
            continue
        token = word.group(1)
        if token.startswith("-"):
            if BARE_FLAG.match(command, word.start(1)):        # `gh --version`, `gh --help` và không gì sau
                pos = word.start(1) + 2
                continue
            return f"`gh {FLAG.match(token).group()}` before the subcommand"
        if GLOB.search(token):                                # `gh {pr,merge} 1`, `gh p[r] merge 1`
            return f"`gh {token}`"
        sub = SUB.match(token)
        if sub is None:                                       # không phải lệnh gh đã biết: chữ thường
            pos = i
            continue
        sub = sub.group(1)
        if sub in GH_FREE:
            pos = word.start(1) + len(sub)
            continue
        j, _ = _skip(command, word.start(1) + len(sub), selectors=False)
        after = WORD.match(command, j)                        # `2>"$x"` hay `<x"y"`: không có từ, chặn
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
