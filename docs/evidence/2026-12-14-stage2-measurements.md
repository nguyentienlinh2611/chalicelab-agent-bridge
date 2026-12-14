# Đo chặng 2 (14/12/2026): người làm chạy trên máy, mức `branch`

Tệp này ghi những gì đo trước khi viết cổng chạy lệnh của chặng 2. Repo công khai: chỉ có số đếm, có/không, số giây,
mã thoát, số phiên bản và đường dẫn bên trong repo hay mã nguồn CAO. Màn hình, argv và câu trả lời thô của bản thử
nằm ngoài repo, không commit.

Viết tắt: `C` = thư mục gói `cli_agent_orchestrator` của CAO 2.6.0 (bản cài cho hộp, commit `8f2c9f8` trong
`deploy/setup.sh`). Mọi `C/…:dòng` dưới đây đọc ngày 14/12/2026.

## Bước 1: đo không cần Linh (chỉ đọc, không mở Claude)

### M6: bản Claude Code bên ngoài và trong hộp

| Hỏi | Kết quả |
|---|---|
| `readlink -f ~/.local/bin/claude` | `~/.local/share/claude/versions/2.1.332` |
| `claude --version` | `2.1.332 (Claude Code)`, mã thoát 0 |
| `ls ~/.local/share/claude/versions` | 3 bản: `2.1.280`, `2.1.292`, `2.1.332` (bản mới nhất cài ngày 30/11/2026) |
| Hộp gắn gì | `deploy/box.py:22` `CLAUDE = Path("~/.local/bin/claude").expanduser().resolve()`, gắn chỉ đọc vào `/opt/claude/claude` (`deploy/box.py:142`). Đường dẫn phân giải lúc `box.py` chạy |
| Hộp đang chạy lên lúc nào | 13/12/2026 23:19, sau khi `2.1.332` được cài |

Kết luận: bên ngoài và hộp đang chạy cùng một tệp đã phân giải (`versions/2.1.332`). Hộp không có bản ghim riêng.
Theo bảng ở Step 3: cổng chạy đúng tệp mà `~/.local/bin/claude` phân giải tới, đặt `DISABLE_AUTOUPDATER=1`, ghi bản
vào sổ của cổng. Sau mỗi lần Claude Code tự cập nhật trên máy, hộp (chưa khởi động lại) và bên ngoài sẽ lệch bản cho
tới khi hộp lên lại; chạy lại bản thử chặng 1 sau mỗi lần như vậy (rủi ro 9).

### M9: mọi tham số `_build_claude_command` có thể sinh (đọc mã)

Hàm `C/providers/claude_code.py:680-883`. Dòng lệnh gõ vào pane là `unset $(… CLAUDE* …) 2>/dev/null; claude …`
(`:876-883`), dựng bằng `shlex.join` (`:868`).

| Tham số | Khi nào | Dòng | Là đường dẫn? |
|---|---|---|---|
| `--permission-mode <m>` | profile có `permissionMode` | `:716-717` | không |
| (không cờ) / `--dangerously-skip-permissions` | profile thiếu `permissionMode`: `["*"]` + root thì không cờ, còn lại thì cờ bỏ hỏi quyền | `:718-722` | không; cổng phải cấm |
| `--resume <sid>` | chỉ khi khôi phục phiên | `:727-728` | không |
| `--session-id <uuid4>` | mọi lần khởi động mới (`C/services/terminal_service.py:3225-3229`) | `:729-733` | không |
| `--agent <tên>` | profile có `native_agent` (`:750`), hoặc **không tìm thấy profile** (`:755`) | `:735-761` | không, nhưng nạp `~/.claude/agents/<tên>` trên máy; cổng phải cấm |
| `--model`, `--effort` | nhánh không tìm thấy profile | `:756-759` | không |
| `--model <m>` | `model` của bước hoặc của profile | `:767-769` | không |
| `--effort <e>` | effort của lần chạy, hoặc `claudeConfig.effort` | `:779-786` | không |
| `--fallback-model <m>` | `claudeConfig.fallback_model` | `:787-790` | không |
| `--append-system-prompt-file <P>` | lời nhắc hệ thống khác rỗng (thân profile + catalog skill của CAO) | `:794-806` | **có**: `CAO_HOME_DIR/tmp/<terminal_id>.prompt`, quyền 600 |
| `--mcp-config <M>` `--strict-mcp-config` | profile có `mcpServers`, kể cả do plugin của CAO gộp vào lúc đọc profile (`:674`, `C/agent_plugins/mcp_delivery.py:530`) | `:808-846` | **có**: `CAO_HOME_DIR/tmp/<terminal_id>.mcp.json`; cổng phải cấm |
| `--disallowedTools <t>` (lặp) | `allowedTools` hẹp, hoặc terminal là helper tạm (`ephemeral`) | `:848-864`; `C/utils/tool_mapping.py:808-824`, `:213-222` | không |

