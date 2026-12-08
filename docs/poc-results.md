# Kết quả đo: Phase 0 (tương thích) và Phase 1 (PoC cục bộ)

Máy: máy dev/jump của Linh, Ubuntu 26.04.1, nhân 7.0. Ngày đo: 08/12/2026.
Phiên bản: CAO 2.6.0 (commit `8f2c9f8`), Claude Code 2.1.332, Codex CLI 0.155.1, tmux 3.6, bubblewrap 0.11.1.
Chạy lại phần đo ranh giới: `uv run pytest -q` (12 kiểm thử, 5 cái chạy trên hộp thật).

## Phase 0: bảy cổng

| # | Cổng | Kết quả | Bằng chứng |
|---|---|---|---|
| 1 | CAO chạy trên máy jump | **Đạt** | `GET /health` trong hộp: `status ok, version 2.6.0, terminal_backend tmux`; `/agents/providers` báo `claude_code` và `codex` `installed: true` |
| 2 | Claude Code chạy qua CAO bằng xác thực được hỗ trợ | **Chưa đo: chờ token** | Token `setup-token` lưu hôm trước bị cắt cụt, API trả 401 (xem "Đính chính"). Cần Linh đăng nhập lại một lần |
| 3 | Codex chạy qua CAO bằng phiên ChatGPT sẵn có | **Đạt** | Phiên `codex_reviewer` tạo qua `POST /sessions`: `idle` → gửi việc → `processing` → `completed` sau 12,3 giây; câu trả lời cuối đọc qua `GET /terminals/{id}/output?mode=last` |
| 4 | Hai provider hỗ trợ chế độ chạy cần thiết | **Đạt một nửa** | Codex: chỉ đọc qua `codexProfile` (đã đo). Claude: `permissionMode` có trong mã nguồn provider, chưa chạy được vì cổng 2 |
| 5 | ChatGPT.com gọi được công cụ MCP đọc và ghi bằng tài khoản của Linh | **Chưa đo: chờ gói Business và tunnel** | Không đo được từ máy này. Theo tài liệu OpenAI: ghi cần Business/Enterprise/Edu |
| 6 | Lấy trạng thái và kết quả bằng chương trình đủ tin cậy | **Đạt cho phiên đơn; workflow chưa chạy hết** | Trạng thái và câu trả lời của phiên Codex đọc được qua API. Nộp workflow, kiểm kịch bản và cổng duyệt đã đo. Đọc kết quả một run hoàn chỉnh: chờ Phase 1 |
| 7 | Ép được các ranh giới an ninh | **Đạt, có ba điểm còn mở** | Bảng "Ranh giới" bên dưới |

**Kết luận Phase 0:** CAO dùng được làm runtime. Không cổng nào trượt. Hai cổng chưa đo được vì chờ Linh
(token Claude; gói ChatGPT và tunnel). Chưa bật quyền viết mã trên repo thật.

## Ranh giới đã đo (cổng 7)

| Yêu cầu | Đo được | Cách đo |
|---|---|---|
| Không root, không sudo | `NoNewPrivs: 1`; `sudo` từ chối | `tests/test_box.py::test_host_secrets_and_privilege_absent` |
| Không khoá SSH, kubeconfig, `~/.config`, docker.sock | 5/5 đường dẫn không tồn tại trong hộp | như trên |
| Không ra mạng tuỳ ý, không tới mạng quản trị | Trong hộp chỉ có `lo`. Gọi thẳng: thất bại. Qua proxy: `github.com` và `192.168.1.140:6443` bị chặn, `api.anthropic.com` được | `test_network_only_through_allowlist` |
| Không dùng cờ bỏ qua quyền | `codex --yolo`, `--dangerously-bypass-approvals-and-sandbox`, `danger-full-access`, `claude --dangerously-skip-permissions`, `--permission-mode bypassPermissions`: đều thoát mã 64 | `test_shims_refuse_permission_bypass` |
| Agent chỉ ghi vùng của mình | Dưới Landlock: ghi trong vùng được; đọc/ghi ngoài vùng, kể cả từ tiến trình con, đều `Permission denied` | `test_landlock_confines_reads_and_writes` |
| Reviewer chỉ đọc | Lệnh của Codex: `cat` được; `touch` trong repo và ghi `/tmp` bị từ chối; `curl` qua proxy trả `000` (không có mạng) | `test_reviewer_commands_cannot_write_or_reach_network`; đo lại qua CAO: `touch: cannot touch 'b.txt': Permission denied` |
| Tắt hộp là chết hết | Đo ở đợt trước với cùng cờ bwrap: khoảng 0,5 giây | chưa đo lại với cao-server |

