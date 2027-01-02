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
ChatGPT từ chối chuyển mã, nên từ 12/12/2026 thay bằng nút Telegram. Đã có kiểm thử với Telegram giả, và
chạy trên Telegram thật từ 13/12/2026; điều đã thấy trên ChatGPT ghi ở `docs/evidence/2026-12-10-stage1-acceptance.md`.
Chặng 2 (12/2026): workspace `host`, người làm chạy ngoài hộp bằng tài khoản của Linh, **không cách ly**,
hai mức giao `branch` và `pr` (mục "Chế độ `host`" dưới đây). Đã có kiểm thử, các phép đo trước khi viết mã
(`docs/evidence/2026-12-14-stage2-measurements.md`) và run thật từ 15/12/2026, gồm một run mức `pr` ngày 19/12
(`docs/evidence/2026-12-14-stage2-acceptance.md`).
Chặng 3 (12/2026): một run `host` làm trên 1–8 repo. Đã có kiểm thử, phép đo
(`docs/evidence/2026-12-22-stage3-measurements.md`) và run thật trên hai và tám repo
(`docs/evidence/2026-12-22-stage3-acceptance.md`).
Chặng 4 (12/2026): mức giao `merge` và nút Gộp trên Telegram (mục "Nút Gộp"). Đã có kiểm thử và run
thật ngày 25/12/2026, trong đó ba PR được gộp bằng nút (`docs/evidence/2026-12-24-stage4-acceptance.md`).
Đọc theo thứ tự: `docs/poc-results.md` → `docs/architecture.md` → `docs/cao-integration.md` →
`docs/threat-model.md` → `docs/implementation-plan.md`.

## Dựng và chạy

```bash
sh deploy/setup.sh                 # tmux + CAO vào thư mục người dùng, cấu hình hộp, cài hai profile
# Codex của hộp là bản ghim 0.155.1, chép một lần: mkdir -p ~/.local/share/chalicelab-agent-bridge/codex && cp -a ~/.codex/packages/standalone/releases/0.155.1-x86_64-unknown-linux-musl ~/.local/share/chalicelab-agent-bridge/codex/
python3 deploy/box.py up           # chạy cao-server trong hộp (tiền cảnh); tắt: python3 deploy/box.py down
cd src
python3 -m agent_bridge.cao GET /health
# cài kịch bản (một lần, và mỗi khi sửa tệp thì dùng PUT /workflows/review_loop kèm expected_hash)
python3 - <<'PY'
from pathlib import Path
from agent_bridge.cao import call
print(call("POST", "/workflows", body={"name": "review_loop", "source": Path("../deploy/box/workflows/review_loop.py").read_text()}))
PY
uv run pytest -q                   # 1 bỏ qua khi gateway đang chạy; phần đo ranh giới chạy trên hộp thật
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
uv run python -m agent_bridge.gateway policy-preview <plan_ref> <grant.json> # chỉ đọc: kế hoạch có trong phạm vi grant không; không duyệt
tail ~/.local/share/chalicelab-agent-bridge/gateway/audit.log   # mỗi lời gọi công cụ một dòng
```

Sau khi duyệt, bên gọi phải gọi lại `start_workflow` với đúng tham số cũ, trong 30 phút.

### Đăng ký workspace từ ChatGPT

`register_workspace(name, repository, ref, profile)`: ChatGPT chỉ *xin*; chưa duyệt thì chưa tạo gì. Nó đưa tên mới,
`owner/tên` trên github.com, tên nhánh và TÊN một profile; không đưa được đường dẫn, lệnh hay URL. Profile do Linh viết
trong `gateway.json`; thiếu khối này thì việc đăng ký tắt, sai hay lạ một khoá thì gateway không khởi động:

```json
"register_profiles": {
  "sandbox":       {"mode": "box", "write": true, "check_cmd": "", "step_timeout": 900},
  "host-checkout": {"mode": "host", "source": "checkout", "write": true, "max_deliver": "branch"},
  "host-clone":    {"mode": "host", "source": "clone", "write": true, "max_deliver": "pr"}}
```

- `box`: bản clone một nhánh (nhánh nào cũng được) trong hộp, ở đúng commit đã duyệt, bỏ remote; không tự cập nhật.
- `host` + `checkout`: checkout chính sẵn có `~/Documents/<repo>` (thư mục thật, không phải worktree, `origin` đúng repo đó).
- `host` + `clone`: bản clone mới ở `~/Documents/chalicelab-managed/<tên>/<repo>`.
- Hai kiểu `host` chỉ nhận nhánh `main`, và mỗi run bắt đầu từ `origin/main` vừa fetch, không phải commit lúc duyệt. Mức
  giao cao nhất là `pr`; mức `merge` cần mục do Linh tự viết.

Duyệt bằng nút Telegram hay `approve <plan_ref>`, rồi ChatGPT gọi lại đúng tham số cũ trong 30 phút. Một lần duyệt tạo một
workspace; nhánh hay profile đã đổi thì không tạo gì và có kế hoạch mới; hỏng giữa chừng thì gỡ hết, phải duyệt lại. Sau
đó **khởi động lại hộp** (`box.py down` rồi `up`, lúc không có run): trước đó workspace là `restart_required`, và
`start_workflow`, `ask_agent` từ chối.

**Duyệt một profile `host` là cho agent chạy bằng quyền của Linh trên repo đó, và Claude Code nạp cả hook trong
`.claude/` của repo.** Không công cụ nào xoá workspace đã đăng ký; mục trùng tên trong `gateway.json` luôn thắng. Các giới
hạn khác: mục cùng tên trong `README.md`.

### Tắt, bật lại và sửa một workspace đã đăng ký

Chỉ cho workspace đăng ký qua MCP; mục Linh viết trong `gateway.json` thì cả hai công cụ từ chối.

- `disable_workspace(name)`: có hiệu lực ngay, không cần duyệt. Run mới, lượt nối tiếp và cuộc `ask_agent` mới bị từ chối
  (`disabled`); mọi kế hoạch đang chờ của nó bị bỏ, kể cả đã duyệt. Không xoá gì: checkout, commit, trạng thái và kết quả
  run cũ vẫn đọc được. Run đang chạy thì chạy tiếp (vẫn huỷ được), cuộc hỏi-đáp đang mở cũng vậy.
- `update_workspace(name, ref, profile, enable)`: xin bật lại (`enable: true`), đổi profile (cùng `mode` và `source`), hay
  đổi nhánh của workspace `box` (bản clone mới, sau đó khởi động lại hộp). Bỏ trống là giữ nguyên.
- **Chỉ nút Telegram duyệt được**, lệnh `approve` ở terminal từ chối; không gửi được tin thì không có kế hoạch nào chờ. Một
  lượt duyệt đổi một lần, ghim đúng đích và bản sổ đăng ký hiện tại: sổ đổi (kể cả vì workspace khác) thì phải duyệt lại.
- Từ chối: đổi repo, đổi `box`/`host` hay `checkout`/`clone`, nhánh khác `main` ở `host`; đổi nhánh hay profile khi có run
  đang chạy hoặc không hỏi được CAO; đổi nhánh khi workspace từng có run hay checkout có việc chưa nằm trong commit đã
  duyệt (khi đó đăng ký tên mới).
- Đổi nhánh đóng cuộc hỏi-đáp đang mở. Nó còn đang trả lời, hay vừa nhận câu hỏi chưa tới một phút, thì lượt đổi bị từ
  chối và phải duyệt lại.
- Checkout cũ sang `gateway/registry/retired/`, không bị xoá, Linh dọn tay. Hỏng giữa chừng thì trở lại như cũ. Máy tắt
  giữa chừng thì workspace là `unavailable`; cách sửa: mục cùng tên trong `README.md`.

### Duyệt kế hoạch: nút Telegram hoặc ở terminal

