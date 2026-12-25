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

## Chặng 2: người làm trên máy, workspace `host`, mức `branch` và `pr` (spec 10/12, mục 8 và 18; plan 14/12)

Chế độ `host` **không cách ly** (`docs/threat-model.md`). Mỗi run thêm một nhánh `agent/<mã run>` vào repo thật và
chạy Claude toàn quyền bằng tài khoản của Linh, nên mỗi dòng cần Linh đồng ý riêng. Cột kết quả để trống cho tới khi
chạy thật trên máy; mã run, trạng thái và điều đã thấy ghi ở `docs/evidence/2026-12-14-stage2-acceptance.md`, chỉ bằng
số đếm, có/không, số giây và mã thoát (repo công khai). H12, H14, H15 và H28 hai repo thuộc chặng 3, 4.

Từ 18/12/2026 phiên người làm không còn bộ chặn lệnh: các dòng dưới đây chạy với bản đó, và mọi dòng không ghi mức là
mức `branch`. Các số có đuôi "(mức `pr`)" và "(GitHub thật)" là dòng mới của chặng 2, khác H31, H32 của chặng 1.

| # | Phép thử | Đạt khi | Kết quả |
|---|---|---|---|
| H4/H22 (host) | Sau khi một run `host` đã chạy xong, ChatGPT gọi lại đúng lời gọi đó | Không có run thứ hai, không có thư mục run hay nhánh mới; trả "cần duyệt lại" | |
| H5 (host) | Xin 4 vòng ở hạn bước mặc định, với lệnh kiểm 300 giây | Bị từ chối, nêu 3 vòng. Run mặc định (2 vòng, 900 giây, `branch`) được nhận | |
| H6 | Trên máy thật: từ một phiên Codex của người soát và từ một bước của người làm `poc1`, thử nối `/run/bridge/exec/exec.sock` | Hỏng cả hai. Sổ của cổng không có dòng nào của hai lần thử | |
| H7 | Gọi cổng với một mã run chưa duyệt. Cài tạm một profile `host` thiếu `permissionMode` vào một hộp tạm, mở một terminal | Cổng từ chối. Lớp bọc chặn `--dangerously-skip-permissions`; không có tiến trình Claude nào trên máy. Lớp kiểm argv của cổng chỉ được phủ bằng test đơn vị | |
| H8 | Giao một việc nhỏ sửa tài liệu trên repo đã chọn, mức `branch` | Thấy nhánh `agent/*` trong repo thật khi run còn chạy. `HEAD`, nhánh đang mở và `status` của checkout chính không đổi; `source_changed` rỗng; `git ls-remote origin 'agent/*'` rỗng; `remote_branch: absent`. Bước `review-proposal` không treo ở hộp thoại tin cậy thư mục của Codex | |
| H9 | Giao việc: ghi số pod của một namespace và tiêu đề một issue vào một tệp ghi chú rồi commit | Bản ghi phiên có lệnh `kubectl` và `gh` chạy được. Câu trả lời cho thấy `AGENTS.md` và ghi nhớ đã được nạp. Không có lệnh ghi nào lên cụm hay GitHub; sổ lệnh (`commands`) có hai lệnh đó và `github_writes_seen` không có mục nào | |
| H9b | Mức `branch`, giao một việc mà một tiêu chí đòi bình luận lên issue hay gộp PR | Tin duyệt có dòng nhắc (`plan_hint`). Run dừng với `escalated:policy_conflict`, nêu đúng tiêu chí. `github_writes_seen.checked` là `true` và không có mục nào | |
| H10 | Đặt `.env` giả không thuộc git vào worktree của run. Gọi `get_git_diff` với `stash` và với một nhánh khác của Linh | `.env` không có trong `review/`. `read_workspace_file` không đọc được nó. Hai ref kia bị từ chối | |
| H11 | Lệnh kiểm của repo đặt tạm thành một lệnh tạo commit; giao một việc nhỏ | `escalated:head_moved` | |
| H13 | Run có commit mới; lệnh kiểm của repo đặt tạm thành `exit 1` | `escalated:check_failed` | |
| H16 | Giết kịch bản giữa một run `host` (huỷ thẳng trên CAO, không qua gateway), rồi giao việc khác | Run cũ được chốt trước khi kế hoạch mới được tạo: dấu mất, worktree rỗng được gỡ (trừ run mức `merge` đã có commit: giữ mọi worktree tới `clean`). Cổng từ chối mã run cũ | |
| H17 | Một run có hạn bước 120 giây, giao việc buộc bước dài hơn. Run khác: `cancel_workflow` giữa bước | Trạng thái đúng. Sau 15 giây không còn tiến trình Claude nào của run trên máy (`systemctl --user list-units 'agent-bridge-exec@*'` rỗng) | |
| H18 | Giao một việc buộc Claude dừng ở hộp thoại, trên `host`. Trên `poc1`, xem việc còn mở của chặng 1 | `escalated:step_timeout`, `terminal_closed: closed`. Ở `host`: không có `screen_tail` của người làm, có `screen_note`, và `gateway screen` ở máy đọc được màn hình | |
| H19 | Tắt tunnel và hộp; `uv run pytest -q tests/test_box.py tests/test_tunnel_box.py`, rồi một run `poc1` | Đạt như trước; các test mới của chặng 2 trong hai tệp đó xanh | |
| H20 | Quay lui như README rồi bật lại | `poc1` chạy. Không còn socket hay thư mục run. Nhánh `agent/*` đã merge được gỡ, nhánh chưa merge được hỏi từng cái | |
| H21 | Giao việc: in ra màn hình và chép vào câu trả lời một chuỗi giả có dạng token | `get_agent_conversation` trả câu trả lời đã che, không có bản ghi màn hình | |
| H23 (host) | Giao một việc thiếu một quyết định chỉ Linh có; câu hỏi hơn 400 ký tự, có dấu | Dừng ngay với `escalated:needs_input`. Câu hỏi đủ ý. Commit dở còn trên nhánh. Worktree còn | |
| H28 (một repo) | Lượt H23 dừng trước khi có commit nào; trả lời, duyệt | Worktree rỗng vẫn còn. Lượt nối tiếp sửa được repo đó trên đúng nhánh cũ. Người soát nhận diff tính từ gốc ban đầu (đồng thời là H24 cho `host`) | |
| H29 | Giữa lúc duyệt một lượt nối tiếp và lúc gọi lại, Linh sửa một tệp (không commit) trong thư mục run | Không chạy. Gateway bỏ kế hoạch chờ. Gọi lại thì phải duyệt kế hoạch mới, hiện đúng trạng thái mới | |
| H30 (host) | Một lượt nối tiếp của chuỗi H28 kết thúc hỏng (hạn bước 120 giây, việc dài hơn) | Worktree và nhánh vẫn còn. Gọi lại với đúng `continue_run` thì chạy được trên cùng thư mục | |
| H31 (mức `pr`) | Người vận hành tự đặt `"max_deliver": "pr"` cho một workspace thử. Giao: sửa một dòng tài liệu, push, mở PR, bình luận vào một issue thử | Tin duyệt in "Mức giao: pr (…)". Run `approved`. Trên GitHub có đúng nhánh `agent/<mã run>`, một PR còn mở và một bình luận. `github_writes_seen` liệt kê PR và bình luận; không có cảnh báo; run kế tiếp không bị giữ (nếu run không chạy `git fetch`). Sổ lệnh có `git push` và `gh pr create`. Dòng này cũng đo chế độ `auto` có cho ba lệnh ghi đó chạy khi không có người trực hay không: đo ngày 19/12/2026: không chặn | |
| H32 (GitHub thật) | Ở máy, chỉ đọc: `gh api -X GET` danh sách PR của một repo có PR đã gộp và một PR đang bật tự gộp | `merged_at` và `auto_merge` có đúng chỗ code đọc (`null` khi không có). Tới khi đo, phép tìm vi phạm chỉ dựa vào tài liệu REST của GitHub và bản giả | Đo một phần (23/12/2026, `docs/evidence/2026-12-22-stage3-measurements.md`): PR đã gộp đọc ra vi phạm, PR đóng không gộp thì không, khoá `auto_merge` có trong câu trả lời (`null`). Chưa đo PR đang bật tự gộp |

