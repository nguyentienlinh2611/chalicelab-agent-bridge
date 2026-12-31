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
`timeout 60` cho mỗi lệnh pytest. Lệnh dưới đây chép từ log của phiên đã đo, chạy ở
`/home/linhnt2611/Documents/chalicelab-runs/wf-20261231-154032-f94a/chalicelab-agent-bridge`.

Lượt đỏ (helper R1 ở `e276510`, test mới chưa commit), giới hạn lệnh của công cụ 90000 ms:

```
S=/tmp/claude-1000/s/503896489987/scratchpad; mkdir -p $S; df -i /tmp | tail -1
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$PWD/src
s=$(date +%s.%N); timeout 60 /home/linhnt2611/Documents/chalicelab-agent-bridge/.venv/bin/python -m pytest -q -p no:cacheprovider --basetemp=$S/bt-red tests/test_local_push.py -k "linked or dot_git" 2>&1 | grep -E "passed|failed|^FAILED|^E  " | head -60; echo exit=${PIPESTATUS[0]}; echo "s=$(echo "$(date +%s.%N)-$s"|bc)"
```

Hai lượt xanh ở `ec52ed3`, giới hạn lệnh của công cụ 200000 ms (cùng lời gọi có `git commit` trước đó):

```
S=/tmp/claude-1000/s/503896489987/scratchpad
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$PWD/src
P=/home/linhnt2611/Documents/chalicelab-agent-bridge/.venv/bin/python
N="tests/test_local_push.py tests/test_gateway.py::test_host_first_call_fetches_and_shows_repos_and_deliver tests/test_hostexec.py::test_push_from_the_claude_env_fails_at_branch_and_works_at_pr"
df -i /tmp | tail -1
for mode in normal inherited; do
  s=$(date +%s.%N)
  if [ $mode = normal ]; then timeout 60 $P -m pytest -q -p no:cacheprovider --basetemp=$S/bt-$mode $N > $S/$mode.log 2>&1; rc=$?
  else env GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=remote.origin.pushurl GIT_CONFIG_VALUE_0=/nonexistent/agent-bridge-no-push timeout 60 $P -m pytest -q -p no:cacheprovider --basetemp=$S/bt-$mode $N > $S/$mode.log 2>&1; rc=$?; fi
  echo "$mode exit=$rc wall=$(echo "$(date +%s.%N)-$s"|bc)"; grep -E "passed|failed|^FAILED" $S/$mode.log | tail -6
done
df -i /tmp | tail -1
env | grep -c '^GIT_CONFIG'
s=$(date +%s.%N); timeout 60 $P -m pytest -q -p no:cacheprovider --collect-only tests/test_local_push.py 2>&1 | tail -1
git show 03db3c1:tests/test_local_push.py | grep -c "^def test_"; grep -c "^def test_" tests/test_local_push.py
rm -rf $S/bt-red $S/bt-normal $S/bt-inherited $S/rx; df -i /tmp | tail -1; git status --short
```

Kiểm tay `<bare>/.git` — **historical incomplete**: chỉ `git push` có `timeout 60`; lệnh dựng repo và lệnh đọc ref
không có timeout, và không có elapsed toàn lượt. Không dựng lại, không dùng làm bằng chứng cho budget; bằng chứng có
giới hạn thời gian là mục "Lượt đo có timeout tổng (R3)".

```
( cd $S && rm -rf rx && mkdir rx && cd rx && export GIT_CONFIG_NOSYSTEM=1 HOME=$S/rx && git init -q -b main src && git -C src -c user.name=t -c user.email=t@t commit -q --allow-empty -m b && git init -q --bare o.git && git init -q --bare out.git && echo "gitdir: $S/rx/out.git" > o.git/.git && timeout 60 git -C src push -q $S/rx/o.git main; echo push=$?; echo "o.git: [$(git --git-dir=o.git for-each-ref)]"; echo "out.git: [$(git --git-dir=out.git for-each-ref)]" )
```

| Lượt | Kết quả | pytest | Cả lệnh | Exit |
| --- | --- | --- | --- | --- |
| đỏ (R1) | 12 failed (`DID NOT RAISE Unsafe`), 2 passed, 52 deselected | 1.31s | 1.95s | 1 |
| normal | 68 passed | 4.34s | 4.98s | 0 |
| inherited guard | 67 passed, 1 failed | 5.25s | 5.88s | 1 |

Số test trong `tests/test_local_push.py`: 66 ở R2 (`--collect-only`), 6 hàm `test_` thành 9. Cộng hai node ngoài tệp: 68.
52 ở R1 (54 với hai node) suy từ `52 deselected` của lượt đỏ, không phải lượt đếm riêng.

Inode `/tmp` (tmpfs, `df -i`, tổng 1048576, đã dùng):

| Thời điểm | Đã dùng | Trống |
| --- | --- | --- |
| trước lượt đỏ | 975787 | 72789 |
| trước lượt xanh (còn scratch của lượt đỏ) | 977566 | 71010 |
| sau hai lượt xanh | 991888 | 56688 |
| sau khi xoá scratch của run | 975789 | 72787 |

## Chạy lại sau review (đầu nhánh `109a3d6`, mã không đổi: hai blob trùng bảng trên)

Cùng khối lệnh "hai lượt xanh", từ `S=` tới `df -i` sau vòng lặp, với `S=/tmp/claude-1000/s/748087625576/scratchpad`;
giới hạn lệnh của công cụ 150000 ms. Sau đó:

```
rm -rf $S/bt-normal $S/bt-inherited $S/normal.log $S/inherited.log; df -i /tmp | tail -1; git status --short
```

