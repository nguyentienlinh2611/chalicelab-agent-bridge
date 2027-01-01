# Kế hoạch triển khai

Thay `docs/plan-phase1.md` (kế hoạch cho gateway tự viết vòng lặp, đã bỏ). Mỗi phase chỉ bắt đầu khi phase
trước có bằng chứng trong `docs/poc-results.md`.

## Phase 0: tương thích — xong, cả bảy cổng đạt (08/12)

- [x] Đọc mã nguồn và tài liệu CAO ở một commit cố định (`docs/cao-integration.md`).
- [x] Cài CAO, tmux vào thư mục người dùng; dựng hộp; đo ranh giới.
- [x] Codex qua CAO bằng phiên ChatGPT sẵn có, chỉ đọc.
- [x] Claude qua CAO bằng token `setup-token` mới (08/12).
- [x] **ChatGPT gọi được công cụ đọc và công cụ ghi** qua tunnel, bằng máy chủ thử `probe.py` (08/12;
      `docs/poc-results.md`, mục "Cổng 5").

## Phase 1: PoC cục bộ — xong (bốn run)

- [x] Hai profile, kịch bản `review_loop`, repo dùng một lần `poc1`, kiểm thử luật.
- [x] Linh duyệt chạy PoC (08/12).
- [x] Chạy trọn run: `poc1` (dừng ở trần 5 vòng), `poc1-r2` (được duyệt ở vòng 1).
- [x] Một run có vòng sửa thực chất: `poc1-semver` (reviewer bắt hai lỗi thật, executor sửa, reviewer kiểm
      lại, duyệt ở vòng 2).
- [x] Huỷ giữa chừng (`poc1-cancel`); dừng ở trần vòng (`poc1`, ngoài ý muốn nhưng đúng luật).
- [x] Đo lại T7, T8 với Claude thật.

## Phase 2: gateway — xong, thử cục bộ (08/12)

- [x] Máy chủ MCP (`mcp` SDK 2.3, `MCPServer`) với 11 công cụ: `src/agent_bridge/gateway.py`.
- [x] Danh sách workspace trong `gateway.json`: tên, `check_cmd`, hạn mỗi bước, có cho chạy workflow không.
- [x] Sổ kiểm toán mỗi lời gọi; nối `redact.py`; cắt và phân trang chữ trả về.
- [x] Kiểm thử (`tests/test_gateway.py`, 9 cái): đúng 11 công cụ và nhãn chỉ-đọc; đường dẫn và symlink
      thoát khỏi workspace bị từ chối; `alternates` trỏ sang repo khác không đọc được; ref giả bị từ chối;
      không công cụ nào tới được route duyệt; tin nhắn chỉ tới phiên hỏi-đáp. Đã cố ý phá từng luật để xem
      kiểm thử có đỏ không.
- [x] Thử bằng một client MCP thật (stdio) với CAO thật, trên các run của Phase 1.

Đổi so với kế hoạch ban đầu:

- **stdio, không phải HTTP trên `127.0.0.1` kèm Bearer.** Một cổng TCP trên loopback thì mọi tiến trình của
  máy gọi được, phải thêm xác thực. Đường nối ở Phase 3 là unix socket (quyền tệp), không cần cả hai.
- **Đọc repo trong sandbox**, không chỉ kiểm đường dẫn: xem `docs/architecture.md`.
- Chưa đo: trả lời dưới 120 giây khi CAO chậm (các hạn trong code: 30 giây mỗi lời gọi CAO, 90 giây khi
  mở phiên, 20 giây mỗi lệnh đọc repo).

## Soát an ninh trước Phase 3 — xong (09/12)

- [x] Soát độc lập `gateway.py` và `tunnel.py`; sửa hết các điểm nêu ra.
- [x] Đóng các đường vòng quanh Landlock của agent: tmux (seccomp cấm socket unix), API của CAO (luật TCP của
      Landlock, socket trao bằng fd), lệnh kiểm và `git` chạy ngoài Landlock, `run/` nằm trong hộp.
- [x] Repo không mang được cấu hình Codex và `AGENTS.md` vào phiên reviewer.
- [x] Luật `escalated:head_moved`.
- [x] Đo lại với Claude và Codex thật qua CAO; 39 kiểm thử; gỡ thử từng lớp bảo vệ (28 lần, đều đỏ).
- [x] Một run thật với kịch bản mới: `wf-20261209-052209-4e60`, Linh duyệt kế hoạch trên máy, ChatGPT khởi động, `approved` ở
      vòng 1/3 sau 154 giây (`docs/poc-results.md`).

