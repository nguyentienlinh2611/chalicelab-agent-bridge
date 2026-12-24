"""Nút Gộp trên Telegram: luật quyết định một PR đã đủ điều kiện gộp chưa, đọc PR, và hai lần ghi GitHub duy nhất
của cầu nối (gọi Codex, gộp đúng một commit). Ở đây chưa có trạng thái.

Mọi thứ đọc từ GitHub là dữ liệu không tin được: thiếu, lạ hay sai dạng thì không bao giờ đọc thành đạt."""
from __future__ import annotations

import json
import math
import re
import time as clock
from collections.abc import Mapping
from datetime import datetime, time, timedelta
from fnmatch import fnmatchcase
from zoneinfo import ZoneInfo

from agent_bridge import finalize, parallel, rundir, runs

ALWAYS_NEVER = (".github/*",)          # PR sửa CI của chính nó thì "CI xanh" vô nghĩa
TRADING_REPO = "chalicelab-trading"    # tên repo trên GitHub, không phải tên trong cấu hình
# ponytail: giờ phiên viết cứng và không biết ngày lễ (ngày lễ chỉ cấm thừa); đổi giờ phiên thì sửa ở đây
SESSIONS = ((time(9, 0), time(11, 30)), (time(13, 0), time(14, 45)))
SESSION_LEAD = timedelta(minutes=15)
CODEX_LOGIN = "chatgpt-codex-connector[bot]"
FIXABLE = ("codex_findings", "ci_failed")
# giây một mã đứng liên tục thì báo Linh một tin chữ; mã không có khoá thì không báo
TELL_AFTER = {
    "needs_ack": 0, "unreadable": 30 * 60, "no_pr": 10 * 60, "pr_shape": 0, "head_moved": 0, "forbidden_path": 0,
    "files_incomplete": 0, "conflict": 0, "not_mergeable": 10 * 60, "ci_failed": 0, "ci_pending": 60 * 60,
    "ci_missing": 10 * 60, "codex_findings": 0, "codex_limit": 0, "codex_waiting": 30 * 60,
}
READ_BUDGET = 25        # giây cho mọi lời gọi đọc của một PR, chạy song song
MERGE_TIMEOUT = 30

_NEVER_MAX = 100
_DETAIL_MAX = 300
_VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")
# neo vào đầu bình luận: một bình luận chép lại tin cũ không phải là tin đó
_RECEIPT = re.compile(r"(?:<!-- codex-review-receipt:v1 -->\s*)?Codex Review: Didn't find any major issues")
_REVIEWED = re.compile(r"^\*\*Reviewed commit:\*\* `([0-9a-f]{10,40})`", re.MULTILINE)
_STATE = re.compile(r"<!-- codex-pull-request-review-summary -->\s*<!-- codex-review-state:v1 (.*?) -->", re.DOTALL)
_RANK = {"limit": 0, "running": 1, "clean": 1, "findings": 2}   # cùng giây: số lớn thắng


def repo_rules(v: object) -> dict | None:
    """Khoá `merge` của một repo trong cấu hình; None khi không khai. `never` bắt buộc có (được rỗng), để không repo
    nào mở vì quên khai."""
    if v is None:
        return None
    if not isinstance(v, dict) or set(v) != {"never", "ci"}:
        raise ValueError('merge must have exactly the keys "never" and "ci"')
    never = v["never"]
    if (not isinstance(never, list) or len(never) > _NEVER_MAX
            or not all(isinstance(p, str) and p and p == p.strip() and not p.startswith(("/", "./"))
                       and not p.endswith("/") for p in never)):
        raise ValueError(f'merge.never must be a list of at most {_NEVER_MAX} path patterns: non-empty, no surrounding '
                         'whitespace, not starting with "/" or "./", not ending with "/"')
    if not isinstance(v["ci"], bool):
        raise ValueError("merge.ci must be true or false")
    return v


def forbidden(files: list[dict], never: list[str]) -> list[str]:
    """Tên (mới hay cũ, để đổi tên không lách được) khớp `never` hoặc `ALWAYS_NEVER`; `*` khớp cả `/`."""
    names = (f.get(key) for f in files for key in ("filename", "previous_filename"))
    return list(dict.fromkeys(n for n in names
                              if isinstance(n, str) and any(fnmatchcase(n, p) for p in (*ALWAYS_NEVER, *never))))


