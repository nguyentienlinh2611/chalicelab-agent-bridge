# Kiến trúc (bản 6: quanh AWS CAO, chế độ `host` với ba mức giao `branch`, `pr` và `merge`)

Bản này thay bản 2 (gateway tự viết lớp provider, kho tác vụ, vòng lặp). Theo quyết định ngày 08/12/2026,
runtime là AWS CLI Agent Orchestrator; phần của ta là lớp mỏng về an ninh và tích hợp. Chi tiết về CAO và
số đo: `docs/cao-integration.md`, `docs/poc-results.md`.

## Sơ đồ

```
ChatGPT.com (Linh; gói Business)                                   [Phase 3]
   │  Secure MCP Tunnel: tunnel-client gọi RA api.openai.com:443, không mở cổng vào
   ▼
Gateway MCP (ngoài hộp, cùng máy)                  [Phase 2: xong; sau tunnel từ 09/12]
   │  15 công cụ, kiểm workspace + quyền trước khi chuyển tiếp, che bí mật, ghi sổ kiểm toán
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

## Chế độ `host` (chặng 2): người làm chạy ngoài hộp

Workspace `"mode": "host"` đặt người làm ra ngoài hộp, trên repo thật, bằng tài khoản của Linh. **Không cách ly**:
`docs/threat-model.md`, mục "Chế độ `host`: KHÔNG cách ly". CAO, tmux, kịch bản và người soát vẫn trong hộp. Một workspace
có 1–8 repo (từ chặng 3), mức giao `branch` (mặc định, việc nằm lại trên nhánh ở máy) hay `pr` (người làm được push nhánh
của run, mở PR, bình luận) hay `merge` (từ chặng 4: như `pr`, thêm một PR vào `main` cho mỗi repo có đổi). Không mức nào
cho run tự gộp; người vận hành gộp, bằng nút Gộp trên Telegram ở mức `merge` hay trên GitHub.

```
ChatGPT ── tunnel ── Gateway (ngoài hộp, uid của Linh)
                       │ trước kế hoạch: git fetch origin main (repo thật); sau khi duyệt: tạo thư mục run + nhánh,
                       │ ghi dòng sổ run (gateway/runs/), rồi mới nộp run cho CAO
                       ▼
╔═ HỘP ═══════════════════════════════════════════════════════════════════════════════╗
║  cao-server ── tmux ──┬─ pane: claude (lớp bọc: workspace có tên trong host-workspaces ║
║     │                 │          → hostexec_client.py, không chạy Claude trong hộp)    ║
║     │                 └─ pane: codex  (Landlock --no-unix, chỉ đọc cả hộp, không ghi)  ║
║     └─ review_loop.py ── snapshot / check / finish ──┐                                 ║
║  /workspace/<ws>/review/<repo>/, <repo>.diff  ← bản để soát (chỉ thứ đã commit)        ║
║  /run/bridge/exec/ (chỉ đọc) ── exec.sock, host-workspaces                             ║
╚════════════════════════│═════════════════════════════│══════════════════════════════════╝
                         ▼ unix socket, quyền 600       ▼
                Cổng chạy lệnh: agent-bridge-exec.socket (systemd --user, Accept=yes)
                mỗi kết nối = agent-bridge-exec@<n>.service (KillMode=control-group,
                RuntimeMaxSec=8700, NoNewPrivileges=yes) → python -m agent_bridge.hostexec
                         │
                         ▼ Claude Code thật (~/.local/bin/claude), HOME và đăng nhập của Linh,
                           --permission-mode auto, trong pty, luồng byte chuyển về tmux trong hộp
      ~/Documents/chalicelab-runs/<chuỗi>/<repo>/   worktree của repo thật, nhánh agent/<mã run đầu chuỗi>
```

- **Thư mục run** `~/Documents/chalicelab-runs/<chuỗi>/`: mỗi repo một worktree, tên như repo thật, ở nhánh
  `agent/<chuỗi>` cắt từ `origin/main` vừa fetch (fetch hỏng thì từ chối run). Chuỗi là run đầu cùng các lượt nối
  tiếp của nó: lượt nối tiếp làm tiếp trên cùng worktree và nhánh. Cầu nối không bao giờ đổi nhánh đang mở, index
  hay tệp chưa commit của checkout chính; thứ duy nhất nó thêm vào repo thật là nhánh `agent/<chuỗi>`, mục worktree
  của nó và ref `origin/main`. Người làm thì đổi được (chỉ có lời dặn chặn nó; `source_changed` báo sau lúc chốt, để
  tham khảo). Lúc chốt, worktree không có commit mới và không có tệp dở thì được gỡ cùng nhánh rỗng; còn lại
  thì giữ cho Linh xem (`clean` gỡ sau). Ở mức `merge`, run có commit ở ít nhất một repo giữ mọi worktree tới `clean`,
  vì lượt nối tiếp sửa PR cần đủ worktree.
- **Bản để soát** ở `STATE/workspaces/<ws>/review/` (trong hộp: `/workspace/<ws>/review/`): nội dung đã commit ở đầu
  nhánh, cạnh đó `<repo>.diff` từ gốc. Dựng trong thư mục riêng của cổng (`STATE/run/hostexec`, hộp không thấy) rồi
  đổi tên vào chỗ. Tệp ngoài git trong worktree chỉ được liệt kê tên. `STATE/workspaces/<ws>/` là thư mục rỗng,
  không phải repo; người soát đứng ở đó.
- **Sổ run** `gateway/runs/<mã run>.json`: mode, thư mục run, gốc, lệnh kiểm đã duyệt, dấu "đang chạy" có hạn (giờ nộp
  + 8.700 giây), giá trị "trước run" để so lúc chốt, và bảng đã chốt (`host.final`). Cổng chỉ phục vụ run có dòng sổ
  `host` đã duyệt, chưa chốt, còn hạn.
- **Lớp bọc biết workspace nào là `host`** qua tệp `host-workspaces` do `box.py` ghi lúc hộp lên (gắn chỉ đọc). Cổng
  vẫn tự kiểm `mode` trong sổ. Thêm workspace `host` là phải khởi động lại hộp; có workspace `host` mà cổng chưa cài
  thì `box.py` dừng và chỉ cách cài.

Sáu việc của cổng (`src/agent_bridge/hostexec.py`). Mọi thứ đến từ hộp là dữ liệu lạ: header chỉ đọc qua các khoá đã
kiểm, không bao giờ thành cờ, đường dẫn hay lệnh. Chữ trả về hộp là câu tiếng Anh cố định.

| Việc | Ai gọi | Làm gì |
|---|---|---|
| `claude` | lớp bọc `claude` trong hộp, khi CAO mở một bước của người làm (`propose`, `implement-N`) | Dựng lại argv từ danh sách cho phép (từ chối `--dangerously-skip-permissions`, `bypassPermissions`, `--disallowedTools`), chép tệp lời nhắc của CAO không theo symlink, dựng môi trường từ chín biến của chính cổng (không lấy biến nào của hộp) cộng các giá trị cố định (tắt tự cập nhật, tắt màn hình phụ, tắt việc nền; ở mức `branch` thêm `pushurl` chết), chạy Claude Code trong pty tại worktree của repo chính (worktree của các repo khác thêm bằng `--add-dir`, lấy từ sổ run; hộp gửi `--add-dir` thì bị từ chối), chuyển luồng byte và cỡ màn hình hai chiều. `--model` và `--effort` chỉ nhận đúng giá trị đã duyệt. Mỗi run tối đa 1 + `max_rounds` phiên (`propose`, `implement-1..N` theo input đã duyệt), mỗi bước một lần; bước lặp lại bị từ chối. Giữ khoá chuỗi; đọc lại sổ mỗi 5 giây và giết phiên khi run đã chốt hay quá hạn. Đóng kết nối là giết cả nhóm tiến trình, rồi quét cgroup tới trống |
| `snapshot` | kịch bản, trước `review-proposal` và trước mỗi `review-N` | Ghi đầu nhánh của từng repo, xuất bản để soát của mọi repo (bản của repo ngoài run bị dời khỏi `review/`), trả bảng: repo, gốc, đầu nhánh, số tệp đổi, tên tệp chưa commit. `.diff` và `.commits` bị cắt thì kết bằng dòng `[cut]` |
| `check` | kịch bản, sau vòng làm–soát | Chạy lệnh kiểm của một repo trong worktree của run, lấy lệnh và hạn từ sổ run (input đã duyệt), không bao giờ từ hộp; trả mã thoát, phần cuối kết quả, quá hạn hay bị dừng, và đầu nhánh ngay trước, ngay sau lệnh (`head_before`, `head_after`; `null` khi worktree không đứng ở đầu nhánh hay git không trả lời). Có `check_scratch` thì chạy trong thư mục tạm riêng, hoặc không chạy khi thiếu chỗ (AB-PAR-0) |
| `finish` | kịch bản, việc cuối trước khi viết tệp kết quả | Gọi `finalize.finalize`: bảng đầu nhánh, gỡ worktree rỗng (mức `merge` có commit thì giữ hết), báo những gì run đổi ngoài nhánh (repo thật, ref trên origin, cấu hình git, ghi nhớ, container), tìm hai vi phạm (PR của run đã gộp hay bật tự gộp, commit của run trên `main`), đọc PR (kèm CI) và hoạt động GitHub của từng repo, ghi sổ lệnh. Trả về hộp bảng rút gọn (như bảng gateway trả ChatGPT). Run dừng vì câu hỏi giữ worktree với lý do câu hỏi. Vẫn phục vụ sau khi dấu "đang chạy" quá hạn |
| `ask`, `advise` | kịch bản, chỉ khi run được duyệt với `advice` | Ghi câu hỏi kỹ thuật của phiên người làm vừa kết thúc và xuất bản để soát; lưu lời khuyên và trả lại bản đã lưu. Xem "Một lượt hỏi kỹ thuật" (AB-QA2A) |
| `recover` | kịch bản, chỉ ở run khôi phục đã duyệt | Việc đầu tiên của run khôi phục: trả lời khuyên đã lưu (chỉ đọc), hay ngắt lượt đọc cũ, mở lượt đọc mới và xuất bản để soát. Xem "Khôi phục một lượt hỏi bị ngắt" (AB-QA2B) |

Ai gọi được cổng: CAO, kịch bản và lớp bọc `claude` trong hộp. Các thành phần này không chạy dưới Landlock và được tin
cho một run `host`: cổng giới hạn số phiên, bước, model và mức suy luận, nhưng không phân biệt được lời gọi hợp lệ với
lời gọi do chúng bị chiếm (xem `threat-model.md`). Người soát và người làm của `poc1` chạy dưới Landlock
`--no-unix` nên không tạo được socket unix. Cổng chỉ chạy khi Linh đăng nhập (`Linger=no`). `cancel_workflow` chốt run nó
huỷ. Run chết khác (CAO giết, kịch bản hỏng) được chốt ở lời gọi `start_workflow` kế tiếp, hay bằng `finish <mã run>`
ở máy; `finish` hỏi CAO và từ chối khi run còn đang chạy ở CAO trong hạn "đang chạy" (giờ nộp + 8.700 giây). Run mà CAO
báo đã dừng, hay CAO không có (404: CAO khởi động lại, sandbox mất), thì được chốt. Dòng sổ CAO không có cũng được chốt ở
lời gọi `start_workflow` kế tiếp, kiểm dưới khoá nộp nên không đụng run đang được nộp. Lượt nối tiếp bị từ chối khi
`clean` đang giữ khoá chuỗi. Không bao giờ `resume` một run `host` ở CAO: resume chạy lại các bước đã xong, và cổng từ
chối bước lặp lại; huỷ run rồi tạo run mới.

Kịch bản ở `host` giống `box` (đề xuất, soát đề xuất, vòng làm–soát, lệnh kiểm sau vòng, so đầu nhánh với commit đã
soát), cộng: `snapshot` trước mỗi lượt soát, `check` qua cổng, `finish` cuối run; đầu nhánh nhích sau lượt soát cuối,
hay `finish` hỏng trên một run được duyệt, thì kết quả không phải `approved` (`escalated:head_moved`,
`escalated:unverified`). Người làm hay người soát báo một tiêu chí chỉ đạt được bằng việc mức giao cấm thì run dừng với
`escalated:policy_conflict` và khối `policy_conflict` (chữ, bước, ai báo); run đó không nối tiếp được. Thời lượng dài nhất: `(2 + 2r)(t + o) + 60·(r + 2) + Σ(hạn lệnh kiểm + 45) + 120`, với
`o = HOST_STEP_OVERHEAD` (30 giây), Σ chỉ gồm repo có lệnh kiểm; vẫn trần 8.400 giây. Run có `advice` cộng thêm 60.

### Nút Gộp (mức `merge`, chặng 4)

```
approver (ngoài hộp, cạnh gateway)
  ├─ luồng xem lại, mỗi 60 giây: gateway.merge_candidates (cấu hình, sổ run, tệp kết quả)
  │     → merge.tick: đọc PR (GET), ghi gateway/merges/<ref>.json, báo Linh, gửi nút Gộp / Không gộp
  └─ long polling Telegram: callback `m:<ref>` → merge.press: xét lại mọi luật → PUT .../merge với sha=<commit đã soát>
                            callback `x:<ref>` → merge.decline
