# Plan — Bước 1: Vòng lặp cộng tác Claude ↔ Codex trên homelab (không tunnel)

Ngày: 2026-12-08 (v2, theo amendment "Bidirectional Multi-Agent Gateway") · Issue: workspace#521

## Mục tiêu nghiệm thu (bước 1)

Claude Code (interactive, máy này) thêm bridge làm MCP server → gọi `ask_openai` → Codex headless (`--sandbox read-only`) trả lời **dựa trên file workspace thật** (đọc qua evidence/workspace, không chỉ summary) → Claude đọc kết quả qua `get_agent_task_result`. Toàn bộ chạy local, không tunnel, không ChatGPT Web. Một vòng hỏi-đáp + một vòng independent review (Claude implement→Codex review đọc evidence) xong trong < 5 phút mỗi vòng.

## Việc (thứ tự)

1. **Khung repo**: `pyproject.toml` (uv, Python 3.11, deps `mcp`, `uvicorn`, `pydantic`), `src/agent_bridge/`, `config/config.example.yaml` (providers, workspaces allowlist, budgets, `implement_enabled: false`).
2. **MCP server minimal (modern era)** — đo trước SDK #O6; nếu SDK đủ dùng thẳng, không thì lớp ASGI. **Phase này chỉ cần client Claude Code** (nói modern era), không cần dual-era.
3. **Auth**: token bridge cho hướng Claude→bridge (`claude mcp add` mang header). Constant-time so sánh, 401.
4. **SQLite** (`var/bridge.db`): `task`, `conversation`, `audit`, `evidence` (ref, sha256, path, created). WAL.
5. **Codex provider** (`providers/codex.py`): spawn `codex exec --sandbox read-only --json --ephemeral -C <workspace> --output-last-message <tmpfile>` với `CODEX_HOME` riêng mỗi conversation (#O8 đo song song). Parse JSONL: `thread.started` → session_id (map vào conversation), `item.completed` → agent_message/cout, `turn.completed` → usage tokens. Kill = process kill. Redact + cap trước khi lưu.
6. **Claude provider** (`providers/claude.py`): chuyển harnas bwrap đã đo (exp/run_net.py) thành module; `CLAUDE_CODE_OAUTH_TOKEN` từ `~/.config/chalicelab/agent-bridge-oauth-token`; HOME riêng; egress chỉ api.anthropic.com. (Bước 1 chỉ cần cho independent-review-demo; ask_claude là bước 2.)
7. **Evidence store**: bridge ghi output/diff vào `var/evidence/<task_id>/` + sha256; `request_independent_review` spawn provider khác, bind `var/evidence/<ref>` read-only làm workspace phụ.
8. **Tools (Phase này)**: `bridge_info`, `workspace_list`, `conversation_create(provider, workspace)`, `ask_openai`, `submit_agent_task`, `send_agent_message`, `get_agent_conversation`, `get_agent_task_status/result`, `task_wait`, `task_cancel`, `request_independent_review`, `get_workspace_evidence`. Loop prevention: depth ≤ 2, rounds ≤ 10, budget ngày 5 USD-tđ.
9. **Tests pytest**: codex provider parse JSONL (fixture thật đã đo), sandbox read-only không write, depth limit, budget cạn, redaction, evidence hash, handle TTL. Sandbox/net test chạy thật.
10. **Nghiệm thu đo thật**: (a) `claude mcp add agent-bridge` rồi trong session Claude hỏi Codex về `docs/architecture.md`; (b) Claude viết một đoạn note → `request_independent_review` → Codex đọc file note (evidence) và chấm; kết quả về đúng, không leak token pattern.

## Bước 2 (sau khi bước 1 xanh)

- Dual-era MCP (khi cần client khác), `ask_claude`, orchestrator (MODE 3) YAML workflow, budgets per-provider, metrics, systemd units (bridge + sau này tunnel).

## Bước 3 (MODE 1 — ChatGPT Web)

- Tunnel theo `tunnel-setup.md` (Linh), compatibility gate #O1/#O4/#O5, plugin ChatGPT.

## Định nghĩa xong bước 1

- `pytest` xanh (kể cả test bwrap/net thật).
- Hai vòng nghiệm thu ở việc 10 chạy từ Claude Code interactive, audit log đầy đủ, chi phí codex + claude ghi vào `audit`.
- Issue workspace#521 comment evidence + Linh duyệt.
