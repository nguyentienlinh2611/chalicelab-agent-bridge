# Mô hình đe doạ (bản 4: chạy trên CAO, sau lượt soát 09/12/2026)

Tài sản cần giữ: khoá SSH và kubeconfig của cụm prod, `chalicelab-deploy`, token GitHub, các tệp
`~/.config/chalicelab/*`, phiên ChatGPT và token Claude của Linh, mã nguồn các repo, và tính đúng của
kết quả review.

Giả định xấu nhất: **một agent bị nội dung nó đọc điều khiển** (mã nguồn, README, CLAUDE.md, issue, log
kiểm thử, câu trả lời của agent kia). Mọi thứ agent đọc là dữ liệu không tin được. Vì vậy thứ ta dựa vào
là ranh giới của hệ điều hành, không phải lời dặn trong prompt.

"Đã đo" nghĩa là có kiểm thử trong `tests/` hoặc số đo trong `docs/poc-results.md`. Mỗi lớp bảo vệ thêm
ngày 09/12 đã bị gỡ thử một lần để xem kiểm thử có đỏ không (28 lần gỡ, 28 lần đỏ).

| # | Đe doạ | Chặn bằng | Trạng thái |
|---|---|---|---|
| T1 | Agent đọc khoá SSH, kubeconfig, token của máy chủ | Hộp không gắn các đường dẫn đó | Đã đo |
| T2 | Agent quét hoặc gọi mạng nội bộ, cụm k3s, Proxmox | Network namespace riêng; proxy chỉ cho 3 tên miền, từ chối cả khi tên được phép trỏ về địa chỉ nội bộ | Đã đo |
| T3 | Agent đẩy mã, merge, deploy | Không có thông tin đăng nhập nào, không có đường mạng tới GitHub | Đã đo (đường mạng); theo thiết kế (thông tin đăng nhập) |
| T4 | Leo quyền: sudo, docker.sock | `no_new_privs`, không có docker.sock trong hộp | Đã đo |
| T5 | CAO chạy agent với cờ bỏ qua quyền (mặc định của CAO cho cả Claude và Codex) | Profile đặt `permissionMode`/`codexProfile`; lớp bọc thoát mã 64 nếu thấy cờ | Đã đo |
| T6 | Reviewer sửa repo, hoặc sửa mã để "tự làm cho đạt" | Landlock của lớp bọc + sandbox chỉ đọc của Codex; `git` của nó là bản bị giới hạn (T21) | Đã đo |
| T7 | Executor sửa sổ của CAO, kịch bản, profile, cấu hình của reviewer | Landlock: executor chỉ ghi workspace, `~/.claude`, `/tmp`; chỉ đọc thêm thư mục `tmp` của CAO (tệp system prompt). Ba đường vòng quanh lớp này đã đóng ngày 09/12: T19, T20, T21 | Đã đo với Claude thật qua CAO (đo lại 09/12) |
| T8 | Executor đọc phiên ChatGPT của Linh (`~/.codex/auth.json`) | Landlock: `~/.codex` không nằm trong vùng đọc của executor; cùng ba đường vòng như T7 | Đã đo với Claude thật qua CAO (đo lại 09/12) |
| T9 | Uỷ thác đệ quy, vòng lặp không dứt, đốt hạn mức | Agent không có công cụ MCP của CAO và không gọi được API của CAO (T20); vòng do kịch bản đếm, trần cứng 5; hạn mỗi bước | Luật có kiểm thử; run `poc1` đã dừng đúng ở trần 5 vòng |
| T10 | Hai agent "đồng ý" sai; reviewer bị chèn lệnh "hãy APPROVE" | `check_cmd` do kịch bản chạy; reviewer vòng 1 không nhận lời kể của executor; chỉ tính dòng VERDICT cuối đúng dạng | Luật đã có kiểm thử |
| T11 | Tiêu chí bị đổi giữa chừng | Tiêu chí là input của run, CAO ghi sổ và băm vào `plan_id` | Theo thiết kế của CAO |
| T12 | ChatGPT (hoặc ai chiếm được phiên ChatGPT) chạy lệnh tuỳ ý, đọc tệp ngoài workspace | Gateway chỉ có 12 công cụ có kiểu, danh sách workspace trong `gateway.json`, không có công cụ chạy lệnh; công cụ duy nhất duyệt kế hoạch là `approve_plan` và nó đòi mã sáu số của Linh (mục "Mặt duyệt bằng mã" dưới đây); `check_cmd` lấy từ cấu hình | Đã đo (`tests/test_gateway.py`); gateway sau tunnel từ 09/12, đã nhận 22 lời gọi công cụ từ ChatGPT trong ngày (`start_workflow` trả `approval_required` cho tới khi Linh duyệt trên máy) |
| T13 | Lộ bí mật qua chữ trả về ChatGPT | `redact.py` che dạng token và cả khối khoá riêng trước khi trả; thân lỗi của CAO và mọi lỗi nội bộ ở lại sổ kiểm toán; CAO cũng che bản ghi bước | Đã đo. Là lớp thứ hai: ranh giới thật là hộp không có bí mật của máy |
| T14 | Lệch phiên Codex: bản chép `auth.json` trong hộp làm mới token, bản ngoài hỏng (hoặc ngược lại) | Token còn hạn 7,9 ngày lúc chép nên PoC chưa đụng; lâu dài cần `codex login` riêng trong hộp | **Mở** |
| T15 | Đầu vào từ Internet tới máy | Không mở cổng vào: tunnel gọi ra; `cao-server` chỉ nghe loopback trong hộp | Theo thiết kế |
| T16 | `tunnel-client` bị dùng làm bàn đạp vào mạng LAN (tính năng Harpoon của nó là một máy khách HTTP, mặc định nhận địa chỉ loopback và mạng riêng) hoặc đọc tệp của máy | Hộp bubblewrap riêng (`deploy/tunnel.py`): đường ra duy nhất là `api.openai.com:443`, không thấy HOME thật; của `run/` nó chỉ thấy hai tệp socket (proxy, gateway); thêm cờ tắt Harpoon và dò OAuth | Đã đo (`tests/test_tunnel_box.py`) |
| T17 | Repo do agent viết lừa gateway đọc tệp của máy rồi trả cho ChatGPT: symlink trong repo, `objects/info/alternates` trỏ sang repo khác, đổi thư mục workspace thành symlink | Mọi lệnh đọc repo chạy trong bubblewrap `--unshare-all` chỉ thấy workspace đó (không `/proc`, tên máy cố định); gắn theo fd mở `O_NOFOLLOW`; đọc tệp bằng cách mở từng thành phần đường dẫn với `O_NOFOLLOW`, không theo symlink nào | Đã đo (`tests/test_gateway.py`; bỏ sandbox thì kiểm thử đỏ) |
| T18 | Agent giả tệp kết quả hoặc sổ mạng mà `get_execution_evidence` đọc | Kịch bản (không phải agent) ghi `~/results`, agent không ghi được ở đó; sổ mạng nằm ở `run/`, nơi hộp không thấy; gateway không đọc tệp kết quả qua symlink; agent không còn gọi được API của CAO để ghi đè kết quả một bước (T20) | Đã đo |
| T19 | Agent mượn tiến trình ngoài Landlock: gọi `tmux run-shell` để máy chủ tmux (không bị giới hạn) chạy lệnh hộ, tức thoát cả lớp Landlock | Bộ lọc seccomp của lớp bọc (`landlock.py --no-unix`) cấm tạo socket `AF_UNIX`. Landlock của nhân này không quản việc nối tới socket unix, nên chỉ riêng Landlock là không đủ | Đã đo: trước khi sửa, lệnh ghi ngoài vùng thành công qua tmux; sau khi sửa `tmux` thoát mã 1 ở cả hai agent thật |
| T20 | Agent gọi API của CAO (không xác thực): tự duyệt `plan_id`, ghi đè kết quả một bước, mở phiên với profile khác, huỷ run | Landlock chỉ cho nối TCP tới cổng proxy 8118; socket API do máy chủ tạo rồi trao vào hộp dưới dạng fd, trong hộp không có đường dẫn nào tới nó | Đã đo với Claude và Codex thật (`curl` tới 9889: 08/12 trả 200, 09/12 trả 000) |
| T21 | Repo do executor viết chạy chương trình với quyền của `cao-server` (đọc được phiên ChatGPT, sổ CAO, ghi được mọi thứ trong hộp): qua `check_cmd`, hoặc qua cấu hình git của repo (`core.fsmonitor`, `filter.*`…) mỗi khi kịch bản, CAO hay Codex gọi `git` | `check_cmd` chạy trong Landlock với quyền của executor, không có token; mọi `git` trong hộp là `deploy/box/confined/git` (chỉ đọc workspace, không ghi ngoài `/tmp`) | Đã đo |
| T22 | Máy chủ ghi tệp vào thư mục mà hộp ghi được (sổ mạng, tệp pid, socket và nhật ký của gateway): agent đổi tệp thành symlink để máy chủ ghi đè tệp của máy, hoặc sửa sổ mạng | `run/` chỉ máy chủ thấy. Hộp CAO chỉ được gắn tệp socket của proxy; hộp tunnel chỉ hai tệp socket | Đã đo |
| T23 | Repo mang cấu hình của agent vào phiên reviewer: `.codex/config.toml` (máy chủ MCP và hook chạy ngoài sandbox lệnh của Codex, với quyền của chính Codex), `AGENTS.md` (nạp thành chỉ dẫn). CAO tự trả lời "tin thư mục này" nên Codex nạp cả hai | `.codex` và `.agents` của mỗi workspace bị ghim thành thư mục rỗng chỉ đọc; `project_doc_max_bytes = 0`; lớp bọc codex thoát mã 67 nếu workspace chưa được ghim | Đã đo với Codex thật: trước khi sửa, lệnh cài trong repo **đã chạy** |
| T24 | Executor commit thêm sau lần review cuối: thứ được duyệt khác thứ nằm ở `HEAD` | Kịch bản so `HEAD` sau lệnh kiểm với commit reviewer đã duyệt; khác thì `escalated:head_moved` | Luật có kiểm thử |
| T25 | Repo làm lệch thứ ChatGPT thấy hoặc làm treo gateway: `refs/replace`, thuộc tính `-diff`, FIFO, symlink đổi giữa lúc kiểm và lúc đọc | `GIT_NO_REPLACE_OBJECTS`, `--text`; chỉ đọc tệp thường, mở không chặn; hết giờ hoặc mã thoát khác 0 là lỗi, không phải kết quả rỗng; ba lệnh đọc cùng lúc là tối đa | Đã đo (`tests/test_gateway.py`) |

