# Kiến trúc (bản 3: quanh AWS CAO)

Bản này thay bản 2 (gateway tự viết lớp provider, kho tác vụ, vòng lặp). Theo quyết định ngày 08/12/2026,
runtime là AWS CLI Agent Orchestrator; phần của ta là lớp mỏng về an ninh và tích hợp. Chi tiết về CAO và
số đo: `docs/cao-integration.md`, `docs/poc-results.md`.

## Sơ đồ

```
ChatGPT.com (Linh; gói Business)                                   [Phase 3]
   │  Secure MCP Tunnel: tunnel-client gọi RA api.openai.com:443, không mở cổng vào
   ▼
Gateway MCP (ngoài hộp, cùng máy)                  [Phase 2: xong; sau tunnel từ 09/12]
   │  11 công cụ, kiểm workspace + quyền trước khi chuyển tiếp, che bí mật, ghi sổ kiểm toán
   │  unix socket (quyền 600)  ~/.local/share/chalicelab-agent-bridge/run/cao.sock
   ▼
╔═ HỘP (bubblewrap: HOME riêng, chỉ loopback, PID riêng, no_new_privs) ════════════╗   [Phase 0-1: xong]
║  cao-server 127.0.0.1:9889 ── tmux ──┬─ pane: claude  (lớp bọc + Landlock: ghi workspace)  ║
║     │ sổ workflow, profile            └─ pane: codex   (lớp bọc + Landlock: chỉ đọc)        ║
║     └─ tiến trình kịch bản review_loop.py (luật chuyển bước, không có mô hình)              ║
║  /workspace/<tên>  ← chỉ các repo nằm trong ~/.local/share/chalicelab-agent-bridge/workspaces ║
╚══════════════│═══════════════════════════════════════════════════════════════════╝
               ▼ proxy CONNECT theo danh sách (ngoài hộp), ghi run/egress.log
        api.anthropic.com · chatgpt.com · auth.openai.com      (mọi đích khác: 403)
```

Bốn điều sơ đồ không vẽ được (từ 09/12/2026; lý do và số đo ở `docs/poc-results.md`, mục 09/12):

- **`run/` chỉ máy chủ thấy.** Hộp chỉ được gắn đúng một tệp trong đó: socket của proxy đường ra. Socket API
  của CAO (`run/cao.sock`) do máy chủ tạo rồi trao vào hộp dưới dạng file descriptor đang nghe; trong hộp không
  có đường dẫn nào tới nó.
- **Hai agent chạy dưới Landlock cộng một bộ lọc seccomp** (`landlock.py --connect 8118 --no-unix`): TCP chỉ
  tới cổng proxy 8118, không tới API của CAO ở 9889; không tạo được socket unix, nên không nói được với tmux.
- **Mọi `git` trong hộp là `deploy/box/confined/git`** (Landlock: chỉ đọc workspace), kể cả `git` mà
  `cao-server`, kịch bản và Codex tự gọi. `check_cmd` chạy dưới Landlock với quyền của executor, không token.
- **`.codex` và `.agents` của mỗi workspace bị ghim** thành thư mục rỗng chỉ đọc: repo không mang được cấu hình
  Codex (máy chủ MCP, hook) vào phiên của reviewer.

## Thành phần của ta

