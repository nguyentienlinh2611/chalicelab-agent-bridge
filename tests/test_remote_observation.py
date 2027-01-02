"""AB-PAR-2G: nguồn quan sát remote chỉ đọc. Reader là hàm giả trả byte dựng sẵn; `offline` làm hỏng test nào mở socket, và `no_push`
(dùng chung với test_delivery_ledger) làm hỏng test nào sinh ra lệnh push, fetch, ls-remote hay clone. Mọi tệp ở tmp_path."""
import ast
import json
import socket
from dataclasses import FrozenInstanceError, fields, replace
from pathlib import Path

import pytest
from test_admission import NOW
from test_delivery_ledger import (APP, BRANCH, RUN, SECRET, crashed, d, lost, make, no_push,  # noqa: F401 — fixture dùng chung
                                  refused)

from agent_bridge import delivery_ledger as dl
from agent_bridge import policy
from agent_bridge import remote_observation as ro

TOP = Path(__file__).parents[1]
SHA = "c" * 40
BEFORE, REF, AFTER = "repository_before", "ref", "repository_after"
T = ro.Target(repository_id=7, canonical="acme/app", run_id=RUN, send="a" * 32, fence=3, ledger_seq=5, ledger_read_at=NOW)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def no(*a, **kw):
        raise AssertionError("a socket in an offline test")
    monkeypatch.setattr(socket, "socket", no)
    monkeypatch.setattr(socket, "create_connection", no)


def repo(**over) -> bytes:
    return json.dumps({"id": 7, "full_name": "Acme/App", "private": True} | over).encode()


def ref(sha=SHA, **over) -> bytes:
    return json.dumps({"ref": BRANCH, "node_id": "x", "object": {"type": "commit", "sha": sha}} | over).encode()


class GitHub:
    """Reader giả: trả lời đúng cho từng bước, trừ bước có trong `odd` (trường của Answer bị đổi, lỗi để ném, hay hàm chạy trước)."""

    def __init__(self, sha=SHA, **odd):
        self.sha, self.odd, self.asked = sha, odd, []

    def __call__(self, get):
        odd = self.odd.get((BEFORE, REF, AFTER)[len(self.asked)], {})
        self.asked.append(get)
        if isinstance(odd, BaseException):
            raise odd
        if callable(odd):
            odd = odd() or {}
        return replace(ro.Answer(get, 200, ref(self.sha) if get.kind == "ref" else repo(), True), **odd)


def clock(*times):
    left = list(times or (NOW,))
    return lambda: left.pop(0) if len(left) > 1 else left[0]


def observe(hub=None, target=T, now=None):
    return ro.observe(target, read=hub or GitHub(), clock=now or clock())


# --- đúng repo, đúng nhánh ------------------------------------------------------------------------------------------

def test_a_proven_branch_is_present_in_the_shape_the_ledger_takes():
    hub = GitHub()
    got = observe(hub)
    assert got.observation == {
        "host": "github.com", "repository_id": 7, "canonical": "acme/app", "ref": BRANCH, "state": "present", "commit": SHA,
        "source": "github-api", "digest": got.observation["digest"], "observed_at": NOW, "send": "a" * 32, "fence": 3,
        "ledger_seq": 5}
    assert dl._well_formed(got.observation)
    assert [(g.kind, g.host, g.canonical, g.ref) for g in hub.asked] == [
        ("repository", "github.com", "acme/app", None), ("ref", "github.com", "acme/app", BRANCH),
        ("repository", "github.com", "acme/app", None)]


def of(d, **over):
    """Đích mà cổng đọc từ hai sổ NGAY BÂY GIỜ, trước khi đọc remote."""
    seen = d.seen()
    return ro.Target(**{k: seen[k] for k in ("repository_id", "canonical", "send", "fence", "ledger_seq")} | {
        "run_id": RUN, "ledger_read_at": NOW} | over)


def test_the_exact_commit_settles_a_lost_delivery(lost):  # noqa: F811
    got = observe(GitHub(lost.want[APP]["commit"]), of(lost)).observation
    r = lost.reconcile(got)
    assert dl.state_of(r) == "delivered" and r["events"][-1]["evidence"] == got and len(lost.calls) == 1