def market_open(github_name: str, now: float) -> bool:
    """Đang trong giờ cấm gộp của repo giao dịch (gộp là triển khai)."""
    if github_name.lower() != TRADING_REPO:
        return False
    at = datetime.fromtimestamp(now, _VIETNAM)
    return at.weekday() < 5 and any(
        datetime.combine(at.date(), start, _VIETNAM) - SESSION_LEAD <= at < datetime.combine(at.date(), end, _VIETNAM)
        for start, end in SESSIONS)


def _epoch(text: object) -> float | None:
    try:
        at = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return at.timestamp() if at.tzinfo else None


def _from_codex(entry: object) -> bool:
    user = entry.get("user") if isinstance(entry, dict) else None
    return isinstance(user, dict) and user.get("login") == CODEX_LOGIN and user.get("type") == "Bot"


def _state_kind(head: str, raw: str) -> str | None:
    """Trạng thái máy đọc cộng dồn qua các commit: chỉ được nói "sạch" hay "đang chạy", không bao giờ "có góp ý"."""
    try:
        review = json.loads(raw)["code_review"]
        sha, status, findings = review["commit_sha"], review["status"], review["has_any_findings"]
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
    if sha != head:
        return None
    if status == "running":
        return "running"
    return "clean" if status == "completed" and findings is False else None


def _comment_mark(head: str, c: dict) -> tuple[object, str | None]:
    """(chuỗi giờ, loại) của một bình luận của Codex."""
    body = c.get("body")
    if not isinstance(body, str):
        return None, None
    if state := _STATE.match(body):
        return c.get("updated_at"), _state_kind(head, state[1])     # một bình luận, sửa tại chỗ
    if "You have reached your Codex usage limits" in body:
        return c.get("created_at"), "limit"
    sha = _REVIEWED.search(body)
    clean = _RECEIPT.match(body) and sha and head.startswith(sha[1])
    return c.get("created_at"), "clean" if clean else None


def codex_verdict(head: str, comments: list, reviews: list, *, since: float) -> str:
    """"clean" | "findings" | "running" | "limit" | "none" cho commit `head`, chỉ tính dấu từ `since`. Góp ý không đọc
    được giờ thì coi là mới nhất: bỏ nó là để một tin sạch cũ hơn thắng."""
    marks = [_comment_mark(head, c) for c in comments if _from_codex(c)]
    found = [(at, _RANK[kind], kind) for text, kind in marks
             if kind and (at := _epoch(text)) is not None and at >= since]
    for r in reviews:
        if _from_codex(r) and r.get("commit_id") == head:
            at = _epoch(r.get("submitted_at"))
            at = math.inf if at is None else at
            if at >= since:
                found.append((at, _RANK["findings"], "findings"))
    # "đang chạy" chỉ dùng khi chưa có phán quyết; "hết lượt" chỉ thắng khi mới hơn
    pool = ([m for m in found if m[2] in ("clean", "findings")] or [m for m in found if m[2] == "running"])
    pool += [m for m in found if m[2] == "limit"]
    return max(pool)[2] if pool else "none"


def _clean(text: object) -> str:
    return runs.plain_line(str(text))[:_DETAIL_MAX]


