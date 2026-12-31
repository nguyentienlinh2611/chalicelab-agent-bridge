"""Sổ hỏi đáp bền vững của một chuỗi (AB-QA1): ai được hỏi, ai đã trả lời, ai đã duyệt, và ai được đi tiếp. Chỉ là thư
viện, chạy hoàn toàn trên máy: nó không gọi CAO, không chạy công cụ nào, không đọc hay ghi repo nào. Người gọi duy nhất
là `advisory.py` (AB-QA2A, cổng của run `host`), và chỉ cho AGENT_ADVICE.

<root>/<chain>/questions.json là nguồn sự thật duy nhất, ngoài mọi checkout; cùng cách để tệp và khoá như checkpoint.py
(hai sổ dùng chung được một `root`). Mỗi lần đọc và trước mỗi lần ghi, `_consistent` áp lại mọi luật lên cả sổ.

Ba loại yêu cầu, ba đường trả lời không thay nhau được:
- AGENT_ADVICE  chỉ khi người gọi nói rõ `topic="technical"` và một vai kế hoạch cho phép; `advise` ghi vai agent đó;
- OWNER_INPUT   mọi thứ còn lại, kể cả khi mơ hồ; `owner_decide(action="answer")`;
- PLAN_APPROVAL chỉ qua `open_plan`; `owner_decide(action="approve")` cho đúng digest của bản đề xuất mới nhất.
Chữ của agent chỉ là dữ liệu: nó không bao giờ chọn loại, vai hay quyền. Phép dò chữ duy nhất (`_OWNER_WORDS`) chỉ đẩy
một câu hỏi về phía chủ sở hữu, không bao giờ kéo đi.

Một câu hỏi: waiting → resolved | rejected | expired. `settle` ghi bằng chứng tiến trình đã hỏi đã dừng; chỉ từ đó mới
trả lại compute được, còn worktree và mọi rào chắn vẫn giữ. `consume` mở đúng một attempt nối tiếp cho một câu trả lời.

Lượt hỏi đã tự kết thúc (không bị ngắt) thì checkpoint không tăng generation. Chỉ với AGENT_ADVICE: `settle` nhận đúng
generation đã hỏi khi worktree vẫn đúng như lúc hỏi, và `consume` không cần chấp thuận khi attempt nối tiếp thuộc cùng
run (kế hoạch của run đó đã được duyệt). OWNER_INPUT và PLAN_APPROVAL luôn cần generation mới và chấp thuận.

Không bảo đảm: thư viện không xác thực ai. Vai, nguồn, bản ghi chấp thuận và bằng chứng dừng là do người gọi tin cậy
đưa; ở đây chỉ kiểm hình dạng và việc chúng gắn đúng câu hỏi, nội dung và attempt. `consume` không tự khởi chạy gì và
không tự chụp worktree: cổng cuối vẫn là `checkpoint.begin`. Phép che bí mật nhận dạng theo mẫu.

Chữ của `QuestionError` là câu tiếng Anh cố định, không mang đường dẫn hay nội dung; `code` để người gọi rẽ nhánh.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import time
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from agent_bridge import checkpoint as cp       # chỉ dùng phép để tệp an toàn và phép kiểm hình dạng
from agent_bridge import ledger as commands     # chỉ dùng phép nhận ra chuỗi giống khoá
from agent_bridge import runs
from agent_bridge.redact import redact

VERSION = 1
LEDGER_MAX = 4_000_000          # byte
RESERVE = 500_000               # byte chỉ dành cho câu trả lời, settle, consume: câu hỏi và đề xuất không lấn vào
RAW_MAX = 32_000                # ký tự câu hỏi nhận vào, trước khi che và cắt
TEXT_MAX = runs.QUESTION_MAX    # ký tự một câu hỏi, câu trả lời hay góp ý, như đường needs_input hiện nay
PLAN_MAX = 20_000               # ký tự một bản đề xuất
REQUESTS_MAX, REVISIONS_MAX, FEEDBACK_MAX = 100, 20, 10
_FILE = "questions.json"

OWNER_SOURCES = ("telegram", "terminal")        # hai đường duyệt hiện có
OWNER_TOPICS = ("user", "requirements", "scope", "permission", "cost", "merge", "deploy")
_REASONS = {"AGENT_ADVICE": ("technical",), "OWNER_INPUT": (*OWNER_TOPICS, "unclear", "text"),
            "PLAN_APPROVAL": ("plan",)}
_ACTIONS = {"AGENT_ADVICE": ("advice", "reject"), "OWNER_INPUT": ("answer", "reject"),
            "PLAN_APPROVAL": ("approve", "reject")}

_MESSAGES = {
    "invalid": "a name, digest, time, text or field is not valid",
    "missing": "there is no question ledger for this chain",
    "exists": "this chain already has a question ledger; it was left as it is",
    "malformed": "the question ledger is not valid; it was left as it is",
    "unknown_version": "the question ledger has a version this code does not know",
    "too_large": "the question ledger is, or would be, over its size limit; nothing was written",
    "too_many": "the limit of questions, revisions or feedback is reached",
    "unsafe_path": "the ledger directory or a file in it is missing, a link, not a plain file, not private to this "
                   "user, or inside a git checkout",
    "io": "reading or writing the ledger failed; it is the old or the new one, never a mix: repeat the same call",
    "sensitive": "the text seems to carry a secret; it was not stored",
    "unknown_question": "this chain has no such question",
    "question_conflict": "this question id already belongs to a different question",
    "open_request": "this chain already has a question that is waiting or whose answer was not used yet",
    "wrong_role": "this role may not do that for this question",
    "owner_only": "only the owner answers this question",
    "wrong_action": "this kind of question does not take that action",
    "stale": "the question, attempt or generation is not the current one",
    "stale_revision": "this is not the latest revision of the plan",
    "not_waiting": "the question is no longer waiting",
    "expired": "the question expired",
    "rejected": "the owner rejected the question",
    "not_due": "the question has not reached an expiry time",
    "answer_conflict": "the question has a different answer",
    "authorization_required": "a complete authorization record from the owner's approval path is needed",
    "authorization_mismatch": "the authorization is for another question, action or content",
    "authorization_used": "the authorization was already used for something else",
    "bad_evidence": "the termination evidence is not valid or not for the attempt that asked",
    "settle_conflict": "the attempt was already recorded as ended with other facts",
    "not_resolved": "the question has no answer yet",
    "not_settled": "the attempt that asked is not recorded as ended",
    "consumed": "the answer was already used by another attempt",
    "wrong_chain": "the linked attempt belongs to another chain",
    "plan_changed": "the linked attempt runs under another plan",
    "snapshot_changed": "the worktree is not in the state recorded when the attempt ended",
    "attempt_reused": "the linked attempt id was already used in this chain",
    "abandoned": "a newer chain abandoned this one",
    "host_keeps_questions": "a host chain is never abandoned by another chain",
}


class QuestionError(Exception):
    def __init__(self, code: str):
        super().__init__(_MESSAGES[code])
        self.code = code


@dataclass(frozen=True)
class Ledger:
    doc: dict
    ledger_hash: str
    changed: bool = False           # False: chỉ đọc, hay lời gọi trùng y hệt một lần đã ghi

    def request(self, question_id: str) -> dict:
        return _find(self.doc, question_id)


# --- chữ ------------------------------------------------------------------------------------------------------------

_WORDS = (r"passw(?:or)?d|pwd|passphrase|secret|token(?!s)|api[-_]?key|access[-_]?key|private[-_]?key|credential|"
          r"cookie|authorization")
_NAMED = re.compile(r"(?i)((?:(?<![\w-])(?=[\w-]*?(?:" + _WORDS + r"))[\w-]++|mật khẩu|mat khau)[\"'\]\\]{0,4}\s*[:=]\s*)"
                    r"(?:(?:basic|token|bearer|digest)\s+)?(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|\S+)")
_FLAG = re.compile(r"(?i)((?<!\S)--(?=[\w-]*?(?:" + _WORDS + r"))[\w-]++\s+)(?![-<>|;&])\S+")
_BEARER = re.compile(r"(?i)((?<![\w-])bearer\s+)[^\s\"'*]+")
_USER = re.compile(r"((?<!\S)(?:-u\s*|--user[=\s]\s*))[^\s:]+:\S+")
_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _unnamed(m: re.Match) -> str:
    """Luật chuỗi trộn chữ và số của sổ lệnh, trừ SHA và tên ghép từ các mảnh ngắn (mã run): câu trả lời hay nói tới
    chúng, và ở đó che là mất nghĩa hay từ chối oan."""
    run = m[0]
    return run if _SHA.fullmatch(run) or ("/" not in run and commands._word_like(run)) else commands._generic(m)


def _mask(text: str) -> str:
    """Che bí mật. Hẹp hơn `ledger.mask_assignments`: luật tên của nó che cả `design: A or B` (có chữ `sig`)."""
    text = redact(text)
    for pattern in (_NAMED, _FLAG, _BEARER, _USER):
        text = pattern.sub(r"\1" + commands.MASK, text)
    return commands._RUN.sub(_unnamed, text)


def _visible(text: str) -> str:
    """Bỏ ký tự ẩn: một bí mật hay một từ bị chen ký tự không độ rộng hiện lại nguyên vẹn, trước mọi phép dò."""
    return unicodedata.normalize("NFC", "".join(c for c in text if c.isprintable() or c.isspace()))


def _is_question(v: object) -> bool:
    return (isinstance(v, str) and 0 < len(v) <= TEXT_MAX + len(" [cut]") and v.isprintable() and _mask(v) == v)


def _question(raw: object) -> str:
    """Câu hỏi của agent, để đưa ra cho người trả lời: che rồi mới cắt. Che chứ không từ chối, để câu hỏi không mất."""
    if not isinstance(raw, str) or len(raw) > RAW_MAX:
        raise QuestionError("invalid")
    text = _mask(_visible(raw))                         # còn các dòng: khối PEM cần chúng
    text = _mask(runs.normalise(_mask(" ".join(text.split()))))
    if not _is_question(text):
        raise QuestionError("invalid")
    return text


def _bounded(v: object, limit: int = TEXT_MAX) -> bool:
    return (isinstance(v, str) and bool(v.strip()) and len(v) <= limit and all(c.isprintable() or c == "\n" for c in v))


def _sensitive(text: str) -> bool:
    text = unicodedata.normalize("NFC", text)
    return _mask(text) != text


def _verbatim(text: object, limit: int = TEXT_MAX) -> str:
    """Câu trả lời, đề xuất, góp ý: giữ nguyên từng chữ hay từ chối; che sẽ đổi chính thứ được duyệt."""
    if not _bounded(text, limit):
        raise QuestionError("invalid")
    if _sensitive(text):
        raise QuestionError("sensitive")
    return text


# Chỉ đẩy về phía chủ sở hữu. ponytail: danh sách từ, che thừa có chủ ý (`operator overloading` cũng tới chủ sở hữu) và
# không hiểu nghĩa; ranh giới thật là `topic` và `advisor` do người gọi tin cậy đặt.
_OWNER_WORDS = re.compile(
    r"\b(?:merg(?:e|es|ed|ing)|deploy\w*|rollout|production|costs?|costly|budgets?|pric(?:e|es|ing)|pay(?:s|ing|ments?)?|"
    r"billing|permissions?|privileges?|credentials?|access|scope|requirements?|approv\w*|authori[sz]\w*|owners?|"
    r"operators?|(?:the|ask|my) user|gop|hop nhat|trien khai|chi phi|ngan sach|quyen|pham vi|yeu cau|duyet|"
    r"chu so huu|nguoi dung)\b")


def _about_owner_topic(raw: str) -> bool:
    folded = unicodedata.normalize("NFKD", " ".join(_visible(raw).split())).casefold().replace("đ", "d")
    return _OWNER_WORDS.search("".join(c for c in folded if not unicodedata.combining(c))) is not None


# --- hình dạng của sổ -----------------------------------------------------------------------------------------------

_name, _hash, _shape, _maybe = cp._name, cp._hash, cp._shape, cp._maybe


def _role(v: object) -> bool:
    """Tên vai của agent; không bao giờ là một tên đọc như con người có quyền."""
    return _name(v) and v.casefold() not in ("owner", "user", "operator", "human", "admin")


def _source(v: object) -> bool:
    return _name(v) and v not in OWNER_SOURCES


def _time(v: object) -> bool:
    return type(v) is int and 0 <= v < 10**11


def _list(check):
    return lambda v: isinstance(v, list) and all(check(x) for x in v)


def _one_of(*values):
    return lambda v: isinstance(v, str) and v in values


def _rec(spec: dict):
    return lambda v: _shape(v, spec)


_AUTHORIZATION = {"authorization_id": _name, "source": _one_of(*OWNER_SOURCES), "question_digest": _hash,
                  "action": _one_of("answer", "approve", "reject", "feedback", "continue"), "content_digest": _hash}
_AGENT = {"type": _one_of("agent"), "role": _role, "source": _source}
_OWNER = {"type": _one_of("owner"), "role": lambda v: v is None, "source": _one_of(*OWNER_SOURCES)}
_author = lambda v: _shape(v, _AGENT) or _shape(v, _OWNER)
_ORIGIN = {"run_id": _name, "step": _name, "attempt_id": _name, "generation": cp._count(1), "snapshot_digest": _hash,
           "role": _role, "source": _source}
_FEEDBACK = {"author": _author, "text": _bounded, "digest": _hash, "authorization": _maybe(_rec(_AUTHORIZATION)),
             "at": _time}
_REVISION = {"revision": cp._count(1), "author": _rec(_AGENT), "text": lambda v: _bounded(v, PLAN_MAX), "digest": _hash,
             "at": _time, "feedback": _list(_rec(_FEEDBACK))}
_ANSWER = {"action": _one_of("advice", "answer", "approve", "reject"), "author": _author, "text": _maybe(_bounded),
           "digest": _hash, "evidence": _maybe(_hash), "authorization": _maybe(_rec(_AUTHORIZATION)), "at": _time}
_EVIDENCE = cp._EVIDENCE
_SETTLED = _EVIDENCE | {"generation": cp._count(1), "snapshot_digest": _hash, "at": _time}
_LINKED = {"chain": _name, "run_id": _name, "attempt_id": _name, "parent_attempt_id": _name, "generation": cp._count(1),
           "plan_digest": _hash, "snapshot_digest": _hash, "answer_digest": _hash}
_CONSUMED = {"linked": _rec(_LINKED), "authorization": _maybe(_rec(_AUTHORIZATION)), "at": _time}
_REQUEST = {
    "id": _name, "kind": _one_of(*_REASONS), "reason": _name, "origin": _rec(_ORIGIN),
    "recipient": _rec({"type": _one_of("agent", "owner"), "role": _maybe(_role)}), "question": _is_question,
    "digest": _hash, "created_at": _time, "expires_at": _maybe(_time),
    "status": _one_of("waiting", "resolved", "expired", "rejected"), "revisions": _list(_rec(_REVISION)),
    "answer": _maybe(_rec(_ANSWER)), "expired_at": _maybe(_time), "settled": _maybe(_rec(_SETTLED)),
    "consumed": _maybe(_rec(_CONSUMED))}
_CREATED = {"chain": _name, "mode": _one_of("host", "box"), "plan_digest": _hash,
            "advice_roles": lambda v: _list(_role)(v) and len(set(v)) == len(v), "created_at": _time}
_DOC = _CREATED | {"version": lambda v: type(v) is int and v == VERSION, "seq": cp._count(1),
                   "abandoned": _maybe(_rec({"by_chain": _name, "at": _time})), "requests": _list(_rec(_REQUEST))}

_PINNED = ("id", "kind", "reason", "origin", "recipient", "question", "expires_at")


# --- digest: mỗi câu trả lời hay chấp thuận gắn vào đúng một trong các digest này ----------------------------------

def content_digest(text: str) -> str:
    return cp.digest(text.encode())


def feedback_digest(revision_digest: str, text: str) -> str:
    return cp.digest(cp._dump([revision_digest, text]))


def linked_digest(linked: dict) -> str:
    """Nội dung mà chấp thuận `continue` phải gắn vào: đúng attempt nối tiếp này, với đúng câu trả lời này."""
    return cp.digest(cp._dump(linked))


def _request_digest(doc: dict, r: dict) -> str:
    return cp.digest(cp._dump({k: doc[k] for k in ("chain", "mode", "plan_digest")} | {k: r[k] for k in _PINNED}))


def _revision_digest(r: dict, number: int, text: str) -> str:
    return cp.digest(cp._dump([r["digest"], number, text]))


def _subject(r: dict) -> str:
    """Thứ mà chủ sở hữu duyệt hay từ chối: bản đề xuất mới nhất, hay chính câu hỏi."""
    return r["revisions"][-1]["digest"] if r["revisions"] else r["digest"]


# --- luật -----------------------------------------------------------------------------------------------------------

def _is_open(r: dict) -> bool:
    return r["status"] == "waiting" or (r["status"] == "resolved" and r["consumed"] is None)


def _due(r: dict, now: int) -> bool:
    return r["expires_at"] is not None and now >= r["expires_at"]


def _authorizes(auth: dict, r: dict, action: str, content: str) -> bool:
    return (auth["question_digest"], auth["action"], auth["content_digest"]) == (r["digest"], action, content)


def _authorizations(doc: dict) -> Iterator[tuple[dict, dict, str, str]]:
    """Mọi chấp thuận trong sổ: (câu hỏi, bản ghi, việc phải khớp, nội dung phải khớp)."""
    for r in doc["requests"]:
        for v in r["revisions"]:
            for f in v["feedback"]:
                if f["authorization"]:
                    yield r, f["authorization"], "feedback", f["digest"]
        if r["answer"] and r["answer"]["authorization"]:
            yield r, r["answer"]["authorization"], r["answer"]["action"], r["answer"]["digest"]
        if r["consumed"] and r["consumed"]["authorization"]:
            yield r, r["consumed"]["authorization"], "continue", linked_digest(r["consumed"]["linked"])


def _ended(r: dict, generation: int, snapshot_digest: str) -> str | None:
    """Mã lỗi khi generation và worktree lúc dừng không hợp với câu hỏi, hay None."""
    o = r["origin"]
    if generation > o["generation"]:
        return None
    if r["kind"] != "AGENT_ADVICE" or generation < o["generation"]:
        return "stale"
    return None if snapshot_digest == o["snapshot_digest"] else "snapshot_changed"


def _same_run_advice(r: dict, linked: dict) -> bool:
    return r["kind"] == "AGENT_ADVICE" and linked["run_id"] == r["origin"]["run_id"]


def _attempts(doc: dict) -> set[str]:
    return ({r["origin"]["attempt_id"] for r in doc["requests"]}
            | {r["consumed"]["linked"]["attempt_id"] for r in doc["requests"] if r["consumed"]})


def _mismatch(doc: dict, r: dict, linked: dict) -> str | None:
    """Mã lỗi khi attempt nối tiếp không khớp thứ đã ghim lúc `settle`, hay None."""
    s = r["settled"]
    for wrong, code in (
            (linked["chain"] != doc["chain"], "wrong_chain"),
            (linked["parent_attempt_id"] != r["origin"]["attempt_id"], "stale"),
            (linked["generation"] != s["generation"], "stale"),
            (linked["plan_digest"] != doc["plan_digest"], "plan_changed"),
            (linked["snapshot_digest"] != s["snapshot_digest"], "snapshot_changed"),
            (linked["answer_digest"] != r["answer"]["digest"], "answer_conflict")):
        if wrong:
            return code
    return None


def _answer_fits(r: dict) -> bool:
    a = r["answer"]
    if a["action"] not in _ACTIONS[r["kind"]] or _due(r, a["at"]) or (
            r["status"] != ("rejected" if a["action"] == "reject" else "resolved")):
        return False
    if a["text"] is not None and (_sensitive(a["text"]) or a["digest"] != content_digest(a["text"])):
        return False
    if a["action"] == "advice":
        return (a["text"] is not None and a["evidence"] is not None and a["authorization"] is None
                and a["author"]["type"] == "agent" and a["author"]["role"] == r["recipient"]["role"])
    return (a["evidence"] is None and a["authorization"] is not None
            and a["author"] == _owner(a["authorization"]) and (a["text"] is not None) == (a["action"] == "answer")
            and (a["action"] == "answer" or a["digest"] == _subject(r))
            and (a["action"] != "approve" or bool(r["revisions"])))


def _revisions_fit(doc: dict, r: dict) -> bool:
    if r["revisions"] and r["kind"] != "PLAN_APPROVAL":
        return False
    for n, v in enumerate(r["revisions"], 1):
        if (v["revision"] != n or v["author"]["role"] != r["origin"]["role"] or _sensitive(v["text"])
                or v["digest"] != _revision_digest(r, n, v["text"])):
            return False
        for f in v["feedback"]:
            by, auth = f["author"], f["authorization"]
            if (_sensitive(f["text"]) or f["digest"] != feedback_digest(v["digest"], f["text"])
                    or (by["type"] == "owner") != (auth is not None)
                    or (by != _owner(auth) if auth else by["role"] not in doc["advice_roles"])):
                return False
    return True


def _request_fits(doc: dict, r: dict) -> bool:
    o, s, c = r["origin"], r["settled"], r["consumed"]
    advice = r["kind"] == "AGENT_ADVICE"
    return (r["reason"] in _REASONS[r["kind"]]
            and r["recipient"]["type"] == ("agent" if advice else "owner")
            and (r["recipient"]["role"] in doc["advice_roles"] if advice else r["recipient"]["role"] is None)
            and r["digest"] == _request_digest(doc, r)
            and (r["expires_at"] is None or r["expires_at"] > r["created_at"])
            and (r["answer"] is not None) == (r["status"] in ("resolved", "rejected"))
            and (r["expired_at"] is not None) == (r["status"] == "expired")
            and (r["expired_at"] is None or _due(r, r["expired_at"]))
            and _revisions_fit(doc, r) and (r["answer"] is None or _answer_fits(r))
            and (s is None or ((s["attempt_id"], s["run_id"]) == (o["attempt_id"], o["run_id"])
                               and _ended(r, s["generation"], s["snapshot_digest"]) is None))
            and (c is None or (r["status"] == "resolved" and s is not None and _mismatch(doc, r, c["linked"]) is None
                               and (c["authorization"] is not None or _same_run_advice(r, c["linked"])))))


def _consistent(doc: dict) -> bool:
    """Sổ này có thể do các hàm dưới đây ghi ra không."""
    gone = doc["abandoned"]
    if gone and (doc["mode"] != "box" or gone["by_chain"] == doc["chain"]):
        return False
    seq, generation, ids = 1 + bool(gone), 1, set()
    linked: set[str] = set()
    for i, r in enumerate(doc["requests"]):
        if (r["id"] in ids or not _request_fits(doc, r) or r["origin"]["generation"] < generation
                or (_is_open(r) and i < len(doc["requests"]) - 1)):
            return False
        ids.add(r["id"])
        generation = r["settled"]["generation"] if r["consumed"] else r["origin"]["generation"]
        linked.add(r["origin"]["attempt_id"])
        if r["consumed"]:
            if r["consumed"]["linked"]["attempt_id"] in linked:
                return False
            linked.add(r["consumed"]["linked"]["attempt_id"])
        seq += (1 + sum(1 + len(v["feedback"]) for v in r["revisions"]) + (r["status"] != "waiting")
                + (r["settled"] is not None) + (r["consumed"] is not None))
    used, home = set(), {}
    for r, auth, action, content in _authorizations(doc):
        key = (auth["authorization_id"], action)
        if not _authorizes(auth, r, action, content) or key in used or home.setdefault(key[0], r["id"]) != r["id"]:
            return False
        used.add(key)
    return doc["seq"] == seq


# --- tệp ------------------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def _dir(root: Path | str, chain: str, **how) -> Iterator[int]:
    try:
        with cp._chain_dir(root, chain, **how) as fd:
            yield fd
    except cp.CheckpointError as e:
        raise QuestionError(e.code) from None           # missing, invalid, unsafe_path, io


def _parse(raw: bytes, chain: str) -> dict:
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        raise QuestionError("malformed") from None
    if not isinstance(doc, dict):
        raise QuestionError("malformed")
    if not _DOC["version"](doc.get("version")):
        raise QuestionError("unknown_version")
    # so lại từng byte: bắt khoá lặp, NaN và mọi cách viết khác
    if not _shape(doc, _DOC) or cp._dump(doc) != raw or doc["chain"] != chain or not _consistent(doc):
        raise QuestionError("malformed")
    return doc


def _read(dir_fd: int, chain: str) -> Ledger:
    fd = cp._open(_FILE, os.O_RDONLY | os.O_NONBLOCK, dir_fd)
    try:
        cp._plain(fd)
        with open(fd, "rb", closefd=False) as f:
            raw = f.read(LEDGER_MAX + 1)
    finally:
        os.close(fd)
    if len(raw) > LEDGER_MAX:
        raise QuestionError("too_large")
    return Ledger(_parse(raw, chain), cp.digest(raw))


def _save(dir_fd: int, doc: dict, limit: int) -> Ledger:
    raw = cp._dump(doc)
    if len(raw) > limit:
        raise QuestionError("too_large")
    _parse(raw, doc["chain"])                           # không bao giờ ghi thứ mà lần đọc sau từ chối
    cp._replace(dir_fd, _FILE, raw)
    return Ledger(doc, cp.digest(raw), True)


def _change(root: Path | str, chain: str, edit: Callable[[dict], bool], *, grows: bool = False) -> Ledger:
    """Đọc, sửa, ghi dưới khoá. `edit` sửa doc và trả True, trả False khi lần gọi này đã được ghi rồi, hay ném."""
    with _dir(root, chain) as fd:
        now = _read(fd, chain)
        if not edit(now.doc):
            os.fsync(fd)        # lần trước có thể đã hỏng đúng ở fsync thư mục: đừng báo xong khi chưa bền
            return now
        now.doc["seq"] += 1
        return _save(fd, now.doc, LEDGER_MAX - RESERVE if grows else LEDGER_MAX)


def _find(doc: dict, question_id: object) -> dict:
    for r in doc["requests"]:
        if r["id"] == question_id:
            return r
    raise QuestionError("unknown_question")


def _live(doc: dict, question_id: object, question_digest: object = None, *, bound: bool = True) -> dict:
    """Câu hỏi mà lời gọi nói tới; `question_digest` buộc lời gọi vào đúng chuỗi, attempt, generation và chữ đã thấy."""
    if doc["abandoned"]:
        raise QuestionError("abandoned")
    r = _find(doc, question_id)
    if bound and question_digest != r["digest"]:
        raise QuestionError("stale")
    return r


def _clock(now: object) -> int:
    now = int(time.time()) if now is None else now
    if not _time(now):
        raise QuestionError("invalid")
    return now


def _waiting(r: dict, now: int) -> None:
    if r["status"] == "expired" or (r["status"] == "waiting" and _due(r, now)):
        raise QuestionError("expired")
    if r["status"] != "waiting":
        raise QuestionError("not_waiting")


def _same(a: dict, b: dict) -> bool:
    """Giống nhau, không kể giờ ghi và phần người khác thêm vào sau."""
    return all(a[k] == b[k] for k in a if k not in ("at", "feedback"))


def _owner(auth: dict) -> dict:
    return {"type": "owner", "role": None, "source": auth["source"]}


def _agent(role: object, source: object, allowed: tuple | list) -> dict:
    if role not in allowed:
        raise QuestionError("wrong_role")
    if not _source(source):
        raise QuestionError("invalid")
    return {"type": "agent", "role": role, "source": source}


def _authorized(auth: object, r: dict, action: str, content: str) -> dict:
    if not _shape(auth, _AUTHORIZATION):
        raise QuestionError("authorization_required")
    if not _authorizes(auth, r, action, content):
        raise QuestionError("authorization_mismatch")
    return auth


def _unused(doc: dict, r: dict, auth: dict) -> None:
    """Một lần bấm có thể duyệt cả câu trả lời lẫn việc đi tiếp của cùng câu hỏi; ngoài ra mỗi chấp thuận dùng một lần."""
    for other, old, action, _ in _authorizations(doc):
        if old["authorization_id"] == auth["authorization_id"] and (other is not r or action == auth["action"]):
            raise QuestionError("authorization_used")


# --- API ------------------------------------------------------------------------------------------------------------

def create(root: Path | str, chain: str, *, mode: str, plan_digest: str, advice_roles: list[str],
           now: int | None = None) -> Ledger:
    """Mở sổ hỏi đáp của một chuỗi dưới kế hoạch đã duyệt. `advice_roles`: các vai agent mà kế hoạch cho phép góp ý kỹ
    thuật; rỗng thì mọi câu hỏi tới chủ sở hữu. `mode` ("host" hay "box") và các phần này không đổi được về sau."""
    doc = {"chain": chain, "mode": mode, "plan_digest": plan_digest, "advice_roles": advice_roles,
           "created_at": _clock(now)}
    if not _shape(doc, _CREATED):
        raise QuestionError("invalid")
    with _dir(root, chain, create=True) as fd:
        if cp._exists(_FILE, fd):
            raise QuestionError("exists")
        return _save(fd, doc | {"version": VERSION, "seq": 1, "abandoned": None, "requests": []}, LEDGER_MAX - RESERVE)


def load(root: Path | str, chain: str) -> Ledger:
    """Đọc và kiểm sổ, không khoá và không ghi gì."""
    with _dir(root, chain, lock=False) as fd:
        return _read(fd, chain)


def _open_request(root, chain, question_id, question, origin, expires_at, now, route) -> Ledger:
    now, text = _clock(now), _question(question)
    if (not _name(question_id) or not _shape(origin, _ORIGIN)
            or not (expires_at is None or _time(expires_at) and expires_at > now)):
        raise QuestionError("invalid")

    def edit(doc):
        if doc["abandoned"]:
            raise QuestionError("abandoned")
        kind, reason, role = route(doc)
        r = {"id": question_id, "kind": kind, "reason": reason, "origin": origin,
             "recipient": {"type": "agent" if role else "owner", "role": role}, "question": text,
             "created_at": now, "expires_at": expires_at, "status": "waiting", "revisions": [], "answer": None,
             "expired_at": None, "settled": None, "consumed": None}
        r["digest"] = _request_digest(doc, r)
        for old in doc["requests"]:
            if old["id"] == question_id:
                if old["digest"] != r["digest"]:
                    raise QuestionError("question_conflict")
                return False
        if any(map(_is_open, doc["requests"])):
            raise QuestionError("open_request")
        ended = [old["settled"] for old in doc["requests"] if old["settled"]]
        if (origin["generation"] < max([s["generation"] for s in ended], default=1)
                or origin["attempt_id"] in {s["attempt_id"] for s in ended}
                or any(origin["generation"] < old["origin"]["generation"] for old in doc["requests"])):
            raise QuestionError("stale")
        if len(doc["requests"]) >= REQUESTS_MAX:
            raise QuestionError("too_many")
        doc["requests"].append(r)
        return True
    return _change(root, chain, edit, grows=True)


def ask(root: Path | str, chain: str, question_id: str, question: str, *, origin: dict, topic: str | None = None,
        advisor: str | None = None, expires_at: int | None = None, now: int | None = None) -> Ledger:
    """Ghi câu hỏi của attempt `origin` ({"run_id", "step", "attempt_id", "generation", "snapshot_digest", "role",
    "source"}). `topic` và `advisor` là lựa chọn của người gọi tin cậy (kế hoạch, luật), không bao giờ chép từ chữ của
    agent: chỉ `topic="technical"` cùng một vai trong `advice_roles` mới thành AGENT_ADVICE."""
    def route(doc):
        if topic != "technical" or advisor is None:
            return "OWNER_INPUT", topic if isinstance(topic, str) and topic in OWNER_TOPICS else "unclear", None
        if advisor not in doc["advice_roles"]:
            raise QuestionError("wrong_role")
        return ("OWNER_INPUT", "text", None) if _about_owner_topic(question) else ("AGENT_ADVICE", "technical", advisor)
    return _open_request(root, chain, question_id, question, origin, expires_at, now, route)


def open_plan(root: Path | str, chain: str, question_id: str, question: str, *, origin: dict,
              expires_at: int | None = None, now: int | None = None) -> Ledger:
    """Mở một yêu cầu duyệt kế hoạch (Plan Mode); các bản đề xuất vào sau bằng `propose`."""
    return _open_request(root, chain, question_id, question, origin, expires_at, now,
                         lambda doc: ("PLAN_APPROVAL", "plan", None))


def propose(root: Path | str, chain: str, question_id: str, *, question_digest: str, revision: int, text: str,
            role: str, source: str, now: int | None = None) -> Ledger:
    """Thêm bản đề xuất số `revision` (bản cuối + 1) của chính vai đã hỏi. Chỉ là chữ trong sổ: không ghi repo, không
    cấp quyền gì."""
    now = _clock(now)

    def edit(doc):
        r = _live(doc, question_id, question_digest)
        if r["kind"] != "PLAN_APPROVAL":
            raise QuestionError("wrong_action")
        author = _agent(role, source, (r["origin"]["role"],))
        if not cp._count(1)(revision):
            raise QuestionError("invalid")
        new = {"revision": revision, "author": author, "text": _verbatim(text, PLAN_MAX),
               "digest": _revision_digest(r, revision, text), "at": now, "feedback": []}
        if r["revisions"] and _same(new, r["revisions"][-1]):
            return False
        _waiting(r, now)
        if revision != len(r["revisions"]) + 1:
            raise QuestionError("stale_revision")
        if revision > REVISIONS_MAX:
            raise QuestionError("too_many")
        r["revisions"].append(new)
        return True
    return _change(root, chain, edit, grows=True)


def feedback(root: Path | str, chain: str, question_id: str, *, question_digest: str, revision_digest: str, text: str,
             role: str | None = None, source: str | None = None, authorization: dict | None = None,
             now: int | None = None) -> Ledger:
    """Góp ý cho bản đề xuất mới nhất: của một vai trong `advice_roles` (`role`, `source`), hay của chủ sở hữu (chỉ
    `authorization`, việc "feedback", nội dung `feedback_digest`). Góp ý không bao giờ là duyệt."""
    now = _clock(now)

    def edit(doc):
        r = _live(doc, question_id, question_digest)
        if r["kind"] != "PLAN_APPROVAL":
            raise QuestionError("wrong_action")
        if authorization is not None and (role is not None or source is not None):
            raise QuestionError("invalid")
        content = feedback_digest(revision_digest, _verbatim(text)) if _hash(revision_digest) else None
        if content is None:
            raise QuestionError("invalid")
        auth = None if authorization is None else _authorized(authorization, r, "feedback", content)
        new = {"author": _owner(auth) if auth else _agent(role, source, doc["advice_roles"]), "text": text,
               "digest": content, "authorization": auth, "at": now}
        last = r["revisions"][-1] if r["revisions"] else None
        if last and any(_same(new, f) for f in last["feedback"]):
            return False
        _waiting(r, now)
        if last is None or last["digest"] != revision_digest:
            raise QuestionError("stale_revision")
        if len(last["feedback"]) >= FEEDBACK_MAX:
            raise QuestionError("too_many")
        if auth:
            _unused(doc, r, auth)
        last["feedback"].append(new)
        return True
    return _change(root, chain, edit, grows=True)


def _resolve(doc: dict, r: dict, new: dict) -> bool:
    if r["answer"]:
        if not _same(new, r["answer"]):
            raise QuestionError("answer_conflict")
        return False
    _waiting(r, new["at"])
    if new["authorization"]:
        _unused(doc, r, new["authorization"])
    r["answer"], r["status"] = new, "rejected" if new["action"] == "reject" else "resolved"
    return True


def advise(root: Path | str, chain: str, question_id: str, *, question_digest: str, role: str, source: str,
           evidence: str, text: str, now: int | None = None) -> Ledger:
    """Ghi lời khuyên của agent `role` (vai do người gọi đã xác thực, không phải nhãn agent tự khai). `evidence`: digest
    của đầu ra gốc. Chỉ cho AGENT_ADVICE và đúng vai được hỏi; không bao giờ là câu trả lời của chủ sở hữu."""
    now = _clock(now)

    def edit(doc):
        r = _live(doc, question_id, question_digest)
        if r["kind"] != "AGENT_ADVICE":
            raise QuestionError("owner_only")
        author = _agent(role, source, (r["recipient"]["role"],))
        if not _hash(evidence):
            raise QuestionError("invalid")
        return _resolve(doc, r, {"action": "advice", "author": author, "text": _verbatim(text),
                                 "digest": content_digest(text), "evidence": evidence, "authorization": None, "at": now})
    return _change(root, chain, edit)


def owner_decide(root: Path | str, chain: str, question_id: str, *, question_digest: str, action: str,
                 authorization: dict, text: str | None = None, revision_digest: str | None = None,
                 now: int | None = None) -> Ledger:
    """Ghi quyết định của chủ sở hữu: "answer" (kèm `text`), "approve" (kèm `revision_digest` của bản mới nhất) hay
    "reject". `authorization` là bản ghi của đường duyệt hiện có (Telegram, terminal): {"authorization_id", "source",
    "question_digest", "action", "content_digest"}; nội dung là `content_digest(text)`, digest của bản được duyệt, hay
    thứ bị từ chối (bản mới nhất, không có thì chính câu hỏi). Hàm này không tự xác thực ai."""
    now = _clock(now)

    def edit(doc):
        r = _live(doc, question_id, question_digest)
        if action == "advice" or action not in _ACTIONS[r["kind"]]:
            raise QuestionError("wrong_action")
        if (action != "answer" and text is not None) or (action != "approve" and revision_digest is not None):
            raise QuestionError("invalid")
        content = content_digest(_verbatim(text)) if action == "answer" else _subject(r)
        if action == "approve" and (not r["revisions"] or revision_digest != content):
            raise QuestionError("stale_revision")
        auth = _authorized(authorization, r, action, content)
        return _resolve(doc, r, {"action": action, "author": _owner(auth), "text": text, "digest": content,
                                 "evidence": None, "authorization": auth, "at": now})
    return _change(root, chain, edit)


def expire(root: Path | str, chain: str, question_id: str, *, now: int | None = None) -> Ledger:
    """Ghi rằng một câu hỏi đang chờ đã quá `expires_at`. Câu hỏi không có hạn thì chờ mãi."""
    now = _clock(now)

    def edit(doc):
        r = _live(doc, question_id, bound=False)
        if r["status"] == "expired":
            return False
        if r["status"] != "waiting":
            raise QuestionError("not_waiting")
        if not _due(r, now):
            raise QuestionError("not_due")
        r["status"], r["expired_at"] = "expired", now
        return True
    return _change(root, chain, edit)


def settle(root: Path | str, chain: str, question_id: str, *, evidence: dict, generation: int, snapshot_digest: str,
           now: int | None = None) -> Ledger:
    """Ghi rằng attempt đã hỏi đã dừng thật, cùng generation mới và vân tay worktree lúc đó (từ `checkpoint.interrupt`).
    `evidence` như của checkpoint: {"attempt_id", "run_id", "source", "digest"}. Chỉ sau hàm này mới trả lại compute; nó
    không nhả worktree hay rào chắn nào."""
    now = _clock(now)

    def edit(doc):
        r = _live(doc, question_id, bound=False)
        o = r["origin"]
        if not _shape(evidence, _EVIDENCE) or (evidence["attempt_id"], evidence["run_id"]) != (
                o["attempt_id"], o["run_id"]):
            raise QuestionError("bad_evidence")
        if not cp._count(1)(generation) or not _hash(snapshot_digest):
            raise QuestionError("invalid")
        if code := _ended(r, generation, snapshot_digest):
            raise QuestionError(code)
        new = {**evidence, "generation": generation, "snapshot_digest": snapshot_digest, "at": now}
        if r["settled"]:
            if not _same(new, r["settled"]):
                raise QuestionError("settle_conflict")
            return False
        r["settled"] = new
        return True
    return _change(root, chain, edit)


def consume(root: Path | str, chain: str, question_id: str, *, linked: dict, authorization: dict | None,
            now: int | None = None) -> Ledger:
    """Trao câu trả lời cho đúng một attempt nối tiếp: {"chain", "run_id", "attempt_id", "parent_attempt_id",
    "generation", "plan_digest", "snapshot_digest", "answer_digest"}, với chấp thuận "continue" gắn `linked_digest` của
    nó; `None` chỉ được nhận cho lời khuyên kỹ thuật đi tiếp trong cùng run. Gọi lại y hệt trả `changed=False`; `checkpoint.begin` là nơi chặn việc khởi chạy attempt đó hai lần. Duyệt một
    kế hoạch không đổi `plan_digest` của chuỗi: `answer_digest` cho biết bản nào đã được duyệt."""
    now = _clock(now)
    if not _shape(linked, _LINKED):
        raise QuestionError("invalid")

    def edit(doc):
        r = _live(doc, question_id, bound=False)
        new = {"linked": linked, "authorization": authorization, "at": now}
        if r["consumed"]:
            if not _same(new, r["consumed"]):
                raise QuestionError("consumed")
            return False
        if r["status"] != "resolved":
            raise QuestionError("not_resolved" if r["status"] == "waiting" else r["status"])
        if r["settled"] is None:
            raise QuestionError("not_settled")
        code = _mismatch(doc, r, linked)
        if code:
            raise QuestionError(code)
        if linked["attempt_id"] in _attempts(doc):
            raise QuestionError("attempt_reused")
        if authorization is not None or not _same_run_advice(r, linked):
            _unused(doc, r, _authorized(authorization, r, "continue", linked_digest(linked)))
        r["consumed"] = new
        return True
    return _change(root, chain, edit)


def abandon(root: Path | str, chain: str, *, by_chain: str, now: int | None = None) -> Ledger:
    """Chỉ `box`: chuỗi mới hơn trên cùng checkout bỏ dở câu hỏi đang mở của chuỗi này, như gateway hiện nay. Chuỗi
    `host` không bao giờ bị chuỗi khác bỏ dở."""
    now = _clock(now)
    if not _name(by_chain) or by_chain == chain:
        raise QuestionError("invalid")

    def edit(doc):
        if doc["mode"] != "box":
            raise QuestionError("host_keeps_questions")
        if doc["abandoned"]:
            if doc["abandoned"]["by_chain"] != by_chain:
                raise QuestionError("abandoned")
            return False
        doc["abandoned"] = {"by_chain": by_chain, "at": now}
        return True
    return _change(root, chain, edit)
