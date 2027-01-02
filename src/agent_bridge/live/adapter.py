"""Hợp đồng chuyển đổi: đầu ra của các công cụ đọc đã có của cầu nối → khuôn của dashboard. Hàm thuần: không gọi CAO,
không đọc tệp, không chạm trạng thái cài đặt.

Nguồn là dữ liệu không tin được. Không bao giờ chép chữ tự do của nó (câu hỏi, nội dung xung đột, lỗi, tóm tắt, đầu ra,
tham số lệnh, input của run), kể cả đã che theo mẫu: chỉ mã, lý do, bước và trạng thái trong danh sách cho phép. Giá trị
lạ thì bỏ. Ngoại lệ là hai mã định danh `run_id` và `workspace` (khuôn hẹp, workspace còn phải có trong danh mục).

CAO 2.8.0 có `GET /workflows/runs/{id}/events` (SSE), nhưng chỉ tier YAML ghi vào sổ đó; run của cầu nối chạy ở tier
script nên sổ rỗng (đọc mã đã cài, chưa đo). Vì vậy sự kiện được dựng bằng cách so hai lần đọc trạng thái liên tiếp."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from agent_bridge.options import EFFORTS

from . import schema

_CAO_RUN = ("running", "completed", "failed", "cancelled")   # "queued" không có trong nguồn: không bao giờ suy ra
_MODEL = re.compile(r"(?:claude|gpt)-[a-z0-9.-]{1,40}|opus|sonnet|haiku|fable")
_TOOLS = frozenset(("Bash", "Read", "Edit", "Write", "MultiEdit", "NotebookEdit", "Glob", "Grep", "LS", "Task",
                    "TodoWrite", "WebFetch", "WebSearch", "shell", "apply_patch"))


def role_of(step_id: str) -> str:
    if step_id == "propose" or re.fullmatch(r"implement-\d+", step_id):
        return "executor"
    if step_id == "review-proposal" or re.fullmatch(r"review-\d+", step_id):
        return "reviewer"
    return "advisor" if re.fullmatch(r"advice-\d+", step_id) else "unknown"


def _step(v: object) -> str | None:
    """Mã bước của `review_loop`, ngoài ra None: một mã lạ cũng có thể là chữ của nguồn."""
    return v if isinstance(v, str) and role_of(v) != "unknown" else None


def _when(v: object) -> str | None:
    try:
        return schema.when(v)
    except schema.Invalid:
        return None


def _epoch(v: object) -> str | None:
    try:
        return datetime.fromtimestamp(v, timezone.utc).isoformat() if type(v) in (int, float) else None
    except (ValueError, OverflowError, OSError):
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
        if not (step_id := _step(s.get("step"))):
            continue
        role = role_of(step_id)
        step = {"id": step_id, "role": role,
                "state": s["state"] if s.get("state") in schema.STEP_STATES else "unknown",
                "attempt": s.get("attempts"), "verdict": s.get("verdict")}
        if role in ("executor", "reviewer"):
            model, effort = inputs.get(f"{role}_model"), inputs.get(f"{role}_effort")
            # bỏ trống = mặc định của CLI: không đoán
            step["model"] = model if isinstance(model, str) and _MODEL.fullmatch(model) else None
            step["effort"] = effort if effort in EFFORTS[role] else None
        steps.append(step)
    needs = None
    if (status.get("needs_input") or {}).get("question"):
        needs = {"reason": "question", "step": _step(status["needs_input"].get("asked_at_step"))}
    elif status.get("policy_conflict"):
        needs = {"reason": "policy_conflict"}
    elif status.get("host_note"):
        needs = {"reason": "not_closed"}
    return schema.run({
        "run_id": status.get("run_id"), "workspace": book.get("workspace"),
        "state": status["state"] if status.get("state") in _CAO_RUN else "unknown",
        "outcome": _outcome(result), "started_at": _when(status.get("started_at")),
        "finished_at": _when(status.get("finished_at")),
        "submitted_at": _epoch(book.get("submitted_at")),
        "needs_you": needs, "steps": steps})


def changes(old: dict | None, new: dict, ts: str) -> list[dict]:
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
                add("error", step=s["id"], code="step_failed")
        if s.get("verdict") and s["verdict"] != was.get("verdict"):
            add("result", step=s["id"], kind="verdict", verdict=s["verdict"])
    if new.get("outcome") and new["outcome"] != old.get("outcome"):
        add("result", kind="run", outcome=new["outcome"])
    if new.get("needs_you") != old.get("needs_you"):
        add("needs_you", **(new.get("needs_you") or {"reason": "cleared"}))
    return out


def evidence_events(run_id: str, evidence: dict, ts: str) -> list[dict]:
    """`get_execution_evidence` của run đã chốt: tên công cụ quen biết, còn lại là `other` (không tham số), và mã thoát
    lệnh kiểm (không đầu ra).
    Sổ lệnh là lời người làm tự ghi. Người gọi chỉ phát một lần cho mỗi run."""
    out = []
    for c in evidence.get("commands") or []:
        tool = c.get("tool")
        out.append({"run_id": run_id, "type": "tool", "ts": _when(c.get("ts")) or ts,
                    "data": {"name": tool if isinstance(tool, str) and tool in _TOOLS else "other", "phase": "finished", "ok": c.get("error") is not True}})
    for check in (evidence.get("check") or {}).values():
        if isinstance(check, dict) and type(check.get("exit_code")) is int:
            data = {"kind": "check", "exit_code": check["exit_code"]}
            if type(check.get("seconds")) in (int, float):
                data["seconds"] = check["seconds"]
            out.append({"run_id": run_id, "type": "result", "ts": ts, "data": data})
    return out
