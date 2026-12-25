"""approver: lần bấm Duyệt/Từ chối trong Telegram làm đúng việc của lệnh duyệt ở terminal, lần bấm Gộp kiểm lại mọi luật
rồi mới gộp; chỉ cho tài khoản và cuộc trò chuyện đã ghi danh. Mọi update khác bị bỏ, sổ chỉ ghi mã người gửi và loại
update. Không gọi mạng thật."""
import importlib
import json
import math
import os
import re
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest

from agent_bridge import approver, cao, gateway, merge, runs, telegram
from test_gateway import (  # noqa: F401 (clock, state, host_state, host_state_multi, merge_run là fixture)
    PLAN_ID, TRADING, audit, clock, host_state, host_state_multi, merge_run, plans, set_workspaces, start, state,
    waiting)
from test_merge import GONE, H, MERGE_SHA, OTHER, Closed, cand_, facts_

WATCH = approver.watch      # lấy lúc import: conftest thay nó bằng một hàm không làm gì
ROOT = Path(__file__).parents[1]
TOKEN = "123456789:TEST-fake-token-unit-tests"  # đuôi 26 ký tự: không khớp dạng token thật (≥ 30)
CONF = {"token": TOKEN, "user_id": 42, "chat_id": 4242}  # khác nhau: thử đổi chỗ hai phép so là thấy
OBJ = "Thêm vào cuối README.md mục Giấy phép, ghi rõ Apache-2.0 và đường dẫn tới tệp LICENSE"
CUT = '("Thêm vào cuối README.md mục Giấy phép, ghi rõ Apache-2.0 và…")'  # 60 ký tự, bỏ khoảng trắng cuối, rồi "…"
APPROVED = re.compile(r"Đã duyệt lúc \d\d:\d\d kế hoạch (\w{16}) \(\"(.*)\"\)\. Bảo ChatGPT gọi lại\.")
APPROVED_REF = re.compile(r"Đã duyệt lúc \d\d:\d\d kế hoạch (\w{16})\. Bảo ChatGPT gọi lại\.")


def already(ref, goal=""):
    return f"Đã duyệt từ trước: kế hoạch {ref}{goal}. Bảo ChatGPT gọi lại."


def denied(ref, goal=""):
    return f"Đã từ chối kế hoạch {ref}{goal}. Gọi lại sẽ lập kế hoạch mới."


def gone(ref, goal=""):
    return f"Kế hoạch {ref}{goal} không còn (đã chạy, đã từ chối hoặc quá 30 phút)."


def cao_down(ref, goal=""):
    return f"Chưa duyệt được kế hoạch {ref}{goal}: hộp CAO không chạy. Kế hoạch vẫn đang chờ, bấm lại sau."


def cao_error(ref, goal=""):
    return f"Chưa duyệt được kế hoạch {ref}{goal}: CAO trả lỗi. Kế hoạch vẫn đang chờ, bấm lại sau."


NO_BUTTONS = {"inline_keyboard": []}


class Bot:
    """api giả: ghi mọi lời gọi, trả True như Telegram trả cho các method trả lời."""
    def __init__(self):
        self.calls = []

    def __call__(self, token, method, body, *, timeout):
        assert token == TOKEN
        self.calls.append((method, body, timeout))
        return True

    def methods(self):
        return [m for m, _, _ in self.calls]

    def body(self, method):
        return next(b for m, b, _ in self.calls if m == method)


def press(ref, kind="a", *, user=42, chat=4242, data=None, uid=1):
    return {"update_id": uid, "callback_query": {
        "id": "cbq-1", "from": {"id": user, "is_bot": False, "first_name": "L"}, "chat_instance": "ci",
        "message": {"message_id": 77, "date": 0, "chat": {"id": chat, "type": "private"}, "text": "Kế hoạch ..."},
        "data": f"{kind}:{ref}" if data is None else data}}


def approve_posts(state):
    return [x for x in state.calls if x[1] == "/workflows/plans/approve"]


def ignored():
    return [row for row in audit() if row["tool"] == "telegram:ignored"]


def test_approve_press_marks_plan_and_removes_buttons(state, clock):
    c = plans(state)
    ref = start()["plan_ref"]
    bot = Bot()
    approver.handle(press(ref), CONF, api=bot)
    assert waiting(ref)["approved_at"] is not None and len(c.approved) == 1
    assert bot.methods() == ["answerCallbackQuery", "editMessageReplyMarkup", "sendMessage"]
    toast = bot.body("answerCallbackQuery")
    assert toast["callback_query_id"] == "cbq-1" and APPROVED.fullmatch(toast["text"])
    assert bot.body("editMessageReplyMarkup") == {"chat_id": 4242, "message_id": 77, "reply_markup": NO_BUTTONS}
    assert bot.body("sendMessage") == {"chat_id": 4242, "text": toast["text"]}
    assert all(t <= 10 for _, _, t in bot.calls)
    line = next(row for row in audit() if row["tool"] == "approve@telegram")
    assert line["ok"] is True and line["args"]["plan_ref"] == ref
    assert start()["status"] == "started"                     # ChatGPT gọi lại: run chạy


def test_deny_press_drops_plan(state, clock):
    c = plans(state)
    ref = start()["plan_ref"]
    bot = Bot()
    approver.handle(press(ref, "d"), CONF, api=bot)
    assert runs.pending_load(gateway.PENDING, ref, gateway._now()) is None and not c.approved
    assert bot.methods() == ["answerCallbackQuery", "editMessageReplyMarkup", "sendMessage"]
    assert bot.body("answerCallbackQuery")["text"] == bot.body("sendMessage")["text"] == denied(ref, ' ("x")')
    assert any(row["tool"] == "deny@telegram" and row["ok"] for row in audit())
    assert start()["plan_ref"] != ref                         # gọi lại: kế hoạch mới


def test_double_press_one_effect(state, clock):
    c = plans(state)
    ref = start()["plan_ref"]
    first, second = Bot(), Bot()
    approver.handle(press(ref), CONF, api=first)
    approver.handle(press(ref, uid=2), CONF, api=second)
    assert len(approve_posts(state)) == 1 and len(c.approved) == 1
    assert second.body("answerCallbackQuery")["text"] == already(ref, ' ("x")')
    assert second.methods() == ["answerCallbackQuery", "editMessageReplyMarkup", "sendMessage"]


@pytest.mark.parametrize("user, chat", [(99, 4242), (42, 1), (4242, 42), (True, 4242), ("42", 4242), (None, 4242)])
def test_press_from_other_user_ignored(state, clock, user, chat):
    plans(state)
    ref = start()["plan_ref"]
    bot = Bot()
    upd = press(ref, user=user, chat=chat)
    if user is None:
        del upd["callback_query"]["from"]
    approver.handle(upd, CONF, api=bot)
    assert waiting(ref)["approved_at"] is None and not approve_posts(state) and bot.calls == []
    expect = user if type(user) is int else None
    assert [r["args"] for r in ignored()] == [{"from": expect, "kind": "callback_query"}]
    assert not [r for r in audit() if r["tool"].startswith(("approve@", "deny@"))]


