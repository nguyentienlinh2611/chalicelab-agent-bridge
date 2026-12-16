#!/usr/bin/python3 -I
"""Hook PreToolUse (matcher `Bash`) của phiên người làm `host`: từ chối lệnh Bash có `git push`, `git send-pack`, `git
http-push`, `git subtree push`, `git lfs push`, và với `gh` thì dùng danh sách cho phép: mọi lệnh gh đã biết (danh sách
lệnh gốc của gh 2.107 trong `KNOWN`, kể cả alias dựng sẵn như `gh cs`, `gh ext`, `gh agent`, `gh skills`) bị chặn, trừ
`gh issue view|list|status`, `gh pr view|list|diff|checks|status|checkout`, `gh repo view|list|clone`, `gh release
view|list`, `gh run view|list|watch|download`, `gh workflow view|list`, `gh label list`, `gh search …`, `gh status`,
`gh auth status` không có `-t`/`--show-token` (Linh quyết 15/12/2026, dòng H9: người làm cần đọc issue/PR; controller
mở rộng 16/12; `checkout`, `clone`, `watch`, `download` chỉ ghi máy này). `gh api` luôn bị chặn.

Cách đọc lệnh (controller quyết 16/12/2026, vòng sửa 2 của Task 14): lệnh được tách từ bằng `shlex` của thư viện chuẩn
(`posix=True`, `punctuation_chars=True`, `whitespace_split=True`, không có chú thích), nên mỗi từ là từ bash chuyển cho
lệnh sau khi bỏ ngoặc (`-'c'`, `-C''`, `"-C"`, `\\-R`, `"-"t` chỉ là `-c`, `-C`, `-R`, `-t`). Luật nằm trên từ đã bỏ
ngoặc. Một từ "đục" khi phần nguồn của nó có `$`/dấu huyền (nở ra lúc chạy) hay, ngoài ngoặc, ngoặc nhọn, `*?[`
(bash dựng ra từ khác: `git {push,}`); `\\` ngoài ngoặc thì không, vì shlex bỏ nó đúng như bash (`git pu\\sh`).
Ranh giới lệnh là dấu `;`, `&`, `&&`, `||`, `|`, `(`, `)` của shlex và xuống dòng; ở gh, chuyển hướng (`2>&1`, `&>x`,
`<<<x`) được bỏ qua cùng đích của nó, vì bash bỏ nó khỏi argv (`gh 2>&1 pr merge 1` chạy `gh pr merge 1`); ở git thì
bị chặn (xem dưới).

- gh: một từ kết thúc bằng `gh` (`gh`, `/usr/bin/gh`, `X=gh`) mở một lần xét. Sau nó chỉ được có chuyển hướng và bộ
  chọn repo/host với giá trị trơn (`-R x`, `-Rx`, `--repo x`, `--repo=x`, `--hostname x`, `--hostname=x`; giá trị
  không rỗng, không đục, không bắt đầu bằng `-`/`=`), rồi tới lệnh con. Ở chỗ lệnh con: từ đục hay rỗng (`gh $X pr
  merge`, `gh '' pr merge`) bị chặn; tuỳ chọn khác bị chặn (cobra bỏ qua giá trị của tuỳ chọn lạ rồi tìm lệnh con thật:
  `gh -b x pr merge 1`), trừ `gh --version`/`gh --help` khi không còn gì sau; lệnh gh đã biết chỉ qua khi theo sau là
  một động từ đọc (`GH_READS`; sau động từ chỉ được thêm dấu câu `.,:;!?)`), khi là `search`/`status`, hay khi cả lệnh
  kết thúc bằng `--help`/`-h` (từ trơn, từ trước không là tuỳ chọn, không có `--`/`--end-of-options`; không áp cho
  `api`, `extension`, `copilot`). Từ khác (`gh fix`): cho qua, gh tự báo lệnh lạ. `gh auth status` có một từ `-t`,
  `-…t…`, `--show-token…` hay một từ đục (`$'-t'`, `$@-t`) trước ranh giới lệnh kế tiếp bị chặn; khi phần nguồn có
  `$(`, dấu huyền hay `$'` không cân (shlex có thể tách sai), xét tới hết lệnh. Chuyển hướng xen giữa bộ chọn và giá
  trị của nó (`gh -R 2>/dev/null o/r …`) bị chặn.
- git: một từ kết thúc bằng `git` mở một lần xét. Đầu lệnh (từ sau `git` tới lệnh con, và vùng tuỳ chọn của `git
  subtree`/`git lfs`) chặn mặc định (controller quyết, vòng sửa 3): chuyển hướng, từ đục (`$X`, `$@`, `$"…"`, `$'…'`,
  `$(…)`, `$_`, dấu huyền, `<(…)`, ngoặc nhọn, `*?[`, `push$X`), từ shlex có thể tách sai, và `-c help.autocorrect…`
  đều bị chặn. Riêng giá trị của tuỳ
  chọn có giá trị chỉ đường dẫn (`-C`, `--git-dir`, `--work-tree`, `-P`, …; không phải `-c`/`--config-env`) được đục
  khi cả giá trị nằm trong một cặp ngoặc kép và là đúng một phép nở không có ngoặc bên trong (vòng sửa 4: `"$PWD"`,
  `"${DIR}"`, `"$(git rev-parse --show-toplevel)"`); `$DIR` không ngoặc (bash tách từ), `"$@"`, `"$*"`, `"${a[@]}"`,
  `"${!x}"`, `"$(dirname "$0")"`, `"$PWD/.git"` thì không.
  Lệnh con `push`, `send-pack`, `http-push`, `subtree … push`, `lfs … push` bị chặn, trừ khi từ duy nhất sau nó là
  `--help`/`-h` (`http-push`: chỉ `--help`), vì git.c chỉ đổi `git <lệnh> --help` thành `git help <lệnh>` khi `--help`
  đứng ngay sau lệnh, và parse-options chỉ coi `-h` là trợ giúp khi nó đứng một mình. Tuỳ chọn có giá trị của
  `subtree` theo OPTS_SPEC của git-subtree (`-P`, `-b`, `-m`, `--prefix`, `--annotate`, `--branch`, `--onto`,
  `--message`, kể cả viết tắt và chùm `-qP`).
- Mọi từ đều được xét, kể cả từ nằm trong `$(…)`, dấu huyền, `<(…)` hay giá trị mà lần xét một lệnh đã đi qua. Từ có
  tên gh/git dính ngay `$`, dấu huyền hay `(` (`git${IFS}push`, `git$(echo) push`) bị chặn; ở tầng có trình thông dịch
  (`INTERP`: `bash`, `sh`, `eval`, `xargs`, …) tên dính `\\` (`$'git\\tpush'`) hay có ngoặc, `\\`, `$` chen giữa chữ
  (`eval g\\\\it push`) cũng vậy. `GIT_CONFIG_*=` bị chặn. `xargs gh`/`xargs git` không có lệnh con gõ thẳng bị chặn
  (lệnh con đến từ đầu vào). Lệnh có gạch nối của git (`git-push`, `git-send-pack`, `git-http-push`,
  `git-receive-pack`, `git-remote-…`, kể cả `/usr/lib/git-core/git-push`) bị chặn; `git-subtree`/`git-lfs` xét như
  `git subtree`/`git lfs`. `alias X=…` có tên gh/git, `BASH_ALIASES…=`, `hash -p`, và `${…}` mà phần sau tên biến có
  gh/git hay cùng chữ dính hai bên làm thành tên (`${x:- git}`, `${x:-g}it`) bị chặn. Tên ghép bằng phép thay lệnh
  (`g$()it`, ``g``it``) bị chặn ở mọi tầng. Mẫu extglob (`@(`, `+(`, `!(`, `?(`, `*(` dính liền: `git @(push)`,
  `/usr/bin/@(git)`) khi chữ có tên gh/git hay nhắc `extglob`, ngoài `$((…))`/`((…))`, và mẫu glob khớp được tên gh/git
  (`/usr/bin/g[i]t`, `git-pus?`, ít nhất hai phần tử không phải `*`/`?`) bị chặn.
- Mỗi chữ được xét theo nhiều cách đọc, chặn khi một cách bị chặn (vòng sửa 4): có `\\` + xuống dòng thì xét cả bản nối
  (bash nối dòng) lẫn bản không nối (bash không nối sau `\\\\`, trong chú thích `#…\\`, trong ngoặc đơn); có `$'…'` hay
  `$"…"` thì xét thêm bản đã giải (`$'\\x67it' push` là `git push`, `g$''it` là `git`); chữ trong ngoặc ở tầng có trình
  thông dịch xét thêm bản đã giải lối thoát kiểu `printf` (`\\n`, `\\t`, `\\x67`) và bản đã bỏ lối thoát ngoặc kép
  (`\\$` → `$`); `$'…'` còn được giải trên chữ thô bất kể ngoặc (vòng sửa 5). Bash nối `\\` + xuống dòng từng chỗ
  một, nên chữ có `\\` + xuống dòng cùng `#`, `'` hay `\\\\` + xuống dòng mà có thể có tên gh/git thì bị chặn luôn.
- Từ có khoảng trắng hay `;&|()` (chữ trong ngoặc, `bash -c '…'`, `"$(…)"`, thân heredoc) được đọc lại như một lệnh,
  sâu tối đa 4 tầng, tổng số chữ đọc không quá 4 lần lệnh nhập (nhân số cách đọc), không quá 1000 từ khác nhau; vượt thì chặn. Chữ trong
  ngoặc là đối số thường vẫn được đọc lại, vì nhiều lệnh chạy đối số qua shell (`git rebase -x '…'`, `core.editor`):
  lời commit nhắc một lệnh ghi (`-m "fix gh run parsing"`) cũng bị chặn. Chỉ ngoặc lẻ trong chữ đó (`doesn't`) được bỏ
  rồi đọc lại; ở tầng có trình thông dịch, và khi có `$'`, shlex không tách được thì chặn.
- Lệnh nhập dài hơn 100.000 ký tự mà có tên gh/git (hay `$'`, `$"`): chặn (shlex chậm bậc hai trên một từ dài).

Hook chỉ xét git và gh: lệnh ghi của `kubectl` nằm ngoài phạm vi (cụm máy dựa vào profile và chế độ `auto`). Mỗi lần
`gh`/`git` xét tối đa 64 từ, lượt xét `auth status` nhớ chỗ đã xét, nên cả lượt quét gần tuyến tính. Chỉ thư viện chuẩn.
Cổng chạy lệnh đặt hook này trong `--settings` của phiên (`hostexec.SETTINGS_JSON`); Task 7 cài tệp vào
`STATE/run/hooks/`, nơi hộp không thấy.

LỚP NÀY LÁCH ĐƯỢC, KHÔNG PHẢI RANH GIỚI. Người làm chạy bằng uid của Linh: nó viết được một script gọi `git push`, dùng
`$(echo git) push`, một alias git, Python, hay `curl` tới API của GitHub; nó cũng sửa được tệp này. Dựng tên lệnh gh/git
lúc chạy (`$(echo git) push`, `{gh,pr,merge}`, `cmd=gh; $cmd pr merge 1`) vẫn lọt: ngoài phạm vi. Hook chỉ chặn lệnh gõ thẳng, do nhầm. Phát hiện chắc chắn (sau khi đã xảy ra) nằm ở `finalize`
(`remote_refs_changed`). Lớp `remote.origin.pushurl` trong môi trường của phiên cũng lách được như vậy.

Hợp đồng của Claude Code (docs code.claude.com/docs/en/hooks, đọc 15/12/2026): JSON của lời gọi công cụ đến trên
stdin (`tool_name`, `tool_input.command`); thoát 2 là chặn, chữ trên stderr là lý do Claude thấy; thoát 0 không in gì
là không quyết định (luồng quyền thường đi tiếp). Hook đặt `onFailure: "block"`, nên hook hỏng cũng chặn.
"""
import bisect
import fnmatch
import io
import json
import re
import shlex
import sys
from collections import deque

