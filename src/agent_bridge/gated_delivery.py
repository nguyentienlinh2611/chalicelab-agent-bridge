"""Cửa giao gắn lời duyệt mới nhất với lần ghi và lần gửi (AB-PAR-2H). Ngoại tuyến.

CHƯA NỐI VÀO ĐÂU: chỉ test nhập nó; không có khoá cấu hình, không có `transport` nào sẵn, không bật chạy song song.

`record` và `deliver` không nhận `approval` hay lời duyệt nào: chúng tự đọc nó từ sổ soát (`review_evidence`). Thứ tự khoá luôn là
khoá của run → sổ giữ chỗ → sổ giao → sổ soát (AB-PAR-2I); khoá sổ soát chỉ giữ trong từng lần đọc, không bao giờ qua git hay `transport`:

    [khoá của run ────────────────────────────────────────────────────────────────────────────────────────────────────────]
       [giữ chỗ [giao: kiểm, ghi `attempted`]]   kiểm, [giữ chỗ [giao: còn đúng lần gửi]], transport   [giữ chỗ [giao: ghi kết quả]]

- "Kiểm" (`_checked`) là: phiếu này còn mới nhất và có APPROVE, bản soát còn nguyên, `delivery.prepare` nhận (nhánh của MỌI repo còn ở đúng
  commit), và không worktree nào của run có tệp chưa commit. Nó chạy khi đã có đủ khoá, nên thứ đổi trong lúc đứng chờ khoá cũng bị thấy.
- Phiếu mới hơn của run và lần gửi luôn có thứ tự: phiếu vào sổ trước thì lần gửi cũ bị từ chối, không gọi `transport`; lần gửi đã giữ khoá
  trước thì `issue` của run đó đứng chờ tới khi kết quả đã ghi, ghi hỏng, hay tiến trình gửi chết. Run khác không phải chờ.
- Ngay trước `transport`, kiểm lại lần nữa, rồi đọc lại hai sổ kia: fence còn mới, và sổ giao còn giữ nguyên lần `attempted` này (mã lần gửi,
  fence, phần gắn); sau cùng, tệp khoá của run vẫn là tệp đang giữ và phiếu vẫn mới nhất. Hỏng ở đó thì không gửi và không thử lại. Lần
  giao khi đó là `ambiguous`, hay `attempted` khi kết quả không ghi được.

Giới hạn:
- Khoá của run được giữ suốt `transport`: một lần gửi chậm chặn `issue`, `collect`, `approval` của chính run đó.
- `delivery.TIMEOUT` chỉ là con số đưa cho `transport`; không gì ở đây cắt được một `transport` không tự dừng.
- `transport` không được gọi lại thứ cần khoá của run nào: cùng luồng thì bị từ chối (`reentrant`), chờ một luồng khác làm việc đó cho chính
  run này thì treo.
- Khoá sổ giữ chỗ và sổ giao được nhả ngay trước `transport`: mất sổ hay mất fence sau đó không chặn được lần gửi, chỉ làm hỏng bước ghi kết quả.
- Phép kiểm chạy git và băm bản soát trong khoá của hai sổ đó, nên nó làm chậm việc giao (không phải việc soát) của run khác.
- Git không có khoá chung với sổ: nhánh hay worktree vẫn đổi được ngay sau phép kiểm. Thứ được gửi luôn là commit đã soát, theo SHA.
- Khoá chống nhầm và chống đua giữa các cổng, KHÔNG phải hàng rào xác thực: tiến trình cùng uid bỏ qua được.

Chi tiết: `docs/architecture.md`, AB-PAR-2H và AB-PAR-2I.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from agent_bridge import admission as ad
from agent_bridge import delivery, delivery_ledger, review_evidence, rundir
from agent_bridge.hostexec import Refused


def _checked(held: review_evidence.Held, entry: Mapping, repo: str, step: str, attempt: str) -> tuple[delivery.Prepared, dict]:
    approval = held.approval(entry, step, attempt)
    want = delivery.prepare(entry, repo, step, attempt, approval)       # cũng kiểm mỗi worktree đúng là của run
    for n in sorted(approval["repos"]):
        if rundir._status(Path(entry["host"]["run_dir"]) / n) != []:    # None: không đọc được
            raise Refused(f"the worktree of {n} has uncommitted files, or could not be read")
    return want, approval


def record(root: Path | str, grant: ad.Grant, entry: Mapping, repo: str, step: str, attempt: str, *,
           handoff: str | None = None, now: int | None = None) -> dict:
    """`delivery_ledger.record` với lời duyệt mới nhất, đọc và kiểm trong khoá ngay trước khi ghi."""
    with review_evidence.holding(root, entry) as held:
        return delivery_ledger._record(root, grant, entry, step, attempt,
                                       lambda: _checked(held, entry, repo, step, attempt), handoff, now)


def deliver(root: Path | str, grant: ad.Grant, entry: Mapping, repo: str, step: str, attempt: str, *,
            transport: delivery.Transport, now: int | None = None) -> dict:
    """`delivery_ledger.deliver` với lời duyệt mới nhất; khoá của run được giữ tới khi kết quả đã ghi. Lời gọi này ném KHÔNG có nghĩa là
    chưa gửi: đọc sổ giao để biết."""
    with review_evidence.holding(root, entry) as held:
        def check():
            return _checked(held, entry, repo, step, attempt)

        def sender(claimed: dict) -> delivery.Transport:
            def last_look(argv: list[str], env: dict[str, str], timeout: float):
                check()
                delivery_ledger._still_claimed(root, grant, claimed, now)       # sau `check`, vì `check` chạy git nên lâu hơn
                held.approved(step, attempt)        # sau cùng: khoá của run vẫn là của mình, phiếu vẫn mới nhất
                return transport(argv, env, timeout)
            return last_look
        return delivery_ledger._deliver(root, grant, entry, repo, step, attempt, check, sender, now)