```

- **Ứng viên:** repo có commit mới của run `host` mức `merge` nộp sau cùng của mỗi chuỗi, đã `approved`, chốt chưa quá
  7 ngày, mà `gateway.json` lúc này vẫn cho nút. Luật đọc lại cấu hình, sổ run và GitHub ở mỗi lần xem và mỗi lần bấm.
- **Bản ghi** chỉ giữ trạng thái (`waiting`, `offered`, `merging`, `merged`, `declined`, `closed`), lý do và những gì đã
  báo. `ref` là băm của (chuỗi, repo, commit), nên commit mới là nút mới. `clean` xoá bản ghi của repo mất worktree.
- **Ghi lên GitHub:** đúng một lời gọi, gộp (`merge_method=merge`). Không gọi và không chờ lượt soát nào trên GitHub:
  người soát của run đã duyệt đúng commit đó.
- **Kết quả** (`get_workflow_result`) có khối `merge` theo repo; run đã duyệt bị giữ vì CI đỏ có thêm
  `merge_note`, và `start_workflow` với `continue_run` + `answer` nối tiếp nó trên cùng nhánh và PR, với câu hỏi do cầu
  nối viết, phải duyệt như mọi kế hoạch.
- Cách bật, khối `merge` và bảng lý do: `README.vi.md`, mục "Nút Gộp". Giới hạn: `threat-model.md`.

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
| `src/agent_bridge/registry.py` | Đăng ký, tắt và sửa workspace: kiểm repo và nhánh, đọc profile, sổ, dựng và đổi thư mục có gỡ lại | có kiểm thử với repo tạm; chưa chạy với GitHub, Telegram và hộp thật |
| `src/agent_bridge/gateway.py` | Mặt công cụ cho ChatGPT: 15 công cụ MCP (stdio), sổ kiểm toán, lệnh của người (`pending`, `approve`, `telegram-enroll`), hàm duyệt và từ chối dùng chung cho terminal và Telegram | chạy, có kiểm thử; đã thử với CAO thật (08/12); đặt sau tunnel 09/12 |
| `src/agent_bridge/telegram.py` | Bot Telegram của Linh: gửi kế hoạch chờ duyệt (dựng từ tệp chờ duyệt, chia phần, nút Duyệt/Từ chối ở tin cuối) và lệnh ghi danh `telegram-enroll` | có kiểm thử với Telegram giả; chạy với Telegram thật từ 13/12 |
| `src/agent_bridge/approver.py` | Nhận nút bấm bằng long polling, chỉ từ tài khoản và cuộc trò chuyện đã ghi danh; duyệt hay từ chối qua cùng hàm với lệnh ở terminal; nhận nút Gộp / Không gộp và chạy luồng xem lại PR mức `merge` | có kiểm thử với Telegram giả; chạy cạnh gateway khi `tunnel.py up gateway` và đã ghi danh |
| `src/agent_bridge/merge.py` | Luật của nút Gộp, đọc PR, lần ghi GitHub duy nhất, bản ghi từng PR, lượt xem lại và lần bấm | có kiểm thử với GitHub giả; đã gộp một PR thật bằng nút (25/12/2026) |
| `src/agent_bridge/hostexec.py` | Cổng chạy lệnh của workspace `host`: bảy việc `claude`, `snapshot`, `check`, `finish`, `ask`, `advise`, `recover` | có kiểm thử; run thật ở mức `branch` từ 15/12 và một run mức `pr` ngày 19/12; run thật trên hai và tám repo từ 23/12 |
| `src/agent_bridge/advisory.py` | Một lượt hỏi kỹ thuật của run `host` (AB-QA2A): biên nhận phiên đã dừng, thứ tự ghi hai sổ `question_router` và `checkpoint`; cổng gọi, trong khoá chuỗi | có kiểm thử với CAO, chương trình `claude` và cây cgroup giả; **chưa chạy trên CAO, Codex hay hộp thật** |
| `src/agent_bridge/policy.py` | Xem trước chính sách phê duyệt (AB-AUTO-1): hàm thuần, chỉ trả lời, không duyệt hay chạy gì | có kiểm thử với CAO, origin và máy giả; chưa dùng trên gateway đang chạy |
| `src/agent_bridge/admission.py` | Sổ giữ chỗ và hàng chờ nhận nhiều workflow (AB-PAR-1) | có kiểm thử với số đo và bằng chứng giả; chỉ `delivery_ledger.py` và `gated_delivery.py` (chưa nối) đọc nó, gateway vẫn một run một lúc |
| `src/agent_bridge/identity.py` | ID ổn định của repo GitHub, ghim vào kế hoạch `host` (`repo_identity`, AB-PAR-2A) | có kiểm thử với GitHub và CAO giả; mặc định tắt, chưa bật trên gateway thật |
| `src/agent_bridge/delivery.py` | Giao một commit đã soát tới đích và refspec đã ghim (AB-PAR-2D) | có kiểm thử với repo bare cục bộ; chỉ `delivery_ledger.py` và `review_evidence.py` (chưa nối) nhập, không có `transport` thật |
| `src/agent_bridge/delivery_ledger.py` | Sổ bền cho trạng thái giao và đối soát sau gián đoạn (AB-PAR-2E, 2F) | có kiểm thử với câu trả lời, bằng chứng và quan sát giả; chỉ `gated_delivery.py` (chưa nối) gọi |
| `src/agent_bridge/review_evidence.py` | Bằng chứng duyệt do cổng cấp cho đúng một lượt soát mã (AB-PAR-2F), khoá riêng từng run (AB-PAR-2I) | có kiểm thử với câu trả lời giả của cổng; chỉ `gated_delivery.py` (chưa nối) gọi |
| `src/agent_bridge/gated_delivery.py` | Cửa giao gắn lời duyệt mới nhất với lần ghi và lần gửi (AB-PAR-2H, khoá theo run từ AB-PAR-2I) | có kiểm thử với `transport` giả; **chưa module nào gọi** |
| `src/agent_bridge/remote_observation.py` | Quan sát nhánh run trên đúng repo GitHub đã ghim, chỉ đọc (AB-PAR-2G) | có kiểm thử với reader và đồng hồ giả; không có reader thật, **chưa module nào gọi** |
| `src/agent_bridge/rundir.py` | Lớp git của thư mục run, làm trên từng repo của run: fetch `origin/main`, tạo và gỡ worktree, ghim trạng thái cho lượt nối tiếp, bảng đầu nhánh, xuất một commit cho người soát | có kiểm thử |
| `src/agent_bridge/finalize.py` | Chốt một run `host` đúng một lần (`host.final` trong sổ run) và lệnh `clean` ở máy. Ghi theo từng repo: ref trên origin đổi, nhánh run trên origin, hai phép tìm vi phạm, `prs` (PR của nhánh run kèm CI của commit đầu) và `github_writes_seen` (GitHub chỉ lời gọi GET); `truncated` nêu danh sách bị cắt | có kiểm thử với GitHub giả; 23/12/2026 đã đọc câu trả lời thật cho PR và check run (`docs/evidence/2026-12-22-stage3-measurements.md`); run thật trên hai và tám repo từ 23/12 |
| `src/agent_bridge/parallel.py` | Chạy cùng một việc cho mọi repo của run, cùng lúc, dưới một hạn chung; repo hỏng hay quá hạn không làm hỏng repo khác | có kiểm thử |
| `src/agent_bridge/ledger.py` | Sổ lệnh của run `host`: rút các lần gọi công cụ từ bản ghi phiên Claude Code, che bí mật, ghi `STATE/run/commands/<mã run>.json` (tối đa 2.000 mục). Người làm tự khai, sửa được | có kiểm thử |
| `deploy/hostexec_units.py`, `deploy/systemd/` | Cài, gỡ, xem cổng dưới `systemd --user` (`install`, `uninstall`, `status`) | có kiểm thử; đã cài trên máy thật |
| `deploy/box/hostexec_client.py` | Trong hộp: lớp bọc `claude` của workspace `host` gọi nó thay cho Claude; nó nối tới cổng và chuyển pty | có kiểm thử |
| `deploy/box/profiles/claude_host_executor.md` | Profile người làm `host` (`permissionMode: auto`, mọi công cụ), lời nhắc của run không người trực | `setup.sh` cài gốc và năm biến thể theo mức suy luận |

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
 kịch bản tự chạy check_cmd một lần (dưới Landlock, quyền của executor), rồi đọc lại HEAD
       được duyệt nhưng check_state không cho qua (bảng dưới) → "escalated:check_failed"
       được duyệt nhưng HEAD khác commit reviewer đã soát     → "escalated:head_moved"
       được duyệt nhưng không đọc được đầu nhánh              → "escalated:unverified"
 kết quả: approved | escalated:max_rounds | escalated:stalled | escalated:no_verdict | escalated:check_failed
          | escalated:head_moved | escalated:step_timeout | escalated:needs_input
          | escalated:unverified | (chỉ `host`) escalated:policy_conflict
```

### Soát trước, lệnh kiểm sau (AB-GATE)

Người soát chấm thứ đang có; kết quả lệnh kiểm cuối chỉ có sau lượt soát. Lời giao nói rõ ba việc khác nhau: soát đề xuất
(tính khả thi, chưa có code là bình thường), soát code (commit hiện tại và bằng chứng test liên quan đã có), và lệnh kiểm
cuối của Bridge (đang `pending`). Thiếu kết quả tương lai đó tự nó không phải blocker, không ai được nói nó đã đạt, và
APPROVE không thay được nó. Lỗi thật, test liên quan thiếu hay hỏng vẫn là REQUEST_CHANGES. Lời giao không chép lệnh kiểm.

Kết quả có hai trường do kịch bản đặt, không lấy từ chữ của agent: `review_verdict` (VERDICT của lượt soát code cuối, hoặc
`null`) và `check_state` (`box`: một chuỗi; `host`: một chuỗi cho mỗi repo). `check` vẫn là kết quả thô.

| `check_state` | Khi nào | Duyệt được |
|---|---|---|
| `passed` | `exit_code` đúng là số nguyên 0, không quá hạn, không bị dừng, đủ mọi trường, đầu nhánh trước và sau lệnh đúng commit đã soát | có |
| `failed`, `timeout` | mã khác 0; quá hạn | không |
| `unknown` | thiếu trường, sai dạng, bị dừng giữa chừng, cổng hỏng, hoặc đầu nhánh khác commit đã soát (riêng trường hợp này trạng thái run là `head_moved`) | không |
| `resource_wait` | `check_scratch` được bật mà phân vùng thiếu byte hay inode: lệnh không chạy (AB-PAR-0) | không |
| `scratch_refused` | `check_scratch`, root, số đo hay chính lệnh không hợp lệ: lệnh không chạy (AB-PAR-0) | không |
| `not_configured` | không có lệnh kiểm | có, nhưng không phải là đã kiểm |
| `not_applicable` | không có commit mới, hoặc run dừng sớm | có khi không có commit mới, nhưng không phải là đã kiểm |

`pending` chỉ có trong lời giao, không bao giờ nằm trong tệp kết quả. `box` khác `host` ở một chỗ: `box` vẫn chạy lệnh khi
không có commit mới; lệnh hỏng thì chặn duyệt, lệnh đạt thì ghi `not_applicable`. Kịch bản mới cần `hostexec` mới: cổng bản
cũ không trả `ended`, `head_before`, `head_after`, nên lệnh kiểm nào cũng thành `unknown` và run không được duyệt.

### Scratch riêng cho lệnh kiểm (`src/agent_bridge/scratch.py`, AB-PAR-0)

**Vì sao.** Lệnh kiểm là `check_cmd` của repo trong `gateway.json`; gateway in nó trong kế hoạch, chép vào sổ run
(`host.checks`), cổng chạy nguyên văn bằng `/bin/sh -c`. Môi trường của nó không có `TMPDIR`, nên công cụ nào không tự
chọn chỗ thì ghi vào `/tmp`: một tmpfs dùng chung, 1.048.576 inode. Cây pytest của repo này trung bình 2,6 KB mỗi inode,
còn `/tmp` có 15,7 KB mỗi inode, nên inode cạn khi byte mới dùng khoảng một phần sáu. Số đo và phần chưa xác minh:
`docs/evidence/2027-01-01-ab-par-0.md`.

**Bật.** Khoá gốc `check_scratch` của `gateway.json`, chỉ người vận hành viết (README, mục cài workspace `host`). Gateway
kiểm nó lúc lập kế hoạch và ghim bản JSON chuẩn vào `inputs.check_scratch` (nằm trong thứ được duyệt, nên đổi trước khi duyệt
là kế hoạch mới), rồi lúc nhận run chép vào `host.check_scratch` của sổ run. Cổng kiểm chỉ đọc hai bản này, không đọc
`gateway.json`: không có cả hai (run cũ hay lúc tắt) thì môi trường, trả lời và sổ của cổng như cũ; chỉ có một, lệch nhau
hay không hợp lệ thì `scratch_refused`, không về mặc định. Hộp và agent không đưa được đường dẫn hay số nào vào đây: kịch bản
nhận input này nhưng không dùng. Đổi, bật hay tắt khoá không đổi run đã nhận. Kế hoạch có khoá này không đủ điều kiện duyệt
tự động (`policy.py` coi là input lạ).

**Mỗi lần chạy**, dưới khoá chuỗi:

1. Lệnh tự chọn chỗ tạm thì từ chối, không sửa lệnh đã duyệt: nhắc `/tmp`, `/var/tmp`, `/usr/tmp`, `/dev/shm`; đặt hay bỏ
   `TMPDIR`, `TEMP`, `TMP`; `env -i`; `--basetemp` không nằm dưới `$TMPDIR/`. Đây là phép dò trên chữ: script mà lệnh gọi
   vẫn tự chọn được, và cache dưới `$HOME` không được cô lập.
2. Mở root từng cấp từ `/`, không theo symlink. Root phải của người dùng này, 0700, trên ext4 hay xfs, không nằm trong
   checkout git, `STATE` hay thư mục run, và chỉ chứa thư mục `c-…` của chính cầu nối.
3. Đo `fstatvfs` trên root đã mở: byte và inode trống đều phải đủ `check_* + reserve_*`. Thiếu là `resource_wait`; số đo
   vô lý hay không đọc được là `scratch_refused`. Hạn ngạch đĩa theo người dùng không hiện trong số đo này.
4. Tạo mới `c-<12 hex>` 0700, đặt `TMPDIR`, `TEMP`, `TMP` sau các biến của mức giao.

Từ chối thì lệnh không chạy: `exit_code` là `null`, `refused` là mã, đầu nhánh vẫn được ghi, và `check_state` không bao giờ
là `passed` dù trả lời kèm mã 0. Trả lời có `scratch`: tên, chỗ cần, chỗ trống trước và sau; không có đường dẫn root. Hiệu
của hai số không phải đỉnh đã dùng: tệp tạo rồi xoá giữa chừng, hay việc khác trên phân vùng, không thấy được.

**Cổng không bao giờ xoá scratch**, kể cả sau khi lệnh trả 0 và `_sweep_cgroup` thấy cgroup của unit trống. Lệnh kiểm gọi
được docker và `systemd-run` (môi trường của nó có `DBUS_SESSION_BUS_ADDRESS` và `XDG_RUNTIME_DIR`; docker qua socket); việc
đã giao chạy ngoài nhóm tiến trình lẫn cgroup của cổng, còn dò tên lệnh thì sót khi một script gọi hộ. Không có phép đo nào
chứng minh được nó đã dừng, nên mọi thư mục đều được giữ. Sổ của cổng (`STATE/run/hostexec.log`, `job: "scratch"`) ghi
`allocated` lúc tạo, rồi `kept` kèm lý do: `outside_work_not_ruled_out` (lệnh trả 0), `check_not_passed`,
`directory_replaced` (tên không còn là thư mục đã tạo). Dòng `allocated` không có dòng `kept` nghĩa là cổng chết giữa chừng.
Người vận hành xoá theo tên (README). Giá phải trả: mỗi lần kiểm để lại một cây; không dọn thì phép đo ở bước 3 từ chối lần
sau bằng `resource_wait`, chứ không làm đầy đĩa.

**Chưa phải chỗ giữ chỗ (việc của PAR sau).** Hai lệnh kiểm có thể cùng qua phép đo trên cùng phần trống rồi cùng làm đầy.
Nhận nhiều workflow cùng lúc thì phần nhận run phải giữ chỗ trước theo byte và inode đã đo của từng lệnh, trừ vào cùng một
phân vùng, và trả lại khi scratch được xoá thật (thư mục được giữ vẫn chiếm chỗ). Trần số workflow cố định không thay được:
một run bộ test đầy đủ tốn khoảng 140.000 inode, một run chỉ chạy lint gần như không tốn. Cũng phải cô lập những thứ AB-PAR-0
chưa chạm tới: bản soát `review/` (một bản mỗi workspace, run sau ghi đè), `/tmp` của phiên người làm và người soát, và
tiến trình của từng run.

### Một lượt hỏi kỹ thuật (AB-QA2A)

Tắt theo mặc định. Workspace `host` có `"advice": true` trong `gateway.json` thì run đầu của chuỗi, từ hai vòng trở lên,
mang input `advice` = `"true"` (hiện trong kế hoạch chờ duyệt). Không có khoá đó thì input, lời giao và kết quả y như cũ;
`box` không có đường này. Khi bật, người làm được kết thúc **một** `implement-N` còn vòng sau bằng đoạn `TECH_QUESTION:`.

```
implement-N ─ kết thúc bằng TECH_QUESTION ─▶ cổng `ask` ─▶ bước advice-N (người soát, chỉ đọc) ─▶ cổng `advise`
   ─▶ implement-(N+1): phiên mới, cùng worktree, nhận bản đã lưu ─▶ review-(N+1) ─▶ check ─▶ finish
```

Không có gì được gõ vào một phiên đang chạy và không có streaming: mỗi mũi tên là một bước `step` của CAO hay một việc
của cổng, sau khi lượt trước đã kết thúc. `advice-N` thay chỗ `review-N`, cùng hồ sơ, model và mức suy luận đã duyệt, nên
số phiên và số bước không tăng; hạn tăng 60 giây. Chữ của nó chỉ được đọc qua dấu `ADVICE:`; một dòng VERDICT ở đó bị bỏ
qua, và bước không vào `log`. Lượt soát cuối trên đúng đầu nhánh, `check` và `finish` vẫn bắt buộc.

| Lúc | Ghi gì (dưới `PRIVATE/<chuỗi>.d`, trong khoá chuỗi) | Sập ngay sau đó |
| --- | --- | --- |
| `implement-N` hết | `settled-implement-N.json`, chỉ khi nhóm tiến trình đã hết và cgroup của unit **đọc được** và chỉ còn cổng | không có biên nhận thì `ask` từ chối |
| `ask` | sổ hỏi đáp `create`, `ask`; checkpoint `create` với hai bước `advice-N` (đọc), `implement-(N+1)` (ghi), `generation` 1; `settle`; `begin(advice-N)` | gọi lại y hệt đi tiếp và trả cùng biên nhận |
| `advise` | `complete(advice-N)` (worktree phải y nguyên), rồi `advise` | như trên; chữ khác thì từ chối |
| `implement-(N+1)` bắt đầu | dấu bước; `consume`; `begin(implement-(N+1))` | bước không chạy lần hai; chuỗi dừng ở đó |
| `implement-(N+1)` hết | biên nhận, rồi `complete` | thiếu biên nhận hay bước còn `started`: mọi phiên người làm sau, `snapshot` và `check` bị từ chối |
| `finish` | `finalized_at` trong sổ run, trước; rồi mới giành khoá chuỗi và xác nhận bằng chứng | run đã chốt dở: không phiên nào bắt đầu được nữa |

`implement-N` không phải một bước của checkpoint: nó xong trước khi checkpoint mở, và biên nhận là bằng chứng của nó. Vì
vậy không cần `interrupt`, `generation` không tăng, và không có chấp thuận nào phải dựng lên. Hai chỗ của AB-QA1 được nới,
chỉ cho `AGENT_ADVICE`: `settle` nhận `generation` bằng lúc hỏi khi vân tay worktree vẫn đúng như lúc hỏi; `consume` nhận
`authorization=None` khi attempt nối tiếp thuộc cùng run. `OWNER_INPUT` và `PLAN_APPROVAL` giữ nguyên luật.

