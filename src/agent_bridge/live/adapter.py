"""Hợp đồng chuyển đổi: đầu ra của các công cụ đọc đã có của cầu nối → khuôn của dashboard. Hàm thuần: không gọi CAO,
không đọc tệp, không chạm trạng thái cài đặt. Chỉ lấy trường có tên dưới đây; không bao giờ lấy màn hình, bản ghi
terminal, câu trả lời của agent, đầu ra lệnh kiểm, tham số lệnh hay input tự do của run.

CAO 2.8.0 có `GET /workflows/runs/{id}/events` (SSE), nhưng chỉ tier YAML ghi vào sổ đó; run của cầu nối chạy ở tier
script nên sổ rỗng (đọc mã đã cài, chưa đo). Vì vậy sự kiện được dựng bằng cách so hai lần đọc trạng thái liên tiếp."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from . import schema

_CAO_RUN = ("running", "completed", "failed", "cancelled")   # "queued" không có trong nguồn: không bao giờ suy ra


def role_of(step_id: str) -> str:
    if step_id == "propose" or re.fullmatch(r"implement-\d+", step_id):
        return "executor"
    if step_id == "review-proposal" or re.fullmatch(r"review-\d+", step_id):
        return "reviewer"
    return "advisor" if re.fullmatch(r"advice-\d+", step_id) else "unknown"


def _when(v: object) -> str | None:
    try:
        return schema.when(v)
    except schema.Invalid:
        return None


def _outcome(result: dict | None) -> str | None:
    status = (result or {}).get("status")
    if not isinstance(status, str):
        return None
    word = status.removeprefix("escalated:")
    return word if word in schema.OUTCOMES else None


def run_record(status: dict, book: dict, result: dict | None = None) -> dict:
    """`status`: khuôn `get_workflow_status`; `book`: dòng sổ run; `result`: tệp kết quả, nếu có.
    `schema.Invalid` khi mã run, workspace hay mã bước không dùng được."""
    inputs = book.get("inputs") or {}
    steps = []
    for s in status.get("steps") or []:
        role = role_of(str(s.get("step")))
        step = {"id": s.get("step"), "role": role,
                "state": s["state"] if s.get("state") in schema.STEP_STATES else "unknown",
                "attempt": s.get("attempts"), "verdict": s.get("verdict")}
        if role in ("executor", "reviewer"):
            for key in ("model", "effort"):
                value = inputs.get(f"{role}_{key}")
                step[key] = value if value else None        # bỏ trống = mặc định của CLI: không đoán
        steps.append(step)
    submitted = book.get("submitted_at")
    needs = None
    if question := (status.get("needs_input") or {}).get("question"):
        needs = {"reason": "question", "text": question, "step": status["needs_input"].get("asked_at_step") or None}
    elif conflict := status.get("policy_conflict"):
        needs = {"reason": "policy_conflict", "text": conflict.get("text") or None}
    elif status.get("host_note"):
        needs = {"reason": "not_closed"}
    return schema.run({
        "run_id": status.get("run_id"), "workspace": book.get("workspace"),
        "state": status["state"] if status.get("state") in _CAO_RUN else "unknown",
        "outcome": _outcome(result), "started_at": _when(status.get("started_at")),
        "finished_at": _when(status.get("finished_at")),
        "submitted_at": datetime.fromtimestamp(submitted, timezone.utc).isoformat()
        if type(submitted) in (int, float) else None,
        "needs_you": needs, "steps": steps})


def step_errors(status: dict) -> dict[str, str]:
    return {s["step"]: s["error"] for s in status.get("steps") or [] if s.get("error") and s.get("step")}


def changes(old: dict | None, new: dict, ts: str, errors: dict[str, str] | None = None) -> list[dict]:
    """Sự kiện giữa hai bản ghi run (`schema.run`). Giờ là giờ quan sát, không phải giờ việc xảy ra."""
    old, out = old or {}, []

    def add(event_type: str, /, **data):
        out.append({"run_id": new["run_id"], "type": event_type, "ts": ts,
                    "data": {k: v for k, v in data.items() if v is not None}})

    if old.get("state") != new["state"]:
        add("status", scope="run", state=new["state"])
    before = {s["id"]: s for s in old.get("steps", [])}
    for s in new["steps"]:
        was = before.get(s["id"], {})
        if (was.get("state"), was.get("attempt")) != (s["state"], s.get("attempt")):
            add("status", scope="step", step=s["id"], state=s["state"], attempt=s.get("attempt"),
                elapsed_ms=s.get("elapsed_ms"))
            if s["state"] == "failed":
                add("error", step=s["id"], code="step_failed", text=(errors or {}).get(s["id"]))
        if s.get("verdict") and s["verdict"] != was.get("verdict"):
            add("result", step=s["id"], kind="verdict", verdict=s["verdict"])
    if new.get("outcome") and new["outcome"] != old.get("outcome"):
        add("result", kind="run", outcome=new["outcome"])
    if new.get("needs_you") != old.get("needs_you"):
        add("needs_you", **(new.get("needs_you") or {"reason": "cleared"}))
    return out


def evidence_events(run_id: str, evidence: dict, ts: str) -> list[dict]:
    """`get_execution_evidence` của run đã chốt: tên công cụ (không tham số) và mã thoát lệnh kiểm (không đầu ra).
    Sổ lệnh là lời người làm tự ghi. Người gọi chỉ phát một lần cho mỗi run."""
    out = []
    for c in evidence.get("commands") or []:
        try:
            tool = schema.name(c.get("tool"))
        except schema.Invalid:
            continue
        out.append({"run_id": run_id, "type": "tool", "ts": _when(c.get("ts")) or ts,
                    "data": {"name": tool, "phase": "finished", "ok": c.get("error") is not True}})
    for check in (evidence.get("check") or {}).values():
        if isinstance(check, dict) and type(check.get("exit_code")) is int:
            data = {"kind": "check", "exit_code": check["exit_code"]}
            if type(check.get("seconds")) in (int, float):
                data["seconds"] = check["seconds"]
            out.append({"run_id": run_id, "type": "result", "ts": ts, "data": data})
    return out
