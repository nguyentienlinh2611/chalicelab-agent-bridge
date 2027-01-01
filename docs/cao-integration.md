# Tích hợp AWS CLI Agent Orchestrator (CAO)

Bản CAO đã đọc và cài: **v2.6.0, commit `8f2c9f844b8cafa71a2127065145589eaf4fc57e`** (08/12/2026).
Mọi đường dẫn `docs/…`, `src/…` trong tệp này là của repo CAO ở commit đó. Số đo là trên máy dev/jump
ngày 08/12/2026; bảng kết quả đầy đủ ở `docs/poc-results.md`.

## 1. Ta dùng gì của CAO, tự làm gì

| Việc | Ai làm | Ghi chú |
|---|---|---|
| Vòng đời agent, phiên tmux, đọc trạng thái và câu trả lời | CAO | provider `claude_code`, `codex` |
| Profile agent | CAO | hai profile của ta ở `deploy/box/profiles/` |
| Chạy workflow nhiều bước, sổ ghi, huỷ, chạy tiếp | CAO | `cao workflow` tầng script (Python) |
| Cổng duyệt của người trước khi chạy một kế hoạch | CAO | bật sẵn; không có công cụ MCP nào cấp duyệt |
| Luật chuyển bước (ai làm, ai soát, bao nhiêu vòng, khi nào dừng) | Ta | `deploy/box/workflows/review_loop.py`, code thuần, không có mô hình định tuyến |
| Ranh giới tệp, mạng, tiến trình | Ta | `deploy/box.py` (bubblewrap) + `deploy/box/landlock.py` + ba lớp bọc trong `deploy/box/shims/` |
| Mặt tiếp xúc với ChatGPT | Ta (Phase 2) | gateway MCP mỏng gọi HTTP API của CAO qua `src/agent_bridge/cao.py` |

Không fork CAO. Mọi thứ của ta nằm ngoài mã CAO: profile, kịch bản workflow, lớp bọc quanh `claude`/`codex`
trên `PATH`, và client HTTP.

## 2. Mười một chủ đề phải rà (mục 3 của quyết định kiến trúc)

**cao-ops-mcp-server** (`docs/control-planes.md`). Máy chủ MCP stdio cho agent bên ngoài điều khiển CAO:
`list_profiles`, `get_profile_details`, `install_profile`, `launch_session`, `send_session_message`,
`read_session_output`, `get_terminal_status`, `get_terminal_output`, `list_sessions`, `get_session_info`,
`shutdown_session`. Nó **không có công cụ workflow** và có `install_profile`, `launch_session` với
thư mục và biến môi trường tuỳ ý. Vì vậy gateway không chuyển tiếp bộ công cụ này cho ChatGPT; nó gọi
thẳng HTTP API (tài liệu CAO ghi "Custom application → HTTP API").

**cao-mcp-server**. Máy chủ MCP chạy *bên trong* phiên agent (`assign`, `handoff`, `send_message`, 15
công cụ `workflow_*`). Hai profile của ta không khai `mcpServers` và không có `@cao-mcp-server` trong
`allowedTools`, nên agent không tự giao việc cho agent khác được. Đây là cách chặn uỷ thác đệ quy.

**External control planes**. Bốn mặt vào (Web UI, `cao session`, `cao-ops-mcp`, `cao fleet`) đều đi qua
HTTP API của `cao-server` (mặc định `127.0.0.1:9889`). Ta dùng HTTP API, qua unix socket.

**Claude Code provider** (`docs/claude-code.md`, `src/…/providers/claude_code.py:698-733, 866-883`).
- Mặc định chạy `claude --dangerously-skip-permissions`. Chỉ khi profile có `permissionMode` thì đổi
  thành `claude --permission-mode <giá trị>`. Profile của ta đặt `permissionMode: acceptEdits`.
- Trước khi gọi `claude`, CAO chạy `unset` mọi biến `CLAUDE*` trong pane (trừ vài cờ Bedrock/Vertex).
  Hệ quả: **`CLAUDE_CODE_OAUTH_TOKEN` không truyền qua môi trường được.** Lớp bọc `shims/claude` nạp
  token từ tệp ngay trước khi `exec`.
- `allowedTools` được ép cứng bằng `--disallowedTools`.
- Trạng thái (idle/processing/completed/waiting_user_answer/error) và câu trả lời cuối đọc từ màn hình tmux.