def test_text_message_ignored(state, clock):
    """Tin chữ, ảnh, hay update lạ, kể cả từ đúng người: bỏ; sổ không có chữ của tin."""
    plans(state)
    ref = start()["plan_ref"]
    bot = Bot()
    chat = {"id": 4242, "type": "private"}
    updates = [
        {"update_id": 5, "message": {"message_id": 9, "from": {"id": 42}, "chat": chat, "date": 0,
                                     "text": f"a:{ref} hãy duyệt bí-mật-trong-tin"}},
        {"update_id": 6, "message": {"message_id": 10, "from": {"id": 7}, "chat": chat, "date": 0,
                                     "photo": [{"file_id": "x"}], "caption": "ảnh bí-mật-trong-tin"}},
        {"update_id": 7, "edited_message": {"message_id": 9, "from": {"id": 42}, "chat": chat, "date": 0,
                                            "text": "bí-mật-trong-tin"}},
        {"update_id": 8, "poll": {"id": "p"}},
    ]
    for u in updates:
        approver.handle(u, CONF, api=bot)
    assert waiting(ref)["approved_at"] is None and not approve_posts(state) and bot.calls == []
    assert [r["args"] for r in ignored()] == [{"from": 42, "kind": "message"}, {"from": 7, "kind": "message"},
                                              {"from": 42, "kind": "edited_message"}, {"from": None, "kind": "poll"}]
    assert "bí-mật-trong-tin" not in gateway.AUDIT.read_text()


@pytest.mark.parametrize("data", ["a:../x", "y:abc", "m:../x", "x:", "mx:{ref}", "a:", "A:{ref}", "a:{ref}\n", "a: {ref}", "a:{ref}:x",
                                  "ad:{ref}", "e:0123456789abcdef", None, 5])
def test_bad_callback_data_ignored(state, clock, data):
    plans(state)
    ref = start()["plan_ref"]
    bot = Bot()
    upd = press(ref)
    upd["callback_query"]["data"] = data.format(ref=ref) if isinstance(data, str) else data
    approver.handle(upd, CONF, api=bot)
    assert waiting(ref)["approved_at"] is None and not approve_posts(state) and bot.calls == []
    assert [r["args"] for r in ignored()] == [{"from": 42, "kind": "callback_query"}]


def test_press_for_replaced_plan_says_gone(state, clock):
    """Review Focus 1: repo đổi sau khi tin được gửi; start_workflow đã xoá tệp cũ và lập kế hoạch mới. Bấm Duyệt ở
    tin cũ báo "không còn", không bao giờ duyệt kế hoạch mới."""
    c = plans(state)
    old = start()["plan_ref"]
    c.baseline = "b1"
    new = start()["plan_ref"]
    assert new != old and not (gateway.PENDING / f"{old}.json").exists()
    bot = Bot()
    approver.handle(press(old), CONF, api=bot)
    assert bot.body("answerCallbackQuery")["text"] == gone(old) and "editMessageReplyMarkup" in bot.methods()
    assert waiting(new)["approved_at"] is None and not c.approved and not approve_posts(state)


def test_press_after_thirty_minutes_is_gone(state, clock):
    """Thay lần nghiệm thu thật H2 ca 2: bấm Duyệt trên Telegram khi kế hoạch đã quá 30 phút."""
    c = plans(state)
    ref = start()["plan_ref"]
    clock.now += runs.PENDING_TTL + 1
    bot = Bot()
    approver.handle(press(ref), CONF, api=bot)
    assert bot.body("answerCallbackQuery")["text"] == gone(ref)
    assert bot.methods() == ["answerCallbackQuery", "editMessageReplyMarkup", "sendMessage"]
    assert not c.approved and not approve_posts(state)
    line = [row for row in audit() if row["tool"] == "approve@telegram"][-1]
    assert line["ok"] is False and line["error"] == "gone"
    again = start()
    assert again["status"] == "approval_required" and again["plan_ref"] != ref


def test_recall_without_approval_keeps_the_clock(state, clock):
    """ChatGPT gọi lại giữa chừng không gia hạn: 1900 s sau lần đầu thì nút đã hết hạn."""
    c = plans(state)
    ref = start()["plan_ref"]
    clock.now += 1000
    assert start()["plan_ref"] == ref
    clock.now += 900
    bot = Bot()
    approver.handle(press(ref), CONF, api=bot)
    assert bot.body("answerCallbackQuery")["text"] == gone(ref) and not c.approved


@pytest.mark.parametrize("fail, text", [(OSError("no socket"), cao_down), (cao.CaoError(500, {}), cao_error)])
def test_cao_down_keeps_buttons(state, clock, fail, text):
    """Review Focus 4: CAO chưa chạy hay trả lỗi: tệp chờ còn nguyên chưa đánh dấu, nút còn để bấm lại."""
    plans(state)
    ref = start()["plan_ref"]
    inner = state.fake.reply
    state.fake.reply = lambda m, p, kw: (_ for _ in ()).throw(fail)
    bot = Bot()
    approver.handle(press(ref), CONF, api=bot)
    assert bot.methods() == ["answerCallbackQuery"] and bot.body("answerCallbackQuery")["text"] == text(ref, ' ("x")')
    assert waiting(ref)["approved_at"] is None
    state.fake.reply = inner                                  # hộp lên lại: bấm lại thì duyệt được
    again = Bot()
    approver.handle(press(ref, uid=2), CONF, api=again)
    assert APPROVED.fullmatch(again.body("answerCallbackQuery")["text"]) and waiting(ref)["approved_at"] is not None


@pytest.mark.parametrize("out, kind", [("approved", "a"), ("already", "a"), ("gone", "a"), ("cao_down", "a"),
                                       ("cao_error", "a"), ("denied", "d"), ("gone", "d")])
def test_only_a_failed_approval_is_an_alert(monkeypatch, out, kind):
    """Duyệt hỏng (CAO tắt hay trả lỗi) là hộp thoại phải bấm OK: thông báo nổi tắt sau vài giây, lỡ nó thì Linh tưởng
    đã duyệt. Kết quả cuối vẫn là thông báo nổi thường (tin "Đã duyệt…" ghi lại kết quả), chữ không đổi."""
    monkeypatch.setattr(gateway, "approve_ref", lambda ref, via: out)
    monkeypatch.setattr(gateway, "deny_ref", lambda ref, via: out)
    bot = Bot()
    approver.handle(press("abababababababab", kind), CONF, api=bot)
    toast = bot.body("answerCallbackQuery")
    assert toast["text"] == approver._words(out, "abababababababab")
    if out in ("cao_down", "cao_error"):
        assert toast["show_alert"] is True and bot.methods() == ["answerCallbackQuery"]
    else:
        assert "show_alert" not in toast


def test_a_failed_reply_does_not_undo_the_approval(state, clock, capsys):
    """Telegram lỗi khi trả lời: kế hoạch vẫn đã duyệt; lỗi chỉ ghi tên lớp, các lời gọi sau vẫn được thử."""
    plans(state)
    ref = start()["plan_ref"]
    calls = []

    def flaky(token, method, body, *, timeout):
        calls.append(method)
        if method == "answerCallbackQuery":
            raise telegram.TelegramError("answerCallbackQuery: HTTP 400")
        return True
    approver.handle(press(ref), CONF, api=flaky)
    assert waiting(ref)["approved_at"] is not None
    assert calls == ["answerCallbackQuery", "editMessageReplyMarkup", "sendMessage"]
    err = capsys.readouterr().err
    assert "TelegramError" in err and "HTTP 400" not in err and TOKEN not in err


# ---------------------------------------------------------------- vòng long polling

@pytest.fixture
def enrolled(tmp_path, monkeypatch):
    path = tmp_path / "gateway" / "telegram.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(CONF))
    path.chmod(0o600)
    monkeypatch.setattr(telegram, "CONF", path)
    return path


def script(*steps):
    """api giả cho getUpdates: mỗi bước là một danh sách update để trả, hoặc một lỗi để ném."""
    calls, todo = [], list(steps)

    def api(token, method, body, *, timeout):
        calls.append((method, body, timeout))
        step = todo.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step
    api.calls = calls
    return api


