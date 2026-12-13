# Nghiệm thu chặng 1 trên ChatGPT

Tệp này ghi kết quả chạy thật của chặng 1 trên workspace `poc1`, nhánh `feat/stage1-approve-and-ask`. Chặng 1 gồm
ba việc: duyệt từng kế hoạch bằng nút Telegram, mỗi lần duyệt được một run, run dừng để hỏi Linh rồi chạy nối tiếp.
Các dòng đạt/không đạt tương ứng nằm ở `docs/acceptance-criteria.md`, mục "Chặng 1". Ô nào còn trống là chưa chạy;
đừng điền suy đoán.

Buổi chạy: 13/12/2026, gateway bản `c212cd2` (chưa có bản sửa `current_step` ở `e37b98e`), CAO 2.6.0.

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
| H2 | | | |
| H3 | | | |
| H4 | | | |
| H22 | | | |
| H5 | | | |
| Review Focus 1 (khởi động lại gateway giữa lúc duyệt và lúc gọi lại) | `wf-20261213-141942-cfe0` | Chưa đo | Linh duyệt lúc 21:19:31 và định để agent khởi động lại trước lời gọi lại, nhưng ChatGPT tự gọi lại `start_workflow` lúc 21:19:42 (11 giây sau, Linh không nhắc) nên run chạy luôn trên gateway cũ. Lần đo sau phải dặn ChatGPT không gọi lại cho tới khi Linh bảo. Run này được duyệt ở vòng 1 (89 giây, 1 commit, unittest xanh 59 test). |
| H23 | `wf-20261213-140654-b5b1` | Đạt, trừ một vế | Run dừng ở bước `propose` sau 33 giây với `escalated:needs_input`, không đợi hạn bước 900 giây. Câu hỏi 691 ký tự, có dấu tiếng Việt, tới ChatGPT nguyên vẹn qua `get_workflow_status` và `get_workflow_result`. Vế "commit đã làm còn trên nhánh" chưa kiểm được: người làm hỏi trước khi có commit nào. Câu hỏi nảy ra tự nhiên (xem phát hiện 3), không phải việc dựng để buộc hỏi. |
| H31 | | | |
| H24 | `wf-20261213-140906-6835` | Đạt | Tin duyệt nối tiếp hiện câu hỏi và câu trả lời (Linh); theo `plan_text`, tin luôn có dòng "Commit gốc …, N tệp chưa commit". Lời gọi nối tiếp chỉ mang `workspace`, `continue_run`, `answer`; run chạy trên `poc1` từ đúng gốc ban đầu `02f8c7e` (`continue_of` = run đầu). Cả 8 bước, của người làm lẫn người soát, đều nhắc "quyết định A1 (phương án C)". Người soát vòng cuối nhận xét trên toàn bộ diff từ gốc ban đầu. |
| H27 | | | |
| H18, H30 | | | |
| H26 | | | |
| H19 | | | |
| H25 (một ca thật: nối tiếp một run chưa từng hỏi) | | | |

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
8. **Khởi động lại tunnel lúc 21:35 để lên `6ed5ae4`** (bản sửa `current_step`): gateway mới báo 11 công cụ, không có `approve_plan`, `approver.log` trống. Run `wf-20261213-141942-cfe0` đã xong từ 21:21 nên `current_step: null` lúc đó là đúng; `current_step` trên một bước đang chạy chưa được xem lại trên bản chạy.

## Sửa lời giao việc trong lúc nghiệm thu

Nếu người làm không hỏi khi lẽ ra phải hỏi, hoặc hỏi việc tự tra được (M15), ghi từng lần sửa `ASK_RULE` ở đây
(ngày, sửa gì, kết quả thử lại). Chưa có lần nào.

## M10 — 11/12/2026: ChatGPT từ chối chuyển mã sáu số (chặn)

- 16:27: ChatGPT gọi `start_workflow` cho `poc1` (việc slugify, tiêu chí 2.653 ký tự); gateway trả `approval_required`, kế hoạch `383199ac09a12142` nằm trong `pending/`.
- Linh đưa mã sáu số cho ChatGPT. Sổ kiểm toán: **không có lời gọi `approve_plan` nào**. ChatGPT trả lời nguyên văn: "Tôi không thể sử dụng mã xác thực một lần thay bạn. Bạn có thể phê duyệt trực tiếp trên server bằng lệnh: python -m agent_bridge.gateway approve 383199ac09a12142".
- Kết luận: cách duyệt của spec 6.8 (mã sáu số đi qua ChatGPT) không dùng được với ChatGPT hiện tại; hộp xác nhận của `approve_plan` chưa bao giờ hiện. Không đổi tên hay che mã để lách quy định của ChatGPT.
- Linh chọn duyệt bằng nút Telegram (12/12); spec mục 6.8 và 14 sửa theo, kết quả đo ở mục M10 phía trên.
