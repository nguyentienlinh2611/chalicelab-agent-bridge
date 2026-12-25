"""Telegram: tin dựng từ tệp chờ duyệt, chia phần không mất chữ, nút chỉ ở tin cuối, token không bao giờ lộ,
và ghi danh chỉ nhận "/start <mã dùng một lần>" trong cuộc trò chuyện riêng, rồi lần bấm của đúng người đó."""
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from agent_bridge import gateway, telegram

SRC = str(Path(__file__).parents[1] / "src")
TOKEN = "123456789:TEST-fake-token-unit-tests"  # giả rõ ràng; đuôi 26 ký tự: không khớp dạng token thật (≥ 30)
PREFIX = re.compile(r"\(phần (\d+)/(\d+)\)\n")
SHOW = {"plan_ref": "abababababababab", "workspace": "demo", "head": "c" * 40, "uncommitted_files": 2,
        "objective": "Sửa lỗi đăng nhập.", "criteria": "Mọi test xanh.", "max_rounds": 3,
        "executor_model": "", "executor_effort": "high", "reviewer_model": "gpt-5", "reviewer_effort": "",
        "step_timeout_seconds": 600, "worst_case_minutes": 92, "continue_run": "", "question": "", "answer": "",
        "abandons": ""}
REF = SHOW["plan_ref"]


def leaks(things) -> bool:
    """Có mảnh nào của token (8 ký tự liền nhau trở lên) trong chữ được ghi ra không."""
    text = " ".join(map(str, things))
    return any(TOKEN[i:i + 8] in text for i in range(len(TOKEN) - 7))


def body_of(part: str) -> str:
    return PREFIX.sub("", part, count=1) if PREFIX.match(part) else part


def vietnamese(n: int) -> str:
    words = "Người làm sửa mã nguồn theo tiêu chí nghiệm thu đã được duyệt trước đó ở bước kế hoạch".split()
    out, i = [], 0
    while len(" ".join(out)) < n:
        out.append(words[i % len(words)] + ("\n" if i % 17 == 16 else "\n\n" if i % 53 == 52 else ""))
        i += 1
    return " ".join(out)[:n]


@pytest.fixture
def conf(tmp_path, monkeypatch):
    path = tmp_path / "gateway" / "telegram.json"
    monkeypatch.setattr(telegram, "CONF", path)
    return path


def enrolled(path, **over):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"token": TOKEN, "user_id": 42, "chat_id": 42, **over}))
    path.chmod(0o600)


class Recorder:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def __call__(self, token, method, body, *, timeout):
        self.calls.append((token, method, body, timeout))
        if self.fail:
            raise self.fail
        return {"message_id": len(self.calls)}


# --- split ---

def test_split_roundtrip_and_limit():
    text = vietnamese(6000) + "\n" + "ệ" * 5000 + "\n" + vietnamese(4000)
    assert len(text) >= 15000
    parts = telegram.split(text)
    assert len(parts) >= 4
    assert all(len(p) <= 4000 for p in parts)
    assert "".join(body_of(p) for p in parts) == text
    assert parts[0].startswith("(phần 1/")
    assert [PREFIX.match(p).groups() for p in parts] == [(str(i), str(len(parts))) for i in range(1, len(parts) + 1)]


def test_split_single_part_has_no_prefix():
    assert telegram.split("Một kế hoạch ngắn.\n\nHai dòng.") == ["Một kế hoạch ngắn.\n\nHai dòng."]
    assert telegram.split("x" * 4000) == ["x" * 4000]


def test_split_prefers_blank_line_then_newline():
    text = "a" * 2000 + "\n\n" + "b" * 1000 + "\n" + "c" * 2500
    first = body_of(telegram.split(text)[0])
    assert first == "a" * 2000 + "\n\n"
    text = "a" * 3000 + "\n" + "b" * 2500
    assert body_of(telegram.split(text)[0]) == "a" * 3000 + "\n"


