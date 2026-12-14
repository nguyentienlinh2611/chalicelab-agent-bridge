# Bản thử chặng 2 (Task 1, Bước 2)

Mã dùng một lần, như `docs/evidence/2026-12-10-stage1-probe.py`. Chỉ thư viện chuẩn của Python. Nó đo những điều
cổng chạy lệnh của chặng 2 cần biết trước khi viết (M1–M5, M7–M9, M11; xem
`docs/evidence/2026-12-14-stage2-measurements.md`). Nó **không** phải cổng thật của Task 6–7.

| Tệp | Vai |
|---|---|
| `probe_gate.py` | Cổng thử. Nhận một kết nối (fd do systemd `Accept=yes` trao, hoặc do `--self-test` trao), dựng lại argv theo danh sách cho phép (cờ lạ, dạng `--x=…`, cờ ngắn gộp, đối số không phải cờ và chữ `bypassPermissions` ở bất cứ đâu đều bị từ chối; argv lạ vẫn được ghi vào sổ trước), chép tệp lời nhắc (mở không theo symlink), chạy `claude` trên một pty đã đặt đúng kích thước, chuyển byte hai chiều, chuyển đổi kích thước. Kết nối đóng thì gửi SIGHUP, SIGTERM, SIGKILL cho nhóm tiến trình của `claude` rồi thoát. Lỗi giữa chừng cũng giết nhóm đó. Ghi sổ từng kết nối (màn hình và số phím Enter/Down trước lời giao, giờ banner, giờ paste đầu tiên, giờ `/exit`, các lần đổi kích thước, mã thoát, cgroup) |
| `probe_client.py` | Đứng trong PATH của pane CAO thử dưới tên `claude`. Ghi argv nó nhận (`--session-id` che còn 8 ký tự), đặt tty ở raw, nối socket của cổng, chuyển byte và SIGWINCH. Pane bị hangup thì đóng socket và thoát |
| `run_probe.py` | `--plan`: in mọi việc, thư mục, lệnh, tệp unit và bước dọn, không làm gì. `--self-test`: thử hai tệp trên với một `claude` giả qua một socket unix tạm, danh sách cho phép của cổng, `run_step` với một CAO giả bằng `http.server`, phần dọn và tín hiệu (không systemd, không CAO thật, không Claude thật, không git ngoài một repo rỗng trong thư mục tạm). `--run --scratch DIR`: chạy thật |

## Chạy

```sh
python3 docs/evidence/2026-12-14-stage2-probe/run_probe.py --plan --scratch <thư mục tạm dưới /tmp/claude-$UID>
python3 docs/evidence/2026-12-14-stage2-probe/run_probe.py --self-test [--scratch <thư mục tạm>]
# Chỉ khi Linh đã đồng ý Bước 2 (★) với đúng nội dung --plan in ra:
python3 docs/evidence/2026-12-14-stage2-probe/run_probe.py --run --scratch <thư mục tạm> [--pause 90]
# Lần chạy thứ hai: chỉ các bước còn thiếu (M5, M1, M2, M7 và phần xuất/diff của M8 đã đo)
python3 docs/evidence/2026-12-14-stage2-probe/run_probe.py --plan --only m2b,m2c,m3,m11 --scratch <thư mục tạm> --stamp <YYYYMMDD-HHMMSS>
python3 docs/evidence/2026-12-14-stage2-probe/run_probe.py --run --only m2b,m2c,m3,m11 --scratch <thư mục tạm> --stamp <cùng mốc>
```

`--only` nhận một danh sách cách nhau bằng dấu phẩy trong `m2b,m2c,m3,m11` (luôn chạy theo thứ tự đó); vẫn làm phần
kiểm trước, trạng thái trước, fetch và worktree của M8, repo tạm (chỉ khi có `m3`), CAO thử, cổng thử, rồi trạng
thái sau và dọn. `--plan` với cùng tham số in đúng những việc đó.

`--run` dừng trước khi làm gì nếu thiếu công cụ, cổng 9899 bận, đã có tệp unit, thư mục run, nhánh hoặc container
cùng tên, có unit user đang chờ `daemon-reload` (hay không kiểm được điều đó), hay origin đã có ref `agent/probe-*`/`probe-*`. Phần dọn chạy khi một
bước hỏng, khi bản thử dừng, và khi nó nhận SIGHUP, SIGTERM hay SIGINT; mỗi việc dọn có try và hạn giờ riêng. Bị giết
cứng (`kill -9`) thì `--plan` in đủ lệnh dọn tay; unit kết nối có `RuntimeMaxSec=1800` làm chốt cuối.

Lỗi của CAO (HTTP khác 200 khi claude chưa chạy, cổng từ chối argv) được ghi là "lỗi bản thử" và dừng các phiên sau;
nó không bao giờ thành kết quả M3 hay M5. M1, M2b và M2c đọc kết quả từ bản ghi phiên (`<session-id>.jsonl`), không
từ lời Claude tự báo. Riêng M2b và M2c: HTTP 504 khi bản ghi phiên cho thấy Claude đã xong lượt là số đo
(`cao_missed_completion`, CAO không thấy Claude xong), không phải lỗi bản thử. "Đã xong lượt" nghĩa là
`turn_duration` cuối cùng đứng sau mục `assistant` cuối cùng và sau lượt người dùng thật cuối cùng; tác vụ nền còn chờ
không làm nó thành chưa xong, số tác vụ đó được ghi (`pending_background`).

