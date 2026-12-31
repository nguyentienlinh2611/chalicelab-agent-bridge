"""Chốt một run `host` đúng một lần, và dọn thư mục run sau này (`clean`, lệnh của người ở máy).

`finalize` đọc bảng đầu nhánh, gỡ worktree rỗng (hoặc giữ khi chuỗi còn câu hỏi đang mở), báo những gì run đã đổi
ngoài nhánh của nó mà không sửa gì, rồi ghi kết quả vào sổ run (`host.final`). Gọi lại thì trả đúng kết quả đã lưu.
Ở mức `merge`, run có commit ở ít nhất một repo giữ mọi worktree, kể cả worktree rỗng, tới khi `clean`: run đó còn có
thể được nối tiếp để sửa PR (CI đỏ), và lượt nối tiếp cần đủ worktree của chuỗi.

Thứ tự (R40): trong khoá sổ, `finalized_at` được ghi trước, nên cổng từ chối mọi việc mới của run và vòng canh của
phiên người làm giết phiên còn sống. Ngoài khoá sổ, `finalize` chờ khoá của chuỗi tối đa `FINALIZE_WAIT` giây. Không
giành được thì không gỡ gì.

Repo thật của Linh: module này không bao giờ đổi nhánh đang mở, index hay tệp chưa commit. Nó chỉ gỡ worktree
`agent/<run>` (bằng `git worktree remove`, rồi `os.rmdir` thư mục run khi rỗng, không bao giờ `rmtree`) và xoá nhánh
`agent/<run>`. Những gì run đổi ngoài nhánh đó (`source_changed`, `remote_refs_changed`, `containers_new`,
`memory_changed`) chỉ được báo.

Run có thể gồm nhiều repo: mọi phép xem origin và GitHub làm cho từng repo, và các trường `remote_branch`,
`remote_refs_changed`, `violations`, `github_writes_seen`, `prs` là {repo: giá trị}. Bảng chốt trước chặng 3 không có
`prs`, và ở ba trường `remote_refs_changed`, `violations`, `github_writes_seen` chỉ có một giá trị, cho repo chính;
`by_repo` đọc cả hai dạng. Việc mạng đi hai vòng, mỗi vòng mọi repo cùng lúc (`parallel.each`): origin trước, GitHub
sau, nên GitHub hết giờ không làm mất kết quả của origin. Repo nào hỏng hay hết hạn thì chỉ repo đó "không kiểm được".

Phát hiện push (`remote_refs_changed`) so sha256 của `git ls-remote origin` lúc tạo run với lúc chốt. Giới hạn:
- chỉ thấy sau khi push đã xảy ra, không chặn được nó;
- không thấy ref bị đổi rồi trả lại như cũ trước lúc chốt;
- ref do người khác đẩy lên origin trong lúc run chạy cũng làm nó đúng: báo, không kết luận ai đẩy.
Một lần `ls-remote` mỗi repo (`_origin_views`, mọi repo cùng lúc) trả lời cả ba câu: ref nào đổi, nhánh của run có trên
origin không, đầu nhánh main ở đâu.

Mức giao `pr` và `merge` (spec 18.3, 18.4; `level_pushes`): run được push nhánh của nó, mở PR và bình luận, nên ở đó
`remote_refs_changed` không thành `PUSH_WARNING` và không tự nó thành `needs_ack`; trường vẫn được ghi. Ở mức `branch`
(và mọi dòng sổ không đọc được mức) mọi thứ như cũ. Dấu vết của chính lần push không là repo nguồn bị đổi, ở mọi
mức: khoá cấu hình `branch.<nhánh của run>.*` (`_without_own`), tệp `.git/config` trong băm `gitdir` và ref
`refs/remotes/<remote>/agent/*` trong `tracking` (`rundir.source_state`). Mọi khoá, tệp, ref khác vẫn bị báo.

Hai vi phạm do code tìm ở mọi repo của run và ở mọi mức (`violations` của bảng chốt, spec 18.4), không dựa vào lời
kể của người làm:
- `merged_pr` (`branch_prs`): một PR có nhánh nguồn là nhánh của run mang `merged_at`, hay còn mở mà đã bật tự gộp
  (`auto_merge` khác null: nó sẽ gộp sau lúc chốt). PR gộp trước lúc run mở không tính. Một lời gọi `gh api -X GET`.
- `pushed_default` (`_pushed_default`): đầu `refs/heads/main` của origin khác lúc mở run (`remote_main_before`) và là
  một commit của run: nằm trên chuỗi cha đầu của nhánh kể từ base (`rundir.branch_has`), hay nhánh từng trỏ tới nó
  (reflog, `rundir.branch_log`: commit đã push rồi bỏ khỏi nhánh bằng `--amend` hay `reset`).
Thấy thì thành một câu trong `warnings` (nên `needs_ack`); gateway gửi Telegram và in ở `finish`. Không kiểm được
(`checked: false` kèm `reason`: `remote_unsafe`, `not_github`, `no_time`, tên lớp lỗi của `gh`, `page_full`,
`no_record_before`, `no_default_branch`, `default_branch_gone`, `origin_unreadable`, `commits_unreadable`) không bao
giờ đọc là sạch, và không phải vi phạm: không thành cảnh báo. Giới hạn: không biết AI gộp hay push (người làm mang
đúng tài khoản của Linh, nên Linh tự gộp PR trong lúc run mở cũng hiện); chỉ so ĐẦU nhánh main, nên commit của run nằm dưới một commit khác
không hiện; gộp kiểu squash hay merge commit do GitHub tạo chỉ `merged_pr` thấy; merge commit run tạo trên một nhánh khác
rồi push lên main thì không hiện; nhánh của run được rebase, fast-forward hay `reset` lên một main vừa đổi thì commit
đó đọc thành của run (báo nhầm, phía an toàn); PR mở từ một bản fork, repo ngoài run, nhánh khác main: không thấy.

PR của nhánh run (`prs`): cùng câu trả lời với `merged_pr`, kèm CI của commit đầu PR (`check_runs`: chỉ check run,
không đọc commit status). Để đọc, không phải để xét: CI hỏng hay không đọc được không thành cảnh báo hay `needs_ack`.
None là không đọc được, [] là không có PR nào.

Ghi qua `gh` hay API của GitHub (PR, issue, bình luận, release) nay được THẤY lúc chốt, vẫn không bị CHẶN
(`github_writes_seen`, `github_writes`): với mỗi repo được gọi origin mà `origin` là github.com, các lời gọi
`gh api -X GET` (user, bình luận issue/PR, bình luận review, issue/PR, Events API) liệt kê hoạt động của tài khoản
đang đăng nhập `gh` trong khoảng run mở (tới min(lúc chốt, lúc CAO báo xong + 120 s), thêm 60 s mỗi đầu). Cùng giới
hạn của `source_changed`: chỉ báo, không thành cảnh báo hay `needs_ack`; việc của chính Linh trong khoảng đó cũng hiện
(`note`); issue/PR của Linh mà người khác đổi chỉ là `issue_updated`, không phải lần ghi. Không bao giờ đọc thành
"không thấy ghi" khi chưa đọc đủ: lời gọi hỏng (chưa đăng nhập, không mạng, 404, quá hạn, JSON hay phần tử sai dạng)
cho `checked: false` kèm tên lớp lỗi; trang đầy cho `complete: false`; Events API có thể trễ (`note`). Người làm ghi
được cấu hình `gh` (~/.config/gh) nên cố ý giấu thì giấu được. Chỉ các repo của run, chỉ `GET`, không bao giờ in
stderr của `gh`; GitHub chỉ dùng phần còn lại của FINALIZE_BUDGET giây (hạn finish của hộp).

Sổ lệnh (Task 15, `ledger`): lúc chốt, các lần gọi công cụ trong bản ghi phiên của từng `session_id` của run (sổ cổng)
được rút ra, che bí mật và ghi đè `STATE/run/commands/<run_id>.json`. Đó là lời người làm tự ghi (nó sửa được bản ghi
phiên), không phải bằng chứng độc lập. Lỗi ở bước này chỉ thành `ledger_error` (tên lớp lỗi), không dừng việc chốt.

Lệnh tới origin chạy chương trình do cấu hình git chọn, mà người làm ghi được cả cấu hình của repo (thư mục .git chung
với worktree) lẫn cấu hình git chung của Linh. Nên:
- mọi lệnh tới origin ghim `--upload-pack=git-upload-pack`, `core.sshCommand=/usr/bin/ssh`,
  `protocol.ext.allow=never` (`rundir.REMOTE_FLAGS`); mọi lệnh git chạy với PATH=/usr/bin:/bin và không mang
  GIT_EXEC_PATH, GIT_SSH* hay GIT_CONFIG* của người gọi (`rundir._env`);
- `finalize` không gọi origin của một repo, và báo cho repo đó `remote_refs_changed: None`, `remote_branch: unknown`
  cùng `REMOTE_SKIPPED`, khi: thư mục .git chung của chính nó đã đổi (`gitdir`, `config`), không đọc được hay không có
  bản trước run; cấu hình git chung đọc từ nó (`rundir.git_global_state`) khác lúc tạo run hay không có bản ghi lúc đó
  (`git_global_before`). Repo khác vẫn được xem. Phiên người làm có thể còn sống (không giành được khoá chuỗi) thì
  không gọi origin nào. `clean` làm như vậy so với lúc run cuối của chuỗi bắt đầu.
Giới hạn còn lại: không thấy cấu hình người làm sửa rồi trả lại y như cũ trước lúc chốt; không che `~/.ssh/config`
(ProxyCommand chỉ chạy với remote ssh), hay cấu hình hệ thống.

`clean` không chạy `git worktree prune` (lệch brief, có chủ ý): prune xoá mục quản trị của mọi worktree mà thư mục
không có mặt lúc đó, kể cả worktree của Linh nằm trên ổ chưa gắn hay đã dời, và mất HEAD với index của nó. Thay vào
đó `clean` chỉ gỡ đúng mục mà `git worktree list` cho thấy là đường dẫn worktree của run, ở nhánh `agent/<chuỗi>`
(`worktree remove --force` gỡ được cả mục mà thư mục đã mất).

Mô hình đe doạ: người làm chạy bằng uid của Linh (Linh bỏ tường quanh nó ngày 10/12), nên các báo cáo ở đây chỉ để
tham khảo: bắt được nhầm lẫn, không bắt được người làm cố ý giấu. Mọi giá trị "trước run" (`source_before`,
`remote_refs_before`, `remote_main_before`, `git_global_before`, `containers_before`) nằm trong sổ run, mà người làm ghi được; nó cũng ghi
được cấu hình git của Linh và đọc được môi trường của mọi tiến trình cùng uid (kể cả gateway). Đổi cấu hình git chỉ
được báo một lần, trong bảng đã chốt; Task 10 bắt Linh xem bảng bằng `finish` (`needs_ack`, `acknowledged_at`) trước
khi cho run host kế tiếp. git luôn chạy từ `rundir.GIT` (/usr/bin/git hay /bin/git), và các chương trình con của nó
cũng không theo PATH của người gọi. `clean` giữ nhánh có ref khác là symref tới nó (đọc lại ngay trước khi xoá), không
bao giờ hỏi xoá nhánh đã push (theo lần chốt hay ref origin/<nhánh>), và hỏi (không giữ im) khi không kiểm được origin.

Chữ do người làm điều khiển (tiêu đề commit, tên tệp, bảng diff) được lưu sau khi ký tự điều khiển và ký tự định dạng
hiện thành \\uXXXX (`runs.plain`); tên (tệp, container, ghi nhớ) dùng `runs.plain_line`, nên một xuống dòng trong
tên không thành dòng mới trong bảng hay câu hỏi `xoa`. Gateway che bí mật thêm trước khi trả ra MCP.
"""
from __future__ import annotations

