"""deploy/check_options.py: chọn workspace để đo Claude."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "deploy"))
import check_options  # noqa: E402


def test_probe_workspace_is_the_first_box_workspace():   # "chalicelab" (host) đứng trước "poc1" theo tên
    assert check_options.probe_workspace({"chalicelab": {"mode": "host"}, "poc1": {}}) == "poc1"
    assert check_options.probe_workspace({"a": {"mode": "host"}}) == ""
    assert check_options.probe_workspace({}) == "" and check_options.probe_workspace(None) == ""