def test_another_commit_is_reported_as_it_is_and_left_to_the_operator(lost):  # noqa: F811
    got = observe(GitHub("b" * 40), of(lost)).observation
    assert (got["state"], got["commit"]) == ("present", "b" * 40)
    assert dl.state_of(lost.reconcile(got)) == "needs_operator"


# --- đích: kiểm xong hết rồi mới đọc --------------------------------------------------------------------------------

@pytest.mark.parametrize("over", [
    *({k: v} for k in ("repository_id", "fence", "ledger_seq") for v in (True, 0, -1, 1.0, "7", None, 2**63)),
    *({"canonical": v} for v in ("Acme/app", "acme/app.git", "acme/..", "acme", "a/b/c", "acme/app\n", "acme/app?x=1", SECRET,
                                 "https://github.com/acme/app", "acme/ghp_" + "a" * 36, None)),
    *({"run_id": v} for v in ("", "../main", "a/b", "a b", "-x", "a..b", "x.lock", "x.", "x\n", "x" * 81, "x?y", "x%2f",
                              "ghp_" + "a" * 36, None, 7)),
    *({"send": v} for v in ("", "a" * 31, "A" * 32, "a" * 33, "a" * 32 + "\n", None, 1)),
    *({"ledger_read_at": v} for v in (True, -1, 1.5, None, 2**63))], ids=str)
def test_an_invalid_target_is_refused_before_any_read(over):
    hub = GitHub()
    stops("invalid_target", hub, replace(T, **over))
    assert hub.asked == []


@pytest.mark.parametrize("length", [40, 100, 300_000])
@pytest.mark.parametrize("odd", [{}, {BEFORE: {"status": 404}}], ids=["answers", "404"])
def test_an_owner_too_long_for_github_is_refused_before_any_read(length, odd):
    """Trên đường lỗi, tên của đích đi thẳng vào lời hỏi và bằng chứng mà chưa câu trả lời nào xác nhận nó."""
    hub = GitHub(**odd)
    stops("invalid_target", hub, replace(T, canonical="a" * length + "/app"))
    assert hub.asked == []


@pytest.mark.parametrize("step", [BEFORE, REF, AFTER])
def test_the_longest_target_still_gives_small_evidence_when_nothing_is_found(step):
    name = "a" * 39 + "/" + "b" * 100
    big = ro.Target(repository_id=2**63 - 1, canonical=name, run_id="r" * 80, send="a" * 32, fence=2**63 - 1,
                    ledger_seq=2**63 - 1, ledger_read_at=NOW)
    good = {BEFORE: {"body": repo(id=2**63 - 1, full_name=name)}, REF: {"body": ref(ref=big.ref)}}
    got = unknown(GitHub(**good | {step: {"status": 404}}), "not_found", step, target=big)
    assert got.observation["canonical"] == name and len(json.dumps([got.observation, got.detail])) < 2048


def test_only_a_typed_target_is_taken():
    for bad in ({"repository_id": 7}, None, "acme/app", "https://github.com/acme/app"):
        stops("invalid_target", GitHub(), bad)


def test_a_request_names_nothing_but_the_fixed_host_the_pinned_name_and_the_run_branch():
    hub = GitHub()
    observe(hub)
    assert all(g.max_bytes == ro.MAX_BYTES and g.timeout == ro.TIMEOUT for g in hub.asked)
    assert {f.name for f in fields(ro.Get)} == {"kind", "host", "canonical", "ref", "max_bytes", "timeout"}
    assert {f.name for f in fields(ro.Answer)} == {"request", "status", "body", "complete"}
    with pytest.raises(FrozenInstanceError):
        hub.asked[0].host = "evil.example"


# --- chứng minh được là khác: từ chối, không có quan sát nào --------------------------------------------------------

def stops(code, hub=None, target=T, now=None):
    """Từ chối có kiểu: đúng mã, chữ cố định, và không giữ lại lỗi gốc của reader hay đồng hồ."""
    with pytest.raises(ro.RemoteObservationError) as e:
        observe(hub, target, now)
    assert e.value.code == code and "SECRET" not in str(e.value) and "://" not in str(e.value)
    assert e.value.__cause__ is None and e.value.__context__ is None


