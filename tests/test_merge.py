"""merge.py: luật thuần của nút Gộp, rồi đọc PR và hai lần ghi GitHub qua `gh` giả (không mạng, không trạng thái)."""
import ast
import copy
import json
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from test_finalize import fake_gh

from agent_bridge import finalize, merge

H = "a1b2c3d4e5" + "0" * 30        # commit đang xét
OTHER = "f6e7d8c9b0" + "1" * 30    # commit khác
T0 = 1_790_000_000                 # `since` của mọi ca; giờ trong ca là số giây sau mốc này
BOT = "chatgpt-codex-connector[bot]"


def iso(at: int) -> str:
    return datetime.fromtimestamp(T0 + at, ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")


def comment(body: str, at: int, login: str = BOT, type: str = "Bot", updated: int | None = None) -> dict:
    return {"user": {"login": login, "type": type}, "created_at": iso(at),
            "updated_at": iso(at if updated is None else updated), "body": body}


MARK = "<!-- codex-review-receipt:v1 -->\n\n"
SUMMARY = "<!-- codex-pull-request-review-summary -->\n"


def receipt_text(sha: str, mark: str = MARK) -> str:
    return f"{mark}Codex Review: Didn't find any major issues. Swish!\n\n**Reviewed commit:** `{sha[:10]}`\n"


def receipt(sha: str, at: int, **kw) -> dict:
    return comment(receipt_text(sha), at, **kw)


def quoted(text: str, at: int) -> dict:
    body = "\n".join("> " + line for line in text.splitlines())
    return comment(f"{body}\n\nThe finding still stands.", at)


def state(sha: str, at: int, *, status: str, findings: bool | None) -> dict:
    data = {"code_review": {"commit_sha": sha, "has_any_findings": findings, "status": status}}
    # một bình luận sửa tại chỗ: tạo từ lâu, giờ của trạng thái là `updated_at`
    return comment(f"{SUMMARY}<!-- codex-review-state:v1 {json.dumps(data)} -->\nReviewing", -1000, updated=at)


def review(sha: str, at: int) -> dict:
    return {"user": {"login": BOT, "type": "Bot"}, "submitted_at": iso(at), "commit_id": sha,
            "state": "COMMENTED", "body": "### Codex Review"}


def limit(at: int) -> dict:
    return comment("You have reached your Codex usage limits for code reviews.", at)


CASES = [
    ("tin sạch đúng commit", [receipt(H, 100)], [], "clean"),
    ("tin sạch của commit khác", [receipt(OTHER, 100)], [], "none"),
    ("góp ý ở commit trước, sạch ở commit này; trạng thái vẫn ghi có góp ý (admin#184)",
     [receipt(H, 100), state(H, 102, status="completed", findings=True)], [review(OTHER, 50)], "clean"),
    ("góp ý rồi soát lại sạch trên cùng commit (datafeed#79)", [receipt(H, 100)], [review(H, 50)], "clean"),
    ("sạch rồi có góp ý mới trên cùng commit", [receipt(H, 50)], [review(H, 100)], "findings"),
    ("hai dấu cùng giây: góp ý thắng", [receipt(H, 100)], [review(H, 100)], "findings"),
    ("trạng thái failed rồi mới có tin sạch (market-lake#96)",
     [state(H, 90, status="failed", findings=True), receipt(H, 100)], [], "clean"),
    ("Codex tự soát lúc mở PR, chỉ có trạng thái (workspace#512)",
     [state(H, 100, status="completed", findings=False)], [], "clean"),
    ("chỉ có trạng thái completed kèm góp ý", [state(H, 100, status="completed", findings=True)], [], "none"),
    ("đang chạy", [state(H, 100, status="running", findings=None)], [], "running"),
    ("hết lượt sau cùng", [limit(100)], [review(OTHER, 50)], "limit"),
    ("hết lượt cũ, sạch mới", [limit(50), receipt(H, 100)], [], "clean"),
    ("mọi dấu cũ hơn since", [receipt(H, -100)], [], "none"),
    ("người khác chép tin sạch", [receipt(H, 100, login="linh", type="User")], [], "none"),
    ("đúng login nhưng không phải Bot", [receipt(H, 100, type="User")], [], "none"),
    ("sạch rồi hết lượt sau đó", [receipt(H, 50), limit(100)], [], "limit"),
    ("đang soát lại sau góp ý: góp ý còn đó",
     [state(H, 100, status="running", findings=None)], [review(H, 50)], "findings"),
    ("hết lượt rồi đang chạy lại", [limit(50), state(H, 100, status="running", findings=None)], [], "running"),
    ("trạng thái của commit khác", [state(OTHER, 100, status="completed", findings=False)], [], "none"),
    ("góp ý không đọc được giờ thắng mọi tin sạch",
     [receipt(H, 100)], [review(H, 50) | {"submitted_at": "hôm qua"}], "findings"),
    ("góp ý thiếu giờ, có hết lượt mới hơn", [limit(100)], [review(H, 50) | {"submitted_at": None}], "findings"),
    ("góp ý không đọc được giờ của commit khác", [receipt(H, 100)],
     [review(OTHER, 50) | {"submitted_at": "hôm qua"}], "clean"),
    ("tin sạch không có dòng đánh dấu", [comment(receipt_text(H, ""), 100)], [], "clean"),
    ("tin sạch xuống dòng kiểu \\r\\n", [comment(receipt_text(H).replace("\n", "\r\n"), 100)], [], "clean"),
    ("góp ý chép lại tin sạch cũ", [quoted(receipt_text(H), 200)], [review(H, 100)], "findings"),
    ("chép lại tin sạch, dòng commit không bị trích", [comment(
        "The finding still stands.\n\n" + receipt_text(H, ""), 200)], [review(H, 100)], "findings"),
    ("dòng commit nằm giữa dòng", [comment(
        receipt_text(H).replace("\n**Reviewed", " **Reviewed").replace("\n\n **", " **"), 100)], [], "none"),
    ("bình luận chép lại trạng thái máy đọc", [quoted(state(H, 0, status="completed", findings=False)["body"], 200)],
     [], "none"),
    ("trạng thái nằm giữa bình luận", [comment(
        "Xem:\n" + state(H, 0, status="completed", findings=False)["body"], 200)], [], "none"),
    ("completed mà không nói có góp ý hay không", [state(H, 100, status="completed", findings=None)], [], "none"),
]


@pytest.mark.parametrize("comments, reviews, want", [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_codex_verdict(comments, reviews, want):
    assert merge.codex_verdict(H, comments, reviews, since=T0) == want


def test_codex_verdict_drops_malformed_entries():
    marker = SUMMARY + "<!-- codex-review-state:v1 "
    bad = [None, 7, "x", {}, {"user": None}, {"user": "bot", "body": "x"},
           {**receipt(H, 100), "body": None}, {**receipt(H, 100), "created_at": None},
           {**receipt(H, 100), "created_at": "hôm qua"}, {**receipt(H, 100), "created_at": "2030-01-01T00:00:00"},
           comment(marker + "{hỏng -->", 100), comment(marker + "[1] -->", 100),
           comment(marker + '{"code_review": 3} -->', 100), comment(marker + "[" * 100_000 + " -->", 100)]
    assert merge.codex_verdict(H, bad, bad, since=T0) == "none"
    assert merge.codex_verdict(H, bad + [receipt(H, 100)], bad, since=T0) == "clean"
    # tin sạch, đang chạy, hết lượt mà không đọc được giờ thì bỏ
    untimed = [c | {"created_at": "x", "updated_at": "x"}
               for c in (receipt(H, 100), state(H, 100, status="running", findings=None), limit(100))]
    assert merge.codex_verdict(H, untimed, [], since=T0) == "none"


def test_repo_rules():
    assert merge.repo_rules(None) is None
    good = {"never": [], "ci": True}
    assert merge.repo_rules(good) == good
    for bad in ({"ci": True}, {"never": "a", "ci": True}, {"never": [""], "ci": True}, {"never": [1], "ci": True},
                {"never": ["a"] * 101, "ci": True}, {"never": []}, {"never": [], "ci": 1},
                {"never": [], "ci": True, "auto": True}, {"never": ["/src/*"], "ci": True}, [], "x", False):
        with pytest.raises(ValueError):
            merge.repo_rules(bad)


def test_forbidden():
    def one(name, never=("src/orders/*",), old=None):
        return merge.forbidden([{"filename": name, "previous_filename": old}], list(never))

    assert one("src/orders/a/b.py") == ["src/orders/a/b.py"]
    assert one("docs/x.py", old="src/orders/x.py") == ["src/orders/x.py"]
    assert one(".github/workflows/ci.yml", never=()) == [".github/workflows/ci.yml"]
    assert one("docs/a.md") == []
    assert one("src/Orders/a.py") == []


@pytest.mark.parametrize("day, at, want", [
    (24, "08:44:59", False), (24, "08:45:00", True), (24, "11:29:59", True), (24, "11:30:00", False),
    (24, "12:44:59", False), (24, "12:45:00", True), (24, "14:44:59", True), (24, "14:45:00", False),
    (26, "10:00:00", False),
])
def test_market_open(day, at, want):
    now = datetime.fromisoformat(f"2026-12-{day}T{at}+07:00").timestamp()
    assert merge.market_open("chalicelab-trading", now) is want
    assert merge.market_open("ChaliceLab-Trading", now) is want     # tên repo trên GitHub không phân biệt hoa thường
    assert merge.market_open("chalicelab-quant", now) is False


NIGHT = datetime.fromisoformat("2026-12-24T20:00:00+07:00").timestamp()
CAND = {"ref": "0" * 16, "chain": "c", "run_id": "r", "workspace": "w", "branch": "agent/r", "since": T0,
        "repo": "quant", "owner": "o", "name": "n", "head": H, "result_head": H,
        "rules": {"never": ["src/orders/*"], "ci": True}, "needs_ack": False, "agent_files": []}
PR = {"number": 7, "url": "u", "title": "t", "state": "open", "merged": False, "merge_sha": None, "draft": False,
      "base": "main", "head_ref": "agent/r", "head_sha": H, "head_repo": "o/n", "auto_merge": False,
      "mergeable": True, "mergeable_state": "clean", "changed_files": 1, "additions": 1, "deletions": 0}
FACTS = {"prs_open": 1, "pr": PR, "files": [{"filename": "docs/a.md", "previous_filename": None}],
         "ci": {"state": "success", "failed": []}, "statuses": {"state": "pending", "total": 0}, "codex": "clean"}


def blocked(path: str = "", value: object = None, now: float = NIGHT) -> dict:
    """Bộ dữ kiện đạt hết, đổi đúng một thứ: `path` là `cand.<khoá>`, `facts.<khoá>` hay `facts.pr.<khoá>`."""
    data = {"cand": copy.deepcopy(CAND), "facts": copy.deepcopy(FACTS)}
    if path:
        *parents, key = path.split(".")
        at = data
        for p in parents:
            at = at[p]
        at[key] = value
    return merge.blockers(data["cand"], data["facts"], now=now)


def test_blockers_all_green_is_empty():
    assert blocked() == {}


@pytest.mark.parametrize("path, value, code", [
    ("cand.needs_ack", True, "needs_ack"),
    ("facts.error", "gh hỏng", "unreadable"),
    ("facts.prs_open", 0, "no_pr"),
    ("facts.prs_open", 2, "pr_shape"),
    ("facts.pr.draft", True, "pr_shape"),
    ("facts.pr.base", "dev", "pr_shape"),
    ("facts.pr.head_repo", "fork/n", "pr_shape"),
    ("facts.pr.head_repo", None, "pr_shape"),
    ("facts.pr.auto_merge", True, "pr_shape"),
    ("facts.pr.head_ref", "other", "pr_shape"),
    ("facts.pr.state", "closed", "no_pr"),
    ("facts.pr.merged", True, "no_pr"),
    ("facts.pr.head_sha", OTHER, "head_moved"),
    ("cand.head", OTHER, "head_moved"),
    ("cand.result_head", OTHER, "head_moved"),
    ("facts.files", [{"filename": "src/orders/a.py"}], "forbidden_path"),
    ("facts.files", [{"filename": ".github/x", "previous_filename": None}], "forbidden_path"),
    ("facts.pr.changed_files", 2, "files_incomplete"),
    ("facts.pr.changed_files", 0, "files_incomplete"),
    ("facts.pr.mergeable", False, "conflict"),
    ("facts.pr.mergeable_state", "dirty", "conflict"),
    ("facts.pr.mergeable_state", "unknown", "not_mergeable"),
    ("facts.pr.mergeable", None, "not_mergeable"),
    ("facts.ci", {"state": "failure", "failed": ["test"]}, "ci_failed"),
    ("facts.statuses", {"state": "failure", "total": 1}, "ci_failed"),
    ("facts.statuses", {"state": "error", "total": 1}, "ci_failed"),
    ("facts.ci", {"state": "pending", "failed": []}, "ci_pending"),
    ("facts.statuses", {"state": "pending", "total": 1}, "ci_pending"),
    ("facts.ci", {"state": "none", "failed": []}, "ci_missing"),
    ("facts.codex", "findings", "codex_findings"),
    ("facts.codex", "limit", "codex_limit"),
    ("facts.codex", "running", "codex_waiting"),
    ("facts.codex", "none", "codex_waiting"),
    ("facts.codex", "lạ", "codex_waiting"),
    ("cand.name", "chalicelab-trading", "market_open"),
    # dạng lạ không bao giờ đọc thành đạt
    ("facts.pr", None, "unreadable"),
    ("facts.prs_open", None, "unreadable"),
    ("facts.files", None, "unreadable"),
    ("facts.files", [{"filename": 3}], "unreadable"),
    ("facts.files", [{"filename": "a", "previous_filename": 3}], "unreadable"),
    ("facts.ci", None, "unreadable"),
    ("facts.ci", {"state": "lạ", "failed": []}, "unreadable"),
    ("facts.statuses", {"state": "success", "total": None}, "unreadable"),
    ("facts.statuses", {"state": "lạ", "total": 1}, "unreadable"),
])
def test_each_blocker(path, value, code):
    now = NIGHT
    if code == "market_open":
        data = copy.deepcopy(CAND) | {"name": value}
        now = datetime.fromisoformat("2026-12-24T10:00:00+07:00").timestamp()
        # tên repo đổi thì head_repo phải đổi theo, để chỉ còn một thứ khác
        facts = copy.deepcopy(FACTS)
        facts["pr"]["head_repo"] = f"o/{value}"
        assert set(merge.blockers(data, facts, now=now)) == {code}
        return
    assert set(blocked(path, value, now)) == {code}


def test_error_keeps_the_codes_that_need_no_github():
    cand = CAND | {"needs_ack": True, "name": "chalicelab-trading"}
    now = datetime.fromisoformat("2026-12-24T10:00:00+07:00").timestamp()
    assert set(merge.blockers(cand, {"error": "x"}, now=now)) == {"unreadable", "needs_ack", "market_open"}


def test_ci_rules():
    none = {"state": "none", "failed": []}
    no_ci = copy.deepcopy(CAND)
    no_ci["rules"]["ci"] = False
    assert merge.blockers(no_ci, FACTS | {"ci": none}, now=NIGHT) == {}
    bad = {"state": "failure", "failed": ["lint"]}
    assert merge.blockers(no_ci, FACTS | {"ci": bad}, now=NIGHT) == {"ci_failed": "lint"}
    assert blocked("facts.statuses", {"state": "pending", "total": 0}) == {}
    assert set(blocked("facts.ci", {"state": "unknown", "failed": []})) == {"unreadable"}


def test_details_are_cleaned_and_cut():
    for path, value in (("facts.error", "x\n‮" + "y" * 5000),
                        ("facts.files", [{"filename": ".github/\n‮" + "y" * 5000}]),
                        ("facts.ci", {"state": "failure", "failed": ["a\nb‮" + "y" * 5000]})):
        (detail,) = blocked(path, value).values()
        assert detail and len(detail) <= 300 and "\n" not in detail and "‮" not in detail


def test_codes():
    assert merge.FIXABLE == ("codex_findings", "ci_failed")
    assert merge.TELL_AFTER == {
        "needs_ack": 0, "unreadable": 1800, "no_pr": 600, "pr_shape": 0, "head_moved": 0, "forbidden_path": 0,
        "files_incomplete": 0, "conflict": 0, "not_mergeable": 600, "ci_failed": 0, "ci_pending": 3600,
        "ci_missing": 600, "codex_findings": 0, "codex_limit": 0, "codex_waiting": 1800}


PR_KEYS = ("state", "merged", "draft", "base", "head_ref", "head_sha", "head_repo", "auto_merge", "mergeable",
           "mergeable_state", "changed_files")
# (nơi chứa khoá, khoá): mọi thứ mà thiếu hay lạ thì không được đọc thành đạt
SAFETY = [(("facts", "pr"), k) for k in PR_KEYS] + [(("cand",), "needs_ack"), (("cand", "rules"), "ci")]


@pytest.mark.parametrize("value", ["bỏ khoá", None, "false", 0], ids=["missing", "none", "text", "zero"])
@pytest.mark.parametrize("parents, key", SAFETY, ids=[k for _, k in SAFETY])
def test_missing_or_odd_value_never_reads_as_ok(parents, key, value):
    data = {"cand": copy.deepcopy(CAND), "facts": copy.deepcopy(FACTS)}
    if key == "ci":                     # luật này chỉ có việc khi không có phép kiểm nào
        data["facts"]["ci"] = {"state": "none", "failed": []}
    at = data
    for p in parents:
        at = at[p]
    if value == "bỏ khoá":
        del at[key]
    else:
        at[key] = value
    assert merge.blockers(data["cand"], data["facts"], now=NIGHT)


def test_bool_is_not_a_file_count():
    assert set(blocked("facts.pr.changed_files", True)) == {"files_incomplete"}


@pytest.mark.parametrize("ci, mergeable, want", [
    ({"state": "failure", "failed": ["t"]}, True, {"ci_failed"}),
    ({"state": "pending", "failed": []}, True, {"ci_pending"}),
    ({"state": "success", "failed": []}, True, {"not_mergeable"}),
    ({"state": "none", "failed": []}, True, {"ci_missing", "not_mergeable"}),
    ({"state": "failure", "failed": ["t"]}, None, {"ci_failed", "not_mergeable"}),
])
def test_unstable_is_explained_by_ci(ci, mergeable, want):
    facts = copy.deepcopy(FACTS) | {"ci": ci}
    facts["pr"] |= {"mergeable_state": "unstable", "mergeable": mergeable}
    assert set(merge.blockers(CAND, facts, now=NIGHT)) == want


@pytest.mark.parametrize("pattern", ["src/orders/", "./src/*", " src/*", "src/* ", "src/*\n"])
def test_repo_rules_rejects_patterns_that_never_match(pattern):
    with pytest.raises(ValueError):
        merge.repo_rules({"never": [pattern], "ci": True})


# ---------------------------------------------------------------- đọc PR và hai lần ghi GitHub

MERGE_SHA = "c" * 40
BASE = "repos/o/n"
SIX = [f"{BASE}/pulls/7", f"{BASE}/pulls/7/files?per_page=100", f"{BASE}/pulls/7/reviews?per_page=100",
       f"{BASE}/issues/7/comments?per_page=100", f"{BASE}/commits/{H}/check-runs?per_page=100",
       f"{BASE}/commits/{H}/status?per_page=100"]
LIST = f"{BASE}/pulls?head=o:agent/r&state=all&per_page=100"


def listed(n: int = 7, sha: str = H, state: str = "open", merged_at: str | None = None) -> dict:
    """Một phần tử của danh sách PR của nhánh."""
    return {"number": n, "state": state, "merged_at": merged_at, "auto_merge": None,
            "html_url": f"https://github.com/o/n/pull/{n}", "head": {"ref": "agent/r", "sha": sha}}


def api_pr(**kw) -> dict:
    """`GET pulls/7` đúng hình dạng thật: PR chưa gộp vẫn có `merge_commit_sha` (commit gộp thử)."""
    return {"number": 7, "html_url": "https://github.com/o/n/pull/7", "title": "Sửa tài liệu", "state": "open",
            "merged": False, "merge_commit_sha": "d" * 40, "draft": False, "base": {"ref": "main"},
            "head": {"ref": "agent/r", "sha": H, "repo": {"full_name": "o/n"}}, "auto_merge": None,
            "mergeable": True, "mergeable_state": "clean", "changed_files": 1, "additions": 1, "deletions": 0} | kw


def merged_pr(sha: str = H) -> dict:
    return api_pr(state="closed", merged=True, merge_commit_sha=MERGE_SHA, mergeable=None, mergeable_state="unknown",
                  head={"ref": "agent/r", "sha": sha, "repo": {"full_name": "o/n"}})


def github(tmp_path, **kw):
    return fake_gh(tmp_path, **{
        "pulls": [listed()], "pr": api_pr(), "files": [{"filename": "docs/a.md", "status": "modified"}],
        "checks": {H: [{"name": "test", "status": "completed", "conclusion": "success"}]},
        "pr_comments": [receipt(H, 100)]} | kw)


def paths(gh) -> list[str]:
    return [c["argv"][-1] for c in gh.calls()]


def test_read_facts(tmp_path):
    gh = github(tmp_path)
    facts = merge.read(CAND, gh=gh.path)
    assert facts == {
        "prs_open": 1,
        "pr": {"number": 7, "url": "https://github.com/o/n/pull/7", "title": "Sửa tài liệu", "state": "open",
               "merged": False, "merge_sha": None, "draft": False, "base": "main", "head_ref": "agent/r",
               "head_sha": H, "head_repo": "o/n", "auto_merge": False, "mergeable": True, "mergeable_state": "clean",
               "changed_files": 1, "additions": 1, "deletions": 0},
        "files": [{"filename": "docs/a.md", "previous_filename": None}],
        "ci": {"state": "success", "failed": []}, "statuses": {"state": "pending", "total": 0}, "codex": "clean"}
    assert merge.blockers(CAND, facts, now=NIGHT) == {}
    calls = paths(gh)
    assert calls[0] == LIST and sorted(calls[1:]) == sorted(SIX)
    assert all(c["argv"][:5] == ["api", "-X", "GET", "--hostname", "github.com"] and len(c["argv"]) == 6
               for c in gh.calls())


def test_read_uses_finalize_gh_at_call_time(tmp_path, monkeypatch):
    monkeypatch.setattr(finalize, "GH", github(tmp_path).path)
    assert merge.read(CAND)["codex"] == "clean"


def test_writers_use_finalize_gh_at_call_time(tmp_path, monkeypatch):
    gh = github(tmp_path, write={"code": 0, "out": "{}", "pr": merged_pr()})
    monkeypatch.setattr(finalize, "GH", gh.path)
    assert merge.ping_codex(CAND, 7) is True
    assert merge.merge_pr(CAND, 7) == ("merged", MERGE_SHA)


def test_read_ignores_codex_marks_older_than_the_run(tmp_path):
    assert merge.read(CAND, gh=github(tmp_path, pr_comments=[receipt(H, -100)]).path)["codex"] == "none"


def test_read_runs_the_six_calls_at_once(tmp_path):
    gh = github(tmp_path, sleep=1.0)
    start = time.monotonic()
    assert "error" not in merge.read(CAND, gh=gh.path)
    assert time.monotonic() - start < 5          # nối tiếp thì hơn 7 giây


def test_read_has_one_budget_for_all_calls(tmp_path, monkeypatch):
    """Mỗi lời gọi 4 giây, dưới hạn riêng; cả lượt chỉ 6 giây, nên sáu lời gọi sau danh sách PR không kịp."""
    monkeypatch.setattr(merge, "READ_BUDGET", 6)
    start = time.monotonic()
    facts = merge.read(CAND, gh=github(tmp_path, sleep=4.0).path)
    assert set(facts) == {"error"} and time.monotonic() - start < 8


def test_read_names_the_new_and_old_file_name_and_the_fork(tmp_path):
    gh = github(tmp_path, files=[{"filename": "docs/x.py", "status": "renamed", "previous_filename": "src/orders/x.py"}],
                pr=api_pr(head={"ref": "agent/r", "sha": H, "repo": None}, auto_merge={"merge_method": "merge"},
                          title="a\nb\x1b" + "x" * 1000))
    facts = merge.read(CAND, gh=gh.path)
    assert facts["files"] == [{"filename": "docs/x.py", "previous_filename": "src/orders/x.py"}]
    assert facts["pr"]["head_repo"] is None and facts["pr"]["auto_merge"] is True
    title = facts["pr"]["title"]
    assert "\n" not in title and "\x1b" not in title and len(title) <= 300


@pytest.mark.parametrize("fail", ["pulls", "pr", "files", "pr_reviews", "pr_comments", "status"])
def test_read_fails_closed_on_a_failed_call(tmp_path, fail):
    facts = merge.read(CAND, gh=github(tmp_path, fail=[fail]).path)
    assert set(facts) == {"error"}
    assert "SECRETSTDERR" not in facts["error"] and "Not Found" not in facts["error"]
    assert set(merge.blockers(CAND, facts, now=NIGHT)) == {"unreadable"}


def test_read_fails_closed_when_check_runs_fail(tmp_path):
    facts = merge.read(CAND, gh=github(tmp_path, fail=["checks"]).path)
    assert set(merge.blockers(CAND, facts, now=NIGHT)) == {"unreadable"}


def without(d: dict, key: str) -> dict:
    return {k: v for k, v in d.items() if k != key}


@pytest.mark.parametrize("kw", [
    {"raw": {"pr": "{hỏng"}}, {"raw": {"pr": "[]"}},
    *[{"pr": without(api_pr(), key)} for key in api_pr() if key != "merge_commit_sha"],
    {"pr": api_pr(number=8)}, {"pr": api_pr(state="lạ")}, {"pr": api_pr(merged=None)},
    {"pr": api_pr(draft=0)}, {"pr": api_pr(base={})}, {"pr": api_pr(mergeable="true")},
    {"pr": api_pr(mergeable_state=None)}, {"pr": api_pr(changed_files=True)}, {"pr": api_pr(title=None)},
    {"pr": api_pr(html_url="javascript:x")}, {"pr": api_pr(head={"ref": "agent/r", "sha": H})},
    {"pr": api_pr(head={"ref": "agent/r", "sha": "x", "repo": None})},
    {"pr": merged_pr() | {"merge_commit_sha": None}},
    {"raw": {"files": '{"message": "x"}'}}, {"files": [{"filename": 3, "status": "modified"}]}, {"files": [{}]},
    {"files": [{"filename": "a", "status": "modified", "previous_filename": 3}]},
    {"files": [{"filename": "docs/x.py", "status": "renamed"}]},
    {"files": [{"filename": "docs/x.py", "status": "renamed", "previous_filename": None}]},
    {"files": [{"filename": "docs/x.py"}]}, {"files": [{"filename": "docs/x.py", "status": 1}]},
    {"raw": {"pr_reviews": "{}"}}, {"raw": {"pr_comments": "[1]"}},
    {"pr_reviews": [review(OTHER, 1)] * 100}, {"pr_comments": [receipt(H, 100)] * 100},
    {"raw": {"status": "[]"}}, {"status": {"state": "success"}}, {"status": {"state": 1, "total_count": 0}},
    {"status": {"state": "success", "total_count": True}},
    {"pulls": [listed(i, state="closed") for i in range(1, 101)]},
])
def test_read_fails_closed_on_a_strange_answer(tmp_path, kw):
    assert set(merge.read(CAND, gh=github(tmp_path, **kw).path)) == {"error"}


def test_read_leaves_a_full_file_page_to_blockers(tmp_path):
    files = [{"filename": f"docs/{i}.md", "status": "added"} for i in range(100)]
    facts = merge.read(CAND, gh=github(tmp_path, files=files, pr=api_pr(changed_files=101)).path)
    assert set(merge.blockers(CAND, facts, now=NIGHT)) == {"files_incomplete"}


def test_read_never_raises(tmp_path):
    gh = github(tmp_path)
    for cand in ({}, CAND | {"head": None}, CAND | {"head": "../.."}, CAND | {"owner": ".."}):
        assert set(merge.read(cand, gh=gh.path)) == {"error"}
    assert gh.calls() == []
    assert set(merge.read(CAND, gh=str(tmp_path / "no-such-gh"))) == {"error"}


@pytest.mark.parametrize("pulls, code", [([listed(7), listed(8)], "pr_shape"), ([], "no_pr"),
                                         ([listed(state="closed", sha=OTHER)], "no_pr")])
def test_read_without_one_open_pr_reads_only_the_list(tmp_path, pulls, code):
    gh = github(tmp_path, pulls=pulls)
    facts = merge.read(CAND, gh=gh.path)
    assert facts["pr"] is None and set(merge.blockers(CAND, facts, now=NIGHT)) == {code}
    assert paths(gh) == [LIST]


def test_read_a_closed_pr_reads_only_that_pr(tmp_path):
    """PR đã gộp thắng PR bị đóng cùng đầu nhánh."""
    at = "2026-12-01T00:00:00Z"
    gh = github(tmp_path, pulls=[listed(9, state="closed"), listed(7, state="closed", merged_at=at)], pr=merged_pr())
    facts = merge.read(CAND, gh=gh.path)
    assert facts["prs_open"] == 0 and facts["pr"]["merged"] is True and facts["pr"]["merge_sha"] == MERGE_SHA
    assert paths(gh) == [LIST, f"{BASE}/pulls/7"]


def test_read_returns_a_pr_closed_between_the_two_reads(tmp_path):
    facts = merge.read(CAND, gh=github(tmp_path, pr=api_pr(state="closed")).path)
    assert facts["prs_open"] == 1 and facts["pr"]["state"] == "closed"


def test_ping_is_literal(tmp_path):
    gh = github(tmp_path, write={"code": 0, "out": "{}"})
    assert merge.ping_codex(CAND, 7, gh=gh.path) is True
    assert [[gh.path, *c["argv"]] for c in gh.calls()] == [
        [gh.path, "api", "-X", "POST", "--hostname", "github.com", "repos/o/n/issues/7/comments", "-f",
         "body=@codex review"]]


def test_ping_failure_is_false(tmp_path, monkeypatch):
    assert merge.ping_codex(CAND, 7, gh=github(tmp_path).path) is False
    assert merge.ping_codex(CAND, 7, gh=str(tmp_path / "no-such-gh")) is False


BAD_TARGETS = [(CAND | {"owner": ".."}, 7), (CAND | {"name": "n/pulls"}, 7), (CAND, 0), (CAND, -1), (CAND, True),
               (CAND, "7"), ({}, 7)]


@pytest.mark.parametrize("cand, number", BAD_TARGETS)
def test_no_write_on_a_bad_target(tmp_path, cand, number):
    gh = github(tmp_path, write={"code": 0})
    assert merge.ping_codex(cand, number, gh=gh.path) is False
    assert merge.merge_pr(cand, number, gh=gh.path)[0] == "refused"
    assert gh.calls() == []


def test_merge_argv(tmp_path):
    gh = github(tmp_path, write={"code": 0, "out": "{}", "pr": merged_pr()})
    assert merge.merge_pr(CAND, 7, gh=gh.path) == ("merged", MERGE_SHA)
    put, reread = [c["argv"] for c in gh.calls()]
    assert put == ["api", "-X", "PUT", "--hostname", "github.com", "repos/o/n/pulls/7/merge", "-f", f"sha={H}",
                   "-f", "merge_method=merge"]
    assert reread == ["api", "-X", "GET", "--hostname", "github.com", "repos/o/n/pulls/7"]


@pytest.mark.parametrize("head", ["", H[:39], H + "0", "main", H.upper(), None])
def test_merge_needs_a_full_commit(tmp_path, head):
    gh = github(tmp_path, write={"code": 0})
    assert merge.merge_pr(CAND | {"head": head}, 7, gh=gh.path)[0] == "refused"
    assert gh.calls() == []


def answer(status: str, message: str = "Head branch was modified. Review and try the merge again.") -> dict:
    return {"code": 1, "out": json.dumps({"message": message, "status": status})}


@pytest.mark.parametrize("status", ["409", "405"])
def test_merge_refused(tmp_path, status):
    what, why = merge.merge_pr(CAND, 7, gh=github(tmp_path, write=answer(status)).path)
    assert what == "refused" and status in why and "Head branch was modified" in why
    assert "SECRETSTDERR" not in why


def test_merge_refusal_text_is_cleaned_and_cut(tmp_path):
    gh = github(tmp_path, write=answer("405", "a\nb\x1b" + "x" * 5000))
    why = merge.merge_pr(CAND, 7, gh=gh.path)[1]
    assert "\n" not in why and "\x1b" not in why and len(why) < 250


@pytest.mark.parametrize("write", [
    {"code": 0, "out": "{}"}, {"code": 1}, {"code": 1, "out": "<html>"}, {"code": 1, "out": "[]"},
    answer("502"), {"code": 1, "out": json.dumps({"status": 409})}])
def test_merge_without_a_clear_refusal_is_unknown(tmp_path, write):
    """PR đọc lại còn mở mà GitHub không nói từ chối: lệnh gộp có thể còn đang chạy bên đó."""
    assert merge.merge_pr(CAND, 7, gh=github(tmp_path, write=write).path) == ("unknown", "")


def test_merge_answer_lost_but_merged(tmp_path, monkeypatch):
    monkeypatch.setattr(merge, "MERGE_TIMEOUT", 3)
    gh = github(tmp_path, write={"code": 0, "sleep": 30, "pr": merged_pr()})
    start = time.monotonic()
    assert merge.merge_pr(CAND, 7, gh=gh.path) == ("merged", MERGE_SHA)
    assert time.monotonic() - start < 15
    assert [c["argv"][2] for c in gh.calls()] == ["PUT", "GET"]     # không gửi lệnh gộp lần hai


def test_unmerged_pull_request_has_a_test_merge_commit(tmp_path):
    gh = github(tmp_path, write=answer("405"), pr=api_pr(merge_commit_sha=MERGE_SHA))
    what, why = merge.merge_pr(CAND, 7, gh=gh.path)
    assert what == "refused" and MERGE_SHA not in why
    assert merge.read(CAND, gh=gh.path)["pr"]["merge_sha"] is None


def test_a_refusal_loses_to_a_pr_that_reads_back_merged(tmp_path):
    gh = github(tmp_path, write=answer("405") | {"pr": merged_pr()})
    assert merge.merge_pr(CAND, 7, gh=gh.path) == ("merged", MERGE_SHA)


def test_merged_at_another_head_is_not_our_merge(tmp_path):
    gh = github(tmp_path, write={"code": 0, "pr": merged_pr(OTHER)})
    what, why = merge.merge_pr(CAND, 7, gh=gh.path)
    assert what == "refused" and MERGE_SHA not in why


@pytest.mark.parametrize("write", [{"code": 0, "sleep": 30}, {"code": 0}, answer("409")])
def test_merge_unknown(tmp_path, monkeypatch, write):
    monkeypatch.setattr(merge, "MERGE_TIMEOUT", 3)
    assert merge.merge_pr(CAND, 7, gh=github(tmp_path, write=write, fail=["pr"]).path) == ("unknown", "")


def gh_api_argvs(tree: ast.AST) -> list[list]:
    """Mọi danh sách hay bộ viết thẳng trong mã có phần tử "api": một lời gọi `gh api`."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.List | ast.Tuple):
            parts = [e.value if isinstance(e, ast.Constant) else None for e in node.elts]
            if "api" in parts:
                found.append(parts)
    return found


def test_only_merge_module_writes():
    src = Path(__file__).parents[1] / "src"
    methods = {}
    for path in src.rglob("*.py"):
        for parts in gh_api_argvs(ast.parse(path.read_text())):
            assert "-X" in parts, f"{path.name}: `gh api` không nói phương thức thì có thể thành POST"
            method = parts[parts.index("-X") + 1]
            methods.setdefault(path.name, []).append(method)
            if method == "GET":
                assert not {"-f", "-F", "--field", "--raw-field", "--input", "--method"} & set(parts), path.name
    assert sorted(methods.pop("merge.py")) == ["POST", "PUT"]
    assert methods and all(m == "GET" for found in methods.values() for m in found)