# Alias dựng sẵn của gh 2.107 (dòng ALIASES của `gh <lệnh> --help`, đọc 16/12/2026): alias → lệnh gốc.
ALIASES = {"cs": "codespace", "skills": "skill", "agent-tasks": "agent-task", "agent": "agent-task",
           "agents": "agent-task", "at": "attestation", "extensions": "extension", "ext": "extension",
           "rs": "ruleset"}
KNOWN = ("auth browse codespace discussion gist issue org pr project release repo skill cache run workflow co "
         "agent-task alias api attestation completion config copilot event extension gpg-key label licenses preview "
         "ruleset search secret ssh-key status variable").split() + list(ALIASES)       # gh 2.107
HELP_NEVER = {"api", "extension", "extensions", "ext", "copilot"}  # `--help` có thể chỉ là đối số chuyển đi tiếp
SUB = re.compile(r"(" + "|".join(sorted(KNOWN, key=len, reverse=True)) + r")(?![\w-])")
GH_READS = {"issue": {"view", "list", "status"}, "pr": {"view", "list", "diff", "checks", "status", "checkout"},
            "repo": {"view", "list", "clone"}, "release": {"view", "list"},
            "run": {"view", "list", "watch", "download"}, "workflow": {"view", "list"}, "label": {"list"},
            "auth": {"status"}}                               # `api` không có: ghi được bằng -X/-f
GH_FREE = {"search", "status"}                                # `gh search …`, `gh status`: chỉ đọc, không cần động từ
GH_NAME = re.compile(r"(?:^|[^\w-])gh\Z")                     # `gh`, `/usr/bin/gh`, `X=gh`
GIT_NAME = re.compile(r"(?:^|[^\w-])git\Z")
SELECTORS = ("-R", "--repo", "--hostname")
READ_TAIL = re.compile(r"[.,:;!?)]*\Z")                       # `view,` trong lời commit vẫn là `view`
FLAG = re.compile(r"-+[^-='\"$`\\]*")                         # tên tuỳ chọn để in: `-b"x` → `-b`, `--body=x` → `--body`
SHOW_TOKEN = re.compile(r"--show-token|-(?!-)[A-Za-z]*t")     # `gh auth status -t`: in token ra
PLAIN = re.compile(r"[\w./:@%+,=-]+\Z")                       # từ của đuôi trợ giúp
GIT_VALUED = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--exec-path",
              "--attr-source", "--shallow-file", "--super-prefix"}