def blockers(cand: dict, facts: dict, *, now: float) -> dict[str, str]:
    """{mã: chi tiết đã làm sạch} của mọi luật chưa đạt; rỗng là được gửi nút."""
    out: dict[str, str] = {}
    if cand.get("needs_ack") is not False:
        out["needs_ack"] = ""
    if market_open(cand["name"], now):
        out["market_open"] = ""
    if "error" in facts:
        return out | {"unreadable": _clean(facts["error"])}
    count, pr = facts.get("prs_open"), facts.get("pr")
    if type(count) is not int:
        return out | {"unreadable": "số PR đang mở"}
    if count == 0:
        return out | {"no_pr": ""}
    if count != 1:
        return out | {"pr_shape": f"có {count} PR đang mở"}
    # PR có thể vừa bị đóng hay gộp giữa lúc liệt kê và lúc đọc
    if isinstance(pr, dict) and (pr.get("state") != "open" or pr.get("merged") is not False):
        return out | {"no_pr": ""}
    files, ci, statuses = facts.get("files"), facts.get("ci"), facts.get("statuses")
    if not (isinstance(pr, dict) and isinstance(ci, dict) and isinstance(statuses, dict) and isinstance(files, list)
            and all(isinstance(f, dict) and isinstance(f.get("filename"), str)
                    and isinstance(f.get("previous_filename"), str | None) for f in files)):
        return out | {"unreadable": "dữ kiện về PR"}

    repo = pr.get("head_repo")
    shape = [why for bad, why in (
        (pr.get("draft") is not False, "PR nháp"),
        (pr.get("base") != "main", "đích không phải main"),
        (pr.get("head_ref") != cand["branch"], "không phải nhánh của chuỗi"),
        (not isinstance(repo, str) or repo.lower() != f"{cand['owner']}/{cand['name']}".lower(), "PR từ bản fork"),
        (pr.get("auto_merge") is not False, "đang bật tự gộp"),
    ) if bad]
    if shape:
        out["pr_shape"] = ", ".join(shape)
    head = cand["head"]
    if not head or pr.get("head_sha") != head or cand["result_head"] != head:
        out["head_moved"] = _clean(f"PR {str(pr.get('head_sha'))[:10]}, nhánh {str(head)[:10]}, "
                                   f"người soát {str(cand['result_head'])[:10]}")
    if bad_paths := forbidden(files, cand["rules"]["never"]):
        out["forbidden_path"] = _clean(", ".join(bad_paths))
    if type(pr.get("changed_files")) is not int or pr["changed_files"] != len(files):
        out["files_incomplete"] = _clean(f"đọc được {len(files)} trên {pr.get('changed_files')} tệp")
    checks, total, status = ci.get("state"), statuses.get("total"), statuses.get("state")
    if type(total) is not int:
        out["unreadable"] = "commit status"
        total = 0
    status = status if total > 0 else "success"     # 0 status thì GitHub vẫn trả "pending": bỏ qua
    if checks not in ("success", "failure", "pending", "none") or status not in ("success", "pending", "failure",
                                                                              "error"):
        out["unreadable"] = "kết quả CI"
    if checks == "failure" or status in ("failure", "error"):
        names = ci.get("failed") if checks == "failure" else None
        out["ci_failed"] = _clean(", ".join(map(str, names[:5])) if names else "commit status")
    if checks == "pending" or status == "pending":
        out["ci_pending"] = ""
    if checks == "none" and cand["rules"].get("ci") is not False:
        out["ci_missing"] = ""

    mergeable, merge_state = pr.get("mergeable"), pr.get("mergeable_state")
    # "unstable" chỉ là tiếng vọng của CI khi mã CI đã nói rồi
    echo = merge_state == "unstable" and ("ci_pending" in out or "ci_failed" in out)
    if mergeable is False or merge_state == "dirty":
        out["conflict"] = ""
    elif mergeable is not True or (merge_state != "clean" and not echo):
        out["not_mergeable"] = _clean(merge_state)

    codex = facts.get("codex")
    if codex != "clean":
        out[{"findings": "codex_findings", "limit": "codex_limit"}.get(codex, "codex_waiting")] = ""
    return out


# ---------------------------------------------------------------- GitHub: đọc một PR

def _repo_path(cand: dict, number: int = 1) -> str | None:
    """`repos/<chủ>/<tên>` khi mọi thứ đi vào đường dẫn đều hợp lệ; không thì None và không gọi gì."""
    owner, name = cand.get("owner"), cand.get("name")
    ok = finalize._repo_ok(owner, name) and type(number) is int and number > 0
    return f"repos/{owner}/{name}" if ok else None


def _is_commit(sha: object) -> bool:
    return isinstance(sha, str) and bool(rundir._HEX40.fullmatch(sha))


def _need(ok: bool) -> None:
    if not ok:
        raise finalize.BadAnswer()


def _pr(answer: object, number: int) -> dict:
    """`PR` từ `GET pulls/<number>`. Thiếu trường hay sai dạng thì ném. `merge_commit_sha` chỉ được đọc khi đã gộp:
    PR chưa gộp cũng có, đó là commit gộp thử của GitHub."""
    _need(isinstance(answer, dict))
    head, base, merged = answer["head"], answer["base"], answer["merged"]
    repo, auto, mergeable = head["repo"], answer["auto_merge"], answer["mergeable"]
    full = None if repo is None else repo["full_name"]
    texts = (answer["title"], base["ref"], head["ref"], answer["mergeable_state"], *(() if repo is None else (full,)))
    counts = [answer[k] for k in ("changed_files", "additions", "deletions")]
    url, sha, state, draft = finalize._url(answer["html_url"]), head["sha"], answer["state"], answer["draft"]
    _need(type(answer["number"]) is int and answer["number"] == number and url is not None and _is_commit(sha)
          and state in ("open", "closed") and isinstance(merged, bool) and isinstance(draft, bool)
          and isinstance(mergeable, bool | None) and all(isinstance(t, str) for t in texts)
          and all(type(n) is int and n >= 0 for n in counts))
    merge_sha = answer["merge_commit_sha"] if merged else None
    _need(not merged or _is_commit(merge_sha))
    return {"number": number, "url": url, "title": _clean(answer["title"]), "state": state, "merged": merged,
            "merge_sha": merge_sha, "draft": draft, "base": _clean(base["ref"]), "head_ref": _clean(head["ref"]),
            "head_sha": sha, "head_repo": None if full is None else _clean(full), "auto_merge": auto is not None,
            "mergeable": mergeable, "mergeable_state": _clean(answer["mergeable_state"]),
            "changed_files": counts[0], "additions": counts[1], "deletions": counts[2]}


