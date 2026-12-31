"""Sổ workspace do ChatGPT đăng ký và Linh duyệt: kiểm tham số, đọc profile, tạo thư mục rồi ghi sổ; sửa và tắt mục.

    STATE/gateway/registry/workspaces.json  {"<tên>": {"id", "repository", "ref", "commit", "profile", "config",
                                                       "registered_at"[, "revision", "disabled_at", "updating"]}}
    STATE/gateway/registry/staging/         bản clone đang dựng; chỉ người giữ khoá đăng ký chạm vào
    STATE/gateway/registry/retired/         checkout cũ của lượt đổi nhánh: không đoạn mã nào xoá, Linh dọn tay
    STATE/gateway/registry/asks/.lock       khoá của mọi lần gửi vào một cuộc hỏi-đáp (gateway._ask_turn)
    STATE/gateway/registry/asks/sent        {"terminal"[, "boundary"]} của lần gửi câu hỏi gần nhất; "boundary" là mốc CAO
                                            trả cho lần gửi, vắng khi lời gọi gửi chưa trả về (gateway._ask_send)
    STATE/gateway/registry/.lock            khoá flock của mọi lượt đăng ký, sửa và tắt

Ba khoá cuối của một mục có thể vắng (mục đăng ký trước khi có chúng): `revision` đếm số lần mục đổi, chỉ tăng;
`disabled_at` có mặt là đang tắt; `updating` có mặt là một lượt đổi nhánh chưa xong, giá trị là tên thư mục trong
retired/ giữ checkout cũ, và mục không dùng được tới khi Linh sửa.

Sổ này tách khỏi gateway.json (tệp của Linh; chỉ gateway.update_reviewer_options ghi vào đó, đúng khối reviewer); mục
của Linh trùng tên thì thắng. `config` có đúng khuôn một workspace của gateway.json, dựng từ profile đã duyệt lúc đăng
ký: sửa hay bỏ profile sau đó không đổi workspace đã có. ChatGPT chỉ chọn được TÊN profile; đường dẫn, lệnh và URL đều
do module này hay profile đặt.

Chữ của `RegistryError` là câu tiếng Anh cố định, đưa ra ChatGPT được: không mang đường dẫn hay đầu ra của git.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
from collections.abc import Callable
from pathlib import Path

from agent_bridge import options, rundir, runs

FILE = "workspaces.json"
RESOLVE_SECONDS = 20    # hỏi origin một nhánh đang ở commit nào
CLONE_SECONDS = 300     # tải một nhánh; checkout cũng có đúng hạn này
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")       # như gateway.NAME
_OWNER = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?"
# Tên repo thành tên thư mục và khoá `repos`, nên theo NAME: repo GitHub bắt đầu bằng "." hay "_" không đăng ký được.
REPOSITORY = re.compile(rf"({_OWNER})/({NAME.pattern})")
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}")
_ID = re.compile(r"[0-9a-f]{32}")
_SHA = re.compile(r"[0-9a-f]{40}")
PINNED = (".codex", ".agents")      # như deploy/box.py: một trong hai không phải thư mục thật thì hộp không khởi động
HOST_LEVELS = ("branch", "pr")      # mức `merge` cần khối `merge` của từng repo: chỉ mục do Linh viết mới có


class RegistryError(Exception):
    pass


def url_of(repository: str) -> str:
    return f"https://github.com/{repository}.git"


def managed_root() -> Path:
    """Nơi đặt bản clone của profile `host` / `clone`: dưới ~/Documents vì gateway chỉ nhận nguồn `host` ở đó."""
    return Path.home() / "Documents" / "chalicelab-managed"


def split_repository(repository: object) -> tuple[str, str]:
    m = REPOSITORY.fullmatch(repository) if isinstance(repository, str) else None
    if m is None or m.group(2).lower().endswith(".git"):
        raise RegistryError("repository must be owner/name of a GitHub repository, not a URL or a path")
    return m.group(1), m.group(2)


def check_ref(ref: object) -> str:
    """Tên nhánh theo luật của git (tập con chặt hơn). Không nhận SHA, tag hay `refs/...`."""
    ok = (isinstance(ref, str) and _REF.fullmatch(ref) and ".." not in ref and not ref.endswith(".")
          and not ref.startswith("refs/") and ref != "HEAD" and not _SHA.fullmatch(ref)
          and all(p and not p.startswith(".") and not p.endswith(".lock") for p in ref.split("/")))
    if not ok:
        raise RegistryError("ref must be the plain name of a branch, such as main")
    return ref


# ---------------------------------------------------------------- profile

_COMMON = {"mode", "write", "check_cmd", "step_timeout", "step_timeout_max"}
_HOST = _COMMON | {"source", "max_deliver", "max_rounds", "check_timeout"}


def _int(raw: dict, key: str, default: int, low: int, high: int) -> int:
    v = raw.get(key, default)
    if type(v) is not int or not low <= v <= high:
        raise ValueError(f"{key} must be {low}-{high}")
    return v


def profile(raw: object) -> dict:
    """Một profile của `register_profiles`, đủ mọi khoá, hay ValueError(lý do). Khoá lạ bị từ chối: gõ sai một khoá
    không được im lặng thành mặc định."""
    if not isinstance(raw, dict) or raw.get("mode") not in ("box", "host"):
        raise ValueError("mode must be box or host")
    host = raw["mode"] == "host"
    if extra := raw.keys() - (_HOST if host else _COMMON):
        raise ValueError(f"unknown key {min(extra)}")
    write, cmd = raw.get("write", False), raw.get("check_cmd", "")
    if type(write) is not bool:
        raise ValueError("write must be true or false")
    if not isinstance(cmd, str) or len(cmd) > 2000:
        raise ValueError("check_cmd must be a string of at most 2000 characters")
    ceiling = options.RUN_CEILING_SECONDS
    step = _int(raw, "step_timeout", 900, 1, ceiling)
    out = {"mode": raw["mode"], "write": write, "check_cmd": cmd, "step_timeout": step,
           "step_timeout_max": _int(raw, "step_timeout_max", step, step, ceiling)}
    if host:
        if raw.get("source") not in ("checkout", "clone"):
            raise ValueError("source must be checkout or clone")
        if raw.get("max_deliver", "branch") not in HOST_LEVELS:
            raise ValueError(f"max_deliver must be one of {list(HOST_LEVELS)}")
        out |= {"source": raw["source"], "max_deliver": raw.get("max_deliver", "branch"),
                "max_rounds": _int(raw, "max_rounds", options.HOST_DEFAULT_ROUNDS, 1, 5),
                "check_timeout": _int(raw, "check_timeout", options.CHECK_TIMEOUT_DEFAULT, 1,
                                      options.CHECK_TIMEOUT_MAX)}
        worst = options.worst_case_host(out["max_rounds"], step, [out["check_timeout"]] if cmd else [])
    else:
        worst = options.worst_case_seconds(options.DEFAULT_ROUNDS, step)
    if worst > ceiling:
        raise ValueError(f"a default run can take {worst}s, over the {ceiling}s limit")
    return out


def profiles(raw: object) -> dict[str, dict]:
    """Khối `register_profiles` của gateway.json. Không có thì rỗng: đăng ký tắt. Sai một chỗ thì ValueError."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("register_profiles must be an object")
    out = {}
    for name, block in raw.items():
        if not NAME.fullmatch(name):
            raise ValueError("a profile name is not valid")
        try:
            out[name] = profile(block)
        except ValueError as e:
            raise ValueError(f"profile {name}: {e}") from None
    return out


