"""Mã sáu số: đúng chuẩn, dùng một lần, khoá sau năm lần sai, và không tệp hỏng nào mở cửa."""
import json, threading
import pytest
from agent_bridge import cao, totp

SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"   # RFC 6238: khoá "12345678901234567890"
NOW = 1111111109                               # bước 37037036; mã đúng là "081804"


@pytest.fixture
def keyed(tmp_path, monkeypatch):
    monkeypatch.setattr(totp, "KEY", tmp_path / "totp.key")
    monkeypatch.setattr(totp, "STATE_FILE", tmp_path / "totp-state.json")
    totp.KEY.write_text(SECRET)
    totp.KEY.chmod(0o600)
    return tmp_path


def reason(candidate, now=NOW):
    with pytest.raises(totp.Rejected) as e:
        totp.check(candidate, now=now)
    return e.value


def test_code_matches_rfc_6238_vectors():
    assert [totp.code(SECRET, t // 30) for t in (59, 1111111109, 1111111111, 1234567890, 2000000000)] == \
        ["287082", "081804", "050471", "005924", "279037"]


@pytest.mark.parametrize("offset, ok", [(-2, False), (-1, True), (0, True), (1, True), (2, False)])
def test_accepts_one_step_either_side_and_nothing_further(keyed, offset, ok):
    candidate = totp.code(SECRET, NOW // 30 + offset)
    if ok:
        assert totp.check(candidate, now=NOW) is None
    else:
        assert reason(candidate).reason == "wrong"


def test_a_code_works_once_and_older_codes_die_with_it(keyed):
    totp.check(totp.code(SECRET, NOW // 30), now=NOW)
    assert reason(totp.code(SECRET, NOW // 30)).reason == "used"
    assert reason(totp.code(SECRET, NOW // 30 - 1)).reason == "used"          # mã của bước trước cũng hết
    assert totp.check(totp.code(SECRET, NOW // 30 + 1), now=NOW + 30) is None


def test_five_wrong_codes_lock_for_fifteen_minutes(keyed):
    assert [reason("000000").left for _ in range(4)] == [4, 3, 2, 1]
    fifth = reason("000000")
    assert (fifth.reason, fifth.wait) == ("locked", 900)
    assert reason(totp.code(SECRET, NOW // 30)).reason == "locked"            # mã đúng cũng không qua khi đang khoá
    later = NOW + 900
    assert totp.check(totp.code(SECRET, later // 30), now=later) is None
    assert reason("000000", later).left == 4                                   # mã đúng đặt lại bộ đếm


def test_a_used_code_counts_as_a_wrong_attempt(keyed):
    totp.check(totp.code(SECRET, NOW // 30), now=NOW)
    assert [reason(totp.code(SECRET, NOW // 30)).reason for _ in range(5)] == ["used"] * 4 + ["locked"]


@pytest.mark.parametrize("candidate", ["", "12345", "1234567", "12345a", "１２３４５６", " 081804", None, 81804])
def test_anything_but_six_ascii_digits_is_wrong(keyed, candidate):
    assert reason(candidate).reason == "wrong"


def test_not_enrolled_and_unsafe_key_file(keyed):
    assert totp.enrolled()
    totp.KEY.chmod(0o644)
    assert not totp.enrolled() and reason("081804").reason == "not_enrolled"   # người khác đọc được khoá: coi như chưa bật
    totp.KEY.unlink()
    assert not totp.enrolled() and reason("081804").reason == "not_enrolled"


@pytest.mark.parametrize("garbage", ["{", "[]", '{"fails": "x"}', ""])
def test_garbled_state_fails_closed(keyed, garbage):
    totp.STATE_FILE.write_text(garbage)
    assert reason(totp.code(SECRET, NOW // 30)).reason == "locked"
    assert json.loads(totp.STATE_FILE.read_text())["locked_until"] == NOW + 900


def test_two_threads_one_code_only_one_passes(keyed):
    candidate, passed, gate = totp.code(SECRET, NOW // 30), [], threading.Barrier(8)

    def go():
        gate.wait()
        try:
            totp.check(candidate, now=NOW)
            passed.append(1)
        except totp.Rejected:
            pass
    threads = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert len(passed) == 1


def test_rejection_never_carries_the_candidate(keyed):
    e = reason("424242")
    assert "424242" not in str(e) and "424242" not in repr(e.args)


def test_state_file_is_private_and_key_is_never_rewritten(keyed):
    before = totp.KEY.stat().st_mtime_ns
    totp.check(totp.code(SECRET, NOW // 30), now=NOW)
    assert totp.STATE_FILE.stat().st_mode & 0o777 == 0o600 and totp.KEY.stat().st_mtime_ns == before


def test_enroll_saves_only_after_one_correct_code(tmp_path, monkeypatch):
    monkeypatch.setattr(totp, "KEY", tmp_path / "g" / "totp.key")
    monkeypatch.setattr(totp, "STATE_FILE", tmp_path / "g" / "totp-state.json")
    said = []
    assert totp.enroll(ask=lambda _: "000000", say=said.append, now=lambda: NOW) == 1 and not totp.KEY.exists()
    secret = lambda: next(w for line in said for w in line.split() if len(w) == 32 and w.isalnum())
    said.clear()
    assert totp.enroll(ask=lambda _: totp.code(secret(), NOW // 30), say=said.append, now=lambda: NOW) == 0
    assert totp.KEY.stat().st_mode & 0o777 == 0o600 and any(line.startswith("otpauth://totp/") for line in said)
    assert reason(totp.code(totp.KEY.read_text().strip(), NOW // 30)).reason == "used"   # mã ghi danh không dùng lại được
    kept = totp.KEY.read_text()
    assert totp.enroll(ask=lambda _: "x", say=said.append, now=lambda: NOW) == 1 and totp.KEY.read_text() == kept


def test_key_lives_where_the_box_cannot_see():
    for path in (totp.KEY, totp.STATE_FILE):                    # hộp chỉ gắn STATE/home và STATE/workspaces
        assert cao.STATE / "gateway" in path.parents


@pytest.mark.parametrize("content", ["", "\n", "AAAA", "not base32 !!"])
def test_bad_key_content_is_not_enrolled(keyed, content):
    totp.KEY.write_text(content)
    totp.KEY.chmod(0o600)
    assert not totp.enrolled()
    assert reason(totp.code("", NOW // 30) if content != "not base32 !!" else "081804").reason == "not_enrolled"


def test_symlinked_key_is_not_enrolled(keyed):
    real = keyed / "real.key"
    real.write_text(SECRET)
    real.chmod(0o600)
    totp.KEY.unlink()
    totp.KEY.symlink_to(real)
    assert not totp.enrolled() and reason("081804").reason == "not_enrolled"


def test_failed_enroll_write_leaves_no_key(tmp_path, monkeypatch):
    monkeypatch.setattr(totp, "KEY", tmp_path / "g" / "totp.key")
    monkeypatch.setattr(totp, "STATE_FILE", tmp_path / "g" / "totp-state.json")
    said = []
    ask = lambda _: totp.code(next(w for line in said for w in line.split() if len(w) == 32 and w.isalnum()), NOW // 30)
    with monkeypatch.context() as m:
        m.setattr(totp.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError(28, "full")))
        with pytest.raises(OSError):
            totp.enroll(ask=ask, say=said.append, now=lambda: NOW)
    assert not totp.KEY.exists() and list(totp.KEY.parent.glob("*")) == []
    said.clear()
    assert totp.enroll(ask=ask, say=said.append, now=lambda: NOW) == 0


@pytest.mark.parametrize("garbage", [
    '{"fails": -1, "locked_until": 0, "last_step": 0}',
    '{"fails": 0, "locked_until": 0, "last_step": 0, "x": 1}',
    '{"fails": 1.5, "locked_until": 0, "last_step": 0}',
    '{"fails": 5, "locked_until": 0, "last_step": 0}',
    '{"fails": 0, "locked_until": -1, "last_step": 0}',
    '{"fails": 0, "locked_until": 0, "last_step": -1}',
    '{"fails": true, "locked_until": 0, "last_step": 0}'])
def test_strict_state_shape_fails_closed(keyed, garbage):
    totp.STATE_FILE.write_text(garbage)
    assert reason(totp.code(SECRET, NOW // 30)).reason == "locked"