import contextlib
import errno
import fcntl
import json
import os
import re
import selectors
import shutil
import stat
import subprocess
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path

from agent_bridge import advisory, cao, ledger, parallel, rundir, runs

CHAIN_LOCKS = cao.STATE / "run" / "hostexec"    # khoá theo chuỗi; cổng (Task 6) dùng đúng thư mục này
GATE_LOG = cao.STATE / "run" / "hostexec.log"    # sổ của cổng: một dòng JSON mỗi việc (Task 6 `log_job`)
FINALIZE_WAIT = 20      # giây chờ khoá chuỗi; cổng nhả trong WATCH_EVERY + END_SEND + KILL_GRACE + SWEEP_MAX = 16 giây
REMOTE_REFS_TIMEOUT = 10
ROUND_MARGIN = 1        # giây hạn của một vòng `parallel.each` dài hơn hạn từng lệnh: lệnh hết hạn trước, có tên lỗi
LOG_MAX = 20_000_000    # byte đọc tối đa của sổ cổng
MEMORY_NOTE = "may include changes by other sessions of the user"
PUSH_WARNING = ("The refs on origin changed while the run was open: something was pushed to the remote, by this "
                "run or by someone else. Check the remote before trusting that nothing was pushed.")
MERGED_WARNING = ("A pull request of this run's branch is merged: {prs}. The executor is not allowed to merge; unless "
                  "the user merged it themselves, the run broke the delivery rule. Look at the repository.")
AUTO_WARNING = ("Auto-merge is enabled on an open pull request of this run's branch: {prs}. GitHub merges it as soon "
                "as its conditions are met. The executor is not allowed to enable it; unless the user enabled it "
                "themselves, the run broke the delivery rule. Look at the repository.")
DEFAULT_WARNING = ("A commit of this run ({sha}) is now the head of origin's main branch. The executor is not allowed "
                   "to push to the default branch; unless the user put it there themselves, the run broke the "
                   "delivery rule. Look at the repository.")
# ponytail: nhánh chính gắn cứng là `main`; repo có nhánh chính khác thì `pushed_default` là "không kiểm được"
# (`no_default_branch`). Nâng cấp: hỏi origin tên nhánh chính (`ls-remote --symref origin HEAD`) lúc mở run.
DEFAULT_REF = "refs/heads/main"
RULE_FOUND_MAX = 10     # PR giữ lại của mỗi repo trong bảng chốt (vi phạm, `prs`); check hỏng giữ lại của mỗi PR
REMOTE_SKIPPED = ("The server did not contact origin: the repository's shared git settings or the user's global git "
                  "settings changed during the run, could not be compared, or the executor may still be running. "
                  "Whether anything was pushed is unknown; check the remote.")
HEADS_UNREADABLE = ("the branch table of this repository could not be read when the run was closed: its worktree, the "
                    "run's branch or the real repository is damaged, moved or did not answer in time, so the closing "
                    "table has no repository rows. Look at them on the server.")
HEADS_PASSED = ("The branch table could not be read when the run was closed, although each repository could be read on "
                "its own right after, so the closing table has no repository rows. Look at the repositories on the "
                "server.")
HEADS_AGAIN = 5         # giây tối đa để hỏi lại từng repo (git trên máy) khi bảng đầu nhánh chung không đọc được
KEPT_RUNNING = "executor still running"
KEPT_UNREADABLE = "the branch table could not be read"
KEPT_ASKED = "the caller asked to keep the worktrees"
KEPT_QUESTION = "the run stopped with a question for the user"
KEPT_CONTINUATION = "a continuation of the chain ended without approval"
KEPT_FIXABLE = "the pull requests of the run may still need a fix"
KEPT_ADVICE = "a technical question of the run was not continued yet"
# Trần chữ do người làm điều khiển trong `final` (Task 10, C1): một tiêu đề commit hay tên tệp khổng lồ làm dòng sổ
# quá runs._MAX_FILE, book_read bỏ dòng đó, và mọi lớp bảo vệ `host` dựa vào dòng sổ thành mở. Trần tính theo byte mà sổ ghi
# (JSON ensure_ascii: một emoji là 12 byte), không theo ký tự. Mỗi danh sách tối đa _LIST_MAX phần tử; các danh sách
# theo repo và diff --stat còn chia cho số repo (sàn LIST_FLOOR, STAT_FLOOR), chỗ bị cắt ghi ở `truncated`. Bảng vẫn
# quá runs.BOOK_MAX thì lưu bảng tối thiểu (FINAL_TOO_LARGE).
FINAL_HEADROOM = 1024   # byte dòng sổ để trống sau bảng chốt (acknowledged_at, push_warned_at)
TEXT_MAX = 500          # byte JSON mỗi dòng commit, mỗi tên (tệp, container, ghi nhớ, khoá cấu hình)
STAT_MAX = 20_000       # byte JSON của diff --stat
LIST_FLOOR = 25
STAT_FLOOR = 5_000
CUT = " [cut]"
FINAL_TOO_LARGE = ("The closing table was too large for the run book, so only this summary was kept (no branch table, "
                   "file or memory lists). Look at the run directory and the repositories on the server.")
_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,127}")
# GitHub (Task 13, spec 17.2): chỉ đọc. GH là tệp cố định, không tìm theo PATH (PATH của Linh mở đầu bằng ~/.local/bin).
GH = "/usr/bin/gh"
GITHUB_TIMEOUT = 10     # giây mỗi lời gọi
GITHUB_BUDGET = 25      # giây tối đa cho vòng GitHub của một lần chốt: mọi repo chung một hạn, chạy cùng lúc
# finish của hộp có hạn socket 60 giây (options.GATE_JOB_SECONDS): GitHub chỉ dùng phần còn lại của chừng này giây kể
# từ lúc finalize bắt đầu (khoá chuỗi, docker, vòng origin đã tiêu trước), và bỏ hẳn (`no_time`) khi còn dưới
# GITHUB_MIN_LEFT giây
FINALIZE_BUDGET = 50
LEDGER_MARGIN = 5       # giây chừa sau sổ lệnh (Task 15) để còn ghi bảng chốt trong FINALIZE_BUDGET
GITHUB_MIN_LEFT = 5
GITHUB_ITEMS_MAX = 50
GITHUB_PAGE = 100       # per_page; một trang đầy là danh sách có thể chưa đủ (`complete: false`)
GITHUB_SLACK = 60       # giây ở hai đầu khoảng (đồng hồ GitHub lệch, sổ ghi submitted_at)
GITHUB_AFTER_FINISH = 120   # giây sau lúc CAO báo run xong vẫn tính (kịch bản gọi finish sau bước cuối)
GH_OUT_MAX = 16 << 20   # byte đọc tối đa từ một lời gọi `gh`
GITHUB_NOTE = ("GitHub activity by the bridge owner's account during the run; the operator's own actions in that "
               "window appear here too; this entry covers only the repository named in repo (each repository of the "
               "run has its own entry): writes to repositories outside the run, project boards or gists are not seen")
GITHUB_NOTE_MORE = ("issue_updated items are the owner's issues or pull requests that changed during the run, possibly "
                    "by someone else, and are not writes; events (pushes, releases, reviews, closing other people's "
                    "issues) can reach GitHub's Events API minutes to hours late, so an empty list does not prove "
                    "that nothing was written")
GITHUB_NOTE_INCOMPLETE = ("incomplete: a list filled its 100-entry page, so older activity in the window was not "
                          "read; more writes may exist")
GITHUB_FAILURES_SILENT = ("", "not_github", "remote_unsafe")   # lý do không phải lỗi: không nhắc qua Telegram
_GH_PART = re.compile(r"[A-Za-z0-9._-]{1,100}")
_GH_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
_GH_EVENT = re.compile(r"[A-Za-z]{1,40}Event")
_GH_URL = re.compile(r"https://github\.com/[A-Za-z0-9._/#-]{1,250}")
# Biến làm `gh` nói với host khác, in thêm hay hỏi lại: bỏ/ghim. Token (GH_TOKEN) và proxy giữ nguyên.
_GH_DROP = ("GH_HOST", "GH_REPO", "GH_DEBUG", "DEBUG", "GH_PAGER", "PAGER", "GH_ENTERPRISE_TOKEN",
            "GITHUB_ENTERPRISE_TOKEN")
_GH_ENV = {"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "GH_SPINNER_DISABLED": "1", "NO_COLOR": "1",
           "CLICOLOR": "0"}
_LIST_MAX = rundir.LIST_MAX
_plain = runs.plain
_plain_line = runs.plain_line


@contextlib.contextmanager
def chain_lock(chain: str, wait: float):
    """Khoá loại trừ của một chuỗi: `fcntl.flock` trên `CHAIN_LOCKS/<chain>.lock` (mở O_NOFOLLOW), thử lại tới `wait`
    giây. Trả True khi giành được, False khi hết giờ. Đóng tệp là nhả; tiến trình chết cũng nhả."""
    if not isinstance(chain, str) or not runs._REF.fullmatch(chain):
        raise ValueError("invalid chain")
    CHAIN_LOCKS.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(CHAIN_LOCKS / f"{chain}.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        deadline = time.monotonic() + max(0.0, wait)
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                got = True
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    got = False
                    break
                time.sleep(0.05)
        yield got
    finally:
        os.close(fd)


def _project_dir(path: Path | str) -> Path:
    """Thư mục dự án của Claude cho một thư mục làm việc (M1: mọi ký tự không phải chữ hay số thành `-`)."""
    return Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(path))


def _keep(entry: dict, keep_worktrees: bool | None, result_of: Callable[[str], dict | None],
          question: bool = False) -> str:
    """Lý do giữ worktree (R39, luật 6.9 bước 5), hoặc "" khi không giữ. Câu hỏi xét trước `keep_worktrees`: kịch bản
    hộp gọi finish (với `keep` tường minh và cờ `question`) trước khi ghi tệp kết quả."""
    res = result_of(entry["run_id"])
    status = res.get("status") if isinstance(res, dict) else None
    if question or status == "escalated:needs_input":
        return KEPT_QUESTION
    if keep_worktrees is not None:
        return KEPT_ASKED if keep_worktrees else ""
    if entry["chain"] != entry["run_id"] and status != "approved":
        return KEPT_CONTINUATION
    return ""


def _size(text: str) -> int:
    return len(json.dumps(text)) - 2


def _cap(text: str, limit: int = TEXT_MAX) -> str:
    """`text` cắt sao cho phần giữ lại tốn tối đa `limit` byte trong sổ, kèm CUT khi bị cắt."""
    if _size(text) <= limit:
        return text
    out, n = [], 0
    for c in text[:limit]:
        k = _size(c)
        if n + k > limit:
            break
        out.append(c)
        n += k
    return "".join(out) + CUT


def _names(items, plain=_plain_line, limit: int | None = _LIST_MAX) -> list[str]:
    return [_cap(plain(x)) for x in list(items)[:limit]]


