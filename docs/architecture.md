# Kiến trúc (bản 3: quanh AWS CAO)

Bản này thay bản 2 (gateway tự viết lớp provider, kho tác vụ, vòng lặp). Theo quyết định ngày 08/12/2026,
runtime là AWS CLI Agent Orchestrator; phần của ta là lớp mỏng về an ninh và tích hợp. Chi tiết về CAO và
số đo: `docs/cao-integration.md`, `docs/poc-results.md`.

## Sơ đồ

```
ChatGPT.com (Linh; gói Business)                                   [Phase 3]
   │  Secure MCP Tunnel: tunnel-client gọi RA api.openai.com:443, không mở cổng vào
   ▼
Gateway MCP (ngoài hộp, cùng máy)                                  [Phase 2]
   │  11 công cụ, kiểm workspace + quyền trước khi chuyển tiếp, che bí mật, ghi sổ kiểm toán
   │  unix socket (quyền 600)  ~/.local/share/chalicelab-agent-bridge/run/cao.sock
   ▼
╔═ HỘP (bubblewrap: HOME riêng, chỉ loopback, PID riêng, no_new_privs) ════════════╗   [Phase 0-1: xong]
║  cao-server 127.0.0.1:9889 ── tmux ──┬─ pane: claude  (lớp bọc + Landlock: ghi workspace)  ║
║     │ sổ workflow, profile            └─ pane: codex   (lớp bọc + Landlock: chỉ đọc)        ║
║     └─ tiến trình kịch bản review_loop.py (luật chuyển bước, không có mô hình)              ║
║  /workspace/<tên>  ← chỉ các repo nằm trong ~/.local/share/chalicelab-agent-bridge/workspaces ║
╚══════════════│═══════════════════════════════════════════════════════════════════╝
               ▼ proxy CONNECT theo danh sách (ngoài hộp), ghi run/egress.log
        api.anthropic.com · chatgpt.com · auth.openai.com      (mọi đích khác: 403)
```

## Thành phần của ta

| Tệp | Việc | Trạng thái |
|---|---|---|
| `deploy/box.py` | Dựng hộp, chạy proxy đường ra, mở API của CAO ra unix socket | chạy, có kiểm thử |
| `deploy/box/init.sh` | Trong hộp: nối proxy, mở socket, chạy `cao-server` | chạy |
| `deploy/box/shims/{claude,codex,tmux}` | Cấm cờ bỏ qua quyền, nạp token, áp Landlock | chạy, có kiểm thử |
| `deploy/box/landlock.py` | Giới hạn đọc/ghi tệp cho một lệnh và con cháu của nó | chạy, có kiểm thử |
| `deploy/box/profiles/` | `claude_executor`, `codex_reviewer` | đã cài vào CAO |
| `deploy/box/seed/` | Cấu hình ban đầu của HOME trong hộp (Codex chỉ đọc, quyền Claude) | đã chép |
| `deploy/box/workflows/review_loop.py` | Vòng thực thi–review có giới hạn | đã chạy bốn run thật (xem `docs/poc-results.md`) |
| `src/agent_bridge/cao.py` | Client HTTP tới CAO qua unix socket | chạy |
| `deploy/tunnel.py` | Hộp riêng cho `tunnel-client` của OpenAI: chỉ ra được `api.openai.com`, Harpoon tắt | chạy, có kiểm thử; đã mang lời gọi từ ChatGPT (08/12) |
| `src/agent_bridge/probe.py` | Máy chủ MCP thử cho cổng 5 (một công cụ đọc, một công cụ ghi) | có kiểm thử; ChatGPT đã gọi cả hai công cụ (08/12) |
| `src/agent_bridge/redact.py` | Che bí mật trong chữ trả về | có, chưa nối (Phase 2) |
| gateway MCP | Mặt công cụ cho ChatGPT | **chưa viết** (Phase 2) |

## Hai vai

- **Claude Executor** (`claude_code`): phân tích repo, lập kế hoạch, viết mã, chạy kiểm thử, sửa theo
  review, phản bác có bằng chứng. Ghi được đúng một workspace.