def config_of(prof: dict, repo: str, source: Path | None) -> dict:
    """Mục workspace, cùng khuôn với gateway.json, của một profile đã kiểm."""
    base = {k: prof[k] for k in ("mode", "write", "step_timeout", "step_timeout_max")}
    if prof["mode"] == "box":
        return {**base, "check_cmd": prof["check_cmd"]}
    return {**base, "max_deliver": prof["max_deliver"], "max_rounds": prof["max_rounds"], "primary": repo,
            "repos": {repo: {"source": str(source), "check_cmd": prof["check_cmd"],
                             "check_timeout": prof["check_timeout"]}}}


# ---------------------------------------------------------------- sổ

def _entry_ok(e: object) -> bool:
    return (isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("id", "repository", "ref", "commit", "profile"))
            and bool(_ID.fullmatch(e["id"])) and bool(_SHA.fullmatch(e["commit"]))
            and isinstance(e.get("config"), dict) and e["config"].get("mode") in ("box", "host")
            and type(e.get("revision", 0)) is int and e.get("revision", 0) >= 0
            and ("disabled_at" not in e or runs._time(e["disabled_at"]))
            and ("updating" not in e or isinstance(e["updating"], str)))


def load(root: Path) -> dict[str, dict]:
    """Mọi mục của sổ. Chưa có tệp thì rỗng; tệp có mà hỏng thì RegistryError, để không ai ghi đè lên nó."""
    path = root / FILE
    if not os.path.lexists(path):
        return {}
    d = runs._load(path)
    if not isinstance(d, dict) or not all(NAME.fullmatch(n) and _entry_ok(e) for n, e in d.items()):
        raise RegistryError("the workspace registry on the server cannot be read; the user repairs it at the machine")
    return d