- **Danh tính.** Header của hai việc chỉ có mã run, bước và chữ; khoá lạ (vai, attempt, chấp thuận) làm cả lời gọi bị từ
  chối. Vai, attempt, chuỗi, `generation` và các digest do cổng đặt từ sổ run, biên nhận và worktree. Câu trả lời mang mã
  yêu cầu, mã thông điệp, `reply_to`, các digest và `cursor` (`seq` của sổ), và giống hệt khi gọi lại.
- **Chủ sở hữu.** `NEEDS_INPUT` hay đoạn báo xung đột chính sách trong cùng câu trả lời luôn thắng. Câu hỏi có từ thuộc
  chủ sở hữu (gộp, deploy, chi phí, quyền…) thì không agent nào được hỏi: run dừng ở `escalated:needs_input` như thường.
  Phép dò từ rộng có chủ ý, nên một câu kỹ thuật có chữ `production` cũng dừng run.
- **Dừng khi không chứng minh được.** Không có biên nhận, worktree còn tệp chưa commit, worktree đổi lúc đang hỏi, HEAD
  không phải đầu nhánh, câu trả lời không có đoạn `ADVICE:`, có bí mật hay sổ hỏng: run dừng ở `escalated:advice_parked`,
  không chạy lệnh kiểm, giữ worktree và commit. Có khôi phục được không thì xem mục sau. Bước người soát hết
  hạn vẫn là `escalated:step_timeout`: câu hỏi nằm trong sổ, không gửi thẳng cho phiên nào.
- **Không soát, không kiểm, không duyệt trên một phiên chưa chắc đã dừng.** Áp cho mọi phiên của run `advice`, có hỏi hay
  không. Phiên đã có dấu bước mà không có biên nhận (việc quét bị bỏ qua, nhóm còn sống, ghi hỏng, cổng chết giữa phiên),
  hay checkpoint còn dở, thì `advisory.pending` làm cổng từ chối `claude`, `snapshot` và `check`. Kịch bản dừng ở
  `escalated:advice_parked` mà không gọi người soát. Bằng chứng mất sau lượt soát cuối: `check` bị từ chối thì ra
  `escalated:check_failed`; `finish` vẫn chốt, luôn giữ worktree và trả `writer_settled: false`, thì ra
  `escalated:unverified`. `NEEDS_INPUT` của người làm không đổi, vì nó dừng run trước mọi việc này. Run không có
  `advice` không có phép kiểm này, trừ run khôi phục (AB-QA2B).
- **Nhìn thấy tệp chưa phải bằng chứng.** Fsync thư mục có thể hỏng ngay sau `os.replace`: biên nhận hay sổ `completed`
  mới đã đọc được, nhưng mất điện thì vẫn mất. Nên mỗi lần dựa vào biên nhận hay hai sổ, cổng fsync lại, trong khoá chuỗi,
  đúng các byte vừa kiểm (so digest) và mọi thư mục từ đó lên tới STATE. Có một lần hỏng thì từ chối với mã `not_durable`,
  đi đúng các đường dừng ở trên. Lỗi đã qua thì lần xác nhận sau thành công và run đi tiếp trên đúng các byte đó, không ghi
  lại gì. Riêng biên nhận của phiên nối tiếp hỏng thì checkpoint còn `started`, và run vẫn dừng dù đĩa đã khoẻ lại. Cổng
  cũng đòi hai sổ khớp attempt và digest của biên nhận.
- **Không ai chen được vào giữa lần xác nhận cuối và lúc chốt.** `finish` ghi `finalized_at` trước khi giành khoá chuỗi
  (tối đa 5 giây) và xác nhận. Phiên đang chờ khoá đọc lại sổ run sau khi giành được, nên bị từ chối. Không giành được khoá
  thì `writer_settled: false`.
- **Người soát chỉ thấy commit.** Phần chưa commit không tới được bản để soát, nên worktree dở thì không hỏi.

Giới hạn: fsync lại thành công là mức chứng minh mà kernel và hệ tệp cho; đĩa nói dối về việc đã ghi thì không thấy được.
Cổng không biết lời khuyên có thật do Codex viết không, phần đó tin kịch bản trong hộp như mọi việc khác.
Người làm `host` cùng UID nên sửa được sổ và biên nhận, và rời được cgroup (`threat-model.md`). Triển khai phải cài kịch
bản, `hostexec` và gateway cùng lúc.

- Chuyển bước là code: biểu thức chính quy trên dòng `VERDICT` cuối cùng và một bộ đếm. Không có mô hình
  thứ ba làm trọng tài.
- Hai agent đồng ý chưa phải bằng chứng: phải thêm `check_cmd` trả 0 trên đúng commit đã soát, do kịch bản chạy. Và cả hai cộng lại
  vẫn chưa thay người xem diff: run `poc1-r2` được duyệt với 4 tệp `.pyc` nằm trong commit.
- Tiêu chí nằm trong input; CAO ghi input vào sổ và băm vào `plan_id`, nên không đổi được giữa chừng.
- Chạy trong `cao-server`, không cần trình duyệt mở. Mỗi bước có hạn `step_timeout`; quá hạn thì kịch bản đóng terminal của bước và dừng với `escalated:step_timeout`.
- Ngân sách token: **không đo được** khi chạy bằng gói thuê bao qua giao diện tmux. Giới hạn thay thế là
  số vòng nhân hạn mỗi bước.

### Khôi phục một lượt hỏi bị ngắt (AB-QA2B)

Chỉ cho lượt hỏi kỹ thuật ở trên, chỉ `host`. Run cũ không bao giờ chạy lại: `resume` của CAO chạy kịch bản từ đầu, nên
không được dùng. Thứ đi tiếp là một run **mới** của cùng chuỗi, trong đúng worktree đã ghim, bằng một kế hoạch chủ sở hữu
duyệt qua đường duyệt hiện có. Mục tiêu, tiêu chí, model, mức suy luận, số vòng và mức giao lấy nguyên của run đầu.

`get_workflow_status` của một run `host` đã dừng, thuộc chuỗi có `advice`, có thêm `advice_resume`: `can_continue`,
`state`, `reason` (mã), `note`, `continue_run`. Nó chỉ đọc. Đi tiếp bằng
`start_workflow(workspace, continue_run, resume_advice=true)`, không kèm câu trả lời nào.

| `state` | Đã lưu | Run khôi phục làm gì | Lượt duyệt |
| --- | --- | --- | --- |
| `pending` | câu hỏi | `recover` ngắt attempt đọc cũ, bước `advice-N` hỏi lại người soát, `advise`, rồi dừng ở `escalated:advice_parked` với `advice.state` = `answered`. Không phiên người làm nào mở được | cho việc hỏi lại; chủ sở hữu chưa thấy câu trả lời |
| `resolved` | câu hỏi và lời khuyên | `recover` (chỉ đọc), `implement-(N+1)`, `review-(N+1)`, các vòng còn lại, `check`, `finish` | cho đúng một attempt, với đúng lời khuyên in trong kế hoạch |

**Vì sao `pending` cần hai lượt duyệt.** Sổ hỏi đáp đòi chấp thuận `continue` gắn với đúng digest của attempt nối tiếp, mà
digest đó gồm digest câu trả lời. Lúc duyệt lần đầu chưa có câu trả lời, nên lượt duyệt đó không dùng lại được cho nó.

**Attempt được duyệt.** Khi `resolved`, gateway đặt sẵn mã run và mã attempt lúc lập kế hoạch; cả `linked` nằm trong input
`advice_resume`, nên nằm trong mã kế hoạch CAO. Lúc tiêu lượt duyệt, gateway đọc lại lượt hỏi trong khoá chuỗi, so với thứ
đã duyệt, rồi ghi vào sổ run bản `{authorization_id: plan_ref, source, question_digest, action: continue, content_digest}`.
`source` là đường duyệt thật (`approved_via` trong tệp chờ); không rõ đường duyệt thì từ chối. Luật của `question_router`
và `checkpoint` không đổi.

**Hai `generation`.** Của sổ hỏi đáp là generation của phiên **đã hỏi**: phiên đó tự kết thúc, không bị ngắt, nên giữ 1 và
`linked` mang đúng số đó. Của checkpoint tăng một mỗi lần một attempt **đọc** bị ngắt; `begin` so nó bằng `expect`. Bằng
chứng ngắt là dòng sổ run đã chốt (`finalized_at`): cổng không nhận gì của run đó nữa. Đó không phải bằng chứng tiến trình
người soát cũ đã chết; nó chỉ đọc, và câu trả lời muộn của nó bị từ chối.

**Đúng một lần.** Run khôi phục để dấu bước và biên nhận ở thư mục của **chuỗi**, nên `propose`, `implement-1..N` không mở
lại được và `implement-(N+1)` có nhiều nhất một phiên trên cả chuỗi. Run khôi phục chết trước dấu đó thì khôi phục lại
được, bằng kế hoạch và attempt mới; chết sau đó thì không.
Khi hai sổ nói người nối tiếp đã xong (AB-QA2B-R1), run khôi phục chỉ mở `implement-k` với `k > N+1`, trong số vòng đã
duyệt và chưa có biên nhận, kể cả khi dấu bước đã mất: `propose`, `implement-1..N` bị từ chối (`wrong_step`), bước đã có
biên nhận bị từ chối (`writer_claimed`). Bước sau mất cả dấu lẫn biên nhận thì không còn gì để nhận ra; không thêm sổ mới.

**Mất bằng chứng sau khi duyệt.** Run khôi phục có bản ghim, nên lượt hỏi chắc chắn đã có. Thư mục hai sổ mất, hay sổ không
còn lượt hỏi đó, thì cổng từ chối mọi phiên, `snapshot` và `check` (`evidence_lost`) và không đặt dấu bước. Mất trước người
làm: bước đó bị từ chối và run hỏng, như mọi lần cổng không cho mở phiên. Mất khi người làm đang chạy: run dừng ở
`escalated:advice_parked`, không soát, không kiểm. Cả hai lần worktree và commit đều được giữ. Run không có bản ghim (run đầu của
chuỗi) thì không phân biệt được mất cả hai sổ với chưa từng hỏi: chỗ đó giữ nguyên như AB-QA2A.

**Từ chối, giữ nguyên worktree, commit và hai sổ** (`reason`):

| Mã | Nghĩa |
| --- | --- |
| `not_closed`, `busy`, `superseded` | run chưa chốt; chuỗi đang bị giữ; đã có run sau trong chuỗi |
| `not_enabled`, `no_question`, `other_continuation` | không có lượt hỏi, hay một lượt nối tiếp thường đã làm việc ở đây |
| `evidence_lost` | đã có run khôi phục được duyệt cho lượt hỏi này, mà sổ của nó không còn |
| `writer_claimed` | `implement-(N+1)` đã có dấu bước, hay lời khuyên đã được nhận: có thể đã có tác dụng phụ |
| `question_incomplete`, `advice_incomplete` | cổng chết giữa hai sổ; ở `advise` thì chữ trả lời đã mất |
| `not_settled`, `not_durable` | thiếu biên nhận phiên người làm; không fsync lại được |
| `tree_changed`, `tree_unknown`, `plan_changed`, mã khác | worktree, kế hoạch hay sổ không còn đúng như lúc hỏi |

**Giới hạn.** Không khôi phục người làm bị ngắt giữa phiên hay đã có dấu bước; việc đó là một bước sau. Phiên nối tiếp
không có kế hoạch và nhận xét cũ của run đầu, nó đọc lại commit; lượt soát cuối vẫn bắt buộc. Lệnh kiểm lấy từ cấu hình
hiện tại, như mọi lượt nối tiếp. Mới thử với CAO, agent và cgroup giả. Cần cài lại workflow `review_loop` và khởi động lại
gateway cùng cổng thì mới có hiệu lực: CAO từ chối input nó chưa biết.

## Mặt công cụ cho ChatGPT (`src/agent_bridge/gateway.py`)

Mười lăm công cụ (mười một theo mục 7 của quyết định, thêm bốn cho việc đăng ký, xem, tắt và sửa workspace). Số đo: `docs/poc-results.md`, mục "Phase 2". Chặng 1 từng thêm
`approve_plan` (duyệt bằng mã sáu số do ChatGPT chuyển); ngày 11/12/2026 ChatGPT từ chối chuyển mã, nên từ 12/12/2026
công cụ đó bị bỏ và Linh duyệt bằng nút Telegram hoặc ở terminal.

| Công cụ | Dựa trên |
|---|---|
| `list_workspaces` | danh sách cho phép của gateway (không phải của CAO), cộng sổ đăng ký và tên các profile đăng ký |
| `register_workspace` | không qua CAO: `registry.py` kiểm tham số, ghim commit và nội dung profile vào một kế hoạch chờ; đã duyệt thì clone vào chỗ tạm, chuyển vào chỗ, ghi sổ sau cùng |
| `get_workspace_status` | sổ đăng ký, tệp chờ duyệt, và danh sách mục mà hộp đang chạy đã nạp (`run/loaded-workspaces.json`, `box.py` ghi) |
| `disable_workspace` | không qua CAO: ghi `disabled_at` vào mục, bỏ kế hoạch chờ của workspace, rồi chờ `ask_agent` đang mở dở xong |
| `update_workspace` | `registry.py`: kế hoạch ghim bản sổ và đích chính xác, chỉ nút Telegram duyệt được; hỏi CAO run nào đang chạy, và `GET /sessions/{tên}/terminals` trước khi đổi checkout |
| `start_workflow` | `POST /workflows/runs:submit` với kịch bản **cố định** `review_loop`; `check_cmd` và hạn mỗi bước lấy từ cấu hình workspace, không nhận từ ChatGPT; một run một lúc. Ở `host` thêm `deliver` (`branch`, `pr`, `merge`; không vượt `max_deliver`, bỏ trống thì lấy `max_deliver`), và câu trả lời có `plan_hint` khi chữ của việc có vẻ đòi thứ mức đó không cho (chỉ dò mẫu chữ, không chặn) |
| `get_workflow_status`, `get_workflow_result` | `GET /workflows/runs/{id}`, cộng `~/results/<id>.json` do kịch bản ghi; run bị huỷ không có tệp kết quả. Ở `host`, bước người làm hết hạn không có `screen_tail` (chỉ `screen_note`): không công cụ nào của gateway trả màn hình người làm (nó vẫn có thể tới OpenAI qua người soát, xem mô hình đe doạ); đọc ở máy bằng `gateway screen`. Kết quả `host` có `violations`, kèm `warning` khi thấy vi phạm; ở mức `merge` thêm `result.merge` và khi nối tiếp được thì `merge_note` |
| `get_agent_conversation` | `…/steps/{step}/transcript` (chưa có thì `…/screen` của terminal còn mở), hoặc câu trả lời mới nhất của một cuộc hỏi-đáp; gateway tự cắt trang 12.000 ký tự |
| `cancel_workflow` | `POST …/cancel`, chỉ khi run đang chạy |
| `get_git_diff`, `read_workspace_file` | gateway đọc repo **trong một sandbox** chỉ thấy đúng workspace đó (chỉ đọc), không mạng. Ở `box`, `get_git_diff` không kèm `base`/`head` đọc `HEAD~1..HEAD` (mặc định cũ, khôi phục ở chặng 2). Ở `host` phải kèm `repo`; sandbox chỉ thấy thư mục `.git` của repo thật (chỉ đọc, không cây làm việc), nên chỉ thứ đã commit đọc được; ref chỉ nhận `origin/main`, `agent/<mã run>` của workspace, commit gốc trong sổ, và SHA đầy đủ là tổ tiên của chúng (không `~`, `^`, `@{}`, không `refs/stash` hay nhánh khác của Linh) |
| `get_execution_evidence` | `~/results/<id>.json` (mã thoát của lệnh kiểm, verdict kèm commit) + `run/egress.log` trong khoảng giờ của run. Ở `host` không có nhật ký đường ra; thay vào đó là sổ việc của cổng, `github_writes_seen`, và `commands` (500 lần gọi công cụ cuối của người làm, tự khai, che bí mật cố hết sức) |
| `ask_agent`, `send_agent_message` | `POST /sessions`, `POST /terminals/{id}/input` với profile chỉ đọc `codex_reviewer`; chỉ tới được phiên do `ask_agent` mở, không tới terminal của workflow. Trên workspace `host` bị từ chối ở chặng 2 |

Không đưa ra: chạy lệnh tuỳ ý, thư mục tuỳ ý, cài profile, tạo/sửa kịch bản, **duyệt kế hoạch** (chỉ người duyệt,
bằng nút Telegram hoặc ở máy), bộ công cụ của `cao-ops-mcp`. Mọi công cụ trả lời ngay (hạn 120 giây của tunnel).

Luật của lớp này:

- **Cấu hình** ở `~/.local/share/chalicelab-agent-bridge/gateway.json`:
  `{"workspaces": {"<tên>": {"write": true, "check_cmd": "…", "step_timeout": 900}}}`. Thiếu tệp thì mọi
  công cụ từ chối. Thiếu `"write": true` thì workspace chỉ đọc được, không chạy workflow.
- **Workspace đăng ký** nằm ở sổ riêng `gateway/registry/workspaces.json` (ghi nguyên tử; hộp không thấy); `gateway.json`
  vẫn chỉ do Linh ghi và thắng khi trùng tên. Mỗi mục có một mã; `box.py up` đọc sổ TRƯỚC khi dựng mount rồi ghi các mã đã
  nạp vào `run/`, nên mục đăng ký trong lúc hộp chạy hay đang dựng là `restart_required` tới lần khởi động sau. Kế hoạch
  đăng ký dùng chung tệp chờ, khoá, nút và lệnh duyệt với kế hoạch run, nhưng `approve_ref` không gọi CAO.
- **Tắt và sửa workspace đăng ký.** Thứ tự khoá: khoá đăng ký (không chờ) → khoá mở hỏi-đáp (`registry/asks/`) → `_START`
  → khoá tệp chờ. `disable_workspace` và lần ghi của `update_workspace` nằm trong hai khoá cuối, là hai khoá mà
  `start_workflow` giữ khi nộp và kiểm lại ở đầu, nên lượt tắt hay sửa xong giữa một lời gọi luôn thắng. `ask_agent` giữ
  khoá hỏi-đáp từ phép kiểm sẵn sàng tới lúc gửi câu hỏi, kiểm lại trước khi tạo phiên và trước khi gửi, và đóng phiên vừa
  tạo nếu bị từ chối. `send_agent_message` cũng giữ khoá đó từ lúc xem phiên còn mở tới lúc gửi, nên không câu nào lọt
  giữa lúc `update_workspace` xem phiên có rảnh và lúc đóng nó. CAO còn báo trạng thái của lượt trước sau khi nhận câu
  hỏi, bao lâu cũng vậy, nên phiên chỉ bị đóng khi trạng thái `completed` có được SAU lần gửi gần nhất:
  `status_generation` của terminal lớn hơn `dispatch_boundary` CAO trả cho lần gửi ấy (ghi ở `asks/sent`). Lần gửi không
  có mốc (lời gọi hỏng giữa chừng) thì không đóng; gửi tiếp một câu hay mở cuộc hỏi-đáp mới là lối ra. Đổi nhánh: clone
  vào `staging/` ngoài khoá; trong khoá thì ghi `updating`, chuyển checkout cũ sang `retired/`, chuyển bản mới vào, ghi
  mục cuối (mã mới, nên `restart_required`). Hỏng ở đâu cũng trở lại bằng đổi tên; máy tắt giữa chừng thì `updating` giữ
  mục ở `unavailable`.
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
  được MCP với 15 công cụ, không chạm được `cao.sock`. Không có cổng TCP nào nghe, nên không cần Bearer.
  Approver cũng chạy ngoài hộp (nó giữ token bot, gọi `api.telegram.org`, và gọi GitHub bằng `gh` cho mức `merge`);
  nó chỉ gọi ra, không mở cổng nào.

Đã biết: `ask_agent` chỉ có Codex (Claude chưa có profile chỉ đọc), và profile reviewer luôn thêm một dòng
`VERDICT` vào cuối câu trả lời, kể cả khi chỉ được hỏi một câu.

## Xem trước chính sách phê duyệt (`src/agent_bridge/policy.py`, AB-AUTO-1)

`python -m agent_bridge.gateway policy-preview <plan_ref> <grant.json>` trả lời một câu: kế hoạch đang chờ này có nằm trọn
trong phạm vi mà grant nêu không. Nó **không duyệt và không chạy gì**: không mã nào của `start_workflow`, `approve_ref` hay
approver đọc kết quả. Chỉ người ở máy gọi được; không có công cụ MCP mới.

**Một lượt duyệt hiện đã gồm những gì.** Duyệt một kế hoạch là duyệt mọi bước của đúng kế hoạch đó: `propose`,
`review-proposal`, mọi cặp `implement-n`/`review-n` tới `max_rounds`, lệnh kiểm cuối. Các vòng sửa không hỏi lại. Việc hỏi
lặp chỉ có khi nộp kế hoạch **mới**: nối tiếp, chạy lại, hay kế hoạch hết hạn 30 phút. Preview nhắm vào chỗ đó, nhưng ở bước
này chỉ nói, chưa bớt lượt duyệt nào.

**Đầu vào.** Grant là tệp JSON người gọi đưa (khuôn: `policy.check_grant`; thừa, thiếu hay lặp khoá là hỏng): `version`,
`revision`, `digest`, nguồn gốc chủ sở hữu, hạn, `revoked_at`; việc (`id`, digest mục tiêu, tiêu chí, các quyết định,
chuỗi); workspace; từng repo (đường dẫn, digest URL origin, commit gốc); mức giao, hành động, `classification`; bốn vân
tay; các cặp [model, mức] của người làm và người soát; ngân sách cộng dồn. Không có kho grant và không lệnh nào tạo grant.
Khoá lặp và NaN cũng là hỏng ở tệp chờ, ở chữ JSON nằm trong input (`repos`, `checks`, `decisions`, `state_pin`) và ở dòng
sổ run, dù giá trị cuối có khớp grant. Mọi thứ còn lại đọc từ máy ngay lúc gọi:

| Thứ | Nguồn | Không đọc được hay khác thì |
| --- | --- | --- |
| Kế hoạch | tệp chờ của gateway; input lạ là hỏng | `plan_malformed`, `plan_unsupported`, `plan_expired` |
| Repo, run mới | `git ls-remote origin`: `main` phải còn đúng commit gốc của kế hoạch. Không fetch | `repo_state_unknown`, `repo_state_changed` |
| Repo, nối tiếp | worktree của chuỗi, đọc lại và so với `state_pin` như `start_workflow` làm | như trên |
| Vân tay | `profiles` (kho agent-store), `tools` (phần đầu hai profile sẽ dùng), `workflow` (kịch bản đã cài), `capabilities` (cấu hình workspace) | `fingerprint_unknown`, `fingerprint_mismatch` |
| Mức đã dùng | sổ run: cùng chuỗi, hay cùng nguyên văn mục tiêu và tiêu chí; mỗi run tính ở mức dài nhất. Mỗi dòng `host` của workspace được kiểm kiểu và khoảng trước khi cộng; một dòng sai dạng là không biết đã dùng bao nhiêu. Dòng chỉ được bỏ qua như run của box khi không có payload `host`, mọi `mode` đang có là `box` và mọi khoá của `inputs` là khoá một run box ghi (danh sách đóng; khoá host hay khoá lạ thì không bỏ qua) | `usage_unknown`, `budget_exceeded` |

**Hành động gắn vào kế hoạch thế nào.** Input của kế hoạch chỉ có kiểu ở vài chỗ:

- `deliver`, `checks`, `continue_of`, `advice` cho ra hành động có kiểu. Mọi quyền mà mức giao mở (`pr`: push nhánh run, PR,
  bình luận, issue, bảng dự án) đều phải có trong `actions` của grant, dù kế hoạch có dùng hay không.
- Chữ của mục tiêu, tiêu chí, quyết định và lệnh kiểm có thể đòi bất cứ gì. Không suy được, và không dò từ khoá (`plan_hint`
  không tham gia). Chúng là **chưa xác định** (`action_scope_undetermined`), trừ khi grant mang `classification`: danh sách đủ
  mọi hành động của đúng đoạn chữ đó, gắn bằng `effects_digest`. `actions` lành tính không thay được phép phân loại này; đổi
  một chữ hay một lệnh kiểm là lại chưa xác định.
- `merge`, push nhánh mặc định, deploy, release, production, cloud, bí mật, giao dịch thật, đổi quyền, duyệt kế hoạch, và mức
  giao `merge` luôn bị từ chối, kể cả khi grant liệt kê.

**Kết quả** là JSON: `eligible_for_policy`; mọi `reasons` (`code`, `detail`) theo thứ tự cố định; `revision` và digest của
grant; số đo thật (`observed`); ngân sách. Luôn có `provenance_verified: false`, `requires_existing_approval: true`,
`authorizes_run: false`. Không in nonce hay mã kế hoạch của CAO. Mã thoát 0 nghĩa là "đã tính xong", kể cả khi không đủ điều
kiện; đừng nối nó vào lệnh duyệt.

**Không làm được.**

- Không xác thực grant: ai ghi được tệp thì viết được grant, `classification` cũng vậy. Kết quả chỉ đúng bằng tệp đó.
- Không biết người làm sẽ thật sự làm gì. Ở `host` nó có mọi công cụ bằng tài khoản của chủ máy (`docs/threat-model.md`).
- Không đo được test người làm tự chạy; `test_seconds` chỉ là hạn các lệnh kiểm đã cấu hình.
- `profiles` hẹp hơn digest của CAO (CAO gồm cả profile có sẵn và tệp nó cài cho từng CLI). Lượt duyệt của CAO vẫn bắt phần đó.
- Là ảnh chụp một lúc: máy đổi ngay sau đó thì không hay. Không xét run đang chạy, khoảng nghỉ hay `finish` còn nợ;
  `start_workflow` vẫn tự kiểm những thứ đó.
- Chỉ `host`. Box, kế hoạch đăng ký hay sửa workspace, và `advice_resume` (chủ sở hữu phải đọc đúng lời khuyên) luôn bị từ
  chối.

## Những gì cố ý không làm

Không fork CAO. Không dashboard hay khung chat riêng. Không thêm khung điều phối khác. SaaS nhắn tin duy nhất là
bot Telegram dùng để duyệt kế hoạch (từ 12/12/2026) và bấm gộp (từ chặng 4); nó chỉ mang nút Duyệt/Từ chối và Gộp/Không
gộp, không mang lệnh nào tới agent. Không khoá API trả tiền. Không tự động merge (không bấm thì không gộp), deploy. Ở `box`, hộp không có đường nào để push, merge hay deploy. Ở
`host`, mức `pr` và `merge` cho người làm push nhánh của run và mở PR; không merge là lời dặn cộng phép kiểm lúc chốt, và cầu nối
không xét từng lệnh của người làm (`docs/threat-model.md`).

## Checkpoint của một chuỗi bước (`src/agent_bridge/checkpoint.py`, AB-2A)

Người gọi duy nhất là lượt hỏi kỹ thuật (`advisory.py`, AB-QA2A). Chưa có chạy tiếp (resume) một bước bị ngắt trên run
thật và chưa tự đổi agent hay model khi một bên hết hạn mức. Chặn tiến trình cũ thật sự thuộc PR sau.

- **Sổ.** Người gọi đưa một thư mục riêng, ngoài mọi checkout. Mỗi chuỗi có `<root>/<chain>/ledger.json` (có `version`,
  nguồn sự thật duy nhất) và `HANDOFF.md`. Ghi dưới `flock`: tệp tạm, fsync, `os.replace`, fsync thư mục. Sổ hỏng, lạ
  phiên bản, quá cỡ, là symlink hay không khớp luật chuyển trạng thái thì bị từ chối và giữ nguyên.
- **Bước.** `create` ghim băm kế hoạch đã duyệt, thứ tự bước (`read` hay `write`) và vân tay worktree ban đầu. `begin`
  ghi trước khi làm; mỗi lúc một attempt; bước đã `complete` không chạy lại, dù run, provider hay model nào hỏi.
  `interrupt` tăng `generation`, nên chủ cũ không ghi được kết quả nữa.
- **Làm tiếp.** Bước đọc bị ngắt làm lại được khi worktree còn y nguyên. Bước ghi bị ngắt giữ cả `before` lẫn `partial`
  và chỉ đi tiếp từ `partial`, với một chấp thuận dùng một lần gắn đúng attempt, kế hoạch và vân tay đó. Worktree khác
  lần ghi sổ gần nhất thì chuỗi dừng; chưa có cách lấy lại mốc, phải mở chuỗi mới.
- **Vân tay** chỉ đọc: HEAD, nhánh, index, và byte, đích symlink, bit quyền của mọi mục không bị ignore. Phần không đọc
  hay không biểu diễn được (tệp không mở được, submodule, repo lồng, `index.lock`, merge dở, cây đang đổi) là UNKNOWN
  và chặn làm tiếp.
- **`HANDOFF.md`** dựng từ sổ, đã che bí mật, không chương trình nào đọc lại để quyết định. Ghi nó hỏng thì sổ vẫn đúng;
  `regenerate` dựng lại.

Không bảo đảm: tệp bị ignore và tác động ngoài worktree (push, API, cơ sở dữ liệu) không được theo dõi. Vân tay không
phải bản sao: phần dở chỉ nằm trong worktree. Bằng chứng tiến trình đã dừng và chấp thuận là do người gọi đưa; thư viện
chỉ kiểm hình dạng và việc chúng gắn đúng attempt. Phép che bí mật nhận dạng theo mẫu, nên phạm vi đưa vào không được
chứa bí mật.

## Sổ hỏi đáp của một chuỗi (`src/agent_bridge/question_router.py`, AB-QA1)

Người gọi duy nhất là lượt hỏi kỹ thuật (`advisory.py`, AB-QA2A), và chỉ cho `AGENT_ADVICE`. Đường `needs_input` và nút
Duyệt trên Telegram không đi qua sổ này; nối chúng là AB-QA2B. Sổ là `<root>/<chain>/questions.json`, có `version`, để và khoá như sổ checkpoint, và là nguồn
sự thật duy nhất: metadata của CAO (terminal còn hay mất, có báo "needs you" hay không) không quyết định gì.

| Loại | Khi nào | Ai trả lời |
| --- | --- | --- |
| `AGENT_ADVICE` | người gọi đặt `topic="technical"` và một vai có trong `advice_roles` của kế hoạch | đúng vai đó, qua `advise` |
| `OWNER_INPUT` | mọi thứ còn lại: mơ hồ, yêu cầu, phạm vi, quyền, chi phí, gộp, deploy | chủ sở hữu, `owner_decide("answer")` |
| `PLAN_APPROVAL` | chỉ qua `open_plan` | chủ sở hữu, `owner_decide("approve")` cho đúng digest bản mới nhất |

- **Trả lời khác với duyệt.** Lời khuyên luôn ghi tác giả là agent, vai và nguồn, và không bao giờ thành câu trả lời hay
  phê duyệt của chủ sở hữu. Quyết định của chủ sở hữu cần bản ghi của đường duyệt hiện có, gắn đúng câu hỏi, việc và nội
  dung. Chữ của agent không chọn loại hay vai; phép dò từ chỉ đẩy câu hỏi về phía chủ sở hữu.
- **Plan Mode.** `propose` và `feedback` thêm các bản có số và digest cố định. Chúng chỉ là chữ trong sổ: không ghi repo,
  không cấp quyền. Duyệt xong thì không thêm bản nào nữa.
- **Đi tiếp một lần.** `waiting` thành `resolved`, `rejected` hay `expired`. `consume` chỉ nhận một attempt nối tiếp, khớp
  chuỗi, attempt đã hỏi, generation, digest kế hoạch, vân tay checkpoint và câu trả lời, kèm chấp thuận "continue" cho
  đúng attempt đó (lời khuyên kỹ thuật đi tiếp trong cùng run thì không cần). Nó không khởi chạy gì: `checkpoint.begin` vẫn tự chụp worktree và tự đòi chấp thuận.
- **Trả lại compute.** Chỉ sau `settle`, tức là khi đã có bằng chứng tiến trình dừng. Lúc đó chỉ CPU và bộ nhớ được trả:
  worktree, checkpoint và rào chắn tác động ngoài vẫn thuộc chuỗi đang đỗ.
- **`host` và `box`.** Mỗi chuỗi `host` có sổ riêng, nên câu hỏi của A còn nguyên khi terminal đóng hay B chạy. Trên `box`
  các chuỗi dùng chung checkout, nên chuỗi mới hơn vẫn được bỏ dở câu hỏi đang mở (`abandon`) như hiện nay; `host` từ
  chối lời gọi đó.
- **Bí mật.** Trong câu hỏi thì bị che, để câu hỏi không mất; trong câu trả lời, đề xuất hay góp ý thì bị từ chối, vì che
  sẽ đổi chính thứ được duyệt. Phép nhận dạng theo mẫu, nên có thể sót.

Không bảo đảm: thư viện không xác thực người hay agent, không biết tiến trình đã dừng thật chưa, và tin vai, chấp thuận
cùng bằng chứng do người gọi đưa. Câu trả lời đã có mà worktree đổi thì không đi tiếp được; phải mở chuỗi mới.

## Sổ giữ chỗ và hàng chờ nhận nhiều workflow (`src/agent_bridge/admission.py`, AB-PAR-1)