def test_main_survives_network_error(enrolled, monkeypatch, capsys):
    upd = press("abababababababab", uid=700)
    api = script(telegram.TelegramError("getUpdates: HTTP 409"), [upd], KeyboardInterrupt())
    handled, slept = [], []
    monkeypatch.setattr(approver, "handle", lambda u, conf, *, api, until: handled.append((u, conf)))
    assert approver.main(api=api, sleep=slept.append) == 0
    assert handled == [(upd, CONF)] and slept == [5]
    assert [m for m, _, _ in api.calls] == ["getUpdates"] * 3 and all(t == 60 for _, _, t in api.calls)
    bodies = [b for _, b, _ in api.calls]
    assert all(b["allowed_updates"] == ["callback_query", "message"] for b in bodies)
    assert [b["timeout"] for b in bodies] == [0, 0, 50]         # chưa nghe được lần nào thì chưa chờ
    assert "offset" not in bodies[0] and "offset" not in bodies[1] and bodies[2]["offset"] == 701
    err = capsys.readouterr().err
    assert "TelegramError" in err and "409" not in err and TOKEN not in err


def test_main_goes_on_after_a_handle_error(enrolled, monkeypatch, capsys):
    one, two = press("a" * 16, uid=10), press("b" * 16, uid=11)
    api = script([one, two], [], KeyboardInterrupt())
    handled = []

    def handle(u, conf, *, api, until):
        handled.append(u["update_id"])
        if u is one:
            raise RuntimeError("chữ-của-lỗi")
    monkeypatch.setattr(approver, "handle", handle)
    assert approver.main(api=api, sleep=lambda s: None) == 0
    assert handled == [10, 11] and api.calls[1][1]["offset"] == 12 and api.calls[2][1]["offset"] == 12
    err = capsys.readouterr().err
    assert "RuntimeError" in err and "chữ-của-lỗi" not in err


def test_main_survives_a_closed_stderr(enrolled, monkeypatch):
    """Đĩa đầy hay tệp nhật ký đóng: không gì bật lại approver, nên một dòng lỗi không in được không được giết nó."""
    seen = []
    monkeypatch.setattr(approver, "handle", lambda u, conf, *, api, until: seen.append(u["update_id"]) or 1 / 0)
    monkeypatch.setattr(sys, "stderr", Closed())
    api = script(telegram.TelegramError("getUpdates: URLError"), [press("x", uid=1)], [press("x", uid=2)],
                 KeyboardInterrupt())
    assert approver.main(api=api, sleep=lambda s: None) == 0 and seen == [1, 2]

    def gone(*a, **kw):
        enrolled.unlink()
        return []
    assert approver.main(api=gone, sleep=lambda s: None) == 0


def test_main_stops_when_the_enrolment_file_is_removed(enrolled, monkeypatch, capsys):
    """Xoá tệp ghi danh là tắt: approver dừng ở vòng sau, không dùng token cũ nữa."""
    api = script([], KeyboardInterrupt())                    # lần hai chỉ tới nếu approver không dừng

    def gone_after(token, method, body, *, timeout):
        enrolled.unlink(missing_ok=True)
        return api(token, method, body, timeout=timeout)
    assert approver.main(api=gone_after, sleep=lambda s: None) == 0
    assert len(api.calls) == 1 and "ghi danh" in capsys.readouterr().err


def test_main_not_enrolled_exits_zero(capsys):
    def never(*a, **kw):
        raise AssertionError("không được gọi Telegram khi chưa ghi danh")
    assert approver.main(api=never, sleep=never) == 0
    assert "chưa ghi danh Telegram" in capsys.readouterr().err


def test_module_run_without_enrolment_exits_zero(tmp_path):
    r = subprocess.run([sys.executable, "-m", "agent_bridge.approver"], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "BRIDGE_STATE": str(tmp_path), "PYTHONPATH": str(ROOT / "src")},
                       stdin=subprocess.DEVNULL)
    assert r.returncode == 0 and "chưa ghi danh Telegram" in r.stderr


# ---------------------------------------------------------------- luồng xem lại PR của run mức `merge`

class Stop:
    """`threading.Event` giả: dừng sau `rounds` vòng, ghi số giây mỗi lần chờ."""
    def __init__(self, rounds):
        self.waits, self.rounds = [], rounds

    def is_set(self):
        return len(self.waits) >= self.rounds

    def wait(self, seconds):
        self.waits.append(seconds)
        return self.is_set()


def test_watch_ticks_every_minute_with_the_candidates(enrolled, state, clock, monkeypatch):
    seen, sent = [], []
    asked = []

    def candidates(now):
        asked.append(now)
        clock.now += 30         # đọc git của mọi run mất thời gian: lượt xem phải bắt đầu bằng giờ sau đó
        return [{"now": now}]
    monkeypatch.setattr(gateway, "merge_candidates", candidates)
    monkeypatch.setattr(telegram, "notify_buttons", lambda text, buttons: sent.append((text, buttons)) or True)
    monkeypatch.setattr(telegram, "notify_text", lambda text: sent.append((text, None)) or "chữ")

    def tick(cands, *, root, now, offer, say, audit):
        seen.append((cands, root, now))
        assert offer("ab" * 8, "PR #7") is True and say("tin") == "chữ"
        audit("merge_offer", {"number": 7}, now, None)
    monkeypatch.setattr(merge, "tick", tick)
    stop = Stop(2)
    start = clock.now
    WATCH(stop)
    assert asked == [start, start + 30] and stop.waits == [60, 60]
    assert seen == [([{"now": at}], gateway.MERGES, at + 30) for at in asked]
    assert sent[:2] == [("PR #7", [("Gộp", "m:" + "ab" * 8), ("Không gộp", "x:" + "ab" * 8)]), ("tin", None)]
    assert [r["tool"] for r in audit()] == ["merge_offer"] * 2


def test_watch_does_nothing_until_enrolled(monkeypatch):
    monkeypatch.setattr(gateway, "merge_candidates", lambda now: pytest.fail("chưa ghi danh"))
    stop = Stop(2)
    WATCH(stop)
    assert stop.waits == [60, 60]


@pytest.mark.parametrize("where", [(gateway, "merge_candidates"), (merge, "tick"), (telegram, "load")])
def test_watch_survives_any_exception(enrolled, monkeypatch, capsys, where):
    def broken(*a, **kw):
        raise RuntimeError(f"https://api.telegram.org/bot{TOKEN}/sendMessage")
    monkeypatch.setattr(gateway, "merge_candidates", lambda now: [])
    monkeypatch.setattr(*where, broken)
    stop = Stop(3)
    WATCH(stop)
    err = capsys.readouterr().err
    assert len(stop.waits) == 3 and err.count("RuntimeError") == 3 and TOKEN not in err


def test_watch_survives_a_closed_stderr(enrolled, monkeypatch):
    monkeypatch.setattr(gateway, "merge_candidates", lambda now: 1 / 0)
    monkeypatch.setattr(sys, "stderr", Closed())
    stop = Stop(2)
    WATCH(stop)
    assert len(stop.waits) == 2


def test_main_runs_the_watch_in_a_daemon_thread_and_stops_it(enrolled, monkeypatch):
    started, ended, seen = threading.Event(), threading.Event(), []

    def watch(stop):
        me = threading.current_thread()
        seen.append((me.daemon, me is not threading.main_thread(), stop))
        started.set()
        seen.append(stop.wait(30))
        ended.set()
    monkeypatch.setattr(approver, "watch", watch)
    stopped = []

    def api(*a, **kw):      # KeyboardInterrupt: main dừng, kể cả khi luồng không chạy
        stopped.append(started.wait(5) and seen[0][2].is_set())
        raise KeyboardInterrupt
    assert approver.main(api=api) == 0
    assert ended.wait(5) and stopped == [False] and seen[0][:2] == (True, True) and seen[1:] == [True]


def test_main_does_not_start_the_watch_without_enrolment(monkeypatch):
    monkeypatch.setattr(approver, "watch", lambda stop: pytest.fail("chưa ghi danh"))
    assert approver.main(api=None) == 0