def _files(answer: object) -> list[dict]:
    """Tên để nguyên văn (luật cấm so trên đó). Tệp đổi tên mà thiếu tên cũ là không đọc được: đổi tên ra khỏi vùng
    cấm sẽ lọt. Trang đầy để `blockers` xử: số đọc được khác `changed_files`."""
    out = []
    for f in finalize._elements(answer):
        name, status, old = f.get("filename"), f.get("status"), f.get("previous_filename")
        _need(isinstance(name, str) and isinstance(status, str)
              and isinstance(old, str if status == "renamed" else str | None))
        out.append({"filename": name, "previous_filename": old})
    return out


def _whole_page(answer: object) -> list[dict]:
    """Góp ý và bình luận chỉ đọc một trang: trang đầy là có thể còn dấu mới hơn chưa thấy."""
    out = finalize._elements(answer)
    _need(len(out) < finalize.GITHUB_PAGE)
    return out


def _statuses(answer: object) -> dict:
    _need(isinstance(answer, dict) and isinstance(answer.get("state"), str)
          and type(answer.get("total_count")) is int and answer["total_count"] >= 0)
    return {"state": _clean(answer["state"]), "total": answer["total_count"]}


def read(cand: dict, *, gh: str | None = None, env: Mapping | None = None) -> dict:
    """`facts` cho `blockers`: tìm PR của nhánh, rồi sáu lời gọi GET cùng lúc, tất cả trong READ_BUDGET giây. Chỉ một
    PR đã đóng (đầu đúng commit đang xét) thì chỉ đọc PR đó. Không bao giờ ném: hỏng thì `{"error": ...}`."""
    try:
        return _read(cand, finalize.GH if gh is None else gh, env)
    except Exception as e:  # noqa: BLE001 — câu trả lời là dữ liệu lạ: mọi lỗi là "không đọc được"
        return {"error": f"đọc GitHub hỏng ({type(e).__name__})"}


def _read(cand: dict, gh: str, env: Mapping | None) -> dict:
    deadline = clock.monotonic() + READ_BUDGET
    base, head = _repo_path(cand), cand["head"]
    if base is None or not _is_commit(head):
        return {"error": "tên repo hay commit của nhánh không hợp lệ"}
    rule, prs = finalize.branch_prs(cand["owner"], cand["name"], cand["branch"], gh=gh, env=env,
                                    timeout=finalize.GITHUB_TIMEOUT, budget=READ_BUDGET)
    if prs is None:
        return {"error": f"không đọc được danh sách PR của nhánh ({rule['reason']})"}
    opened = [p for p in prs if p["state"] == "open"]
    facts = {"prs_open": len(opened), "pr": None, "files": [], "ci": {"state": "unknown", "failed": []},
             "statuses": {"state": "unknown", "total": 0}, "codex": "none"}
    # PR đang mở, hay PR đã đóng có đầu đúng commit này (đã gộp trước, rồi số lớn trước)
    same = opened or sorted((p for p in prs if p["head_sha"] == head), key=lambda p: p["merged_at"] is None)
    if len(opened) > 1 or not same:
        return facts
    number, genv, page = same[0]["number"], finalize._gh_env(env), f"?per_page={finalize.GITHUB_PAGE}"

    def get(path: str, parse):
        return parse(finalize._gh_get(path, gh, finalize.GITHUB_TIMEOUT, deadline, genv))

    calls = {"PR": lambda: get(f"{base}/pulls/{number}", lambda a: _pr(a, number))}
    if opened:
        calls |= {
            "danh sách tệp": lambda: get(f"{base}/pulls/{number}/files{page}", _files),
            "góp ý": lambda: get(f"{base}/pulls/{number}/reviews{page}", _whole_page),
            "bình luận": lambda: get(f"{base}/issues/{number}/comments{page}", _whole_page),
            "CI": lambda: finalize.check_runs(cand["owner"], cand["name"], head, gh=gh, env=env,
                                              timeout=finalize.GITHUB_TIMEOUT, budget=deadline - clock.monotonic()),
            "commit status": lambda: get(f"{base}/commits/{head}/status{page}", _statuses)}
    got = parallel.each(calls, lambda what: calls[what](), deadline=deadline + finalize.ROUND_MARGIN)
    for what, value in got.items():
        if isinstance(value, BaseException):
            return {"error": f"đọc {what} hỏng ({type(value).__name__})"}
    if not opened:
        return facts | {"pr": got["PR"]}
    return facts | {"pr": got["PR"], "files": got["danh sách tệp"], "ci": got["CI"], "statuses": got["commit status"],
                    "codex": codex_verdict(head, got["bình luận"], got["góp ý"], since=cand["since"])}