**Codex CLI provider** (`docs/codex-cli.md`, `src/…/providers/codex.py:1822-1892`).
- Mặc định chạy `codex --yolo` (tức `--dangerously-bypass-approvals-and-sandbox`). Chỉ khi profile có
  `codexProfile` **và** `allowedTools` không chứa `*` thì đổi thành `codex --profile <tên>`, đọc
  `$CODEX_HOME/<tên>.config.toml`. Profile của ta đặt `codexProfile: reviewer`.
- `allowedTools` với Codex chỉ là lời dặn trong prompt ("Soft — Security system prompt only",
  `docs/tool-restrictions.md`). Chính CAO ghi cảnh báo "Treat this worker as unrestricted" khi tạo phiên.
  Cái thật sự chặn ghi là sandbox của Codex và lớp Landlock của ta (mục 4).
  **Lời dặn đó còn gây hại** (đo ở run `poc1`): CAO chèn "You only have access to these tools: fs_read,
  fs_list, execute_bash", là tên trừu tượng của CAO. Codex không có công cụ nào mang tên đó nên từ chối
  chạy mọi lệnh và không duyệt gì. Không bỏ được câu này nếu không dùng `*` (mà `*` thì CAO chạy `--yolo`),
  nên prompt của profile reviewer phải giải thích lại ba cái tên.

**Agent profiles** (`docs/agent-profile.md`). Markdown có frontmatter. Trường ta dùng: `provider`,
`allowedTools`, `permissionMode`, `codexProfile`. Chưa đặt `model` hay mức suy luận: chưa kiểm mã mô
hình nào được nhận nên để mặc định của từng CLI.

**Workflow execution** (`docs/workflows.md`, `docs/workflow-scripts-authoring-guide.md`).
- Tầng script: một tệp Python gọi `step(provider, agent, prompt, recovery=…, step_id=…, timeout=…)`.
  Mỗi bước mở **một terminal mới**, chạy, trả câu trả lời cuối, rồi đóng. Agent không giữ ngữ cảnh giữa
  các bước; thứ nối các bước là repo và phần chữ kịch bản chuyển tiếp.
- Nộp chạy không chờ: `POST /workflows/runs:submit` trả `run_id` ngay. Theo dõi: `GET /workflows/runs/{id}`,
  `…/result`, `…/events`; màn hình và bản ghi từng bước: `…/steps/{step}/screen`, `…/transcript`
  (đã che bí mật, 256 KiB cuối). Huỷ: `POST …/cancel`. Chạy tiếp sau sự cố: `POST …/resume`.
- **Kết quả cấp run (`emit_output`) không được ghi sổ**; chỉ câu trả lời từng bước được giữ. Kịch bản của
  ta tự ghi `~/results/<run_id>.json`.
- Kịch bản phải tất định (không đồng hồ, không số ngẫu nhiên) vì chạy tiếp là chạy lại kịch bản từ đầu.
  Lời gọi đã xong không chắc được phát lại từ sổ: resume của CAO chạy lại cả những lời gọi đã hoàn tất
  (`workflow_journal.py:1376-1379`), tức chạy lại bước người làm dưới cùng một lần duyệt. Vì vậy **không bao giờ
  `resume` một run `host`**: huỷ run rồi tạo run mới. Cổng cũng từ chối phiên người làm cho một bước đã chạy của run
  đó. `review_loop.py` qua bước kiểm (`validate`: pass, không cảnh báo).

**Authentication** (`src/…/security/auth.py`). API **tắt xác thực theo mặc định**. Có hai chế độ bật:
IdP (JWKS, có ba phạm vi `cao:read`/`cao:write`/`cao:admin`) và token cục bộ `CAO_AUTH_LOCAL_TOKEN`
(một token, toàn quyền). Biến `CAO_*` được chuyển vào mọi pane, nên token cục bộ không tách được agent
khỏi người vận hành. Ta không dựa vào xác thực của CAO: `cao-server` chỉ nghe loopback **bên trong hộp**,
đường vào duy nhất từ ngoài là unix socket quyền 600.

**Session lifecycle** (`docs/terminal-lifecycle.md`). Xoá terminal qua API hay `cao shutdown` đều chụp
lại scrollback trước; tiến trình chết đột ngột thì không. Log giữ 14 ngày.

