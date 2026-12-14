# Bản thử chặng 2 (Task 1, Bước 2)

Mã dùng một lần, như `docs/evidence/2026-12-10-stage1-probe.py`. Chỉ thư viện chuẩn của Python. Nó đo những điều
cổng chạy lệnh của chặng 2 cần biết trước khi viết (M1–M5, M7–M9, M11; xem
`docs/evidence/2026-12-14-stage2-measurements.md`). Nó **không** phải cổng thật của Task 6–7.

| Tệp | Vai |
|---|---|
| `probe_gate.py` | Cổng thử. Nhận một kết nối (fd do systemd `Accept=yes` trao, hoặc do `--self-test` trao), dựng lại argv theo danh sách cho phép, chép tệp lời nhắc (mở không theo symlink), chạy `claude` trên một pty đã đặt đúng kích thước, chuyển byte hai chiều, chuyển đổi kích thước. Kết nối đóng thì gửi SIGHUP, SIGTERM, SIGKILL cho nhóm tiến trình của `claude` rồi thoát. Ghi sổ từng kết nối (giờ banner, giờ paste đầu tiên, giờ `/exit`, các lần đổi kích thước, mã thoát, cgroup) |
| `probe_client.py` | Đứng trong PATH của pane CAO thử dưới tên `claude`. Ghi argv nó nhận (`--session-id` che còn 8 ký tự), đặt tty ở raw, nối socket của cổng, chuyển byte và SIGWINCH. Pane bị hangup thì đóng socket và thoát |
| `run_probe.py` | `--plan`: in mọi việc, thư mục, lệnh, tệp unit và bước dọn, không làm gì. `--self-test`: thử hai tệp trên với một `claude` giả qua một socket unix tạm (không systemd, không CAO, không Claude thật, không git). `--run --scratch DIR`: chạy thật |

## Chạy

```sh
python3 docs/evidence/2026-12-14-stage2-probe/run_probe.py --plan --scratch <thư mục tạm>
python3 docs/evidence/2026-12-14-stage2-probe/run_probe.py --self-test [--scratch <thư mục tạm>]
# Chỉ khi Linh đã đồng ý Bước 2 (★) với đúng nội dung --plan in ra:
python3 docs/evidence/2026-12-14-stage2-probe/run_probe.py --run --scratch <thư mục tạm> [--pause 90]
```

`--run` dừng trước khi làm gì nếu thiếu công cụ, cổng 9899 bận, hay đã có tệp unit, thư mục run, nhánh hoặc
container cùng tên. Phần dọn luôn chạy, kể cả khi một bước hỏng.

## Riêng tư

- Màn hình, argv, câu trả lời và sổ của cổng nằm ở `<scratch>/probe-raw/`, không bao giờ vào repo.
- Khối Markdown `--run` in ra chỉ có số đếm, có/không, số giây và mã thoát. Trước khi chép vào tệp số đo, chạy lệnh
  `grep` riêng tư ghi ở Task 1 của plan chặng 2 (tìm địa chỉ email và tên tài khoản trên máy): phải rỗng.
- Kịch bản M7 chỉ in tên lệnh, mã thoát, số dòng và số ký tự của đầu ra; không in giá trị nào.
- `~/.claude.json` chỉ được tìm một chuỗi (đường dẫn thư mục run thử) trong bộ nhớ; nội dung không in, không lưu.

## Khác với lời dặn của plan (và vì sao)

- `git worktree add` có thêm `--no-track`: không có nó Git ghi mục `branch.agent/probe-….*` vào `.git/config` của
  repo thật, và phép so mã băm `config --list --local` trước/sau của M3 không còn nói gì.
- tmux của CAO thử được gọi qua một tệp sh đặt `LD_LIBRARY_PATH` (như `deploy/box/shims/tmux`), không đặt biến đó
  cho cả `cao-server`: CAO bỏ các biến nạp mã khỏi env của pane, và Python của `cao-server` không cần thư viện đó.
- `TMUX_TMPDIR` của CAO thử trỏ vào thư mục tạm, nên `tmux -L default kill-server` với biến đó chỉ dừng đúng máy chủ
  tmux của CAO thử.
- Bước M5 giữ terminal sống `--pause` giây sau khi trả lời (để Linh nhìn Remote Control), rồi tự gửi `/exit` và xoá
  terminal, đúng thứ tự CAO làm khi bước tự đóng. Số giây đóng được đo riêng và cộng vào phần ngoài hạn bước.
