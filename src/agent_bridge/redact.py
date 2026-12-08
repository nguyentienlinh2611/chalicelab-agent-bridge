"""Output redaction — xoá pattern secret trước khi trả về tool caller."""
from __future__ import annotations

import re

# Pattern token / key / cert
_PATTERNS = [
    re.compile(r'oat0[12]-[A-Za-z0-9_\-]{20,}'),     # Claude setup-token
    re.compile(r'sk-ant-[A-Za-z0-9_\-]{20,}'),         # Anthropic API key
    re.compile(r'sk-[A-Za-z0-9_\-]{30,}'),             # OpenAI API key
    re.compile(r'-----BEGIN [A-Z ]{5,30}-----'),        # PEM header
    re.compile(r'eyJ[A-Za-z0-9_\-]{30,}'),             # JWT
]

# Đường dẫn tuyệt đối ngoài /workspace (thay bằng /workspace/...)
_ABS_PATH = re.compile(r'/home/[^/\s]+(/[^\s<>"\']{3,})')


def redact(text: str, workspace_root: str = "/workspace") -> str:
    for pat in _PATTERNS:
        text = pat.sub('[REDACTED]', text)
    # Redact đường dẫn host tuyệt đối ngoài workspace
    def _replace_path(m: re.Match) -> str:
        rel = m.group(1)
        return workspace_root + rel
    text = _ABS_PATH.sub(_replace_path, text)
    return text


def cap(text: str, max_bytes: int = 51200) -> tuple[str, bool]:
    """Cắt text ở max_bytes, trả về (text_capped, was_capped)."""
    encoded = text.encode('utf-8', errors='replace')
    if len(encoded) <= max_bytes:
        return text, False
    return encoded[:max_bytes].decode('utf-8', errors='replace') + '\n[...TRUNCATED]', True