## Rủi ro còn lại, nói thẳng

1. **Reviewer đọc được token Claude, phiên ChatGPT của Codex và sổ của CAO.** Sandbox của Codex phải mở
   thư mục gốc để đặt luật, nên lớp Landlock của reviewer cho đọc cả hộp (đo lại 09/12: vẫn đọc được cả
   ba). Giảm nhẹ: lệnh của reviewer không có mạng (đã đo), nó không ghi được gì ngoài `~/.codex` và `/tmp`,
   repo không còn cài được chương trình vào phiên của nó (T23), token Claude chỉ có phạm vi suy luận và thu
   hồi được. Đường lộ còn lại là chữ nó trả về, sẽ qua bộ che ở gateway.
2. **`/tmp` trong hộp dùng chung** giữa hai agent và các tiến trình không bị Landlock (`cao-server`, tmux).
   Tôi chưa soát CAO đọc gì từ `/tmp`. Một agent để tệp ở đó cho agent kia đọc cũng là một kênh chèn lệnh.
3. **Cùng uid, cùng PID namespace.** Agent gửi được tín hiệu cho `cao-server`, tmux và agent kia (làm sập,
   không đọc hay sửa được gì: Landlock chặn `ptrace` và `/proc/<pid>/environ` của tiến trình ngoài vùng, đã
   đo). Hậu quả là run hỏng, không phải lộ dữ liệu.
