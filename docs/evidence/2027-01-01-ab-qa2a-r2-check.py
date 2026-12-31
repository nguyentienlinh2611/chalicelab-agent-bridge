"""Lượt đo của AB-QA2A-R2: chỉ các node trực tiếp của test_hostexec/test_advisory, gỡ từng rào mới, `git diff --check`
với base. In nguyên văn từng lệnh, hạn, mã thoát, số giây và số test. Không mạng, hộp hay state thật; scratch riêng
trong /var/tmp, tự xoá. Chạy từ gốc repo, worktree sạch:

    TMPDIR=/var/tmp timeout -k 5 100 <python có pytest> docs/evidence/2027-01-01-ab-qa2a-r2-check.py

Thoát 0 khi mọi test qua, mọi bản gỡ làm đỏ test được chọn, và `git diff --check` trả 0."""
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BASE = "4b2aaf13279c9407efa34116d683bfa2b6abd88a"
R1 = "e3d5507f9eb730b2a63b4e9bb33866c2dddd6b2f"
NEW = ("claim_that_is_not_durable or synced_before_the_writer or finalized_while_the_claim or "
       "crash_right_after_the_claim or lost_receipt_or_ledger")
# đường cũ phải còn nguyên: O_EXCL, khoá chuỗi, đọc lại sổ, happy path, biên nhận/sổ/finalize của R1
KEPT = ("capped_at_propose or prompt_cannot_be_read or holds_the_chain or rereads_the_book or builds_the_session or "
        "technical_question_is_answered or without_advice or never_became_durable or failure_that_passes or "
        "continuation_whose_receipt or durability_is_confirmed or replay_after_a_failure or every_file_and_every or "
        "no_writer_can_start or finish_proves_nothing")
FILES = ["tests/test_hostexec.py", "tests/test_advisory.py"]
GATE = "src/agent_bridge/hostexec.py"
# (tên, chữ gốc có đúng một lần, chữ thay, -k của các test phải hỏng)
GUARDS = [
    ("no-sync", "            os.fsync(fd)\n        for parent", "            pass\n        for parent",
     "claim_that_is_not_durable or synced_before_the_writer"),
    ("file-only", "        for fd in reversed(fds):\n", "        for fd in fds[-1:]:\n",
     "claim_that_is_not_durable or synced_before_the_writer"),
    ("no-identity", '                raise OSError("claim path changed")', "                pass", "renamed"),
    ("no-privacy", '            raise OSError("claim is not a private regular file")', "            pass", "claim_that_is_not_durable and mode"),
    ("no-reread", '        entry = authorise(run_id, "claude", now())      # fsync', "        pass      # fsync",
     "finalized_while_the_claim"),
]
ROOT = Path.cwd()
T = Path(tempfile.mkdtemp(prefix="ab-qa2a-r2-", dir="/var/tmp"))
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": str(T)}
PYTEST = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q"]


def run(argv: list[str], limit: int, cwd: Path = ROOT) -> tuple[int, str]:
    """(mã thoát, đầu ra); in lệnh, hạn, mã thoát, giây. Mã 124: `timeout` đã dừng lệnh."""
    argv = ["timeout", "-k", "5", str(limit), *argv]
    t0 = time.monotonic()
    p = subprocess.run(argv, cwd=cwd, env=ENV | {"PYTHONPATH": str(cwd / "src")}, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    where = "" if cwd == ROOT else f"cd {cwd} && "
    print(f"exit={p.returncode} {time.monotonic() - t0:.1f}s $ {where}PYTHONPATH={cwd / 'src'} TMPDIR={T} "
          f"{shlex.join(argv)}")
    return p.returncode, p.stdout


def last(out: str) -> str:
    return out.strip().splitlines()[-1] if out.strip() else "(no output)"


def main() -> int:
    t0, ok = time.monotonic(), True
    try:
        for argv in (["git", "rev-parse", "HEAD"], ["git", "status", "--porcelain"], ["git", "diff", "--check", BASE, "HEAD"],
                     ["git", "merge-base", "--is-ancestor", R1, "HEAD"], ["git", "rev-list", "--reverse", f"{BASE}..{R1}"],
                     ["git", "rev-parse", f"{R1}^{{tree}}"]):
            code, out = run(argv, 20)
            ok &= code == 0 and (argv[1] not in ("status", "diff") or not out)
            print(out, end="")
        for k, (name, pick) in enumerate((("new", NEW), ("kept", KEPT))):
            code, out = run([*PYTEST, f"--basetemp={T}/b{k}", *FILES, "-k", pick], 60)
            ok &= code == 0
            print(f"## {name}: {last(out)}")
        print("\n## guards removed one at a time (every run must fail)")
        for name, old, new, pick in GUARDS:
            tree = T / f"m-{name}"
            tree.mkdir()
            for d in ("src", "deploy", "tests", "pyproject.toml"):
                (shutil.copytree if (ROOT / d).is_dir() else shutil.copy)(ROOT / d, tree / d)
            text = (tree / GATE).read_text()
            assert text.count(old) == 1, (name, text.count(old))
            (tree / GATE).write_text(text.replace(old, new))
            print(f"### {name}: {old!r} -> {new!r}")
            code, out = run([*PYTEST, f"--basetemp={T}/g-{name}", "tests/test_hostexec.py", "-k", pick], 30, tree)
            ok &= code == 1
            print(last(out), *(x.split(" - ")[0] for x in out.splitlines() if x.startswith("FAILED")), sep="\n")
    finally:
        shutil.rmtree(T, ignore_errors=True)
    print(f"\ntotal {time.monotonic() - t0:.1f}s, {'OK' if ok else 'NOT OK'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
