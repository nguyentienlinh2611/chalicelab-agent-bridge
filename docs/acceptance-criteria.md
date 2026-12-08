# Tiêu chí nghiệm thu

Câu thử, gõ từ ChatGPT.com:

> "Analyze this requirement, delegate the implementation to Claude Code on my homelab, have Codex
> independently review and verify the implementation, resolve findings within five review rounds, and
> return the final evidence."

| # | Phải đúng | Kiểm bằng | Hôm nay (08/12/2026) |
|---|---|---|---|
| A1 | Workflow khởi động từ ChatGPT.com | Sổ kiểm toán của gateway có lời gọi `start_workflow` đi qua tunnel | Chưa: chưa có gateway, chưa có tunnel |
| A2 | Chạy trên homelab | `run_id` có trong `GET /workflows/runs` của CAO trong hộp | Nộp run đã đo; chưa chạy hết |
| A3 | Dùng CAO | Như A2; không có vòng lặp nào ngoài kịch bản CAO | Đúng theo thiết kế |
| A4 | Claude Code và Codex là hai agent riêng | Sổ run có bước của provider `claude_code` và `codex`, mỗi bước một terminal | Codex: đã đo. Claude: chờ token |
| A5 | Chạy tiếp khi không có phiên trình duyệt | Đóng ChatGPT sau `start_workflow`; run vẫn tới trạng thái cuối | Chưa đo |
| A6 | Giữ lịch sử | `…/steps/{step}/transcript` trả được từng bước sau khi run xong | Route có; chưa đo trên run thật |
| A7 | Có bằng chứng độc lập | `~/results/<run>.json` có verdict từng vòng, commit, và kết quả `check_cmd` do kịch bản chạy | Luật đã có kiểm thử |
| A8 | Tôn trọng chính sách an ninh | `uv run pytest -q` xanh; `run/egress.log` không có đích ngoài danh sách được cho qua | 12/12 xanh |
| A9 | Dừng tất định | Run kết thúc bằng một trong bốn trạng thái; không quá 5 vòng; có kiểm thử trần vòng | Luật đã có kiểm thử |
| A10 | Không thêm SaaS | Danh sách đường ra chỉ có Anthropic và OpenAI | Đúng |

Nghiệm thu khi cả mười dòng có bằng chứng trong `docs/poc-results.md`. A1 và A5 cần Phase 3.