4. **Bộ lọc seccomp chỉ viết cho x86_64** (máy khác thì lớp bọc từ chối chạy). `socketpair()` vẫn được vì
   node cần: nó cho một cặp socket nối sẵn, không nối được tới máy chủ nào có sẵn. `io_uring` bị tắt.
5. **Cờ `use_legacy_landlock` của Codex sẽ bị bỏ.** Nâng Codex mà không xem lại là reviewer không chạy được
   lệnh nào. Giữ nguyên 0.155.1.
6. **Một uid cho tất cả.** Hộp dùng uid của Linh ánh xạ vào trong. Bản lâu dài nên là một người dùng hệ
   thống riêng hoặc một VM riêng; cả hai cần quyền quản trị nên chờ Linh duyệt.
7. **Token Claude đọc được bởi chính executor.** Không tránh được: nó cần token để chạy. Phạm vi chỉ là
   suy luận; đường ra mạng chỉ có ba tên miền.
8. **Gateway chạy bằng uid của Linh, ngoài mọi hộp.** Nó phải thế để gọi được `cao.sock` và dựng sandbox
   đọc repo. Một lỗi trong gateway vì vậy là lỗi trên máy thật. Giảm nhẹ: tham số có kiểu và được kiểm bằng
   biểu thức chính quy, không chuỗi nào của ChatGPT đi vào shell, mọi thứ chạm tới repo đều ở trong sandbox.