def revision(entries: dict) -> str:
    """Mã của cả sổ: đổi khi bất kỳ mục nào đổi. `revision` của mục chỉ tăng, nên tắt rồi bật lại không ra mã cũ."""
    return hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()


def disable(root: Path, name: str, *, now: float) -> dict:
    """Đánh dấu mục là tắt, trả mục. Không chạm tệp nào khác. Đã tắt thì không ghi. Người gọi giữ khoá đăng ký."""
    entries = load(root)
    entry = entries[name]
    if "disabled_at" not in entry:
        entry = {**entry, "disabled_at": now, "revision": entry.get("revision", 0) + 1}
        runs._write(root / FILE, {**entries, name: entry})
    return entry


# ---------------------------------------------------------------- nguồn

def checkout_path(repository: str) -> Path:
    """Checkout chính của Linh, ~/Documents/<tên repo>, đã kiểm."""
    return check_source(Path.home() / "Documents" / split_repository(repository)[1], repository)


def check_source(path: Path, repository: str) -> Path:
    """`path` là thư mục thật, .git thật (không phải worktree), `origin` đúng là `repository`. Chỉ đọc."""
    owner, repo = split_repository(repository)
    try:
        real = path.resolve() == path and (path / ".git").is_dir() and not (path / ".git").is_symlink()
    except (OSError, RuntimeError):
        real = False
    if not real:
        raise RegistryError("this profile needs an existing main checkout in ~/Documents with the repository's name")
    origin = rundir.origin_github(path)
    if origin is None or [x.lower() for x in origin] != [owner.lower(), repo.lower()]:
        raise RegistryError("the origin of the checkout in ~/Documents is not that GitHub repository")
    if rundir.risky_config(path) != []:
        raise RegistryError("the git settings of the checkout in ~/Documents could run a program or redirect origin")
    return path


def resolve(repository: str, ref: str, prof: dict) -> str:
    """Commit mà nhánh đang trỏ tới trên origin. Không ghi gì, kể cả vào checkout của Linh."""
    if prof["mode"] == "host" and ref != "main":
        raise RegistryError("a host profile works on main only: every host run starts from origin/main")
    if prof["mode"] == "host" and prof["source"] == "checkout":
        sha = rundir.branch_head(checkout_path(repository), ref, "origin", timeout=RESOLVE_SECONDS)
    else:
        sha = rundir.branch_head("/", ref, url_of(repository), timeout=RESOLVE_SECONDS)
    if sha is None:
        raise RegistryError("the repository could not be read on GitHub with the server's git login; check the name")
    if not sha:
        raise RegistryError("that branch does not exist in the repository")
    return sha


