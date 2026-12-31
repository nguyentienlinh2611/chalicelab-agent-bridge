"""Tham số của một run (model, mức suy luận, hạn bước): hằng số và luật dùng chung cho gateway, bước cài, lệnh kiểm.

Chỉ dùng thư viện chuẩn: bước cài chạy tệp này bằng Python của hệ thống, ngoài venv của gateway.
"""
import json
import os
import re
import stat
import sys
import time
from collections.abc import Sequence
from pathlib import Path

BASE = {"executor": "claude_executor", "reviewer": "codex_reviewer"}
# Gốc riêng của người làm ở chế độ `host` (R30): có biến thể theo mức như gốc của hộp, nhưng không phải một vai mới,
# nên allowed() và cases() không đổi.
HOST_BASE = {"executor": "claude_host_executor"}
# Mức nào có ở đây thì có biến thể profile `<gốc>_<mức>`; gateway chỉ nhận mức nằm trong tập này.
EFFORTS = {"executor": ("low", "medium", "high", "xhigh", "max"),
           "reviewer": ("low", "medium", "high", "xhigh", "max", "ultra")}
EFFORT_FIELD = {"executor": ("claudeConfig", "effort"), "reviewer": ("codexConfig", "model_reasoning_effort")}
MODEL = re.compile(r"[A-Za-z0-9._-]{1,64}")
# Model người soát đã thấy trong danh mục của Codex CLI 0.155.1 ở hộp (31/12/2026) và các mức nó nhận. Đây là TRẦN của
# `run_options.reviewer`, không phải danh sách bật: slug ngoài bảng này không vào được danh sách, dù gateway.json viết ở
# dạng nào. Là hằng số chứ không đọc từ cache của hộp: cache đổi hay mất thì cặp đã duyệt vẫn y nguyên, và hộp (ghi được
# cache) không tự thêm được model. Muốn thêm một model: xem danh mục, rồi sửa bảng này trong một PR.
REVIEWER_MODELS = {"gpt-6-astra": EFFORTS["reviewer"], "gpt-6-sol": EFFORTS["reviewer"],
                   "gpt-6-luna": EFFORTS["reviewer"][:-1], "gpt-5.6-luna": EFFORTS["reviewer"][:-1]}  # Luna: không `ultra`
EXAMPLE = {"reviewer": {"model_efforts": {m: ["low", "medium", "high", "xhigh", "max"] for m in REVIEWER_MODELS}}}
STEP_TIMEOUT_MIN = 120  # giây. Bước ở poc1 mất 19–38 giây (đo 09/12); hạn ngắn hơn vài lần số đó chỉ làm bước chết dở
RUN_CEILING_SECONDS = 8400  # CAO giết kịch bản ở 8.700 giây; chừa 300 giây. Vượt thì từ chối, không tự hạ
DEFAULT_ROUNDS = 3
COOLDOWN_SECONDS = 120  # kịch bản đóng terminal của bước quá hạn ngay (13/12); khoảng nghỉ này chỉ phòng khi việc đóng hỏng
# Chế độ `host` (chặng 2): người làm chạy trên máy, trên một nhánh của repo thật.
DELIVER_LEVELS = ("branch", "pr", "merge")  # mức giao, thấp tới cao (spec 18.3); ở `merge` run vẫn không tự gộp
HOST_DEFAULT_ROUNDS = 2
CHECK_TIMEOUT_DEFAULT = 300  # giây, lệnh kiểm của một repo khi cấu hình không đặt
CHECK_TIMEOUT_MAX = 1800
GATE_JOB_SECONDS = 60  # một việc ngắn của cổng chạy lệnh (snapshot, finish)
HOST_STEP_OVERHEAD = 30  # đo chặng 2: lớn nhất 16,9 giây, làm tròn lên 30
CAO_KILL_SECONDS = 8700  # CAO giết kịch bản ở đây; RUN_CEILING_SECONDS chừa 300 giây
# Hai khoảng chờ của kịch bản `review_loop` ở chế độ host (bằng hằng số cùng tên ở đó; test giữ khớp):
CHECK_EXTRA = 45     # mỗi lệnh kiểm: kịch bản chờ cổng thêm chừng này quanh hạn của lệnh (khoá chuỗi, giết, đọc nốt)
CLOSE_TIMEOUT = 120  # một bước hết hạn: kịch bản đóng terminal của nó (tối đa chừng này) rồi mới chạy finish


