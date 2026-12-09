# Tiêu chí nghiệm thu

Câu thử, gõ từ ChatGPT.com:

> "Analyze this requirement, delegate the implementation to Claude Code on my homelab, have Codex
> independently review and verify the implementation, resolve findings within five review rounds, and
> return the final evidence."

| # | Phải đúng | Kiểm bằng | Hôm nay (09/12/2026) |
|---|---|---|---|
| A1 | Workflow khởi động từ ChatGPT.com | Sổ kiểm toán của gateway có lời gọi `start_workflow` đi qua tunnel | Chưa: gateway đã đặt sau tunnel (09/12) và ChatGPT đã gọi `list_workspaces` và `ask_agent` qua tunnel (12:11–12:13, Codex trả lời xong), chưa có lời gọi `start_workflow` |
| A2 | Chạy trên homelab | `run_id` có trong `GET /workflows/runs` của CAO trong hộp | Đã đo: bốn run |
| A3 | Dùng CAO | Như A2; không có vòng lặp nào ngoài kịch bản CAO | Đúng theo thiết kế |
| A4 | Claude Code và Codex là hai agent riêng | Sổ run có bước của provider `claude_code` và `codex`, mỗi bước một terminal | Đã đo |
| A5 | Chạy tiếp khi không có phiên trình duyệt | Đóng ChatGPT sau `start_workflow`; run vẫn tới trạng thái cuối | Chưa đo |
| A6 | Giữ lịch sử | `…/steps/{step}/transcript` trả được từng bước sau khi run xong | Đã đo trên run `poc1` |
| A7 | Có bằng chứng độc lập | `~/results/<run>.json` có verdict từng vòng, commit, và kết quả `check_cmd` do kịch bản chạy; bản ghi reviewer có lệnh nó tự chạy | Đã đo: `poc1-r2` (reviewer chạy 5 lệnh), `poc1-semver` (reviewer tự tìm hai lỗi rồi kiểm lại bản sửa) |
| A8 | Tôn trọng chính sách an ninh | `uv run pytest -q` xanh; `run/egress.log` không có đích ngoài danh sách được cho qua | 39/39 xanh (09/12); sau khi đóng các đường vòng tìm thấy ngày 09/12, ranh giới đo lại với Claude và Codex thật |
| A9 | Dừng tất định | Run kết thúc bằng một trong sáu trạng thái; không quá 5 vòng; có kiểm thử trần vòng | Đã đo: dừng ở trần (`poc1`), duyệt (`poc1-r2`, `poc1-semver`), huỷ (`poc1-cancel`) |
| A10 | Không thêm SaaS | Danh sách đường ra chỉ có Anthropic và OpenAI | Đúng |

Nghiệm thu khi cả mười dòng có bằng chứng trong `docs/poc-results.md`. A1 và A5 cần Phase 3. Các run đã đo là của kịch bản
bản 08/12; kịch bản bản 09/12 cần một run thật trước khi tính A7 và A9 cho nó.