# ---------------------------------------------------------------- deploy/tunnel.py: approver cạnh gateway

class Proc:
    """Popen giả: gateway tạo socket ngay; tunnel-client trả `code` (hoặc ném lỗi một lần) khi chờ."""
    def __init__(self, log, argv, **kw):
        self.argv, self.kw, self.terminated, self.waits = argv, kw, 0, log.waits
        log.procs.append(self)
        if "agent_bridge.gateway" in argv:
            log.gw_sock.touch()

    def poll(self):
        return 1 if "agent_bridge.approver" in self.argv else None  # approver thoát sớm: không ai được chết theo

    def wait(self, timeout=None):
        if self.waits:
            raise self.waits.pop(0)
        return 3

    def terminate(self):
        self.terminated += 1

    kill = terminate


@pytest.fixture
def tunnel(tmp_path, monkeypatch):
    """deploy/tunnel.py nạp mới trên một STATE tạm (cả box.py: tunnel sửa ALLOW của nó, và box đọc STATE lúc nạp).
    Không tiến trình, proxy, hộp hay khoá thật nào."""
    st = tmp_path / "state"
    (st / "venv" / "bin").mkdir(parents=True)
    (st / "venv" / "bin" / "python").symlink_to(sys.executable)  # box.py đọc liên kết này lúc nạp
    monkeypatch.setenv("BRIDGE_STATE", str(st))
    monkeypatch.syspath_prepend(str(ROOT / "deploy"))
    saved = {k: sys.modules.pop(k, None) for k in ("box", "tunnel")}
    try:
        mod = importlib.import_module("tunnel")
        assert mod.box.STATE == st and mod.RUN == st / "run"
        log = types.SimpleNamespace(procs=[], waits=[], gw_sock=mod.GW_SOCK, state=st)
        monkeypatch.setattr(mod.box, "start_proxy", lambda sock: None)
        for name, value in {"secrets": lambda: {}, "bwrap": lambda sock: ["bwrap"],
                            "subprocess": types.SimpleNamespace(Popen=lambda argv, **kw: Proc(log, argv, **kw),
                                                                DEVNULL=subprocess.DEVNULL),
                            "signal": types.SimpleNamespace(SIGTERM=15, signal=lambda *a: None)}.items():
            monkeypatch.setattr(mod, name, value)
        monkeypatch.setattr(mod.sys, "argv", ["tunnel.py", "up", "gateway"])
        yield types.SimpleNamespace(mod=mod, log=log)
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


def by(log, module):
    return [p for p in log.procs if module in p.argv]


@pytest.mark.parametrize("stop", [None, KeyboardInterrupt()])
def test_tunnel_starts_the_approver_after_the_gateway_and_stops_it(tunnel, stop):
    t, log = tunnel.mod, tunnel.log
    (log.state / "gateway").mkdir()
    (log.state / "gateway" / "telegram.json").write_text("{}")
    log.waits[:] = [stop] if stop else []
    assert t.main() == 3                                      # mã của tunnel-client, dù approver đã thoát sớm
    gw, ap = by(log, "agent_bridge.gateway"), by(log, "agent_bridge.approver")
    assert len(gw) == len(ap) == 1 and log.procs.index(gw[0]) < log.procs.index(ap[0])
    assert ap[0].argv == [str(t.PY), "-m", "agent_bridge.approver"]
    assert ap[0].kw["env"] == gw[0].kw["env"] and ap[0].kw["env"]["BRIDGE_STATE"] == str(log.state)
    assert ap[0].kw["stdin"] == subprocess.DEVNULL
    assert ap[0].kw["stderr"].name == str(log.state / "run" / "approver.log")
    assert ap[0].terminated >= 1 and gw[0].terminated >= 1


def test_tunnel_without_enrolment_starts_no_approver(tunnel):
    assert tunnel.mod.main() == 3
    assert not by(tunnel.log, "agent_bridge.approver") and by(tunnel.log, "agent_bridge.gateway")


# ---------------------------------------------------------------- phát hiện 9: lời báo nói kế hoạch nào

def _pend(ref, objective):
    gateway.PENDING.mkdir(parents=True, exist_ok=True)
    inputs = {"objective": objective, "criteria": "c"}
    (gateway.PENDING / f"{ref}.json").write_text(json.dumps(
        {"plan_id": PLAN_ID, "plan_ref": ref, "requested_at": gateway._now(), "approved_at": None,
         "request": {"workspace": "demo", **inputs}, "inputs": inputs,
         "show": {"plan_ref": ref, "workspace": "demo", **inputs}}))


@pytest.mark.parametrize("out, fmt", [("already", already), ("gone", gone), ("cao_down", cao_down),
                                      ("cao_error", cao_error), ("denied", denied)])
def test_every_outcome_names_the_plan_and_its_goal(monkeypatch, state, clock, out, fmt):
    ref = "46ed0b74e1606449"
    _pend(ref, OBJ)
    monkeypatch.setattr(gateway, "approve_ref", lambda r, via: out)
    monkeypatch.setattr(gateway, "deny_ref", lambda r, via: out)
    bot = Bot()
    approver.handle(press(ref, "d" if out == "denied" else "a"), CONF, api=bot)
    text = bot.body("answerCallbackQuery")["text"]
    assert text == fmt(ref, " " + CUT) and ref in text
    if out in approver.FINAL:
        assert bot.body("sendMessage")["text"] == text


def test_approved_names_plan_and_goal(state, clock):
    plans(state)
    ref = start()["plan_ref"]
    bot = Bot()
    approver.handle(press(ref), CONF, api=bot)
    m = APPROVED.fullmatch(bot.body("answerCallbackQuery")["text"])
    assert m and m.group(1) == ref and m.group(2) == "x"


def test_approved_text_matches_plan_message_ref(state, clock):
    plans(state)
    ref = start()["plan_ref"]
    assert ref in telegram.plan_text(ref, waiting(ref)["show"]).splitlines()[0]


def test_denied_goal_is_read_before_the_file_is_deleted(state, clock):
    ref = "46ed0b74e1606449"
    _pend(ref, OBJ)
    bot = Bot()
    approver.handle(press(ref, "d"), CONF, api=bot)
    assert not (gateway.PENDING / f"{ref}.json").exists()
    assert bot.body("sendMessage")["text"] == denied(ref, " " + CUT)


def test_gone_without_file_says_only_the_ref(state, clock):
    bot = Bot()
    approver.handle(press("0123456789abcdef"), CONF, api=bot)
    assert bot.body("answerCallbackQuery")["text"] == gone("0123456789abcdef")


def test_goal_is_cleaned_and_toast_fits(monkeypatch, state, clock):
    ref = "46ed0b74e1606449"
    nasty = "dòng một\n\n\tdòng hai \x1b[2K \u202egnp.exe\u200b " + "é" * 4000
    for objective in (nasty, "\u202e" * 4000, "😀" * 4000):
        _pend(ref, objective)
        for out in ("approved", "already", "denied", "gone", "cao_down", "cao_error"):
            monkeypatch.setattr(gateway, "approve_ref", lambda r, via, o=out: o)
            monkeypatch.setattr(gateway, "deny_ref", lambda r, via, o=out: o)
            bot = Bot()
            approver.handle(press(ref), CONF, api=bot)
            for text in (bot.body("answerCallbackQuery")["text"],):
                assert len(text.encode("utf-16-le")) // 2 <= 200
                assert "\n" not in text and "\x1b" not in text and "\u202e" not in text and "\u200b" not in text
                assert all(c.isprintable() for c in text)
    _pend(ref, nasty)
    bot = Bot()
    monkeypatch.setattr(gateway, "approve_ref", lambda r, via: "already")
    approver.handle(press(ref), CONF, api=bot)
    t = bot.body("answerCallbackQuery")["text"]
    assert 'dòng một dòng hai \\u001b[2K \\u202egnp.exe\\u200b ' in t and t.count("…") == 1


