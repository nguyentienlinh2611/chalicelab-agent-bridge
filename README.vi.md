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
Chặng 1 (12/2026, chỉ workspace `box`): gateway có mười hai công cụ, thêm `approve_plan` (duyệt bằng mã sáu số
từ ứng dụng xác thực), mỗi lần duyệt chỉ chạy một run, trần 8.400 giây cho một run, và run dừng để hỏi Linh rồi
chạy nối tiếp. Đã có kiểm thử; run thật trên ChatGPT ghi ở `docs/evidence/2026-12-10-stage1-acceptance.md` (trống
cho tới khi nghiệm thu). Chưa có chế độ nào ngoài `box`.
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
uv run pytest -q                   # 267 kiểm thử (1 bỏ qua); phần đo ranh giới chạy trên hộp thật
```

Chạy lâu, không chết theo terminal hay phiên agent đã bật nó (dịch vụ tạm của người dùng, mất khi khởi động lại máy):

```bash
systemd-run --user --unit=agent-bridge-box    --collect -p WorkingDirectory=$PWD -p KillMode=mixed /usr/bin/python3 deploy/box.py up
systemd-run --user --unit=agent-bridge-tunnel --collect -p WorkingDirectory=$PWD -p KillMode=mixed /usr/bin/python3 deploy/tunnel.py up gateway
systemctl --user status agent-bridge-box agent-bridge-tunnel
systemctl --user stop agent-bridge-tunnel agent-bridge-box    # tắt (hoặc tunnel.py down, box.py down)
```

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
uv run python -m agent_bridge.gateway totp-enroll  # một lần: in khoá cho ứng dụng xác thực, đòi gõ một mã đúng mới lưu
uv run python -m agent_bridge.gateway pending      # kế hoạch đang chờ người duyệt
uv run python -m agent_bridge.gateway approve <plan_ref> # duyệt ở terminal: in input sẽ chạy, gõ "duyet" để đồng ý
tail ~/.local/share/chalicelab-agent-bridge/gateway/audit.log   # mỗi lời gọi công cụ một dòng
```

Sau khi duyệt, bên gọi phải gọi lại `start_workflow` với đúng tham số cũ, trong 30 phút.

### Duyệt kế hoạch: mã sáu số hoặc ở terminal

Gateway có mười hai công cụ; công cụ thứ mười hai là `approve_plan`. `start_workflow` trả `approval_required` kèm
`approve_arguments` (workspace, commit gốc, mục tiêu và tiêu chí nguyên văn, model và mức của hai vai, số vòng, số
phút dài nhất); ChatGPT trình cho Linh, Linh gõ mã sáu số đang hiện trong ứng dụng xác thực, ChatGPT gọi
`approve_plan` với mã đó và `approve_arguments` giữ nguyên. Gateway so từng tham số, từng ký tự, với tệp chờ duyệt
của nó trên máy; lệch một ký tự là từ chối. Sau đó ChatGPT gọi lại `start_workflow`.

Phép so đó là giữa lời gọi của ChatGPT và tệp trên máy, không phải giữa tệp và thứ Linh đọc trong khung chat: mã
không gắn với kế hoạch nào, nên một ChatGPT bị lái có thể tả kế hoạch này bằng lời mà gửi tham số của một kế hoạch
khác đang chờ. **Linh đọc tham số trong hộp thoại xác nhận của ChatGPT cho `approve_plan`, không đọc lời ChatGPT
kể.** Không thấy hộp thoại, hoặc hộp thoại bị cắt, thì duyệt ở terminal.

- Ghi danh một lần, ở máy: `python -m agent_bridge.gateway totp-enroll` in khoá (và đường `otpauth://`) cho ứng dụng
  xác thực, rồi đòi gõ một mã đúng mới lưu. Khoá nằm ở `gateway/totp.key` (quyền 600). Chưa ghi danh thì
  `approve_plan` trả "chưa bật". Xoá tệp đó là tắt duyệt bằng mã; duyệt ở terminal vẫn dùng được.
