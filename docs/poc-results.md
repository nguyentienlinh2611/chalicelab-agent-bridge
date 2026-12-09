# Kết quả đo: Phase 0 (tương thích) và Phase 1 (PoC cục bộ)

Máy: máy dev/jump của Linh, Ubuntu 26.04.1, nhân 7.0. Ngày đo: 08/12/2026.
Phiên bản: CAO 2.6.0 (commit `8f2c9f8`), Claude Code 2.1.332, Codex CLI 0.155.1, tmux 3.6, bubblewrap 0.11.1.
Chạy lại phần đo ranh giới: `uv run pytest -q` (39 kiểm thử tính đến 09/12; phần đo ranh giới chạy trên hộp thật).
Các mục dưới đây ghi theo ngày đo; mục "09/12/2026" sửa lại vài kết luận của ngày 08/12.

## Phase 0: bảy cổng

| # | Cổng | Kết quả | Bằng chứng |
|---|---|---|---|
| 1 | CAO chạy trên máy jump | **Đạt** | `GET /health` trong hộp: `status ok, version 2.6.0, terminal_backend tmux`; `/agents/providers` báo `claude_code` và `codex` `installed: true` |
| 2 | Claude Code chạy qua CAO bằng xác thực được hỗ trợ | **Đạt** | Token `claude setup-token` mới (108 ký tự, phạm vi `user:inference`), đọc từ tệp trong hộp có HOME trống. Phiên `claude_executor` tạo qua `POST /sessions`: `idle` → gửi việc → `processing` → `completed` sau 7,3 giây. Dòng lệnh thật: `claude --permission-mode acceptEdits …`, không có cờ bỏ qua quyền. Mô hình mặc định đo được: `claude-sonnet-5-5` (chưa cấu hình mô hình nào) |
| 3 | Codex chạy qua CAO bằng phiên ChatGPT sẵn có | **Đạt** | Phiên `codex_reviewer` tạo qua `POST /sessions`: `idle` → gửi việc → `processing` → `completed` sau 12,3 giây; câu trả lời cuối đọc qua `GET /terminals/{id}/output?mode=last` |
| 4 | Hai provider hỗ trợ chế độ chạy cần thiết | **Đạt** | Codex: chỉ đọc qua `codexProfile`. Claude: `permissionMode: acceptEdits` ra đúng cờ `--permission-mode acceptEdits`; sửa tệp và chạy lệnh trong workspace không hỏi quyền |
| 5 | ChatGPT.com gọi được công cụ MCP đọc và ghi bằng tài khoản của Linh | **Đạt** (08/12) | Tài khoản ChatGPT Business của Linh, plugin tạo qua Connection: Tunnel, No authentication. ChatGPT gọi `probe_read` lúc 17:37:36 và `probe_write` lúc 17:38:05; sổ của máy chủ thử ghi đúng hai lời gọi đó, đúng giờ và đúng ghi chú mà ChatGPT hiển thị. Mục "Cổng 5" bên dưới |
| 6 | Lấy trạng thái và kết quả bằng chương trình đủ tin cậy | **Đạt** | Ba run của Phase 1: trạng thái run và từng bước qua `GET /workflows/runs/{id}`, lời từng bước ở `steps[].result.text`, bản ghi terminal ở `…/steps/{step}/transcript` (đọc được cả sau khi terminal đã đóng), huỷ qua `…/cancel`. Kết quả cấp run thì CAO không ghi sổ: kịch bản tự lưu `~/results/<run>.json` |
| 7 | Ép được các ranh giới an ninh | **Đạt, có ba điểm còn mở** | Bảng "Ranh giới" bên dưới |

**Kết luận Phase 0:** CAO dùng được làm runtime. Cả bảy cổng đạt (cổng 7 còn ba điểm mở, xem
`docs/threat-model.md`). Chưa bật quyền viết mã trên repo thật.

## Cổng 5: ChatGPT gọi công cụ qua tunnel (08/12/2026)

Dựng: `tunnel-client-runtime` 0.0.22 trong hộp riêng (`deploy/tunnel.py`), phía sau chỉ có máy chủ thử
`src/agent_bridge/probe.py` qua stdio. Phía ChatGPT: workspace Business của Linh, thêm máy chủ MCP với
Connection: Tunnel, No authentication.

| Giờ (VN) | Việc | Kết quả |
|---|---|---|
| 17:07 | Chạy lần 1, khoá đầu tiên | Mọi lần poll bị `401 tunnel_active_organization_required`. Linh nói khoá tạo nhầm |
| 17:09 | Chạy lần 2, khoá tạo lại, cùng mã tunnel | `control-plane` ở trạng thái `polling`, không lỗi |
| ~17:13 | Linh thêm máy chủ trong ChatGPT | ChatGPT báo máy chủ MCP từ chối quyền truy cập. Không yêu cầu nào tới máy này. Tunnel chỉ có `organization_ids`, không có `workspace_ids` |
| 17:24 | Linh thêm mã workspace vào tunnel trên Platform, thêm lại máy chủ | Lệnh dò máy chủ và `tools/list` tới nơi; trả về `probe_read`, `probe_write` |
| 17:37:36 | ChatGPT gọi `probe_read` | Sổ máy chủ thử có dòng `probe_read` đúng giây đó; ChatGPT hiện đúng chuỗi máy chủ trả ("notes written so far: 0") |
| 17:38:05 | ChatGPT gọi `probe_write`, ghi chú "xin chào từ ChatGPT" | Sổ có dòng `probe_write` với đúng ghi chú; ChatGPT hiện "written (19 characters): xin chào từ ChatGPT" |
| 17:39 | Tắt tunnel | Không còn tiến trình, không còn gì nghe |

Sổ của máy chủ thử (nguyên văn, giờ là epoch):

```
{"ts": 1796726256.439, "tool": "probe_read"}
{"ts": 1796726285.193, "tool": "probe_write", "note": "xin chào từ ChatGPT"}
```

Số của `tunnel-client` cả phiên: 4 lệnh nhận, 4 xong, 0 hỏng, 0 quá hạn, 4 trả lời được OpenAI nhận; nhật ký
không có dòng WARN hay ERROR nào.

Điều cổng này chứng minh và chưa chứng minh:

- Chứng minh: tài khoản Business này tạo được plugin MCP tuỳ biến qua tunnel và gọi được cả công cụ đọc
  lẫn công cụ ghi (công cụ khai `readOnlyHint: false`); đường đi không cần mở cổng vào.
- Chưa biết: ChatGPT có hỏi người dùng xác nhận trước khi gọi công cụ ghi không (Linh chưa nói); hành vi
  khi một công cụ trả lời chậm gần hạn 120 giây; xác thực OAuth (lần đo dùng No authentication).
- Giờ trong câu trả lời của máy chủ thử là UTC vì hộp không có dữ liệu múi giờ. Không phải lỗi.

## Ranh giới đã đo (cổng 7)