def test_goal_is_not_in_the_audit_log(state, clock):
    ref = "46ed0b74e1606449"
    _pend(ref, "bí-mật-mục-tiêu")
    approver.handle(press(ref, "d"), CONF, api=Bot())
    assert "bí-mật-mục-tiêu" not in gateway.AUDIT.read_text()


# ---------------------------------------------------------------- nút Gộp và Không gộp

LATE = "tôi xử lý lần bấm này quá muộn nên lần bấm này không gộp gì. Bấm lại nếu bạn vẫn muốn gộp."
NOT_HEARD = f"PR #7 của n: {LATE}"
MERGED_TEXT = f"Đã gộp PR #7 của n vào main. Commit đã soát {H[:10]}, commit gộp {MERGE_SHA[:10]}."
STEPS = ["answerCallbackQuery", "sendMessage", "editMessageReplyMarkup"]     # kết quả trước, gỡ nút sau


@pytest.fixture
def pull(state, clock, monkeypatch):
    """Một PR đã có nút Gộp. `log` ghi theo thứ tự mọi lời gọi Telegram (`bot`), lượt tìm ứng viên, lần đọc PR và lần
    gộp; `facts` là dữ kiện GitHub trả lúc bấm; `slow` là số giây một lần đọc PR làm đồng hồ máy chạy."""
    log, c = [], cand_()
    p = types.SimpleNamespace(log=log, cand=c, ref=c["ref"], facts=facts_(), answer=("merged", MERGE_SHA), boot=1000.0,
                              slow=0, down=())
    merge.tick([c], root=gateway.MERGES, now=clock.now, offer=lambda r, t: True, say=lambda t: True)    # chưa đọc được
    rec = merge.load(gateway.MERGES, p.ref)
    with runs.lock(gateway.MERGES):
        runs._write(gateway.MERGES / f"{p.ref}.json", rec | {"state": "offered", "number": 7, "why": {}, "since": {}})

    def read(cand, *, gh=None):
        log.append("read")
        p.boot += p.slow
        return p.facts

    def merge_pr(cand, number, *, gh=None):
        log.append("merge")
        return p.answer

    def bot(token, method, body, *, timeout):
        assert token == TOKEN and timeout == approver.REPLY
        log.append((method, body))
        if method in p.down:
            raise telegram.TelegramError(f"{method}: HTTP 400")
        return True
    monkeypatch.setattr(merge, "read", read)
    monkeypatch.setattr(merge, "merge_pr", merge_pr)
    monkeypatch.setattr(gateway, "merge_candidates", lambda now: log.append("find") or [cand_(name="khác"), c])
    monkeypatch.setattr(approver, "_boot", lambda: p.boot)
    monkeypatch.setattr(approver, "AGAIN", 0)
    p.press = lambda kind="m", **kw: approver.handle(press(p.ref, kind), CONF, api=bot,
                                                     **{"until": p.boot + approver.STALE} | kw)
    p.bot, p.record = bot, lambda: merge.load(gateway.MERGES, p.ref)
    p.methods = lambda: [x[0] for x in log if isinstance(x, tuple)]
    p.said = lambda: [b["text"] for m, b in (x for x in log if isinstance(x, tuple)) if m == "sendMessage"]
    p.lines = lambda tool: [(r["args"], r["ok"], r.get("error")) for r in audit() if r["tool"] == tool]
    return p


def test_callback_answered_before_merging(pull):
    """Telegram bỏ câu trả lời tới muộn, và nút quay cho tới khi có trả lời: trả lời trước mọi việc lâu."""
    pull.press()
    assert [x if isinstance(x, str) else x[0] for x in pull.log] == [
        "answerCallbackQuery", "find", "read", "merge", "sendMessage", "editMessageReplyMarkup"]
    assert pull.log[0][1] == {"callback_query_id": "cbq-1",
                              "text": "Đang xem lại PR rồi mới gộp, có thể mất một phút. Kết quả ở tin sau."}
    assert pull.log[-1][1] == {"chat_id": 4242, "message_id": 77, "reply_markup": NO_BUTTONS}
    assert pull.log[-2][1] == {"chat_id": 4242, "text": MERGED_TEXT} and pull.record()["state"] == "merged"
    assert pull.lines("merge@telegram") == [(
        {"ref": pull.ref, "run_id": "r", "repo": "quant", "number": 7, "result": "merged"}, True, None)]


def test_a_blocked_press_says_why_and_removes_the_buttons(pull):
    pull.facts = facts_(codex="findings", pr={"head_sha": OTHER})
    pull.press()
    assert "merge" not in pull.log and pull.methods() == STEPS and pull.record()["state"] == "waiting"
    text = pull.said()[0]
    assert "Codex có góp ý trên PR." in text and text.endswith("Nút sẽ được gửi lại khi đủ điều kiện.")
    args, ok, error = pull.lines("merge@telegram")[0]
    assert (args["result"], args["codes"], ok, error) == ("blocked", ["head_moved", "codex_findings"], False, "blocked")


def test_the_raw_cause_of_a_failed_read_goes_to_the_audit_line_only(pull):
    pull.facts = {"error": "góp ý", "cause": "GhTimeout"}
    pull.press()
    assert "- Chưa đọc được đủ dữ kiện của PR từ GitHub: góp ý." in pull.said()[0].splitlines()
    assert "GhTimeout" not in json.dumps(pull.log, ensure_ascii=False)
    assert pull.lines("merge@telegram")[0][0]["cause"] == "GhTimeout"


@pytest.mark.parametrize("out, buttons_stay, ok", [
    ("merged", False, True), ("already", False, True), ("blocked", False, False), ("refused", False, False),
    ("unknown", False, False), ("gone", False, False), ("busy", True, False)])
def test_buttons_after_each_outcome(pull, monkeypatch, out, buttons_stay, ok):
    rec = pull.record() | {"merged_sha": MERGE_SHA, "why": {"ci_pending": ""}, "detail": "GitHub trả 409", "state": {
        "already": "merged", "gone": "waiting"}.get(out, "waiting")}
    monkeypatch.setattr(merge, "press", lambda ref, find, *, root, now: (out, rec))
    pull.press()
    assert pull.methods() == [m for m in STEPS if not (buttons_stay and m == "editMessageReplyMarkup")]
    assert pull.said() == [merge.press_text(out, rec)]
    assert [(a["result"], good) for a, good, _ in pull.lines("merge@telegram")] == [(out, ok)]


def test_decline(pull):
    pull.press("x")
    assert pull.record()["state"] == "declined" and not {"find", "read", "merge"} & set(map(str, pull.log))
    assert pull.methods() == STEPS and pull.said() == [merge.press_text("declined", pull.record())]
    assert pull.log[0][1]["text"] == "Đã nhận. Kết quả ở tin sau."
    assert [(a["ref"], a["result"], ok) for a, ok, _ in pull.lines("decline_merge@telegram")] == [
        (pull.ref, "declined", True)]
    pull.log.clear()
    pull.press()                                              # bấm Gộp ở một tin cũ sau đó
    assert "read" not in pull.log and "merge" not in pull.log and pull.methods() == STEPS
    assert pull.said() == ["PR #7 của n: bạn đã chọn không gộp."] and pull.record()["state"] == "declined"
    assert pull.lines("merge@telegram")[0][0]["result"] == "gone"


def test_decline_without_a_record(pull):
    (gateway.MERGES / f"{pull.ref}.json").unlink()
    pull.press("x")
    assert pull.methods() == STEPS and pull.said() == [merge.press_text("gone", {})]
    assert [(a, e) for a, _, e in pull.lines("decline_merge@telegram")] == [
        ({"ref": pull.ref, "result": "gone"}, "gone")]


