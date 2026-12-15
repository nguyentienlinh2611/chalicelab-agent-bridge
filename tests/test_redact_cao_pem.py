"""CAO che DÒNG đầu của khoá riêng nhưng để nguyên thân; bộ che của gateway phải che nốt (phát hiện 10)."""
from agent_bridge.redact import redact

BODY = [f"MIIEpAIBAAKCAQEA{n:03d}" + "x" * 40 for n in range(25)]


def test_a_key_body_after_cao_redacted_its_first_line_is_hidden():
    out = redact("\n".join(["before", "[REDACTED:pem_private_key]", *BODY, "-----END RSA PRIVATE KEY-----", "after"]))
    assert "MIIEpAIBAAKCAQEA" not in out and "END RSA" not in out
    assert out.startswith("before\n") and out.endswith("\nafter")


def test_a_key_cut_off_before_its_end_line_is_hidden_to_the_end():
    out = redact("\n".join(["before", "[REDACTED:pem_private_key]", *BODY]))
    assert "MIIEpAIBAAKCAQEA" not in out and out.startswith("before\n")


def test_ordinary_text_is_not_touched():
    assert redact("a REDACTED thing\nplain MIIE words") == "a REDACTED thing\nplain MIIE words"


# ---- vòng sửa 1 sau soát phát hiện 10
import pathlib
import pytest
import agent_bridge.redact as redact_module


def body(n=25, width=64):
    return [(f"MIIEpAIBAAKCAQEA{i:03d}" + "xyQ" * 30)[:width] for i in range(n)]


@pytest.mark.parametrize("end", [True, False])
@pytest.mark.parametrize("frame", ["", "│ "])
@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_a_headerless_key_body_is_hidden(end, frame, eol):
    lines = ["before"] + [f"{frame}{b}{' │' if frame else ''}" for b in body()] + [f"{frame}K3x9Qw=="]
    if end:
        lines += ["-----END RSA PRIVATE KEY-----"]
    out = redact(eol.join(lines + ["after"]))
    assert "MIIEpAIBAAKCAQEA" not in out and "K3x9Qw" not in out and "END RSA" not in out
    assert out.startswith("before") and out.endswith("after")


def test_an_openssh_body_of_70_character_lines_is_hidden():
    out = redact("\n".join(["x"] + body(10, 70) + ["y"]))
    assert "MIIEpAIBAAKCAQEA" not in out


def test_sha256_lines_and_short_runs_are_not_hidden():
    sha = "\n".join(__import__("hashlib").sha256(str(i).encode()).hexdigest() for i in range(3))
    assert redact(sha) == sha
    two = "\n".join(body(2))
    assert redact(two) == two


def test_the_marker_must_end_its_line_and_redact_py_is_left_alone():
    src = pathlib.Path(redact_module.__file__).read_text()
    assert redact(src) == src
    assert redact("[REDACTED:pem_private_key] is how CAO writes it\nkeep me") == "[REDACTED:pem_private_key] is how CAO writes it\nkeep me"
    assert "MIIE" not in redact("\n".join(["[REDACTED:pem_private_key] │", *body()]))


# ---- vòng sửa 2 sau soát phát hiện 10
def test_a_short_ec_key_body_with_only_its_end_line_is_hidden():
    ec = ["MHcCAQEEIJx3kP0aZ9m2qWvL8sT4uYbN6cD1eFgH7iJkLmNoPqRsoAoGCCqGSM49", "AwEHoUQDQgAE9xZ3kP0aZ9m2qWvL8sT4uYbN6cD1eFgH7iJkLmNoPqRsTuVwXyZ0123", "4567abcdEFGH=="]
    out = redact("\n".join(["before", *ec, "-----END EC PRIVATE KEY-----", "after"]))
    assert out == "before\n[REDACTED]\nafter"


def test_plain_lines_above_other_text_are_not_taken_for_a_key():
    t = "abcdefghijklmnopqrstuvwxyz\n-----END CERTIFICATE-----\nafter"
    assert redact(t) == t


def test_slack_and_gitlab_tokens_are_hidden_and_lookalikes_are_not():
    out = redact("a xoxb-1234567890-abcdefABCDEF b glpat-abcdefghij0123456789_x c")
    assert out == "a [REDACTED] b [REDACTED] c"
    t = "xox-1 glpat-short xoxb-12"
    assert redact(t) == t


# ---- vòng sửa 3 sau soát phát hiện 10: dãy dòng base64 không có dòng END không được làm redact() chạy bậc hai
import base64
import random
import time


def _b64_lines(n_bytes, width, prefix=""):
    raw = base64.b64encode(random.Random(0).randbytes(n_bytes * 3 // 4)).decode()
    return "\n".join(prefix + raw[i:i + width] for i in range(0, len(raw), width))


@pytest.mark.parametrize("text", [
    _b64_lines(400_000, 64),                       # tệp base64 dòng 64 ký tự, read_workspace_file đọc tới 400.000 byte
    _b64_lines(400_000, 76),                       # thân MIME
    _b64_lines(3000 * 48, 64, prefix="+"),         # diff 3000 dòng thêm
    _b64_lines(400_000, 64) + "\n-----END CERTIFICATE-----\n",
    _b64_lines(400_000, 64, prefix="│ ") + "\n",
], ids=["b64-64", "mime-76", "diff-3000", "cert-end", "framed"])
def test_long_base64_without_an_end_line_is_linear(text):
    t0 = time.perf_counter()
    redact(text)
    assert time.perf_counter() - t0 < 1.0


def test_userinfo_in_urls_is_masked():
    """N7: tên khoá cấu hình như url.https://u:pass@h/.insteadof mang mật khẩu trong địa chỉ."""
    out = redact("url.https://x-access-token:abcd1234@github.com/.insteadof and ssh://git:pw@h:22/r")
    assert "abcd1234" not in out and ":pw@" not in out and "https://***@github.com/" in out


def test_userinfo_after_a_digit_is_masked():
    """Mục 5: `\\b` không có giữa chữ số và chữ cái, nên một scheme dính sau chữ số từng lọt."""
    out = redact("x=1https://bob:hunter2@h.example/ and 9git+ssh://u:pw@h/")
    assert "hunter2" not in out and ":pw@" not in out and "https://***@h.example/" in out


def test_telegram_bot_tokens_are_hidden():
    token = "123456789" + ":" + "AA" + "b" * 33                  # ghép lúc chạy: tệp nguồn không mang dạng token
    assert redact(f"bot {token} end") == "bot [REDACTED] end"
    assert redact(f"https://api.telegram.org/bot{token}/getMe") == "https://api.telegram.org/bot[REDACTED]/getMe"
    for t in ("12345:AA" + "b" * 33, "123456789:AB" + "b" * 33, "123456789:AA" + "b" * 20):
        assert redact(t) == t
