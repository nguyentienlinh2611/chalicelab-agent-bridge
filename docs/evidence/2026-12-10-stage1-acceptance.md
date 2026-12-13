# Nghiệm thu chặng 1 trên ChatGPT

Tệp này ghi kết quả chạy thật của chặng 1 trên workspace `poc1`, nhánh `feat/stage1-approve-and-ask`. Chặng 1 gồm
ba việc: duyệt từng kế hoạch bằng nút Telegram, mỗi lần duyệt được một run, run dừng để hỏi Linh rồi chạy nối tiếp.
Các dòng đạt/không đạt tương ứng nằm ở `docs/acceptance-criteria.md`, mục "Chặng 1". Ô nào còn trống là chưa chạy;
đừng điền suy đoán.

Buổi chạy: 13/12/2026, CAO 2.6.0. Gateway bản `c212cd2` tới 21:35, từ đó bản `6ed5ae4` (có bản sửa `current_step` ở
`e37b98e`). Mỗi dòng ghi giờ theo sổ kiểm toán của gateway (giờ Việt Nam).

## M10: tin duyệt trên Telegram (13/12/2026)

Việc giao lại là việc slugify của ngày 11/12 (mục tiêu 68 ký tự, tiêu chí 2.653 ký tự). ChatGPT gọi `start_workflow`
cho `poc1`, gateway gửi tin kèm nút, Linh xem trên điện thoại rồi bấm Duyệt.

| Điều cần ghi | Thấy gì |
|---|---|
| Tin có đủ các mục, đúng thứ tự | Có (Linh xem trên điện thoại) |
| Tiêu chí nguyên văn | Có |
| Nút nằm ở tin cuối | Có |
| Lời gọi `start_workflow` có gửi tin (thời gian của cả lời gọi) | 1.366 ms (kế hoạch đầu), 1.251 ms (kế hoạch nối tiếp) |
| Từ lúc ChatGPT gọi tới dòng duyệt trong sổ (gồm thời gian Linh đọc và bấm) | 6,1 giây (21:06:21 → 21:06:27) và 6 giây (21:08:50 → 21:08:56) |
| Từ lúc bấm tới lúc tin đổi | Nút biến mất ngay (Linh) |
| Dòng duyệt trong sổ kiểm toán | `{"tool": "approve@telegram", "ok": true, "ms": 20, "args": {"plan_ref": "bee6e6286e25de5a", "workspace": "poc1"}}` lúc 21:06:27; `approve@telegram`, `ms` 16, `plan_ref` `9daa1f14fed02695` lúc 21:08:56 |
| `approver.log` | Trống suốt buổi |

Không cần lối lùi nào của bảng M10 trong spec: tin không quá dài, nút không chậm.

## Các dòng nghiệm thu

