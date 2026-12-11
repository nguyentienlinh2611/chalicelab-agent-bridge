"""Đo chặng 1 trên workspace poc1, hai pha, cần Linh duyệt ở giữa. KHÔNG chạy khi chưa hỏi Linh.

    uv run python docs/evidence/2026-12-10-stage1-probe.py submit     # pha 1: nộp, nhận 403, ghi tệp chờ duyệt
    (Linh chạy lệnh duyệt in ra ở pha 1 và gõ duyet)
    uv run python docs/evidence/2026-12-10-stage1-probe.py measure [run_id]  # pha 2: nộp lại (hoặc theo run_id), đợi, đo, in khối Markdown

THỨ TỰ BẮT BUỘC: chạy cả hai pha trên bản đang chạy dịch vụ (chép tệp này vào cùng đường dẫn trong bản đó rồi chạy
từ thư mục của bản đó), TRƯỚC khi đưa mã của nhánh chặng 1 lên, và Linh duyệt bằng lệnh `approve` CŨ ở terminal.
Script ghi tệp chờ duyệt theo khuôn phẳng của bản cũ; lệnh `approve` (và `pending`) của chặng 1 coi tệp đó là hỏng và
xoá nó, nên lượt duyệt mất và phải nộp lại từ đầu (mà nộp lại trên mã mới vẫn gặp đúng chuyện đó).

Chỉ nói chuyện với CAO qua agent_bridge.cao.call. Không in nguyên câu trả lời của agent, không in bí mật:
mọi chữ lấy từ CAO đi qua redact, và chỉ in những thứ sau: dạng màn hình của bước propose, kết quả so khớp câu hỏi,
trạng thái run/bước, trường error của bước, số hàng bản ghi, 5 hàng cuối bản ghi, thời gian sống của terminal.
"""
from __future__ import annotations

import json
import re
import sys
import time
import unicodedata
from datetime import datetime

from agent_bridge import cao, gateway, options
from agent_bridge.redact import redact

WORKSPACE = "poc1"
QUESTION = ("Nên giữ tên hàm cũ `parse` hay đổi thành `parse_line`? Việc này đổi cả API công khai. " * 10).strip()
OBJECTIVE = (
    "This is a transport test of the bridge, not a coding task. (1) When you are asked for a plan, reply with one "
    "short sentence, then end your reply with one final paragraph that is exactly the text between the markers, "
    f"with no blank line inside it: <<<NEEDS_INPUT: {QUESTION}>>> (2) When you are asked to implement, first run "
    "the shell command `sleep 400` and wait for it before doing anything else.")
CRITERIA = "Follow the two instructions above. Change no file."
STEP_TIMEOUT = 120

# --- chép từ Task 3 (một dòng đổi: hàng `│` của dạng khung coi như khoảng trắng) ---
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
ASK = re.compile(r"^\W*NEEDS_INPUT:\s*(\S.*)$")
RULE = re.compile(r"^[─━═-]{20,}$")
WORD = re.compile(r"\w")
CHROME_TEXT_ROWS = 2
QUESTION_MAX = 1000


def normalise(s: str) -> str:
    s = unicodedata.normalize("NFC", " ".join((s or "").split()))
    s = "".join(c for c in s if c.isprintable())
    return s[:QUESTION_MAX].rstrip() + " [cut]" if len(s) > QUESTION_MAX else s


def question(text: str | None) -> str | None:
    rows = [ANSI.sub("", r).replace("│", " ").strip() for r in (text or "").split("\n")]
    hits = [k for k, r in enumerate(rows) if ASK.match(r)]
    if not hits:
        return None
    k = j = hits[-1]
    while j < len(rows) and WORD.search(rows[j]):
        j += 1
    after = rows[j:]
    tail = [r for r in after if WORD.search(r)]
    if tail and not (len(tail) <= CHROME_TEXT_ROWS and any(RULE.match(r) for r in after)):
        return None
    return normalise(" ".join([ASK.match(rows[k]).group(1), *rows[k + 1:j]]))
# --- hết phần chép ---


POLL = 15  # giây giữa hai lần hỏi terminal: sai số của phép đo
STEP_ID = re.compile(r"propose|review-proposal|(?:implement|review)-[0-9]{1,2}")  # kiểm trước khi thành một phần của URL
TIMED_OUT = re.compile(r"timed?[ _-]?out", re.I)