| Tệp | Việc | Trạng thái |
|---|---|---|
| `deploy/box.py` | Dựng hộp, chạy proxy đường ra, tạo socket API của CAO và trao fd vào hộp, ghim `.codex`/`.agents` của workspace | chạy, có kiểm thử |
| `deploy/box/init.sh` | Trong hộp: nối proxy, nối fd API vào `cao-server` rồi đóng fd với mọi tiến trình khác, chạy `cao-server` | chạy |
| `deploy/box/shims/{claude,codex,tmux}` | Cấm cờ bỏ qua quyền, nạp token, áp Landlock | chạy, có kiểm thử |
| `deploy/box/landlock.py` | Cho một lệnh và con cháu của nó: giới hạn đọc/ghi tệp, cổng TCP được nối, và cấm socket unix (seccomp) | chạy, có kiểm thử |
| `deploy/box/confined/git` | `git` dưới Landlock, đứng đầu `PATH` của `cao-server`, kịch bản và Codex | chạy, có kiểm thử |
| `deploy/box/selftest.sh` | Bài tự thử ranh giới để một agent chạy bằng công cụ lệnh của nó | đã chạy với cả hai agent (09/12) |
| `deploy/box/profiles/` | `claude_executor`, `codex_reviewer` | đã cài vào CAO |
| `deploy/box/seed/` | Cấu hình ban đầu của HOME trong hộp (Codex chỉ đọc, quyền Claude) | đã chép |
| `deploy/box/workflows/review_loop.py` | Vòng thực thi–review có giới hạn | bản 08/12 đã chạy bốn run thật (xem `docs/poc-results.md`); bản 09/12 (lệnh kiểm và `git` dưới Landlock, luật `head_moved`) có kiểm thử và một run thật do ChatGPT khởi động (`approved` ở vòng 1) |
| `src/agent_bridge/cao.py` | Client HTTP tới CAO qua unix socket | chạy |
| `deploy/tunnel.py` | Hộp riêng cho `tunnel-client` của OpenAI: chỉ ra được `api.openai.com`, Harpoon tắt. `up gateway` = gateway sau tunnel, cùng approver nếu đã ghi danh Telegram (cả hai chạy ngoài hộp), `up probe` = máy chủ thử; `up` trần không chạy gì | chạy, có kiểm thử; chế độ `probe` đã mang lời gọi từ ChatGPT (08/12); chế độ gateway bật lần đầu 09/12 (`tunnel-client` nhận socket của gateway) và đã mang 22 lời gọi công cụ từ ChatGPT trong ngày, không lời nào hỏng |
| `src/agent_bridge/probe.py` | Máy chủ MCP thử cho cổng 5 (một công cụ đọc, một công cụ ghi) | có kiểm thử; ChatGPT đã gọi cả hai công cụ (08/12) |
| `src/agent_bridge/redact.py` | Che bí mật trong chữ trả về | nối vào gateway, có kiểm thử |
| `src/agent_bridge/gateway.py` | Mặt công cụ cho ChatGPT: 11 công cụ MCP (stdio), sổ kiểm toán, lệnh của người (`pending`, `approve`, `telegram-enroll`), hàm duyệt và từ chối dùng chung cho terminal và Telegram | chạy, có kiểm thử; đã thử với CAO thật (08/12); đặt sau tunnel 09/12 |
| `src/agent_bridge/telegram.py` | Bot Telegram của Linh: gửi kế hoạch chờ duyệt (dựng từ tệp chờ duyệt, chia phần, nút Duyệt/Từ chối ở tin cuối) và lệnh ghi danh `telegram-enroll` | có kiểm thử với Telegram giả; chưa gọi Telegram thật |
| `src/agent_bridge/approver.py` | Nhận nút bấm bằng long polling, chỉ từ tài khoản và cuộc trò chuyện đã ghi danh; duyệt hay từ chối qua cùng hàm với lệnh ở terminal | có kiểm thử với Telegram giả; chạy cạnh gateway khi `tunnel.py up gateway` và đã ghi danh |

## Hai vai

- **Claude Executor** (`claude_code`): phân tích repo, lập kế hoạch, viết mã, chạy kiểm thử, sửa theo
  review, phản bác có bằng chứng. Ghi được đúng một workspace.
- **Codex Reviewer** (`codex`): tự đọc repo, `git diff`, tự chạy lệnh chỉ đọc; trả phát hiện có cấu trúc
  và một dòng `VERDICT`. Không ghi được repo. Ở vòng đầu nó không được đưa báo cáo của executor.