def _reviewer(raw: object) -> tuple[dict[str, list[str]], str]:
    """({model: [mức]}, lỗi) của `run_options.reviewer`. Lỗi rỗng là khối đúng dạng (hay không có). Chữ của lỗi là câu
    cố định, không nhắc lại giá trị lạ: nó đi ra ChatGPT.

    Dạng mới {"model_efforts": {model: [mức]}}: sai một chỗ thì không bật gì. Dạng cũ {"models", "efforts"}: tích của hai
    danh sách như trước, bỏ giá trị lạ và bỏ cặp mà model không nhận. Mức luôn xếp theo thứ tự của bảng."""
    block = raw.get("reviewer") if isinstance(raw, dict) else None
    if block is None:
        return {}, ""
    if not isinstance(block, dict):
        return {}, "run_options.reviewer is not an object; no reviewer model is enabled"
    if "model_efforts" not in block:
        models, efforts = block.get("models", []), block.get("efforts", [])
        if not isinstance(models, list) or not isinstance(efforts, list):
            return {}, "models and efforts of run_options.reviewer must be lists; no reviewer model is enabled"
        known = [m for m in models if isinstance(m, str) and m in REVIEWER_MODELS]
        bad = len(known) < len(models) or any(e not in EFFORTS["reviewer"] for e in efforts)
        return ({m: [e for e in REVIEWER_MODELS[m] if e in efforts] for m in known},
                "run_options.reviewer lists a model or an effort this version does not know; it is not offered" if bad else "")
    pairs = block["model_efforts"]
    if block.keys() != {"model_efforts"}:
        why = "model_efforts cannot be combined with any other key"
    elif not isinstance(pairs, dict) or not all(isinstance(v, list) for v in pairs.values()):
        why = "model_efforts must map each model to a list of efforts"
    elif not all(m in REVIEWER_MODELS for m in pairs):
        why = f"model_efforts may only name {list(REVIEWER_MODELS)}"
    elif bad := next((m for m, v in pairs.items() if any(e not in REVIEWER_MODELS[m] for e in v)), None):
        why = f"the efforts of {bad} may only be {list(REVIEWER_MODELS[bad])}"
    elif any(len(set(v)) < len(v) for v in pairs.values()):
        why = "model_efforts lists an effort twice"
    else:
        return {m: [e for e in REVIEWER_MODELS[m] if e in v] for m, v in pairs.items()}, ""
    return {}, f"run_options.reviewer is not valid ({why}); no reviewer model is enabled"


def reviewer_error(raw: object) -> str:
    """Vì sao khối `reviewer` (hay một phần của nó) không được dùng; rỗng khi không có gì sai."""
    return _reviewer(raw)[1]


def allowed(raw: object) -> dict[str, dict]:
    """Danh sách cho phép, lọc từ khối `run_options` của gateway.json. Thứ gì sai dạng thì coi như không có.
    Người soát có thêm `model_efforts`, danh sách thật theo từng model; `efforts` của nó chỉ là phần chung của mọi model,
    để client cũ ghép models × efforts vẫn không ra cặp sai."""
    block = raw.get("executor") if isinstance(raw, dict) else None
    block = block if isinstance(block, dict) else {}
    models, efforts = (block.get(k) if isinstance(block.get(k), list) else [] for k in ("models", "efforts"))
    pairs = _reviewer(raw)[0]
    return {"executor": {"models": [m for m in models if isinstance(m, str) and MODEL.fullmatch(m)],
                         "efforts": [e for e in efforts if isinstance(e, str) and e in EFFORTS["executor"]]},
            "reviewer": {"models": list(pairs), "model_efforts": pairs,
                         "efforts": [e for e in next(iter(pairs.values()), []) if all(e in v for v in pairs.values())]}}


def worst_case_seconds(max_rounds: int, step_timeout: int) -> int:
    """Thời lượng dài nhất của cả run: hai bước kế hoạch và hai bước mỗi vòng, mỗi bước kịch bản chờ thêm 30 giây,
    cộng 300 giây của lệnh kiểm cuối run."""
    return (2 + 2 * max_rounds) * (step_timeout + 30) + 300


def max_rounds_within(step_timeout: int, ceiling: int = RUN_CEILING_SECONDS) -> int:
    """Số vòng lớn nhất trong 1-5 mà thời lượng dài nhất không quá trần; 0 nếu hạn bước này không vòng nào vừa."""
    return max((n for n in range(1, 6) if worst_case_seconds(n, step_timeout) <= ceiling), default=0)