GIT_CONFIG = {"-c", "--config-env"}                           # giá trị là cấu hình: không được đục
AUTOCORRECT = re.compile(r"(?:--config-env=)?help\.autocorrect", re.I)   # git tự sửa `pussh` thành `push`
# git-subtree (OPTS_SPEC, git 2.53): `P,prefix=`, `annotate=`, `b,branch!=`, `onto=`, `m,message!=`; parse-options nhận
# cả tên dài viết tắt (`--ann x`) và chùm tuỳ chọn ngắn (`-qP x`).
SUBTREE_SHORT = {"P", "b", "m"}
SUBTREE_LONG = ("prefix", "annotate", "branch", "onto", "message")
PUSHES = ("push", "send-pack", "http-push")
SPECIAL = re.compile(r"[$`{}*?\[]")
# Thứ chen được giữa các chữ của tên mà bash bỏ đi: ngoặc, `\`, `$` (`$''`, `$""`), và (vòng sửa 5) một phép thay lệnh
# không có ngoặc tròn hay dấu huyền lồng bên trong (`g$()it`, ``g``it``, `gi$(:)t`): cho rỗng thì tên là `git`.
SUBST = r"\$\([^()`]*\)|`[^`]*`"
SPL = r"(?:['\"\\$]|" + SUBST + r")*"
# Từ cần đọc lại như một lệnh: có `gh`/`git` (kể cả khi ngoặc, `\` hay `$` chen vào giữa chữ: `gi\t`, `g''h`) theo sau
# là khoảng trắng hay dấu rồi thêm chữ (`gh` đứng cuối thì không có gì để chặn).
NESTED_CMD = re.compile(r"(?<![\w-])g" + SPL + r"(?:h|i" + SPL + r"t)[\s;&|()<>'\"\\]+[^\s;&|()<>]")
# Ở tầng có trình thông dịch, tên gh/git có ngoặc, `\` hay `$` chen vào giữa chữ (`eval g\\it push` → từ `g\it`):
# trình thông dịch bỏ chúng rồi chạy `git`.
SPLICED_NAME = re.compile(r"(?<![\w-])(?:g['\"\\$]+(?:h|i['\"\\$]*t)|gi['\"\\$]+t)(?![\w-])")
# Lệnh dựng sẵn có gạch nối của git trong exec-path (`/usr/lib/git-core/git-push`): chạy thẳng, không qua `git`.
DASHED_PUSH = re.compile(r"(?<![\w.-])(git-(?:push|send-pack|http-push|receive-pack)|git-remote-[\w.-]+)(?![\w.-])")
DASHED_SUB = re.compile(r"(?:^|[^\w.-])git-(subtree|lfs)\Z")
EXTGLOB = frozenset("@+!?*")                                  # `@(…)`, `+(…)`, `!(…)`, `?(…)`, `*(…)`
# Tên gh/git (hay lệnh có gạch nối) mà một mẫu glob ngoài ngoặc có thể khớp (`/usr/bin/g[i]t`, `git-pus?`).
GLOB_NAMES = ("gh", "git", "git-push", "git-send-pack", "git-http-push", "git-receive-pack", "git-subtree", "git-lfs",
              "git-remote-http", "git-remote-https")
# Phép nở `${…}` (vòng sửa 5): phần sau tên biến (giá trị mặc định, thay thế, …) có `gh`/`git`, hay cùng chữ dính
# hai bên làm thành tên (`${x:- git}`, `${x:-g}it`, `g${x:-i}t`): bash dựng ra tên đó.
PARAM = re.compile(r"\$\{[!#]?(?:\w+|[@*#?$!-])(?:\[[^\]}]*\])?([^}]*)\}")
PARAM_OP = re.compile(r"^(?::?[-=+?]|/+[^/]*/)")
NAME_WORD = re.compile(r"(?<!\w)g(?:h|it)(?!\w)")
GLUE_BEFORE = re.compile(r"[\w'\"]*\Z")
GLUE_AFTER = re.compile(r"[\w'\"]*")
QUOTES_WS = re.compile(r"[\s'\"\\]")
# Giá trị của `alias NAME=…` có tên gh/git (`alias g=git`, `alias g='git -C .'`): `g push` sau đó là `git push`.
ALIAS_NAME = re.compile(r"(?<![\w-])g['\"\\$]*(?:h|i['\"\\$]*t)(?![\w-])")
# Giá trị đục được phép của tuỳ chọn git chỉ đường dẫn: cả giá trị nằm trong một cặp ngoặc kép và là đúng một phép nở
# không tách được thành nhiều từ, không có ngoặc bên trong (`"$PWD"`, `"${DIR}"`, `"$(git rev-parse --show-toplevel)"`).
PATH_VALUE = re.compile(r'"(?:\$[A-Za-z_][A-Za-z0-9_]*|\$\{[A-Za-z_][A-Za-z0-9_]*\}|\$\([^()\'"`\\$]*\)'
                        r'|`[^\'"`\\$]*`)"\Z')
# Tên gh/git dính ngay một phép nở (`git${IFS}push`, `git$(echo) push`): bash tách kết quả thành `git` `push`.
GLUED_NAME = re.compile(r"(?:^|[^\w-])g(?:h|it)[$`(]")
# Ở tầng có trình thông dịch, `\` ngay sau tên (`$'git\tpush'`, `printf 'gh\tpr' | sh`) là khoảng trắng viết thoát.
ESCAPED_NAME = re.compile(r"(?:^|[^\w-])g(?:h|it)\\")
# Lệnh chạy chuỗi hay đầu vào như script: chữ trong ngoặc ở tầng có chúng được đọc lại nghiêm (không đọc được: chặn).
INTERP = {"bash", "sh", "zsh", "dash", "ksh", "mksh", "fish", "busybox", "eval", "source", ".", "su", "ssh", "script",
          "flock", "watch", "trap", "alias", "env", "xargs", "parallel"}
# Tên gh/git, kể cả khi ngoặc, `\` hay `$` chen vào (`g''h`, `gi\t`, `g$''it`): lối tắt "không có gh/git" xét bằng nó,
# trên chữ đã giải `$'…'` (`$'\x67it'`).
NAME_SPLICE = re.compile(r"g" + SPL + r"(?:h|i" + SPL + r"t)")
# Tên gh/git ghép bằng một phép thay lệnh (`g$()it`, `gi"$()"t`): luôn chặn, ở mọi tầng.
SUBST_NAME = re.compile(r"(?<![\w-])g" + SPL + r"(?:h|i" + SPL + r"t)(?![\w-])")
# `$'…'` giải trên chữ thô, bất kể ngoặc mà shlex ghép (vòng sửa 5): `# don't` NL `$'\x67it' push #'`.
RAW_ANSI = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.S)
# Bỏ lối thoát trong ngoặc kép của bash (`\$`, dấu huyền, `\"`, `\\`, `\` + xuống dòng): chữ của `bash -c "…"`.
DQ_ESC = re.compile(r'\\([$`"\\\n])')
# Dòng nối bằng `\` mà bash có thể không nối (chú thích, `\\`, ngoặc đơn): hook không biết bash nối chỗ nào.
JOIN_MURKY = ("a `gh`/`git` command across a backslash-newline the hook cannot join "
              "(dòng nối bằng `\\` có chú thích, `\\\\` hay nháy đơn)")