Đổi vai là đổi hai hằng `EXECUTOR`/`REVIEWER` trong kịch bản và profile tương ứng.

## Vòng làm việc (mục 6 của quyết định)

```
input: objective, criteria (cố định cho cả run), check_cmd, max_rounds ≤ 5, step_timeout
 propose (Claude, không sửa tệp) → review-proposal (Codex)
 lặp n = 1..max_rounds:
    implement-n (Claude)  → review-n (Codex, đọc repo ở HEAD mới)
       VERDICT: APPROVE          → thoát vòng
       VERDICT: REQUEST_CHANGES  → phát hiện chuyển cho implement-(n+1)
       không có dòng VERDICT     → dừng, "escalated:no_verdict"
       hai vòng liền không có commit mới mà vẫn REQUEST_CHANGES → dừng, "escalated:stalled"
 kịch bản tự chạy check_cmd (dưới Landlock, quyền của executor), rồi đọc lại HEAD
       check_cmd khác 0                                  → "escalated:check_failed"
       được duyệt nhưng HEAD khác commit reviewer đã soát → "escalated:head_moved"
 kết quả: approved | escalated:max_rounds | escalated:stalled | escalated:no_verdict | escalated:check_failed
          | escalated:head_moved | escalated:step_timeout | escalated:needs_input
```

- Chuyển bước là code: biểu thức chính quy trên dòng `VERDICT` cuối cùng và một bộ đếm. Không có mô hình
  thứ ba làm trọng tài.
- Hai agent đồng ý chưa phải bằng chứng: phải thêm `check_cmd` trả 0, do kịch bản chạy. Và cả hai cộng lại
  vẫn chưa thay người xem diff: run `poc1-r2` được duyệt với 4 tệp `.pyc` nằm trong commit.
- Tiêu chí nằm trong input; CAO ghi input vào sổ và băm vào `plan_id`, nên không đổi được giữa chừng.
- Chạy trong `cao-server`, không cần trình duyệt mở. Mỗi bước có hạn `step_timeout`; quá hạn thì kịch bản đóng terminal của bước và dừng với `escalated:step_timeout`.
- Ngân sách token: **không đo được** khi chạy bằng gói thuê bao qua giao diện tmux. Giới hạn thay thế là
  số vòng nhân hạn mỗi bước.

## Mặt công cụ cho ChatGPT (`src/agent_bridge/gateway.py`)

Mười một công cụ (theo mục 7 của quyết định). Số đo: `docs/poc-results.md`, mục "Phase 2". Chặng 1 từng thêm
`approve_plan` (duyệt bằng mã sáu số do ChatGPT chuyển); ngày 11/12/2026 ChatGPT từ chối chuyển mã, nên từ 12/12/2026
công cụ đó bị bỏ và Linh duyệt bằng nút Telegram hoặc ở terminal.

| Công cụ | Dựa trên |
|---|---|
| `list_workspaces` | danh sách cho phép của gateway (không phải của CAO) |
| `start_workflow` | `POST /workflows/runs:submit` với kịch bản **cố định** `review_loop`; `check_cmd` và hạn mỗi bước lấy từ cấu hình workspace, không nhận từ ChatGPT; một run một lúc |
| `get_workflow_status`, `get_workflow_result` | `GET /workflows/runs/{id}`, cộng `~/results/<id>.json` do kịch bản ghi; run bị huỷ không có tệp kết quả |
| `get_agent_conversation` | `…/steps/{step}/transcript` (chưa có thì `…/screen` của terminal còn mở), hoặc câu trả lời mới nhất của một cuộc hỏi-đáp; gateway tự cắt trang 12.000 ký tự |
| `cancel_workflow` | `POST …/cancel`, chỉ khi run đang chạy |
| `get_git_diff`, `read_workspace_file` | gateway đọc repo **trong một sandbox** chỉ thấy đúng workspace đó (chỉ đọc), không mạng |
| `get_execution_evidence` | `~/results/<id>.json` (mã thoát của lệnh kiểm, verdict kèm commit) + `run/egress.log` trong khoảng giờ của run |
| `ask_agent`, `send_agent_message` | `POST /sessions`, `POST /terminals/{id}/input` với profile chỉ đọc `codex_reviewer`; chỉ tới được phiên do `ask_agent` mở, không tới terminal của workflow |