def test_split_counts_utf16_units_and_many_parts():
    """Telegram đếm UTF-16: emoji tính hai. Hơn chín phần thì tiền tố dài thêm mà vẫn không vượt trần."""
    text = "😀" * 9000
    parts = telegram.split(text)
    assert all(len(p.encode("utf-16-le")) // 2 <= 4000 for p in parts)
    assert "".join(body_of(p) for p in parts) == text
    for text in ("chữ có dấu\n" * 200, "ệ" * 1000):   # cắt ở xuống dòng; cắt cứng sát trần
        parts = telegram.split(text, 50)
        assert len(parts) > 10 and all(len(p) <= 50 for p in parts)
        assert "".join(body_of(p) for p in parts) == text


# --- plan_text ---

def test_plan_text_from_show_only():
    show = {**SHOW, "criteria": "Không đổi hướng chữ ‮ hay màu \x1b[31m đỏ."}
    text = telegram.plan_text(REF, show)
    assert "\\u202e" in text and "\\u001b" in text
    assert "‮" not in text and "\x1b" not in text
    order = [REF, "demo", "c" * 40, "2 tệp chưa commit",
             "Người làm (Claude): model mặc định của CLI, mức suy luận high",
             "Người soát (Codex): model gpt-5, mức suy luận mặc định của CLI",
             "3 vòng", "600 giây", "92 phút", "Mục tiêu:", "Sửa lỗi đăng nhập.", "Tiêu chí nghiệm thu:",
             "Không đổi hướng chữ"]
    at = [text.index(s) for s in order]
    assert at == sorted(at)
    assert "Câu hỏi" not in text and "bỏ dở" not in text


def test_plan_text_continuation_shows_question_and_answer():
    show = {**SHOW, "continue_run": "wf-20261212-101010-abcd", "question": "Giữ API cũ không?",
            "answer": "Giữ, thêm cảnh báo."}
    text = telegram.plan_text(REF, show)
    order = ["92 phút", "wf-20261212-101010-abcd", "Câu hỏi của người làm:", "Giữ API cũ không?",
             "Câu trả lời (ChatGPT chuyển):", "Giữ, thêm cảnh báo.", "Mục tiêu:", "Tiêu chí nghiệm thu:"]
    at = [text.index(s) for s in order]
    assert at == sorted(at)
    text = telegram.plan_text(REF, {**SHOW, "abandons": "wf-20261211-090000-ffff"})
    assert "Run mới này bỏ dở câu hỏi đang mở của run wf-20261211-090000-ffff" in text
    assert text.index("bỏ dở") < text.index("Mục tiêu:")


def test_plan_text_says_when_the_bridge_asked():
    show = {**SHOW, "continue_run": "wf-20261212-101010-abcd", "question": "Pull request #7 …", "answer": "Sửa."}
    asked, by_bridge = telegram.plan_text(REF, show), telegram.plan_text(REF, {**show, "question_by_bridge": True})
    assert "Câu hỏi của người làm:\nPull request #7" in asked            # tệp chờ duyệt cũ không có cờ
    assert by_bridge == asked.replace("Câu hỏi của người làm:", "Câu hỏi của cầu nối:")


HOST = {**SHOW, "head": "", "uncommitted_files": 0, "mode": "host", "deliver": "branch",
        "repos": [{"name": "chalicelab-workspace", "base": "d" * 40, "uncommitted": 0, "head": ""}]}


def test_plan_text_host_shows_level_and_each_repo_base():
    text = telegram.plan_text(REF, HOST)
    assert "Mức giao: branch (không push)" in text and "Repo chalicelab-workspace: gốc " + "d" * 12 + "\n" in text
    assert "Commit gốc" not in text and "d" * 13 not in text
    order = [REF, "Workspace: demo", "Mức giao", "Repo chalicelab-workspace", "Người làm (Claude)", "Mục tiêu:"]
    at = [text.index(s) for s in order]
    assert at == sorted(at)
    box = telegram.plan_text(REF, {**SHOW, "mode": "box", "deliver": "", "repos": []})
    assert box == telegram.plan_text(REF, SHOW) and "Mức giao" not in box


def test_host_lines_name_the_primary():
    out = telegram.host_lines({**HOST, "primary": "chalicelab-workspace"})
    assert "Người làm đứng ở: chalicelab-workspace" in out and out[0].startswith("Mức giao: ")
    for old in (HOST, {**HOST, "primary": ""}):          # kế hoạch chờ viết trước chặng 3 không có khoá này
        assert not any(line.startswith("Người làm đứng ở") for line in telegram.host_lines(old))


PR_LINE = "Mức giao: pr (được push nhánh của run, mở PR, bình luận; không gộp)"
HINT_HEAD = ("Gợi ý (không chặn): các dòng dưới đây của mục tiêu hay tiêu chí có vẻ đòi một việc run này không được làm "
             "(push hay ghi lên GitHub khi mức giao là branch; gộp ở mọi mức). Run có thể dừng giữa chừng vì thế; cân "
             "nhắc sửa lời giao hoặc đổi mức giao:")


def test_plan_text_host_level_line_follows_the_level():
    """Spec 18.3: dòng "Mức giao" nói đúng điều mức đó cho. Mức lạ không bao giờ in "không push" hay "được push"."""
    assert "Mức giao: branch (không push)\n" in telegram.plan_text(REF, HOST)
    pr = telegram.plan_text(REF, {**HOST, "deliver": "pr"})
    assert PR_LINE + "\n" in pr and "không push" not in pr
    assert telegram.host_lines({**HOST, "deliver": "pr"})[0] == PR_LINE
    for odd in ("Merge", "", "PR", "branch ", None, ["pr"], {"pr": 1}):
        text = telegram.plan_text(REF, {**HOST, "deliver": odd})
        assert "không push" not in text and "được push" not in text and "(mức không rõ: đừng duyệt)\n" in text


def test_plan_text_merge_level_names_the_repos_with_a_button():
    show = {**HOST, "deliver": "merge", "merge": {"button": ["chalicelab-workspace"], "none": ["chalicelab-quant"]}}
    assert telegram.host_lines(show)[:2] == [
        "Mức giao: merge (được push nhánh của run, mở PR, bình luận; bạn bấm nút Gộp riêng cho từng PR)",
        "Nút Gộp: chalicelab-workspace. Không có nút: chalicelab-quant."]
    both = {**show, "merge": {"button": ["a", "b"], "none": []}}
    assert telegram.host_lines(both)[1] == "Nút Gộp: a, b."
    none = {**show, "merge": {"button": [], "none": ["a"]}}
    assert telegram.host_lines(none)[1] == "Nút Gộp: không repo nào. Không có nút: a."
    assert not any("Nút Gộp" in x for x in telegram.host_lines(HOST))


def test_plan_text_hint_block_says_what_the_lines_mean():
    """Plan Task 17 mục 5: khối gợi ý nói bằng chữ thường điều các dòng dưới nó có nghĩa; không còn nhắc lệnh bị chặn."""
    text = telegram.plan_text(REF, {**HOST, "plan_hint": ["criterion 1 asks for a merge", "and 2 more"]})
    assert text.endswith("\n\n" + HINT_HEAD + "\ncriterion 1 asks for a merge\nand 2 more")
    assert "policy_conflict" not in text and "không được chạy lệnh" not in text
    for none in ({}, {"plan_hint": []}, {"plan_hint": None}, {"plan_hint": "x"}):
        assert "Gợi ý" not in telegram.plan_text(REF, {**HOST, **none})


def test_plan_text_host_shows_each_check_command():
    """Mục 7: lệnh kiểm chạy ngoài hộp bằng quyền của Linh, nên là một phần của thứ được duyệt: một dòng mỗi repo."""
    show = {**HOST, "repos": [{**HOST["repos"][0], "check": ["pytest -q\nrm -rf ~", 300]},
                              {"name": "other", "base": "e" * 40, "uncommitted": 0, "head": "", "check": None}]}
    text = telegram.plan_text(REF, show)
    assert "Lệnh kiểm của chalicelab-workspace (chạy ngoài hộp, bằng quyền của Linh): pytest -q\\u000arm -rf ~, " \
           "hạn 300 giây" in text
    assert "Lệnh kiểm của other" not in text
    assert telegram.plan_text(REF, HOST).count("Lệnh kiểm") == 0          # tệp chờ duyệt cũ: không có khoá check


def test_plan_text_host_continuation_shows_branch_head_and_dirty_files():
    show = {**HOST, "head": "e" * 40, "uncommitted_files": 3, "continue_run": "wf-1", "question": "q", "answer": "a",
            "repos": [{"name": "chalicelab-workspace", "base": "d" * 40, "uncommitted": 3, "head": "e" * 40}]}
    text = telegram.plan_text(REF, show)
    assert ("Repo chalicelab-workspace: gốc " + "d" * 12 + ", đầu nhánh " + "e" * 12 + ", 3 tệp chưa commit\n") in text
    assert "Commit gốc" not in text


def test_notify_text_sends_plain_parts_without_buttons(conf, monkeypatch):
    enrolled(conf)
    rec = Recorder()
    monkeypatch.setattr(telegram, "api", rec)
    text = "CẢNH BÁO\n" + vietnamese(6000)
    assert telegram.notify_text(text) is True
    assert len(rec.calls) >= 2 and all("reply_markup" not in c[2] and "parse_mode" not in c[2] for c in rec.calls)
    assert "".join(body_of(c[2]["text"]) for c in rec.calls) == text
    monkeypatch.setattr(telegram, "CONF", conf.parent / "none.json")
    assert telegram.notify_text("x") is False


# --- notify_buttons ---

def test_notify_buttons_puts_the_row_on_the_last_part_only(conf, monkeypatch):
    enrolled(conf)
    rec = Recorder()
    monkeypatch.setattr(telegram, "api", rec)
    text = "PR\u202e\n" + vietnamese(6000)
    assert telegram.notify_buttons(text, [("Gộp", f"m:{REF}"), ("Không gộp", f"x:{REF}")]) is True
    assert len(rec.calls) >= 2 and all("reply_markup" not in c[2] for c in rec.calls[:-1])
    assert rec.calls[-1][2]["reply_markup"] == {"inline_keyboard": [[
        {"text": "Gộp", "callback_data": f"m:{REF}"}, {"text": "Không gộp", "callback_data": f"x:{REF}"}]]}
    assert all("parse_mode" not in c[2] and "\u202e" not in c[2]["text"] for c in rec.calls)
    monkeypatch.setattr(telegram, "api", Recorder(fail=telegram.TelegramError("sendMessage: HTTP 400")))
    assert telegram.notify_buttons("x", [("Gộp", "m:x")]) is False
    monkeypatch.setattr(telegram, "CONF", conf.parent / "none.json")
    assert telegram.notify_buttons("x", [("Gộp", "m:x")]) is False


# --- notify_plan ---

def test_notify_plan_buttons_on_last_part_only(conf, monkeypatch):
    enrolled(conf)
    rec = Recorder()
    monkeypatch.setattr(telegram, "api", rec)
    show = {**SHOW, "objective": vietnamese(4000), "criteria": vietnamese(6000), "continue_run": "wf-1",
            "question": vietnamese(800), "answer": vietnamese(1000)}
    assert telegram.notify_plan(REF, show) is True
    assert len(rec.calls) >= 2 and {c[1] for c in rec.calls} == {"sendMessage"}
    assert all(c[0] == TOKEN and c[2]["chat_id"] == 42 and len(c[2]["text"]) <= 4000 for c in rec.calls)
    assert all("parse_mode" not in c[2] for c in rec.calls)
    assert all("reply_markup" not in c[2] for c in rec.calls[:-1])
    assert rec.calls[-1][2]["reply_markup"] == {"inline_keyboard": [[
        {"text": "Duyệt", "callback_data": f"a:{REF}"}, {"text": "Từ chối", "callback_data": f"d:{REF}"}]]}
    assert "".join(body_of(c[2]["text"]) for c in rec.calls) == telegram.plan_text(REF, show)
    assert all(0 < c[3] <= 10 for c in rec.calls)


def test_notify_plan_not_enrolled_makes_no_call(conf, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(telegram, "api", rec)
    assert telegram.notify_plan(REF, SHOW) is False
    conf.parent.mkdir(parents=True)
    conf.write_text("{")
    conf.chmod(0o600)
    assert telegram.notify_plan(REF, SHOW) is False
    assert rec.calls == []


def test_notify_plan_error_returns_false_and_hides_token(conf, monkeypatch, capsys, caplog):
    enrolled(conf)
    rec = Recorder(fail=telegram.TelegramError("sendMessage: HTTP 401"))
    monkeypatch.setattr(telegram, "api", rec)
    assert telegram.notify_plan(REF, SHOW) is False
    out = capsys.readouterr()
    assert not leaks([out.out, out.err, caplog.text])
    assert len(rec.calls) == 1


def test_notify_plan_stops_before_the_buttons_when_time_runs_out(conf, monkeypatch):
    """Hết hạn giữa chừng: không gửi phần có nút, để không ai duyệt một kế hoạch chưa đọc hết."""
    enrolled(conf)
    monkeypatch.setattr(telegram, "SEND_SECONDS", 0.05)
    rec = Recorder()

    def slow(*a, **kw):
        time.sleep(0.03)
        return rec(*a, **kw)
    monkeypatch.setattr(telegram, "api", slow)
    show = {**SHOW, "objective": vietnamese(4000), "criteria": vietnamese(6000)}
    assert telegram.notify_plan(REF, show) is False
    assert len(telegram.split(telegram.plan_text(REF, show))) >= 3
    assert 1 <= len(rec.calls) <= 2 and all("reply_markup" not in c[2] for c in rec.calls)
    timeouts = [c[3] for c in rec.calls]   # mỗi lời gọi chỉ được phần thời gian còn lại
    assert all(0 < t <= 0.05 for t in timeouts) and timeouts == sorted(timeouts, reverse=True)


# --- api ---

class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def test_api_posts_json_and_returns_result(monkeypatch):
    seen = {}

    def urlopen(req, timeout):
        seen.update(url=req.full_url, method=req.get_method(), body=json.loads(req.data),
                    ctype=req.get_header("Content-type"), timeout=timeout)
        return Reply(b'{"ok": true, "result": {"message_id": 7}}')
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert telegram.api(TOKEN, "sendMessage", {"chat_id": 42, "text": "chữ"}, timeout=3.5) == {"message_id": 7}
    assert seen == {"url": f"https://api.telegram.org/bot{TOKEN}/sendMessage", "method": "POST",
                    "body": {"chat_id": 42, "text": "chữ"}, "ctype": "application/json", "timeout": 3.5}


def test_api_error_message_has_no_token(monkeypatch):
    url = f"https://api.telegram.org/bot{TOKEN}/getMe"
    leak = '{"ok": false, "error_code": 400, "description": "Bad Request: chat ' + TOKEN + '"}'
    raises = [
        urllib.error.HTTPError(url, 401, f"Unauthorized {url}", {}, io.BytesIO(leak.encode())),
        urllib.error.URLError(f"cannot reach {url}"),
        TimeoutError(f"timed out {url}"),
    ]
    for exc in raises:
        def urlopen(req, timeout, exc=exc):
            raise exc
        monkeypatch.setattr(urllib.request, "urlopen", urlopen)
        with pytest.raises(telegram.TelegramError) as e:
            telegram.api(TOKEN, "getMe", {}, timeout=5)
        assert not leaks([e.value]) and "bot" not in str(e.value) and str(e.value).startswith("getMe: ")
        assert e.value.__cause__ is None and e.value.__context__ is None   # lỗi gốc mang URL không bám theo
    assert str(e.value) == "getMe: TimeoutError"
    for reply, why in [(leak, "error_code 400"), ("not json " + TOKEN, "JSONDecodeError")]:
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout, r=reply: Reply(r.encode()))
        with pytest.raises(telegram.TelegramError) as e:
            telegram.api(TOKEN, "getMe", {}, timeout=5)
        assert str(e.value) == f"getMe: {why}"
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: (_ for _ in ()).throw(raises[0]))
    with pytest.raises(telegram.TelegramError) as e:
        telegram.api(TOKEN, "getMe", {}, timeout=5)
    assert str(e.value) == "getMe: HTTP 401"


