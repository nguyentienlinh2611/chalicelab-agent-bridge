"""Không test nào đọc tệp ghi danh Telegram thật của máy: telegram.CONF nằm dưới STATE thật (gắn lúc import), nên một
máy đã ghi danh sẽ gửi tin thật mỗi lần test lập kế hoạch. Test cần ghi danh tự đặt CONF của mình."""
import pytest

from agent_bridge import hostexec, telegram


@pytest.fixture(autouse=True)
def _no_real_telegram(tmp_path, monkeypatch):
    monkeypatch.setattr(telegram, "CONF", tmp_path / "no-telegram.json")  # không tạo gì: load() trả None


@pytest.fixture(autouse=True)
def _never_sweep_a_real_cgroup(tmp_path, monkeypatch):
    """Bộ test có thể chạy bên trong một unit `agent-bridge-exec@` (lệnh kiểm, Bash của người làm): không test nào
    được đọc cgroup thật của mình hay coi mình là cổng. Test cgroup tự đặt cây giả của nó."""
    monkeypatch.setattr(hostexec, "SELF_CGROUP", tmp_path / "no-self-cgroup", raising=False)
    monkeypatch.setattr(hostexec, "_GATE", False, raising=False)
