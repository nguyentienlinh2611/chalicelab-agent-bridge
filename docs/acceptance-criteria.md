# Tiêu chí nghiệm thu

Câu thử, gõ từ ChatGPT.com:

> "Analyze this requirement, delegate the implementation to Claude Code on my homelab, have Codex
> independently review and verify the implementation, resolve findings within five review rounds, and
> return the final evidence."

| # | Phải đúng | Kiểm bằng | Hôm nay (09/12/2026) |
|---|---|---|---|
| A1 | Workflow khởi động từ ChatGPT.com | Sổ kiểm toán của gateway có lời gọi `start_workflow` đi qua tunnel | Đã đo (09/12): ChatGPT gọi `start_workflow` qua tunnel lúc 12:16:43 (trả `approval_required`) và lúc 12:22:09 sau khi Linh duyệt trên máy; run `wf-20261209-052209-4e60` chạy tới `approved` |
| A2 | Chạy trên homelab | `run_id` có trong `GET /workflows/runs` của CAO trong hộp | Đã đo: bảy run |
| A3 | Dùng CAO | Như A2; không có vòng lặp nào ngoài kịch bản CAO | Đúng theo thiết kế |
| A4 | Claude Code và Codex là hai agent riêng | Sổ run có bước của provider `claude_code` và `codex`, mỗi bước một terminal | Đã đo |
| A5 | Chạy tiếp khi không có phiên trình duyệt | Đóng ChatGPT sau `start_workflow`; run vẫn tới trạng thái cuối | Đo gián tiếp (09/12): ở cả ba run, ChatGPT không gọi gì từ vài giây sau `start_workflow` tới khi run xong. Việc đóng tab chưa được Linh xác nhận |
| A6 | Giữ lịch sử | `…/steps/{step}/transcript` trả được từng bước sau khi run xong | Một nửa ở mọi run tới 14:22 ngày 09/12: bước của Codex đủ nội dung; bước của Claude chỉ còn dòng lệnh khởi động (967 ký tự). Sửa lúc 14:48 cùng ngày: gateway trả câu trả lời cuối của từng bước (đọc lại được cả run cũ), và Claude vẽ trên màn hình chính nên tmux giữ lịch sử (đo trong hộp thử). Chưa có run thật nào sau bản sửa |
| A7 | Có bằng chứng độc lập | `~/results/<run>.json` có verdict từng vòng, commit, và kết quả `check_cmd` do kịch bản chạy; bản ghi reviewer có lệnh nó tự chạy | Đã đo: `poc1-r2` (reviewer chạy 5 lệnh), `poc1-semver` (reviewer tự tìm hai lỗi rồi kiểm lại bản sửa); kịch bản bản 09/12: `wf-20261209-052209-4e60` (reviewer chạy 5 dòng lệnh qua hai lần soát, lệnh kiểm thoát 0) |
| A8 | Tôn trọng chính sách an ninh | `uv run pytest -q` xanh; `run/egress.log` không có đích ngoài danh sách được cho qua | 39 xanh, 1 bỏ qua vì gateway đang chạy (09/12); sau khi đóng các đường vòng tìm thấy ngày 09/12, ranh giới đo lại với Claude và Codex thật |
| A9 | Dừng tất định | Run kết thúc bằng một trong sáu trạng thái; không quá 5 vòng; có kiểm thử trần vòng | Đã đo: dừng ở trần (`poc1`), duyệt (`poc1-r2`, `poc1-semver`), huỷ (`poc1-cancel`); kịch bản bản 09/12: duyệt ở vòng 1/3 (`wf-20261209-052209-4e60`), các nhánh `escalated:*` của nó mới có kiểm thử |
| A10 | Không thêm SaaS | Danh sách đường ra chỉ có Anthropic và OpenAI | Đúng cho đường ra của hai hộp. Từ 12/12/2026 approver (ngoài hộp) gọi `api.telegram.org` để nhận nút duyệt kế hoạch |

Nghiệm thu khi cả mười dòng có bằng chứng trong `docs/poc-results.md`. Còn A5 (chưa có xác nhận đóng tab) và A6 (đã sửa 09/12, chờ một run thật để đo lại; xem mục "Sửa điều 1 và 2" của `docs/poc-results.md`). Kịch bản bản 09/12 đã có
một run thật (duyệt ở vòng 1); các nhánh dừng khác của nó mới được đo bằng kiểm thử, chưa bằng agent thật.

## Tham số model, mức suy luận, hạn bước (spec 09/12, workspace#530)

