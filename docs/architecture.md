# Kiến trúc ChaliceLab Agent Bridge (v2 — đa tác nhân hai chiều)

Ngày: 2026-12-08 (bản v2, sửa theo amendment "Bidirectional Multi-Agent Gateway") · Trạng thái: Phase 0, chờ Linh duyệt · Issue: workspace#521

## 1. Mục đích

Một MCP server tự chạy (self-hosted) trên máy jump của homelab, là **cổng giao tiếp hai chiều** giữa các agent AI: ChatGPT Web, Codex CLI và Claude Code. Vai trò con người: Product Owner và người duyệt cuối. Các agent có thể tham vấn, giao việc và review chéo nhau — tất cả qua một hạ tầng dùng chung (conversation manager, task queue, workspace registry, audit log, execution policy). Hệ thống **không phụ thuộc duy nhất** vào ChatGPT Web custom MCP: mất nó, hai chế độ còn lại vẫn chạy đầy đủ.

## 2. Ràng buộc đo được (không đoán)

Mọi con số được xác minh 2026-12-08 từ tài liệu chính thức hoặc thử nghiệm trực tiếp trên máy (xuất xứ trong `docs/research/`):

| Ràng buộc | Giá trị | Nguồn |
|---|---|---|
| Deadline tuyệt đối mỗi MCP request qua Secure MCP Tunnel | **120 giây**, progress không gia hạn | OpenAI tunnel guide |
| Rate limit tunnel | 600 req/phút, queue 1.000 request | OpenAI tunnel guide |
| ChatGPT write tools | chỉ plan Business/Enterprise/Edu; Pro chỉ read/fetch | OpenAI help 12584461 |
| MCP spec hiện hành | 2026-07-28 (stateless); ChatGPT có vẻ còn nói era legacy (`initialize`) | modelcontextprotocol.io + OpenAI docs |
| Claude Code headless | `claude -p --output-format stream-json --verbose`, `--session-id`/`--resume`, `--restricted` | code.claude.com + binary 2.1.332 |
| Token Claude Code | `claude setup-token` → `CLAUDE_CODE_OAUTH_TOKEN`, 1 năm, không refresh — **đã lấy, test success** | đo trên máy 2026-12-08 |
| Codex CLI headless | `codex exec --sandbox read-only --json --ephemeral`, `--output-last-message <file>`, `codex exec resume <session_id>` multi-turn, `codex exec review` — **đã đo, đọc được file workspace, tóm tắt đúng** | đo trên máy 2026-12-08 |
| Codex auth | `auth_mode: chatgpt` (ChatGPT subscription của Linh) — chính thức, không reverse-engineer; `o4-mini` không dùng được, model mặc định (gpt-5 family) chạy được | đo trên máy |
| Sandbox | bwrap 0.11.1 unprivileged; bwrap lồng **thất bại** (một lớp); `--unshare-net` + fd socket pass hoạt động | đo trên máy |
| Egress Claude Code | chỉ `api.anthropic.com:443` (proxy CONNECT allow-list, run thật) | đo trên máy |
| Egress Codex | cần đo: endpoint ChatGPT backend (codex với ChatGPT auth); proxy allow-list phải thêm nó khi Codex chạy trong bwrap | việc nợ #O7 |
| Kill cây tiến trình | SIGTERM bwrap qua PID namespace, ~0,5 s | đo trên máy |
| Isolation hội thoại | session `.jsonl` trong HOME riêng; resume từ HOME khác → không tìm thấy (cả Claude lẫn Codex session storage gắn CODEX_HOME/config dir) | đo trên máy |

## 3. Sơ đồ tổng thể (v2)

