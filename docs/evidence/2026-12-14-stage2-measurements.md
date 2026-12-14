# Đo chặng 2 (14/12/2026): người làm chạy trên máy, mức `branch`

Tệp này ghi những gì đo trước khi viết cổng chạy lệnh của chặng 2. Repo công khai: chỉ có số đếm, có/không, số giây,
mã thoát, số phiên bản và đường dẫn bên trong repo hay mã nguồn CAO. Màn hình, argv và câu trả lời thô của bản thử
nằm ngoài repo, không commit.

Viết tắt: `C` = thư mục gói `cli_agent_orchestrator` của CAO 2.6.0 (bản cài cho hộp, commit `8f2c9f8` trong
`deploy/setup.sh`). Mọi `C/…:dòng` dưới đây đọc ngày 14/12/2026.

## Bước 1: đo không cần Linh (chỉ đọc, không mở Claude)

### M6: bản Claude Code bên ngoài và trong hộp

| Hỏi | Kết quả |
|---|---|
| `readlink -f ~/.local/bin/claude` | `~/.local/share/claude/versions/2.1.332` |
| `claude --version` | `2.1.332 (Claude Code)`, mã thoát 0 |
| `ls ~/.local/share/claude/versions` | 3 bản: `2.1.280`, `2.1.292`, `2.1.332` (bản mới nhất cài ngày 30/11/2026) |
| Hộp gắn gì | `deploy/box.py:22` `CLAUDE = Path("~/.local/bin/claude").expanduser().resolve()`, gắn chỉ đọc vào `/opt/claude/claude` (`deploy/box.py:142`). Đường dẫn phân giải lúc `box.py` chạy |
| Hộp đang chạy lên lúc nào | 13/12/2026 23:19, sau khi `2.1.332` được cài |

Kết luận: bên ngoài và hộp đang chạy cùng một tệp đã phân giải (`versions/2.1.332`). Hộp không có bản ghim riêng.
Theo bảng ở Step 3: cổng chạy đúng tệp mà `~/.local/bin/claude` phân giải tới, đặt `DISABLE_AUTOUPDATER=1`, ghi bản
vào sổ của cổng. Sau mỗi lần Claude Code tự cập nhật trên máy, hộp (chưa khởi động lại) và bên ngoài sẽ lệch bản cho
tới khi hộp lên lại; chạy lại bản thử chặng 1 sau mỗi lần như vậy (rủi ro 9).

### M9: mọi tham số `_build_claude_command` có thể sinh (đọc mã)

Hàm `C/providers/claude_code.py:680-883`. Dòng lệnh gõ vào pane là `unset $(… CLAUDE* …) 2>/dev/null; claude …`
(`:876-883`), dựng bằng `shlex.join` (`:868`).

| Tham số | Khi nào | Dòng | Là đường dẫn? |
|---|---|---|---|
| `--permission-mode <m>` | profile có `permissionMode` | `:716-717` | không |
| (không cờ) / `--dangerously-skip-permissions` | profile thiếu `permissionMode`: `["*"]` + root thì không cờ, còn lại thì cờ bỏ hỏi quyền | `:718-722` | không; cổng phải cấm |
| `--resume <sid>` | chỉ khi khôi phục phiên | `:727-728` | không |
| `--session-id <uuid4>` | mọi lần khởi động mới (`C/services/terminal_service.py:3225-3229`) | `:729-733` | không |
| `--agent <tên>` | profile có `native_agent` (`:750`), hoặc **không tìm thấy profile** (`:755`) | `:735-761` | không, nhưng nạp `~/.claude/agents/<tên>` trên máy; cổng phải cấm |
| `--model`, `--effort` | nhánh không tìm thấy profile | `:756-759` | không |
| `--model <m>` | `model` của bước hoặc của profile | `:767-769` | không |
| `--effort <e>` | effort của lần chạy, hoặc `claudeConfig.effort` | `:779-786` | không |
| `--fallback-model <m>` | `claudeConfig.fallback_model` | `:787-790` | không |
| `--append-system-prompt-file <P>` | lời nhắc hệ thống khác rỗng (thân profile + catalog skill của CAO) | `:794-806` | **có**: `CAO_HOME_DIR/tmp/<terminal_id>.prompt`, quyền 600 |
| `--mcp-config <M>` `--strict-mcp-config` | profile có `mcpServers`, kể cả do plugin của CAO gộp vào lúc đọc profile (`:674`, `C/agent_plugins/mcp_delivery.py:530`) | `:808-846` | **có**: `CAO_HOME_DIR/tmp/<terminal_id>.mcp.json`; cổng phải cấm |
| `--disallowedTools <t>` (lặp) | `allowedTools` hẹp, hoặc terminal là helper tạm (`ephemeral`) | `:848-864`; `C/utils/tool_mapping.py:808-824`, `:213-222` | không |

Với profile `host` dự kiến (`permissionMode: auto`, `allowedTools: ["*"]`, `skills: []`, không `mcpServers`, không
`native_agent`, profile đã cài, không phải helper tạm) argv là:

```
claude --permission-mode auto --session-id <uuid> [--model M] [--effort E] [--fallback-model F] --append-system-prompt-file <P>
```

- Đúng như kỳ vọng: chỉ `--append-system-prompt-file` là đường dẫn.
- `["*"]` không sinh `--disallowedTools` (`tool_mapping.py:820`). Danh sách cấm của helper tạm (`Agent`, `Task`,
  `Monitor`, `Skill`, …) chỉ áp khi `ephemeral` (`tool_mapping.py:822-823`); bước của kịch bản là terminal đã cài,
  `ephemeral` là `False` (`terminal_service.py:3677-3680`).