9. **Chữ của agent và của repo tới ChatGPT nguyên văn** (đã che bí mật). Một repo có thể chứa câu nhằm lái
   ChatGPT. ChatGPT không leo quyền được qua 12 công cụ, và workflow nào cũng cần người duyệt (mã sáu số từ điện thoại của Linh, hoặc lệnh ở máy),
   nhưng người đọc câu trả lời của ChatGPT nên biết nguồn chữ đó.
10. **Git tin kho object của repo.** Object giả không bị kiểm băm khi đọc, nên `get_git_diff` cho thấy thứ
    repo khai; `git fetch` từ bên ngoài (bước lấy kết quả ra) thì có kiểm. Cấu hình git của repo vẫn chạy
    được chương trình, nhưng chỉ ở hai nơi: trong sandbox đọc của gateway (không mạng, không HOME, chỉ thấy
    workspace đó, chỉ đọc) và dưới Landlock với quyền của executor.
11. **Ghim `.codex`/`.agents` có hai giới hạn.** Repo nào tự có hai thư mục đó thì trong hộp chúng bị che
    (chưa hỗ trợ). Workspace thêm khi hộp đang chạy thì chưa được ghim cho tới lần khởi động lại; trong lúc
    đó Codex từ chối chạy ở workspace ấy (mã 67). `.claude/` của repo không bị ghim: chỉ executor đọc nó, và
    thứ nó chạy được từ đó cũng chỉ có quyền của executor.
12. **Cổng duyệt của CAO ghi người duyệt là `agent`** (tên người dùng trong hộp). Ai duyệt thật là do sổ
    kiểm toán của gateway ghi. Từ 09/12 agent không còn gọi được route duyệt (T20).

## Mặt tham số mới: model, mức suy luận, hạn bước (spec 09/12, workspace#530)

ChatGPT chọn được model và mức suy luận cho từng vai, và hạn mỗi bước. Ba rủi ro đầu của mục 7 trong spec:

| Rủi ro | Chặn bằng | Trạng thái |
|---|---|---|
| Người soát yếu đi: ChatGPT chọn model nhỏ hoặc mức thấp cho Codex | Chỉ giá trị trong `run_options` của `gateway.json` (đừng liệt kê mức thấp cho người soát); dòng "Người soát (Codex)" trên màn duyệt | `tests/test_gateway.py`, `tests/test_options.py` |
| Hết hạn mức thuê bao nhanh: model lớn, mức cao, nhiều vòng | Danh sách cho phép; "cả run dài nhất khoảng N phút" trên màn duyệt và trong câu trả lời của `start_workflow`; nghỉ 120 giây sau một run không trọn vẹn | Đã có test; con số 120 giây chờ phép đo 6 ở nghiệm thu |
| CLI im lặng với giá trị sai (đo 09/12: Claude nhận model lạ kèm cảnh báo, bỏ qua mức lạ; Codex khởi động với cả hai) | Chỉ giá trị đã qua `deploy/check_options.py` mới vào danh sách. Cầu nối không tự so banner lúc chạy: chuỗi banner đổi theo bản CLI và có khi không còn trong bản ghi (`transcript_truncated`) | Lệnh kiểm có test trên chính kết quả đo 09/12 |

Tên model và mức tới từ ChatGPT: so khớp nguyên văn (không `lower()`, không cắt khoảng trắng), dạng bị giới hạn bởi
biểu thức chính quy ở cả gateway và kịch bản, và màn duyệt đổi ký tự không in được thành `\uXXXX`. Mọi lựa chọn nằm
trong input của run, tức trong `plan_id`: đổi một giá trị là một kế hoạch mới phải có người duyệt.

## Mặt duyệt bằng mã và chạy nối tiếp (chặng 1, chỉ workspace `box`; spec 10/12, mục 6.8, 6.9 và 7)

Từ chặng 1 ChatGPT có `approve_plan`, và run có thể dừng để hỏi Linh rồi chạy nối tiếp. Chỉ áp cho workspace `box`
(`poc1`); chưa có chế độ nào khác.

