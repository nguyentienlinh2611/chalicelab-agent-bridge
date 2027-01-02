"""Quan sát nhánh của một run trên đúng repo GitHub đã ghim, thành bằng chứng có kiểu cho sổ giao (AB-PAR-2G). Ngoại tuyến.

CHƯA NỐI VÀO ĐÂU: không module nào nhập nó, không có khoá cấu hình, và người gọi phải tự đưa `read`; module không có sẵn cái nào
chạm mạng. Nó chỉ đọc: không ghi sổ nào, không nhả, không gửi, không duyệt.

`observe(target, read=, clock=)` đọc ba lần, theo thứ tự: repo, nhánh, repo. Cả hai lần đọc repo phải ra đúng ID và tên đã ghim.
- `Target`: thứ cổng đã đọc từ hai sổ TRƯỚC khi gọi. Không có chỗ cho URL, host hay ref: ref luôn là `refs/heads/agent/<run>`.
- `read(Get) -> Answer` là của cổng. Nó phải: chỉ GET, tới đúng `Get.host`, không theo chuyển hướng, tự dừng sau `Get.timeout` giây
  (ném TimeoutError), đọc không quá `Get.max_bytes` byte, và chỉ đặt `complete` khi đã xác thực và nhận trọn thân. `Answer` không có chỗ
  cho header, địa chỉ hay thông tin đăng nhập.
- `clock()` trả giây nguyên. Từ lúc cổng đọc sổ tới lúc đọc xong không quá `MAX_AGE`; `observed_at` là lúc BẮT ĐẦU đọc.

Kết quả:
- đủ cả ba lần: `present` với commit mà GitHub nói, kể cả khi không phải commit mong đợi (sổ giao xét điều đó);
- lần đọc nào hỏng, thiếu hay lạ: `unknown`, lý do là một mã cố định ở `detail["reason"]`, dừng ngay, không thử lại;
- chứng minh được là repo, tên hay nhánh khác, hoặc đích hay giờ không hợp lệ: `RemoteObservationError`, không có quan sát nào.
KHÔNG BAO GIỜ có `absent`: GitHub trả 404 cho cả nhánh không có lẫn repo mà người đọc không được thấy.

Nó không chứng minh được ai đã trả lời `read`, số trong `Target` có thật là đọc trước, hay repo có đổi rồi đổi lại giữa hai lần đọc.
Tiến trình cùng uid giả được mọi thứ ở đây. Xem `docs/architecture.md`, AB-PAR-2G.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from agent_bridge import identity, policy
from agent_bridge.redact import redact

HOST = identity.HOST
MAX_AGE = 25            # giây, từ lúc cổng đọc sổ tới lúc đọc xong: còn chừa vài giây trong hạn 30 giây của sổ giao
TIMEOUT = 8             # giây, mỗi lần đọc
MAX_BYTES = 262_144     # byte, mỗi thân trả lời
MAX_OWNER = 39          # ký tự, tên chủ repo trên GitHub; `identity` chỉ giới hạn phần tên repo (100)

_RUN = re.compile(r"(?!.*(?:\.\.|\.lock$|\.$))[A-Za-z0-9][A-Za-z0-9._-]{0,79}")     # tên git nhận làm phần cuối của nhánh
_SEND = re.compile(r"[0-9a-f]{32}")
_STATUS = {401: "auth_failed", 403: "forbidden_or_limited", 404: "not_found", 429: "rate_limited"}

_MESSAGES = {
    "invalid_target": "the repository, run, attempt, fence, sequence or time to observe is not valid; nothing was read",
    "other_repository": "the pinned name now belongs to another repository",
    "renamed": "the pinned repository now has another name",
    "wrong_ref": "the answer is about another branch",
    "clock_invalid": "the clock did not give a usable time",
    "clock_regressed": "the clock went back while reading",
    "ledger_read_in_future": "the ledger was read later than the clock says it is now",
    "stale": "too much time passed since the ledger was read",
}


class RemoteObservationError(Exception):
    def __init__(self, code: str):
        super().__init__(_MESSAGES[code])
        self.code = code


class _Unknown(Exception):
    """Một lần đọc không cho biết gì; args[0] là mã cố định."""


@dataclass(frozen=True)
class Target:
    repository_id: int
    canonical: str          # tên đã ghim, chữ thường
    run_id: str
    send: str               # mã lần gửi, fence và `seq` của sổ giao, cùng đọc ở `ledger_read_at`
    fence: int
    ledger_seq: int
    ledger_read_at: int

    @property
    def ref(self) -> str:
        return f"refs/heads/agent/{self.run_id}"


@dataclass(frozen=True)
class Get:
    kind: str               # "repository": GET /repos/<tên>; "ref": GET /repos/<tên>/git/ref/<ref bỏ "refs/">
    canonical: str
    ref: str | None = None
    host: str = HOST
    max_bytes: int = MAX_BYTES
    timeout: int = TIMEOUT


@dataclass(frozen=True)
class Answer:
    request: Get            # đúng lời hỏi mà câu này trả lời
    status: int
    body: bytes = field(repr=False)
    complete: bool


@dataclass(frozen=True)
class Observed:
    observation: dict       # đúng khuôn quan sát phiên bản 2 của sổ giao
    detail: dict            # thứ `observation["digest"]` băm: chỉ trường đã kiểm, không có chữ nào của câu trả lời


def observe(target: Target, *, read: Callable[[Get], Answer], clock: Callable[[], int]) -> Observed:
    if not _valid(target):
        raise RemoteObservationError("invalid_target")
    times = [_tick(clock, target, 0)]
    commit = reason = step = None
    try:
        for step in ("repository_before", "ref", "repository_after"):
            get = Get("ref", target.canonical, target.ref) if step == "ref" else Get("repository", target.canonical)
            doc = _ask(read, get)
            if step == "ref":
                commit = _commit(doc, target)
            else:
                _same_repository(doc, target)
            times.append(_tick(clock, target, times[-1]))
        step = None
    except _Unknown as e:
        commit, reason = None, e.args[0]
    if reason is not None:
        times.append(_tick(clock, target, times[-1]))
    about = {"host": HOST, "repository_id": target.repository_id, "canonical": target.canonical, "ref": target.ref,
             "state": "unknown" if commit is None else "present", "commit": commit, "send": target.send,
             "fence": target.fence, "ledger_seq": target.ledger_seq}
    detail = {"version": 1, "type": "github-ref", **about, "ledger_read_at": target.ledger_read_at, "started_at": times[0],
              "ended_at": times[-1], "reason": reason, "step": step}
    return Observed({**about, "source": "github-api", "digest": policy.digest(detail), "observed_at": times[0]}, detail)


def _is_time(v: object) -> bool:
    return type(v) is int and 0 <= v < 2**63


def _valid(t: object) -> bool:
    return (type(t) is Target and all(map(identity._is_id, (t.repository_id, t.fence, t.ledger_seq)))
            and identity._is_name(t.canonical) and t.canonical.index("/") <= MAX_OWNER
            and isinstance(t.run_id, str) and bool(_RUN.fullmatch(t.run_id))
            and isinstance(t.send, str) and bool(_SEND.fullmatch(t.send)) and _is_time(t.ledger_read_at)
            and all(redact(v) == v for v in (t.canonical, t.ref)))      # sổ giao cũng từ chối tên trông như bí mật


def _tick(clock: Callable[[], int], target: Target, last: int) -> int:
    try:
        now = clock()
    except Exception:  # noqa: BLE001 — chữ của lỗi bỏ; ném ở ngoài khối này để lỗi gốc không đi kèm
        now = None
    if not _is_time(now):
        raise RemoteObservationError("clock_invalid")
    if now < last:
        raise RemoteObservationError("clock_regressed")
    if now < target.ledger_read_at:
        raise RemoteObservationError("ledger_read_in_future")
    if now - target.ledger_read_at > MAX_AGE:
        raise RemoteObservationError("stale")
    return now


def _ask(read: Callable[[Get], Answer], get: Get) -> dict:
    """Object JSON của một câu trả lời 200 trọn vẹn cho đúng lời hỏi `get`; còn lại là `_Unknown`."""
    try:
        a = read(get)
    except TimeoutError:
        raise _Unknown("timeout") from None
    except Exception:  # noqa: BLE001 — không biết lời đọc tới đâu, và chữ của lỗi có thể mang địa chỉ hay token
        raise _Unknown("reader_failed") from None
    if not (type(a) is Answer and a.request == get and type(a.status) is int and type(a.body) is bytes
            and type(a.complete) is bool):
        raise _Unknown("bad_answer")
    if a.status != 200:
        raise _Unknown("redirected" if 300 <= a.status < 400 else _STATUS.get(a.status, "bad_status"))
    if not a.complete:
        raise _Unknown("incomplete")
    if len(a.body) > get.max_bytes:
        raise _Unknown("too_large")
    try:
        doc = policy.loads(a.body.decode("utf-8"))      # khoá lặp, NaN: ValueError
    except (ValueError, RecursionError):
        doc = None
    if not isinstance(doc, dict):
        raise _Unknown("malformed")
    return doc


def _same_repository(doc: dict, target: Target) -> None:
    rid, name = doc.get("id"), doc.get("full_name")
    # isascii trước lower(), như `identity._ask`: U+212A viết thường thành "k"
    if not identity._is_id(rid) or not isinstance(name, str) or not name.isascii() or not identity._is_name(name.lower()):
        raise _Unknown("malformed")
    if rid != target.repository_id:
        raise RemoteObservationError("other_repository")
    if name.lower() != target.canonical:
        raise RemoteObservationError("renamed")


def _commit(doc: dict, target: Target) -> str:
    ref, obj = doc.get("ref"), doc.get("object")
    if not isinstance(ref, str) or not isinstance(obj, dict):
        raise _Unknown("malformed")
    if ref != target.ref:
        raise RemoteObservationError("wrong_ref")
    sha = obj.get("sha")
    if obj.get("type") != "commit" or not policy._sha(sha) or sha == "0" * 40:      # 40 số 0 là "không có object" của git
        raise _Unknown("malformed")
    return sha