# ---------------------------------------------------------------- GitHub: hai lần ghi duy nhất của cầu nối

def ping_codex(cand: dict, number: int, *, gh: str | None = None, env: Mapping | None = None) -> bool:
    """Bình luận đúng chữ `@codex review`. `-f` gửi nguyên văn; `-F` sẽ hiểu `@` là tên tệp. False nghĩa là không biết
    đã gửi được chưa (quá hạn thì bình luận có thể đã đăng), không phải chắc chắn chưa gửi."""
    base = _repo_path(cand, number)
    if base is None:
        return False
    argv = [finalize.GH if gh is None else gh, "api", "-X", "POST", "--hostname", "github.com",
            f"{base}/issues/{number}/comments", "-f", "body=@codex review"]
    try:
        return finalize._gh_run(argv, finalize.GITHUB_TIMEOUT, finalize._gh_env(env))[0] == 0
    except Exception:  # noqa: BLE001 — không biết đã đăng chưa: người gọi vẫn ghi `pinged_at`, không gọi lần hai
        return False


def merge_pr(cand: dict, number: int, *, gh: str | None = None, env: Mapping | None = None) -> tuple[str, str]:
    """Gộp PR đúng ở commit `cand["head"]` (`sha=`: GitHub từ chối khi đầu PR đã đổi). ("merged", commit gộp) |
    ("refused", lý do ngắn) | ("unknown", ""). Gửi một lần, rồi luôn đọc lại PR và tin PR, không tin mã thoát."""
    base, head = _repo_path(cand, number), cand.get("head")
    if base is None or not _is_commit(head):
        return "refused", "tên repo, số PR hay commit không hợp lệ"
    gh, genv = finalize.GH if gh is None else gh, finalize._gh_env(env)
    argv = [gh, "api", "-X", "PUT", "--hostname", "github.com", f"{base}/pulls/{number}/merge", "-f", f"sha={head}",
            "-f", "merge_method=merge"]
    try:
        code, out = finalize._gh_run(argv, MERGE_TIMEOUT, genv)
    except Exception:  # noqa: BLE001 — quá hạn hay hỏng: lệnh có thể đã tới GitHub, đọc lại mới biết
        code, out = None, b""
    try:
        deadline = clock.monotonic() + finalize.GITHUB_TIMEOUT
        pr = _pr(finalize._gh_get(f"{base}/pulls/{number}", gh, finalize.GITHUB_TIMEOUT, deadline, genv), number)
    except Exception:  # noqa: BLE001
        return "unknown", ""
    if pr["merged"]:
        return (("merged", pr["merge_sha"]) if pr["head_sha"] == head
                else ("refused", "PR đã được gộp ở một commit khác"))
    why = _refusal(code, out)
    return ("refused", why) if why else ("unknown", "")


def _refusal(code: int | None, out: bytes) -> str:
    """Lý do GitHub từ chối (mã 4xx trong thân trả lời); "" khi không có câu từ chối rõ: mất mạng, 5xx, hay lời gọi
    báo thành công mà PR còn mở. Khi đó chưa biết lệnh gộp có còn chạy bên GitHub hay không."""
    if not code:
        return ""
    try:
        answer = json.loads(out)
        status, message = answer["status"], answer.get("message")
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return ""
    if not isinstance(status, str) or not re.fullmatch(r"4[0-9]{2}", status):
        return ""
    return f"GitHub trả {status}" + (f": {_clean(message)[:150]}" if isinstance(message, str) else "")
