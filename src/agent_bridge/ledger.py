"""Sổ lệnh của một run `host` (Task 15, spec 17.4): các lần gọi công cụ mà người làm tự ghi trong bản ghi phiên Claude
Code của nó, rút ra lúc chốt và che bí mật trước khi ghi `STATE/run/commands/<run_id>.json`.

Đây là lời tác tử tự ghi, không phải bằng chứng độc lập: bản ghi phiên nằm dưới ~/.claude của Linh, người làm chạy
cùng tài khoản nên sửa được nó (`SOURCE`). Phần quan sát độc lập là `github_writes_seen` của bảng chốt.

Đường đọc (không glob): thư mục dự án `<projects>/<thư mục dự án của cwd>` mở một lần (O_DIRECTORY | O_NOFOLLOW), rồi
tương đối với nó:
- `<session_id>.jsonl`: `session_id` phải là UUID chữ thường;
- `<session_id>/subagents/`, mỗi tầng mở O_DIRECTORY | O_NOFOLLOW, và trong đó chỉ các tệp tên
  `agent-[A-Za-z0-9_-]{1,64}.jsonl`, theo thứ tự tên, tối đa SUBAGENTS_MAX tệp (quá thì `note: subagents_truncated`
  trên mục của phiên). Claude Code ghi lời gọi công cụ của subagent (công cụ Agent/Task) vào đó, không vào tệp chính.
Mỗi tệp mở O_NOFOLLOW, phải là tệp thường, đọc tối đa `max_bytes` byte; quá thì `truncated` và chỉ đọc các dòng trọn.

Dạng bản ghi (đọc tên trường từ run `wf-20261216-071532-ca60`, 16/12/2026): mỗi dòng một JSON; dòng `assistant` mang
`message.content[]` có khối `tool_use` (`id`, `name`, `input`), dòng `user` mang khối `tool_result` (`tool_use_id`,
`is_error` có thể vắng, `content` là chuỗi hay danh sách khối chữ). Dòng `api-request-blob` chép lại các khối đó cho lời
gọi API sau: không đọc, nếu không mỗi lệnh bị đếm nhiều lần. Một `tool_use` id chỉ được tính một lần trong tệp chính và
các tệp subagent của nó. Mỗi mục có cờ `error` (lấy từ `is_error` của kết quả); cờ `hook_denied` đã bỏ cùng hook
(spec 18.2), sổ cũ còn cờ đó vẫn đọc được (`read` bỏ nó).

Bộ nhớ có trần: các mục giữ trong một deque 2.000 phần tử, số đếm tính dần, `tool_use` chờ kết quả giữ tối đa
ENTRIES_MAX (mục cũ hơn đã ra khỏi deque nên không cần cờ nữa)."""
from __future__ import annotations

import functools
import json
import os
import re
import stat
import tempfile
import time
from collections import Counter, deque
from collections.abc import Iterator
from pathlib import Path

from agent_bridge import cao, runs
from agent_bridge.redact import redact

COMMANDS = cao.STATE / "run" / "commands"
SOURCE = ("self-reported: extracted from the executor's own session transcript, which runs under the same user "
          "account and could be altered by it")
MAX_BYTES = 20_000_000      # byte đọc tối đa của một tệp bản ghi phiên (tệp chính hay một tệp subagent)
TOTAL_BYTES = 40_000_000    # byte đọc tối đa cho cả một lần dựng (mọi phiên, mọi tệp subagent)
MASK_CHARS = 8_000_000      # ký tự đem che tối đa trong một lần dựng; quá trần thì tóm tắt là tên công cụ
DEADLINE_EVERY = 1000       # dòng giữa hai lần xem hạn giờ
DEADLINE_BLOCKS = 100       # khối `message.content` (đếm qua các dòng của một tệp) giữa hai lần xem hạn giờ
NAME_CUT = 256              # ký tự tên công cụ xét trước khi làm sạch
ENTRIES_MAX = 2000          # mục giữ lại (những mục cuối)
SUMMARY_MAX = 2000          # ký tự mỗi `summary`
TOOL_MAX = 64               # ký tự tên công cụ
NAME_MAX = 100              # ký tự mã phiên, dấu thời gian
ID_MAX = 200                # ký tự một tool_use id; dài hơn thì coi như không có id
COUNTS_MAX = 100            # tên công cụ khác nhau trong `counts`; tên mới sau đó đếm vào OTHER
OTHER = "[other tools]"
SUBAGENTS_MAX = 50          # tệp subagent đọc tối đa cho một phiên
SEEN_MAX = 200_000          # id đã gặp giữ để bỏ trùng giữa tệp chính và tệp subagent; quá thì bỏ trùng hết đảm bảo
READ_MAX = 64 << 20         # byte tối đa của tệp sổ khi đọc lại
# ký tự đầu vào xét trước khi che: đầu ra chỉ giữ SUMMARY_MAX ký tự đầu (plain_line chỉ làm chữ dài ra), nên phần sau
# INPUT_MAX không bao giờ ra ngoài; một bí mật bắt đầu trước SUMMARY_MAX vẫn nằm trọn trong phần được che
INPUT_MAX = 16 * SUMMARY_MAX
_SID = re.compile(r"[0-9a-f-]{36}")
_AGENT = re.compile(r"agent-[A-Za-z0-9_-]{1,64}\.jsonl")
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_FILE_TOOLS = ("Read", "Write", "Edit", "NotebookEdit")