**Chưa nối vào đâu.** Chỉ `delivery_ledger.py` (AB-PAR-2E) và `gated_delivery.py` (AB-PAR-2H), cũng chưa nối, đọc nó; gateway vẫn cho đúng một run một lúc. Module chỉ đọc và ghi sổ của nó: không
gọi CAO, không đo máy, không duyệt và không tiêu lượt duyệt. Chạy song song chỉ được bật sau các bước PAR-2 ở cuối mục.

### Hiện nay (đọc mã ở `273b7b6`)

| Chỗ | Việc nó làm | Hệ quả cho chạy song song |
| --- | --- | --- |
| `gateway._busy_in_lock` (`gateway.py:1473`) | CAO liệt kê một run `running`, hay một dòng sổ `host` còn mở, thì từ chối. `_start_host` gọi ở dòng 2366, trong `_START` và `runs.lock(PENDING)` (2328). `_cooldown` (556) cũng tính chung mọi workspace | **giữ nguyên** |
| Lượt duyệt | `approve_ref` (2465) đánh dấu tệp chờ; `_start_host` xoá tệp (2369) TRƯỚC khi nộp (2383). Hạn 30 phút (`runs.PENDING_TTL`) | một lượt duyệt mua tối đa một run; xếp hàng lâu thì phải duyệt lại |
| Nộp không rõ kết quả | chỉ 403 và 409 là "không nhận" (2389); còn lại ghi `submit_unknown` (2398), và dòng đó thành đã chốt nên `book_running` không còn tính | cần trạng thái giữ chỗ `uncertain` |
| Một repo ở hai workspace | `_ack_gate` (2095) so đường dẫn thật, nhưng chỉ với run đã chốt còn phải xem | hôm nay chỉ cổng một-run chặn hai run sống trên một repo |
| Bản soát | `hostexec.snapshot` (`hostexec.py:442`) đổi chỗ vào một `review/` của workspace và dời mọi thứ khác đi | hai run cùng workspace ghi đè nhau |
| Scratch PAR-0 | `scratch.allocate` (`scratch.py:158`) đo chỗ trống, không giữ; thư mục giữ lại vẫn chiếm đĩa | hai run có thể cùng qua một phép đo |
| CAO v2.8.0 | 12 lượt chạy nền mỗi máy chủ (`docs/cao-integration.md`, mục 3) | giới hạn của backend, lấy từ bản chụp; không phải trần của Bridge |

### Sổ

`<root>/admission/admission.json`, mỗi máy một sổ, để và khoá như sổ checkpoint; thêm `checksum` của cả nội dung. `seq` tăng
mỗi lần ghi, `fence` tăng mỗi lần một mục đổi chủ. Sổ mất, hỏng, bị sửa, lạ phiên bản hay tự mâu thuẫn (hai mục giữ cùng
khoá, trạng thái thiếu bằng chứng) thì mọi lời gọi từ chối và tệp giữ nguyên. Chỉ `create` mở sổ, và nơi từng có sổ mà tệp
mất thì nó trả `lost`: người vận hành phải biết chắc không run nào còn sống rồi mới dọn thư mục. Chương trình không bao giờ
tự gọi `create`.

| Từ | Lời gọi | Tới | Cần gì |
| --- | --- | --- | --- |
| | `enqueue` | `queued` | lượt duyệt đúng kế hoạch, còn hạn; ID repo đã biết. Kế hoạch đã có thì trả mục cũ, không ghi |
| `queued` | `admit` | `reserved` | mọi khoá và mọi tài nguyên, trong một lần ghi |
| `queued` | `cancel` | `settled` | không gì; chỉ mục đó |
| `reserved` | `begin_submit` | `submitting` | token; lượt duyệt, ID repo và commit nền kiểm lại trên lần quan sát mới hơn lúc giữ chỗ. Một lần duy nhất |
| `submitting` | `mark_uncertain`, `takeover` | `uncertain` | token, hay fence hiện tại (`takeover`) |
| `submitting`, `uncertain` | `mark_started` | `started` | `accepted` cho đúng `run_id` |
| `reserved` | `settle` | `settled` | `not_submitted` |
| `submitting`, `uncertain` | `settle` | `settled` | `rejected`: câu từ chối của chính lời nộp đó; riêng `uncertain` nhận thêm `absent` |
| `started` | `settle` | `settled` | `finished`: run đã kết thúc và `processes: "gone"` |

`settle` là đường duy nhất nhả chỗ; không hạn giờ nào nhả. `takeover` đổi chủ mục đang giữ chỗ ở mọi trạng thái mà không
nhả gì; token và bằng chứng của fence cũ hết tác dụng. Lượt duyệt hết hạn thì `renew` cho đúng kế hoạch đó; commit nền đổi
thì là kế hoạch mới. Số mục cùng giữ chỗ không có trần viết cứng; `max_active` của `admit` là trần tuỳ chọn của người vận
hành, mặc định không có.

### Hợp đồng chuẩn hoá (người gọi phải đưa đúng)

- **ID repo.** `upstream.repository_id` là `id` GitHub trả cho repo mà `origin` của bản clone đang dẫn tới, sau khi theo
  chuyển hướng đổi tên; `canonical` là tên hiện nay trong cùng câu trả lời. ID không đổi khi repo đổi tên hay chuyển chủ.
  `source`, `digest`, `verified_at` ghi câu trả lời đó tới từ đâu. Chưa biết ID thì `identity_unresolved`, không xếp hàng.
  Không được suy ID từ tên. `origin` và `canonical` là `chủ/tên` chữ thường, không `.git`; chưa chuẩn hoá thì `invalid`.
- **Khoá của một repo** là ID, `origin`, `canonical` và `path`; trùng một cái là đụng. Hai bản clone mang tên cũ và tên mới
  đụng nhau qua ID dù không bên nào biết repo đã đổi tên. Hai ID khác nhau cho cùng một tên là mâu thuẫn, cũng đụng.
- **Đường dẫn** là checkout thật, tuyệt đối, không qua symlink; trùng hay nằm trong nhau là đụng. Bind mount không dò được ở
  đây, nhưng cùng repo thì vẫn đụng qua ID.
- **Workspace** là một khoá riêng vì `review/` dùng chung.
- **Nhu cầu** do người vận hành đặt cho từng loại việc, số nguyên dương: CPU (phần nghìn nhân), bộ nhớ, số tiến trình,
  hạn mức provider; byte và inode cho từng **hệ tệp** (UUID, không phải điểm gắn: hai điểm gắn của một hệ tệp là một khoá),
  cộng phần chừa. Nhiều thư mục trên một hệ tệp thì người gọi cộng lại. Phần chừa lấy số lớn nhất, không cộng dồn.
- **Bản chụp** (`admit`): đọc `seq` của sổ TRƯỚC, đo sau. Số đo là phần còn trống lúc đó, hay ngân sách người vận hành đặt;
  `other_active` là lượt chạy nền của backend KHÔNG thuộc sổ này. Không đo được thì để `null`, không đoán. Quá 30 giây, từ
  tương lai, hay đo trước lần nhả gần nhất thì không nhận mục nào (`snapshot_stale`).
- **Hạn mức provider** là số nguyên theo đơn vị người vận hành chọn, tính theo tài khoản. Không biết thì mục đứng chờ.

Chỗ trống = số đo − toàn bộ nhu cầu của mọi mục đang giữ chỗ − phần chừa. Số đo đã gồm phần các run đó đang dùng, nên phép này
nhận ít hơn mức máy chịu được chứ không nhiều hơn, với điều kiện nhu cầu khai không thấp hơn mức dùng thật.

### Thứ tự và lý do chờ

Vào trước xét trước. Việc không đụng khoá nào thì vượt được mục đang kẹt. Mục chờ khoá hay chờ chỗ giữ ưu tiên trên khoá của
nó, nên việc nhiều repo không bị việc nhỏ chen mãi. Mục thiếu chỗ bị vượt tối đa `max_passes` lần (mặc định 8) bởi việc cùng
cần thứ nó thiếu; sau đó chỗ được để dành. Mục mà chờ cũng không chạy được thì không giữ ưu tiên nào.

| Lý do | Nghĩa | Giữ ưu tiên |
| --- | --- | --- |
| `locked`, `behind_older` | một run, hay một mục cũ hơn đang chờ, giữ khoá đó | có |
| `short`, `kept_for_older` | chưa đủ chỗ; chỗ đang để dành cho mục cũ hơn | có |
| `held_uncertain` | vướng khoá hay chỗ của một run không rõ kết quả: người vận hành phải tìm bằng chứng | không |
| `exceeds_capacity` | lớn hơn cả máy, kể cả khi mọi run trong sổ xong | không |
| `capacity_unknown`, `backend_unknown`, `provider_unknown`, `identity_unknown`, `base_unknown`, `snapshot_stale` | không biết | không |
| `backend_unready`, `provider_unready`, `model_unavailable` | chưa sẵn sàng; không bao giờ tự đổi model hay mức suy luận | không |
| `approval_expired`, `base_changed`, `identity_changed`, `path_changed` | phải duyệt lại, hay lập kế hoạch mới | không |

Không bảo đảm: module không xác thực lượt duyệt, ID repo, số đo hay bằng chứng; chỉ kiểm hình dạng, độ mới và việc chúng khớp
nhau. Ai ghi được thư mục trạng thái thì sửa được sổ. Khôi phục một bản sổ cũ không phát hiện được. Mục đã xong nằm lại để
chặn gửi trùng, nên trần 16 MB chặn tổng lịch sử chứ không chặn số run cùng lúc.

### PAR-2 nối vào thế nào, theo thứ tự

1. **ID repo thật** (phần ghim và đọc lại đã có, xem AB-PAR-2A; chưa xếp hàng gì). Lúc lập kế hoạch, gateway hỏi GitHub (`GET /repos/<chủ>/<tên>`, chỉ đọc, theo chuyển hướng) lấy `id` và
   `full_name` cho từng repo, đưa vào thứ được duyệt; không hỏi được thì không xếp hàng. Trước khi nộp thì hỏi lại.
2. **Bản soát riêng.** `hostexec.snapshot` ghi vào thư mục của từng run thay cho `review/` chung, và người soát chỉ đọc thư mục
   đó. Trước khi xong, workspace vẫn là khoá độc quyền.
3. **Tiến trình và sự kiện.** Mỗi run một cgroup riêng, và sự kiện kết thúc gắn `run_id`, làm nguồn cho
   `processes: "gone"`. Việc lệnh kiểm giao cho docker hay `systemd-run` nằm ngoài cgroup đó (AB-PAR-0), nên phải chặn hay
   theo dõi riêng; không chứng minh được thì run giữ chỗ.
4. **Số đo thật.** Một bộ đo CPU, bộ nhớ, tiến trình, `fstatvfs` theo UUID, lượt chạy nền của CAO, hạn mức provider. Nhu cầu từng
   loại việc đo trước rồi người vận hành đặt. Scratch giữ lại vẫn chiếm đĩa, nên vẫn hiện trong số đo sau khi nhả.
5. **Nối với lượt duyệt hiện có.** Duyệt trên Telegram hay terminal như hôm nay → `enqueue` → `admit` → `begin_submit` →
   `pending_drop` → nộp CAO → `mark_started`; 403, hay 409 của chính lần nộp đầu tiên, là `rejected`; mọi lỗi khác là
   `mark_uncertain`. 409 của một lần nộp lại KHÔNG chứng minh run không chạy. `_busy_in_lock` và `_cooldown` chỉ được
   thay ở bước này, sau một cờ của người vận hành, mặc định tắt.
6. **Thử theo nấc, rồi mới bật.** Hai run rời nhau trên CAO thật; rồi cùng repo khác tên; rồi giết gateway quanh lúc nộp; rồi
   thiếu inode. Mỗi nấc cần người vận hành cho phép. Trước đó cờ luôn tắt.

## ID GitHub ghim vào kế hoạch (`src/agent_bridge/identity.py`, AB-PAR-2A)

Tên repo trên GitHub đổi được và người khác dùng lại được; `id` thì không. Bước này gắn `id` vào đúng kế hoạch được duyệt, để
sổ nhận run sau này phân biệt tên cũ, đổi tên và tên dùng lại. **Không mở chạy song song**: không gọi `admission`, `_busy_in_lock`
và `_cooldown` giữ nguyên.

**Bật.** Khoá gốc `"repo_identity": true` của `gateway.json`. Thiếu hay `false`: không lời gọi GitHub nào thêm, không khoá nào
thêm trong input, `request`, `show` hay sổ run. Kiểu khác thì gateway không khởi động và kế hoạch `host` bị từ chối. Run `box`
không liên quan.

**Nguồn.** Tên lấy từ `origin` của checkout đã cấu hình (`rundir.origin_target`: `git remote get-url --all` và `--push --all`
phải cho đúng một địa chỉ fetch và đúng một địa chỉ push, cùng một repo GitHub, không thì không có kế hoạch; git không trả lời
thì là chưa biết; không có khoá cấu hình nguy hiểm, đường dẫn thật không symlink), không bao giờ từ tham số hay agent. Workspace đăng ký chỉ được dùng đúng repo đã duyệt lúc đăng ký. Đọc
bằng `finalize._gh_get` sẵn có: `gh api -X GET repos/<chủ>/<tên>`, 10 giây mỗi lời gọi, 25 giây cho mọi repo. `id` phải là số
nguyên dương, không phải boolean. `full_name` khác `origin` thì hỏi lại bằng tên mới, phải ra đúng ID và tên đó. Hai repo của
một kế hoạch trùng ID, trùng tên hay lồng thư mục thì từ chối.

**Gắn vào `plan_id` mà không đổi kịch bản.** `plan_id` của CAO băm mã `review_loop.py` và mọi input, và CAO từ chối input không
khai. Thêm một input nghĩa là sửa tệp đó, tức huỷ mọi lượt duyệt đang chờ kể cả khi khoá tắt. Vì vậy bản ghim nằm ở máy chủ
(`show.repo_identity`, cùng đường dẫn ở `request.sources` và gốc ở `inputs.repos`), còn băm của nó nối vào `nonce`:
`<32 hex ngẫu nhiên>.<sha256>`. `nonce` là chữ tự do đã khai từ trước, nằm trong `plan_id`, và không gì trong hộp đọc nó. Trước khi
chạy, gateway dựng lại bản ghim từ thứ người duyệt đã thấy và so với đuôi đó. Không phải cài lại `review_loop`.

**Trước khi tiêu lượt duyệt.** GitHub và đầu main trên origin được đọc ngoài khoá; trong khoá chỉ so kết quả (không cũ quá 60 giây)
và đọc lại đường dẫn cùng `origin` trên máy. Mọi dòng dưới đây: không nộp, không worktree, không dòng sổ.

| Kết quả | Lượt duyệt |
| --- | --- |
| GitHub không đọc được, trả lời sai dạng hay mâu thuẫn; đầu main không đọc được; cấu hình git không an toàn; chưa đọc kịp hay đã cũ | giữ, gọi lại trong hạn 30 phút |
| khác ID (tên bị dùng lại); cùng ID mà đổi tên; `origin`, đường dẫn hay đầu main đổi; bản ghim đã lưu hỏng | bỏ, phải duyệt kế hoạch mới |

**Lượt nối tiếp.** Chuỗi đã ghim vẫn được kiểm khi khoá đã tắt; khác ID thì từ chối hẳn, cùng ID mà tên mới thì kế hoạch mới nêu
tên cũ. Chuỗi mở trước khi bật: ghim từ run này và tin duyệt nói run đầu chưa được xác thực (`repo_identity_from_now`). Gốc là gốc
của chuỗi, nên main đi tiếp không làm nó hết hiệu lực. Lượt hỏi kỹ thuật, mức giao và model giữ nguyên. Dòng sổ giữ
`host.repo_identity` = `{repos, mark, verified_at}` và, ngoài `host`, dấu `identity_pin` = `mark` (phần băm đã duyệt ở đuôi
`nonce`). Hai bản phải cùng có và khớp; dòng không có cả hai chỉ hợp lệ trước run ghim đầu tiên của chuỗi. Thiếu, hỏng hay
lệch thì chuỗi không nối tiếp được, kể cả khi khoá đã tắt. Dòng sổ được đọc lại trong khoá trước khi tiêu lượt duyệt.

