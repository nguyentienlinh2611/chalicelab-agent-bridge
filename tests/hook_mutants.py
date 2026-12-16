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
    # Vòng sửa 2 của Task 14 đổi hook sang shlex: danh sách viết lại theo mã mới.
    # --- danh sách lệnh gh (giữ từ vòng 5)
    ("known-drops-skill", "project release repo skill cache", "project release repo cache"),
    ("known-drops-licenses-preview", "label licenses preview", "label"),
    ("secret-is-free", 'GH_FREE = {"search", "status"}', 'GH_FREE = {"search", "status", "secret"}'),
    ("read-tail-allows-letters", r'READ_TAIL = re.compile(r"[.,:;!?)]*\Z")', r'READ_TAIL = re.compile(r"[\w.,:;!?)-]*\Z")'),
    ("gh-name-unanchored", r'GH_NAME = re.compile(r"(?:^|[^\w-])gh\Z")', r'GH_NAME = re.compile(r"gh\Z")'),
    ("git-name-bare-only", r'GIT_NAME = re.compile(r"(?:^|[^\w-])git\Z")', r'GIT_NAME = re.compile(r"^git\Z")'),
    ("attr-source-not-valued", '"--attr-source", "--shallow-file"', '"--shallow-file"'),
    ("push-family-push-only", 'PUSHES = ("push", "send-pack", "http-push")', 'PUSHES = ("push",)'),
    # --- từ đục (vòng 2: shlex)
    ("special-drops-dollar", 'SPECIAL = re.compile(r"[$`{}*?\\[]")', 'SPECIAL = re.compile(r"[`{}*?\\[]")'),
    ("glob-reads-as-dollar", '        elif c in "{}*?[":\n            return "glob"',
     '        elif c in "{}*?[":\n            kind = "dollar"'),
    ("backslash-not-escape", "            i += 1                                            # shlex bỏ `\\`",
     "            pass                                              # shlex bỏ `\\`"),
    ("dquote-dollar-clean", '            elif c in "$`":\n                kind = "dollar"\n        elif',
     '            elif c in "$`":\n                pass\n        elif'),
    ("bare-dollar-clean", '        elif c in "$`":\n            kind = "dollar"\n        i += 1',
     '        elif c in "$`":\n            pass\n        i += 1'),
    ("unbalanced-never", '    return raw.count("$(") > raw.count(")") or raw.count("`") % 2 == 1 or "$\'" in raw',
     "    return False"),
    ("unbalanced-ignores-ansi-quote", ' or raw.count("`") % 2 == 1 or "$\'" in raw', ' or raw.count("`") % 2 == 1'),
    # --- trần
    ("step-cap-lifted", "MAX_STEPS = 64 ", "MAX_STEPS = 10**9 "),
    ("too-long-allows", 'return f"a `{word}` command with more than {MAX_STEPS} options or words to check"', 'return ""'),
    ("depth-cap-lifted", "MAX_DEPTH = 4\n", "MAX_DEPTH = 100\n"),
    ("budget-ignored", "    if budget.left < 0 or depth > MAX_DEPTH:", "    if depth > MAX_DEPTH:"),
    ("nested-cap-lifted", "MAX_NESTED = 1000 ", "MAX_NESTED = 10**9 "),
    ("unparseable-allows", '        return "an unparseable `gh`/`git` command (unbalanced quotes or a trailing backslash)"',
     '        return ""'),
    ("nested-rescan-off", "    if any(c in text for c in \"'\\\"\\\\\"):", "    if False:"),
    ("nested-pattern-skips-quotes", r'''NESTED_CMD = re.compile(r"g(?:h|it)[\s;&|()<>'\"\\]+''',
     r'''NESTED_CMD = re.compile(r"g(?:h|it)[\s;&|()<>]+'''),
    ("line-continuation-kept", '    command = command.replace("\\\\\\n", "")', "    command = command"),
    # --- ranh giới lệnh, chuyển hướng, `$(…)`
    ("newline-not-a-boundary", "        return j >= len(self.t) or self.t[j].nl or", "        return j >= len(self.t) or"),
    ("redirect-no-clobber-or-procsub", '                                                                          self.text in (">|", "<(", ">("))',
     '                                                                          False)'),
    ("fd-need-not-be-glued", "t[k + 1].redirect and t[k + 1].glued:", "t[k + 1].redirect:"),
    ("murky-target-skipped", "            if t[k + 1].murky and strict:", "            if False:"),
    ("procsub-skipped-before-sub", '            if "(" in t[k].text:\n                if strict:',
     '            if "(" in t[k].text:\n                if False:'),
    ("glued-never", "        return bool(self.i) and self.toks.span(self.i)[0] == self.toks.span(self.i - 1)[1]",
     "        return False"),
    ("word-end-no-subst", "        j += 1\n        while j < len(t) and words[j - 1][-1:]",
     "        return j + 1\n        while j < len(t) and words[j - 1][-1:]"),
    # --- gh
    ("selector-murky-ok", "        if t.punct or t.murky:\n            return None", "        if t.punct:\n            return None"),
    ("selector-value-unchecked", "            if not self.end(j + 1) and not self.t[j + 1].punct and _value_ok(self.t[j + 1]):",
     "            if not self.end(j + 1):"),
    ("selector-value-may-be-flag", "t.text[0] not in \"-=\"", "t.text[0] not in \"=\""),
    ("selector-attached-dash-ok", 't.text[len(name)] not in "-="', 't.text[len(name)] not in "="'),
    ("bare-selector-allowed", '            return (f"`gh {sel}` before the subcommand" if sel else ""), j',
     '            return "", j'),
    ("empty-sub-allowed", '        if w.murky or w.text == "":', "        if w.murky:"),
    ("murky-redirect-before-sub-allowed", '                return f"`gh {bad}` before the subcommand", j',
     "                break"),
    ("version-tail-ignored", "                if not bad and self.end(after):", "                if not bad:"),
    ("flag-before-sub-allowed", '            return f"`gh {flag.group()}` before the subcommand", j', '            return "", j'),
    ("sub-prefix-allowed", "        if len(sub) < len(w.text):", "        if False:"),
    ("help-never-ignored", "            if sub not in HELP_NEVER and (e := self.help_tail(j + 1)) is not None:",
     "            if (e := self.help_tail(j + 1)) is not None:"),
    ("help-after-end-of-options", ' and "--end-of-options" not in words and (', " and ("),
    ("help-as-option-value", '                len(words) == 1 or not words[-2].startswith("-")):', "                True):"),
    ("help-tail-any-word", "            if x.punct or x.murky or not PLAIN.match(x.text) or (only and words):",
     "            if x.punct or (only and words):"),
    ("git-help-any-word", "            return j if len(words) == 1 and words[0] in only else None",
     "            return j if words else None"),
    ("http-push-h-is-help", '("--help",) if name == "http-push" else ("--help", "-h")', '("--help", "-h")'),
    # --- gh auth status
    ("auth-not-checked", '        if sub == "auth" and jv + 1 >= self.clean:', "        if False:"),
    ("auth-clean-to-end", "        self.clean = j\n", "        self.clean = len(t)\n"),
    ("show-token-exact", r'SHOW_TOKEN = re.compile(r"--show-token|-(?!-)[A-Za-z]*t")', r'SHOW_TOKEN = re.compile(r"--show-token\Z|-t\Z")'),
    ("auth-crosses-newline", "            if not whole and depth == 0 and x.nl:", "            if False:"),
    ("auth-paren-ignored", '                    if c == "(":\n                        depth += 1', '                    if c == "(":\n                        pass'),
    ("auth-stops-anywhere", "                    elif depth == 0 and not whole:", "                    elif True:"),
    ("auth-never-whole", "                whole = whole or x.unbalanced", "                pass"),
    # --- git
    ("git-glob-ok", '            if w.murky == "glob":\n                return f"`git {w.core}`", j',
     '            if False:\n                return f"`git {w.core}`", j'),
    ("git-glob-value-ok", '                    if t[nxt].murky == "glob":\n                        return f"`git {t[nxt].core}`", nxt',
     '                    if False:\n                        return f"`git {t[nxt].core}`", nxt'),
    ("git-murk-off", "            murk = murk or w.unbalanced\n            if w.murky or w.text.startswith(\"-\"):\n                nxt = self.word_end(j)\n                if not w.murky and w.text in GIT_VALUED",
     "            if w.murky or w.text.startswith(\"-\"):\n                nxt = self.word_end(j)\n                if not w.murky and w.text in GIT_VALUED"),
    ("git-valued-not-consumed", "                if not w.murky and w.text in GIT_VALUED and not self.end(nxt):",
     "                if False:"),
    ("fallback-finds-nothing", "        for word in self.t.words[k:self.searched]:", "        for word in ():"),
    ("lfs-not-checked", 'if name in ("subtree", "lfs"):', 'if name == "subtree":'),
    ("subtree-annotate-dropped", 'SUBTREE_LONG = ("prefix", "annotate", "branch", "onto", "message")',
     'SUBTREE_LONG = ("prefix", "branch", "onto", "message")'),
    ("subtree-no-abbrev", "any(long.startswith(name) for long in SUBTREE_LONG)", "name in SUBTREE_LONG"),
    ("subtree-no-cluster", "            return i == len(letters) - 1", "            return len(letters) == 1"),
    ("subtree-S-not-a-stop", '        if c not in "hqd":\n            return False', '        if False:\n            return False'),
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
            hook.write_text(hook.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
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
    unknown = set(args.names) - {m[0] for m in MUTANTS}
    if unknown:
        print(f"không có bản đột biến tên: {sorted(unknown)}")
        return 2
    chosen = [m for m in MUTANTS if not args.names or m[0] in args.names]
    if not chosen:
        print("không chọn được bản đột biến nào")
        return 2
    head = subprocess.run(["git", "-C", str(REPO), "show", f"HEAD:{HOOK}"], capture_output=True, text=True, check=True)
    bad = [f"{n}: {head.stdout.count(old)} lần" for n, old, _ in chosen if head.stdout.count(old) != 1]
    if bad:                                                   # kiểm hết trước khi chạy pytest nào
        print("chuỗi cũ phải có đúng một lần trong hook ở HEAD:", *bad, sep="\n  ")
        return 2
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
