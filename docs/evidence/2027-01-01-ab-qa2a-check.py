"""Lượt đo của AB-QA2A: test liên quan, gỡ từng rào chắn, `git diff --check` với base. In nguyên văn từng lệnh, mã thoát
và số giây. Chỉ dùng thư mục tạm và git ở máy: không mạng, không hộp, không state thật. Chạy từ gốc repo, worktree sạch:

    timeout -k 5 240 <python có pytest> docs/evidence/2027-01-01-ab-qa2a-check.py

Thoát 0 khi mọi test qua, mọi bản gỡ hỏng đúng ở test được chọn, và `git diff --check` trả 0."""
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
PARTS = 10
RELATED = ["tests/test_advisory.py", "tests/test_question_router.py", "tests/test_checkpoint.py", "tests/test_review_loop.py",
           "tests/test_hostexec.py", "tests/test_options.py", "tests/test_telegram.py"]
GATEWAY = ["tests/test_gateway.py", "-k", "host or advice or continu or approv or status or evidence"]
ADV, GATE, FLOW, QR = ("src/agent_bridge/advisory.py", "src/agent_bridge/hostexec.py",
                       "deploy/box/workflows/review_loop.py", "src/agent_bridge/question_router.py")
# (tên, tệp, chữ gốc có đúng một lần, chữ thay, -k của các test phải hỏng)
GUARDS = [
    ("sweep-skipped-is-proof", GATE, "    if cg is None:\n        return False\n", "    if cg is None:\n        return True\n",
     "skipped_or_unproven"),
    ("group-not-checked", GATE, 'if swept and _group_gone(session.get("pid")):', "if swept:", "skipped_or_unproven"),
    ("gate-serves-unproven", GATE, 'if job in ("snapshot", "check"):', "if False:",
     "never_reviewed or checks_again or blocks_every_later"),
    ("check-serves-unproven", GATE, 'if job in ("snapshot", "check"):', 'if job in ("snapshot",):', "checks_again"),
    ("receipts-not-required", ADV, "    _all_settled(priv, entry)\n", "", "never_reviewed or checks_again or skipped_or_unproven"),
    ("open-turn-ignored", ADV, '    if left != [step] or r["origin"]["run_id"] != entry["run_id"] or r["status"] != "resolved" or '
     'r["consumed"]:', "    if False:",
     "never_reviewed or next_session or another_plan"),
    ("finish-does-not-keep", GATE, "settled, keep = False, True", "settled, keep = False, keep", "checks_again"),
    ("finish-flag-ignored", FLOW, 'final.get("writer_settled") is True', "True", "checks_again"),
    ("dirty-tree-accepted", ADV, 'if any(r["dirty"] for r in tree["repos"].values()):', "if False:", "dirty_worktree"),
    ("foreign-header-keys", GATE, 'if header.keys() != {"v", "job", "run_id", "step", key} or not', "if not",
     "identity_comes_from"),
    ("consume-any-run", QR, 'return r["kind"] == "AGENT_ADVICE" and linked["run_id"] == r["origin"]["run_id"]',
     'return r["kind"] == "AGENT_ADVICE"', "only_same_run"),
    ("raw-question-in-result", FLOW, 'state="parked", question=None, answer=None', 'state="parked", question=q, answer=None',
     "dirty_worktree"),
    ("advice-ends-the-run", FLOW, "consult(n, q)\n                    continue",
     'consult(n, q)\n                    status = "approved"\n                    break', "technical_question or never_replaces"),
]
ROOT = Path.cwd()
T = Path(tempfile.mkdtemp(prefix="ab-qa2a-"))
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
PYTEST = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q"]


def run(argv: list[str], cwd: Path = ROOT) -> tuple[int, str, str]:
    """(mã thoát, đầu ra, dòng ghi lại). Mã 124: `timeout` đã dừng lệnh."""
    t0 = time.monotonic()
    p = subprocess.run(argv, cwd=cwd, env=ENV | {"PYTHONPATH": str(cwd / "src")}, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    where = "" if cwd == ROOT else f"cd {cwd} && "
    return p.returncode, p.stdout, (f"exit={p.returncode} {time.monotonic() - t0:.1f}s $ {where}"
                                    f"PYTHONPATH={cwd / 'src'} {shlex.join(argv)}")


def tests(pool, name: str, limit: int, select: list[str]) -> bool:
    code, out, line = run(["timeout", "-k", "5", "30", *PYTEST, "--collect-only", *select])
    ids = [x for x in out.splitlines() if "::" in x]
    print(f"\n## {name}: collected {len(ids)}\n{line}")
    files = []
    for k in range(PARTS):
        files.append(T / f"{name}.{k}")
        files[k].write_text("".join(f"{x}\n" for x in ids[k::PARTS]))
    done = list(pool.map(lambda f: run(["timeout", "-k", "5", str(limit), *PYTEST, "-o", "tmp_path_retention_policy=failed",
                                        f"--basetemp={f}.d", f"@{f}"]), files))
    passed = sum(int(n) for _, o, _ in done for n in re.findall(r"(\d+) passed", o))
    for _, o, line in done:
        print(line, *[x for x in o.splitlines() if x.startswith(("FAILED", "ERROR"))], sep="\n")
    print(f"=> {passed} passed of {len(ids)}")
    return code == 0 and bool(ids) and passed == len(ids) and all(c == 0 for c, _, _ in done)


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
        with ThreadPoolExecutor(PARTS) as pool:
            ok &= tests(pool, "related", 100, RELATED)
            ok &= tests(pool, "gateway", 60, GATEWAY)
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