# Che giá trị (mask_assignments). Chạy sau redact.redact (redact đã che phần người dùng:mật khẩu@ trong URL). Mỗi mẫu
# không vượt qua xuống dòng. Mọi tên chỉ được thử ở đầu một dãy ký tự tên (lookbehind) và dãy đó được đọc một lần
# (lượng từ chiếm hữu `++`): không vậy thì một dãy chữ dài không có dấu phân cách làm mẫu thử lại từ mọi vị trí (thời
# gian bình phương).
MASK = "***"
_WORDS = r"token|secret|pass|key|auth|cookie|session|credential|sig"     # sig: cả `signature` và `?sig=` (SAS)
_NAME = r"(?<![\w-])(?=[\w-]*?(?:" + _WORDS + r"))[\w-]++"
# Nháy không đóng cũng là giá trị (tới chỗ dãy dừng): mẫu không bao giờ thất bại sau một lần quét dài, nên một dòng
# toàn `token=\"x ` vẫn che trong thời gian tuyến tính.
_IN_SINGLE, _IN_DOUBLE, _IN_ESCAPED = r"[^'\n]*+", r"(?:[^\"\\\n]|\\.)*+", r"(?:[^\"\\\n]|\\[^\"\n])*+"
# Khoảng trắng, hay dấu câu rồi mã tới khoảng trắng: dấu nháy đứng trước đó đóng một chuỗi chứ không mở giá trị
# (`grep '\''token='\'' f && …`, `API_KEY="v"';ls x`). Tập ký tự hẹp có chủ ý: một bí mật mở đầu bằng dấu câu và có ký
# hiệu khác (`'\'';x!9#…`) không phải mã, nên vẫn là giá trị. Mọi dạng nháy của _QUOTED đều xét điều này, kể cả hai
# dạng thường: `grep -rn "token=" src; mysql -p"v" db` từng đọc nháy đóng sau `token=` thành nháy mở, che cả phần
# lệnh ở giữa và để lộ `v`. Cái giá đã nhận: một giá trị ngắn trong nháy mở đầu bằng khoảng trắng, hay bằng dấu câu rồi
# mã tới khoảng trắng (`token=' v'`, `PASS=';abc def'`), không còn bị che.
# Dãy mã cũng được hết ở một dấu nháy đứng ngay sau `=` (`"token=";password="v" run`, LE-2): nháy đó mở giá trị kế tiếp.
# Cùng cái giá: `PASS=";x=" y` không còn bị che.
_CODE = r"(?:\s|$|[;&|),\]}][\w./()\[\]{},;:&|=$*-]*+(?:\s|$|(?<==)[\"']))"


def _between(mark: str, inside: str) -> str:
    """Giá trị giữa hai dấu `mark` viết bằng nhiều ký tự. Không có dấu đóng trên cùng dòng thì không khớp (trừ khi giá
    trị chạy tới hết dòng): rơi về hai dạng thường, phần còn lại do _GLUED lo."""
    return f"{mark}(?!{_CODE}){inside}(?:{mark}|(?![^\\n]))"


# `'\''` và `'"'"'` là một dấu ' trong kịch bản nằm trong '…' (`ssh h '…'`, `python3 -c '…'`); ba dấu liền là nháy ba
# của Python
_SPLICES = [mark for one in (r"'\\''", r"'\"'\"'") for mark in (f"(?:{one}){{3}}", one)]
_QUOTED = "|".join([*(_between(mark, _IN_SINGLE) for mark in _SPLICES),
                    _between(r"\"\"\"", _IN_DOUBLE), _between("'''", _IN_SINGLE),
                    f"\"(?!{_CODE})" + _IN_DOUBLE + r"\"?", f"'(?!{_CODE})" + _IN_SINGLE + "'?"])