```
┌────────────────────────────────────────────────────────────────┐
│ ChatGPT Web (Business, plugin custom MCP)          [MODE 1]    │
│   │ MCP client (legacy era) qua Secure MCP Tunnel              │
└───┼────────────────────────────────────────────────────────────┘
    ▼
┌────────────────────────────────────────────────────────────────┐
│ Bridge Server — Python 3.11, 127.0.0.1:8750                    │
│  • dual-era MCP (legacy + 2026-07-28)                          │
│  • bearer-token auth (mỗi hướng một token)                      │
│  • SQLite: task, conversation, audit, workspace_evidence       │
│  • Conversation Manager / Task Queue / Approval Manager         │
│  • Execution Policy: budgets, recursion depth, max rounds       │
│  • Orchestrator (MODE 3: deterministic workflow engine)        │
└───────┬───────────────────────┬───────────────────────────────┘
        │ Provider A             │ Provider B
        ▼                       ▼
┌──────────────────┐    ┌──────────────────┐
│ claude provider  │    │ codex provider    │
│ bwrap 1 lớp:     │    │ codex exec        │
│  --unshare-*     │    │  --sandbox        │
│  --restricted    │    │  read-only        │
│  HOME riêng      │    │  CODEX_HOME riêng │
│  proxy: chỉ      │    │  (trong bwrap ở   │
│  api.anthropic   │    │   Phase 3+; MVP:  │
│                  │    │   sandbox riêng   │
│                  │    │   của Codex +     │
│                  │    │   egress check)   │
└──────────────────┘    └──────────────────┘

┌────────────────────────────────────────────────────────────────┐
│ Claude Code (interactive/dev)  [MODE 2: Claude-driven]         │
│   `claude mcp add agent-bridge` → tool ask_openai,             │
│   request_independent_review, get_workspace_evidence…          │
└────────────────────────────────────────────────────────────────┘
```

## 4. Provider abstraction

Mọi agent chạy qua **một** interface (`src/agent_bridge/providers/base.py`):

```python
class Provider(Protocol):
    name: str                      # "claude" | "codex" | "responses"
    def start_turn(conv, prompt, limits) -> TaskHandle
    def read_output(handle, offset) -> OutputChunk   # cap, redact
    def cancel(handle) -> None
```

- **Claude provider** (mặc định cho implement): bwrap + `claude -p --restricted`, `CLAUDE_CODE_OAUTH_TOKEN` từ `~/.config/chalicelab/agent-bridge-oauth-token`, HOME riêng mỗi conversation, egress chỉ `api.anthropic.com:443`.
- **Codex provider** (mặc định cho review độc lập): `codex exec --sandbox read-only --json --ephemeral -C <workspace> --output-last-message <file>`, `CODEX_HOME` riêng mỗi conversation, auth ChatGPT chính thức. Multi-turn qua `codex exec resume <session_id>`. Không chạy lệnh write (read-only sandbox của Codex tự Landlock-enforce).
- **Responses API provider** (tùy chọn, sau): OpenAI API key (nếu Linh muốn tách khỏi subscription) — chỉ khi hai provider đầu ổn định.

**Không dùng** proxy/reverse-engineer consumer auth. Không duplicate hạ tầng: mọi provider dùng chung task queue, conversation manager, audit, workspace registry, approval manager, execution policy.

### 4.1 Lựa chọn default provider (đánh giá auth + entitlement)

| Provider | Auth chính thức | Entitlement | Kết luận |
|---|---|---|---|
| Claude Code CLI | `setup-token` OAuth 1 năm (Max subscription) | personal automation trên máy mình = được (help 15036540) | **default implement** |
| Codex CLI | ChatGPT subscription OAuth (đang trên máy) | dùng codex CLI là cách dùng thông thường | **default review** |
| Codex SDK / app-server | như trên + programmatic | để đánh giá ở Phase 2+ khi cần streaming tool | hoãn |
| Responses API | API key (trả tiền) | không cần subscription | optional |

## 5. Ba chế độ cộng tác

### MODE 1 — ChatGPT-driven (tunnel, Phase 4)
ChatGPT Web là MCP client qua Secure MCP Tunnel; gọi `submit_agent_task` → bridge spawn provider (thường claude) → `task_wait` lặp. Như thiết kế v1 (§4.1 v1: async tools vì deadline 120s).

### MODE 2 — Claude-driven (MVP, Phase 1)
Claude Code (interactive, trên máy này hoặc remote) thêm bridge làm **MCP server** (`claude mcp add --transport http agent-bridge http://127.0.0.1:8750/mcp`). Bridge exposing các tool để Claude **tham vấn Codex độc lập**:
- `ask_openai(prompt, workspace?)` — spawn codex provider, async như mọi task.
- `request_independent_review(diff_or_evidence_ref)` — Codex **tự đọc** evidence (không chỉ đọc summary của Claude).
- `get_agent_task_status/result`, `send_agent_message` (thêm lượt vào conversation Codex).

