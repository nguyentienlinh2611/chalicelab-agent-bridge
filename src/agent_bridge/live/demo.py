"""Dữ liệu giả cho `--demo`. Không có gì ở đây đến từ cầu nối thật; giao diện đeo nhãn DEMO khi `mode` là "demo"."""
from __future__ import annotations

import itertools
from datetime import datetime, timedelta, timezone

from . import server, store

WORKSPACES = ["demo-agent-bridge", "demo-datafeed", "demo-advisor"]
_CLAUDE = {"model": "claude-opus-5-6", "effort": "high"}
_CODEX = {"model": "gpt-6-astra", "effort": "medium"}


def build(log: store.Log) -> server.Hub:
    hub = server.Hub(log, mode="demo", workspaces=WORKSPACES)
    first = log.all()
    start = datetime.fromisoformat(first[0]["ts"]) if first else \
        datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=42)

    def at(minutes: float) -> str:
        return (start + timedelta(minutes=minutes)).isoformat()

    def step(step_id, state, minute=None, verdict=None, **more):
        role = "reviewer" if step_id.startswith("review") else "executor"
        return {"id": step_id, "role": role, "state": state, "attempt": 0 if state == "pending" else 1,
                **(_CODEX if role == "reviewer" else _CLAUDE),
                **({"started_at": at(minute)} if minute is not None else {}),
                **({"verdict": verdict} if verdict else {}), **more}

    def run(run_id, workspace, title, state, minute, steps, **more):
        hub.add({"run_id": f"demo-{run_id}", "workspace": f"demo-{workspace}", "title": title, "state": state,
                 "submitted_at": at(minute), "updated_at": at(max(minute, 0)), "steps": steps,
                 **({} if state == "queued" else {"started_at": at(minute)}), **more})

    run("live-dashboard", "agent-bridge", "Trang theo dõi trực tiếp chỉ đọc", "running", 0, [
        step("propose", "completed", 0), step("review-proposal", "completed", 5, "APPROVE"),
        step("implement-1", "completed", 9), step("review-1", "completed", 24, "REQUEST_CHANGES"),
        step("implement-2", "running", 31)])
    question = "Dữ liệu NT2 có hai nguồn lệch nhau 1 ngày. Lấy ngày công bố của sàn hay ngày của nhà cung cấp?"
    run("field-dates", "datafeed", "Chuẩn hoá ngày công bố chỉ số", "completed", -30,
        [step("propose", "completed", -30), step("implement-1", "completed", -24)],
        finished_at=at(-18), outcome="needs_input",
        needs_you={"reason": "question", "step": "implement-1", "text": question})
    run("dso-shadow", "advisor", "So sánh bóng hệ số DSO", "queued", 38, [], queue_position=1)
    run("rank-export", "advisor", "Xuất bảng xếp hạng ra CSV", "queued", 40, [], queue_position=2)
    run("retry-window", "advisor", "Nới cửa sổ thử lại khi gọi giá", "failed", -75,
        [step("propose", "completed", -75), step("implement-1", "failed", -70)],
        finished_at=at(-55), outcome="step_timeout")
    run("ledger-states", "datafeed", "Sổ trạng thái giao bền", "completed", -140, [
        step("propose", "completed", -140), step("review-proposal", "completed", -136, "APPROVE"),
        step("implement-1", "completed", -130), step("review-1", "completed", -112, "APPROVE")],
        finished_at=at(-105), outcome="approved")
    run("cao-pin", "agent-bridge", "Ghim CAO 2.8.0 trong bước cài", "completed", -1500,
        [step("implement-1", "completed", -1500)], finished_at=at(-1480), outcome="approved", archived=True)
    run("old-probe", "agent-bridge", "Thử nghiệm hộp cũ (đã huỷ)", "cancelled", -2900,
        [step("propose", "skipped")], finished_at=at(-2890), archived=True)
    if first:
        hub.replay()
        return hub

    def send(run_id, minute, event_type, /, **data):
        hub.publish({"run_id": f"demo-{run_id}", "type": event_type, "ts": at(minute), "data": data})

    send("ledger-states", -105, "result", kind="check", exit_code=0, seconds=114.9)
    send("ledger-states", -105, "result", kind="run", outcome="approved")
    send("ledger-states", -105, "status", scope="run", state="completed")
    send("retry-window", -55, "status", scope="step", step="implement-1", state="failed", attempt=1)
    send("retry-window", -55, "error", step="implement-1", code="step_timeout",
         text="Bước quá hạn 900 giây; terminal đã đóng. (dữ liệu giả)")
    send("retry-window", -55, "status", scope="run", state="failed")
    send("field-dates", -18, "needs_you", reason="question", step="implement-1", text=question)
    send("live-dashboard", 0, "status", scope="run", state="running")
    send("live-dashboard", 0, "status", scope="step", step="propose", state="running", attempt=1)
    send("live-dashboard", 2, "message", step="propose", role="executor",
         text="Kế hoạch: backend chỉ đọc, sự kiện có mã bền, giao diện hai ngôn ngữ. Không có nút bấm nào đổi trạng thái.")
    send("live-dashboard", 5, "status", scope="step", step="propose", state="completed", attempt=1)
    send("live-dashboard", 8, "result", step="review-proposal", kind="verdict", verdict="APPROVE")
    send("live-dashboard", 12, "tool", step="implement-1", name="Read", phase="finished", ok=True)
    send("live-dashboard", 15, "tool", step="implement-1", name="Bash", phase="finished", ok=False)
    send("live-dashboard", 16, "error", step="implement-1", code="tool_failed", text="Một bài test hỏng; đang sửa.")
    send("live-dashboard", 22, "progress", step="implement-1", done=6, total=6, label="Backend")
    send("live-dashboard", 29, "message", step="review-1", role="reviewer",
         text="Con trỏ cũ hơn lịch sử còn giữ phải báo tải lại, không được im lặng.")
    send("live-dashboard", 30, "result", step="review-1", kind="verdict", verdict="REQUEST_CHANGES")
    send("live-dashboard", 31, "status", scope="step", step="implement-2", state="running", attempt=1)
    return hub


def ticker(hub: server.Hub):
    """Mỗi `next` phát một sự kiện giả cho run đang chạy. Chỉ tiến độ, công cụ và lời nhắn: không đổi trạng thái."""
    script = [("tool", {"name": "Read", "phase": "started"}), ("tool", {"name": "Read", "phase": "finished", "ok": True}),
              ("message", {"role": "executor", "text": "Đang xử lý nhận xét của người soát: con trỏ hết hạn."}),
              ("tool", {"name": "Edit", "phase": "finished", "ok": True}),
              ("tool", {"name": "Bash", "phase": "started"}), ("tool", {"name": "Bash", "phase": "finished", "ok": True})]
    for n in itertools.count():
        if n % (len(script) + 1) == len(script):
            kind, data = "progress", {"done": n // (len(script) + 1) % 8 + 1, "total": 8, "label": "Sửa theo review"}
        else:
            kind, data = script[n % (len(script) + 1)]
        hub.publish({"run_id": "demo-live-dashboard", "type": kind, "ts": server.now_iso(),
                     "data": {"step": "implement-2", **data}})
        yield