@pytest.mark.parametrize("step", [BEFORE, AFTER])
@pytest.mark.parametrize("over, code", [
    ({"id": 8}, "other_repository"), ({"id": 8, "full_name": "acme/new"}, "other_repository"),
    ({"full_name": "acme/new"}, "renamed"), ({"full_name": "evil/app"}, "renamed")], ids=str)
def test_another_repository_or_name_on_either_side_of_the_branch_read_is_refused(step, over, code):
    hub = GitHub(**{step: {"body": repo(**over)}})
    stops(code, hub)
    assert len(hub.asked) == (1 if step == BEFORE else 3)


@pytest.mark.parametrize("name", ["refs/heads/main", BRANCH + "0", BRANCH.upper(), "agent/wf-1", ""])
def test_another_branch_is_refused(name):
    stops("wrong_ref", GitHub(ref={"body": ref(ref=name)}))


# --- không đọc được: `unknown`, không bao giờ là vắng hay có --------------------------------------------------------

def unknown(hub, reason, step, **how):
    got = observe(hub, **how)
    assert (got.observation["state"], got.observation["commit"]) == ("unknown", None) and dl._well_formed(got.observation)
    assert (got.detail["reason"], got.detail["step"], got.detail["commit"]) == (reason, step, None)
    assert "SECRET" not in repr(got)
    return got


FAILURES = [
    ({"status": 404}, "not_found"), ({"status": 401}, "auth_failed"), ({"status": 403}, "forbidden_or_limited"),
    ({"status": 429}, "rate_limited"), *(({"status": s}, "redirected") for s in (301, 302, 304, 307, 308)),
    *(({"status": s}, "bad_status") for s in (201, 202, 204, 206, 409, 422, 500, 502, 503, 0, -200, 999)),
    (TimeoutError(SECRET), "timeout"), (OSError(SECRET), "reader_failed"), (RuntimeError(SECRET), "reader_failed"),
    ({"complete": False}, "incomplete"), ({"body": b" " * (ro.MAX_BYTES + 1)}, "too_large"),
    *(({"body": b}, "malformed") for b in (b"", b"[]", b"null", b"7", b'{"id": 7', b"<html>SECRET", b"\xff\xfe{}", b"[" * 100_000,
                                           b'{"id": NaN}', b'{"id": ' + b"9" * 5000 + b"}", b"{}")),
    *((o, "bad_answer") for o in ({"status": True}, {"status": "200"}, {"status": None}, {"complete": 1}, {"complete": None},
                                  {"body": "{}"}, {"body": None}, {"body": bytearray(b"{}")},
                                  {"request": ro.Get("ref", "acme/other", BRANCH)}, {"request": None}))]


@pytest.mark.parametrize("step", [BEFORE, REF, AFTER])
@pytest.mark.parametrize("odd, reason", FAILURES, ids=lambda v: repr(v)[:50])
def test_a_read_that_failed_or_is_not_whole_is_unknown(step, odd, reason):
    hub = GitHub(**{step: odd})
    unknown(hub, reason, step)
    assert len(hub.asked) == 1 + (BEFORE, REF, AFTER).index(step)       # dừng ở lời đọc hỏng, không thử lại


@pytest.mark.parametrize("step", [BEFORE, AFTER])
@pytest.mark.parametrize("over", [
    *({"id": v} for v in (True, 0, -7, 7.0, "7", None, 2**63)),
    *({"full_name": v} for v in (None, 7, "", "app", "acme/app/x", "acme/app.git", "acme/app\n", "acme/\u212aapp", SECRET))], ids=str)
def test_a_repository_answer_without_a_usable_id_and_name_is_unknown(step, over):
    unknown(GitHub(**{step: {"body": repo(**over)}}), "malformed", step)


@pytest.mark.parametrize("body", [
    *(ref(v) for v in ("c" * 39, "c" * 41, "C" * 40, "c" * 64, "c" * 40 + "\n", "0" * 40, "", None, 7, SECRET)),
    ref(object=None), ref(object=[]), ref(object={"sha": SHA}), ref(object={"type": "tag", "sha": SHA}),
    ref(object={"type": "commit"}), ref(ref=None), ref(ref=7), json.dumps([json.loads(ref())]).encode(),
    ref()[:-1] + b', "object": {"type": "commit", "sha": "' + b"b" * 40 + b'"}}', ref()[:-1] + b', "ref": "refs/heads/main"}'],
    ids=lambda b: b.decode()[-60:])
