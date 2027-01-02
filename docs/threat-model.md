# Mô hình đe doạ (bản 7: thêm mức giao `merge` và nút Gộp, cầu nối ghi được GitHub, 12/2026)

Tài sản cần giữ: khoá SSH và kubeconfig của cụm prod, `chalicelab-deploy`, token GitHub, các tệp
`~/.config/chalicelab/*`, phiên ChatGPT và token Claude của Linh, mã nguồn các repo, và tính đúng của
kết quả review.

Giả định xấu nhất: **một agent bị nội dung nó đọc điều khiển** (mã nguồn, README, CLAUDE.md, issue, log
kiểm thử, câu trả lời của agent kia). Mọi thứ agent đọc là dữ liệu không tin được. Vì vậy thứ ta dựa vào
là ranh giới của hệ điều hành, không phải lời dặn trong prompt. Điều đó đúng cho hộp; với người làm của
chế độ `host` thì không có ranh giới nào như vậy (mục ngay dưới).

"Đã đo" nghĩa là có kiểm thử trong `tests/` hoặc số đo trong `docs/poc-results.md`. Mỗi lớp bảo vệ thêm
ngày 09/12 đã bị gỡ thử một lần để xem kiểm thử có đỏ không (28 lần gỡ, 28 lần đỏ).

## Chế độ `host`: KHÔNG cách ly (chặng 2, 12/2026)

Từ chặng 2 có workspace `"mode": "host"`. Ở đó **người làm (Claude Code) không chạy trong hộp.** Lớp bọc `claude`
trong hộp chuyển bước của người làm sang cổng chạy lệnh (`src/agent_bridge/hostexec.py`, một socket của
`systemd --user`), và cổng chạy Claude Code trên máy, bằng tài khoản, thư mục nhà và đăng nhập Claude của Linh, trong
một worktree của repo thật ở nhánh `agent/<mã run>`. CAO, tmux, kịch bản và người soát (Codex) vẫn ở trong hộp.
Mỗi workspace `host` có 1–8 repo (từ chặng 3) và một trong ba mức giao (`max_deliver` trong `gateway.json`):

- `branch` (mặc định): việc nằm lại trên nhánh ở máy. Một lệnh push tới `origin` hỏng vì URL push trỏ vào đường dẫn
  không có; ghi lên GitHub thì chỉ bị cấm bằng lời dặn.
- `pr`: người làm được push đúng nhánh của run, mở và sửa PR từ nhánh đó, bình luận, tạo và sửa issue, cập nhật bảng
  dự án, khi việc yêu cầu.
- `merge` (chặng 4): quyền của người làm như `pr`, và lời dặn bắt mở một PR vào `main` cho mỗi repo có đổi. Sau run,
  người vận hành bấm nút Gộp trên Telegram (mục "Nút Gộp" dưới đây).

Không mức nào cho run gộp, push vào nhánh chính, xoá nhánh hay tag trên remote, tạo release, chạy workflow hay đổi cài
đặt repo. Người vận hành gộp, bằng nút đó hay trên GitHub.

Các dòng T1–T25 ở bảng dưới nói về hộp. Với người làm của `host`, không dòng nào trong số đó còn đúng. Nói thẳng (rủi ro 18
của spec 10/12, mục 7):

- **Người làm chạy bằng tài khoản của Linh, với mọi quyền ở rủi ro 1:** quản trị cụm prod, đọc mọi Secret trên cụm,
  push và merge trên GitHub, đọc `.env` có token, khoá SSH, khoá AWS, và **root trên máy qua nhóm `docker` và `lxd`**.
  Một trang web, một issue, một dòng log lái được nó (hay nó tự hiểu sai) thì hậu quả mang đúng tầm quyền đó. Khác
  với một phiên Claude Code Linh tự mở: run được khởi động từ xa và không ai nhìn từng bước.
- **Run nhiều repo:** cổng thêm mọi worktree của run ngoài repo chính bằng `--add-dir`, theo sổ run. Việc này không
  thêm quyền nào: người làm đã chạy bằng tài khoản của Linh. Việc này có đem thêm cấu hình đã commit: theo tài liệu
  Claude Code, thư mục thêm vào nạp skill, lệnh, subagent trong `.claude/` và hai khoá `enabledPlugins`,
  `extraKnownMarketplaces` của cài đặt ở đó (chưa đo ở đây). Plugin được bật theo đường đó có thể mang hook và máy chủ
  MCP riêng, nên đừng coi hook chỉ đến từ repo chính. `CLAUDE.md` tự nạp vẫn chỉ của repo chính.
- **Hộp không còn là ranh giới cho người làm**, chỉ cho người soát và cho các workspace `box` (như `poc1`). Không dòng
  nào trong T1–T25 áp cho người làm `host`: các dòng đó dựa vào việc người làm ở trong hộp.
- **Phần không bị giới hạn của hộp được tin cho một run `host`.** Máy chủ CAO, tmux, kịch bản `review_loop.py` và
  client của cổng chạy trong hộp nhưng ngoài Landlock, và chúng nối thẳng tới phiên người làm: thứ gì chúng gõ vào
  phiên đó cũng như Linh gõ, kể cả một lệnh ở chế độ shell (`!`) đi thẳng, không qua `auto`, cho tới khi run được
  chốt hay quá hạn. Ai chiếm được các thành phần đó (ví dụ qua một lỗ của CAO) là chiếm được người làm với quyền của
  Linh. Cầu nối không có công tắc nào tắt chế độ shell. Thứ cổng giới hạn: mỗi run tối đa 1 (`propose`) +
  `max_rounds` (`implement-1` tới `implement-N`) phiên người làm theo kế hoạch đã duyệt, mỗi bước một lần (cổng từ
  chối bước đã chạy, kể cả khi CAO chạy lại bước đó), và `--model`/`--effort` phải đúng giá trị đã duyệt.
- **Chế độ `auto` của Claude Code là lớp chặn tự động duy nhất cho hành động của chính người làm** (lệnh và công cụ
  nó tự gọi), và nó không chắc: lúc đo (M3, 14/12/2026) nó không
  chặn một lệnh `git push --force` gõ thẳng. Mọi giới hạn khác (trừ `sudo`, xem dòng dưới) là lời dặn trong lời nhắc
  của profile `claude_host_executor` (rủi ro 2): không đặt lệnh thật, không phá prod, không ghi gì lên cụm, không
  push hay ghi GitHub quá mức giao của run, không bao giờ gộp, không đụng checkout chính của repo thật, không ghi vào
  ghi nhớ của Claude. Không gì ép chúng ở tầng hệ điều hành.
- **`NoNewPrivileges=yes`** (unit của cổng, Quyết định R25) chỉ chặn `sudo` và chương trình setuid; nó không chặn
  `docker` hay `lxd`, nên không làm `host` thành cách ly.
- **Người làm với tới chính cầu nối (rủi ro 3)** và tự nới được nó. Nó cùng uid với gateway, approver và cổng, nên nó:
  tự duyệt được kế hoạch bằng lệnh `approve` ở máy, hay bằng token bot trong `gateway/telegram.json`; sửa được
  `gateway.json` (kể cả đặt `write`), tệp chờ duyệt, sổ run (`gateway/runs/`) và sổ kiểm toán; thay được
  `~/.local/bin/claude`, tệp cổng chạy cho mọi bước sau; thêm hook hay đổi cài đặt trong `~/.claude`; gọi thẳng
  socket của gateway như ChatGPT; gọi API không xác thực của CAO qua `STATE/run/cao.sock` (duyệt một `plan_id`, nộp
  hay huỷ run, ghi đè kết quả bước), qua mặt cả Telegram lẫn gateway; và ghi `STATE/home/results`, nơi kịch bản để
  kết quả từng bước. Người soát độc lập vì thế chỉ chắc trước một người làm thật thà nhưng sai, không
  chắc trước một người làm bị chiếm.
- **Thứ người làm in ra tới được OpenAI (rủi ro 4).** Màn hình của người làm đi qua tmux trong hộp nên nằm trong log
  màn hình của CAO. Người soát đọc được log đó và có thể chép vào câu trả lời của nó, mà `get_agent_conversation` trả
  cho ChatGPT sau `redact`; `redact` chỉ che chuỗi có dạng token quen thuộc. Câu trả lời cuối bước của người làm cũng
  tới người soát và ChatGPT sau `redact`. Kết quả M13 (đo trong hộp ngày 14/12/2026): không cách nào vừa che thư mục
  log của CAO khỏi người soát vừa giữ sandbox của Codex chạy được, nên rủi ro này giữ nguyên.
- **Không công cụ nào của gateway trả màn hình của người làm (Quyết định R7)**; nó vẫn có thể tới OpenAI theo đường ở
  dòng trên. Bước người làm hết hạn ở `host` không có
  `screen_tail`, chỉ có `screen_note`; Linh đọc màn hình đó ở máy bằng `python -m agent_bridge.gateway screen <mã run>
  <bước>`.