Gateway có mười lăm công cụ và không công cụ nào duyệt được kế hoạch. `start_workflow` trả `approval_required` kèm
`plan_ref` và `plan` (workspace, commit gốc, mục tiêu và tiêu chí nguyên văn, model và mức của hai vai, số vòng, số
phút dài nhất); ChatGPT trình cho Linh. Linh duyệt bằng một trong hai đường dưới đây, rồi bảo ChatGPT gọi lại
`start_workflow` với đúng tham số cũ.

- **Nút trên Telegram.** Khi `start_workflow` *tạo* một kế hoạch mới, gateway gửi nó tới cuộc trò chuyện đã ghi
  danh. Chữ của tin dựng từ tệp chờ duyệt của gateway, không từ chữ ChatGPT gửi kèm, nên thứ Linh đọc đúng là thứ
  được duyệt. Mục tiêu, tiêu chí và câu trả lời trong tin vẫn là chữ ChatGPT đã chuyển: đọc chúng như dữ liệu không
  tin cậy. Tin có mã kế hoạch, workspace, commit gốc và số tệp chưa commit, model và mức suy luận của hai vai,
  số vòng, hạn mỗi bước và số phút dài nhất, mục tiêu và tiêu chí nguyên văn; với run nối tiếp có thêm mã run được
  nối, câu hỏi của người làm và câu trả lời ChatGPT chuyển; với run mới bỏ dở một câu hỏi đang mở, có mã run đó.
  Ở workspace `host` tin còn có mức giao ("Mức giao: branch (không push)", "Mức giao: pr (…)" hay "Mức giao: merge (…)"; kế hoạch mức `merge` thêm dòng "Nút Gộp: …" nêu repo nào sẽ có nút) và, khi chữ của việc
  có vẻ đòi thứ mức đó không cho, dòng nhắc (`plan_hint`). Dòng nhắc chỉ dò theo mẫu chữ: nó sót và báo nhầm được, và
  không chặn gì.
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
  thoại, Telegram Desktop, Telegram Web) đều bấm Duyệt hay Gộp được, và ai chiếm được tài khoản cũng vậy. Bật xác minh hai
  bước của Telegram (mật khẩu đám mây), xem Cài đặt › Thiết bị và kết thúc phiên không nhận ra, không để Telegram
  đăng nhập trên máy dùng chung. Khoá màn hình hay mã khoá ứng dụng chỉ che một thiết bị, không che phiên khác.