def test_a_branch_answer_without_exactly_one_commit_is_unknown(body):
    unknown(GitHub(ref={"body": body}), "malformed", REF)


@pytest.mark.parametrize("value", [None, {"status": 200}, b"{}", (200, b"{}")], ids=str)
def test_only_a_typed_answer_is_read(value):
    unknown(lambda get: value, "bad_answer", BEFORE)


def test_a_missing_branch_is_not_reported_as_absent():
    """GitHub trả 404 cả cho nhánh không có lẫn repo mà người đọc không được thấy: hai lời đọc repo đúng cũng không đổi điều đó."""
    unknown(GitHub(ref={"status": 404, "body": b'{"message": "Not Found"}'}), "not_found", REF)


# --- giờ ------------------------------------------------------------------------------------------------------------

def test_the_observation_carries_the_time_the_reading_began():
    got = observe(now=clock(NOW + 1, NOW + 2, NOW + 3, NOW + 9))
    assert got.observation["observed_at"] == NOW + 1
    assert (got.detail["ledger_read_at"], got.detail["started_at"], got.detail["ended_at"]) == (NOW, NOW + 1, NOW + 9)


@pytest.mark.parametrize("times, code, reads", [
    ((NOW - 1,), "ledger_read_in_future", 0), ((NOW + 26,), "stale", 0), ((NOW, NOW + 26), "stale", 1),
    ((NOW, NOW, NOW, NOW + 26), "stale", 3), ((NOW + 5, NOW + 4), "clock_regressed", 1),
    ((NOW + 5, NOW + 5, NOW + 4), "clock_regressed", 2), ((NOW + 5, NOW + 5, NOW + 5, NOW + 4), "clock_regressed", 3),
    ((NOW + 5, NOW - 1), "clock_regressed", 1),
    *(((v,), "clock_invalid", 0) for v in (True, None, -1, float(NOW), "1", 2**63)), ((NOW, None), "clock_invalid", 1)], ids=str)
def test_a_clock_that_cannot_order_the_reads_is_refused(times, code, reads):
    hub = GitHub()
    stops(code, hub, now=clock(*times))
    assert len(hub.asked) == reads


def test_the_time_limit_is_inclusive_and_leaves_the_ledger_time_to_act():
    assert observe(now=clock(NOW, NOW, NOW, NOW + ro.MAX_AGE)).observation["state"] == "present"
    assert 3 * ro.TIMEOUT <= ro.MAX_AGE < dl.MAX_AGE


def test_the_clock_is_checked_after_a_failed_read_too():
    for times, code in (((NOW + 5, NOW + 4), "clock_regressed"), ((NOW, NOW + 26), "stale")):
        stops(code, GitHub(**{BEFORE: TimeoutError()}), now=clock(*times))


def test_a_clock_that_breaks_says_nothing_of_why():
    def broken():
        raise RuntimeError(SECRET)
    stops("clock_invalid", now=broken)


# --- băm bằng chứng -------------------------------------------------------------------------------------------------

def test_the_digest_is_over_bounded_parsed_fields_only():
    got = observe()
    assert got.observation["digest"] == policy.digest(got.detail)
    assert got.detail == {
        "version": 1, "type": "github-ref", "host": "github.com", "repository_id": 7, "canonical": "acme/app", "ref": BRANCH,
        "send": "a" * 32, "fence": 3, "ledger_seq": 5, "ledger_read_at": NOW, "started_at": NOW, "ended_at": NOW,
        "state": "present", "commit": SHA, "reason": None, "step": None}
    noisy = GitHub(**{BEFORE: {"body": repo(description=SECRET)}, REF: {"body": ref(url=SECRET, x="y" * 1000)}})
    assert observe(noisy) == got