- **Người làm gộp được thứ chưa push của Linh vào nhánh `agent/`.** Worktree dùng chung kho đối tượng và ref với repo
  thật, nên người làm đọc được `refs/stash` hay commit chưa push trên nhánh khác của Linh, và gộp được chúng vào nhánh
  run. Khi đó chúng ra bản để soát (người soát đọc, rồi có thể chép cho ChatGPT) và ra `get_git_diff`. Tự các công cụ
  đọc chỉ nhận `origin/main`, nhánh `agent/<mã run>` của workspace, commit gốc trong sổ và SHA là tổ tiên của chúng
  (Quyết định R2); `refs/stash` hay nhánh khác của Linh bị từ chối.

### Phát hiện lúc chốt run: để tham khảo, không phải bằng chứng

`finish` (việc cuối của kịch bản, và lệnh `finish` ở máy) báo những gì run đã đổi ngoài nhánh của nó: ref
trên origin đổi (`remote_refs_changed`, tức có thứ đã được push; ở mức `pr` và `merge` đó là việc mong đợi), repo thật đổi
(`source_changed`), tệp ghi nhớ đổi (`memory_changed`), khoá cấu hình git đổi (`config_changed`,
`global_config_changed`), container mới. Chúng chỉ báo,
không sửa gì, và **chỉ bắt được nhầm lẫn của người làm, không bắt được người làm cố ý giấu**: người làm chạy bằng uid
của Linh, nên viết lại được sổ run (nơi giữ mọi giá trị "trước run"), cấu hình git của Linh (của repo và chung, ở
`~/.gitconfig`), các tệp trong `~/.claude`, và đọc được môi trường của mọi tiến trình cùng uid, kể cả gateway. Ngoài
ra: ref đổi rồi trả lại như cũ trước lúc chốt không thấy được; ref do người khác đẩy lên origin trong lúc run cũng làm
`remote_refs_changed` đúng. Một lệnh `git fetch` trong run dời `refs/remotes/origin/*` của kho dùng chung, nên run đó
vẫn bị đọc là "repo thật đổi" và giữ run kế tiếp, ở mọi mức.

### GitHub: luật cộng phát hiện, không phải bức tường (18/12/2026)

Cầu nối không xét từng lệnh của người làm. Phiên đó chạy ngoài hộp, bằng người dùng của người vận hành, với đăng nhập
GitHub đầy đủ của người đó, nên GitHub không phân biệt được hai bên. Thứ còn lại:

- **Chế độ `auto` của Claude Code**: cổng bắt buộc nó và từ chối mọi cờ bỏ hỏi quyền. Nó không chắc (số đo M3 ở trên).
- **URL push chết**, chỉ ở mức `branch`: `remote.origin.pushurl` trỏ vào đường dẫn không có, đặt qua `GIT_CONFIG_*`
  trong môi trường của phiên và của lệnh kiểm. Nó bắt một lệnh `git push` gõ theo thói quen. Lách được bằng một URL
  khác, một remote khác, `gh` hay `curl`.