# --- load ---

@pytest.mark.parametrize("content, mode", [
    ({"token": TOKEN, "user_id": 42, "chat_id": 42}, 0o644),
    ({"token": TOKEN, "user_id": 42, "chat_id": 42}, 0o640),
    ({"token": "", "user_id": 42, "chat_id": 42}, 0o600),
    ({"token": TOKEN, "user_id": "42", "chat_id": 42}, 0o600),
    ({"token": TOKEN, "user_id": True, "chat_id": 42}, 0o600),
    ({"token": TOKEN, "user_id": 42}, 0o600),
    ("{", 0o600),
    ([], 0o600),
])
def test_load_refuses_wrong_mode(conf, content, mode):
    conf.parent.mkdir(parents=True)
    conf.write_text(content if isinstance(content, str) else json.dumps(content))
    conf.chmod(mode)
    assert telegram.load() is None


def test_load_reads_a_good_file(conf, tmp_path):
    assert telegram.load() is None
    enrolled(conf)
    assert telegram.load() == {"token": TOKEN, "user_id": 42, "chat_id": 42}
    conf.unlink()
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps({"token": TOKEN, "user_id": 42, "chat_id": 42}))
    target.chmod(0o600)
    conf.symlink_to(target)
    assert telegram.load() is None   # liên kết: không theo