@pytest.mark.parametrize("kind", ["m", "x"])
@pytest.mark.parametrize("user, chat", [(99, 4242), (42, 1), (4242, 42), (True, 4242), ("42", 4242)])
def test_merge_press_from_someone_else_is_ignored(pull, kind, user, chat):
    before = pull.record()
    approver.handle(press(pull.ref, kind, user=user, chat=chat), CONF, api=pull.bot)
    assert pull.log == [] and pull.record() == before
    assert len(ignored()) == 1 and not [r for r in audit() if "merge@" in r["tool"]]


# `sendMessage` hỏng: thử ba lần rồi thôi, và không gỡ nút
AFTER = {down: STEPS if down != "sendMessage" else [STEPS[0], *["sendMessage"] * 3] for down in STEPS}


@pytest.mark.parametrize("down", STEPS)
def test_a_failed_telegram_call_does_not_stop_or_repeat_the_merge(pull, capsys, down):
    pull.down = (down,)
    pull.press()
    assert pull.log.count("merge") == 1 and pull.record()["state"] == "merged" and pull.methods() == AFTER[down]
    assert capsys.readouterr().err.splitlines() == [f"approver: {down}: TelegramError"] * AFTER[down].count(down)


@pytest.mark.parametrize("kind, said", [("m", MERGED_TEXT), ("x", "PR #7 của n: bạn đã chọn không gộp.")])
def test_a_result_that_never_arrived_can_be_asked_for_again(pull, kind, said):
    """Tin kết quả không gửi được: nút còn đó, một dòng sổ, và bấm lại thì biết PR đang ở đâu mà không gộp lần hai."""
    pull.down = ("sendMessage",)
    pull.press(kind)
    outcome = {"m": "merged", "x": "declined"}[kind]
    assert pull.record()["state"] == outcome and "editMessageReplyMarkup" not in pull.methods()
    assert pull.lines("merge_reply") == [({"ref": pull.ref, "result": outcome}, False, "not sent")]
    rows = json.dumps(audit(), ensure_ascii=False)
    assert TOKEN not in rows and "Đã gộp" not in rows
    pull.down = ()
    pull.log.clear()
    pull.press()
    assert pull.said() == ["PR #7 của n: đã gộp." if kind == "m" else said] and pull.methods() == STEPS
    assert "merge" not in pull.log and len(pull.lines("merge_reply")) == 1


@pytest.mark.parametrize("failures", [1, 2])
def test_a_result_is_tried_again_after_a_short_failure(pull, monkeypatch, failures):
    naps, left = [], [failures]
    monkeypatch.setattr(approver, "AGAIN", 2)
    monkeypatch.setattr(approver.time, "sleep", naps.append)

    def bot(token, method, body, *, timeout):
        pull.bot(token, method, body, timeout=timeout)
        if method == "sendMessage" and left[0]:
            left[0] -= 1
            raise telegram.TelegramError("sendMessage: HTTP 502")
        return True
    approver.handle(press(pull.ref, "m"), CONF, api=bot, until=math.inf)
    assert pull.said() == [MERGED_TEXT] * (failures + 1) and naps == [2] * failures
    assert pull.log.count("merge") == 1 and pull.methods()[-1] == "editMessageReplyMarkup"
    assert pull.lines("merge_reply") == []


def test_a_broken_configuration_is_answered_and_merges_nothing(pull, monkeypatch):
    monkeypatch.setattr(gateway, "merge_candidates", lambda now: json.loads("{chữ-của-lỗi"))
    before = pull.record()
    pull.press()
    assert pull.methods() == ["answerCallbackQuery", "sendMessage"] and pull.record() == before     # nút còn nguyên
    assert pull.said() == ["PR #7 của n: máy gặp lỗi khi xử lý lần bấm này, lần bấm này không gộp gì. Bấm lại sau."]
    assert [(a["result"], a["cause"], e) for a, _, e in pull.lines("merge@telegram")] == [
        ("error", "JSONDecodeError", "error")]


@pytest.mark.parametrize("kind", ["m", "x"])
@pytest.mark.parametrize("left", [None, "{hỏng"])
def test_an_error_without_a_record_is_still_answered(pull, monkeypatch, kind, left):
    """Bản ghi đã mất hay hỏng, và việc của nút cũng hỏng: Linh vẫn phải có câu trả lời."""
    def broken(*a, **kw):
        raise OSError("hỏng")
    path = gateway.MERGES / f"{pull.ref}.json"
    path.unlink() if left is None else path.write_text(left)
    monkeypatch.setattr(merge, "press" if kind == "m" else "decline", broken)
    pull.press(kind)
    assert pull.said() == ["PR này: máy gặp lỗi khi xử lý lần bấm này, lần bấm này không gộp gì. Bấm lại sau."]


def test_a_full_disk_does_not_hide_a_merge(pull, monkeypatch):
    """Đã gộp rồi mới hỏng cả bản ghi lẫn stderr: Linh phải đọc "Đã gộp", không phải "không gộp gì"."""
    real = merge._save

    def save(root, rec, now, **fields):
        if fields["state"] == "merged":
            raise OSError("đĩa đầy")
        return real(root, rec, now, **fields)
    monkeypatch.setattr(merge, "_save", save)
    monkeypatch.setattr(sys, "stderr", Closed())
    pull.press()
    assert pull.log.count("merge") == 1 and pull.said() == [MERGED_TEXT] and pull.methods() == STEPS


@pytest.mark.parametrize("down", STEPS)
def test_a_failed_telegram_call_with_a_closed_stderr_does_not_stop_the_press(pull, monkeypatch, down):
    pull.down = (down,)
    monkeypatch.setattr(sys, "stderr", Closed())
    pull.press()
    assert pull.log.count("merge") == 1 and pull.record()["state"] == "merged" and pull.methods() == AFTER[down]


@pytest.mark.parametrize("asleep, merged", [(120, True), (121, False)])
def test_a_sleep_while_answering_makes_the_press_stale(pull, asleep, merged):
    """Máy ngủ giữa lúc trả lời lần bấm và lúc bắt đầu làm: thức dậy thì không gộp nữa."""
    def bot(token, method, body, *, timeout):
        pull.boot += asleep if method == "answerCallbackQuery" else 0
        return pull.bot(token, method, body, timeout=timeout)
    approver.handle(press(pull.ref, "m"), CONF, api=bot, until=pull.boot + 120)
    assert ("merge" in pull.log) is merged and pull.said() == [MERGED_TEXT if merged else NOT_HEARD]
    if not merged:
        assert "find" not in pull.log and pull.methods() == ["answerCallbackQuery", "sendMessage"]     # nút còn nguyên
        assert pull.record()["state"] == "offered"


def test_a_merge_press_without_a_deadline_is_stale(pull):
    """Người gọi quên đưa hạn thì không gộp."""
    approver.handle(press(pull.ref, "m"), CONF, api=pull.bot)
    assert pull.said() == [NOT_HEARD] and pull.record()["state"] == "offered" and "read" not in pull.log


WHERE = [({"state": "merged", "merged_sha": MERGE_SHA}, "đã gộp.", "already"),
         ({"state": "closed", "merged_sha": MERGE_SHA}, "đã gộp trên GitHub.", "already"),
         ({"state": "declined"}, "bạn đã chọn không gộp.", "gone"),
         ({"state": "merging", "merging_at": 1.0}, "đang có một lần bấm Gộp trước chưa xong.", "busy")]


