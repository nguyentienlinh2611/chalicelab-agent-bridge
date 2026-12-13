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