# --- enroll ---

class FakeTelegram:
    """Telegram giả: hàng update có update_id; getUpdates theo offset như thật (âm: chỉ giữ update cuối và quên
    phần trước). `later` là các đợt update tới sau, mỗi lần hỏi lấy một đợt. Bấm nút do `on_send` sinh ra.
    "{code}" trong chữ của tin được thay bằng mã lệnh vừa in (run_enroll đọc nó từ đường dẫn in ra)."""

    def __init__(self, backlog=(), later=(), on_send=None, username="cl_bridge_bot"):
        self.queue, self.later, self.on_send = list(backlog), [list(b) for b in later], on_send
        self.calls, self.code, self.username = [], None, username

    def _fill(self, u):
        m = u.get("message")
        if self.code is None or not isinstance(m, dict) or not isinstance(m.get("text"), str):
            return u
        return {**u, "message": {**m, "text": m["text"].replace("{code}", self.code)}}

    def __call__(self, token, method, body, *, timeout):
        self.calls.append((token, method, body, timeout))
        if method == "getMe":
            return {"id": 1, "is_bot": True, "username": self.username}
        if method == "getUpdates":
            off = body.get("offset")
            if off is not None and off < 0:
                self.queue = self.queue[off:]
                return [self._fill(u) for u in self.queue]
            if self.later:
                self.queue += self.later.pop(0)
            if off is not None:
                self.queue = [u for u in self.queue if u["update_id"] >= off]
            if not self.queue:
                time.sleep(0.01)
            return [self._fill(u) for u in self.queue]
        if method == "sendMessage":
            if self.on_send:
                self.later.append(self.on_send(body))
            return {"message_id": 99, "chat": {"id": body["chat_id"]}}
        if method == "answerCallbackQuery":
            return True
        raise AssertionError(method)


