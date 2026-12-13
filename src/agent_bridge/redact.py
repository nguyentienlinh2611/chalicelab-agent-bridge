"""Che bí mật trong chữ trước khi trả cho ChatGPT. Lớp phòng thủ thứ hai: ranh giới thật là hộp không có bí mật."""
from __future__ import annotations

import re

_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),  # cả khối, không chỉ dòng đầu
    # CAO đã thay DÒNG đầu khối bằng "[REDACTED:pem_private_key]" nhưng để nguyên thân: che từ dấu đó tới END hay hết chữ
    re.compile(r"\[REDACTED:pem_private_key\].*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),          # Anthropic (API key và setup-token sk-ant-oat01-)
    re.compile(r"oat0[12]-[A-Za-z0-9_\-]{20,}"),        # setup-token bị cắt mất tiền tố
    re.compile(r"sk-[A-Za-z0-9_\-]{30,}"),              # OpenAI
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),          # GitHub
    re.compile(r"github_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),                    # AWS access key id
    # JWT. Phải bắt đầu ở ranh giới: thiếu điều kiện này, một chuỗi dài toàn "eyJeyJ..." làm mẫu thử lại từ mọi
    # vị trí và tốn thời gian bình phương (đo 09/12/2026: tệp 399 KB mất 30 giây).
    re.compile(r"(?<![A-Za-z0-9_\-])eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}"),
    re.compile(r"tunnel_[0-9a-f]{32}"),
]


def redact(text: str) -> str:
    for pat in _PATTERNS:
        text = pat.sub("[REDACTED]", text)
    return text
