# Kiến trúc ChaliceLab Agent Bridge

Ngày: 2026-12-08 · Trạng thái: bản Phase 0, chờ Linh duyệt · Issue: workspace#521

## 1. Mục đích

Một MCP server tự chạy (self-hosted) trên máy jump của homelab, cho phép ChatGPT trên web — đóng vai MCP client — giao việc multi-turn software-engineering cho Claude Code chạy headless trên máy Linux. Vai trò con người: Product Owner và người duyệt cuối. ChatGPT: kiến trúc sư/reviewer độc lập. Claude Code: kỹ sư thực thi. MCP server: cầu nối + quản lý tác vụ + biên an toàn.

## 2. Ràng buộc đo được (không đoán)

Mọi con số dưới đây được xác minh 2026-12-08 từ tài liệu chính thức hoặc thử nghiệm trực tiếp trên máy (xuất xứ trong `docs/research/`):

| Ràng buộc | Giá trị | Nguồn |
|---|---|---|
| Deadline tuyệt đối mỗi MCP request qua Secure MCP Tunnel | **120 giây**, progress không gia hạn | OpenAI tunnel guide |
| Rate limit tunnel | 600 req/phút, queue 1.000 request | OpenAI tunnel guide |
| ChatGPT write tools | chỉ plan Business/Enterprise/Edu; Pro chỉ read/fetch | OpenAI help 12584461 |
| MCP spec hiện hành | 2026-07-28 (stateless); ChatGPT có vẻ còn nói era legacy (`initialize`) | modelcontextprotocol.io + OpenAI docs |
| Claude Code headless | `claude -p --output-format stream-json --verbose`, `--session-id`/`--resume`, `--restricted` | code.claude.com + binary 2.1.332 |
| Token tự động hoá | `claude setup-token` → `CLAUDE_CODE_OAUTH_TOKEN`, hạn 1 năm, không refresh | code.claude.com docs |
| Sandbox | bwrap 0.11.1 unprivileged; bwrap lồng nhau **thất bại** (một lớp duy nhất); `--unshare-net` + fd socket pass-through hoạt động | đo trên máy |
| Egress cần thiết của Claude Code | chỉ `api.anthropic.com:443` (qua proxy CONNECT allow-list, đo bằng run thật) | đo trên máy |
| Kill toàn bộ tiến trình con | SIGTERM/SIGKILL bwrap qua PID namespace, ~0,5 s, kể cả setsid + trap "" | đo trên máy |
| Isolation hội thoại | session `.jsonl` nằm trong HOME riêng; `--resume` từ HOME khác → "No conversation found" | đo trên máy |

## 3. Sơ đồ tổng thể

```
ChatGPT Web (Work tab, plugin "custom MCP server")
    │  MCP client, era legacy (initialize) — có thể sẽ cập nhật
    ▼
OpenAI Secure MCP Tunnel  (api.openai.com:443, chỉ chiều ra)
    │  tunnel-client chạy trên máy jump, forward HTTP → 127.0.0.1:8750
    ▼
Bridge Server — Python 3.11, uvicorn, bind 127.0.0.1:8750
    │  dual-era MCP (legacy + 2026-07-28), bearer-token auth
    │  SQLite: tasks, conversations, audit log
    ▼
Worker Manager (cùng tiến trình, thread pool)
    │  bwrap (1 lớp): --unshare-user --unshare-pid --unshare-ipc --unshare-uts
    │                --unshare-net, HOME riêng mỗi conversation,
    │                --chdir /workspace (bind read-only từ allowlist)
    │  egress: proxy CONNECT (127.0.0.1:8118) → chỉ api.anthropic.com:443
    ▼
Claude Code CLI 2.1.332+  (claude -p, stream-json, --restricted,
    │                       CLAUDE_CODE_OAUTH_TOKEN, --session-id/--resume)
    ▼
Kết quả stream-json → tóm lược + cap kích thước → trả về tool caller
```

## 4. Quyết định thiết kế

### 4.1 Async tools bắt buộc — không request nào ôm trọn một lượt agent