def check_free(name: str, prof: dict, ws_root: Path) -> None:
    """Chưa có gì ở những chỗ lượt đăng ký sẽ tạo. Thứ đã có không bao giờ bị dùng lại hay ghi đè.
    ponytail: máy tắt đúng giữa lúc chuyển thư mục vào chỗ và lúc ghi sổ thì thư mục còn lại, và tên đó bị từ chối ở
    đây tới khi Linh xoá tay; thêm nhật ký nếu có ngày gặp thật."""
    places = [ws_root / name]
    if prof["mode"] == "host" and prof["source"] == "clone":
        places.append(managed_root() / name)
    if any(os.path.lexists(p) for p in places):
        raise RegistryError(f"a directory for workspace {name!r} already exists on the server; choose another name")


def settings_of(name: str, entry: dict) -> dict:
    """Nội dung profile (như `profile()` trả) mà `config` của mục được dựng từ đó. Mục cũ không ghi `source`: suy từ
    chỗ của repo. Config không dựng lại được đúng như đang ghi thì RegistryError."""
    cfg, repo = entry["config"], split_repository(entry["repository"])[1]
    try:
        raw = {k: cfg[k] for k in ("mode", "write", "step_timeout", "step_timeout_max")}
        source = None
        if cfg["mode"] == "box":
            raw["check_cmd"] = cfg["check_cmd"]
        else:
            r = cfg["repos"][repo]
            source = Path(r["source"])
            kinds = {Path.home() / "Documents" / repo: "checkout", managed_root() / name / repo: "clone"}
            raw |= {"source": kinds[source], "max_deliver": cfg["max_deliver"], "max_rounds": cfg["max_rounds"],
                    "check_cmd": r["check_cmd"], "check_timeout": r["check_timeout"]}
        out = profile(raw)
        if config_of(out, repo, source) == cfg:
            return out
    except (KeyError, TypeError, ValueError):
        pass
    raise RegistryError("the stored settings of this workspace are not valid; the user looks at the server")


def config_for(entry: dict, settings: dict) -> dict:
    """`config` mới của mục theo `settings`; repo và chỗ của nó giữ nguyên."""
    repo = split_repository(entry["repository"])[1]
    source = Path(entry["config"]["repos"][repo]["source"]) if settings["mode"] == "host" else None
    return config_of(settings, repo, source)


# ---------------------------------------------------------------- dựng

def _clone(staging: Path, repository: str, ref: str, commit: str, *, keep_origin: bool,
           undone: str = "nothing was registered", again: str = "register_workspace") -> None:
    """Một nhánh của repo vào thư mục trống `staging`, đứng ở đúng `commit`. Không hook mẫu, không tag, không
    submodule. `undone`, `again`: chữ của lỗi (điều chưa xảy ra, công cụ để gọi lại)."""
    failed = RegistryError(f"downloading the repository failed; {undone}")
    url, tracking = url_of(repository), f"refs/remotes/origin/{ref}"
    if not rundir._ok(rundir._git(staging, "init", "-q", "--template=", "--object-format=sha1", "-b", ref)):
        raise failed
    if not rundir._ok(rundir._remote_git(staging, "fetch", "--no-write-fetch-head", "--no-auto-gc", "--no-tags",
                                         "--no-recurse-submodules", url, f"+refs/heads/{ref}:{tracking}",
                                         timeout=CLONE_SECONDS)):
        raise failed
    if rundir._sha(staging, tracking) != commit:
        raise RegistryError(f"the branch moved after the plan was approved; {undone}. Call {again} again for a new "
                            "plan")
    # reset ghi index và cây làm việc của bản clone này; GIT_OPTIONAL_LOCKS=0 không cản nó
    if not rundir._ok(rundir._git(staging, "reset", "-q", "--hard", commit, timeout=CLONE_SECONDS)):
        raise failed
    last = ("remote", "add", "origin", url) if keep_origin else ("update-ref", "-d", tracking)
    if not rundir._ok(rundir._git(staging, *last)) or rundir._sha(staging, "HEAD") != commit:
        raise failed


