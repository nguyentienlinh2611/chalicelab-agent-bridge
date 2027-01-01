"""Xem trước chính sách phê duyệt theo phạm vi (AB-AUTO-1): một kế hoạch đang chờ có nằm trong phạm vi mà một grant nêu
không. Hàm thuần: không đọc tệp, không gọi CAO, git hay Telegram, không có đồng hồ. Cùng đầu vào thì cùng kết quả.

Kết quả KHÔNG phải một lượt duyệt và không được dùng như một lượt duyệt: `authorizes_run` luôn False,
`requires_existing_approval` luôn True. Không mã nào của `start_workflow`, `approve_ref` hay approver đọc module này.
Grant là dữ liệu người gọi đưa vào; không gì ở đây xác thực ai đã viết nó (`provenance_verified` luôn False).

Mặc định từ chối: chỉ đủ điều kiện khi mọi phép so đều khớp. Giá trị lạ, thiếu, sai kiểu hay không đọc được là từ chối.

Hành động. Input của một kế hoạch chỉ có kiểu ở vài chỗ (`deliver`, `checks`, `continue_of`, `advice`). Chữ của mục tiêu,
tiêu chí, các quyết định và lệnh kiểm có thể đòi bất cứ gì (bí mật, production, deploy), mà không hàm nào ở đây đọc hiểu
được, và không dò từ khoá. Nên:
  - thứ có kiểu thì suy ra (`typed_actions`), và mọi quyền mà mức giao mở ra đều phải nằm trong `actions` của grant;
  - thứ là chữ thì CHƯA XÁC ĐỊNH, trừ khi grant mang `classification`: danh sách đủ mọi hành động của đúng đoạn chữ đó,
    gắn bằng `effects_digest`. Thiếu nó, hay nó thuộc đoạn chữ khác, là từ chối (`action_scope_undetermined`).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass

from agent_bridge import options, runs

VERSION = 1                     # khuôn của grant và bộ luật dưới đây; đổi luật là đổi số này
SOURCES = ("file", "example")   # nơi grant tới từ đó. Không có telegram/terminal: chưa đường nào ghi grant qua hai chỗ đó
FINGERPRINTS = ("profiles", "tools", "workflow", "capabilities")
BUDGET = ("runs", "rounds", "seconds", "test_seconds")
# Quyền mà mỗi mức giao mở cho người làm (lời dẫn của review_loop, docs/architecture.md). `merge` không có ở đây.
LEVEL_ACTIONS = {"branch": ("commit_run_branch",),
                 "pr": ("commit_run_branch", "push_run_branch", "open_pull_request", "comment_github", "edit_issues",
                        "update_project_board")}
ROUTINE = frozenset(LEVEL_ACTIONS["pr"]) | {"run_check", "continue_chain", "ask_reviewer"}
# Không bao giờ đủ điều kiện, kể cả khi grant liệt kê.
PROTECTED = frozenset({"merge", "push_default_branch", "deploy", "release", "production_change", "cloud_change",
                       "use_secret", "live_trading", "change_permissions", "approve_plan"})

_SHA256 = re.compile(r"sha256:[0-9a-f]{64}")
_HEX40 = re.compile(r"[0-9a-f]{40}")
_ROLES = ("executor", "reviewer")
_INPUTS = {"objective": str, "criteria": str, "check_cmd": str, "max_rounds": int, "executor_model": str,
           "executor_effort": str, "reviewer_model": str, "reviewer_effort": str, "step_timeout": int,
           "decisions": str, "continue_of": str, "mode": str, "primary": str, "deliver": str, "checks": str,
           "base": str, "repos": str, "nonce": str}
_CONTINUED = {"branch": str, "state_pin": str}      # có đúng khi là lượt nối tiếp
_NOT_IN_REQUEST = ("base", "repos", "state_pin", "nonce")


@dataclass(frozen=True)
class Scope:
    """Phạm vi hiện hành, đọc từ máy ngay lúc xem trước. Giá trị None ở bất cứ đâu là "không đọc được", và bị từ chối."""
    workspace: str
    max_deliver: str
    options_enabled: bool           # model, mức và hạn bước của kế hoạch còn được cấu hình cho phép
    checks: dict                    # {repo: [lệnh kiểm, hạn]}
    chain: str | None               # chuỗi của `continue_of`; None ở run mới hay khi không tìm thấy
    sources: dict                   # {repo: đường dẫn}
    origins: dict                   # {repo: digest URL của origin}
    states: dict                    # {repo: commit main trên origin (run mới) hay trạng thái worktree (nối tiếp)}
    fingerprints: dict              # {tên trong FINGERPRINTS: digest}


@dataclass(frozen=True)
class Usage:
    """Mức dùng, tính ở mức dài nhất của mỗi run."""
    runs: int
    rounds: int
    seconds: int
    test_seconds: int


class Malformed(ValueError):
    """args[0]: tên trường hỏng."""


def digest(value: object) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def grant_digest(grant: dict) -> str:
    return digest({k: v for k, v in grant.items() if k != "digest"})


def effects_digest(plan: dict) -> str:
    """Mọi chỗ của kế hoạch mà chữ tự do quyết định việc gì xảy ra."""
    return digest({k: plan[k] for k in ("objective", "criteria", "decisions", "checks")})


def loads(data: bytes | str) -> object:
    """JSON của mọi thứ được xét: grant, tệp chờ, dòng sổ, và chữ JSON nằm trong input. Khoá lặp, NaN, vô cực là
    ValueError: không đoán bản nào mới là bản được viết."""
    def once(pairs: list) -> dict:
        out = dict(pairs)
        if len(out) != len(pairs):
            raise ValueError("duplicate key")
        return out

    def never(name: str) -> None:
        raise ValueError(f"{name} is not JSON")
    return json.loads(data, object_pairs_hook=once, parse_constant=never)


def _need(ok: object, field: str) -> None:
    if not ok:
        raise Malformed(field)


def _keys(v: object, names, field: str) -> dict:
    _need(isinstance(v, dict) and v.keys() == set(names), field)
    return v


def _text(v: object) -> bool:
    return isinstance(v, str) and 0 < len(v) <= 200 and v.isprintable()


def _hash(v: object) -> bool:
    return isinstance(v, str) and bool(_SHA256.fullmatch(v))


def _sha(v: object) -> bool:
    return isinstance(v, str) and bool(_HEX40.fullmatch(v))


def _names(v: object) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v) and len(set(v)) == len(v)


def _count(v: object) -> bool:
    return type(v) is int and 0 <= v <= 10**9


def check_grant(g: object) -> dict:
    """Grant đúng khuôn, đúng từng khoá, hoặc Malformed(tên trường). Chỉ xét khuôn, không xét còn hiệu lực không."""
    _keys(g, ("version", "revision", "digest", "owner", "issued_at", "expires_at", "revoked_at", "task", "workspace",
              "repos", "deliver", "actions", "classification", "fingerprints", "executors", "reviewers", "budget"),
          "grant")
    _need(type(g["version"]) is int and g["version"] == VERSION, "version")
    _need(type(g["revision"]) is int and g["revision"] >= 1, "revision")
    _need(_hash(g["digest"]), "digest")
    owner = _keys(g["owner"], ("name", "source", "reference"), "owner")
    _need(all(_text(v) for v in owner.values()) and owner["source"] in SOURCES, "owner")
    _need(runs._time(g["issued_at"]) and runs._time(g["expires_at"]) and g["issued_at"] < g["expires_at"], "expires_at")
    _need(g["revoked_at"] is None or runs._time(g["revoked_at"]), "revoked_at")
    task = _keys(g["task"], ("id", "objective_digest", "criteria_digest", "decisions_digest", "chain"), "task")
    _need(_text(task["id"]) and (task["chain"] is None or _text(task["chain"]))
          and all(_hash(task[f"{k}_digest"]) for k in ("objective", "criteria", "decisions")), "task")
    _need(_text(g["workspace"]), "workspace")
    _need(isinstance(g["repos"], dict) and g["repos"], "repos")
    for r in g["repos"].values():
        _keys(r, ("source", "origin", "base"), "repos")
        _need(isinstance(r["source"], str) and r["source"] and _hash(r["origin"]) and _sha(r["base"]), "repos")
    _need(isinstance(g["deliver"], str) and g["deliver"] in options.DELIVER_LEVELS, "deliver")
    _need(_names(g["actions"]), "actions")
    if g["classification"] is not None:
        c = _keys(g["classification"], ("effects_digest", "actions"), "classification")
        _need(_hash(c["effects_digest"]) and _names(c["actions"]), "classification")
    _need(all(_hash(v) for v in _keys(g["fingerprints"], FINGERPRINTS, "fingerprints").values()), "fingerprints")
    for role in _ROLES:
        pairs = g[f"{role}s"]
        _need(isinstance(pairs, list) and all(
            isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) for x in p)
            and options.MODEL.fullmatch(p[0]) and p[1] in options.EFFORTS[role] for p in pairs), f"{role}s")
    _need(all(_count(v) for v in _keys(g["budget"], BUDGET, "budget").values()), "budget")
    return g


def _inner(text: object, field: str) -> object:
    _need(isinstance(text, str), field)
    try:
        return loads(text)
    except (ValueError, RecursionError):
        raise Malformed(field) from None


def _size(i: dict) -> tuple[int, int, dict, bool]:
    """Đối số của `cost`, từ input của một kế hoạch hay một dòng sổ, đã kiểm dạng và khoảng: số âm ở đây sẽ làm giảm tổng
    ngân sách."""
    rounds, step = i.get("max_rounds"), i.get("step_timeout")
    _need(type(rounds) is int and 1 <= rounds <= 5, "max_rounds")
    _need(type(step) is int and 0 < step <= options.RUN_CEILING_SECONDS, "step_timeout")
    _need(i.get("advice", "true") == "true", "advice")
    checks = _inner(i.get("checks"), "checks")
    _need(isinstance(checks, dict) and all(
        isinstance(c, list) and len(c) == 2 and isinstance(c[0], str) and c[0] and type(c[1]) is int
        and 1 <= c[1] <= options.CHECK_TIMEOUT_MAX for c in checks.values()), "checks")
    return rounds, step, checks, "advice" in i


def read_plan(pending: object) -> dict:
    """Input thật của một tệp chờ (`runs._read`), đã phân giải và kiểm dạng, hoặc Malformed(tên trường). Input lạ là
    hỏng: bản sau của gateway thêm một input thì module này phải được sửa trước khi nó nói "đủ điều kiện"."""
    _need(isinstance(pending, dict) and isinstance(pending.get("inputs"), dict)
          and isinstance(pending.get("request"), dict), "plan")
    i, request = pending["inputs"], pending["request"]
    _need("kind" not in request, "kind")                    # kế hoạch đăng ký hay sửa workspace
    _need(i.get("mode") == "host", "mode")                  # `box` không có repo thật, mức giao hay gốc để so
    _need("advice_resume" not in i and "advice_turn" not in request, "advice_resume")   # AB-QA2B: duyệt đúng lời khuyên
    types = {**_INPUTS, **(_CONTINUED if i.get("continue_of") else {}), **({"advice": str} if "advice" in i else {})}
    for k in sorted(i.keys() ^ types.keys()):
        raise Malformed(k if k in types else "unknown_input")
    for k, t in types.items():
        _need(type(i[k]) is t, k)
    _need(i["check_cmd"] == "", "check_cmd")                # ở `host` lệnh kiểm nằm trong `checks`
    checks = _size(i)[2]
    _need(i["objective"].strip(), "objective")
    _need(i["criteria"].strip(), "criteria")
    _need(i["deliver"] in options.DELIVER_LEVELS, "deliver")
    # Thứ người duyệt thấy và thứ gateway so khi gọi lại phải là thứ sẽ nộp.
    _need({k: v for k, v in request.items() if k not in ("workspace", "sources")}
          == {k: v for k, v in i.items() if k not in _NOT_IN_REQUEST}, "request")
    sources = request.get("sources")
    _need(_text(request.get("workspace")), "workspace")
    bases = _inner(i["repos"], "repos")
    _need(isinstance(bases, dict) and bases and all(_sha(b) for b in bases.values()), "repos")
    _need(isinstance(sources, dict) and sources.keys() == bases.keys()
          and all(isinstance(s, str) for s in sources.values()), "sources")
    _need(bases.get(i["primary"]) == i["base"], "base")
    _need(checks.keys() <= bases.keys(), "checks")
    decisions = _inner(i["decisions"], "decisions") if i["decisions"] else []
    _need(isinstance(decisions, list) and all(isinstance(d, list) and len(d) == 2 and all(isinstance(x, str) for x in d)
                                              for d in decisions), "decisions")
    pin = _inner(i["state_pin"], "state_pin") if i["continue_of"] else None
    _need(pin is None or (isinstance(pin, dict) and pin.keys() == bases.keys()), "state_pin")
    _need(bool(i["continue_of"]) == bool(decisions), "decisions")
    return {**{k: i[k] for k in types if k != "nonce"}, "workspace": request["workspace"], "sources": sources,
            "repos": bases, "checks": checks, "decisions": decisions, "state_pin": pin, "advice": "advice" in i}


def cost(max_rounds: int, step_timeout: int, checks: dict, advice: bool) -> Usage:
    """Một run ở mức dài nhất. `test_seconds` chỉ là hạn của các lệnh kiểm đã cấu hình: test mà người làm tự chạy trong
    phiên của nó không đo được, và chỉ nằm trong `seconds`."""
    limits = [c[1] for c in checks.values()]
    return Usage(1, max_rounds, options.worst_case_host(max_rounds, step_timeout, limits, advice=advice), sum(limits))


def past_cost(row: dict) -> Usage:
    """`cost` của một dòng sổ `host`, hoặc Malformed. `runs._book_ok` chỉ đòi `inputs` là dict, nên kiểm lại ở đây; lệnh
    kiểm ghi ở hai chỗ của dòng sổ phải khớp nhau."""
    i = row["inputs"]
    _need(row.get("mode") == i.get("mode") == "host", "mode")
    _need(all(isinstance(i.get(k), str) for k in ("objective", "criteria")), "objective")
    size = _size(i)
    _need(size[2] == row["host"]["checks"], "checks")
    return cost(*size)


def typed_actions(plan: dict) -> set[str]:
    """Hành động mà input có kiểu của kế hoạch chắc chắn mang, không kể quyền mở thêm của mức giao."""
    return {"commit_run_branch", *(["run_check"] if plan["checks"] else []),
            *(["continue_chain"] if plan["continue_of"] else []), *(["ask_reviewer"] if plan["advice"] else [])}


def observed(plan: dict, scope: Scope | None) -> dict:
    """Các digest thật của kế hoạch và của máy, để người đọc thấy chỗ lệch. Chỉ là số đo, không phải một grant."""
    return {**{f"{k}_digest": digest(plan[k]) for k in ("objective", "criteria", "decisions")},
            "effects_digest": effects_digest(plan), "typed_actions": sorted(typed_actions(plan)),
            "chain": scope.chain if scope else None, "origins": scope.origins if scope else None,
            "fingerprints": scope.fingerprints if scope else None}


def _mismatches(g: dict, p: dict, scope: Scope, used: Usage | None, now: float, no) -> None:
    task = g["task"]
    for code, a, b in (("workspace_mismatch", g["workspace"], p["workspace"]),
                       ("workspace_mismatch", scope.workspace, p["workspace"]),
                       *((f"{k}_mismatch", task[f"{k}_digest"], digest(p[k]))
                         for k in ("objective", "criteria", "decisions"))):
        if a != b:
            no(code)
    if p["continue_of"] and scope.chain is None:
        no("chain_unknown")
    elif task["chain"] != scope.chain:
        no("chain_mismatch")
    elif p["continue_of"] and p["branch"] != f"agent/{scope.chain}":
        no("branch_mismatch")

    # Repo: grant, kế hoạch và máy lúc này phải nói cùng một thứ.
    if not g["repos"].keys() == p["repos"].keys() == scope.sources.keys():
        no("repo_set_mismatch")
    for n in sorted(g["repos"].keys() & p["repos"].keys() & scope.sources.keys()):
        r, state = g["repos"][n], scope.states.get(n)
        if not r["source"] == p["sources"][n] == scope.sources[n]:
            no("repo_source_mismatch", n)
        if scope.origins.get(n) is None:
            no("repo_origin_unknown", n)
        elif r["origin"] != scope.origins[n]:
            no("repo_origin_mismatch", n)
        if r["base"] != p["repos"][n]:
            no("repo_base_mismatch", n)
        if state is None:
            no("repo_state_unknown", n)
        elif state != (p["state_pin"][n] if p["continue_of"] else p["repos"][n]):
            no("repo_state_changed", n)

    for f in FINGERPRINTS:
        if scope.fingerprints.get(f) is None:
            no("fingerprint_unknown", f)
        elif scope.fingerprints[f] != g["fingerprints"][f]:
            no("fingerprint_mismatch", f)
    if scope.checks != p["checks"]:
        no("checks_changed")
    for role in _ROLES:
        pair = [p[f"{role}_model"], p[f"{role}_effort"]]
        if not pair[0]:
            no(f"{role}_missing")       # "mặc định của CLI" không có tên để so
        elif pair not in g[f"{role}s"]:
            no(f"{role}_not_allowed")
    if not scope.options_enabled:
        no("options_not_enabled")

    level, order = p["deliver"], options.DELIVER_LEVELS.index
    if level not in LEVEL_ACTIONS:
        no("delivery_protected", level)
    if order(level) > order(g["deliver"]):
        no("delivery_exceeds_grant", level)
    if scope.max_deliver not in options.DELIVER_LEVELS or order(level) > order(scope.max_deliver):
        no("delivery_exceeds_workspace", level)

    opened = set(LEVEL_ACTIONS.get(level, LEVEL_ACTIONS["pr"])) | typed_actions(p)     # `merge` mở mọi quyền của `pr`
    c = g["classification"]
    said = set(c["actions"]) if c else set()
    for a in sorted(said | set(g["actions"])):
        if a in PROTECTED:
            no("action_protected", a)
        elif a not in ROUTINE:
            no("action_unknown", a)
    for a in sorted((opened | said & ROUTINE) - set(g["actions"])):
        no("action_not_granted", a)
    if c is None or c["effects_digest"] != effects_digest(p):
        no("action_scope_undetermined")
    else:
        for a in sorted(typed_actions(p) - said):
            no("action_scope_incomplete", a)
        for a in sorted(said & ROUTINE - opened):
            no("action_not_in_plan", a)

    if used is None or not all(_count(v) for v in asdict(used).values()):
        no("usage_unknown")
    else:
        mine = cost(p["max_rounds"], p["step_timeout"], p["checks"], p["advice"])
        for k in BUDGET:
            if getattr(used, k) + getattr(mine, k) > g["budget"][k]:
                no("budget_exceeded", k)


def preview(grant: object, pending: object, scope: Scope | None, used: Usage | None, now: float) -> dict:
    """`{"eligible_for_policy", "reasons": [{"code", "detail"}], ...}`. Mọi lý do, theo thứ tự cố định; đủ điều kiện thì
    đúng một lý do `within_grant`. `detail` chỉ là tên trường, repo, hành động hay mức, không phải nội dung."""
    reasons: list[dict] = []

    def no(code: str, detail: str = "") -> None:
        if (r := {"code": code, "detail": detail}) not in reasons:
            reasons.append(r)
    g = p = None
    try:
        g = check_grant(grant)
    except Malformed as e:
        no("grant_malformed", e.args[0])
    try:
        p = read_plan(pending)
    except Malformed as e:
        no("plan_unsupported" if e.args[0] in ("kind", "mode", "advice_resume") else "plan_malformed", e.args[0])
    if not runs._time(now):
        no("clock_unknown")
    else:
        if g:
            if g["digest"] != grant_digest(g):
                no("grant_digest_mismatch")
            if g["revoked_at"] is not None:     # có giờ thu hồi, dù ở tương lai, là đã thu hồi
                no("grant_revoked")
            if now < g["issued_at"]:
                no("grant_not_yet_valid")
            if now >= g["expires_at"]:
                no("grant_expired")
        if p:
            at = pending["requested_at"] if pending.get("approved_at") is None else pending["approved_at"]
            if not runs._time(at) or abs(now - at) > runs.PENDING_TTL:
                no("plan_expired")
    if scope is None:
        no("scope_unknown")
    if g and p and scope:
        _mismatches(g, p, scope, used, now, no)
    ok = not reasons and bool(g and p and scope and used)
    mine = cost(p["max_rounds"], p["step_timeout"], p["checks"], p["advice"]) if p else None
    return {"rules_version": VERSION, "eligible_for_policy": ok,
            "reasons": [{"code": "within_grant", "detail": ""}] if ok else reasons,
            "policy": {"task_id": g["task"]["id"], "revision": g["revision"], "digest": grant_digest(g)} if g else None,
            "observed": observed(p, scope) if p else None,
            "budget": {"used": asdict(used) if used else None, "plan": asdict(mine) if mine else None,
                       "limit": g["budget"] if g else None},
            "provenance_verified": False, "requires_existing_approval": True, "authorizes_run": False}