| Lượt | Kết quả | pytest | Cả lệnh | Exit |
| --- | --- | --- | --- | --- |
| normal | 68 passed | 4.52s | 5.18s | 0 |
| inherited guard | 67 passed, 1 failed (node ở mục Hạn chế) | 4.87s | 5.51s | 1 |

Inode `/tmp` đã dùng: trước 975794, sau hai lượt 990116, sau khi xoá scratch 975794.

## Lượt đo có timeout tổng (R3)

Đo ở `f8df0a9cbce4fc2d9694a14d21b85387dbe0b31a` (run `wf-20261231-160034-902c`), cây `src`, `deploy`, `tests` sạch.
Blob được đo: `tests/local_push.py` = `a891edeb7a950d369f315d09f2c1ae427ed94474`,
`tests/test_local_push.py` = `28fdae3ec281818af1e641c0c57ceced8dc394cf` (trùng bảng trên).

Chạy tại gốc worktree của run bằng `timeout 120 bash /tmp/claude-1000/s/735038523419/scratchpad/run.sh`, nội dung tệp:

```
S=/tmp/claude-1000/s/735038523419/scratchpad/r3
export S
t0=$(date +%s.%N)
timeout -k 5 110 bash -c '
set -u
mkdir "$S" || exit 90
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$PWD/src
P=/home/linhnt2611/Documents/chalicelab-agent-bridge/.venv/bin/python
git rev-parse HEAD HEAD:tests/local_push.py HEAD:tests/test_local_push.py
git status --short -- src deploy tests
$P -c "import agent_bridge; print(agent_bridge.__file__)"
echo "inherited GIT_CONFIG* vars: $(env | grep -c "^GIT_CONFIG")"
df -i /tmp | tail -1
fail=0
for mode in normal inherited; do
  s=$(date +%s.%N)
  if [ $mode = normal ]; then
    $P -m pytest -q -p no:cacheprovider --basetemp=$S/bt-$mode tests/test_local_push.py -k "linked or dot_git" > $S/$mode.log 2>&1; rc=$?
  else
    env GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=remote.origin.pushurl GIT_CONFIG_VALUE_0=/nonexistent/agent-bridge-no-push \
      $P -m pytest -q -p no:cacheprovider --basetemp=$S/bt-$mode tests/test_local_push.py -k "linked or dot_git" > $S/$mode.log 2>&1; rc=$?
  fi
  echo "$mode exit=$rc wall=$(echo "$(date +%s.%N)-$s" | bc)"; tail -4 $S/$mode.log
  [ $rc = 0 ] || fail=1
done
df -i /tmp | tail -1
rm -rf "$S"
df -i /tmp | tail -1
exit $fail
'
rc=$?
echo "block exit=$rc wall=$(echo "$(date +%s.%N)-$t0" | bc)"
```

Output:

```
f8df0a9cbce4fc2d9694a14d21b85387dbe0b31a
a891edeb7a950d369f315d09f2c1ae427ed94474
28fdae3ec281818af1e641c0c57ceced8dc394cf
/home/linhnt2611/Documents/chalicelab-runs/wf-20261231-160034-902c/chalicelab-agent-bridge/src/agent_bridge/__init__.py
inherited GIT_CONFIG* vars: 0
tmpfs          1048576 975811 72765   94% /tmp
normal exit=0 wall=1.394223548
..............                                                           [100%]
14 passed, 52 deselected in 0.77s
inherited exit=0 wall=1.396909439
..............                                                           [100%]
14 passed, 52 deselected in 0.78s
tmpfs          1048576 978905 69671   94% /tmp
tmpfs          1048576 975810 72766   94% /tmp
block exit=0 wall=2.856240586
outer exit=0
```

| Lượt | PASS | FAIL | Exit | Wall |
| --- | --- | --- | --- | --- |
| normal | 14 | 0 | 0 | 1.39s |
| inherited guard | 14 | 0 | 0 | 1.40s |
| cả khối (giới hạn 120s) | 28 | 0 | 0 | 2.86s |

Inode `/tmp` đã dùng: trước 975811, sau hai lượt 978905, sau khi xoá scratch riêng 975810.

## `git diff --check` với base (R3, sau review)

Chạy tại gốc worktree của run `wf-20261231-160034-902c`, base `ab8c759831a772d660dcb657cfe6b3541dbdb0b0`,
HEAD `95ba96cd2d89ed1e9a5610c595e9c67671d9b513`:

```
git diff --check ab8c759831a772d660dcb657cfe6b3541dbdb0b0 95ba96cd2d89ed1e9a5610c595e9c67671d9b513; echo "exit=$?"
```

Output (không có dòng lỗi nào):

```
exit=0
```

Lần kiểm này chạy sau khi PR #18 đã mở; tệp này không có kết quả ghi lại của lần kiểm trước khi mở PR, nên không
khẳng định bước đó. Commit thêm mục này chỉ đổi tệp này và được kiểm lại bằng cùng lệnh trước khi push.

## Hạn chế

- Đỏ có sẵn khi kế thừa lớp chặn, không đổi từ R1: `test_push_from_the_claude_env_fails_at_branch_and_works_at_pr`.
- R1 không ghi inode trước/sau và thời gian từng lệnh ngoài pytest; không dựng lại.
- Helper vẫn không kiểm hook, và kiểm rồi mới push, không khoá (như R1).
- Không chạy cả tệp rộng hay full suite. Lệnh kiểm của Bridge cho run này chưa có lúc viết.