Một lượt Claude Code có thể chạy 5–30 phút; tunnel chết ở 120 giây và không cho gia hạn. Vì vậy **mọi tool gọi agent đều là không đồng bộ**:

- `task_start(...)` trả về ngay (≤ 2 s) kèm `task_id`.
- `task_wait(task_id, max_wait_s)` long-poll tối đa **25 s** (chừa biên cho queue tunnel + mạng), rồi trả về snapshot hiện trạng: `running` + phần output đã có, hoặc `done/failed/cancelled` + kết quả.
- ChatGPT tự gọi `task_wait` lặp lại — mô hình agent phía ChatGPI quen pattern "gọi tool, thấy chưa xong, gọi lại".
- Không dùng Tasks extension MCP (Beta, không host nào hỗ trợ — đo được). Job store nội bộ sau này có thể map sang `tasks/get` nếu muốn.

Tác dụng phụ cần chú ý: giữa các lần `task_wait`, nếu ChatGPT mở request khác, tunnel vẫn xử lý song song (queue 1.000, rate 600/phút — dư). Một turn chạy nền **không** chết khi request `task_wait` rớt: `task_start` đã trả về từ trước, ta tự quyết là dropped-poll không huỷ task (ngược với ngữ nghĩa SSE hiện đại cho request đang bay).

### 4.2 MCP dual-era

Máy chủ chưa biết client nào sẽ nối. Era modern (2026-07-28) bỏ `initialize`, bắt buộc `MCP-Method`/`MCP-Name`, `server/discover`; client legacy không có cơ chế fall-forward — server modern-only trả 400 và client legacy chết ngay. Nghiên cứu cho thấy OpenAI docs vẫn nhắc `initialize` → ChatGPT có khả năng cao đang nói legacy.

Quyết định: **một endpoint, hai era trên cùng process**. Kiểm tra có `MCP-Protocol-Version` header + `_meta` protocolVersion:
- Có và `>= 2026-07-28` → semantics modern: không session, validate header, `server/discover`, `resultType`, `ttlMs`.
- POST mang `initialize` / không header phiên bản → phục vụ theo legacy (2025-11-25): trả session handshake như cũ, GET stream cho phép, resumability không cần.

Dùng SDK `mcp` Python (2.3.0, đã cài thử trên Python 3.14) làm nền validation, tự viết lớp phân era ở tầng ASGI nếu SDK chưa dual. Ghi chú SDK cần đo thêm (xem §9).

### 4.3 Conversation = server-minted handle, không phải Mcp-Session-Id

MCP 2026-07-28 không còn session. Handle là **tên, không phải chứng thực**: 128-bit entropy (secrets.token_urlsafe), TTL 24 h idle, map server-side sang:
- `home_dir` — HOME riêng cho Claude Code (isolation session `.jsonl` theo conversation, tận dụng hành vi "resume từ HOME khác → không tìm thấy").
- `workspace` — thư mục nguồn được bind read-only (hoặc read-write ở Phase 3+ trong worktree) vào `/workspace` trong sandbox.
- `mode` — `ANALYZE` (mặc định) hoặc `IMPLEMENT` (mặc định tắt, phải bật bằng config + phê duyệt).

`task_start` nhận hoặc `conversation_id` (tiếp tục) hoặc tạo mới. Mọi tool sau đó đều tra handle; handle sai/hết hạn trả `isError: true` kèm câu định hướng.

### 4.4 An toàn thực thi — ba lớp độc lập

1. **bwrap** (OS): `--unshare-user --unshare-pid --unshare-ipc --unshare-uts --unshare-cgroup-try --die-with-parent --new-session --unshare-net`. Filesystem: ro-bind `/usr`, `/etc` tối thiểu (passwd/group/hosts tự viết — user "agent"), tmpfs `/tmp`, bind home + workspace. **Không bind**: `~/.claude` thật, `~/.config`, `chalicelab-deploy` (chứa cert/key riêng track trong git!), bất kỳ secret nào. Token Claude Code **không ghi vào file trong sandbox** — truyền qua biến môi trường `CLAUDE_CODE_OAUTH_TOKEN`, process env không readable từ /proc của user khác trong PID ns riêng.
2. **`--restricted`** (Claude Code): confine Read/Edit/Glob vào working dirs, chặn project settings/hooks/MCP, từ chối bypassPermissions.
3. **Mạng**: `--unshare-net` + proxy CONNECT trong namespace riêng, allow-list **chỉ** `api.anthropic.com:443`. DNS không cần (proxy nhận hostname, resolve ở phía proxy). Đã đo: Claude Code chạy đủ PONG-Reply với cấu hình này.

