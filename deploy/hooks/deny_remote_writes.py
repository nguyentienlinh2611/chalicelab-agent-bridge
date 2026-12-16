#!/usr/bin/python3 -I
"""Hook PreToolUse (matcher `Bash`) của phiên người làm `host`: từ chối lệnh Bash có `git push`, `git send-pack`, `git
http-push`, `git subtree push`, `git lfs push`, và với `gh` thì dùng danh sách cho phép: mọi lệnh gh đã biết (danh sách
lệnh gốc của gh 2.107 trong `KNOWN`, kể cả alias dựng sẵn như `gh cs`, `gh ext`, `gh agent`, `gh skills`) bị chặn, trừ
`gh issue view|list|status`, `gh pr view|list|diff|checks|status|checkout`, `gh repo view|list|clone`, `gh release
view|list`, `gh run view|list|watch|download`, `gh workflow view|list`, `gh label list`, `gh search …`, `gh status`,
`gh auth status` không có `-t`/`--show-token` (Linh quyết 15/12/2026, dòng H9: người làm cần đọc issue/PR; controller
mở rộng 16/12; `checkout`, `clone`, `watch`, `download` chỉ ghi máy này). Lệnh gh hay lệnh đẩy git kết thúc bằng
`--help`/`-h` chỉ in trợ giúp, nên qua: với gh, từ trước nó không phải tuỳ chọn, không có `--`/`--end-of-options`,
không chuyển hướng hay ngoặc (`gh pr merge 1 --help`), trừ `gh api`, `gh extension`, `gh copilot`; với git, `--help`
(hay `-h`, trừ `http-push`) phải là từ duy nhất sau lệnh đẩy (`git push --help`; `git push origin -h` bị chặn). `gh api` luôn bị chặn. Một từ sau `gh` không phải lệnh gh đã biết (chữ thường như `gh fix`) cho qua: gh tự báo lệnh lạ,
còn alias và extension (`gh alias set`, `gh extension install`) đã bị chặn. Xét MỌI lần `gh` trong lệnh, không chỉ lần
đầu (`gh pr list; gh pr merge 2` bị chặn). Chuyển hướng của bash (`2>/dev/null`, `2>&1`, `&>x`, `<<<x`, …) bị bỏ qua khi
tìm lệnh con, động từ và `push`, vì bash bỏ nó khỏi argv (`gh 2>&1 pr merge 1` chạy `gh pr merge 1`); đích có ngoặc hay
`$` thì không đọc được và bị chặn trước lệnh con (trước `push` cũng vậy). Từ có `$` hay dấu huyền trước lệnh con
(`gh $X pr merge`, `gh $(true) pr merge`, `git $X push`, `git -C x $X push`) có thể nở thành tuỳ chọn hay thành không
gì, nên bị chặn; từ ở chỗ lệnh con của gh có ngoặc hay `\\` cũng vậy (`gh '' pr merge`, `gh '-R' o/r pr merge`,
`gh p"r" merge`), trừ một ngoặc ở cuối từ (ngoặc ngoài đóng lại: `-m "gh fix"`). Với git, từ có ngoặc hay `\\` mà bỏ
chúng đi thì bắt đầu bằng `-` là tuỳ chọn (`git '--no-pager' push`, `git "-C" x push`); khi lượt tìm `push` dừng ở một
từ có ngoặc, hay sau một giá trị có `$(`/`$'` (cách tách từ có thể sai: `git -C "$(echo "a b")" push`), hook tìm
`push`/`send-pack`/`http-push` ở phần còn lại của dòng và chặn nếu thấy (chặn thừa hơn bỏ lọt). Giữa `gh` và lệnh con
ngoài chuyển hướng chỉ được có bộ chọn repo/host
đúng dạng (`-R x`, `-Rx`, `--repo x`, `--repo=x`, `--hostname x`, `--hostname=x`, `x` không có ngoặc, `$`, dấu huyền,
`(`, `)`, `;`, ngoặc nhọn hay `*?[`); mọi tuỳ chọn khác ở đó bị chặn (`gh -b x pr merge 1`: cobra bỏ qua giá trị của tuỳ
chọn lạ rồi tìm lệnh con thật), trừ `gh --version`/`gh --help` khi không còn gì sau. Từ ở chỗ lệnh con có ngoặc nhọn hay
`*?[` bị chặn (`gh {pr,merge} 1`). Từ ngay sau lệnh con phải bắt đầu bằng một động từ đọc, theo sau là hết chuỗi, khoảng
trắng hay một dấu như `,` `.` `;` `)` `:` (`view,` trong lời commit là `view`), hay một dấu ngoặc mà sau nó là khoảng
trắng, `)` hay hết chuỗi (`-m "đọc bằng gh issue view"`), hay `'s` (`view's`); theo sau là chữ/số/`_`/`-`, dấu huyền,
`$`, `\\` hay ngoặc dính thêm chữ thì không (`viewer`, `view-x`, `view'x'`, `view$(…)`). Thiếu từ, hay từ bắt đầu bằng
`-` (`gh issue --repo x view`): chặn. Sau một động từ đọc, việc tìm `gh` đi tiếp ngay sau động từ, nên `gh issue view;gh
issue close 1` vẫn bị chặn ở lần `gh` sau. Hook quét cả chữ trong ngoặc và thân heredoc (chạy được qua `bash -c`), nên
lời commit nhắc một lệnh ghi (hay một lệnh gh đã biết theo sau là chữ thường: `-m "fix gh run parsing"`) cũng bị chặn.
Hook chỉ xét git và gh: lệnh ghi của `kubectl` nằm ngoài phạm vi (cụm máy dựa vào profile và chế độ `auto`). Quét tuyến
tính: mỗi lần `gh`/`git` đi tiếp từ chỗ đã dừng, và lượt tìm `push` nhớ các ranh giới từ đã xét. Chỉ thư viện chuẩn. Cổng chạy lệnh đặt hook này trong `--settings` của phiên
(`hostexec.SETTINGS_JSON`); Task 7 cài tệp vào `STATE/run/hooks/`, nơi hộp không thấy.

LỚP NÀY LÁCH ĐƯỢC, KHÔNG PHẢI RANH GIỚI. Người làm chạy bằng uid của Linh: nó viết được một script gọi `git push`, dùng
`git "push"`, `$(echo git) push`, một alias git, Python, hay `curl` tới API của GitHub; nó cũng sửa được tệp này. Ghép
tên lệnh gh/git (`"gh" pr merge`, `{gh,pr,merge}`, `gh\\ pr merge` qua `eval`, `$(echo git) push`) vẫn lọt: ngoài
phạm vi. Hook chỉ chặn lệnh gõ thẳng, do nhầm. Phát hiện chắc chắn
(sau khi đã xảy ra) nằm ở `finalize` (`remote_refs_changed`). Lớp `remote.origin.pushurl` trong môi trường của phiên
cũng lách được như vậy.

Hợp đồng của Claude Code (docs code.claude.com/docs/en/hooks, đọc 15/12/2026): JSON của lời gọi công cụ đến trên
stdin (`tool_name`, `tool_input.command`); thoát 2 là chặn, chữ trên stderr là lý do Claude thấy; thoát 0 không in gì
là không quyết định (luồng quyền thường đi tiếp). Hook đặt `onFailure: "block"`, nên hook hỏng cũng chặn.
"""
import bisect
import json
import re
import sys

