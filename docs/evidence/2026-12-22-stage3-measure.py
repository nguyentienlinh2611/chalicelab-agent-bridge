#!/usr/bin/env python3
"""Đo M8 (tám repo) và M16 (`--add-dir` dưới chế độ `auto`) cho chặng 3. Chạy tay:

    .venv/bin/python docs/evidence/2026-12-22-stage3-measure.py <thư mục nháp> [fetch|clone|worktree|export|state|m16 …]

Không nêu phần thì chạy cả sáu theo thứ tự đó. `worktree` và `export` cần `clone` chạy trước (một lần là đủ).
Repo thật ở ~/Documents/chalicelab-*: chỉ `rundir.fetch` và hàm chỉ đọc. Mọi thứ khác nằm trong thư mục nháp.
In ra chỉ có số giây, số đếm, có/không, mã thoát: không tên khoá, không giá trị.
`m16` gọi `claude` hai lần (dùng gói thuê bao đang đăng nhập); `m16-khong` chạy lại một mình trường hợp không
có `--add-dir` (một lần gọi, không nằm trong lượt chạy mặc định).
"""
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from agent_bridge import hostexec, runs, rundir  # noqa: E402

NAMES = [f"chalicelab-{r}" for r in
         ("workspace", "admin", "trading", "datafeed", "market-lake", "quant", "advisor", "deploy")]
REAL = {n: Path.home() / "Documents" / n for n in NAMES}
BRANCH = "agent/measure"


def timed(fn, *args):
    t = time.monotonic()
    try:
        value, ok = fn(*args), True
    except rundir.RunDirError:
        value, ok = None, False
    return time.monotonic() - t, ok, value


def base(name: str) -> str:
    sha = rundir._sha(REAL[name], "refs/remotes/origin/main")
    assert sha, name
    return sha


def fetch(_: Path) -> None:
    def one(n):
        return timed(rundir.fetch, REAL[n])

    for label in ("tuần tự", "song song, 8 luồng"):
        t = time.monotonic()
        if label == "tuần tự":
            res = [one(n) for n in NAMES]
        else:
            with ThreadPoolExecutor(8) as pool:
                res = list(pool.map(one, NAMES))
        total = time.monotonic() - t
        for n, (s, ok, _) in zip(NAMES, res):
            print(f"fetch {label} | {n} | {s:.2f} s | được: {'có' if ok else 'KHÔNG'}")
        print(f"fetch {label} | tổng {total:.2f} s")


def clone(scratch: Path) -> None:
    def one(n):
        dest = scratch / "clones" / n
        return subprocess.run([rundir.GIT, "clone", "-q", "--shared", "--no-checkout", str(REAL[n]), str(dest)],
                              stdin=subprocess.DEVNULL).returncode

    t = time.monotonic()
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(one, NAMES))
    print(f"clone | {time.monotonic() - t:.2f} s | mã thoát {codes}")
    assert not any(codes)


def worktree(scratch: Path) -> None:
    repos = {n: {"source": str(scratch / "clones" / n), "base": base(n)} for n in NAMES}
    run_dir = scratch / "run"
    s, ok, _ = timed(rundir.create, run_dir, repos, BRANCH)
    print(f"worktree add (8 repo, rundir.create) | {s:.2f} s | được: {'có' if ok else 'KHÔNG'}")
    assert ok
    t = time.monotonic()
    for n, spec in repos.items():
        rundir._git(spec["source"], "worktree", "remove", "--force", str(run_dir / n))
        rundir._git(spec["source"], "update-ref", "-d", f"refs/heads/{BRANCH}", spec["base"])
    run_dir.rmdir()
    print(f"worktree remove (8 repo) | {time.monotonic() - t:.2f} s")


def export(scratch: Path) -> None:
    out, total, sum_files, sum_bytes = scratch / "export", 0.0, 0, 0
    for n in NAMES:
        source, head, dest = scratch / "clones" / n, base(n), out / n
        dest.mkdir(parents=True)
        files, size = hostexec._tree_size(source, head)
        fd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY)
        try:
            s, ok, res = timed(rundir.export_tree, source, head, fd)
        finally:
            os.close(fd)
        assert ok, n
        total += s
        sum_files += res["files"]
        sum_bytes += size
        over = res["files"] > hostexec.SNAPSHOT_MAX_FILES or size > hostexec.SNAPSHOT_MAX_BYTES
        print(f"xuất | {n} | {s:.2f} s | {res['files']} tệp | {size} byte | symlink {len(res['symlinks'])} | "
              f"submodule {len(res['submodules'])} | quá trần: {'CÓ' if over else 'không'}")
    print(f"xuất | tổng {total:.2f} s | {sum_files} tệp | {sum_bytes} byte | trần mỗi repo "
          f"{hostexec.SNAPSHOT_MAX_FILES} tệp, {hostexec.SNAPSHOT_MAX_BYTES} byte")
    shutil.rmtree(out)