_OP = r"(?![-<>|;&])"         # một giá trị không bao giờ là cờ kế tiếp hay toán tử shell (`<<<`, `<`, `|`, `;`, `&`, `>`)
# giá trị trong nháy, có thể có tiền tố chuỗi Python (f"…", b"…", rb"…"); sau tiền tố, nháy có `\` trước (`f\"…\"` trong
# `python3 -c "…"`) đóng ở `\"` kế tiếp, để mã sau nó trong cùng chuỗi `-c` còn thấy
_STRING = (r"(?:\\?[fFbBrRuU]{1,2}(?:" + _between(r"(?:\\\"){3}", _IN_ESCAPED) + "|" + _between(r"\\\"", _IN_ESCAPED)
           + r"|\\?(?:" + _QUOTED + r"))|\\?(?:" + _QUOTED + "))")
# Giá trị trần không mở đầu bằng nháy đóng có `\` trước (LE-1): không vậy thì `\"` mà _STRING vừa từ chối thành một từ,
# nuốt luôn `;` và tên lệnh kế tiếp, nên luật của lệnh đó không chạy và mật khẩu của nó hiện ra.
_VALUE = r"(?:" + _STRING + r"|(?!\\[\"']" + _CODE + r")[^\s\"']\S*+|(?=\s|$))"
_WORD_VALUE = r"(?:" + _QUOTED + r"|[^\s\"']\S*+)"
# nháy, `]`, `\` trước dấu (JSON trong chuỗi shell: `{\"password\":\"v\"}`; dài nhất là `'"'"']`)
_SEP_PREFIX = r"[\\\"'\]]{0,6}[ \t]*"
# tên kiểu tiêu đề hay khoá, rồi `:`: giá trị là chuỗi trong nháy (có thể có `\` trước), hay phần còn lại tới dấu nháy
# hay hết dòng
_NAMED_COLON = re.compile(r"(?i)(" + _NAME + _SEP_PREFIX + r":[ \t]*)(?:" + _STRING + r"|[^\"'\n]*)")
# tên rồi `=` (gán trong shell, khoá dict, tham số URL `?token=`): giá trị là chuỗi trong nháy hay một từ
_NAMED_EQ = re.compile(r"(?i)(" + _NAME + _SEP_PREFIX + r"=[ \t]*)" + _VALUE)
_BEARER = re.compile(r"(?i)(?<![\w-])(bearer[ \t]+)(?:" + _QUOTED + r"|[^\s\"'*]++)")
_LONG_FLAG = re.compile(r"(?i)(?<!\S)(--(?=[\w-]*?(?:token|api-?key|secret|pass|auth|credential|sig))[\w-]++"
                        r"(?:[ \t]+(?:<<<[ \t]*)?|<<<[ \t]*))" + _OP + _WORD_VALUE)   # `--with-token <<< v`, `<<<v`
# tên trong nháy, rồi `,` (tiêu đề truyền làm hai đối số: `add_header("Authorization","token v")`); nháy có thể có
# `\` trước (JSON trong `python3 -c "…"`) hay là `'\''`, `'"'"'`
_NAMED_COMMA = re.compile(r"(?i)(\\?[\"']" + _NAME + r"[\\\"']{1,6}[ \t]*,[ \t]*)(?:" + _STRING + r"|[^\s\"',)]++)")
_USER = re.compile(r"(?<!\S)(-u[ \t]*|--user(?:=|[ \t]+))(" + _WORD_VALUE + ")")
_SHORT_P = re.compile(r"(?<!\S)(-p)(?=\S)" + _VALUE)
# Phần dính liền sau một giá trị trong nháy (`f'{p}''v'`, `"a"'v'`, `b"a"v`) cũng là giá trị, tới khoảng trắng. Nó chỉ
# được đánh dấu (_GLUE sau MASK) rồi bỏ khi mọi luật có tên đã chạy: bỏ ngay thì tên của một giá trị kế tiếp dính ở đó
# (`f(token=f"{a}",headers={"Authorization": "v"})`) mất theo, và giá trị đó lộ.
_GLUE = "\0"
_OPENED = re.compile(r"\\?(?:[fFbBrRuU]{1,2}\\?)?[\"']")
_GLUED = re.compile(r"\\?[\"'][\\\"']*+(?!" + _CODE + ")")          # một mảnh nháy nữa mở ra
_CLOSED = re.compile(r"\\?[\"'][\\\"']*+(?=" + _CODE + ")")         # dấu đóng của lớp ngoài
_SPACE = re.compile(r"\s")
_GLUE_END = re.compile(re.escape(MASK + _GLUE) + r"\S*+")
# Luật theo đoạn lệnh (đoạn = giữa `;`, `&`, `|`, xuống dòng): chỉ trong đoạn mở đầu bằng một chương trình đã biết
# nhận mật khẩu ở cờ ngắn, nên `mkdir -p`, `ssh -p 22`, `cp -a` không bị đụng.
_SEGMENT_SPLIT = re.compile(r"([;&|\n])")
_SEGMENT_TOOL = re.compile(r"[ \t]*(?:sudo[ \t]+)?(?:sshpass|docker|podman|nerdctl|helm|redis-cli|mysql|twine|az"
                           r"|gh[ \t]+secret|aws[ \t]+configure)(?!\S)")