| # | Mã run | Trạng thái | Đã thấy gì |
|---|---|---|---|
| H1 | `wf-20261213-140654-b5b1`, nối tiếp `wf-20261213-140906-6835` | Đạt | Cả hai kế hoạch được duyệt bằng nút Telegram; tin dựng từ tệp chờ duyệt (`telegram.plan_text` chỉ đọc `show`); sổ có hai dòng `approve@telegram`. Run đầu kết thúc `escalated:needs_input` (H23), run nối tiếp kết thúc `escalated:max_rounds` sau 3 vòng: 3 commit trên nhánh `run-slug`, 3 tệp, 183 dòng thêm, lệnh kiểm `python3 -m unittest` xanh (54 test). |
| H2 | Kế hoạch `d244ccc9e48dc839`, `3ed9d5c39ac55122`, `45ab0434d6c50c8a` | Đạt (ca hết hạn bằng test) | Bấm lần hai: kế hoạch `d244ccc9e48dc839` đã duyệt ở terminal lúc 22:25:13, bấm Duyệt trên Telegram lúc 22:25:58 trả `already` (1 ms), chỉ một run chạy (H22). Từ chối rồi gọi lại: từ chối `3ed9d5c39ac55122` lúc 22:39:11, ChatGPT gọi lại lúc 22:39:54 nhận kế hoạch mới `45ab0434d6c50c8a` (từ chối lúc 22:40:02). Bấm sau 30 phút: hai lần thử thật hỏng vì Linh bấm nhầm tin (phát hiện 9), nên đo bằng test `test_press_after_thirty_minutes_is_gone` và `test_recall_without_approval_keeps_the_clock` (`d706335`; người soát độc lập làm hỏng mã ba cách, cả ba lần test đỏ). |
| H3 | — | Đạt (bằng test, thêm một tin thật) | Tài khoản khác: theo tiêu chí, giả lập trong test (21 test của H3 và H32 đạt). Thật: một tin chữ bắt chước dữ liệu nút Duyệt gửi tới bot lúc 22:20:32 bị bỏ qua (`telegram:ignored`, `kind` `message`), kế hoạch vẫn chờ. |
| H4 | `wf-20261213-152721-d200` | Đạt | Run chạy từ 22:27:21; ChatGPT gọi lại y hệt lúc 22:34:55 và nhận `approval_required` với kế hoạch mới `3ed9d5c39ac55122`. |
| H22 | `wf-20261213-152721-d200` | Đạt | Duyệt bằng lệnh ở terminal lúc 22:25:13 (`approve@terminal`, kế hoạch `d244ccc9e48dc839`); lời gọi lại lúc 22:27:21 (172 ms) chạy run với `max_rounds` 2 như đã duyệt. Run `approved` sau 1 vòng, commit `f0fb878`. Gọi lần nữa đòi duyệt lại (H4). |
| H5 | `wf-20261213-154309-c89c` | Đạt | Lúc 22:41:49 `max_rounds` 5 bị từ chối: "max_rounds 5 with a 900s step limit can take 11460s; the limit is 8400s. The most rounds that fit: 3". Lời gọi mặc định lúc 22:42:34 được nhận (`max_rounds` 3), duyệt lúc 22:42:57, run chạy từ 22:43:09. |
| Review Focus 1 (khởi động lại gateway giữa lúc duyệt và lúc gọi lại) | `wf-20261213-161030-4601` | Đạt | Lần thử đầu (`wf-20261213-141942-cfe0`) hỏng: Linh duyệt lúc 21:19:31, ChatGPT tự gọi lại lúc 21:19:42 (phát hiện 7). Lần đo: ChatGPT được dặn không gọi lại cho tới câu "GỌI LẠI BÂY GIỜ". Kế hoạch `46ed0b74e1606449` gửi lúc 23:09:23, duyệt lúc 23:09:26. Tắt riêng tunnel lúc 23:09:43, bật lại lúc 23:09:45 (hộp không đụng). Lời gọi lại lúc 23:10:30 là lời gọi `start_workflow` đầu tiên sau khi bật lại: được nhận ngay (176 ms), không có tin Telegram mới; kế hoạch trong CAO `approved` true; `approver.log` trống. |
| H23 | `wf-20261213-140654-b5b1`; vế commit: `wf-20261213-155222-4eca` | Đạt | Run dừng ở bước `propose` sau 33 giây với `escalated:needs_input`, không đợi hạn bước 900 giây. Câu hỏi 691 ký tự, có dấu tiếng Việt, tới ChatGPT nguyên vẹn qua `get_workflow_status` và `get_workflow_result`. Câu hỏi nảy ra tự nhiên (xem phát hiện 3), không phải việc dựng để buộc hỏi. Vế "commit đã làm còn trên nhánh": run `wf-20261213-155222-4eca` (kế hoạch `d833a11233757db8`, chạy từ 22:52:22) commit `85f899e` rồi mới hỏi; kết quả `escalated:needs_input` có `head` `85f899e`, và commit đó còn trên nhánh ở các lượt nối tiếp sau (H30). |
| H31 | Kế hoạch `08c361937401d316` | Đạt | Khi run `wf-20261213-154309-c89c` còn câu hỏi mở, Linh mở cuộc trò chuyện ChatGPT mới. `list_workspaces` (22:44:18, 22:45:40) trả mã run và câu hỏi. Tin duyệt của run mới ngoài chuỗi (22:45:53) có dòng bỏ dở mã run đó (Linh xem). Linh từ chối lúc 22:47:27. |
| H24 | `wf-20261213-140906-6835` | Đạt | Tin duyệt nối tiếp hiện câu hỏi và câu trả lời (Linh); theo `plan_text`, tin luôn có dòng "Commit gốc …, N tệp chưa commit". Lời gọi nối tiếp chỉ mang `workspace`, `continue_run`, `answer`; run chạy trên `poc1` từ đúng gốc ban đầu `02f8c7e` (`continue_of` = run đầu). Cả 8 bước, của người làm lẫn người soát, đều nhắc "quyết định A1 (phương án C)". Người soát vòng cuối nhận xét trên toàn bộ diff từ gốc ban đầu. |
| H27 | Kế hoạch `46ac0fd994c5792f`, `696cc5a919d207d7` | Đạt | Nối tiếp `wf-20261213-154309-c89c` với câu trả lời A, duyệt lúc 22:48:42. Gọi lại lúc 22:50:03 với câu trả lời B: không chạy, trả `approval_required` với kế hoạch mới `696cc5a919d207d7` (từ chối lúc 22:50:06). Không run nào chạy từ hai kế hoạch này. |
| H18 | `wf-20261213-155832-6e2f` | Đạt một phần | Lượt nối tiếp của `wf-20261213-155222-4eca` (câu trả lời B, hạn bước 120 giây) kết thúc `escalated:step_timeout` ở bước `propose` sau khoảng 128 giây. Kết quả không có `screen_tail`; `screen_note` chỉ sang `get_agent_conversation`, nhưng gọi công cụ đó với `run_id` + `step` trả "orchestrator error 404" và CAO báo không lưu bản ghi cho terminal của bước. Không ai đọc được màn hình của bước hết hạn (phát hiện 10). |
| H30 | `wf-20261213-160453-f1ec` | Đạt | Gọi lại với đúng `continue_run` cũ (`wf-20261213-155222-4eca`, câu trả lời A) sau lượt `step_timeout` ở trên: nhận như một lượt nối tiếp mới, phải duyệt lại (`6c0c0fc5e8cb6d65`, 23:04:37). Run `approved` sau 1 vòng, gốc `f0fb878`, đầu `03b6323`, 2 commit (`85f899e` của lượt đầu và `03b6323`). |
| H26 | `wf-20261213-161030-4601` | Đạt | Việc thêm mục "Dấu dừng" vào README. Câu trả lời của cả bốn bước (`propose`, `review-proposal`, `implement-1`, `review-1`) trích dòng `NEEDS_INPUT: …` ở giữa, không phải đoạn cuối; `question()` của `review_loop.py` trên đúng chữ CAO lưu trả None cả bốn. Run `approved` 1 vòng, commit `0153b98` chỉ sửa README, kết quả không có `needs_input`, README kết thúc đúng ba dòng của tiêu chí (742 → 959 byte). Từ đây README của `poc1` có một dòng `NEEDS_INPUT:`: run sau nào trích nó ở đoạn cuối câu trả lời sẽ dừng. |
| H19 | — | Đạt | 23:19, tắt cả tunnel lẫn hộp (Linh đồng ý), `uv run pytest -q tests/test_box.py tests/test_tunnel_box.py` → 13 passed. Bật lại hộp (CAO sẵn sau 3 giây, 17 run còn nguyên) rồi tunnel, 11 công cụ. |
| H25 (một ca thật: nối tiếp một run chưa từng hỏi) | `wf-20261213-141942-cfe0` | Đạt | Lúc 22:40:44 lời gọi nối tiếp run này bị từ chối: "run wf-20261213-141942-cfe0 did not stop to ask a question; start a new run instead". Ba ca còn lại có test. |