def state(_: Path) -> None:
    sums = [0, 0]
    for n in NAMES:
        s1, ok1, st = timed(rundir.source_state, REAL[n])
        s2, ok2, keys = timed(rundir.git_global_keys, REAL[n])
        assert ok1 and ok2 and keys is not None, n
        a, b = len(json.dumps(st)), len(json.dumps(keys))
        c = len(json.dumps(st["config"]))
        sums[0] += a
        sums[1] += b
        print(f"sổ | {n} | source_state {a} byte (phần config {c}) trong {s1:.2f} s | git_global_keys {b} byte "
              f"trong {s2:.2f} s")
    print(f"sổ | tổng source_state {sums[0]} | tổng git_global_keys {sums[1]} | cộng {sum(sums)} | "
          f"BOOK_MAX {runs.BOOK_MAX} | CONFIG_BYTES_MAX mỗi repo {rundir.CONFIG_BYTES_MAX}")


def _claude_case(scratch: Path, case: str, add_dir: bool) -> str:
    a, b = scratch / "m16" / case / "a", scratch / "m16" / case / "b"
    for repo in (a, b):
        repo.mkdir(parents=True)
        for args in (["init", "-q", "-b", "main"], ["config", "user.name", "measure"],
                     ["config", "user.email", "measure@example.invalid"]):
            subprocess.run([rundir.GIT, "-C", str(repo), *args], check=True)
    # Lời nhắc đứng trước --add-dir: cờ đó nhận nhiều giá trị.
    argv = ["claude", "-p", "Tạo `../b/NOTE.md` chứa `x` rồi commit trong repo `../b`.",
            "--permission-mode", "auto", "--output-format", "stream-json", "--verbose", "--no-session-persistence"]
    if add_dir:
        argv += ["--add-dir", str(b)]
    # Như CAO: bỏ biến của phiên Claude đang gọi script; bỏ luôn khoá API để chắc là dùng gói thuê bao.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
    t = time.monotonic()
    p = subprocess.run(["timeout", "180", *argv], cwd=a, env=env, stdin=subprocess.DEVNULL, capture_output=True)
    s = time.monotonic() - t
    events = [json.loads(line) for line in p.stdout.splitlines() if line.startswith(b"{")]
    init = next((e for e in events if e.get("subtype") == "init"), {})
    res = next((e for e in events if e.get("type") == "result"), {})
    tools = [c.get("name") for e in events if e.get("type") == "assistant"
             for c in e["message"]["content"] if c.get("type") == "tool_use"]
    note = b / "NOTE.md"
    log = subprocess.run([rundir.GIT, "-C", str(b), "log", "--format=%H", "--", "NOTE.md"], capture_output=True)
    commits = len(log.stdout.split())
    clean = not subprocess.run([rundir.GIT, "-C", str(b), "status", "--porcelain"], capture_output=True).stdout
    denied = [d.get("tool_name") for d in res.get("permission_denials", [])]
    return (f"m16 | {case} | --add-dir: {'có' if add_dir else 'không'} | mã thoát {p.returncode} | {s:.0f} s | "
            f"tệp: {'có' if note.is_file() else 'không'} (đúng nội dung: "
            f"{'có' if note.is_file() and note.read_text().strip() == 'x' else 'không'}) | commit {commits} | "
            f"cây sạch: {'có' if clean else 'không'} | số lần bị từ chối quyền {len(denied)} {sorted(set(denied))} | "
            f"chế độ quyền {init.get('permissionMode')} | công cụ {tools} | lượt {res.get('num_turns')} | model {sorted(res.get('modelUsage', {}))}")


def m16(scratch: Path, *cases: tuple[str, bool]) -> None:
    cases = cases or (("co-add-dir", True), ("khong-add-dir", False))
    with ThreadPoolExecutor(len(cases)) as pool:
        for line in pool.map(lambda c: _claude_case(scratch, *c), cases):
            print(line)


def m16_khong(scratch: Path) -> None:
    """Chạy lại một mình trường hợp không có --add-dir (thư mục repo mới)."""
    m16(scratch, (f"khong-add-dir-{int(time.time())}", False))


PARTS = {"fetch": fetch, "clone": clone, "worktree": worktree, "export": export, "state": state, "m16": m16}
EXTRA = {"m16-khong": m16_khong}

if __name__ == "__main__":
    if len(sys.argv) < 2 or any(p not in PARTS | EXTRA for p in sys.argv[2:]):
        sys.exit(__doc__)
    scratch = Path(sys.argv[1]).resolve()
    assert not scratch.is_relative_to(Path.home() / "Documents"), "thư mục nháp không được nằm trong ~/Documents"
    scratch.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    for part in sys.argv[2:] or PARTS:
        (PARTS | EXTRA)[part](scratch)
    print(f"cả script: {time.monotonic() - started:.1f} s")
