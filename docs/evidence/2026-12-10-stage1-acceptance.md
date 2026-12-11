# Nghiệm thu chặng 1 trên ChatGPT (bản trống)

Tệp này ghi kết quả chạy thật của chặng 1 (duyệt bằng mã sáu số, mỗi lần duyệt một run, run dừng để hỏi Linh rồi
chạy nối tiếp) trên workspace `poc1`, nhánh `feat/stage1-approve-and-ask`. Các dòng đạt/không đạt tương ứng nằm ở
`docs/acceptance-criteria.md`, mục "Chặng 1". Chưa có kết quả nào: mọi ô bên dưới để trống cho tới khi Linh và agent
chạy từng dòng; đừng điền suy đoán. Ngày chạy và bản gateway đã chạy: _(điền khi chạy)_.

## M10: hộp thoại của `approve_plan` trên ChatGPT

Giao một việc cho `poc1` với tiêu chí dài khoảng 3.000 ký tự, rồi xem hộp thoại ChatGPT hiện ra cho `approve_plan`.

| Điều cần ghi | Thấy gì |
|---|---|
| Hộp thoại có hiện ra ở mọi lần gọi `approve_plan` không | |
| Hộp thoại có hiện trọn mục tiêu và tiêu chí không | |
| Hộp thoại có hiện đủ 17 tham số của `approve_arguments` không | |
| Tiêu chí dài có bị cắt hoặc ẩn không | |
| Có ô "nhớ lựa chọn" (hoặc tương tự) không | |

Nếu hỏng thì làm lối lùi của spec (mục 9, M10) trước các bước sau, và ghi ở đây.

## Các dòng nghiệm thu

| # | Mã run | Trạng thái | Đã thấy gì |
|---|---|---|---|
| H1 | | | |
| H2 | | | |
| H3 | | | |
| H4 | | | |
| H22 | | | |
| H5 | | | |
| Review Focus 1 (khởi động lại gateway giữa lúc duyệt và lúc gọi lại) | | | |
| H23 | | | |
| H31 | | | |
| H24 | | | |
| H27 | | | |
| H18, H30 | | | |
| H26 | | | |
| H19 | | | |
| H25 (một ca thật: nối tiếp một run chưa từng hỏi) | | | |

## Sửa lời giao việc trong lúc nghiệm thu

Nếu người làm không hỏi khi lẽ ra phải hỏi, hoặc hỏi việc tự tra được (M15), ghi từng lần sửa `ASK_RULE` ở đây
(ngày, sửa gì, kết quả thử lại). Chưa có lần nào.