_SEGMENT_FLAG = re.compile(r"(?<!\S)((?:-p|-a|-b|--password|--body|aws_secret_access_key|aws_session_token)[ \t]+)"
                           + _OP + _WORD_VALUE)
# `config set <tên có từ khoá> VALUE`, `config <tên có từ khoá> VALUE`, `config create … <tên có từ khoá> VALUE`
# (npm, yarn, poetry, rclone, git config): sau chữ `config` trong đoạn, mỗi cặp "tên có từ khoá, khoảng trắng, giá trị"
_CONFIG = re.compile(r"(?<![\w-])config(?![\w-])")
_CONFIG_PAIR = re.compile(r"(?i)(?<!\S)((?=\S*?(?:" + _WORDS + r"))\S++[ \t]+)" + _OP + _WORD_VALUE)
# Luật chung, chạy sau mọi luật có tên: một dãy tối đa [A-Za-z0-9+/_=.%-] dài ≥ 20 ký tự (`%`: giá trị mã hoá URL là
# một dãy), có cả chữ lẫn số, bị che cả dãy. Không che dãy là đường dẫn: có `/` và mỗi phần (tách theo `/`) ngắn hơn
# 20, hay mọi mảnh của phần đó (tách theo `.`, `_`, `-`) ngắn hơn 8 hoặc không có cả chữ lẫn số
# (`chalicelab-agent-bridge-wt-stage2` giữ, UUID hay khoá có gạch trong URL bị che). Khoá bí mật AWS (40 ký tự
# base64, có thể có `/`) luôn bị che. Che thừa có chủ ý: SHA git, UUID, base64, JWT cũng bị che.
GENERIC_MIN = 20
PIECE_MIN = 8
_RUN = re.compile(r"(?<![A-Za-z0-9+/_=.%-])[A-Za-z0-9+/_=.%-]{" + str(GENERIC_MIN) + r",}")
_PIECES = re.compile(r"[._-]")
_AWS_SECRET = re.compile(r"[A-Za-z0-9/+]{40}")
_UPPER = re.compile(r"[A-Z]")
_LOWER = re.compile(r"[a-z]")
_LETTER = re.compile(r"[A-Za-z]")
_DIGIT = re.compile(r"[0-9]")


def project_name(cwd: Path | str) -> str:
    """Tên thư mục dự án của Claude Code cho một thư mục làm việc (`finalize._project_dir`)."""
    from agent_bridge import finalize      # finalize nhập module này lúc nạp: nhập muộn tránh vòng
    return finalize._project_dir(cwd).name


def _mixed(text: str) -> bool:
    return bool(_LETTER.search(text) and _DIGIT.search(text))


def _word_like(part: str) -> bool:
    """Một phần đường dẫn: ngắn, hay ghép từ các mảnh ngắn hơn 8 hoặc không trộn chữ với số. Một phần dài ≥ 8 có cả
    chữ hoa, chữ thường và số (dạng base64: `openssl rand -base64`) không bao giờ là phần đường dẫn."""
    if len(part) >= PIECE_MIN and _UPPER.search(part) and _LOWER.search(part) and _DIGIT.search(part):
        return False
    return len(part) < GENERIC_MIN or all(len(p) < PIECE_MIN or not _mixed(p) for p in _PIECES.split(part))


def _generic(m: re.Match) -> str:
    run = m[0]
    if not _mixed(run):
        return run
    if _AWS_SECRET.fullmatch(run) and ("+" in run or (_UPPER.search(run) and _LOWER.search(run))):
        return MASK                                 # khoá bí mật AWS, kể cả khi `/` cắt nó thành phần ngắn
    if "/" in run and all(_word_like(p) for p in run.split("/")):
        return run                                  # đường dẫn
    return MASK