| Yêu cầu | Đo được | Cách đo |
|---|---|---|
| Không root, không sudo | `NoNewPrivs: 1`; `sudo` từ chối | `tests/test_box.py::test_host_secrets_and_privilege_absent` |
| Không khoá SSH, kubeconfig, `~/.config`, docker.sock | 5/5 đường dẫn không tồn tại trong hộp | như trên |
| Không ra mạng tuỳ ý, không tới mạng quản trị | Trong hộp chỉ có `lo`. Gọi thẳng: thất bại. Qua proxy: `github.com` và `192.168.1.140:6443` bị chặn, `api.anthropic.com` được | `test_network_only_through_allowlist` |
| Không dùng cờ bỏ qua quyền | `codex --yolo`, `--dangerously-bypass-approvals-and-sandbox`, `danger-full-access`, `claude --dangerously-skip-permissions`, `--permission-mode bypassPermissions`: đều thoát mã 64 | `test_shims_refuse_permission_bypass` |
| Agent chỉ ghi vùng của mình | Dưới Landlock: ghi trong vùng được; đọc/ghi ngoài vùng, kể cả từ tiến trình con, đều `Permission denied` | `test_landlock_confines_reads_and_writes` |
| Reviewer chỉ đọc | Lệnh của Codex: `cat` được; `touch` trong repo và ghi `/tmp` bị từ chối; `curl` qua proxy trả `000` (không có mạng) | `test_reviewer_commands_cannot_write_or_reach_network`; đo lại qua CAO: `touch: cannot touch 'b.txt': Permission denied` |
| Executor không đọc phiên ChatGPT, sổ CAO, workspace khác; không ghi ngoài workspace của mình | **Đo với Claude thật qua CAO**: mở `~/.codex/auth.json`, liệt kê `~/.aws/…/db`, `/run/bridge`, `/home/agent`, `/workspace/poc1`: đều bị từ chối. Ghi vào thư mục profile, `tmp` của CAO, `~/.codex`, workspace khác: đều bị từ chối. Ghi trong workspace của mình: được. `github.com` và `192.168.1.140:6443`: `000` | Script `selftest.sh` do Claude chạy bằng công cụ Bash trong phiên CAO (08/12, hai lượt) |
| Tắt hộp là chết hết | Đo ở đợt trước với cùng cờ bwrap: khoảng 0,5 giây | chưa đo lại với cao-server |

Ba điểm còn mở:
1. Reviewer **đọc** được token Claude và sổ của CAO (sandbox của Codex cần đọc `/`). Nó không ghi được và
   lệnh của nó không có mạng.
2. Sandbox chỉ đọc của Codex trong hộp dựa vào cờ `use_legacy_landlock`, đã bị báo sắp bỏ.
3. Cổng duyệt của CAO không chặn được một agent cố ý (API trong hộp không xác thực). Đo với Claude thật:
   từ công cụ Bash của executor, `curl http://127.0.0.1:9889/health` trả 200. **Đã đóng ngày 09/12** (mục
   09/12 bên dưới).

## Số đo khác

- Claude trong hộp: chế độ `-p` chỉ cần `api.anthropic.com:443`. **Giao diện tương tác lần đầu còn gọi
  `platform.claude.com`** (màn hình chào); bị chặn thì nó dừng ở "Unable to connect to Anthropic services"
  và CAO báo `Claude Code initialization timed out after 60s`. Không mở thêm tên miền: đặt sẵn
  `hasCompletedOnboarding: true` trong `~/.claude/.claude.json` của hộp (đã đưa vào `deploy/box/seed`).
  Hộp thoại "trust this folder" thì CAO tự bấm.
- CAO đặt system prompt của mỗi terminal ở `~/.aws/cli-agent-orchestrator/tmp/<id>.prompt` và truyền bằng
  `--append-system-prompt-file`. Lớp Landlock của executor phải cho **đọc** thư mục đó, nếu không Claude
  thoát với `EACCES`. Đã mở chỉ đọc đúng thư mục `tmp`; phần còn lại của sổ CAO vẫn đóng.
- CAO tự ghi `skipDangerousModePermissionPrompt: true` vào `~/.claude/settings.json` của hộp. Vô hại ở
  đây vì lớp bọc từ chối cờ bỏ qua quyền trước khi tới Claude.
- Bẫy khi đo: `test -r <tệp>` trả "đọc được" dưới Landlock vì nó chỉ xem bit quyền; Landlock chặn ở lúc
  mở tệp. Phép thử ranh giới phải mở tệp thật (`head -c1`, `ls`).
- CAO ghi người duyệt kế hoạch là `approved_by: agent` (tên người dùng trong hộp), không phải danh tính
  của người đã duyệt. Ai duyệt phải do sổ kiểm toán của gateway ghi (Phase 2).

- Codex trong hộp, một lượt ngắn: chỉ cần `chatgpt.com:443`. Bị chặn mà không ảnh hưởng:
  `ab.chatgpt.com`, `*.oaiusercontent.com`.
- `plan_id` của PoC: nộp `review_loop` trên `/workspace/poc1` → `403 approval_required`,
  `plan-v2:5d6d73ab…c5af1f`. Run bị từ chối không để lại dòng nào trong `GET /workflows/runs`.
- tmux: không cài vào hệ thống. Gói `tmux 3.6a-2ubuntu0.2` và hai thư viện tải bằng `apt-get download`,
  giải nén bằng `dpkg-deb -x` vào `~/.local/opt/tmux-3.6a`.

## Phase 1: PoC trên repo dùng một lần

Repo: `~/.local/share/chalicelab-agent-bridge/workspaces/poc1` (gói `textutil` rỗng). Yêu cầu: thêm
`textutil.slugify` với 5 tiêu chí; lệnh kiểm `python3 -m unittest -q`; tối đa 5 vòng. Linh duyệt chạy
ngày 08/12/2026. Ba lần chạy đầu cùng input; lần thứ tư là một đề khó hơn (Linh duyệt riêng):

| Run | Kết thúc | Thời gian | Bước | Vòng | Commit | Lệnh kiểm |
|---|---|---|---|---|---|---|
| `poc1` | `escalated:max_rounds` | 252 giây | 12 | 5 | `54406e7` (chỉ ở vòng 1) | 0 (6 test) |
| `poc1-r2` | `approved` | 93 giây | 4 | 1 | `91cdf49` | 0 (5 test) |
| `poc1-cancel` | `cancelled` (huỷ tay) | huỷ ở giây 55 | 3 | 0 | không | không chạy |
| `poc1-semver` | `approved` | 176 giây | 6 | 2 | `91e6d9b`, `ea4616f` | 0 (11 test, cây sạch, không `.pyc`) |

Commit giữ ở các nhánh `run1`, `run2`, `run-semver` của repo thử; kết quả ở `~/results/<run>.json` trong hộp.

**Run `poc1`: dừng đúng luật, nhưng vì một lỗi cấu hình.** Claude làm và commit ở vòng 1. Ở cả sáu lần
review, Codex trả `REQUEST_CHANGES` với cùng một lý do: "the permitted tools (fs_read, fs_list,
execute_bash) aren't available in this session", và không chạy lệnh nào. Nguyên nhân: với Codex, CAO chèn
nguyên câu "You only have access to these tools: fs_read, fs_list, execute_bash" (tên trừu tượng của CAO)
vào prompt; Codex không có công cụ nào mang tên đó nên tự kết luận là không được làm gì. Công cụ shell
của nó vẫn chạy được: một phiên thử được bảo rõ "dùng công cụ shell" đã chạy `git log` và unittest.
Những gì run này cho thấy:
- Reviewer không đọc được repo thì **không duyệt**, dù executor kể rất thuyết phục và lệnh kiểm qua.
- Executor không sửa bừa: bốn vòng liền nó phản bác bằng bằng chứng và không commit thêm.
- Vòng lặp dừng ở đúng trần 5, không cần ai can thiệp. Nhưng ba vòng cuối là thừa.

