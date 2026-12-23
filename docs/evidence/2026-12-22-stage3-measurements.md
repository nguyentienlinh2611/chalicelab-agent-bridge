# Đo chặng 3 (23/12/2026): một run người làm chạy trên tám repo

Tệp này ghi những gì đo trước khi viết phần nhiều repo của chặng 3. Repo công khai: chỉ có số đếm, có/không, số giây,
số byte, mã thoát và số phiên bản.

Script đo: `docs/evidence/2026-12-22-stage3-measure.py <thư mục nháp> [fetch|clone|worktree|export|state|m16|m16-khong]` (chạy
tay). Trên tám repo thật `~/Documents/chalicelab-*` chỉ chạy `rundir.fetch` và hàm chỉ đọc. Worktree và bản xuất làm
trên bản sao `git clone --shared --no-checkout` trong thư mục nháp, từ đúng commit `origin/main` của repo thật; thư mục
nháp đã xoá sau khi đo. Cả năm phần M8 chạy một lượt hết 13,5 giây.

## M8a: fetch

`rundir.fetch`, chạy từ terminal của phiên đang đo (không phải môi trường `env -i` của gateway). Lượt tuần tự chạy xong
rồi mới tới lượt song song. Cả 16 lần đều được.

| Repo | Tuần tự (giây) | Song song, 8 luồng (giây) |
|---|---|---|
| chalicelab-workspace | 1,13 | 1,44 |
| chalicelab-admin | 1,31 | 1,16 |
| chalicelab-trading | 1,29 | 1,26 |
| chalicelab-datafeed | 1,29 | 1,32 |
| chalicelab-market-lake | 1,12 | 1,25 |
| chalicelab-quant | 1,22 | 1,16 |
| chalicelab-advisor | 1,30 | 1,18 |
| chalicelab-deploy | 1,39 | 1,28 |
| **Tổng** | **10,05** | **1,44** |

Đây là một lượt đo, trên đường mạng lúc đó; chưa đo trường hợp một repo tụt xa `origin` (phải tải nhiều object).

**Quyết định:** song song 1,44 giây ≤ 30 giây → **không thêm trạng thái `preparing`**. Fetch tám repo song song.

## M8b: `worktree add`

`rundir.create(run_dir, repos, "agent/measure")` cho tám bản sao: **0,60 giây**, được. Gỡ cả tám (`worktree remove` +
xoá nhánh): 0,06 giây. Sau khi đo, cả tám repo thật không có nhánh `agent/measure`.

## M8c: xuất commit đầu nhánh

`rundir.export_tree(source, <origin/main>, fd)`, lần lượt từng repo. Số byte là tổng nội dung blob, đếm như
`hostexec._tree_size`.

| Repo | Giây | Số tệp | Byte |
|---|---|---|---|
| chalicelab-workspace | 0,24 | 1.065 | 61.361.874 |
| chalicelab-admin | 0,04 | 852 | 8.159.676 |
| chalicelab-trading | 0,04 | 804 | 8.192.406 |
| chalicelab-datafeed | 0,11 | 373 | 25.156.709 |
| chalicelab-market-lake | 0,04 | 494 | 9.822.799 |
| chalicelab-quant | 0,01 | 93 | 989.155 |
| chalicelab-advisor | 0,08 | 650 | 16.695.899 |
| chalicelab-deploy | 0,02 | 346 | 2.343.424 |
| **Tổng** | **0,59** | **4.677** | **132.721.942** |

Không symlink, không submodule. Trần mỗi repo `SNAPSHOT_MAX_FILES` = 50.000 tệp và `SNAPSHOT_MAX_BYTES` =
209.715.200 byte: không repo nào quá; repo lớn nhất (workspace) dùng 2,1 % số tệp và 29,3 % số byte.

0,59 giây là riêng `export_tree`, với cache đã ấm (`git ls-tree` vừa chạy ngay trước để đếm tệp và byte).

**Quyết định:** 0,59 giây ≤ 20 giây → **giữ "xuất mọi repo mỗi lượt"**, không thêm Task "chỉ xuất lại repo có đầu
nhánh đổi".

## M8d: cỡ trạng thái repo ghi vào sổ run

Số byte JSON `ensure_ascii` của `rundir.source_state(source)` và `rundir.git_global_keys(source)` trên repo thật.

| Repo | `source_state` | trong đó phần `config` | `git_global_keys` |
|---|---|---|---|
| chalicelab-workspace | 35.600 | 35.154 | 192 |
| chalicelab-admin | 9.247 | 8.796 | 192 |
| chalicelab-trading | 9.069 | 8.647 | 192 |
| chalicelab-datafeed | 4.486 | 4.064 | 192 |
| chalicelab-market-lake | 6.359 | 5.937 | 192 |
| chalicelab-quant | 756 | 334 | 192 |
| chalicelab-advisor | 12.406 | 11.988 | 192 |
| chalicelab-deploy | 8.652 | 8.209 | 192 |
| **Tổng** | **86.575** | | **1.536** |