# Một từ "trơn": không khoảng trắng, ngoặc, `$`, dấu huyền, `();&|<>`, `\`, ngoặc nhọn hay ký tự khớp tên tệp (`*?[`).
_PLAIN = r"[^\s'\"$`();&|<>\\{}*?\[]"
# Chuyển hướng của bash (`2>x`, `2>&1`, `&>x`, `>>x`, `>|x`, `<x`, `<<<x`, `<<x`, `<&-`): bash bỏ nó khỏi argv dù nó
# đứng ở đâu, nên `gh 2>&1 pr merge 1` chạy `gh pr merge 1`. Hook bỏ qua nó khi tìm lệnh con, động từ và `push`. Với
# gh, đích phải là từ trơn; đích có ngoặc hay `$` (`2>"$LOG"`) không đọc được, nên trước lệnh con thì chặn
# (`BAD_REDIR`). Với git, đích nào cũng được bỏ qua (`GIT_REDIR`), nên `git 2>"$LOG" push` vẫn thấy `push`.
_REDIR = (r"\s*\d*(?:[<>]&(?:\d+-?|-)(?![^\s;&|()])"
          r"|(?:&>>?|>>|>\||>&|<<<|<<-?|<>|[<>])\s*" + _PLAIN + r"+)")
REDIR = re.compile(_REDIR)
BAD_REDIR = re.compile(r"\s*(\d*(?:&>|[<>]))")