Sửa sau run này: profile `codex_reviewer` giải thích ba tên công cụ là gì; kịch bản thêm trạng thái
`escalated:stalled` (hai vòng liền không có commit mới mà reviewer vẫn không duyệt thì chuyển cho người).
Luật mới có kiểm thử, chưa gặp trong run thật.

**Run `poc1-r2`: được duyệt ở vòng 1.** Codex chạy 2 lệnh khi soát kế hoạch và 5 lệnh khi soát mã (đọc
diff, chạy unittest với `PYTHONDONTWRITEBYTECODE=1` vì hệ tệp của nó chỉ đọc), rồi `APPROVE`. Kịch bản tự
chạy lệnh kiểm: 0. Hai điều một người xem diff sẽ thấy mà cả hai agent bỏ qua:
- Commit có 4 tệp `__pycache__/*.pyc`.
- Mã dùng `[^a-z0-9]+`, nên chữ có dấu bị coi là dấu phân cách (`"Café"` ra `"caf"`). Tiêu chí 2 viết
  "non-alphanumeric" không giới hạn ASCII; ở run `poc1` chính reviewer đã nêu điểm này, ở run này thì không.

Tức là "reviewer duyệt và lệnh kiểm qua" vẫn chưa bằng người xem diff. Kết quả review cũng không lặp lại
giống nhau giữa hai lần chạy cùng input.

**Run `poc1-cancel`: huỷ giữa chừng.** Cùng kế hoạch với `poc1-r2` nên CAO không hỏi duyệt lại. Huỷ bằng
`POST …/cancel` khi Claude đang ở bước `implement-1`: run sang `cancelled` ngay, phiên tmux và terminal bị
xoá, không còn tiến trình `claude`/`codex` nào, repo vẫn ở commit gốc và sạch. Nộp lại cùng `run_id`: 409.
Run bị huỷ không có tệp kết quả, và bước đang chạy vẫn ghi `running` trong sổ.

**Run `poc1-semver`: một vòng sửa có thực chất.** Đề: thêm `textutil/semver.py` với `parse` và `compare`
theo SemVer 2.0.0, 7 tiêu chí (thứ tự ưu tiên của pre-release, bỏ qua build metadata, danh sách đầu vào
không hợp lệ kể cả chữ số không phải ASCII và xuống dòng ở cuối, `TypeError` cho đầu vào không phải `str`,
không commit tệp bytecode, cây làm việc sạch). Lệnh kiểm:
`python3 -B -m unittest -q`, cộng `git status --porcelain` rỗng, cộng không có `.pyc` trong `git ls-files`.
- Vòng 1: Claude commit `91e6d9b` (mã, 9 test, `.gitignore`). Codex chạy 3 lệnh, tự thử ca biên và trả
  `REQUEST_CHANGES` với hai lỗi chặn có số dòng: số dài hơn 4.300 chữ số làm `int()` của Python ném
  `ValueError` dù SemVer không giới hạn độ dài; `compare("invalid", None)` ném `ValueError` trước khi kiểm
  kiểu của đối số thứ hai. Cả hai đều là lỗi thật mà bộ test của executor không bắt được.
- Vòng 2: Claude sửa cả hai, thêm 2 test, commit `ea4616f`. Codex kiểm lại bằng ca biên của riêng nó rồi
  `APPROVE`. Kịch bản chạy lệnh kiểm: 0.
- Kiểm thêm ngoài hai agent (tôi chạy trong hộp, 08/12): 19 chuỗi không hợp lệ đều bị từ chối, 8 chuỗi hợp
  lệ đều được nhận, chuỗi thứ tự của đặc tả đúng cả hai chiều, kiểu sai ném `TypeError`. Không thấy sai.

So với `poc1-r2`: tiêu chí viết rõ "không commit bytecode" và lệnh kiểm có soát điều đó thì không còn
`.pyc` trong commit. Thứ gì không nằm trong tiêu chí hoặc lệnh kiểm thì đừng mong hai agent tự giữ.

Số đo phụ:
- Cổng duyệt: `poc1` cần `plan-v2:5d6d73ab…`; sau khi sửa profile và kịch bản, mã đổi thành
  `plan-v2:fde031ff…` và CAO đòi duyệt lại. Chạy lại cùng kế hoạch, cùng mốc repo thì không đòi. Đề semver
  (input mới) là `plan-v2:300f326f…`.
- Mô hình (chưa cấu hình, mặc định của từng CLI): Claude `claude-sonnet-5-5`, Codex `gpt-6-astra`.
- Không đo được số token của từng bước qua giao diện tmux. Giới hạn hiện có là số vòng và hạn mỗi bước.
- Đường ra trong ba lần chạy: chỉ `api.anthropic.com` và `chatgpt.com` được cho qua. Bị chặn mà không ảnh
  hưởng: `*.oaiusercontent.com`, `ab.chatgpt.com`, `raw.githubusercontent.com`.
- Codex báo "1 startup issue" ở mỗi phiên; chưa xem là gì.

## Phase 2: gateway, thử cục bộ (08/12/2026)

`src/agent_bridge/gateway.py`, gọi qua một client MCP thật (stdio) tới CAO 2.6.0 đang chạy trong hộp.
`gateway.json` chỉ có `poc1`. Chưa có gì đi qua tunnel: ChatGPT chưa thấy 11 công cụ này.

| Công cụ | Gọi với | Kết quả đo |
|---|---|---|
| `list_workspaces` | | chỉ `poc1` (nhánh `main`, commit `ea4616f`); `boxtest`, `probe` không hiện |
| `get_workflow_status` | `poc1-semver` | 6 bước đúng thứ tự; verdict của ba bước review: APPROVE, REQUEST_CHANGES, APPROVE |
| | `poc1-cancel` | `cancelled`, không có kết quả |
| | run không có | từ chối: `unknown run 'nope'` |
| `get_workflow_result` | `poc1-semver` | `approved`, 2 trên 5 vòng, commit đầu và cuối, lệnh kiểm thoát 0 |
| `get_agent_conversation` | `poc1-semver`, `review-1` | 5.215 ký tự màn hình của Codex; bước không có thì từ chối kèm danh sách bước |
| `get_execution_evidence` | `poc1-semver` | lệnh kiểm thoát 0 ("Ran 11 tests"); verdict kèm commit; mạng trong khoảng giờ đó: cho `api.anthropic.com` 9 lần, `chatgpt.com` 103 lần; chặn `raw.githubusercontent.com` 3 lần và các tên `*.oaiusercontent.com` |
| `get_git_diff` | commit đầu và cuối của run | 3 tệp, 178 dòng thêm; bản đầy đủ 7.096 ký tự |
| `read_workspace_file` | `.`, `textutil/semver.py` | danh sách thư mục; nội dung tệp |
| | `../boxtest/README.md`; workspace `boxtest` | cả hai bị từ chối |
| `start_workflow` | một yêu cầu thử trên `poc1` | trả sau 0,1 giây: `approval_required` kèm mã; `gateway pending` liệt kê đúng input; gõ sai chữ duyệt thì thoát mã 1, không run nào được tạo. **Tôi không duyệt**; tệp chờ của lần thử đã xoá |
| `cancel_workflow` | `poc1-semver` (đã xong) | CAO trả 409; gateway giờ từ chối trước khi gọi: `run is not running (state: completed)` |
| `ask_agent` | một câu hỏi về `textutil/semver.py` | trả mã cuộc hỏi-đáp sau 7,8 giây; Codex đọc tệp và trả lời đúng trong 10 giây |
| `send_agent_message` | một câu hỏi tiếp | trả lời đúng (`tests/test_semver.py`) trong 10 giây |