**Giới hạn.** Lượt đọc cũ tối đa 60 giây, nên một lần đổi tên trong khoảng đó không thấy được. Cấu hình được đọc trước
khi chạy, không được giữ nguyên trong lúc run chạy (xem AB-PAR-2C). Nếu dòng ghim duy nhất của chuỗi mất cả hai bản, hay tệp của run ghim mới
nhất bị xoá, thì không còn bằng chứng nào (dòng hỏng tới mức không đọc được thì chặn mọi run `host`). Dòng ghi bởi bản trước
khi có dấu (có `repo_identity`, không có `identity_pin`) bị từ chối. ID chứng minh "cùng repo", không chứng minh repo an toàn. 404, mất mạng và hết hạn mức đều là "không đọc được". Ai ghi được
thư mục trạng thái thì sửa được sổ. Kế hoạch có bản ghim không đủ điều kiện ở `policy-preview`. Trùng repo giữa hai workspace là
việc của `admission`, chưa nối.

## Cấu hình hiệu lực của worktree thật (`identity.worktree`, AB-PAR-2C)

Phần trên chỉ đọc checkout. Worktree của run có thể đọc ra đích khác từ cùng một repo: `includeIf "onbranch:agent/**"`,
`config.worktree` (`extensions.worktreeConfig`; git chép tệp của checkout sang worktree mới), hay một khoá chỉ nói về nhánh của run.
Khi chuỗi được ghim (và chỉ khi đó), gateway xét từng worktree, không gọi mạng:

- đúng đường dẫn, không symlink, là worktree của đúng checkout đã duyệt (thư mục git chung và đường về khớp), HEAD ở đúng nhánh của run;
- không khoá nguy hiểm; một địa chỉ fetch và một địa chỉ push, cùng là `origin` đã duyệt;
- `git push` không nêu đích chỉ có thể tới nhánh cùng tên trên `origin`: `remote.pushDefault`, `branch.<nhánh>.remote` và
  `.pushRemote` phải vắng hay là `origin`; `branch.<nhánh>.merge` vắng hay là chính nhánh đó (thứ `git push -u` ghi);
  không `remote.origin.push`, `remote.origin.mirror`, `push.default=matching`; không `core.sshCommand` ở cấu hình của repo.
  Chuyển hướng bị từ chối thẳng, không dò xem remote kia có cùng đích không;
- khoá `url`, `credential`, `http`, ... ở cấu hình chung của người vận hành phải áp cho worktree y như cho checkout.

Phần không phụ thuộc nhánh cũng được xét trên checkout, nên một chuyển hướng checkout đã thấy thì không có kế hoạch. Ai cố ý dùng
`remote.pushDefault` trỏ tới fork phải bỏ nó hay để `repo_identity` tắt.

| Lúc | Khi sai |
| --- | --- |
| Nối tiếp: lúc lập kế hoạch | không có kế hoạch |
| Nối tiếp: trong khoá chuỗi, sau `state_pin` và ID, trước khi tiêu lượt duyệt | không nộp, worktree để nguyên. Thư mục, nhánh, repo hay địa chỉ `origin` khác: bỏ lượt duyệt. Chuyển hướng push, khoá nguy hiểm, không đọc được: giữ lượt duyệt |
| Run mới: sau khi tạo worktree, trước dòng sổ và trước khi nộp | gỡ worktree và nhánh, không dòng sổ, không nộp; lượt duyệt đã tiêu, như mọi lỗi lúc tạo worktree |

Một repo sai thì cả run dừng. Lời từ chối chỉ nêu tên repo và một câu cố định. `deploy/`, `nonce` và khuôn sổ không đổi.

**Chưa giải quyết: lúc giao.** Phép kiểm xong trước khi nộp. Từ đó tới lúc người làm push, cấu hình đổi được (người làm, người vận
hành, hay run khác, vì `.git/config` dùng chung); `git push <địa chỉ>` nêu thẳng đích, hook, biến môi trường và submodule
(`push.recurseSubmodules`) cũng không bị chặn. Muốn rào thật thì cổng phải tự push: đọc lại ngay lúc đó, địa chỉ và refspec ghi rõ, cấu
hình và chương trình ghim ở dòng lệnh. Việc đó cần bộ chuyển lệnh và phiên bản workflow mới, tức lượt duyệt mới; không làm ở đây. Phần lõi
ngoại tuyến đã có ở AB-PAR-2D (mục dưới), chưa nối.

Các việc riêng tiếp theo: (1) push do cổng làm như trên; (2) sổ danh tính bền ngoài sổ run, khôi phục được khi sổ run mất; (3) nối
`review_store` vào lúc chạy; (4) đo sức chứa rồi chạy thử song song. Trước đó vẫn một run một lúc.

## Bản soát bất biến theo run, bước, lượt (`src/agent_bridge/review_store.py`, AB-PAR-2B)

**Chưa nối vào đâu.** Chỉ `delivery.py` (AB-PAR-2D) và `review_evidence.py` (AB-PAR-2F), cũng chưa ai gọi, nhập nó và không có khoá cấu hình nào. `review/` chung của workspace vẫn là đường duy
nhất đang chạy: `hostexec.snapshot` thay mục cùng tên và dời mọi mục khác đi, nên hai run cùng workspace sẽ xoá bản của nhau.

**Khoá.** `PRIVATE/review-v1/<workspace>/<run>/<bước>/<lượt>/`, bước là `review-proposal`, `review-N` hay `advice-N`. Mỗi định
danh theo mẫu chặt; không nhận đường dẫn, không glob. Danh tính trong `manifest.json` gồm cả nhánh và, mỗi repo, nguồn, base,
commit và tree mong đợi.

**Quyền phía trên kho.** `publish` và `load` mở `STATE` đã có, kiểm chủ và quyền trước, rồi đi xuống từng cấp bằng fd của
cấp cha, không theo symlink; mỗi cấp được kiểm trước khi đi tiếp hay ghi vào trong. Từ chối khi `STATE` thiếu, khi `STATE`,
`PRIVATE` hay một cấp của kho mở cho nhóm hay người khác (bất kỳ bit nào), khi `run/` ở giữa cho người khác ghi, hay khi
một cấp không thuộc người dùng này. `run/` được phép mở cho nhóm vì `deploy/setup.sh` tạo nó theo umask và `STATE` riêng tư
đã chặn người khác vào. `publish` tạo cấp còn thiếu (0700), trừ `STATE`; `load` không tạo gì. Thư mục phía trên `STATE`
được tin.

**Xuất bản và đọc.** `publish(entry, step, attempt, expected)` chỉ dựng khi đầu nhánh run đúng commit và tree đó; nội dung
giống `review/`, trong `content/`. Dựng ở thư mục tạm cạnh đích, fsync, rồi đổi tên. Khoá đã có: cùng danh tính trả bản đã có,
khác thì từ chối. `load` cùng tham số, kiểm lại chủ, quyền, không symlink, không liên kết cứng và sha256 cả cây. Manifest không
mang VERDICT hay chấp thuận; cổng chốt, checkpoint và rào người ghi không đổi.

**Không xoá.** Bản dựng dở (lỗi, chết giữa chừng, thua cuộc đua) và bản đã xuất bản đều ở lại. Dọn run (`<run>.d`) không đụng.

**Nối vào luồng thật (phiên bản workflow mới).** Cần cùng lúc: ID lượt soát do cổng cấp; bind mount chỉ đọc bản đó vào hộp;
chữ đường dẫn mới trong `review_loop.py`. Đổi `review_loop.py` là đổi mã băm trong `plan_id`, nên đó là một phiên bản workflow
mới: kế hoạch đã duyệt trước đó giữ đường `review/` cũ hoặc phải duyệt lại, không bao giờ được hiểu theo đường mới.

## Giao artifact có đích và refspec ghim (`src/agent_bridge/delivery.py`, AB-PAR-2D)

**Chưa nối vào đâu.** Chỉ `delivery_ledger.py` (AB-PAR-2E) và `review_evidence.py` (AB-PAR-2F), cũng chưa ai gọi, nhập nó, không có khoá cấu hình, và người gọi phải tự đưa `transport`. Ở mức `pr` và `merge`, CLI
của người làm vẫn tự push như trước. Một mình mô-đun này không làm hệ thống an toàn hơn.

**`prepare(entry, repo, step, attempt, approval)`** chỉ đọc, trả địa chỉ, commit, tree và refspec. Mọi dòng dưới đây phải đúng, không thì từ chối:

| Xét | Nguồn |
| --- | --- |
| Mức giao là `pr` hay `merge` | `inputs.deliver` của dòng sổ run |
| Nhánh đúng là `agent/<mã run>` | dòng sổ. Lượt nối tiếp dùng nhánh của run đầu chuỗi nên **hiện bị từ chối** |
| Bản ghim ID đủ, khớp `mark` và `identity_pin`, phủ đúng các repo và đường dẫn của run | dòng sổ (`identity.of_chain`) |
| Bằng chứng duyệt gắn đúng workspace, run, bước `review-N`, **lượt**, commit và tree của mọi repo, `content_digest` | `approval` do cổng đưa |
| Bản soát của đúng lượt đó còn nguyên, cùng `content_digest` | `review_store.load` |
| Worktree của mọi repo vẫn là worktree đã duyệt, cấu hình không đổi hướng push | `identity.worktrees` |
| Nhánh run của mọi repo đang ở đúng commit đã soát; repo được giao có commit mới | git trên máy |

Địa chỉ chỉ dựng từ bản ghim: `https://github.com/<canonical>.git`. Refspec là `<40 hex>:refs/heads/agent/<mã run>`, không `+`.

**Vì sao cần `approval` riêng.** Tệp kết quả do hộp ghi chỉ có `step`, `heads`, `verdict`, không có lượt; `review_store` có lượt nhưng không có
VERDICT. Ghép hai thứ chỉ cho biết "có một commit được duyệt" và "có một bản soát", không cho biết lượt nào được duyệt. Vì vậy tệp kết quả
không được nhận; thiếu hay lệch một khoá là từ chối, kể cả khi hai lượt có cùng commit. Mô-đun xét bằng chứng **gắn** đúng không, không xét
được **ai viết** nó.

**`deliver(..., transport=)`** gọi lại `prepare`, rồi:

1. Dựng repo bare ở `PRIVATE/delivery-v1/<workspace>/<run>/<repo>/.stage-*`: không hook, không remote, mượn object của nguồn qua alternates.
   Git không đọc cấu hình hay hook của nguồn. Cấu hình hiệu lực phải đúng là thứ `git init` ghi; commit phải cho đúng tree đã soát.
2. Đổi tên thành `<commit>`. Tên đó là lượt giao duy nhất của commit này; có rồi thì từ chối, kể cả sau khi tiến trình chết.
3. Gọi `transport(argv, env, 120)` một lần. Git là `rundir.GIT`; môi trường dựng từ đầu; chỉ https; không theo chuyển hướng HTTP; không
   thông tin đăng nhập; không submodule, tag hay ép.

| Trả về | Nghĩa |
| --- | --- |
| `delivered` | git báo trọn vẹn: nhánh mới, tiến thẳng, hay đã ở đúng commit |
| `rejected` | git báo trọn vẹn là bị từ chối (không tiến thẳng, hook hay luật của remote); lượt này không đổi nhánh |
| `unknown` | mọi trường hợp khác: quá hạn, lỗi, thiếu hay thừa dòng. Có thể đã tới nơi; không tự thử lại |
| ném lỗi | chưa gửi gì |

**Rào được gì.** Trong một lần gọi: cấu hình checkout hay worktree, `remote.pushDefault`, `pushRemote`, viết lại địa chỉ, hook, helper, lệnh ssh,
biến môi trường và đầu nhánh đổi sau phép kiểm không đổi được đích, ref hay commit.

**Không rào được.**

- Tiến trình cùng uid (người làm `host`) sửa được sổ, kho soát, repo bare riêng và cả mã này, hay tự push bằng đăng nhập sẵn có.
- Repo bị đổi tên, xoá rồi tạo lại sau lần đọc ID gần nhất: địa chỉ dùng tên, không dùng ID. Không theo chuyển hướng chỉ chặn ca đổi tên
  còn chuyển hướng, không chặn tên đã được repo khác dùng lại.
- Chưa có lần push https thật nào; `http.followRedirects=false` chỉ được kiểm ở dòng lệnh.

**Trước khi bật**, mỗi mục là một việc riêng:

1. **Phiên bản workflow mới.** Phần cấp mã lượt và dựng `approval` đã có bản ngoại tuyến ở AB-PAR-2F, chưa nối. Việc `deliver` mới ở cổng; cổng cấp mã lượt soát, đưa đúng bản soát của lượt đó vào hộp và tự ghi `approval`
   từ câu trả lời của người soát do nó nhận, chỉ cho lượt soát mới nhất. Đổi `review_loop.py` hay profile là đổi mã băm trong `plan_id`:
   đặt thành tệp và phiên bản mới, lập kế hoạch mới và duyệt mới. Kế hoạch đã duyệt trước đó giữ nghĩa cũ, không bao giờ chuyển sang
   đường mới. Lời duyệt phải nói cổng là bên push.
2. **Cấm người làm ghi thẳng lên remote** (push, PR, API) ở phiên bản mới, **trước** khi bật: bỏ đăng nhập ghi được khỏi phiên, không chỉ
   `PUSH_BLOCK`, thứ vòng qua được. Chưa có mục này thì push qua cổng chỉ là một đường thêm.
3. **Đọc lại ID remote** ngay trước lệnh push (`repository_id` và `canonical`), và đọc lại sau đó. Khoảng đua còn lại phải được chấp nhận rõ.
   AB-PAR-2G có phép đọc ngoại tuyến cho lần đọc **sau** khi gửi; lần đọc trước khi gửi và reader thật vẫn chưa có.
4. **Thông tin đăng nhập** do cổng cấp cho đúng repo, không nằm trong argv, URL hay log; cùng một `transport` thật có hạn.
5. **Khôi phục bền.** Sổ và phép đối soát ngoại tuyến đã có ở AB-PAR-2E (mục dưới), chưa nối và không gỡ lượt giữ chỗ nào. Còn lại: lệnh
   đọc remote thật (khuôn và luật đã có ở AB-PAR-2G), lối ra của người vận hành, chính sách dọn `delivery-v1/`.
6. **Lượt nối tiếp**, PR và các ghi GitHub khác: chưa có ở đây.

Chạy song song vẫn tắt và không phụ thuộc vào mục này.

## Sổ trạng thái giao và đối soát (`src/agent_bridge/delivery_ledger.py`, AB-PAR-2E, sửa ở 2F)

**Chưa nối vào đâu.** Không module nào nhập nó, không có khoá cấu hình, không có `transport` hay lệnh đọc remote nào sẵn. Nó không xếp lịch,
không duyệt và không nhả chỗ. `admission.py`, `delivery.py`, `identity.py`, `review_store.py`, gateway và `deploy/` không đổi một byte.

**Vì sao cần.** `delivery.deliver` giữ chỗ một commit rồi không bao giờ thử lại, nhưng không lưu kết quả: sau khi sập, không gì bền nói
lần giao đã tới đâu. Còn khi mất dòng sổ run, `identity.of_chain` trả `None`, cùng câu trả lời với "chưa từng ghim". Mục giữ chỗ của
AB-PAR-1 có đủ ID, tên, đường dẫn và base của mọi repo, nên nó là bằng chứng danh tính còn lại.

### Phần gắn

Một lần giao là (run, repo, commit). `record` chạy `delivery.prepare`, đòi mục giữ chỗ ở `started` khớp đúng, rồi đóng băng:

| Trường | Từ đâu | Được so lại khi |
| --- | --- | --- |
| kế hoạch, `spec_digest`, lượt duyệt, băm bằng chứng `accepted` | mục giữ chỗ | mọi lần ghi |
| run, workspace; ID, tên `origin`, tên chính thức, đường dẫn, base của **mọi** repo | dòng sổ run và mục giữ chỗ, phải bằng nhau | mọi lần ghi |
| chuỗi, mức giao đã duyệt, nhánh | dòng sổ run | `record`, `deliver` |
| commit, tree, bước, lượt, `content_digest`, băm của `approval` | bằng chứng duyệt, sau `prepare` | `record`, `deliver` |
| `handoff` (tuỳ chọn) | băm bản bàn giao của chuỗi; chỉ để tra lại | `record` |

Sổ giữ chỗ không có chuỗi, mức giao hay nhánh. Mất dòng sổ run **trước** `record` thì vì vậy bị từ chối, không đoán. Mất **sau** `record` thì
không giao được nữa (`prepare` từ chối), nhưng một lần đã thử vẫn đối soát được từ phần gắn và mục giữ chỗ.

### Trạng thái

