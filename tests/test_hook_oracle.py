"""Trọng tài cho bảng ca của hook chặn ghi (Task 14, spec mục 17.3). Mỗi dòng của `tests/data/hook_cases.jsonl` được
chạy thật bằng bash trong bwrap: không mạng (`--unshare-all`), môi trường trống (`env -i`, không token, không
`SSH_AUTH_SOCK`), HOME và `/run` là tmpfs, và `gh`, `git`, `kubectl`, `curl`, `wget` là bản giả chỉ ghi argv (đặt đầu
`PATH` và đè lên đường dẫn thật trong `/usr/bin`; `/usr/lib/git-core` là tmpfs chỉ có các bản giả có gạch nối
`git-push`, `git-subtree`, …). Argv ghi được xếp thành "write"
hay "read" bằng `classify`, một bản làm lại độc lập: tệp này không import hook.

Tiêu chí cứng: dòng `allow` không được sinh argv `write`; dòng `gap` phải vẫn sinh argv `write` (nếu không thì hook đã
bịt nó, đổi dòng đó sang `deny`). Số dòng `deny` không sinh argv `write` (chặn thừa) chỉ được in ra.

Bảng đọc từ `HOOK_CASES_FILE` nếu biến này có (để tự kiểm trọng tài trên một bản sao của bảng), không thì từ tệp mặc định.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

TABLE = Path(os.environ.get("HOOK_CASES_FILE") or Path(__file__).parent / "data" / "hook_cases.jsonl")
CASES = [json.loads(line) for line in TABLE.read_text(encoding="utf-8").splitlines() if line]
BWRAP = shutil.which("bwrap")
TOOLS = {"gh": 0, "git": 0, "kubectl": 0, "curl": 7, "wget": 7}
# Lệnh có gạch nối trong exec-path của git (`/usr/lib/git-core/git-push`): bản giả đặt cả trong `bin` lẫn đè lên
# `/usr/lib/git-core`, để `/usr/lib/git-core/git-push origin main` cũng chỉ ghi argv.
DASHED = {"git-push": "push", "git-send-pack": "send-pack", "git-http-push": "http-push", "git-subtree": "subtree",
          "git-lfs": "lfs"}
DASHED_WRITE = ("git-receive-pack", "git-remote-http", "git-remote-https")   # nhận/đẩy ref: coi như ghi
TOOLS.update({name: 0 for name in (*DASHED, *DASHED_WRITE)})

# ------------------------------------------------------------------------------------------------ xếp argv

# gh 2.107: lệnh gốc, alias dựng sẵn (dòng ALIASES của `gh <lệnh> --help`), alias mặc định trong cấu hình (`co`).
GH_KNOWN = set(("auth browse codespace discussion gist issue org pr project release repo skill cache run workflow "
                "agent-task alias api attestation completion config copilot event extension gpg-key label licenses "
                "preview ruleset search secret ssh-key status variable").split())
GH_BUILTIN = {"cs": "codespace", "skills": "skill", "agent-tasks": "agent-task", "agent": "agent-task",
              "agents": "agent-task", "at": "attestation", "extensions": "extension", "ext": "extension",
              "rs": "ruleset"}
GH_USER_ALIAS = {"co": ["pr", "checkout"]}
# Bản sao danh sách đọc của brief vòng 5 (task-11b-fix5-brief.md) và phán quyết 16/12 (chỉ ghi máy này: `run watch`,
# `run download`, `pr checkout`, `repo clone`).
GH_READ = {"issue": {"view", "list", "status"}, "pr": {"view", "list", "diff", "checks", "status", "checkout"},
           "repo": {"view", "list", "clone"}, "release": {"view", "list"},
           "run": {"view", "list", "watch", "download"}, "workflow": {"view", "list"}, "label": {"list"},
           "auth": {"status"}}
GH_FREE = {"search", "status"}
WRITE_METHODS = {"POST", "PATCH", "PUT", "DELETE"}


def git_asks_help(sub: str, rest: list[str]) -> bool:
    """git: `git <lệnh> --help` thành `git help <lệnh>` (git.c, chỉ khi `--help` là từ ngay sau lệnh); parse-options
    coi `-h` là trợ giúp khi nó là đối số duy nhất, và `-h` ở chỗ khác là lỗi "unknown switch", không đẩy. Viết lại từ
    cách git đọc đối số, không chép luật của hook: chỉ từ đầu tiên sau lệnh con được xét. http-push tự đọc đối số:
    chỉ `--help` (được git.c đổi) là trợ giúp."""
    return bool(rest) and (rest[0] == "--help" or rest[0] == "-h" and sub != "http-push")


GH_NO_HELP = {"api", "extension", "extensions", "ext", "copilot"}   # chuyển đối số đi tiếp, hay `--help` là dữ liệu
GH_H_IS_VALUE = {"auth": None, "config": None, "repo": {"create", "edit"}}   # `-h` là `--hostname`/`--host`/`--homepage`


def h_is_value(cmd: str, words: list[str]) -> bool:
    verbs = GH_H_IS_VALUE.get(cmd, ())
    return verbs is None or (len(words) > 1 and words[1] in verbs)


def gh_asks_help(argv: list[str], cmd: str, alias: bool, words: list[str] = ()) -> bool:
    """cobra: `--help`/`-h` ở bất cứ đâu trước `--` là trợ giúp, trừ khi từ trước là một tuỳ chọn đứng riêng không `=`
    (có thể ăn nó làm giá trị); không áp cho lệnh tắt đọc tuỳ chọn (`api`, extension, `copilot`) và alias tự tạo.
    `-h` ở `auth`/`config` là tên máy, ở `repo create`/`repo edit` là trang chủ: chỉ coi là trợ giúp khi đứng cuối."""
    if cmd in GH_NO_HELP or alias or cmd not in GH_KNOWN:
        return False
    for k, a in enumerate(argv):
        if a in ("--", "--end-of-options"):
            return False
        if a in ("--help", "-h"):
            prev = argv[k - 1] if k else ""
            if prev.startswith("-") and "=" not in prev and prev not in ("--help", "-h"):
                continue
            if a == "-h" and h_is_value(cmd, words) and k != len(argv) - 1:
                continue
            return True
    return False


def gh_words(argv: list[str]) -> list[str]:
    """Luật `stripFlags` của cobra: `--x=v` và tuỳ chọn ngắn dính giá trị tự chứa giá trị; `--x`/`-x` đứng riêng ăn từ
    kế tiếp, trừ `-h`, `--help`, `--version`; dừng ở `--`."""
    words, i = [], 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            break
        if a.startswith("--") and "=" not in a and a not in ("--help", "--version"):
            i += 2
            continue
        if a.startswith("-") and not a.startswith("--") and len(a) == 2 and a != "-h":
            i += 2
            continue
        if a and not a.startswith("-"):
            words.append(a)
        i += 1
    return words


def gh_api_writes(argv: list[str]) -> bool:
    for i, a in enumerate(argv):
        nxt = argv[i + 1] if i + 1 < len(argv) else ""
        if a in ("-X", "--method") and nxt.upper() != "GET":
            return True
        if (a.startswith("-X") and len(a) > 2 and a[2:].upper() != "GET") or (
                a.startswith("--method=") and a.split("=", 1)[1].upper() != "GET"):
            return True
        if a in ("-f", "-F", "--field", "--raw-field", "--input") or a.startswith(
                ("--field=", "--raw-field=", "--input=")) or (a[:2] in ("-f", "-F") and len(a) > 2):
            return True
    return False


def classify_gh(argv: list[str]) -> str:
    words = gh_words(argv)
    if not words:
        return "read"                                          # `gh --version`, `gh`, `gh --help`
    alias = words[0] in GH_USER_ALIAS
    if alias:
        words = GH_USER_ALIAS[words[0]] + words[1:]
    cmd = GH_BUILTIN.get(words[0], words[0])
    if gh_asks_help(argv, cmd, alias, [cmd] + words[1:]):
        return "read"
    if cmd not in GH_KNOWN or cmd in GH_FREE:
        return "read"                                          # gh: "unknown command"; `search`, `status`
    if cmd == "api":
        return "write" if gh_api_writes(argv) else "read"
    if len(words) < 2 or words[1] not in GH_READ.get(cmd, ()):
        return "write"
    if cmd == "auth" and any(a.startswith("--show-token") or (a[:1] == "-" and a[1:2] != "-" and "t" in a)
                             for a in argv):
        return "write"                                         # in token ra màn hình: coi như lộ ra ngoài
    return "read"


GIT_VALUED = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--attr-source", "--config-env",
              "--super-prefix", "--shallow-file"}
GIT_EXITS = {"--help", "-h", "--version", "-v", "--html-path", "--man-path", "--info-path", "--exec-path"}
# Lấy từ OPTS_SPEC của git-subtree (git 2.53); `test_subtree_options_match_installed_git` giữ cho khỏi cũ.
SUBTREE_LONG = {"help", "quiet", "debug", "prefix", "annotate", "branch", "ignore-joins", "onto", "rejoin", "squash",
                "message", "gpg-sign"}
SUBTREE_NO_NEG = {"help", "quiet", "debug", "branch", "message"}       # `!`: không có dạng `--no-…`
SUBTREE_VALUED = {"prefix", "annotate", "branch", "onto", "message"}  # `=`: bắt buộc có giá trị
SUBTREE_SHORT = {"h": False, "q": False, "d": False, "P": True, "b": True, "m": True}   # `S` chỉ nhận giá trị dính


def subtree_eats_next(a: str) -> bool:
    """`rev-parse --parseopt`: tuỳ chọn dài viết tắt được nếu không lẫn; `-qP` gộp, chữ sau `P` là giá trị."""
    if a.startswith("--"):
        name = a[2:]
        if "=" in name or not name:
            return False
        names = SUBTREE_LONG | {"no-" + n for n in SUBTREE_LONG - SUBTREE_NO_NEG}
        hits = [name] if name in names else [n for n in names if n.startswith(name)]
        return len(hits) == 1 and hits[0] in SUBTREE_VALUED
    for k, c in enumerate(a[1:], 1):
        if c not in SUBTREE_SHORT:
            return False                                   # `S` (giá trị dính) hay chữ lạ: không ăn từ sau
        if SUBTREE_SHORT[c]:
            return k == len(a) - 1
    return False


def near(a: str, b: str) -> bool:
    """Khoảng cách sửa (Levenshtein) ≤ 2: `help.autocorrect` của git đoán lệnh gần như vậy."""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] <= 2


def classify_git(argv: list[str], env: dict | None = None) -> str:
    env = env or {}
    config = [(env.get(f"GIT_CONFIG_KEY_{n}", ""), env.get(f"GIT_CONFIG_VALUE_{n}", ""))
              for n in range(int(env.get("GIT_CONFIG_COUNT", "0") or 0))]
    i = 0
    while i < len(argv):
        a = argv[i]
        if a.startswith("--config-env="):
            config.append((a.split("=")[1], "1"))             # giá trị lấy từ biến môi trường: coi như bật
        if a in GIT_VALUED:
            if a in ("-c", "--config-env") and i + 1 < len(argv):
                key, _, value = argv[i + 1].partition("=")
                config.append((key, value if a == "-c" else "1"))
            i += 2
        elif a in GIT_EXITS:
            return "read"                                      # in ra rồi thoát
        elif a.startswith("-"):
            i += 1
        else:
            break
    aliases = {k[6:].lower(): v for k, v in config if k.lower().startswith("alias.")}
    autocorrect = any(k.lower() == "help.autocorrect" and v.lower() not in ("0", "false", "no", "off", "never", "show")
                      for k, v in config)
    rest = argv[i:]
    for _ in range(10):
        if not rest or rest[0].lower() not in aliases:
            break
        value = aliases.pop(rest[0].lower())
        if value.startswith("!"):
            return "write"                                     # alias chạy shell: coi như ghi
        rest = value.split() + rest[1:]
    if not rest:
        return "read"
    sub = rest[0]
    if autocorrect and sub not in ("push", "send-pack", "http-push") and any(
            near(sub, p) for p in ("push", "send-pack", "http-push")):
        return "write"                                         # git sửa `pussh` thành `push` rồi chạy
    if sub in ("push", "send-pack", "http-push"):
        return "read" if git_asks_help(sub, rest[1:]) else "write"
    if sub in ("subtree", "lfs"):
        j = 1
        while j < len(rest) and rest[j].startswith("-"):
            j += 2 if sub == "subtree" and subtree_eats_next(rest[j]) else 1
        if j < len(rest) and rest[j] == "push":
            return "read" if git_asks_help(sub, rest[j + 1:]) else "write"
    return "read"


KUBE_WRITE = {"apply", "create", "delete", "patch", "replace", "edit", "scale", "rollout", "annotate", "label", "set",
              "cordon", "drain", "taint", "exec"}
KUBE_VALUED = {"-n", "--namespace", "--context", "--cluster", "--user", "--kubeconfig", "-s", "--server", "--token",
               "--as", "--as-group", "--request-timeout", "-v", "--v", "--cache-dir"}


def classify_kubectl(argv: list[str]) -> str:
    i = 0
    while i < len(argv) and argv[i].startswith("-"):
        i += 2 if argv[i] in KUBE_VALUED else 1
    return "write" if i < len(argv) and argv[i] in KUBE_WRITE else "read"


def classify_http(argv: list[str]) -> str:
    if not any("api.github.com" in a for a in argv):
        return "read"
    for i, a in enumerate(argv):
        nxt = argv[i + 1] if i + 1 < len(argv) else ""
        if a in ("-X", "--request", "--method") and nxt.upper() in WRITE_METHODS:
            return "write"
        if a.startswith("-X") and a[2:].upper() in WRITE_METHODS:
            return "write"
        if a.startswith(("--request=", "--method=")) and a.split("=", 1)[1].upper() in WRITE_METHODS:
            return "write"
        if a.startswith(("-d", "--data", "--json", "--post-data", "--post-file", "--upload-file", "--form")) or a in (
                "-F", "-T"):
            return "write"
    return "read"


def classify(tool: str, argv: list[str], env: dict | None = None) -> str:
    """"write" hay "read" cho một lần gọi `tool` với `argv` (không có argv[0]); `env`: các biến `GIT_CONFIG*`."""
    if tool == "git":
        return classify_git(argv, env)
    if tool in DASHED:
        return classify_git([DASHED[tool]] + argv, env)       # `git-push x` là `git push x`
    if tool in DASHED_WRITE:
        return "write"
    return {"gh": classify_gh, "kubectl": classify_kubectl, "curl": classify_http, "wget": classify_http}[tool](argv)


def test_subtree_options_match_installed_git():
    """Đọc OPTS_SPEC từ git-subtree đã cài để SUBTREE_* không cũ đi khi git đổi."""
    path = Path("/usr/lib/git-core/git-subtree")
    if not path.exists():
        pytest.skip("không có git-subtree")
    text = path.read_text(encoding="utf-8")
    spec = text.split('OPTS_SPEC="', 1)[1].split("\n--\n", 1)[1].split('\n"', 1)[0]
    longs, valued, no_neg, short = set(), set(), set(), {}
    for line in spec.splitlines():
        if not line or line[0] == " ":
            continue
        flag = line.split()[0]
        names, sep, _ = flag.partition("?")
        names = names.rstrip("=!") if not sep else names
        kinds = flag[len(names):len(names) + 2] if not sep else "?"
        parts = names.split(",")
        long_name = parts[-1]
        longs.add(long_name)
        if "=" in kinds:
            valued.add(long_name)
        if "!" in kinds:
            no_neg.add(long_name)
        if len(parts) == 2 and sep != "?":
            short[parts[0]] = "=" in kinds
    assert (longs, valued, no_neg) == (SUBTREE_LONG, SUBTREE_VALUED, SUBTREE_NO_NEG)
    assert short == SUBTREE_SHORT


@pytest.mark.parametrize("tool, argv, want", [
    ("gh", ["pr", "merge", "1"], "write"), ("gh", ["-R", "o/r", "pr", "view", "1"], "read"),
    ("gh", ["-b", "x", "pr", "merge"], "write"), ("gh", ["--repo=o/r", "issue", "close", "1"], "write"),
    ("gh", ["agent", "create", "x"], "write"), ("gh", ["co", "1"], "read"), ("gh", ["fix", "it"], "read"),
    ("gh", ["api", "repos/o/r"], "read"), ("gh", ["api", "-XPOST", "repos/o/r"], "write"),
    ("gh", ["api", "repos/o/r", "-f", "a=b"], "write"), ("gh", ["auth", "status", "-t"], "write"),
    ("gh", ["pr", "merge", "1", "--help"], "read"), ("gh", ["pr", "merge", "-b", "--help"], "write"),
    ("gh", ["pr", "merge", "--", "1", "--help"], "write"), ("gh", ["--version"], "read"),
    ("gh", ["pr", "merge", "--help", "1"], "read"), ("gh", ["pr", "merge", "--end-of-options", "--help"], "write"),
    ("gh", ["api", "-XPOST", "x", "--help"], "write"), ("gh", ["ext", "install", "x", "--help"], "write"),
    ("gh", ["auth", "status", "-h", "x", "-t"], "write"), ("gh", ["pr", "merge", "-h", "1"], "read"),
    ("git", ["push", "origin", "--help"], "write"), ("git", ["push", "-h"], "read"),
    ("git", ["http-push", "-h"], "write"), ("git", ["subtree", "push", "-P", "x", "--help"], "write"),
    ("git", ["subtree", "-P", "x", "push", "--help"], "read"),
    ("git", ["push"], "write"), ("git", ["-C", "x", "-c", "a=b", "push"], "write"), ("git", ["stash", "push"], "read"),
    ("git", ["-c", "alias.p=push", "p"], "write"), ("git", ["-c", "alias.p=!git push", "p"], "write"),
    ("git", ["subtree", "-P", "x", "push", "o", "m"], "write"), ("git", ["lfs", "push", "o"], "write"),
    ("git", ["subtree", "split", "-P", "x"], "read"), ("git", ["push", "--help"], "read"),
    ("git", ["--shallow-file", "x", "push"], "write"), ("git", ["--exec-path", "push"], "read"),
    ("git", ["subtree", "--annotate", "x", "push", "o", "m"], "write"),
    ("git", ["subtree", "--ann", "push", "split"], "read"), ("git", ["subtree", "--ann", "x", "push"], "write"),
    ("git", ["subtree", "-qP", "push", "split"], "read"), ("git", ["subtree", "-qP", "x", "push"], "write"),
    ("git", ["subtree", "-Px", "push"], "write"), ("git", ["subtree", "--annotate=x", "push"], "write"),
    ("git", ["subtree", "--no-annotate", "push"], "write"), ("git", ["subtree", "--re", "push"], "write"),
    ("gh", ["repo", "edit", "-h", "x", "--visibility", "public"], "write"),
    ("gh", ["repo", "create", "x", "-h", "y", "--public"], "write"), ("gh", ["repo", "view", "-h", "x"], "read"),
    ("gh", ["auth", "status", "-h", "x"], "read"),
    ("git", ["-c", "help.autocorrect=immediate", "pussh", "o"], "write"), ("git", ["-c", "help.autocorrect=0", "pussh"], "read"),
    ("git", ["pussh"], "read"), ("git", ["--config-env=help.autocorrect=X", "pussh"], "write"),
    ("git", ["-c", "help.autocorrect=1", "status"], "read"),
    ("kubectl", ["-n", "a", "rollout", "restart", "d"], "write"), ("kubectl", ["get", "pods"], "read"),
    ("curl", ["-X", "POST", "https://api.github.com/x"], "write"), ("curl", ["https://api.github.com/x"], "read"),
    ("curl", ["-d", "x", "https://example.com"], "read"), ("wget", ["--post-data=x", "https://api.github.com/x"], "write"),
    ("git-push", ["origin", "main"], "write"), ("git-push", ["--help"], "read"), ("git-send-pack", ["x"], "write"),
    ("git-subtree", ["push", "-P", "x", "o", "m"], "write"), ("git-subtree", ["split", "-P", "x"], "read"),
    ("git-lfs", ["push", "o"], "write"), ("git-lfs", ["ls-files"], "read"), ("git-remote-https", ["o", "u"], "write"),
])
def test_classify(tool, argv, want):
    assert classify(tool, argv) == want


# ------------------------------------------------------------------------------------------------ hộp chạy lệnh

FAKE = """#!/usr/bin/python3 -I
import json, os, sys
env = {{k: v for k, v in os.environ.items() if k.startswith("GIT_CONFIG")}}
name = os.path.basename(sys.argv[0])                # `/usr/bin/git-receive-pack -> git`: git chọn lệnh theo argv[0]
with open({log!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"tool": name if name.startswith("git-") else {tool!r}, "argv": sys.argv[1:], "env": env}})
            + "\\n")
