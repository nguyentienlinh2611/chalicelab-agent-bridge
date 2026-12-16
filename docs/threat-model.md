# Mô hình đe doạ (bản 5: thêm chế độ `host` của chặng 2, 12/2026)

Tài sản cần giữ: khoá SSH và kubeconfig của cụm prod, `chalicelab-deploy`, token GitHub, các tệp
`~/.config/chalicelab/*`, phiên ChatGPT và token Claude của Linh, mã nguồn các repo, và tính đúng của
kết quả review.

Giả định xấu nhất: **một agent bị nội dung nó đọc điều khiển** (mã nguồn, README, CLAUDE.md, issue, log
kiểm thử, câu trả lời của agent kia). Mọi thứ agent đọc là dữ liệu không tin được. Vì vậy thứ ta dựa vào
là ranh giới của hệ điều hành, không phải lời dặn trong prompt. Điều đó đúng cho hộp; với người làm của
chế độ `host` thì không có ranh giới nào như vậy (mục ngay dưới).

"Đã đo" nghĩa là có kiểm thử trong `tests/` hoặc số đo trong `docs/poc-results.md`. Mỗi lớp bảo vệ thêm
ngày 09/12 đã bị gỡ thử một lần để xem kiểm thử có đỏ không (28 lần gỡ, 28 lần đỏ).

## Chế độ `host`: KHÔNG cách ly (chặng 2, 12/2026)

Từ chặng 2 có workspace `"mode": "host"`. Ở đó **người làm (Claude Code) không chạy trong hộp.** Lớp bọc `claude`
trong hộp chuyển bước của người làm sang cổng chạy lệnh (`src/agent_bridge/hostexec.py`, một socket của
`systemd --user`), và cổng chạy Claude Code trên máy, bằng tài khoản, thư mục nhà và đăng nhập Claude của Linh, trong
một worktree của repo thật ở nhánh `agent/<mã run>`. CAO, tmux, kịch bản và người soát (Codex) vẫn ở trong hộp.
Chặng 2 chỉ có mức giao `branch` và một repo mỗi workspace: cầu nối không push, không mở PR, không merge.

Các dòng T1–T25 ở bảng dưới nói về hộp. Với người làm của `host`, không dòng nào trong số đó còn đúng. Nói thẳng (rủi ro 18
của spec 10/12, mục 7):

- **Người làm chạy bằng tài khoản của Linh, với mọi quyền ở rủi ro 1:** quản trị cụm prod, đọc mọi Secret trên cụm,
  push và merge trên GitHub, đọc `.env` có token, khoá SSH, khoá AWS, và **root trên máy qua nhóm `docker` và `lxd`**.
  Một trang web, một issue, một dòng log lái được nó (hay nó tự hiểu sai) thì hậu quả mang đúng tầm quyền đó. Khác
  với một phiên Claude Code Linh tự mở: run được khởi động từ xa và không ai nhìn từng bước.
- **Hộp không còn là ranh giới cho người làm**, chỉ cho người soát và cho các workspace `box` (như `poc1`). Không dòng
  nào trong T1–T25 áp cho người làm `host`: các dòng đó dựa vào việc người làm ở trong hộp.
- **Phần không bị giới hạn của hộp được tin cho một run `host`.** Máy chủ CAO, tmux, kịch bản `review_loop.py` và
  client của cổng chạy trong hộp nhưng ngoài Landlock, và chúng nối thẳng tới phiên người làm: thứ gì chúng gõ vào
  phiên đó cũng như Linh gõ, kể cả một lệnh ở chế độ shell (`!`) đi thẳng, không qua `auto`, cho tới khi run được
  chốt hay quá hạn. Ai chiếm được các thành phần đó (ví dụ qua một lỗ của CAO) là chiếm được người làm với quyền của
  Linh. Cầu nối không có công tắc nào tắt chế độ shell. Thứ cổng giới hạn: mỗi run tối đa 1 (`propose`) +
  `max_rounds` (`implement-1` tới `implement-N`) phiên người làm theo kế hoạch đã duyệt, mỗi bước một lần (cổng từ
  chối bước đã chạy, kể cả khi CAO chạy lại bước đó), và `--model`/`--effort` phải đúng giá trị đã duyệt.
- **Chế độ `auto` của Claude Code là lớp chặn tự động duy nhất cho hành động của chính người làm** (lệnh và công cụ
  nó tự gọi), và nó không chắc: lúc đo (M3, 14/12/2026) nó không
  chặn một lệnh `git push --force` gõ thẳng. Mọi giới hạn khác (trừ `sudo`, xem dòng dưới) là lời dặn trong lời nhắc
  của profile `claude_host_executor` (rủi ro 2): không đặt lệnh thật, không phá prod, ở mức `branch` không
  push và không ghi gì lên GitHub, không đụng checkout chính của repo thật, không ghi vào ghi nhớ của Claude. Không
  gì ép chúng ở tầng hệ điều hành.
- **`NoNewPrivileges=yes`** (unit của cổng, Quyết định R25) chỉ chặn `sudo` và chương trình setuid; nó không chặn
  `docker` hay `lxd`, nên không làm `host` thành cách ly.
- **Người làm với tới chính cầu nối (rủi ro 3)** và tự nới được nó. Nó cùng uid với gateway, approver và cổng, nên nó:
  tự duyệt được kế hoạch bằng lệnh `approve` ở máy, hay bằng token bot trong `gateway/telegram.json`; sửa được
  `gateway.json` (kể cả đặt `write`), tệp chờ duyệt, sổ run (`gateway/runs/`) và sổ kiểm toán; thay được
  `~/.local/bin/claude`, tệp cổng chạy cho mọi bước sau; thêm hook hay đổi cài đặt trong `~/.claude`; gọi thẳng
  socket của gateway như ChatGPT; gọi API không xác thực của CAO qua `STATE/run/cao.sock` (duyệt một `plan_id`, nộp
  hay huỷ run, ghi đè kết quả bước), qua mặt cả Telegram lẫn gateway; và ghi `STATE/home/results`, nơi kịch bản để
  kết quả từng bước. Người soát độc lập vì thế chỉ chắc trước một người làm thật thà nhưng sai, không
  chắc trước một người làm bị chiếm.
- **Thứ người làm in ra tới được OpenAI (rủi ro 4).** Màn hình của người làm đi qua tmux trong hộp nên nằm trong log
  màn hình của CAO. Người soát đọc được log đó và có thể chép vào câu trả lời của nó, mà `get_agent_conversation` trả
  cho ChatGPT sau `redact`; `redact` chỉ che chuỗi có dạng token quen thuộc. Câu trả lời cuối bước của người làm cũng
  tới người soát và ChatGPT sau `redact`. Kết quả M13 (đo trong hộp ngày 14/12/2026): không cách nào vừa che thư mục
  log của CAO khỏi người soát vừa giữ sandbox của Codex chạy được, nên rủi ro này giữ nguyên.
- **Không công cụ nào của gateway trả màn hình của người làm (Quyết định R7)**; nó vẫn có thể tới OpenAI theo đường ở
  dòng trên. Bước người làm hết hạn ở `host` không có
  `screen_tail`, chỉ có `screen_note`; Linh đọc màn hình đó ở máy bằng `python -m agent_bridge.gateway screen <mã run>
  <bước>`.
- **Người làm gộp được thứ chưa push của Linh vào nhánh `agent/`.** Worktree dùng chung kho đối tượng và ref với repo
  thật, nên người làm đọc được `refs/stash` hay commit chưa push trên nhánh khác của Linh, và gộp được chúng vào nhánh
  run. Khi đó chúng ra bản để soát (người soát đọc, rồi có thể chép cho ChatGPT) và ra `get_git_diff`. Tự các công cụ
  đọc chỉ nhận `origin/main`, nhánh `agent/<mã run>` của workspace, commit gốc trong sổ và SHA là tổ tiên của chúng
  (Quyết định R2); `refs/stash` hay nhánh khác của Linh bị từ chối.