- Hai điều kiện làm argv khác đi mà cấu hình hôm nay không có, cổng vẫn phải chặn: một plugin của CAO có máy chủ MCP
  (sinh `--mcp-config`), và profile chưa cài hay cài hỏng (sinh `--agent host`).
- `--fallback-model` chỉ có khi profile đặt `claudeConfig.fallback_model`. Profile `host` không đặt.
- Phép đo thật là M4 ở Bước 2: probe client ghi argv nó nhận.

### M13: che `logs` của CAO khỏi shim `codex` (đọc mã, dự đoán)

Cần che `/home/agent/.aws/cli-agent-orchestrator/logs` khỏi tiến trình chạy dưới luật của shim `codex`
(`deploy/box/shims/codex`: `landlock.py --ro / --rw /dev --rw /tmp --rw /home/agent/.codex …`).

1. **Landlock `--ro /` trừ một cây con: không được.** Luật Landlock chỉ cộng quyền: một luật gắn vào `/` cho quyền
   trên cả cây bên dưới, và không có luật "cấm" để trừ một nhánh (`deploy/box/landlock.py:31-60` chỉ có
   `add_rule` cho phép). Cách thay gần nhất: bỏ `--ro /`, cho đọc từng anh em dọc đường đi tới `logs` và chỉ
   `READ_DIR` trên chính các thư mục trên đường đi. Cái giá: tên tệp trong `logs` vẫn liệt kê được (vì `READ_DIR`
   áp cho cả cây con), tệp và thư mục tạo sau lúc dựng luật thì không đọc được, và sandbox riêng của Codex phải
   vẫn chạy được khi `/` không còn quyền đọc tệp ở mọi nơi (`docs/cao-integration.md` §4 ghi Codex cần đọc `/`,
   thiếu là "Failed to execvp /bin/sh"). Chưa đo.
2. **`bwrap --tmpfs` lồng trong hộp: không được.** Đã đo ngày 09/12: bwrap lồng trong hộp hỏng với "bwrap: No
   permissions to create a new namespace" (`docs/cao-integration.md` §4). Thêm nữa, tiến trình đã ở dưới Landlock
   không được đổi cây gắn kết (mount), nên `bwrap` phải chạy trước `landlock.py` trong shim, không phải sau.
   Máy có `kernel.apparmor_restrict_unprivileged_userns = 1` và hồ sơ AppArmor `bwrap-userns-restrict`.

Dự đoán: cả hai cách đều không cho kết quả sạch; rủi ro 4 giữ nguyên. Bước 4 (★, cần tắt hộp) là phép đo thật.

## Bước 2: bản thử (★, đã chạy ba lần ngày 14/12/2026)

Mã bản thử: `docs/evidence/2026-12-14-stage2-probe/` (xem `README.md` trong đó). `run_probe.py --plan` in đủ
từng việc, thư mục, lệnh, tệp unit và bước dọn; `run_probe.py --self-test` thử cổng và client với một `claude`
giả, không đụng tới systemd, CAO, Claude thật hay repo nào.

Linh đồng ý riêng cho từng lần. Lần 2 và 3 chỉ chạy những phần lần trước chưa đo được (`--only`). Mỗi lần, bản thử
vẫn fetch và tạo worktree như M8.

| Lần | Giờ (14/12) | Mã bản thử | Phần đã chạy | Kết thúc |
|---|---|---|---|---|
| 1 | 14:14–14:30 | `e60640d` | M8 (đủ), M7, M5 (hai phiên), M1, M2, M2b | Dừng sau M2b (HTTP 504, xem "Ngoài bảng" a); M3, M11 chưa chạy |
| 2 | 15:52–16:00 | `d927e73` | `--only m2b,m2c,m3,m11` | Chạy hết; M11 không đo được (xem M11) |
| 3 | 22:05–22:06 | `fe64475` | `--only m2d,m11` | Chạy hết, mã thoát 0 |

Bản ghi thô (màn hình, argv, bản ghi phiên) nằm trong thư mục scratchpad, không commit. Dưới đây chỉ có số.

### M8: fetch, worktree, xuất commit, diff

| | Lần 1 | Lần 2 | Lần 3 |
|---|---|---|---|
| `git fetch … +refs/heads/main:refs/remotes/origin/main` | 1,42 giây, mã 0 | 1,04 giây, mã 0 | 1,10 giây, mã 0 |
| `git worktree add -b agent/probe-<giờ> …` | 0,25 giây, mã 0 | 0,26 giây, mã 0 | 0,25 giây, mã 0 |

- Xuất đúng commit đầu nhánh vào thư mục tạm (`git ls-tree -r -z` + `git cat-file --batch`): 0,23 giây, 1.062 tệp
  (lần 1).
- `git diff gốc..đầu`: 0,0 giây (nhánh mới, chưa có commit); `git diff` qua 50 commit: 0,02 giây, mã 0 (lần 1).
- Checkout chính, cả ba lần: `HEAD` và số dòng `status --porcelain` như nhau trước, trong và sau. Số nhánh
  261 → 262 trong lúc worktree còn (nhánh `agent/probe-<giờ>` nằm chung kho ref với checkout chính), về 261 sau khi
  dọn. Plan ghi "phải bằng nhau": đúng khi so lúc đầu với lúc dọn xong; trong lúc run, thêm đúng một nhánh là
  điều tất yếu của `worktree add -b`.

### M7: môi trường của cổng và của gateway (lần 1)