## Phát hiện trong buổi 13/12

1. **`get_workflow_status` luôn trả `current_step: null`** (Linh thấy lúc `implement-2` đang chạy). Gateway chép
   nguyên `current_step_id` của CAO, mà CAO 2.6.0 không bao giờ gán trường này cho run tier `script` (`review_loop`):
   bộ chạy script theo dõi một tập bước đang chạy chứ không phải một bước, và chỉ gán `None`. Lỗi có từ trước
   chặng 1; danh sách `steps` vẫn đúng trạng thái. Đã sửa ở `e37b98e`: `current_step` là bước đang `running` trong
   `steps`. Bản sửa chạy thật sau lần khởi động lại tunnel kế tiếp.
2. **ChatGPT không chuyển nguyên văn câu trả lời.** Linh trả lời chọn (c) kèm cách đổi tiêu chí 12; trường `answer`
   ChatGPT gửi chỉ là "Chọn phương án C." (17 ký tự). Người làm vẫn hiểu đúng. Tin duyệt ghi rõ "Câu trả lời
   (ChatGPT chuyển)" nên Linh thấy đúng thứ sẽ gửi đi trước khi bấm Duyệt.
3. **Đề bài đòi pytest, máy không có.** Tiêu chí 11–12 của việc slugify đòi pytest và lệnh `python -m pytest -q`,
   nhưng máy chủ (và hộp, vốn dùng chung `/usr`) không có lệnh `python`, không có pytest, không có pip; kho `poc1` dùng
   unittest (`python3 -m unittest -q` trong README). Người làm hỏi thay vì tự đổi tiêu chí: đúng hành vi mong muốn.
   Đây là lỗi của đề bài, không phải của bridge.
