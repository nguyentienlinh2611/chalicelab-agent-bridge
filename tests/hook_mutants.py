#!/usr/bin/env python3
"""Đột biến hook chặn ghi (Task 14, spec mục 17.3). Không phải test pytest: chạy tay ở nghiệm thu,
`.venv/bin/python tests/hook_mutants.py [-j N] [tên …]`.

Với mỗi bản đột biến `(tên, chuỗi cũ, chuỗi mới)`: dựng bản sao của HEAD (`git archive HEAD | tar -x`) vào thư mục tạm,
thay chuỗi trong `deploy/hooks/deny_remote_writes.py` (chuỗi cũ không có, hay có hơn một lần, là lỗi: danh sách không
được mục theo mã), rồi chạy `pytest -q tests/test_hostexec.py -k hook tests/test_hook_oracle.py` với
`PYTHONDONTWRITEBYTECODE=1`. Bộ test đỏ là bản đột biến chết. In ra bản nào sống; mã thoát khác 0 khi có bản sống hay
khi bản sao chưa đột biến đã đỏ. Chỉ thử HEAD: commit trước khi chạy.
"""
import argparse
import concurrent.futures
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HOOK = "deploy/hooks/deny_remote_writes.py"

MUTANTS = [
    # --- đã giết ở vòng 3–4 (task-11b-fix2-report.md, task-11b-fix2-review-r4.json)
    ("read-verb-group-dropped", 'READ_VERB = {sub: re.compile(r"(?:" + "|".join(sorted(verbs)) + r")(?!',
     'READ_VERB = {sub: re.compile(r"" + "|".join(sorted(verbs)) + r"(?!'),
    ("sel-value-allows-quotes", r'''_SEL_VALUE = r"[^\s'\"$`();&|<>\\{}*?\[=-]"''', r'''_SEL_VALUE = r"[^\s$`();&|<>\\{}*?\[=-]"'''),
    ("sel-value-allows-leading-eq", r'''_SEL_VALUE = r"[^\s'\"$`();&|<>\\{}*?\[=-]"''',
     r'''_SEL_VALUE = r"[^\s'\"$`();&|<>\\{}*?\[-]"'''),
    ("sel-value-allows-dollar", r'''_SEL_VALUE = r"[^\s'\"$`();&|<>\\{}*?\[=-]"''',
     r'''_SEL_VALUE = r"[^\s'\"`();&|<>\\{}*?\[=-]"'''),
    ("verb-lookahead-without-dollar", r'''r")(?![\w`$\\-]|''', r'''r")(?![\w`\\-]|'''),
    ("resume-at-word-end-after-read", "        pos = after.start(1) + read.end()", "        pos = after.end()"),
    ("stop-after-first-read-gh", "        pos = after.start(1) + read.end()", "        return \"\""),
    ("flag-check-removed", '            return f"`gh {FLAG.match(token).group()}` before the subcommand"',
     "            pos = i\n            continue"),
    ("bare-selector-allowed", '                return f"`gh {sel}` before the subcommand"', "                pass"),
    ("unknown-word-resumes-at-word-end", "        if sub is None:                                       "
     "# không phải lệnh gh đã biết: chữ thường\n            pos = i",
     "        if sub is None:                                       # không phải lệnh gh đã biết: chữ thường\n"
     "            pos = word.end()"),
    ("verb-read-from-word-end", "        j, _ = _skip(command, word.start(1) + len(sub), selectors=False)",
     "        j, _ = _skip(command, word.end(), selectors=False)"),
    # --- đã giết ở vòng 5
    ("bad-redir-removed", "        if bad := BAD_REDIR.match(command, i):", "        if bad := None:"),
    ("redir-not-skipped-before-sub", "        m = (SELECTOR.match(command, i) if selectors else None) or REDIR.match(command, i)",
     "        m = SELECTOR.match(command, i) if selectors else None"),
    ("glob-check-removed", "        if GLOB.search(token):", "        if False:"),
    ("apostrophe-s-dropped", r'''|'(?![\s)]|$|s" + _END''', r'''|'(?![\s)]|$" + _END'''),
    ("no-redir-before-verb", "        j, _ = _skip(command, word.start(1) + len(sub), selectors=False)",
     "        j = word.start(1) + len(sub)"),
    ("bare-flag-path-blocks", "                pos = word.start(1) + 2\n                continue",
     "                return \"`gh --version`\""),
    ("attr-source-not-valued", "exec-path|attr-source|shallow-file", "exec-path|shallow-file"),
    ("secret-is-free", 'GH_FREE = {"search", "status"}', 'GH_FREE = {"search", "status", "secret"}'),
    ("double-quote-rule-loosened", r'''|\"(?![\s)]|$)|''', r'''|\"(?!x)|'''),
    ("free-resumes-at-word-end", "            pos = word.start(1) + len(sub)\n            continue",
     "            pos = word.end()\n            continue"),
    # --- còn sống ở soát vòng 5 (hook-r5-review.json reviews[1]): KNOWN, run, lfs, 's
    ("known-drops-skill", "project release repo skill cache", "project release repo cache"),
    ("known-drops-licenses-preview", "label licenses preview", "label"),
    ("known-drops-attestation-group", "alias api attestation completion config copilot event", "alias api config event"),
    ("run-allows-rerun", '"run": {"view", "list", "watch", "download"}', '"run": {"view", "list", "watch", "download", "rerun"}'),
    ("lfs-takes-no-options", "SUB_VALUED if name == \"subtree\" else None)) is None:",
     "SUB_VALUED if name == \"subtree\" else None)) is None or name == \"lfs\":"),
    ("apostrophe-s-end-dropped", r'''|'(?![\s)]|$|s" + _END''', r'''|'(?![\s)]|$|s"'''),
    # --- việc mang sang Task 14
    ("alias-agent-dropped", '"agent": "agent-task",\n           "agents"', '"agents"'),
    ("alias-cs-dropped", 'ALIASES = {"cs": "codespace", ', "ALIASES = {"),
    ("aliases-not-known", '"ruleset search secret ssh-key status variable").split() + list(ALIASES)',
     '"ruleset search secret ssh-key status variable").split()'),
    ("dyn-word-allowed", '"$" in shown.group(1) or "`" in shown.group(1) or GLUED_PAREN.match(shown.group(1))',
     'GLUED_PAREN.match(shown.group(1))'),
    ("dyn-backtick-allowed", '"$" in shown.group(1) or "`" in shown.group(1) or', '"$" in shown.group(1) or'),
    ("show-token-unchecked", "            if flag := SHOW_TOKEN.search(command, pos, clean):",
     "            if flag := None:"),
    ("show-token-segment-cached-forever", "            clean = end.start() if end else len(command)",
     "            clean = len(command)"),
    ("shallow-file-not-valued", "attr-source|shallow-file", "attr-source"),
    ("super-prefix-not-valued", r'''r"|super-prefix))(?=\s)''', r'''r"|x-never))(?=\s)'''),
    ("backslash-piece-dropped", r"""`[^`]*`|\\.|[^\s'"`\\])""", r"""`[^`]*`|[^\s'"`\\])"""),
    ("git-redir-plain-target-only", r'''<<-?|<>|[<>])\s*" + _GWORD + ")")''', r'''<<-?|<>|[<>])\s*" + _PLAIN + "+)")'''),
    ("git-dyn-word-not-skipped", "and (\"$\" in m.group(1) or \"`\" in m.group(1)):", "and False:"),
    ("git-scan-unmemoised", '        while ("git", i) not in seen:\n            seen.add(("git", i))',
     "        for _ in iter(int, 1):"),
    ("help-tail-ignores-double-dash", 'and "--" not in words and (', "and ("),
    ("help-tail-ignores-flag-before", "len(words) == 1 or not words[-2].startswith(\"-\"))", "True)"),
    ("help-tail-accepts-hash", r'''[ \t]+[\w./:@%+,=-]+)*+''', r'''[ \t]+[\w./:@%+,=#-]+)*+'''),
    ("help-tail-not-last-word", 'words[-1] in ("--help", "-h")', 'any(w in ("--help", "-h") for w in words)'),
    ("help-allowed-for-api", 'HELP_NEVER = {"api", "extension", "extensions", "ext", "copilot"}',
     'HELP_NEVER = {"extension", "extensions", "ext", "copilot"}'),
    ("git-help-tail-ignored", "                if (end := _help_tail(command, i)) is not None:",
     "                if (end := None) is not None:"),
    ("pr-checkout-not-read", '"status", "checkout"}', '"status"}'),
]