# git: giữa `git` và lệnh con chỉ được có tuỳ chọn của git (`-C <dir>`, `-c <k=v>`, `--git-dir <dir>`, `--no-pager`, …),
# chuyển hướng (đích đọc được hay không: `2>/dev/null`, `2>"$LOG"`) và từ có `$` hay dấu huyền (`$X`, `$(…)`, `` `…` ``:
# có thể nở thành `-C x` hay thành không gì), nên `git stash push` hay `git log --grep push` không bị chặn mà
# `git $X push` thì có. Giá trị có thể nằm trong ngoặc (`-c 'core.sshCommand=ssh -i k'`) hay có `\` (`-C a\ b`). Bị chặn:
# `push`, `send-pack`, `http-push`, `subtree push`, `lfs push` (tuỳ chọn giữa `subtree`/`lfs` và `push` được bỏ qua như
# trên), trừ khi lệnh kết thúc bằng `--help`/`-h` (xem `_help_tail`). Quét bằng tay từng từ, mỗi chỗ ranh giới giữa hai
# từ chỉ được xét một lần cho mỗi trạng thái (`seen`): một `git` nằm trong giá trị (`-C git -C git …`) bắt đầu ở đúng
# một ranh giới đã quét, nên kết quả từ đó đã biết (không có push). Nhờ vậy cả lượt quét tuyến tính.
_PIECE = r"""(?:'[^']*'|"(?:[^"\\]|\\.)*+"|\$\([^()]*\)|`[^`]*`|\\.|[^\s'"`\\])"""
_GWORD = "(?:" + _PIECE + ")++"
GIT_AT = re.compile(r"(?<![\w-])git(?=[\s<>&])")
GIT_VALUED_NAMES = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--exec-path",
                    "--attr-source", "--shallow-file", "--super-prefix"}