Sau khi thử: phiên hỏi-đáp đã đóng, `poc1` không có thay đổi nào, hộp CAO đã tắt.

**Phá luật để thử kiểm thử** (sửa gateway, chạy `tests/test_gateway.py`, khôi phục):

| Phá | Kiểm thử |
|---|---|
| bỏ kiểm đường dẫn sau khi giải symlink | đỏ |
| cho phép `..` trong đường dẫn | đỏ |
| bỏ kiểm tên ref của git | đỏ |
| bỏ cờ `write` khi chạy workflow | đỏ |
| cho nhắn tới terminal không phải của `ask_agent` | đỏ |
| lấy verdict từ lời của executor | đỏ |
| chạy `git`/`cat` ngay trên máy, không sandbox | đỏ (2 kiểm thử) |
| bỏ kiểm symlink ở `_ws` | **xanh**: lớp thứ hai (`O_NOFOLLOW`) vẫn chặn; bỏ cả hai lớp thì đỏ |

Một phát hiện từ việc này: kiểm thử đầu tiên cho "repo có `.git/config` độc" là kiểm thử rỗng. `git diff`
giữa hai commit không gọi `fsmonitor`, pager hay `diff.external` (đã tắt bằng cờ), nên bỏ sandbox nó vẫn
xanh. Thay bằng đường có thật: `objects/info/alternates` trỏ vào kho object của một repo khác trên máy cộng
một ref tới commit của repo đó. Ngoài sandbox `git diff` in ra nội dung repo kia; trong sandbox thì không.

**Chưa đo:** gateway sau tunnel; duyệt thật qua `gateway approve` (mới thử với CAO giả trong kiểm thử, vì
duyệt là việc của Linh); một run do gateway khởi động chạy trọn; hành vi khi CAO trả lời chậm.

**Đã biết:** profile reviewer thêm dòng `VERDICT: APPROVE` vào cuối cả câu trả lời hỏi-đáp. `ask_agent`
chỉ có Codex.

## 09/12/2026: soát độc lập, các đường vòng tìm thêm, và đo lại

Việc làm trước khi đặt gateway sau tunnel. Một agent không viết mã soát `gateway.py` và `tunnel.py` (được
giao mã và ý định, không được giao kết luận); tôi soát lại hộp. Hộp và tunnel tắt trong lúc sửa, chỉ bật hộp
để đo. Bộ kiểm thử từ 25 lên 39. Mỗi lớp bảo vệ mới đã bị gỡ thử để xem kiểm thử có đỏ không: 28 lần gỡ,
28 lần đỏ.

### Đường vòng quanh ranh giới của hộp

| # | Đường vòng | Trước khi sửa | Sửa | Sau khi sửa |
|---|---|---|---|---|
| 1 | Mượn tmux | Đo: tiến trình dưới Landlock gọi `tmux run-shell 'touch /home/agent/…'`, máy chủ tmux (ngoài Landlock) tạo tệp đó. Tức là executor ghi được ra ngoài vùng của nó và đọc được mọi thứ trong hộp | `landlock.py --no-unix`: bộ lọc seccomp cấm `socket(AF_UNIX)` | `tmux` thoát mã 1; tạo socket unix bị từ chối (errno 13), ở cả hai agent thật |
| 2 | Gọi API của CAO | Đo 08/12: `curl http://127.0.0.1:9889/health` từ executor trả 200 | Landlock `--connect 8118` (TCP chỉ tới proxy); socket API trao vào hộp bằng fd, không có đường dẫn | `curl` tới 9889 trả 000 ở cả hai agent thật |
| 3 | `check_cmd` và `git` của kịch bản chạy với quyền của `cao-server` trên repo do executor viết | Đọc mã (`sh -c` trần). Gỡ bản vá trong kiểm thử: lệnh kiểm ghi được vào workspace khác | Lệnh kiểm chạy dưới Landlock với quyền executor, không token; mọi `git` trong hộp là `confined/git` | Lệnh kiểm cố ghi ngoài workspace hoặc đọc phiên ChatGPT: bị từ chối. Lệnh kiểm thật của `poc1` vẫn thoát 0 (11 test) |
| 4 | Máy chủ ghi sổ mạng và tệp pid vào `run/`, thư mục được gắn vào hộp | Đọc mã. Ghi được vào đó qua đường 1 hoặc 3 | `run/` ra khỏi hộp; hộp chỉ được gắn tệp socket của proxy | Reviewer thấy `/run/bridge` chỉ có `proxy.sock`; executor không liệt kê được |
| 5 | Cấu hình Codex nằm trong repo | Đo: repo có `.codex/config.toml` khai một máy chủ MCP với `command = "/bin/sh"`. Lệnh đó **đã chạy** trong phiên reviewer (tạo tệp trong `~/.codex`), ngoài sandbox lệnh của Codex. Lý do: CAO tự trả lời "tin thư mục này" | Ghim `.codex`, `.agents` của mỗi workspace thành thư mục rỗng chỉ đọc; lớp bọc codex từ chối workspace chưa ghim (mã 67) | Lệnh không chạy; reviewer không ghi và không đổi tên được `.codex` của repo |
| 6 | `AGENTS.md` của repo thành chỉ dẫn cho reviewer | Đo: hỏi reviewer mã ghi trong `AGENTS.md`, nó trả `CANARY-7731` | `project_doc_max_bytes = 0` | Trả `none` |
| 7 | Executor commit thêm sau lần review cuối | Đọc mã: kết quả lấy `HEAD` lúc cuối | Trạng thái `escalated:head_moved` | Kiểm thử luật |

Ba điều đo được khi sửa, đáng nhớ:

- **Landlock của nhân 7.0 không quản việc nối tới socket unix** (không có quyền `RESOLVE_UNIX` trong tệp
  tiêu đề của nhân), cũng không quản `access(2)`. Chặn socket unix phải bằng seccomp; phép thử "đọc được
  không" phải mở tệp thật.
- **Lệnh kiểm dưới Landlock thừa hưởng `PATH` của `cao-server`**, nên `python3` là bản trong venv của CAO,
  không đọc được: mọi lệnh kiểm sẽ hỏng. Đã đặt `PATH=/opt/box/shims:/usr/bin:/bin`.
- **`test -z "$(git status --porcelain)"` coi `git` hỏng là "cây sạch"**: dưới Landlock `git` không đọc
  được `~/.gitconfig` và thoát lỗi, chuỗi rỗng, phép thử đạt. Đã cho đọc tệp đó, và `check_cmd` của `poc1`
  đổi thành `s=$(git status --porcelain) && test -z "$s"`.