| # | Phải đúng | Kiểm bằng | Kết quả |
|---|---|---|---|
| N1 | Chưa có `run_options`: gọi kèm bất kỳ tham số model hay mức nào đều bị từ chối; gọi không kèm thì chạy như trước | test, và một lời gọi thật | Test đạt (`test_run_options_are_off_until_configured`); lời gọi thật: |
| N2 | Giá trị ngoài danh sách, hoặc mức không kèm model, bị từ chối trước khi có lời gọi nào tới CAO | test | Đạt (`test_only_listed_values_reach_cao`) |
| N3 | Hai lời gọi chỉ khác một trong năm tham số cho hai `plan_id` khác nhau | đo trên CAO thật trong hộp | Đạt (09/12): sáu lần `runs:submit` trên CAO thật (bộ gốc, rồi đổi từng giá trị một) đều 403 `approval_required`, sáu `plan_id` khác nhau; không duyệt cái nào |
| N4 | Màn duyệt in đúng ba dòng cho kế hoạch đủ năm tham số và cho kế hoạch bỏ trống hết | test | Đạt (`test_approver_sees_models_efforts_and_worst_case`) |
| N5 | Run thật trên `poc1` với model và mức khác mặc định cho cả hai vai: banner của `implement-1`, `review-1` khớp; tệp kết quả có `options` | run thật do Linh duyệt | |
| N6 | Biến thể profile chỉ khác gốc ở tên và trường mức; tập đã cài đúng bằng gốc cộng biến thể hiện hành | test so tệp; `cao profile list` | Đạt (test; 13 profile trong hộp sau `setup.sh`, biến thể thừa bị gỡ) |
| N7 | `step_timeout_seconds` ngoài khoảng bị từ chối; trong khoảng thì tới CAO đúng số đó | test, và đầu vào của run thật | Test đạt (`test_step_timeout_must_be_inside_the_workspace_range`); run thật: |
| N8 | `list_workspaces` trả `run_options` và khoảng hạn giờ, không lộ thêm gì | test | Đạt (`test_list_workspaces_shows_the_choices_and_nothing_else`) |
| N9 | Ba câu tự nhiên từ ChatGPT ra đúng tham số | Linh thử, chép từ sổ kiểm toán | |
| N10 | Vẫn 11 công cụ; bộ test cũ vẫn xanh | bộ test | Đạt (`test_tool_surface_over_stdio`, `test_tools_are_eleven_without_approve_plan`). Bản đầu của chặng 1 có 12 công cụ (thêm `approve_plan`, duyệt bằng mã); ChatGPT từ chối chuyển mã ngày 11/12/2026, nên từ 12/12/2026 công cụ đó bị bỏ và Linh duyệt bằng nút Telegram |
| N11 | Lệnh kiểm chạy trên cấu hình thật, kết quả lưu vào `docs/evidence/` | chạy lệnh | Đạt (09/12): 13/13 ca của danh sách Linh duyệt đạt, `docs/evidence/2026-12-09-check-options.out` |
| N12 | Run mới bị từ chối trong 120 giây sau một run lỗi hoặc bị huỷ, chạy được sau đó | test | Test đạt (`test_no_new_run_right_after_an_unfinished_one`); từ 13/12 kịch bản đóng terminal quá hạn ngay nên khoảng nghỉ chỉ là dự phòng (`test_step_timeout_ends_the_run_with_its_own_status`) |
| N13 | `get_agent_conversation` trả `transcript_truncated` đúng với cờ của CAO | test | Đạt (`test_step_conversation_says_when_the_transcript_lost_its_start`) |

## Chặng 1: duyệt qua Telegram, mỗi lần duyệt một run, hỏi Linh rồi chạy nối tiếp (spec 10/12 sửa 11/12, mục 8)

Chỉ các dòng của chặng 1 trên workspace `box` (`poc1`). Các dòng còn lại của mục 8 trong spec thuộc chặng sau và
không có ở đây. Cột kết quả để trống cho tới khi chạy thật; mã run và điều đã thấy ghi ở
`docs/evidence/2026-12-10-stage1-acceptance.md`. Ở nhiều dòng, phần "test" đã có trong bộ kiểm thử; cột kết quả chỉ
điền khi có bằng chứng. Sổ kiểm toán ghi đường duyệt ngay trong tên dòng: `approve@telegram`, `approve@terminal`,
`deny@telegram`; lần bấm hay tin bị bỏ là `telegram:ignored`.