Không đưa ra: chạy lệnh tuỳ ý, thư mục tuỳ ý, cài profile, tạo/sửa kịch bản, **duyệt kế hoạch** (chỉ người duyệt,
bằng nút Telegram hoặc ở máy), bộ công cụ của `cao-ops-mcp`. Mọi công cụ trả lời ngay (hạn 120 giây của tunnel).

Luật của lớp này:

- **Cấu hình** ở `~/.local/share/chalicelab-agent-bridge/gateway.json`:
  `{"workspaces": {"<tên>": {"write": true, "check_cmd": "…", "step_timeout": 900}}}`. Thiếu tệp thì mọi
  công cụ từ chối. Thiếu `"write": true` thì workspace chỉ đọc được, không chạy workflow.
- **Duyệt là việc của người, bằng nút Telegram hoặc ở máy.** Khi CAO đòi duyệt, `start_workflow` trả
  `approval_required` kèm `plan_ref` và `plan`, và ghi input (cùng nonce và mã kế hoạch của CAO) vào
  `gateway/pending/`, nơi hộp không thấy. Hai đường, cùng một hàm (`approve_ref`, `deny_ref` trong `gateway.py`),
  cùng khoá tệp, cùng sổ: (1) với kế hoạch vừa tạo, gateway gửi một tin dựng từ tệp chờ duyệt tới bot Telegram đã
  ghi danh (`telegram.py`), nút Duyệt/Từ chối ở tin cuối; `approver.py` nhận lần bấm bằng long polling, chỉ của
  đúng tài khoản trong đúng cuộc trò chuyện đã ghi danh (`telegram-enroll`), rồi duyệt hay từ chối; gửi không xong
  trong 10 giây thì câu trả lời có thêm trường `telegram` chỉ sang terminal. Lời gọi lại trên kế hoạch đang chờ
  không gửi lại, và trường `telegram` nói vậy; kế hoạch đã duyệt mà CAO mất lượt duyệt thì được gửi lại như kế hoạch
  mới (nút đã gỡ). Không có trường `telegram` nghĩa là tin vừa được gửi; (2) ở máy,
  `python -m agent_bridge.gateway pending` rồi `… approve <plan_ref>`: lệnh in đúng input sẽ chạy và đòi gõ
  `duyet`. Duyệt chỉ đánh dấu tệp chờ duyệt; lời gọi lại `start_workflow` mới nộp run. Không công cụ MCP nào duyệt
  được, và ngoài hai đường này không có đường nào tới route duyệt. Sổ kiểm toán ghi `approve@terminal`,
  `approve@telegram`, `deny@telegram`, và `telegram:ignored` cho mọi lần bấm hay tin khác bị bỏ.
- **Mỗi lần duyệt một run.** Mỗi kế hoạch có nonce riêng, nên mã kế hoạch đổi sau mỗi run; gọi lại y hệt sau khi
  run đã nộp thì phải duyệt lại. Gateway ghi sổ các run đã nộp ở `gateway/runs/` (`runs.py`) để chạy nối tiếp.
  Tệp chờ duyệt hết hạn sau 30 phút.
