"""ID ổn định của repo GitHub đứng sau mỗi nguồn `host` (AB-PAR-2A). Tắt khi `gateway.json` không có `"repo_identity": true`.

Tên repo trên GitHub đổi được và dùng lại được; `id` thì không. Module này đọc `id` bằng đúng đường đọc đã có
(`finalize._gh_get`: `gh api -X GET`, host ghim, môi trường lọc, có hạn, stderr bỏ), từ tên mà `origin` của checkout đang
ghi, không bao giờ từ tên do agent hay ChatGPT đưa. Chỉ đọc: không ghi gì, không duyệt hay nộp gì.

Một bản ghim (`pin`) của một repo: {"host", "repository_id", "origin", "canonical", "path"}; tên viết chữ thường. `origin` là
tên checkout đang dùng, `canonical` là tên GitHub trả lời. Hai tên khác nhau chỉ được nhận là đổi tên khi hỏi lại bằng tên
mới cũng ra đúng ID và tên đó.

`mark` là phần đuôi của `nonce`: băm mọi bản ghim và gốc đã duyệt. CAO băm nguyên `nonce` vào `plan_id`, kịch bản không đọc nó,
nên bản ghim gắn vào đúng kế hoạch mà `review_loop.py` không đổi một byte (đổi tệp đó làm mất mọi lượt duyệt đang chờ).

`local` xét checkout; `worktrees` xét đúng worktree mà run sẽ chạy trong đó, vì `includeIf` và `config.worktree` cho nó cấu hình
hiệu lực khác checkout (AB-PAR-2C). Cả hai chỉ đọc trước khi nộp: cấu hình đổi trong lúc run chạy thì không thấy.

`IdentityError` chỉ mang một mã trong `WHY` và tên repo trong cấu hình; không chữ nào của GitHub hay git đi ra.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from agent_bridge import finalize, parallel, policy, rundir, runs

KEY = "repo_identity"
HOST = "github.com"
NONCE_RANDOM = 32       # số ký tự ngẫu nhiên ở đầu `nonce`; phần sau đó là `mark`
MAX_AGE = 60            # giây từ lúc bắt đầu đọc tới lúc tiêu lượt duyệt
# Cùng luật tên repo với sổ giữ chỗ của AB-PAR-1 (test_identity giữ khớp; module đó chưa được nhập): chữ thường, không `.git`.
_NAME = re.compile(r"[a-z0-9][a-z0-9-]*/(?!\.{1,2}$)(?![a-z0-9._-]*\.git$)[a-z0-9._-]{1,100}")
_SHOWN = ("host", "repository_id", "origin", "canonical")   # phần người duyệt thấy; `path` ở `request.sources`

WHY = {
    "path": "its folder is no longer a plain directory at the configured path",
    "not_allowed": ("its origin does not have exactly one fetch and one push address for the same plain github.com "
                    "repository that this workspace may use"),
    "unsafe": "its git settings could redirect origin or run a program, or could not be read",
    "push": ("its git settings could send a plain git push to another repository or branch than the run branch on origin, or "
             "run a program for it"),
    "worktree": ("its run worktree is not the approved one (another folder, branch or repository), or settings that apply only "
                 "there give origin another address"),
    "unavailable": "GitHub could not be read (network, login, rate limit, time limit, or no such repository)",
    "invalid": "GitHub's answer has no usable repository id and name",
    "ambiguous": "GitHub's answers for its old and its new name do not agree",
    "conflict": "it is the same GitHub repository as another one of this plan, or shares a name or folder with it",
    "other_repository": "its name now belongs to a different GitHub repository (the id changed)",
    "renamed": "it was renamed on GitHub (same id, new name)",
    "origin": "its origin now names another address than the approved one",
    "base": "main on origin is no longer the approved base commit",
    "base_unknown": "main on origin could not be read",
}
# Chứng minh được là khác thứ đã duyệt: cần kế hoạch mới. Các mã còn lại là chưa biết: lượt duyệt được giữ để thử lại.
CHANGED = frozenset({"path", "not_allowed", "conflict", "other_repository", "renamed", "origin", "base", "worktree"})


class IdentityError(Exception):
    def __init__(self, code: str, repo: str = ""):
        super().__init__(code)
        self.code, self.repo = code, repo


def enabled(raw: object) -> bool:
    """Khoá gốc `repo_identity` của gateway.json. Thiếu là tắt; khác true/false thì ValueError."""
    v = raw.get(KEY, False) if isinstance(raw, dict) else None
    if type(v) is not bool:
        raise ValueError(f"{KEY} must be true or false")
    return v


def _is_name(v: object) -> bool:
    return isinstance(v, str) and bool(_NAME.fullmatch(v))


def _is_id(v: object) -> bool:
    return type(v) is int and 0 < v < 2**63     # `True` là int trong Python: không phải ID


def local(source: Path, approved: str | None = None) -> str:
    """Tên GitHub mà `origin` của checkout fetch và push tới, không gọi mạng. `approved`: tên đã duyệt lúc đăng ký workspace."""
    try:
        plain = os.path.realpath(source, strict=True) == str(source) and os.path.isdir(source)
    except (OSError, ValueError):
        plain = False
    if not plain:
        raise IdentityError("path")
    name = _effective(source)
    if not _is_name(name) or (approved is not None and name != approved.lower()):
        raise IdentityError("not_allowed")
    return name


def _effective(path: Path, branch: str = "") -> str:
    """`rundir.origin_target` theo cấu hình hiệu lực ở `path`, sau khi loại cấu hình không an toàn hay đổi đích push."""
    if rundir.risky_config(path) != []:
        raise IdentityError("unsafe")
    redirected = rundir.push_redirected(path, branch)
    if redirected:
        raise IdentityError("push")
    name = rundir.origin_target(path)
    if redirected is None or name is None:
        raise IdentityError("unsafe")
    return name


def worktree(wt: Path, source: Path, branch: str, origin: str) -> None:
    """`wt` là worktree của `source` ở nhánh `branch`, và cấu hình hiệu lực trong nó fetch và push tới đúng `origin` đã duyệt;
    không thì IdentityError. Không gọi mạng."""
    linked = rundir.is_worktree_of(wt, source, branch)
    if linked is None:
        raise IdentityError("unsafe")
    if not linked:
        raise IdentityError("worktree")
    if _effective(wt, branch) != origin:
        raise IdentityError("worktree")
    # Cấu hình chung của người vận hành được tin khi nó áp như nhau cho checkout; phần chỉ áp cho worktree thì không.
    shared = rundir.shared_risky(wt)
    if shared is None or shared != rundir.shared_risky(source):
        raise IdentityError("unsafe")


def worktrees(pins: dict[str, dict], sources: dict[str, Path], run_dir: Path, branch: str) -> None:
    """`worktree` cho mọi repo đã ghim, `run_dir/<tên>`; IdentityError của repo hỏng đầu tiên theo tên."""
    for n in sorted(pins):
        try:
            worktree(run_dir / n, sources[n], branch, pins[n]["origin"])
        except IdentityError as e:
            raise IdentityError(e.code, n) from None


def _ask(name: str, deadline: float) -> tuple[int, str]:
    try:
        d = finalize._gh_get(f"repos/{name}", finalize.GH, finalize.GITHUB_TIMEOUT, deadline, finalize._gh_env(None))
    except finalize.BadAnswer:
        raise IdentityError("invalid") from None
    except finalize.GitHubCheckError:
        raise IdentityError("unavailable") from None
    rid, full = (d.get("id"), d.get("full_name")) if isinstance(d, dict) else (None, None)
    # isascii trước lower(): U+212A viết thường thành "k"
    if not _is_id(rid) or not isinstance(full, str) or not full.isascii() or not _is_name(full.lower()):
        raise IdentityError("invalid")
    return rid, full.lower()


def _one(source: Path, approved: str | None, deadline: float) -> dict:
    origin = local(source, approved)
    rid, canonical = _ask(origin, deadline)
    if canonical != origin and _ask(canonical, deadline) != (rid, canonical):
        raise IdentityError("ambiguous")
    return {"host": HOST, "repository_id": rid, "origin": origin, "canonical": canonical, "path": str(source)}


def resolve(sources: dict[str, Path], approved: str | None = None) -> dict[str, dict]:
    """{tên repo: bản ghim} của mọi nguồn, cùng lúc, dưới hạn chung `finalize.GITHUB_BUDGET`; hoặc IdentityError của repo
    hỏng đầu tiên theo tên. Không bao giờ trả thiếu repo."""
    deadline = time.monotonic() + finalize.GITHUB_BUDGET
    got = parallel.each(sources, lambda n: _one(sources[n], approved, deadline), deadline=deadline)
    for n in sorted(got):
        if isinstance(got[n], BaseException):
            raise IdentityError(got[n].code if isinstance(got[n], IdentityError) else "unavailable", n)
    _no_clash(got)
    return got


def _no_clash(pins: dict[str, dict]) -> None:
    """Hai repo của một kế hoạch trùng ID, trùng bất kỳ tên nào (kể cả khi ID khác nhau), hay có đường dẫn lồng nhau."""
    names = sorted(pins)
    for i, n in enumerate(names):
        for m in names[:i]:
            a, b = pins[n], pins[m]
            p, q = Path(a["path"]), Path(b["path"])
            if (a["repository_id"] == b["repository_id"] or {a["origin"], a["canonical"]} & {b["origin"], b["canonical"]}
                    or p.is_relative_to(q) or q.is_relative_to(p)):
                raise IdentityError("conflict", n)


def valid(pins: object) -> bool:
    return (isinstance(pins, dict) and bool(pins) and all(
        isinstance(n, str) and isinstance(p, dict) and p.keys() == {*_SHOWN, "path"} and p["host"] == HOST
        and _is_id(p["repository_id"]) and _is_name(p["origin"]) and _is_name(p["canonical"])
        and isinstance(p["path"], str) and os.path.isabs(p["path"]) for n, p in pins.items()))


def mark(pins: dict[str, dict], bases: dict[str, str]) -> str:
    return "." + policy.digest({"v": 1, "repos": pins, "bases": bases}).removeprefix("sha256:")


def shown(pins: dict[str, dict], chain: dict[str, dict] | None) -> dict[str, dict]:
    """Phần của bản ghim vào `plan`, kèm tên cũ khi chuỗi đã được ghim dưới tên khác."""
    return {n: {**{k: p[k] for k in _SHOWN},
                **{f"previous_{k}": chain[n][k] for k in ("origin", "canonical") if chain and chain[n][k] != p[k]}}
            for n, p in pins.items()}


def approved(pending: dict) -> dict[str, dict] | None:
    """Bản ghim của một kế hoạch chờ, dựng lại từ thứ người duyệt đã thấy, hay None khi nó không khớp `nonce`, tức không phải
    thứ CAO đã băm vào `plan_id`."""
    try:
        seen, paths = pending["show"][KEY], pending["request"]["sources"]
        pins = {n: {**{k: p[k] for k in _SHOWN}, "path": paths[n]} for n, p in seen.items()}
        ok = (valid(pins) and pins.keys() == paths.keys()
              and pending["inputs"]["nonce"][NONCE_RANDOM:] == mark(pins, policy.loads(pending["inputs"]["repos"])))
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return None
    return pins if ok else None


def row(pins: dict[str, dict], bases: dict[str, str], at: float) -> dict:
    """Bản ghim trong dòng sổ của run (`host.repo_identity`)."""
    return {"repos": pins, "mark": mark(pins, bases), "verified_at": at}


def of_chain(rows: list[dict]) -> dict[str, dict] | None:
    """Bản ghim mới nhất của một chuỗi (mọi dòng sổ của chuỗi, theo giờ nộp), None khi chưa run nào được ghim. Run đã ghim
    mang hai bản: `host.repo_identity` và dấu `identity_pin` ở ngoài `host`. Thiếu một bản, bản hỏng hay lệch nhau, dòng
    không có cả hai đứng sau một run đã ghim, hay hai run mang ID khác nhau, thì ValueError: không bao giờ đọc thành "chưa
    ghim"."""
    last = None
    for e in rows:
        h = e.get("host") if isinstance(e.get("host"), dict) else {}
        if runs.PIN not in e and KEY not in h:
            if last is not None:
                raise ValueError("a run without identity after a pinned one")
            continue
        got = h.get(KEY)
        pins = got.get("repos") if isinstance(got, dict) else None
        if e.get("mode") != "host" or not valid(pins):      # `mode` host thì `runs` đã kiểm khuôn `host.repos`
            raise ValueError("damaged identity")
        want = mark(pins, {n: r["base"] for n, r in h["repos"].items()})
        if got.get("mark") != want or e.get(runs.PIN) != want:
            raise ValueError("damaged identity")
        if last is not None and ids(last) != ids(pins):
            raise ValueError("identities of one chain differ")
        last = pins
    return last


def ids(pins: dict[str, dict]) -> dict[str, tuple]:
    return {n: (p["host"], p["repository_id"]) for n, p in pins.items()}


def check(old: dict[str, dict], now: dict[str, dict]) -> None:
    """`now` vẫn đúng là `old`, hoặc IdentityError. ID xét trước tên: cùng tên mà khác ID là repo khác."""
    if old.keys() != now.keys():
        raise IdentityError("conflict", min(old.keys() ^ now.keys()))
    for n in sorted(old):
        a, b = old[n], now[n]
        for code, keys in (("other_repository", ("host", "repository_id")), ("path", ("path",)),
                           ("origin", ("origin",)), ("renamed", ("canonical",))):
            if any(a[k] != b[k] for k in keys):
                raise IdentityError(code, n)