def build(dest: Path) -> None:
    archive = subprocess.Popen(["git", "-C", str(REPO), "archive", "HEAD"], stdout=subprocess.PIPE)
    subprocess.run(["tar", "-x", "-C", str(dest)], stdin=archive.stdout, check=True)
    archive.stdout.close()
    if archive.wait() != 0:
        raise SystemExit("git archive HEAD lỗi")


def run(name: str, old: str | None, new: str | None) -> tuple[str, bool, str]:
    """(tên, sống?, dòng cuối của pytest)."""
    with tempfile.TemporaryDirectory(prefix="hook-mutant-") as d:
        dest = Path(d)
        build(dest)
        hook = dest / HOOK
        if old is not None:
            text = hook.read_text(encoding="utf-8")
            if text.count(old) != 1:
                raise SystemExit(f"{name}: chuỗi cũ có {text.count(old)} lần trong {HOOK}, phải đúng một lần")
            hook.write_text(text.replace(old, new), encoding="utf-8")
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
                            "tests/test_hostexec.py", "-k", "hook", "tests/test_hook_oracle.py"],
                           cwd=dest, env=env, capture_output=True, text=True, timeout=1800)
        last = (p.stdout.strip().splitlines() or [""])[-1]
        return name, p.returncode == 0, last


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-j", type=int, default=3)
    ap.add_argument("names", nargs="*")
    args = ap.parse_args()
    chosen = [m for m in MUTANTS if not args.names or m[0] in args.names]
    name, alive, last = run("(không đột biến)", None, None)
    print(f"bản sao HEAD chưa đột biến: {last}")
    if not alive:
        print("bản sao chưa đột biến đã đỏ: dừng")
        return 2
    survivors = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.j) as pool:
        for name, alive, last in pool.map(lambda m: run(*m), chosen):
            print(f"{'SỐNG' if alive else 'chết'}  {name}: {last}")
            if alive:
                survivors.append(name)
    print(f"{len(chosen) - len(survivors)}/{len(chosen)} bản đột biến chết; sống: {survivors or 'không'}")
    return 1 if survivors else 0


if __name__ == "__main__":
    sys.exit(main())