SUB_VALUED_NAMES = {"-P", "-m", "-b", "--prefix", "--message", "--onto", "--branch"}
GIT_VALUED = re.compile(r"\s+(?:" + "|".join(sorted(GIT_VALUED_NAMES)) + r")(?=\s)\s+(?=[^\s-])" + _GWORD)
SUB_VALUED = re.compile(r"\s+(?:" + "|".join(sorted(SUB_VALUED_NAMES)) + r")(?=\s)\s+(?=[^\s-])" + _GWORD)
UNQUOTE = re.compile(r"[\\'\"]")
# Giá trị có `$(` hay `$'` (`-C "$(echo "a b")"`, `-C $'a\' b'`) hay ngoặc lẻ: cách tách từ ở trên có thể sai, nên khi
# lượt quét dừng mà chưa gặp lệnh đẩy thì tìm lệnh đẩy ở phần còn lại của dòng (`MURKY_PUSH`); chặn thừa hơn bỏ lọt.
MURKY = re.compile(r"\$[(']")
STOP_QUOTE = re.compile(r"\s*\S*['\"]")
MURKY_PUSH = re.compile(r"(?<![^\s'\"])(push|send-pack|http-push)(?![\w-])")
GIT_OPT = re.compile(r"\s+-" + _PIECE + "*+")
GIT_REDIR = re.compile(r"\s*\d*(?:[<>]&(?:\d+-?|-)(?![^\s;&|()])|(?:&>>?|>>|>\||>&|<<<|<<-?|<>|[<>])\s*" + _GWORD + ")")
GIT_DYN = re.compile(r"\s+(" + _GWORD + ")")                # chỉ tính khi từ có `$` hay dấu huyền
GIT_SUB = re.compile(r"\s+(push|send-pack|http-push|subtree|lfs)(?![\w-])")
GIT_PUSH_WORD = re.compile(r"\s+push(?![\w-])")
# Đuôi trợ giúp: từ ngay sau lệnh con tới hết lệnh (`;&|)`, xuống dòng, hết chuỗi) chỉ gồm từ trơn, từ cuối là `--help`
# hay `-h`, từ trước nó không bắt đầu bằng `-` (không thì `-b --help` cho `--help` làm giá trị của `-b` và lệnh vẫn chạy),
# và không có `--`/`--end-of-options` (sau đó `--help` là đối số). Với git (`only`) đuôi phải đúng một từ. `#` không phải chữ trơn (`… # --help` là chú thích).
_TAIL = re.compile(r"(?:[ \t]+[\w./:@%+,=-]+)*+[ \t]*(?=$|[\n;&|)])")


def _help_tail(command: str, i: int, only: tuple[str, ...] = ()) -> int | None:
    """Vị trí hết lệnh khi lệnh từ `i` là một đuôi trợ giúp (`gh pr merge 1 --help`, `git push -h`), không thì None.
    `only`: đuôi phải đúng một từ trong đó (git: `--help`/`-h` chỉ là trợ giúp khi là từ duy nhất sau lệnh con)."""
    m = _TAIL.match(command, i)
    if m is None:
        return None
    words = m.group().split()
    if only:
        return m.end() if len(words) == 1 and words[0] in only else None
    if words and words[-1] in ("--help", "-h") and "--" not in words and "--end-of-options" not in words and (
            len(words) == 1 or not words[-2].startswith("-")):
        return m.end()
    return None


def _git_steps(command: str, i: int, valued: re.Pattern | None) -> int | None:
    """Một bước qua tuỳ chọn, chuyển hướng hay từ động bắt đầu ở `i`; vị trí sau nó, hay None. Từ có ngoặc hay `\\`
    mà bỏ chúng đi thì bắt đầu bằng `-` (`'--no-pager'`, `"-C" x`) cũng là tuỳ chọn; nếu là tên tuỳ chọn có giá trị
    thì từ sau là giá trị của nó."""
    for rx in (valued, GIT_OPT, GIT_REDIR):
        if rx is not None and (m := rx.match(command, i)):
            return m.end()
    if m := GIT_DYN.match(command, i):
        if "$" in m.group(1) or "`" in m.group(1):
            return m.end()
        bare = UNQUOTE.sub("", m.group(1))
        if bare.startswith("-"):
            if (valued is GIT_VALUED and bare in GIT_VALUED_NAMES or valued is SUB_VALUED and bare in SUB_VALUED_NAMES) \
                    and (v := GIT_DYN.match(command, m.end())):
                return v.end()
            return m.end()
    return None