Kiểm soát: token bridge riêng cho hướng này (Linh tạo khi `claude mcp add`); recursion depth 1 (Claude trong bridge không được gọi lại bridge).

### MODE 3 — Orchestrator-driven (Phase 2)
Một workflow engine deterministic trong bridge (Python, mô phỏng kiểu Workflow: fan-out + verify) điều phối claude + codex headless không cần browser. Job định nghĩa bằng YAML (bước, provider, điều kiện). Dùng cho: nightly cross-review, batch task. Cùng task queue + audit.

## 6. Giao diện MCP tool (hai chiều, dùng chung)

| Tool | Hướng | Ghi chú |
|---|---|---|
| `bridge_info` | cả hai | phiên bản, providers, giới hạn, budgets còn lại |
| `workspace_list` | cả hai | allowlist + mô tả |
| `conversation_create(provider, workspace)` | cả hai | trả handle |
| `ask_claude(conversation_id, prompt)` | ChatGPT→Claude, Orchestrator | async, `readOnlyHint:false` |
| `ask_openai(conversation_id, prompt)` | Claude→Codex, Orchestrator | async, `readOnlyHint:false` |
| `submit_agent_task(provider, prompt, workspace, parent_task_id?)` | Orchestrator | general hóa của task_start |
| `send_agent_message(conversation_id, message)` | cả hai | thêm lượt vào conversation đang sống |
| `get_agent_conversation(conversation_id, since?)` | cả hai | lịch sử hội thoại đã redact |
| `get_agent_task_status(task_id)` | cả hai | không chờ |
| `get_agent_task_result(task_id, offset?)` | cả hai | output cap 50 KB/lần |
| `task_wait(task_id, max_wait_s≤25)` | cả hai | long-poll bounded |
| `task_cancel(task_id)` | cả hai | kill cây tiến trình |
| `request_independent_review(evidence_ref, focus?)` | cả hai | spawn provider **khác** với provider đã làm việc; reviewer đọc evidence trực tiếp |
| `get_workspace_evidence(evidence_ref, path?)` | cả hai | đọc read-only file/đoạn output đã được bridge ghi vào evidence store |

**Evidence store**: mọi output của task + diff (Phase 3) được bridge ghi vào `var/evidence/<task_id>/` (redact sẵn). Reviewer (Claude hay Codex) đọc evidence **qua** provider sandbox với workspace bind read-only `var/evidence` — không bao giờ chỉ dựa vào textual summary của agent implement. Đây là "independent review" của amendment: review độc lập = độc lập cả *nguồn dữ liệu*.

## 7. Chống vòng lặp (loop prevention)

