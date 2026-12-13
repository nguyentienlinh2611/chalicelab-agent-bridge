# chalicelab-agent-bridge

Ghi chú vận hành bằng tiếng Việt. Bản giới thiệu tiếng Anh: [`README.md`](README.md).

Lớp mỏng quanh [AWS CLI Agent Orchestrator](https://github.com/awslabs/cli-agent-orchestrator) để ChatGPT.com
giao việc cho Claude Code (làm) và Codex (soát độc lập) trên máy homelab, trong một hộp cách ly.

Trạng thái 09/12/2026: Phase 0 đạt cả bảy cổng (ChatGPT Business đã gọi được công cụ qua tunnel), Phase 1 đã chạy
bốn run trên repo thử, Phase 2 (gateway, lúc đó 11 công cụ) xong và đã thử cục bộ. Ngày 09/12 một lượt soát độc lập và việc
đo lại hộp tìm ra các đường vòng quanh ranh giới (tmux, API của CAO, lệnh kiểm, cấu hình Codex trong repo); tất cả
đã vá và đo lại (`docs/poc-results.md`, mục 09/12). Gateway đã đặt sau tunnel ngày 09/12 (Linh duyệt, chỉ workspace `poc1`); cùng ngày ChatGPT hỏi Codex qua `ask_agent`, gọi `start_workflow`, Linh duyệt kế hoạch trên máy, và run đầu của
kịch bản bản 09/12 chạy tới `approved` ở vòng 1/3 (`docs/poc-results.md`). Chiều 09/12 thêm hai run từ ChatGPT (đều `approved`), và bản ghi bước của Claude được sửa (Claude vẽ trên
màn hình chính; gateway trả câu trả lời cuối của từng bước). Chưa đo: run chạy tiếp khi đóng trình duyệt, và một
run thật sau bản sửa. Tắt: `python3 deploy/tunnel.py down`, `python3 deploy/box.py down`.
Chặng 1 (12/2026, chỉ workspace `box`): duyệt kế hoạch bằng nút trên Telegram hoặc ở terminal (gateway có mười
một công cụ, không công cụ nào duyệt được), mỗi lần duyệt chỉ chạy một run, trần 8.400 giây cho một run, và run
dừng để hỏi Linh rồi chạy nối tiếp. Bản đầu cho ChatGPT chuyển mã sáu số tới `approve_plan`; ngày 11/12/2026
ChatGPT từ chối chuyển mã, nên từ 12/12/2026 thay bằng nút Telegram. Đã có kiểm thử (Telegram thay bằng bản giả,
chưa gọi Telegram thật); điều đã thấy trên ChatGPT ghi ở `docs/evidence/2026-12-10-stage1-acceptance.md`. Chưa có
chế độ nào ngoài `box`.
Đọc theo thứ tự: `docs/poc-results.md` → `docs/architecture.md` → `docs/cao-integration.md` →
`docs/threat-model.md` → `docs/implementation-plan.md`.

## Dựng và chạy

```bash
sh deploy/setup.sh                 # tmux + CAO vào thư mục người dùng, cấu hình hộp, cài hai profile
python3 deploy/box.py up           # chạy cao-server trong hộp (tiền cảnh); tắt: python3 deploy/box.py down
cd src
python3 -m agent_bridge.cao GET /health
# cài kịch bản (một lần, và mỗi khi sửa tệp thì dùng PUT /workflows/review_loop kèm expected_hash)
python3 - <<'PY'
from pathlib import Path
from agent_bridge.cao import call
print(call("POST", "/workflows", body={"name": "review_loop", "source": Path("../deploy/box/workflows/review_loop.py").read_text()}))
PY
uv run pytest -q                   # 321 kiểm thử (1 bỏ qua khi gateway đang chạy); phần đo ranh giới chạy trên hộp thật
```

Chạy lâu, không chết theo terminal hay phiên agent đã bật nó (dịch vụ tạm của người dùng, mất khi khởi động lại máy):

```bash
systemd-run --user --unit=agent-bridge-box    --collect -p WorkingDirectory=$PWD -p KillMode=mixed /usr/bin/python3 deploy/box.py up
systemd-run --user --unit=agent-bridge-tunnel --collect -p WorkingDirectory=$PWD -p KillMode=mixed /usr/bin/python3 deploy/tunnel.py up gateway
systemctl --user status agent-bridge-box agent-bridge-tunnel
systemctl --user stop agent-bridge-tunnel agent-bridge-box    # tắt (hoặc tunnel.py down, box.py down)
```

Dịch vụ `agent-bridge-tunnel` chạy cả gateway và, nếu đã ghi danh Telegram, approver (mục "Duyệt kế hoạch" bên
dưới); approver không có dịch vụ riêng.

Chạy một workflow (repo phải nằm trong `~/.local/share/chalicelab-agent-bridge/workspaces/<tên>`):

```bash
python3 -m agent_bridge.cao POST /workflows/runs:submit '{"name_or_path":"review_loop","run_id":"r1",
  "working_directory":"/workspace/<tên>","inputs":{"objective":"…","criteria":"…","check_cmd":"python3 -m unittest -q"}}'
# lần đầu: 403 approval_required kèm plan_id. NGƯỜI duyệt, rồi nộp lại:
python3 -m agent_bridge.cao POST /workflows/plans/approve '{"plan_id":"plan-v2:…"}'
python3 -m agent_bridge.cao GET /workflows/runs/r1          # trạng thái
python3 -m agent_bridge.cao POST /workflows/runs/r1/cancel  # huỷ
cat ~/.local/share/chalicelab-agent-bridge/home/results/r1.json
```

`check_cmd` chạy dưới Landlock với quyền của executor: ghi được workspace và `/tmp`, không có token, `PATH` là
`/opt/box/shims:/usr/bin:/bin`. Đừng viết `test -z "$(git status --porcelain)"`: khi `git` hỏng, chuỗi rỗng được
coi là "sạch". Viết `s=$(git status --porcelain) && test -z "$s"`.

Thêm workspace mới thì khởi động lại hộp (`box.py down` rồi `up`): `.codex` và `.agents` của workspace chỉ được
ghim lúc hộp lên, và Codex từ chối chạy ở workspace chưa ghim. Muốn xem một agent đang bị giới hạn tới đâu, bảo nó
chạy `sh /opt/box/selftest.sh`.

## Gateway cho ChatGPT

```bash
# cho phép một workspace (thiếu tệp này thì gateway từ chối mọi thứ; bỏ "write" thì chỉ đọc)
cat > ~/.local/share/chalicelab-agent-bridge/gateway.json <<'JSON'
{"workspaces": {"<tên>": {"write": true, "check_cmd": "python3 -B -m unittest -q", "step_timeout": 900}}}
JSON
uv run python -m agent_bridge.gateway              # nói MCP qua stdio (hộp CAO phải đang chạy)
uv run python -m agent_bridge.gateway telegram-enroll  # một lần: ghi danh bot Telegram để duyệt bằng nút (xem dưới)
uv run python -m agent_bridge.gateway pending      # kế hoạch đang chờ người duyệt
uv run python -m agent_bridge.gateway approve <plan_ref> # duyệt ở terminal: in input sẽ chạy, gõ "duyet" để đồng ý
tail ~/.local/share/chalicelab-agent-bridge/gateway/audit.log   # mỗi lời gọi công cụ một dòng
```

Sau khi duyệt, bên gọi phải gọi lại `start_workflow` với đúng tham số cũ, trong 30 phút.

### Duyệt kế hoạch: nút Telegram hoặc ở terminal

Gateway có mười một công cụ và không công cụ nào duyệt được kế hoạch. `start_workflow` trả `approval_required` kèm
`plan_ref` và `plan` (workspace, commit gốc, mục tiêu và tiêu chí nguyên văn, model và mức của hai vai, số vòng, số
phút dài nhất); ChatGPT trình cho Linh. Linh duyệt bằng một trong hai đường dưới đây, rồi bảo ChatGPT gọi lại
`start_workflow` với đúng tham số cũ.

- **Nút trên Telegram.** Khi `start_workflow` *tạo* một kế hoạch mới, gateway gửi nó tới cuộc trò chuyện đã ghi
  danh. Chữ của tin dựng từ tệp chờ duyệt của gateway, không từ chữ ChatGPT gửi kèm, nên thứ Linh đọc đúng là thứ
  được duyệt. Mục tiêu, tiêu chí và câu trả lời trong tin vẫn là chữ ChatGPT đã chuyển: đọc chúng như dữ liệu không
  tin cậy. Tin có mã kế hoạch, workspace, commit gốc và số tệp chưa commit, model và mức suy luận của hai vai,
  số vòng, hạn mỗi bước và số phút dài nhất, mục tiêu và tiêu chí nguyên văn; với run nối tiếp có thêm mã run được
  nối, câu hỏi của người làm và câu trả lời ChatGPT chuyển; với run mới bỏ dở một câu hỏi đang mở, có mã run đó.
  Tin là chữ thường (không định dạng, không xem trước liên kết; ký tự ẩn hiện thành `\uXXXX`). Telegram vẫn tự biến
  đường dẫn và @tên trong chữ thành chữ bấm được: đừng bấm liên kết trong tin duyệt. Dài hơn 4.000 ký tự
  thì chia thành nhiều tin có đầu "(phần i/n)"; hai nút **Duyệt** và **Từ chối** chỉ ở tin cuối.
- **Ở terminal.** `pending` rồi `approve <plan_ref>`: lệnh in đúng input sẽ chạy, gõ `duyet` để đồng ý. Dùng khi
  không có Telegram trong tay, Telegram hỏng, chưa ghi danh, hoặc câu trả lời có trường `telegram` mà không có tin
  kèm nút cho kế hoạch đó.

Khi bấm nút:

- **Duyệt**: approver chạy đúng hàm của lệnh duyệt ở terminal (đánh dấu tệp chờ duyệt, gọi route duyệt của CAO);
  sổ kiểm toán ghi dòng `approve@telegram` (ở terminal là `approve@terminal`). Nút biến mất, bot gửi thêm một tin
  `Đã duyệt lúc HH:MM kế hoạch <mã 16 ký tự> ("<60 ký tự đầu của mục tiêu>…"). Bảo ChatGPT gọi lại.` (giờ của
  máy). Mọi lời báo sau khi bấm, kể cả thông báo nổi, đều nêu mã kế hoạch (cùng mã ở dòng đầu tin kế hoạch) và mấy
  chữ đầu của mục tiêu, để bấm nhầm ở tin cũ thì thấy ngay.
- **Từ chối**: xoá tệp chờ duyệt, sổ ghi `deny@telegram`, bot gửi "Đã từ chối kế hoạch <mã> (…). Gọi lại sẽ lập kế hoạch mới."
- Kế hoạch đã chạy, đã bị từ chối hay quá 30 phút: nút chỉ báo "Kế hoạch <mã> ("<60 ký tự đầu của mục tiêu>…") không còn (đã chạy, đã từ chối hoặc quá 30 phút).", không làm gì thêm. Bấm
  hai lần, hay hai lần bấm tới cùng lúc, chỉ có một tác dụng (cùng khoá tệp với lệnh ở terminal); lần sau báo đã
  được duyệt từ trước.
- Hộp CAO không chạy hoặc CAO trả lỗi: bot báo "Chưa duyệt được …" trong một hộp thoại phải bấm OK (không phải
  thông báo tự tắt), kế hoạch vẫn chờ, nút giữ nguyên để bấm lại.
- Approver chỉ nhận lần bấm của đúng tài khoản Telegram đã ghi danh, trong đúng cuộc trò chuyện đã ghi danh. Mọi
  thứ khác (người khác bấm, tin chữ, kể cả tin chữ của chính Linh) bị bỏ, không trả lời, và để lại một dòng
  `telegram:ignored` trong sổ (chỉ mã người gửi và loại tin, không có chữ của tin).
- Duyệt gắn với tài khoản Telegram, không gắn với điện thoại. Approver chỉ kiểm mã người dùng và mã cuộc trò chuyện,
  mà Telegram gửi hai mã đó như nhau từ mọi nơi đăng nhập, nên mọi phiên đang đăng nhập tài khoản đã ghi danh (điện
  thoại, Telegram Desktop, Telegram Web) đều bấm Duyệt được, và ai chiếm được tài khoản cũng vậy. Bật xác minh hai
  bước của Telegram (mật khẩu đám mây), xem Cài đặt › Thiết bị và kết thúc phiên không nhận ra, không để Telegram
  đăng nhập trên máy dùng chung. Khoá màn hình hay mã khoá ứng dụng chỉ che một thiết bị, không che phiên khác.
- Khi khởi động, approver đọc cả các lần bấm còn đợi trên Telegram: lần bấm cho kế hoạch còn hạn vẫn có tác dụng,
  kế hoạch đã hết hạn thì báo "không còn".

Khi gửi tin:

- Câu trả lời không có trường `telegram` nghĩa là tin vừa được gửi. Kế hoạch được gửi lúc tạo. Lời gọi lại trả đúng
  kế hoạch đang chờ thì không gửi lại, và câu trả lời có trường `telegram` nói vậy: "sent at most once, when this
  plan was made; not sent again. If the user has no Telegram message with buttons for <plan_ref>, approve at the
  server terminal: …". Riêng kế hoạch Linh đã bấm Duyệt (nút đã gỡ) mà CAO mất lượt duyệt đó, ví dụ vì hộp CAO
  khởi động lại, thì lời gọi lại gửi lại kế hoạch như kế hoạch mới để có nút mà duyệt lại. Tin không tới thì duyệt
  ở terminal (`pending` rồi `approve <plan_ref>`).
- Chưa ghi danh, Telegram lỗi, hay gửi không xong trong 10 giây thì câu trả lời của `start_workflow` có thêm
  trường `telegram`: "not sent; approve at the server terminal: python -m agent_bridge.gateway approve
  <plan_ref>". Gửi hỏng không bao giờ làm hỏng `start_workflow`. Chưa kịp gửi tin cuối thì không gửi nút: không ai
  duyệt một kế hoạch chưa đọc hết. Có một trường hợp hiếm: tin vẫn tới sau 10 giây dù câu trả lời đã báo chưa gửi;
  khi đó nút vẫn dùng được.

Ghi danh Telegram (một lần, ở máy; agent không chạy lệnh này và không đọc tệp ghi danh):

1. Tạo một bot mới bằng BotFather trên Telegram, **riêng với bot của trading**, để một token rò không kéo theo bot
   kia.
2. Chạy `python -m agent_bridge.gateway telegram-enroll`. Lệnh hỏi token bằng ô nhập ẩn và không in token ra. Rồi
   lệnh hỏi Telegram tên của bot, in một mã dùng một lần và đường dẫn `https://t.me/<tên bot>?start=<mã>`.
3. Mở đường dẫn đó trên Telegram của chính mình rồi bấm Bắt đầu (Start), hoặc gửi cho bot đúng dòng `/start <mã>`.
   Lệnh bỏ qua mọi tin khác, kể cả `/start` không kèm mã, và vẫn chờ tiếp. Lệnh in tên và mã người dùng của người
   gửi đúng mã: xem đúng là mình.
4. Bot gửi người đó một tin thử có nút "Đúng là tôi". Bấm nút đó thì lệnh mới lưu `gateway/telegram.json` (quyền
   600). Bước 3 và 4 quá 5 phút thì không lưu gì.
5. Bật (lại) tunnel: `python3 deploy/tunnel.py up gateway` chạy approver cạnh gateway nếu lúc đó tệp ghi danh đã
   có; nhật ký của approver ở `run/approver.log`. Chưa ghi danh lúc bật tunnel thì không có approver, chỉ duyệt được
   ở terminal.

Mã dùng một lần gắn tài khoản được ghi danh với người đang ngồi ở terminal: chỉ biết tên bot thì không ghi danh
được. Ai nhìn thấy terminal trong lúc lệnh chờ thì vẫn ghi danh được, nên ghi danh ở chỗ không ai khác thấy màn hình.
Không nhận được tin thử thì người gửi mã không phải mình: dừng lệnh (Ctrl-C).

- **Tắt:** xoá `gateway/telegram.json`. Approver tự dừng ở vòng hỏi sau (trong khoảng một phút); từ đó chỉ duyệt
  được ở terminal.
- **Ghi danh lại** (đổi bot hay đổi tài khoản): tắt tunnel (`python3 deploy/tunnel.py down` hoặc Ctrl-C), xoá
  `gateway/telegram.json`, chạy `telegram-enroll`, rồi bật lại tunnel. Approver dừng hẳn khi tệp ghi danh đổi hay bị
  xoá, và tunnel không tự chạy lại nó. Chạy `telegram-enroll` khi approver còn hỏi cùng một bot thì Telegram từ chối
  một trong hai (HTTP 409): lệnh ghi danh có thể báo "Gọi Telegram không được (getUpdates: HTTP 409)", còn
  `run/approver.log` có dòng `approver: getUpdates: TelegramError`. Cho tới khi bật lại tunnel, nút không trả lời.

Còn lại:

- Kế hoạch chờ quá 30 phút thì hết hạn; kế hoạch đã duyệt mà 30 phút không được chạy cũng hết hạn.
- **Mỗi lần duyệt chỉ chạy một run.** Mỗi kế hoạch mang một nonce ngẫu nhiên nằm trong tệp chờ duyệt ở
  `gateway/pending/`; run chạy xong là kế hoạch đã dùng, nhờ chạy lại y hệt thì `start_workflow` trả
  `approval_required` với kế hoạch mới. Sổ các run gateway đã nộp nằm ở `gateway/runs/` (phục vụ chạy nối tiếp).
- Tệp ghi danh Telegram, tệp chờ duyệt và sổ run nằm dưới `STATE/gateway/`, nơi hộp không gắn vào.

### Trần thời lượng: 8.400 giây

Run dài nhất = `(2 + 2 × số vòng) × (hạn bước + 30) + 300` giây. CAO giết kịch bản ở 8.700 giây, nên gateway
từ chối mọi tổ hợp vòng và hạn bước vượt 8.400 và nói số vòng lớn nhất còn vừa; nó không tự hạ số của ChatGPT.
Gateway cũng không khởi động nếu mặc định của một workspace (3 vòng, hạn bước mặc định) đã vượt trần. Input của
một run không quá 32.768 byte theo cách CAO đếm (chữ có dấu tốn tới 6 byte); vượt thì từ chối trước khi nộp,
kèm số byte phải bớt.

### Run dừng để hỏi Linh, rồi chạy nối tiếp

Khi người làm thiếu một quyết định chỉ Linh có, nó commit phần dở rồi kết thúc câu trả lời bằng một đoạn cuối
bắt đầu bằng `NEEDS_INPUT:` kèm câu hỏi tự đủ nghĩa. Kịch bản dừng ngay (không chạy lệnh kiểm, không soát) với
`escalated:needs_input`. Một bước hết hạn thì dừng với `escalated:step_timeout`; kết quả kèm `screen_tail` (tối đa 40
dòng cuối của màn hình bước đó, đã che bí mật). CAO trả 504 mà không đóng terminal, nên (quyết định của Linh 13/12/2026) kịch bản tự đóng terminal của bước ngay
khi hết hạn, kẻo agent cũ chạy song song với lượt nối tiếp trên cùng thư mục; kết quả ghi `terminal_closed`
(`closed`, `skipped`, `unreachable` hay `http_<mã>`). CAO chụp scrollback trước khi đóng nên màn hình lấy từ bản ghi
đã lưu. Nếu `terminal_closed` khác `closed` thì agent có thể còn chạy và màn hình đọc trực tiếp
(`screen_captured_at` cho biết lúc đọc, có thể muộn hơn lúc hết hạn); không có cả hai (CAO khởi động lại) thì `screen_tail` rỗng kèm `screen_note`, không công cụ nào đọc được nữa.

- Câu hỏi hiện trong khối `needs_input` của `get_workflow_status` và `get_workflow_result`, ghi rõ là chữ của
  agent chứ không phải chỉ dẫn; `list_workspaces` trả câu hỏi đang mở của từng workspace (`open_question`: mã
  run, câu hỏi, lúc hỏi, cùng lời ghi chú ấy) để cuộc trò chuyện ChatGPT mới vẫn tìm lại được. ChatGPT được dặn
  đưa nguyên văn cho Linh và không tự trả lời. Câu hỏi lưu tối đa 1.000 ký tự.
- **Không có báo tin nào khi run dừng để hỏi.** Run nằm đó tới khi Linh quay lại ChatGPT.
- Trả lời: ChatGPT gọi `start_workflow` chỉ với `workspace`, `continue_run` (mã run đã hỏi) và `answer` (câu trả lời
  của Linh, tối đa 1.000 ký tự). Mục tiêu, tiêu chí và các lựa chọn là của run đầu; kèm bất kỳ tham số nào khác thì
  bị từ chối, và `answer` mà thiếu `continue_run` cũng vậy. Đó là một kế hoạch mới: tin Telegram đặt câu hỏi cạnh
  câu trả lời ChatGPT chuyển (để Linh thấy đó có đúng lời mình không), cùng commit gốc và số tệp chưa commit, và
  Linh duyệt bằng nút Telegram hoặc ở terminal như mọi run.
- Run nối tiếp là phiên Claude mới, chạy lại từ bước đề xuất, từ commit gốc ban đầu (người soát đọc cả thay đổi,
  không chỉ phần mới). Cả người làm và người soát nhận chuỗi hỏi–đáp. **Câu trả lời của Linh thắng tiêu chí ở điểm
  nó nói khác**, nên một câu trả lời duyệt vội có thể nới tiêu chí.
- Chỉ nối tiếp được run đã dừng để hỏi, do cầu nối này nộp trên đúng workspace đó, và khi chưa có run nào ngoài
  chuỗi được nộp sau nó. Mở một run mới ngoài chuỗi khi còn câu hỏi đang mở thì màn duyệt của run mới nêu mã run bị
  bỏ dở (`abandons`).

### Model, mức suy luận, hạn bước

ChatGPT chỉ chọn được thứ có trong `gateway.json`; sai một ký tự là bị từ chối, không đổi sang giá trị gần đúng.
Thiếu `run_options` thì không chọn được gì; thiếu `step_timeout_max` thì chỉ rút ngắn được hạn bước (tới 120 giây).
Mọi lựa chọn nằm trong input của run, nên mỗi tổ hợp là một kế hoạch mới phải duyệt; màn duyệt in ba dòng: model
và mức của từng vai, hạn bước, số vòng và thời lượng dài nhất của cả run.

```json
{"workspaces": {"<tên>": {"write": true, "check_cmd": "…", "step_timeout": 900, "step_timeout_max": 1800}},
 "run_options": {"executor": {"models": ["sonnet", "opus", "fable"], "efforts": ["medium", "high"]},
                 "reviewer": {"models": ["gpt-6-astra"], "efforts": ["medium", "high", "xhigh"]}}}
```

Mức suy luận đi qua biến thể profile `claude_executor_<mức>` / `codex_reviewer_<mức>` do `sh deploy/setup.sh` sinh
từ hai profile gốc (11 biến thể). Hai CLI không từ chối model hay mức sai, nên **trước khi thêm một giá trị vào
`run_options`** chạy `python3 deploy/check_options.py` (đọc banner của Claude trong một hộp thử, tra danh mục model
của Codex; không gửi câu nào, nên không chứng minh gói thuê bao gọi được model: model mới của người làm cần thêm
một câu hỏi thật). Sửa `gateway.json` có hiệu lực ở lời gọi kế tiếp, không cần khởi động lại gateway.

Quay lui: bỏ `run_options` và `step_timeout_max` khỏi `gateway.json` là xong; gateway cũ bỏ qua các khối này. Kịch
bản cũ không biết bốn input mới, nên trước khi cài lại kịch bản cũ phải chắc không run nào đang chờ duyệt với input
mới. Gỡ các biến thể profile:

```bash
python3 deploy/box.py run -- sh -c 'for f in ~/.aws/cli-agent-orchestrator/agent-store/claude_executor_*.md ~/.aws/cli-agent-orchestrator/agent-store/codex_reviewer_*.md; do [ -e "$f" ] && cao profile remove "$(basename "$f" .md)" --yes; done'
``` Nối với ChatGPT: `docs/tunnel-setup.md`
(`python3 deploy/tunnel.py up gateway`; bật lần đầu 09/12 sau khi Linh duyệt).

## Khi có trục trặc

| Thấy | Nguyên nhân thường gặp |
|---|---|
| `box: cờ bị cấm: …` trong pane, agent không lên | Profile thiếu `permissionMode` (Claude) hoặc `codexProfile` (Codex): CAO đã thêm cờ bỏ qua quyền |
| `Claude Code initialization timed out after 60s` | Claude dừng ở màn hình chào vì `platform.claude.com` bị chặn: thiếu `hasCompletedOnboarding` trong `~/.claude/.claude.json` của hộp |
| Claude: `Error reading append system prompt file: EACCES` | Lớp bọc claude thiếu `--ro /home/agent/.aws/cli-agent-orchestrator/tmp` |
| `box: thiếu token Claude` | Chưa có `~/.config/chalicelab/agent-bridge-oauth-token` (chạy `claude setup-token`) |
| Codex: `bwrap: No permissions to create a new namespace` | Mất `use_legacy_landlock = true` trong `~/.codex/reviewer.config.toml` của hộp |
| Codex: `Failed to execvp /bin/sh: Permission denied` | Lớp bọc codex thiếu `--ro /` |
| Reviewer nói công cụ `fs_read`/`execute_bash` "không có trong phiên" và không chạy lệnh nào | Profile reviewer mất đoạn "Tool names": CAO chèn tên công cụ trừu tượng, Codex hiểu theo nghĩa đen |
| Bản ghi bước của Claude chỉ có dòng lệnh khởi động; câu trả lời dài mở đầu bằng `[NO RESPONSE …]` | Claude vẽ trên màn hình phụ: lớp bọc claude mất `CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN=1` |
| `Invalid host header` từ CAO | Gọi API với Host khác loopback; dùng `agent_bridge.cao` |
| Agent treo, trạng thái `waiting_user_answer` | Claude hỏi quyền cho một công cụ chưa cho phép; xem màn hình qua `GET /terminals/{id}/output?mode=full` |
| Gọi mạng hỏng trong hộp | Xem `~/.local/share/chalicelab-agent-bridge/run/egress.log`: dòng `deny` cho biết đích bị chặn |
| Công cụ trả `internal error; see the gateway audit log` | Chi tiết cố ý không ra ngoài: xem dòng cuối của `gateway/audit.log` |
| Công cụ trả `the orchestrator is not reachable on the server` | Hộp CAO chưa chạy (`python3 deploy/box.py up`) |
| Codex thoát mã 67, `box: … chưa được ghim` | Workspace được thêm khi hộp đang chạy, hoặc `.codex`/`.agents` của nó không phải thư mục: khởi động lại hộp |
| Lệnh kiểm hỏng với `Permission denied` dù chạy tay thì được | `check_cmd` chạy với quyền của executor: chỉ ghi workspace và `/tmp`; `python3` là `/usr/bin/python3` |
| `escalated:needs_input` | Người làm dừng để hỏi: đọc câu hỏi ở `get_workflow_result`, rồi chạy nối tiếp bằng `continue_run` và `answer` |
| `escalated:step_timeout` | Một bước hết hạn (thường Claude dừng ở một hộp thoại): xem `screen_tail`; `get_agent_conversation` đọc được bản ghi của bước đó (màn hình đang mở nếu việc đóng terminal hỏng); xem `terminal_closed` |
| Bấm nút trên Telegram mà không có gì xảy ra | Xem `run/approver.log`. Approver không chạy: chưa ghi danh lúc bật tunnel, hoặc `gateway/telegram.json` đã đổi hay bị xoá (approver dừng hẳn): khởi động lại tunnel. Trong lúc đó duyệt ở terminal |
| Câu trả lời của `start_workflow` có trường `telegram` | Lần gọi này không gửi tin: gửi hỏng (chưa ghi danh, Telegram lỗi, quá 10 giây), hoặc kế hoạch đang chờ đã được gửi lúc tạo. Không có tin kèm nút cho `plan_ref` đó thì duyệt ở terminal, `approve <plan_ref>` |
| `run/approver.log` lặp dòng `approver: getUpdates: TelegramError` | Token bị thu hồi, hoặc máy mất mạng (cũng có thể: một tiến trình khác đang hỏi cùng bot). Nhật ký cố ý chỉ giữ tên lớp lỗi, vì chữ lỗi có thể mang token, nên không phân biệt được các trường hợp: thử mạng trước, rồi ghi danh lại |
| Bấm nút, bot báo "Kế hoạch <mã> không còn (…)" | Kế hoạch đã chạy, đã bị từ chối, hoặc quá 30 phút. Vẫn muốn chạy thì bảo ChatGPT gọi lại `start_workflow` để có kế hoạch mới |
| `escalated:head_moved` | `HEAD` sau lệnh kiểm khác commit reviewer vừa duyệt: executor (hoặc lệnh kiểm) đã commit thêm |
| `start_workflow` trả `… is not enabled on this server` | `gateway.json` chưa có `run_options` cho vai đó |
| `the previous run ended as …; wait Ns` | Run trước không trọn vẹn: chờ 120 giây (dự phòng khi việc đóng terminal của bước quá hạn hỏng) |
| Bản ghi bước không thấy banner, `transcript_truncated: true` | CAO đã cắt đầu bản ghi dài; banner nằm ở phần bị cắt, không phải dấu hiệu sai model |
| `403 approval_required` sau khi đã duyệt | Input, repo, **mã kịch bản** hoặc **bất kỳ profile nào** đã đổi: `plan_id` mới, duyệt lại |
