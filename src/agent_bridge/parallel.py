"""Chạy cùng một việc cho nhiều repo của một run, cùng lúc, dưới một hạn chung."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable
from typing import TypeVar

T = TypeVar("T")


def each(names: Iterable[str], fn: Callable[[str], T], *, deadline: float) -> dict[str, T | BaseException]:
    """{tên: `fn(tên)`}, theo thứ tự của `names`; mỗi tên một luồng (một run có tối đa 8 repo). `deadline` là giờ
    `time.monotonic()`. Không bao giờ ném: việc ném lỗi thì giá trị là lỗi đó, việc chưa xong lúc `deadline` là
    `TimeoutError`, và kết quả tới muộn của nó không đổi dict đã trả.

    Luồng quá hạn không bị giết: lệnh mạng bên trong `fn` phải có hạn riêng, không dài hơn `deadline` (tiến trình thoát
    trước hạn đó thì không còn ai giết lệnh con; `rundir.remote_view` tính cả phần đọc cấu hình vào hạn của nó). Lệnh
    git chỉ đọc trên máy (như phần đọc cấu hình đó) thì giữ hạn `rundir.GIT_TIMEOUT` dài hơn: đĩa treo thì nó sống quá
    `deadline`, nhưng nó không ghi gì. Luồng daemon, không
    ThreadPoolExecutor: executor chờ mọi luồng lúc tiến trình thoát, nên một `ls-remote` treo sẽ giữ việc `finish` của
    cổng và lệnh ở máy."""
    names, done, threads = list(names), {}, []

    def run(name: str) -> None:
        try:
            done[name] = fn(name)
        except BaseException as e:  # noqa: BLE001 — kể cả SystemExit: người gọi xem từng kết quả
            done[name] = e

    for name in names:
        t = threading.Thread(target=run, args=(name,), name=f"each-{name}", daemon=True)
        try:
            t.start()
        except RuntimeError as e:   # máy hết luồng: chỉ việc này hỏng
            done[name] = e
        else:
            threads.append(t)
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))
    return {name: done.get(name, TimeoutError("the deadline passed")) for name in names}
