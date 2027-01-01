"""Không test nào đọc tệp ghi danh Telegram thật của máy: telegram.CONF nằm dưới STATE thật (gắn lúc import), nên một
máy đã ghi danh sẽ gửi tin thật mỗi lần test lập kế hoạch. Test cần ghi danh tự đặt CONF của mình."""
import pytest

from agent_bridge import approver, cao, finalize, gateway, hostexec, registry, telegram


@pytest.fixture(autouse=True)
def _no_real_telegram(tmp_path, monkeypatch):
    monkeypatch.setattr(telegram, "CONF", tmp_path / "no-telegram.json")  # không tạo gì: load() trả None


@pytest.fixture(autouse=True)
def _never_sweep_a_real_cgroup(tmp_path, monkeypatch):
    """Bộ test có thể chạy bên trong một unit `agent-bridge-exec@` (lệnh kiểm, Bash của người làm): không test nào
    được đọc cgroup thật của mình hay coi mình là cổng. Test cgroup tự đặt cây giả của nó."""
    monkeypatch.setattr(hostexec, "SELF_CGROUP", tmp_path / "no-self-cgroup", raising=False)
    monkeypatch.setattr(hostexec, "_GATE", False, raising=False)


@pytest.fixture(autouse=True)
def _never_reach_the_real_bridge(tmp_path, monkeypatch):
    """Không test nào nói với CAO thật hay chạm sổ, tệp chờ duyệt, kết quả của máy (mặc định nằm dưới STATE thật):
    một lời gọi CAO chưa được giả thì gặp socket không có. Test tự đặt các đường dẫn của nó sau fixture này."""
    monkeypatch.setattr(cao, "SOCK", tmp_path / "no-cao" / "cao.sock")
    for name in ("BOOK", "PENDING", "MERGES", "RESULTS", "AUDIT", "REGISTRY", "LOADED", "EXEC_SOCK", "CONFIG"):
        monkeypatch.setattr(gateway, name, tmp_path / "no-real-state" / name.lower())


@pytest.fixture(autouse=True)
def _never_clone_from_github(tmp_path, monkeypatch):
    """register_workspace hỏi và tải từ `registry.url_of`: mặc định trỏ tới một repo không có. Test tự đặt repo bare."""
    monkeypatch.setattr(registry, "url_of", lambda repository: str(tmp_path / "no-github" / repository))


@pytest.fixture(autouse=True)
def _never_call_the_real_gh(tmp_path, monkeypatch):
    """Không test nào gọi `gh` thật (mạng, tài khoản của Linh): finalize.GH trỏ tới tệp không có, nên lời gọi GitHub
    lúc chốt thành `checked: false`. Test GitHub tự đặt một `gh` giả."""
    monkeypatch.setattr(finalize, "GH", str(tmp_path / "no-gh" / "gh"))


@pytest.fixture(autouse=True)
def _never_write_the_real_ledger(tmp_path, monkeypatch):
    """Sổ lệnh (Task 15) nằm dưới STATE thật: mọi test ghi và đọc nó dưới tmp_path."""
    from agent_bridge import ledger
    monkeypatch.setattr(ledger, "COMMANDS", tmp_path / "no-real-state" / "commands")


@pytest.fixture(autouse=True)
def _never_start_the_real_watch(monkeypatch):
    """`approver.main` bật một luồng xem lại PR. Test của `main` không chạy luồng thật; test của luồng tự gọi hàm gốc
    (`test_approver.WATCH`)."""
    monkeypatch.setattr(approver, "watch", lambda stop: None)