- **Trần 8.400 giây** cho một run (`options.worst_case_seconds`); vượt thì từ chối.
- **Run dừng để hỏi.** Kịch bản nhận ra đoạn cuối `NEEDS_INPUT:` ở bước của người làm và dừng với
  `escalated:needs_input`; gateway trả câu hỏi trong khối `needs_input`, và `start_workflow` với `continue_run` +
  `answer` chạy nối tiếp từ gốc cũ (cũng cần người duyệt, như mọi run). Hết hạn một bước thì `escalated:step_timeout`; CAO không đóng terminal khi trả 504 nên kịch bản gọi `DELETE /terminals/{id}` ngay (Linh quyết 13/12/2026) và ghi `terminal_closed`.
- **Repo là dữ liệu lạ.** Agent viết repo, nên `git` và `cat` chạy ngay trên máy là một đường thoát: một
  symlink trong repo, hoặc `objects/info/alternates` trỏ vào repo khác, sẽ cho ChatGPT đọc tệp của máy.
  Mọi lệnh đọc chạy trong bubblewrap `--unshare-all` (không `/proc`, tên máy cố định, không HOME), workspace
  gắn theo file descriptor mở bằng `O_NOFOLLOW`. Đọc tệp là mở từng thành phần đường dẫn với `O_NOFOLLOW`:
  không theo symlink nào, chỉ đọc tệp thường. `git diff` chạy với replace tắt và `--text`, để repo không giấu
  được tệp. Lệnh đọc hết giờ hoặc thoát khác 0 là một lỗi báo cho bên gọi, không phải kết quả rỗng. Tối đa
  ba lệnh đọc cùng lúc.
- **Lỗi.** Chỉ câu từ chối do gateway tự viết tới được ChatGPT. Thân lỗi của CAO và mọi lỗi khác ở lại
  `gateway/audit.log` trên máy; ra ngoài là một câu chung.
- **Sổ kiểm toán** `gateway/audit.log`: một dòng JSON mỗi lời gọi (công cụ, tham số đã che và cắt 200 ký
  tự, đạt hay không, thời gian).
- **Người duyệt thấy đúng thứ sẽ chạy.** `gateway approve` và tin Telegram in input với mọi ký tự không in được
  viết thành `\uXXXX`, để chữ ẩn hay ký tự đổi chiều không lọt qua mắt. Tin Telegram gửi dạng chữ thường (không
  `parse_mode`), nên chữ do agent hay ChatGPT viết không thành định dạng, cũng không thành liên kết có đích giấu sau
  chữ. Nhưng Telegram vẫn tự biến đường dẫn, @tên, /lệnh, email và số điện thoại trong chữ thường thành chữ bấm
  được, hiện nguyên văn (không xem trước liên kết): đừng bấm liên kết trong tin duyệt.
- **Đường truyền.** MCP qua stdio (thử cục bộ), hoặc `gateway serve <socket>`: HTTP không giữ phiên trên
  một unix socket quyền 600, chỉ nhận Host `gateway`. Sau tunnel, gateway chạy ngoài hộp tunnel và
  `tunnel-client` nối vào socket đó (`--mcp.server-url …,unix-socket=…`): binary của bên thứ ba chỉ nói
  được MCP với 11 công cụ, không chạm được `cao.sock`. Không có cổng TCP nào nghe, nên không cần Bearer.
  Approver cũng chạy ngoài hộp (nó giữ token bot và gọi `api.telegram.org`); nó chỉ gọi ra, không mở cổng nào.

Đã biết: `ask_agent` chỉ có Codex (Claude chưa có profile chỉ đọc), và profile reviewer luôn thêm một dòng
`VERDICT` vào cuối câu trả lời, kể cả khi chỉ được hỏi một câu.

## Những gì cố ý không làm

Không fork CAO. Không dashboard hay khung chat riêng. Không thêm khung điều phối khác. SaaS nhắn tin duy nhất là
bot Telegram dùng để duyệt kế hoạch (từ 12/12/2026); nó chỉ mang nút Duyệt/Từ chối, không mang lệnh nào tới agent.
Không khoá API trả tiền. Không tự động push, merge, deploy: hộp không có đường nào để làm việc đó.
