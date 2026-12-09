"""Vòng thực thi - review có giới hạn: Claude làm, Codex soát độc lập, tối đa `max_rounds` vòng.
Mỗi vai chạy model và mức suy luận mà run chọn (bỏ trống là mặc định của CLI), như nhau ở mọi bước của vai đó.

Không có mô hình nào quyết định luồng. Mọi chuyển bước là code dưới đây: nó đọc dòng VERDICT
cuối cùng của reviewer, đếm vòng, và tự chạy lệnh kiểm tra `check_cmd`. Hai agent đồng ý với nhau
chưa phải là bằng chứng: kết quả chỉ là "approved" khi reviewer APPROVE, lệnh kiểm tra trả 0, và HEAD
vẫn là commit mà reviewer đã soát.

Kịch bản này chạy NGOÀI lớp Landlock của agent (nó phải ghi được ~/results). Vì vậy mọi lệnh nó chạy trên
repo đều bị giới hạn riêng: repo do executor viết, lệnh kiểm chạy mã của executor, và cấu hình git của repo
chạy được chương trình tuỳ ý. Lệnh kiểm có đúng quyền của executor; git chỉ đọc.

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
    "executor_model": {"type": "string", "required": False, "default": ""},
    "executor_effort": {"type": "string", "required": False, "default": ""},
    "reviewer_model": {"type": "string", "required": False, "default": ""},
    "reviewer_effort": {"type": "string", "required": False, "default": ""},
}

EXECUTOR = ("claude_code", "claude_executor")
REVIEWER = ("codex", "codex_reviewer")
# Cùng dạng với src/agent_bridge/options.py (kịch bản chạy trong hộp, không nhập được module đó; có test giữ khớp).
MODEL = re.compile(r"[A-Za-z0-9._-]{1,64}")
EFFORT = re.compile(r"[a-z]{1,16}")
HARD_MAX_ROUNDS = 5
VERDICT = re.compile(r"^\W*VERDICT:\s*(APPROVE|REQUEST_CHANGES)\s*$", re.M)
RESULTS = Path.home() / "results"
GIT = ["/opt/box/confined/git", "--no-optional-locks", "--no-replace-objects"]  # refs/replace giấu được tệp khỏi diff
AS_EXECUTOR = ["/opt/box/landlock.py", "--ro", "/usr", "--ro", "/etc", "--ro", "/opt", "--ro", "/proc",
               "--ro", "/home/agent/.gitconfig",  # thiếu dòng này git thoát "fatal", và `test -z "$(git status)"` coi lỗi là sạch
               "--rw", "/dev", "--rw", "/tmp", "--connect", "8118", "--no-unix"]  # + --rw <workspace>; không có token


def verdict(text: str) -> str | None:
    """Dòng VERDICT cuối cùng trong câu trả lời của reviewer; None nếu không có."""
    found = VERDICT.findall(text or "")
    return found[-1] if found else None


def role(base: tuple[str, str], model: str, effort: str) -> tuple[tuple[str, str], dict]:
    """((provider, tên profile), tham số thêm cho step) của một vai. Mức suy luận đi qua biến thể profile
    `<gốc>_<mức>` vì CAO không nhận nó theo từng bước; model thì CAO nhận. Gateway đã kiểm các giá trị này;
    kiểm lại ở đây để kịch bản không phụ thuộc vào ai gọi nó."""
    if (model and not MODEL.fullmatch(model)) or (effort and not EFFORT.fullmatch(effort)) or (effort and not model):
        raise ValueError(f"bad model/effort for {base[1]}: {model!r}, {effort!r}")
    return (base[0], f"{base[1]}_{effort}" if effort else base[1]), ({"model": model} if model else {})


def sh(cmd: list[str], timeout: int = 300, env: dict | None = None) -> dict:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, env=env)
    return {"exit_code": p.returncode, "output": (p.stdout + p.stderr)[-4000:]}


def check(cmd: str) -> dict:
    """Lệnh kiểm chạy mã do executor viết: đúng quyền và đúng PATH của executor (python3 và git của hệ thống,
    không phải bản trong venv của CAO, thứ mà lớp giới hạn không cho đọc)."""
    return sh([*AS_EXECUTOR, "--rw", os.getcwd(), "--", "/bin/sh", "-c", cmd],
              env={**os.environ, "PATH": "/opt/box/shims:/usr/bin:/bin"})


def git(*args: str) -> str:
    return sh([*GIT, *args])["output"]


def main() -> None:
    i = get_inputs()
    rounds = max(1, min(int(i.get("max_rounds", 5)), HARD_MAX_ROUNDS))
    t = int(i.get("step_timeout", 900))
    opts = {k: str(i.get(k) or "") for k in ("executor_model", "executor_effort", "reviewer_model", "reviewer_effort")}
    executor, ex_kw = role(EXECUTOR, opts["executor_model"], opts["executor_effort"])  # sai dạng: dừng trước bước đầu
    reviewer, rv_kw = role(REVIEWER, opts["reviewer_model"], opts["reviewer_effort"])
    base = git("rev-parse", "HEAD").strip()
    task = (
        f"OBJECTIVE:\n{i['objective']}\n\n"
        f"ACCEPTANCE CRITERIA (fixed for this run; do not change or reinterpret them):\n{i['criteria']}\n\n"
    )
    log: list[dict] = []

    plan = step(*executor, task + "Do NOT change any file yet. Investigate the repository and reply with a short "
                "implementation plan: files to touch, approach, and how each criterion will be verified.",
                recovery="idempotent", step_id="propose", timeout=t, **ex_kw)
    plan_review = step(*reviewer, task + "The executor proposes the plan below. It is a claim, not a fact: check it "
                       "against the repository yourself.\n---\n" + plan.output + "\n---\n"
                       "Review the PLAN only (nothing is implemented yet): would it meet every criterion?",
                       recovery="idempotent", step_id="review-proposal", timeout=t, **rv_kw)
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
        impl = step(*executor, prompt, recovery="manual", step_id=f"implement-{n}", timeout=t, **ex_kw)
        head = git("rev-parse", "HEAD").strip()
        prompt = task + f"Base commit: {base}\nCurrent HEAD: {head}\n"
        if n > 1:  # ở vòng 1 reviewer không được đọc báo cáo của executor: chỉ có repo
            prompt += ("The executor's reply to your earlier findings follows. These are claims to verify, "
                       "not facts:\n---\n" + impl.output + "\n---\n")
        prompt += ("Inspect the repository yourself: `git log`, `git diff " + base + "..HEAD`, read the changed "
                   "files and tests, run read-only checks. Decide whether every acceptance criterion is met.")
        review = step(*reviewer, prompt, recovery="idempotent", step_id=f"review-{n}", timeout=t, **rv_kw)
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

    checked = check(i["check_cmd"]) if i.get("check_cmd") else None
    head = git("rev-parse", "HEAD").strip()
    if status == "approved" and checked and checked["exit_code"] != 0:
        status = "escalated:check_failed"
    if status == "approved" and head != log[-1]["head"]:
        # Có commit sau lần soát cuối (một tiến trình executor để lại, hoặc chính lệnh kiểm): thứ đang ở HEAD
        # không phải thứ reviewer đã duyệt.
        status = "escalated:head_moved"
    result = {
        "status": status,
        "rounds_used": sum(1 for e in log if e["step"].startswith("review-") and e["step"] != "review-proposal"),
        "max_rounds": rounds,
        "base": base,
        "head": head,
        "commits": git("log", "--oneline", "--no-show-signature", f"{base}..{head}"),
        "diff_stat": git("diff", "--stat", f"{base}..{head}"),
        "worktree_dirty": git("status", "--porcelain"),
        "check": checked,
        "log": log,
        "options": {**opts, "step_timeout": t},  # thứ kịch bản đã yêu cầu CAO mở, để đối chiếu với kế hoạch đã duyệt
    }
    run_id = os.environ.get("CAO_WORKFLOW_RUN_ID", "")
    if re.fullmatch(r"[A-Za-z0-9._-]{1,80}", run_id):  # kết quả cấp run không được CAO ghi sổ: tự lưu
        RESULTS.mkdir(exist_ok=True)
        (RESULTS / f"{run_id}.json").write_text(json.dumps(result, indent=1))
    emit_output(result)


if __name__ == "__main__":
    main()