def _list_cap(repos: int) -> int:
    """Số mục giữ lại của một danh sách theo repo, khi run có `repos` repo."""
    return max(LIST_FLOOR, _LIST_MAX // repos)


def _clean_row(row: dict, repos: int = 1) -> dict:
    """Một dòng bảng đầu nhánh của run `repos` repo, chữ do người làm điều khiển đã hiện ký tự lạ và có trần; chỉ dict,
    list, str, None. `truncated`: tên (đã sắp) các danh sách và `diff_stat` bị cắt ở đây hay đã bị rundir cắt ([] là
    không có), để không ai đọc số mục còn lại thành tổng."""
    limit, cut = _list_cap(repos), []
    out = {"base": row.get("base"), "head": row.get("head")}
    for key, plain in (("commits", _plain), ("uncommitted", _plain_line), ("agent_files", _plain_line)):
        items = list(row.get(key) or [])
        # rundir giữ tối đa LIST_MAX commit và tệp dở (agent_files thì không cắt): chạm trần đó là có thể còn nữa
        if len(items) > limit or (key != "agent_files" and len(items) >= rundir.LIST_MAX):
            cut.append(key)
        out[key] = _names(items, plain, limit)
    stat_max = max(STAT_FLOOR, STAT_MAX // repos)
    text = _plain(row.get("diff_stat") or "")
    # dòng "..." là `git diff --stat-count` đã bỏ bớt tệp
    if _size(text) > stat_max or any(x.strip() == "..." for x in text.split("\n")):
        cut.append("diff_stat")
    return {**out, "diff_stat": _cap(text, stat_max), "truncated": sorted(cut)}


def _source_changes(host: dict, config: dict[str, list[str]]) -> dict[str, list[str]]:
    """{tên repo: [khoá khác so với lúc tạo run]}; không đọc được thì ["unreadable"], thiếu bản trước thì
    ["no_record_before"]. Chỉ báo, không sửa gì (R41). `config` nhận {repo: [khoá cấu hình git của repo đã thêm, bỏ
    hay đổi giá trị]} (I3): chỉ tên khoá, không giá trị."""
    out = {}
    before_all = host.get("source_before") or {}
    for name, spec in host["repos"].items():
        before = before_all.get(name)
        try:
            now = rundir.source_state(Path(spec["source"]))
        except rundir.RunDirError:
            out[name] = ["unreadable"]
            continue
        if not isinstance(before, dict):
            out[name] = ["no_record_before"]
            continue
        before, now = _without_own(before, host["branch"]), _without_own(now, host["branch"])
        diff = sorted(k for k in set(before) | set(now) if before.get(k) != now.get(k))
        if diff:
            out[name] = diff
        b, a = before.get("config"), now.get("config")
        keys = _changed_keys(b, a)
        if keys:
            config[name] = keys
    return out


def _without_own(state: dict, branch: str) -> dict:
    """`state` (`rundir.source_state`) với phần `config` bỏ các khoá `branch.<nhánh của run>.<tên>`: `git push -u` và
    `gh pr create` ghi chúng vào .git/config chung (spec 18.4), và chúng chỉ có nghĩa khi git đứng trên nhánh của run.
    Chỉ đúng nhánh này: khoá của nhánh khác, và khoá có tiểu mục dài hơn (`branch.agent/<run>.x.merge`), vẫn được so.
    ponytail: tên khoá dài hơn rundir.CONFIG_NAME_MAX được lưu dạng rút gọn nên không khớp và vẫn bị báo (chỉ gặp
    với mã run trên 70 ký tự); cần thì so theo tên rút gọn."""
    cfg = state.get("config")
    if not isinstance(cfg, dict) or not isinstance(branch, str):
        return state
    own = re.compile(r"branch\." + re.escape(branch) + r"\.[A-Za-z0-9-]+")
    return {**state, "config": {k: v for k, v in cfg.items() if not (isinstance(k, str) and own.fullmatch(k))}}


# Hai khoá mà `git push -u` của mọi run để lại trong .git/config chung: chúng chỉ có nghĩa khi git đứng trên nhánh đó,
# không đổi gì ở `ls-remote origin`. `clean` bỏ qua chúng cho mọi nhánh run (F5), nếu không run đóng sau làm nhánh đã
# gộp của run trước không được xoá. `finalize` thì không: ở đó khoá của nhánh run khác vẫn bị báo.
_RUN_TRACKS = re.compile(r"branch\." + rundir._BRANCH.pattern + r"\.(?:remote|merge)")


def _clean_config(state: dict, branch: str) -> dict:
    return {k: v for k, v in _without_own(state, branch)["config"].items() if not _RUN_TRACKS.fullmatch(k)}


def level_pushes(entry: dict) -> bool:
    """Mức giao của run là `pr` hay `merge` (spec 18.3): push nhánh của run, mở PR và bình luận là việc mong đợi (gộp
    thì không: `merged_pr` vẫn là vi phạm). Dòng sổ không có mức, mức không đọc được hay mức khác đều là không: giữ mọi
    báo động của mức `branch`."""
    i = entry.get("inputs") if isinstance(entry, dict) else None
    return isinstance(i, dict) and i.get("deliver") in ("pr", "merge")


def _changed_keys(b, a) -> list[str]:
    """Tên khoá cấu hình đã thêm, bỏ hay đổi giá trị giữa hai bản {khoá: băm}; thiếu một bản thì []. Đủ mọi tên: người
    gọi cắt theo trần của mình."""
    if not (isinstance(b, dict) and isinstance(a, dict)):
        return []
    return _names(sorted(k for k in set(b) | set(a) if b.get(k) != a.get(k)), limit=None)


_UNSAFE_PARTS = {"gitdir", "config", "unreadable", "no_record_before"}


def _remote_safe(parts: list[str], global_before: str | None, source: Path, env: Mapping | None) -> bool:
    """Được gọi origin của một repo không: .git chung của chính nó còn như lúc tạo run (`parts`: các phần đã đổi), và
    cấu hình git chung mà git đọc khi đứng ở nó cũng vậy. Repo khác đổi không chặn repo này: nếu chặn, một dòng cấu
    hình sửa ở repo A che được lần push ở repo B. Thiếu bản ghi lúc tạo run là "đã đổi"."""
    if _UNSAFE_PARTS & set(parts):
        return False
    return global_before is not None and rundir.git_global_state(source, env) == global_before


def _origin_views(src: dict[str, Path], until: float, env: Mapping | None) -> dict[str, dict | None]:
    """Một lần `ls-remote` cho mỗi repo của `src`, cùng lúc, xong trước `until` (time.monotonic): mọi câu hỏi về origin
    lúc chốt đọc từ câu trả lời này. Hỏng hay quá hạn là None, chỉ cho repo đó."""
    wait = min(REMOTE_REFS_TIMEOUT, until - time.monotonic())
    got = parallel.each(src, lambda n: rundir.remote_view(src[n], timeout=wait, env=env),
                        deadline=time.monotonic() + wait + ROUND_MARGIN)
    return {n: v if isinstance(v, dict) else None for n, v in got.items()}


def _global_config_changed(host: dict, env: Mapping | None) -> list[str]:
    """Tên khoá cấu hình git chung đã đổi: gộp mọi repo, vì mỗi repo có thể kéo thêm tệp qua `includeIf`."""
    keys: set[str] = set()
    for name, spec in host["repos"].items():
        keys.update(_changed_keys(runs.before_of(host, "git_global_keys_before", name),
                                  rundir.git_global_keys(Path(spec["source"]), env)))
    return sorted(keys)


def _memory_changed(host: dict) -> list[str]:
    """Tên các tệp dưới thư mục ghi nhớ của mọi repo có mtime sau lúc run bắt đầu (R18); tệp của repo không phải repo
    chính mang tên repo. M1: ghi nhớ là của checkout chính; thư mục dự án của worktree cũng được xem vì Claude tạo nó
    cho bản ghi phiên. Không đi theo symlink."""
    since = host["started_at"]
    found: list[str] = []
    for name, spec in host["repos"].items():
        of = "" if name == host["primary"] else f"{name}: "
        for d in (_project_dir(spec["source"]) / "memory", _project_dir(Path(host["run_dir"]) / name) / "memory"):
            if not d.is_dir() or d.is_symlink():
                continue
            for top, subdirs, files in os.walk(d, followlinks=False):
                for f in files:
                    p = Path(top) / f
                    try:
                        if os.lstat(p).st_mtime > since:
                            found.append(of + _plain_line(str(p.relative_to(d))))
                    except OSError:
                        continue
                subdirs.sort()
    return _names(sorted(set(found)), limit=None)


def _session_ids(run_id: str) -> list[str]:
    """`session_id` của các việc `claude` của run trong sổ cổng, theo thứ tự, không trùng. Dòng không đọc được và
    `session_id` không phải mã trơn đều bị bỏ, nên một dòng giả không thành đường dẫn."""
    try:
        fd = os.open(GATE_LOG, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return []
    try:
        with os.fdopen(fd, "rb") as f:
            raw = f.read(LOG_MAX) if stat.S_ISREG(os.fstat(f.fileno()).st_mode) else b""
    except OSError:
        return []
    out: list[str] = []
    for line in raw.splitlines():
        try:
            d = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(d, dict) or d.get("job") != "claude" or d.get("run_id") != run_id:
            continue
        sid = d.get("session_id")
        if isinstance(sid, str) and _SESSION.fullmatch(sid) and sid not in out:
            out.append(sid)
    return out


def _sessions(run_id: str, ids: list[str] | None = None) -> list[str]:
    """Bản ghi phiên của các việc `claude` của run (`ids`: `_session_ids(run_id)` đã đọc, để sổ cổng chỉ đọc một
    lần lúc chốt). Chỉ trả đường dẫn có thật, viết dạng `~/.claude/projects/*/<id>.jsonl` (không lộ tên người dùng,
    kể cả trong tên thư mục dự án)."""
    projects = Path.home() / ".claude" / "projects"
    return [f"~/.claude/projects/*/{sid}.jsonl" for sid in (_session_ids(run_id) if ids is None else ids)
            if any(p.is_file() for p in projects.glob(f"*/{sid}.jsonl"))][:_LIST_MAX]


def _ledger(run_id: str, host: dict, ids: list[str], deadline: float) -> str | None:
    """Sổ lệnh (Task 15): rút từ bản ghi phiên của thư mục làm việc của người làm (run_dir/primary) và ghi đè
    `ledger.COMMANDS/<run_id>.json`, dừng đọc ở `deadline` (time.monotonic). Trả None, hay tên lớp lỗi: lỗi ở đây
    không bao giờ dừng việc chốt."""
    try:
        ledger.write(run_id, ledger.build(run_id, Path(host["run_dir"]) / host["primary"], ids, deadline=deadline))
    except Exception as e:      # noqa: BLE001 — sổ lệnh chỉ để tham khảo; bảng chốt phải được ghi
        return type(e).__name__
    return None


# ---------------------------------------------------------------- GitHub: thấy, không chặn (Task 13)

class GitHubCheckError(Exception):
    """Một lời gọi GitHub không cho câu trả lời dùng được. `reason` của kết quả là tên lớp con, không bao giờ là chữ
    của `gh` (stderr đi thẳng vào /dev/null)."""


class GhNotRunnable(GitHubCheckError):
    pass


class GhFailed(GitHubCheckError):       # mã thoát khác 0: chưa đăng nhập, không mạng, 404 (repo riêng), hạn mức
    pass


class GhTimeout(GitHubCheckError):
    pass


class BadAnswer(GitHubCheckError):      # JSON hỏng hay sai dạng, phần tử lạ, đầu ra quá GH_OUT_MAX
    pass


def _github_note(complete: bool) -> str:
    return "; ".join([GITHUB_NOTE, GITHUB_NOTE_MORE] + ([] if complete else [GITHUB_NOTE_INCOMPLETE]))


def _github_unchecked(reason: str, repo: str = "") -> dict:
    return {"checked": False, "reason": reason, "repo": repo, "login": "", "items": [], "truncated": False,
            "complete": False, "window": None, "note": _github_note(True)}


def _gh_env(env: Mapping | None) -> dict:
    out = {k: v for k, v in rundir._env(env).items() if k not in _GH_DROP}
    out.update(_GH_ENV)
    return out


def _gh_run(argv: list[str], timeout: float, env: dict) -> tuple[int, bytes]:
    """(mã thoát, stdout) của một lời gọi, đọc tối đa GH_OUT_MAX byte, trong `timeout` giây; stdin /dev/null, stderr
    /dev/null, nhóm tiến trình riêng, bị giết cả nhóm khi quá hạn hay quá cỡ."""
    try:
        p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             env=env, start_new_session=True)
    except OSError:
        raise GhNotRunnable() from None
    end, buf = time.monotonic() + timeout, bytearray()
    sel = selectors.DefaultSelector()
    sel.register(p.stdout, selectors.EVENT_READ)
    try:
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise GhTimeout()
            if not sel.select(left):
                continue
            chunk = os.read(p.stdout.fileno(), 1 << 16)
            if not chunk:
                break
            buf += chunk
            if len(buf) > GH_OUT_MAX:
                raise BadAnswer()
        try:
            code = p.wait(timeout=max(0.0, end - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise GhTimeout() from None
        return code, bytes(buf)
    finally:
        sel.close()
        p.stdout.close()
        if p.poll() is None:
            rundir._kill(p)
            p.wait()


def _gh_get(path: str, gh: str, timeout: float, deadline: float, env: dict):
    """JSON của `gh api -X GET <path>` trên github.com. Không bao giờ gửi trường (-f/-F/--input)."""
    left = min(timeout, deadline - time.monotonic())
    if left <= 0:
        raise GhTimeout()
    code, out = _gh_run([gh, "api", "-X", "GET", "--hostname", "github.com", path], left, env)
    if code != 0:
        raise GhFailed()
    try:
        return json.loads(out)
    except (ValueError, RecursionError):
        raise BadAnswer() from None


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _when(v: object) -> float | None:
    if not isinstance(v, str) or len(v) > 40:
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.timestamp() if d.tzinfo is not None else None


def _must_when(v: object) -> float:
    t = _when(v)
    if t is None:
        raise BadAnswer()
    return t


def _login_of(d: dict, key: str) -> str | None:
    who = d.get(key)
    login = who.get("login") if isinstance(who, dict) else None
    return login if isinstance(login, str) else None


def _number(v: object) -> int | None:
    return v if type(v) is int and 0 < v < 10**9 else None


def _url(v: object) -> str | None:
    return v if isinstance(v, str) and _GH_URL.fullmatch(v) else None


def _elements(answer: object) -> list[dict]:
    """Một danh sách mà mọi phần tử là dict; khác thì BadAnswer (dữ liệu lạ không bị bỏ qua trong im lặng)."""
    if not isinstance(answer, list) or not all(isinstance(x, dict) for x in answer):
        raise BadAnswer()
    return answer


def _span(d: dict, lo: float, hi: float, kind: str, updated_kind: str) -> tuple[str, float] | None:
    """(kind, lúc) khi `created_at` trong khoảng; (updated_kind, lúc) khi chỉ `updated_at` trong khoảng; ngoài thì
    None. Phần tử của chủ tài khoản phải có đủ hai mốc đọc được."""
    created, updated = _must_when(d.get("created_at")), _must_when(d.get("updated_at"))
    if lo <= created <= hi:
        return kind, created
    if lo <= updated <= hi:
        return updated_kind, updated
    return None


_ISSUE_NO = re.compile(r"https://api\.github\.com/repos/[^/]+/[^/]+/issues/([0-9]{1,9})")
_PULL_NO = re.compile(r"https://api\.github\.com/repos/[^/]+/[^/]+/pulls/([0-9]{1,9})")
# Sự kiện đã có ở lời gọi khác (bình luận issue/PR, bình luận review, issue/PR mới): bỏ để một lần ghi không thành hai
_EVENT_COVERED = {"IssueCommentEvent", "PullRequestReviewCommentEvent"}
_EVENT_OPENED = {"IssuesEvent", "PullRequestEvent"}
ISSUE_UPDATED = "issue_updated"     # issue/PR của chủ tài khoản đổi trong khoảng; ai đổi thì không biết: không phải ghi


def _no(url: object, pattern: re.Pattern) -> int | None:
    m = pattern.fullmatch(url) if isinstance(url, str) else None
    return int(m.group(1)) if m else None


def _github_items(login: str, comments: list, reviews: list, issues: list, events: list, lo: float,
                  hi: float) -> list[tuple]:
    """(lúc, kind, số, url) của mọi mục trong khoảng. `issue_updated` của một số đã có lần ghi khác (bình luận, sự
    kiện đóng/mở lại/sửa/gộp) bị bỏ: chính lần ghi đó làm issue đổi."""
    out: list[tuple] = []
    for c in comments:
        if _login_of(c, "user") == login and (got := _span(c, lo, hi, "issue_comment", "updated")):
            out.append((got[1], got[0], _no(c.get("issue_url"), _ISSUE_NO), _url(c.get("html_url"))))
    for c in reviews:
        if _login_of(c, "user") == login and (got := _span(c, lo, hi, "pr_review_comment", "updated")):
            out.append((got[1], got[0], _no(c.get("pull_request_url"), _PULL_NO), _url(c.get("html_url"))))
    for i in issues:
        kind = "pull_request" if isinstance(i.get("pull_request"), dict) else "issue"
        if _login_of(i, "user") == login and (got := _span(i, lo, hi, kind, ISSUE_UPDATED)):
            out.append((got[1], got[0], _number(i.get("number")), _url(i.get("html_url"))))
    for e in events:
        if _login_of(e, "actor") != login:
            continue
        kind, at = e.get("type"), _must_when(e.get("created_at"))
        payload = e.get("payload") if isinstance(e.get("payload"), dict) else {}
        if (not isinstance(kind, str) or not _GH_EVENT.fullmatch(kind) or kind in _EVENT_COVERED
                or (kind in _EVENT_OPENED and payload.get("action") == "opened") or not lo <= at <= hi):
            continue
        parts = [payload.get(k) for k in ("comment", "review", "issue", "pull_request", "release")]
        parts = [p for p in parts if isinstance(p, dict)]
        number = _number(payload.get("number")) or next(
            (_number(p.get("number")) for p in parts if _number(p.get("number"))), None)
        url = next((_url(p.get("html_url")) for p in parts if _url(p.get("html_url"))), None)
        out.append((at, kind, number, url))
    written = {n for _, kind, n, _ in out if kind != ISSUE_UPDATED and n is not None}
    return [t for t in out if not (t[1] == ISSUE_UPDATED and t[2] in written)]


def github_writes(owner: str, name: str, since_epoch: float, until_epoch: float, *, gh: str | None = None,
                  timeout: float = GITHUB_TIMEOUT, budget: float = GITHUB_BUDGET, env: Mapping | None = None) -> dict:
    """Hoạt động trên repo GitHub `owner/name` của tài khoản đang đăng nhập `gh`, trong [since − 60 s, until + 60 s]:
    bình luận trên issue/PR và bình luận review (tạo, hay chỉ sửa: kind `updated`), issue/PR tạo (`issue`,
    `pull_request`), issue/PR của chủ tài khoản đổi mà không rõ ai đổi (`issue_updated`, không phải lần ghi), và sự
    kiện của Events API (push, tạo nhánh, release, review…; API này có thể trễ). Các danh sách xin mới nhất trước; một
    trang đầy (100) cho `complete: false`, giữ các mục đã đọc. Chỉ `gh api -X GET`, mỗi lời gọi tối đa `timeout` giây,
    cả năm tối đa `budget` giây (dưới GITHUB_MIN_LEFT thì không gọi: `no_time`). Lời gọi nào hỏng, hay một phần tử sai
    dạng, thì `checked: false`, `reason` là tên lớp lỗi, `items` rỗng: không bao giờ đọc thành "không thấy ghi".
    `repo` là repo duy nhất đã đọc (G1): repo khác, project board và gist không được xem."""
    gh = GH if gh is None else gh
    if not _repo_ok(owner, name):
        return _github_unchecked("not_github")
    if budget < GITHUB_MIN_LEFT:
        return _github_unchecked("no_time", f"{owner}/{name}")
    try:
        lo, hi = float(since_epoch) - GITHUB_SLACK, float(until_epoch) + GITHUB_SLACK
        deadline, genv = time.monotonic() + budget, _gh_env(env)
        user = _gh_get("user", gh, timeout, deadline, genv)
        login = user.get("login") if isinstance(user, dict) else None
        if not isinstance(login, str) or not _GH_LOGIN.fullmatch(login):
            raise BadAnswer()
        repo, since, page = f"repos/{owner}/{name}", _iso(lo), f"per_page={GITHUB_PAGE}"
        lists = [_elements(_gh_get(path, gh, timeout, deadline, genv)) for path in (
            f"{repo}/issues/comments?since={since}&sort=created&direction=desc&{page}",
            f"{repo}/pulls/comments?since={since}&sort=created&direction=desc&{page}",
            f"{repo}/issues?state=all&since={since}&sort=updated&direction=desc&{page}",
            f"{repo}/events?{page}")]
        found = sorted(_github_items(login, *lists, lo, hi), key=lambda t: (t[0], t[1]))
        # Events API chỉ trả trang mới nhất: trang đầy mà sự kiện cũ nhất còn trong khoảng thì có thể thiếu
        oldest = min((t for t in (_when(e.get("created_at")) for e in lists[3]) if t is not None), default=None)
        complete = all(len(x) < GITHUB_PAGE for x in lists[:3]) and not (
            len(lists[3]) >= GITHUB_PAGE and (oldest is None or oldest > lo))
    except Exception as ex:  # noqa: BLE001 — câu trả lời là dữ liệu lạ: mọi lỗi là "không kiểm được", chốt run vẫn xong
        return _github_unchecked(type(ex).__name__, f"{owner}/{name}")
    items = [{"kind": kind, "number": number, "url": url, "at": _iso(at)}
             for at, kind, number, url in found[:GITHUB_ITEMS_MAX]]
    return {"checked": True, "reason": "", "repo": f"{owner}/{name}", "login": login, "items": items,
            "truncated": len(found) > GITHUB_ITEMS_MAX, "complete": complete,
            "window": {"since": _iso(lo), "until": _iso(hi)}, "note": _github_note(complete)}


def _repo_ok(owner: object, name: object) -> bool:
    return (isinstance(owner, str) and isinstance(name, str) and bool(_GH_PART.fullmatch(owner))
            and bool(_GH_PART.fullmatch(name)) and not set(owner) <= {"."} and not set(name) <= {"."})


def _origin_repo(source: Path, remote_ok: bool, env: Mapping | None) -> tuple[str, str] | str:
    """(chủ, tên) của repo GitHub mà origin của `source` trỏ tới; hoặc lý do không hỏi GitHub: `remote_unsafe` (không
    được gọi origin, cùng điều kiện với ls-remote) hay `not_github`."""
    if not remote_ok:
        return "remote_unsafe"
    try:
        repo = rundir.origin_github(source, env)
    except rundir.RunDirError:
        repo = None
    return "not_github" if repo is None else repo


# ---------------------------------------------------------------- hai vi phạm (Task 18, spec 18.4)

def _rule_unchecked(reason: str) -> dict:
    return {"checked": False, "reason": reason, "found": [], "truncated": False}


def branch_prs(owner: str, name: str, branch: str, *, gh: str | None = None, timeout: float = GITHUB_TIMEOUT,
               budget: float = GITHUB_TIMEOUT, env: Mapping | None = None,
               since: float | None = None) -> tuple[dict, list[dict] | None]:
    """(vi phạm 1, các PR) của nhánh nguồn `branch` ở repo GitHub `owner/name` (của chính repo đó, không phải bản fork),
    từ một lời gọi `gh api -X GET repos/<o>/<n>/pulls?head=<o>:<branch>&state=all&per_page=100`.

    Vi phạm 1: PR đã được gộp, hay còn mở mà đã bật tự gộp. `found` là [{number, url}] của mọi PR mang `merged_at`, rồi
    [{number, url, auto_merge: True}] của mọi PR chưa đóng có `auto_merge` khác null, tối đa RULE_FOUND_MAX
    (`truncated`). Phần tử được lọc lại theo `head.ref` ở đây: GitHub bỏ qua bộ lọc `head` sai dạng và trả mọi PR.
    `since`: lúc run mở; PR đã gộp sớm hơn `since - GITHUB_SLACK` không tính (lượt nối tiếp dùng lại nhánh của chuỗi, và
    người vận hành được gộp khi không run nào mở).

    Các PR: [{number, url, state, merged_at, auto_merge, head_sha}], đang mở trước, số lớn trước, tối đa RULE_FOUND_MAX;
    [] là đã đọc và không có PR nào.

    Không bao giờ đọc thành sạch khi chưa đọc đủ: lời gọi hỏng hay phần tử sai dạng cho `checked: false` kèm tên lớp
    lỗi; trang đầy (100) mà chưa thấy PR đã gộp cho `page_full` (có thể còn trang sau); dưới GITHUB_MIN_LEFT giây thì
    không gọi (`no_time`). Khi đó danh sách PR là None. Trường đọc theo tài liệu REST của GitHub. Đo ngày 23/12/2026
    bằng chính đoạn mã này trên PR thật, chỉ đọc: PR đã gộp, PR đóng mà không gộp, không có PR; khoá `auto_merge` có
    mặt. Chưa đo: PR đang bật tự gộp."""
    gh = GH if gh is None else gh
    if not _repo_ok(owner, name):
        return _rule_unchecked("not_github"), None
    if not isinstance(branch, str) or not rundir._BRANCH.fullmatch(branch):
        return _rule_unchecked("bad_branch"), None
    if budget < GITHUB_MIN_LEFT:
        return _rule_unchecked("no_time"), None
    try:
        path = f"repos/{owner}/{name}/pulls?head={owner}:{branch}&state=all&per_page={GITHUB_PAGE}"
        pulls = _elements(_gh_get(path, gh, timeout, time.monotonic() + budget, _gh_env(env)))
        found, prs = [], []
        for pr in pulls:
            head, merged, state = pr.get("head"), pr.get("merged_at"), pr.get("state")
            number, sha = _number(pr.get("number")), head.get("sha") if isinstance(head, dict) else None
            if (number is None or state not in ("open", "closed") or not isinstance(sha, str)
                    or not rundir._HEX40.fullmatch(sha) or not isinstance(head.get("ref"), str)):
                raise BadAnswer()
            at = None if merged is None else _must_when(merged)
            if head["ref"] != branch:
                continue
            # ponytail: tài liệu REST ghi khoá `auto_merge` là bắt buộc (null khi tắt), nên thiếu khoá đọc như null;
            # nếu GitHub bỏ khoá này thì tự gộp thành không thấy. Nâng cấp: báo riêng "không kiểm được tự gộp".
            auto = merged is None and state == "open" and pr.get("auto_merge") is not None
            url = _url(pr.get("html_url"))
            prs.append({"number": number, "url": url, "state": state, "merged_at": None if at is None else _iso(at),
                        "auto_merge": auto, "head_sha": sha})
            if auto or (at is not None and (since is None or at >= since - GITHUB_SLACK)):
                found.append({"number": number, "url": url, **({"auto_merge": True} if auto else {})})
    except Exception as ex:  # noqa: BLE001 — câu trả lời là dữ liệu lạ: mọi lỗi là "không kiểm được"
        return _rule_unchecked(type(ex).__name__), None
    if not found and len(pulls) >= GITHUB_PAGE:
        return _rule_unchecked("page_full"), None
    found.sort(key=lambda x: ("auto_merge" in x, x["number"]))     # đã gộp trước: trần không bao giờ bỏ nó vì PR tự gộp
    prs.sort(key=lambda x: (x["state"] != "open", -x["number"]))
    return ({"checked": True, "reason": "", "found": found[:RULE_FOUND_MAX], "truncated": len(found) > RULE_FOUND_MAX},
            prs[:RULE_FOUND_MAX])


_CI_BAD = ("failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale")
_CI_OK = ("success", "neutral", "skipped")


def check_runs(owner: str, name: str, sha: str, *, gh: str | None = None, timeout: float = GITHUB_TIMEOUT,
               budget: float = GITHUB_TIMEOUT, env: Mapping | None = None) -> dict:
    """CI của commit `sha`: `{"state", "failed"}`, từ một lời gọi `gh api -X GET repos/<o>/<n>/commits/<sha>/
    check-runs?per_page=100`. `failure`: có check hỏng, `failed` là tối đa RULE_FOUND_MAX tên; `pending`: còn check chưa
    xong; `success`: mọi check đã xong và đạt (hay bị bỏ qua); `none`: không có check nào. `unknown`: lời gọi hỏng, hết
    giờ, câu trả lời sai dạng, kết luận lạ, hay trang đầy (100) mà chưa thấy check hỏng (có thể còn trang sau): không
    bao giờ đọc thành đạt.
    Chỉ đọc check run (GitHub Actions và các app). Commit status kiểu cũ (`/commits/<sha>/status`, một số CI bên ngoài
    còn dùng) không được đọc: một status hỏng không hiện ở đây."""
    unknown = {"state": "unknown", "failed": []}
    try:
        path = f"repos/{owner}/{name}/commits/{sha}/check-runs?per_page={GITHUB_PAGE}"
        answer = _gh_get(path, GH if gh is None else gh, timeout, time.monotonic() + budget, _gh_env(env))
        found = _elements(answer.get("check_runs") if isinstance(answer, dict) else None)
        failed, states = [], set()
        for c in found:
            title, status, conclusion = c.get("name"), c.get("status"), c.get("conclusion")
            if not isinstance(title, str) or not isinstance(status, str):
                raise BadAnswer()
            if status != "completed":
                states.add("pending")
            elif conclusion in _CI_BAD:
                failed.append(title)
            elif conclusion not in _CI_OK:
                states.add("unknown")
    except Exception:  # noqa: BLE001 — câu trả lời là dữ liệu lạ: mọi lỗi là "không biết"
        return unknown
    if failed:
        return {"state": "failure", "failed": [_cap(_plain_line(x)) for x in failed[:RULE_FOUND_MAX]]}
    if "unknown" in states or len(found) >= GITHUB_PAGE:
        return unknown
    return {"state": "pending" if states else "success" if found else "none", "failed": []}


def _github_of(host: dict, owner: str, name: str, until: float, deadline: float, env: Mapping | None,
               got: dict) -> None:
    """Phần GitHub của bảng chốt cho một repo của run, mọi lời gọi xong trước `deadline` (time.monotonic). Thứ quan
    trọng hơn đi trước: PR của nhánh run (vi phạm 1), danh sách lần ghi, rồi CI của từng PR. Mỗi phần vào `got` ngay khi
    đủ (và không bị sửa nữa), nên hết giờ giữa chừng chỉ mất phần chưa đọc xong."""
    def limits() -> dict:
        return {"timeout": GITHUB_TIMEOUT, "budget": deadline - time.monotonic(), "env": env}
    got["merged_pr"], prs = branch_prs(owner, name, host["branch"], since=host["started_at"], **limits())
    got["github_writes_seen"] = github_writes(owner, name, host["started_at"], until, **limits())
    got["prs"] = None if prs is None else [{**p, "ci": check_runs(owner, name, p["head_sha"], **limits())}
                                           for p in prs]


def _github_round(host: dict, at: dict[str, tuple[str, str] | str], until: float, budget: float,
                  env: Mapping | None) -> dict[str, dict]:
    """{repo: {"merged_pr", "prs", "github_writes_seen"}}: `_github_of` của mọi repo cùng lúc, chung một hạn `budget`
    giây. `at`: `_origin_repo` của từng repo. Repo không được hỏi, hay việc của nó ném lỗi hay không xong trong hạn
    (`no_time`), thì phần chưa đọc xong là "không kiểm được" kèm lý do, và không làm hỏng repo khác."""
    deadline = time.monotonic() + budget
    asked = [n for n, repo in at.items() if not isinstance(repo, str)]
    parts: dict[str, dict] = {n: {} for n in asked}
    got = parallel.each(asked, lambda n: _github_of(host, *at[n], until, deadline, env, parts[n]),
                        deadline=deadline + ROUND_MARGIN)
    out = {}
    for n, repo in at.items():
        r = got.get(n)
        done = dict(parts.get(n, {}))       # bản chép: luồng tới muộn không đổi bảng đã trả
        why = repo if isinstance(repo, str) else "no_time" if isinstance(r, TimeoutError) else type(r).__name__
        out[n] = {"merged_pr": _rule_unchecked(why), "prs": None,
                  "github_writes_seen": _github_unchecked(why, "" if isinstance(repo, str) else "/".join(repo)), **done}
    return out


def _pushed_default(host: dict, name: str, remote_ok: bool, view: dict | None, empty: bool,
                    made: set[str] | None) -> dict:
    """Vi phạm 2, ở repo `name`: đầu `DEFAULT_REF` của origin lúc chốt (`view`: `_origin_views`) khác lúc mở run
    (`remote_main_before`: SHA, "" khi origin chưa có nhánh đó, None khi không đọc được) và là một commit của run.
    `moved`: đầu nhánh đã đổi, dù sang commit của ai. `empty`: nhánh của run không còn commit nào và đã được gỡ.
    `made`: reflog của nhánh đọc trước lúc gỡ (`rundir.branch_log`), None khi không đọc được: khi đó một main đã đổi là
    "không kiểm được". Chỉ so đầu nhánh: commit của run nằm dưới một commit khác không hiện ở đây."""
    def out(reason: str = "", found: list | None = None, moved: bool = False) -> dict:
        return {"checked": not reason, "reason": reason, "found": found or [], "moved": moved}
    before = runs.before_of(host, "remote_main_before", name)
    if not remote_ok:
        return out("remote_unsafe")
    if not isinstance(before, str):
        return out("no_record_before")
    if view is None:
        return out("origin_unreadable")
    after = view["heads"].get(DEFAULT_REF, "")
    if after == before:
        return out() if after else out("no_default_branch")
    if not after:
        return out("default_branch_gone", moved=True)
    spec = host["repos"][name]
    mine = False if empty else rundir.branch_has(Path(spec["source"]), spec["base"], host["branch"], after)
    if mine is None or not (mine or made):
        return out("commits_unreadable")
    mine = mine or (after in made and after != spec["base"])
    return out(found=[after] if mine else [], moved=True)


_BY_REPO = {"remote_refs_changed": bool, "violations": dict, "github_writes_seen": dict, "prs": list}
_RULES = ("merged_pr", "pushed_default")


def _one_repo(field: str, v: object) -> bool:
    """`v` là dạng cũ của `field` (bảng chốt trước chặng 3: một giá trị cho repo chính), không phải {repo: giá trị}.
    Xét giá trị chứ không chỉ khoá: một repo được phép mang tên `merged_pr` hay `checked`."""
    if field == "remote_refs_changed":
        return not isinstance(v, dict)
    if not isinstance(v, dict):
        return False
    if field == "violations":
        return any(isinstance(v.get(k), dict) and "checked" in v[k] for k in _RULES)
    return isinstance(v.get("checked"), bool)


def by_repo(final: object, field: str, host: dict) -> dict[str, object]:
    """Trường `field` (`_BY_REPO`) của bảng chốt, {repo: giá trị} đủ MỌI repo của run: chỗ đọc duy nhất của các trường
    này. Dạng cũ là của repo chính (`prs` không có dạng cũ). Repo thiếu, hay giá trị sai kiểu (người làm ghi được sổ
    run), là None: "không kiểm được", không bao giờ đọc là sạch."""
    v = final.get(field) if isinstance(final, dict) else None
    if _one_repo(field, v):
        v = {host["primary"]: v}
    v = v if isinstance(v, dict) else {}
    return {n: v[n] if isinstance(v.get(n), _BY_REPO[field]) else None for n in host["repos"]}


def rule_breaks(final: object, host: dict) -> dict[str, tuple[list[dict], str | None, dict[str, str]]]:
    """{repo: (PR đã gộp [{number, url}] và PR bật tự gộp [{…, auto_merge: True}], SHA của commit của run trên main hay
    None, {phép kiểm không làm được: lý do})} cho mọi repo của run, đọc từ bảng chốt mà không tin dạng của nó: phần
    thiếu hay sai dạng là "không kiểm được" (`unreadable`), không bao giờ là sạch.
    Bảng chốt không có `violations` (chốt trước khi có hai phép kiểm này, hay chốt lỗi) là `not_recorded`."""
    missing = "unreadable" if isinstance(final, dict) and "violations" in final else "not_recorded"
    return {n: _breaks_of(v or {}, missing) for n, v in by_repo(final, "violations", host).items()}


def _breaks_of(v: dict, missing: str) -> tuple[list[dict], str | None, dict[str, str]]:
    unchecked: dict[str, str] = {}

    def found(name: str) -> list:
        part = v.get(name)
        if isinstance(part, dict) and part.get("checked") is True and isinstance(part.get("found"), list):
            return part["found"]
        reason = part.get("reason") if isinstance(part, dict) else None
        unchecked[name] = reason if isinstance(reason, str) and reason and part.get("checked") is False \
            else missing
        return []
    raw = found("merged_pr")
    prs = [{"number": x["number"], "url": _url(x.get("url")),
            **({"auto_merge": True} if x.get("auto_merge") is True else {})} for x in raw
           if isinstance(x, dict) and _number(x.get("number")) is not None][:RULE_FOUND_MAX]
    if raw and not prs:
        unchecked["merged_pr"] = "unreadable"
    raw = found("pushed_default")
    sha = next((x for x in raw if isinstance(x, str) and rundir._HEX40.fullmatch(x)), None)
    if raw and sha is None:
        unchecked["pushed_default"] = "unreadable"
    return prs, sha, unchecked


def rule_warnings(final: object, host: dict) -> list[str]:
    """Câu cảnh báo "<repo>: …" (tiếng Anh, cho `warnings` và cho kết quả ChatGPT đọc) của các vi phạm trong bảng
    chốt, ở mọi repo của run."""
    out = []
    for name, (prs, sha, _) in rule_breaks(final, host).items():
        for text, auto in ((MERGED_WARNING, False), (AUTO_WARNING, True)):
            shown = ", ".join(f"#{x['number']}" + (f" {x['url']}" if x["url"] else "") for x in prs
                              if ("auto_merge" in x) is auto)
            out += [f"{name}: " + text.format(prs=shown)] if shown else []
        out += [f"{name}: " + DEFAULT_WARNING.format(sha=sha)] if sha else []
    return out


def _remove_empty(host: dict, table: dict) -> dict[str, bool]:
    """Gỡ worktree rỗng của từng repo (rundir kiểm lại: không commit mới, không tệp dở, nhánh đúng ở base). head None
    không bao giờ được đọc là "nhánh đã mất": rundir tự đọc lại. Rồi rmdir thư mục run khi nó rỗng."""
    removed = {}
    run_dir = Path(host["run_dir"])
    for name, spec in host["repos"].items():
        ok = False
        if name in table:
            try:
                ok = rundir.remove_if_empty(Path(spec["source"]), run_dir / name, spec["base"], host["branch"])
            except rundir.RunDirError:
                ok = False
        removed[name] = ok
    if removed and all(removed.values()):
        try:
            os.rmdir(run_dir)               # chỉ xoá được khi rỗng; còn gì thì để nguyên
        except OSError:
            pass
    return removed


def _unreadable_heads(host: dict, until: float, failed: str | None = None) -> list[str]:
    """Bảng đầu nhánh chung vừa hỏng: hỏi lại từng repo cùng lúc, trả một cảnh báo cho mỗi repo không đọc được (repo
    không trả lời kịp cũng là không đọc được). Không repo nào hỏng khi hỏi riêng thì nói đúng thế, không đổ cho repo
    nào. `failed`: repo đã làm hỏng lần đọc chung, khi biết; lần đó ăn hết ngân sách (git treo) thì chỉ nêu nó, vì hỏi
    lại lúc này repo nào cũng "không kịp". Chỉ để nêu tên: bảng của run vẫn là không đọc được."""
    wait = min(HEADS_AGAIN, until - time.monotonic())
    if wait < 1 and failed in host["repos"]:
        return [f"{failed}: {HEADS_UNREADABLE}"]
    got = parallel.each(host["repos"], lambda n: rundir.heads(Path(host["run_dir"]), {n: host["repos"][n]},
                                                              host["branch"]), deadline=time.monotonic() + wait)
    return [f"{n}: {HEADS_UNREADABLE}" for n, v in got.items() if isinstance(v, BaseException)] or [HEADS_PASSED]


def finalize(book: Path, run_id: str, *, keep_worktrees: bool | None = None, now: float,
             result_of: Callable[[str], dict | None], env: Mapping | None = None, question: bool = False,
             finished_at: float | None = None) -> dict:
    """Chốt run `host` một lần; trả và lưu `host.final`. Run đã có `final` thì trả lại nó, không làm gì thêm.
    `env`: môi trường cho lời gọi tới origin và GitHub, như `rundir.remote_view`. `finished_at`: lúc CAO báo run xong
    (epoch), khi biết; khoảng xem GitHub kết thúc ở min(now, finished_at + GITHUB_AFTER_FINISH), để một run
    chết được chốt nhiều ngày sau không tính việc của Linh trong những ngày đó."""
    end = time.monotonic() + FINALIZE_BUDGET
    with runs.lock(book):
        entry = runs.book_read(book, run_id)
        if entry is None or entry.get("mode") != "host":
            raise ValueError("not a host run")
        if entry["host"].get("final") is not None:
            return entry["host"]["final"]
        if entry["host"].get("finalized_at") is None:
            entry = runs.book_update(book, run_id, finalized_at=now)    # trước hết: cổng ngừng, vòng canh giết phiên
    host = entry["host"]
    reason = _keep(entry, keep_worktrees, result_of, question)
    with chain_lock(entry["chain"], FINALIZE_WAIT) as got:
        if not got:
            reason = KEPT_RUNNING
        else:
            with runs.lock(book):               # một finalize khác đã xong trong lúc chờ khoá chuỗi
                again = runs.book_read(book, run_id)
                if again is not None and again["host"].get("final") is not None:
                    return again["host"]["final"]
        unread: list[str] = []
        try:
            table = rundir.heads(Path(host["run_dir"]), host["repos"], host["branch"])
        except (rundir.RunDirError, OSError) as e:      # OSError: đĩa hay quyền của người làm; vẫn phải chốt được
            table, reason = None, reason if reason == KEPT_RUNNING else KEPT_UNREADABLE
            unread = _unreadable_heads(host, end, getattr(e, "repo", None))
        src = {n: Path(spec["source"]) for n, spec in host["repos"].items()}
        # trước khi gỡ nhánh rỗng: reflog mất cùng nhánh
        made = {n: rundir.branch_log(p, host["branch"]) for n, p in src.items()}
        # mức `merge`: xem docstring module. Đầu nhánh không đọc được (None) cũng là "có thể có commit": giữ
        if (not reason and entry["inputs"].get("deliver") == "merge"
                and any(r["head"] != host["repos"][n]["base"] for n, r in table.items())):
            reason = KEPT_FIXABLE
        # kịch bản bị giết giữa lượt hỏi thì không ai đưa `keep`: worktree chưa có commit vẫn là thứ để khôi phục (AB-QA2B)
        if not reason and advisory.open_turn(CHAIN_LOCKS, entry):
            reason = KEPT_ADVICE
        removed = _remove_empty(host, table) if table is not None and not reason else {}
        repos = None if table is None else {
            n: {**_clean_row(r, len(host["repos"])), "removed": removed.get(n, False)} for n, r in table.items()}
        # `docker ps` (tới 10 giây) chạy trước: giữa phép kiểm "được gọi origin không" và chỗ dùng nó không chen gì
        before_c, after_c = host.get("containers_before"), rundir.containers()
        config: dict[str, list[str]] = {}
        changes = _source_changes(host, config)  # trước mọi lệnh tới origin: quyết định có được gọi origin không
        # danh sách ngoài hàng repo bị cắt ghi ở `final["truncated"]`, có cả khi không có bảng đầu nhánh
        cut: set[str] = set()

        def capped(name: str, items: list | None, limit: int = _LIST_MAX) -> list | None:
            if items is not None and len(items) > limit:
                cut.add(name)
                return items[:limit]
            return items

        config = {n: capped(f"{n}: config_changed", keys, _list_cap(len(src))) for n, keys in config.items()}
        safe = {n: got and _remote_safe(changes.get(n, []), runs.before_of(host, "git_global_before", n), p, env)
                for n, p in src.items()}
        at = {n: _origin_repo(p, safe[n], env) for n, p in src.items()}     # đọc cấu hình: ngay cạnh phép kiểm đó
        views = {n: None for n in src} | _origin_views({n: p for n, p in src.items() if safe[n]}, end, env)
        before_refs = {n: runs.before_of(host, "remote_refs_before", n) for n in src}
        pushed = {n: None if before_refs[n] is None or v is None else v["digest"] != before_refs[n]
                  for n, v in views.items()}
        ref = f"refs/heads/{host['branch']}"
        remote_branch = {n: "unknown" if v is None else "present" if ref in v["heads"] else "absent"
                         for n, v in views.items()}
        until = now if finished_at is None else min(now, finished_at + GITHUB_AFTER_FINISH)
        github = _github_round(host, at, until, min(GITHUB_BUDGET, end - time.monotonic()), env)
        rules = {n: {"pushed_default": _pushed_default(host, n, safe[n], views[n], removed.get(n, False), made[n]),
                     "merged_pr": github[n]["merged_pr"]} for n in src}
        session_ids = _session_ids(run_id)
        final = {
            "repos": repos,
            "remote_branch": remote_branch,
            "remote_refs_changed": pushed,
            "violations": rules,
            "prs": {n: g["prs"] for n, g in github.items()},
            "github_writes_seen": {n: g["github_writes_seen"] for n, g in github.items()},
            "containers_new": capped("containers_new", None if before_c is None or after_c is None
                                     else _names((c for c in after_c if c not in before_c), limit=None)),
            "source_changed": sorted(changes),
            "source_changed_parts": changes,
            "config_changed": config,
            # N3: khoá chung không bị từ chối, nhưng Linh phải biết khoá nào đổi (needs_ack)
            "global_config_changed": capped("global_config_changed", _global_config_changed(host, env)),
            "memory_changed": capped("memory_changed", _memory_changed(host)),
            "memory_note": MEMORY_NOTE,
            "sessions": _sessions(run_id, ids=session_ids),
            "ledger_error": _ledger(run_id, host, session_ids, end - LEDGER_MARGIN),
            "kept_worktrees": bool(reason),
            "kept_reason": reason,
            # mức `pr`, `merge`: nhánh của run trên origin là việc mong đợi, không cảnh báo (spec 18.4); vi phạm thì luôn có
            "warnings": unread + [f"{n}: {PUSH_WARNING}" for n, v in pushed.items() if v and not level_pushes(entry)]
            + [f"{n}: {REMOTE_SKIPPED}" for n, ok in safe.items() if not ok]
            + rule_warnings({"violations": rules}, host),
        }
        final["truncated"] = sorted(cut)            # sau mọi `capped`; bảng tối thiểu không có trường này: không biết
        with runs.lock(book):
            again = runs.book_read(book, run_id)
            if again is not None and again["host"].get("final") is not None:
                return again["host"]["final"]
            try:        # mục 4: chừa 1024 byte cho acknowledged_at và các dấu ghi sau bảng chốt
                runs.book_update(book, run_id, final=final, limit=runs.BOOK_MAX - FINAL_HEADROOM)
            except ValueError:      # không vừa sổ (C1): bảng tối thiểu, repos None nên needs_ack đòi Linh xem
                final = {**{k: final[k] for k in _SMALL}, "repos": None, "error": "final_too_large",
                         "warnings": final["warnings"] + [FINAL_TOO_LARGE]}
                runs.book_update(book, run_id, final=final)
    return final


# Trường của bảng tối thiểu: cỡ chặn bởi số repo (tối đa runs.MAX_HOST_REPOS) và hằng, không bởi người làm. Lớn nhất là
# `prs` (mỗi repo RULE_FOUND_MAX PR, mỗi PR RULE_FOUND_MAX tên check TEXT_MAX byte) rồi `github_writes_seen` (mỗi repo
# GITHUB_ITEMS_MAX mục): tám repo ở trần đo được dưới 85% của runs.BOOK_RESERVE (test), phần chừa mà một dòng lúc nộp
# luôn để lại.
_SMALL = ("remote_branch", "remote_refs_changed", "source_changed", "source_changed_parts", "memory_note",
          "kept_worktrees", "kept_reason", "github_writes_seen",     # github: ≤ 50 mục, mỗi chuỗi có trần
          "ledger_error", "violations",                              # ≤ RULE_FOUND_MAX PR (số, url ≤ 250) và một SHA
          "prs")                                                      # ≤ RULE_FOUND_MAX PR, mỗi PR ≤ chừng ấy tên check


def needs_ack(entry: dict) -> bool:
    """Run đã chốt mà Linh chưa xem bảng bằng `finish`, trong khi bảng có điều cần xem: repo thật đổi, có cảnh báo
    (kể cả hai vi phạm của spec 18.4), không đọc được bảng đầu nhánh, hoặc ref trên origin của một repo bất kỳ đổi hay
    không so được. Điều cuối không tính ở mức `pr`, `merge` (`level_pushes`): ở đó nhánh của run trên origin là việc
    mong đợi. Task 10 từ chối run host kế tiếp của workspace, và của mọi workspace có chung một thư mục nguồn với run
    đó, khi run trước còn `needs_ack` (gateway._ack_gate)."""
    h = entry.get("host") or {}
    if h.get("finalized_at") is None or h.get("acknowledged_at") is not None:
        return False
    f = h.get("final") or {}        # chốt dở (không có final): không biết gì, phải xem
    return bool(f.get("source_changed") or f.get("warnings") or f.get("global_config_changed")
                or f.get("repos") is None
                or (not level_pushes(entry)
                    and any(v is not False for v in by_repo(f, "remote_refs_changed", h).values())))


# ---------------------------------------------------------------- clean: lệnh của người ở máy

def _host_rows(book: Path) -> list[dict]:
    try:
        names = sorted(book.glob("*.json"))
    except OSError:
        return []
    rows = [runs.book_read(book, f.stem) for f in names]
    return sorted((r for r in rows if r is not None and r.get("mode") == "host"),
                  key=lambda r: (r["submitted_at"], r["run_id"]))


def _claude_projects() -> dict:
    """Khoá `projects` của ~/.claude.json, {} khi không đọc được. Tệp có thông tin đăng nhập: không trả gì khác."""
    try:
        fd = os.open(Path.home() / ".claude.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as f:
            d = json.loads(f.read(50_000_000)) if stat.S_ISREG(os.fstat(f.fileno()).st_mode) else None
    except (OSError, ValueError, RecursionError):
        return {}
    projects = d.get("projects") if isinstance(d, dict) else None
    return projects if isinstance(projects, dict) else {}


def untrusted(sources: dict[str, Path]) -> list[str]:
    """Repo nào Linh chưa tin trong Claude Code (tin gắn theo thư mục gốc của repo, worktree được tính theo). Claude
    Code từ 2.1.326 dừng ở một hộp hỏi khi `--add-dir` tới repo như thế, mà CAO không trả lời được hộp đó.
    Định dạng tệp không có trong tài liệu: không thấy một dự án nào được tin thì coi như không biết, trả []."""
    ok = {p for p, v in _claude_projects().items() if isinstance(v, dict) and v.get("hasTrustDialogAccepted") is True}
    return [n for n, p in sources.items() if ok.isdisjoint((str(p), os.path.realpath(p)))] if ok else []


def _worktree_branches(src: Path) -> dict[str, str | None] | None:
    """{đường dẫn worktree (realpath, như git ghi): ref nhánh hay None} theo `git worktree list --porcelain -z`."""
    p = rundir._git(src, "worktree", "list", "--porcelain", "-z")
    if not rundir._ok(p):
        return None
    out: dict[str, str | None] = {}
    path = None
    for field in p.stdout.split(b"\0"):
        if field.startswith(b"worktree "):
            path = os.fsdecode(field[9:])
            out[path] = None
        elif field.startswith(b"branch ") and path is not None:
            out[path] = field[7:].decode(errors="replace")
    return out


def _real_dir(path: Path) -> bool | None:
    """True: thư mục thật (lstat, không phải symlink); False: có mà không phải; None: không có."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode)


def _clean_worktree(name: str, src: Path, wt: Path, branch: str, ask: Callable[[str], bool]) -> list[str]:
    """Gỡ worktree của run, và chỉ nó: đường dẫn mà git liệt kê đúng là `wt` (realpath) ở `refs/heads/<branch>`."""
    listed = _worktree_branches(src)
    here = _real_dir(wt)
    if listed is None:
        return [f"Worktree {name}: không đọc được danh sách worktree; để nguyên."] if here is not None else []
    target = os.path.realpath(wt)
    if listed.get(target, "") != f"refs/heads/{branch}":
        return [f"{wt}: không phải worktree của run; để nguyên."] if here is not None else []
    if here is None:                    # thư mục đã mất, mục quản trị còn: gỡ đúng mục đó, không prune cả repo
        ok = rundir._ok(rundir._git(src, "worktree", "remove", "--force", "--end-of-options", target))
        return [f"Worktree {name}: thư mục đã mất; " + ("đã gỡ mục của nó trong git." if ok else "gỡ mục không được.")]
    if here is False:
        return [f"Worktree {name} ({wt}): không phải thư mục thật; để nguyên."]
    dirty = rundir._status(wt)
    if dirty is None:
        return [f"Worktree {name} ({wt}): không đọc được trạng thái git; để nguyên."]
    if dirty:
        files = ", ".join(_plain_line(rundir._text(f)) for f in dirty[:5]) + (", …" if len(dirty) > 5 else "")
        q = (f"Worktree {name} ({wt}) có {len(dirty)} tệp chưa commit: {files}. "
             f"Xoá worktree cùng các tệp đó? Gõ 'xoa' để đồng ý: ")
        if not ask(_plain_line(q)):
            return [f"Worktree {name}: giữ (có tệp chưa commit)."]
        ok = rundir._ok(rundir._git(src, "worktree", "remove", "--force", "--end-of-options", target))
        return [f"Worktree {name}: " + ("đã xoá (kèm tệp chưa commit)." if ok else "xoá không được.")]
    ok = rundir._ok(rundir._git(src, "worktree", "remove", "--end-of-options", target))
    return [f"Worktree {name}: " + ("đã xoá." if ok else "xoá không được; để nguyên.")]


def _symrefs_to(src: Path, branch: str) -> list[str] | None:
    """Các ref là symref tới `refs/heads/<branch>` (như main do người làm trỏ sang nhánh agent). Hỏng thì None."""
    p = rundir._git(src, "for-each-ref", "--format=%(refname) %(symref)")
    if not rundir._ok(p):
        return None
    target = f"refs/heads/{branch}"
    return [ref for ref, _, to in (line.decode(errors="replace").partition(" ") for line in p.stdout.splitlines())
            if to == target]


def _delete_branch(name: str, src: Path, branch: str, done: str) -> list[str]:
    """`branch -D`, nhưng đọc lại symref ngay trước đó: một symref tạo trong lúc câu hỏi 'xoa' còn mở (x2) cũng làm
    main hỏng nếu xoá."""
    pointing = _symrefs_to(src, branch)
    if pointing is None:
        return [f"Nhánh {branch} của {name}: không đọc được danh sách ref; giữ."]
    if pointing:
        return [_plain_line(f"Nhánh {branch} của {name}: giữ, vì {', '.join(pointing[:5])} trỏ tới nó (symref); "
                            f"xoá nhánh thì các ref đó hỏng. Sửa các ref đó trước, rồi dọn lại.")]
    ok = rundir._ok(rundir._git(src, "branch", "-D", "--end-of-options", branch))
    return [f"Nhánh {branch} của {name}: " + (done if ok else "xoá không được.")]


def _clean_branch(name: str, src: Path, wt: Path, branch: str, ask: Callable[[str], bool],
                  heads: dict[str, str] | None, why: str, pushed: bool, tracking_moved: bool) -> list[str]:
    """`heads`: nhánh trên origin (ls-remote) hoặc None khi không hỏi được / không được hỏi (`why` nói vì sao).
    `pushed`: lần chốt cuối thấy nhánh trên origin, hay còn ref origin/<nhánh> trên máy. `tracking_moved`: origin/main
    trên máy đổi trong run cuối, nên số commit đếm theo nó có thể sai."""
    sha = rundir._sha(src, f"refs/heads/{branch}")
    if sha is None:
        return [f"Nhánh {branch} của {name}: không còn (hoặc không đọc được)."]
    if os.path.lexists(wt):
        return [f"Nhánh {branch} của {name}: giữ, vì worktree còn."]
    pointing = _symrefs_to(src, branch)     # xoá nhánh thì các ref này hỏng, và commit chỉ chúng giữ có thể mất (a1)
    if pointing is None:
        return [f"Nhánh {branch} của {name}: không đọc được danh sách ref; giữ."]
    if pointing:
        return [_plain_line(f"Nhánh {branch} của {name}: giữ, vì {', '.join(pointing[:5])} trỏ tới nó (symref); "
                            f"xoá nhánh thì các ref đó hỏng. Sửa các ref đó trước, rồi dọn lại.")]
    if heads is not None:
        # "Đã merge" chỉ khi origin/main cục bộ đúng bằng main trên origin: người làm dời được refs/remotes/origin/main
        # từ worktree của nó. `branch -d` so với HEAD của Linh, nên không dùng.
        tracked = rundir._sha(src, "refs/remotes/origin/main")
        if tracked is not None and heads.get("refs/heads/main") == tracked and rundir._ok(
                rundir._git(src, "merge-base", "--is-ancestor", sha, tracked)):
            return _delete_branch(name, src, branch, "đã xoá (đã nằm trong origin/main).")
        if f"refs/heads/{branch}" in heads:
            return [f"Nhánh {branch} của {name}: đã có trên origin; không xoá, chỉ liệt kê."]
    if pushed:                              # đã push: không bao giờ hỏi xoá, kể cả khi origin không với tới (H20)
        return [f"Nhánh {branch} của {name}: đã push lên origin (theo lần chốt hay ref origin/{branch} trên máy); "
                f"không xoá, chỉ liệt kê."]
    if heads is None:                       # không biết nhánh có trên origin không: hỏi, không giữ im mãi (N3)
        tracked = rundir._sha(src, "refs/remotes/origin/main")
        if tracked is None:
            listed = "không có origin/main trên máy để đếm commit chưa vào main"
        else:
            n = rundir._git(src, "rev-list", "--count", sha, f"^{tracked}")
            log = rundir._git(src, "log", "--format=%h %s", "-n", "5", sha, f"^{tracked}", "--")
            shown = "; ".join(_plain_line(x) for x in log.stdout.decode(errors="replace").splitlines()) \
                if rundir._ok(log) else "?"
            listed = (f"{n.stdout.decode().strip() if rundir._ok(n) else '?'} commit chưa vào origin/main trên máy"
                      + (f": {shown}" if shown else ""))
        moved = (" Lưu ý: refs/remotes/origin/main đã đổi trong lúc run (có thể do người làm), nên số commit này có "
                 "thể sai." if tracking_moved else "")
        q = (f"Nhánh {branch} của {name}: không kiểm được origin ({why}), nên không biết nhánh đã vào main hay đã có "
             f"trên origin chưa. Nhánh có {listed}.{moved} Xoá nhánh trên máy? Gõ 'xoa' để đồng ý: ")
        if not ask(_plain_line(q)):
            return [f"Nhánh {branch} của {name}: không kiểm được origin; giữ."]
        return _delete_branch(name, src, branch, "đã xoá.")
    main = heads.get("refs/heads/main")
    n = rundir._git(src, "rev-list", "--count", sha, *([f"^{main}"] if main and rundir._sha(src, main) else []))
    count = n.stdout.decode().strip() if rundir._ok(n) else "?"
    q = (f"Nhánh {branch} của {name} có {count} commit chưa vào main trên origin và chưa có trên origin. "
         f"Xoá nhánh? Gõ 'xoa' để đồng ý: ")
    if not ask(_plain_line(q)):
        return [f"Nhánh {branch} của {name}: giữ."]
    return _delete_branch(name, src, branch, "đã xoá.")


def _clean_chain(last: dict, repos: dict[str, str], ask: Callable[[str], bool], env: Mapping | None) -> list[str]:
    """`last`: `host` của run cuối của chuỗi (run_dir và nhánh chung cả chuỗi; bản trước run để biết có được gọi
    origin không)."""
    run_dir, branch = Path(last["run_dir"]), last["branch"]
    if _real_dir(run_dir) is False:
        return [f"Thư mục run {run_dir} không phải thư mục thật (symlink hay tệp); không dọn gì."]
    out: list[str] = []
    before = last.get("source_before") or {}
    for name, source in repos.items():
        if not rundir._NAME.fullmatch(name):
            out.append("Bỏ qua một repo có tên lạ trong sổ.")
            continue
        src, wt = Path(source), run_dir / name
        out += _clean_worktree(name, src, wt, branch, ask)
        try:
            now = rundir.source_state(src)
        except rundir.RunDirError:
            now = None
        b = before.get(name) if isinstance(before.get(name), dict) else {}
        # băm `gitdir` không gồm tệp .git/config: so thêm phần `config` theo khoá, trừ khoá push để lại của các nhánh run
        global_before = runs.before_of(last, "git_global_before", name)   # dòng cũ: repo phụ không có số, không gọi
        safe = (now is not None and b.get("gitdir") == now["gitdir"] and isinstance(b.get("config"), dict)
                and _clean_config(b, branch) == _clean_config(now, branch)
                and global_before is not None and rundir.git_global_state(src, env) == global_before)
        heads = rundir.remote_heads(src, env=env) if safe else None
        why = ("ls-remote tới origin hỏng" if safe else
               "cấu hình git của repo hay cấu hình git chung đã đổi từ lúc run bắt đầu, hoặc không so được; "
               "khi đó không gọi origin")
        final = last.get("final") if isinstance(last.get("final"), dict) else {}
        pushed = ((final.get("remote_branch") or {}).get(name) == "present"
                  or rundir._sha(src, f"refs/remotes/origin/{branch}") is not None)
        moved = "tracking" in ((final.get("source_changed_parts") or {}).get(name) or [])
        out += _clean_branch(name, src, wt, branch, ask, heads, why, pushed, moved)
    left: list[str] = []
    try:
        os.rmdir(run_dir)
        out.append(f"Thư mục run {run_dir}: đã xoá.")
    except FileNotFoundError:
        pass
    except OSError as e:
        if e.errno in (errno.ENOTEMPTY, errno.EEXIST):
            try:
                fd = os.open(run_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
                try:
                    left = sorted(os.listdir(fd))
                finally:
                    os.close(fd)
            except OSError:
                left = []
            shown = ", ".join(_plain_line(x) for x in left[:20]) + (", …" if len(left) > 20 else "")
            out.append(f"Thư mục run {run_dir} còn: {shown}. Không xoá; xem rồi tự xoá nếu muốn.")
        else:
            out.append(f"Thư mục run {run_dir}: không xoá được.")
    places = [str(run_dir)] + [str(run_dir / n) for n in repos if rundir._NAME.fullmatch(n)]
    for p in places:
        proj = _project_dir(p)
        if os.path.lexists(proj):
            out.append(f"Còn thư mục dự án của Claude: {proj} (không xoá; tự xoá nếu muốn).")
    projects = _claude_projects()
    for p in sorted(projects.keys() & set(places)):
        out.append(f"Còn mục dự án {p} trong ~/.claude.json (không sửa; tự gỡ nếu muốn).")
    return out


def clean(book: Path, target: str, *, ask: Callable[[str], bool], now: float,
          env: Mapping | None = None, merges: Path | None = None) -> list[str]:
    """Dọn worktree, nhánh và thư mục run của một run (`target` là mã run) hay của mọi run `host` đã chốt (`--all`).
    Trả các dòng in cho Linh, tiếng Việt. `ask(câu hỏi)` True nghĩa là Linh đồng ý. Từ chối khi chuỗi còn run đang
    chạy hay còn phiên người làm giữ khoá chuỗi. `merges`: thư mục bản ghi nút Gộp (gateway.MERGES)."""
    rows = _host_rows(book)
    out: list[str] = []
    if target == "--all":
        chains = list(dict.fromkeys(r["chain"] for r in rows if r["host"].get("finalized_at") is not None))
        try:
            bad = [f.name for f in sorted(book.glob("*.json")) if runs.book_read(book, f.stem) is None]
        except OSError:
            bad = []
        if bad:
            out.append(_plain_line(f"Bỏ qua {len(bad)} dòng sổ không đọc được (hỏng, sai khuôn hay quá lớn): "
                                   f"{', '.join(bad[:10])}" + (", …" if len(bad) > 10 else "") + "."))
    else:
        e = runs.book_read(book, target) if isinstance(target, str) else None
        path = runs._file(book, target) if isinstance(target, str) else None
        if e is None and path is not None and os.path.lexists(path):
            return [_plain_line(f"Dòng sổ của run {target} không đọc được (hỏng, sai khuôn hay quá lớn): {path}. "
                                "Không dọn gì.")]
        if e is None or e.get("mode") != "host":
            return [_plain(f"Không có run host tên {target} trong sổ.")]
        chains = [e["chain"]]
    for chain in chains:
        if any(runs.book_running(r, now) for r in rows if r["chain"] == chain):
            out.append(f"Chuỗi {chain}: còn run đang chạy; không dọn.")
            continue
        with chain_lock(chain, 0) as got:
            if not got:
                out.append(f"Chuỗi {chain}: phiên người làm còn sống, hay một lượt nối tiếp đang được tạo (giữ khoá "
                           "chuỗi); không dọn.")
                continue
            # Mục 13: đọc lại trong khoá. Lượt nối tiếp ghi sổ trong khoá này (gateway._start_host), nên dòng nào
            # chen vào giữa lần kiểm ở trên và lúc giành khoá đều thấy ở đây.
            members = [r for r in _host_rows(book) if r["chain"] == chain]
            if not members or any(runs.book_running(r, now) for r in members):
                out.append(f"Chuỗi {chain}: còn run đang chạy; không dọn.")
                continue
            repos: dict[str, str] = {}
            for r in members:
                for name, spec in r["host"]["repos"].items():
                    repos.setdefault(name, spec["source"])
            out.append(f"Chuỗi {chain}:")
            out += _clean_chain(members[-1]["host"], repos, ask, env)
            out += _remove_private(members)
            if merges is not None and merges.is_dir():
                out += _drop_merges(merges, chain, Path(members[-1]["host"]["run_dir"]))
    if target == "--all":
        out += _orphan_dirs(book)
    if not chains:
        out.append("Không có run nào để dọn.")
    return out


def _drop_merges(merges: Path, chain: str, run_dir: Path) -> list[str]:
    """Xoá bản ghi nút Gộp của các repo vừa mất worktree. Repo còn worktree thì vẫn được theo dõi
    (gateway.merge_candidates), nên bản ghi ở lại: xoá là quên câu "Không gộp" và gửi nút lần nữa."""
    out = []
    with runs.lock(merges):
        for f in sorted(merges.glob("*.json")):
            d = runs._load(f)
            repo = d.get("repo") if isinstance(d, dict) and d.get("chain") == chain else None
            if isinstance(repo, str) and rundir._NAME.fullmatch(repo) and not (run_dir / repo).is_dir():
                try:
                    f.unlink()
                    out.append(f"Bản ghi nút Gộp của {repo} ({f}): đã xoá.")
                except OSError:
                    out.append(f"Bản ghi nút Gộp của {repo} ({f}): không xoá được; tự xoá nếu muốn.")
    return out


def _remove_private(members: list[dict]) -> list[str]:
    """Mục 15: xoá `CHAIN_LOCKS/<run>.d` (bản chép lời nhắc, dấu bước của cổng) của mọi run trong chuỗi đã dọn.
    `shutil.rmtree` không đi theo symlink (bản dùng fd trên Linux); thư mục gốc là symlink thì nó từ chối.
    L3: xoá cả sổ lệnh của run (`ledger.path`, tới 2.000 lệnh của người làm, có thể còn bí mật mà phép che bỏ sót);
    `unlink` gỡ chính tên đó, không đi theo symlink."""
    out = []
    for r in members:
        d = CHAIN_LOCKS / f"{r['run_id']}.d"
        if os.path.lexists(d):
            try:
                shutil.rmtree(d)
                out.append(f"Thư mục riêng của cổng {d}: đã xoá.")
            except OSError:
                out.append(f"Thư mục riêng của cổng {d}: không xoá được; tự xoá nếu muốn.")
        try:
            book = ledger.path(r["run_id"])
        except ValueError:
            continue
        if os.path.lexists(book):
            try:
                os.unlink(book)
                out.append(f"Sổ lệnh của run {r['run_id']} ({book}): đã xoá.")
            except OSError:
                out.append(f"Sổ lệnh của run {r['run_id']} ({book}): không xoá được; tự xoá nếu muốn.")
    return out


def _orphan_dirs(book: Path) -> list[str]:
    """Mục 23: thư mục run dưới `RUNS_ROOT` không có dòng sổ (gateway dừng giữa `rundir.create` và `book_write`).
    Không gỡ gì tự động: chỉ in hai lệnh git cho Linh tự chạy ở repo thật."""
    try:
        dirs = sorted(e.name for e in os.scandir(runs.RUNS_ROOT)
                      if e.is_dir(follow_symlinks=False) and runs._REF.fullmatch(e.name))
    except OSError:
        return []
    out = []
    for name in dirs:
        if os.path.lexists(book / f"{name}.json"):
            continue
        run_dir = runs.RUNS_ROOT / name
        try:
            repos = sorted(e.name for e in os.scandir(run_dir)
                           if e.is_dir(follow_symlinks=False) and rundir._NAME.fullmatch(e.name))
        except OSError:
            repos = []
        out.append(_plain_line(f"Thư mục run {run_dir} không có dòng sổ (gateway dừng giữa lúc tạo worktree và ghi "
                               "sổ). Không dọn tự động; xem rồi chạy ở repo thật của từng repo:"))
        out += [_plain_line(f"  git -C <thư mục repo thật> worktree remove {run_dir / n}") for n in repos]
        out.append(_plain_line(f"  git -C <thư mục repo thật> branch -D agent/{name}"))
    return out