_ids = iter(range(100, 10 ** 6))


def msg(uid, text="/start {code}", chat_type="private", chat_id=None):
    return {"update_id": next(_ids), "message": {
        "message_id": 1, "from": {"id": uid, "is_bot": False, "first_name": "Linh"},
        "chat": {"id": uid if chat_id is None else chat_id, "type": chat_type}, "text": text}}


def press(uid, data):
    return {"update_id": next(_ids), "callback_query": {
        "id": f"q{uid}", "from": {"id": uid, "is_bot": False}, "data": data,
        "message": {"message_id": 99, "chat": {"id": uid, "type": "private"}}}}


def button(body):
    return body["reply_markup"]["inline_keyboard"][0][0]["callback_data"]


LINK = re.compile(r"https://t\.me/(\w+)\?start=([A-Za-z0-9_-]+)")


def run_enroll(fake, wait=5.0):
    said = []

    def say(*a):
        said.append(a)
        if m := LINK.search(" ".join(map(str, a))):
            fake.code = m.group(2)
    code = telegram.enroll(ask_secret=lambda prompt: TOKEN + "\n", say=say, api=fake, wait=wait)
    return code, said


def test_enroll_saves_0600_and_never_prints_token(conf):
    presses = []

    def on_send(body):
        data = button(body)
        # dữ liệu sai, người sai, rồi đúng người đúng dữ liệu
        presses[:] = [press(42, "e:0000000000000000"), press(666, data), press(42, data)]
        return presses
    fake = FakeTelegram(later=[[], [msg(42, "xin chào"), msg(42, "/start"), msg(42)]], on_send=on_send)
    code, said = run_enroll(fake)
    assert code == 0
    assert oct(conf.stat().st_mode & 0o777) == oct(0o600)
    assert json.loads(conf.read_text()) == {"token": TOKEN, "user_id": 42, "chat_id": 42}
    assert telegram.load() == {"token": TOKEN, "user_id": 42, "chat_id": 42}
    assert said and not leaks(said)
    assert [p.name for p in conf.parent.iterdir()] == ["telegram.json"]   # không sót tệp tạm
    sent = [c[2] for c in fake.calls if c[1] == "sendMessage"]
    assert len(sent) == 1 and sent[0]["chat_id"] == 42 and "parse_mode" not in sent[0]
    btn = sent[0]["reply_markup"]["inline_keyboard"][0][0]
    assert btn["text"] == "Đúng là tôi" and re.fullmatch(r"e:[0-9a-f]{16}", btn["callback_data"])
    answered = [c[2] for c in fake.calls if c[1] == "answerCallbackQuery"]
    assert [a["callback_query_id"] for a in answered] == ["q42"]
    last = fake.calls[-1]   # báo Telegram đã đọc hết, để approver bật sau không đọc lại
    assert last[1] == "getUpdates" and last[2] == {"offset": presses[-1]["update_id"] + 1, "timeout": 0}
    assert all(c[3] <= 40 for c in fake.calls)