def _segment(seg: str) -> str:
    if _SEGMENT_TOOL.match(seg):
        seg = _SEGMENT_FLAG.sub(_hide, seg)
    c = _CONFIG.search(seg)
    if c:
        seg = seg[:c.end()] + _CONFIG_PAIR.sub(_hide, seg[c.end():])
    return seg


def _hide(m: re.Match, word: bool = False) -> str:
    """m[1] giữ lại, phần sau nó là giá trị: che, và đánh dấu (_GLUE) khi chữ dính liền sau nó cũng là giá trị: sau một
    chuỗi trong nháy còn một mảnh nháy nữa; hay (word: luật `=` và `-p`) giá trị là một từ không mở đầu bằng nháy
    (`b"a"v`); hay giá trị kết thúc bằng một phần đã đánh dấu."""
    value = m[0][len(m[1]):]
    if word and value.lstrip("\\")[:1] not in ('"', "'"):
        glued = not _CLOSED.match(m.string, m.end())
    else:
        glued = _OPENED.match(value) and _GLUED.match(m.string, m.end())
    if glued or (_GLUE in value and not _SPACE.search(value.rpartition(_GLUE)[2])):
        return m[1] + MASK + _GLUE
    return m[1] + MASK


def _hide_word(m: re.Match) -> str:
    return _hide(m, True)


def _named(text: str) -> str:
    text = _BEARER.sub(_hide, text)          # trước luật `:`: `Authorization: Bearer 'v'`
    text = _NAMED_EQ.sub(_hide_word, text)   # trước luật `:`: `Authorization: Token token="v"`
    text = _NAMED_COLON.sub(_hide, text)
    text = _NAMED_COMMA.sub(_hide, text)
    text = _LONG_FLAG.sub(_hide, text)
    text = _USER.sub(lambda m: _hide(m) if ":" in m[2] else m[0], text)
    text = _SHORT_P.sub(_hide_word, text)
    parts = _SEGMENT_SPLIT.split(text)
    text = "".join(_segment(p) if i % 2 == 0 else p for i, p in enumerate(parts))
    return _GLUE_END.sub(MASK, text)


def mask_assignments(text: str, generic: bool = True) -> str:
    """Che giá trị của:
    - tên kiểu tiêu đề hay khoá chứa token/secret/pass/key/auth/cookie/session/credential, theo sau là `:` hay `=`
      (có thể có nháy, `]`, `\\`, khoảng trắng): `X-Api-Key: v`, `Cookie: v`, `token = "v"`, `DB_PASS=v`,
      `os.environ['X_TOKEN']='v'`, `"Authorization": "Bearer v"`, `{\\"password\\":\\"v\\"}`, `?token=v`;
    - `Bearer v` ở bất cứ đâu;
    - cờ dài có các từ đó, viết cách: `--token v`, `--api-key v`, `--password v` (không bao giờ một toán tử shell);
    - `-u`/`--user` khi giá trị có `:`; `-p<v>` dính liền;
    - trong đoạn lệnh của sshpass, docker, podman, nerdctl, helm, redis-cli, mysql, twine, az, gh secret, aws
      configure: `-p v`, `-a v`, `-b v`, `--body v`, `aws_secret_access_key v`, `aws_session_token v`;
    - sau `config`: `<tên có từ khoá> v`;
    - (generic) mọi dãy ≥ 20 ký tự có cả chữ lẫn số, trừ đường dẫn.
    Các luật có tên chạy một lượt, theo thứ tự trong `_named` (Bearer trước `=`/`:`), đủ cho các dạng lồng nhau
    như `Authorization: Token token="v"`; lượt thứ hai không che thêm gì mà ăn dấu đóng sau `***`. Che thừa hơn
    che thiếu."""
    text = _named(text)
    return _RUN.sub(_generic, text) if generic else text


def _short(v: object, limit: int = NAME_MAX) -> str:
    """Cắt trước khi thoát ký tự: thoát cả 32.000 ký tự rồi mới cắt từng tốn ~5 ms mỗi mục (ngoài hạn giờ)."""
    return runs.plain_line(str(v)[:limit])[:limit]


def _drop_partial(text: str) -> str:
    """Bỏ từ dở ở cuối (sau khoảng trắng cuối cùng): một khoá bị cắt ngang không còn khớp mẫu có tiền tố (ghp_…)."""
    i = len(text)
    while i and not text[i - 1].isspace():
        i -= 1
    return text[:i]