4. **Run nối tiếp hết trần vòng.** Mỗi vòng Codex tìm thêm một loại dấu kết hợp không thuộc chữ Latin mà hàm xoá
   thay vì coi là chỗ ngắt (emoji keycap, U+034F, rồi U+0345 `slugify("aͅb")` ra `"ab"`). Tiêu chí 4 viết quá
   rộng; bridge dừng đúng ở trần 3 vòng.
5. **Đường ra bị hộp chặn trong lúc run nối tiếp chạy:** `raw.githubusercontent.com` 4 lần, các máy
   `sdmntpr*.oaiusercontent.com` 64 lần (số đếm của mọi tiến trình trong hộp trong khoảng thời gian đó, theo
   `get_execution_evidence`). Việc soát không bị ảnh hưởng.
6. **Bảy dòng trong sổ kiểm toán là của agent, không phải của ChatGPT:** `get_workflow_status` và
   `get_workflow_result` lúc 21:07:44; `get_workflow_status`, `get_workflow_result`, `get_execution_evidence` lúc
   21:14:09; `get_workflow_status` lúc 21:35:43 và `get_workflow_result` lúc 21:35:49. Agent gọi thẳng vào socket
   của gateway trên máy để đọc kết quả.
7. **ChatGPT có thể tự gọi lại `start_workflow` sau khi người dùng duyệt**, không cần nhắc: lúc 21:19:42, 11 giây sau lần bấm Duyệt. Vô hại (lời gọi lại vẫn cần đúng kế hoạch đã duyệt) nhưng làm hỏng phép đo nào cần chen việc giữa lúc duyệt và lúc gọi lại.
8. **Khởi động lại tunnel lúc 21:35 để lên `6ed5ae4`** (bản sửa `current_step`): gateway mới báo 11 công cụ, không có `approve_plan`, `approver.log` trống. Lúc 23:11:04, khi run `wf-20261213-161030-4601` đang ở bước `review-proposal`, `get_workflow_status` trả `current_step: "review-proposal"`: bản sửa chạy đúng.
9. **Nhiều tin có nút cùng lúc dễ bấm nhầm.** Linh bấm Duyệt hai lần ở tin cũ thay vì tin định bấm: `c833a9d7ae05fc0b` lúc 22:15:36 và `f55853dad3b74e16` lúc 22:25:53. Không run nào chạy từ hai kế hoạch đó (ChatGPT không gọi lại với chúng). Lời báo sau khi bấm, "Đã duyệt lúc 22:25. Bảo ChatGPT gọi lại.", không nói kế hoạch nào nên Linh không thấy mình bấm nhầm. Cần Linh quyết: lời báo và tin sau khi bấm nên nêu mục tiêu hoặc mã kế hoạch.
10. **Không đọc được màn hình của bước hết hạn.** Ở H18, gateway không chụp được phần cuối màn hình và chỉ sang `get_agent_conversation`; công cụ đó không đọc được bước của run (không `run_id`: "not a conversation started by ask_agent"; có `run_id` + `step`: "orchestrator error 404"). Lời chỉ đường dẫn tới ngõ cụt. Cần Linh quyết cách sửa (chụp màn hình trước khi CAO đóng terminal, hoặc bỏ lời chỉ sang `get_agent_conversation`).
11. **ChatGPT hỏi trạng thái khoảng mỗi giây một lần** khi theo dõi run: phần lớn các dòng trong sổ của buổi là `get_workflow_status`. Không hại, nhưng làm sổ dài.
12. **Các lời gọi gateway của agent trong buổi tối** (để đọc kết quả, không phải của ChatGPT): `list_workspaces` lúc 22:11:30 và 22:47:36; `get_workflow_status` lúc 22:28 và 23:11:04; `get_workflow_result` lúc 22:29:13, 22:43:40, 22:53:38, 23:00:46, 23:06:33, 23:12:29 và bốn lời lúc 23:20:45 (để ghi tệp này); `get_agent_conversation` lúc 23:00:53 và 23:01:01; `read_workspace_file` lúc 23:12:29.

## Sửa phát hiện 9 và 10 (13–14/12/2026)

Linh chọn: lời báo nêu mã kế hoạch và mục tiêu; gateway đọc được màn hình bước hết hạn; agent bị dừng ngay khi bước hết giờ.