def test_enroll_times_out_saves_nothing(conf):
    fake = FakeTelegram(later=[[msg(42, "chào")]])
    t0 = time.monotonic()
    code, said = run_enroll(fake, wait=0.3)
    assert code == 1 and time.monotonic() - t0 < 5
    assert not conf.exists() and (not conf.parent.exists() or list(conf.parent.iterdir()) == [])
    assert not leaks(said)
    assert not [c for c in fake.calls if c[1] == "sendMessage"]


def test_enroll_times_out_waiting_for_the_press(conf):
    fake = FakeTelegram(later=[[msg(42)]], on_send=lambda body: [press(666, button(body))])
    code, _ = run_enroll(fake, wait=0.3)
    assert code == 1 and not conf.exists()


def test_enroll_ignores_group_chat(conf):
    fake = FakeTelegram(later=[[msg(42, chat_type="group", chat_id=-1001), msg(42, chat_type="supergroup",
                                                                              chat_id=-1002)]])
    code, _ = run_enroll(fake, wait=0.3)
    assert code == 1 and not conf.exists()
    assert not [c for c in fake.calls if c[1] == "sendMessage"]
    fake = FakeTelegram(later=[[msg(42, chat_type="group", chat_id=-1001), msg(42)]],
                        on_send=lambda body: [press(42, button(body))])
    assert run_enroll(fake)[0] == 0
    assert json.loads(conf.read_text())["chat_id"] == 42