def _git_push(command: str) -> str:
    """Lệnh đẩy git đầu tiên, đã có dấu huyền (`` `git push` ``, `` `git subtree push` ``), hay ""."""
    seen: set[tuple[str, int]] = set()
    pos = searched = 0                                         # `searched`: dòng đã tìm `MURKY_PUSH` tới đó, không thấy
    murky: list[int] | None = None                             # vị trí mọi `$(`/`$'`, tính một lần khi cần
    while at := GIT_AT.search(command, pos):
        pos, i = at.end(), at.end()
        while ("git", i) not in seen:
            seen.add(("git", i))
            if sub := GIT_SUB.match(command, i):
                name, i = sub.group(1), sub.end()
                if name in ("subtree", "lfs"):                 # tuỳ chọn của subtree/lfs rồi `push`
                    while (name, i) not in seen:
                        seen.add((name, i))
                        if push := GIT_PUSH_WORD.match(command, i):
                            i = push.end()
                            name += " push"
                            break
                        if (i := _git_steps(command, i, SUB_VALUED if name == "subtree" else None)) is None:
                            break
                    else:
                        break
                    if not name.endswith(" push"):
                        break
                if (end := _help_tail(command, i, ("--help",) if name == "http-push" else ("--help", "-h"))) is not None:
                    pos = end                                  # `git push --help`: chỉ in trợ giúp
                    break
                return f"`git {name}`"
            if (j := _git_steps(command, i, GIT_VALUED)) is None:
                if murky is None:
                    murky = [m.start() for m in MURKY.finditer(command)]
                k = bisect.bisect_left(murky, at.end())
                if i >= searched and (k < len(murky) and murky[k] < i or STOP_QUOTE.match(command, i)):
                    eol = command.find("\n", i)
                    searched = eol if eol >= 0 else len(command)
                    if push := MURKY_PUSH.search(command, i, searched):
                        return f"`git {push.group(1)}`"
                break
            i = j
    return ""


# gh: một lần `gh` là từ trọn vẹn `gh` theo sau là khoảng trắng, `<`, `>` hay `&`. Sau nó: bộ chọn đúng dạng (`-R x`,
# `-Rx`, `--repo x`, `--repo=x`, `--hostname x`, `--hostname=x`, `x` là từ trơn) và chuyển hướng, rồi một từ (`WORD`,
# dừng ở khoảng trắng, `;&|()<>` và dấu huyền). Từ đó bắt đầu bằng `-`: tuỳ chọn khác trước lệnh con, chặn (cobra bỏ
# qua giá trị của tuỳ chọn lạ rồi tìm lệnh con thật: `gh -b x pr merge 1`), trừ `--version`/`--help` khi không còn gì
# sau. Có `$`, dấu huyền, ngoặc hay `\` (trừ một ngoặc ở cuối từ), hay dính ngay `(` (`gh $X pr merge`, `gh $(true)
# pr merge`, ``gh `x` pr merge``, `gh "$@" pr merge`, `gh '' pr merge`, `gh '-R' o/r …`): từ có thể nở thành `-R o/r`
# hay thành không gì, chặn. Có ngoặc nhọn hay `*?[`: bash dựng ra lệnh
# con khác (`gh {pr,merge} 1`), chặn. Là một lệnh gh đã biết (`KNOWN`, kể cả alias dựng sẵn của gh trong `ALIASES`):
# chỉ qua khi theo sau là một động từ đọc trong `GH_READS` (hay lệnh nằm trong `GH_FREE`), hay khi cả lệnh kết thúc
# bằng `--help`/`-h` (`_help_tail`; không áp cho `api`, `extension`, `copilot`, những lệnh chuyển đối số đi tiếp);
# `api` không bao giờ qua. `gh auth status` có `-t`/`--show-token` (in token ra) tới ranh giới lệnh thật (`_cmd_end`:
# xuống dòng, hay `;&|)` ngoài ngoặc, ngoài `$(…)`, không thuộc chuyển hướng; không xác định được thì tới hết dòng) bị
# chặn. Từ khác (chữ thường như
# `gh fix`): cho qua, gh tự báo "unknown command" (alias và extension bị chặn ở trên). Mỗi lần `gh` được xét riêng; tìm
# tiếp ngay sau dãy bộ chọn, ngay sau động từ đọc hay ngay sau đuôi trợ giúp, nên mỗi ký tự chỉ được quét một số lần
# có hạn.
_SEL_VALUE = r"[^\s'\"$`();&|<>\\{}*?\[=-]" + _PLAIN + r"*(?=[\s<>]|$)"   # không bắt đầu bằng `-` hay `=` (`-R=x`)
GH_AT = re.compile(r"(?<![\w-])gh(?=[\s<>&])")
SELECTOR = re.compile(r"\s+(?:-R\s+|-R|--repo(?:\s+|=)|--hostname(?:\s+|=))" + _SEL_VALUE)
WORD = re.compile(r"\s+([^\s;&|()<>`]+)")
SHOWN = re.compile(r"\s+([^\s;&|<>]+)")                      # từ ở chỗ lệnh con, để xét `$`/dấu huyền và để in
GLUED_PAREN = re.compile(r"[^\s;&|()<>`]+\(")
QUOTED = re.compile(r"[$`'\"\\]")      # từ ở chỗ lệnh con có ngoặc, `\`, `$`, dấu huyền: bash bỏ/nở ra thứ khác, chặn
# Alias dựng sẵn của gh 2.107 (dòng ALIASES của `gh <lệnh> --help`, đọc 16/12/2026): alias → lệnh gốc.
ALIASES = {"cs": "codespace", "skills": "skill", "agent-tasks": "agent-task", "agent": "agent-task",
           "agents": "agent-task", "at": "attestation", "extensions": "extension", "ext": "extension",
           "rs": "ruleset"}
