"""approver: lần bấm Duyệt/Từ chối trong Telegram làm đúng việc của lệnh duyệt ở terminal, chỉ cho tài khoản và
cuộc trò chuyện đã ghi danh; mọi update khác bị bỏ, sổ chỉ ghi mã người gửi và loại update. Không gọi mạng thật."""
import importlib
import json
import os
import re
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest

from agent_bridge import approver, cao, gateway, merge, runs, telegram
from test_gateway import PLAN_ID, audit, clock, plans, start, state, waiting  # noqa: F401 (clock, state là fixture)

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


@pytest.mark.parametrize("data", ["a:../x", "x:abc", "a:", "A:{ref}", "a:{ref}\n", "a: {ref}", "a:{ref}:x",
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
    monkeypatch.setattr(approver, "handle", lambda u, conf, *, api: handled.append((u, conf)))
    assert approver.main(api=api, sleep=slept.append) == 0
    assert handled == [(upd, CONF)] and slept == [5]
    assert [m for m, _, _ in api.calls] == ["getUpdates"] * 3 and all(t == 60 for _, _, t in api.calls)
    bodies = [b for _, b, _ in api.calls]
    assert all(b["timeout"] == 50 and b["allowed_updates"] == ["callback_query", "message"] for b in bodies)
    assert "offset" not in bodies[0] and "offset" not in bodies[1] and bodies[2]["offset"] == 701
    err = capsys.readouterr().err
    assert "TelegramError" in err and "409" not in err and TOKEN not in err


def test_main_goes_on_after_a_handle_error(enrolled, monkeypatch, capsys):
    one, two = press("a" * 16, uid=10), press("b" * 16, uid=11)
    api = script([one, two], [], KeyboardInterrupt())
    handled = []

    def handle(u, conf, *, api):
        handled.append(u["update_id"])
        if u is one:
            raise RuntimeError("chữ-của-lỗi")
    monkeypatch.setattr(approver, "handle", handle)
    assert approver.main(api=api, sleep=lambda s: None) == 0
    assert handled == [10, 11] and api.calls[1][1]["offset"] == 12 and api.calls[2][1]["offset"] == 12
    err = capsys.readouterr().err
    assert "RuntimeError" in err and "chữ-của-lỗi" not in err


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
    class Closed:
        def write(self, text):
            raise ValueError("I/O operation on closed file")
        flush = write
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
