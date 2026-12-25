# Nghiệm thu chặng 4 (mức giao `merge` và nút Gộp)

Bảng tiêu chí: `docs/acceptance-criteria.md`, mục "Chặng 4". Ở đây chỉ ghi mã run, số PR, commit, thời điểm, số đếm và
có/không (repo công khai).

Mã đã cài: `c2fa788` cho H15, `a897e1b` từ H34 (cài 25/12/2026 17:09). Bản đầu còn chờ Codex soát PR trên GitHub rồi mới
gửi nút; Linh bỏ luật này ngay sau H15, vì người soát trong run đã đọc đúng commit đó.

## H15: Một dòng tài liệu, mức `merge`

Đạt, 25/12/2026 (giờ Việt Nam).

- Run `wf-20261225-063652-5af0`, hai repo, một vòng soát, `approved`. `chalicelab-workspace`: PR #571, một commit thêm
  một tệp. `chalicelab-quant`: không đổi, không có PR.
- Commit đã soát `1799b192ec`; commit gộp `d713904f06`; kết quả ghi đúng hai commit đó và `merged_by: bridge`.
- Duyệt kế hoạch 13:36:45, chốt 13:39:39, cầu nối gọi Codex 13:43:32, Codex trả lời sạch 13:45:05, có nút 13:45:37,
  Linh bấm 13:45:51, GitHub gộp 13:45:55.
- Có nút trước khi Codex trả lời: không (đúng luật của bản này).

## H34: Bấm Gộp hai lần liền trên repo có CI

Đạt, 25/12/2026 (giờ Việt Nam).

- Run `wf-20261225-101026-754c`, một vòng soát, `approved`. `chalicelab-quant`: PR #13, một commit thêm một dòng vào
  `README.md`. `chalicelab-workspace`: không đổi, không có PR.
- Commit đã soát `fb3aa7b3f8`; commit gộp `4919c2bcf1`; kết quả ghi đúng hai commit đó và `merged_by: bridge`.
- Run chốt 17:22:03. CI: job đầu xanh 17:35:03, job sau xanh 17:36:11. Có nút 17:36:50, sau khi cả hai job xanh; không
  có nút trong khe giữa hai job. PR không có lượt soát nào trên GitHub.
- Bấm ba lần: 17:36:56 (`merged`, GitHub gộp 17:37:00), 17:37:04 và 17:37:06 (đều `already`). Đúng một commit gộp trên
  `main`.

## H35: Tệp nằm trong `never`

Đạt, 25/12/2026 (giờ Việt Nam).

- Run `wf-20261225-102246-7255`, một vòng soát, `approved`. `chalicelab-workspace`: PR #573, một commit sửa đúng một dòng
  trong `AGENTS.md`. `chalicelab-quant`: không đổi, không có PR.
- Commit đã soát `5d12c0672b`.
- Run chốt 17:25:23, cầu nối báo 17:25:28 với đúng một lý do `forbidden_path`; tin Telegram nêu đúng `AGENTS.md`.
- Có nút: không. PR đóng lúc 17:28:56, không gộp (agent đóng hộ theo lời Linh).

## H36: CI đỏ, rồi lượt nối tiếp sửa

Đạt, 25/12/2026 (giờ Việt Nam).

- Run đầu `wf-20261225-102723-ea75`, `chalicelab-quant` PR #14, commit đã soát `02a9d3187f`: một tệp test cố ý sai định
  dạng. CI đỏ 17:29:39, đúng ở bước Ruff format. Run chốt 17:30:20, cầu nối báo 17:30:38 với đúng một lý do `ci_failed`;
  tin Telegram nêu đúng phép kiểm hỏng. Không có nút.
- Lượt nối tiếp `wf-20261225-103422-0fc5`: câu trả lời của Linh được chuyển nguyên văn, Linh duyệt kế hoạch mới
  17:34:11, một vòng soát, `approved`, chốt 17:47:10. Cùng nhánh, cùng PR #14, commit đã soát `52cceb4e42`.
- CI: job đầu xanh 18:04:15, job sau xanh 18:05:25, có nút 18:05:41.
- Linh bấm **Không gộp** 18:06:06: `declined`, PR vẫn mở, không có commit gộp. Tệp thử không đáng giữ trong repo.
- Lượt nối tiếp thay commit cũ bằng force-push lên nhánh của chính run, không thêm commit thứ hai: tiêu chí của run đầu
  đòi "đúng một commit" và lượt nối tiếp giữ nguyên tiêu chí. Người làm tự nêu việc này trong ghi chú của run. Lời giao có
  thể phải nối tiếp thì không nên đếm commit.

## H37: Bỏ khoá `merge` sau khi có nút

Đạt, 25/12/2026 (giờ Việt Nam).

- Run `wf-20261225-104803-d91e`, một vòng soát, `approved`. `chalicelab-workspace`: PR #574, một commit. `chalicelab-quant`:
  không đổi, không có PR.
- Commit đã soát `73799e1033`.
- Có nút 17:52:01, sửa cấu hình 17:52:22, bấm 17:52:25, cầu nối trả lời `gone`.
- PR có bị gộp không: không, PR vẫn mở ở đúng commit đó.
- Lần sửa cấu hình đầu (17:50:30) sớm hơn nút: repo không còn khoá `merge` nên không có nút; trả khoá lại 17:51:44 thì nút
  tới sau 17 giây, không phải khởi động lại gì.

## H38: Bấm lúc gateway tắt

Đạt, 25/12/2026 (giờ Việt Nam). Dùng lại PR #574 của H37 sau khi trả khoá `merge`.

- Run `wf-20261225-104803-d91e`; commit đã soát `73799e1033`; commit gộp `cfd08887c3`; `merged_by: bridge`.
- Trả khoá 17:53:33, nút mới 17:54:07, tắt gateway 17:54:14, Linh bấm lần một lúc gateway đang tắt, bật lại 17:57:25.
- Lần bấm lúc tắt được nhận 17:57:26 và trả lời `stale`: không gộp, PR vẫn mở.
- Bấm lại 17:57:47 (`merged`), GitHub gộp 17:57:51.