## Phase 3: nối ChatGPT.com — đã bật 09/12; run đầu từ ChatGPT đã xong, còn đo A5

1. [x] Linh: gói Business, tunnel, khoá chạy (`docs/tunnel-setup.md`); cổng 5 đã đo bằng máy chủ thử.
2. [x] Gateway nghe MCP (HTTP, không giữ phiên) trên unix socket quyền 600 (`gateway serve`);
   `deploy/tunnel.py up gateway` chạy gateway ngoài hộp và cho `tunnel-client` nối vào socket đó, `up probe` giữ
   máy chủ thử. Đo cục bộ: từ trong hộp tunnel gọi được `tools/list` và `list_workspaces` qua socket.
   Đo 09/12 với `tunnel-client` thật: nó nhận cờ `unix-socket=` và khởi tạo phiên MCP với gateway.
3. [x] Linh duyệt việc đặt gateway sau tunnel, chỉ cho `poc1` (09/12). Hộp CAO và `tunnel.py up gateway` bật
   lúc 11:06 giờ Việt Nam; `control-plane` của tunnel báo `ok`.
4. Chạy câu nghiệm thu ở `docs/acceptance-criteria.md` từ ChatGPT.com, đóng trình duyệt giữa chừng. Linh
   duyệt kế hoạch trên máy bằng `python -m agent_bridge.gateway approve <mã>`.
   Đã làm 09/12, trừ phần đóng trình duyệt: ChatGPT gọi `start_workflow`, Linh duyệt, run `wf-20261209-052209-4e60` tới
   `approved`, ChatGPT đọc kết quả và bằng chứng. Còn lại: một run nữa, đóng trình duyệt sau `start_workflow` (A5).

## Phase 4: an ninh và độ bền

- [x] Chặn agent gọi API của CAO (xong 09/12, T20 trong `docs/threat-model.md`).
- Reviewer còn đọc được token Claude, phiên ChatGPT và sổ CAO; `/tmp` dùng chung trong hộp (rủi ro còn lại
  số 1 và 2).
- `codex login` riêng trong hộp; phương án khi cờ Landlock cũ của Codex bị bỏ.
- Người dùng hệ thống riêng hoặc VM riêng cho hộp (cần Linh duyệt vì đụng quyền quản trị).
- Dịch vụ systemd mức người dùng cho hộp, gateway, tunnel; khởi động lại sau khi máy tắt; dọn log.
- Quy trình đưa repo thật vào hộp không kèm remote ghi được, và lấy kết quả ra cho người xem.

## Phase 5: workflow theo lĩnh vực

Kỹ thuật phần mềm, nghiên cứu kiến trúc, review mã, nghiên cứu định lượng, kỹ thuật dữ liệu. Mỗi cái là một
kịch bản cùng khuôn với `review_loop.py`, thêm profile nếu cần. Chưa bắt đầu.

## Phê duyệt theo phạm vi — mới có phần xem trước (AB-AUTO-1, 01/01/2027)

- [x] Preview chỉ đọc, mặc định từ chối: `policy-preview` (`docs/architecture.md`, "Xem trước chính sách phê duyệt"). Mọi kế
      hoạch vẫn cần đúng lượt duyệt như trước; số lần bấm Duyệt chưa giảm.

Phần cưỡng chế là việc riêng, chưa bắt đầu và chưa hứa. Mỗi bước cần chủ sở hữu quyết riêng, theo thứ tự:

1. **Grant thật của chủ sở hữu.** Cách ghi grant mà người làm `host` không giả được (nó chạy cùng tài khoản, nên tệp trong
   `STATE` không đủ), ai phân loại chữ của kế hoạch, kho grant, số `revision` hiện hành, thu hồi có hiệu lực ngay.
2. **Chạy bóng.** Ghi kết quả preview cạnh lượt duyệt thật của người, so hai bên một thời gian. Không đổi luồng nào.
3. **Đường được hỗ trợ tới CAO.** Kiểm chứng CAO có cách chính thức cho một chính sách của chủ sở hữu hay không. Mỗi kế hoạch
   vẫn cần lượt duyệt của chính nó. Không có cách đó thì dừng ở bước 2; không đi vòng cổng duyệt, không dùng lại lượt duyệt
   của kế hoạch khác.
4. **Cưỡng chế và bật.** Kiểm lại mọi điều kiện trong khoá ngay trước lúc nộp, trừ ngân sách nguyên tử, báo Telegram mỗi lần
   dùng, công tắc tắt. Mặc định tắt.

Thao tác được bảo vệ (gộp, deploy, production, bí mật, giao dịch thật) luôn hỏi lại ở mọi bước trên.
