"""Lượt đo của AB-QA2A-R1: chỉ các test liên quan trực tiếp, gỡ từng rào chắn mới, `git diff --check` với base. In nguyên
văn từng lệnh, mã thoát và số giây. Chỉ dùng git ở máy và một thư mục tạm riêng (tự xoá): không mạng, không hộp, không
state thật. Chạy từ gốc repo, worktree sạch:

    TMPDIR=/var/tmp timeout -k 5 120 <python có pytest> docs/evidence/2027-01-01-ab-qa2a-r1-check.py

Thoát 0 khi mọi test qua, mọi bản gỡ hỏng ở test được chọn, và `git diff --check` trả 0."""
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = "4b2aaf13279c9407efa34116d683bfa2b6abd88a"
WORKERS = 8
TESTS = {
    "advisory": ["tests/test_advisory.py"],
    "ledgers": ["tests/test_checkpoint.py", "tests/test_question_router.py", "-k", "crash or sync or replay or complete"],
    "gate": ["tests/test_hostexec.py", "-k", "finish or chain or cgroup or swept or sweep"],
}
ADV, GATE = "src/agent_bridge/advisory.py", "src/agent_bridge/hostexec.py"
# (tên, tệp, chữ gốc có đúng một lần, chữ thay, -k của các test phải hỏng)
GUARDS = [
    ("visible-is-proof", ADV, "    try:\n        d = os.open(where,", "    return\n    try:\n        d = os.open(where,",
     "never_became or confirmed_again or replay_after"),
    ("receipt-not-confirmed", ADV, '    _durable(priv, _root(priv, entry), f"settled-{step}.json", cp.digest(raw))\n', "",
     "never_became or up_to_the_state"),
    ("questions-not-confirmed", ADV, "    _durable(priv, root / chain, qr._FILE, book.ledger_hash)\n", "", "up_to_the_state"),
    ("ledger-not-confirmed", ADV, "    _durable(priv, root / chain, cp._LEDGER, point.ledger_hash)\n", "", "up_to_the_state"),
    ("file-not-synced", ADV, "                os.fsync(f.fileno())\n", "", "up_to_the_state"),
    ("directory-not-synced", ADV, "            os.fsync(d)\n        finally:\n            os.close(d)\n        top",
     "            pass\n        finally:\n            os.close(d)\n        top", "up_to_the_state"),
    ("parents-not-synced", ADV, "        top = Path(priv).parents[1]\n", "        return\n", "up_to_the_state"),
    ("any-bytes", ADV, "if cp.digest(f.read(cp.LEDGER_MAX + 1)) != proof:", "if False:", "exact_bytes"),
    ("ledgers-not-bound", ADV, "        _bound(priv, entry, r, doc)\n", "        pass\n", "another_attempt"),
    ("no-fence", GATE, '            if row is not None and row["host"].get("finalized_at") is None:', "            if False:",
     "closing_table"),
    ("finish-without-the-lock", GATE, "                if not got:\n", "                if False:\n", "holds_the_chain"),
]
ROOT = Path.cwd()
T = Path(tempfile.mkdtemp(prefix="ab-qa2a-r1-"))
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": str(T)}
PYTEST = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q"]


def run(argv: list[str], cwd: Path = ROOT) -> tuple[int, str, str]:
    """(mã thoát, đầu ra, dòng ghi lại). Mã 124: `timeout` đã dừng lệnh."""
    t0 = time.monotonic()
    p = subprocess.run(argv, cwd=cwd, env=ENV | {"PYTHONPATH": str(cwd / "src")}, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    where = "" if cwd == ROOT else f"cd {cwd} && "
    return p.returncode, p.stdout, (f"exit={p.returncode} {time.monotonic() - t0:.1f}s $ {where}"
                                    f"PYTHONPATH={cwd / 'src'} {shlex.join(argv)}")


def part(file: Path) -> tuple[int, str, str]:
    return run(["timeout", "-k", "5", "60", *PYTEST, "-o", "tmp_path_retention_policy=failed", f"--basetemp={file}.d", f"@{file}"])


def tests(pool, name: str, select: list[str]) -> bool:
    code, out, line = run(["timeout", "-k", "5", "30", *PYTEST, "--collect-only", *select])
    ids = [x for x in out.splitlines() if "::" in x]
    print(f"\n## {name}: collected {len(ids)}\n{line}")
    files = [T / f"{name}.{k}" for k in range(WORKERS)]
    for k, f in enumerate(files):
        f.write_text("".join(f"{x}\n" for x in ids[k::WORKERS]))
    done = list(pool.map(part, files))
    passed = sum(int(n) for _, o, _ in done for n in re.findall(r"(\d+) passed", o))
    for _, o, line in done:
        print(line, *[x for x in o.splitlines() if x.startswith(("FAILED", "ERROR"))], sep="\n")
    print(f"=> {passed} passed of {len(ids)}")
    return code == 0 and len(ids) >= WORKERS and passed == len(ids) and all(c == 0 for c, _, _ in done)


def guard(row: tuple) -> tuple[bool, str]:
    name, file, old, new, pick = row
    tree = T / f"m-{name}"
    tree.mkdir()
    for d in ("src", "deploy", "tests", "docs", "pyproject.toml"):
        (shutil.copytree if (ROOT / d).is_dir() else shutil.copy)(ROOT / d, tree / d)
    text = (tree / file).read_text()
    assert text.count(old) == 1, (name, text.count(old))
    (tree / file).write_text(text.replace(old, new))
    code, out, line = run(["timeout", "-k", "5", "60", *PYTEST, "-o", "tmp_path_retention_policy=failed",
                           f"--basetemp={T}/b-{name}", "tests/test_advisory.py", "-k", pick], tree)
    failed = [x.split("::")[1].split(" - ")[0] for x in out.splitlines() if x.startswith("FAILED")]
    tail = out.strip().splitlines()[-1] if out.strip() else ""
    return code == 1 and bool(failed), "\n".join(
        [f"\n### {name}\n{file}: {old!r} -> {new!r}", line, tail, *(f"  FAILED {x}" for x in failed)])


def main() -> int:
    t0, ok = time.monotonic(), True
    try:
        for argv in (["git", "rev-parse", "HEAD"], ["git", "status", "--porcelain"], ["git", "diff", "--check", BASE, "HEAD"]):
            code, out, line = run(["timeout", "20", *argv])
            ok &= code == 0 and (argv[1] == "rev-parse" or not out)
            print(line, *([out.strip()] if out.strip() else []), sep="\n")
        with ThreadPoolExecutor(WORKERS) as pool:
            for name, select in TESTS.items():
                ok &= tests(pool, name, select)
            print("\n## guards removed one at a time (every run must fail)")
            for good, text in pool.map(guard, GUARDS):
                ok &= good
                print(text)
    finally:
        shutil.rmtree(T, ignore_errors=True)
    print(f"\ntotal {time.monotonic() - t0:.1f}s, {'OK' if ok else 'NOT OK'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
