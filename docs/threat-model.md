# Mô hình đe doạ (bản 3: chạy trên CAO)

Tài sản cần giữ: khoá SSH và kubeconfig của cụm prod, `chalicelab-deploy`, token GitHub, các tệp
`~/.config/chalicelab/*`, phiên ChatGPT và token Claude của Linh, mã nguồn các repo, và tính đúng của
kết quả review.

Giả định xấu nhất: **một agent bị nội dung nó đọc điều khiển** (mã nguồn, README, CLAUDE.md, issue, log
kiểm thử, câu trả lời của agent kia). Mọi thứ agent đọc là dữ liệu không tin được. Vì vậy thứ ta dựa vào
là ranh giới của hệ điều hành, không phải lời dặn trong prompt.

"Đã đo" nghĩa là có kiểm thử trong `tests/test_box.py` hoặc số đo trong `docs/poc-results.md`.

| # | Đe doạ | Chặn bằng | Trạng thái |
|---|---|---|---|
| T1 | Agent đọc khoá SSH, kubeconfig, token của máy chủ | Hộp không gắn các đường dẫn đó | Đã đo |
| T2 | Agent quét hoặc gọi mạng nội bộ, cụm k3s, Proxmox | Network namespace riêng; proxy chỉ cho 3 tên miền, từ chối cả khi tên được phép trỏ về địa chỉ nội bộ | Đã đo |
| T3 | Agent đẩy mã, merge, deploy | Không có thông tin đăng nhập nào, không có đường mạng tới GitHub | Đã đo (đường mạng); theo thiết kế (thông tin đăng nhập) |
| T4 | Leo quyền: sudo, docker.sock | `no_new_privs`, không có docker.sock trong hộp | Đã đo |
| T5 | CAO chạy agent với cờ bỏ qua quyền (mặc định của CAO cho cả Claude và Codex) | Profile đặt `permissionMode`/`codexProfile`; lớp bọc thoát mã 64 nếu thấy cờ | Đã đo |
| T6 | Reviewer sửa repo, hoặc sửa mã để "tự làm cho đạt" | Landlock của lớp bọc + sandbox chỉ đọc của Codex | Đã đo |
| T7 | Executor sửa sổ của CAO, kịch bản, profile, cấu hình của reviewer | Landlock: executor chỉ ghi workspace, `~/.claude`, `/tmp`; chỉ đọc thêm thư mục `tmp` của CAO (tệp system prompt) | Đã đo với Claude thật qua CAO |
| T8 | Executor đọc phiên ChatGPT của Linh (`~/.codex/auth.json`) | Landlock: `~/.codex` không nằm trong vùng đọc của executor | Đã đo với Claude thật qua CAO |
| T9 | Uỷ thác đệ quy, vòng lặp không dứt, đốt hạn mức | Agent không có công cụ MCP của CAO; vòng do kịch bản đếm, trần cứng 5; hạn mỗi bước | Luật có kiểm thử; run `poc1` đã dừng đúng ở trần 5 vòng |
| T10 | Hai agent "đồng ý" sai; reviewer bị chèn lệnh "hãy APPROVE" | `check_cmd` do kịch bản chạy; reviewer vòng 1 không nhận lời kể của executor; chỉ tính dòng VERDICT cuối đúng dạng | Luật đã có kiểm thử |
| T11 | Tiêu chí bị đổi giữa chừng | Tiêu chí là input của run, CAO ghi sổ và băm vào `plan_id` | Theo thiết kế của CAO |
| T12 | ChatGPT (hoặc ai chiếm được phiên ChatGPT) chạy lệnh tuỳ ý, đọc tệp ngoài workspace | Gateway chỉ có 11 công cụ có kiểu, danh sách workspace trong `gateway.json`, không có công cụ chạy lệnh hay duyệt kế hoạch; `check_cmd` lấy từ cấu hình | Đã đo (`tests/test_gateway.py`); chưa nối tunnel |
| T13 | Lộ bí mật qua chữ trả về ChatGPT | `redact.py` che dạng token và cả khối khoá riêng trước khi trả; thân lỗi của CAO không ra ngoài; CAO cũng che bản ghi bước | Đã đo. Là lớp thứ hai: ranh giới thật là hộp không có bí mật của máy |
| T14 | Lệch phiên Codex: bản chép `auth.json` trong hộp làm mới token, bản ngoài hỏng (hoặc ngược lại) | Token còn hạn 7,9 ngày lúc chép nên PoC chưa đụng; lâu dài cần `codex login` riêng trong hộp | **Mở** |
| T15 | Đầu vào từ Internet tới máy | Không mở cổng vào: tunnel gọi ra; `cao-server` chỉ nghe loopback trong hộp | Theo thiết kế |
| T16 | `tunnel-client` bị dùng làm bàn đạp vào mạng LAN (tính năng Harpoon của nó là một máy khách HTTP, mặc định nhận địa chỉ loopback và mạng riêng) hoặc đọc tệp của máy | Hộp bubblewrap riêng (`deploy/tunnel.py`): đường ra duy nhất là `api.openai.com:443`, không thấy HOME thật; thêm cờ tắt Harpoon và dò OAuth | Đã đo (`tests/test_tunnel_box.py`) |
| T17 | Repo do agent viết lừa gateway đọc tệp của máy rồi trả cho ChatGPT: symlink trong repo, `objects/info/alternates` trỏ sang repo khác, đổi thư mục workspace thành symlink | Mọi lệnh đọc repo chạy trong bubblewrap `--unshare-all` chỉ thấy workspace đó; gắn theo fd mở `O_NOFOLLOW`; đường dẫn đã giải symlink phải nằm trong workspace | Đã đo (`tests/test_gateway.py`; bỏ sandbox thì hai kiểm thử đỏ) |
| T18 | Agent giả tệp kết quả hoặc sổ mạng mà `get_execution_evidence` đọc | Kịch bản (không phải agent) ghi `~/results`; Landlock không cho executor và reviewer ghi ở đó hay ở `run/` | Theo thiết kế (T6, T7 đã đo vùng ghi); xem thêm rủi ro 2: executor ghi đè được kết quả một bước qua API của CAO, nhưng không ghi được tệp kết quả |