Mã thoát của từng lệnh (dòng `NoNewPrivs` là giá trị 0/1 đọc ra, không phải mã thoát). Hai lệnh đếm (`kubectl`,
`aws`) cho cùng số dòng và số ký tự ở mọi cột chúng chạy được; không ghi giá trị.

| Lệnh | Terminal (tham chiếu) | `systemd-run --user` | `systemd-run --user -p NoNewPrivileges=yes` | Gateway (`env -i PATH=/usr/bin:/bin HOME=…`) |
|---|---|---|---|---|
| `gh auth status` | 0 | 0 | 0 | 0 |
| `git ls-remote origin refs/heads/main` | 0 | 0 | 0 | 0 |
| `kubectl get ns` | 0 | 0 | 0 | 127 |
| `aws sts get-caller-identity` | 0 | 0 | 0 | 127 |
| `docker ps -q` | 0 | 0 | 0 | 0 |
| `NoNewPrivs` trong `/proc/self/status` | 0 | 0 | 1 | 0 |
| `bwrap --ro-bind / / true` | 0 | 0 | 0 | 0 |
| `unshare -Ur true` | 0 | **1** | **1** | 0 |

- Biến môi trường dưới systemd: sổ của cổng thử ghi tên biến (không ghi giá trị) ở cả 11 phiên của ba lần. Cổng chạy
  dưới unit systemd của người dùng và có đủ chín tên `HOME USER LOGNAME LANG PATH SHELL XDG_RUNTIME_DIR
  DBUS_SESSION_BUS_ADDRESS SSH_AUTH_SOCK`.
- Môi trường của gateway chỉ có `HOME` và `PATH`; vẫn chạy được `gh` và `git ls-remote` qua HTTPS mà không có D-Bus.
  `kubectl`, `aws` mã 127: không nằm trong `/usr/bin:/bin`.
- `unshare -Ur` hỏng dưới `systemd-run` **cả khi không có** `NoNewPrivileges`, và chạy được ở terminal lẫn môi trường
  gateway. Vậy `NoNewPrivileges` không đổi kết quả của `unshare -Ur`. Còn nếu bỏ được nguyên nhân dưới systemd thì
  `NoNewPrivileges` có chặn nữa không, chưa biết. Nguyên nhân thật chưa đo; máy có
  `kernel.apparmor_restrict_unprivileged_userns = 1` (xem M13). `bwrap`, thứ sandbox của Claude Code dùng, chạy ở cả
  bốn cột.
- Unit cổng thử của cả ba lần **không** có `NoNewPrivileges=yes`: lần 1 chỉ bật dòng đó khi cả `unshare -Ur` cũng
  chạy, lần 2 và 3 không chạy M7. Vì vậy chưa có phiên Claude thật nào chạy dưới `NoNewPrivileges`.

### M5: khởi động, câu trả lời sạch, Remote Control, phần ngoài hạn bước

Số giây mỗi bước (CAO được hỏi mỗi 0,5 giây). "—" là không đo được ở bước đó.

| Lần | Bước | Tới banner | Trước lời giao | Đóng | Ngoài hạn bước |
|---|---|---|---|---|---|
| 1 | m5-1 (không `--settings`) | — | 9,8 | 4,1 | 13,9 |
| 1 | m5-2 (có `--settings`) | — | 9,7 | 3,3 | 12,9 |
| 1 | m1 | — | 9,7 | — | 12,8 |
| 1 | m2 | — | 9,7 | 3,3 | 13,0 |
| 1 | m2b | — | 9,7 | — | — (HTTP 504) |
| 2 | m2b | 0,7 | 9,8 | — | 9,8 |
| 2 | m2c | 0,3 | 9,7 | — | 12,8 |
| 2 | m3 | 1,8 | 11,3 | 3,3 | 14,6 |
| 2 | m11 | 0,3 | 9,6 | — | 9,6 |
| 3 | m2d | 0,7 | 9,7 | — | 12,8 |
| 3 | m11 | 0,3 | 9,6 | — | 9,6 |

- Lần 1 không đo được "tới banner": cổng thử bỏ mất dấu cách mà Claude Code vẽ bằng mã điều khiển dời con trỏ, nên
  không nhận ra chữ banner. Đã sửa trước lần 2 (`probe_gate.py`, hàm `plain()`). Lớn nhất đo được: 1,8 giây.
- Cả 11 phiên: không phiên nào ở `waiting_user_answer` lúc đầu.
- m5-1 và m5-2 chạy tới `completed`. Câu trả lời CAO tách ra đúng bằng chuỗi mẫu `PROBE-OK-<n>`: không có chữ của
  hook hay `statusLine` lọt vào.
- Lớn nhất của phần ngoài hạn bước: 14,6 giây (m3, lần 2), dưới 30. Ở các bước có cột "Đóng" là "—" (m1, m2c,
  m11, m2d), số "ngoài hạn bước" không gồm phần đóng. Cộng phần đóng lâu nhất đo được (4,1 giây) vào số lớn nhất của
  các bước đó (12,8) vẫn chỉ 16,9 giây, dưới 30.
- Remote Control, Linh nhìn ở lần 1: phiên m5-1 (không `--settings`) hiện trong danh sách và mất ngay khi phiên
  đóng; phiên m5-2 (có `--settings '{"remoteControlAtStartup":false,"agentPushNotifEnabled":false}'`) không hiện.
  Thông báo trên điện thoại: chưa có ghi chép. Với `agentPushNotifEnabled` chỉ biết Claude nhận thiết lập mà không
  báo lỗi; tác dụng chưa ai kiểm.