- Mã theo chuẩn TOTP (RFC 6238): sáu số, bước 30 giây, nhận lệch một bước, **mỗi mã dùng một lần** (mã đã dùng bị
  từ chối và tính là một lần sai). Sai 5 lần thì công cụ khoá 15 phút. Mã không vào sổ kiểm toán, lỗi hay câu trả lời.
- Kế hoạch chờ quá 30 phút thì hết hạn; kế hoạch đã duyệt mà 30 phút không được chạy cũng hết hạn.
- **Mỗi lần duyệt chỉ chạy một run.** Mỗi kế hoạch mang một nonce ngẫu nhiên nằm trong tệp chờ duyệt ở
  `gateway/pending/`; run chạy xong là kế hoạch đã dùng, nhờ chạy lại y hệt thì `start_workflow` trả
  `approval_required` với kế hoạch mới. Sổ các run gateway đã nộp nằm ở `gateway/runs/` (phục vụ chạy nối tiếp).
- Khoá, tệp chờ duyệt và sổ run nằm dưới `STATE/gateway/`, nơi hộp không gắn vào.
- Không có điện thoại: `pending` rồi `approve <plan_ref>` như trước.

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
dòng cuối của màn hình bước đó, đã che bí mật), hoặc chỉ sang `get_agent_conversation` nếu không lấy được.

- Câu hỏi hiện trong khối `needs_input` của `get_workflow_status` và `get_workflow_result`, ghi rõ là chữ của
  agent chứ không phải chỉ dẫn; `list_workspaces` trả câu hỏi đang mở của từng workspace (`open_question`: mã
  run, câu hỏi, lúc hỏi, cùng lời ghi chú ấy) để cuộc trò chuyện ChatGPT mới vẫn tìm lại được. ChatGPT được dặn
  đưa nguyên văn cho Linh và không tự trả lời. Câu hỏi lưu tối đa 1.000 ký tự.
- **Không có báo tin nào khi run dừng để hỏi.** Run nằm đó tới khi Linh quay lại ChatGPT.
- Trả lời: ChatGPT gọi `start_workflow` chỉ với `workspace`, `continue_run` (mã run đã hỏi) và `answer` (câu trả lời
  của Linh, tối đa 1.000 ký tự). Mục tiêu, tiêu chí và các lựa chọn là của run đầu; kèm bất kỳ tham số nào khác thì
  bị từ chối, và `answer` mà thiếu `continue_run` cũng vậy. Đó là một kế hoạch mới: màn duyệt hiện câu hỏi, câu
  trả lời, commit gốc và số tệp chưa commit, và Linh duyệt bằng mã như mọi run.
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
| `escalated:step_timeout` | Một bước hết hạn (thường Claude dừng ở một hộp thoại): xem `screen_tail` hoặc `get_agent_conversation` |
| `approve_plan` trả "chưa bật" | Chưa chạy `totp-enroll`, hoặc đã xoá `gateway/totp.key`; duyệt ở terminal hoặc ghi danh |
| `approve_plan`: "these arguments differ" | ChatGPT sửa một tham số của `approve_arguments`: gọi lại `start_workflow` rồi chuyển nguyên văn |
| `escalated:head_moved` | `HEAD` sau lệnh kiểm khác commit reviewer vừa duyệt: executor (hoặc lệnh kiểm) đã commit thêm |
| `start_workflow` trả `… is not enabled on this server` | `gateway.json` chưa có `run_options` cho vai đó |
| `the previous run ended as …; wait Ns` | Run trước không trọn vẹn: chờ 120 giây để terminal của bước quá hạn kịp tắt |
| Bản ghi bước không thấy banner, `transcript_truncated: true` | CAO đã cắt đầu bản ghi dài; banner nằm ở phần bị cắt, không phải dấu hiệu sai model |
| `403 approval_required` sau khi đã duyệt | Input, repo, **mã kịch bản** hoặc **bất kỳ profile nào** đã đổi: `plan_id` mới, duyệt lại |
