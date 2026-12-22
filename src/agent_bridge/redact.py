"""Che bí mật trong chữ trước khi trả cho ChatGPT. Lớp phòng thủ thứ hai: ranh giới thật là hộp không có bí mật."""
from __future__ import annotations

import re

_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),  # cả khối, không chỉ dòng đầu
    # CAO đã thay DÒNG đầu khối bằng "[REDACTED:pem_private_key]" nhưng để nguyên thân: che từ dấu đó tới END hay hết chữ
    # dấu phải kết thúc dòng của nó (chỉ khoảng trắng/viền khung sau dấu), đúng dạng CAO sinh ra cho khoá thật
    re.compile(r"\[REDACTED:pem_private_key\][ \t│|]*\r?(?:\n|\Z).*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),          # Anthropic (API key và setup-token sk-ant-oat01-)
    re.compile(r"oat0[12]-[A-Za-z0-9_\-]{20,}"),        # setup-token bị cắt mất tiền tố
    re.compile(r"sk-[A-Za-z0-9_\-]{30,}"),              # OpenAI
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),          # GitHub
    re.compile(r"github_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"xox[abprs]-[A-Za-z0-9\-]{10,}"),         # Slack
    re.compile(r"glpat-[A-Za-z0-9_\-]{20,}"),           # GitLab
    re.compile(r"AKIA[0-9A-Z]{16}"),                    # AWS access key id
    # JWT. Phải bắt đầu ở ranh giới: thiếu điều kiện này, một chuỗi dài toàn "eyJeyJ..." làm mẫu thử lại từ mọi
    # vị trí và tốn thời gian bình phương (đo 09/12/2026: tệp 399 KB mất 30 giây).
    re.compile(r"(?<![A-Za-z0-9_\-])eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}"),
    re.compile(r"tunnel_[0-9a-f]{32}"),
    re.compile(r"(?<![0-9])[0-9]{6,12}:AA[A-Za-z0-9_\-]{33}"),   # Telegram bot token
]


_B64 = re.compile(r"[A-Za-z0-9+/]+={0,2}")


def _core(line: str) -> str:
    return line.strip().strip("│|").strip()


def _full(line: str) -> int:
    """64 (PEM) hay 70 (OpenSSH) nếu dòng là một dòng thân khoá đầy đủ, ngược lại 0. Phải có cả chữ hoa lẫn thường:
    chuỗi hex (SHA) không bao giờ khớp."""
    s = _core(line)
    ok = len(s) in (64, 70) and re.fullmatch(r"[A-Za-z0-9+/]+", s) and s.upper() != s and s.lower() != s
    return len(s) if ok else 0


def _headerless_keys(text: str) -> str:
    """Thân khoá không còn dòng tiêu đề (dòng BEGIN nằm trên cửa sổ CAO chụp): từ 3 dòng liên tiếp đúng 64/70 ký tự
    base64, kèm một dòng ngắn cuối và dòng END nếu có."""
    lines, out, i = text.split("\n"), [], 0
    while i < len(lines):
        width = _full(lines[i])
        j = i
        while width and j < len(lines) and _full(lines[j]) == width:
            j += 1
        if width and j - i >= 3:
            end = lambda k: k < len(lines) and re.fullmatch(r"-----END [A-Z ]*PRIVATE KEY-----", _core(lines[k]))
            if j < len(lines) and _B64.fullmatch(_core(lines[j])) and len(_core(lines[j])) < width and (
                    end(j + 1) or (len(_core(lines[j])) >= 8 and _core(lines[j]).upper() != _core(lines[j]) != _core(lines[j]).lower())):
                j += 1
            if end(j):
                j += 1
            out.append("[REDACTED]")
            i = j
        else:
            out.append(lines[i])
            i += 1
    return "\n".join(out)


# mọi dãy dòng base64 nằm ngay trên dòng END là thân khoá, bất kể số dòng (khoá EC nhỏ chỉ có vài dòng); dòng sát END có thể ngắn (≥ 4 ký tự).
# Tìm dòng END trước rồi đi ngược lên từng dòng: một regex gom "các dòng base64 rồi tới END" thử lại từ mọi đầu dòng của
# một dãy base64 không có END bên dưới và tốn thời gian bình phương (đo 14/12/2026: 400 KB dòng 64 ký tự mất cả phút).
_END_LINE = re.compile(r"^[ \t│|]*-----END [A-Z ]*PRIVATE KEY-----", re.M)
_LAST_LINE = re.compile(r"[ \t│|]*[A-Za-z0-9+/]{4,}={0,2}[ \t│|]*\r?")    # dòng sát END
_UPPER_LINE = re.compile(r"[ \t│|]*[A-Za-z0-9+/]{16,}={0,2}[ \t│|]*\r?")  # các dòng trên nó


def _above_end(text: str) -> str:
    out, done = [], 0   # done: hết chỗ đã che trước đó; không đi ngược qua nó
    for m in _END_LINE.finditer(text):
        top, pos, line = None, m.start(), _LAST_LINE
        while pos > done:
            nl = text.rfind("\n", done, pos - 1)
            start = nl + 1 if nl >= 0 else 0
            if (start == 0 and done) or not line.fullmatch(text, start, pos - 1):
                break
            top, pos, line = start, start, _UPPER_LINE
        if top is not None:
            out += [text[done:top], "[REDACTED]"]
            done = m.end()
    return "".join(out) + text[done:]


# N7: phần người dùng và mật khẩu trước @ trong URL thành ***. Độ dài có trần: không trần, chuỗi dài nhiều dấu chấm
# làm mẫu quét lại từ mọi ranh giới từ (thời gian bình phương, test_redact_and_paging).
# Đầu scheme là chữ cái không đứng sau chữ cái (không dùng \b: giữa chữ số và chữ cái không có ranh giới từ, nên
# một URL có tên và mật khẩu viết dính sau `x=1` từng lọt).
_USERINFO = re.compile(r"(?<![A-Za-z])([A-Za-z][A-Za-z0-9+.\-]{0,31}://)[^/\s@]{1,512}@")


def redact(text: str) -> str:
    text = _USERINFO.sub(r"\1***@", text)
    for pat in _PATTERNS:
        text = pat.sub("[REDACTED]", text)
    text = _above_end(text)
    return _headerless_keys(text)