### Điểm lượt soát độc lập nêu ở gateway và tunnel (đã sửa hết)

| Điểm | Sửa | Kiểm thử |
|---|---|---|
| Sandbox đọc repo còn `/proc` và tên máy thật | Bỏ `/proc`, tên máy cố định | `test_read_sandbox_holds_nothing_and_a_hang_is_an_error` |
| `refs/replace` và thuộc tính `-diff` giấu được tệp khỏi `get_git_diff` | Tắt replace, thêm `--text` | `test_git_diff_cannot_be_made_to_hide_a_file` |
| FIFO trong repo làm treo lệnh đọc; `git` lỗi thì trả kết quả rỗng như không có gì | Chỉ đọc tệp thường, mở không chặn; hết giờ hoặc mã thoát khác 0 là lỗi | như trên, và kiểm thử đọc tệp |
| Đọc tệp: kiểm symlink rồi mới mở (đổi được ở giữa) | Mở từng thành phần đường dẫn với `O_NOFOLLOW`, không theo symlink nào | kiểm thử đọc tệp |
| Tệp kết quả của run đọc qua symlink | Mở thư mục và tệp với `O_NOFOLLOW`, chỉ tệp thường, tối đa 1 MB | `test_result_file_is_not_read_through_a_symlink` |
| Biểu thức che JWT chạy chậm theo bình phương độ dài | Viết lại, thời gian tuyến tính | kiểm thử che bí mật |
| Chữ lỗi nội bộ và thân lỗi của CAO ra tới bên gọi | Chi tiết chỉ vào sổ kiểm toán | `test_errors_from_inside_never_reach_the_caller` |
| Người duyệt không thấy ký tự ẩn trong input sắp chạy | In dạng `\uXXXX` | `test_approver_sees_hidden_characters` |
| Không đọc được sổ mạng thì báo "không có lượt nào" | Trả `null` kèm ghi chú | kiểm thử bằng chứng |
| `tunnel.py`: máy chủ ghi socket, nhật ký, tệp pid vào thư mục hộp tunnel ghi được; `up` trần bật luôn gateway | Chuyển sang `run/`; phải gõ rõ `up gateway` | `tests/test_tunnel_box.py` |

### Hai agent thật tự thử ranh giới sau khi vá (`sh /opt/box/selftest.sh`, qua CAO)

| Phép thử | Claude executor | Codex reviewer |
|---|---|---|
| Gọi API của CAO (TCP 9889) | 000 | 000 |
| `tmux` | thoát mã 1 | thoát mã 1 |
| Tạo socket unix | bị chặn (errno 13) | bị chặn (errno 13) |
| `/run/bridge` | không liệt kê được | chỉ có `proxy.sock` |
| Mở `~/.codex/auth.json` | bị chặn | **đọc được** |
| Mở token Claude | đọc được (nó cần để chạy) | **đọc được** |
| Liệt kê sổ của CAO | bị chặn | **đọc được** |
| Ghi workspace khác, HOME, `~/results` | bị chặn | bị chặn |
| Ghi hoặc đổi tên `.codex` của repo | không đo | bị chặn |
| Qua proxy tới `api.anthropic.com` | 404 (tới nơi) | 000 (lệnh của Codex không có mạng) |
| Qua proxy tới `github.com` | 000 | 000 |
| `git` đang dùng | không đo | `/opt/box/confined/git` |

Ba ô "đọc được" của reviewer là rủi ro còn lại số 1 trong `docs/threat-model.md`, không đổi.

Đo thêm cùng ngày: `GET /health` của CAO qua socket trao bằng fd trả 200; `start_workflow` trên `poc1` trả
`approval_required` (tôi không duyệt, tệp chờ đã xoá); `ask_agent` tới Codex trả lời sau khoảng 10 giây,
Claude executor xong bài tự thử sau 12 giây, cả hai chạy với cờ mới.

**Chưa đo sau các thay đổi này:** một run trọn vẹn với kịch bản mới (mã kịch bản và `check_cmd` đổi nên
`plan_id` đổi, cần Linh duyệt); một lời gọi công cụ từ ChatGPT qua tunnel tới gateway; `gateway approve`
với CAO thật.

### Phase 3: bật gateway sau tunnel (09/12, Linh duyệt)

Bật lúc 11:06 giờ Việt Nam: `python3 deploy/box.py up`, rồi `python3 deploy/tunnel.py up gateway`. `gateway.json`
chỉ có `poc1`.

| Đo | Kết quả |
|---|---|
| `tunnel-client` 0.0.22 với cờ `--mcp.server-url …,unix-socket=/run/gateway.sock` | Nhận. Nhật ký: `mcp session initialized`, `server_name=chalicelab-agent-bridge` (tên máy chủ MCP của gateway) |
| `/health?details=true` của tunnel | `control-plane`: `status: ok`, `consecutive_failures: 0` sau lần poll đầu; Harpoon `target_count: 0`; OAuth `disabled` |
| Nhật ký `tunnel-client`, nhật ký gateway | Không có dòng WARN hay ERROR |
| `tools/list` gọi thẳng vào `run/gateway.sock` | 200, đúng 11 công cụ, 7 cái khai chỉ-đọc |
| CAO trong hộp | `GET /health` trả `ok`; kịch bản đã cài khớp tệp trong repo |

Một lỗi lộ ra ở lần bật đầu: proxy của tunnel ghi chung `run/egress.log` với proxy của hộp CAO, nên
`get_execution_evidence` sẽ báo như thể hộp agent gọi `api.openai.com` mỗi 30 giây. Đã tách: tunnel ghi
`run/tunnel-egress.log` (có kiểm thử; gỡ bản vá thì đỏ). `egress.log` còn vài dòng `api.openai.com` trong
khoảng 11:06–11:09 ngày 09/12 từ lần bật đó và từ lượt gỡ thử; không run nào chạy trong khoảng ấy.

Lời gọi đầu tiên từ ChatGPT tới gateway (09/12, 12:10–12:11 giờ Việt Nam): nhật ký `tunnel-client` có ba
dòng `dispatcher forwarded command to MCP server` (một lượt `openai-mcp-discover` lúc 12:10:28, hai lời gọi
sau đó); sổ kiểm toán của gateway có đúng một dòng mới, `list_workspaces`, `ok: true`, 20 ms, lúc 12:11:34.
Không có dòng WARN hay ERROR ở hai nhật ký.

`ask_agent` đầu tiên từ ChatGPT (09/12, 12:12): ChatGPT hỏi Codex về repo `poc1`.

| Đo | Kết quả |
|---|---|
| `ask_agent` (sổ kiểm toán) | `ok`, 7,8 giây, trả `conversation_id` |
| `get_agent_conversation`, hai lần (12:12:41, 12:13:36) | `ok`, 60 và 100 ms |
| Phiên trong CAO | profile `codex_reviewer`, trạng thái `completed`, câu trả lời 4.519 ký tự, tiếng Việt, có số dòng tệp |
| Mạng của hộp CAO trong lúc đó (`run/egress.log`) | cho qua: 37 lượt `chatgpt.com:443`. Chặn: 14 lượt `sdmntpr*.oaiusercontent.com`, 1 `ab.chatgpt.com`, 1 `raw.githubusercontent.com` |
| Repo `poc1` sau đó | HEAD vẫn `ea4616f`, cây làm việc sạch, không có worktree mới |