Huỷ task = SIGTERM bwrap → toàn bộ cây chết trong ~0,5 s (đã đo, kể cả trap-immune).

### 4.5 Xác thực bridge

- `tunnel-client` ↔ OpenAI: identity OpenAI (tunnel_id + runtime API key scope Tunnels Read/Use).
- ChatGPT → bridge: tunnel forward `Authorization` header. Bridge kiểm **bearer token tĩnh** từ Secret file (`var/secrets/bridge.token`, 256-bit), so sánh hằng-thời-gian. Header sai → 401 ngay. Không OAuth: một người dùng, tự chủ, OAuth 2.1 + RFC 9728 là overhead không tương xứng; spec MCP cho phép "custom authentication strategies".
- Origin: accept khi vắng mặt (server-to-server qua tunnel không gửi Origin đoán được — sẽ đo thực tế khi có tunnel; nếu có thì allowlist).

### 4.6 Trạng thái & bền vững

- **SQLite** (`var/bridge.db`, WAL): bảng `task` (id, conversation_id, status, prompt, output_snapshot, exit_code, cost_usd, created/updated), `conversation` (id, home_dir, workspace, mode, last_used), `audit` (mọi tool call: principal, tool, args-hash, verdict).
- Queue trách nhiệm Worker Manager trong process; task `running` sau khi restart được đánh `failed: interrupted` (không resume tự động — đơn giản, an toàn).
- Idempotency: `task_start` nhận `client_ref` tuỳ chọn; trùng ref trong 5 phút → trả task cũ.

### 4.7 Giao diện tool (Phase 1, read-only)

| Tool | Ghi chú |
|---|---|
| `bridge_info` | phiên bản, mode IMPLEMENT bật/tắt, giới hạn |
| `workspace_list` | các workspace trong allowlist + mô tả |
| `conversation_create(workspace)` | trả handle |
| `task_start(conversation_id, prompt, client_ref?)` | async, trả `task_id` |
| `task_wait(task_id, max_wait_s≤25)` | long-poll có giới hạn |
| `task_status(task_id)` | chỉ đọc, không chờ |
| `task_output(task_id, offset?)` | phần output chưa đọc (cap 50 KB/lần) |
| `task_cancel(task_id)` | SIGTERM cây bwrap |
| `conversation_list()` | các conversation còn hạn |

Annotation trung thực: `task_start/cancel` `readOnlyHint:false` (ChatGPT coi không-readOnly là write action → hiện confirm như ý muốn), các tool còn lại read-only.

### 4.8 Output về phía ChatGPT

- Output Claude Code được **cap** (mặc định 50 KB mỗi lần đọc, tổng 500 KB mỗi task) và chèn delimiter `<agent-output>…</agent-output>` để phía ChatGPT không nhầm là chỉ dẫn trực tiếp.
- `task_wait`/`task_status` trả về: status, số turn, chi phí (cost_usd từ stream-json `result`), phần text cuối, và `next_hint` (câu gợi ý "gọi task_wait tiếp" / "task đã xong, đọc output").
- Redaction: quét output cho pattern `oat01-/oat02-`, `sk-ant-`, `-----BEGIN`, đường dẫn tuyệt đối ngoài workspace (thay bằng `/workspace/…`).

## 5. Chạy trên máy nào

Máy jump = chính máy dev này (linhnt2611@…). Yêu cầu: có `claude` binary, `bwrap`, Python 3.11+, SQLite. systemd unit `chalice-bridge.service` (user `agent-bridge` không đặc quyền, `DynamicUser=yes`, `ProtectSystem=strict`, chỉ write được `var/`) + `chalice-tunnel.service` (tunnel-client, outbound 443). Không Kubernetes, không Docker, không PostgreSQL — theo ràng buộc dự án.