def worst_case_host(max_rounds: int, step_timeout: int, check_timeouts: Sequence[int], ship_timeout: int = 0,
                    step_overhead: int = HOST_STEP_OVERHEAD) -> int:
    """Thời lượng dài nhất của run `host`: hai bước kế hoạch và hai bước mỗi vòng (mỗi bước cộng phần chờ thêm), một
    việc 60 giây của cổng cho mỗi snapshot (trước review-proposal, trước mỗi review-N) và cho `finish`, cộng hạn mọi
    lệnh kiểm (chỉ repo có check_cmd) kèm CHECK_EXTRA mỗi lệnh, một lần CLOSE_TIMEOUT (bước hết hạn: kịch bản đóng
    terminal trước khi dừng) và bước giao nếu có."""
    o = step_overhead
    return ((2 + 2 * max_rounds) * (step_timeout + o) + GATE_JOB_SECONDS * (max_rounds + 2)
            + sum(t + CHECK_EXTRA for t in check_timeouts) + CLOSE_TIMEOUT + (ship_timeout + o if ship_timeout else 0))


def max_rounds_within_host(step_timeout: int, check_timeouts: Sequence[int], ship_timeout: int = 0,
                           ceiling: int = RUN_CEILING_SECONDS) -> int:
    """Số vòng lớn nhất trong 1-5 mà worst_case_host không quá trần; 0 nếu hạn bước này không vòng nào vừa."""
    return max((n for n in range(1, 6) if worst_case_host(n, step_timeout, check_timeouts, ship_timeout) <= ceiling),
               default=0)


def variant_name(role: str, effort: str) -> str:
    return f"{BASE[role]}_{effort}"


def variant_text(base_text: str, role: str, effort: str, base_name: str | None = None) -> str:
    """Profile gốc cộng một mức suy luận: chỉ đổi dòng `name` và thêm đúng một trường vào cuối phần đầu tệp.
    Công cụ được phép, chế độ quyền, codexProfile và lời dặn giữ nguyên từng ký tự. `base_name` là tên của profile gốc
    (mặc định BASE[role]; HOST_BASE[role] cho người làm của `host`)."""
    key, field = EFFORT_FIELD[role]
    lines = base_text.split("\n")
    if effort not in EFFORTS[role] or lines[0] != "---" or "---" not in lines[1:]:
        raise ValueError(f"cannot make a {role} variant for effort {effort!r}")
    end = lines.index("---", 1)
    head, name = lines[1:end], f"name: {base_name or BASE[role]}"
    if head.count(name) != 1 or any(line.split(":")[0] == key for line in head):
        raise ValueError(f"base profile of {role} must have one {name!r} line and no {key}")
    head = [f"{line}_{effort}" if line == name else line for line in head]
    return "\n".join(["---", *head, f"{key}:", f"  {field}: {effort}", *lines[end:]])


def write_variants(src_dir: Path, out_dir: Path) -> list[str]:
    """Ghi mọi biến thể vào out_dir, bỏ tệp .md cũ ở đó, và trả tên các biến thể."""
    bases = [*BASE.items(), *HOST_BASE.items()]  # profile gốc tự nó không phải biến thể: setup.sh cài từ profiles/
    texts = {f"{base}_{effort}": variant_text((Path(src_dir) / f"{base}.md").read_text(), role, effort, base)
             for role, base in bases for effort in EFFORTS[role]}  # dựng hết trước: profile gốc hỏng thì không xoá gì
    out_dir = Path(out_dir)
    if out_dir.is_symlink():  # tệp chạy trên máy: không bao giờ xoá hay ghi qua một symlink
        raise ValueError(f"{out_dir} is a symlink")
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.md"):
        old.unlink()
    for name, text in texts.items():
        fd = os.open(out_dir / f"{name}.md", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "w") as f:
            f.write(text)
    return list(texts)


def cases(allow: dict) -> list[tuple[str, str, str]]:
    """Mọi thứ ChatGPT chọn được từ một danh sách cho phép: (vai, model, mức); mức rỗng là model đứng một mình.
    Mức của người soát lấy theo từng model, không lấy phần chung `efforts`."""
    return [(role, model, effort) for role in BASE for model in allow[role]["models"]
            for effort in ("", *allow[role].get("model_efforts", {}).get(model, allow[role]["efforts"]))]


def claude_banner(screen: str) -> dict:
    """Đọc màn hình khởi động của Claude Code. CLI không từ chối model lạ hay mức lạ (đo 09/12): model lạ vẫn lên
    kèm dòng "isn't recognized", mức lạ bị bỏ qua im lặng. Thứ nói thật là dòng ngay dưới `Claude Code v…`."""
    lines = screen.splitlines()
    banner = next((b for a, b in zip(lines, lines[1:]) if "Claude Code v" in a and " · " in b), "")
    effort = re.search(r"with (\w+) effort", banner)
    return {"recognized": bool(banner) and "isn't recognized" not in screen,
            "effort": effort.group(1) if effort else None}