KNOWN = ("auth browse codespace discussion gist issue org pr project release repo skill cache run workflow co "
         "agent-task alias api attestation completion config copilot event extension gpg-key label licenses preview "
         "ruleset search secret ssh-key status variable").split() + list(ALIASES)       # gh 2.107
HELP_NEVER = {"api", "extension", "extensions", "ext", "copilot"}  # `--help` có thể chỉ là đối số chuyển đi tiếp
SUB = re.compile(r"(" + "|".join(sorted(KNOWN, key=len, reverse=True)) + r")(?![\w-])")
GLOB = re.compile(r"[{}*?\[]")
FLAG = re.compile(r"-+[^-='\"$`\\]*")                         # tên tuỳ chọn để in: `-b"x` → `-b`, `--body=x` → `--body`
BARE_FLAG = re.compile(r"--(?:version|help)(?=[ \t]*(?:$|[\n;|)]|&(?!>))|['\"](?:[\s)]|$))")
GH_READS = {"issue": {"view", "list", "status"}, "pr": {"view", "list", "diff", "checks", "status", "checkout"},
            "repo": {"view", "list", "clone"}, "release": {"view", "list"},
            "run": {"view", "list", "watch", "download"}, "workflow": {"view", "list"}, "label": {"list"},
            "auth": {"status"}}                               # `api` không có: ghi được bằng -X/-f
GH_FREE = {"search", "status"}                                # `gh search …`, `gh status`: chỉ đọc, không cần động từ
# Động từ đọc ở đầu từ, theo sau không là chữ/số/`_`/`-`, dấu huyền, `$` hay `\`; ngoặc đơn/kép chỉ được khi sau nó là
# khoảng trắng, `)` hay hết chuỗi, hay là `'s` hết từ (`-m "đọc bằng gh issue view"`, `gh pr view's output` qua;
# `view'x'`, `view""`, `view"x"gh …` không). Dính thêm gì thì gh chỉ thấy một lệnh lạ (`views`), không phải lệnh ghi.
_END = r"(?![\w'\"`$\\-])"
# Ranh giới lệnh cho `gh auth status`: xuống dòng, hay `;&|)` ngoài ngoặc, ngoài `$(…)` và không thuộc chuyển hướng.
_BWORD = r"""(?:'[^']*'|"(?:[^"\\]|\\.)*+"|\$\([^()]*\)|`[^`]*`|\\.|[^\s'"`\\;&|()<>])++"""
B_REDIR = re.compile(r"\d*(?:[<>]&(?:\d+-?|-)|(?:&>>?|>>|>\||>&|<<<|<>|[<>])[ \t]*" + _BWORD + ")")
B_WORD = re.compile(_BWORD)
B_SPACE = re.compile(r"[ \t]*")
SHOW_TOKEN = re.compile(r"(?<![^\s'\"(`])(--show-token|-[A-Za-z]*t[A-Za-z]*)")   # `gh auth status -t`: in token ra
READ_VERB = {sub: re.compile(r"(?:" + "|".join(sorted(verbs)) + r")(?![\w`$\\-]|\"(?![\s)]|$)|'(?![\s)]|$|s" + _END
                             + "))") for sub, verbs in GH_READS.items()}