# Lối tắt cũng không bỏ qua chữ có glob, extglob hay `${`: `/usr/bin/g[i]t push`, `@(gi|x)t push`, `${x:-g}it` không
# có chữ `git`;
# `"$($'\x67it' push)"`, `printf '\x67it push' | sh` chỉ có tên sau khi giải lối thoát (`_may_name`).
MAY_NAME = re.compile(NAME_SPLICE.pattern + r"|[*?\[]|[@+!]\(|\$\{")
MAX_TEXT = 100_000   # lệnh nhập dài hơn mà có gh/git thì chặn: shlex chậm bậc hai trên một từ dài
WS = "".join(c for c in map(chr, range(0x3001)) if c.isspace())   # bash chỉ tách ở ` \t\n`; tách thêm thì chặn thừa
PUNCT = "();<>|&"
WSSET = frozenset(WS)
NONWS = re.compile("[^" + re.escape(WS) + "]")
_proto = shlex.shlex("", posix=True, punctuation_chars=True)
_proto.whitespace_split, _proto.commenters, _proto.whitespace = True, "", WS
_PROTO = {k: v for k, v in vars(_proto).items() if k not in ("instream", "pushback", "_pushback_chars", "filestack")}
MAX_DEPTH = 4
MAX_NESTED = 1000    # số từ trong ngoặc được đọc lại như lệnh, cho cả lệnh nhập; quá thì chặn
MAX_STEPS = 64       # từ xét cho một lần `gh`/`git` (tuỳ chọn, chuyển hướng, đuôi trợ giúp, `auth status`); quá: chặn
MAX_RETRY = 8        # số ngoặc lẻ bỏ đi khi đọc lại chữ trong ngoặc ở tầng không có trình thông dịch
REASON = ("Blocked by the agent bridge: {what} is not allowed in this session. This run must not push or write to "
          "GitHub; leave the work as local commits on the run branch. Only these read-only gh commands are allowed: "
          "gh issue view|list|status, gh pr view|list|diff|checks|status|checkout, gh repo view|list|clone, "
          "gh release view|list, gh run view|list|watch|download, gh workflow view|list, gh label list, "
          "gh search ..., gh status, gh auth status without -t/--show-token, any gh command ending in --help or -h, "
          "and git push --help or git push -h with nothing else after push (or use git help <cmd>) "
          "(with the verb right after the subcommand and nothing before the subcommand except -R/--repo/--hostname "
          "with a plain value; put -R/--repo after the verb instead, e.g. gh pr view 1 --repo \"$R\"; `gh api` is "
          "never allowed; before a git subcommand, no redirection and no word with $, backticks, braces or globs, except a "
          "plain path value such as -C \"$PWD\"). The hook also reads quoted text and heredocs, so a commit message that names a gh write "
          "command is blocked too: reword the message, or write it to a file with the Write tool (not a Bash "
          "heredoc, which the hook also reads) and commit with `git commit -F <file>`; this does not make the denied "
          "command itself allowed.")


class Tok:
    """Từ thứ `i` của shlex (hay một dấu, `punct`). `text`: từ sau khi bỏ ngoặc; `core`: phần nguồn của nó (để in và để
    xét `murky`); `nl`: có xuống dòng giữa nó và từ trước; `glued`: dính ngay vào từ trước. Các thuộc tính chỉ tính khi
    cần, vì phần lớn từ không nằm gần `gh`/`git`."""
    __slots__ = ("toks", "i", "text", "_core", "_punct", "_murky")

    def __init__(self, toks: "Toks", i: int):
        self.toks, self.i, self.text, self._core, self._punct, self._murky = toks, i, toks.words[i], None, None, None

    @property
    def core(self) -> str:
        if self._core is None:
            start, stop = self.toks.span(self.i)
            self._core = self.toks.text[start:stop]
        return self._core

    @property
    def punct(self) -> bool:
        if self._punct is None:
            self._punct = self.text[:1] in PUNCT and not self.text.strip(PUNCT) and self.text == self.core
        return self._punct

    @property
    def nl(self) -> bool:
        if not self.toks.has_nl or not self.i:
            return False
        return self.toks.text.find("\n", self.toks.span(self.i - 1)[1], self.toks.span(self.i)[0]) >= 0

    @property
    def glued(self) -> bool:
        return bool(self.i) and self.toks.span(self.i)[0] == self.toks.span(self.i - 1)[1]

    @property
    def murky(self) -> str:
        """"glob" (ngoài ngoặc có ngoặc nhọn hay `*?[`: bash dựng ra từ khác), "dollar" (`$`/dấu huyền: nở ra lúc
        chạy) hay "". shlex giữ nguyên các ký tự này trong từ, nên từ không có chúng thì không đục."""
        if self._murky is None:
            self._murky = _murky(self.core) if SPECIAL.search(self.text) else ""
        return self._murky

    @property
    def redirect(self) -> bool:
        return self.punct and ("<" in self.text or ">" in self.text) and (set(self.text) <= set("<>&") or
                                                                          self.text in (">|", "<(", ">("))


def _murky(raw: str) -> str:
    if not SPECIAL.search(raw):
        return ""
    quote, kind, i = "", "", 0
    while i < len(raw):
        c = raw[i]
        if quote == "'":
            quote = "" if c == "'" else quote
        elif quote == '"':
            if c == "\\":
                i += 1
            elif c == '"':
                quote = ""
            elif c in "$`":
                kind = "dollar"
        elif c in "'\"":
            quote = c
        elif c == "\\":
            i += 1                                            # shlex bỏ `\` ngoài ngoặc đúng như bash
        elif c in "{}*?[":
            return "glob"
        elif c in "$`":
            kind = "dollar"
        i += 1
    return kind


def _lexer(text: str) -> shlex.shlex:
    """`shlex.shlex(text, posix=True, punctuation_chars=True)` với `whitespace_split`, không chú thích; các thuộc tính
    cố định chép từ một mẫu dựng sẵn, vì `__init__` của shlex dựng lại bảng ký tự mỗi lần (đắt khi đọc lại nhiều từ)."""
    lx = shlex.shlex.__new__(shlex.shlex)
    lx.__dict__.update(_PROTO)
    lx.instream, lx.pushback, lx._pushback_chars, lx.filestack = io.StringIO(text), deque(), deque(), deque()
    return lx


class Toks:
    """Các từ của shlex cho `text`; `Tok` của từ thứ i (phần nguồn, dấu, xuống dòng, dính) chỉ dựng khi cần, vì phần lớn
    từ không nằm gần `gh`/`git`."""

    def __init__(self, text: str):
        lx = _lexer(text)
        read, tell, pending = lx.read_token, lx.instream.tell, lx._pushback_chars
        words: list[str] = []
        ends: list[int] = []
        add_word, add_end = words.append, ends.append
        while (tok := read()) is not None:                  # ValueError khi ngoặc lẻ
            add_word(tok)
            add_end(tell() - len(pending))
        self.text, self.words, self.ends, self.has_nl = text, words, ends, "\n" in text
        self.cache: list[Tok | None] = [None] * len(words)
        self.spans: list[tuple[int, int] | None] = [None] * len(words)

    def __len__(self) -> int:
        return len(self.words)

    def span(self, i: int) -> tuple[int, int]:
        """Phần nguồn của từ i, không có khoảng trắng shlex đã ăn trước và sau nó."""
        sp = self.spans[i]
        if sp is None:
            pos, end = (self.ends[i - 1] if i else 0), self.ends[i]
            m = NONWS.search(self.text, pos, end)
            start = m.start() if m else end
            sp = self.spans[i] = start, (end - 1 if end > start and self.text[end - 1] in WSSET else end)
        return sp

    def __getitem__(self, i: int) -> Tok:
        tok = self.cache[i]
        if tok is None:
            tok = self.cache[i] = Tok(self, i)
        return tok