### Phát hiện lúc chốt run: để tham khảo, không phải bằng chứng

`finish` (việc cuối của kịch bản, và lệnh `finish` ở máy) báo những gì run đã đổi ngoài nhánh của nó: ref
trên origin đổi (`remote_refs_changed`, tức có thứ đã được push), repo thật đổi (`source_changed`), tệp ghi nhớ đổi
(`memory_changed`), khoá cấu hình git đổi (`config_changed`, `global_config_changed`), container mới. Chúng chỉ báo,
không sửa gì, và **chỉ bắt được nhầm lẫn của người làm, không bắt được người làm cố ý giấu**: người làm chạy bằng uid
của Linh, nên viết lại được sổ run (nơi giữ mọi giá trị "trước run"), cấu hình git của Linh (của repo và chung, ở
`~/.gitconfig`), các tệp trong `~/.claude`, và đọc được môi trường của mọi tiến trình cùng uid, kể cả gateway. Ngoài
ra: push qua `gh` hay API của GitHub (PR, issue, bình luận, release) không thấy được; ref đổi rồi trả lại như cũ trước
lúc chốt không thấy được; ref do người khác đẩy lên origin trong lúc run cũng làm `remote_refs_changed` đúng.

Hai lớp chặn push trong phiên người làm **lách được**: hook PreToolUse `deploy/hooks/deny_remote_writes.py` và
`remote.origin.pushurl` trỏ vào đường dẫn không có (đặt qua `GIT_CONFIG_*` trong môi trường của phiên). Hook chỉ gắn
với công cụ `Bash` (matcher trong `hostexec.SETTINGS_JSON`) và chỉ khớp lệnh gõ thẳng: `git push`, `git send-pack`,
`git http-push`, `git subtree push`, `git lfs push`, và với `gh` là **danh sách cho phép**: mọi lệnh gốc gh đã biết (danh
sách của gh 2.107, kể cả alias dựng sẵn `cs`, `ext`, `extensions`, `agent`, `agents`, `agent-tasks`, `skills`, `rs`, `at`)
bị chặn, trừ `gh issue view|list|status`, `gh pr view|list|diff|checks|status|checkout`, `gh repo view|list|clone`,
`gh release view|list`, `gh run view|list|watch|download`, `gh workflow view|list`, `gh label list`, `gh search …`,
`gh status`, `gh auth status` không có `-t`/`--show-token` (in token ra) (Linh quyết 15/12/2026, dòng H9: người làm cần
đọc issue; mở rộng 16/12; `checkout`, `clone`, `watch`, `download` chỉ ghi máy này). Lệnh gh hay lệnh đẩy git kết thúc
bằng `--help`/`-h` chỉ in trợ giúp nên qua (gh: từ trước nó không là tuỳ chọn, không `--`/`--end-of-options`, trừ
`gh api`, `gh extension`, `gh copilot`; git: `--help`/`-h` là từ duy nhất sau lệnh đẩy, `http-push` chỉ `--help`). `gh api` luôn bị chặn (ghi được bằng `-X`/`-f`); `gh alias`, `gh extension`, `gh secret`, `gh workflow run`, `gh run rerun`, … đều bị chặn. Một từ
sau `gh` không phải lệnh gh nào (chữ thường) thì cho qua. Hook tách lệnh bằng bộ tách từ của thư viện chuẩn (`shlex`,
kiểu POSIX, có dấu `;&|()<>`), rồi áp luật lên từ đã bỏ ngoặc: `-'c'`, `"-C"`, `\-R`, `gh pr "list"` là đúng `-c`, `-C`,
`-R`, `gh pr list`, như bash thấy. Ranh giới lệnh là các dấu của shlex (`;`, `&&`, `||`, `|`, `&`, `(`, `)`) và xuống
dòng. Một từ là **đục** khi nguồn của nó có `$`, dấu huyền, hay (ngoài ngoặc) ngoặc nhọn hay `*?[`: bash nở nó ra thứ
khác lúc chạy. `\` ngoài ngoặc không làm từ đục vì shlex bỏ nó đúng như bash (`git pu\sh` là `git push`). Đầu lệnh (từ
sau `gh`/`git` tới lệnh con) **chặn mặc định** (controller quyết ở vòng sửa 3 của Task 14): từ đục hay rỗng ở chỗ lệnh
con của gh, mọi từ đục trước lệnh con của git và trong vùng tuỳ chọn của `git subtree`/`git lfs` (`git $X push`, `git
$"push"`, `git $(echo push)`, `git push$X`, `git $_`, `git {push,}`), mọi chuyển hướng trước lệnh con của git (`git
2>/dev/null status` cũng bị chặn), chuyển hướng xen giữa `-R`/`--repo` và giá trị của nó, và `-c help.autocorrect…` đều
bị chặn. Riêng giá trị của tuỳ chọn git chỉ đường dẫn (`-C`, `--git-dir`, `--work-tree`, `-P`, …; không phải
`-c`/`--config-env`) được đục chỉ khi cả giá trị nằm trong một cặp ngoặc kép và là đúng một phép nở không có ngoặc
bên trong: `git -C "$PWD" status`, `git -C "$(git rev-parse --show-toplevel)" status` qua; `git -C $DIR` (không ngoặc:
bash tách từ, `D='. push'; git -C $D origin main` là `git -C . push origin main`), `"$@"`, `"$*"`, `"${a[@]}"`,
`"${!x}"`, `"$(dirname "$0")"` (shlex ghép ngoặc trong `$(…)` khác bash), `"$PWD/.git"`, `git -C $(case …) push`, `git
-C <(true) push` thì không (vòng sửa 4). Mẫu extglob trong đầu lệnh (từ dính ngay `(`: `git @(push)`, `gh @(pr) merge`,
`git subtree !(split)`) bị chặn. Mọi từ được xét như một lệnh có thể có, kể cả từ
nằm trong `$(…)`, dấu huyền hay `<(…)` mà lần xét đầu lệnh đã đi qua (`git -C $(git push) status` bị chặn). Từ có tên
gh/git dính ngay `$`, dấu huyền hay `(` bị chặn (`git${IFS}push`, `git$(echo) push`); ở tầng có trình thông dịch
(`bash`, `sh`, `eval`, `xargs`, `env`, `ssh`, …) tên dính `\` cũng vậy (`bash -c $'git\tpush'`, `printf 'gh\tpr merge 1'
| sh`), và tên có ngoặc, `\` hay `$` chen giữa chữ cũng vậy (`eval g\\it push`, `sh -c 'g\h pr merge 1'`). Tên ghép bằng
ngoặc hay `\` (`g''h`, `gi\t`, `/usr/bin/g''it`) được tìm thấy như tên thường; `$'…'` và `$"…"` được giải theo luật của
bash trước khi xét (`$'\x67it' push`, `g$''it push`, `bash -c $'g\x69t push'`), và chữ trong ngoặc dưới một trình thông
dịch được xét thêm bản đã giải lối thoát kiểu `printf` và bản đã bỏ lối thoát ngoặc kép (`bash -c "\$'\\x67it' push"`).
`$'…'` còn được giải trên chữ thô, bất kể ngoặc mà shlex ghép (`# don't` rồi `$'\x67it' push #'`; vòng sửa 5). Có `\` +
xuống dòng thì hook xét cả bản nối dòng lẫn bản không nối, chặn khi một bản bị chặn; và vì bash nối từng chỗ một (không
nối trong chú thích, sau `\\` hay trong ngoặc đơn, nối mọi chỗ khác), chữ có `\` + xuống dòng cùng `#`, `'` hay `\\` +
xuống dòng mà có thể có tên gh/git thì bị chặn luôn (vòng sửa 5: `true # c\` rồi `git \` rồi `push`). Tên ghép bằng một
phép thay lệnh không có ngoặc lồng (`g$()it`, ``g``it``, `gi$(:)t`, `g$(true)h`) bị chặn ở mọi tầng. Lệnh có gạch nối của git (`/usr/lib/git-core/git-push`, `git-send-pack`,
`git-http-push`, `git-receive-pack`, `git-remote-…`) bị chặn, `git-subtree`/`git-lfs` xét như `git subtree`/`git lfs`.
Mẫu glob ngoài ngoặc khớp được tên gh/git hay lệnh có gạch nối (`/usr/bin/g[i]t`, `/usr/bin/?it`, `git-pus?`; cần ít nhất
hai phần tử không phải `*`/`?`, nên `ls *`, `g*` qua) và mọi mẫu extglob (`@(`, `+(`, `!(`, `?(`, `*(` dính liền, ví dụ
`/usr/bin/@(git)`) bị chặn khi chữ có tên gh/git (kể cả ghép) hay nhắc `extglob`, trừ trong phép tính `$((…))`/`((…))`
(`echo $(( 2*(3+4) ))` qua). Glob một phần tử khớp được lệnh có gạch nối trong exec-path (`/usr/lib/git-core/???????h`
là `git-push` trên máy này) vẫn lọt: kết quả phụ thuộc hệ tệp (dòng `gap`). `gh auth status`
chặn `-t`/`--show-token` và mọi từ đục (`$'-t'`, `$@-t`, `$(…)`) tới ranh giới lệnh. Mọi từ còn chứa khoảng trắng hay
`;&|()` sau khi bỏ ngoặc (chữ trong ngoặc, `bash -c '…'`, thân heredoc, `"$(…)"`) được đọc lại như một lệnh, sâu tối
đa 4 lớp. Chữ đó được đọc lại kể cả khi chỉ là đối số, vì
nhiều lệnh chạy đối số của mình qua shell (`git rebase -x '…'`, `git -c core.editor='…'`), nên lời commit nhắc một lệnh
ghi bị chặn: người làm viết lời commit ra tệp bằng công cụ Write rồi `git commit -F <tệp>`. Ngoặc lẻ trong chữ đó
(`doesn't`, `it's`) được bỏ rồi đọc lại, nên lời commit thường (kể cả dạng `-m "$(cat <<'EOF' … EOF)"`) qua; ở tầng có
trình thông dịch, hay khi có `$'`, ngoặc lẻ là chặn. Chặn luôn, không đoán: quá 64 tuỳ chọn hay từ phải xét sau một
`gh`/`git`; đọc lại quá 4 lớp, quá 4 lần độ dài lệnh nhập, hay quá 1.000 từ trong ngoặc khác nhau; lệnh nhập dài hơn
100.000 ký tự có tên gh/git. Với gh, chuyển hướng trước lệnh con được bỏ qua (bash bỏ chúng khỏi argv), trừ khi đích đục
hay là `<(…)`. Giữa `gh` và lệnh con chỉ được có `-R`/`--repo`/`--hostname` với giá trị không đục, không bắt đầu bằng
`-`/`=`; mọi tuỳ chọn khác ở đó bị chặn, vì cobra bỏ qua giá trị của tuỳ chọn lạ rồi tìm lệnh con thật (`gh -b x pr
merge 1`); chỉ `gh --version`/`gh --help` trần được qua. Động từ đọc phải là cả từ ngay sau lệnh con, có thể kèm `,` `.`
`:` `;` `!` `?` `)` ở cuối (lời commit: `gh issue view,`); dài hơn (`viewer`, `view-x`, `view'x'` = `viewx`) hay đục thì
bị chặn. Giá trị của tuỳ chọn git (`-C`, `-c`, `--git-dir`, …) và của git-subtree (`-P`/`--prefix`, `--annotate`,
`-b`/`--branch`, `--onto`, `-m`/`--message`, theo OPTS_SPEC của git 2.53, kể cả tên dài viết tắt `--ann` và chùm `-qP`;
`-S` ăn phần còn lại của chùm) được bỏ qua khi tìm lệnh đẩy. `xargs git`/`xargs gh` không có lệnh con gõ thẳng (lệnh con
đến từ đầu vào) và `GIT_CONFIG_*=` (alias, autocorrect qua biến môi trường) bị chặn. Dựng tên lệnh gh/git lúc chạy
(`{gh,pr,merge}`, `$(echo git) push`, `cmd=gh; $cmd pr merge 1`) vẫn lọt: ngoài phạm vi. Alias bash và giá trị mặc
định của phép nở cũng là dựng tên lúc chạy: hook chặn dạng gõ thẳng (`alias g=git`, `alias g='gh'`,
`BASH_ALIASES[g]=git`, `hash -p /usr/bin/git p`, mọi `${…}` mà phần sau tên biến có `gh`/`git` hay cùng chữ dính hai bên
làm thành tên: `${x:- git}`, `${x:-g}it`, `g${x:-i}t`, `g${X}it`), còn alias nạp từ tệp, `alias "$a"`, hay tên đến từ
biến (`${x:-$Y}`, `g$@it` khi không có đối số) thì vẫn lọt. Đổi tên tệp chạy (`ln -s /usr/bin/git ./p`, `cp
/usr/bin/git ./p` rồi `./p push`) và chữ dựng bởi `echo -e`/`printf %b` với `\0NNN` hay một định dạng `printf` (`printf
'g%st push' i | bash`) rồi đưa vào shell cũng là dựng lúc chạy hay phụ thuộc hệ tệp: lọt (dòng `gap`). Nó cũng không chặn một script
hay alias git gọi push (`git -c alias.p=push p`), một `claude -p` lồng, Python hay `curl` tới API của GitHub;
`help.autocorrect` chỉ bị chặn khi đặt trên dòng lệnh hay `GIT_CONFIG_*`, không khi nằm trong tệp cấu hình git (Linh
chưa đặt nó). Lệnh ghi của `kubectl` (`apply`, `delete`, `rollout restart`, …) nằm ngoài phạm vi của hook: hook chỉ xét
git và gh, cụm máy dựa vào profile và chế độ `auto` (controller quyết 16/12/2026). Bảng ca `tests/data/hook_cases.jsonl`
ghi các đường lách này là dòng `gap`; `tests/test_hook_oracle.py` chạy từng dòng thật trong bwrap không mạng với
gh/git/kubectl/curl giả để chắc rằng dòng `allow` không ghi và dòng `gap` vẫn ghi; `tests/hook_mutants.py` (chạy tay)
đột biến hook và đòi mọi bản chết.

### Những gì có thật, và giới hạn của chúng

| Lớp | Làm gì | Giới hạn |
|---|---|---|
| Cổng chạy lệnh | Chỉ phục vụ run `host` đã duyệt còn đang chạy (dòng sổ run, dấu có hạn: giờ nộp + 8.700 giây), bốn việc cố định (`claude`, `snapshot`, `check`, `finish`); tự dựng argv và môi trường, không lấy biến nào của hộp; từ chối `--dangerously-skip-permissions`, `bypassPermissions` và `--disallowedTools`. Đóng kết nối là giết cả nhóm tiến trình của phiên; unit đặt `KillMode=control-group`, và cổng quét cgroup của nó tới trống trước khi nhả khoá chuỗi | Một tiến trình rời unit bằng `systemd-run --user` (hay một dịch vụ người dùng khác, hay một container Docker) nằm ngoài tầm của cổng. Cổng chỉ chạy khi Linh đăng nhập (`Linger=no`, Quyết định R29) |
| Ai gọi được cổng | Hộp gắn thư mục `STATE/exec` chỉ đọc ở `/run/bridge/exec`. Người soát và người làm của `poc1` chạy dưới Landlock `--no-unix`, không tạo được socket unix (đã đo cho hộp ở T19; kiểm thử hộp H6 cho cổng chạy lúc nghiệm thu, chưa chạy) | Người làm `host` gọi được cổng của chính nó, như mọi tiến trình cùng uid trên máy |
| Sổ run hỏng chặn mọi run `host` | Một dòng sổ không đọc được (hỏng, sai khuôn, quá 1 MB), hay **bất kỳ tệp `*.json` lạ nào** trong `gateway/runs/`, làm gateway từ chối mọi run `host` mới: không biết run đó đã đổi gì. `finish <mã run>` ở máy nói vậy; Linh chuyển tệp đó ra khỏi thư mục sổ để mở lại. Cái giá: gateway quên run đó (không bao giờ chốt, worktree và nhánh `agent/` của nó không còn ai theo dõi), nên xem tay tệp, worktree và nhánh trước khi chuyển | Người làm ghi được sổ, nên nó cũng tự gỡ được chặn này |
| Run cần xem chặn run kế tiếp | Run đã chốt có repo thật đổi, ref trên origin đổi hay không so được, cảnh báo, khoá cấu hình git chung đổi, hay bảng đầu nhánh không đọc được: run `host` kế tiếp của workspace bị từ chối tới khi Linh chạy `finish <mã run>` ở máy | Khoá gắn với workspace, chưa với repo nguồn |
| Cấu hình git của repo thật | Gateway fetch `origin/main` trước mỗi run mới, bằng quyền của Linh. Khoá cấu hình git của repo có thể chạy chương trình hay đổi hướng remote (`core.gitProxy`, `core.askPass`, `core.alternateRefsCommand`, `url.*` kể cả `url.*.insteadOf`, `credential.*`, `http.*`, `protocol.*`, `remote.origin.{vcs,proxy,proxyAuthMethod,receivepack}`) làm fetch từ chối tới khi Linh gỡ khoá đó. Mọi lệnh tới origin ghim upload-pack, `core.sshCommand=/usr/bin/ssh` và tắt `ext::`; git chạy từ `/usr/bin` với `PATH=/usr/bin:/bin` | Khoá cấu hình git **chung** (`~/.gitconfig` và tệp include) đổi trong lúc run chỉ được nêu tên ở `finish`, không bị từ chối, và cần Linh xác nhận (`finish`) trước run kế tiếp. `remote.origin.url` bị đổi hướng chỉ được báo. Không che `~/.ssh/config` hay cấu hình hệ thống |
| Tệp chỉ dẫn agent | Tệp agent bị `.gitignore` (`.claude/settings.local.json`, …) trong worktree được liệt kê trên kế hoạch và ghim cho lượt nối tiếp: đổi sau khi duyệt thì phải duyệt lại | Không ghim (khe đã biết): tệp chỉ dẫn agent đã commit nhưng bị đặt `skip-worktree` hay `assume-unchanged`, và `CLAUDE*.md` nằm trong thư mục run (ngoài worktree). Đổi `~/.claude/CLAUDE.md` hay `~/.claude/settings.json` không được báo. Thư mục run không hiện hộp hỏi tin thư mục (đo M3), nên hook và cài đặt `.claude/` **đã commit** trong repo được nạp mà không ai thấy, chạy bằng quyền của Linh |
| Bản để soát | Chỉ nội dung đã commit ở đầu nhánh, dựng từ `git ls-tree` + `cat-file` trong thư mục riêng của cổng rồi đổi tên vào `review/`; symlink thành tệp chữ; tệp ngoài git chỉ có tên. `safe.bareRepository=explicit` trong `~/.gitconfig` của hộp và trong `confined/git`, nên một cây có dạng repo trần trong bản để soát không làm `git` của hộp chạy `core.fsmonitor` của nó. Khoá này chỉ chặn git tự nhận repo trần; `GIT_DIR`, `--git-dir` hay một `-c safe.bareRepository=all` đặt sau vẫn mở được | Xem dòng "gộp thứ chưa push" ở trên |
| Dọn nhánh | `clean` gỡ worktree và nhánh `agent/` của run, hỏi trước khi xoá nhánh chưa merge (gõ `xoa`), không bao giờ hỏi xoá nhánh đã push | Nhánh đã squash-merge rồi bị xoá trên origin vẫn được coi là "đã push": xoá tay. Một `credential.helper` là tên trần nằm ngoài `/usr/bin:/bin` làm mọi kiểm remote thành "không rõ" (git chạy với `PATH` cố định) |

CAO chạy lại (resume) một run đã chốt thì mọi việc gọi cổng bị từ chối "run is not running": đó là đúng, không phải
lỗi cần sửa.

## Hộp: các đe doạ đã chặn (workspace `box`, và người soát ở mọi chế độ)

| # | Đe doạ | Chặn bằng | Trạng thái |
|---|---|---|---|
| T1 | Agent đọc khoá SSH, kubeconfig, token của máy chủ | Hộp không gắn các đường dẫn đó | Đã đo |
| T2 | Agent quét hoặc gọi mạng nội bộ, cụm k3s, Proxmox | Network namespace riêng; proxy chỉ cho 3 tên miền, từ chối cả khi tên được phép trỏ về địa chỉ nội bộ | Đã đo |
| T3 | Agent đẩy mã, merge, deploy | Không có thông tin đăng nhập nào, không có đường mạng tới GitHub | Đã đo (đường mạng); theo thiết kế (thông tin đăng nhập) |
| T4 | Leo quyền: sudo, docker.sock | `no_new_privs`, không có docker.sock trong hộp | Đã đo |
| T5 | CAO chạy agent với cờ bỏ qua quyền (mặc định của CAO cho cả Claude và Codex) | Profile đặt `permissionMode`/`codexProfile`; lớp bọc thoát mã 64 nếu thấy cờ | Đã đo |
| T6 | Reviewer sửa repo, hoặc sửa mã để "tự làm cho đạt" | Landlock của lớp bọc + sandbox chỉ đọc của Codex; `git` của nó là bản bị giới hạn (T21) | Đã đo |
| T7 | Executor sửa sổ của CAO, kịch bản, profile, cấu hình của reviewer | Landlock: executor chỉ ghi workspace, `~/.claude`, `/tmp`; chỉ đọc thêm thư mục `tmp` của CAO (tệp system prompt). Ba đường vòng quanh lớp này đã đóng ngày 09/12: T19, T20, T21 | Đã đo với Claude thật qua CAO (đo lại 09/12) |
| T8 | Executor đọc phiên ChatGPT của Linh (`~/.codex/auth.json`) | Landlock: `~/.codex` không nằm trong vùng đọc của executor; cùng ba đường vòng như T7 | Đã đo với Claude thật qua CAO (đo lại 09/12) |
| T9 | Uỷ thác đệ quy, vòng lặp không dứt, đốt hạn mức | Agent không có công cụ MCP của CAO và không gọi được API của CAO (T20); vòng do kịch bản đếm, trần cứng 5; hạn mỗi bước | Luật có kiểm thử; run `poc1` đã dừng đúng ở trần 5 vòng |
| T10 | Hai agent "đồng ý" sai; reviewer bị chèn lệnh "hãy APPROVE" | `check_cmd` do kịch bản chạy; reviewer vòng 1 không nhận lời kể của executor; chỉ tính dòng VERDICT cuối đúng dạng | Luật đã có kiểm thử |
| T11 | Tiêu chí bị đổi giữa chừng | Tiêu chí là input của run, CAO ghi sổ và băm vào `plan_id` | Theo thiết kế của CAO |
| T12 | ChatGPT (hoặc ai chiếm được phiên ChatGPT) chạy lệnh tuỳ ý, đọc tệp ngoài workspace, hay tự duyệt kế hoạch | Gateway chỉ có 11 công cụ có kiểu, danh sách workspace trong `gateway.json`, không có công cụ chạy lệnh; không công cụ nào duyệt được kế hoạch: Linh duyệt bằng nút Telegram hoặc ở terminal (mục "Mặt duyệt qua Telegram" dưới đây); `check_cmd` lấy từ cấu hình | Đã đo (`tests/test_gateway.py`); gateway sau tunnel từ 09/12, đã nhận 22 lời gọi công cụ từ ChatGPT trong ngày (`start_workflow` trả `approval_required` cho tới khi Linh duyệt trên máy) |
| T13 | Lộ bí mật qua chữ trả về ChatGPT | `redact.py` che dạng token và cả khối khoá riêng trước khi trả; thân lỗi của CAO và mọi lỗi nội bộ ở lại sổ kiểm toán; CAO cũng che bản ghi bước | Đã đo. Là lớp thứ hai: ranh giới thật là hộp không có bí mật của máy |
| T14 | Lệch phiên Codex: bản chép `auth.json` trong hộp làm mới token, bản ngoài hỏng (hoặc ngược lại) | Token còn hạn 7,9 ngày lúc chép nên PoC chưa đụng; lâu dài cần `codex login` riêng trong hộp | **Mở** |
| T15 | Đầu vào từ Internet tới máy | Không mở cổng vào: tunnel gọi ra; `cao-server` chỉ nghe loopback trong hộp | Theo thiết kế |
| T16 | `tunnel-client` bị dùng làm bàn đạp vào mạng LAN (tính năng Harpoon của nó là một máy khách HTTP, mặc định nhận địa chỉ loopback và mạng riêng) hoặc đọc tệp của máy | Hộp bubblewrap riêng (`deploy/tunnel.py`): đường ra duy nhất là `api.openai.com:443`, không thấy HOME thật; của `run/` nó chỉ thấy hai tệp socket (proxy, gateway); thêm cờ tắt Harpoon và dò OAuth | Đã đo (`tests/test_tunnel_box.py`) |
| T17 | Repo do agent viết lừa gateway đọc tệp của máy rồi trả cho ChatGPT: symlink trong repo, `objects/info/alternates` trỏ sang repo khác, đổi thư mục workspace thành symlink | Mọi lệnh đọc repo chạy trong bubblewrap `--unshare-all` chỉ thấy workspace đó (không `/proc`, tên máy cố định); gắn theo fd mở `O_NOFOLLOW`; đọc tệp bằng cách mở từng thành phần đường dẫn với `O_NOFOLLOW`, không theo symlink nào | Đã đo (`tests/test_gateway.py`; bỏ sandbox thì kiểm thử đỏ) |
| T18 | Agent giả tệp kết quả hoặc sổ mạng mà `get_execution_evidence` đọc | Kịch bản (không phải agent) ghi `~/results`, agent không ghi được ở đó; sổ mạng nằm ở `run/`, nơi hộp không thấy; gateway không đọc tệp kết quả qua symlink; agent không còn gọi được API của CAO để ghi đè kết quả một bước (T20) | Đã đo |
| T19 | Agent mượn tiến trình ngoài Landlock: gọi `tmux run-shell` để máy chủ tmux (không bị giới hạn) chạy lệnh hộ, tức thoát cả lớp Landlock | Bộ lọc seccomp của lớp bọc (`landlock.py --no-unix`) cấm tạo socket `AF_UNIX`. Landlock của nhân này không quản việc nối tới socket unix, nên chỉ riêng Landlock là không đủ | Đã đo: trước khi sửa, lệnh ghi ngoài vùng thành công qua tmux; sau khi sửa `tmux` thoát mã 1 ở cả hai agent thật |
| T20 | Agent gọi API của CAO (không xác thực): tự duyệt `plan_id`, ghi đè kết quả một bước, mở phiên với profile khác, huỷ run | Landlock chỉ cho nối TCP tới cổng proxy 8118; socket API do máy chủ tạo rồi trao vào hộp dưới dạng fd, trong hộp không có đường dẫn nào tới nó | Đã đo với Claude và Codex thật (`curl` tới 9889: 08/12 trả 200, 09/12 trả 000) |
| T21 | Repo do executor viết chạy chương trình với quyền của `cao-server` (đọc được phiên ChatGPT, sổ CAO, ghi được mọi thứ trong hộp): qua `check_cmd`, hoặc qua cấu hình git của repo (`core.fsmonitor`, `filter.*`…) mỗi khi kịch bản, CAO hay Codex gọi `git` | `check_cmd` chạy trong Landlock với quyền của executor, không có token; mọi `git` trong hộp là `deploy/box/confined/git` (chỉ đọc workspace, không ghi ngoài `/tmp`) | Đã đo |
| T22 | Máy chủ ghi tệp vào thư mục mà hộp ghi được (sổ mạng, tệp pid, socket và nhật ký của gateway): agent đổi tệp thành symlink để máy chủ ghi đè tệp của máy, hoặc sửa sổ mạng | `run/` chỉ máy chủ thấy. Hộp CAO chỉ được gắn tệp socket của proxy, và khi có workspace `host` thêm thư mục `STATE/exec` (socket của cổng chạy lệnh, tệp `host-workspaces`) gắn chỉ đọc ở `/run/bridge/exec`; hộp tunnel chỉ hai tệp socket | Đã đo |
| T23 | Repo mang cấu hình của agent vào phiên reviewer: `.codex/config.toml` (máy chủ MCP và hook chạy ngoài sandbox lệnh của Codex, với quyền của chính Codex), `AGENTS.md` (nạp thành chỉ dẫn). CAO tự trả lời "tin thư mục này" nên Codex nạp cả hai | `.codex` và `.agents` của mỗi workspace bị ghim thành thư mục rỗng chỉ đọc; `project_doc_max_bytes = 0`; lớp bọc codex thoát mã 67 nếu workspace chưa được ghim | Đã đo với Codex thật: trước khi sửa, lệnh cài trong repo **đã chạy** |
| T24 | Executor commit thêm sau lần review cuối: thứ được duyệt khác thứ nằm ở `HEAD` | Kịch bản so `HEAD` sau lệnh kiểm với commit reviewer đã duyệt; khác thì `escalated:head_moved` | Luật có kiểm thử |
| T25 | Repo làm lệch thứ ChatGPT thấy hoặc làm treo gateway: `refs/replace`, thuộc tính `-diff`, FIFO, symlink đổi giữa lúc kiểm và lúc đọc | `GIT_NO_REPLACE_OBJECTS`, `--text`; chỉ đọc tệp thường, mở không chặn; hết giờ hoặc mã thoát khác 0 là lỗi, không phải kết quả rỗng; ba lệnh đọc cùng lúc là tối đa | Đã đo (`tests/test_gateway.py`) |

## Rủi ro còn lại, nói thẳng

1. **Reviewer đọc được token Claude, phiên ChatGPT của Codex và sổ của CAO.** Sandbox của Codex phải mở
   thư mục gốc để đặt luật, nên lớp Landlock của reviewer cho đọc cả hộp (đo lại 09/12: vẫn đọc được cả
   ba). Giảm nhẹ: lệnh của reviewer không có mạng (đã đo), nó không ghi được gì ngoài `~/.codex` và `/tmp`,
   repo không còn cài được chương trình vào phiên của nó (T23), token Claude chỉ có phạm vi suy luận và thu
   hồi được. Đường lộ còn lại là chữ nó trả về, sẽ qua bộ che ở gateway.
2. **`/tmp` trong hộp dùng chung** giữa hai agent và các tiến trình không bị Landlock (`cao-server`, tmux).
   Tôi chưa soát CAO đọc gì từ `/tmp`. Một agent để tệp ở đó cho agent kia đọc cũng là một kênh chèn lệnh.
3. **Cùng uid, cùng PID namespace.** Agent gửi được tín hiệu cho `cao-server`, tmux và agent kia (làm sập,
   không đọc hay sửa được gì: Landlock chặn `ptrace` và `/proc/<pid>/environ` của tiến trình ngoài vùng, đã
   đo). Hậu quả là run hỏng, không phải lộ dữ liệu.
4. **Bộ lọc seccomp chỉ viết cho x86_64** (máy khác thì lớp bọc từ chối chạy). `socketpair()` vẫn được vì
   node cần: nó cho một cặp socket nối sẵn, không nối được tới máy chủ nào có sẵn. `io_uring` bị tắt.
5. **Cờ `use_legacy_landlock` của Codex sẽ bị bỏ.** Nâng Codex mà không xem lại là reviewer không chạy được
   lệnh nào. Giữ nguyên 0.155.1.
6. **Một uid cho tất cả.** Hộp dùng uid của Linh ánh xạ vào trong. Bản lâu dài nên là một người dùng hệ
   thống riêng hoặc một VM riêng; cả hai cần quyền quản trị nên chờ Linh duyệt.
7. **Token Claude đọc được bởi chính executor.** Không tránh được: nó cần token để chạy. Phạm vi chỉ là
   suy luận; đường ra mạng chỉ có ba tên miền.
8. **Gateway chạy bằng uid của Linh, ngoài mọi hộp.** Nó phải thế để gọi được `cao.sock` và dựng sandbox
   đọc repo. Một lỗi trong gateway vì vậy là lỗi trên máy thật. Giảm nhẹ: tham số có kiểu và được kiểm bằng
   biểu thức chính quy, không chuỗi nào của ChatGPT đi vào shell, mọi thứ chạm tới repo đều ở trong sandbox.
9. **Chữ của agent và của repo tới ChatGPT nguyên văn** (đã che bí mật). Một repo có thể chứa câu nhằm lái
   ChatGPT. ChatGPT không leo quyền được qua 11 công cụ, và workflow nào cũng cần người duyệt (một lần bấm Duyệt từ tài khoản Telegram đã ghi danh của Linh, hoặc lệnh ở máy),
   nhưng người đọc câu trả lời của ChatGPT nên biết nguồn chữ đó.
10. **Git tin kho object của repo.** Object giả không bị kiểm băm khi đọc, nên `get_git_diff` cho thấy thứ
    repo khai; `git fetch` từ bên ngoài (bước lấy kết quả ra) thì có kiểm. Cấu hình git của repo vẫn chạy
    được chương trình, nhưng chỉ ở hai nơi: trong sandbox đọc của gateway (không mạng, không HOME, chỉ thấy
    workspace đó, chỉ đọc) và dưới Landlock với quyền của executor.
11. **Ghim `.codex`/`.agents` có hai giới hạn.** Repo nào tự có hai thư mục đó thì trong hộp chúng bị che
    (chưa hỗ trợ). Workspace thêm khi hộp đang chạy thì chưa được ghim cho tới lần khởi động lại; trong lúc
    đó Codex từ chối chạy ở workspace ấy (mã 67). `.claude/` của repo không bị ghim: chỉ executor đọc nó, và
    thứ nó chạy được từ đó cũng chỉ có quyền của executor.
12. **Cổng duyệt của CAO ghi người duyệt là `agent`** (tên người dùng trong hộp). Ai duyệt thật, và bằng đường
    nào, là do sổ kiểm toán của gateway ghi (`approve@terminal`, `approve@telegram`). Từ 09/12 agent không còn gọi
    được route duyệt (T20).

## Mặt tham số mới: model, mức suy luận, hạn bước (spec 09/12, workspace#530)

ChatGPT chọn được model và mức suy luận cho từng vai, và hạn mỗi bước. Ba rủi ro đầu của mục 7 trong spec:

| Rủi ro | Chặn bằng | Trạng thái |
|---|---|---|
| Người soát yếu đi: ChatGPT chọn model nhỏ hoặc mức thấp cho Codex | Chỉ giá trị trong `run_options` của `gateway.json` (đừng liệt kê mức thấp cho người soát); dòng "Người soát (Codex)" trên màn duyệt | `tests/test_gateway.py`, `tests/test_options.py` |
| Hết hạn mức thuê bao nhanh: model lớn, mức cao, nhiều vòng | Danh sách cho phép; "cả run dài nhất khoảng N phút" trên màn duyệt và trong câu trả lời của `start_workflow`; nghỉ 120 giây sau một run không trọn vẹn | Đã có test; con số 120 giây chờ phép đo 6 ở nghiệm thu |
| CLI im lặng với giá trị sai (đo 09/12: Claude nhận model lạ kèm cảnh báo, bỏ qua mức lạ; Codex khởi động với cả hai) | Chỉ giá trị đã qua `deploy/check_options.py` mới vào danh sách. Cầu nối không tự so banner lúc chạy: chuỗi banner đổi theo bản CLI và có khi không còn trong bản ghi (`transcript_truncated`) | Lệnh kiểm có test trên chính kết quả đo 09/12 |

Tên model và mức tới từ ChatGPT: so khớp nguyên văn (không `lower()`, không cắt khoảng trắng), dạng bị giới hạn bởi
biểu thức chính quy ở cả gateway và kịch bản, và màn duyệt đổi ký tự không in được thành `\uXXXX`. Mọi lựa chọn nằm
trong input của run, tức trong `plan_id`: đổi một giá trị là một kế hoạch mới phải có người duyệt.

## Mặt duyệt qua Telegram và chạy nối tiếp (chặng 1, chỉ workspace `box`; spec 10/12 sửa 11/12, mục 6.8, 6.9, 7 và 14)

Từ chặng 1, mỗi run cần Linh duyệt bằng nút trên Telegram hoặc ở terminal; ChatGPT không có công cụ duyệt nào. Run
cũng có thể dừng để hỏi Linh rồi chạy nối tiếp. Bản đầu của chặng 1 cho ChatGPT chuyển mã sáu số tới `approve_plan`;
ngày 11/12/2026 ChatGPT từ chối chuyển mã (M10 của spec), nên từ 12/12/2026 công cụ đó bị bỏ và thay bằng nút
Telegram. Bảng dưới viết cho workspace `box` (`poc1`). Duyệt và chạy nối tiếp cũng áp cho workspace `host` của chặng 2,
nhưng mọi dòng dựa vào hộp thì không đúng với người làm `host` (mục "Chế độ `host`: KHÔNG cách ly" ở đầu tệp).

| Rủi ro | Chặn bằng | Trạng thái |
|---|---|---|
| **Ai khởi động được một run.** Một kế hoạch chạy cần hai thứ: phiên ChatGPT của Linh (để gọi `start_workflow`) và một lần bấm Duyệt từ tài khoản Telegram đã ghi danh; hoặc Linh ngồi ở terminal. Mất cả phiên ChatGPT lẫn một phiên Telegram của tài khoản đã ghi danh (điện thoại, máy tính, web, hay tài khoản bị chiếm) thì người lạ khởi động được run, giới hạn bởi hộp và danh sách workspace | Không công cụ MCP nào duyệt được. Approver chỉ nhận lần bấm mà mã người dùng **và** mã cuộc trò chuyện khớp tệp ghi danh, với dữ liệu nút đúng dạng `a:<plan_ref>` hay `d:<plan_ref>`; mọi update khác (người khác bấm, tin chữ, nhóm) bị bỏ, không trả lời, để lại một dòng `telegram:ignored` (chỉ mã người gửi và loại update, không có chữ). Duyệt đi qua cùng hàm và cùng khoá tệp với lệnh ở terminal: bấm hai lần chỉ một tác dụng; kế hoạch đã chạy, bị từ chối hay quá 30 phút thì nút chỉ báo "không còn". Chưa ghi danh, hoặc tệp ghi danh không phải tệp thường của đúng người dùng với quyền 600, thì không gửi gì và chỉ duyệt được ở terminal | Đã có test với Telegram giả (`tests/test_approver.py`, `tests/test_telegram.py`, `tests/test_gateway.py`); chưa thử với Telegram thật |
| **Thứ Linh đọc phải là thứ được duyệt.** Một ChatGPT bị lái (bởi chữ trong repo, câu trả lời của agent, hay người cầm phiên) có thể tả một kế hoạch bằng lời mà khởi động kế hoạch khác | Tin Telegram do gateway dựng từ tệp chờ duyệt của chính nó, không từ lời ChatGPT kể trong khung chat; mục tiêu, tiêu chí và câu trả lời trong tin vẫn là chữ ChatGPT đã chuyển, nên đọc chúng như dữ liệu không tin cậy; mỗi nút mang `plan_ref` của đúng kế hoạch trong tin đó, và duyệt dùng kế hoạch đã lưu, không bao giờ dùng giá trị tới từ ChatGPT. Lời ChatGPT kể trong khung chat không đi vào việc duyệt: Linh đọc tin Telegram (hoặc `approve` ở terminal). Tin gửi dạng chữ thường, không `parse_mode`, không xem trước liên kết; ký tự ẩn hiện thành `\uXXXX`. Telegram vẫn tự biến đường dẫn, @tên và /lệnh trong chữ thường thành chữ bấm được: đừng bấm liên kết trong tin duyệt. Tin dài chia thành nhiều tin "(phần i/n)", nút chỉ ở tin cuối; chưa gửi được tin cuối trong 10 giây thì không gửi nút | Đã có test (`test_plan_text_from_show_only`, `test_notify_plan_buttons_on_last_part_only`, `test_notify_plan_stops_before_the_buttons_when_time_runs_out`). Tin dài có hiện đủ và đúng thứ tự trên điện thoại không: chưa đo (M10 mới của spec) |
| **Dữ liệu ra ngoài** (giới hạn của spec, mục 6.8). Mục tiêu, tiêu chí, câu hỏi của người làm và câu trả lời của Linh đi qua máy chủ Telegram | Gateway chỉ gửi các trường của kế hoạch (`plan_text` trong `telegram.py`), không gửi diff, tệp hay câu trả lời của agent; câu hỏi của người làm đã qua lớp che bí mật | **Rủi ro còn lại, nói thẳng.** Đừng đưa bí mật vào mục tiêu hay tiêu chí |
| **Người làm vẫn với tới được** (giới hạn của spec, mục 6.8; rủi ro 3). Ở chế độ `host` (từ chặng 2), người làm chạy bằng tài khoản của Linh, nên đọc được token bot trong `gateway/telegram.json` và tự gọi được hàm duyệt. Telegram chặn được ChatGPT, hay ai cầm phiên ChatGPT của Linh, khởi động một run; nó không chặn được một người làm đang chạy | Ở `box` (chặng 1), tệp ghi danh nằm dưới `STATE/gateway/`, nơi hộp CAO và hộp tunnel không gắn vào; approver chạy ngoài cả hai hộp | Đúng cho `box`. **Rủi ro còn lại, nói thẳng**, cho `host` (có từ chặng 2) |
| **Ai cầm điện thoại hay một phiên Telegram của tài khoản** (giới hạn của spec, mục 6.8). Approver chỉ kiểm mã người dùng và mã cuộc trò chuyện, mà Telegram gửi hai mã đó như nhau từ mọi nơi tài khoản đang đăng nhập. Nên ai cầm điện thoại của Linh, hay bất kỳ phiên Telegram nào đang đăng nhập tài khoản đã ghi danh (Telegram Desktop, Telegram Web, kể cả trên máy dùng chung), hay chiếm được tài khoản (ví dụ lấy được mã đăng nhập gửi qua SMS khi chưa đặt mật khẩu xác minh hai bước), thì duyệt được | Người đó chỉ duyệt được kế hoạch đang chờ, mà kế hoạch thì phải do phiên ChatGPT của Linh (hoặc người ở máy) tạo; duyệt vẫn chỉ mua một run, trong hộp, trên một workspace có trong danh sách. Phần của Linh: bật xác minh hai bước của Telegram (mật khẩu đám mây); xem Cài đặt › Thiết bị và kết thúc mọi phiên không nhận ra; không để Telegram đăng nhập trên máy dùng chung. Khoá màn hình hay mã khoá ứng dụng chỉ che một thiết bị, không che phiên khác của cùng tài khoản | **Rủi ro còn lại, nói thẳng.** Bot không phân biệt được thiết bị: bảo vệ tài khoản Telegram là bảo vệ cổng duyệt |
| **Ghi danh nhầm người.** Trong lúc `telegram-enroll` chờ, người khác gửi tin cho bot trước Linh để tài khoản của họ được ghi danh, rồi từ đó duyệt được | Lệnh in một mã dùng một lần (22 ký tự ngẫu nhiên từ `secrets`) và đường dẫn `https://t.me/<tên bot>?start=<mã>`; chỉ nhận đúng tin `/start <mã>` trong cuộc trò chuyện riêng, mọi tin khác (kể cả `/start` không kèm mã, mã sai, tin trong nhóm) bị bỏ và lệnh vẫn chờ. Lệnh cũng bỏ mọi update có trước khi nó chạy; in tên và mã người dùng của người gửi đúng mã; tin thử chỉ tới người đó; chỉ lưu khi đúng người đó bấm đúng nút của lần chạy này; quá 5 phút thì không lưu gì | Đã có test (`test_enroll_needs_the_one_time_code`). Từ 13/12/2026 mã dùng một lần đóng khe "ai biết tên bot thì gửi `/start` trước" (thấy khi soát mã 12/12/2026). **Rủi ro còn lại, nói thẳng:** ai nhìn thấy terminal trong lúc lệnh chờ thì thấy mã và vẫn gửi trước được; ghi danh ở chỗ không ai khác thấy màn hình, kiểm tên và mã người dùng lệnh in ra, và không nhận được tin thử thì dừng lệnh (Ctrl-C) |
| Một lần duyệt chạy nhiều run, hoặc lượt duyệt cũ bị dùng lại | Mỗi kế hoạch mang một nonce ngẫu nhiên nằm trong tệp chờ duyệt: nộp xong là kế hoạch đã dùng, mã kế hoạch của CAO đổi theo; gateway tiêu tệp trước khi nộp, nên một lần nộp không rõ kết quả cũng không mua run thứ hai; kế hoạch chờ hoặc đã duyệt quá 30 phút thì hết hạn | Đã có test |
| **Token bot lộ cho phía hộp hoặc ra ngoài.** Token là chìa khoá của chính màn duyệt: ai có token thì sửa được tin kế hoạch bot đã gửi, hay gửi một tin trông giống hệt kèm nút `a:<plan_ref>` thật, và Linh bấm vào đó là duyệt kế hoạch thật. Vì vậy token phải được giữ kỹ như chính việc duyệt | Token nằm trong `gateway/telegram.json` (quyền 600, chỉ nhận tệp thường của đúng người dùng, không theo liên kết) dưới `STATE/gateway/`, nơi hộp CAO và hộp tunnel không gắn vào; tệp chờ duyệt và sổ run cũng ở đó. Lệnh ghi danh hỏi token bằng ô nhập ẩn và không in ra. Token nằm trong URL của mọi lời gọi Bot API, nên lỗi chỉ mang tên method cùng mã HTTP, `error_code` hay tên lớp lỗi; `run/approver.log` chỉ có tên method và tên lớp lỗi; sổ kiểm toán không có token. Tệp chờ duyệt mang nonce và mã kế hoạch của CAO; không dòng nào của `pending`, `approve` hay tin Telegram in ra hai thứ đó (nút chỉ mang `plan_ref`) | Đã có test (`test_enroll_saves_0600_and_never_prints_token`, `test_api_error_message_has_no_token`, `test_notify_plan_error_returns_false_and_hides_token`); bị giữ ở phạm vi `box`. Với người làm chạy ngoài hộp thì điều này không còn đúng (dòng "Người làm vẫn với tới được") |
| **Câu hỏi của người làm là chữ do agent viết** (rủi ro 15 của spec). Nó đi qua ChatGPT tới Linh, có thể được viết để lái ChatGPT hoặc kéo Linh trả lời theo một hướng; ChatGPT cũng có thể tự soạn câu trả lời thay vì hỏi. **Câu trả lời của Linh thắng tiêu chí ở điểm nó nói khác**, nên một câu trả lời duyệt vội có thể nới tiêu chí của việc | Câu hỏi qua lớp che bí mật, cắt ở 1.000 ký tự, nằm trong khối `needs_input` có ghi rõ là chữ của agent kèm lời dặn "đưa nguyên văn, không tự trả lời"; tin duyệt trên Telegram, dựng từ tệp chờ duyệt, đặt câu hỏi **cạnh** câu trả lời ChatGPT chuyển, nên Linh đọc đúng câu trả lời sắp được dùng trước khi bấm Duyệt; câu trả lời tối đa 1.000 ký tự và nằm trong input của run, nên đổi câu trả lời là một kế hoạch mới phải duyệt lại; `answer` mà thiếu `continue_run` bị từ chối | Giảm nhẹ, không bịt kín: người duyệt vẫn là điểm quyết định |
| **Không có báo tin khi run dừng để hỏi** (rủi ro 16). Run nằm đó cho tới khi Linh quay lại ChatGPT; `list_workspaces` chỉ giúp tìm lại câu hỏi. Người làm hỏi quá nhiều thì việc chậm, hỏi quá ít thì nó tự quyết thay Linh | Không có (chủ ý, chưa làm). Hành vi phụ thuộc lời giao việc `ASK_RULE` trong kịch bản | **Mở**; hành vi hỏi–không hỏi chưa đo với Claude thật (M15) |
| Chạy nối tiếp sai chỗ: nối vào câu hỏi cũ, vào run lạ, hoặc đổi mục tiêu giữa chừng | `continue_run` phải là run do chính cầu nối này nộp trên đúng workspace, đã dừng để hỏi, là câu hỏi đang mở của chuỗi và chưa có run ngoài chuỗi nộp sau nó; kèm mục tiêu, tiêu chí hay lựa chọn thì từ chối; lựa chọn lấy lại từ sổ run rồi kiểm với `gateway.json` hiện tại như mọi run; sổ run hỏng thì từ chối, không ném lỗi khác | Đã có test |
| Input vượt cỡ làm CAO từ chối (hoặc lộ thành lỗi của CAO) | Gateway tự tính cỡ input theo cách CAO đếm (trần 32.768 byte) cho mọi run, và từ chối trước khi nộp, nói phải bớt bao nhiêu | Đã có test |
| Run dài quá trần của CAO bị giết giữa chừng | Trần 8.400 giây cho thời lượng dài nhất; vượt thì từ chối kèm số vòng lớn nhất còn vừa, không tự hạ; gateway không khởi động nếu mặc định của một workspace đã vượt | Đã có test |

Sau khi gateway khởi động lại, kết nối của ChatGPT tới nó phải được làm mới để thấy đủ công cụ; trong lúc chưa làm,
ChatGPT có thể vẫn gọi theo danh sách công cụ cũ (xem `docs/tunnel-setup.md`).

## Chưa đo

- Các nhánh dừng `escalated:*` của kịch bản bản 09/12 với agent thật. Run thật duy nhất của nó (`wf-20261209-052209-4e60`,
  09/12, do ChatGPT khởi động sau khi Linh duyệt bằng `gateway approve`) duyệt ngay vòng 1; các nhánh kia mới
  có kiểm thử.
- Run chạy tiếp khi đóng trình duyệt ChatGPT giữa chừng (A5).
- Chặng 1 với Telegram thật (M10 mới của spec, sửa 11/12): tin của một kế hoạch có tiêu chí khoảng 3.000 ký tự, và
  của một input gần 32.768 byte, có hiện đủ và đúng thứ tự trên điện thoại không; nút bấm tới approver mất bao
  lâu. Trên ChatGPT thật: người làm hỏi đúng lúc, nối tiếp một câu hỏi dài có dấu
  (`docs/evidence/2026-12-10-stage1-acceptance.md`).
- ChatGPT có hỏi người dùng trước khi gọi công cụ ghi không; hành vi khi công cụ trả lời gần hạn 120 giây.
- Chặng 2 (`host`) trên máy thật: cài cổng, một phiên Claude thật qua cổng dưới `NoNewPrivileges`, các dòng H của
  chặng 2 trong `docs/acceptance-criteria.md` (kể cả H6: người soát và người làm `poc1` không nối được cổng trong hộp
  thật). Tới nay chặng 2 chỉ có kiểm thử và các phép đo trước khi viết mã (`docs/evidence/2026-12-14-stage2-measurements.md`).

## Điều kiện trước khi cho chạy trên repo thật

Hai chế độ có hai bộ điều kiện khác nhau (Quyết định R31). Bản trước của mục này chỉ có một danh sách, đòi repo thật
vào hộp "không có remote ghi được": điều đó đúng cho `box` và sai cho `host`, nơi người làm chạy trên repo thật của
Linh, với remote và thông tin đăng nhập của Linh.

### Workspace `box`

- [x] T7, T8 đo lại với Claude thật trong hộp (08/12/2026; đo lại sau khi đóng ba đường vòng, 09/12/2026).
- [x] Một run PoC hoàn chỉnh, gồm cả một lần huỷ giữa chừng (`poc1-semver`, `poc1-cancel`, 08/12/2026).
- [x] Chặn agent gọi API của CAO (09/12/2026, T20).
- [x] Gateway có danh sách workspace và bộ che bí mật (Phase 2, 08/12/2026) trước khi nối ChatGPT.
- [x] Một run PoC trọn vẹn với kịch bản bản 09/12 (`wf-20261209-052209-4e60`, 09/12/2026, do ChatGPT khởi động).
- [ ] Repo thật vào hộp dưới dạng bản sao hoặc worktree **không có remote ghi được** và không có `.codex/`,
      `.agents/` riêng; kết quả lấy ra bằng `git fetch` từ bên ngoài, người xem rồi mới đẩy.

### Workspace `host`

Không có điều kiện nào làm `host` thành cách ly. Các điều kiện dưới đây chỉ là: Linh biết mình chấp nhận gì, và các
lớp có thật đã được thử trên máy thật.

- [x] Linh chấp nhận phạm vi quyền ở mục "Chế độ `host`: KHÔNG cách ly" đầu tệp này, ở mức `branch` (14/12/2026,
      `docs/evidence/2026-12-14-stage2-measurements.md`, Bước 5). Linh đồng ý trước khi mục này được viết, nên đọc lại
      mục này một lần.
- [ ] Cổng đã cài (`python3 deploy/hostexec_units.py install`) và các dòng H của chặng 2 trong
      `docs/acceptance-criteria.md` đạt trên máy thật, kể cả H6 (người soát không nối được cổng).
- [ ] Workspace `host` có đúng một repo, `max_deliver: "branch"`, và `write: false` cho tới khi Linh tự bật; agent
      không bao giờ đặt `write: true`.
- [ ] Thư mục `gateway/runs/` không có tệp `*.json` nào ngoài dòng sổ hợp lệ, và cấu hình git của repo không có khoá
      bị từ chối (mục "Những gì có thật"), nếu không mọi run `host` bị từ chối.
- [ ] Sau mỗi lần Claude Code trên máy tự cập nhật, trước run `host` kế tiếp (rủi ro 9 của spec): chạy tay một run
      `host` có việc buộc người làm hỏi lại (một đoạn `NEEDS_INPUT:`), và thấy run dừng với `escalated:needs_input`.
      Bản thử của chặng 1 (`docs/evidence/2026-12-10-stage1-probe.py`) chưa dùng được cho việc này: nó ghi tệp chờ
      duyệt theo khuôn cũ, đầu vào thiếu `mode`/`deliver`/`nonce`, và nó thử Claude ghim trong hộp, không phải Claude
      trên máy; phải sửa nó cho `host` trước.
- [ ] Kết quả của người làm được người xem trước khi đẩy: ở chặng 2 cầu nối không tự push; Linh đọc diff trên nhánh
      `agent/<mã run>` của repo thật rồi mới tự đẩy hay gộp.