| Trạng thái | Tới khi | Đi tiếp |
| --- | --- | --- |
| `pending` | đã gắn, chưa gửi | chủ hiện tại được `deliver` |
| `attempted` | ghi bền **trước** transport, kèm mã lần gửi; chết sau đó thì nằm lại đây | câu trả lời của chính lần gửi, hay `confirm_exit` của một chủ có fence mới hơn |
| `ambiguous`, không có câu trả lời trọn vẹn | transport đã trả về mà không rõ kết quả | `confirm_exit` |
| `ambiguous`, `delivery` từ chối sau khi đã ghi `attempted` | có thể đã có một lần gửi mà sổ không biết mã (sổ bị khôi phục về bản cũ) | không có lối ra tự động, và chưa có API |
| `ambiguous`, đã có bằng chứng hết tiến trình | `confirm_exit` | `reconcile`; nhánh vắng thì đứng nguyên đây |
| `delivered` | git trả lời trọn vẹn, hay quan sát đúng commit | hết |
| `rejected` | git trả lời trọn vẹn là từ chối | hết; commit đó không được gửi lại |
| `needs_operator` | đúng repo, đúng nhánh, **commit khác** | không có lối ra tự động, và chưa có API |

Mỗi bước là một sự kiện nối thêm: trạng thái, ai đưa tới, giờ, fence, số thứ tự của sổ, mã lần gửi, và bằng chứng hay quan sát nếu có. Mọi lần đọc và trước mọi lần ghi, cả chuỗi sự kiện được kiểm
lại. `pending`, `attempted`, `ambiguous` và `needs_operator` chặn commit khác của cùng run và repo; repo khác không bị chặn. Hệ quả: một
`pending` mà nhánh đã đi tiếp thì đứng đó, vì `prepare` không còn nhận commit cũ; gỡ nó là việc của bước nối.

### Fence và khoá

Token là `admission.Grant`, không có loại thứ hai. Mỗi lần ghi khoá sổ giữ chỗ, kiểm token, rồi mới khoá sổ này; luôn theo thứ tự đó, nên
`takeover` không chen vào giữa. Không khoá nào bị giữ lúc gọi transport. Chủ cũ về muộn nhận `stale_grant` và kết quả của nó không được ghi. Sổ
giữ chỗ bị khôi phục về bản có fence cũ cũng bị từ chối, vì sổ này nhớ fence cao hơn.

### Đối soát

Hai bước, và bước đầu không thay được bằng giờ hay fence. Bản AB-PAR-2E nhận quan sát ngay khi lần giao còn `attempted` và chỉ so giờ
theo giây: một quan sát cùng giây, cùng fence, trong lúc `git push` còn chạy, ghi được `needs_operator`, rồi câu trả lời thành công tới sau bị bỏ
im lặng. Nay:

1. **`confirm_exit`** ghi bằng chứng của cổng rằng tiến trình của đúng lần gửi đó đã hết:
   `{kind, send, fence, source, digest, observed_at, ledger_seq}`. `send` là mã ngẫu nhiên ghi bền cùng `attempted`; `fence` là của chủ đã gửi.
   - Từ `attempted`: phải là `owner_exited` (cả chủ cũ lẫn mọi tiến trình của lần gửi đã hết), và người ghi phải có fence **mới hơn**. Chủ
     đang gửi không tự tuyên bố mình đã xong, kể cả với bằng chứng đúng khuôn.
   - Từ `ambiguous` sau một câu trả lời không rõ: `transport_exited` là đủ, vì lời gọi transport đã trả về. Vẫn cần, vì một `transport`
     hỏng có thể trả về mà chưa giết được tiến trình.
   - Nó không kết luận gì về remote: vẫn `ambiguous`, không gửi lại, không nhả.
2. **`reconcile`** từ chối (`not_quiescent`) khi chưa có bằng chứng đó. Quan sát do cổng đưa:
   `{host, repository_id, canonical, ref, state, commit, source, digest, observed_at, send, fence, ledger_seq}`. Nó phải đúng ID, tên và nhánh đã
   gắn, đúng lần gửi, của fence hiện tại; không quá 30 giây; không trước lần ghi gần nhất, và không trước lúc chủ hiện tại nhận mục.

`ledger_seq` là `seq` của sổ mà cổng đọc **trước khi bắt đầu** xét tiến trình hay đọc remote. Bằng chứng được ghi ở số `n` thì chỉ quan sát
mang số từ `n` trở lên mới được nhận, nên một lần đọc remote bắt đầu trước khi biết tiến trình đã hết bị từ chối dù cùng giây.

| Quan sát | Kết quả |
| --- | --- |
| đúng commit | `delivered` |
| nhánh vắng | `ambiguous`; không nhả, không gửi lại, xét lại được |
| commit khác | `needs_operator` |
| không biết, cũ, từ tương lai, của repo, tên, nhánh, lần gửi hay fence khác, bắt đầu trước bằng chứng, sai khuôn | từ chối, **không ghi gì** |

### Tệp

`<root>/delivery/delivery.json`, để, khoá và ghi bằng đúng các phép của sổ giữ chỗ (flock, tệp tạm, fsync, `os.replace`, fsync thư mục, không theo
liên kết, không nằm trong checkout), kèm `checksum`. Mất, hỏng, lạ phiên bản hay tự mâu thuẫn thì từ chối và giữ nguyên. Chỉ `create` mở
sổ, và nó trả `lost` ở nơi từng có sổ. Sổ bị khôi phục về bản cũ thì lượt giữ chỗ của `delivery-v1/` vẫn chặn lần gửi thứ hai. Sổ chỉ
chứa tên, ID, băm, commit và giờ: không token, địa chỉ, đầu ra của git hay chữ của lỗi.

**Phiên bản 2** (AB-PAR-2F). Tệp phiên bản 1 bị từ chối cả tệp (`unknown_version`) và giữ nguyên từng byte; `create` ở đó trả `exists`. Không có
phép chuyển đổi: sự kiện phiên bản 1 không có mã lần gửi hay số thứ tự, và đoán ra chúng là bịa bằng chứng. Chưa gì từng gọi mô-đun này nên
không có tệp phiên bản 1 nào được biết tới; nếu gặp một tệp, người vận hành phải tự xét từng lần giao trong đó rồi mới mở sổ ở chỗ khác.
Bản mã cũ gặp tệp phiên bản 2 cũng từ chối như vậy.

### Phải tin gì khi nối

- **Quan sát remote.** Mô-đun chỉ thấy một dict; nó không biết ai đọc, đọc ở đâu. Một quan sát sai do agent hay hộp đưa sẽ thành `delivered`
  giả. Cổng phải tự đọc ID, tên và ref bằng đường đọc của nó, trong cùng một lần. AB-PAR-2G dựng dict đó từ một reader do cổng đưa.
- **Bằng chứng tiến trình đã hết.** Mô-đun chỉ thấy một dict. Cổng phải gắn `send` với đúng nhóm tiến trình lúc sinh ra nó (`transport` đọc
  `send` từ sổ trước khi gọi git) và xét cả nhóm đó. Trước `takeover` hay `settle`, cổng cũng phải biết chủ cũ đã hết; fence chỉ chặn
  việc **ghi sổ**, không chặn một gói tin.
- **Tiến trình trên máy đã hết không có nghĩa là GitHub đã xử lý xong.** Gói đã nhận có thể đổi nhánh muộn hơn. "Nhánh vắng" vì vậy không bao
  giờ là bằng chứng "sẽ không tới", và `needs_operator` có thể được ghi ngay trước khi một lần push muộn hiện ra.
- **Sổ bị khôi phục về bản cũ.** Lần gửi bị quên thường lộ ra vì `delivery` từ chối lần sau, và lần giao đứng lại. Nếu tiến trình chết đúng
  trước khi ghi lời từ chối đó, sổ chỉ biết mã mới; khi ấy việc chủ cũ đã hết (`owner_exited`, và mọi chủ trước nó) là điều phải tin.
- **Không `settle` khi còn lần giao chưa ngã ngũ.** Sổ giữ chỗ không biết sổ này, nên đây là luật cho bước nối, chưa được cưỡng chế. Lỡ
  `settle` thì mọi lần ghi ở đây bị từ chối và lần giao đứng yên.
- **Đồng hồ.** Giờ máy bị lùi thì quan sát bị coi là cũ cho tới khi đuổi kịp: đứng lại, không đoán.
- **Cùng uid.** Tiến trình cùng uid sửa được cả hai sổ, mã và checksum. Đây là sổ chống sập và chống nhầm, **không phải** hàng rào bảo mật.

### Việc kế tiếp, mỗi mục một việc riêng

1. Nối vào cổng: lệnh đọc remote thật (reader cho AB-PAR-2G), thông tin đăng nhập, và đọc lại ID remote ngay trước và sau lần gửi (mục
   AB-PAR-2D, điều 3 và 4).
2. Chuyển sang phiên bản workflow CAO mới, kèm kế hoạch và lượt duyệt mới.
3. Lượt nối tiếp giao lên nhánh của run đầu chuỗi: `prepare` vẫn từ chối.
4. Cách ly máy, để người làm không ghi được sổ hay tự push.
5. Lối ra của người vận hành cho `needs_operator`, `pending` bị kẹt, lần giao bị từ chối sau `attempted` và sổ mất; chặn `settle` khi còn lần
   giao mở.

## Bằng chứng duyệt do cổng cấp (`src/agent_bridge/review_evidence.py`, AB-PAR-2F)

**Chưa nối vào đâu.** Chỉ `gated_delivery.py` (AB-PAR-2H, cũng chưa ai gọi) nhập nó, không có khoá cấu hình, không gọi CAO, hộp hay agent. Workflow đang chạy, lời duyệt của chủ sở
hữu, gateway và `deploy/` không đổi.

**Vì sao cần.** `delivery.prepare` đòi một `approval` gắn đúng lượt soát, nhưng chưa gì dựng được nó. Hai nguồn đang có đều không dùng được:

| Nguồn | Vì sao không |
| --- | --- |
| Tệp kết quả (`gateway._result_file`) | hộp ghi được; chỉ có `step`, `heads`, `verdict`, không có lượt |
| Bước của CAO (`get_workflow_status` đọc dòng `VERDICT:`) | chữ của agent; `attempts` là số đếm của CAO, không phải mã do cổng cấp |

**`issue(root, entry, step, expected)`** chỉ nhận `review-N`, không nhận `review-proposal` hay `advice-N`. Trong khoá của run (AB-PAR-2I): tự sinh mã lượt
`att-<32 hex>`, xuất bản bản soát (`review_store.publish`, đòi nhánh của mọi repo đang đúng commit và tree), rồi ghi bền phiếu. Phiếu gồm run,
workspace, bước, lượt, commit và tree của **mọi** repo, băm manifest và `content_digest`. Phiếu mới của run làm phiếu cũ hết giá trị. Bước
không đi lùi; bước đã có kết quả không được cấp lại, nên không ai hỏi lại tới khi được APPROVE. Chết giữa hai bước thì còn một bản soát mồ
côi trong kho, không phải một lượt đã cấp.

**`collect(root, entry, attempt, result_of=)`** hỏi hàm do cổng đưa và chỉ nhận `GateResult(ticket, verdict, source, digest)` có `ticket` bằng đúng phiếu
trong sổ. Không khoá nào bị giữ lúc hỏi; sau đó mọi điều được xét lại trong khoá của run. Gọi từ bên trong một khoá run thì
bị từ chối (`reentrant`) **trước** khi hỏi.

| Câu trả lời | Kết quả |
| --- | --- |
| dict, chữ, lớp con, VERDICT lạ | `bad_result` |
| khác run, workspace, bước, lượt, repo, commit, tree, băm manifest hay nội dung | `result_mismatch` |
| lượt sổ không cấp, của run hay workspace khác | `unknown_attempt` |
| lượt đã có phiếu mới hơn, kể cả khi phiếu mới được cấp trong lúc hỏi | `superseded` |
| lượt đã có kết quả, giống hay khác | `already_recorded`; kết quả đầu giữ nguyên |
| không có, hay hàm của cổng ném | `no_result`; hỏi lại được |

Mọi dòng đều không ghi gì.

**`approval(root, entry, step, attempt)`** trả đúng dict của `delivery.prepare`, chỉ khi phiếu mới nhất của run có APPROVE đã bền, và `review_store.load` cho
lại đúng manifest và nội dung đó. Dict đã trả ra không tự hết hạn khi có phiếu mới, nên việc giao đi qua `gated_delivery.py` (AB-PAR-2H), không qua dict này.

**Tệp.** `<root>/review-evidence/review-evidence.json`, phiên bản 1, cùng các phép khoá, ghi và từ chối với hai sổ kia. Cạnh nó, mỗi run một tệp khoá
`run-<run_id>.lock`: mục AB-PAR-2I.

### Vẫn phải tin, cho tới khi cổng có uid và thông tin đăng nhập riêng

- **`result_of`.** `GateResult` là một kiểu Python, chặn nhầm lẫn chứ không xác thực: mã nào trong tiến trình cũng dựng được nó. Cổng phải tự
  nhận lời người soát qua kênh gắn với đúng mã lượt, và người soát phải đọc đúng bản soát của lượt đó.
- **`entry` và `expected`** là của cổng. `entry` sai thì phiếu sai.
- **Cùng uid.** Tiến trình cùng uid (người làm `host`) sửa được sổ, kho soát, mã, và tính lại được mọi băm. Checksum chỉ bắt hỏng và sửa
  tay. Nó **không phải** hàng rào bảo mật, và mô-đun này chưa làm hệ thống an toàn hơn.

### Còn lại trước khi bật, mỗi mục một việc riêng

1. ID remote thật đọc ngay trước và sau lần gửi (phép đọc ngoại tuyến: AB-PAR-2G), thông tin đăng nhập do cổng cấp, và `transport` thật có
   nhóm tiến trình gắn với `send`.
2. Profile và workflow CAO ở phiên bản mới, để mã lượt đi tới người soát và quay về; kèm kế hoạch và lượt duyệt mới của chủ sở hữu.
3. Cách ly người ghi: uid riêng cho cổng, người làm không ghi được sổ, kho soát hay remote.
4. Lượt nối tiếp: `delivery.prepare` vẫn từ chối nhánh của run đầu chuỗi.
5. Lối ra của người vận hành cho mọi chỗ đứng lại, và chặn `settle` khi còn lần giao chưa ngã ngũ.
6. Thử chạy đồng thời thật (nhiều run, nhiều tiến trình cổng, sập giữa chừng) trước khi bỏ giới hạn một run một lúc.

## Nguồn quan sát remote, chỉ đọc (`src/agent_bridge/remote_observation.py`, AB-PAR-2G)

**Chưa nối vào đâu.** Không module nào nhập nó, không có khoá cấu hình, không có reader thật, thông tin đăng nhập hay lời gọi mạng nào. Nó không
ghi sổ, không nhả chỗ, không gửi lại. `delivery_ledger.py`, `delivery.py`, `identity.py`, gateway và `deploy/` không đổi một byte; chạy song
song vẫn tắt.

**Vì sao cần.** `reconcile` (AB-PAR-2E, 2F) tin một dict quan sát mà chưa gì dựng được. Mô-đun này định khuôn và luật cho việc dựng nó, trước khi có
ai cầm thông tin đăng nhập thật.

### Lời gọi

`observe(target, read=, clock=)` trả `Observed(observation, detail)`. `observation` đúng khuôn phiên bản 2 của sổ giao.

- **`Target`**: ID và tên đã ghim, mã run, `send`, `fence`, `ledger_seq`, và giờ cổng đọc chúng. Cổng đọc hai sổ **trước**, rồi mới gọi. Mọi trường
  được kiểm, và có giới hạn độ dài, trước lần đọc đầu tiên: tên chủ repo tối đa 39 ký tự, tên repo 100, mã run 80. Không có trường URL, host
  hay ref: host là hằng, ref luôn là `refs/heads/agent/<run>`.
- **`read(Get) -> Answer`** do cổng đưa. `Get` chỉ có loại (`repository` hay `ref`), host, tên, ref, trần byte và hạn giây. `Answer` gồm lời hỏi mà nó trả
  lời, mã HTTP, thân và `complete`; không có chỗ cho header, địa chỉ hay thông tin đăng nhập, và `repr` của nó không in thân.
- **Thứ tự**: repo, nhánh, repo. Cả hai lần đọc repo phải ra đúng ID và tên. Lần nào hỏng thì dừng ngay, không thử lại.
- **Giờ** lấy từ `clock` trước mỗi lần đọc và sau lần cuối. `observed_at` là lúc **bắt đầu**. Từ lúc cổng đọc sổ tới lúc xong không quá 25 giây, để
  còn kịp hạn 30 giây của `reconcile`.

| Tình huống | Kết quả |
| --- | --- |
| cả ba lần đọc đúng | `present` với commit GitHub nói, kể cả khi khác commit đã soát: sổ giao quyết định (`delivered` hay `needs_operator`) |
| 404, 401, 403, 429, 3xx, mã lạ, quá hạn, reader ném, thân thiếu, quá lớn, sai khuôn, khoá lặp, trả lời cho lời hỏi khác | `unknown`, lý do là mã cố định trong `detail` |
| ID khác, tên khác, nhánh khác | `RemoteObservationError`, không có quan sát |
| đích không hợp lệ, đồng hồ hỏng hay lùi, sổ đọc ở tương lai, quá 25 giây | `RemoteObservationError`, không có quan sát |