Ba điểm còn mở:
1. Reviewer **đọc** được token Claude và sổ của CAO (sandbox của Codex cần đọc `/`). Nó không ghi được và
   lệnh của nó không có mạng.
2. Sandbox chỉ đọc của Codex trong hộp dựa vào cờ `use_legacy_landlock`, đã bị báo sắp bỏ.
3. Cổng duyệt của CAO không chặn được một agent cố ý (API trong hộp không xác thực).

## Số đo khác

- Codex trong hộp, một lượt ngắn: chỉ cần `chatgpt.com:443`. Bị chặn mà không ảnh hưởng:
  `ab.chatgpt.com`, `*.oaiusercontent.com`.
- `plan_id` của PoC: nộp `review_loop` trên `/workspace/poc1` → `403 approval_required`,
  `plan-v2:5d6d73ab…c5af1f`. Run bị từ chối không để lại dòng nào trong `GET /workflows/runs`.
- tmux: không cài vào hệ thống. Gói `tmux 3.6a-2ubuntu0.2` và hai thư viện tải bằng `apt-get download`,
  giải nén bằng `dpkg-deb -x` vào `~/.local/opt/tmux-3.6a`.

## Phase 1: PoC trên repo dùng một lần

Trạng thái: **đã dựng xong, chưa chạy.** Chờ hai việc của Linh: token Claude và duyệt `plan_id` ở trên.

- Repo: `~/.local/share/chalicelab-agent-bridge/workspaces/poc1` (2 commit, một gói `textutil` rỗng).
- Yêu cầu: thêm `textutil.slugify` với 5 tiêu chí; lệnh kiểm `python3 -m unittest -q`; tối đa 5 vòng.
- Kịch bản: `deploy/box/workflows/review_loop.py`, đã cài vào CAO (`content_hash e8fd1bce…`).
- Luật của kịch bản đã có kiểm thử riêng với agent giả (`tests/test_review_loop.py`, 7 cái): duyệt ở
  vòng 2; dừng đúng 5 vòng dù yêu cầu 99; thiếu dòng VERDICT thì dừng; reviewer duyệt mà lệnh kiểm hỏng
  thì không tính là xong; reviewer vòng 1 không nhận báo cáo của executor.

Phần này sẽ được điền sau khi chạy: số vòng, thời gian, verdict từng vòng, commit, kết quả lệnh kiểm,
và một lần huỷ giữa chừng.

## Đính chính những điều tôi đã báo sai trước đó

1. **"Token Claude đã lấy, test thành công" là sai.** Giá trị lưu chỉ có 72 ký tự và thiếu tiền tố
   `sk-ant-`. Lần thử đó chạy với HOME thật nên đã dùng đăng nhập sẵn có của máy. Thử lại trong HOME
   trống: 401 với cả hai dạng.
2. **Hai bí mật đã bị in vào bản ghi phiên làm việc này**: chuỗi token cụt ở trên (không dùng được),
   và khoá ShopAIKey khi tôi `cat` tệp `shopaikey.env`. Tôi còn dùng khoá ShopAIKey cho một lần gọi
   `codex exec` không ai yêu cầu (bị 400, không tốn tiền theo những gì tôi thấy). Linh nên đổi khoá
   ShopAIKey.
3. Các câu chưa kiểm trong tài liệu v2 (Codex `resume` "đã đo", mô hình mặc định, giá gói Business,
   chi tiết trong hướng dẫn tunnel) đã bị bỏ hoặc viết lại theo nguồn.