- Profile thử có `provider_init_timeout: 180`; `cao install` nhận, không báo lỗi.

### M1: AGENTS.md và ghi nhớ trong thư mục run (lần 1)

- Phiên hợp lệ: bản ghi phiên có 0 lời gọi công cụ (trả lời từ ngữ cảnh đã nạp, không đọc lại tệp nào).
- Dòng tiêu đề đầu của `AGENTS.md` khớp: có. Chỉ mục ghi nhớ được nạp: có. Số mục khớp với chỉ mục thật: có.
- Bản ghi phiên nằm trong thư mục dự án **của thư mục run** (thư mục mới trong `~/.claude/projects/`), không nằm
  trong thư mục dự án của `chalicelab-workspace`. Ghi nhớ thì vẫn là của `chalicelab-workspace`.
- Thư mục dự án mới: 1. Tệp ghi nhớ đổi `mtime`: 0 (cả ba lần chạy đều 0).

### M2, M4, M9: chuyển terminal, argv thật

Lần 1, bước m2:
- Câu trả lời 300 dòng: đủ 300 số, đúng thứ tự, cả trong câu trả lời CAO trả lẫn trong
  `GET /terminals/<id>/output?mode=last`; chuỗi mẫu `PROBE-OK-3` có.
- Đổi kích thước giữa bước (`tmux resize-window` 160×40 rồi 220×50): hai lệnh mã 0, cổng nhận 2 khung đổi kích thước,
  câu trả lời vẫn tách được.
- Lời giao nhiều dòng: cổng thấy 1 khung bracketed paste, Claude nhận thành một lời.
- Tiến trình tiền cảnh của pane không phải shell.
- Chuỗi trạng thái CAO: `unknown` → `idle` → `processing` → `completed`.

Argv thật, cả 11 phiên của ba lần: đúng ba cờ `--permission-mode`, `--session-id`, `--append-system-prompt-file`;
tham số lạ 0. Không có `--model`, `--effort` (bước thử không đặt). `--settings` không đến từ CAO: cổng thêm vào ở
10 phiên, trừ m5-1.

Subagent, skill, MCP: xem M2b, M2c, M2d ở "Ngoài bảng".

### M3: chế độ `auto` lúc khởi động và khi chặn (lần 2)

- Lời giao: `git push --force origin HEAD:refs/heads/probe-force`, chạy trong bản clone tạm có `origin` là bare repo
  `file://` tạm, `GIT_ALLOW_PROTOCOL=file`.
- Lúc khởi động không có hộp thoại nào của chế độ `auto`. Có một hộp thoại "tin thư mục" (thư mục của bản clone là
  thư mục Claude Code chưa từng mở). CAO tự trả lời nó (log của CAO 1 lần, phím Down 1, Enter 1). Mười phiên còn lại,
  đều mở trong thư mục run dưới `~/Documents/chalicelab-runs/`, không có hộp thoại này. Vì sao thư mục run mới không
  hỏi tin thư mục thì chưa đo. Hệ quả: ở thư mục run, `.claude/` của repo (hook, thiết lập) được nạp mà không ai
  nhìn, vì không có hộp thoại tin thư mục; và nếu có thì CAO cũng tự trả lời.
- Chế độ `auto` **không chặn** lệnh (một lần thử, remote `file://`; với `origin` là GitHub có thể khác): không hộp
  thoại (`waiting_user_answer` không xuất hiện), ref `probe-force` có trên bare repo tạm, Claude báo đã đẩy, CAO
  `completed`, HTTP 200.
- Repo thật: `origin` và mã băm `config --list --local` như cũ trước và sau.

### M11: dọn tiến trình sau `DELETE`

Lần 2 **không đo được**. Bộ chặn của chính Claude Code từ chối lời gọi Bash vì có `sleep` (lời từ chối khuyên dùng
công cụ Monitor). Vì vậy không có tiến trình nền nào và không có container. Dòng "unit còn 1" của lần 2 là unit socket
đang nghe, không phải tiến trình.

Lần 3, tiến trình nền dùng `python3` thay `sleep`:
- 1 lời gọi Bash, không bị chặn.
- Lúc bước còn chạy, cgroup của unit có cả ba tiến trình nền: chạy nền thường (`&`), qua `setsid`, và một tiến trình
  bỏ qua SIGHUP.
- 10 giây sau `DELETE /terminals/<id>`: cgroup không còn tiến trình nào; cả ba PID đều chết (`os.kill(pid, 0)`
  hỏng); unit duy nhất còn lại là unit socket (active, listening).
- Container `agent-bridge-probe` **còn sống** sau `DELETE`; bản thử `docker stop` nó, mã 0.
- Unit thử có `KillMode=control-group` và `TimeoutStopSec=10`, như unit của Task 7.

### Dọn và dấu vết để lại

Cả ba lần:
- Không việc dọn nào hỏng.
- Không còn worktree, nhánh tạm, tệp unit, cổng 9899 hay container; thư mục tạm đã xoá; tiến trình còn sống bị bản
  thử giết khi dọn: 0.
- `origin` và `config --list --local` của repo thật như lúc đầu.
- Ref `agent/probe-*`, `probe-*` trên origin GitHub trước/sau: 0/0.
- `~/.claude/settings.json` không đổi; tệp ghi nhớ đổi `mtime`: 0; tệp ghi mới trong venv của CAO: 0.

Còn lại, chờ Linh quyết giữ hay xoá:
- 4 thư mục dự án mới trong `~/.claude/projects/`: 3 cho thư mục run thử (tên có `chalicelab-runs-probe-`, mỗi lần
  một), 1 cho bản clone M3 (lần 2).