def _clone_box(staged: Path, pin: dict, **words: str) -> None:
    """Bản clone của một workspace `box`: bỏ remote, và không có gì làm hộp thôi khởi động."""
    _clone(staged, pin["repository"], pin["ref"], pin["commit"], keep_origin=False, **words)
    for p in (staged / n for n in PINNED):
        if p.is_symlink() or (p.exists() and not p.is_dir()):
            raise RegistryError(".codex and .agents must be directories in the repository or not exist: "
                                "the sandbox could not start with this workspace")


def _rmdir(path: Path) -> None:
    with contextlib.suppress(OSError):
        os.rmdir(path)


def _install(staged: Path, target: Path, undo: contextlib.ExitStack) -> None:
    """Chuyển `staged` vào `target`, nơi mkdir vừa giành độc quyền: rename chỉ thay được một thư mục rỗng."""
    os.mkdir(target, 0o700)
    undo.callback(shutil.rmtree, target, ignore_errors=True)
    os.chmod(staged, 0o700)
    os.rename(staged, target)   # khác hệ tệp thì hỏng và được gỡ: STATE và ~/Documents phải cùng một hệ tệp


def provision(root: Path, ws_root: Path, name: str, pin: dict, *, check: Callable[[dict], object], now: float) -> dict:
    """Dựng workspace của một kế hoạch đã duyệt rồi ghi sổ, trả mục sổ. `pin`: repository, ref, commit, profile (tên),
    settings (nội dung profile). `check(config)` là phép kiểm cuối của gateway. Người gọi giữ khoá đăng ký. Sổ được ghi
    SAU CÙNG; hỏng ở đâu thì chỉ thứ lời gọi này tạo bị gỡ."""
    entries, prof = load(root), pin["settings"]
    if name in entries:
        raise RegistryError(f"workspace {name!r} is already registered")
    repo = split_repository(pin["repository"])[1]
    staging, new_id = root / "staging", secrets.token_hex(16)
    try:
        shutil.rmtree(staging, ignore_errors=True)      # sót lại từ lượt bị giết giữa chừng
        staged = staging / new_id
        with contextlib.ExitStack() as always, contextlib.ExitStack() as undo:
            always.callback(shutil.rmtree, staging, ignore_errors=True)
            staged.mkdir(mode=0o700, parents=True)
            source = None
            if prof["mode"] == "box":
                _clone_box(staged, pin)
                _install(staged, ws_root / name, undo)
            else:
                if prof["source"] == "checkout":
                    source = checkout_path(pin["repository"])
                else:
                    home = managed_root()
                    home.mkdir(mode=0o700, parents=True, exist_ok=True)
                    if home.resolve() != home:
                        raise RegistryError("the folder for managed clones must not pass through a symlink")
                    _clone(staged, pin["repository"], pin["ref"], pin["commit"], keep_origin=True)
                    source = home / name / repo
                    os.mkdir(source.parent, 0o700)
                    undo.callback(_rmdir, source.parent)
                    _install(staged, source, undo)
                os.mkdir(ws_root / name, 0o700)     # nơi CAO đứng: thư mục rỗng, không phải repo
                undo.callback(_rmdir, ws_root / name)
            entry = {"id": new_id, "repository": pin["repository"], "ref": pin["ref"], "commit": pin["commit"],
                     "profile": pin["profile"], "config": config_of(prof, repo, source), "registered_at": now}
            check(entry["config"])
            runs._write(root / FILE, {**entries, name: entry})
            undo.pop_all()
            return entry
    except OSError as e:
        raise RegistryError("creating the workspace files on the server failed; nothing was registered") from e