def _clean(text: str, limit: int, generic: bool = True) -> str:
    """Mọi chuỗi ghi vào sổ từ bản ghi phiên: (dài hơn INPUT_MAX thì cắt và bỏ từ dở) → redact → che → một dòng trơn
    (nửa cặp surrogate, ký tự điều khiển và định dạng thành \\uXXXX) → trần. Che trước, cắt sau."""
    if len(text) > INPUT_MAX:
        text = _drop_partial(text[:INPUT_MAX])
    return runs.plain_line(mask_assignments(redact(text), generic))[:limit]


def _clean_summary(text: str) -> str:
    return _clean(text, SUMMARY_MAX)


@functools.lru_cache(maxsize=1024)
def _tool_cached(name: str) -> str:
    return _clean(name, TOOL_MAX, generic=False)


def _tool(name: str) -> str:
    """Tên công cụ đã làm sạch, cắt NAME_CUT ký tự trước. Tên ngắn (gần như mọi tên thật) được nhớ để không chạy
    redact cho mỗi lần gọi. Không dùng luật chung: tên công cụ MCP hay có số (`mcp__plugin_context7_…`) và do Claude
    Code hay cấu hình đặt, không phải chữ người làm gõ; các luật có tên vẫn chạy."""
    name = name[:NAME_CUT]
    return _tool_cached(name) if len(name) <= NAME_MAX else _clean(name, TOOL_MAX, generic=False)


def _raw_summary(name: str, inp: object) -> str | None:
    """Chữ thô làm `summary` (cắt INPUT_MAX, chưa che), hay None khi chỉ còn tên công cụ. Chỉ giữ chuỗi này, không
    giữ cả `input` (Write mang cả nội dung tệp). Che lúc dựng xong, chỉ cho các mục còn giữ."""
    inp = inp if isinstance(inp, dict) else {}
    field = {"Bash": "command", "WebFetch": "url", "WebSearch": "query"}.get(name)
    if name in _FILE_TOOLS:
        field = "file_path"
    if field:
        v = inp.get(field)
        return v[:INPUT_MAX + 1] if isinstance(v, str) and v else None     # +1: _clean biết chữ đã bị cắt
    if name in ("Glob", "Grep"):
        parts = [p[:INPUT_MAX + 1] for p in (inp.get("pattern"), inp.get("path")) if isinstance(p, str) and p]
        return " ".join(parts) if parts else None
    return None


def _read_at(dir_fd: int, name: str, max_bytes: int) -> tuple[str, bytes]:
    try:
        fd = os.open(name, _FILE, dir_fd=dir_fd)
    except FileNotFoundError:
        return "missing", b""
    except OSError:
        return "unreadable", b""
    try:
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return "unreadable", b""
            raw = f.read(max_bytes + 1)
    except OSError:
        return "unreadable", b""
    if len(raw) > max_bytes:
        raw = raw[:max_bytes]
        return "truncated", raw[:raw.rfind(b"\n") + 1]        # chỉ các dòng trọn trong giới hạn
    return "ok", raw


def _lines(raw: bytes) -> Iterator[bytes]:
    pos = 0
    while pos < len(raw):
        nl = raw.find(b"\n", pos)
        end = len(raw) if nl < 0 else nl
        yield raw[pos:end]
        pos = end + 1