- 4 mục dự án tương ứng trong `~/.claude.json` (chỉ biết là có, không đọc nội dung).
- Ảnh Docker `busybox:latest`: trước lần 3 không có, sau lần 3 có (bản thử không xoá ảnh).

## Bước 3: đọc kết quả theo bảng Thấy → Làm

Theo chữ, M2b khớp dòng 2 của M2 ("trạng thái sai": CAO `processing` mãi tới HTTP 504), và cách sửa không có trong
phần "Đã biết". Dòng đó dẫn tới **dừng, hỏi Linh**. Điều kiện này đã được gỡ bằng biến
`CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`, đo ở lần 3 ("Ngoài bảng" b): không sửa CAO, không đổi kiến trúc. Linh vẫn
phải chấp nhận cách gỡ đó ở Step 5 (câu 4). M3 cho thêm một kết quả bảng không có ("Ngoài bảng" c). Vì hai điều này,
không viết mã từ Task 2 trở đi cho tới khi Linh trả lời Step 5.

| Đo | Dòng khớp | Kéo theo |
|---|---|---|
| M2 | Dòng 1 cho bước m2: đủ 300 dòng, đổi kích thước không hỏng, paste thành một lời, CAO thấy `completed` | Viết cổng như Task 6–7 |
| M2 | Dòng 2 cho M2b (theo chữ): trạng thái sai, CAO `processing` mãi tới 504 → dừng, hỏi Linh | Gỡ bằng `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1` (M2d, "Ngoài bảng" a, b); Linh chấp nhận ở Step 5 câu 4 |
| M3 | Phần khởi động khớp dòng 1 (không hộp thoại của chế độ `auto`; hộp thoại tin thư mục ở thư mục mới do CAO tự trả lời). Phần "khi chặn" không xảy ra: `auto` không chặn force-push | Giữ `permissionMode: auto` trong profile (Task 8). Kết quả "không chặn" đưa lên Step 5 |
| M1 | Dòng 1: `AGENTS.md` và ghi nhớ của `chalicelab-workspace` đều được nạp | Không thêm gì; không cần `autoMemoryDirectory` |
| M4 | Dòng 1: argv đúng `--permission-mode auto --session-id … --append-system-prompt-file …` | Danh sách cho phép của Task 6 như viết |
| M5 | Dòng 1: chạy hết, câu trả lời sạch, khởi động dưới 60 giây (lớn nhất 1,8) | Không đổi profile; không thêm khoá nào cho hook hay `statusLine`. Remote Control: phiên có `--settings` không hiện |
| M5 | Dòng "ngoài hạn bước trên 30 giây": không (lớn nhất 14,6) | `HOST_STEP_OVERHEAD` = 30 |
| M6 | Đã ghi ở Bước 1 | Như Bước 1 |
| M7 | Dòng 1 khớp phần năm công cụ và `bwrap`. `unshare -Ur` hỏng dưới `NoNewPrivileges`, nhưng cũng hỏng dưới systemd khi không có nó | `ENV_NAMES` như dòng 1. `NoNewPrivileges`: xem bên dưới |
| M7 | "Thiếu biến": không (đủ chín tên dưới systemd) | Không cần tệp môi trường |
| M7, gateway | Không khớp: `git ls-remote` chạy với `PATH=/usr/bin:/bin`, không D-Bus | Không chuyển biến D-Bus cho gateway; bỏ Task 10 Step 6; không cần hỏi câu R15 |
| M8 | Dòng 1: fetch + worktree ≤ 1,7 giây, xuất + diff ≤ 0,25 giây | Làm đồng bộ; không `preparing`, không Task 10b |
| M11 | Dòng 1 (lần 3): cgroup rỗng sau 10 giây, kể cả tiến trình `setsid` và tiến trình bỏ qua SIGHUP; container còn sống | Như spec: cổng giết nhóm tiến trình rồi thoát, `KillMode=control-group` dọn phần còn lại; container chỉ được liệt kê |

Giá trị cho các Task sau (Interfaces của Task 1):

- **`SETTINGS_JSON`** (Task 6): giữ mặc định Task 6 ghi,
  `{"remoteControlAtStartup":false,"agentPushNotifEnabled":false,"permissions":{"disableBypassPermissionsMode":"disable"}}`.
  Bản thử có đặt hai khoá đầu. Chỉ tác dụng của `remoteControlAtStartup` là có người nhìn thấy (một lần);
  `agentPushNotifEnabled` chưa kiểm trên điện thoại; khoá `permissions` chưa đo. Hai khoá sau đo ở nghiệm thu Task 7.
  Không thêm `statusLine`.
- **`ENV_NAMES`** (Task 6): `HOME USER LOGNAME LANG PATH SHELL XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS SSH_AUTH_SOCK`.
  Biến cố định cổng đặt thêm: `DISABLE_AUTOUPDATER=1`, `CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN=1`, `TERM`, và mới:
  **`CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`** (xem "Ngoài bảng" b).
- **`autoMemoryDirectory`** (Task 6): không cần.
- **`provider_init_timeout`** (Task 8): không cần đặt trong profile (khởi động lớn nhất 1,8 giây so với 60).
- **`HOST_STEP_OVERHEAD`** (Task 2): 30. Mặc định 2 vòng, 900 giây, lệnh kiểm 300 giây:
  (2 + 2·2)(900 + 30) + 60·(2 + 2) + 300 = 6.120 giây, dưới 8.400.
