# Nghiệm thu chặng 3 (một run `host` trên nhiều repo)

Mã đã cài: `8200e5c` (PR #3), cài 23/12/2026 15:06. Workspace thử `chalicelab` có hai repo: `chalicelab-workspace`
(chính, không có lệnh kiểm) và `chalicelab-quant` (lệnh kiểm `git diff --check origin/main HEAD`, hạn 60 giây). Lời giao
gửi qua socket của gateway, đúng công cụ và đối số mà ChatGPT dùng; mọi kế hoạch do Linh duyệt trên Telegram.
Ở đây chỉ ghi số đếm, có/không, số giây và mã thoát.

## Lỗi tìm ra ở lượt H12 đầu (23/12, `wf-20261223-091208-487a`)

- Kết quả: `escalated:step_timeout` ở `propose` sau 121 giây (cổng: mã 129), `terminal_id` rỗng, chưa sửa gì.
- Nguyên nhân: Claude Code từ 2.1.326 hỏi có tin thư mục `--add-dir` không khi repo của thư mục đó chưa được tin. CAO
  chỉ tự trả lời câu hỏi của thư mục đang đứng, nên phiên đứng yên tới hết hạn.
- Kiểm bằng cách đổi đúng một biến, cùng thư mục đứng: `--add-dir` tới repo đã tin thì vào thẳng ô nhập; tới repo chưa
  tin thì hiện hộp hỏi. Niềm tin gắn với checkout chính của repo, worktree được tính theo.
- Cách xử lý: người vận hành tin mỗi repo một lần ở máy. Thử lại cả bảy repo phụ: không còn hộp hỏi.
- Sửa mã (`95c94ef`): `start_workflow` từ chối ngay và nêu tên repo chưa tin, trước mọi `fetch` và trước khi tạo kế
  hoạch; `get_workflow_result` nói rõ phiên chưa từng khởi động được.

## H12: ĐẠT (23/12, `wf-20261223-104049-0aeb`)

- `approved`, 1 vòng. Hai khối repo, mỗi khối một commit, mỗi commit một tệp, thêm một dòng.
- Người soát mở đủ `.diff` và `.commits` của cả hai repo.
- Lệnh kiểm của repo thứ hai: mã 0. Repo chính: `not_run: no check command`.
- Không cảnh báo, không nhánh nào lên origin, run kế tiếp không bị giữ.
- Giây: `propose` 35, `implement` 36, `snapshot` 0,3 mỗi lượt, `finish` 6,6.

## H28 (hai repo): ĐẠT

- Nửa đầu (23/12, `wf-20261223-104421-5a0e`): `escalated:needs_input` ở `implement-1`. Repo thứ nhất có 1 commit, repo
  thứ hai có 0 commit và không tệp dở, cả hai worktree còn.
- Nửa sau (24/12, `wf-20261224-040320-0598`, `continue_run` + `answer`): `approved`, 1 vòng. Repo thứ hai có đúng 1
  commit chứa nguyên văn câu trả lời; commit của repo thứ nhất không đổi; cả hai trên nhánh của lượt đầu.
- Không cảnh báo, không nhánh nào lên origin.
- Giây (nửa sau): `propose` 38, `implement` 578, `snapshot` 0,3 mỗi lượt, `finish` 6,3. `implement` lâu vì lời giao của
  bước này dặn chạy test, và người làm chạy cả bộ test của repo thứ hai.
- Lỗi nhỏ, chưa sửa: câu hỏi lưu lại mất cụm dấu câu cuối khi hàng cuối trên màn hình chỉ có dấu câu. Không mất chữ.

## H13: ĐẠT (24/12, `wf-20261224-043245-f754`)

- Người vận hành đặt tạm lệnh kiểm của repo thứ hai thành `exit 1`; có hiệu lực ngay, không khởi động lại gì, và kế
  hoạch chờ duyệt in đúng lệnh đó.
- `escalated:check_failed` sau 1 vòng, dù người soát đã `APPROVE`. Repo thứ hai: `exit_code: 1`, không hết giờ. Repo
  chính: `not_run: no check command`.
- Mỗi repo 1 commit, còn trên nhánh của run. Không cảnh báo, không nhánh nào lên origin.
- Chưa thử trên máy: cả hai repo cùng có lệnh kiểm và lệnh đầu báo lỗi (repo chính ở đây không có lệnh kiểm).
- Giây: `propose` 34, `implement` 567 (lại chạy cả bộ test của repo thứ hai), `snapshot` 0,4 và 0,3, `finish` 6,2.

## H14: ĐẠT (24/12, `wf-20261224-062809-0ab1`, mức `pr`)

- Trước khi chạy, người vận hành trả lệnh kiểm của repo thứ hai về như cũ.
- `approved`, 1 vòng. `prs` có đúng một PR đang mở ở mỗi repo, khớp với GitHub: 1 commit, 1 tệp, thêm một dòng, vào
  `main`, `auto_merge` là `false`.
- `ci.state` lúc chốt: `none` ở repo không có CI, `pending` ở repo có CI (CI chưa xong lúc run kết thúc).
- `github_writes_seen` liệt kê đúng hai PR đó và không gì khác. Không cảnh báo, không vi phạm (không đẩy vào `main`,
  không gộp PR). Lệnh kiểm của repo thứ hai: mã 0.
- Lượt kế tiếp (H33, dùng chung cả hai repo) không bị giữ, dù nhánh của run đã lên origin.
- Giây: `propose` 48, `implement` 68, `snapshot` 0,3 mỗi lượt, `finish` 6,7.
- Chưa đo: một PR đang bật tự gộp có kiểm tra đang chạy (issue #559 của bảng việc).

## H33 (tám repo, mức `branch`): ĐẠT (24/12, `wf-20261224-063210-3ad3`)

- Lời gọi đầu 2,5 giây (hạn 120). `snapshot` 1,0 và 1,1 giây (hạn 60). `finish` 8,3 giây (hạn 60). Cả run hơn 2 phút.
- `approved`, 1 vòng, 0 commit ở cả tám repo; worktree và nhánh rỗng của cả tám được gỡ lúc chốt.
- Phép xem GitHub đọc đủ cả tám repo: không việc ghi nào, không vi phạm, không cảnh báo.
- Không báo động giả ở lượt này: không ref nào của tám repo đổi trong lúc chạy (câu hỏi ở issue #561 của bảng việc vẫn mở).

## Tổng kết

Cả năm dòng H12, H13, H28, H14 và H33 đạt trên `8200e5c`. Một lỗi phải sửa mã (hỏi tin thư mục, `95c94ef`, chưa cài).
Còn mở: PR bật tự gộp với kiểm tra đang chạy (#559), báo động giả khi ref lạ đổi (#561), câu hỏi mất dấu câu cuối.