class _Book:
    """Trạng thái dựng sổ: các mục cuối, số đếm (trước khi cắt), và cho một phiên cùng các tệp subagent của nó: id đã
    gặp (bỏ trùng) và tool_use chờ kết quả."""

    def __init__(self, deadline: float | None, total_bytes: int) -> None:
        self.entries: deque[dict] = deque(maxlen=ENTRIES_MAX)
        self.counts: Counter[str] = Counter()
        self.deadline, self.bytes_left = deadline, total_bytes
        self.budget: str | None = None          # "bytes", "time" hay "chars" khi đã ngừng vì hết ngân sách
        self.group()

    def late(self) -> bool:
        """Đã tới hạn giờ chưa, dù ngân sách nào hết trước; `budget` giữ lý do đầu tiên."""
        if self.deadline is None or time.monotonic() < self.deadline:
            return False
        self.budget = self.budget or "time"
        return True

    def read(self, dir_fd: int, name: str, max_bytes: int) -> tuple[str, bytes]:
        """Như `_read_at`, trong ngân sách: hết giờ hay hết byte thì `skipped` (không mở tệp); tệp bị ngân sách byte
        cắt thì `truncated` (chỉ các dòng trọn)."""
        if self.late() or self.budget is not None:
            return "skipped", b""
        if self.bytes_left <= 0:
            self.budget = "bytes"
            return "skipped", b""
        limit = min(max_bytes, self.bytes_left)
        state, raw = _read_at(dir_fd, name, limit)
        self.bytes_left -= len(raw)
        if state == "truncated" and limit < max_bytes:
            self.budget, self.bytes_left = "bytes", 0
        return state, raw

    def group(self) -> None:
        self.seen: set[int] = set()
        self.pending: dict[str, dict] = {}

    def use(self, label: str, ts: object, tid: object, name: str, inp: object) -> None:
        tid = tid if isinstance(tid, str) and len(tid) <= ID_MAX else None
        if tid is not None:
            h = hash(tid)
            if h in self.seen:
                return
            if len(self.seen) < SEEN_MAX:
                self.seen.add(h)
        tool = _tool(name)
        e = {"ts": ts[:NAME_MAX] if isinstance(ts, str) else None, "session_id": label, "tool": tool,
             "summary": _raw_summary(name, inp), "error": False}
        self.entries.append(e)
        self.counts[tool if tool in self.counts or len(self.counts) < COUNTS_MAX + (OTHER in self.counts)
                    else OTHER] += 1
        if tid is not None:
            self.pending[tid] = e
            if len(self.pending) > ENTRIES_MAX:     # mục cũ nhất đã ra khỏi deque: không cần nhận cờ nữa
                del self.pending[next(iter(self.pending))]

    def result(self, tid: object, is_error: object) -> None:
        e = self.pending.pop(tid, None) if isinstance(tid, str) else None
        if e is not None:
            e["error"] = is_error is True

    def parse(self, label: str, raw: bytes) -> bool:
        """Đọc các dòng; trả False khi hạn giờ tới giữa chừng (phần còn lại không đọc)."""
        blocks = 0
        for n, line in enumerate(_lines(raw), 1):
            if n % DEADLINE_EVERY == 0 and self.late():
                return False
            if b"tool_" not in line:     # dòng không có khối tool_use/tool_result: khỏi giải JSON
                continue
            try:
                d = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(d, dict) or d.get("type") not in ("assistant", "user"):
                continue
            msg = d.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if not isinstance(content, list):
                continue
            for b in content:
                blocks += 1
                if blocks % DEADLINE_BLOCKS == 0 and self.late():
                    return False
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use" and d["type"] == "assistant":
                    if isinstance(b.get("name"), str) and b["name"]:
                        self.use(label, d.get("timestamp"), b.get("id"), b["name"], b.get("input"))
                elif b.get("type") == "tool_result" and d["type"] == "user":
                    self.result(b.get("tool_use_id"), b.get("is_error"))
        return True


def _subagents(book: _Book, folder: int, sid: str, item: dict, max_bytes: int) -> list[dict]:
    """Các tệp `<sid>/subagents/agent-*.jsonl`, mỗi tệp một mục `sessions` có `parent`."""
    unreadable = [{"session_id": f"{sid}/subagents", "parent": sid, "state": "unreadable"}]
    try:
        top = os.open(sid, _DIR, dir_fd=folder)
    except FileNotFoundError:
        return []
    except OSError:
        return unreadable
    try:
        try:
            sub = os.open("subagents", _DIR, dir_fd=top)
        except FileNotFoundError:
            return []
        except OSError:
            return unreadable
    finally:
        os.close(top)
    out = []
    try:
        try:
            names = sorted(n for n in os.listdir(sub) if _AGENT.fullmatch(n))
        except OSError:
            return unreadable
        if len(names) > SUBAGENTS_MAX:
            item["note"] = "subagents_truncated"
            names = names[:SUBAGENTS_MAX]
        for n in names:
            label = f"{sid}/{n[:-len('.jsonl')]}"
            state, raw = book.read(sub, n, max_bytes)
            if not book.parse(label, raw):
                state = "truncated"
            out.append({"session_id": label, "parent": sid, "state": state})
            del raw
    finally:
        os.close(sub)
    return out