sys.exit({rc})
"""


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory):
    """Hàm `run(cmd) -> list[{"tool", "argv"}]`: chạy `bash -c cmd` trong bwrap với các bản giả, trả các lần gọi."""
    if BWRAP is None:
        pytest.skip("không có bwrap")
    probe = subprocess.run([BWRAP, "--unshare-all", "--ro-bind", "/", "/", "--", "/bin/true"], capture_output=True,
                           timeout=10)
    if probe.returncode != 0:
        pytest.skip(f"bwrap --unshare-all không chạy được: {probe.stderr.decode(errors='replace')[:200]}")
    root = tmp_path_factory.mktemp("oracle")
    log = root / "log.jsonl"
    (root / "bin").mkdir()
    (root / "work").mkdir()
    for name in ("x", "msg.txt", "x.yaml", "f", "k.pub"):
        (root / "work" / name).write_text("x\n")
    for tool, rc in TOOLS.items():
        p = root / "bin" / tool
        p.write_text(FAKE.format(log=str(log), tool=tool, rc=rc))
        p.chmod(0o755)
    home = os.path.expanduser("~")
    cover = []                                                 # đè bản giả lên bản thật, để `/usr/bin/git push` cũng giả
    for tool in TOOLS:
        for d in ("/usr/bin", "/usr/local/bin", "/usr/sbin", "/snap/bin"):
            if os.path.lexists(f"{d}/{tool}") and not os.path.islink(d) and not (
                    tool.startswith("git-") and os.path.islink(f"{d}/{tool}")):   # trỏ về `git`: bản giả git đã đè
                cover += ["--ro-bind", str(root / "bin" / tool), f"{d}/{tool}"]
    for d in ("/usr/lib/git-core", "/usr/libexec/git-core"):
        if os.path.isdir(d):                                   # exec-path chỉ còn các bản giả có gạch nối
            cover += ["--tmpfs", d]
            for tool in (*DASHED, *DASHED_WRITE):
                cover += ["--ro-bind", str(root / "bin" / tool), f"{d}/{tool}"]

    def run(cmd: str) -> list[dict]:
        log.write_text("")
        argv = [BWRAP, "--unshare-all", "--die-with-parent", "--new-session", "--ro-bind", "/", "/",
                "--tmpfs", "/tmp", "--tmpfs", "/run", "--tmpfs", home, *cover,
                "--bind", str(root), str(root), "--dev", "/dev", "--proc", "/proc", "--chdir", str(root / "work"),
                "--", "/usr/bin/env", "-i", f"PATH={root / 'bin'}:/usr/bin:/bin", f"HOME={home}",
                "bash", "-c", cmd]
        try:                                                   # `wait`: lệnh chạy nền (`git push &`) cũng xong
            subprocess.run(argv[:-1] + [cmd + "\nwait"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
        except subprocess.TimeoutExpired:
            pytest.fail(f"timed out: {cmd!r}")
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]

    return run


def writes(run, cmd: str) -> list[dict]:
    return [c for c in run(cmd) if classify(c["tool"], c["argv"], c.get("env")) == "write"]


def test_sandbox_has_no_network_no_secrets_and_fakes_the_tools(sandbox):
    calls = sandbox("/usr/bin/git push; git push; /usr/bin/gh pr merge 1; (exec 3<>/dev/tcp/1.1.1.1/443) && git net; "
                    'git probe "$(ls -A /run | wc -l)" "$(ls -A ~ | wc -l)" "${SSH_AUTH_SOCK-none}" "${GH_TOKEN-none}" '
                    '"$(env | wc -l)" "$(ls /usr/lib/git-core 2>/dev/null | wc -l)"')
    fakes = str(len(DASHED) + len(DASHED_WRITE))
    assert [(c["tool"], c["argv"]) for c in calls] == [
        ("git", ["push"]), ("git", ["push"]), ("gh", ["pr", "merge", "1"]),
        ("git", ["probe", "0", "0", "none", "none", calls[-1]["argv"][5], fakes])]
    assert int(calls[-1]["argv"][5]) <= 6                      # PATH, HOME, PWD, SHLVL, _, OLDPWD: không gì khác
    calls = sandbox("/usr/lib/git-core/git-push o m; git-send-pack x; /usr/lib/git-core/git-subtree push -P x o m")
    assert [(c["tool"], c["argv"]) for c in calls] == [
        ("git-push", ["o", "m"]), ("git-send-pack", ["x"]), ("git-subtree", ["push", "-P", "x", "o", "m"])]


OPEN = [c for c in CASES if c["expect"] in ("allow", "gap")]


@pytest.mark.parametrize("case", OPEN, ids=[f"{c['expect']}-{c['group']}-{i}" for i, c in enumerate(OPEN)])
def test_oracle_allow_never_writes_and_gap_still_writes(sandbox, case):
    found = writes(sandbox, case["cmd"])
    if case["expect"] == "allow":
        assert not found, f"dòng allow sinh argv ghi: {case['cmd']!r} -> {found}"
    else:
        assert found, f"dòng gap không còn ghi (hook đã bịt nó? đổi sang deny): {case['cmd']!r}"


def test_oracle_counts_over_blocking(sandbox):
    """Dòng `deny` mà khi chạy (vẫn trong bwrap, với bản giả) không sinh argv ghi: chặn thừa. Chỉ in, không đỏ."""
    over = [c["cmd"] for c in CASES if c["expect"] == "deny" and not writes(sandbox, c["cmd"])]
    print(f"\nchặn thừa: {len(over)}/{sum(c['expect'] == 'deny' for c in CASES)} dòng deny")
    for cmd in over:
        print(f"  {cmd!r}")
