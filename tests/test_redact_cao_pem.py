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