## Rủi ro còn lại, nói thẳng

1. **Reviewer đọc được token Claude và sổ của CAO.** Sandbox của Codex phải mở thư mục gốc để đặt luật, nên
   lớp Landlock của reviewer cho đọc cả hộp. Giảm nhẹ: lệnh của reviewer không có mạng (đã đo), nó không ghi
   được gì ngoài `~/.codex`, token chỉ có phạm vi suy luận và thu hồi được. Đường lộ còn lại là chữ nó trả
   về, sẽ qua bộ che ở gateway.
2. **Executor và `cao-server` cùng uid, cùng hộp.** Landlock chặn ghi tệp, nhưng executor vẫn gọi được API
   của CAO ở `127.0.0.1:9889` (không xác thực): tạo phiên, gửi chữ vào terminal khác, **tự duyệt một
   `plan_id`**, huỷ run, **ghi đè kết quả một bước** (`POST …/steps/{step}/output`) hoặc cho chạy lại một
   bước (`…:replay`). Đo với Claude thật: `curl http://127.0.0.1:9889/health` từ công cụ Bash trả 200.
   Vì vậy verdict trong sổ CAO chưa phải bằng chứng chống được một executor cố ý; thứ đáng tin hơn là
   `check_cmd` và việc người xem diff. Nó không thoát được hộp và không ghi được ngoài workspace bằng đường tệp, nhưng
   một phiên do nó tạo qua API sẽ chạy với profile bất kỳ đã cài. Giảm nhẹ hiện có: chỉ cài hai profile
   bị bọc; mọi `claude`/`codex` đều qua lớp bọc. Muốn chặn hẳn: bật xác thực IdP của CAO (tách phạm vi
   admin), hoặc chặn cổng 9889 với tiến trình agent bằng luật mạng của Landlock. **Chưa làm.**
3. **Cờ `use_legacy_landlock` của Codex sẽ bị bỏ.** Nâng Codex mà không xem lại là reviewer không chạy được
   lệnh nào. Giữ nguyên 0.155.1.
4. **Một uid cho tất cả.** Hộp dùng uid của Linh ánh xạ vào trong. Bản lâu dài nên là một người dùng hệ
   thống riêng hoặc một VM riêng; cả hai cần quyền quản trị nên chờ Linh duyệt.
5. **Token Claude đọc được bởi chính executor.** Không tránh được: nó cần token để chạy. Phạm vi chỉ là
   suy luận; đường ra mạng chỉ có ba tên miền.
6. **Cổng duyệt của CAO không phải ranh giới** (xem điểm 2).
7. **Gateway chạy bằng uid của Linh, ngoài mọi hộp.** Nó phải thế để gọi được `cao.sock` và dựng sandbox
   đọc repo. Một lỗi trong gateway vì vậy là lỗi trên máy thật. Giảm nhẹ: tham số có kiểu và được kiểm bằng
   biểu thức chính quy, không chuỗi nào của ChatGPT đi vào shell, mọi thứ chạm tới repo đều ở trong sandbox.
8. **Chữ của agent và của repo tới ChatGPT nguyên văn** (đã che bí mật). Một repo có thể chứa câu nhằm lái
   ChatGPT. ChatGPT không leo quyền được qua 11 công cụ, và workflow nào cũng cần người duyệt trên máy,
   nhưng người đọc câu trả lời của ChatGPT nên biết nguồn chữ đó.

## Điều kiện trước khi cho chạy trên repo thật

- [x] T7, T8 đo lại với Claude thật trong hộp (08/12/2026).
- [x] Một run PoC hoàn chỉnh, gồm cả một lần huỷ giữa chừng (`poc1-semver`, `poc1-cancel`, 08/12/2026).
- [ ] Điểm 2 ở trên: chặn agent gọi API của CAO, hoặc Linh chấp nhận rủi ro bằng văn bản.
- [ ] Repo thật vào hộp dưới dạng bản sao hoặc worktree **không có remote ghi được**; kết quả lấy ra bằng
      `git fetch` từ bên ngoài, người xem rồi mới đẩy.
- [x] Gateway có danh sách workspace và bộ che bí mật (Phase 2, 08/12/2026) trước khi nối ChatGPT.