class TooLong(Exception):
    pass


class Scan:
    def __init__(self, toks: Toks):
        self.t = toks
        self.steps = 0
        self.clean = 0                                        # `auth status` đã xét tới đây, không thấy

    def tick(self) -> None:
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise TooLong

    def end(self, j: int) -> bool:
        """Hết lệnh ở `j`: hết từ, xuống dòng, hay một dấu không phải chuyển hướng."""
        return j >= len(self.t) or self.t[j].nl or (self.t[j].punct and not self.t[j].redirect)

    def redir_at(self, j: int) -> str:
        """Tên chuyển hướng bắt đầu ở `j` (`2>`, `>`, `<(`, `&>`), "" khi không có."""
        t, words = self.t, self.t.words
        if j >= len(t) or t[j].nl or not (words[j][:1] in "<>&" or words[j].isdigit()):
            return ""
        k = j
        if not t[k].punct and t[k].text.isdigit() and t[k].core == t[k].text and k + 1 < len(t) and \
                t[k + 1].redirect and t[k + 1].glued:
            k += 1                                            # `2>x`: số fd dính ngay dấu chuyển hướng
        return "".join(t[x].text for x in range(j, k + 1)) if t[k].redirect else ""

    def redirs(self, j: int) -> tuple[int, str]:
        """Bỏ qua chuyển hướng từ `j`; trả vị trí sau đó và tên chuyển hướng có đích đục hay `<(…)` ("" khi không)."""
        t = self.t
        while op := self.redir_at(j):
            self.tick()
            k = j + (len(op) > len(t[j].text))
            if "(" in op:
                return j, op
            if k + 1 >= len(t) or t[k + 1].punct or t[k + 1].nl:
                return k + 1, ""
            if t[k + 1].murky:
                return j, op
            j = self.word_end(k + 1)
        return j, ""

    def close(self, j: int) -> int:
        """`t[j]` có `(`: vị trí sau dấu `)` khớp với nó (hết từ nếu không có)."""
        depth = 0
        for i in range(j, len(self.t)):
            self.tick()
            if self.t[i].punct:
                for c in self.t[i].text:
                    depth += (c == "(") - (c == ")" and depth > 0)
                if depth == 0:
                    return i + 1
        return len(self.t)

    def word_end(self, j: int) -> int:
        """Vị trí sau từ shell bắt đầu ở `j`, gộp `$(…)` mà shlex tách ra (`$`, `(`, …, `)`) và phần dính sau nó."""
        t, words = self.t, self.t.words
        j += 1
        while j < len(t) and words[j - 1][-1:] in ("$", ")") and t[j].glued and not t[j].nl and (
                (t[j].punct and t[j].text.startswith("(") and t[j - 1].text.endswith("$")) or
                (not t[j].punct and t[j - 1].punct and t[j - 1].text.endswith(")"))):
            self.tick()
            j = self.close(j) if t[j].punct else j + 1
        return j

    def word(self, j: int) -> str:
        return _source([self.t[x] for x in range(j, self.word_end(j))])

    def single(self, j: int, src: str | None = None) -> bool:
        """`t[j]` (hay phần giá trị `src` của nó) là giá trị đục được phép của tuỳ chọn chỉ đường dẫn (vòng sửa 4):
        cả giá trị trong một cặp ngoặc kép, là đúng một phép nở `$NAME`, `${NAME}`, `$(…)` hay dấu huyền không có
        ngoặc bên trong (`"$PWD"`, `"$(git rev-parse --show-toplevel)"`), không dính từ sau. Không ngoặc (`$D`: bash
        tách từ), `"$@"`, `"${a[@]}"`, `"${!x}"` (nở ra nhiều từ), ngoặc trong `$(…)` (shlex ghép ngoặc khác bash):
        không được."""
        t = self.t[j]
        return not t.punct and bool(PATH_VALUE.match(t.core if src is None else src)) and \
            not (j + 1 < len(self.t) and self.t[j + 1].glued)

    def extglob(self, j: int) -> bool:
        """`t[j]` tận cùng bằng `@+!?*` và dính ngay một `(` (`@(push)`, `+(push)`, `!(split)`, `/usr/bin/@(git)`):
        mẫu extglob, bash nở thành tên tệp."""
        t = self.t
        return j + 1 < len(t) and t[j].text[-1:] in EXTGLOB and not t[j].punct and t[j + 1].punct and \
            t[j + 1].text.startswith("(") and t[j + 1].glued

    def selector(self, j: int) -> int | str | None:
        """Vị trí sau bộ chọn repo/host ở `j`; None khi không phải bộ chọn; tên để chặn khi có chuyển hướng xen giữa."""
        t = self.t[j]
        if t.punct or t.murky:
            return None
        if t.text in SELECTORS:
            if op := self.redir_at(j + 1):
                return f"`gh {t.text} {op}` before the subcommand"
            if not self.end(j + 1) and not self.t[j + 1].punct and _value_ok(self.t[j + 1]):
                return j + 2
            return None
        for name in ("--repo=", "--hostname=", "-R"):
            if t.text.startswith(name) and len(t.text) > len(name) and t.text[len(name)] not in "-=":
                return j + 1
        return None

    def help_tail(self, j: int, only: tuple[str, ...] = ()) -> int | None:
        """Vị trí hết lệnh khi các từ từ `j` là một đuôi trợ giúp, không thì None."""
        words = []
        while not self.end(j):
            self.tick()
            x = self.t[j]
            if x.punct or x.murky or not PLAIN.match(x.text) or (only and words):
                return None
            words.append(x.text)
            j += 1
        if only:
            return j if len(words) == 1 and words[0] in only else None
        if words and words[-1] in ("--help", "-h") and "--" not in words and "--end-of-options" not in words and (
                len(words) == 1 or not words[-2].startswith("-")):
            return j
        return None

    def under(self, k: int, name: str) -> bool:
        """Từ `name` (theo tên tệp) đứng trước `t[k]` trong cùng lệnh đơn; quá MAX_STEPS từ thì coi như có."""
        t = self.t
        for n, x in enumerate(range(k - 1, -1, -1)):
            if n >= MAX_STEPS:
                return True
            if t[x + 1].nl or (t[x].punct and not t[x].redirect):
                return False
            if t[x].text.rsplit("/", 1)[-1] == name:
                return True
        return False

    def gh(self, k: int) -> tuple[str, bool]:
        """(điều bị cấm hay "", có lệnh con gõ thẳng)."""
        t, j, sel = self.t, k + 1, ""
        while True:
            self.tick()
            j, bad = self.redirs(j)
            if bad:
                return f"`gh {bad}` before the subcommand", False
            if self.end(j) or (s := self.selector(j)) is None:
                break
            if isinstance(s, str):
                return s, False
            sel, j = sel or t[j].text, s
        if self.end(j):
            return (f"`gh {sel}` before the subcommand" if sel else ""), False
        w = t[j]
        if w.murky or w.text == "":
            return f"`gh {self.word(j)}`", True                # `gh $X pr merge`, `gh '' pr merge`, `gh {pr,merge}`
        if w.text.startswith("-"):
            if w.text in ("--version", "--help"):
                after, bad = self.redirs(j + 1)
                if not bad and self.end(after):
                    return "", True                           # `gh --version` và không gì sau
            flag = FLAG.match(w.core) or FLAG.match(w.text)
            return f"`gh {flag.group()}` before the subcommand", True
        sub = SUB.match(w.text)
        if sub is None:
            return "", True                                   # không phải lệnh gh đã biết: gh báo lệnh lạ
        sub = sub.group(1)
        if len(sub) < len(w.text):
            return f"`gh {sub}`", True                         # `gh pr/x`, `gh pr.`
        if sub in GH_FREE:
            return "", True
        jv, _ = self.redirs(j + 1)
        verb = None if self.end(jv) else t[jv]
        read = verb is not None and sub in GH_READS and not verb.murky and any(
            verb.text.startswith(v) and READ_TAIL.match(verb.text, len(v)) for v in GH_READS[sub])
        if not read:
            if sub not in HELP_NEVER and self.help_tail(j + 1) is not None:
                return "", True                               # `gh pr merge 1 --help`: chỉ in trợ giúp
            if sub != "api" and verb is not None and verb.text and not verb.text.startswith("-"):
                return f"`gh {sub} {verb.text}`", True
            return f"`gh {sub}`", True
        if sub == "auth" and jv + 1 >= self.clean:
            return self.auth(jv + 1), True
        return "", True

    def auth(self, j: int) -> str:
        """`-t`/`--show-token` hay một từ đục (`$'-t'`, `$@-t`, `$(…)`) từ `j` tới ranh giới lệnh. Mọi `$(`/dấu huyền
        đều đục, nên shlex có tách sai bên trong chúng thì từ đục đã chặn trước."""
        t = self.t
        while j < len(t) and not t[j].nl and not (t[j].punct and not t[j].redirect):
            self.tick()
            x = t[j]
            if m := SHOW_TOKEN.match(x.text):
                return f"`gh auth status {m.group()}`"
            if x.murky:
                return f"`gh auth status {x.core}`"
            j += 1
        self.clean = j
        return ""

    def head(self, j: int, name: str, valued) -> tuple[str, int]:
        """Đi qua tuỳ chọn của `git` (hay `git subtree`/`git lfs`) từ `j` tới lệnh con. Chặn mặc định mọi thứ đục ở
        đây: chuyển hướng, từ có `$`/dấu huyền/`<(`/ngoặc nhọn/`*?[`, từ shlex có thể tách sai. Chỉ giá trị của tuỳ
        chọn có giá trị (trừ `-c`/`--config-env`) được đục, khi nó là một từ trọn (`single`). Trả (điều bị cấm,
        vị trí lệnh con)."""
        t = self.t
        while True:
            self.tick()
            if self.end(j):
                return "", j
            if op := self.redir_at(j):
                return f"`{name} {op}` before the subcommand", j
            w = t[j]
            if w.murky:
                attached = w.text.split("=", 1)[0]
                if not (w.text.startswith("--") and valued(attached) == "path" and
                        w.core.startswith(attached + "=") and self.single(j, w.core[len(attached) + 1:])):
                    return f"`{name} {self.word(j)}`", j      # `git $X push`, `git push$X`, `git {push,}`
            elif not w.text.startswith("-"):
                return "", j
            if AUTOCORRECT.match(w.text):
                return f"`{name} {w.text}`", j
            kind = valued(w.text)
            j += 1
            if kind and not self.end(j):
                if op := self.redir_at(j):
                    return f"`{name} {w.text} {op}` before the subcommand", j
                v = t[j]
                if v.murky and (kind != "path" or not self.single(j)):
                    return f"`{name} {w.text} {self.word(j)}`", j
                if kind == "config" and AUTOCORRECT.match(v.text):
                    return f"`{name} {w.text} {v.text}`", j
                j += 1

    def git(self, k: int) -> tuple[str, bool]:
        """(điều bị cấm hay "", có lệnh con gõ thẳng)."""
        t = self.t
        what, j = self.head(k + 1, "git", _git_valued)
        if what or self.end(j):
            return what, not self.end(j)
        name = t[j].text
        if name in ("subtree", "lfs"):
            return self.sub_push(j, f"git {name}"), True
        if name not in PUSHES:
            return "", True
        if self.help_tail(j + 1, ("--help",) if name == "http-push" else ("--help", "-h")) is not None:
            return "", True                                   # `git push --help`: chỉ in trợ giúp
        return f"`git {name}`", True

    def sub_push(self, j: int, name: str) -> str:
        """`git subtree`/`git lfs` (hay `git-subtree`/`git-lfs`) ở `j`: vùng tuỳ chọn rồi lệnh con `push`."""
        t = self.t
        what, j = self.head(j + 1, name, _subtree_valued if name.endswith("subtree") else _no_value)
        if what or self.end(j) or t[j].text != "push":
            return what
        if self.help_tail(j + 1, ("--help", "-h")) is not None:
            return ""                                         # `git subtree push --help`: chỉ in trợ giúp
        return f"`{name} push`"


