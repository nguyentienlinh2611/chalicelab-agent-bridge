# chalicelab-agent-bridge

Ghi chú vận hành bằng tiếng Việt. Bản giới thiệu tiếng Anh: [`README.md`](README.md).

Lớp mỏng quanh [AWS CLI Agent Orchestrator](https://github.com/awslabs/cli-agent-orchestrator) để ChatGPT.com
giao việc cho Claude Code (làm) và Codex (soát độc lập) trên máy homelab, trong một hộp cách ly.

Trạng thái 09/12/2026: Phase 0 đạt cả bảy cổng (ChatGPT Business đã gọi được công cụ qua tunnel), Phase 1 đã chạy
bốn run trên repo thử, Phase 2 (gateway 11 công cụ) xong và đã thử cục bộ. Ngày 09/12 một lượt soát độc lập và việc
đo lại hộp tìm ra các đường vòng quanh ranh giới (tmux, API của CAO, lệnh kiểm, cấu hình Codex trong repo); tất cả
đã vá và đo lại (`docs/poc-results.md`, mục 09/12). Gateway đã đặt sau tunnel ngày 09/12 (Linh duyệt, chỉ workspace `poc1`); cùng ngày ChatGPT hỏi Codex qua `ask_agent`, gọi `start_workflow`, Linh duyệt kế hoạch trên máy, và run đầu của
kịch bản bản 09/12 chạy tới `approved` ở vòng 1/3 (`docs/poc-results.md`). Chiều 09/12 thêm hai run từ ChatGPT (đều `approved`), và bản ghi bước của Claude được sửa (Claude vẽ trên
màn hình chính; gateway trả câu trả lời cuối của từng bước). Chưa đo: run chạy tiếp khi đóng trình duyệt, và một
run thật sau bản sửa. Tắt: `python3 deploy/tunnel.py down`, `python3 deploy/box.py down`.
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
uv run pytest -q                   # 40 kiểm thử; phần đo ranh giới chạy trên hộp thật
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
uv run python -m agent_bridge.gateway pending      # kế hoạch đang chờ người duyệt
uv run python -m agent_bridge.gateway approve <mã> # in input sẽ chạy, gõ "duyet" để đồng ý
tail ~/.local/share/chalicelab-agent-bridge/gateway/audit.log   # mỗi lời gọi công cụ một dòng
```

Sau khi duyệt, bên gọi phải gọi lại `start_workflow` với đúng tham số cũ. Nối với ChatGPT: `docs/tunnel-setup.md`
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
| `escalated:head_moved` | `HEAD` sau lệnh kiểm khác commit reviewer vừa duyệt: executor (hoặc lệnh kiểm) đã commit thêm |
| `403 approval_required` sau khi đã duyệt | Input, repo, **mã kịch bản** hoặc **bất kỳ profile nào** đã đổi: `plan_id` mới, duyệt lại |
