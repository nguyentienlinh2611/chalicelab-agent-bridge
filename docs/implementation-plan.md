# Kế hoạch triển khai

Thay `docs/plan-phase1.md` (kế hoạch cho gateway tự viết vòng lặp, đã bỏ). Mỗi phase chỉ bắt đầu khi phase
trước có bằng chứng trong `docs/poc-results.md`.

## Phase 0: tương thích — sáu cổng đạt, cổng 5 chờ Linh

- [x] Đọc mã nguồn và tài liệu CAO ở một commit cố định (`docs/cao-integration.md`).
- [x] Cài CAO, tmux vào thư mục người dùng; dựng hộp; đo ranh giới.
- [x] Codex qua CAO bằng phiên ChatGPT sẵn có, chỉ đọc.
- [x] Claude qua CAO bằng token `setup-token` mới (08/12).
- [ ] **ChatGPT gọi được công cụ ghi** — đo bằng máy chủ thử `probe.py` sau tunnel, trước khi viết gateway.
      08/12: tunnel đã dựng, `tunnel-client` chạy trong hộp riêng, nhưng OpenAI trả 401 vì thiếu mã tổ chức;
      chờ Linh thêm dòng `org-...` vào tệp bí mật (`docs/tunnel-setup.md`).

## Phase 1: PoC cục bộ — xong (bốn run)

- [x] Hai profile, kịch bản `review_loop`, repo dùng một lần `poc1`, kiểm thử luật.
- [x] Linh duyệt chạy PoC (08/12).
- [x] Chạy trọn run: `poc1` (dừng ở trần 5 vòng), `poc1-r2` (được duyệt ở vòng 1).
- [x] Một run có vòng sửa thực chất: `poc1-semver` (reviewer bắt hai lỗi thật, executor sửa, reviewer kiểm
      lại, duyệt ở vòng 2).
- [x] Huỷ giữa chừng (`poc1-cancel`); dừng ở trần vòng (`poc1`, ngoài ý muốn nhưng đúng luật).
- [x] Đo lại T7, T8 với Claude thật.

## Phase 2: gateway

1. Máy chủ MCP (`mcp` SDK 2.x, `MCPServer`, streamable HTTP, nghe `127.0.0.1`) với 11 công cụ ở
   `docs/architecture.md`. Mỗi công cụ là vài dòng quanh `agent_bridge.cao.call`.
2. Danh sách workspace trong một tệp cấu hình: tên → đường dẫn trong hộp, `check_cmd`, có cho ghi không.
3. Xác thực Bearer cho gateway; sổ kiểm toán mỗi lần gọi công cụ; nối `redact.py`; cắt và phân trang chữ trả về.
4. Kiểm thử: đường dẫn thoát khỏi workspace bị từ chối; không có công cụ nào tới được route duyệt, cài
   profile, tạo kịch bản; trả lời dưới 120 giây khi CAO chậm.
5. Thử bằng một client MCP cục bộ trước khi đụng tới ChatGPT.

## Phase 3: nối ChatGPT.com

1. Linh: gói Business, tạo tunnel, cất `CONTROL_PLANE_TUNNEL_ID` và khoá chạy (`docs/tunnel-setup.md`).
2. Chạy `tunnel-client` trỏ vào gateway (cổng 5 đã đo ở Phase 0 bằng máy chủ thử).
3. Chạy câu nghiệm thu ở `docs/acceptance-criteria.md` từ ChatGPT.com, đóng trình duyệt giữa chừng.

## Phase 4: an ninh và độ bền

- Chặn agent gọi API của CAO (rủi ro còn lại số 2 trong `docs/threat-model.md`).
- `codex login` riêng trong hộp; phương án khi cờ Landlock cũ của Codex bị bỏ.
- Người dùng hệ thống riêng hoặc VM riêng cho hộp (cần Linh duyệt vì đụng quyền quản trị).
- Dịch vụ systemd mức người dùng cho hộp, gateway, tunnel; khởi động lại sau khi máy tắt; dọn log.
- Quy trình đưa repo thật vào hộp không kèm remote ghi được, và lấy kết quả ra cho người xem.

## Phase 5: workflow theo lĩnh vực

Kỹ thuật phần mềm, nghiên cứu kiến trúc, review mã, nghiên cứu định lượng, kỹ thuật dữ liệu. Mỗi cái là một
kịch bản cùng khuôn với `review_loop.py`, thêm profile nếu cần. Chưa bắt đầu.