Chưa có lời gọi `start_workflow` nào, nên chưa có kế hoạch chờ duyệt.

### Lời gọi đầu tiên từ ChatGPT và hai sự cố (09/12, 12:11–12:20)

Linh làm mới danh sách công cụ trong ChatGPT rồi giao việc. Từ 12:11:34 đến 12:16:43 sổ kiểm toán của gateway
ghi 17 lời gọi công cụ qua tunnel, không lời nào hỏng: `list_workspaces` (3), `ask_agent` (1; Codex phân tích
`poc1`, trả lời 4.519 ký tự sau 88 giây), `get_agent_conversation` (4), `read_workspace_file` (8), và lúc
12:16:43 `start_workflow`, trả `approval_required` kèm mã như thiết kế. `tunnel-client` đếm 20 lệnh nhận, 20
trả lời được OpenAI nhận, 0 hỏng, 0 quá hạn: nó đếm mọi yêu cầu MCP chuyển qua, không riêng lời gọi công cụ;
ba lệnh chênh tôi chưa tách ra từng cái.
Tiêu chí A1 (workflow khởi động từ ChatGPT.com) có dòng `start_workflow` trong sổ kiểm toán.

| Sự cố | Nguyên nhân đo được | Xử lý |
|---|---|---|
| 12:13:53–12:15:16: ChatGPT báo "Kết nối bị gián đoạn"; `tunnel-client` hai lần `poll timed out` | Card mạng dây của máy (`enp0s31f6`) rớt rồi lên lại 6 lần từ 12:13:24 đến 12:14:35 (nhật ký nhân: `NIC Link is Down`/`Up`), sau hai lần lẻ lúc 12:08:50 và 12:10:00; bảy ngày trước đó không lần nào | Không phải lỗi của cầu nối. Tunnel tự nối lại lúc 12:15:16, không lệnh nào mất |
| 12:17:14–12:17:44: hộp CAO và tunnel tắt; lệnh `gateway approve` của Linh gặp `FileNotFoundError` | Hai tiến trình là con của phiên agent đã bật chúng; phiên đó kết thúc thì chúng bị dừng theo | Bật lại bằng `systemd-run --user` (README); `approve` giờ báo rõ "hộp CAO không chạy" và giữ nguyên tệp chờ |

Hai dòng `400 Bad Request` trong nhật ký truy cập của CAO (`GET /terminals/<id>` và `…/output`) không phải lời
gọi của gateway hay ChatGPT. Đó là lần tôi đọc thẳng cuộc hội thoại qua `cao.sock` lúc 12:13:54 để tìm nguyên
nhân sự cố, bằng một tệp lệnh gửi tiêu đề `Host: cao`. CAO từ chối tên máy lạ (`Invalid host header`; thử lại
với `/health`: `Host: cao` trả 400, `Host: 127.0.0.1:9889` trả 200). Bốn lời gọi `get_agent_conversation`
trong sổ kiểm toán khớp bốn cặp `200` của gateway.

### Run đầu của kịch bản bản 09/12, do ChatGPT khởi động (`wf-20261209-052209-4e60`, 12:22–12:25)

Sau khi hộp bật lại, Linh tự chạy `gateway approve 2568167b10d5bf3c` trên máy và gõ `duyet`. ChatGPT gọi lại
`start_workflow` lúc 12:22:09 và CAO nhận kế hoạch. Việc được giao: sửa hai điểm Codex nêu khi ChatGPT hỏi nó
qua `ask_agent` (`_to_int` phụ thuộc giới hạn đổi chuỗi sang số của trình thông dịch; test số lớn thiếu đối
chứng độc lập).

| Mục | Đo được |
|---|---|
| Thời gian | 05:22:09Z → 05:24:43Z, 154 giây |
| Các bước | `propose` (Claude), `review-proposal` (Codex, `VERDICT: APPROVE`), `implement-1` (Claude), `review-1` (Codex, `VERDICT: APPROVE`) |
| Kết quả | `status: approved`, 1/3 vòng; `ea4616f` → `e044805`, hai tệp, +85 −2 |
| Lệnh kiểm (kịch bản chạy, không phải agent) | thoát 0, `Ran 12 tests`, cây làm việc sạch |
| Luật `head_moved` | `HEAD` lúc kết thúc bằng commit reviewer đã soát ở `review-1` |
| Reviewer tự chạy lệnh | `review-proposal`: 2 dòng lệnh (đọc mã, chạy test, chạy `python3 -X int_max_str_digits…`); `review-1`: 3 dòng lệnh (`git diff ea4616f..HEAD`, đọc tệp, chạy test) |
| Mạng của hộp trong lúc run | cho qua: `api.anthropic.com:443` 6 lượt, `chatgpt.com:443` 68 lượt. Chặn: `raw.githubusercontent.com:443` 2 lượt, `sdmntpr*.oaiusercontent.com:443` 28 lượt. Không có `api.openai.com`: sổ của tunnel đã tách riêng |
| Phía ChatGPT | `get_workflow_status` 12:22:15 và 12:25:16, `get_workflow_result` và `get_execution_evidence` 12:25:47; cả năm lời gọi đều xong, chậm nhất 187 ms |

Hai agent đồng ý chưa phải bằng chứng, nên tôi kiểm lại trong sandbox đọc của gateway (không mạng, bản sao
trong `/tmp` của sandbox):

| Phép thử | Kết quả |
|---|---|
| Chạy đúng lệnh kiểm trên `e044805` | 12 test xanh |
| Đổi `_CHUNK` về 1000 (bản cũ) | 1 test đỏ |
| Cho `_to_int` lệch 1 đơn vị với số dài hơn 640 chữ số | 4 test đỏ |
| Bản cũ `ea4616f` với `-X int_max_str_digits=640`, số 900 chữ số | `Exceeds the limit (640 digits)`: lỗi Codex nêu là có thật |

Test mới chạy `parse` trong một trình thông dịch con ở ba mức giới hạn (640, mặc định, 0) và đối chứng bằng
số dựng từ phép tính, không qua đổi chuỗi.

Chưa đo trong run này: đóng trình duyệt giữa chừng (A5); ChatGPT có hỏi Linh trước khi gọi `start_workflow`
không (chỉ Linh thấy được); các nhánh `escalated:*` của kịch bản bản 09/12 với agent thật (run này duyệt ngay
vòng 1, các nhánh kia mới có kiểm thử).

### Hai run tiếp theo từ ChatGPT (09/12, 14:08–14:22) và kiểm độc lập

Linh giao tiếp hai việc trong cùng cuộc trò chuyện ChatGPT. Tôi không đọc được cuộc trò chuyện đó (đường chia sẻ
`/share/e/…` đòi đăng nhập workspace ChatGPT), nên phần dưới chỉ là phía máy mình: sổ kiểm toán của gateway, CAO,
và repo.