- **Không bao giờ có `absent`.** GitHub trả 404 cả cho nhánh không có lẫn repo mà người đọc không được thấy, và chưa có gì ở đây chứng minh được
  người đọc có đủ quyền. Không mất gì: sổ giao cũng không ghi gì khi nhánh vắng.
- **403 là một mã** (`forbidden_or_limited`): phân biệt bị cấm với hết lượt cần header, mà header không được đưa qua.
- **`unknown` không đối soát được**: `reconcile` trả `observation_unknown` và cả hai sổ giữ nguyên từng byte.
- **Băm bằng chứng** là `policy.digest(detail)`: loại, đích, giờ, trạng thái, commit, lý do và bước hỏng. Không lưu thân, header hay chữ của lỗi; cùng
  kết quả và cùng giờ thì cùng băm.
- **Cùng giây.** Bằng chứng hết tiến trình ghi trong lúc đang đọc có số thứ tự lớn hơn `ledger_seq` đã giữ, nên quan sát đó bị từ chối dù cùng giây.

### Không chứng minh được gì

- **Ai trả lời.** `read`, `Target` và `Answer` là kiểu Python, chặn nhầm lẫn chứ không xác thực. Mọi test dùng reader giả; chưa câu trả lời thật nào của
  GitHub đi qua đây. Số trong `Target` có thật là đọc trước hay không thì chỉ người gọi biết.
- **Cùng uid.** Tiến trình cùng uid giả được reader, mã và cả hai sổ. Đây **không phải** hàng rào xác thực.
- **Cuộc đua giữa các lần đọc.** Ba lần đọc không phải một phép nguyên tử. Tên bị chuyển sang repo khác rồi chuyển lại giữa
  lần đọc đầu và lần đọc cuối thì không thấy được. Nhánh cũng có thể đổi ngay sau khi đọc.
- **GitHub đã xử lý xong lần push, hay tiến trình gửi đã hết.** Cái sau là việc của `confirm_exit`; cái trước thì không gì ở đây nói được.

### Còn lại, mỗi mục một việc riêng

1. Reader thật của cổng: chỉ GET, không theo chuyển hướng, tự dừng đúng hạn và đúng trần byte, `complete` chỉ khi đã xác thực và nhận trọn thân; thông tin đăng
   nhập chỉ đọc, và uid riêng cho cổng.
2. Profile và workflow CAO ở phiên bản mới, kèm kế hoạch và lượt duyệt mới.
3. Lượt duyệt nguyên tử đã có bản ngoại tuyến (AB-PAR-2H, mục dưới); việc đọc lại ID ngay trước khi gửi thì chưa.
4. Lối ra của người vận hành cho `needs_operator`, cho nhánh mãi không đọc được, và cho lần giao bị kẹt; chặn `settle` khi còn lần giao mở.

## Cửa giao khoá theo lời duyệt (`src/agent_bridge/gated_delivery.py`, AB-PAR-2H)

**Chưa nối vào đâu.** Chỉ test gọi nó. Không có `transport` thật, thông tin đăng nhập hay khoá cấu hình; gateway, profile, `deploy/`, định dạng ba sổ và
đường cũ (`delivery_ledger.record`, `deliver`) không đổi; chạy song song vẫn tắt.

**Vì sao cần.** `review_evidence.approval` kiểm phiếu mới nhất rồi nhả khoá và trả một dict. Phiếu mới cấp ngay sau đó không chặn được lần gửi
đang cầm dict cũ. Ngoài ra `delivery_ledger` gọi `delivery.prepare` **trước** khi xin khoá: nhánh hay bản soát đổi trong lúc đứng chờ thì không bị thấy.

### Lời gọi

`record(root, grant, entry, repo, step, attempt, handoff=, now=)` và `deliver(…, transport=, now=)`. Không tham số nào mang `approval` hay lời duyệt.

Thứ tự khoá luôn là **khoá của run → sổ giữ chỗ → sổ giao → sổ soát** (AB-PAR-2I; bản AB-PAR-2H giữ khoá cả sổ soát ở chỗ khoá của run).

| Lúc | Run | Giữ chỗ | Giao | Việc |
| --- | --- | --- | --- | --- |
| trước khi ghi | giữ | giữ | giữ | kiểm fence, rồi kiểm đủ (dưới đây), rồi ghi `pending` hay `attempted` |
| trước `transport` | giữ | không | không | `delivery.deliver` kiểm lại và giữ chỗ commit; kiểm đủ lần cuối |
| ngay trước `transport` | giữ | giữ, rồi nhả | giữ, rồi nhả | đọc lại hai sổ: fence còn mới, sổ giao còn y nguyên lần `attempted` vừa ghi (phần gắn, mã lần gửi, fence). Sau cùng đọc lại sổ soát: tệp khoá của run vẫn là tệp đang giữ, phiếu vẫn mới nhất và có APPROVE |
| trong `transport` | giữ | không | không | gọi một lần |
| ghi kết quả | giữ | giữ | giữ | như AB-PAR-2E |

Khoá sổ soát không có cột: nó chỉ được giữ trong từng lần đọc của phép kiểm, và luôn nhả trước git, băm và `transport`.

**Kiểm đủ** là: sổ soát còn đọc được, phiếu đúng run, bước và lượt, còn mới nhất và có APPROVE; bản soát đúng băm manifest và nội dung;
`delivery.prepare` nhận, tức nhánh của mọi repo trong run còn ở đúng commit và tree đã soát; không worktree nào của run có tệp đã sửa, đã `add` hay
mới mà chưa commit (`delivery.prepare` không xét điều cuối). Tệp bị `.gitignore` không tính.

### Phiếu mới và lần gửi

- **Phiếu mới thắng**: lần gửi cũ bị từ chối (`superseded`), `transport` không được gọi, lần giao vẫn `pending`.
- **Lần gửi thắng**: `issue` của chính run đó đứng chờ tới khi kết quả đã ghi hay ghi hỏng. Tiến trình gửi chết thì kernel nhả khoá, `issue` đi tiếp, và sổ giao vẫn nhớ
  `attempted`: không gì gửi lại.

| Hỏng ở đâu | Kết quả |
| --- | --- |
| kiểm hỏng trước khi ghi | ném, không sổ nào đổi, không gửi |
| nội dung, worktree hay sổ soát đổi sau `attempted`, trước `transport` | không gửi; `ambiguous` |
| tệp khoá của run mất hay bị thay sau `attempted`, trước `transport` | không gửi; `ambiguous`; gọi lại cũng bị từ chối |
| mất fence sau `attempted`, trước `transport` | không gửi; ném `stale_grant`; vẫn `attempted` |
| sổ giao mất hay hỏng sau `attempted`, trước `transport` | không gửi; ném `missing` hay `malformed`; gọi lại cũng bị từ chối |
| sổ giao bị thay bằng bản cũ hay mang lần gửi khác, trước `transport` | không gửi; ném `wrong_state`, hay `ambiguous` khi chỉ fence khác. Bản cũ nói `pending` thì gọi lại vẫn không gửi được: dấu giữ chỗ của `delivery.py` còn đó |
| `transport` ném, quá hạn hay trả thứ lạ | `ambiguous`; không gọi lại |
| mất fence, hay chết, trong `transport` | vẫn `attempted` |

Từ `attempted` trở đi chỉ còn `confirm_exit` rồi `reconcile` của AB-PAR-2E, với đúng mã lần gửi và fence như cũ.

### Giới hạn

- **Chậm.** Một lần gửi chặn `issue`, `collect` và `approval` của chính run đó cho tới khi `transport` trả về; run khác thì không (AB-PAR-2I). Phép kiểm
  chạy git và băm bản soát trong khoá của sổ giữ chỗ và sổ giao, nên nó vẫn làm chậm việc **giao** của run khác.
- **Hạn giờ không được ép.** `delivery.TIMEOUT` (120 giây) là con số đưa cho `transport`. `transport` không tự dừng thì khoá của run đó bị giữ mãi.
- **Gọi lại.** Trong `transport`, cùng luồng mà gọi thứ cần khoá của run nào, kể cả run khác, thì bị từ chối (`reentrant`); đọc không khoá (`load`) thì được.
  Dấu này theo luồng: `transport` đứng chờ một luồng hay tiến trình khác đang cần khoá của chính run này thì treo.
- **Git đứng ngoài khoá.** Nhánh hay worktree vẫn đổi được giữa phép kiểm và lần ghi, hay giữa lần nhìn cuối và `transport`. Thứ được gửi vẫn là đúng
  commit đã soát, theo SHA. `takeover` cũng không lấy khoá của run nên vẫn chen được vào sau lần kiểm fence cuối; khi đó kết quả không được ghi.
- **Mất sổ giao sau lần đọc cuối.** Hai khoá kia được nhả trước `transport` (không giữ chúng qua lời gọi mạng), nên sổ mất từ lúc đó trở đi không chặn được
  lần gửi, chỉ làm hỏng bước ghi kết quả. Không gì gửi lại.
- **Lần giao `pending` bị kẹt.** Phiếu của nó hết giá trị thì không gửi được, và commit đó không ghi lại được với phiếu mới (`binding_conflict`).
- **Không phải hàng rào xác thực.** `entry` và `result_of` vẫn phải tin. Tiến trình cùng uid bỏ qua được khoá, sửa được sổ và mã.

### Còn lại, mỗi mục một việc riêng

1. Uid và thông tin đăng nhập riêng cho cổng; `transport` thật tự dừng đúng hạn, có nhóm tiến trình gắn với `send`.
2. Profile và workflow CAO v2, kèm kế hoạch và lượt duyệt mới.
3. Lối ra của người vận hành cho lần giao bị kẹt, và lượt nối tiếp.
4. Thử chạy đồng thời thật. Khoá chung qua lời gọi mạng đã bỏ ở AB-PAR-2I, mới chỉ bằng test ngoại tuyến.

## Khoá lời duyệt theo run (AB-PAR-2I)

**Chưa nối vào đâu**, và chạy song song vẫn tắt. Chỉ `review_evidence.py` và `gated_delivery.py` đổi. Định dạng ba sổ không đổi. Tham số và kiểu trả về của `create`, `load`, `issue`,
`collect`, `approval`, `record` và `deliver` không đổi, nhưng **`review_evidence.holding` thì đổi, và không tương thích ngược**:

| | AB-PAR-2H | AB-PAR-2I |
| --- | --- | --- |
| Gọi | `holding(root)` | `holding(root, entry, *, first=False)`; chỉ `issue` đặt `first` |
| Giữ | khoá của cả sổ soát | khoá của đúng run trong `entry` |
| Đưa ra (`yield`) | một hàm `approval(entry, step, attempt)` | một `Held`; lời duyệt đọc bằng `held.approval(entry, step, attempt)` |

Ngoài module, chỉ `gated_delivery.py` gọi `holding`, và đã đổi theo. Hành vi cũng chặt hơn ở ba chỗ: `run_id` hay `workspace` không đúng dạng tên bị từ chối (`invalid`); run đã có phiếu mà
thiếu tệp khoá bị từ chối (`guard_lost`, mã lỗi mới); `collect` gọi từ trong một khoá run bị từ chối trước khi gọi `result_of`, không phải sau.

**Vì sao cần.** AB-PAR-2H giữ khoá của cả sổ soát suốt `transport`, và `issue` giữ nó suốt lúc xuất bản bản soát. Một run chậm chặn việc soát của mọi run.

| Khoá | Tệp | Giữ trong lúc | Ai chờ |
| --- | --- | --- | --- |
| của run | `<root>/review-evidence/run-<run_id>.lock` | cả `issue` (kể cả xuất bản); phần ghi của `collect`; `approval`; cả `record` và `deliver` (kể cả `transport`) | chỉ các lời gọi của cùng run |
| của sổ soát | `<root>/review-evidence/.lock` | một lần đọc, hay một lần đọc-kiểm-ghi-fsync | mọi run, trong thời gian ngắn |

- **Thứ tự**: run → giữ chỗ → giao → sổ soát. Không gì được xin thêm khi đang giữ khoá sổ soát, và không git, băm bản soát hay callback nào chạy trong đó.
- **Một luồng, một khoá run.** Đang giữ khoá của run nào thì mọi lời gọi cần khoá run, của run đó hay run khác, bị từ chối ngay (`reentrant`), nên không có chờ
  chéo A → B và B → A. `collect` từ chối trước khi gọi `result_of`.
- **Phiếu và lần gửi của một run** vẫn có thứ tự như AB-PAR-2H. `issue` kiểm luật hai lần, trước và sau khi xuất bản, vì run khác ghi vào sổ trong lúc đó.

**Tệp khoá**

- Tên chỉ lấy từ `run_id` của dòng sổ run đã kiểm, và phải đúng dạng tên; không lấy từ đường dẫn hay tham số nào. Sổ vốn coi `run_id` là duy nhất, nên cùng mã với
  workspace khác gặp đúng khoá đó rồi bị từ chối, không được một khoá thứ hai.
- Phải là tệp thường, trống, của người dùng này, quyền `0600`, một liên kết, không symlink. Khác thì `unsafe_path`, và tệp được để nguyên.
- Không bao giờ bị xoá hay thay. Chỉ `issue` tạo nó (`O_EXCL`, trong khoá sổ), khi sổ chưa có phiếu nào của run. Đã có phiếu mà thiếu tệp thì `guard_lost`:
  có thể một bên khác còn giữ tệp cũ, nên không ai tự tạo tệp mới.
- Mỗi lần vào sổ, kể cả lần cuối trước `transport`, tên đó phải còn trỏ tới đúng tệp đang giữ. Tệp bị xoá hay thay trong lúc chờ, xuất bản hay gửi thì không ghi phiếu
  và không gửi.
- Giữ khoá không cho quyền gì. Quyền chỉ đến từ dòng APPROVE mới nhất, đọc lại mỗi lần.

### Giới hạn

- **Sổ soát vẫn là một tệp chung.** Mọi run vẫn chờ nhau ở đoạn ngắn: một fsync chậm, hay một tiến trình bị dừng (không phải chết) đúng lúc ghi, chặn mọi run. Sổ hỏng, mất
  hay đầy cũng dừng mọi run. Thời gian đọc và kiểm lớn dần theo cỡ sổ. Muốn bỏ thì mỗi run một sổ, và đó là một lần chuyển đổi khuôn.
- **Sổ giữ chỗ và sổ giao** cũng chung. Phép kiểm của A chạy git và băm trong hai khoá đó, nên làm chậm việc giao của B; việc soát của B thì không.
- **Khoá tự nguyện, cùng uid.** Tiến trình cùng uid bỏ qua, xoá hay thay được tệp khoá. Tệp bị thay lúc không ai giữ thì không phân biệt được. Bị thay sau lần nhìn cuối, trong
  `transport`, thì lần gửi đã đi.
- **Tiến trình con.** `flock` theo fd: một tiến trình con sinh bằng `fork` mà không `exec` giữ khoá tới khi chính nó chết. `exec` thì đóng fd.
- **Mỗi run để lại một tệp trống.** Dọn chúng cần lúc không cổng nào chạy.
- **Sổ có sẵn từ AB-PAR-2F hay 2H** có phiếu mà không có tệp khoá, nên mọi bước của run đó trả `guard_lost`. Mã cũ và mã mới cũng không được chạy cùng lúc trên một sổ: mã cũ
  không biết khoá của run. Chưa nơi nào có sổ như vậy vì chưa gì được nối; bước nối phải có lần chuyển đổi riêng.

### Điều kiện trước khi nối, mỗi mục một việc riêng

Test ở đây là tiến trình thật trên máy này, nhưng `transport` và câu trả lời của cổng đều giả. Chúng **không** chứng minh chạy đồng thời thật là an toàn.

1. Một bộ giám sát thi hành thật: mỗi lần gửi một nhóm tiến trình gắn với `send`, hạn giờ được ép, bằng chứng đã hết cho `confirm_exit`. Không có nó thì một `transport` treo giữ
   khoá của run mãi.
2. Uid riêng cho cổng và thông tin đăng nhập riêng, không tới tay người làm. Không có nó thì mọi khoá và sổ chỉ chống nhầm.
3. Chuyển đổi sổ và tệp khoá khi không cổng nào chạy, và cấm mã cũ chạy cùng mã mới.
4. Profile và workflow CAO v2 mang mã lượt của cổng, kèm kế hoạch và lượt duyệt mới.
5. Lối ra của người vận hành cho `pending` bị kẹt, `guard_lost` và `needs_operator`.
6. Thử chạy đồng thời thật: nhiều run, nhiều tiến trình cổng, sập giữa chừng, sổ lớn. Sau đó mới bỏ giới hạn một run một lúc.
