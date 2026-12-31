# AB-CHECK-HARNESS-R1: bằng chứng harness push cục bộ (2026-12-31)

Nền: `main` = `ab8c759831a772d660dcb657cfe6b3541dbdb0b0`. Commit được đo: `35f7a2646553e9e1737878d20e82a78bc9c0b40a`.
Commit sau nó trên nhánh này chỉ thêm tệp này.

| Commit | Nội dung |
| --- | --- |
| `6e6f3b4` | cherry-pick `f544cb71eaec3a5cef93336d9defba2bda5b6ae3` (run `wf-20261231-122226-5dd5`); `git diff f544cb71 6e6f3b4` rỗng; 6 tệp, +270/-40; commit gốc giữ nguyên |
| `35f7a26` | sửa một lỗ thật của helper (dưới), thêm một test |

`git diff --shortstat ab8c759 35f7a26`: 6 tệp, +282/-40, đều dưới `tests/`. `src/` và `deploy/` không đổi.

| Tệp | Blob ở `35f7a26` |
| --- | --- |
| `tests/local_push.py` | `749dbd2fba70b8f9e996ea2646b852ab29f0c926` |
| `tests/test_local_push.py` | `19d873d7cdb24e64bfc88c3a2c78002390fea52d` |
| `tests/test_finalize.py` | `adbe06bd738cc4dbd1bab6d918fd8e104886a852` |
| `tests/test_gateway.py` | `cf279dee4437a6af64c01bd716610926c10091f1` |
| `tests/test_hostexec.py` | `b510e4f78e623e3343472039868d52bc3b8166d7` |
| `tests/test_rundir.py` | `9fc3cb7ace1f2ef65681c7d55fbac7b277cefd54` |

## Lỗ đã sửa: `GIT_CONFIG`

`GIT_CONFIG=<tệp>` làm `git config` (bước xác minh) chỉ đọc tệp đó, còn `git push` vẫn đọc config thường. Với
`remote=<đường dẫn>`, một `url.<ngoài>.insteadOf` trong repo nguồn lọt qua bước xác minh. Test mới
`test_refuses_git_config_variable_that_hides_a_rewrite`: trước khi sửa 2/2 đỏ (`DID NOT RAISE Unsafe`, exit 1); sau khi
sửa (thêm `GIT_CONFIG` vào `_REDIRECTS`) qua.

## Test

Venv sẵn có của checkout (chỉ đọc), mã lấy từ `src/` của worktree, `--basetemp` riêng dưới `/tmp`, `timeout 90` mỗi lệnh.

```
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$PWD/src
N="tests/test_local_push.py
 tests/test_gateway.py::test_host_first_call_fetches_and_shows_repos_and_deliver
 tests/test_gateway.py::test_plan_says_which_repos_get_a_button
 tests/test_gateway.py::test_host_recall_uses_approved_base_without_fetching
 tests/test_finalize.py::test_finalize_reports_a_run_commit_on_origin_main_at_both_levels
 tests/test_rundir.py::test_a_push_of_the_run_branch_changes_only_its_own_config_keys
 tests/test_hostexec.py::test_push_from_the_claude_env_fails_at_branch_and_works_at_pr
 tests/test_hostexec.py::test_check_env_follows_the_level_of_the_run"
<venv>/bin/python -m pytest -q -p no:cacheprovider --basetemp=<tmp> $N
env GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=remote.origin.pushurl GIT_CONFIG_VALUE_0=/nonexistent/agent-bridge-no-push \
  <venv>/bin/python -m pytest -q -p no:cacheprovider --basetemp=<tmp> $N
```

| Chế độ | Kết quả | Thời gian | Exit |
| --- | --- | --- | --- |
| normal | 64 passed | 7.4s | 0 |
| inherited guard | 63 passed, 1 failed | 7.5s | 1 |

Kiểm tay linked worktree (script tạm, không commit): `local_push` từ worktree phụ, `set_upstream=True` và
`remote=<đường dẫn>`, có và không có lớp chặn: push đúng bare đích, upstream `origin/side`, exit 0.

## Hạn chế

- Đỏ có sẵn khi kế thừa lớp chặn: `test_push_from_the_claude_env_fails_at_branch_and_works_at_pr` (real guard test) đọc
  `git remote get-url --push origin` bằng env của tiến trình test nên thấy `/nonexistent/agent-bridge-no-push`. Test giữ
  nguyên. `test_check_env_follows_the_level_of_the_run` qua ở cả hai chế độ.
- Linked worktree chưa có test trong repo, chỉ có lượt kiểm tay ở trên.
- Helper không kiểm hook: `--no-verify` chỉ bỏ `pre-push`; hook phía nhận của bare đích và hook khác của repo nguồn
  (vd. `reference-transaction`) vẫn chạy, với env đã bỏ lớp chặn. Hook không đổi đích của lệnh push. Chỉ dùng trong test
  trên repo do chính test dựng.
- Kiểm rồi mới push, không khoá: không chống một tiến trình khác đổi config xen giữa.
- Không chạy cả tệp rộng hay full suite. Lệnh kiểm của Bridge cho run này chưa có lúc viết.