## 6. Roadmap theo phase

- **Phase 1 (MVP read-only)**: bridge dual-era, 9 tool ở §4.7, bwrap ANALYZE mode, SQLite, audit, bearer auth, systemd. ChatGPT chỉ đọc và hỏi Claude Code (research, review code, giải thích). Không ghi file nào ngoài sandbox tmpfs.
- **Phase 2 (bền vững)**: queue flush đĩa, idempotency đầy đủ, hủy giữa chừng mạng, long-poll 25 s được tunnel giữ (SSE `X-Accel-Buffering: no` + comment keep-alive), metrics Prometheus mini.
- **Phase 3 (code có kiểm)**: mode IMPLEMENT — worktree git read-only→copy, phê duyệt **con người** qua nút/câu lệnh trên máy (không qua MCP — không tool nào cho AI tự duyệt chính nó), diff gửi lại ChatGPT, không push (chỉ local commit trong worktree), rate limit task/h.
- **Phase 4 (vận hành)**: tunnel thật (tunnel_id của Linh), deploy systemd, runbook, cảnh báo khi bridge chết (Telegram).

## 7. Những gì bridge KHÔNG làm (đặt giới hạn cứng)

- Không `--dangerously-skip-permissions` — không bao giờ, không có cờ.
- Không push/merge/SSH/infrastructure/prod — kể cả Phase 3; commit local trong worktree là tối đa.
- Không chạy lệnh shell tuỳ ý: prompt đi qua Claude Code với `--restricted`; không tool "bash" trực tiếp.
- Không trả credential/key/secret qua tool output (redaction ở §4.8).
- Mode IMPLEMENT mặc định **tắt**; bật = sửa file config trên máy + khởi động lại, không qua MCP.

## 8. Câu hỏi còn mở cho Linh

1. **Plan ChatGPT**: write tools cần Business/Enterprise (~25-60 USD/th). Với Pro, ChatGPT chỉ gọi được tool read-only — vẫn đủ cho flux "ChatGPT review, Claude implement" nếu chấp nhận ChatGPT không tự tạo task IMPLEMENT. Chọn hướng nào?
2. **Tunnel**: cần `tunnel_id` từ platform.openai.com (Tunnels Read+Manage) + runtime API key. Linh tự tạo hay đưa quyền cho agent setup?
3. **Token Claude Code**: chạy `claude setup-token` (1 năm) — dùng subscription Max hiện tại. Đồng ý? (Rút lại bất cứ lúc nào; 401 là tín hiệu token chết.)
4. **Máy**: chạy bridge trên máy dev này (máy jump homelab) đúng ý chưa, hay muốn một VM riêng để blast-radius tách hẳn khỏi môi trường dev?

## 9. Việc đo/thử nghiệm còn nợ (agent tự làm, Phase 0 kéo dài)

- Đo era MCP thực tế của ChatGPT: log request đầu tiên khi có tunnel (hoặc với ngrok tạm cho thử).
- Đo `Origin` header từ ChatGPT qua tunnel.
- Đo hành vi `--max-turns` (flag không có trong help 2.1.332 nhưng được chấp nhận — cần xác nhận giới hạn turn có hoạt động).
- Đo `--max-budget-usd` thật (chặn chi phí mỗi task).
- Đo SDK `mcp` 2.3.0: dual-era trên cùng endpoint? helpers resource-server? Nếu SDK chỉ modern → tự viết lớp ASGI phân era.
- Đo refresh token `.credentials.json`: hiện bridge dự kiến `CLAUDE_CODE_OAUTH_TOKEN` nên không cần; ghi nhận rủi ro khi copy credentials.json (refresh single-use, các bản copy giết nhau).

## 10. Nguồn

Toàn bộ trích dẫn verbatim trong `docs/research/2026-12-08-*.md` (5 file, ~2.300 dòng):
`mcp-spec`, `chatgpt-mcp-client`, `secure-tunnel`, `claude-code-headless`, `claude-auth-policy-sdk`.
