"""Khuôn dữ liệu v1 của dashboard. Danh sách cho phép: khoá lạ, loại lạ, kiểu sai thì `Invalid`, không sửa cho qua.
Mọi chữ tự do đi qua `free`: che bí mật, bỏ liên kết và đường dẫn tuyệt đối, hiện ký tự điều khiển, cắt độ dài."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from agent_bridge.redact import redact
from agent_bridge.runs import plain

SCHEMA = 1
RUN_STATES = ("queued", "running", "completed", "failed", "cancelled", "unknown")
STEP_STATES = ("pending", "running", "completed", "failed", "skipped", "completed_unvalidated", "unknown")
ROLES = ("executor", "reviewer", "advisor", "checker", "unknown")
VERDICTS = ("APPROVE", "REQUEST_CHANGES")
OUTCOMES = ("approved", "needs_input", "policy_conflict", "max_rounds", "step_timeout", "no_verdict", "check_failed",
            "unverified", "stalled", "head_moved", "advice_parked")
NEEDS = ("question", "approval", "policy_conflict", "not_closed")

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
_URL = re.compile(r"(?i)(?<![a-z0-9])(?:[a-z][a-z0-9+.-]{0,31}://|www\.)[^\s<>\"']+")
_PATH = re.compile(r"(?<![\w<.\]])(?:~/[\w./@-]*|/[\w.@-]+/[\w./@-]*)")
_RAW_MAX = 64_000
_TS = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](?:\.[0-9]{1,9})?"
                 r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])")


class Invalid(ValueError):
    pass


def _check(ok: bool) -> None:
    if not ok:
        raise Invalid("value outside the schema")


def _match(pattern):
    def check(v):
        _check(isinstance(v, str) and pattern.fullmatch(v) is not None)
        return v
    return check


ident, name = _match(_ID), _match(_NAME)


def one_of(values):
    def check(v):
        _check(isinstance(v, str) and v in values)
        return v
    return check


def count(v):
    _check(type(v) is int and 0 <= v <= 10**12)
    return v


def integer(v):
    _check(type(v) is int and -10**9 <= v <= 10**9)
    return v


def number(v):
    _check(type(v) in (int, float) and 0 <= v <= 10**9)
    return v


def flag(v):
    _check(type(v) is bool)
    return v


def when(v):
    """Chỉ nhận `YYYY-MM-DDTHH:MM:SS[.f](Z|±HH:MM)`, trả về một dạng duy nhất, UTC tới giây: `…+00:00`. Riêng
    `fromisoformat` còn nhận tuần ISO và dạng viết liền mà `Date` của trình duyệt không đọc được."""
    _check(isinstance(v, str) and _TS.fullmatch(v) is not None)
    try:
        return datetime.fromisoformat(v).astimezone(timezone.utc).isoformat(timespec="seconds")
    except (ValueError, OverflowError):
        raise Invalid("not a timestamp") from None


def free(limit: int):
    def check(v):
        _check(isinstance(v, str) and len(v) <= _RAW_MAX)
        out = plain(_PATH.sub("[path]", _URL.sub("[link]", redact(v))))
        return out if len(out) <= limit else out[:limit - 1] + "…"
    return check


def record(fields: dict, v: object) -> dict:
    """`v` chỉ gồm khoá trong `fields` ("tên?" là được vắng), mỗi giá trị qua bộ kiểm của nó. None = vắng."""
    _check(isinstance(v, dict))
    known = {k.rstrip("?"): (f, k.endswith("?")) for k, f in fields.items()}
    _check(v.keys() <= known.keys())
    out = {}
    for key, (f, optional) in known.items():
        if v.get(key) is None:
            _check(optional)
        else:
            out[key] = f(v[key])
    return out


EVENTS = {
    "status": {"scope": one_of(("run", "step")), "state": name, "step?": ident, "attempt?": count, "elapsed_ms?": count,
               "profile?": name},
    "progress": {"step?": ident, "done": count, "total": count, "label?": free(120)},
    "message": {"step?": ident, "role": one_of(ROLES), "text": free(2000)},
    "tool": {"step?": ident, "name": name, "phase": one_of(("started", "finished")), "ok?": flag},
    "result": {"step?": ident, "kind": one_of(("verdict", "check", "run")), "verdict?": one_of(VERDICTS),
               "exit_code?": integer, "seconds?": number, "outcome?": one_of(OUTCOMES)},
    "error": {"step?": ident, "code": name, "text?": free(300)},
    "needs_you": {"reason": one_of(NEEDS + ("cleared",)), "step?": ident, "text?": free(1000)},
}


def event(raw: object) -> dict:
    """Một sự kiện từ nguồn: {run_id, type, ts, data}."""
    out = record({"run_id": ident, "type": one_of(tuple(EVENTS)), "ts": when, "data": lambda d: d}, raw)
    data = record(EVENTS[out["type"]], out["data"])
    if out["type"] == "status":
        _check(data["state"] in (RUN_STATES if data["scope"] == "run" else STEP_STATES))
        _check(data["scope"] == "run" or "step" in data)
    return {**out, "data": data}


def _needs(v):
    return record({"reason": one_of(NEEDS), "step?": ident, "text?": free(1000)}, v)


STEP = {"id": ident, "role": one_of(ROLES), "state": one_of(STEP_STATES), "model?": name, "effort?": name,
        "attempt?": count, "verdict?": one_of(VERDICTS), "elapsed_ms?": count, "started_at?": when}


def _steps(v):
    _check(isinstance(v, list) and len(v) <= 40)
    return [record(STEP, s) for s in v]


RUN = {"run_id": ident, "workspace": ident, "title?": free(160), "state": one_of(RUN_STATES), "archived?": flag,
       "outcome?": one_of(OUTCOMES), "queue_position?": count, "submitted_at?": when, "started_at?": when,
       "finished_at?": when, "updated_at?": when, "needs_you?": _needs, "steps": _steps}


def run(raw: object) -> dict:
    return record(RUN, raw)