Ở mọi bước, khi CAO trả khác 200 mà terminal đã có, bản thử xoá terminal trước bước kế (`DELETE` trừ khi `GET` đã
404). Terminal chỉ được coi là đã xoá khi `GET` cuối trả 404, cổng ghi lý do kết thúc và cổng không ghi nhóm tiến trình
của claude còn sống; thiếu một trong ba thì dừng các phiên sau.

Lần chạy thứ nhất (14/12) cho thấy hai điều dẫn tới các phần thêm:

- M2b: Claude trả lời xong sau 11 giây, subagent chạy nền (Agent không có `run_in_background`), rồi hand-back và
  task-notification vào phiên như lượt mới; CAO giữ `processing` 600 giây. Từ đó mỗi bước chụp màn hình suốt bước
  (mỗi 2 giây, giữ 5 màn hình đầu và 25 mới nhất, `step-<bước>-screens.txt` trong thư mục thô, lưu cả khi bị ngắt) và đọc giờ Claude thật sự xong lượt
  từ bản ghi phiên (chỉ giờ và số đếm) để so với lúc CAO báo `completed`; thêm M2c (subagent tiền cảnh).
- Giờ banner luôn trống: Claude Code vẽ khoảng trắng bằng mã dời con trỏ, nên sau khi bỏ mã ANSI banner thành
  `ClaudeCodev2.1.332`. Cổng nay đổi mã dời con trỏ thành khoảng trắng (cả ở màn hình trước lời giao), và mẫu banner,
  mẫu hộp thoại cho phép thiếu khoảng trắng.

## Riêng tư

- Màn hình, argv, câu trả lời và sổ của cổng nằm ở `<scratch>/probe-raw/`, không bao giờ vào repo.
  Màn hình suốt bước là màn hình đầy đủ của phiên thật: có thể có tên các tệp Claude đã đọc và kết quả của công cụ.
- Khối Markdown `--run` in ra chỉ có số đếm, có/không, số giây và mã thoát. Trước khi chép vào tệp số đo, chạy lệnh
  `grep` riêng tư ghi ở Task 1 của plan chặng 2 (tìm địa chỉ email và tên tài khoản trên máy): phải rỗng.
- Kịch bản M7 chỉ in tên lệnh, mã thoát, số dòng và số ký tự của đầu ra; không in giá trị nào.
- `~/.claude.json` chỉ được tìm hai chuỗi (đường dẫn thư mục run thử và bản clone M3) trong bộ nhớ; `MEMORY.md`
  chỉ được đếm số dòng mục; `~/.claude/settings.json` chỉ được băm; bản ghi phiên của phiên thử chỉ được đếm lời gọi
  công cụ và đọc giờ, loại mục, loại lượt. Không cái nào được in hay lưu nội dung.
- Màn hình chụp suốt bước là màn hình phiên thật: chỉ ở thư mục thô, không commit.

## Cho Task 6

Cổng thật không được chép kiểu bản đầu của bản thử này (cho qua cờ lạ và chỉ chặn một danh sách tên): danh sách cho
phép phải đóng, như `build_argv` bây giờ.

## Khác với lời dặn của plan (và vì sao)

- `git worktree add` có thêm `--no-track`: không có nó Git ghi mục `branch.agent/probe-….*` vào `.git/config` của
  repo thật, và phép so mã băm `config --list --local` trước/sau của M3 không còn nói gì.
- tmux của CAO thử được gọi qua một tệp sh đặt `LD_LIBRARY_PATH` (như `deploy/box/shims/tmux`), không đặt biến đó
  cho cả `cao-server`: CAO bỏ các biến nạp mã khỏi env của pane, và Python của `cao-server` không cần thư viện đó.
- Không gửi `env_vars` cho `run-step`: `CAO_WORKFLOW_RUN_ID` + `CAO_WORKFLOW_GENERATION` bật hàng rào thế hệ của
  workflow và một run id lạ bị 404 trước khi có terminal (`C/api/main.py:6449-6466`).
- `cao` và `cao-server` chạy với `PYTHONDONTWRITEBYTECODE=1`: venv của CAO là venv hộp đang dùng.
- `TMUX_TMPDIR` của CAO thử trỏ vào thư mục tạm, nên `tmux -L default kill-server` với biến đó chỉ dừng đúng máy chủ
  tmux của CAO thử.
- Bước M5 giữ terminal sống `--pause` giây sau khi trả lời (để Linh nhìn Remote Control), rồi tự gửi `/exit` và xoá
  terminal, đúng thứ tự CAO làm khi bước tự đóng. Số giây đóng được đo riêng và cộng vào phần ngoài hạn bước.
