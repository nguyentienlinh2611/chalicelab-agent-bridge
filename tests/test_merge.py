"""Luật thuần của nút Gộp (merge.py): không mạng, không trạng thái."""
import copy
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from agent_bridge import merge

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
