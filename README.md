# chalicelab-agent-bridge

Lớp mỏng quanh [AWS CLI Agent Orchestrator](https://github.com/awslabs/cli-agent-orchestrator) để ChatGPT.com
giao việc cho Claude Code (làm) và Codex (soát độc lập) trên máy homelab, trong một hộp cách ly.

Trạng thái 08/12/2026: Phase 0 đạt sáu trên bảy cổng (cổng ChatGPT chờ gói Business và tunnel), Phase 1 đã chạy
bốn run trên repo thử. Gateway cho ChatGPT chưa viết.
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
uv run pytest -q                   # 13 kiểm thử; 5 cái đo ranh giới trên hộp thật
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
| `Invalid host header` từ CAO | Gọi API với Host khác loopback; dùng `agent_bridge.cao` |
| Agent treo, trạng thái `waiting_user_answer` | Claude hỏi quyền cho một công cụ chưa cho phép; xem màn hình qua `GET /terminals/{id}/output?mode=full` |
| Gọi mạng hỏng trong hộp | Xem `~/.local/share/chalicelab-agent-bridge/run/egress.log`: dòng `deny` cho biết đích bị chặn |
| `403 approval_required` sau khi đã duyệt | Input, repo hoặc **bất kỳ profile nào** đã đổi: `plan_id` mới, duyệt lại |