KEPT = "the workspace was left as it was"


def _swap(root: Path, target: Path, staged: Path, name: str, entries: dict, undo: contextlib.ExitStack) -> None:
    """Checkout cũ của `target` sang retired/, `staged` vào chỗ. Sổ mang `updating` từ trước lần chuyển đầu, nên máy tắt
    giữa chừng thì mục không dùng được chứ không chạy trên checkout sai. Bản sổ cũ được giữ bằng một hardlink: gỡ lại chỉ
    là các lần đổi tên, chạy được cả khi đĩa đầy."""
    path, before, entry = root / FILE, root / f"{FILE}.before", entries[name]
    old = root / "retired" / f"{name}-{entry['id']}"
    old.parent.mkdir(mode=0o700, exist_ok=True)
    if os.path.lexists(old):
        raise RegistryError(f"an older copy of this workspace is in the way on the server; {KEPT}")
    before.unlink(missing_ok=True)
    os.link(path, before)

    def restore() -> None:
        try:
            if os.path.lexists(old):
                os.rename(old, target)
            os.replace(before, path)
        except OSError as e:    # `updating` còn trong sổ
            raise RegistryError("the update failed and the old checkout could not be put back; the workspace is "
                                "unavailable until the user repairs it on the server") from e
    undo.callback(restore)
    runs._write(path, {**entries, name: {**entry, "updating": old.name}})
    os.rename(target, old)
    os.rename(staged, target)
    undo.callback(shutil.rmtree, target, ignore_errors=True)    # chạy trước restore; chỉ gỡ thứ vừa chuyển vào


def update(root: Path, ws_root: Path, name: str, pin: dict, *,
           commit: Callable[[], contextlib.AbstractContextManager]) -> dict:
    """Áp một kế hoạch sửa đã duyệt, trả mục mới. `pin`: repository, ref, commit, profile, settings, enabled. Đổi ref hay
    commit (chỉ `box`) thì clone mới trước, ngoài `commit()`. `commit()` giữ các khoá chặn run và hỏi-đáp, và kiểm lại
    mọi điều kiện khi vào; mọi thay đổi nằm trong nó. Người gọi giữ khoá đăng ký. Sổ được ghi SAU CÙNG; hỏng thì checkout
    và sổ trở lại như cũ."""
    staging, entry = root / "staging", load(root)[name]
    moved = (pin["ref"], pin["commit"]) != (entry["ref"], entry["commit"])
    try:
        with contextlib.ExitStack() as always:
            new_id = secrets.token_hex(16) if moved else entry["id"]    # mã mới: hộp phải nạp lại
            staged = staging / new_id
            if moved:
                shutil.rmtree(staging, ignore_errors=True)
                always.callback(shutil.rmtree, staging, ignore_errors=True)
                staged.mkdir(mode=0o700, parents=True)
                _clone_box(staged, pin, undone=KEPT, again="update_workspace")
            with commit(), contextlib.ExitStack() as undo:
                entries = load(root)
                entry = entries[name]
                new = {**entry, "id": new_id, **{k: pin[k] for k in ("ref", "commit", "profile")},
                       "config": config_for(entry, pin["settings"]), "revision": entry.get("revision", 0) + 1}
                if pin["enabled"]:
                    new.pop("disabled_at", None)
                if moved:
                    _swap(root, ws_root / name, staged, name, entries, undo)
                runs._write(root / FILE, {**entries, name: new})
                undo.pop_all()
            with contextlib.suppress(OSError):
                (root / f"{FILE}.before").unlink(missing_ok=True)
            return new
    except OSError as e:
        raise RegistryError(f"changing the workspace files on the server failed; {KEPT}") from e
