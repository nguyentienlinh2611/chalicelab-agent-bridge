# AB-CHECK-HARNESS-R2: bằng chứng sửa blocker review-1 của PR #16 (2026-12-31)

Nền: `main` = `ab8c759831a772d660dcb657cfe6b3541dbdb0b0`. Commit được đo: `ec52ed3df8a03945f152b712b730be67142168a8`.
Commit sau nó trên nhánh này chỉ thêm tệp này.

Ba commit R1 (`6e6f3b4`, `35f7a26`, `03db3c1`) được cherry-pick thành `09d682c`, `edb1558`, `e276510`. Trước khi sửa,
`git diff 03db3c1 e276510` rỗng và hai tree cùng là `45c9b00c5904f40f846781ca36a249c8b3a05376`.
R2 chỉ đổi `tests/local_push.py`, `tests/test_local_push.py` và thêm tệp này.

| Tệp | Blob ở `ec52ed3` |
| --- | --- |
| `tests/local_push.py` | `a891edeb7a950d369f315d09f2c1ae427ed94474` |
| `tests/test_local_push.py` | `28fdae3ec281818af1e641c0c57ceced8dc394cf` |

## Sửa

- Repo nguồn: đọc `.git`, `gitdir:` và `commondir` từ đĩa; mỗi thành phần đường dẫn không được là symlink, đích phải
  nằm trong `root`; kết quả `--absolute-git-dir` và `--git-common-dir` của git phải trùng; cả hai thư mục qua
  `_plain_repo`. Đọc không được thì `Unsafe`. `repo` giờ phải là gốc worktree (mọi fixture hiện có đã vậy).
- Bare đích: `--absolute-git-dir` phải bằng đúng đích, và đích không được chứa mục `.git`.
- Lỗ thứ hai, tìm thấy khi soát đích: `git push <bare>` thử `<bare>/.git` trước. Kiểm tay (git 2.53.0): gitfile
  `o.git/.git` trỏ sang `out.git` làm ref `main` vào `out.git`, `o.git` không nhận gì, exit 0.

## Test

Venv sẵn có của checkout (chỉ đọc), mã lấy từ `src/` của worktree, `--basetemp` riêng dưới scratchpad `/tmp` của phiên,
`timeout 60` mỗi lệnh.

```
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$PWD/src
# đỏ, helper R1 (e276510) với test mới:
timeout 60 <venv>/bin/python -m pytest -q -p no:cacheprovider --basetemp=<tmp> tests/test_local_push.py -k "linked or dot_git"
# xanh, ec52ed3:
N="tests/test_local_push.py
 tests/test_gateway.py::test_host_first_call_fetches_and_shows_repos_and_deliver
 tests/test_hostexec.py::test_push_from_the_claude_env_fails_at_branch_and_works_at_pr"
timeout 60 <venv>/bin/python -m pytest -q -p no:cacheprovider --basetemp=<tmp> $N
env GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=remote.origin.pushurl GIT_CONFIG_VALUE_0=/nonexistent/agent-bridge-no-push \
  timeout 60 <venv>/bin/python -m pytest -q -p no:cacheprovider --basetemp=<tmp> $N
```

| Lượt | Kết quả | pytest | Cả lệnh | Exit |
| --- | --- | --- | --- | --- |
| đỏ (R1) | 12 failed (`DID NOT RAISE Unsafe`), 2 passed, 52 deselected | 1.31s | 1.95s | 1 |
| normal | 68 passed | 4.34s | 4.98s | 0 |
| inherited guard | 67 passed, 1 failed | 5.25s | 5.88s | 1 |

Số test trong `tests/test_local_push.py`: 52 ở R1, 66 ở R2 (6 hàm `test_` thành 9). Cộng hai node ngoài tệp: 54 → 68.

Inode `/tmp` (tmpfs, `df -i`, tổng 1048576, đã dùng):

| Thời điểm | Đã dùng | Trống |
| --- | --- | --- |
| trước lượt đỏ | 975787 | 72789 |
| trước lượt xanh (còn scratch của lượt đỏ) | 977566 | 71010 |
| sau hai lượt xanh | 991888 | 56688 |
| sau khi xoá scratch của run | 975789 | 72787 |

## Hạn chế

- Đỏ có sẵn khi kế thừa lớp chặn, không đổi từ R1: `test_push_from_the_claude_env_fails_at_branch_and_works_at_pr`.
- R1 không ghi inode trước/sau và thời gian từng lệnh ngoài pytest; không dựng lại.
- Helper vẫn không kiểm hook, và kiểm rồi mới push, không khoá (như R1).
- Không chạy cả tệp rộng hay full suite. Lệnh kiểm của Bridge cho run này chưa có lúc viết.
