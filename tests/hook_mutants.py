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
    # Vòng sửa 3 của Task 14 (đầu lệnh git/gh chặn mặc định): bỏ bản trỏ vào mã đã xoá, thêm bản cho luật mới.
    ('known-drops-skill', 'project release repo skill cache',
     'project release repo cache'),
    ('known-drops-licenses-preview', 'label licenses preview',
     'label'),
    ('secret-is-free', 'GH_FREE = {"search", "status"}',
     'GH_FREE = {"search", "status", "secret"}'),
    ('read-tail-allows-letters', 'READ_TAIL = re.compile(r"[.,:;!?)]*\\Z")',
     'READ_TAIL = re.compile(r"[\\w.,:;!?)-]*\\Z")'),
    ('gh-name-unanchored', 'GH_NAME = re.compile(r"(?:^|[^\\w-])gh\\Z")',
     'GH_NAME = re.compile(r"gh\\Z")'),
    ('git-name-bare-only', 'GIT_NAME = re.compile(r"(?:^|[^\\w-])git\\Z")',
     'GIT_NAME = re.compile(r"^git\\Z")'),
    ('attr-source-not-valued', '"--attr-source", "--shallow-file"',
     '"--shallow-file"'),
    ('push-family-push-only', 'PUSHES = ("push", "send-pack", "http-push")',
     'PUSHES = ("push",)'),
    ('special-drops-dollar', 'SPECIAL = re.compile(r"[$`{}*?\\[]")',
     'SPECIAL = re.compile(r"[`{}*?\\[]")'),
    ('glob-reads-as-dollar', '        elif c in "{}*?[":\n            return "glob"',
     '        elif c in "{}*?[":\n            kind = "dollar"'),
    ('backslash-not-escape', '            i += 1                                            # shlex bỏ `\\`',
     '            pass                                              # shlex bỏ `\\`'),
    ('dquote-dollar-clean', '            elif c in "$`":\n                kind = "dollar"\n        elif',
     '            elif c in "$`":\n                pass\n        elif'),
    ('bare-dollar-clean', '        elif c in "$`":\n            kind = "dollar"\n        i += 1',
     '        elif c in "$`":\n            pass\n        i += 1'),
    ('step-cap-lifted', 'MAX_STEPS = 64 ',
     'MAX_STEPS = 10**9 '),
    ('depth-cap-lifted', 'MAX_DEPTH = 4\n',
     'MAX_DEPTH = 100\n'),
    ('budget-ignored', '    if budget.left < 0 or depth > MAX_DEPTH:',
     '    if depth > MAX_DEPTH:'),
    ('nested-cap-lifted', 'MAX_NESTED = 1000 ',
     'MAX_NESTED = 10**9 '),
    ('nested-rescan-off', '    if any(c in text for c in "\'\\"\\\\"):',
     '    if False:'),
    ('newline-not-a-boundary', '        return j >= len(self.t) or self.t[j].nl or',
     '        return j >= len(self.t) or'),
    ('redirect-no-clobber-or-procsub', '                                                                          self.text in (">|", "<(", ">("))',
     '                                                                          False)'),
    ('fd-need-not-be-glued', 't[k + 1].redirect and t[k + 1].glued:',
     't[k + 1].redirect:'),
    ('glued-never', '        return bool(self.i) and self.toks.span(self.i)[0] == self.toks.span(self.i - 1)[1]',
     '        return False'),
    ('word-end-no-subst', '        j += 1\n        while j < len(t) and words[j - 1][-1:]',
     '        return j + 1\n        while j < len(t) and words[j - 1][-1:]'),
    ('selector-murky-ok', '        if t.punct or t.murky:\n            return None',
     '        if t.punct:\n            return None'),
    ('selector-value-unchecked', '            if not self.end(j + 1) and not self.t[j + 1].punct and _value_ok(self.t[j + 1]):',
     '            if not self.end(j + 1):'),
    ('selector-value-may-be-flag', 't.text[0] not in "-="',
     't.text[0] not in "="'),
    ('selector-attached-dash-ok', 't.text[len(name)] not in "-="',
     't.text[len(name)] not in "="'),
    ('empty-sub-allowed', '        if w.murky or w.text == "":',
     '        if w.murky:'),
    ('version-tail-ignored', '                if not bad and self.end(after):',
     '                if not bad:'),
    ('sub-prefix-allowed', '        if len(sub) < len(w.text):',
     '        if False:'),
    ('help-after-end-of-options', ' and "--end-of-options" not in words and (',
     ' and ('),
    ('help-as-option-value', '                len(words) == 1 or not words[-2].startswith("-")):',
     '                True):'),
    ('help-tail-any-word', '            if x.punct or x.murky or not PLAIN.match(x.text) or (only and words):',
     '            if x.punct or (only and words):'),
    ('git-help-any-word', '            return j if len(words) == 1 and words[0] in only else None',
     '            return j if words else None'),
    ('http-push-h-is-help', '("--help",) if name == "http-push" else ("--help", "-h")',
     '("--help", "-h")'),
    ('auth-not-checked', '        if sub == "auth" and jv + 1 >= self.clean:',
     '        if False:'),
    ('auth-clean-to-end', '        self.clean = j\n',
     '        self.clean = len(t)\n'),
    ('show-token-exact', 'SHOW_TOKEN = re.compile(r"--show-token|-(?!-)[A-Za-z]*t")',
     'SHOW_TOKEN = re.compile(r"--show-token\\Z|-t\\Z")'),
    ('auth-crosses-newline', 'while j < len(t) and not t[j].nl and not (t[j].punct and not t[j].redirect):',
     'while j < len(t) and not (t[j].punct and not t[j].redirect):'),
    ('auth-stops-at-redirect', 'while j < len(t) and not t[j].nl and not (t[j].punct and not t[j].redirect):',
     'while j < len(t) and not t[j].nl and not t[j].punct:'),
    ('lfs-not-checked', 'if name in ("subtree", "lfs"):',
     'if name == "subtree":'),
    ('subtree-annotate-dropped', 'SUBTREE_LONG = ("prefix", "annotate", "branch", "onto", "message")',
     'SUBTREE_LONG = ("prefix", "branch", "onto", "message")'),
    ('subtree-no-abbrev', 'any(long.startswith(name) for long in SUBTREE_LONG)',
     'name in SUBTREE_LONG'),
    ('strict-level-retries', '            if strict or "$\'" in text or (cut := _unmatched(text)) is None:',
     '            if "$\'" in text or (cut := _unmatched(text)) is None:'),
    ('ansi-quote-retries', '            if strict or "$\'" in text or (cut := _unmatched(text)) is None:',
     '            if strict or (cut := _unmatched(text)) is None:'),
    ('unmatched-quote-kept', '            text = text[:cut] + text[cut + 1:]',
     '            return ""'),
    ('unmatched-never-found', '    return start if quote else None',
     '    return None'),
    ('inner-command-skipped', '    for k, word in enumerate(words):',
     '    for k, word in ((k, w) for k, w in enumerate(words) if k == 0 or words[k - 1] != "("):'),
    ('glued-name-allowed', '(GLUED_NAME.search(word) or (interp and ESCAPED_NAME.search(word)))',
     '(interp and ESCAPED_NAME.search(word))'),
    ('escaped-name-allowed', '(GLUED_NAME.search(word) or (interp and ESCAPED_NAME.search(word)))',
     '(GLUED_NAME.search(word))'),
    ('escaped-name-everywhere', '(GLUED_NAME.search(word) or (interp and ESCAPED_NAME.search(word)))',
     '(GLUED_NAME.search(word) or ESCAPED_NAME.search(word))'),
    ('git-config-env-allowed', '        if word.startswith("GIT_CONFIG") and "=" in word:',
     '        if False:'),
    ('xargs-allowed', '            if not has_sub and scan.under(k, "xargs"):',
     '            if False:'),
    ('xargs-crosses-commands', '            if t[x + 1].nl or (t[x].punct and not t[x].redirect):\n                return False',
     '            if False:\n                return False'),
    ('murky-target-skipped', '            if t[k + 1].murky:\n                return j, op',
     '            if False:\n                return j, op'),
    ('procsub-skipped-before-sub', '            if "(" in op:\n                return j, op',
     '            if False:\n                return j, op'),
    ('bare-selector-allowed', '            return (f"`gh {sel}` before the subcommand" if sel else ""), False',
     '            return "", False'),
    ('murky-redirect-before-sub-allowed', '                return f"`gh {bad}` before the subcommand", False',
     '                break'),
    ('flag-before-sub-allowed', '            return f"`gh {flag.group()}` before the subcommand", True',
     '            return "", True'),
    ('help-never-ignored', '            if sub not in HELP_NEVER and self.help_tail(j + 1) is not None:',
     '            if self.help_tail(j + 1) is not None:'),
    ('selector-redirect-skipped', '            if op := self.redir_at(j + 1):\n                return f"`gh {t.text} {op}` before the subcommand"',
     '            if False:\n                return f"`gh {t.text} {op}` before the subcommand"'),
    ('auth-murky-allowed', '            if x.murky:\n                return f"`gh auth status {x.core}`"',
     '            if False:\n                return f"`gh auth status {x.core}`"'),
    ('head-murky-allowed', '            if w.murky:\n                attached',
     '            if False:\n                attached'),
    ('head-redirect-skipped', '            if op := self.redir_at(j):\n                return f"`{name} {op}` before the subcommand", j',
     '            if False:\n                return f"`{name} {op}` before the subcommand", j'),
    ('value-redirect-skipped', '                if op := self.redir_at(j):\n                    return f"`{name} {w.text} {op}` before the subcommand", j',
     '                if False:\n                    return f"`{name} {w.text} {op}` before the subcommand", j'),
    ('murky-value-allowed', '                if v.murky and (kind != "path" or not self.single(j)):',
     '                if False:'),
    ('config-value-may-be-murky', '(kind != "path" or not self.single(j))',
     '(not self.single(j))'),
    ('single-ignores-glued', '            not (j + 1 < len(self.t) and self.t[j + 1].glued)',
     '            True'),
    ('autocorrect-option-allowed', '            if AUTOCORRECT.match(w.text):\n                return',
     '            if False:\n                return'),
    ('autocorrect-value-allowed', '                if kind == "config" and AUTOCORRECT.match(v.text):',
     '                if False:'),
    ('config-is-path', 'return "config" if text in GIT_CONFIG else "path" if text in GIT_VALUED else ""',
     'return "path" if text in GIT_VALUED else ""'),
    ('git-valued-not-consumed', '            if kind and not self.end(j):',
     '            if False:'),
    ('subtree-no-cluster', '            return "path" if i == len(letters) - 1 else ""',
     '            return "path" if len(letters) == 1 else ""'),
    ('subtree-S-not-a-stop', '        if c not in "hqd":\n            return ""',
     '        if False:\n            return ""'),
    # Vòng sửa 4: hai cách đọc `\` + xuống dòng, giá trị đường dẫn chặt, lệnh có gạch nối, `$'…'`/`$"…"`, tên
    # ghép ở tầng trình thông dịch, extglob, glob khớp tên, alias, giá trị mặc định; bản thay cho chuỗi đã đổi.
    ('too-long-allows', '                return f"a `{word}` command with more than {MAX_STEPS} options or words to check"\n            if what:',
     '                return ""\n            if what:'),
    ('joined-form-dropped', 'forms = [text.replace("\\\\\\n", ""), text.replace("\\\\\\n", "\\n")] if',
     'forms = [text.replace("\\\\\\n", "\\n")] if'),
    ('unjoined-form-dropped', 'forms = [text.replace("\\\\\\n", ""), text.replace("\\\\\\n", "\\n")] if',
     'forms = [text.replace("\\\\\\n", "")] if'),
    ('fast-path-on-raw-text', '    if not _may_name(text):',
     '    if "gh" not in text and "git" not in text:'),
    ('may-name-no-printf', 'return bool(MAY_NAME.search(text) or ("\\\\" in text and MAY_NAME.search(_ansi(text))))',
     'return bool(MAY_NAME.search(text))'),
    ('long-input-scanned', '    if len(command) > MAX_TEXT and _may_name(command):',
     '    if False:'),
    ('head-attached-any', '                if not (w.text.startswith("--") and valued(attached) == "path" and\n                        w.core.startswith(attached + "=") and self.single(j, w.core[len(attached) + 1:])):',
     '                if not w.text.startswith("--"):'),
    ('path-value-unquoted-ok', 'bool(PATH_VALUE.match(t.core if src is None else src))',
     'bool(PATH_VALUE.match(\'"\' + (t.core if src is None else src).strip(\'"\') + \'"\'))'),
    ('path-value-inner-quotes-ok', '\\$\\([^()\\\'"`\\\\$]*\\)',
     '\\$\\([^()]*\\)'),
    ('path-value-allows-at', '\\$[A-Za-z_][A-Za-z0-9_]*|\\$\\{',
     '\\$[A-Za-z_@*][A-Za-z0-9_]*|\\$\\{'),
    ('path-value-any-braces', '\\$\\{[A-Za-z_][A-Za-z0-9_]*\\}',
     '\\$\\{[^}]*\\}'),
    ('subtree-no-values', '_subtree_valued if name.endswith("subtree") else _no_value)',
     '_no_value)'),
    ('dashed-push-unchecked', '            if m := DASHED_PUSH.search(word):',
     '            if m := None:'),
    ('dashed-receive-pack-dropped', '|http-push|receive-pack)|',
     '|http-push)|'),
    ('dashed-remote-dropped', 'receive-pack)|git-remote-[\\w.-]+)(?!',
     'receive-pack))(?!'),
    ('dashed-sub-unchecked', '            if m := DASHED_SUB.search(word):',
     '            if m := None:'),
    ('spliced-name-allowed', '        if interp and "g" in word and SPLICED_NAME.search(word):',
     '        if False:'),
    ('alias-allowed', '        if "=" in word and ALIAS_NAME.search(word, word.index("=")) and scan.under(k, "alias"):',
     '        if False:'),
    ('extglob-allowed', '        if word[-1:] in EXTGLOB and scan.extglob(k):',
     '        if False:'),
    ('glob-name-allowed', 'scan.t[k].murky == "glob" and _glob_name(word):',
     'scan.t[k].murky == "glob" and False:'),
    ('glob-atoms-1', 'return atoms >= 2 and',
     'return atoms >= 1 and'),
    ('glob-atoms-3', 'return atoms >= 2 and',
     'return atoms >= 3 and'),
    ('glob-classes-not-mapped', 're.sub(r"\\[\\[:\\w+:\\]\\]", "?", word.rsplit("/", 1)[-1])',
     'word.rsplit("/", 1)[-1]'),
    ('glob-caret-not-mapped', '.replace("[^", "[!")',
     ''),
    ('ansi-not-decoded', '        if "$\'" in form or \'$"\' in form:',
     '        if False:'),
    ('ansi-octal-dropped', '        elif e in "01234567":',
     '        elif False:'),
    ('ansi-hex-dropped', 'ANSI_NUM = {"x": (',
     'ANSI_NUM = {"X": ('),
    ('locale-dollar-kept', '        elif c == "$" and text[i + 1:i + 2] == \'"\':',
     '        elif False:'),
    ('forms-budget-single', '    forms = (2 if',
     '    forms = 1 or (2 if'),
    ('docstring-escape', "tên dính `\\\\` (`$'git\\\\tpush'`)",
     "tên dính `\\` (`$'git\\tpush'`)"),
    # Vòng sửa 5: dòng nối mập mờ, `$'…'` trên chữ thô, phép thay lệnh trong tên, lối thoát ngoặc kép, phép tính
    # `((…))`, `${…}`, `BASH_ALIASES`, `hash -p`; bản thay cho chuỗi đã đổi.
    ('nested-pattern-skips-quotes', 'NESTED_CMD = re.compile(r"(?<![\\w-])g" + SPL + r"(?:h|i" + SPL + r"t)[\\s;&|()<>\'\\"\\\\]+[^\\s;&|()<>]")',
     'NESTED_CMD = re.compile(r"(?<![\\w-])g" + SPL + r"(?:h|i" + SPL + r"t)[\\s;&|()<>]+[^\\s;&|()<>]")'),
    ('nested-gate-literal-name', 'NESTED_CMD = re.compile(r"(?<![\\w-])g" + SPL + r"(?:h|i" + SPL + r"t)[\\s;&|()<>\'\\"\\\\]+[^\\s;&|()<>]")',
     'NESTED_CMD = re.compile(r"(?<![\\w-])g(?:h|it)[\\s;&|()<>\'\\"\\\\]+[^\\s;&|()<>]")'),
    ('may-name-no-glob', 'MAY_NAME = re.compile(NAME_SPLICE.pattern + r"|[*?\\[]|[@+!]\\(|\\$\\{")',
     'MAY_NAME = re.compile(NAME_SPLICE.pattern + r"|[@+!]\\(|\\$\\{")'),
    ('may-name-no-extglob', 'MAY_NAME = re.compile(NAME_SPLICE.pattern + r"|[*?\\[]|[@+!]\\(|\\$\\{")',
     'MAY_NAME = re.compile(NAME_SPLICE.pattern + r"|[*?\\[]|\\$\\{")'),
    ('may-name-no-param', 'MAY_NAME = re.compile(NAME_SPLICE.pattern + r"|[*?\\[]|[@+!]\\(|\\$\\{")',
     'MAY_NAME = re.compile(NAME_SPLICE.pattern + r"|[*?\\[]|[@+!]\\(")'),
    ('param-default-allowed', '    if "${" in text and (what := _param_name(text)):',
     '    if False:'),
    ('param-op-unchecked', '        if "gh" in op or "git" in op:',
     '        if False:'),
    ('param-glue-unchecked', '        if NAME_WORD.search(QUOTES_WS.sub("", before) + PARAM_OP.sub("", op) + QUOTES_WS.sub("", after)):',
     '        if False:'),
    ('nested-gate-raw-only', 'NESTED_CMD.search(f) for f in _forms(word, interp))',
     'NESTED_CMD.search(f) for f in (word,))'),
    ('nested-gate-no-escapes', 'NESTED_CMD.search(f) for f in _forms(word, interp))',
     'NESTED_CMD.search(f) for f in _forms(word))'),
    ('forms-escapes-off', '    forms = _forms(text, strict and depth > 0)',
     '    forms = _forms(text)'),
    ('join-murky-off', '    if "\\\\\\n" in text and ("#" in text or "\'" in text or "\\\\\\\\\\n" in text) and any(map(_may_name, forms)):',
     '    if False:'),
    ('join-murky-no-hash', '    if "\\\\\\n" in text and ("#" in text or "\'" in text or "\\\\\\\\\\n" in text) and any(map(_may_name, forms)):',
     '    if "\\\\\\n" in text and ("\'" in text or "\\\\\\\\\\n" in text) and any(map(_may_name, forms)):'),
    ('join-murky-no-quote', '    if "\\\\\\n" in text and ("#" in text or "\'" in text or "\\\\\\\\\\n" in text) and any(map(_may_name, forms)):',
     '    if "\\\\\\n" in text and ("#" in text or "\\\\\\\\\\n" in text) and any(map(_may_name, forms)):'),
    ('join-murky-no-escaped', '    if "\\\\\\n" in text and ("#" in text or "\'" in text or "\\\\\\\\\\n" in text) and any(map(_may_name, forms)):',
     '    if "\\\\\\n" in text and ("#" in text or "\'" in text) and any(map(_may_name, forms)):'),
    ('raw-decode-dropped', '            for dec in (_decode(form), _decode_raw(form)):',
     '            for dec in (_decode(form),):'),
    ('subst-name-allowed', '        return f"`{m.group()}`: a `gh`/`git` name spliced with a command substitution"   # `g$()it push`',
     '        pass'),
    ('subst-not-spliced', 'SPL = r"(?:[\'\\"\\\\$]|" + SUBST + r")*"',
     'SPL = r"(?:[\'\\"\\\\$])*"'),
    ('subst-backtick-dropped', 'SUBST = r"\\$\\([^()`]*\\)|`[^`]*`"',
     'SUBST = r"\\$\\([^()`]*\\)"'),
    ('arith-ignored', '            if arith is not None and not _inside(arith, toks.span(k)[0]):',
     '            if arith is not None:'),
    ('arith-name-gate-dropped', '        return None\n    spans, depth',
     '        pass\n    spans, depth'),
    ('bash-aliases-allowed', '        if word.startswith("BASH_ALIASES") and "=" in word:',
     '        if False:'),
    ('hash-p-allowed', '        if word[:1] == "-" and word[1:2] != "-" and "p" in word and scan.under(k, "hash"):',
     '        if False:'),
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