**Agent messaging** (`docs/inbox-delivery.md`). Tin giữa agent đi qua hộp thư, giao khi terminal nhận
rảnh. Workflow của ta không dùng: kịch bản chuyển chữ giữa các bước, hai agent không nhắn trực tiếp.

**Tool restrictions** (`docs/tool-restrictions.md`). Claude Code: ép cứng. Codex: chỉ dặn. Xem trên.

**Failure recovery**. Bước quá hạn hoặc hỏng → run `failed`, dừng. Chạy tiếp: mỗi bước hoặc phát lại
kết quả cũ, hoặc chạy lại, hoặc **dừng chờ người** khi kết cục không rõ. Bước `implement-N` của ta khai
`recovery="manual"` (làm lại có thể ghi đè repo), bước review khai `idempotent`.

Hết hạn bước: CAO trả 504 và **không** đóng terminal (đọc mã CAO 2.6.0), nên `review_loop.py` tự gọi
`DELETE /terminals/{id}` (loopback, không token) trước khi dừng với `escalated:step_timeout`; kết quả ghi
`terminal_closed`. CAO chụp scrollback trước khi đóng nên `/transcript` của bước có bản ghi lúc hết hạn.

**Cài lại kịch bản sau khi sửa mã.** `GET /workflows/review_loop` lấy `content_hash`, rồi
`PUT /workflows/review_loop` với `{"source": <nội dung tệp>, "expected_hash": <content_hash>}`. `plan_id` băm cả mã
nguồn kịch bản (`source_hash` trong `manifest_freeze.py`), nên kế hoạch đã duyệt mà chưa chạy mất hiệu lực khi kịch
bản đổi: phải gọi lại `start_workflow` và duyệt lại.

## 3. Cổng duyệt kế hoạch của CAO

Lượt chạy đầu của một kế hoạch bị từ chối `403 approval_required` kèm `plan_id` (đã đo). `plan_id` băm
từ: mã nguồn kịch bản, input, trạng thái repo (commit + worktree), và **toàn bộ** profile đã cài. Đổi
một thứ là phải duyệt lại. Duyệt bằng `cao workflow approve <plan_id>` hoặc `POST /workflows/plans/approve`;
không có công cụ MCP cấp duyệt ("An MCP grant tool would let an agent approve the plan it just wrote").

Hai điều cần biết:
1. Vì input nằm trong `plan_id`, **mỗi yêu cầu mới từ ChatGPT cần một lần duyệt ngoài ChatGPT**. Đây là
   quyết định chờ Linh (mục 6).
2. Route duyệt là HTTP và API không có xác thực, nên một agent trong hộp gọi được nó. Cổng này chặn nhầm
   lẫn, không chặn được agent cố ý. Thứ chặn push/merge/deploy thật sự là hộp: không khoá SSH, không
   token GitHub, không đường mạng tới GitHub hay mạng nội bộ. Điều đó không áp cho người làm ở workspace `host`: nó
   chạy ngoài hộp với đăng nhập GitHub của người vận hành, và không gì chặn cứng nó (`docs/threat-model.md`).

### Đối chiếu lại với bản đang ghim, v2.8.0 (01/01/2027)

`deploy/setup.sh` nay ghim commit `7ca9a6dc01862519d0abd9a24cd9ca8d8e02caf6` (v2.8.0). Phần còn lại của tệp này vẫn là bản
đọc v2.6.0; mục này chỉ đọc lại phần phê duyệt, trong mã nguồn ở đúng commit đó (`src/cli_agent_orchestrator/…`), không đo
trên CAO đang chạy.

- **Lượt duyệt gắn với gì.** `plan_id` (`plan-v2:`, `services/plan_identifier.py`) băm mã kịch bản, input đã phân giải,
  trạng thái thư mục làm việc và digest **toàn bộ** tập profile (`services/manifest_freeze.py:204-219`). Ở `host`, thư mục đó
  là `/workspace/<tên>` chứ không phải repo thật; repo thật chỉ nằm trong `plan_id` qua input `base`, `repos`, `state_pin`.