def build(run_id: str, cwd: Path, session_ids: list[str], *, projects: Path | None = None,
          max_bytes: int = MAX_BYTES, deadline: float | None = None, total_bytes: int = TOTAL_BYTES) -> dict:
    """Sổ lệnh của run từ bản ghi phiên của các `session_ids` (theo thứ tự cho, bỏ trùng) và các tệp subagent của
    chúng. `projects` mặc định ~/.claude/projects (đọc HOME lúc gọi). Mỗi tệp một mục `sessions` với `state`: ok,
    missing, unreadable (mã không phải UUID, liên kết mềm, không phải tệp thường, lỗi đọc) hay truncated (quá
    `max_bytes`, hết ngân sách byte hay hạn giờ giữa tệp: chỉ các dòng đã đọc) hay skipped (ngân sách hết trước
    khi tới tệp này). Ngân sách của cả lần dựng: `total_bytes` byte và hạn `deadline` (giá trị `time.monotonic()`,
    xem mỗi DEADLINE_EVERY dòng, mỗi DEADLINE_BLOCKS khối và trước khi che mỗi mục) và MASK_CHARS ký tự đem che; hết thì
    `budget` là lý do đầu tiên, "bytes", "time" hay "chars" (các mục chưa kịp che, cũ nhất, có tóm tắt là tên công cụ),
    ngược lại None."""
    projects = Path.home() / ".claude" / "projects" if projects is None else Path(projects)
    book, sessions, done = _Book(deadline, total_bytes), [], set()
    try:
        folder: int | None = os.open(projects / project_name(cwd), _DIR)
        folder_state = "ok"
    except FileNotFoundError:
        folder, folder_state = None, "missing"
    except OSError:
        folder, folder_state = None, "unreadable"
    try:
        for sid in session_ids:
            if not isinstance(sid, str) or sid in done:
                continue
            done.add(sid)
            if not _SID.fullmatch(sid):
                sessions.append({"session_id": _short(sid), "state": "unreadable"})
                continue
            if folder is None:
                sessions.append({"session_id": sid, "state": folder_state})
                continue
            book.group()
            state, raw = book.read(folder, f"{sid}.jsonl", max_bytes)
            item = {"session_id": sid, "state": state}
            sessions.append(item)
            if not book.parse(sid, raw):
                item["state"] = "truncated"
            del raw
            sessions += _subagents(book, folder, sid, item, max_bytes)
    finally:
        if folder is not None:
            os.close(folder)
    entries, masked, stop = list(book.entries), 0, None
    # Che các mục còn giữ (≤ ENTRIES_MAX) trong hạn giờ và trần ký tự, mới nhất trước: MCP chỉ hiện các mục mới nhất,
    # nên khi hết ngân sách thì các mục cũ nhất mới mang tên công cụ.
    for e in reversed(entries):
        e["ts"] = None if e["ts"] is None else _short(e["ts"])
        raw, e["summary"] = e["summary"], e["tool"]       # không bao giờ để lại một tóm tắt chưa che
        if raw is None:
            continue
        if deadline is not None and time.monotonic() >= deadline:
            stop = "time"
        elif masked + len(raw) > MASK_CHARS:
            stop = "chars"
        if stop:
            book.budget = book.budget or stop          # giữ lý do đầu tiên: "bytes" (phiên bị bỏ qua) vẫn thấy được
            continue
        masked += len(raw)
        e["summary"] = _clean_summary(raw)
    return {"source": SOURCE, "sessions": sessions, "entries": entries, "counts": dict(book.counts),
            "budget": book.budget}


def path(run_id: str) -> Path:
    if not isinstance(run_id, str) or not runs._REF.fullmatch(run_id):
        raise ValueError("invalid run_id")
    return COMMANDS / f"{run_id}.json"


def write(run_id: str, data: dict) -> Path:
    """Ghi sổ: thư mục 700, tệp 600, ghi tệp tạm cùng thư mục rồi `os.replace` (ghi lại thì đè). Một nửa cặp
    surrogate còn sót thành `?` khi mã hoá, nên ghi không bao giờ hỏng vì chữ."""
    target = path(run_id)
    body = json.dumps(data, ensure_ascii=False).encode("utf-8", "replace")
    COMMANDS.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(COMMANDS, 0o700)
    fd, tmp = tempfile.mkstemp(dir=COMMANDS, prefix=f".{run_id}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return target


def read(run_id: str) -> dict | None:
    """Sổ đã ghi, hay None khi không có, không đọc được hay sai dạng (không bao giờ ném lỗi vì tệp). Sổ ghi trước khi
    gỡ hook còn cờ `hook_denied` trên mỗi mục: bỏ khi đọc, tệp trên đĩa giữ nguyên."""
    try:
        fd = os.open(path(run_id), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except (OSError, ValueError):
        return None
    try:
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return None
            raw = f.read(READ_MAX + 1)
        data = json.loads(raw) if len(raw) <= READ_MAX else None
    except (OSError, ValueError, RecursionError):
        return None
    ok = (isinstance(data, dict) and isinstance(data.get("entries"), list) and isinstance(data.get("counts"), dict)
          and isinstance(data.get("sessions"), list))
    if not ok:
        return None
    for e in data["entries"]:
        if isinstance(e, dict):
            e.pop("hook_denied", None)
    return data