def test_enroll_drops_updates_sent_before_it_started(conf):
    """Một /start gửi trước khi lệnh chạy (của bất kỳ ai tìm ra bot) không được tính, kể cả khi nó mang đúng mã."""
    fake = FakeTelegram(backlog=[msg(666), msg(667)], later=[[msg(42)]],
                        on_send=lambda body: [press(body["chat_id"], button(body))])
    assert run_enroll(fake)[0] == 0
    assert json.loads(conf.read_text())["user_id"] == 42


def test_enroll_needs_the_one_time_code(conf):
    """Chỉ "/start <mã>" trong cuộc trò chuyện riêng ghi danh. /start trần của người lạ, mã sai, mã dính chữ, đúng mã
    trong nhóm: bỏ cả, không trả lời, không làm lệnh thôi chờ. Đường dẫn in ra mang tên bot (getMe) và mã."""
    fake = FakeTelegram(later=[[msg(666, "/start"), msg(667, "/start wrong-code-0123456789abc"),
                                msg(668, chat_type="group", chat_id=-1001), msg(669, chat_type="supergroup",
                                                                           chat_id=-1002)],
                               [msg(670, "/start {code}x"), msg(671, "/start  {code}"), msg(672, "{code}"),
                                msg(673, "/start@cl_bridge_bot {code}")],
                               [msg(42, "  /start {code}\n")]],
                        on_send=lambda body: [press(body["chat_id"], button(body))], username="linh_bridge_bot")
    code, said = run_enroll(fake)
    assert code == 0 and json.loads(conf.read_text()) == {"token": TOKEN, "user_id": 42, "chat_id": 42}
    assert [c[2]["chat_id"] for c in fake.calls if c[1] == "sendMessage"] == [42]   # người lạ không nhận gì
    printed = "\n".join(" ".join(map(str, a)) for a in said)
    link = LINK.search(printed)
    assert link and link.group(1) == "linh_bridge_bot" and link.group(2) == fake.code
    assert re.fullmatch(r"[A-Za-z0-9_-]{16,32}", fake.code) and f"/start {fake.code}" in printed
    assert not leaks(said)