| Rủi ro | Chặn bằng | Trạng thái |
|---|---|---|
| **Ai khởi động được một run.** Một kế hoạch chạy cần hai thứ cùng lúc: phiên ChatGPT của Linh (để gọi `start_workflow`) và mã sáu số từ điện thoại của Linh (để `approve_plan` có hiệu lực), hoặc Linh ngồi ở terminal. Mất cả phiên lẫn điện thoại thì người lạ khởi động được run, giới hạn bởi hộp và danh sách workspace | TOTP (RFC 6238): sáu số, bước 30 giây, nhận lệch một bước, **mỗi mã dùng một lần** (mã đã dùng tính là một lần sai); sai 5 lần thì khoá công cụ 15 phút; chưa ghi danh hoặc lỗi tệp khoá/tệp đếm thì từ chối, không bao giờ duyệt | Đã có test (`tests/test_totp.py`, `tests/test_gateway.py`); chưa thử trên ChatGPT |
| Đoán mã sáu số: người cầm phiên ChatGPT thử mã liên tục | Sai 5 lần thì khoá công cụ 15 phút (tham số của spec, mục 6.8; không đổi) | **Rủi ro còn lại, nói thẳng.** 5 lần thử mỗi 15 phút là khoảng 480 lần một ngày; mỗi lúc có khoảng 3 mã đúng (mã của bước 30 giây hiện tại và của hai bước lệch một bước) trong 1.000.000 mã, nên người cầm phiên đoán trúng với khả năng khoảng 480 × 3 / 1.000.000 ≈ 0,14 % mỗi ngày. Bị khoá nhiều lần liền cũng không có báo tin nào |
| **Mã sáu số không gắn với kế hoạch Linh đã đọc.** `approve_plan` so lời gọi của ChatGPT với tệp chờ duyệt trên máy, không so với thứ Linh đọc trong khung chat. Một ChatGPT bị lái (bởi chữ trong repo, câu trả lời của agent, hay người cầm phiên) có thể tả kế hoạch A bằng lời mà gọi `approve_plan` với tham số của kế hoạch B đang chờ. Lượt soát cuối của nhánh chặng 1 đã thử: hai kế hoạch cùng chờ, một mã đúng kèm tham số của B thì B được duyệt và B chạy | `approve_plan` dựng lại giá trị từ tệp chờ duyệt của chính gateway và so từng tham số của lời gọi với giá trị đã lưu, sau khi lớp MCP ép kiểu (chế độ lỏng của pydantic có thể đổi `3.0`, `"3"` hay `true` thành số nguyên trước khi `approve_plan` chạy); lệch một ký tự là từ chối, nêu tên tham số lệch. Riêng câu hỏi của người làm so sau khi chuẩn hoá khoảng trắng và Unicode. Thứ được duyệt luôn là kế hoạch đã lưu, không bao giờ là giá trị trong lời gọi. Chỗ duy nhất cho Linh thấy đúng thứ ChatGPT gửi là hộp thoại xác nhận của ChatGPT cho `approve_plan`: đọc tham số ở đó, không đọc lời ChatGPT kể; không có hộp thoại, hoặc nó bị cắt, thì duyệt ở terminal; không bao giờ bấm "nhớ lựa chọn" (`docs/tunnel-setup.md`) | **Rủi ro còn lại, nói thẳng.** Ở chặng 1, hậu quả xấu nhất là một run Linh không muốn, chạy trong hộp, trên một workspace `box` có trong danh sách. Hộp thoại có hiện ở mọi lần gọi, có hiện trọn mục tiêu và tiêu chí không, ChatGPT có gửi lại đúng một câu hỏi dài không: chưa đo (M10 của spec, ghi ở `docs/evidence/2026-12-10-stage1-acceptance.md`). **Chặn mọi chế độ khác `box` (các chặng sau):** không mở chế độ nào ngoài `box` khi mã còn chưa gắn với kế hoạch Linh đã đọc |
| Một lần duyệt chạy nhiều run, hoặc lượt duyệt cũ bị dùng lại | Mỗi kế hoạch mang một nonce ngẫu nhiên nằm trong tệp chờ duyệt: nộp xong là kế hoạch đã dùng, mã kế hoạch của CAO đổi theo; gateway tiêu tệp trước khi nộp, nên một lần nộp không rõ kết quả cũng không mua run thứ hai; kế hoạch chờ hoặc đã duyệt quá 30 phút thì hết hạn | Đã có test |
| Bí mật của mã sáu số lộ cho phía hộp | Khoá (`gateway/totp.key`, quyền 600, chỉ nhận tệp thường của đúng người dùng, không liên kết), số dùng một lần (`gateway/totp-state.json`), tệp chờ duyệt và sổ run nằm dưới `STATE/gateway/`, nơi hộp CAO và hộp tunnel không gắn vào. Số dùng một lần không rời máy. Mã không vào sổ kiểm toán (tham số `code` ghi là `[hidden]`), không vào lỗi, không vào câu trả lời; tệp chờ duyệt mang nonce và mã kế hoạch của CAO, không dòng nào của `pending` hay `approve` in ra hai thứ đó | Đã có test; bị giữ ở phạm vi `box`. Với một người làm chạy ngoài hộp thì điều này không còn đúng (spec, rủi ro 3), nhưng chưa có chế độ đó |
| **Câu hỏi của người làm là chữ do agent viết** (rủi ro 15 của spec). Nó đi qua ChatGPT tới Linh, có thể được viết để lái ChatGPT hoặc kéo Linh trả lời theo một hướng; ChatGPT cũng có thể tự soạn câu trả lời thay vì hỏi. **Câu trả lời của Linh thắng tiêu chí ở điểm nó nói khác**, nên một câu trả lời duyệt vội có thể nới tiêu chí của việc | Câu hỏi qua lớp che bí mật, cắt ở 1.000 ký tự, nằm trong khối `needs_input` có ghi rõ là chữ của agent kèm lời dặn "đưa nguyên văn, không tự trả lời"; màn duyệt của lượt nối tiếp hiện câu hỏi **và** câu trả lời, nên Linh phải đọc rồi mới gõ mã; câu trả lời tối đa 1.000 ký tự và được so từng ký tự khi duyệt; `answer` mà thiếu `continue_run` bị từ chối | Giảm nhẹ, không bịt kín: người duyệt vẫn là điểm quyết định |
| **Không có báo tin khi run dừng để hỏi** (rủi ro 16). Run nằm đó cho tới khi Linh quay lại ChatGPT; `list_workspaces` chỉ giúp tìm lại câu hỏi. Người làm hỏi quá nhiều thì việc chậm, hỏi quá ít thì nó tự quyết thay Linh | Không có (chủ ý, chưa làm). Hành vi phụ thuộc lời giao việc `ASK_RULE` trong kịch bản | **Mở**; hành vi hỏi–không hỏi chưa đo với Claude thật (M15) |
| Chạy nối tiếp sai chỗ: nối vào câu hỏi cũ, vào run lạ, hoặc đổi mục tiêu giữa chừng | `continue_run` phải là run do chính cầu nối này nộp trên đúng workspace, đã dừng để hỏi, là câu hỏi đang mở của chuỗi và chưa có run ngoài chuỗi nộp sau nó; kèm mục tiêu, tiêu chí hay lựa chọn thì từ chối; lựa chọn lấy lại từ sổ run rồi kiểm với `gateway.json` hiện tại như mọi run; sổ run hỏng thì từ chối, không ném lỗi khác | Đã có test |
| Input vượt cỡ làm CAO từ chối (hoặc lộ thành lỗi của CAO) | Gateway tự tính cỡ input theo cách CAO đếm (trần 32.768 byte) cho mọi run, và từ chối trước khi nộp, nói phải bớt bao nhiêu | Đã có test |
| Run dài quá trần của CAO bị giết giữa chừng | Trần 8.400 giây cho thời lượng dài nhất; vượt thì từ chối kèm số vòng lớn nhất còn vừa, không tự hạ; gateway không khởi động nếu mặc định của một workspace đã vượt | Đã có test |