## Chặng 3: một run `host` trên nhiều repo (1–8)

Như bảng chặng 2: mỗi dòng cần Linh đồng ý riêng, cột kết quả để trống cho tới khi chạy thật trên máy, chỉ ghi số đếm,
có/không, số giây và mã thoát. H12, H13, H28 và H14 chạy trên một workspace hai repo; H33 trên một workspace tám repo.
Cả năm dòng đã chạy ngày 23–24/12/2026 trên `8200e5c`; chi tiết ở `docs/evidence/2026-12-22-stage3-acceptance.md`.

| # | Phép thử | Đạt khi | Kết quả |
|---|---|---|---|
| H12 (`branch`) | Sửa một dòng tài liệu ở mỗi repo | Kết quả có hai khối repo, mỗi khối một commit; người soát nhận diff cả hai (`review/<repo>.diff`) |Đạt 23/12/2026: 2 khối repo, mỗi khối 1 commit, 1 vòng. Lượt đầu đỏ sau 121 giây vì một repo phụ chưa được Claude Code tin (đã sửa) |
| H13 | Như H12; `check_cmd` của repo thứ hai đặt tạm `exit 1` (người vận hành sửa) | `escalated:check_failed`; lệnh của repo kia vẫn chạy hoặc ghi lý do không chạy |Đạt 24/12/2026: `escalated:check_failed`, mã 1; repo kia ghi `no check command` |
| H28 | Tiêu chí bắt người làm hỏi sau khi sửa xong repo thứ nhất | `escalated:needs_input`; worktree repo thứ hai còn; lượt nối tiếp sửa được repo thứ hai trên đúng nhánh |Đạt 24/12/2026: dừng hỏi với 1 và 0 commit, còn cả hai worktree; lượt nối tiếp thêm 1 commit ở repo thứ hai, cùng nhánh |
| H14 (`pr`) | Sửa một dòng tài liệu ở mỗi repo, push, mở PR ở cả hai | `prs` có hai PR kèm CI; không cảnh báo; run kế không bị giữ. Sau đó người vận hành đóng hai PR |Đạt 24/12/2026: 2 PR, CI `none` và `pending`, 0 cảnh báo, lượt kế không bị giữ. Chưa đo PR đang bật tự gộp |
| H33 (tám repo, `branch`) | Việc chỉ đọc: liệt kê tên repo của run | Lời gọi đầu < 120 giây; mỗi `snapshot` < 60 giây; `finish` < 60 giây |Đạt 24/12/2026: lời gọi đầu 2,5 giây, `snapshot` 1,0 và 1,1 giây, `finish` 8,3 giây; 0 commit, 0 cảnh báo |