def _source(toks: list[Tok]) -> str:
    return "".join(("" if x.glued or i == 0 else " ") + x.core for i, x in enumerate(toks))


def _value_ok(t: Tok) -> bool:
    return bool(t.text) and not t.murky and t.text[0] not in "-="


def _git_valued(text: str) -> str:
    return "config" if text in GIT_CONFIG else "path" if text in GIT_VALUED else ""


def _no_value(text: str) -> str:
    return ""


def _subtree_valued(text: str) -> str:
    """"path" khi tuỳ chọn của git-subtree ăn từ kế tiếp làm giá trị (kể cả viết tắt `--ann` và chùm `-qP`)."""
    if text.startswith("--"):
        name = text[2:]
        return "path" if name and "=" not in name and any(long.startswith(name) for long in SUBTREE_LONG) else ""
    letters = text[1:]
    for i, c in enumerate(letters):
        if c in SUBTREE_SHORT:
            return "path" if i == len(letters) - 1 else ""
        if c not in "hqd":
            return ""                                         # `-S…`: phần sau là khoá ký; chữ lạ: git báo lỗi
    return ""


class Budget:
    def __init__(self, size: int):
        self.left, self.nested, self.clean = 4 * size + 64, 0, set()   # `clean`: từ đã đọc lại, không thấy gì


ANSI_SIMPLE = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t",
               "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
ANSI_NUM = {"x": (re.compile(r"[0-9A-Fa-f]{1,2}"), 16), "u": (re.compile(r"[0-9A-Fa-f]{1,4}"), 16),
            "U": (re.compile(r"[0-9A-Fa-f]{1,8}"), 16)}
OCTAL = re.compile(r"[0-7]{1,3}")