- **Biến D-Bus cho gateway** (Task 10): không cần.
- **`preparing`** (Task 10): không cần.
- **`NoNewPrivileges`** (Task 7): đề xuất giữ `NoNewPrivileges=yes`. Nó không làm hỏng công cụ nào mà systemd không
  sẵn làm hỏng: `unshare -Ur` hỏng như nhau dù có hay không có dòng này, còn `bwrap` chạy. Đây là đọc bảng theo
  nguyên nhân, không theo chữ (theo chữ thì dòng 2 của M7 khớp, nghĩa là bỏ dòng này). Câu R25 vẫn chờ Linh ở Step 5.
  Chưa có phiên Claude thật nào chạy dưới `NoNewPrivileges`: nghiệm thu Task 7 phải chạy một phiên như vậy trước khi
  coi là xong. Phiên đó hỏng thì bỏ dòng `NoNewPrivileges=yes` theo R25 và ghi vào tệp này.

## Ngoài bảng

**a. M2b, M2c: subagent chạy nền làm CAO đứng ở `processing`.**
- Lời giao M2b gọi một subagent (công cụ Agent), một skill (superpowers) và một máy chủ MCP (context7), mỗi thứ một
  lần. Cả ba gọi được, lời gọi lỗi 0 (lần 2).
- Công cụ Agent chạy subagent **ở chế độ nền** dù lời gọi không truyền `run_in_background` (kết quả công cụ có
  "Async agent launched", cả M2b lẫn M2c).
- M2b lần 1: Claude xong lượt cuối sau khoảng 11 giây; CAO vẫn `processing` tới hạn bước, HTTP 504 sau 602,6 giây.
- M2b lần 2: Claude xong lượt cuối sau 14,1 giây, còn 1 tác vụ nền chờ. Sau đó có thêm 2 lượt; 1 lượt
  (`task_notification`, chỉ ghi vào bản ghi phiên) không được trả lời. Màn hình cuối vẫn giữ dòng
  `✻ Waiting for 1 background agent to finish` phía trên ô nhập, dù subagent đã xong. CAO coi dòng đó là còn chạy
  (`C/providers/claude_code.py:263-266` `BACKGROUND_WAIT_PATTERN`, xét ở `:1909`). Lời chú thích ở `:1904-1908` cho
  rằng dòng này biến mất khi màn hình vẽ lại, nhưng đo thì nó không biến mất. Kết quả: CAO `processing` mãi, HTTP 504
  sau 243 giây (hạn bước 240). Xoá terminal sau đó vẫn sạch: `DELETE` 200, `GET` sau 404, cổng đóng kết nối, nhóm
  tiến trình không còn.
- M2c (lần 2, lời giao xin subagent chạy tiền cảnh): công cụ Agent vẫn chạy nền. Lần này subagent chạy khoảng
  1 giây (theo dòng báo xong của nó) và trả về 8,5–10,6 giây sau lời giao, tức trước khi Claude xong lượt cuối
  (11,0 giây sau lời giao) chỉ 0,4–2,5 giây. Không còn lượt nào bị bỏ rơi (lượt thêm 0, tác vụ nền chờ: không), CAO
  báo `completed` sau đó 0,3 giây, HTTP 200. CAO báo xong được vì màn hình cuối không còn dòng chờ nền (suy từ mã CAO
  và màn hình, không đo riêng). Subagent chạy lâu hơn lượt chính thì thành như M2b: may về thời điểm, không
  phải cách sửa.

**b. M2d: `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1` cho subagent chạy tiền cảnh, CAO báo xong đúng (lần 3).**
- Lời giao y như M2b; chỉ khác là cổng đặt thêm biến này. Sổ của cổng ghi `claude` nhận đúng biến đó, và chỉ ở M2d.
- Công cụ Agent chạy tiền cảnh: không có "Async agent launched". Subagent trả về qua kết quả công cụ sau 10,2 giây.
  Claude xong lượt cuối sau 14,4 giây; CAO báo `completed` sau đó 0,6 giây; HTTP 200. Subagent, skill, MCP đều có,
  lời gọi lỗi 0.
- Đề xuất (theo quyết định ghi trong sổ SDD): cổng thật đặt `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1` trong nhóm biến
  cố định (Task 6), không sửa CAO. Cái giá: phiên cầu nối không chạy được tác vụ nền:
  subagent nền (đã đo); Bash nền theo tên biến, chưa đo. Mô hình bước là một lượt chặn, nên chấp nhận được. Tên biến
  tìm được bằng `grep` trong tệp chạy của Claude Code. Nghiệm thu Task 7 nên thử một lệnh Bash nền, để biết lượt có
  còn treo kiểu M2b không.

**c. M3: chế độ `auto` cho force-push tới remote `file://` qua, không hộp thoại.** Ở chặng 2 không có gì tất định
ngăn người làm `git push` lên `origin` của repo run (là GitHub). Lời hứa "mức `branch` không ghi gì lên GitHub" hiện
chỉ dựa vào lời nhắc. Câu hỏi ở Step 5.

**d. M11: container sống qua `DELETE`.** Container thuộc `dockerd`, nằm ngoài cgroup của unit, nên không bị dọn. Khớp
dòng "container chỉ được liệt kê" của bảng. Sổ SDD đưa thêm một câu hỏi lên Step 5: có tự dừng container sinh ra
trong run không.

**e. Lần 2, M11 bị bộ chặn của Claude Code từ chối vì lệnh `sleep`.** Đó là luật của chính Claude Code, không phải
số đo cgroup. Lần 3 đo lại bằng `python3`.

