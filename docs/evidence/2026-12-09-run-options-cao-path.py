"""Đo: model và mức suy luận có đi qua CAO tới đúng cờ của hai CLI không, và gói thuê bao có gọi được
Opus, Fable không. Chạy trên máy (ngoài hộp), khi hộp CAO đang chạy và không có run nào:

    .venv/bin/python docs/evidence/2026-12-09-run-options-cao-path.py

Mỗi ca mở một phiên CAO trực tiếp (như ask_agent), đọc dòng lệnh và banner trong terminal, rồi đóng phiên.
Ca c, d, e không gửi gì tới model. Ca a, b gửi đúng một câu, cấm dùng công cụ: đó là hai lời gọi thật.
Nếu ca c, d, e đã trượt thì không chạy a, b (không tốn hạn mức cho một thiết kế phải sửa).
"""
import re
import secrets
import sys
import time

from agent_bridge import cao
from agent_bridge.gateway import _ANSI
from agent_bridge.redact import redact

QUESTION = "Reply with exactly the word OK and nothing else. Do not use any tool."
# Bản ghi của CAO là dòng byte thô của terminal: bỏ mã điều khiển thì các lệnh dời con trỏ mất theo, nên banner
# của Claude dính liền ("Opus5.5withhigheffort·ClaudeAPI"). Codex vẽ khung hai lần: lần đầu model là "loading".
CLAUDE = re.compile(r"(Opus|Sonnet|Fable|Haiku)\s*[\d.]+(?:\s*with\s*(\w+?)\s*effort)?\s*·")
CODEX = re.compile(r"model:\s+(?!loading)(\S+)(?: (\w+))?\s+/model")
# ca: (provider, profile, model, hỏi?, cờ phải có trên dòng lệnh, cờ không được có, (model trên banner, mức trên banner))
CASES = {
    "c": ("claude_code", "claude_executor", "sonnet", False, ["--model sonnet"], ["--effort"], ("Sonnet", None)),
    "d": ("codex", "codex_reviewer_xhigh", "gpt-6-astra", False,
          ["--profile reviewer", "--model gpt-6-astra", "model_reasoning_effort"], [], ("gpt-6-astra", "xhigh")),
    "e": ("codex", "codex_reviewer", None, False, ["--profile reviewer"], ["--model", "model_reasoning_effort"],
          ("gpt-6-astra", None)),
    "a": ("claude_code", "claude_executor_high", "opus", True, ["--model opus", "--effort high"], [], ("Opus", "high")),
    "b": ("claude_code", "claude_executor_medium", "fable", True, ["--model fable", "--effort medium"], [],
          ("Fable", "medium")),
}


def clean(text: str) -> str:
    return redact(_ANSI.sub("", text or ""))


def screen(tid: str, mode: str) -> str:
    try:
        return clean(cao.call("GET", f"/terminals/{tid}/output", params={"mode": mode}).get("output", ""))
    except cao.CaoError as e:
        return f"[không đọc được mode={mode}: HTTP {e.status}]"


def one(case: str) -> bool:
    provider, profile, model, ask, need, forbid, banner = CASES[case]
    name = f"probe-{secrets.token_hex(4)}"
    params = {"provider": provider, "agent_profile": profile, "working_directory": "/workspace/poc1", "session_name": name}
    if model:
        params["model"] = model
    print(f"\n=== ca {case}: provider={provider} profile={profile} model={model or '(không truyền)'}")
    ok, tid = False, None
    try:
        tid = cao.call("POST", "/sessions", timeout=150, params=params)["id"]
        pattern, text, found = (CLAUDE if provider == "claude_code" else CODEX), "", None
        for _ in range(30):                                   # banner tới trong vài giây; chờ tối đa 60 giây
            text = screen(tid, "full")
            found = pattern.search(text)
            if found:
                break
            time.sleep(2)
        print("\n".join(line.rstrip() for line in text.splitlines() if line.strip())[:3000])
        checks = {f"dòng lệnh có `{f}`": f in text for f in need}
        checks |= {f"dòng lệnh không có `{f}`": f not in text for f in forbid}
        checks["banner đúng model"] = bool(found) and banner[0] in found.group(1)
        checks[f"banner mức = {banner[1]}"] = bool(found) and found.group(2) == banner[1]
        if ask:
            cao.call("POST", f"/terminals/{tid}/input", params={"message": QUESTION})
            status, reply = "", ""
            for _ in range(60):                               # tối đa 120 giây
                time.sleep(2)
                status = cao.call("GET", f"/terminals/{tid}").get("status")
                if status in ("completed", "error", "waiting_user_answer"):
                    break
            reply = screen(tid, "last")
            print(f"--- trạng thái sau câu hỏi: {status}; câu trả lời (mode=last): {reply.strip()[:300]!r}")
            checks["model trả lời OK"] = reply.strip() == "OK"
        ok = all(checks.values())
        for what, passed in checks.items():
            print(f"[{'ĐẠT' if passed else 'TRƯỢT'}] ca {case}: {what}")
    except (cao.CaoError, OSError) as e:
        print(f"[TRƯỢT] ca {case}: lỗi khi gọi CAO: {clean(str(e))[:300]}")
    finally:
        try:
            cao.call("DELETE", f"/sessions/cao-{name}")
        except (cao.CaoError, OSError) as e:
            print(f"[!] không xoá được phiên cao-{name}: {clean(str(e))[:200]}")
    return ok


if __name__ == "__main__":
    results = {c: one(c) for c in "cde"}
    if all(results.values()):
        results |= {c: one(c) for c in "ab"}
    else:
        print("\nCa c, d hoặc e trượt: không chạy ca a, b.")
    left = [s.get("name") for s in cao.call("GET", "/sessions") if "probe" in str(s.get("name", ""))]
    print(f"\nphiên thử còn lại: {left}")
    print("kết quả:", {c: ("ĐẠT" if r else "TRƯỢT") for c, r in sorted(results.items())})
    sys.exit(0 if all(results.values()) and len(results) == 5 and not left else 1)