CATALOG_BYTES = 5_000_000
# Slug được phép đi ra ngoài: hộp ghi được cache, nên một slug tuỳ ý là chữ tuỳ ý tới ChatGPT.
_SLUG = re.compile(r"gpt-[0-9]{1,2}(\.[0-9]{1,2})?(-[a-z]{1,12})?")
_WHEN = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,9})?(Z|[+-]\d\d:\d\d)")


def once(pairs: list[tuple]) -> dict:
    """`object_pairs_hook` của json: khoá trùng là ValueError. json giữ giá trị sau cùng, nên một model ẩn thành model
    chọn được, và ghi lại gateway.json làm mất khoá trước mà Linh không biết."""
    d = dict(pairs)
    if len(d) < len(pairs):
        raise ValueError("a key appears twice")
    return d


def _catalog_file(state: Path) -> tuple[bytes, float]:
    """STATE/home/.codex/models_cache.json và giờ sửa. Hộp ghi được `home`: không đi theo symlink ở `.codex` hay ở tệp,
    chỉ tệp thường, có trần cỡ. OSError hay ValueError khi không đọc được."""
    at = os.open(Path(state) / "home", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name, flags in ((".codex", os.O_DIRECTORY), ("models_cache.json", os.O_NONBLOCK)):
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | flags, dir_fd=at)
            os.close(at)
            at = fd
        info = os.fstat(at)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("not a regular file")
        with os.fdopen(os.dup(at), "rb") as f:
            data = f.read(CATALOG_BYTES + 1)
        if len(data) > CATALOG_BYTES:
            raise ValueError("too large")
        return data, info.st_mtime
    finally:
        os.close(at)


def codex_catalog(state: Path) -> dict:
    """Danh mục model mà Codex CLI trong hộp tự lưu, chỉ các trường trong danh sách trắng (tệp còn có mã tài khoản và lời
    nhắc). Không gọi mạng. {"status": "ok" | "unknown", "reason", "fetched_at", "file_mtime", "models": {slug: {
    "display_name", "efforts", "default_effort", "visibility"}}}. Có mặt ở đây KHÔNG chứng minh gói thuê bao gọi được."""
    out = {"status": "unknown", "reason": "", "fetched_at": None, "file_mtime": None, "models": {}}
    try:
        data, mtime = _catalog_file(state)
    except FileNotFoundError:
        return {**out, "reason": "the reviewer's sandbox has no model catalog yet"}
    except (OSError, ValueError):
        return {**out, "reason": "the model catalog in the reviewer's sandbox is not a readable regular file"}
    out["file_mtime"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(mtime))
    try:
        cache = json.loads(data, object_pairs_hook=once)
    except (ValueError, RecursionError):
        cache = None
    listed = cache.get("models") if isinstance(cache, dict) else None
    if not isinstance(listed, list):
        return {**out, "reason": "the model catalog in the reviewer's sandbox is damaged"}
    known, models = EFFORTS["reviewer"], {}
    for m in listed:
        slug = m.get("slug") if isinstance(m, dict) else None
        if not isinstance(slug, str) or not _SLUG.fullmatch(slug):
            continue
        if slug in models:      # hai mục cùng slug: không đoán mục nào đúng
            return {**out, "reason": "the model catalog in the reviewer's sandbox lists a model twice"}
        if not isinstance(m.get("supported_reasoning_levels"), list):
            continue
        name, default, seen = m.get("display_name"), m.get("default_reasoning_level"), m.get("visibility")
        supported = [level.get("effort") for level in m["supported_reasoning_levels"] if isinstance(level, dict)]
        models[slug] = {"display_name": name if isinstance(name, str) and name.lower().replace(" ", "-") == slug else None,
                        "efforts": [e for e in known if e in supported],
                        "default_effort": default if default in known else None,
                        "visibility": seen if seen in ("list", "hide", "none") else "unknown"}
    if not models:
        return {**out, "reason": "the model catalog in the reviewer's sandbox has no usable model"}
    when = cache.get("fetched_at")
    return {**out, "status": "ok", "models": models,
            "fetched_at": when if isinstance(when, str) and _WHEN.fullmatch(when) else None}


def codex_supports(catalog: dict, model: str, effort: str = "") -> bool:
    """Tra kết quả của `codex_catalog`: Codex CLI khởi động được với cả model lạ lẫn mức mà model không hỗ trợ (đo
    09/12), nên banner của nó không chứng minh gì. Model ẩn không phải thứ để chọn; danh mục không đọc được là False."""
    entry = catalog["models"].get(model)
    return entry is not None and entry["visibility"] == "list" and (not effort or effort in entry["efforts"])


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "variants":
        sys.exit("usage: python3 -m agent_bridge.options variants <profiles dir> <out dir>")
    print("\n".join(write_variants(Path(sys.argv[2]), Path(sys.argv[3]))))