- `parent_task_id`: mọi task sinh từ lời một agent khác mang quan hệ cha-con; **độ sâu đệ quy tối đa 2** (mặc định; config).
- **Max rounds** mỗi cặp hội thoại: 10 lượt rồi buộc chốt (`completion_criteria` do caller khai báo ở `submit_agent_task`; thiếu → bridge từ chối).
- **Max duration** mỗi task: 30 phút (claude) / 15 phút (codex); tổng workflow orchestrator: 2 h.
- **Budgets**: `--max-budget-usd` cho claude (đo #O2), usage tokens từ JSONL codex quy đổi; budget ngày tổng (default 5 USD tương đương), khi cạn → 402-like `isError` "budget exhausted".
- **Human escalation**: khi hai agent bất đồng quá N=3 rounds review mà không hội tụ, orchestrator dừng và tạo entry `escalation` trong audit + thông báo Telegram cho Linh. Không tự tie-break bằng cách thêm vòng.
- Không provider nào trong bridge được gọi bridge (recursion depth 1 tại entrance).

## 8. An toàn thực thi (giữ nguyên v1, cộng thêm)

1. **bwrap** (một lớp) cho claude provider: như v1 §4.4 — không bind secret, HOME riêng, `--unshare-net` + proxy allow-list.
2. **Codex sandbox riêng** (Landlock của `--sandbox read-only`) + `CODEX_HOME` riêng + `-C <workspace>`; Phase 3+ bọc tiếp bằng bwrap với allow-list egress OpenAI (#O7 đo trước).
3. **`--restricted`** cho claude; **`--sandbox read-only`** cho codex; không `--dangerously-bypass-*` nào.
4. Evidence store đọc read-only qua mọi provider; write chỉ do bridge.
5. Redaction output (pattern `oat0`, `sk-ant`, `sk-`, `-----BEGIN`) trước khi evidence ghi và trước khi trả tool.

Threat model cập nhật ở `docs/threat-model.md` (T11–T15 mới: agent-to-agent injection, vòng lặp chi phí, evidence poisoning, provider drift).

## 9. Compatibility gate (ChatGPT Web)

Trước khi làm MODE 1: (a) xác nhận plan Business có write-tool; (b) đo era MCP thật của ChatGPT + `Authorization` header qua tunnel (#O1, #O4, #O5). **Nếu gate fail → hệ thống vẫn đầy đủ qua MODE 2 + MODE 3.** Tunnel không phải điều kiện tiên quyết của Phase 1/2 nữa — chỉ của MODE 1.

## 10. Thứ tự thực thi (mới theo amendment)

1. **Bước 1 — vòng lặp địa phương Claude ↔ Codex trên homelab (không tunnel, không ChatGPT Web)**: bridge MVP + MODE 2 (claude mcp add). Nghiệm thu: Claude Code tham vấn Codex một câu hỏi code, đọc evidence độc lập, xong trong 5 phút.
2. **Bước 2 — cổng MCP dùng chung hoàn thiện**: dual-era, MODE 3 orchestrator, loop prevention đầy đủ, audit, budgets.
3. **Bước 3 — ChatGPT Web (MODE 1)**: khi tunnel + plan Business + compatibility gate xong.

(Các phase v1 1→4 map vào: Phase 1 = bước 1, Phase 2 = bước 2, Phase 4 = bước 3; Phase 3 IMPLEMENT giữ nguyên vị trí sau bước 2.)

## 11. Những gì bridge KHÔNG làm (giới hạn cứng, giữ nguyên v1 + thêm)

- Không `--dangerously-skip-permissions` / `--dangerously-bypass-approvals-and-sandbox` — bao giờ, không cờ.
- Không push/merge/SSH/infrastructure/prod — commit local trong worktree là tối đa (Phase IMPLEMENT).
- Không tool "bash" trực tiếp cho client; shell chỉ qua provider sandbox.
- Không trả credential/key/secret qua output (redaction).
- Không cho AI tự duyệt (approval) thao tác đặc quyền của chính nó.
- IMPLEMENT mặc định tắt, bật bằng config file trên máy.
- **Không** tự mediatk bất đồng giữa hai agent quá budget — escalate con người.

## 12. Câu hỏi còn mở (cho Linh)

1. ~~Plan ChatGPT~~ → Business (đã chốt).
2. Tunnel: Linh tự tạo theo `docs/tunnel-setup.md` (không còn chặn bước 1).
3. ~~Token Claude~~ → đã có.
4. ~~Máy~~ → máy dev này.
5. **Mới**: Codex dùng ChatGPT auth của Linh (như đang chạy `codex` tương tác) — đồng ý dùng cho bridge provider? (Cũng là subscription của Linh; codex usage tính vào quota ChatGPT.)

## 13. Việc đo còn nợ

- #O1 `Authorization` header qua tunnel (khi có tunnel).
- #O2 `--max-budget-usd` hiệu lực thật.
- #O3 `--max-turns` enforce.
- #O4 era MCP của ChatGPT.
- #O5 `Origin` header từ tunnel.
- #O6 SDK `mcp` 2.3.0 dual-era.
- **#O7 endpoint egress của Codex với ChatGPT auth** (proxy allow-list cần thêm gì) — đo trước khi bọc Codex trong bwrap.
- **#O8 `codex exec resume` trong CODEX_HOME riêng** — isolation session như claude.

## 14. Nguồn

`docs/research/2026-12-08-*.md` (5 file verbatim) + đo Codex CLI 2026-12-08 trên máy (PONG, đọc architecture.md đúng, JSONL events, --output-last-message, resume, o4-mini 400).