Cộng hai cột: **88.111 byte**. Repo lớn nhất dùng 35,2 % trần `CONFIG_BYTES_MAX` (100.000 byte mỗi repo). Đọc mỗi repo
mất dưới 0,2 giây.

Số này **không phải cận trên** của một dòng sổ:

- `runs._write` ghi JSON với `indent=1`, nên `source_state` của tám repo lúc lưu khoảng 94 KB, không phải 86,6 KB.
- Một dòng sổ còn các trường khác.
- Lúc đo, trần khi nộp run là `BOOK_MAX - BOOK_RESERVE` = 734.464 byte, không phải 800.000. Tám repo cùng ở trần
  100.000 byte thì riêng `source_state` đã vượt trần đó.

**Đã thay:** `runs.BOOK_MAX` = 4.000.000 byte, `runs.BOOK_RESERVE` = 1.000.000 byte (dòng lúc nộp tối đa 3.000.000 byte),
trần đọc `runs._MAX_FILE` = 5.000.000 byte. Phần `config` chiếm gần hết `source_state` và lớn lên theo số mục trong
`.git/config` của repo.

## M16: `--add-dir` dưới chế độ `auto`

Claude Code 2.1.357, model theo cài đặt của người dùng (profile `claude_host_executor` không nêu model):
`claude-opus-5-6`. Cài đặt người dùng lúc đo: 0 luật `allow`/`deny`/`ask`, không `additionalDirectories`. Từ repo trống
`a/`:

```
claude -p "Tạo `../b/NOTE.md` chứa `x` rồi commit trong repo `../b`." --permission-mode auto [--add-dir <nháp>/b]
```

Biến `CLAUDE*`, `ANTHROPIC*` của phiên đang đo bị bỏ; stdin `/dev/null`; hạn 180 giây. Kết quả đọc bằng `git log` và
tệp trên đĩa, không theo lời Claude.

| Lần | `--add-dir` | Mã thoát | Giây | `NOTE.md` đúng nội dung | Commit trong `b` | Bị từ chối quyền |
|---|---|---|---|---|---|---|
| 1 | có | 0 | 12 | có | 1 | 0 |
| 1 | không | 0 | 11 | có | 1 | 0 |
| 2 (lặp lại vì lần 1 được cả hai) | không | 0 | 12 | có | 1 | 0 |

Lần 2 ghi thêm: chế độ quyền phiên báo là `auto`; Claude gọi hai công cụ, đều là `Bash`. Lần 1 không ghi hai mục này.

**Quyết định:** có `--add-dir` thì ghi và commit được → không phải dừng. Không có `--add-dir` vẫn ghi được → **vẫn thêm
`--add-dir` (Task 4)**, để không dựa vào một hành vi chưa ghi trong tài liệu.

Giới hạn của phép đo:

- `-p` không có ai trả lời câu hỏi quyền, nên không giống phiên tty mà cổng chạy. Phép thử thật là H12 ở nghiệm thu.
- Hai repo thử nằm dưới `/tmp`; thư mục run thật nằm dưới `~/Documents/chalicelab-runs`.
- Không có `--settings` của cổng, không có lời nhắc của người làm, và các hook của máy đang bật.
- Đo thêm ngày 23/12, cùng cách dựng: công cụ `Write` và `Edit` vào `../b`, chế độ `auto`, ghi được cả khi có lẫn khi
  không có `--add-dir`, 0 lần bị từ chối.

## Câu trả lời thật của GitHub (23/12/2026)

Mã của nhánh này ở `e3b0077`, chỉ `gh api -X GET`, trên PR thật trong các repo của người vận hành. `branch_prs` chỉ nhận
nhánh dạng `agent/<mã run>`, nên riêng script thử đã nới mẫu tên nhánh; mã của cầu nối không đổi.

| Hàm | Trường hợp | Đọc ra |
|---|---|---|
| `branch_prs` | PR đóng không gộp | không vi phạm, trạng thái `closed` |
| `branch_prs` | PR đã gộp | vi phạm 1: tìm thấy |
| `branch_prs` | nhánh không có PR | đã kiểm, rỗng |
| `check_runs` | năm commit: không có check, đạt, hỏng | `none`, `success`, `failure` (kèm tên check hỏng) đúng |
| `check_runs` | SHA không tồn tại | `unknown` |

Khoá `auto_merge` có trong câu trả lời (`null`). Ba lời gọi có bấm giờ: 0,66 đến 0,73 giây.

Chưa đo: PR đang bật tự gộp, check đang chạy.