REASON = ("Blocked by the agent bridge: {what} is not allowed in this session. This run must not push or write to "
          "GitHub; leave the work as local commits on the run branch. Only these read-only gh commands are allowed: "
          "gh issue view|list|status, gh pr view|list|diff|checks|status|checkout, gh repo view|list|clone, "
          "gh release view|list, gh run view|list|watch|download, gh workflow view|list, gh label list, "
          "gh search ..., gh status, gh auth status without -t/--show-token, any gh command ending in --help or -h, "
          "and git push --help or git push -h with nothing else after push (or use git help <cmd>) "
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


def _cmd_end(command: str, i: int) -> int:
    """Ranh giới lệnh đầu tiên từ `i`; không xác định được (ngoặc lẻ, `(`, `$(` lồng) thì hết dòng."""
    while True:
        i = B_SPACE.match(command, i).end()
        if i == len(command) or command[i] == "\n" or (command[i] in ";&|)" and not B_REDIR.match(command, i)):
            return i
        if m := B_REDIR.match(command, i) or B_WORD.match(command, i):
            i = m.end()
            continue
        eol = command.find("\n", i)
        return eol if eol >= 0 else len(command)


def denied(command: str) -> str:
    """Điều bị cấm đầu tiên tìm thấy, đã có dấu huyền để in (`` `git push` ``, `` `gh api` ``, `` `gh issue comment` ``,
    `` `gh -b` before the subcommand ``, `` `gh issue` `` khi thiếu động từ, …), hoặc "" khi không có. Bỏ trước các cặp
    `\\` + xuống dòng (nối dòng của shell), không thì `gh \\<xuống dòng> pr merge` và `git \\<xuống dòng> push` lọt vì
    `\\` không phải khoảng trắng."""
    command = command.replace("\\\n", "")
    if git := _git_push(command):
        return git
    pos = clean = 0
    while at := GH_AT.search(command, pos):
        i, sel = _skip(command, at.end(), selectors=True)
        if bad := BAD_REDIR.match(command, i):               # chuyển hướng không đọc được (`2>"$LOG"`, `<(…)`)
            return f"`gh {bad.group(1)}` before the subcommand"
        shown = SHOWN.match(command, i)
        if shown and not shown.group(1).startswith("-") and (     # một ngoặc ở cuối từ là ngoặc ngoài đóng lại
                QUOTED.search(shown.group(1)[:-1] if shown.group(1)[-1] in "'\"" else shown.group(1))
                or GLUED_PAREN.match(shown.group(1))):
            return f"`gh {shown.group(1)}`"                    # `gh $X pr merge 1`, `gh '' pr …`, `gh '-R' o/r …`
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
            if sub not in HELP_NEVER and (end := _help_tail(command, word.start(1) + len(sub))) is not None:
                pos = end                                     # `gh pr merge 1 --help`: chỉ in trợ giúp
                continue
            return f"`gh {sub} {verb}`" if sub != "api" and verb and not verb.startswith("-") else f"`gh {sub}`"
        pos = after.start(1) + read.end()                     # tìm tiếp ngay sau động từ, không phải cuối từ
        if sub == "auth" and pos >= clean:                   # `gh auth status -t`: xét tới hết lệnh, mỗi đoạn một lần
            clean = _cmd_end(command, pos)
            if flag := SHOW_TOKEN.search(command, pos, clean):
                return f"`gh auth status {flag.group(1)}`"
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