def test_enroll_makes_a_new_code_each_time(conf, tmp_path, monkeypatch):
    codes = []
    for i in range(2):
        monkeypatch.setattr(telegram, "CONF", tmp_path / f"run{i}" / "telegram.json")
        fake = FakeTelegram(later=[[msg(42)]], on_send=lambda body: [press(42, button(body))])
        assert run_enroll(fake)[0] == 0
        codes.append(fake.code)
    assert codes[0] != codes[1]


def test_enroll_refuses_a_strange_bot_name(conf):
    """Tên bot đi vào đường dẫn Linh mở: getMe trả tên lạ thì không in đường dẫn, không chờ, không lưu."""
    fake = FakeTelegram(username="x/evil?start=1")
    code, said = run_enroll(fake)
    assert code == 1 and not conf.exists() and fake.code is None
    assert [c[1] for c in fake.calls] == ["getMe"] and "getMe: bad reply" in " ".join(map(str, said))


def test_enroll_refuses_when_already_enrolled(conf):
    enrolled(conf)
    fake = FakeTelegram()
    asked = []
    code = telegram.enroll(ask_secret=lambda p: asked.append(p) or TOKEN, say=lambda *a: None, api=fake, wait=1)
    assert code == 1 and asked == [] and fake.calls == []


def test_enroll_bad_token_or_telegram_error_saves_nothing(conf):
    said = []
    fake = FakeTelegram()
    assert telegram.enroll(ask_secret=lambda p: "not a token", say=lambda *a: said.append(a), api=fake) == 1
    assert fake.calls == [] and not conf.exists()

    def broken(token, method, body, *, timeout):
        raise telegram.TelegramError(f"{method}: HTTP 401")
    said.clear()
    assert telegram.enroll(ask_secret=lambda p: TOKEN, say=lambda *a: said.append(a), api=broken) == 1
    assert not conf.exists() and any("HTTP 401" in str(a) for a in said)
    assert not leaks(said)


def test_gateway_dispatches_telegram_enroll(monkeypatch):
    monkeypatch.setattr(telegram, "enroll", lambda: 7)
    assert gateway._human(["telegram-enroll"]) == 7


def test_gateway_telegram_enroll_needs_no_config(tmp_path):
    """Lệnh của người: chạy được khi chưa có gateway.json; đã ghi danh thì từ chối, không hỏi token."""
    (tmp_path / "gateway").mkdir()
    (tmp_path / "gateway" / "telegram.json").write_text("{}")
    r = subprocess.run([sys.executable, "-m", "agent_bridge.gateway", "telegram-enroll"], capture_output=True,
                       text=True, timeout=60, stdin=subprocess.DEVNULL,
                       env={**os.environ, "PYTHONPATH": SRC, "BRIDGE_STATE": str(tmp_path)})
    assert r.returncode == 1 and "Đã ghi danh" in r.stdout, r.stderr


def test_no_token_shaped_string_in_the_repo():
    """Bước quét bí mật của nghiệm thu: không dòng nào trong mã, test, tài liệu hay deploy có dạng token bot thật
    (`<8–10 số>:<30 ký tự trở lên>`), kể cả token giả của test."""
    shape = re.compile(r"[0-9]{8,10}:[A-Za-z0-9_-]{30,}")
    root = Path(__file__).parents[1]
    hits = []
    for top in [root / "src", root / "tests", root / "docs", root / "deploy", *root.glob("README*.md")]:
        for f in [top] if top.is_file() else sorted(top.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                text = f.read_text(errors="replace")
                hits += [f"{f.relative_to(root)}:{i}" for i, line in enumerate(text.splitlines(), 1)
                         if shape.search(line)]
    assert hits == []