def test_the_digest_changes_with_everything_it_covers():
    seen = [observe(), observe(GitHub("b" * 40)), observe(now=clock(NOW + 1)), observe(now=clock(NOW, NOW + 1)),
            observe(GitHub(ref={"status": 404})), observe(GitHub(ref={"status": 403})), observe(GitHub(**{AFTER: {"status": 404}})),
            *(observe(target=replace(T, **{k: v})) for k, v in (("send", "b" * 32), ("fence", 4), ("ledger_seq", 6)))]
    assert len({o.observation["digest"] for o in seen}) == len(seen)


def test_an_answer_does_not_show_its_body():
    assert "SECRET" not in repr(ro.Answer(ro.Get("repository", "acme/app"), 200, SECRET.encode(), True))


# --- với sổ giao thật -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("odd", [{"status": 404}, {"status": 403}, {"status": 429}, {"status": 301}, {"complete": False},
                                 {"body": b"{"}, TimeoutError()], ids=repr)
@pytest.mark.parametrize("step", [REF, AFTER])
def test_unknown_never_settles_or_releases(lost, step, odd):  # noqa: F811
    got = observe(GitHub(lost.want[APP]["commit"], **{step: odd}), of(lost)).observation
    refused(lost, "observation_unknown", lost.reconcile, got)
    assert lost.states() == ["ambiguous"]


def test_a_late_push_is_found_by_a_later_read(lost):  # noqa: F811
    first = observe(GitHub(ref={"status": 404}), of(lost)).observation
    refused(lost, "observation_unknown", lost.reconcile, first)
    late = observe(GitHub(lost.want[APP]["commit"]), of(lost, ledger_read_at=NOW + 9), clock(NOW + 10)).observation
    assert dl.state_of(lost.reconcile(late, now=NOW + 11)) == "delivered" and len(lost.calls) == 1


def test_a_read_begun_before_the_exit_proof_is_refused_in_the_same_second(crashed):  # noqa: F811
    """Bằng chứng hết tiến trình được ghi TRONG lúc đọc: quan sát giữ số thứ tự đọc trước đó, nên cùng giây vẫn bị từ chối."""
    d, right = crashed, crashed.want[APP]["commit"]
    during = observe(GitHub(right, ref=lambda: d.confirm() and None), of(d)).observation
    assert during["ledger_seq"] == dl.load(d.root).doc["seq"] - 1 and during["observed_at"] == NOW
    refused(d, "observation_stale", d.reconcile, during)
    assert dl.state_of(d.reconcile(observe(GitHub(right), of(d)).observation)) == "delivered"


@pytest.mark.parametrize("over, code", [
    ({"send": "1" * 32}, "observation_mismatch"), ({"fence": 99}, "observation_stale"), ({"ledger_seq": 1}, "observation_stale"),
    ({"ledger_seq": 99}, "observation_stale")], ids=str)
def test_an_observation_for_another_send_fence_or_sequence_is_refused(lost, over, code):  # noqa: F811
    refused(lost, code, lost.reconcile, observe(GitHub(lost.want[APP]["commit"]), of(lost, **over)).observation)


def test_an_observation_of_the_previous_owner_is_refused(lost):  # noqa: F811
    got = observe(GitHub(lost.want[APP]["commit"]), of(lost)).observation
    refused(lost, "observation_stale", lost.reconcile, got, grant=lost.takeover())


# --- chưa nối -------------------------------------------------------------------------------------------------------

def test_the_module_has_no_way_to_reach_github_and_nothing_uses_it():
    """Mặc định tắt: bước nối vào luồng thật (docs/architecture.md, AB-PAR-2G) bỏ nửa sau của test này."""
    tree = ast.parse(Path(ro.__file__).read_text())
    mods = {a.name if isinstance(n, ast.Import) else f"{n.module}.{a.name}" for n in ast.walk(tree)
            if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert mods == {"__future__.annotations", "re", "collections.abc.Callable", "dataclasses.dataclass", "dataclasses.field",
                    "agent_bridge.identity", "agent_bridge.policy", "agent_bridge.redact.redact"}
    assert {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
            and n.value.id == "identity"} == {"HOST", "_is_id", "_is_name"}
    users = [str(p.relative_to(TOP)) for top in ("src", "deploy") for p in (TOP / top).rglob("*")
             if p.is_file() and "__pycache__" not in p.parts and p.name != "remote_observation.py"
             and b"remote_observation" in p.read_bytes()]
    assert users == []