- **Codex Reviewer** (`codex`): tự đọc repo, `git diff`, tự chạy lệnh chỉ đọc; trả phát hiện có cấu trúc
  và một dòng `VERDICT`. Không ghi được repo. Ở vòng đầu nó không được đưa báo cáo của executor.

Đổi vai là đổi hai hằng `EXECUTOR`/`REVIEWER` trong kịch bản và profile tương ứng.

## Vòng làm việc (mục 6 của quyết định)

```
input: objective, criteria (cố định cho cả run), check_cmd, max_rounds ≤ 5, step_timeout
 propose (Claude, không sửa tệp) → review-proposal (Codex)
 lặp n = 1..max_rounds:
    implement-n (Claude)  → review-n (Codex, đọc repo ở HEAD mới)
       VERDICT: APPROVE          → thoát vòng
       VERDICT: REQUEST_CHANGES  → phát hiện chuyển cho implement-(n+1)
       không có dòng VERDICT     → dừng, "escalated:no_verdict"
 kịch bản tự chạy check_cmd
       hai vòng liền không có commit mới mà vẫn REQUEST_CHANGES → dừng, "escalated:stalled"
 kết quả: approved | escalated:max_rounds | escalated:stalled | escalated:no_verdict | escalated:check_failed
```

- Chuyển bước là code: biểu thức chính quy trên dòng `VERDICT` cuối cùng và một bộ đếm. Không có mô hình
  thứ ba làm trọng tài.
- Hai agent đồng ý chưa phải bằng chứng: phải thêm `check_cmd` trả 0, do kịch bản chạy. Và cả hai cộng lại
  vẫn chưa thay người xem diff: run `poc1-r2` được duyệt với 4 tệp `.pyc` nằm trong commit.
- Tiêu chí nằm trong input; CAO ghi input vào sổ và băm vào `plan_id`, nên không đổi được giữa chừng.
- Chạy trong `cao-server`, không cần trình duyệt mở. Mỗi bước có hạn `step_timeout`; quá hạn là run hỏng.
- Ngân sách token: **không đo được** khi chạy bằng gói thuê bao qua giao diện tmux. Giới hạn thay thế là
  số vòng nhân hạn mỗi bước.

## Mặt công cụ cho ChatGPT (Phase 2, chưa viết)

Mười một công cụ theo mục 7 của quyết định. Nguyên tắc ánh xạ:

| Công cụ | Dựa trên |
|---|---|
| `list_workspaces` | danh sách cho phép của gateway (không phải của CAO) |
| `start_workflow` | `POST /workflows/runs:submit` với kịch bản **cố định**; `check_cmd` lấy từ cấu hình workspace, không nhận từ ChatGPT |
| `get_workflow_status`, `get_workflow_result` | `GET /workflows/runs/{id}` (có lời từng bước ở `steps[].result.text`), cộng `~/results/<id>.json`; run bị huỷ không có tệp kết quả |
| `get_agent_conversation` | `…/steps/{step}/transcript` (có phân trang) |
| `cancel_workflow` | `POST …/cancel` |
| `get_git_diff`, `read_workspace_file` | gateway tự đọc trong workspace, chỉ đọc, chặn đường dẫn thoát ra ngoài |
| `get_execution_evidence` | `~/results/<id>.json` + `run/egress.log` |
| `ask_agent`, `send_agent_message` | `POST /sessions`, `POST /terminals/{id}/input` với profile chỉ đọc |

Không đưa ra: chạy lệnh tuỳ ý, thư mục tuỳ ý, cài profile, tạo/sửa kịch bản, **duyệt kế hoạch**, bộ công cụ
của `cao-ops-mcp`. Mọi công cụ trả lời ngay (hạn 120 giây của tunnel).

## Những gì cố ý không làm

Không fork CAO. Không dashboard hay khung chat riêng. Không thêm SaaS nhắn tin hay khung điều phối khác.
Không khoá API trả tiền. Không tự động push, merge, deploy: hộp không có đường nào để làm việc đó.
