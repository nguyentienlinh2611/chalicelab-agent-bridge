"""Tham số của một run (model, mức suy luận, hạn bước): hằng số và luật dùng chung cho gateway, bước cài, lệnh kiểm.

Chỉ dùng thư viện chuẩn: bước cài chạy tệp này bằng Python của hệ thống, ngoài venv của gateway.
"""
import os
import re
import sys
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


def allowed(raw: object) -> dict[str, dict[str, list[str]]]:
    """Danh sách cho phép, lọc từ khối `run_options` của gateway.json. Thứ gì sai dạng thì coi như không có."""
    out = {}
    for role in BASE:
        block = raw.get(role) if isinstance(raw, dict) else None
        block = block if isinstance(block, dict) else {}
        models, efforts = (block.get(k) if isinstance(block.get(k), list) else [] for k in ("models", "efforts"))
        out[role] = {"models": [m for m in models if isinstance(m, str) and MODEL.fullmatch(m)],
                     "efforts": [e for e in efforts if isinstance(e, str) and e in EFFORTS[role]]}
    return out


def worst_case_seconds(max_rounds: int, step_timeout: int) -> int:
    """Thời lượng dài nhất của cả run: hai bước kế hoạch và hai bước mỗi vòng, mỗi bước kịch bản chờ thêm 30 giây,
    cộng 300 giây của lệnh kiểm cuối run."""
    return (2 + 2 * max_rounds) * (step_timeout + 30) + 300


def max_rounds_within(step_timeout: int, ceiling: int = RUN_CEILING_SECONDS) -> int:
    """Số vòng lớn nhất trong 1-5 mà thời lượng dài nhất không quá trần; 0 nếu hạn bước này không vòng nào vừa."""
    return max((n for n in range(1, 6) if worst_case_seconds(n, step_timeout) <= ceiling), default=0)


def worst_case_host(max_rounds: int, step_timeout: int, check_timeouts: Sequence[int], ship_timeout: int = 0,
                    step_overhead: int = HOST_STEP_OVERHEAD, advice: bool = False) -> int:
    """Thời lượng dài nhất của run `host`: hai bước kế hoạch và hai bước mỗi vòng (mỗi bước cộng phần chờ thêm), một
    việc 60 giây của cổng cho mỗi snapshot (trước review-proposal, trước mỗi review-N) và cho `finish`, cộng hạn mọi
    lệnh kiểm (chỉ repo có check_cmd) kèm CHECK_EXTRA mỗi lệnh, một lần CLOSE_TIMEOUT (bước hết hạn: kịch bản đóng
    terminal trước khi dừng) và bước giao nếu có. `advice`: lượt hỏi kỹ thuật thay chỗ một lượt soát (`ask` thay
    `snapshot`, `advice-N` thay `review-N`), nên chỉ thêm một việc của cổng (`advise`)."""
    o = step_overhead
    return ((2 + 2 * max_rounds) * (step_timeout + o) + GATE_JOB_SECONDS * (max_rounds + 2 + advice)
            + sum(t + CHECK_EXTRA for t in check_timeouts) + CLOSE_TIMEOUT + (ship_timeout + o if ship_timeout else 0))


def max_rounds_within_host(step_timeout: int, check_timeouts: Sequence[int], ship_timeout: int = 0,
                           ceiling: int = RUN_CEILING_SECONDS, advice: bool = False) -> int:
    """Số vòng lớn nhất trong 1-5 mà worst_case_host không quá trần; 0 nếu hạn bước này không vòng nào vừa."""
    return max((n for n in range(1, 6)
                if worst_case_host(n, step_timeout, check_timeouts, ship_timeout, advice=advice) <= ceiling), default=0)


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
    """Mọi thứ ChatGPT chọn được từ một danh sách cho phép: (vai, model, mức); mức rỗng là model đứng một mình."""
    return [(role, model, effort) for role in BASE for model in allow[role]["models"]
            for effort in ("", *allow[role]["efforts"])]


def claude_banner(screen: str) -> dict:
    """Đọc màn hình khởi động của Claude Code. CLI không từ chối model lạ hay mức lạ (đo 09/12): model lạ vẫn lên
    kèm dòng "isn't recognized", mức lạ bị bỏ qua im lặng. Thứ nói thật là dòng ngay dưới `Claude Code v…`."""
    lines = screen.splitlines()
    banner = next((b for a, b in zip(lines, lines[1:]) if "Claude Code v" in a and " · " in b), "")
    effort = re.search(r"with (\w+) effort", banner)
    return {"recognized": bool(banner) and "isn't recognized" not in screen,
            "effort": effort.group(1) if effort else None}


def codex_supports(cache: object, model: str, effort: str = "") -> bool:
    """Tra danh mục ~/.codex/models_cache.json: Codex CLI khởi động được với cả model lạ lẫn mức mà model không
    hỗ trợ (đo 09/12), nên banner của nó không chứng minh gì."""
    try:
        entry = next(m for m in cache["models"] if m["slug"] == model)
        return not effort or effort in [level["effort"] for level in entry["supported_reasoning_levels"]]
    except (TypeError, KeyError, StopIteration):
        return False


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "variants":
        sys.exit("usage: python3 -m agent_bridge.options variants <profiles dir> <out dir>")
    print("\n".join(write_variants(Path(sys.argv[2]), Path(sys.argv[3]))))