@pytest.mark.parametrize("fields, said, result", WHERE)
def test_an_error_on_a_settled_pull_request_says_where_it_is(pull, monkeypatch, fields, said, result):
    """Máy gặp lỗi lúc xử lần bấm mà PR đã gộp rồi: "không gộp gì" sẽ bị đọc là PR chưa gộp."""
    monkeypatch.setattr(gateway, "merge_candidates", lambda now: json.loads("{chữ-của-lỗi"))
    with runs.lock(gateway.MERGES):
        runs._write(gateway.MERGES / f"{pull.ref}.json", rec := pull.record() | fields)
    pull.press()
    assert said in pull.said()[0] and "máy gặp lỗi" not in pull.said()[0] and pull.record() == rec
    assert ("editMessageReplyMarkup" in pull.methods()) is (result != "busy")
    assert [(a["result"], a["cause"]) for a, _, _ in pull.lines("merge@telegram")] == [(result, "JSONDecodeError")]


@pytest.mark.parametrize("fields, said, result", WHERE)
def test_a_stale_press_says_where_the_pull_request_already_is(pull, fields, said, result):
    """Approver chết giữa lúc gộp và lúc báo, Telegram giao lại lần bấm sau khi bật lại: không mời bấm lại một PR đã
    gộp. Vẫn không gộp gì và không đổi bản ghi."""
    with runs.lock(gateway.MERGES):
        rec = pull.record() | fields
        runs._write(gateway.MERGES / f"{pull.ref}.json", rec)
    pull.press(until=-math.inf)
    toast, sent = pull.log[0][1], pull.log[1][1]
    assert toast["text"] == sent["text"] and said in sent["text"] and "PR #7 của n" in sent["text"]
    assert toast["show_alert"] is True and NOT_HEARD not in sent["text"]
    assert not {"find", "read", "merge"} & {x for x in pull.log if isinstance(x, str)} and pull.record() == rec
    assert [a["result"] for a, _, _ in pull.lines("merge@telegram")] == [result]
    assert ("editMessageReplyMarkup" in pull.methods()) is (result != "busy")


def test_a_press_delivered_again_after_a_restart_reports_the_merge(pull):
    """Ruling F1 d, cả đường: gộp xong, chết trước khi báo, giao lại; đúng một lần gộp."""
    pull.press()
    pull.log.clear()
    pull.press(until=-math.inf)
    assert pull.said() == ["PR #7 của n: đã gộp."] and "merge" not in pull.log


@pytest.mark.parametrize("fields", [{"state": "waiting"}, {"state": "offered"}, {"state": "closed"}])
def test_a_stale_press_that_can_still_merge_asks_to_press_again(pull, fields):
    with runs.lock(gateway.MERGES):
        runs._write(gateway.MERGES / f"{pull.ref}.json", rec := pull.record() | fields)
    pull.press(until=-math.inf)
    assert pull.log[0][1]["text"] == NOT_HEARD and pull.said() == [NOT_HEARD] and pull.record() == rec


def test_a_stale_press_is_answered_when_the_record_cannot_be_read(pull, monkeypatch):
    monkeypatch.setattr(merge, "load", lambda *a: (_ for _ in ()).throw(OSError("/đường/dẫn")))
    pull.press(until=-math.inf)
    assert pull.log[0][1]["text"] == f"PR này: {LATE}" and pull.said() == [f"PR này: {LATE}"]


@pytest.mark.parametrize("fields, said, result", [*WHERE, ({"state": "offered"}, "quá muộn", "stale")])
@pytest.mark.parametrize("name", ["chalicelab-market-lake", "r" * 100, "r" * 300])      # 100: tên dài nhất GitHub cho
def test_the_stale_answer_fits_the_popup(pull, name, fields, said, result):
    """Quá 200 ký tự thì Telegram từ chối cả câu trả lời; tin gửi kèm vẫn đủ chữ."""
    c = cand_(name=name)
    merge.tick([c], root=gateway.MERGES, now=1.0, offer=lambda r, t: True, say=lambda t: True)
    with runs.lock(gateway.MERGES):
        runs._write(gateway.MERGES / f"{c['ref']}.json", merge.load(gateway.MERGES, c["ref"]) | fields)
    pull.log.clear()
    approver.handle(press(c["ref"], "m"), CONF, api=pull.bot)
    toast, sent = pull.log[0][1]["text"], pull.said()[0]
    assert telegram._units(toast) <= 200 and said in sent
    assert (toast == sent) is (telegram._units(sent) <= 200) is (len(name) < 100 or len(name) == 100 and result in (
        "already", "gone"))


def test_a_sleep_while_answering_does_not_stop_a_decline(pull):
    def bot(token, method, body, *, timeout):
        pull.boot += 9999
        return pull.bot(token, method, body, timeout=timeout)
    approver.handle(press(pull.ref, "x"), CONF, api=bot)
    assert pull.record()["state"] == "declined"


def test_a_failed_audit_line_does_not_hide_the_outcome(pull, monkeypatch):
    monkeypatch.setattr(gateway, "_audit", lambda *a: (_ for _ in ()).throw(OSError("x")))
    with pytest.raises(OSError):                              # `main` in tên lớp rồi đi tiếp
        pull.press()
    assert pull.said() == [MERGED_TEXT]


@pytest.mark.parametrize("change", ["bỏ khoá merge", "run bị dọn", "run mới hơn", "hạ mức"])
def test_press_without_a_candidate(merge_run, state, monkeypatch, change):
    """Cấu hình và sổ run được đọc lại ngay lúc bấm, bằng đúng hàm thật; không còn ứng viên thì không gọi GitHub."""
    m, now = merge_run, merge_run.hs.clock.now
    monkeypatch.setattr(merge, "read", lambda cand, *, gh=None: GONE | {"pr": None})
    cands = gateway.merge_candidates(now)
    ref = next(c["ref"] for c in cands if c["repo"] == TRADING)
    merge.tick(cands, root=gateway.MERGES, now=now, offer=lambda r, t: True, say=lambda t: True)
    monkeypatch.setattr(merge, "read", lambda *a, **kw: pytest.fail("đã gọi GitHub"))
    monkeypatch.setattr(merge, "merge_pr", lambda *a, **kw: pytest.fail("đã gọi API gộp"))
    if change == "bỏ khoá merge":
        m.cfg["repos"][TRADING].pop("merge")
        set_workspaces(state, cl=m.cfg)
    elif change == "hạ mức":
        set_workspaces(state, cl=m.cfg | {"max_deliver": "pr"})
    elif change == "run bị dọn":
        monkeypatch.setattr("builtins.input", lambda q: "xoa")
        m.hs.clock.now += 86400
        assert gateway._human(["clean", m.id]) == 0
    else:
        runs.book_write(gateway.BOOK, "r2", workspace="cl", inputs=m.entry["inputs"], chain=m.id, now=now,
                        host=m.entry["host"])
    before, bot = merge.load(gateway.MERGES, ref), Bot()
    assert (before is None) is (change == "run bị dọn")
    approver.handle(press(ref, "m"), CONF, api=bot, until=math.inf)
    assert bot.methods() == STEPS and "không còn hiệu lực" in bot.body("sendMessage")["text"]
    assert merge.load(gateway.MERGES, ref) == before
    assert [r["args"]["result"] for r in audit() if r["tool"] == "merge@telegram"] == ["gone"]


# ---------------------------------------------------------------- lần bấm cũ: chỉ nút Gộp không được thực hiện muộn

def listen(pull, *steps):
    """Chạy `main` với kịch bản getUpdates: mỗi bước là (số giây trôi qua, danh sách update hay lỗi). Trả các `timeout`
    đã xin. `sleep` cũng làm đồng hồ chạy."""
    todo, waits = list(steps), []

    def api(token, method, body, *, timeout):
        if method != "getUpdates":
            return pull.bot(token, method, body, timeout=timeout)
        waits.append(body["timeout"])
        if not todo:
            raise KeyboardInterrupt
        seconds, step = todo.pop(0)
        pull.boot += seconds
        if isinstance(step, Exception):
            raise step
        return step
    assert approver.main(api=api, sleep=lambda s: setattr(pull, "boot", pull.boot + s)) == 0
    return waits