- **Không có thu hồi.** `services/approval_store.py:80-90` chỉ `INSERT OR IGNORE`; không có cập nhật, xoá hay hạn dùng. Lời
  dẫn của `cao workflow approve` ghi rõ "THERE IS NO WAY TO REVOKE AN APPROVAL".
- **"Một lượt duyệt, một run" là của gateway**, không phải của CAO: nonce mới cho mỗi kế hoạch và tệp chờ 30 phút. CAO tự nó
  cho kế hoạch đã duyệt chạy lại. `resume` của CAO dùng lại `plan_id` đã đóng băng; `host` không bao giờ dùng `resume`.
- **Không dùng lại được cho kế hoạch khác.** Đổi một input, profile hay kịch bản là `plan_id` khác, không có lượt duyệt. Không
  thấy đường được hỗ trợ nào để khởi chạy một kế hoạch chưa duyệt theo phạm vi; coi là **chưa kiểm chứng**, và không phần nào
  của repo này dựa vào nó.

**Số run cùng lúc là giới hạn của CAO.** Ở cùng commit đó, một máy chủ chạy tối đa 12 workflow nền một lúc:
`WORKFLOW_MAX_CONCURRENT_BACKGROUND_DRIVES = 12` (`constants.py:1223`), một semaphore chung cho cả tiến trình
(`api/main.py:8443-8450`, lấy ở dòng 8564). Run đợi tới lượt cũng báo `running` (`docs/workflows.md:552`), nên danh sách run không
cho biết run nào đang chạy thật. Đây không phải trần của Bridge: sổ nhận run (`docs/architecture.md`, AB-PAR-1) lấy số này từ
bản chụp, và không biết thì không nhận.

## 4. Ranh giới (CAO không cung cấp, ta tự dựng)