- Khi khởi động, approver đọc cả các lần bấm còn đợi trên Telegram: lần bấm Duyệt hay Từ chối cho kế hoạch còn hạn
  vẫn có tác dụng, kế hoạch đã hết hạn thì báo "không còn". Lần bấm **Gộp** gửi lúc máy chưa nghe thì không được thực
  hiện, phải bấm lại (mục "Nút Gộp").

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
  được ở terminal, và không còn nút Gộp.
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
  bỏ dở (`abandons`). Ngoại lệ duy nhất cho "đã dừng để hỏi": run `host` mức `merge` đã duyệt mà PR có
  CI đỏ (mục "Nút Gộp").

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
```

Nối với ChatGPT: `docs/tunnel-setup.md`
(`python3 deploy/tunnel.py up gateway`; bật lần đầu 09/12 sau khi Linh duyệt).

## Chế độ `host` (chặng 2): KHÔNG cách ly

Workspace `"mode": "host"` chạy người làm (Claude Code) **ngoài hộp**, trên máy, bằng tài khoản, thư mục nhà và đăng
nhập Claude của Linh, trong worktree của repo thật (mỗi repo một worktree) ở nhánh `agent/<mã run>`. Lớp bọc
`claude` trong hộp chuyển
bước của người làm sang cổng chạy lệnh (`src/agent_bridge/hostexec.py`, socket của `systemd --user`). CAO, tmux, kịch
bản và người soát vẫn trong hộp. Một workspace có 1–8 repo (từ chặng 3), ba mức giao. `branch` (mặc định):
việc nằm lại trên nhánh ở máy. `pr`: người làm được push đúng nhánh `agent/<mã run>`, mở và sửa PR từ nhánh đó, bình
luận, tạo và sửa issue, cập nhật bảng dự án, khi mục tiêu hay tiêu chí yêu cầu. `merge` (chặng 4): như `pr`, và mỗi repo
có đổi phải có một PR vào `main`; sau đó bạn bấm nút Gộp trên Telegram (mục "Nút Gộp"). Không mức nào cho run tự gộp:
người vận hành gộp, bằng nút đó hay trên GitHub. Đọc `docs/threat-model.md`, mục "Chế độ `host`: KHÔNG cách ly", trước khi bật.

**Nhiều repo trong một run.** Mỗi repo một worktree, cùng tên nhánh `agent/<mã run>`. Người làm đứng ở worktree của repo
`primary`, cổng thêm các worktree khác bằng `--add-dir`. Người soát nhận bản để soát và diff của mọi repo; repo nào có
`check_cmd` và có commit mới thì chạy lệnh của nó, lúc chốt xem từng repo. Một repo fetch hỏng thì cả run bị từ chối.
Lúc chốt, repo mà nhánh không có commit và worktree không có tệp dở thì mất worktree và nhánh đó, trừ khi run giữ
worktree (ví dụ vì dừng để hỏi, hay vì run ở mức `merge` có commit ở một repo nào đó: khi ấy mọi worktree còn tới khi
`clean`).

Tóm tắt rủi ro:

- Người làm có mọi quyền của tài khoản Linh: quản trị cụm prod, đọc Secret, push và merge trên GitHub, `.env`, khoá
  SSH và AWS, **root trên máy qua nhóm `docker` và `lxd`**. Run được khởi động từ xa và không ai nhìn từng bước. Hộp không
  còn là ranh giới cho nó, chỉ cho người soát và workspace `box`: không dòng nào trong T1–T25 của mô hình đe doạ áp
  cho nó.
- Chế độ `auto` của Claude Code là lớp chặn tự động duy nhất cho hành động của chính người làm (lệnh và công cụ nó tự
  gọi), và không chắc: lúc đo (M3) nó không chặn một lệnh
  `git push --force` gõ thẳng. Mọi giới hạn khác (trừ `sudo`) là lời dặn: không đặt lệnh thật, không phá prod, không push hay ghi lên GitHub quá mức giao, không bao giờ gộp, không đụng checkout chính, không ghi vào ghi nhớ, trong profile
  `claude_host_executor`. CAO tự trả lời hộp hỏi tin thư mục của repo chính, nên hook và cài đặt `.claude/` đã commit trong
  repo được nạp mà không ai thấy. `NoNewPrivileges=yes` của unit cổng chỉ chặn `sudo`, không chặn `docker`.
- `--add-dir` không thêm quyền nào cho người làm (nó đã chạy bằng tài khoản của Linh). Hook, cài đặt và `CLAUDE.md` tự
  nạp là của repo `primary`, nhưng theo tài liệu Claude Code, thư mục thêm vào cũng đem theo skill, lệnh, subagent trong
  `.claude/` và hai khoá `enabledPlugins`, `extraKnownMarketplaces` của cài đặt (chưa đo ở đây). Plugin được bật theo
  đường đó có thể mang hook và máy chủ MCP riêng, nên đừng coi hook chỉ đến từ repo chính. Đọc `.claude/` của mọi repo
  khai trong workspace. Claude Code từ 2.1.326 hỏi trước khi thêm một repo chưa được tin, và CAO không trả lời được hộp đó:
  mở `claude` một lần trong thư mục `source` của từng repo phụ và chọn tin. Chưa tin thì `start_workflow` từ chối và nêu tên
  repo. Tin một repo là cho Claude Code chạy hook và cài đặt của repo đó từ nay về sau.
- Phần không bị Landlock giới hạn của hộp (máy chủ CAO, tmux, kịch bản `review_loop`, lớp bọc `claude` gọi cổng) được
  tin cho một run `host`: nó chọn lúc mở phiên người làm, và thứ nó gõ vào phiên cũng như Linh gõ, kể cả một lệnh ở
  chế độ shell (`!`) của Claude Code, không qua `auto`. Cổng chỉ giới hạn: mỗi run tối đa 1 + `max_rounds` phiên
  (`propose`, `implement-1..N` theo input đã duyệt), mỗi bước một lần, `--model`/`--effort` đúng giá trị đã duyệt.
  Cầu nối không có công tắc nào tắt chế độ shell đó.
- Người làm với tới chính cầu nối và tự nới được nó: tự duyệt bằng lệnh `approve` hay token bot, sửa `gateway.json`,
  tệp chờ duyệt, sổ run, sổ kiểm toán, thay `~/.local/bin/claude`, thêm hook, gọi thẳng socket của gateway; gọi API không xác thực của CAO qua
  `STATE/run/cao.sock` (duyệt một `plan_id`, nộp hay huỷ run, ghi đè kết quả bước), qua mặt Telegram và gateway; ghi
  `STATE/home/results`, nơi kịch bản để kết quả bước.
- Thứ người làm in ra tới được OpenAI: màn hình của nó nằm trong log của CAO trong hộp, người soát đọc được và có thể
  chép vào câu trả lời, mà `get_agent_conversation` trả cho ChatGPT sau `redact` (chỉ che chuỗi có dạng token). M13:
  không cách nào đã đo vừa che được log đó vừa giữ sandbox của Codex chạy.
- Không công cụ nào của gateway trả màn hình của người làm (R7); nó vẫn có thể tới OpenAI theo đường ở dòng trên. Bước người làm hết hạn ở `host` chỉ có `screen_note`; đọc màn
  hình ở máy bằng `python -m agent_bridge.gateway screen <mã run> <bước>`.
- Người làm gộp được `refs/stash` hay commit chưa push của Linh vào nhánh `agent/` (worktree dùng chung kho với repo
  thật); khi đó chúng ra bản để soát và `get_git_diff`. Tự các công cụ đọc chỉ nhận `origin/main`, nhánh `agent/` của
  workspace, gốc trong sổ và SHA đầy đủ là tổ tiên của chúng.
- **"Không bao giờ gộp" là lời dặn cộng một phép kiểm lúc chốt, không phải bức tường.** Cầu nối không xét từng lệnh của
  người làm, và nó dùng đăng nhập GitHub đầy đủ của người vận hành. Ở mức `branch`, `git push` tới `origin` hỏng vì URL
  push chết (lách được); ghi qua `gh` chỉ bị cấm bằng lời dặn. Ở mức `pr`, run thật ngày 19/12/2026 cho thấy chế độ
  `auto` để `git push`, `gh pr create` và `gh issue comment` chạy khi không có người trực
  (`docs/evidence/2026-12-14-stage2-acceptance.md`). Người vận hành chấp nhận điều này ngày 18/12/2026.
- Lúc chốt run (`finish`), code tìm hai vi phạm ở mọi mức: PR của nhánh run đã gộp hay đang bật tự gộp; đầu nhánh
  `main` của origin là một commit mà nhánh run đang có hay từng có. Thấy thì run `host` kế tiếp của workspace đó, hay
  của workspace khác có chung repo, bị giữ tới khi chạy `finish`; không có gì được hoàn lại. Hai phép tìm này làm cho
  mọi repo của run. Đã ghi danh Telegram thì có thêm tin "CẢNH BÁO" ngay khi run được chốt; gửi hỏng thì lần đọc kết quả
  sau gửi lại, tới khi chạy `finish`. Không thấy: PR từ nhánh khác, repo ngoài run, push vào nhánh khác, commit của run
  trên `main` đã có commit khác nằm trên, commit trên `main` làm ngoài nhánh run (ví dụ một lần gộp làm trên nhánh khác
  ở máy), và mọi việc sau lúc chốt. Không kiểm được thì nói là không kiểm được.
- `github_writes_seen` liệt kê những gì tài khoản GitHub của người vận hành đã làm trên từng repo của run trong lúc run
  mở. Nó có thể trễ hay thiếu, gồm cả việc người vận hành tự làm, và không chặn gì.
- `prs` liệt kê, theo từng repo, PR của nhánh run kèm CI của commit đầu PR. Các lời gọi GitHub của mọi repo chạy cùng
  lúc dưới một hạn chung; repo không trả lời kịp đọc là không kiểm được. Ngày 23/12/2026 các lời gọi này đã chạy thật
  với GitHub, chỉ đọc; chưa gặp PR đang bật tự gộp và check đang chạy
  (`docs/evidence/2026-12-22-stage3-measurements.md`).
- **Lệnh của người làm được gửi tới ChatGPT**: `get_execution_evidence` trả 500 lần gọi công cụ cuối (câu lệnh, đường
  dẫn, URL hay chữ tìm kiếm, cắt ở 300 ký tự; không có kết quả lệnh). Sổ này lấy từ bản ghi phiên của chính
  người làm, nên nó sửa được. Bí mật được che cố hết sức: **một mật khẩu ngắn gõ trên dòng lệnh vẫn có thể tới ChatGPT** (các dạng đã biết là
  lọt ở `docs/threat-model.md`). Tệp ở `STATE/run/commands/<mã run>.json`, `clean` xoá.
- Mọi thứ `finish` báo (cả `source_changed`, `memory_changed`, khoá cấu hình git đổi, container mới) **chỉ để tham khảo,
  bắt nhầm lẫn của người làm, không bắt được người làm cố ý giấu**: nó chạy bằng uid của người vận hành, viết lại được sổ run, cấu
  hình git và `gh`, các tệp trong `~/.claude`, và đọc được môi trường của mọi tiến trình cùng uid.

Những điều cần biết khi vận hành:

- **Một dòng sổ run không đọc được hay quá lớn chặn mọi run `host`**, và mọi tệp `*.json` lạ trong `gateway/runs/` cũng
  vậy. `finish <mã run>` nói vậy; chuyển tệp đó ra khỏi thư mục sổ để mở lại. Cái giá: gateway quên run đó (không bao giờ
  chốt, worktree và nhánh `agent/` của nó không còn ai theo dõi), nên xem tay worktree và nhánh trước. Trước khi bật `host` lần đầu, liệt kê
  tên các tệp trong `gateway/runs/` (chỉ tên, không đọc nội dung).
- **Run đã chốt có điều phải xem** (repo thật đổi, cảnh báo như PR đã gộp, khoá cấu hình git chung đổi, bảng đầu nhánh
  không đọc được; ở mức `branch` thêm ref trên origin đổi hay không so được) chặn run `host` kế tiếp của workspace, và
  của mọi workspace khác có chung một thư mục `source`, tới khi người vận hành chạy `finish <mã run>`. Lời từ chối nêu
  mã run và workspace của nó. Một repo làm bảng đầu nhánh không đọc được thì `finish` và kết quả nêu tên repo đó. Một
  lệnh `git fetch` trong run vẫn dời `refs/remotes/origin/*` của repo thật, nên run đó bị đọc là "repo thật đổi" và cần
  `finish`.
- **Sau khi nâng cấp cầu nối**, lúc không có run nào chạy: chạy lại `hostexec_units.py install`, `sh deploy/setup.sh`
  (profile) và cài lại kịch bản (`PUT`), rồi khởi động lại hộp và tunnel. Run có dòng sổ từ trước bản 18/12/2026 mà
  chốt sau đó sẽ đọc là `gitdir` đổi và đòi `finish` một lần. Các phép kiểm push và gộp của
  run đó không chạy: tự xem nhánh và PR trên GitHub trước.
- **Khoá cấu hình git của repo thật chạy được chương trình hay đổi hướng remote** (`core.gitProxy`, `core.askPass`,
  `core.alternateRefsCommand`, mọi `url.*` kể cả `url.*.insteadOf`, `credential.*`, `http.*`, `protocol.*`,
  `remote.origin.{vcs,proxy,proxyAuthMethod,receivepack}`) làm fetch của gateway từ chối tới khi gỡ. Khoá cấu hình git
  **chung** đổi trong lúc run chỉ được nêu tên ở `finish` (không từ chối) và cần Linh xác nhận ở đó.
- **Tệp agent bị `.gitignore`** (`.claude/settings.local.json`, …) hiện trên kế hoạch và được ghim cho lượt nối tiếp.
  Không ghim (khe đã biết): tệp agent đã commit nhưng bị đặt `skip-worktree`/`assume-unchanged`, và `CLAUDE*.md` trong
  thư mục run (ngoài worktree). Đổi `~/.claude/CLAUDE.md` hay `~/.claude/settings.json` không được báo.
- **`clean` không bao giờ xoá nhánh trên GitHub, và giữ nhánh local đã push mà chưa nằm trong `origin/main`**: gộp bằng
  merge commit thì `git fetch` rồi `clean` xoá nhánh local; gộp kiểu squash thì xoá tay. Nhánh trên GitHub thì người vận
  hành phải tự tay xoá. `credential.helper` là
  tên trần nằm ngoài `/usr/bin:/bin` làm mọi kiểm remote thành "không rõ" (git chạy với `PATH` cố định).
- **Tiến trình rời unit của cổng bằng `systemd-run --user`** (hay container Docker) nằm ngoài tầm của cổng.
- **Cổng chỉ chạy khi Linh đăng nhập** (`Linger=no`, không `loginctl enable-linger`): đăng xuất thì run `host` hỏng.
- **Sau mỗi lần Claude Code trên máy tự cập nhật**, trước run `host` kế tiếp (rủi ro 9): chạy tay một run `host` có
  việc buộc người làm hỏi lại (một đoạn `NEEDS_INPUT:`), trên một repo bỏ đi, và thấy run dừng với
  `escalated:needs_input`; rồi `finish <mã run>` và `clean <mã run>`. Bộ nhận câu
  hỏi phụ thuộc khung màn hình của Claude Code. Bản thử chặng 1 (`docs/evidence/2026-12-10-stage1-probe.py`) chưa
  dùng được cho việc này: nó ghi tệp chờ duyệt khuôn cũ, đầu vào thiếu `mode`/`deliver`/`nonce`, và thử Claude ghim
  trong hộp, không phải Claude trên máy.
- **Không bao giờ `resume` một run `host` ở CAO**: resume chạy lại cả các bước đã xong dưới cùng một lần duyệt. Huỷ run
  rồi tạo run mới. Cổng từ chối phiên người làm cho một bước đã chạy của run ("this step already had an executor
  session"), và mọi việc gọi cổng của một run đã chốt bị từ chối "run is not running": đó là đúng, không phải lỗi.
- **Hộp hay CAO khởi động lại, hoặc Linh đăng xuất, giữa một run** thì CAO còn liệt kê run đó là đang chạy và mọi
  `start_workflow` trả "a workflow is already running": bảo ChatGPT huỷ run đó (với run `host` việc huỷ cũng chốt nó),
  rồi chờ 120 giây.
- Ở workspace `box`, `get_git_diff` không kèm `base`/`head` lại đọc `HEAD~1..HEAD` (mặc định trước chặng 2).

### Cài cổng và workspace `host`

```bash
uv sync                                    # cần .venv: unit chạy .venv/bin/python
python3 deploy/hostexec_units.py install   # ghi hai unit, bật socket
python3 deploy/hostexec_units.py status    # socket "active (listening)", các phiên còn chạy
ls -l STATE/exec/exec.sock                 # quyền srw-------
```

Thêm workspace vào `gateway.json` (1–8 repo; `source` là checkout chính dưới `~/Documents`, không phải worktree;
tên repo bằng tên thư mục), và tạo `STATE/workspaces/<tên>/` là thư mục rỗng (không phải repo; người soát đứng ở đó,
bản để soát nằm ở `review/` bên trong):

```json
{"workspaces": {"<tên>": {"mode": "host", "write": false, "max_deliver": "branch", "max_rounds": 2,
                         "step_timeout": 900, "primary": "<repo>",
                         "repos": {"<repo>": {"source": "/home/<người dùng>/Documents/<repo>",
                                              "check_cmd": "python3 -B -m unittest -q", "check_timeout": 300},
                                   "<repo-khác>": {"source": "/home/<người dùng>/Documents/<repo-khác>",
                                                   "check_cmd": "npm test", "check_timeout": 300}}}}}
```

Mẫu có hai repo; khai được tối đa 8. `primary` là thư mục người làm đứng, và là repo mà `CLAUDE.md` cùng cài đặt
`.claude/` tự được nạp (không khai thì là repo đầu tiên). Lúc kiểm và lúc chốt, repo chính không khác repo nào: mỗi repo
có thể có `check_cmd` riêng (chỉ chạy khi repo đó có commit mới) và đều được xem lúc chốt. Lệnh kiểm của mọi repo cộng
vào thời lượng dài nhất của run (trần 8.400 giây): tám repo mà repo nào cũng có lệnh kiểm 300 giây thì ngay mặc định 2
vòng, 900 giây đã là 8.700 giây và gateway không khởi động.

Tuỳ chọn, tắt theo mặc định: `"advice": true` cạnh `mode` cho người làm kết thúc một bước bằng một câu hỏi kỹ thuật, tối
đa một lần mỗi chuỗi. Người soát trả lời (chỉ đọc, trên phần đã commit) thay cho một lượt soát, rồi một phiên người làm
mới đi tiếp ở đúng worktree đó. Lời khuyên không bao giờ là phán quyết hay chấp thuận; lượt soát cuối và lệnh kiểm vẫn
quyết định. Run dài nhất thêm 60 giây và cần ít nhất 2 vòng. Mới kiểm thử với bản giả, chưa chạy trên CAO thật. Chi tiết:
`docs/architecture.md`, mục AB-QA2A.

Run bị ngắt quanh câu hỏi đó: `advice_resume` trong `get_workflow_status` nói có đi tiếp được không. Khi được, gọi
`start_workflow` với `continue_run` và `resume_advice` để có một kế hoạch mới cho bạn duyệt. Đã có lời khuyên thì một phiên
người làm mới đi tiếp ở worktree cũ; chưa có thì chỉ hỏi lại người soát, rồi một kế hoạch thứ hai cho bạn xem lời khuyên.
Phiên người làm đã bắt đầu thì không bao giờ chạy lại. Khi cập nhật, cài lại workflow `review_loop` trong CAO. Chi tiết:
mục AB-QA2B.

Tuỳ chọn, mặc định tắt: khoá gốc `check_scratch` trong `gateway.json` cho mỗi lệnh kiểm một thư mục tạm riêng trên đĩa, và
không chạy lệnh khi phân vùng thiếu byte hay inode. Gateway đọc khoá lúc lập kế hoạch và ghim vào kế hoạch cùng sổ run: đổi khoá chỉ áp cho kế hoạch mới, run đã nhận giữ nguyên (bật hay tắt). Cầu nối không bao giờ tự xoá các thư mục đó. Cách bật, lệnh nào bị từ chối và cách tự xoá:
`README.md`, mục "Setting up a host workspace". Thiết kế: `docs/architecture.md`, mục AB-PAR-0.

Tuỳ chọn, mặc định tắt: `"repo_identity": true` ở gốc `gateway.json` (rồi khởi động lại gateway) ghim ID GitHub của từng repo vào
kế hoạch `host` và đọc lại ngay trước khi dùng lượt duyệt. Khác ID, đổi tên, đổi origin hay main có commit mới thì phải duyệt kế
hoạch mới; không đọc được GitHub thì không chạy gì và lượt duyệt còn dùng được trong hạn 30 phút. Không phải cài lại workflow. Vẫn
một run một lúc. Khi bật, cấu hình git hiệu lực của từng worktree cũng được xét trước khi nộp: repo có `remote.pushDefault` khác
`origin`, `remote.origin.push`, `push.default=matching` hay `core.sshCommand` riêng thì bị từ chối. Chi tiết: `docs/architecture.md`,
mục AB-PAR-2A và AB-PAR-2C.

`max_rounds` ở đây là số vòng mặc định khi ChatGPT không chọn (trần vẫn 1–5 và 8.400 giây). `check_cmd` để trống thì
không chạy lệnh kiểm. Lệnh kiểm chạy ngoài hộp bằng quyền của Linh, nên kế hoạch chờ duyệt (terminal và Telegram) hiện
lệnh kiểm và hạn của từng repo. Rồi: khởi động lại hộp (ghim `.codex`/`.agents` của workspace mới, gắn `/run/bridge/exec`),
chạy `sh deploy/setup.sh` (cài `claude_host_executor` và năm biến thể theo mức), cài lại kịch bản (`PUT
/workflows/review_loop`, như ở trên), khởi động lại tunnel, và làm mới kết nối trên ChatGPT vì lược đồ công cụ đổi
(`deliver`, `repo`, `ref`). **`write` giữ `false`**: Linh tự bật khi đã sẵn sàng; agent không bao giờ đặt `true`.

**Mức `merge`** có mục riêng: "Nút Gộp (mức `merge`, chặng 4)" dưới đây.

**Bật mức `pr`:** người vận hành tự sửa `"max_deliver": "pr"` của workspace đó trong `gateway.json`; có hiệu lực từ
lần gọi kế tiếp, không cần khởi động lại gì. Agent không bao giờ làm việc này. Từ đó mọi run mới của workspace ở mức
`pr`, trừ khi xin `branch`; tin duyệt in mức giao trước khi bấm nút; lượt nối tiếp giữ mức của run đầu chuỗi. Trên repo công khai, push
là công bố mọi thứ người làm đã commit.

**Tắt mức `pr`:** đặt lại `"branch"`. Run đã duyệt giữ mức của nó; chuỗi ở mức `pr` thì từ đó không nối tiếp được nữa.
Một giá trị lạ làm mọi lần tạo run của workspace đó bị từ chối. Tệp không đúng dạng JSON làm mọi
công cụ đọc nó trả lỗi nội bộ. Cả hai trường hợp, gateway không khởi động lại được tới khi tệp được sửa.

Thời lượng dài nhất của run `host`: `(2 + 2r)(t + 30) + 60·(r + 2) + Σ(hạn lệnh kiểm + 45) + 120` giây (Σ chỉ gồm repo
có lệnh kiểm), vẫn trần 8.400. Mặc định (2 vòng, 900 giây, lệnh kiểm 300 giây) là 6.285 giây; 3 vòng vẫn vừa, 4 thì
không.

Mỗi run tạo `~/Documents/chalicelab-runs/<chuỗi>/<repo>/`, worktree ở nhánh `agent/<chuỗi>` cắt từ `origin/main` vừa
fetch (fetch hỏng thì từ chối run). Thư mục run, nhánh và dòng sổ chỉ được tạo sau khi Linh duyệt. Lượt nối tiếp làm
tiếp trên cùng worktree và nhánh. Lúc chốt, worktree không có commit mới và không có tệp dở thì được gỡ; còn lại giữ
(run mức `merge` có commit thì giữ hết).

### Lệnh ở máy cho run `host`

| Lệnh | Làm gì |
|---|---|
| `python -m agent_bridge.gateway finish <mã run>` | In bảng đã chốt của run (chưa ai chốt thì chốt trước), rồi ghi rằng Linh đã xem: mở lại run `host` kế tiếp. Hỏi CAO trước: run CAO báo đã dừng, hay CAO không có (CAO khởi động lại), thì được chốt. Từ chối khi CAO còn báo run đang chạy trong hạn "đang chạy" (giờ nộp + 8.700 giây): huỷ từ ChatGPT hoặc chờ. Dòng sổ không đọc được thì nói phải chuyển tệp ra |
| `python -m agent_bridge.gateway clean <mã run>`, `clean --all` | Gỡ worktree và nhánh `agent/` của run, và thư mục riêng của cổng cho run đó (`STATE/run/hostexec/<mã run>.d`), và sổ lệnh của nó (`STATE/run/commands/<mã run>.json`); nhánh chưa merge thì hỏi từng cái (gõ `xoa`); nhánh đã nằm trong `origin/main` thì xoá luôn không hỏi, nhánh đã push mà chưa nằm trong đó thì giữ; liệt kê, không sửa, mục dự án trong `~/.claude.json` và `~/.claude/projects/<thư mục run>`. `clean --all` còn liệt kê thư mục trong `~/Documents/chalicelab-runs/` không có dòng sổ (cầu nối hỏng giữa lúc tạo worktree và lúc ghi sổ) kèm hai lệnh git để gỡ tay; nó không tự xoá gì ở đó |
| `python -m agent_bridge.gateway screen <mã run> <bước>` | Đọc màn hình (hay bản ghi) của một bước người làm, chỉ ở máy; không công cụ nào của gateway trả nó |
| `python3 deploy/hostexec_units.py status` | Socket và các phiên `agent-bridge-exec@*` còn chạy |

### Nút Gộp (mức `merge`, chặng 4)

Ở mức `merge`, run làm mọi việc của mức `pr`, và lời dặn bắt thêm một việc: push nhánh của run và mở một PR vào `main`
cho mỗi repo có đổi. Run không bao giờ gộp. Sau khi run `approved` và đã chốt, approver theo dõi các PR đó. PR nào đạt
mọi luật thì bạn nhận một tin Telegram có hai nút **Gộp** và **Không gộp**. Cầu nối không gộp gì khi bạn chưa bấm. Lúc
bấm, mọi luật được kiểm lại (cấu hình, sổ run, GitHub), và chỉ đúng commit đã soát được gộp, bằng một merge commit.
Giới hạn của cơ chế này ở `docs/threat-model.md`. Trên máy thật mới có một PR (một tệp tài liệu) được gộp bằng nút,
ngày 25/12/2026; phần còn lại mới có kiểm thử với GitHub giả và Telegram giả.

Lần soát mã duy nhất mà nút dựa vào là lần soát trong run: người soát (Codex) đã đọc đúng commit sẽ được gộp và đã
duyệt. Cầu nối không gọi thêm lượt soát nào trên GitHub, và không đọc bình luận hay góp ý ở đó. Nếu có người hay công
cụ khác soát PR của bạn trên GitHub thì bạn tự đọc trước khi bấm.

Cần có: Telegram đã ghi danh và approver đang chạy (`tunnel.py up gateway`); `gh` đã đăng nhập ở `/usr/bin/gh`.

**Bật.** Người vận hành tự sửa `gateway.json`; agent không bao giờ làm việc này. Đặt `"max_deliver": "merge"` cho
workspace, và thêm khối `merge` có đúng hai khoá cho mỗi repo được phép có nút:

```json
"max_deliver": "merge",
"repos": {"example-repo": {"source": "/home/<người dùng>/Documents/example-repo",
                           "merge": {"never": ["deploy/*", "*.sql"], "ci": true}}}
```

- `never` (bắt buộc, được để `[]`): mẫu đường dẫn mà nút không được gộp. Mẫu được so với cả đường dẫn tính từ gốc repo,
  và còn cấm mọi thứ bên trong đường dẫn mà nó khớp: `deploy` là cấm cả thư mục `deploy` ở gốc repo (viết `deploy/*`
  cũng được). Thư mục nằm sâu hơn thì viết đủ đường dẫn (`src/orders`) hay `*/orders`. `*` khớp cả `/`. So khớp phân
  biệt chữ hoa chữ thường, và xét cả tên cũ của tệp đổi tên. Tối đa 100 mẫu; mẫu không được rỗng, không có khoảng trắng
  ở hai đầu, không bắt đầu bằng `/` hay `./`, không kết bằng `/`.
- `.github/*` luôn bị cấm, không cần khai.
- `ci` (bắt buộc): `true` nghĩa là PR không có phép kiểm CI nào thì không có nút. `false` nghĩa là không có phép kiểm
  cũng được; phép kiểm nào có mà hỏng hay chưa xong thì vẫn chặn.
- Workspace ở mức `merge` cần ít nhất một repo có khối `merge`. Repo không có khối đó vẫn có PR, bạn gộp trên GitHub.
- Khối sai là lỗi ở mọi mức: workspace đó không tạo được run, không nút nào dùng được, và gateway không khởi động lại
  được tới khi sửa. Nếu tệp thành sai khi gateway đang chạy, các nút ngừng dùng được mà không có tin nào báo; bấm nút cũ
  thì không gộp gì.

Sửa tệp có hiệu lực ở lần xem hay lần bấm kế tiếp, không cần khởi động lại gì. Tin duyệt của run mức `merge` nêu repo
nào có nút và repo nào không.

**Vì sao chưa có nút.** Cầu nối xem mỗi PR khoảng một phút một lần, và mười phút một lần khi không còn gì mới để báo.
Một lý do đứng liên tục đủ lâu như cột cuối thì bạn nhận một tin Telegram, mỗi lý do một lần cho mỗi run, commit và PR.
Lượt nối tiếp trên cùng commit thì được báo lại, và `unreadable` có thể được báo lại sau một lần bấm chưa biết kết quả.
Cùng các mã này nằm ở `result.merge.<repo>.waiting_for` mà ChatGPT đọc được.

| Mã | Nghĩa là | Báo sau |
|---|---|---|
| `needs_ack` | Run còn điều bạn cần xem trước ở máy, bằng lệnh `finish <mã run>` | ngay |
| `unreadable` | Chưa đọc được đủ dữ kiện từ GitHub (lời gọi hỏng hay câu trả lời lạ) | 30 phút |
| `no_pr` | Không có PR đang mở nào từ nhánh của run | 10 phút |
| `pr_shape` | Hơn một PR đang mở, PR nháp, đích không phải `main`, không phải nhánh của run, từ bản fork, hay đang bật tự gộp | ngay |
| `head_moved` | Đầu PR, đầu nhánh lúc chốt và commit người soát đã duyệt không phải cùng một commit | ngay |
| `forbidden_path` | PR đụng tới tệp không được gộp bằng nút | ngay |
| `files_incomplete` | Không đọc được đủ danh sách tệp (ví dụ PR hơn 100 tệp) | ngay |
| `conflict` | PR xung đột với nhánh `main` | ngay |
| `not_mergeable` | GitHub chưa xác nhận PR gộp được | 10 phút |
| `ci_failed` | Có phép kiểm CI hay commit status hỏng | ngay |
| `ci_pending` | CI chưa chạy xong | 60 phút |
| `ci_missing` | Repo được khai `"ci": true` mà không có phép kiểm CI nào chạy | 10 phút |
| `market_open` | Đang trong giờ giao dịch, với repo giao dịch | không báo |

**Cầu nối ghi gì lên GitHub.** Đúng một việc, bằng đăng nhập `gh` của bạn: gộp một PR ở đúng một commit, sau khi bạn
bấm. Mọi lời gọi khác chỉ đọc.

**Giờ giao dịch được viết cứng trong mã cho đúng một tên repo.** Repo có tên trên GitHub là `chalicelab-trading` không
được gộp từ thứ Hai tới thứ Sáu trong các khoảng 08:45–11:30 và 12:45–14:45 giờ Việt Nam (phiên giao dịch và 15 phút
trước mỗi phiên). Cầu nối không biết ngày lễ, nên ngày lễ rơi vào ngày thường cũng bị cấm. Tên được đọc từ `origin` của
thư mục `source`; đổi giờ hay đổi tên repo thì phải sửa `src/agent_bridge/merge.py`.

**Hai nút.**

- **Gộp**: bạn thấy thông báo "Đang xem lại PR rồi mới gộp", cầu nối kiểm lại mọi luật rồi gộp. Tin sau nói đã gộp (kèm
  commit đã soát và commit gộp) hoặc vì sao không. Bị một luật hay GitHub từ chối thì nút được gỡ, và nút mới được gửi
  khi đủ điều kiện.
- Khi GitHub không cho biết đã gộp hay chưa, tin trả lời nói đúng như vậy và cầu nối xem lại chừng nào còn theo dõi PR
  đó, rồi báo bạn là đã gộp hay không gộp được. Sau lần bấm 30 phút mà vẫn không đọc được GitHub thì bạn được báo một
  lần là vẫn chưa biết. Đã báo là không gộp được mà về sau GitHub mới gộp xong thì bạn được báo là đã gộp, trừ khi
  trong lúc đó bạn đã bấm **Không gộp**.
- Nút chỉ được gỡ sau khi đã gửi được tin kết quả. Không gửi được (thử ba lần) thì nút còn đó. Bấm lại là một lần bấm
  mới: PR đã gộp, đã chọn không gộp, hay lần bấm trước chưa có kết quả thì bạn chỉ được báo như vậy; còn lại thì mọi
  luật được kiểm lại, và đạt hết thì gộp.
- Lần bấm là cho đúng số PR nêu trong tin. Khi một PR khác từ cùng nhánh, cùng commit đã thay nó mà cầu nối chưa thấy
  thì không gộp gì. Khi cầu nối đã thấy thì PR mới có tin riêng lúc đạt mọi luật, và nút cũ, nếu còn đó, cũng là cho PR
  mới: vẫn commit đó, vào `main`.
- **Không gộp**: commit này không có nút nữa. PR vẫn mở. Commit mới thì có nút mới.
- Lần bấm **Gộp** chỉ được bắt đầu trong hai phút kể từ lần cuối cầu nối biết không còn lần bấm nào đang chờ. Muộn hơn
  (approver tắt, máy ngủ hay mất mạng, hay còn bận một lần bấm trước) thì không được thực hiện và bạn được mời bấm lại;
  PR đã gộp, đã chọn không gộp, hay lần bấm trước chưa có kết quả thì câu trả lời nói đúng như vậy. Lần bấm muộn của
  **Không gộp** và của nút Duyệt, Từ chối thì vẫn có tác dụng.
- Mỗi nút là cho đúng một commit. Nút không làm gì khi lượt run mới nhất của công việc chưa kết thúc ở `approved` (còn
  đang chạy, hay kết thúc kiểu khác), hoặc sau khi lượt đó đã đổi commit. Khi một lượt sau được duyệt với đúng commit cũ
  thì nút cũ, nếu còn đó, dùng lại được: lần bấm kiểm lại mọi luật.
- PR được theo dõi 7 ngày kể từ lúc lượt run mới nhất của công việc được chốt. Quá hạn đó, nút cũ không còn làm gì.
- Lần bấm được trả lời "Nút … không còn hiệu lực" thì nút bị gỡ. Khi nguyên nhân hết (bạn sửa lại cấu hình, hay một
  lượt sau được duyệt với đúng commit cũ) thì nút mới được gửi khi đủ điều kiện.
- PR bạn tự gộp hay đóng trên GitHub được ghi lại, không có tin nào. Trừ PR được gộp sau khi một lần bấm **Gộp** cho
  commit đó đã bắt đầu mà không gộp được: khi ấy bạn được báo là đã gộp. PR đã đóng mà chưa gộp, khi được mở lại ở đúng
  commit đó (hay có PR mới từ commit đó), thì cầu nối thấy trong khoảng mười phút và xét như mọi PR; bấm nút cũ của PR
  được mở lại cũng vậy.
- Gộp khi một run khác đang chạy vẫn được; run mức `branch` dùng chung repo đó khi chốt có thể báo ref trên origin đổi.

**Nối tiếp khi CI đỏ.** Khi nút bị giữ vì `ci_failed`, `get_workflow_result` của run có thêm `merge_note`. Bạn nói với
ChatGPT cách xử lý; ChatGPT gọi `start_workflow` chỉ với `workspace`, `continue_run` và `answer`. Đó là một kế hoạch mới
bạn phải duyệt, và tin duyệt ghi "Câu hỏi của cầu nối". Run làm tiếp trên đúng nhánh và PR cũ. Lượt nối tiếp bị từ chối
khi PR đã gộp hay đã đóng, khi lúc đó không đọc được GitHub, khi một lượt sau của công việc đã được duyệt, hay khi
workspace không còn cho mức này.

**Tắt và quay về.** Đặt lại `"max_deliver": "pr"`: mọi nút của workspace hết tác dụng, kể cả nút đã gửi, và chuỗi mức
`merge` không nối tiếp được nữa. Chỉ muốn bỏ một repo thì xoá khoá `merge` của nó; nếu đó là repo cuối cùng có khoá này
thì đặt luôn `max_deliver` về `"pr"`. Không thì cấu hình thành sai, như khối sai: không tạo được run mới, không nút nào
dùng được, và gateway không khởi động lại được tới khi sửa.

**Quay lui về mã trước chặng 4** (`6dc8078` hay cũ hơn), khi không có run `host` nào đang chạy:

1. Đặt `max_deliver` về `"pr"` ở mọi workspace **trước**: mã cũ từ chối giá trị `"merge"` và gateway cũ không khởi động.
2. Chạy `finish` cho các run mức `merge`; nếu không, mã cũ sẽ đòi, vì nó coi nhánh đã push của các run đó là thay đổi
   lạ trên origin.
3. Checkout mã cũ, khởi động lại hộp và tunnel, chạy `sh deploy/setup.sh` và cài lại kịch bản của bản đó. Mã cũ bỏ qua
   khối `merge` và không trả lời nút Gộp.

Chỉ lùi về `c2fa788` (bản chặng 4 còn chờ Codex soát trên GitHub) thì không cần các bước trên, nhưng bản đó không đọc
được bản ghi PR do bản sau viết: commit bạn đã chọn **Không gộp** có thể có nút lại.

### Quay lui chặng 3 về chặng 2

Vẫn giữ chế độ `host`. Mã chặng 2 không đọc được dòng sổ do chặng 3 ghi: còn một dòng như vậy trong `gateway/runs/` thì
nó từ chối mọi run `host`, `finish` run đó báo lỗi, còn `clean` không dọn nó.

1. Không để run `host` nào đang chạy (huỷ từ ChatGPT hoặc chờ nó kết thúc).
2. Khi mã mới còn đó, `finish` mọi run rồi `clean --all`, như bước 2 của "Quay lui chặng 2" dưới đây.
3. Dời các dòng sổ do chặng 3 ghi sang một thư mục giữ lại. Chặng 2 sẽ quên các run đó: nhánh mà `clean --all` đã giữ
   thì tự xoá tay, và chuỗi của chúng không nối tiếp được nữa. Dòng sổ của chặng 2 và của run `box` để yên:

   ```bash
   book="${BRIDGE_STATE:-$HOME/.local/share/chalicelab-agent-bridge}/gateway"
   mkdir -p "$book/runs-stage3"
   grep -lE '^  "remote_refs_before": \{' "$book"/runs/*.json | xargs -r -d '\n' mv -t "$book/runs-stage3/"
   ```
4. Trong `gateway.json`, mỗi workspace `host` chỉ để lại một repo, và `primary` trỏ vào nó (hay bỏ khoá này): nhiều hơn
   thì gateway của chặng 2 không khởi động. Trong `workspaces/<tên>/review/` của thư mục trạng thái, xoá bản để soát của
   các repo đã bỏ (`<repo>/`, `<repo>.diff`, `<repo>.commits`): chặng 2 không tự gỡ chúng, và người soát của nó sẽ đọc
   phải.
5. `git checkout --detach d9a1436` (commit cuối của chặng 2) ở checkout chạy hộp, khởi động lại hộp và tunnel, cài kịch
   bản của commit đó (`PUT /workflows/review_loop`). Unit và profile của hai chặng giống nhau. Rồi chạy `clean --all`
   lần nữa: nó nêu tên dòng sổ mà chặng 2 không đọc được ("dòng sổ không đọc được"); dời cả tệp đó.

### Quay lui chặng 2

1. Không để run `host` nào đang chạy (huỷ từ ChatGPT hoặc chờ nó kết thúc). Bỏ workspace `host` khỏi `gateway.json`,
   khởi động lại tunnel.
2. Khi mã mới còn đó, chốt mọi run `host`: run chết mà chưa chốt chỉ được chốt ở `start_workflow` kế tiếp (sẽ không
   có nữa) hay bằng `finish`, và `clean --all` bỏ qua run chưa chốt (không báo). `finish` một run `box` chỉ báo "không
   có run host". Chạy lại vòng dưới tới khi không `finish` nào từ chối; một run CAO còn báo đang chạy thì huỷ từ
   ChatGPT hoặc chờ hết hạn của nó:

   ```bash
   for f in "${BRIDGE_STATE:-$HOME/.local/share/chalicelab-agent-bridge}"/gateway/runs/*.json; do
     python -m agent_bridge.gateway finish "$(basename "$f" .json)"; done
   ```

   Rồi `python -m agent_bridge.gateway clean --all` (xoá nhánh trong repo thật: hỏi từng nhánh chưa merge).
3. `python3 deploy/hostexec_units.py uninstall`: tắt socket, dừng mọi `agent-bridge-exec@*.service` còn chạy, kiểm danh
   sách rỗng, xoá tệp unit.
4. Gỡ profile `host` trong hộp, `claude_host_executor` và năm biến thể `claude_host_executor_<mức>` (`setup.sh` của
   bản cũ không biết các tên này):

   ```bash
   python3 deploy/box.py run -- sh -c 'for f in "$HOME"/.aws/cli-agent-orchestrator/agent-store/claude_host_executor*.md; do
     [ -e "$f" ] && cao profile remove "$(basename "$f" .md)" --yes; done'
   ```
5. Mã: `git checkout --detach <commit trước chặng 2>` ở checkout chạy hộp (không `git checkout main -- deploy src`: cách
   đó để lại tệp mới như `hostexec.py` và unit mẫu). Khởi động lại hộp (nó không gắn `/run/bridge/exec` nữa), chạy lại
   `setup.sh`, cài kịch bản của bản cũ.

Không hoàn lại được bằng các bước trên: mục dự án trong `~/.claude.json`, thư mục `~/.claude/projects/<thư mục run>`,
tệp ghi nhớ người làm đã đổi (`memory_changed`), và thứ người làm đã làm trên cụm hay trên GitHub.

## Khi có trục trặc

| Thấy | Nguyên nhân thường gặp |
|---|---|
| `box: cờ bị cấm: …` trong pane, agent không lên | Profile thiếu `permissionMode` (Claude) hoặc `codexProfile` (Codex): CAO đã thêm cờ bỏ qua quyền |
| `Claude Code initialization timed out after 60s` | Claude dừng ở một màn hình không ai trả lời. Workspace `box`: màn hình chào vì `platform.claude.com` bị chặn, thiếu `hasCompletedOnboarding` trong `~/.claude/.claude.json` của hộp. Workspace `host`: xem bản ghi terminal trong `STATE/home/.aws/cli-agent-orchestrator/logs/terminal/` (đã gặp: hộp hỏi tin repo của `--add-dir`) |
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
| `escalated:policy_conflict` | Có tiêu chí chỉ đạt được bằng một việc mức giao cấm (gộp, triển khai, hay ở mức `branch` là push, bình luận): đọc khối `policy_conflict`. Không nối tiếp được; viết lại việc rồi tạo run mới |
| `escalated:unverified` | Người soát đã duyệt nhưng không xác nhận được trạng thái cuối của nhánh (bước chốt hỏng, bảng đầu nhánh không đọc được, hay người làm có thể còn chạy): chạy `finish <mã run>` ở máy và xem nhánh |
| Kế hoạch có dòng nhắc (`plan_hint`) | Chữ của việc có vẻ đòi thứ mức giao không cho. Đọc lại việc: nếu đúng thế thì từ chối rồi viết lại (hoặc nhờ ChatGPT tạo lại với `deliver` là `pr` khi workspace cho mức đó); nếu dòng nhắc sai thì duyệt như thường |
| Tin "CẢNH BÁO" sau một run `host` | Một PR của nhánh run đã gộp hay đang bật tự gộp, hoặc `main` của origin là một commit mà nhánh run đang có hay từng có: xem trên GitHub (có thể do chính người vận hành gộp lúc run còn mở), hoàn lại bằng tay nếu cần, rồi `finish <mã run>` |
| Kết quả nói không kiểm được GitHub (`checked: false`) | `gh` hay mạng hỏng lúc chốt, repo không có nhánh `main` (hay nhánh đó bị xoá trong lúc run), cấu hình git hay hook đổi trong lúc run, người làm có thể còn chạy, hoặc dòng sổ của bản cũ: tự xem PR và nhánh trên GitHub. Không được đọc là "sạch" |
| Run `host` nào cũng đòi `finish` vì repo thật đổi | Người làm đã chạy `git fetch` trong worktree: `refs/remotes/origin/*` dùng chung nên đổi theo. Xem bảng rồi `finish <mã run>` |
| `finish` báo `gitdir` đổi ngay sau khi nâng cấp | Dòng sổ ghi theo khuôn của bản trước 18/12/2026: xem nhánh và PR của run trên GitHub (các phép kiểm đó không chạy), rồi `finish <mã run>` một lần |
| `escalated:advice_parked` | Lượt hỏi kỹ thuật không chứng minh được là an toàn để đi tiếp: xem `advice.error` trong kết quả (`not_settled`: một phiên người làm chưa chắc đã dừng; `advice_open`: lượt hỏi còn dở, thường vì không ghi được checkpoint; `tree_dirty`: còn tệp chưa commit; `read_changed_tree`: worktree đổi lúc đang hỏi). Worktree và commit còn nguyên; `advice_resume` trong `get_workflow_status` nói lượt hỏi có khôi phục được không, và vì sao |
| `escalated:step_timeout` | Một bước hết hạn (thường Claude dừng ở một hộp thoại): xem `screen_tail`; `get_agent_conversation` đọc được bản ghi của bước đó (màn hình đang mở nếu việc đóng terminal hỏng); xem `terminal_closed` |
| Bấm nút trên Telegram mà không có gì xảy ra | Xem `run/approver.log`. Approver không chạy: chưa ghi danh lúc bật tunnel, hoặc `gateway/telegram.json` đã đổi hay bị xoá (approver dừng hẳn): khởi động lại tunnel. Trong lúc đó duyệt ở terminal |
| Câu trả lời của `start_workflow` có trường `telegram` | Lần gọi này không gửi tin: gửi hỏng (chưa ghi danh, Telegram lỗi, quá 10 giây), hoặc kế hoạch đang chờ đã được gửi lúc tạo. Không có tin kèm nút cho `plan_ref` đó thì duyệt ở terminal, `approve <plan_ref>` |
| Run mức `merge` đã `approved` mà không có nút Gộp | Đợi tin nêu lý do (bảng ở mục "Nút Gộp"), hay gọi `finish <mã run>` để xem mỗi repo đang ở đâu. Không có gì cả: approver không chạy, workspace hay repo không còn khai `merge`, cấu hình không còn hợp lệ (không có tin nào báo), hoặc run đã chốt quá 7 ngày |
| `run/approver.log` lặp dòng `approver: getUpdates: TelegramError` | Token bị thu hồi, hoặc máy mất mạng (cũng có thể: một tiến trình khác đang hỏi cùng bot). Nhật ký cố ý chỉ giữ tên lớp lỗi, vì chữ lỗi có thể mang token, nên không phân biệt được các trường hợp: thử mạng trước, rồi ghi danh lại |
| Bấm nút, bot báo "Kế hoạch <mã> không còn (…)" | Kế hoạch đã chạy, đã bị từ chối, hoặc quá 30 phút. Vẫn muốn chạy thì bảo ChatGPT gọi lại `start_workflow` để có kế hoạch mới |
| `escalated:check_failed` | Người soát đã duyệt nhưng lệnh kiểm không cho bằng chứng đủ: xem `check_state`. `failed`: mã khác 0; `timeout`: quá hạn; `unknown`: kết quả thiếu, sai dạng, bị dừng giữa chừng hay cổng hỏng (xem `check.error`); `resource_wait`, `scratch_refused`: lệnh không chạy, xem `check.output` (chỉ khi bật `check_scratch`). Mọi run `host` có lệnh kiểm đều `unknown` sau khi nâng cấp: `hostexec` còn bản cũ |
| `escalated:head_moved` | `HEAD` quanh hoặc sau lệnh kiểm khác commit reviewer vừa duyệt: executor (hoặc lệnh kiểm) đã commit thêm |
| `start_workflow` trả `… is not enabled on this server` | `gateway.json` chưa có `run_options` cho vai đó |
| `start_workflow` trả "a workflow is already running" sau khi hộp hay CAO khởi động lại, hoặc sau khi đăng xuất | Run đó chết theo hộp nhưng CAO vẫn liệt kê là đang chạy: bảo ChatGPT huỷ run đó (`cancel_workflow`; với run `host` việc này cũng chốt nó), rồi chờ 120 giây. Không `resume` run `host` |
| `the previous run ended as …; wait Ns` | Run trước không trọn vẹn: chờ 120 giây (dự phòng khi việc đóng terminal của bước quá hạn hỏng) |
| Bản ghi bước không thấy banner, `transcript_truncated: true` | CAO đã cắt đầu bản ghi dài; banner nằm ở phần bị cắt, không phải dấu hiệu sai model |
| `start_workflow` trả "the run book on the server has an entry that cannot be read" | Một dòng sổ run hỏng hay quá lớn, hoặc một tệp `*.json` lạ trong `gateway/runs/`: chạy `finish <mã run>` ở máy, rồi chuyển tệp đó ra khỏi thư mục sổ (sau khi xem tay worktree và nhánh của run đó: gateway sẽ quên nó) |
| `start_workflow` trả "run … of this workspace ended with something the user must look at" (hay "of workspace …, which shares a repository with this one") | Run `host` trước, của workspace này hay của workspace khác có chung repo, có điều phải xem: chạy `finish <mã run>` ở máy, đọc bảng, rồi bảo ChatGPT gọi lại |
| Fetch bị từ chối vì khoá cấu hình git của repo | Repo thật có khoá chạy được chương trình hay đổi hướng remote (`url.*`, `credential.*`, `core.gitProxy`, …). Xem khoá nằm ở đâu (`git config --show-origin --get-regexp '<khoá>'`). Khoá mới xuất hiện mà Linh không đặt là dấu hiệu người làm đã sửa cấu hình: coi như sự cố, xem run trước đó, rồi mới gỡ (`git config --unset`) và gọi lại |
| Bước người làm `host` hỏng với "run is not running" | Run đã chốt hay quá hạn (CAO chạy lại một run đã chốt cũng vậy): đúng, không phải lỗi |
| `box.py up` dừng, đòi `hostexec_units.py install` | `gateway.json` có workspace `host` mà cổng chưa cài |
| `403 approval_required` sau khi đã duyệt | Input, repo, **mã kịch bản** hoặc **bất kỳ profile nào** đã đổi: `plan_id` mới, duyệt lại |
