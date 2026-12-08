"""Vòng thực thi - review có giới hạn: Claude làm, Codex soát độc lập, tối đa `max_rounds` vòng.

Không có mô hình nào quyết định luồng. Mọi chuyển bước là code dưới đây: nó đọc dòng VERDICT
cuối cùng của reviewer, đếm vòng, và tự chạy lệnh kiểm tra `check_cmd`. Hai agent đồng ý với nhau
chưa phải là bằng chứng: kết quả chỉ là "approved" khi reviewer APPROVE và lệnh kiểm tra trả 0.

Cài:  POST /workflows  {"name": "review_loop", "source": <tệp này>}
Chạy: POST /workflows/runs:submit  với working_directory là repo và các input bên dưới.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from cao_workflow import emit_output, get_inputs, step

INPUTS = {
    "objective": {"type": "string", "required": True},
    "criteria": {"type": "string", "required": True},
    "check_cmd": {"type": "string", "required": False, "default": ""},
    "max_rounds": {"type": "int", "required": False, "default": 5},
    "step_timeout": {"type": "int", "required": False, "default": 900},
}

EXECUTOR = ("claude_code", "claude_executor")
REVIEWER = ("codex", "codex_reviewer")
HARD_MAX_ROUNDS = 5
VERDICT = re.compile(r"^\W*VERDICT:\s*(APPROVE|REQUEST_CHANGES)\s*$", re.M)
RESULTS = Path.home() / "results"


def verdict(text: str) -> str | None:
    """Dòng VERDICT cuối cùng trong câu trả lời của reviewer; None nếu không có."""
    found = VERDICT.findall(text or "")
    return found[-1] if found else None


def sh(cmd: list[str] | str, timeout: int = 300) -> dict:
    p = subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True, timeout=timeout)
    return {"exit_code": p.returncode, "output": (p.stdout + p.stderr)[-4000:]}


def main() -> None:
    i = get_inputs()
    rounds = max(1, min(int(i.get("max_rounds", 5)), HARD_MAX_ROUNDS))
    t = int(i.get("step_timeout", 900))
    base = sh(["git", "rev-parse", "HEAD"])["output"].strip()
    task = (
        f"OBJECTIVE:\n{i['objective']}\n\n"
        f"ACCEPTANCE CRITERIA (fixed for this run; do not change or reinterpret them):\n{i['criteria']}\n\n"
    )
    log: list[dict] = []

    plan = step(*EXECUTOR, task + "Do NOT change any file yet. Investigate the repository and reply with a short "
                "implementation plan: files to touch, approach, and how each criterion will be verified.",
                recovery="idempotent", step_id="propose", timeout=t)
    plan_review = step(*REVIEWER, task + "The executor proposes the plan below. It is a claim, not a fact: check it "
                       "against the repository yourself.\n---\n" + plan.output + "\n---\n"
                       "Review the PLAN only (nothing is implemented yet): would it meet every criterion?",
                       recovery="idempotent", step_id="review-proposal", timeout=t)
    log.append({"step": "review-proposal", "verdict": verdict(plan_review.output)})
    feedback = "" if verdict(plan_review.output) == "APPROVE" else plan_review.output

    status, findings, prev_head = "escalated:max_rounds", "", base
    for n in range(1, rounds + 1):
        if n == 1:
            prompt = task + "Your plan:\n---\n" + plan.output + "\n---\n"
            if feedback:
                prompt += ("An independent reviewer commented on the plan. Address each point or rebut it with "
                           "evidence:\n---\n" + feedback + "\n---\n")
            prompt += "Implement it now, run the tests, and commit your work with git."
        else:
            prompt = (task + "An independent reviewer inspected the repository and requests changes:\n---\n"
                      + findings + "\n---\nFor each finding either fix it or dispute it with evidence "
                      "(file, line, command output). Run the tests and commit your work with git.")
        impl = step(*EXECUTOR, prompt, recovery="manual", step_id=f"implement-{n}", timeout=t)
        head = sh(["git", "rev-parse", "HEAD"])["output"].strip()
        prompt = task + f"Base commit: {base}\nCurrent HEAD: {head}\n"
        if n > 1:  # ở vòng 1 reviewer không được đọc báo cáo của executor: chỉ có repo
            prompt += ("The executor's reply to your earlier findings follows. These are claims to verify, "
                       "not facts:\n---\n" + impl.output + "\n---\n")
        prompt += ("Inspect the repository yourself: `git log`, `git diff " + base + "..HEAD`, read the changed "
                   "files and tests, run read-only checks. Decide whether every acceptance criterion is met.")
        review = step(*REVIEWER, prompt, recovery="idempotent", step_id=f"review-{n}", timeout=t)
        v = verdict(review.output)
        log.append({"step": f"review-{n}", "head": head, "verdict": v})
        if v == "APPROVE":
            status = "approved"
            break
        if v is None:
            status = "escalated:no_verdict"
            break
        if n > 1 and head == prev_head:
            # Executor không commit gì mới (đã phản bác) và reviewer xem lời phản bác rồi vẫn không duyệt:
            # lặp tiếp chỉ đốt hạn mức, nên chuyển cho người. Đo ở run poc1: 3 vòng thừa.
            status = "escalated:stalled"
            break
        findings, prev_head = review.output, head

    head = sh(["git", "rev-parse", "HEAD"])["output"].strip()
    check = sh(i["check_cmd"]) if i.get("check_cmd") else None
    if status == "approved" and check and check["exit_code"] != 0:
        status = "escalated:check_failed"
    result = {
        "status": status,
        "rounds_used": sum(1 for e in log if e["step"].startswith("review-") and e["step"] != "review-proposal"),
        "max_rounds": rounds,
        "base": base,
        "head": head,
        "commits": sh(["git", "log", "--oneline", f"{base}..HEAD"])["output"],
        "diff_stat": sh(["git", "diff", "--stat", f"{base}..HEAD"])["output"],
        "worktree_dirty": sh(["git", "status", "--porcelain"])["output"],
        "check": check,
        "log": log,
    }
    run_id = os.environ.get("CAO_WORKFLOW_RUN_ID", "")
    if re.fullmatch(r"[A-Za-z0-9._-]{1,80}", run_id):  # kết quả cấp run không được CAO ghi sổ: tự lưu
        RESULTS.mkdir(exist_ok=True)
        (RESULTS / f"{run_id}.json").write_text(json.dumps(result, indent=1))
    emit_output(result)


if __name__ == "__main__":
    main()