def _ansi(body: str) -> str:
    """Thân của `$'…'` giải theo luật của bash: `\\xHH`, `\\NNN`, `\\uHHHH`, `\\UHHHHHHHH`, `\\cX`, `\\e`, `\\n`, …;
    lối thoát lạ giữ nguyên."""
    out, i, n = [], 0, len(body)
    while i < n:
        c = body[i]
        if c != "\\" or i + 1 == n:
            out.append(c)
            i += 1
            continue
        e = body[i + 1]
        if e in ANSI_SIMPLE:
            out.append(ANSI_SIMPLE[e])
            i += 2
        elif e in "01234567":
            m = OCTAL.match(body, i + 1)
            out.append(chr(int(m.group(), 8) & 0xFF))
            i = m.end()
        elif e in ANSI_NUM and (m := ANSI_NUM[e][0].match(body, i + 2)) and int(m.group(), 16) <= 0x10FFFF:
            out.append(chr(int(m.group(), 16)))
            i = m.end()
        elif e == "c" and i + 2 < n:
            x = body[i + 2]
            out.append(chr(0x7F if x == "?" else ord(x.upper()) & 0x1F))
            i += 3
        else:
            out.append(c + e)
            i += 2
    return "".join(out)


def _decode(text: str) -> str:
    """`text` với mỗi `$'…'` ngoài ngoặc thay bằng chữ bash giải ra (đặt trong ngoặc đơn) và `$"…"` thành `"…"`:
    `$'\\x67it' push` → `'git' push`, `g$''it` → `g''it`."""
    out, i, q, n = [], 0, "", len(text)
    while i < n:
        c = text[i]
        if q == "'":
            q = "" if c == "'" else q
        elif q == '"':
            if c == "\\":
                out.append(text[i:i + 2])
                i += 2
                continue
            q = "" if c == '"' else q
        elif c == "\\":
            out.append(text[i:i + 2])
            i += 2
            continue
        elif c == "$" and text[i + 1:i + 2] == "'":
            j = i + 2
            while j < n and text[j] != "'":
                j += 2 if text[j] == "\\" else 1
            if j >= n:
                out.append(text[i:])
                break
            out.append("'" + _ansi(text[i + 2:j]).replace("'", "'\\''") + "'")
            i = j + 1
            continue
        elif c == "$" and text[i + 1:i + 2] == '"':
            i += 1                                            # `$"…"` (dịch theo locale) là `"…"`
            continue
        elif c in "'\"":
            q = c
        out.append(c)
        i += 1
    return "".join(out)


def _dq(text: str) -> str:
    """`text` với lối thoát của ngoặc kép bash đã bỏ: `\\$` → `$`, `\\`` → dấu huyền, `\\"` → `"`, `\\\\` → `\\`,
    `\\` + xuống dòng → ""."""
    return DQ_ESC.sub(lambda m: "" if m.group(1) == "\n" else m.group(1), text)


def _decode_raw(text: str) -> str:
    """Mỗi `$'…'` của chữ thô, ở đâu cũng vậy, thay bằng chữ bash giải ra (trong ngoặc đơn); `$"` thành `"`."""
    return RAW_ANSI.sub(lambda m: "'" + _ansi(m.group(1)).replace("'", "'\\''") + "'", text).replace('$"', '"')


def _forms(text: str, escapes: bool = False) -> list[str]:
    """Các cách đọc `text` cần xét, chặn khi một cách bị chặn: nối `\\` + xuống dòng (như bash ngoài chú thích và
    ngoặc đơn) và không nối (bash không nối sau `\\\\`, trong chú thích `#…\\`, trong ngoặc đơn hay heredoc); rồi thêm
    bản đã giải `$'…'`/`$"…"` của mỗi cách. `escapes`: chữ trong ngoặc ở tầng có trình thông dịch, nên thêm cả bản đã
    giải lối thoát kiểu `printf` (`printf 'shopt -s extglob\\ngit @(push)' | sh`)."""
    forms = [text.replace("\\\n", ""), text.replace("\\\n", "\n")] if "\\\n" in text else [text]
    if escapes and "\\" in text:                            # `bash -c "\$'\\x67it' push"`: bỏ lối thoát ngoặc kép
        for form in forms[:]:
            if (dec := _dq(form)) not in forms:
                forms.append(dec)
    for form in forms[:]:
        if "$'" in form or '$"' in form:
            for dec in (_decode(form), _decode_raw(form)):
                if dec not in forms:
                    forms.append(dec)
        if escapes and "\\" in form and (dec := _ansi(form)) not in forms:
            forms.append(dec)
    return forms


def _scan(text: str, depth: int, budget: Budget, strict: bool = True) -> str:
    """Điều bị cấm đầu tiên trong một cách đọc nào đó của `text` (`_forms`). Có `\\` + xuống dòng cùng chú thích,
    `\\\\` + xuống dòng hay ngoặc đơn thì bash có thể nối dòng này mà không nối dòng kia: chặn khi có thể có tên."""
    forms = _forms(text, strict and depth > 0)
    if "\\\n" in text and ("#" in text or "'" in text or "\\\\\n" in text) and any(map(_may_name, forms)):
        return JOIN_MURKY
    for form in forms:
        if what := _scan_form(form, depth, budget, strict):
            return what
    return ""


def _scan_form(text: str, depth: int, budget: Budget, strict: bool) -> str:
    """Điều bị cấm đầu tiên trong `text`. `strict`: `text` là script của một trình thông dịch (lệnh nhập, `bash -c`,
    chữ trong ngoặc ở tầng có `INTERP`), nên shlex không đọc được thì chặn; không `strict` (chữ trong ngoặc là đối số
    thường: lời commit, `echo "…"`) thì bỏ ngoặc lẻ rồi đọc lại."""
    if not _may_name(text):
        return ""
    budget.left -= len(text)
    if budget.left < 0 or depth > MAX_DEPTH:
        return "a `gh`/`git` command nested too deeply to check"
    for _ in range(MAX_RETRY + 1):
        try:
            toks = Toks(text)
            break
        except ValueError:
            if strict or "$'" in text or (cut := _unmatched(text)) is None:
                return "an unparseable `gh`/`git` command (unbalanced quotes or a trailing backslash)"
            text = text[:cut] + text[cut + 1:]                # ngoặc lẻ trong lời: bỏ nó, đọc phần còn lại
    else:
        return "an unparseable `gh`/`git` command (unbalanced quotes or a trailing backslash)"
    scan, words = Scan(toks), toks.words
    interp = any(w.rsplit("/", 1)[-1] in INTERP for w in words)
    if ("$(" in text or "`" in text) and (m := next((m for m in SUBST_NAME.finditer(text)
                                                   if "$(" in m.group() or "`" in m.group()), None)):
        return f"`{m.group()}`: a `gh`/`git` name spliced with a command substitution"   # `g$()it push`
    if "${" in text and (what := _param_name(text)):
        return f"`{what}`: a `gh`/`git` name built by a parameter expansion"           # `${x:-g}it push`
    arith: list[tuple[int, int]] | None | bool = False   # `_arith(text)`, tính khi gặp mẫu extglob đầu tiên
    for k, word in enumerate(words):                          # mọi từ, kể cả trong `$(…)`, `<(…)`, giá trị đã qua
        if "g" in word and (GLUED_NAME.search(word) or (interp and ESCAPED_NAME.search(word))):
            return f"`{word}`: a `gh`/`git` name glued to an expansion or escape"
        if word.startswith("GIT_CONFIG") and "=" in word:
            return f"`{word.split('=', 1)[0]}=` set for git"   # GIT_CONFIG_COUNT/KEY/VALUE: alias, autocorrect
        if interp and "g" in word and SPLICED_NAME.search(word):
            return f"`{word}`: a spliced `gh`/`git` name run by an interpreter"   # `eval g\\it push`
        if word.startswith("BASH_ALIASES") and "=" in word:
            return f"`{word}`: an alias set through `BASH_ALIASES`"              # `BASH_ALIASES[g]=git`
        if word[:1] == "-" and word[1:2] != "-" and "p" in word and scan.under(k, "hash"):
            return f"`hash {word}`: a name bound to a program"                   # `hash -p /usr/bin/git p`
        if "=" in word and ALIAS_NAME.search(word, word.index("=")) and scan.under(k, "alias"):
            return f"`alias {word}`: an alias for `gh`/`git`"                    # `alias g=git`
        if word[-1:] in EXTGLOB and scan.extglob(k):
            if arith is False:
                arith = _arith(text)
            if arith is not None and not _inside(arith, toks.span(k)[0]):
                return f"`{word}(`: an extglob pattern"            # `git @(push)`, `gh @(pr) merge`, `/usr/bin/@(git)`
        if ("*" in word or "?" in word or "[" in word) and scan.t[k].murky == "glob" and _glob_name(word):
            return f"`{word}`: a glob that can match a `gh`/`git` name"   # `/usr/bin/g[i]t push`
        if "git-" in word:
            if m := DASHED_PUSH.search(word):
                return f"`{m.group(1)}`"                       # `/usr/lib/git-core/git-push origin main`
            if m := DASHED_SUB.search(word):
                scan.steps = 0
                try:
                    if what := scan.sub_push(k, f"git-{m.group(1)}"):
                        return what
                except TooLong:
                    return f"a `{word}` command with more than {MAX_STEPS} options or words to check"
        if word.endswith(("gh", "git")) and (GH_NAME.search(word) or GIT_NAME.search(word)):
            scan.steps = 0
            try:
                what, has_sub = (scan.gh if GH_NAME.search(word) else scan.git)(k)
            except TooLong:
                return f"a `{word}` command with more than {MAX_STEPS} options or words to check"
            if what:
                return what
            if not has_sub and scan.under(k, "xargs"):
                return f"`xargs {word}` (the subcommand would come from the input)"
    if any(c in text for c in "'\"\\"):                     # chỉ từ có ngoặc hay `\` mới chứa khoảng trắng, `;&|()`
        for word in words:                                    # chữ trong ngoặc, `bash -c '…'`, `"$(…)"`
            if word in budget.clean or not any(NESTED_CMD.search(f) for f in _forms(word, interp)):
                continue
            budget.nested += 1
            if budget.nested > MAX_NESTED:
                return f"more than {MAX_NESTED} quoted `gh`/`git` commands to check"
            if what := _scan(word, depth + 1, budget, interp):
                return what
            budget.clean.add(word)
    return ""