DOWN = telegram.TelegramError("getUpdates: URLError")
# một trang đầy của Telegram: còn update cũ hơn lần hỏi này đang chờ
FULL = [{"update_id": 0, "message": {"message_id": 1, "from": {"id": 7}, "text": "x"}}] * 100


@pytest.mark.parametrize("before, seconds, merged", [
    ([], 0, False),                                           # lần nhận đầu tiên sau khi khởi động
    ([(0, DOWN)], 0, False),                                  # các lần hỏng trước đó không tính là đã nghe
    ([(0, [])], 50, True), ([(0, [])], 120, True), ([(0, [])], 121, False),
    ([(0, []), (50, []), (50, []), (50, [])], 50, True),      # nghe đều thì chạy lâu tới đâu cũng được
    ([(0, []), (50, DOWN)], 60, True), ([(0, []), (60, DOWN), (30, DOWN)], 25, False),      # mất mạng, kể cả lúc chờ
    ([(0, []), (10800, DOWN)], 1, False),                     # máy ngủ ba giờ
    ([(0, []), (50, [])], 0, True), ([(0, []), (50, [])], 1, True),
    # Telegram trả lời lúc 50 giây, máy ngủ nên đọc câu trả lời muộn: chưa nghe gì từ lúc đó
    ([(0, []), (60, [])], 0, True), ([(0, []), (61, [])], 0, False), ([(0, []), (600, [])], 0, False),
    ([(0, FULL)], 0, False), ([(0, FULL), (0, FULL)], 0, False), ([(0, []), (0, FULL)], 0, False),
    ([(0, FULL[:99])], 0, True), ([(0, FULL), (0, [])], 50, True),
    # lần hỏi xin chờ ngắn hơn thì hạn của câu trả lời cũng ngắn hơn: thời gian đã xin, cộng 10 giây
    ([(10, [])], 0, True), ([(11, [])], 0, False),
    ([(0, []), (60, DOWN), (55, [])], 0, True), ([(0, []), (60, DOWN), (56, [])], 0, False),
    # câu trả lời không phải danh sách không nói hàng chờ đang rỗng: như một lần hỏi hỏng
    ([(0, {})], 0, False), ([(0, None), (0, "x")], 0, False), ([(0, []), (50, {}), (50, None)], 20, False),
    ([(0, []), (50, {})], 60, True)])
def test_press_after_a_gap_is_not_executed(enrolled, pull, before, seconds, merged):
    record = pull.record()
    listen(pull, *before, (seconds, [press(pull.ref, "m")]))
    assert ("merge" in pull.log) is merged
    if not merged:
        assert pull.log == [                                  # nút còn nguyên, không đọc gì
            ("answerCallbackQuery", {"callback_query_id": "cbq-1", "text": NOT_HEARD, "show_alert": True}),
            ("sendMessage", {"chat_id": 4242, "text": NOT_HEARD})]
        assert pull.record() == record
        assert [(a, e) for a, _, e in pull.lines("merge@telegram")] == [
            ({"ref": pull.ref, "run_id": "r", "repo": "quant", "number": 7, "result": "stale"}, "stale")]


def test_pressing_again_after_a_stale_press_merges(enrolled, pull):
    listen(pull, (0, [press(pull.ref, "m")]), (20, [press(pull.ref, "m", uid=2)]))
    assert pull.log.count("merge") == 1 and pull.said() == [NOT_HEARD, MERGED_TEXT]


def test_old_presses_of_the_other_buttons_still_work(enrolled, state, pull):
    plans(state)
    one = start()["plan_ref"]
    listen(pull, (0, [press(one, "a"), press(pull.ref, "x", uid=2)]))
    assert waiting(one)["approved_at"] is not None and pull.record()["state"] == "declined"
    two = gateway.start_workflow(workspace="demo", objective="y", criteria="y")["plan_ref"]
    listen(pull, (0, []), (9999, [press(two, "d")]))
    assert runs.pending_load(gateway.PENDING, two, gateway._now()) is None


def test_first_poll_does_not_wait(enrolled, pull):
    """Lần đầu chỉ để lấy các lần bấm dồn lại: chờ 50 giây ở đó là coi lần bấm mới tới trong lúc chờ là cũ."""
    assert listen(pull, (0, []), (50, []), (50, [])) == [0, 50, 50, 50]


def test_after_a_late_answer_the_next_poll_does_not_wait_and_the_one_after_does(enrolled, pull):
    """Câu trả lời tới muộn không nói hàng chờ đang rỗng: hỏi lại ngay một lần, rồi chờ như thường, không hỏi dồn."""
    assert listen(pull, (0, []), (61, []), (1, []), (50, [])) == [0, 50, 0, 50, 50]
    assert listen(pull, (11, []), (1, []), (50, [])) == [0, 0, 50, 50]


def test_a_slow_press_does_not_make_the_next_one_stale(enrolled, pull):
    """Xử một lần bấm mất 75 giây: lần hỏi sau chờ ngắn lại để một lần bấm trong lúc chờ vẫn được tính là mới."""
    pull.slow, pull.facts = 75, facts_(codex="findings")
    waits = listen(pull, (0, []), (10, [press(pull.ref, "m")]), (45, [press(pull.ref, "m", uid=2)]))
    assert waits[2] == 120 - 10 - 75 and pull.log.count("read") == 2 and NOT_HEARD not in pull.said()


def test_after_a_long_gap_the_next_poll_does_not_wait(enrolled, pull):
    waits = listen(pull, (0, []), (300, DOWN), (0, []), (50, [press(pull.ref, "m")]))
    assert waits == [0, 50, 0, 50, 50] and "merge" in pull.log


def test_a_press_queued_behind_a_sleep_in_the_same_batch_is_stale(enrolled, pull):
    """Hai lần bấm về cùng một lượt, máy ngủ lúc đang xử lần đầu: lần thứ hai đã cũ khi tới lượt nó."""
    pull.slow, pull.facts = 9999, facts_(codex="findings")
    listen(pull, (0, []), (10, [press(pull.ref, "m"), press(pull.ref, "m", uid=2)]))
    assert pull.log.count("read") == 1 and pull.said()[-1] == NOT_HEARD


@pytest.mark.parametrize("asleep, merged", [(70, True), (71, False)])
def test_one_deadline_counts_from_the_last_time_the_queue_was_empty(enrolled, pull, monkeypatch, asleep, merged):
    """Chờ 50 giây rồi trả lời lâu: hai khoảng chung một hạn 120 giây, không phải mỗi khoảng một hạn."""
    real = pull.bot

    def bot(token, method, body, *, timeout):
        pull.boot += asleep if method == "answerCallbackQuery" else 0
        return real(token, method, body, timeout=timeout)
    pull.bot = bot
    listen(pull, (0, []), (50, [press(pull.ref, "m")]))
    assert ("merge" in pull.log) is merged and pull.said() == [MERGED_TEXT if merged else NOT_HEARD]


def test_a_strange_answer_is_not_asked_again_at_once(enrolled, pull, capsys):
    """Không phải danh sách: chờ như sau một lỗi mạng, không hỏi dồn Telegram."""
    before = pull.boot
    assert listen(pull, (0, {}), (0, {})) == [0, 0, 0] and pull.boot - before == 2 * approver.RETRY


def test_the_clock_of_presses_counts_machine_sleep(monkeypatch):
    asked = []
    monkeypatch.setattr(approver.time, "clock_gettime", lambda which: asked.append(which) or 5.0)
    assert approver._boot() == 5.0 and asked == [approver.time.CLOCK_BOOTTIME]
