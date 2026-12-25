# Nghiệm thu chặng 4 (mức giao `merge` và nút Gộp)

Bảng tiêu chí: `docs/acceptance-criteria.md`, mục "Chặng 4". Ở đây chỉ ghi mã run, số PR, commit, thời điểm, số đếm và
có/không (repo công khai).

Mã đã cài: `c2fa788` cho H15. Bản đó còn chờ Codex soát PR trên GitHub rồi mới gửi nút; Linh bỏ luật này ngay sau H15
(25/12/2026), vì người soát trong run đã đọc đúng commit đó.

## H15: Một dòng tài liệu, mức `merge`

Đạt, 25/12/2026 (giờ Việt Nam).

- Run `wf-20261225-063652-5af0`, hai repo, một vòng soát, `approved`. `chalicelab-workspace`: PR #571, một commit thêm
  một tệp. `chalicelab-quant`: không đổi, không có PR.
- Commit đã soát `1799b192ec`; commit gộp `d713904f06`; kết quả ghi đúng hai commit đó và `merged_by: bridge`.
- Duyệt kế hoạch 13:36:45, chốt 13:39:39, cầu nối gọi Codex 13:43:32, Codex trả lời sạch 13:45:05, có nút 13:45:37,
  Linh bấm 13:45:51, GitHub gộp 13:45:55.
- Có nút trước khi Codex trả lời: không (đúng luật của bản này).

## H34: Bấm Gộp hai lần liền trên repo có CI

Chưa chạy.

Ghi khi chạy:

- mã run; số PR; commit đã soát; commit đã gộp
- lúc run được chốt, lúc CI xanh, lúc có nút, lúc bấm lần một và lần hai, lúc gộp
- số lần gộp; lời trả lời của lần bấm thứ hai

## H35: Tệp nằm trong `never`

Chưa chạy.

Ghi khi chạy:

- mã run; số PR; commit đã soát
- lúc tin Telegram tới, lúc Linh đóng PR
- có nút không (có/không); tin có nêu đúng đường dẫn không (có/không)

## H36: CI đỏ, rồi lượt nối tiếp sửa

Chưa chạy.

Ghi khi chạy:

- mã run đầu và mã run nối tiếp; số PR; commit đã soát và commit đã gộp
- lúc tin CI đỏ tới, lúc duyệt lượt nối tiếp, lúc CI xanh, lúc có nút, lúc gộp

## H37: Bỏ khoá `merge` sau khi có nút

Chưa chạy.

Ghi khi chạy:

- mã run; số PR; commit đã soát
- lúc có nút, lúc sửa cấu hình, lúc bấm
- PR có bị gộp không (có/không); lời trả lời của lần bấm

## H38: Bấm lúc gateway tắt

Chưa chạy.

Ghi khi chạy:

- mã run; số PR; commit đã soát; commit đã gộp
- lúc có nút, lúc tắt, lúc bấm lần một, lúc bật, lúc bấm lại, lúc gộp
- lời trả lời của lần bấm lúc máy chưa nghe