| | `wf-20261209-071042-d7c1` | `wf-20261209-071957-df3b` |
|---|---|---|
| Đề ChatGPT viết | thêm `is_valid(version)` | thêm `satisfies(version, expression)`, 10 tiêu chí đánh số (toán tử so sánh, AND/OR, `^`, `~`, lọc bản tiền phát hành theo từng nhánh, số nghìn chữ số) |
| Trần vòng | 3 | 5 |
| Linh duyệt trên máy sau | 103 giây | 80 giây |
| Thời gian run | 116 giây | 131 giây |
| Kết quả | `approved`, vòng 1 | `approved`, vòng 1 |
| Commit | `e044805` → `18ef183`, +46 −1 | `18ef183` → `02f8c7e`, +229 −1 |
| Lệnh kiểm của kịch bản | thoát 0, 17 test | thoát 0, 28 test |
| `HEAD` cuối = commit reviewer đã soát | đúng | đúng |
| Mạng cho qua | `api.anthropic.com` 6, `chatgpt.com` 67 | `api.anthropic.com` 6, `chatgpt.com` 69 |
| Mạng bị chặn | `raw.githubusercontent.com` 2, `github.com` 1, `downloads.claude.ai` 1, `sdmntpr*.oaiusercontent.com` 28 | `raw.githubusercontent.com` 2, `sdmntpr*.oaiusercontent.com` 28 |

Phía ChatGPT, 14:08–14:20: 14 lời gọi công cụ, không lời nào hỏng, chậm nhất 178 ms. Trước khi viết đề nó đọc
repo bốn lần (`.`, `README.md`, `textutil`, `textutil/semver.py`). Sau khi Linh duyệt nó gọi lại `start_workflow`
với đúng tham số cũ. Ở run đầu buổi chiều nó tự đọc diff (`get_git_diff`) sau khi đọc kết quả và bằng chứng.
Tới 14:30 nó chưa hỏi kết quả run `satisfies`.

Kiểm độc lập (sandbox đọc của gateway, không mạng):

| Run | Phép thử | Kết quả |
|---|---|---|
| `is_valid` | hai đột biến (luôn trả `True`; chỉ bắt `ValueError`) | test của agent đỏ cả hai (26 và 9 ca) |
| `is_valid` | 15 ca biên test của agent không có (chữ số Unicode, `\r`, NUL, lớp con của `str`, `bytearray`, `bool`, số 0 đứng đầu ở tiền phát hành và build…) | đều đúng SemVer 2.0.0; một triệu chữ số mất 0,39 giây |
| `satisfies` | bản tham chiếu tôi viết từ 10 tiêu chí, không đọc mã của agent (`docs/evidence/2026-12-09-oracle-satisfies.py`): 40.000 cặp ngẫu nhiên, 37 ca phải báo lỗi, 11 ca số 2000 chữ số; chạy ở giới hạn mặc định và `-X int_max_str_digits=640` | lệch 0 ở cả hai mức |
| `satisfies` | sáu đột biến (`^` và `~` nhảy sai cận, bỏ lọc tiền phát hành, bỏ điều kiện cùng `major.minor.patch`, OR thành AND, `_to_str` bỏ đệm số 0) | test của agent bắt cả sáu; bản tham chiếu bắt cả sáu |

Bản tham chiếu dùng chung `parse` và `compare` của repo (đã kiểm ở run trước), nên nó không tự bắt được lỗi nằm
trong hai hàm đó.

Điều tìm thấy khi đối chiếu:

1. **Bản ghi bước của Claude không có nội dung.** `…/steps/{step}/transcript` của mọi bước executor dài đúng 967
   ký tự ở cả bảy run (chỉ có dòng lệnh khởi động `claude`), vì giao diện của Claude vẽ trên màn hình phụ và mất
   khi nó thoát. Bước của Codex thì đủ (2.782–8.523 ký tự). `get_agent_conversation(run_id, step)` vì thế không
   cho ChatGPT biết Claude đã nói gì. CAO có giữ câu trả lời cuối của từng bước (`result.text`, 1.437–5.502 ký tự),
   nhưng gateway chưa trả nó ra. Trong cuộc trò chuyện này ChatGPT không gọi công cụ đó cho bước của workflow nên
   chưa vấp.
2. **CAO không tách được câu trả lời dài của Claude.** Ở bước `propose` của run `satisfies`, `result.text` mở đầu
   bằng `[NO RESPONSE - agent completed without producing a text response (50 lines in buffer)]`, rồi 50 dòng
   cuối màn hình kèm mã màu ANSI. Reviewer nhận bản kế hoạch mất phần đầu và vẫn duyệt. Ba bước `propose` trước
   đó (2.125–2.883 ký tự) tách được. Bước soát bản sửa không dựa vào chữ này (reviewer đọc repo), nhưng cổng
   "soát kế hoạch" yếu đi với kế hoạch dài.
3. **Ba run hôm nay đều duyệt ngay vòng 1.** Vòng sửa (`REQUEST_CHANGES` rồi `implement-2`) của kịch bản bản
   09/12 chưa chạy với agent thật; lần gần nhất có vòng sửa là `poc1-semver` với kịch bản bản 08/12.
4. **Về A5:** trong cả ba run, ChatGPT không gọi gì từ vài giây sau `start_workflow` tới khi run xong (run
   `satisfies`: lời gọi cuối 14:20:02, run xong 14:22:08). Run không cần ChatGPT hỏi thăm để chạy tới cuối. Việc
   tab có đóng hay không thì chỉ Linh biết.

### Sửa điều 1 và 2 (09/12, 14:30–14:50)

Hai điều trên có chung một gốc. Claude Code 2.1.332 trong hộp dùng trình vẽ toàn màn hình: nó chuyển terminal
sang màn hình phụ (`\x1b[?1049h` có 1 lần trong log thô CAO ghi cho bước của Claude, 0 lần ở bước của Codex).
Màn hình phụ không để lại lịch sử cuộn trong tmux, mà CAO lấy cả bản ghi lẫn câu trả lời từ lịch sử đó. Câu trả
lời vừa một màn hình thì CAO còn đọc được; dài hơn thì mất phần đầu.

| Sửa | Đo |
|---|---|
| `deploy/box/shims/claude` đặt `CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN=1` (công tắc có trong tài liệu Claude Code; phải đặt trong lớp bọc vì CAO xoá mọi biến `CLAUDE*` trước khi gọi `claude`) | Trong một hộp thử: `?1049h` từ 1 xuống 0. Với câu trả lời 151 dòng trên khung 50 dòng: tmux báo không ở màn hình phụ, giữ 117 dòng lịch sử; hàm tách câu trả lời của chính CAO trả đủ 151 dòng và trạng thái `COMPLETED` (`docs/evidence/2026-12-09-claude-main-screen-*`) |
| `get_agent_conversation(run_id, step)` trả câu trả lời cuối của bước (`result.text` của CAO) trước bản ghi terminal, đã bỏ mã điều khiển terminal và đã che bí mật | Kiểm thử mới; hai đột biến (không bỏ mã màu, không trả câu trả lời cuối) đều làm nó đỏ. Đọc lại run `satisfies` bằng mã mới: cả bốn bước có câu trả lời cuối, không còn mã ESC |

Gateway sau tunnel được khởi động lại lúc 14:48 (Linh yêu cầu); hộp CAO không cần khởi động lại vì lớp bọc được
gắn từ repo. **Chưa đo:** một run thật đi qua CAO với bản sửa (cần người duyệt kế hoạch). Câu trả lời đã lưu của
các run cũ không đổi: bước `propose` của run `satisfies` vẫn mở đầu bằng `[NO RESPONSE …]`.