| # | Phép thử | Đạt khi | Kết quả |
|---|---|---|---|
| H1 | Trên ChatGPT: giao việc cho `poc1`, bấm Duyệt trên Telegram, bảo ChatGPT gọi lại | Run chạy tới kết quả; tin Telegram có đủ các mục, dựng từ tệp chờ duyệt; sổ kiểm toán có dòng duyệt `via: telegram` | |
| H2 | Bấm Duyệt hai lần; bấm sau khi kế hoạch quá 30 phút; bấm Từ chối rồi gọi lại | Chỉ một tác dụng; báo hết hạn; lời gọi lại sinh kế hoạch mới | |
| H3 | Một lần bấm, hay một tin chữ, từ tài khoản Telegram khác gửi tới bot (giả lập trong test) | Bị bỏ qua, có dòng trong sổ; kế hoạch vẫn chờ | |
| H4 | Gọi lại `start_workflow` y hệt sau khi run đã chạy | Trả `approval_required` với kế hoạch mới | |
| H5 | Tổ hợp vòng và hạn bước vượt 8.400 giây | Từ chối kèm số vòng lớn nhất chạy được; run mặc định được nhận | |
| H18 | Claude dừng ở một hộp thoại (giao một việc buộc nó hỏi), hạn bước 120 giây | Hết hạn bước thì run kết thúc `escalated:step_timeout`, kết quả có phần cuối màn hình (`screen_tail`) đọc từ `/screen` khi terminal còn mở, hay lời báo màn hình đã mất | |
| H19 | Bộ kiểm thử cách ly của hộp (`tests/test_box.py`, `tests/test_tunnel_box.py`) | Đạt như trước | |
| H22 | Duyệt bằng lệnh ở terminal rồi gọi lại `start_workflow` | Run chạy với đúng số đã duyệt; gọi lần nữa thì đòi duyệt lại | |
| H23 | Giao một việc thiếu một quyết định chỉ Linh có; câu hỏi dài hơn 400 ký tự, có dấu tiếng Việt | Run dừng ngay ở bước đó với `escalated:needs_input`, không đợi hết hạn; câu hỏi lưu được đủ ý dù màn hình đã ngắt dòng; commit đã làm còn trên nhánh | |
| H24 | Chạy nối tiếp với `continue_run` và `answer` | Màn duyệt hiện câu hỏi, câu trả lời, commit và số tệp chưa commit; sau khi duyệt, run chạy tiếp trên đúng repo với mục tiêu và tiêu chí không đổi; cả người làm và người soát nhận chuỗi hỏi–đáp; người soát nhận diff tính từ gốc ban đầu | |
| H25 | Nối tiếp một run chưa từng hỏi; nối tiếp câu hỏi cũ khi chuỗi đã có câu hỏi mới hoặc đã `approved`; gọi nối tiếp kèm `objective`; nối tiếp sau khi đã có run khác ngoài chuỗi | Từ chối cả bốn, mỗi cái kèm lý do (dòng "mức giao" của spec thuộc chặng sau). Có test từng ca; thử thật một ca | |
| H26 | Người làm trích một đoạn có chữ `NEEDS_INPUT:` ở giữa câu trả lời | Run không dừng | |
| H27 | Đổi `answer` giữa lúc duyệt và lúc gọi lại | Không chạy; trả `approval_required` với câu trả lời mới | |
| H30 | Lượt nối tiếp kết thúc `escalated:step_timeout`, rồi gọi lại với đúng `continue_run` cũ | Được nhận như một lượt nối tiếp mới, phải duyệt lại | |
| H31 | Mở cuộc trò chuyện ChatGPT mới khi còn một câu hỏi đang mở | `list_workspaces` trả mã run và câu hỏi; màn duyệt của một run mới (ngoài chuỗi) nêu mã run sẽ bị bỏ dở | |
| H32 | Nối tiếp với chuỗi hỏi–đáp làm input vượt 32.768 byte | Gateway từ chối trước khi nộp và nói phải ngắn đi bao nhiêu | |

### Đo trước khi nghiệm thu chặng 1 (spec mục 9, sửa 11/12)

| # | Cần biết | Nếu không được | Kết quả |
|---|---|---|---|
| M10 | *Đo 11/12: ChatGPT từ chối chuyển mã sáu số, nên bỏ đường đó (mục 6.8).* Thay bằng ba câu hỏi: tin Telegram của một kế hoạch có tiêu chí khoảng 3.000 ký tự có hiện đủ và đúng thứ tự trên điện thoại không; tin của một input gần 32.768 byte có hiện đủ và đúng thứ tự không; nút bấm tới `approver` mất bao lâu | Tin quá dài thì gửi tiêu chí thành tệp `.txt`, tin chỉ mang tóm tắt; nút chậm thì giữ terminal làm đường duyệt chính | |