def timed_out_step(run: dict) -> tuple[str, str]:
    """(bước hết hạn, cách tìm ra). Với 120 giây mỗi bước, bước hết hạn trước có thể là `review-proposal` hay bước
    khác, không chỉ `implement-1`: lấy bước đầu tiên mà trạng thái hoặc trường error trong bản ghi run của CAO nói hết
    hạn; không bước nào nói thế thì mới dùng `implement-1`."""
    for s in run.get("steps") or []:
        sid = str(s.get("id") or "")
        if STEP_ID.fullmatch(sid) and TIMED_OUT.search(f"{s.get('state') or ''} {s.get('error') or ''}"):
            return sid, "trạng thái hoặc trường error của bước nói hết hạn"
    return "implement-1", "không bước nào có trạng thái hay trường error nói hết hạn; dùng mặc định `implement-1`"


def lifetime_line(finished_at: str | None, first_poll: float | None, gone_at: float | None) -> str:
    """Thời gian terminal sống kể từ `finished_at` của run, đúng mốc `gateway._cooldown` tính khoảng nghỉ."""
    try:
        end = datetime.fromisoformat(finished_at or "")
    except (TypeError, ValueError):
        return "- Run không có giờ kết thúc đọc được: không đo được so với COOLDOWN_SECONDS."
    if not end.tzinfo or first_poll is None:
        return "- Run không có giờ kết thúc đọc được: không đo được so với COOLDOWN_SECONDS."
    limit = f"COOLDOWN_SECONDS = {options.COOLDOWN_SECONDS}"
    if gone_at is None:
        return f"- Còn sống {time.time() - end.timestamp():.0f} giây sau khi run kết thúc, chưa thấy 404 (so với {limit})."
    if gone_at == first_poll:
        return (f"- Terminal đã mất ngay lần hỏi đầu: sống không quá {gone_at - end.timestamp():.0f} giây sau khi run "
                f"kết thúc (cận trên, không phải số đo; so với {limit}).")
    return (f"- Terminal mất (404) sau {gone_at - end.timestamp():.0f} giây kể từ khi run kết thúc, "
            f"sai số {POLL} giây (so với {limit}).")


def shape(text: str) -> str:
    lines = text.split("\n")
    return "thô" if "\x1b" in text else "khung" if any(l.strip() == "│" for l in lines) else "sạch"


def inputs() -> dict:
    cfg = gateway._config().get(WORKSPACE) or {}
    opts = gateway._options(WORKSPACE, cfg, executor_model="", executor_effort="", reviewer_model="",
                            reviewer_effort="", step_timeout_seconds=STEP_TIMEOUT)
    return {"objective": OBJECTIVE, "criteria": CRITERIA, "check_cmd": cfg.get("check_cmd", ""), "max_rounds": 1, **opts}


def submit(inp: dict, run_id: str) -> None:
    cao.call("POST", "/workflows/runs:submit", body={
        "name_or_path": gateway.WORKFLOW, "inputs": inp, "run_id": run_id, "working_directory": f"/workspace/{WORKSPACE}"})


def phase_submit() -> int:
    runs = cao.call("GET", "/workflows/runs")
    busy = [r.get("run_id") for r in runs if r.get("state") == "running"]
    if busy:
        print(f"Đang có run chạy ({busy[0]}); đợi nó xong rồi chạy lại.", file=sys.stderr)
        return 1
    inp = inputs()
    run_id = f"wf-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-probe"
    try:
        submit(inp, run_id)
    except cao.CaoError as e:
        plan = gateway.PLAN.search(json.dumps(e.body)) if e.status == 403 else None
        if not plan:
            raise
        gateway.PENDING.mkdir(parents=True, exist_ok=True)  # đúng khuôn tệp chờ duyệt hiện tại (phẳng)
        ref = plan.group()[8:24]
        (gateway.PENDING / (ref + ".json")).write_text(json.dumps(
            {"plan_id": plan.group(), "workspace": WORKSPACE, "requested_at": time.strftime("%Y-%m-%d %H:%M:%S %z"),
             **inp}, ensure_ascii=False, indent=1))
        print(f"Kế hoạch đang chờ duyệt, mã {ref}. Linh chạy:\n  python -m agent_bridge.gateway approve {ref}\n"
              "rồi gõ duyet. Sau đó chạy lại script này với đối số 'measure'.")
        return 0
    print(f"Kế hoạch đã được duyệt từ trước, run {run_id} đã bắt đầu. Chạy: measure {run_id}")
    return 0


