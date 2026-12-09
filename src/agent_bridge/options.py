"""Tham số của một run (model, mức suy luận, hạn bước): hằng số và luật dùng chung cho gateway, bước cài, lệnh kiểm.

Chỉ dùng thư viện chuẩn: bước cài chạy tệp này bằng Python của hệ thống, ngoài venv của gateway.
"""
import re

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