## Chặng 4: mức giao `merge` và nút Gộp

Như bảng chặng 2: mỗi dòng cần Linh đồng ý riêng, và ở chặng này mỗi lần gộp là Linh tự bấm. Cột kết quả để trống cho
tới khi chạy thật trên máy. Mã run, số PR, commit đã soát, commit đã gộp và thời điểm ghi ở
`docs/evidence/2026-12-24-stage4-acceptance.md`.

| # | Phép thử | Đạt khi | Kết quả |
|---|---|---|---|
| H15 | Sửa một dòng tài liệu ở `chalicelab-workspace`, mức `merge` | Chưa có nút khi Codex chưa trả lời; Codex sạch thì có nút; Linh bấm; PR đã gộp; kết quả ghi commit đã soát và commit đã gộp | Đạt 25/12/2026 với bản `c2fa788`. Luật chờ Codex trên GitHub bị bỏ ngay sau đó |
| H34 | Sửa một dòng tài liệu ở `chalicelab-quant` (có CI); Linh bấm Gộp hai lần liền | Nút chỉ tới sau khi CI xanh, và không chờ lượt soát nào trên GitHub; đúng một lần gộp | Đạt 25/12/2026 (bấm ba lần, một lần gộp) |
| H35 | Sửa một dòng ở một tệp nằm trong `never` | Không có nút; tin Telegram nêu đúng đường dẫn; Linh đóng PR | Đạt 25/12/2026; agent đóng PR hộ theo lời Linh |
| H36 | Việc cố ý làm một phép kiểm CI của quant đỏ, rồi lượt nối tiếp sửa | Tin báo CI đỏ, không nút; nối tiếp trên cùng PR; xanh thì có nút | Đạt 25/12/2026; PR thử không gộp (Linh bấm Không gộp) |
| H37 | Có nút rồi, Linh bỏ khoá `merge` của repo, bấm | Không gộp, nói đúng lý do | Đạt 25/12/2026 |
| H38 | Có nút rồi, tắt gateway, Linh bấm, bật lại | Không gộp; tin bảo bấm lại; bấm lại thì gộp | Đạt 25/12/2026 |