Với profile `host` dự kiến (`permissionMode: auto`, `allowedTools: ["*"]`, `skills: []`, không `mcpServers`, không
`native_agent`, profile đã cài, không phải helper tạm) argv là:

```
claude --permission-mode auto --session-id <uuid> [--model M] [--effort E] [--fallback-model F] --append-system-prompt-file <P>
```

- Đúng như kỳ vọng: chỉ `--append-system-prompt-file` là đường dẫn.
- `["*"]` không sinh `--disallowedTools` (`tool_mapping.py:820`). Danh sách cấm của helper tạm (`Agent`, `Task`,
  `Monitor`, `Skill`, …) chỉ áp khi `ephemeral` (`tool_mapping.py:822-823`); bước của kịch bản là terminal đã cài,
  `ephemeral` là `False` (`terminal_service.py:3677-3680`).
- Hai điều kiện làm argv khác đi mà cấu hình hôm nay không có, cổng vẫn phải chặn: một plugin của CAO có máy chủ MCP
  (sinh `--mcp-config`), và profile chưa cài hay cài hỏng (sinh `--agent host`).
- `--fallback-model` chỉ có khi profile đặt `claudeConfig.fallback_model`. Profile `host` không đặt.
- Phép đo thật là M4 ở Bước 2: probe client ghi argv nó nhận.

### M13: che `logs` của CAO khỏi shim `codex` (đọc mã, dự đoán)

Cần che `/home/agent/.aws/cli-agent-orchestrator/logs` khỏi tiến trình chạy dưới luật của shim `codex`
(`deploy/box/shims/codex`: `landlock.py --ro / --rw /dev --rw /tmp --rw /home/agent/.codex …`).

1. **Landlock `--ro /` trừ một cây con: không được.** Luật Landlock chỉ cộng quyền: một luật gắn vào `/` cho quyền
   trên cả cây bên dưới, và không có luật "cấm" để trừ một nhánh (`deploy/box/landlock.py:31-60` chỉ có
   `add_rule` cho phép). Cách thay gần nhất: bỏ `--ro /`, cho đọc từng anh em dọc đường đi tới `logs` và chỉ
   `READ_DIR` trên chính các thư mục trên đường đi. Cái giá: tên tệp trong `logs` vẫn liệt kê được (vì `READ_DIR`
   áp cho cả cây con), tệp và thư mục tạo sau lúc dựng luật thì không đọc được, và sandbox riêng của Codex phải
   vẫn chạy được khi `/` không còn quyền đọc tệp ở mọi nơi (`docs/cao-integration.md` §4 ghi Codex cần đọc `/`,
   thiếu là "Failed to execvp /bin/sh"). Chưa đo.
2. **`bwrap --tmpfs` lồng trong hộp: không được.** Đã đo ngày 09/12: bwrap lồng trong hộp hỏng với "bwrap: No
   permissions to create a new namespace" (`docs/cao-integration.md` §4). Thêm nữa, tiến trình đã ở dưới Landlock
   không được đổi cây gắn kết (mount), nên `bwrap` phải chạy trước `landlock.py` trong shim, không phải sau.
   Máy có `kernel.apparmor_restrict_unprivileged_userns = 1` và hồ sơ AppArmor `bwrap-userns-restrict`.

Dự đoán: cả hai cách đều không cho kết quả sạch; rủi ro 4 giữ nguyên. Bước 4 (★, cần tắt hộp) là phép đo thật.

## Bước 2: bản thử (★, chờ Linh đồng ý; chưa chạy)

Mã bản thử: `docs/evidence/2026-12-14-stage2-probe/` (xem `README.md` trong đó). `run_probe.py --plan` in đủ
từng việc, thư mục, lệnh, tệp unit và bước dọn; `run_probe.py --self-test` thử cổng và client với một `claude`
giả, không đụng tới systemd, CAO, Claude thật hay repo nào.

Khối số đo do `run_probe.py` in ra sẽ được dán vào các mục dưới đây sau khi soát riêng tư.

### M8: fetch, worktree, xuất commit, diff

_(chưa đo)_

### M7: môi trường của cổng và của gateway

_(chưa đo)_

### M5: khởi động, câu trả lời sạch, Remote Control, phần ngoài hạn bước

_(chưa đo)_

### M1: AGENTS.md và ghi nhớ trong thư mục run

_(chưa đo)_

### M2, M4, M9: chuyển terminal, argv thật

_(chưa đo)_

### M3: chế độ `auto` lúc khởi động và khi chặn

_(chưa đo)_

### M11: dọn tiến trình sau `DELETE`

_(chưa đo)_

### Dọn và dấu vết để lại

_(chưa đo)_

## Bước 4: M13 trong hộp (★, chờ Linh đồng ý tắt hộp; chưa chạy)

_(chưa đo)_

## Bước 5: câu trả lời của Linh

_(chưa có)_