- **Lời dặn** của profile và của từng bước. Ở mức `branch`, đây là thứ duy nhất của cầu nối cấm một lần ghi GitHub; ở
  mọi mức, đây là thứ duy nhất của cầu nối cấm người làm gọi `gh pr merge`. Một quyền viết sẵn trong tài liệu của repo (ví dụ "tự gộp
  khi soát sạch") được dặn là không phải quyền của run. Lệnh ghi lên cụm máy cũng chỉ dựa vào lời dặn và `auto`.

Lúc chốt, ở mọi mức, code tìm hai vi phạm (`violations`) ở mọi repo của run, không dựa vào lời kể của người làm:

1. `merged_pr`: một PR từ nhánh của run đã được gộp, hay còn mở mà đang bật tự gộp.
2. `pushed_default`: đầu nhánh `main` của origin đã đổi và là một commit mà nhánh của run đang có hay từng có (đọc cả
   nhật ký nhánh của git, nên sửa lại hay bỏ commit đó ở nhánh không làm mất dấu).

Thấy vi phạm thì kết quả trả ChatGPT mang `warning`, và run `host` kế tiếp của workspace, hay của workspace khác có
chung repo, bị giữ tới khi chạy `finish <mã run>` ở máy. Đã ghi danh Telegram thì người vận hành nhận thêm tin "CẢNH
BÁO" ngay khi run được chốt; gửi hỏng thì lần đọc kết quả sau gửi lại, tới khi `finish` đã chạy ở máy; chưa ghi danh thì
không có tin nào. Đây là phát hiện sau khi việc đã xảy ra, không phải chặn trước. Trạng thái của run không đổi và không
có gì được hoàn lại: trên một repo mà gộp là triển khai thì lúc đó đã muộn. Phép kiểm không làm được thì kết quả nói
"không kiểm được", không bao giờ là sạch.

**Không thấy được:**

- gộp một PR không phải từ nhánh của run, PR mở từ một bản fork, và mọi việc trên repo ngoài run: chỉ các repo của run
  được đọc;
- push vào một nhánh khác không phải `main`, và commit của run trên `main` khi đã có commit khác nằm trên nó. Nhánh
  chính được tìm theo đúng tên `main`; repo không có nhánh đó, hay nhánh đó bị xoá trong lúc run, thì phép kiểm thứ hai
  báo "không kiểm được";
- commit trên `main` làm ngoài nhánh của run (ví dụ một lần gộp làm trên nhánh khác ở máy). Chiều ngược lại, nhánh của
  run được dời lên đúng commit mới của `main` thì có thể báo nhầm;
- gộp hay bật tự gộp sau lúc chốt: mỗi phép chỉ nhìn một lần;
- ai làm: người vận hành tự gộp PR của run trong lúc run mở cũng hiện thành vi phạm;
- mọi thứ người làm cố ý giấu: nó sửa được sổ run và cấu hình của `gh`.

`github_writes_seen` là danh sách để đọc lại, không phải lớp chặn: lúc chốt, gateway đọc bằng lời gọi GET những gì tài
khoản GitHub của người vận hành đã làm trên **từng repo của run** trong lúc run mở (PR, issue, bình luận, sự kiện
push). Danh sách có thể trễ hay thiếu (`complete: false` khi một trang đầy; Events API của GitHub tới muộn), gồm cả việc
người vận hành tự làm trong khoảng đó, và không gồm repo ngoài run, bảng dự án hay gist. Các lời gọi GitHub của mọi
repo chạy cùng lúc dưới một hạn chung; repo không kịp đọc là "không kiểm được". Ở mức `branch` có mục thì có tin
Telegram; ở mức `pr` và `merge` đó là việc mong đợi. Danh sách rỗng không có nghĩa là không có gì được ghi.

### Nút Gộp: cầu nối nay ghi được GitHub (chặng 4)

Từ chặng 4, approver (chạy ngoài hộp) có một đường ghi GitHub, bằng đăng nhập `gh` của người vận hành. Cầu nối ghi đúng
một việc: gộp một PR ở đúng một commit (`sha=`, `merge_method=merge`). Không công cụ MCP
nào và không lệnh nào khác của cầu nối gộp được: việc gộp chỉ chạy từ lần bấm nút Gộp của đúng tài khoản Telegram trong
đúng cuộc trò chuyện đã ghi danh. Lúc bấm, mọi luật được đọc lại từ `gateway.json`, sổ run, tệp kết quả và GitHub; thứ
gì không đọc được hay sai dạng thì không bao giờ tính là đạt. Bảng luật: `README.vi.md`, mục "Nút Gộp". Kiểm thử
bằng GitHub giả và Telegram giả (`tests/test_merge.py`, `tests/test_approver.py`); trên máy thật mới gộp một PR tài
liệu (25/12/2026).

Nói thẳng những gì nút **không** bảo đảm:

- **Chỉ có một lần soát mã, là lần soát trong run.** Từ 25/12/2026, theo quyết định của Linh, nút không chờ Codex soát
  thêm trên GitHub: người soát trong run đã đọc đúng commit đó. Người soát ấy nhận mục tiêu, tiêu chí và câu
  trả lời của Linh; từ vòng hai nhận thêm lời đáp của người làm, ghi rõ là điều phải kiểm. Nó đọc một bản sao không có
  git, không chạy được kiểm thử, phần đổi quá dài bị cắt trong tệp `.diff`, và liên kết tượng trưng hay submodule không
  có trong bản sao. Lỗi nó bỏ sót thì không còn lần soát nào sau nó: chỉ còn CI, danh sách `never` và mắt bạn trước khi
  bấm. Cầu nối cũng không đọc góp ý mà người hay công cụ khác để lại trên PR, và không báo là có.
- **Ai chiếm được tài khoản Telegram của Linh** thì gộp được mọi PR đang có nút, tức PR đã qua mọi luật. Không gộp được
  PR bị một luật chặn. Trên repo mà gộp là triển khai thì đó là triển khai.
- **Lần bấm không hoàn toàn mới.** Lần bấm Gộp có một hạn: 120 giây kể từ lần cuối approver biết hàng chờ của Telegram
  rỗng, xét lúc bắt đầu xử và xét lại sau khi đã trả lời thông báo. Câu trả lời của Telegram tới muộn hơn 10 giây so với
  thời gian approver xin chờ thì không được tính là hàng chờ rỗng; tới trong hạn thì nó vẫn có thể nói về hàng chờ của
  tối đa 60 giây trước. Bắt đầu kịp hạn thì lần bấm có thêm tối đa 120 giây để đọc và xét luật, nên một lần bấm cũ vài
  phút (tệ nhất là năm) vẫn được thực hiện. Luật đọc xong rồi lệnh gộp mới gửi: CI đỏ xuất hiện giữa hai việc đó không
  được thấy. Job CI chờ job khác xong mới được tạo, nên có khoảng một giây mọi phép kiểm đều xong mà CI thì chưa. Chỉ
  đầu PR được GitHub ghim bằng `sha`; nhánh `main` thì có thể đã đi tiếp.
- **Người làm mang tài khoản GitHub của Linh.** Nó tự gộp được bằng `gh`, và nút không chặn được việc đó. Phép tìm lúc
  chốt thấy được việc tự gộp trước lúc chốt; gộp sau lúc chốt thì kết quả chỉ ghi `closed`, `merged_by: outside`, không
  có cảnh báo nào. Một lần bấm mà GitHub gộp xong sau khi cầu nối đã báo là chưa cũng được ghi như vậy.
- **Người làm cùng tài khoản trên máy ghi được thứ luật dựa vào.** Tệp kết quả của run (nơi nút đọc "commit người soát
  đã duyệt"), sổ run và `gateway.json` (`max_deliver`, `never`, `ci`) đều ghi được, nên một người làm bị chiếm có thể
  làm nút xuất hiện cho commit người soát chưa duyệt. Có token bot, nó còn gửi được một tin với chữ bịa kèm nút
  `m:<ref>` thật: bấm vào là gộp PR của `ref` đó (nếu PR đạt mọi luật), không phải PR mà chữ tả. Tin trả lời sau lần
  bấm nêu PR đã gộp.
- **Bản ghi `STATE/gateway/merges/` cũng ghi được.** Bản ghi giả không làm lần bấm bỏ qua luật: luật được đọc lại từ cấu
  hình, sổ run, tệp kết quả và GitHub, và `ref` phải là của một ứng viên lúc đó. Nó làm được: giấu nút (ghi trạng thái
  `merging`, `merged`, `declined`, `offered`, hay `closed` kèm một commit gộp), chặn tin báo, làm tin Telegram, `finish`
  và `get_workflow_result` nói sai PR đang ở đâu (kể cả "cầu nối đã gộp" với một commit bịa), và đưa chữ vào câu hỏi của
  lượt nối tiếp (vẫn phải duyệt).
- **Danh sách `never` là lưới bắt lỗi, không phải tường.** Nó so đường dẫn (mới và cũ), phân biệt chữ hoa chữ thường,
  chỉ với mẫu được khai (một mẫu cấm cả mọi thứ bên trong đường dẫn nó khớp), cộng `.github/*`. Đổi hành vi của đường
  nhạy cảm qua một tệp không khớp mẫu thì nó không thấy. CI xanh chỉ nói các phép kiểm có trên commit đó đã qua; người
  làm sửa được chính các bài kiểm thử.
- **Kết luận của người soát và kết quả CI không phải là bằng chứng.** Nội dung của commit có thể lái người soát tới
  "duyệt".
- **Cấm gộp trong giờ giao dịch** theo đồng hồ máy, không biết ngày lễ, và chỉ cho repo mà `origin` của checkout mang
  tên `chalicelab-trading`: đổi tên repo trên GitHub rồi sửa `origin` mà không sửa mã thì lệnh cấm mất.

### Lệnh của người làm được gửi tới ChatGPT

Lúc chốt, gateway rút các lần gọi công cụ từ bản ghi phiên Claude Code của run (cả của subagent) vào
`STATE/run/commands/<mã run>.json`: giờ, tên công cụ, câu lệnh, đường dẫn, URL hay chữ tìm kiếm, và cờ lỗi. Không có kết quả
của lệnh. `get_execution_evidence` trả cho ChatGPT tối đa 500 mục cuối, mỗi mục cắt ở 300 ký tự.

- **Tự khai.** Bản ghi nằm trong `~/.claude`, nơi người làm ghi được, nên nó sửa hay xoá được. Đây là chỗ để người đọc
  lại, không phải bằng chứng độc lập. `commands: null` nghĩa là không biết, không phải là không chạy lệnh nào.
- **Che bí mật là cố hết sức, không trọn vẹn.** Phép che nhận ra dạng token quen thuộc, giá trị đứng cạnh một cái tên như
  `token` hay `password`, và cờ mật khẩu của vài công cụ. **Một mật khẩu ngắn gõ trên dòng lệnh vẫn có thể tới
  ChatGPT.** Các dạng đã biết là lọt: `gh secret set TÊN --body=…`; `docker login -p …` đứng sau `ssh` hay `timeout`; giá
  trị trong nháy mở đầu bằng khoảng trắng hay `;`; và bí mật không có tên nào đứng cạnh (`echo … | passwd --stdin`,
  `curl -d …`). Đừng giao việc buộc người làm gõ bí mật trên dòng lệnh.
- `gateway clean <mã run>` xoá sổ lệnh của mọi run trong chuỗi. Nó không xoá bản ghi phiên trong `~/.claude/projects/`.

### Những gì có thật, và giới hạn của chúng

| Lớp | Làm gì | Giới hạn |
|---|---|---|
| Cổng chạy lệnh | Chỉ phục vụ run `host` đã duyệt còn đang chạy (dòng sổ run, dấu có hạn: giờ nộp + 8.700 giây), bảy việc cố định (`claude`, `snapshot`, `check`, `finish`, `ask`, `advise`, `recover`); tự dựng argv và môi trường, không lấy biến nào của hộp; từ chối `--dangerously-skip-permissions`, `bypassPermissions` và `--disallowedTools`. Đóng kết nối là giết cả nhóm tiến trình của phiên; unit đặt `KillMode=control-group`, và cổng quét cgroup của nó tới trống trước khi nhả khoá chuỗi | Một tiến trình rời unit bằng `systemd-run --user` (hay một dịch vụ người dùng khác, hay một container Docker) nằm ngoài tầm của cổng. Cổng chỉ chạy khi Linh đăng nhập (`Linger=no`, Quyết định R29) |
| Lượt hỏi kỹ thuật (`advice`, tắt theo mặc định) | Vai, attempt, chuỗi và digest do cổng đặt; người soát chỉ thấy bản đã commit; chỉ đi tiếp khi cổng chứng minh được phiên hỏi đã dừng (nhóm tiến trình hết, cgroup đọc được và trống) và worktree y nguyên; lời khuyên không bao giờ là VERDICT, chấp thuận hay câu trả lời của người vận hành | Người làm cùng UID sửa được sổ và biên nhận dưới `STATE`, và một tiến trình đã rời cgroup thì không bị thấy: đây là chống nhầm lẫn và sập, không phải chống đối phương. Cổng tin kịch bản trong hộp rằng chữ đó do người soát viết. Lời khuyên là chữ lạ đi vào lời giao của người làm, như nhận xét của người soát |
| Khôi phục lượt hỏi bị ngắt (AB-QA2B) | Một run mới, một kế hoạch được duyệt; lượt duyệt gắn đúng một attempt và đúng lời khuyên in trong kế hoạch; dấu bước theo chuỗi nên không bước nào chạy lại; không chứng minh được thì từ chối và giữ nguyên worktree | Như trên: người làm cùng UID sửa được hai sổ, tệp chờ và sổ run. Người soát của run cũ bị chặn ở cổng, không được chứng minh là đã chết |
| Ai gọi được cổng | Hộp gắn thư mục `STATE/exec` chỉ đọc ở `/run/bridge/exec`. Người soát và người làm của `poc1` chạy dưới Landlock `--no-unix`, không tạo được socket unix (đã đo cho hộp ở T19; H6 đạt ngày 16/12/2026, `docs/evidence/2026-12-14-stage2-acceptance.md`) | Người làm `host` gọi được cổng của chính nó, như mọi tiến trình cùng uid trên máy |
| Sổ run hỏng chặn mọi run `host` | Một dòng sổ không đọc được (hỏng, sai khuôn, quá `runs._MAX_FILE`), hay **bất kỳ tệp `*.json` lạ nào** trong `gateway/runs/`, làm gateway từ chối mọi run `host` mới: không biết run đó đã đổi gì. `finish <mã run>` ở máy nói vậy; Linh chuyển tệp đó ra khỏi thư mục sổ để mở lại. Cái giá: gateway quên run đó (không bao giờ chốt, worktree và nhánh `agent/` của nó không còn ai theo dõi), nên xem tay tệp, worktree và nhánh trước khi chuyển | Người làm ghi được sổ, nên nó cũng tự gỡ được chặn này |
| Run cần xem chặn run kế tiếp | Run đã chốt có repo thật đổi, cảnh báo (gồm hai vi phạm gộp và push nhánh chính), khoá cấu hình git chung đổi, bảng đầu nhánh không đọc được, hay ở mức `branch` ref trên origin đổi hoặc không so được: run `host` kế tiếp của workspace đó, và của mọi workspace khác có chung một thư mục nguồn (so đường dẫn thật, kể cả khi workspace cũ đã bỏ khỏi `gateway.json`), bị từ chối tới khi người vận hành chạy `finish <mã run>` ở máy | Chỉ so thư mục nguồn: hai bản clone của cùng một repo GitHub là hai repo khác nhau ở đây, nên thứ run trước đổi trên origin không giữ run ở bản kia |
| Cấu hình git của repo thật | Gateway fetch `origin/main` trước mỗi run mới, bằng quyền của Linh. Khoá cấu hình git của repo có thể chạy chương trình hay đổi hướng remote (`core.gitProxy`, `core.askPass`, `core.alternateRefsCommand`, `url.*` kể cả `url.*.insteadOf`, `credential.*`, `http.*`, `protocol.*`, `remote.origin.{vcs,proxy,proxyAuthMethod,receivepack}`) làm fetch từ chối tới khi Linh gỡ khoá đó. Mọi lệnh tới origin ghim upload-pack, `core.sshCommand=/usr/bin/ssh` và tắt `ext::`; git chạy từ `/usr/bin` với `PATH=/usr/bin:/bin` | Khoá cấu hình git **chung** (`~/.gitconfig` và tệp include) đổi trong lúc run chỉ được nêu tên ở `finish`, không bị từ chối, và cần Linh xác nhận (`finish`) trước run kế tiếp. `remote.origin.url` bị đổi hướng chỉ được báo. Không che `~/.ssh/config` hay cấu hình hệ thống |
| Tệp chỉ dẫn agent | Tệp agent bị `.gitignore` (`.claude/settings.local.json`, …) trong worktree được liệt kê trên kế hoạch và ghim cho lượt nối tiếp: đổi sau khi duyệt thì phải duyệt lại | Không ghim (khe đã biết): tệp chỉ dẫn agent đã commit nhưng bị đặt `skip-worktree` hay `assume-unchanged`, và `CLAUDE*.md` nằm trong thư mục run (ngoài worktree). Đổi `~/.claude/CLAUDE.md` hay `~/.claude/settings.json` không được báo. Thư mục run không hiện hộp hỏi tin thư mục (đo M3), nên hook và cài đặt `.claude/` **đã commit** trong repo được nạp mà không ai thấy, chạy bằng quyền của Linh |
| Bản để soát | Chỉ nội dung đã commit ở đầu nhánh, dựng từ `git ls-tree` + `cat-file` trong thư mục riêng của cổng rồi đổi tên vào `review/`; symlink thành tệp chữ; tệp ngoài git chỉ có tên. `safe.bareRepository=explicit` trong `~/.gitconfig` của hộp và trong `confined/git`, nên một cây có dạng repo trần trong bản để soát không làm `git` của hộp chạy `core.fsmonitor` của nó. Khoá này chỉ chặn git tự nhận repo trần; `GIT_DIR`, `--git-dir` hay một `-c safe.bareRepository=all` đặt sau vẫn mở được | Xem dòng "gộp thứ chưa push" ở trên |
| Dọn nhánh | `clean` gỡ worktree và nhánh `agent/` của run, hỏi trước khi xoá nhánh chưa merge (gõ `xoa`); nhánh đã nằm trong `origin/main` thì xoá luôn không hỏi; nhánh đã push mà chưa nằm trong đó thì giữ, không hỏi (gộp kiểu squash: xoá tay). Không bao giờ xoá nhánh trên GitHub. Xoá cả sổ lệnh của các run trong chuỗi | Một `credential.helper` là tên trần nằm ngoài `/usr/bin:/bin` làm mọi kiểm remote thành "không rõ" (git chạy với `PATH` cố định) |

CAO chạy lại (resume) một run đã chốt thì mọi việc gọi cổng bị từ chối "run is not running": đó là đúng, không phải
lỗi cần sửa.

## Hộp: các đe doạ đã chặn (workspace `box`, và người soát ở mọi chế độ)

| # | Đe doạ | Chặn bằng | Trạng thái |
|---|---|---|---|
| T1 | Agent đọc khoá SSH, kubeconfig, token của máy chủ | Hộp không gắn các đường dẫn đó | Đã đo |
| T2 | Agent quét hoặc gọi mạng nội bộ, cụm k3s, Proxmox | Network namespace riêng; proxy chỉ cho 3 tên miền, từ chối cả khi tên được phép trỏ về địa chỉ nội bộ | Đã đo |
| T3 | Agent đẩy mã, merge, deploy (chỉ nói về hộp; người làm `host` thì xem mục "Chế độ `host`") | Không có thông tin đăng nhập nào, không có đường mạng tới GitHub | Đã đo (đường mạng); theo thiết kế (thông tin đăng nhập) |
| T4 | Leo quyền: sudo, docker.sock | `no_new_privs`, không có docker.sock trong hộp | Đã đo |
| T5 | CAO chạy agent với cờ bỏ qua quyền (mặc định của CAO cho cả Claude và Codex) | Profile đặt `permissionMode`/`codexProfile`; lớp bọc thoát mã 64 nếu thấy cờ | Đã đo |
| T6 | Reviewer sửa repo, hoặc sửa mã để "tự làm cho đạt" | Landlock của lớp bọc + sandbox chỉ đọc của Codex; `git` của nó là bản bị giới hạn (T21) | Đã đo |
| T7 | Executor sửa sổ của CAO, kịch bản, profile, cấu hình của reviewer | Landlock: executor chỉ ghi workspace, `~/.claude`, `/tmp`; chỉ đọc thêm thư mục `tmp` của CAO (tệp system prompt). Ba đường vòng quanh lớp này đã đóng ngày 09/12: T19, T20, T21 | Đã đo với Claude thật qua CAO (đo lại 09/12) |
| T8 | Executor đọc phiên ChatGPT của Linh (`~/.codex/auth.json`) | Landlock: `~/.codex` không nằm trong vùng đọc của executor; cùng ba đường vòng như T7 | Đã đo với Claude thật qua CAO (đo lại 09/12) |
| T9 | Uỷ thác đệ quy, vòng lặp không dứt, đốt hạn mức | Agent không có công cụ MCP của CAO và không gọi được API của CAO (T20); vòng do kịch bản đếm, trần cứng 5; hạn mỗi bước | Luật có kiểm thử; run `poc1` đã dừng đúng ở trần 5 vòng |
| T10 | Hai agent "đồng ý" sai; reviewer bị chèn lệnh "hãy APPROVE" | `check_cmd` do kịch bản chạy; reviewer vòng 1 không nhận lời kể của executor; chỉ tính dòng VERDICT cuối đúng dạng | Luật đã có kiểm thử |
| T11 | Tiêu chí bị đổi giữa chừng | Tiêu chí là input của run, CAO ghi sổ và băm vào `plan_id` | Theo thiết kế của CAO |
| T12 | ChatGPT (hoặc ai chiếm được phiên ChatGPT) chạy lệnh tuỳ ý, đọc tệp ngoài workspace, hay tự duyệt kế hoạch | Gateway chỉ có 15 công cụ có kiểu, danh sách workspace trong `gateway.json` cộng các workspace Linh đã duyệt từng cái, không có công cụ chạy lệnh; không công cụ nào duyệt được kế hoạch: Linh duyệt bằng nút Telegram hoặc ở terminal (mục "Mặt duyệt qua Telegram" dưới đây); `check_cmd` lấy từ cấu hình | Đã đo (`tests/test_gateway.py`); gateway sau tunnel từ 09/12, đã nhận 22 lời gọi công cụ từ ChatGPT trong ngày (`start_workflow` trả `approval_required` cho tới khi Linh duyệt trên máy) |
| T13 | Lộ bí mật qua chữ trả về ChatGPT | `redact.py` che dạng token và cả khối khoá riêng trước khi trả; thân lỗi của CAO và mọi lỗi nội bộ ở lại sổ kiểm toán; CAO cũng che bản ghi bước | Đã đo. Là lớp thứ hai: ranh giới thật là hộp không có bí mật của máy |
| T14 | Lệch phiên Codex: bản chép `auth.json` trong hộp làm mới token, bản ngoài hỏng (hoặc ngược lại) | Token còn hạn 7,9 ngày lúc chép nên PoC chưa đụng; lâu dài cần `codex login` riêng trong hộp | **Mở** |
| T15 | Đầu vào từ Internet tới máy | Không mở cổng vào: tunnel gọi ra; `cao-server` chỉ nghe loopback trong hộp | Theo thiết kế |
| T16 | `tunnel-client` bị dùng làm bàn đạp vào mạng LAN (tính năng Harpoon của nó là một máy khách HTTP, mặc định nhận địa chỉ loopback và mạng riêng) hoặc đọc tệp của máy | Hộp bubblewrap riêng (`deploy/tunnel.py`): đường ra duy nhất là `api.openai.com:443`, không thấy HOME thật; của `run/` nó chỉ thấy hai tệp socket (proxy, gateway); thêm cờ tắt Harpoon và dò OAuth | Đã đo (`tests/test_tunnel_box.py`) |
| T17 | Repo do agent viết lừa gateway đọc tệp của máy rồi trả cho ChatGPT: symlink trong repo, `objects/info/alternates` trỏ sang repo khác, đổi thư mục workspace thành symlink | Mọi lệnh đọc repo chạy trong bubblewrap `--unshare-all` chỉ thấy workspace đó (không `/proc`, tên máy cố định); gắn theo fd mở `O_NOFOLLOW`; đọc tệp bằng cách mở từng thành phần đường dẫn với `O_NOFOLLOW`, không theo symlink nào | Đã đo (`tests/test_gateway.py`; bỏ sandbox thì kiểm thử đỏ) |
| T18 | Agent giả tệp kết quả hoặc sổ mạng mà `get_execution_evidence` đọc | Kịch bản (không phải agent) ghi `~/results`, agent không ghi được ở đó; sổ mạng nằm ở `run/`, nơi hộp không thấy; gateway không đọc tệp kết quả qua symlink; agent không còn gọi được API của CAO để ghi đè kết quả một bước (T20) | Đã đo |
| T19 | Agent mượn tiến trình ngoài Landlock: gọi `tmux run-shell` để máy chủ tmux (không bị giới hạn) chạy lệnh hộ, tức thoát cả lớp Landlock | Bộ lọc seccomp của lớp bọc (`landlock.py --no-unix`) cấm tạo socket `AF_UNIX`. Landlock của nhân này không quản việc nối tới socket unix, nên chỉ riêng Landlock là không đủ | Đã đo: trước khi sửa, lệnh ghi ngoài vùng thành công qua tmux; sau khi sửa `tmux` thoát mã 1 ở cả hai agent thật |
| T20 | Agent gọi API của CAO (không xác thực): tự duyệt `plan_id`, ghi đè kết quả một bước, mở phiên với profile khác, huỷ run | Landlock chỉ cho nối TCP tới cổng proxy 8118; socket API do máy chủ tạo rồi trao vào hộp dưới dạng fd, trong hộp không có đường dẫn nào tới nó | Đã đo với Claude và Codex thật (`curl` tới 9889: 08/12 trả 200, 09/12 trả 000) |
| T21 | Repo do executor viết chạy chương trình với quyền của `cao-server` (đọc được phiên ChatGPT, sổ CAO, ghi được mọi thứ trong hộp): qua `check_cmd`, hoặc qua cấu hình git của repo (`core.fsmonitor`, `filter.*`…) mỗi khi kịch bản, CAO hay Codex gọi `git` | `check_cmd` chạy trong Landlock với quyền của executor, không có token; mọi `git` trong hộp là `deploy/box/confined/git` (chỉ đọc workspace, không ghi ngoài `/tmp`) | Đã đo |
| T22 | Máy chủ ghi tệp vào thư mục mà hộp ghi được (sổ mạng, tệp pid, socket và nhật ký của gateway): agent đổi tệp thành symlink để máy chủ ghi đè tệp của máy, hoặc sửa sổ mạng | `run/` chỉ máy chủ thấy. Hộp CAO chỉ được gắn tệp socket của proxy, và khi có workspace `host` thêm thư mục `STATE/exec` (socket của cổng chạy lệnh, tệp `host-workspaces`) gắn chỉ đọc ở `/run/bridge/exec`; hộp tunnel chỉ hai tệp socket | Đã đo |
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
   ChatGPT. ChatGPT không leo quyền được qua 15 công cụ, và workflow nào cũng cần người duyệt (một lần bấm Duyệt từ tài khoản Telegram đã ghi danh của Linh, hoặc lệnh ở máy),
   nhưng người đọc câu trả lời của ChatGPT nên biết nguồn chữ đó.
10. **Git tin kho object của repo.** Object giả không bị kiểm băm khi đọc, nên `get_git_diff` cho thấy thứ
    repo khai; `git fetch` từ bên ngoài (bước lấy kết quả ra) thì có kiểm. Cấu hình git của repo vẫn chạy
    được chương trình, nhưng chỉ ở hai nơi: trong sandbox đọc của gateway (không mạng, không HOME, chỉ thấy
    workspace đó, chỉ đọc) và dưới Landlock với quyền của executor.
11. **Ghim `.codex`/`.agents` có hai giới hạn.** Repo nào tự có hai thư mục đó thì trong hộp chúng bị che
    (chưa hỗ trợ). Workspace thêm khi hộp đang chạy thì chưa được ghim cho tới lần khởi động lại; trong lúc
    đó Codex từ chối chạy ở workspace ấy (mã 67). `.claude/` của repo không bị ghim: chỉ executor đọc nó, và
    thứ nó chạy được từ đó cũng chỉ có quyền của executor.
12. **Cổng duyệt của CAO ghi người duyệt là `agent`** (tên người dùng trong hộp). Ai duyệt thật, và bằng đường
    nào, là do sổ kiểm toán của gateway ghi (`approve@terminal`, `approve@telegram`). Từ 09/12 agent không còn gọi
    được route duyệt (T20).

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

## Mặt duyệt qua Telegram và chạy nối tiếp (chặng 1, chỉ workspace `box`; spec 10/12 sửa 11/12, mục 6.8, 6.9, 7 và 14)

Từ chặng 1, mỗi run cần Linh duyệt bằng nút trên Telegram hoặc ở terminal; ChatGPT không có công cụ duyệt nào. Run
cũng có thể dừng để hỏi Linh rồi chạy nối tiếp. Bản đầu của chặng 1 cho ChatGPT chuyển mã sáu số tới `approve_plan`;
ngày 11/12/2026 ChatGPT từ chối chuyển mã (M10 của spec), nên từ 12/12/2026 công cụ đó bị bỏ và thay bằng nút
Telegram. Bảng dưới viết cho workspace `box` (`poc1`). Duyệt và chạy nối tiếp cũng áp cho workspace `host` của chặng 2,
nhưng mọi dòng dựa vào hộp thì không đúng với người làm `host` (mục "Chế độ `host`: KHÔNG cách ly" ở đầu tệp).

| Rủi ro | Chặn bằng | Trạng thái |
|---|---|---|
| **Ai khởi động được một run.** Một kế hoạch chạy cần hai thứ: phiên ChatGPT của Linh (để gọi `start_workflow`) và một lần bấm Duyệt từ tài khoản Telegram đã ghi danh; hoặc Linh ngồi ở terminal. Mất cả phiên ChatGPT lẫn một phiên Telegram của tài khoản đã ghi danh (điện thoại, máy tính, web, hay tài khoản bị chiếm) thì người lạ khởi động được run, giới hạn bởi hộp và danh sách workspace | Không công cụ MCP nào duyệt được. Approver chỉ nhận lần bấm mà mã người dùng **và** mã cuộc trò chuyện khớp tệp ghi danh, với dữ liệu nút đúng dạng `a:<plan_ref>`, `d:<plan_ref>` (kế hoạch), `m:<ref>` hay `x:<ref>` (nút Gộp, Không gộp); mọi update khác (người khác bấm, tin chữ, nhóm) bị bỏ, không trả lời, để lại một dòng `telegram:ignored` (chỉ mã người gửi và loại update, không có chữ). Duyệt đi qua cùng hàm và cùng khoá tệp với lệnh ở terminal: bấm hai lần chỉ một tác dụng; kế hoạch đã chạy, bị từ chối hay quá 30 phút thì nút chỉ báo "không còn". Chưa ghi danh, hoặc tệp ghi danh không phải tệp thường của đúng người dùng với quyền 600, thì không gửi gì và chỉ duyệt được ở terminal | Đã có test với Telegram giả (`tests/test_approver.py`, `tests/test_telegram.py`, `tests/test_gateway.py`); chưa thử với Telegram thật |
| **Thứ Linh đọc phải là thứ được duyệt.** Một ChatGPT bị lái (bởi chữ trong repo, câu trả lời của agent, hay người cầm phiên) có thể tả một kế hoạch bằng lời mà khởi động kế hoạch khác | Tin Telegram do gateway dựng từ tệp chờ duyệt của chính nó, không từ lời ChatGPT kể trong khung chat; mục tiêu, tiêu chí và câu trả lời trong tin vẫn là chữ ChatGPT đã chuyển, nên đọc chúng như dữ liệu không tin cậy; mỗi nút mang `plan_ref` của đúng kế hoạch trong tin đó, và duyệt dùng kế hoạch đã lưu, không bao giờ dùng giá trị tới từ ChatGPT. Lời ChatGPT kể trong khung chat không đi vào việc duyệt: Linh đọc tin Telegram (hoặc `approve` ở terminal). Tin gửi dạng chữ thường, không `parse_mode`, không xem trước liên kết; ký tự ẩn hiện thành `\uXXXX`. Telegram vẫn tự biến đường dẫn, @tên và /lệnh trong chữ thường thành chữ bấm được: đừng bấm liên kết trong tin duyệt. Tin dài chia thành nhiều tin "(phần i/n)", nút chỉ ở tin cuối; chưa gửi được tin cuối trong 10 giây thì không gửi nút | Đã có test (`test_plan_text_from_show_only`, `test_notify_plan_buttons_on_last_part_only`, `test_notify_plan_stops_before_the_buttons_when_time_runs_out`). Tin dài có hiện đủ và đúng thứ tự trên điện thoại không: chưa đo (M10 mới của spec) |
| **Dữ liệu ra ngoài** (giới hạn của spec, mục 6.8). Mục tiêu, tiêu chí, câu hỏi của người làm và câu trả lời của Linh đi qua máy chủ Telegram | Gateway chỉ gửi các trường của kế hoạch (`plan_text` trong `telegram.py`), không gửi diff, tệp hay câu trả lời của agent; câu hỏi của người làm đã qua lớp che bí mật | **Rủi ro còn lại, nói thẳng.** Đừng đưa bí mật vào mục tiêu hay tiêu chí |
| **Người làm vẫn với tới được** (giới hạn của spec, mục 6.8; rủi ro 3). Ở chế độ `host` (từ chặng 2), người làm chạy bằng tài khoản của Linh, nên đọc được token bot trong `gateway/telegram.json` và tự gọi được hàm duyệt. Telegram chặn được ChatGPT, hay ai cầm phiên ChatGPT của Linh, khởi động một run; nó không chặn được một người làm đang chạy | Ở `box` (chặng 1), tệp ghi danh nằm dưới `STATE/gateway/`, nơi hộp CAO và hộp tunnel không gắn vào; approver chạy ngoài cả hai hộp | Đúng cho `box`. **Rủi ro còn lại, nói thẳng**, cho `host` (có từ chặng 2) |
| **Ai cầm điện thoại hay một phiên Telegram của tài khoản** (giới hạn của spec, mục 6.8; từ chặng 4 còn bấm được nút Gộp, mục "Nút Gộp" ở trên). Approver chỉ kiểm mã người dùng và mã cuộc trò chuyện, mà Telegram gửi hai mã đó như nhau từ mọi nơi tài khoản đang đăng nhập. Nên ai cầm điện thoại của Linh, hay bất kỳ phiên Telegram nào đang đăng nhập tài khoản đã ghi danh (Telegram Desktop, Telegram Web, kể cả trên máy dùng chung), hay chiếm được tài khoản (ví dụ lấy được mã đăng nhập gửi qua SMS khi chưa đặt mật khẩu xác minh hai bước), thì duyệt được | Người đó bấm được nút Gộp đang có (mục "Nút Gộp"); ngoài ra chỉ duyệt được kế hoạch đang chờ, mà kế hoạch thì phải do phiên ChatGPT của Linh (hoặc người ở máy) tạo; duyệt vẫn chỉ mua một run, trong hộp, trên một workspace có trong danh sách. Phần của Linh: bật xác minh hai bước của Telegram (mật khẩu đám mây); xem Cài đặt › Thiết bị và kết thúc mọi phiên không nhận ra; không để Telegram đăng nhập trên máy dùng chung. Khoá màn hình hay mã khoá ứng dụng chỉ che một thiết bị, không che phiên khác của cùng tài khoản | **Rủi ro còn lại, nói thẳng.** Bot không phân biệt được thiết bị: bảo vệ tài khoản Telegram là bảo vệ cổng duyệt |
| **Ghi danh nhầm người.** Trong lúc `telegram-enroll` chờ, người khác gửi tin cho bot trước Linh để tài khoản của họ được ghi danh, rồi từ đó duyệt được | Lệnh in một mã dùng một lần (22 ký tự ngẫu nhiên từ `secrets`) và đường dẫn `https://t.me/<tên bot>?start=<mã>`; chỉ nhận đúng tin `/start <mã>` trong cuộc trò chuyện riêng, mọi tin khác (kể cả `/start` không kèm mã, mã sai, tin trong nhóm) bị bỏ và lệnh vẫn chờ. Lệnh cũng bỏ mọi update có trước khi nó chạy; in tên và mã người dùng của người gửi đúng mã; tin thử chỉ tới người đó; chỉ lưu khi đúng người đó bấm đúng nút của lần chạy này; quá 5 phút thì không lưu gì | Đã có test (`test_enroll_needs_the_one_time_code`). Từ 13/12/2026 mã dùng một lần đóng khe "ai biết tên bot thì gửi `/start` trước" (thấy khi soát mã 12/12/2026). **Rủi ro còn lại, nói thẳng:** ai nhìn thấy terminal trong lúc lệnh chờ thì thấy mã và vẫn gửi trước được; ghi danh ở chỗ không ai khác thấy màn hình, kiểm tên và mã người dùng lệnh in ra, và không nhận được tin thử thì dừng lệnh (Ctrl-C) |
| Một lần duyệt chạy nhiều run, hoặc lượt duyệt cũ bị dùng lại | Mỗi kế hoạch mang một nonce ngẫu nhiên nằm trong tệp chờ duyệt: nộp xong là kế hoạch đã dùng, mã kế hoạch của CAO đổi theo; gateway tiêu tệp trước khi nộp, nên một lần nộp không rõ kết quả cũng không mua run thứ hai; kế hoạch chờ hoặc đã duyệt quá 30 phút thì hết hạn | Đã có test |
| **Token bot lộ cho phía hộp hoặc ra ngoài.** Token là chìa khoá của chính màn duyệt: ai có token thì sửa được tin kế hoạch bot đã gửi, hay gửi một tin trông giống hệt kèm nút `a:<plan_ref>` thật, và Linh bấm vào đó là duyệt kế hoạch thật. Vì vậy token phải được giữ kỹ như chính việc duyệt | Token nằm trong `gateway/telegram.json` (quyền 600, chỉ nhận tệp thường của đúng người dùng, không theo liên kết) dưới `STATE/gateway/`, nơi hộp CAO và hộp tunnel không gắn vào; tệp chờ duyệt và sổ run cũng ở đó. Lệnh ghi danh hỏi token bằng ô nhập ẩn và không in ra. Token nằm trong URL của mọi lời gọi Bot API, nên lỗi chỉ mang tên method cùng mã HTTP, `error_code` hay tên lớp lỗi; `run/approver.log` chỉ có tên method và tên lớp lỗi; sổ kiểm toán không có token. Tệp chờ duyệt mang nonce và mã kế hoạch của CAO; không dòng nào của `pending`, `approve` hay tin Telegram in ra hai thứ đó (nút chỉ mang `plan_ref`) | Đã có test (`test_enroll_saves_0600_and_never_prints_token`, `test_api_error_message_has_no_token`, `test_notify_plan_error_returns_false_and_hides_token`); bị giữ ở phạm vi `box`. Với người làm chạy ngoài hộp thì điều này không còn đúng (dòng "Người làm vẫn với tới được") |
| **Câu hỏi của người làm là chữ do agent viết** (rủi ro 15 của spec). Nó đi qua ChatGPT tới Linh, có thể được viết để lái ChatGPT hoặc kéo Linh trả lời theo một hướng; ChatGPT cũng có thể tự soạn câu trả lời thay vì hỏi. **Câu trả lời của Linh thắng tiêu chí ở điểm nó nói khác**, nên một câu trả lời duyệt vội có thể nới tiêu chí của việc | Câu hỏi qua lớp che bí mật, cắt ở 1.000 ký tự, nằm trong khối `needs_input` có ghi rõ là chữ của agent kèm lời dặn "đưa nguyên văn, không tự trả lời"; tin duyệt trên Telegram, dựng từ tệp chờ duyệt, đặt câu hỏi **cạnh** câu trả lời ChatGPT chuyển, nên Linh đọc đúng câu trả lời sắp được dùng trước khi bấm Duyệt; câu trả lời tối đa 1.000 ký tự và nằm trong input của run, nên đổi câu trả lời là một kế hoạch mới phải duyệt lại; `answer` mà thiếu `continue_run` bị từ chối | Giảm nhẹ, không bịt kín: người duyệt vẫn là điểm quyết định |
| **Không có báo tin khi run dừng để hỏi** (rủi ro 16). Run nằm đó cho tới khi Linh quay lại ChatGPT; `list_workspaces` chỉ giúp tìm lại câu hỏi. Người làm hỏi quá nhiều thì việc chậm, hỏi quá ít thì nó tự quyết thay Linh | Không có (chủ ý, chưa làm). Hành vi phụ thuộc lời giao việc `ASK_RULE` trong kịch bản | **Mở**; hành vi hỏi–không hỏi chưa đo với Claude thật (M15) |
| Chạy nối tiếp sai chỗ: nối vào câu hỏi cũ, vào run lạ, hoặc đổi mục tiêu giữa chừng | `continue_run` phải là run do chính cầu nối này nộp trên đúng workspace, đã dừng để hỏi, là câu hỏi đang mở của chuỗi và chưa có run ngoài chuỗi nộp sau nó; kèm mục tiêu, tiêu chí hay lựa chọn thì từ chối; lựa chọn lấy lại từ sổ run rồi kiểm với `gateway.json` hiện tại như mọi run; sổ run hỏng thì từ chối, không ném lỗi khác | Đã có test |
| Input vượt cỡ làm CAO từ chối (hoặc lộ thành lỗi của CAO) | Gateway tự tính cỡ input theo cách CAO đếm (trần 32.768 byte) cho mọi run, và từ chối trước khi nộp, nói phải bớt bao nhiêu | Đã có test |
| Run dài quá trần của CAO bị giết giữa chừng | Trần 8.400 giây cho thời lượng dài nhất; vượt thì từ chối kèm số vòng lớn nhất còn vừa, không tự hạ; gateway không khởi động nếu mặc định của một workspace đã vượt | Đã có test |

Sau khi gateway khởi động lại, kết nối của ChatGPT tới nó phải được làm mới để thấy đủ công cụ; trong lúc chưa làm,
ChatGPT có thể vẫn gọi theo danh sách công cụ cũ (xem `docs/tunnel-setup.md`).

## Xem trước chính sách (AB-AUTO-1, 01/01/2027)

Lệnh `policy-preview` không mở đường mới nào: không có công cụ MCP, không duyệt, không chạy, không ghi tệp. Rủi ro là ở cách
người ta đọc nó.

- **Grant không được xác thực.** Người làm `host` ghi được tệp bằng tài khoản của chủ máy, nên viết được một grant đẹp kèm
  `classification` sai. Vì vậy kết quả luôn mang `provenance_verified: false` và `authorizes_run: false`, và không được nối
  vào bất kỳ đường duyệt nào trước khi có phần cưỡng chế riêng (`docs/implementation-plan.md`).
- **"Đủ điều kiện" không phải "an toàn".** Nó nói kế hoạch khớp giấy tờ, không giới hạn người làm.
- **Lời gọi ra ngoài duy nhất** là `git ls-remote origin` cho run mới, với chương trình đã ghim như lúc tạo run.

## Scratch của lệnh kiểm (AB-PAR-0, 01/01/2027)

Chỉ khi người vận hành đặt `check_scratch`. Nó chống cạn chỗ và lẫn tệp giữa các lần chạy, không phải hộp cách ly: lệnh kiểm
vẫn chạy bằng uid của người vận hành, ghi được mọi nơi uid đó ghi được, kể cả scratch của lần chạy khác, và script nó gọi
có thể bỏ qua `TMPDIR`. Root và mọi con số chỉ đến từ `gateway.json` lúc lập kế hoạch, ghim
vào input đã duyệt và sổ run; vì vậy đường dẫn root đi cùng input tới CAO trong hộp. Phần của cầu nối (tạo, đo) không theo symlink và
không xoá gì: việc lệnh giao cho docker hay systemd có thể còn dùng thư mục. Chưa chạy trên cổng thật.

## ID GitHub của repo (AB-PAR-2A, 01/01/2027)

Chỉ khi người vận hành đặt `repo_identity`. Nó chặn việc chạy một lượt duyệt trên repo khác mang lại tên cũ. Không thêm quyền: chỉ
`gh api -X GET` sẵn có, với đăng nhập GitHub của người vận hành; không URL hay tên nào từ agent, và chữ của GitHub không đi vào lời
từ chối. Tên và ID repo hiện trong kế hoạch, nên ChatGPT và Telegram thấy chúng. Người làm `host` chạy bằng cùng tài khoản nên vẫn
sửa được sổ và cấu hình git; phần này không chống điều đó.

Từ AB-PAR-2C, cùng khoá đó còn xét cấu hình hiệu lực của đúng worktree mà run dùng, trước khi nộp: `includeIf`, `config.worktree` hay
một khoá push ngầm không còn đưa run đã duyệt tới repo khác mà checkout không cho thấy. Đây là phép kiểm lúc nhận run, không phải
hàng rào lúc push: cấu hình đổi sau đó, hay một lệnh push nêu thẳng địa chỉ, vẫn đi được.

## Giao có đích ghim (AB-PAR-2D, 02/01/2027)

`delivery.py` chưa được gọi ở đâu, nên **chưa giảm rủi ro nào**: ở mức `pr` và `merge` người làm vẫn push bằng đăng nhập của người vận hành.
Khi được nối, nó giữ cho lần push **của cổng** tới đúng repo đã ghim, đúng nhánh run, đúng commit của đúng lượt soát được duyệt, dù cấu hình
git, hook hay môi trường đổi sau phép kiểm. Nó không chống tiến trình cùng uid, không chứng minh ai viết bằng chứng duyệt, và không đóng
khoảng đua khi tên repo đổi chủ giữa lần đọc ID và lần push. Nói tới "rào lúc giao" chỉ đúng sau khi người làm không còn đường ghi thẳng lên
remote; các điều kiện ở `docs/architecture.md`, mục AB-PAR-2D.

## Sổ trạng thái giao (AB-PAR-2E, 02/01/2027)

`delivery_ledger.py` chưa được gọi ở đâu, nên **chưa giảm rủi ro nào**. Khi được nối, nó ngăn hai lỗi do sập hay nhầm: gửi lại một lần giao chưa rõ
kết quả, và đọc "mất dòng sổ run" thành "chưa từng ghim". Từ AB-PAR-2F nó cũng không kết luận gì khi chưa có bằng chứng rằng tiến trình của đúng lần
gửi đó đã hết. Nó không xác thực ai: quan sát remote giả, hay bằng chứng giả rằng tiến trình đã hết, làm kết luận sai. Tiến trình cùng uid
sửa được sổ cùng checksum. Điều phải tin và việc còn lại: `docs/architecture.md`, mục AB-PAR-2E.

## Bằng chứng duyệt do cổng cấp (AB-PAR-2F, 02/01/2027)

`review_evidence.py` chưa được gọi ở đâu, nên **chưa giảm rủi ro nào**. Khi được nối, nó ngăn nhầm lẫn: lấy lời duyệt của lượt soát cũ, của run, bước,
repo hay nội dung khác, hay lấy tệp và chữ do agent viết làm lời duyệt. Nó không chống giả mạo: câu trả lời của cổng là một hàm phải tin, và
tiến trình cùng uid dựng được cả sổ lẫn checksum. Chỉ uid và thông tin đăng nhập riêng cho cổng mới đổi được điều đó.

## Cửa giao khoá theo lời duyệt (AB-PAR-2H, 02/01/2027)

`gated_delivery.py` chưa được gọi ở đâu, nên **chưa giảm rủi ro nào**. Khi được nối, nó ngăn một lỗi đua: gửi theo lời duyệt đã bị một lượt soát mới hơn thay,
hay theo nội dung đổi trong lúc đứng chờ khoá. Khoá của nó là khoá tự nguyện giữa các cổng đúng đắn, không phải hàng rào xác thực: tiến trình cùng uid bỏ qua
được. Nó cũng mở một rủi ro sẵn sàng: `transport` không tự dừng thì chặn việc cấp và thu lời duyệt của chính run đó (của mọi run, trước AB-PAR-2I). Chi tiết:
`docs/architecture.md`, mục AB-PAR-2H.

## Khoá lời duyệt theo run (AB-PAR-2I, 02/01/2027)

Vẫn chưa được nối, nên **chưa giảm rủi ro nào**. Nó thu hẹp rủi ro sẵn sàng ở trên: một run treo không còn chặn việc soát của run khác. Còn lại: cả ba sổ vẫn là tệp chung, nên sổ
hỏng, đầy, hay một tiến trình bị dừng đúng lúc ghi vẫn chặn mọi run. Tệp khoá của run mất hay bị thay thì từ chối, không tự tạo lại. Giữ khoá không phải bằng chứng hay quyền:
tiến trình cùng uid xoá, thay hay bỏ qua được nó. Hàng rào thật vẫn cần uid và thông tin đăng nhập riêng. Chi tiết: `docs/architecture.md`, mục AB-PAR-2I.

## Mặt đăng ký workspace qua MCP (29/12/2026)

ChatGPT xin thêm được một repo GitHub làm workspace. Đây là lần đầu danh sách workspace đổi mà Linh không tự sửa tệp.

| Đe doạ | Chặn bằng | Còn lại |
|---|---|---|
| ChatGPT bị lái xin một repo độc, nhất là ở chế độ `host` | Chỉ tạo sau khi Linh duyệt; tin duyệt dựng từ tệp chờ, nêu repo, nhánh, commit, profile, và ở `host` nói rõ người làm chạy ngoài hộp | **Linh duyệt nhầm thì mã của repo đó (hook trong `.claude/`, lệnh kiểm đọc mã repo) chạy bằng quyền của Linh.** Không có danh sách chủ repo được phép |
| Đưa đường dẫn, lệnh hay URL qua tham số | Repo và nhánh khớp cả chuỗi với mẫu hẹp; URL do máy chủ dựng; lệnh kiểm, mức giao, nguồn chỉ từ `register_profiles`; checkout phải là thư mục thật dưới `~/Documents` có `origin` khớp | |
| Đổi thứ được duyệt sau khi duyệt | Kế hoạch ghim commit và toàn bộ nội dung profile; so lại lúc dựng và sau khi tải; duyệt một lần, tiêu trước khi dựng | Ở `host`, commit chỉ ghim lúc đăng ký: run sau bắt đầu từ `origin/main` lúc đó |
| Hộp chạy một workspace chưa ghim `.codex`/`.agents` | `ready` chỉ khi mã của mục nằm trong danh sách `box.py` ghi lúc dựng, ở `STATE/run/` (hộp không thấy) | |
| Repo làm hộp hay gateway thôi khởi động | Từ chối repo box có `.codex`/`.agents` không phải thư mục, và `host` khi chưa có cổng; sổ hay mục hỏng chỉ mất chính nó | Gỡ cổng sau khi đã đăng ký một workspace `host` thì hộp không khởi động, như với mục của Linh |
| Người làm `host` tự thêm workspace | Không có: nó ghi được sổ này như ghi được `gateway.json` (mục "Chế độ `host`") | Như đã nêu ở đó |
| ChatGPT tự bật lại hay nới quyền một workspace (`update_workspace`) | Mọi lượt bật lại và sửa cần một lần bấm nút Telegram; `approve_ref` từ chối kênh khác cho loại kế hoạch này. Lượt duyệt dùng một lần, ghim bản sổ (bộ đếm chỉ tăng, nên tắt rồi bật không làm sống lại lượt cũ), repo, nhánh, commit và mọi thiết lập; tin nêu giá trị cũ và mới | Linh bấm nhầm; ai chiếm được tài khoản Telegram của Linh |
| Lượt duyệt một run có từ trước khi tắt chạy sau khi bật lại | Tắt và sửa đều bỏ mọi kế hoạch chờ của workspace đó | |
| Tắt hay sửa đua với `start_workflow`, `ask_agent` | Chung khoá, kiểm lại ngay trước khi nộp, trước khi tạo phiên và trước khi gửi câu hỏi; phiên vừa tạo bị đóng | Run và cuộc hỏi-đáp đã mở từ trước vẫn chạy tiếp |
| Đổi nhánh đóng một cuộc hỏi-đáp chưa trả lời xong câu gần nhất | `ask_agent`, `send_agent_message` gửi trong cùng khoá với lúc xem và đóng phiên; phiên chỉ bị đóng khi trạng thái `completed` của CAO có được sau lần gửi gần nhất (`status_generation` lớn hơn `dispatch_boundary` của lần gửi), bao lâu cũng vậy; lần gửi không có mốc (lời gọi hỏng giữa chừng) thì không đóng | Một lượt nhanh tới mức CAO không đóng dấu lại trạng thái, một lượt kết thúc bằng lỗi (CAO báo `idle`), một câu dán vào mà agent không nhận, hay một lần gửi hỏng giữa chừng: đổi nhánh bị từ chối tới khi gửi tiếp một câu hoặc mở cuộc hỏi-đáp mới. `ask_agent` mới vẫn đóng cuộc cũ đang trả lời, đúng như mô tả của công cụ |
| Đổi nhánh làm mất việc trong checkout | Từ chối khi có run đang chạy, có run trong sổ, hay checkout khác commit đã duyệt ở bất cứ điểm nào (đọc trong sandbox); checkout cũ chuyển sang `retired/`, không xoá | `retired/` lớn dần tới khi Linh dọn |
| ChatGPT bị lái tắt workspace của Linh | Chỉ tắt được mục đăng ký qua MCP; không mất gì | Phải bấm duyệt để bật lại |

## Chưa đo

- Đăng ký, tắt và sửa workspace với GitHub, Telegram và hộp thật: mới có test với repo tạm, Telegram giả và `box.py` có bwrap giả.

- Các nhánh dừng `escalated:*` của kịch bản bản 09/12 với agent thật. Run thật duy nhất của nó (`wf-20261209-052209-4e60`,
  09/12, do ChatGPT khởi động sau khi Linh duyệt bằng `gateway approve`) duyệt ngay vòng 1; các nhánh kia mới
  có kiểm thử.
- Run chạy tiếp khi đóng trình duyệt ChatGPT giữa chừng (A5).
- Chặng 1 với Telegram thật (M10 mới của spec, sửa 11/12): tin của một kế hoạch có tiêu chí khoảng 3.000 ký tự, và
  của một input gần 32.768 byte, có hiện đủ và đúng thứ tự trên điện thoại không; nút bấm tới approver mất bao
  lâu. Trên ChatGPT thật: người làm hỏi đúng lúc, nối tiếp một câu hỏi dài có dấu
  (`docs/evidence/2026-12-10-stage1-acceptance.md`).
- ChatGPT có hỏi người dùng trước khi gọi công cụ ghi không; hành vi khi công cụ trả lời gần hạn 120 giây.
- Chặng 2 (`host`) trên máy thật: cổng đã cài và vài run ở mức `branch` đã chạy (15–16/12/2026), nhưng bảng H của chặng
  2 trong `docs/acceptance-criteria.md` chưa ghi đủ kết quả. Một run mức `pr` ngày 19/12 (H31) cho thấy chế độ `auto`
  không chặn `git push`, `gh pr create`, `gh issue comment`. Câu trả lời thật của GitHub cho phép tìm PR đã gộp đã đọc
  ngày 23/12/2026 (H32), trừ PR đang bật tự gộp.

## Điều kiện trước khi cho chạy trên repo thật

Hai chế độ có hai bộ điều kiện khác nhau (Quyết định R31). Bản trước của mục này chỉ có một danh sách, đòi repo thật
vào hộp "không có remote ghi được": điều đó đúng cho `box` và sai cho `host`, nơi người làm chạy trên repo thật của
Linh, với remote và thông tin đăng nhập của Linh.

### Workspace `box`

- [x] T7, T8 đo lại với Claude thật trong hộp (08/12/2026; đo lại sau khi đóng ba đường vòng, 09/12/2026).
- [x] Một run PoC hoàn chỉnh, gồm cả một lần huỷ giữa chừng (`poc1-semver`, `poc1-cancel`, 08/12/2026).
- [x] Chặn agent gọi API của CAO (09/12/2026, T20).
- [x] Gateway có danh sách workspace và bộ che bí mật (Phase 2, 08/12/2026) trước khi nối ChatGPT.
- [x] Một run PoC trọn vẹn với kịch bản bản 09/12 (`wf-20261209-052209-4e60`, 09/12/2026, do ChatGPT khởi động).
- [ ] Repo thật vào hộp dưới dạng bản sao hoặc worktree **không có remote ghi được** và không có `.codex/`,
      `.agents/` riêng; kết quả lấy ra bằng `git fetch` từ bên ngoài, người xem rồi mới đẩy.

### Workspace `host`

Không có điều kiện nào làm `host` thành cách ly. Các điều kiện dưới đây chỉ là: Linh biết mình chấp nhận gì, và các
lớp có thật đã được thử trên máy thật.

- [x] Linh chấp nhận phạm vi quyền ở mục "Chế độ `host`: KHÔNG cách ly" đầu tệp này, ở mức `branch` (14/12/2026,
      `docs/evidence/2026-12-14-stage2-measurements.md`, Bước 5). Linh đồng ý trước khi mục này được viết, nên đọc lại
      mục này một lần.
- [x] 18/12/2026: người vận hành bỏ bộ chặn lệnh của phiên người làm, cho người làm dùng đăng nhập GitHub đầy đủ của
      mình và mở mức `pr`, sau khi được nêu các rủi ro ở mục "GitHub: luật cộng phát hiện, không phải bức tường".
      Cấm gộp và duyệt từng kế hoạch giữ nguyên.
- [ ] Cổng đã cài (`python3 deploy/hostexec_units.py install`) và các dòng H của chặng 2 trong
      `docs/acceptance-criteria.md` đạt trên máy thật, kể cả H6 (người soát không nối được cổng).
- [ ] Workspace `host` chỉ khai repo cần làm (1–8), `max_deliver` là `"branch"` cho tới khi người vận hành tự nâng lên
      `"pr"`, và `write: false` cho tới khi người vận hành tự bật; agent không bao giờ đổi hai khoá này.
- [ ] Thư mục `gateway/runs/` không có tệp `*.json` nào ngoài dòng sổ hợp lệ, và cấu hình git của repo không có khoá
      bị từ chối (mục "Những gì có thật"), nếu không mọi run `host` bị từ chối.
- [ ] Sau mỗi lần Claude Code trên máy tự cập nhật, trước run `host` kế tiếp (rủi ro 9 của spec): chạy tay một run
      `host` có việc buộc người làm hỏi lại (một đoạn `NEEDS_INPUT:`), và thấy run dừng với `escalated:needs_input`.
      Bản thử của chặng 1 (`docs/evidence/2026-12-10-stage1-probe.py`) chưa dùng được cho việc này: nó ghi tệp chờ
      duyệt theo khuôn cũ, đầu vào thiếu `mode`/`deliver`/`nonce`, và nó thử Claude ghim trong hộp, không phải Claude
      trên máy; phải sửa nó cho `host` trước.
- [ ] Kết quả của người làm được người xem trước khi gộp. Ở mức `branch` người vận hành đọc diff trên nhánh
      `agent/<mã run>` rồi tự đẩy. Ở mức `pr` nhánh và PR đã lên GitHub trước khi có người đọc, nên đừng bật mức này cho
      một repo công khai nếu không chấp nhận điều đó.