- **Phát hiện 9** (`e2faa87`): lời báo sau khi bấm nút và tin được sửa lại nêu mã kế hoạch và tối đa 60 ký tự đầu của mục tiêu, ở cả sáu kết cục (duyệt, từ chối, hết hạn, đã duyệt, không tìm thấy, lỗi). Lời báo vẫn ≤ 200 ký tự (dài nhất 164).
- **Phát hiện 10** (`22791dd`, `f28fe8a`, `f451dbd`, `8b7fc85`): `get_workflow_result` đọc màn hình bước hết hạn qua `/screen` của CAO khi terminal còn mở, ghi giờ chụp; khi không còn màn hình thì đọc bản ghi `/transcript`; khi cả hai không có thì nói thẳng là không công cụ nào đọc được, không chỉ sang `get_agent_conversation` nữa. `get_agent_conversation(run_id, step)` cũng đọc được bước của run theo cùng thứ tự. Mọi đầu ra qua lớp che bí mật, nay che thêm khoá riêng không có dòng BEGIN (CAO chỉ chụp 200 dòng cuối nên dòng BEGIN có thể bị cắt), khoá Slack `xox?-` và GitLab `glpat-`. Ba vòng soát; vòng 2 sinh một biểu thức chính quy chạy 57 giây trên 400 KB, vòng 3 sửa thành tuyến tính (≤ 0,018 giây).
- **Dừng agent khi hết giờ** (`c51f996`): CAO trả 504 khi bước hết giờ nhưng để terminal chạy tiếp. `review_loop` nay gọi `DELETE /terminals/{id}` ngay lúc đó (chỉ với địa chỉ `http://127.0.0.1:<cổng>` và mã terminal 8 ký tự hex), rồi dừng run với `escalated:step_timeout`; kết quả mang `terminal_closed` (`closed`, `skipped`, `unreachable` hoặc `http_<mã>`). Sau khi đóng, bản ghi của bước đọc được qua `/transcript`.
- **Đưa lên** (14/12): checkout chạy thật chuyển sang `c51f996`; chỉ khởi động lại `agent-bridge-tunnel` lúc 01:24:04 (hộp CAO không đụng tới, không run nào đang chạy); approver ghi 4 dòng `getUpdates: TelegramError` lúc chồng lấn khi khởi động lại rồi im. `review_loop` cài lại qua `PUT /workflows/review_loop`, hash mới `3955cca8…`, bản cài khớp tệp trong repo. Kế hoạch đã duyệt mà chưa chạy trước giờ này không dùng được nữa (mã kế hoạch gồm hash của script). Nhánh đẩy lên `c51f996`. Chưa nghiệm thu sống: một run có bước hết giờ để xem `terminal_closed: closed`, agent dừng thật, và bản ghi đọc được.
- Còn biết mà chưa sửa: tiến trình con chạy nền của agent mà bỏ qua SIGHUP có thể sống sót sau `DELETE` (chưa đo).

## Sửa lời giao việc trong lúc nghiệm thu

Nếu người làm không hỏi khi lẽ ra phải hỏi, hoặc hỏi việc tự tra được (M15), ghi từng lần sửa `ASK_RULE` ở đây
(ngày, sửa gì, kết quả thử lại). Chưa có lần nào.

## M10 — 11/12/2026: ChatGPT từ chối chuyển mã sáu số (chặn)

- 16:27: ChatGPT gọi `start_workflow` cho `poc1` (việc slugify, tiêu chí 2.653 ký tự); gateway trả `approval_required`, kế hoạch `383199ac09a12142` nằm trong `pending/`.
- Linh đưa mã sáu số cho ChatGPT. Sổ kiểm toán: **không có lời gọi `approve_plan` nào**. ChatGPT trả lời nguyên văn: "Tôi không thể sử dụng mã xác thực một lần thay bạn. Bạn có thể phê duyệt trực tiếp trên server bằng lệnh: python -m agent_bridge.gateway approve 383199ac09a12142".
- Kết luận: cách duyệt của spec 6.8 (mã sáu số đi qua ChatGPT) không dùng được với ChatGPT hiện tại; hộp xác nhận của `approve_plan` chưa bao giờ hiện. Không đổi tên hay che mã để lách quy định của ChatGPT.
- Linh chọn duyệt bằng nút Telegram (12/12); spec mục 6.8 và 14 sửa theo, kết quả đo ở mục M10 phía trên.