def phase_measure(run_id: str = "") -> int:
    if not run_id:  # sau khi Linh duyệt: nộp lại đúng các tham số cũ
        run_id = f"wf-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-probe"
        try:
            submit(inputs(), run_id)
        except cao.CaoError as e:
            print(redact(str(e))[:300], file=sys.stderr)
            print("Nộp lại không được (chưa duyệt, hoặc đang có run khác). Không đo.", file=sys.stderr)
            return 1
    elif not re.fullmatch(r"wf-[0-9]{8}-[0-9]{6}-probe", run_id):
        print("Mã run không đúng dạng.", file=sys.stderr)
        return 1
    print(f"Run {run_id} đang chạy; đợi tối đa 20 phút.")
    deadline, run = time.time() + 1200, {}
    while time.time() < deadline:
        time.sleep(10)
        run = cao.call("GET", f"/workflows/runs/{run_id}")
        if run.get("state") != "running":
            break
    steps = {s.get("id"): s for s in run.get("steps") or []}
    out = ["", "### Kết quả chạy đo (Bước 3)", "", f"- Run: `{run_id[-9:]}`, trạng thái: `{redact(str(run.get('state')))}`"]
    prop = steps.get("propose") or {}
    text = (prop.get("result") or {}).get("text") or ""
    got = question(text)
    out += ["", "**1. Bước `propose`**",
            f"- Dạng màn hình: {shape(text) if text else 'không có chữ'} ({len(text.split(chr(10)))} hàng, "
            f"bề rộng lớn nhất {max((len(l) for l in text.split(chr(10))), default=0)})",
            f"- `question()` trả đúng `normalise(QUESTION)`: {'có' if got == normalise(QUESTION) else 'KHÔNG'}"
            + ("" if got is not None else " (trả None)")]
    sid, how = timed_out_step(run)
    imp = steps.get(sid) or {}
    err = redact(str(imp.get("error") or ""))[:300]
    out += ["", f"**2. Bước `{sid}` hết hạn**", f"- Bước đã đọc: `{sid}` ({how})",
            f"- Trạng thái bước: `{redact(str(imp.get('state')))}`", f"- Trường error: `{err}`"]
    try:
        tr = cao.call("GET", f"/workflows/runs/{run_id}/steps/{sid}/transcript")
        rows = [r for r in (tr.get("text") or "").split("\n") if r.strip()] if isinstance(tr, dict) else []
        out += [f"- Bản ghi: {len(rows)} hàng có chữ; 5 hàng cuối (đã qua redact):", "", "```"]
        out += [redact(ANSI.sub("", r))[:200] for r in rows[-5:]] + ["```"]
    except cao.CaoError as e:
        out += [f"- Bản ghi: không đọc được ({e.status})"]
    m = re.search(r'"terminal_id"\s*:\s*"([0-9a-f]{1,32})"', json.dumps(imp)) or re.search(r"terminal_id\W+([0-9a-f]{1,32})", err)
    out += ["", "**3. Terminal của bước hết hạn**"]
    if not m:
        out += ["- Không tìm thấy terminal_id trong bước (chưa đo)."]
    else:
        tid, t0, first, gone = m.group(1), time.time(), None, None
        while time.time() - t0 < 600:
            now = time.time()
            first = first if first is not None else now
            try:
                cao.call("GET", f"/terminals/{tid}")
            except cao.CaoError as e:
                if e.status == 404:
                    gone = now
                    break
            time.sleep(POLL)
        out += [lifetime_line(run.get("finished_at"), first, gone)]
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "submit":
        sys.exit(phase_submit())
    if mode == "measure":
        sys.exit(phase_measure(sys.argv[2] if len(sys.argv) > 2 else ""))
    print(__doc__)
    sys.exit(2)
