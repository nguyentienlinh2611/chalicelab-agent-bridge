"""Không test nào đọc tệp ghi danh Telegram thật của máy: telegram.CONF nằm dưới STATE thật (gắn lúc import), nên một
máy đã ghi danh sẽ gửi tin thật mỗi lần test lập kế hoạch. Test cần ghi danh tự đặt CONF của mình."""
import pytest

from agent_bridge import telegram


@pytest.fixture(autouse=True)
def _no_real_telegram(tmp_path, monkeypatch):
    monkeypatch.setattr(telegram, "CONF", tmp_path / "no-telegram.json")  # không tạo gì: load() trả None
