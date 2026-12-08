# Plan Phase 1 — MVP read-only

Ngày: 2026-12-08 · Issue: workspace#521 · Trước 条 kiện: Linh duyệt `architecture.md` + trả lời câu hỏi §8 (plan ChatGPT, tunnel, token, máy).

## Mục tiêu nghiệm thu

ChatGPT (hoặc curl làm client thử) gọi `task_start` với một câu hỏi về một repo trong allowlist → Claude Code chạy trong bwrap (ANALYZE, read-only, net chỉ api.anthropic.com) → kết quả đọc lại được qua `task_wait`/`task_output`. Không ghi gì ngoài `var/`.

## Việc (thứ tự)

1. **Khung repo**: `pyproject.toml` (uv, Python 3.11, deps: `mcp`, `uvicorn`, `pydantic`), `src/agent_bridge/`, cấu trúc `config/config.example.yaml` (allowlist workspaces, rate limit, caps, `implement_enabled: false`).
2. **Bảng MCP dual-era**: đo trước SDK `mcp` 2.3.0 (việc #O6) — nếu SDK đủ thì dùng thẳng; nếu không, viết lớp ASGI phân era (legacy: initialize/session-header; modern: header validation + `server/discover`). Test bằng 2 client giả.
3. **Auth + Origin**: bearer constant-time, 401; Origin allowlist khi có (đợi #O5 để chốt danh sách).
4. **SQLite schema** (`task`, `conversation`, `audit`) + WAL + migration tay đơn giản (một hàm `init_db`).
5. **Worker**: thread pool 4, spawn bwrap (tái dùng harnas đã đo trong exp — chuyển `exp/run_net.py` thành module `agent_bridge/sandbox.py`), parse stream-json, cap output, redaction, kill-tree khi cancel/timeout.
6. **9 tool** như architecture §4.7, outputSchema nhỏ, `structuredContent`.
7. **Tests**: pytest — sandbox deny (đọc /etc/passwd bị chặn), egress deny, kill, handle TTL, dual-era handshake, cap, redaction.
8. **systemd**: `chalice-bridge.service` (hardening như T5) chạy dưới user thường trước, `DynamicUser` sau khi ổn.
9. **Tunnel thử nghiệm**: ngrok hoặc tunnel thật (#O1/#O4/#O5 đo tại đây) — chỉ khi Linh đã duyệt tunnel.
10. **Nghiệm thu**: task end-to-end từ curl, rồi từ ChatGPT (nếu có tunnel), audit log đủ dòng.

## Định nghĩa xong

- `pytest` xanh; test sandbox + egress chạy thật (không mock bwrap).
- Một turn ANALYZE 3–10 phút hoàn tất qua ≥ 3 lần `task_wait`, kết quả về ChatGPT/curl đúng cap, không leak token pattern.
- Issue workspace#521 cập nhật evidence + Linh duyệt.