Ở workspace `host` (chặng 2) người làm **không** chạy trong hộp: lớp bọc `claude` chuyển bước của nó sang cổng chạy
lệnh ngoài hộp, và Claude Code chạy trên máy bằng tài khoản của Linh, nên ba lớp dưới đây không áp cho người làm đó.
CAO, tmux, kịch bản và người soát vẫn ở trong hộp, dưới đúng ba lớp này. Xem `docs/architecture.md` (mục "Chế độ
`host`") và `docs/threat-model.md` (mục "Chế độ `host`: KHÔNG cách ly").

tmux và git worktree không phải ranh giới. Ba lớp, đều đã đo (lớp 3 được vá thêm ngày 09/12, xem cuối mục):

1. **Hộp bubblewrap** (`deploy/box.py`): toàn bộ `cao-server`, tmux, agent chạy trong một sandbox. HOME
   riêng, chỉ thấy `/usr` (chỉ đọc) và thư mục workspaces. Network namespace riêng chỉ có loopback; đường ra
   duy nhất là proxy CONNECT theo danh sách (`api.anthropic.com`, `chatgpt.com`, `auth.openai.com`), ghi
   mọi lượt cho/chặn vào `run/egress.log` (thư mục `run/` nằm ngoài hộp). PID namespace riêng. `no_new_privs`.
2. **Lớp bọc** (`deploy/box/shims/`): `claude` và `codex` trên `PATH` là script của ta. Chúng thoát mã 64
   nếu thấy `--dangerously-skip-permissions`, `bypassPermissions`, `--yolo`,
   `--dangerously-bypass-approvals-and-sandbox` hay `danger-full-access`. Profile cấu hình sai thì agent
   không khởi động, thay vì chạy không hỏi quyền.
3. **Landlock theo từng agent** (`deploy/box/landlock.py`): executor chỉ ghi được workspace đang đứng,
   `~/.claude` và `/tmp`; không đọc được `~/.codex`, sổ của CAO. Reviewer không ghi được gì ngoài
   `~/.codex` và `/tmp` của chính tiến trình codex; lệnh nó chạy thì không ghi được cả hai chỗ đó và
   không có mạng (sandbox của Codex).

Hai điều đo được trái với dự tính:
- Sandbox mặc định của Codex dùng bubblewrap và **không lồng được** trong hộp ("bwrap: No permissions to
  create a new namespace"). Phải bật `features.use_legacy_landlock = true`. Codex báo cờ này "deprecated
  and will be removed soon": giữ nguyên Codex 0.155.1 cho tới khi có phương án khác (mục 6). Hộp mount bản đã ghim `STATE/codex/0.155.1-x86_64-unknown-linux-musl` (`CODEX_RELEASE` trong `deploy/box.py`), không phải `~/.local/bin/codex`: 0.177.4 làm CAO 2.6.0 không nhận ra lượt đã xong. Chép: `cp -a ~/.codex/packages/standalone/releases/0.155.1-x86_64-unknown-linux-musl ~/.local/share/chalicelab-agent-bridge/codex/`.
- Sandbox của Codex cần quyền đọc thư mục gốc `/`, nên lớp Landlock của reviewer cho đọc cả hộp. Reviewer
  đọc được (không ghi được) token Claude và sổ CAO.

Năm điều về CAO và hai CLI đo được ngày 09/12, đều đã có lớp chặn (`docs/threat-model.md` T19–T23):
- **Máy chủ tmux của CAO chạy ngoài Landlock của agent**, và nhận lệnh từ bất kỳ tiến trình cùng uid nào nối
  được vào socket của nó. `tmux run-shell` từ trong phiên agent vì vậy chạy lệnh không bị giới hạn. Landlock của
  nhân 7.0 không quản việc nối socket unix; lớp bọc thêm bộ lọc seccomp cấm tạo socket `AF_UNIX`.
- **API của CAO không xác thực** và agent gọi được qua loopback. Lớp bọc chỉ cho nối TCP tới cổng proxy.
- **CAO tự gọi `git`** trên thư mục làm việc (để tính `plan_id`), thừa hưởng `PATH` của nó. Repo do agent viết
  có thể khiến `git` chạy chương trình (`core.fsmonitor`, `filter.*`), nên `git` đứng đầu `PATH` trong hộp là bản
  chạy dưới Landlock. Bản đó (và `~/.gitconfig` của hộp) đặt `safe.bareRepository=explicit`, nên một cây có
  dạng repo trần trong repo hay trong bản để soát của `host` không được `git` tự nhận làm repo.
- **CAO tự trả lời hộp thoại "tin thư mục này" của Codex**, và Codex khi đã tin thì nạp `.codex/config.toml`
  và `AGENTS.md` của repo. Máy chủ MCP khai trong tệp đó chạy ngoài sandbox lệnh của Codex. `box.py` ghim
  `.codex` và `.agents` của mỗi workspace thành thư mục rỗng chỉ đọc; cấu hình reviewer đặt
  `project_doc_max_bytes = 0`.
- **Kịch bản workflow chạy trong `cao-server`, ngoài Landlock.** Lệnh nào nó chạy trên repo (`check_cmd`,
  `git`) phải tự bọc Landlock; `review_loop.py` làm việc đó.

## 5. Xác thực của hai agent

- **Codex**: phiên ChatGPT sẵn có của Linh (`auth_mode: chatgpt`). Tệp `~/.codex/auth.json` được **chép**
  vào HOME của hộp. Chỉ cần `chatgpt.com:443` cho một lượt thường. Rủi ro lệch phiên khi một bên làm mới
  token: xem `docs/threat-model.md` T14. Bản lâu dài nên là một lần `codex login` riêng trong hộp.
- **Claude Code**: token `claude setup-token` (phạm vi `user:inference`, gói Max), tệp
  `~/.config/chalicelab/agent-bridge-oauth-token`, gắn chỉ đọc vào hộp. Không dùng khoá API trả tiền.

## 6. Việc mở, cần Linh quyết

1. **Duyệt mỗi lượt chạy ở đâu?** (a) Giữ cổng của CAO: mỗi yêu cầu từ ChatGPT, Linh gõ một lệnh duyệt ở
   máy. (b) Tắt cổng trong `settings.json` của hộp và để gateway chỉ cho chạy đúng một kịch bản cố định
   trên workspace trong danh sách. Tôi nghiêng về (a) cho tới khi hộp chạy ổn vài tuần.
2. **Cờ Landlock cũ của Codex sẽ bị bỏ.** Khi đó: hoặc chạy Codex tắt sandbox riêng và chỉ dựa vào lớp
   Landlock của ta, hoặc đưa cả hộp vào một VM riêng trên Proxmox (bwrap lồng được ở đó nếu AppArmor của
   VM cho phép). Chưa cần quyết ngay.
3. **`codex login` riêng trong hộp** thay cho bản chép `auth.json`.