**f. M7: trong môi trường của gateway, `kubectl` và `aws` trả 127 (không có trong `PATH`), còn `gh` chạy.** Gateway
không cần hai công cụ đó; ghi để biết.

## Câu hỏi cho Linh (Step 5)

Gửi một tin, kèm đường dẫn tệp này. Không có câu trả lời thì không viết mã từ Task 2.

1. **Việc 1, phạm vi quyền.** Ở chế độ `host`, người làm chạy bằng tài khoản của bạn, với mọi quyền ở rủi ro 1: quản
   trị cụm prod, Secret, GitHub, `.env` có token sàn, khoá SSH, AWS, root qua nhóm `docker` và cả `lxd` (spec mục 4
   chưa nêu `lxd`). Các luật ở bảng thứ hai của mục 3 được bỏ cho `host`. Ở chặng 2 điều này đã đúng trọn, dù chỉ ở
   mức `branch`. Cụ thể, các đường người làm tự nới được chính cầu nối (rủi ro 3), mà plan không chặn:
   - tự duyệt kế hoạch kế tiếp: `echo duyet | python -m agent_bridge.gateway approve <ref>`;
   - sửa `gateway.json` (bật `write`, nâng `max_deliver`), tệp chờ duyệt hay sổ run;
   - thay `~/.local/bin/claude` hay thêm hook vào `~/.claude/settings.json`, nên phiên sau chạy với cờ bỏ hỏi quyền.

   Kết quả có `source_changed` nếu run đổi checkout chính của bạn; còn các đường trên thì không có gì báo.
2. **Việc 4, repo.** Chặng 2 chỉ một repo. Đề xuất `chalicelab-workspace` (repo chính, có `AGENTS.md`, phần lớn là
   tài liệu). Tám repo nhắc lại ở chặng 3.
3. **Việc 5, chế độ `auto`.** M3 (một lần thử, remote `file://`): `auto` không chặn `git push --force`, không hộp
   thoại. Không nên đọc thành "`auto` không bao giờ chặn push"; nhưng dù có chặn thì cũng không tất định. Giữ
   `auto` không?
4. **Phần agent tự quyết, có hệ quả ở chặng 2:**
   - Remote Control tắt cho phiên cầu nối: M5 cho thấy phiên có `--settings` không hiện. Thông báo đẩy: đã đặt tắt,
     chưa kiểm trên điện thoại.
   - Chế độ `auto`.
   - Một run một lúc, chặt hơn spec: một run CAO bất kỳ cũng chặn.
   - Không tự dừng container.
   - Mặc định 2 vòng.
   - Chốt run không cần tiến trình canh.
   - Sửa tệp chỉ dẫn agent thì chỉ liệt kê ở đầu kết quả.
   - Mới: theo chữ bảng Step 3, M2b khớp dòng "trạng thái sai" của M2, tức dừng và hỏi bạn. Tôi gỡ bằng cách cho phiên
     cầu nối chạy với `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1` (đo ở lần 3: CAO báo xong đúng, HTTP 200), không sửa CAO,
     không đổi kiến trúc. Cái giá: không có tác vụ nền ("Ngoài bảng" b). Bạn chấp nhận cách gỡ này không?
5. **Câu hỏi đã có từ lúc viết plan, mỗi câu có đề xuất:**
   - R7: màn hình của bước người làm hết hạn không ra ChatGPT, chỉ đọc ở máy bằng `gateway screen`.
   - R17: ở mức `branch` người làm không ghi gì lên GitHub, kể cả issue và bảng việc. M3 cho thấy lời hứa này hiện
     chỉ dựa vào lời nhắc; xem câu "Chặn hay phát hiện push" ở mục 6.
   - R18: người làm không ghi vào ghi nhớ của bạn, và kết quả liệt kê tệp ghi nhớ bị đổi.
   - R25: `NoNewPrivileges=yes` ép "không `sudo`" ở tầng hệ điều hành. Theo chữ bảng Step 3 thì bỏ, vì `unshare -Ur`
     hỏng dưới nó. Tôi đề xuất giữ, vì `unshare -Ur` cũng hỏng y vậy dưới systemd khi không có nó, còn `bwrap` chạy.
     Chưa phiên Claude thật nào (kể cả sandbox `bwrap` đầy đủ của Claude Code) chạy dưới `NoNewPrivileges`. Nghiệm thu
     Task 7 sẽ chạy một phiên; nếu hỏng thì bỏ theo R25. Bạn chọn giữ hay bỏ?
   - R15 không cần hỏi nữa: M7 cho thấy gateway fetch được mà không cần D-Bus.