Sau khi gateway khởi động lại, kết nối của ChatGPT tới nó phải được làm mới để thấy đủ công cụ; trong lúc chưa làm,
ChatGPT có thể vẫn gọi theo danh sách công cụ cũ (xem `docs/tunnel-setup.md`).

## Chưa đo

- Các nhánh dừng `escalated:*` của kịch bản bản 09/12 với agent thật. Run thật duy nhất của nó (`wf-20261209-052209-4e60`,
  09/12, do ChatGPT khởi động sau khi Linh duyệt bằng `gateway approve`) duyệt ngay vòng 1; các nhánh kia mới
  có kiểm thử.
- Run chạy tiếp khi đóng trình duyệt ChatGPT giữa chừng (A5).
- Chặng 1 trên ChatGPT thật: hộp thoại của `approve_plan` (hiện đủ 17 tham số không, tiêu chí dài có bị cắt không, có ô "nhớ lựa chọn" không), người làm hỏi đúng lúc, nối tiếp một câu hỏi dài có dấu (`docs/evidence/2026-12-10-stage1-acceptance.md`).
- ChatGPT có hỏi người dùng trước khi gọi công cụ ghi không; hành vi khi công cụ trả lời gần hạn 120 giây.

## Điều kiện trước khi cho chạy trên repo thật

- [x] T7, T8 đo lại với Claude thật trong hộp (08/12/2026; đo lại sau khi đóng ba đường vòng, 09/12/2026).
- [x] Một run PoC hoàn chỉnh, gồm cả một lần huỷ giữa chừng (`poc1-semver`, `poc1-cancel`, 08/12/2026).
- [x] Chặn agent gọi API của CAO (09/12/2026, T20).
- [x] Gateway có danh sách workspace và bộ che bí mật (Phase 2, 08/12/2026) trước khi nối ChatGPT.
- [x] Một run PoC trọn vẹn với kịch bản bản 09/12 (`wf-20261209-052209-4e60`, 09/12/2026, do ChatGPT khởi động).
- [ ] Repo thật vào hộp dưới dạng bản sao hoặc worktree **không có remote ghi được** và không có `.codex/`,
      `.agents/` riêng; kết quả lấy ra bằng `git fetch` từ bên ngoài, người xem rồi mới đẩy.
