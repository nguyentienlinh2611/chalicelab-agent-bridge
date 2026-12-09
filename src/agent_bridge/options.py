"""Tham số của một run (model, mức suy luận, hạn bước): hằng số và luật dùng chung cho gateway, bước cài, lệnh kiểm.

Chỉ dùng thư viện chuẩn: bước cài chạy tệp này bằng Python của hệ thống, ngoài venv của gateway.
"""
import re
import sys
from pathlib import Path

BASE = {"executor": "claude_executor", "reviewer": "codex_reviewer"}
# Mức nào có ở đây thì có biến thể profile `<gốc>_<mức>`; gateway chỉ nhận mức nằm trong tập này.
EFFORTS = {"executor": ("low", "medium", "high", "xhigh", "max"),
           "reviewer": ("low", "medium", "high", "xhigh", "max", "ultra")}
EFFORT_FIELD = {"executor": ("claudeConfig", "effort"), "reviewer": ("codexConfig", "model_reasoning_effort")}
MODEL = re.compile(r"[A-Za-z0-9._-]{1,64}")
STEP_TIMEOUT_MIN = 120  # giây. Bước ở poc1 mất 19–38 giây (đo 09/12); hạn ngắn hơn vài lần số đó chỉ làm bước chết dở
COOLDOWN_SECONDS = 120  # terminal của bước quá hạn có thể còn sống khoảng 90 giây sau khi run đã lỗi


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


def variant_name(role: str, effort: str) -> str:
    return f"{BASE[role]}_{effort}"


def variant_text(base_text: str, role: str, effort: str) -> str:
    """Profile gốc cộng một mức suy luận: chỉ đổi dòng `name` và thêm đúng một trường vào cuối phần đầu tệp.
    Công cụ được phép, chế độ quyền, codexProfile và lời dặn giữ nguyên từng ký tự."""
    key, field = EFFORT_FIELD[role]
    lines = base_text.split("\n")
    if effort not in EFFORTS[role] or lines[0] != "---" or "---" not in lines[1:]:
        raise ValueError(f"cannot make a {role} variant for effort {effort!r}")
    end = lines.index("---", 1)
    head, name = lines[1:end], f"name: {BASE[role]}"
    if head.count(name) != 1 or any(line.split(":")[0] == key for line in head):
        raise ValueError(f"base profile of {role} must have one {name!r} line and no {key}")
    head = [f"{line}_{effort}" if line == name else line for line in head]
    return "\n".join(["---", *head, f"{key}:", f"  {field}: {effort}", *lines[end:]])


def write_variants(src_dir: Path, out_dir: Path) -> list[str]:
    """Ghi mọi biến thể vào out_dir, bỏ tệp .md cũ ở đó, và trả tên các biến thể."""
    texts = {variant_name(role, effort): variant_text((Path(src_dir) / f"{BASE[role]}.md").read_text(), role, effort)
             for role in BASE for effort in EFFORTS[role]}  # dựng hết trước: profile gốc hỏng thì không xoá gì
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.md"):
        old.unlink()
    for name, text in texts.items():
        (out_dir / f"{name}.md").write_text(text)
    return list(texts)


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "variants":
        sys.exit("usage: python3 -m agent_bridge.options variants <profiles dir> <out dir>")
    print("\n".join(write_variants(Path(sys.argv[2]), Path(sys.argv[3]))))