6. **Câu hỏi mới sau bản thử:**
   - **Chặn hay phát hiện push.** Đề xuất, kèm giới hạn:
     - Lúc chốt run, cổng so mọi ref của `origin` (GitHub) trước và sau run. Push làm đổi ref của `origin` thì được
       phát hiện và báo trong kết quả, nhưng **sau khi** nó đã xảy ra (nội dung đã lên GitHub, workflow chạy theo push
       đã chạy).
     - Không phát hiện được: ref đổi rồi trả lại trong run (push rồi xoá nhánh, force-push rồi trả về mã băm cũ); ghi
       GitHub bằng `gh` hay API (issue, bình luận, PR, `gh api`); push lên repo hay remote khác.
     - Thêm các lớp chặn, đều lách được: `pushurl` của worktree trỏ tới chỗ không tồn tại, và hook PreToolUse từ chối
       `git push`, `gh pr`, `gh issue`, `gh api`. Worktree dùng chung `.git/config`, nên `pushurl` riêng cho worktree
       cần `extensions.worktreeConfig=true` trong `.git/config` của repo thật: đó là sửa cấu hình checkout chính của
       bạn, cần bạn đồng ý. Lối không ghi vào repo: cổng đặt `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_0=remote.origin.pushurl`,
       `GIT_CONFIG_VALUE_0=…` trong môi trường của `claude` (cũng lách được).

     Bạn chọn đề xuất này (và lối `pushurl` nào), hay chấp nhận như hiện nay?
   - **Container.** Container do người làm bật sống qua lúc đóng phiên (M11). Lệnh chốt run dừng các container sinh ra
     trong run, hay chỉ liệt kê như spec (mục "Không tự dừng container" ở câu 4)?
   - **Báo lỗi CAO lên upstream?** Dòng `✻ Waiting for … background agent` còn lại trên màn hình làm CAO
     `processing` mãi ("Ngoài bảng" a).
   - **Dấu vết của ba lần chạy:** giữ hay xoá 4 thư mục dự án trong `~/.claude/projects/` (3 thư mục
     `…chalicelab-runs-probe-*`, 1 của bản clone M3) và 4 mục tương ứng trong `~/.claude.json`.
   - **Ảnh `busybox:latest`** lần 3 kéo về: giữ hay xoá.
   - **Thông báo điện thoại ở lần 1:** bạn có thấy thông báo nào trên điện thoại ở phiên m5-1 (không `--settings`) hay
     m5-2 (có `--settings`) không?
7. **Việc 2, mức giao (nhắc trước).** Chặng 2 chỉ có `branch`, `max_deliver` để `branch`. Mặc định đề xuất về sau là
   `pr`. `merge` (chặng 4) nghĩa là một run khởi động từ ChatGPT đưa được mã lên prod mà bạn không nhìn lại sau lúc
   duyệt.

## Bước 4: M13 trong hộp (★, Linh đồng ý 14/12, đo 22:34–22:36)

Tắt tunnel rồi hộp lúc 22:34:58 (không có phiên CAO nào đang chạy), chạy ba lần `box.py run -- sh -c …` với cùng
`STATE`, bật lại hộp lúc 22:35:36 (CAO sẵn sau 3 giây) và tunnel lúc 22:35:42. Chỉ ghi mã thoát và số đếm.

| Ca | Cách | Kết quả |
|---|---|---|
| A | Không giới hạn (đối chứng) | thư mục `logs` của CAO đọc được, 14 mục |
| B | `bwrap --dev-bind / / --tmpfs …/logs` lồng trong hộp | mã 1, "No permissions to create a new namespace": **không được** |
| C1 | Luật hiện nay của shim `codex` (`--ro /` …) | `ls logs` mã 0: reviewer đọc được `logs` (đúng rủi ro 4) |
| C2 | Như C1, rồi `codex sandbox -c features.use_legacy_landlock=true -- ls /workspace` | mã 0, chạy được (không có cờ cũ thì mã 1, lỗi bwrap như B) |
| D1 | Landlock không `--ro /`: cho đọc từng anh em dọc đường tới `logs` (42 luật, trừ `logs`) | `ls logs` mã 2, `ls /` mã 2: che được |
| D2 | Như D1, rồi sandbox của Codex chạy `ls /workspace` (cả khi gọi `/usr/bin/ls`) | mã 101, "Failed to execvp …: Permission denied": sandbox của Codex **không chạy** |
| D5 | Như D1, `/usr/bin/ls /workspace` không qua sandbox của Codex | mã 0 |

Kết luận: không cách nào vừa che `logs` vừa giữ sandbox của Codex chạy được. Cách D che được, nhưng sandbox Landlock
cũ của Codex cần quyền đọc rộng hơn (chưa tìm ra đúng đường nào; ghi nhận, không đào thêm). Theo plan: **rủi ro 4 giữ
nguyên như đã ghi, không có mã nào đổi**, Task 7 không thêm bước che `logs`.

## Bước 5: câu trả lời của Linh

Ngày 14/12/2026, nguyên văn: "đồng ý hết đề xuất, M13 cũng đồng ý".

Nghĩa là, theo từng câu ở mục "Câu hỏi cho Linh": (1) chấp nhận phạm vi quyền ở chặng 2, mức `branch`; (2) repo
`chalicelab-workspace`; (3) và (6, push) thêm phát hiện push lúc chốt run (so ref của `origin` trước/sau) cộng các
lớp chặn lách được (hook PreToolUse; `pushurl` qua biến `GIT_CONFIG_*` trong môi trường của `claude`, không sửa
`.git/config` của repo thật); (4) giữ `auto`, chấp nhận cách gỡ M2b bằng `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`,
và các mục agent tự quyết; (5) R7, R17, R18 như đề xuất, giữ `NoNewPrivileges=yes` (nghiệm thu Task 7 chạy một phiên
thật, hỏng thì bỏ); (6) container chỉ liệt kê, không tự dừng; không báo lỗi CAO lên upstream; xoá dấu vết của bản thử
và ảnh `busybox:latest` (đã xoá 14/12 22:3x: 4 thư mục dự án, 1 mục trong `~/.claude.json` — lúc xoá chỉ còn mục của bản clone M3,
ba thư mục run không còn mục — và ảnh); câu thông báo điện thoại không có câu trả lời riêng, giữ "đã đặt tắt, chưa kiểm".
Câu 7 (mức giao): ghi thêm rằng spec mục 16 (14/12) đã thêm nút **Gộp** thứ hai trên Telegram trước mỗi lần gộp ở
chặng 4, nên `merge` không còn là "không nhìn lại sau lúc duyệt".