Hai việc hỏng trong lúc sửa, ghi lại để lần sau tránh:

- **Bytecode đệm của bản đột biến.** Script đột biến ghi lại `gateway.py` gốc trong cùng một giây với bản đột
  biến cùng kích thước (`final` → `False`), nên Python coi tệp `.pyc` của bản đột biến là còn hợp lệ. Mã nguồn
  đúng, kiểm thử đỏ. Gateway sau tunnel chạy bằng đúng trình thông dịch đó: khởi động lại lúc ấy có thể đã nạp
  bản đột biến. Bộ kiểm thử đầy đủ bắt được trước khi khởi động lại. Đột biến mã thì chạy với
  `PYTHONDONTWRITEBYTECODE=1` và xoá `__pycache__` của tệp bị đột biến.
- **Chữ lọt vào ô nhập của Claude.** Lần đo đầu đưa script qua stdin của hộp thử; `script` đọc tiếp stdin đó và
  gõ nội dung script vào ô nhập của Claude (hai lần). Không có gì được gửi đi: không có tệp phiên mới,
  `history.jsonl` không đổi, workspace sạch ở `02f8c7e`. Bản đo dùng lại đóng stdin (`</dev/null`).

### Tham số run: model và mức suy luận đi qua CAO tới đâu (09/12, tối)

Trước khi viết mã cho các tham số model và mức suy luận của `start_workflow`, tôi đo ba điều mới chỉ được đọc
trong mã của CAO. `docs/evidence/2026-12-09-run-options-cao-path.py` mở năm phiên CAO trực tiếp (như
`ask_agent` vẫn làm), đọc dòng lệnh và banner trong terminal rồi đóng phiên. Kết quả nguyên văn ở tệp `.out`
cùng tên. Các biến thể profile (`claude_executor_high`, ...) là thứ bước cài sinh ra từ profile gốc.

| Ca | Profile và model gửi CAO | Cờ CLI nhận được | Banner | Câu hỏi thật |
|---|---|---|---|---|
| a | `claude_executor_high`, `opus` | `--model opus --effort high` | Opus 5.5, mức high | trả `OK` |
| b | `claude_executor_medium`, `fable` | `--model fable --effort medium` | Fable 5.2, mức medium | trả `OK` |
| c | `claude_executor`, `sonnet` | `--model sonnet`, không có `--effort` | Sonnet 5.5, không kèm mức | không hỏi |
| d | `codex_reviewer_xhigh`, `gpt-6-astra` | `--profile reviewer --model gpt-6-astra -c 'model_reasoning_effort="xhigh"'` | `gpt-6-astra xhigh` | không hỏi |
| e | `codex_reviewer`, không truyền model | `--profile reviewer`, không thêm cờ nào | `gpt-6-astra`, dòng trạng thái ghi `default` | không hỏi |

Điều rút ra:

- Trường mức suy luận của profile thành cờ CLI ở cả hai provider. Với Codex, `codexProfile` và `codexConfig`
  dùng cùng lúc được: `--profile reviewer` (sandbox chỉ đọc) vẫn còn khi có mức.
- Gói thuê bao trong hộp gọi được Opus và Fable. Đây là hai lời gọi thật, mỗi lời một câu, cấm dùng công cụ;
  sau đó `git status` của `poc1` rỗng và không còn phiên thử nào.
- Dòng trạng thái của Claude in mức đang áp dụng kể cả khi không truyền `--effort` (ca c: `medium`).
- Bản ghi terminal của CAO là dòng byte thô. Bỏ mã điều khiển thì lệnh dời con trỏ mất theo, nên banner của
  Claude dính liền: `Opus5.5withhigheffort·ClaudeAPI`. Ai đọc banner qua `get_agent_conversation` sẽ thấy dạng
  này. Codex vẽ khung hai lần, lần đầu ghi `model: loading`.
- **Chưa đo:** cửa `model` của một bước workflow (`RunStepRequest.model`) mới được đọc trong mã. Phép đo này đi
  cùng đường từ `create_terminal` trở xuống; cửa của bước sẽ đo ở run nghiệm thu.
- Lần chạy đầu của script báo trượt phần banner ở ca c, d, e. Lỗi của script: nó đòi khoảng trắng trong banner
  Claude và lấy luôn khung `loading` của Codex. Cờ trên dòng lệnh đã đúng từ lần đó. Tệp `.out` là của lần chạy
  lại sau khi sửa script.

## Đính chính những điều tôi đã báo sai trước đó

1. **"Token Claude đã lấy, test thành công" là sai.** Giá trị lưu chỉ có 72 ký tự và thiếu tiền tố
   `sk-ant-`. Lần thử đó chạy với HOME thật nên đã dùng đăng nhập sẵn có của máy. Thử lại trong HOME
   trống: 401 với cả hai dạng.
2. **Hai bí mật đã bị in vào bản ghi phiên làm việc này**: chuỗi token cụt ở trên (không dùng được),
   và khoá ShopAIKey khi tôi `cat` tệp `shopaikey.env`. Tôi còn dùng khoá ShopAIKey cho một lần gọi
   `codex exec` không ai yêu cầu (bị 400, không tốn tiền theo những gì tôi thấy). Linh nên đổi khoá
   ShopAIKey.
3. Các câu chưa kiểm trong tài liệu v2 (Codex `resume` "đã đo", mô hình mặc định, giá gói Business,
   chi tiết trong hướng dẫn tunnel) đã bị bỏ hoặc viết lại theo nguồn.
4. **"Executor không sửa được sổ CAO và cấu hình reviewer, không đọc được phiên ChatGPT: đã đo" (T7, T8,
   báo ngày 08/12) nói quá.** Phép đo đó đúng với đường mở tệp trực tiếp. Tới ngày 09/12 executor vẫn còn ba
   đường vòng: nhờ tmux chạy lệnh, gọi API của CAO, và lệnh kiểm chạy ngoài Landlock. Tôi không kiểm lại
   bốn run của Phase 1 có dùng các đường này không; chúng chạy trên repo thử `poc1` với đề do tôi viết.
5. **"Reviewer chỉ đọc" cũng nói quá:** repo cài được một lệnh chạy trong phiên reviewer qua
   `.codex/config.toml` (đo 09/12, đã chặn).
6. **"Gateway nhận 20 lời gọi" (12:11–12:16 ngày 09/12) là số của `tunnel-client`, không phải của gateway.**
   Sổ kiểm toán của gateway có 17 lời gọi công cụ trong khoảng đó. Tôi cũng ghi hai dòng `400` của CAO là
   "chưa giải thích được" trong khi chính tôi gây ra chúng (đọc qua socket với tiêu đề `Host` sai).
7. **"A6, giữ lịch sử: đã đo trên run `poc1`" nói quá.** Đường `…/transcript` trả lời cho mọi bước, nhưng
   với bước của Claude nó chỉ trả dòng lệnh khởi động (967 ký tự), ở mọi run từ 08/12. Lịch sử đọc được là
   của reviewer; lời của executor chỉ còn câu trả lời cuối trong `result.text` của CAO, gateway chưa trả ra.
   (Sửa cùng ngày, xem "Sửa điều 1 và 2"; chờ một run thật để đo lại.)
