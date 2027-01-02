"""Cửa giao gắn lời duyệt mới nhất với lần ghi và lần gửi (AB-PAR-2H). Ngoại tuyến.

CHƯA NỐI VÀO ĐÂU: chỉ test nhập nó; không có khoá cấu hình, không có `transport` nào sẵn, không bật chạy song song.

`record` và `deliver` không nhận `approval` hay lời duyệt nào: chúng tự đọc nó từ sổ soát (`review_evidence`). Thứ tự khoá luôn là
sổ soát → sổ giữ chỗ → sổ giao:

    [khoá soát ───────────────────────────────────────────────────────────────────────────────────────────────────────────]
       [giữ chỗ [giao: kiểm, ghi `attempted`]]   kiểm, [giữ chỗ [giao: còn đúng lần gửi]], transport   [giữ chỗ [giao: ghi kết quả]]

- "Kiểm" (`_checked`) là: phiếu này còn mới nhất và có APPROVE, bản soát còn nguyên, `delivery.prepare` nhận (nhánh của MỌI repo còn ở đúng
  commit), và không worktree nào của run có tệp chưa commit. Nó chạy khi đã có đủ khoá, nên thứ đổi trong lúc đứng chờ khoá cũng bị thấy.
- Phiếu mới hơn và lần gửi luôn có thứ tự: phiếu vào sổ trước thì lần gửi cũ bị từ chối, không gọi `transport`; lần gửi đã giữ khoá trước thì
  `issue` đứng chờ tới khi kết quả đã ghi, ghi hỏng, hay tiến trình gửi chết.
- Ngay trước `transport`, kiểm lại lần nữa, rồi đọc lại hai sổ kia: fence còn mới, và sổ giao còn giữ nguyên lần `attempted` này (mã lần gửi,
  fence, phần gắn). Hỏng ở đó thì không gửi và không thử lại. Lần giao khi đó là `ambiguous`, hay `attempted` khi kết quả không ghi được.

Giới hạn:
- ponytail: một khoá soát cho mọi run, giữ suốt `transport`: một lần gửi chậm chặn `issue`, `collect`, `approval` của mọi run. Nhiều run cùng
  lúc thì mỗi run một sổ soát, hay một dấu "đang gửi" bền mà `issue` đọc.
- `delivery.TIMEOUT` chỉ là con số đưa cho `transport`; không gì ở đây cắt được một `transport` không tự dừng.
- `transport` không được gọi lại thứ cần khoá soát: cùng luồng thì bị từ chối (`reentrant`), chờ một luồng khác làm việc đó thì treo.
- Khoá sổ giữ chỗ và sổ giao được nhả ngay trước `transport`: mất sổ hay mất fence sau đó không chặn được lần gửi, chỉ làm hỏng bước ghi kết quả.
- Git không có khoá chung với sổ: nhánh hay worktree vẫn đổi được ngay sau phép kiểm. Thứ được gửi luôn là commit đã soát, theo SHA.
- Khoá chống nhầm và chống đua giữa các cổng, KHÔNG phải hàng rào xác thực: tiến trình cùng uid bỏ qua được.

Chi tiết: `docs/architecture.md`, AB-PAR-2H.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from agent_bridge import admission as ad
from agent_bridge import delivery, delivery_ledger, review_evidence, rundir
from agent_bridge.hostexec import Refused


def _checked(approval_now: Callable[[Mapping, str, str], dict], entry: Mapping, repo: str, step: str,
             attempt: str) -> tuple[delivery.Prepared, dict]:
    approval = approval_now(entry, step, attempt)
    want = delivery.prepare(entry, repo, step, attempt, approval)       # cũng kiểm mỗi worktree đúng là của run
    for n in sorted(approval["repos"]):
        if rundir._status(Path(entry["host"]["run_dir"]) / n) != []:    # None: không đọc được
            raise Refused(f"the worktree of {n} has uncommitted files, or could not be read")
    return want, approval


def record(root: Path | str, grant: ad.Grant, entry: Mapping, repo: str, step: str, attempt: str, *,
           handoff: str | None = None, now: int | None = None) -> dict:
    """`delivery_ledger.record` với lời duyệt mới nhất, đọc và kiểm trong khoá ngay trước khi ghi."""
    with review_evidence.holding(root) as approval_now:
        return delivery_ledger._record(root, grant, entry, step, attempt,
                                       lambda: _checked(approval_now, entry, repo, step, attempt), handoff, now)


def deliver(root: Path | str, grant: ad.Grant, entry: Mapping, repo: str, step: str, attempt: str, *,
            transport: delivery.Transport, now: int | None = None) -> dict:
    """`delivery_ledger.deliver` với lời duyệt mới nhất; khoá soát được giữ tới khi kết quả đã ghi. Lời gọi này ném KHÔNG có nghĩa là
    chưa gửi: đọc sổ giao để biết."""
    with review_evidence.holding(root) as approval_now:
        def check():
            return _checked(approval_now, entry, repo, step, attempt)

        def sender(claimed: dict) -> delivery.Transport:
            def last_look(argv: list[str], env: dict[str, str], timeout: float):
                check()
                delivery_ledger._still_claimed(root, grant, claimed, now)       # sau cùng: `check` chạy git nên lâu hơn
                return transport(argv, env, timeout)
            return last_look
        return delivery_ledger._deliver(root, grant, entry, repo, step, attempt, check, sender, now)
