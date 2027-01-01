"""Một lượt hỏi kỹ thuật giữa người làm và người soát của một run `host` (AB-QA2A). Cổng (`hostexec`) gọi module này, luôn
trong khoá chuỗi; nó nối sổ hỏi đáp (`question_router`) với sổ checkpoint (`checkpoint`) và không tự chạy agent nào.

Ranh giới là một lượt ĐÃ KẾT THÚC. Không có gì được gõ vào phiên đang chạy: câu hỏi là đoạn cuối câu trả lời của
`implement-N`, câu trả lời vào lời giao của `implement-(N+1)`, một phiên mới trên đúng worktree đó.

Thứ tự ghi, với lượt hỏi ở `implement-N` (mọi thứ dưới PRIVATE/<chuỗi>.d, hộp không thấy, `finalize.clean` tự xoá):
1. phiên `implement-N` hết, cổng CHỨNG MINH được nhóm tiến trình đã chết và cgroup trống → `record_settled` ghi biên nhận.
   Không chứng minh được (kể cả khi việc quét bị bỏ qua) thì không có biên nhận, và mọi bước sau từ chối. Luật này áp
   cho mọi phiên của run (`pending`): thiếu biên nhận hay lượt hỏi còn dở thì cổng cũng từ chối `snapshot` và `check`, và
   `finish` báo `writer_settled: false`, nên không lượt soát cuối hay kết quả `approved` nào đứng trên phiên đó;
   Nhìn thấy một tệp chưa phải bằng chứng: `cp._replace` hỏng ở fsync thư mục thì tệp mới đã nằm đó mà mất điện vẫn có
   thể mất. Mỗi việc của cổng là một tiến trình, nên không ai nhớ lần hỏng đó: mỗi lần đọc biên nhận hay hai sổ làm bằng
   chứng, `_durable` fsync lại đúng các byte vừa kiểm và đường tới chúng; hỏng thì từ chối (`not_durable`);
2. `ask`: worktree sạch → `qr.create`, `qr.ask` → `cp.create` với đúng hai bước [`advice-N` đọc, `implement-(N+1)` ghi], gốc
   là vân tay vừa hỏi → `qr.settle` → `cp.begin(advice-N)`;
3. `advise`: `cp.complete(advice-N)` (worktree phải y nguyên) → `qr.advise`; trả lại bản đọc từ đĩa;
4. trước phiên `implement-(N+1)`: `qr.consume` → `cp.begin(implement-(N+1))`; phiên hết và có biên nhận → `cp.complete`.

`implement-N` không phải một bước của checkpoint: nó xong trước khi checkpoint mở, và biên nhận là bằng chứng của nó. Vì
vậy không attempt `write` nào bị ngắt, generation giữ nguyên 1, và checkpoint không đòi chấp thuận nào của chủ sở hữu.
Sập giữa hai lần ghi ở `ask`, `advise`: gọi lại y hệt thì đi tiếp từ chỗ đã ghi. Sập ở bước 4: dấu bước của cổng đã đặt
trước, nên bước đó không bao giờ chạy lần hai và chuỗi dừng ở đó.

Khôi phục (AB-QA2B). Run bị ngắt giữa lượt hỏi thì một run MỚI của cùng chuỗi đi tiếp, trên đúng worktree đó, bằng một kế
hoạch chủ sở hữu duyệt như mọi run. `inspect` chỉ đọc và nói lượt hỏi đang ở đâu:
- `pending`: câu hỏi đã lưu, chưa có câu trả lời. Run mới chỉ hỏi lại người soát (`recover` ngắt attempt đọc cũ, mở attempt
  đọc của nó) rồi dừng. Không người làm nào chạy, vì lúc duyệt chưa ai thấy câu trả lời;
- `resolved`: câu trả lời đã lưu, chưa ai nhận. Mã run và mã attempt của người làm nối tiếp được đặt ngay lúc lập kế hoạch,
  nên thứ được duyệt là đúng `linked` (chuỗi, run, attempt, attempt cha, generation, kế hoạch, vân tay, câu trả lời), và
  `authorization` gắn đúng `qr.linked_digest` của nó. Sổ hỏi đáp tự so lại; luật của nó không nới chỗ nào.
Hai generation, hai hàng rào: của sổ hỏi đáp là generation của phiên ĐÃ HỎI (`settled`), không đổi vì phiên đó tự kết thúc;
của checkpoint tăng mỗi lần một attempt ĐỌC bị ngắt. `linked` mang số thứ nhất, `cp.begin` so số thứ hai bằng `expect`.
Bằng chứng ngắt attempt đọc là việc run cũ đã chốt: cổng không nhận gì từ nó nữa. Đó không phải bằng chứng tiến trình đọc đã
chết (nó ở trong hộp, chỉ đọc bản để soát). Run khôi phục để dấu bước và biên nhận ở thư mục của CHUỖI, nên một bước đã có
phiên ở bất kỳ run nào của chuỗi không bao giờ mở lại. Người làm nối tiếp đã có dấu bước thì không khôi phục.

Không bảo đảm: người làm chạy cùng UID nên sửa được mọi tệp ở đây, và tự chuyển được tiến trình sang cgroup khác; đây là
ranh giới tin cậy sẵn có của `host` (docs/threat-model.md). Cổng không biết lời khuyên có thật do Codex viết không: phần
đó do kịch bản trong hộp, vốn đã được tin. Vân tay không gồm tệp bị ignore hay tác động ngoài worktree.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from pathlib import Path

from agent_bridge import checkpoint as cp
from agent_bridge import question_router as qr

EXECUTOR, REVIEWER, SOURCE = "executor", "reviewer", "exec-gate"    # vai do cổng đặt, không bao giờ đọc từ hộp
GENERATION = 1                      # checkpoint của lượt hỏi không bao giờ bị ngắt
RECEIPT_MAX = 4096
_STEP = re.compile(r"implement-([1-9])")
_CLAIMED = re.compile(r"step-(.+)\.claimed")     # dấu bước của cổng (`hostexec._claim_step`)
_RECEIPT = {"version": lambda v: type(v) is int and v == 1, "chain": cp._name, "run_id": cp._name, "step": cp._name,
            "attempt_id": cp._name, "role": lambda v: v == EXECUTOR, "group": lambda v: v == "gone",
            "cgroup": lambda v: v == "empty"}


class AdviceError(Exception):
    """`args[0]` là một mã cố định; không mang đường dẫn hay nội dung."""


# Thứ `inspect` đọc được, và (cộng `linked`) là input `advice_resume` được duyệt của run khôi phục. Chỉ mã và digest.
_FACTS = {"run_id": cp._name, "step": lambda v: isinstance(v, str) and _STEP.fullmatch(v) is not None,
          "state": lambda v: v in ("pending", "resolved"), "question_digest": cp._hash, "answer_digest": cp._maybe(cp._hash),
          "parent_attempt_id": cp._name, "snapshot_digest": cp._hash, "plan_digest": cp._hash, "generation": cp._count(1),
          "questions_hash": cp._hash, "ledger_hash": cp._hash, "closed": cp._hash}
_PIN = _FACTS | {"linked": cp._maybe(lambda v: cp._shape(v, qr._LINKED))}


def enabled(entry: dict) -> bool:
    """Run được duyệt với `advice` và là run đầu của chuỗi (lượt nối tiếp không hỏi), hay run khôi phục lượt hỏi đó: mọi
    phiên người làm của nó cần biên nhận."""
    inputs = entry.get("inputs")
    return isinstance(inputs, dict) and (bool(inputs.get("advice_resume")) or (
        inputs.get("advice") == "true" and entry["run_id"] == entry["chain"]))


def _pin(entry: dict) -> dict | None:
    """Bản ghim đã duyệt của run khôi phục, từ sổ run; None với mọi run khác."""
    raw = (entry.get("inputs") or {}).get("advice_resume")
    if not raw:
        return None
    try:
        pin = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        pin = None
    if not cp._shape(pin, _PIN) or (pin["state"] == "resolved") != (pin["linked"] is not None):
        raise AdviceError("plan_changed")
    return pin


def _asker(entry: dict) -> str:
    """Run đã hỏi: chính nó, hay run mà bản ghim nói tới."""
    pin = _pin(entry)
    return pin["run_id"] if pin else entry["run_id"]


def plan_digest(entry: dict) -> str:
    """Digest của đúng các input mà chủ sở hữu đã duyệt cho run đã hỏi, từ sổ run (run khôi phục: từ bản ghim)."""
    pin = _pin(entry)
    return pin["plan_digest"] if pin else cp.digest(cp._dump(entry["inputs"]))


def _root(priv: Path, entry: dict) -> Path:
    return Path(priv) / f"{entry['chain']}.d"


def _round(entry: dict, step: object) -> int:
    m = _STEP.fullmatch(step) if isinstance(step, str) else None
    rounds = (entry.get("inputs") or {}).get("max_rounds")
    if not enabled(entry):
        raise AdviceError("not_enabled")
    if m is None or type(rounds) is not int or int(m[1]) >= rounds:     # sau lượt hỏi phải còn một lượt làm và soát
        raise AdviceError("wrong_step")
    return int(m[1])


def _snapshot(entry: dict) -> dict:
    host = entry["host"]
    return cp._snapshot({"repos": {n: f"{host['run_dir']}/{n}" for n in host["repos"]}})


# --- bằng chứng: bền thật, và là của phiên đã kết thúc thật ----------------------------------------------------------

def _durable(priv: Path, where: Path, name: str, proof: str) -> None:
    """Chỉ trả về khi tệp `where`/`name` vẫn đúng digest `proof` vừa kiểm và mọi fsync đều thành công: tệp, thư mục của
    nó, rồi từng thư mục cha tới STATE (`priv` là STATE/run/hostexec; cổng tạo chúng mà không fsync). Không ghi lại gì.
    Người gọi giữ khoá chuỗi."""
    try:
        d = os.open(where, cp._DIR | os.O_RDONLY)
        try:
            with open(cp._open(name, os.O_RDONLY | os.O_NONBLOCK, d), "rb") as f:
                cp._plain(f.fileno())
                if cp.digest(f.read(cp.LEDGER_MAX + 1)) != proof:
                    raise AdviceError("not_durable")
                os.fsync(f.fileno())
            os.fsync(d)
        finally:
            os.close(d)
        top = Path(priv).parents[1]
        for p in where.parents:
            d = os.open(p, cp._DIR | os.O_RDONLY)
            try:
                os.fsync(d)
            finally:
                os.close(d)
            if p == top:
                return
    except (OSError, cp.CheckpointError):
        pass
    raise AdviceError("not_durable")


def record_settled(priv: Path, entry: dict, step: str, attempt_id: str) -> str:
    """Ghi biên nhận của một phiên người làm; trả digest của nó. Người gọi (cổng) chỉ gọi khi đã chứng minh được nhóm
    tiến trình của phiên không còn ai và cgroup của unit chỉ còn cổng."""
    raw = cp._dump({"version": 1, "chain": entry["chain"], "run_id": entry["run_id"], "step": step,
                    "attempt_id": attempt_id, "role": EXECUTOR, "group": "gone", "cgroup": "empty"})
    fd = os.open(_root(priv, entry), cp._DIR | os.O_RDONLY)
    try:
        cp._replace(fd, f"settled-{step}.json", raw)
    finally:
        os.close(fd)
    return cp.digest(raw)


def _settled(priv: Path, entry: dict, step: str) -> tuple[dict, str]:
    """(biên nhận, digest) của phiên `step`, đã xác nhận là bền; thiếu, hỏng hay của run khác thì từ chối."""
    try:
        d = os.open(_root(priv, entry), cp._DIR | os.O_RDONLY)
        try:
            fd = cp._open(f"settled-{step}.json", os.O_RDONLY | os.O_NONBLOCK, d)
        finally:
            os.close(d)
        with open(fd, "rb") as f:
            cp._plain(f.fileno())
            raw = f.read(RECEIPT_MAX + 1)
        doc = json.loads(raw)
    except (OSError, ValueError, RecursionError, cp.CheckpointError):
        raise AdviceError("not_settled") from None
    if (not cp._shape(doc, _RECEIPT) or cp._dump(doc) != raw or (doc["chain"], doc["step"]) != (entry["chain"], step)
            or doc["run_id"] not in (entry["run_id"], _asker(entry))):
        raise AdviceError("not_settled")
    _durable(priv, _root(priv, entry), f"settled-{step}.json", cp.digest(raw))
    return doc, cp.digest(raw)


def _not_started(priv: Path, entry: dict, step: str) -> None:
    """Bước nối tiếp đã có phiên (dấu bước của cổng) thì lượt hỏi này đã qua."""
    if os.path.lexists(_root(priv, entry) / f"step-{step}.claimed"):
        raise AdviceError("stale")


# --- hỏi, trả lời ---------------------------------------------------------------------------------------------------

def _message(book: qr.Ledger, r: dict, part: str) -> dict:
    """Biên nhận của câu hỏi hay câu trả lời. Gọi lại y hệt cho ra y hệt: `cursor` là `seq` của sổ ngay sau lần ghi cuối
    của phần đó (câu hỏi: `settle`; trả lời: `advise`), không phải `seq` lúc đọc."""
    o, later = r["origin"], (r["consumed"] is not None) + (part == "question" and r["answer"] is not None)
    out = {"chain": book.doc["chain"], "run_id": o["run_id"], "step": o["step"], "attempt_id": o["attempt_id"],
           "generation": o["generation"], "plan_digest": book.doc["plan_digest"],
           "snapshot_digest": o["snapshot_digest"], "request_id": r["id"], "cursor": book.doc["seq"] - later}
    if part == "question":
        return out | {"message_id": f"{r['id']}.question", "digest": r["digest"]}
    return out | {"message_id": f"{r['id']}.advice", "reply_to": f"{r['id']}.question", "digest": r["answer"]["digest"]}


def _book(root: Path, entry: dict, step: str) -> qr.Ledger:
    """Sổ hỏi đáp của chuỗi, đúng kế hoạch, và chưa có câu hỏi nào của bước khác (một lượt hỏi mỗi chuỗi)."""
    book = qr.load(root, entry["chain"])
    if (book.doc["mode"], book.doc["plan_digest"], book.doc["advice_roles"]) != ("host", plan_digest(entry), [REVIEWER]):
        raise AdviceError("plan_changed")
    if any(r["id"] != f"q-{step}" or r["origin"]["run_id"] != _asker(entry) for r in book.doc["requests"]):
        raise AdviceError("already_asked")
    return book


def _steps(n: int) -> list[dict]:
    return [{"id": f"advice-{n}", "kind": "read"}, {"id": f"implement-{n + 1}", "kind": "write"}]


def _attempt(doc: dict, step: str) -> dict | None:
    """Attempt mới nhất của bước (attempt trước nó, nếu có, đã bị ngắt)."""
    return next((a for a in reversed(doc["attempts"]) if a["step"] == step), None)


def _who(entry: dict, role: str) -> dict:
    i, who = entry["inputs"], "executor" if role == EXECUTOR else "reviewer"
    return {"role": role, "provider": "claude" if role == EXECUTOR else "codex", "provider_version": "unknown",
            "model": i.get(f"{who}_model") or "default", "effort": i.get(f"{who}_effort") or "default"}


def ask(priv: Path, entry: dict, step: object, question: object, export: Callable[[], dict]) -> dict:
    """Ghi câu hỏi của phiên `step` vừa kết thúc và mở bước `advice-N`. `export()` xuất bản để soát (`hostexec.snapshot`).
    Trả {"route": "agent", "question", "receipt", "repos"}, hay {"route": "owner", "question"} khi câu hỏi thuộc chủ sở
    hữu: khi đó không agent nào được hỏi, và run dừng bằng đường `needs_input` sẵn có."""
    n = _round(entry, step)
    if _pin(entry):                     # một lượt hỏi mỗi chuỗi: run khôi phục không hỏi câu mới
        raise AdviceError("not_enabled")
    settled, proof = _settled(priv, entry, step)
    _not_started(priv, entry, f"implement-{n + 1}")
    root, chain, plan = _root(priv, entry), entry["chain"], plan_digest(entry)
    tree = _snapshot(entry)
    if tree["digest"] is None:
        raise AdviceError("tree_unknown")
    if any(r["dirty"] for r in tree["repos"].values()):     # người soát chỉ thấy commit: phần chưa commit thì không hỏi
        raise AdviceError("tree_dirty")
    try:
        qr.create(root, chain, mode="host", plan_digest=plan, advice_roles=[REVIEWER])
    except qr.QuestionError as e:
        if e.code != "exists":
            raise
    _book(root, entry, step)
    qid = f"q-{step}"
    book = qr.ask(root, chain, qid, question, topic="technical", advisor=REVIEWER, origin={
        "run_id": entry["run_id"], "step": step, "attempt_id": settled["attempt_id"], "generation": GENERATION,
        "snapshot_digest": tree["digest"], "role": EXECUTOR, "source": SOURCE})
    r = book.request(qid)
    if r["kind"] != "AGENT_ADVICE":
        return {"route": "owner", "question": r["question"]}
    repos = {name: f"{entry['host']['run_dir']}/{name}" for name in entry["host"]["repos"]}
    try:
        point = cp.create(root, chain, plan_digest=plan, scope=entry["inputs"]["objective"], steps=_steps(n), repos=repos)
    except cp.CheckpointError as e:
        if e.code != "exists":
            raise
        point = cp.load(root, chain)
    doc = point.doc
    if (doc["plan_digest"], doc["steps"], doc["repos"], doc["baseline"]["digest"], doc["generation"]) != (
            plan, _steps(n), repos, tree["digest"], GENERATION):
        raise AdviceError("tree_changed")
    book = qr.settle(root, chain, qid, generation=doc["generation"], snapshot_digest=tree["digest"], evidence={
        "attempt_id": settled["attempt_id"], "run_id": entry["run_id"], "source": SOURCE, "digest": proof})
    if _attempt(doc, f"advice-{n}") is None:
        cp.begin(root, chain, step=f"advice-{n}", attempt_id=f"advice-{n}-{r['digest'][7:23]}", run_id=entry["run_id"],
                 input_hash=r["digest"], plan_digest=plan, expect=(point.seq, point.generation), **_who(entry, REVIEWER))
    rows = export()["repos"]
    if any(rows[name]["head"] != tree["repos"][name]["head"] or rows[name]["uncommitted"] for name in repos):
        raise AdviceError("tree_changed")       # HEAD của worktree không phải đầu nhánh của run
    return {"route": "agent", "question": r["question"], "receipt": _message(book, book.request(qid), "question"),
            "repos": rows}


def advise(priv: Path, entry: dict, step: object, text: object) -> dict:
    """Lưu lời khuyên cho câu hỏi của `step`, chỉ khi worktree chưa đổi từ lúc hỏi; trả lại bản đọc từ đĩa."""
    n = _round(entry, step)
    _not_started(priv, entry, f"implement-{n + 1}")
    root, chain, qid = _root(priv, entry), entry["chain"], f"q-{step}"
    r = _book(root, entry, step).request(qid)
    if r["kind"] != "AGENT_ADVICE" or r["settled"] is None:
        raise AdviceError("wrong_step")
    text = qr._verbatim(text)                   # kiểm trước khi ghi: chữ bị từ chối không đóng bước đọc
    att = _attempt(cp.load(root, chain).doc, f"advice-{n}")
    if att is None or att["run_id"] != entry["run_id"]:     # attempt đọc thuộc run khác
        raise AdviceError("wrong_step")
    evidence = cp.digest(text.encode())
    cp.complete(root, chain, cp.Owner(att["attempt_id"], att["seq"], att["generation"]), evidence)
    qr.advise(root, chain, qid, question_digest=r["digest"], role=REVIEWER, source=SOURCE, evidence=evidence, text=text)
    book = qr.load(root, chain)
    r = book.request(qid)
    return {"advice": r["answer"]["text"], "receipt": _message(book, r, "advice")}


# --- phiên người làm nối tiếp ---------------------------------------------------------------------------------------

def _all_settled(priv: Path, entry: dict) -> None:
    """Mọi phiên đã có dấu bước của run được duyệt với `advice` phải có biên nhận; thiếu một (không chứng minh được phiên
    đã dừng, ghi biên nhận hỏng, cổng chết giữa phiên) thì có thể còn người đang ghi worktree."""
    if not enabled(entry):
        return
    try:
        names = os.listdir(_root(priv, entry))
    except FileNotFoundError:           # chưa phiên nào chạy
        return
    except OSError:
        raise AdviceError("not_settled") from None
    for m in filter(None, map(_CLAIMED.fullmatch, names)):
        _settled(priv, entry, m[1])


def _bound(priv: Path, entry: dict, r: dict, doc: dict) -> None:
    """Hai sổ nói về đúng các phiên có biên nhận: câu hỏi `settled` bằng biên nhận của phiên đã hỏi, và bước nối tiếp
    `completed` bằng biên nhận của chính nó (attempt và digest)."""
    says = {r["origin"]["step"]: r["settled"] and (r["settled"]["attempt_id"], r["settled"]["digest"])}
    says |= {a["step"]: (a["attempt_id"], a["output_hash"]) for a in doc["attempts"]
             if a["status"] == "completed" and _STEP.fullmatch(a["step"])}
    for step, said in says.items():
        receipt, proof = _settled(priv, entry, step)
        if said != (receipt["attempt_id"], proof):
            raise AdviceError("not_settled")


def pending(priv: Path, entry: dict, step: str = "") -> dict | None:
    """Không đổi nội dung nào, chỉ fsync lại thứ nó dựa vào (`_durable`). Cổng gọi trong khoá chuỗi trước mỗi phiên người
    làm (trước khi đặt dấu bước), `snapshot` và `check`, và ở `finish`. Từ chối khi một phiên trước chưa được chứng minh
    là đã dừng, hay bằng chứng chưa được xác nhận là bền. None: chuỗi không có lượt hỏi nào còn dở. Run có bản ghim khôi phục
    thì lượt hỏi chắc chắn đã có: không còn thấy nó là mất bằng chứng (`evidence_lost`), không phải là "chưa từng hỏi", và
    None chỉ khi hai sổ nói đúng attempt `linked` đã duyệt đã làm xong; khi đó phiên `step` chỉ được là một bước
    `implement-k` sau nó, trong số vòng đã duyệt, chưa có biên nhận.
    Có thì phiên `step` phải đúng là `implement-(N+1)` của cùng run và đã có câu trả lời; mọi phiên và mọi việc khác
    (`step` rỗng) bị từ chối."""
    _all_settled(priv, entry)
    root, chain, pin = _root(priv, entry), entry["chain"], _pin(entry)
    if not os.path.lexists(root / chain):
        if pin:
            raise AdviceError("evidence_lost")
        return None
    try:
        book = qr.load(root, chain)
    except qr.QuestionError:
        raise AdviceError("unreadable") from None
    _durable(priv, root / chain, qr._FILE, book.ledger_hash)
    requests = book.doc["requests"]
    r = requests[0] if requests else None
    if r is None or r["kind"] != "AGENT_ADVICE":    # chưa hỏi được, hay thuộc chủ sở hữu: đường needs_input lo
        if pin:
            raise AdviceError("evidence_lost")
        return None
    point = cp.load(root, chain)
    _durable(priv, root / chain, cp._LEDGER, point.ledger_hash)
    doc = point.doc
    done = {a["step"] for a in doc["attempts"] if a["status"] == "completed"}
    left = [s["id"] for s in doc["steps"] if s["id"] not in done]
    if left and (left != [step] or r["origin"]["run_id"] != _asker(entry) or r["status"] != "resolved" or r["consumed"]
                 or (pin is not None and pin["state"] != "resolved")):
        raise AdviceError("advice_open")
    if left and pin:                    # trước khi đặt dấu bước: đúng hai sổ và worktree đã được duyệt
        if (book.ledger_hash, point.ledger_hash) != (pin["questions_hash"], pin["ledger_hash"]):
            raise AdviceError("stale")
        if _snapshot(entry)["digest"] != pin["snapshot_digest"]:
            raise AdviceError("tree_changed")
    if pin and not left:
        if not r["consumed"] or r["consumed"]["linked"] != pin["linked"]:
            raise AdviceError("stale")          # người làm đã xong không phải attempt được duyệt
        if step:    # không dựa vào dấu bước: nó có thể đã mất. Chỉ người làm sau attempt nối tiếp, chưa có biên nhận
            n, rounds = int(pin["step"][-1]), entry["inputs"].get("max_rounds")
            later = [f"implement-{i}" for i in range(n + 1, rounds + 1)] if type(rounds) is int else []
            if step not in later:               # `propose`, `implement-1..N`, hay ngoài số vòng đã duyệt
                raise AdviceError("wrong_step")
            if step in done or os.path.lexists(root / f"settled-{step}.json"):
                raise AdviceError("writer_claimed")
    if enabled(entry):                  # run nối tiếp không có biên nhận của run đầu trong tay
        _bound(priv, entry, r, doc)
    return r if left else None


def resume(priv: Path, entry: dict, step: str, r: dict, attempt_id: str) -> cp.Owner:
    """Trao câu trả lời cho đúng phiên này rồi ghi rằng nó bắt đầu. Worktree khác lúc hỏi thì từ chối. Run khôi phục: phiên
    này phải đúng là `linked` đã duyệt, và chấp thuận là bản gateway ghi vào sổ run khi tiêu lượt duyệt đó."""
    root, chain, plan = _root(priv, entry), entry["chain"], plan_digest(entry)
    tree, point = _snapshot(entry)["digest"], cp.load(root, chain)
    if tree is None:
        raise AdviceError("tree_unknown")
    linked = {"chain": chain, "run_id": entry["run_id"], "attempt_id": attempt_id,
              "parent_attempt_id": r["origin"]["attempt_id"], "generation": r["settled"]["generation"], "plan_digest": plan,
              "snapshot_digest": tree, "answer_digest": r["answer"]["digest"]}
    pin = _pin(entry)
    if pin and linked != pin["linked"]:
        raise AdviceError("tree_changed" if tree != pin["snapshot_digest"] else "stale")
    qr.consume(root, chain, r["id"], linked=linked,
               authorization=entry["host"].get("advice_authorization") if pin else None)
    return cp.begin(root, chain, step=step, attempt_id=attempt_id, run_id=entry["run_id"],
                    input_hash=r["answer"]["digest"], plan_digest=plan, expect=(point.seq, point.generation),
                    **_who(entry, EXECUTOR)).owner


def complete(priv: Path, entry: dict, owner: cp.Owner, proof: str) -> None:
    """Phiên nối tiếp đã kết thúc và có biên nhận `proof`."""
    cp.complete(_root(priv, entry), entry["chain"], owner, proof)


# --- khôi phục một lượt hỏi bị ngắt (AB-QA2B) ------------------------------------------------------------------------

def open_turn(priv: Path, entry: dict) -> bool:
    """Chuỗi có một lượt hỏi kỹ thuật chưa ai đi tiếp (hay sổ không đọc được): `finalize` không gỡ worktree của nó."""
    root = _root(priv, entry)
    if not os.path.lexists(root / entry["chain"]):
        return False
    try:
        return any(r["kind"] == "AGENT_ADVICE" and qr._is_open(r) for r in qr.load(root, entry["chain"]).doc["requests"])
    except qr.QuestionError:
        return True


def _closed(rows: list[dict], run_id: str) -> str:
    """Digest của việc run `run_id` đã chốt, theo sổ run: từ lúc đó cổng không nhận gì từ nó."""
    row = next((r for r in rows if r["run_id"] == run_id), None)
    if row is None or row["host"].get("finalized_at") is None:
        raise AdviceError("not_closed")
    return cp.digest(cp._dump({"run_id": run_id, "finalized_at": row["host"]["finalized_at"]}))


def inspect(priv: Path, rows: list[dict]) -> tuple[dict, str, str | None]:
    """(bản ghim chưa có `linked`, câu hỏi, câu trả lời hay None) của lượt hỏi bị ngắt, hay `AdviceError` với mã nói vì sao
    không khôi phục được. `rows`: mọi dòng sổ run của chuỗi, theo giờ nộp. Người gọi giữ khoá chuỗi. Không đổi nội dung
    nào; chỉ fsync lại thứ nó dựa vào."""
    try:
        return _inspect(priv, rows)
    except (cp.CheckpointError, qr.QuestionError) as e:
        raise AdviceError(e.code) from None


def _inspect(priv: Path, rows: list[dict]) -> tuple[dict, str, str | None]:
    first = rows[0]
    if any(r["host"].get("final") is None for r in rows):
        raise AdviceError("not_closed")
    if first["run_id"] != first["chain"] or _pin(first) or not enabled(first):
        raise AdviceError("not_enabled")
    root, chain = _root(priv, first), first["chain"]
    none = "evidence_lost" if any(map(_pin, rows)) else "no_question"      # đã từng ghim được thì đã từng có
    if not os.path.lexists(root / chain / qr._FILE):
        raise AdviceError(none)
    book = qr.load(root, chain)
    _durable(priv, root / chain, qr._FILE, book.ledger_hash)
    r = book.doc["requests"][0] if book.doc["requests"] else None
    if r is None or r["kind"] != "AGENT_ADVICE":
        raise AdviceError(none)
    if r["consumed"]:
        raise AdviceError("writer_claimed")
    step = r["origin"]["step"]
    n = _round(first, step)
    _book(root, first, step)
    if os.path.lexists(root / f"step-implement-{n + 1}.claimed"):
        raise AdviceError("writer_claimed")
    if any(_pin(x) is None for x in rows[1:]):      # một lượt nối tiếp thường đã làm việc trên worktree này
        raise AdviceError("other_continuation")
    if r["settled"] is None or not os.path.lexists(root / chain / cp._LEDGER):
        raise AdviceError("question_incomplete")
    _all_settled(priv, first)
    point = cp.load(root, chain)
    _durable(priv, root / chain, cp._LEDGER, point.ledger_hash)
    doc, repos = point.doc, {x: f"{first['host']['run_dir']}/{x}" for x in first["host"]["repos"]}
    tree = r["settled"]["snapshot_digest"]
    if (doc["plan_digest"], doc["steps"], doc["repos"], doc["baseline"]["digest"]) != (
            book.doc["plan_digest"], _steps(n), repos, tree):
        raise AdviceError("plan_changed")
    if _attempt(doc, f"implement-{n + 1}"):
        raise AdviceError("writer_claimed")
    _bound(priv, first, r, doc)
    att = _attempt(doc, f"advice-{n}")
    done = att is not None and att["status"] == "completed"
    if done != (r["status"] == "resolved") or r["status"] not in ("waiting", "resolved") or (
            done and att["output_hash"] != r["answer"]["evidence"]):        # sập giữa hai sổ: chữ trả lời đã mất
        raise AdviceError("advice_incomplete")
    now = _snapshot(first)["digest"]
    if now != tree:
        raise AdviceError("tree_unknown" if now is None else "tree_changed")
    return {"run_id": first["run_id"], "step": step, "state": "resolved" if done else "pending",
            "question_digest": r["digest"], "answer_digest": r["answer"]["digest"] if done else None,
            "parent_attempt_id": r["origin"]["attempt_id"], "snapshot_digest": tree, "plan_digest": book.doc["plan_digest"],
            "generation": point.generation, "questions_hash": book.ledger_hash, "ledger_hash": point.ledger_hash,
            "closed": _closed(rows, att["run_id"] if att else first["run_id"])
            }, r["question"], r["answer"]["text"] if done else None


def pinned(facts: dict, chain: str, run_id: str, token: str) -> dict:
    """Bản ghim đưa cho chủ sở hữu duyệt. `resolved`: attempt nối tiếp là đúng `run_id` và một mã đặt sẵn từ `token`."""
    linked = None
    if facts["state"] == "resolved":
        linked = {"chain": chain, "run_id": run_id, "attempt_id": f"implement-{int(facts['step'][-1]) + 1}-{token}",
                  "parent_attempt_id": facts["parent_attempt_id"], "generation": GENERATION,
                  "plan_digest": facts["plan_digest"], "snapshot_digest": facts["snapshot_digest"],
                  "answer_digest": facts["answer_digest"]}
    return {**facts, "linked": linked}


def authorization(pin: dict, plan_ref: str, via: object) -> dict | None:
    """Bản ghi chấp thuận `continue` của đúng `linked` trong kế hoạch vừa được duyệt qua `via`; None khi kế hoạch không cho
    người làm nào chạy (`pending`)."""
    if via not in qr.OWNER_SOURCES:
        raise AdviceError("approval_unknown")
    return None if pin["linked"] is None else {
        "authorization_id": plan_ref, "source": via, "question_digest": pin["question_digest"], "action": "continue",
        "content_digest": qr.linked_digest(pin["linked"])}


def attempt_id(entry: dict, step: str) -> str | None:
    """Mã attempt đã duyệt cho phiên nối tiếp của run khôi phục; None với mọi phiên khác."""
    linked = (_pin(entry) or {}).get("linked")
    return linked["attempt_id"] if linked and step == f"implement-{int(_pin(entry)['step'][-1]) + 1}" else None


def recover(priv: Path, entry: dict, step: object, export: Callable[[], dict]) -> dict:
    """Việc đầu tiên của run khôi phục, đúng bản ghim đã duyệt. `resolved`: trả câu trả lời đã lưu, không ghi gì.
    `pending`: ngắt attempt đọc của run cũ, mở attempt đọc của run này, và xuất bản để soát. Hai sổ khác bản ghim thì từ
    chối, nên lời gọi thứ hai, hay một run khôi phục khác, không ngắt được attempt đang đọc."""
    pin, n = _pin(entry), _round(entry, step)
    if pin is None or step != pin["step"]:
        raise AdviceError("wrong_step")
    _all_settled(priv, entry)
    _not_started(priv, entry, f"implement-{n + 1}")
    root, chain = _root(priv, entry), entry["chain"]
    book, point, tree = _book(root, entry, step), cp.load(root, chain), _snapshot(entry)
    if (book.ledger_hash, point.ledger_hash) != (pin["questions_hash"], pin["ledger_hash"]):
        raise AdviceError("stale")
    _durable(priv, root / chain, qr._FILE, book.ledger_hash)
    _durable(priv, root / chain, cp._LEDGER, point.ledger_hash)
    if tree["digest"] != pin["snapshot_digest"]:
        raise AdviceError("tree_changed")
    r = book.request(f"q-{step}")
    out = {"state": pin["state"], "question": r["question"], "receipts": [_message(book, r, "question")]}
    if pin["state"] == "resolved":
        return out | {"advice": r["answer"]["text"], "receipts": [*out["receipts"], _message(book, r, "advice")]}
    rows = export()["repos"]            # trước khi đổi sổ: không xuất được thì lượt hỏi còn nguyên
    if any(rows[name]["head"] != repo["head"] or rows[name]["uncommitted"] for name, repo in tree["repos"].items()):
        raise AdviceError("tree_changed")
    old = _attempt(point.doc, f"advice-{n}")
    if old and old["status"] == "started":
        point = cp.interrupt(root, chain, attempt_id=old["attempt_id"], expect=(point.seq, point.generation), evidence={
            "attempt_id": old["attempt_id"], "run_id": old["run_id"], "source": "run-book", "digest": pin["closed"]})
    cp.begin(root, chain, step=f"advice-{n}", attempt_id=f"advice-{n}-{cp.digest(entry['run_id'].encode())[7:23]}",
             run_id=entry["run_id"], input_hash=r["digest"], plan_digest=pin["plan_digest"],
             expect=(point.seq, point.generation), **_who(entry, REVIEWER))
    return out | {"repos": rows}
