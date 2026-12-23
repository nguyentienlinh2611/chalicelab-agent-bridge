"""Việc theo repo chạy cùng lúc dưới một hạn chung: không ném, không chờ việc quá hạn, kể cả lúc tiến trình thoát."""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from agent_bridge import parallel

SRC = str(Path(__file__).parents[1] / "src")
NAMES = list("hgfedcba")        # tám tên, không theo thứ tự chữ cái


def test_each_runs_in_parallel_under_one_deadline():
    t0 = time.monotonic()
    got = parallel.each(NAMES, lambda n: time.sleep(0.2) or n.upper(), deadline=t0 + 5)
    assert time.monotonic() - t0 < 0.8                          # tuần tự là 1,6 giây
    assert list(got.items()) == [(n, n.upper()) for n in NAMES]

    release, late, broken = threading.Event(), [], ValueError("hỏng")

    def job(name):
        if name == "g":
            late.append(threading.current_thread())
            release.wait(10)
        if name == "c":
            raise broken
        return name.upper()
    t0 = time.monotonic()
    got = parallel.each(NAMES, job, deadline=t0 + 0.4)
    assert 0.4 <= time.monotonic() - t0 < 5                     # chờ tới hạn chung, không chờ việc quá hạn
    assert list(got) == NAMES and isinstance(got["g"], TimeoutError) and got["c"] is broken
    assert {n: v for n, v in got.items() if n not in "gc"} == {n: n.upper() for n in NAMES if n not in "gc"}
    before = dict(got)
    release.set()
    late[0].join(10)
    assert not late[0].is_alive() and got == before             # kết quả tới muộn không đổi dict đã trả


def test_each_never_raises(monkeypatch):
    def leave(name):
        raise SystemExit(3)
    assert parallel.each([], leave, deadline=time.monotonic()) == {}
    got = parallel.each(iter("a"), leave, deadline=time.monotonic() + 5)
    assert isinstance(got["a"], SystemExit)
    real = threading.Thread.start

    def start(self):                                            # máy hết luồng ở việc thứ hai
        if "b" in self.name.split("-"):
            raise RuntimeError("can't start new thread")
        real(self)
    monkeypatch.setattr(threading.Thread, "start", start)
    got = parallel.each("abc", str.upper, deadline=time.monotonic() + 5)
    assert (got["a"], got["c"]) == ("A", "C") and isinstance(got["b"], RuntimeError)


def test_a_hung_job_does_not_hold_the_process_at_exit():
    """Lệnh `finish` của cổng và lệnh ở máy là tiến trình ngắn: một việc treo không được giữ chúng lúc thoát."""
    code = ("import threading, time\nfrom agent_bridge import parallel\n"
            "got = parallel.each(['a'], lambda n: threading.Event().wait(), deadline=time.monotonic() + 0.05)\n"
            "print(type(got['a']).__name__)")
    p = subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": SRC}, capture_output=True,
                       text=True, stdin=subprocess.DEVNULL, timeout=10)
    assert (p.returncode, p.stdout.strip()) == (0, "TimeoutError"), p.stderr