def _param_name(text: str) -> str:
    """Phép nở `${…}` đầu tiên mà phần sau tên biến (bỏ khoảng trắng, ngoặc, `\\`) có `gh`/`git`, hay cùng chữ dính
    hai bên làm thành tên gh/git; "" khi không có."""
    for m in PARAM.finditer(text):
        op = QUOTES_WS.sub("", m.group(1))
        if "gh" in op or "git" in op:
            return m.group()
        before = GLUE_BEFORE.search(text, max(0, m.start() - 64), m.start()).group()
        after = GLUE_AFTER.match(text, m.end(), m.end() + 64).group()
        if NAME_WORD.search(QUOTES_WS.sub("", before) + PARAM_OP.sub("", op) + QUOTES_WS.sub("", after)):
            return m.group()
    return ""


def _arith(text: str) -> list[tuple[int, int]] | None:
    """Vùng phép tính `((…))` (cả `$((…))`) của `text`; None khi chữ không có tên gh/git (kể cả ghép hay sau khi giải
    lối thoát) và không nhắc `extglob`: khi đó mẫu extglob không dựng được tên (`echo $(( 2*(3+4) ))`)."""
    if not (NAME_SPLICE.search(text) or "extglob" in text or ("\\" in text and NAME_SPLICE.search(_ansi(text)))):
        return None
    spans, depth, start, i = [], 0, 0, text.find("((")
    while 0 <= i < len(text):
        if depth == 0:
            i = text.find("((", i)
            if i < 0:
                break
            depth, start, i = 2, i, i + 2
            continue
        depth += (text[i] == "(") - (text[i] == ")")
        if depth == 0:
            spans.append((start, i))
        i += 1
    if depth:
        spans.append((start, len(text)))                     # chưa đóng: tới hết chữ
    return spans


def _inside(spans: list[tuple[int, int]], at: int) -> bool:
    """`at` nằm trong một vùng của `spans` (vùng xếp theo chỗ bắt đầu, không chồng nhau)."""
    x = bisect.bisect_left(spans, (at + 1,)) - 1                # vùng cuối cùng bắt đầu không sau `at`
    return x >= 0 and spans[x][0] <= at < spans[x][1]


def _may_name(text: str) -> bool:
    """`text` có thể chứa tên gh/git: có tên (kể cả ghép), glob, extglob, hay có tên sau khi giải lối thoát kiểu
    `printf`/`$'…'` (`printf '\\x67it push' | sh`, `$'\\x67it' push`; `$'g'it` đã khớp NAME_SPLICE)."""
    return bool(MAY_NAME.search(text) or ("\\" in text and MAY_NAME.search(_ansi(text))))


def _glob_name(word: str) -> bool:
    """Phần tên tệp của `word` là mẫu glob khớp được một tên trong GLOB_NAMES, với ít nhất hai phần tử không phải
    `*`/`?` (`g[i]t`, `?it`, `[g][i][t]`, `git-pus?`; không phải `*`, `*.py`, `g*`)."""
    pat = re.sub(r"\[\[:\w+:\]\]", "?", word.rsplit("/", 1)[-1]).replace("[^", "[!")
    atoms = len(re.sub(r"\[!?\]?[^\]]*\]", "x", pat).replace("*", "").replace("?", ""))
    return atoms >= 2 and any(fnmatch.fnmatchcase(name, pat) for name in GLOB_NAMES)


def _unmatched(text: str) -> int | None:
    """Chỗ của ngoặc mở không đóng (hay `\\` cuối) theo luật của shlex posix; None khi không thấy."""
    quote, start, i = "", -1, 0
    while i < len(text):
        c = text[i]
        if quote == "'":
            quote = "" if c == "'" else quote
        elif quote == '"':
            if c == "\\" and text[i + 1:i + 2] in ('"', "\\"):
                i += 1
            elif c == '"':
                quote = ""
        elif c in "'\"":
            quote, start = c, i
        elif c == "\\":
            if i == len(text) - 1:
                return i
            i += 1
        i += 1
    return start if quote else None


def denied(command: str) -> str:
    """Điều bị cấm đầu tiên tìm thấy, đã có dấu huyền để in (`` `git push` ``, `` `gh api` ``, `` `gh issue comment` ``,
    `` `gh -b` before the subcommand ``, `` `gh issue` `` khi thiếu động từ, …), hoặc "" khi không có. Mỗi cách đọc
    (`_forms`: nối và không nối `\\` + xuống dòng, giải `$'…'`) có phần ngân sách của nó."""
    if len(command) > MAX_TEXT and _may_name(command):
        return f"a `gh`/`git` command too long to check (over {MAX_TEXT} characters)"
    forms = (2 if "\\\n" in command else 1) * (2 if "$'" in command or '$"' in command else 1)
    return _scan(command, 0, Budget(forms * len(command)), strict=False)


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
