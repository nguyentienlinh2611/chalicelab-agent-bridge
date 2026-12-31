"""deploy/check_options.py: chọn workspace để đo Claude."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "deploy"))
import check_options  # noqa: E402


def test_probe_workspace_is_the_first_box_workspace():   # "chalicelab" (host) đứng trước "poc1" theo tên
    assert check_options.probe_workspace({"chalicelab": {"mode": "host"}, "poc1": {}}) == "poc1"
    assert check_options.probe_workspace({"a": {"mode": "host"}}) == ""
    assert check_options.probe_workspace({}) == "" and check_options.probe_workspace(None) == ""


def run_main(tmp_path, monkeypatch, capsys, workspaces):
    """main() với run_options chỉ có một model người làm; STATE tạm, gateway.json thật là `workspaces` (None: không có tệp)."""
    cfg = {"run_options": {"executor": {"models": ["m1"], "efforts": []}}}
    (tmp_path / "opts.json").write_text(json.dumps(cfg))
    if workspaces is not None:
        (tmp_path / "gateway.json").write_text(json.dumps({"workspaces": workspaces}))
    monkeypatch.setattr(check_options, "STATE", tmp_path)
    monkeypatch.setattr(sys, "argv", ["check_options", "--config", str(tmp_path / "opts.json")])
    code = check_options.main()
    return code, capsys.readouterr().out


def test_claude_cases_fail_not_vanish_without_a_box_workspace(tmp_path, monkeypatch, capsys):
    code, out = run_main(tmp_path, monkeypatch, capsys, {"cl": {"mode": "host"}})
    assert code == 1 and "TRƯỢT" in out and "không có workspace chế độ box" in out


def test_claude_cases_fail_when_gateway_json_is_unreadable(tmp_path, monkeypatch, capsys):
    code, out = run_main(tmp_path, monkeypatch, capsys, None)
    assert code == 1 and "TRƯỢT" in out and "không đọc được" in out


def reviewer_main(tmp_path, monkeypatch, capsys, block, models):
    (tmp_path / "gateway.json").write_text(json.dumps({"workspaces": {}, "run_options": {"reviewer": block}}))
    (tmp_path / "home/.codex").mkdir(parents=True)
    (tmp_path / "home/.codex/models_cache.json").write_text(json.dumps({"models": [
        {"slug": s, "visibility": "list", "supported_reasoning_levels": [{"effort": e} for e in efforts]}
        for s, efforts in models.items()]}))
    monkeypatch.setattr(check_options, "STATE", tmp_path)
    monkeypatch.setattr(sys, "argv", ["check_options", "--config", str(tmp_path / "gateway.json")])
    return check_options.main(), [line for line in capsys.readouterr().out.splitlines() if line.startswith("reviewer")]


def test_reviewer_pairs_are_checked_per_model(tmp_path, monkeypatch, capsys):
    block = {"model_efforts": {"gpt-6-astra": ["high", "ultra"], "gpt-6-luna": ["high"]}}
    code, rows = reviewer_main(tmp_path, monkeypatch, capsys, block, {"gpt-6-astra": ["high", "ultra"], "gpt-6-luna": ["low"]})
    assert code == 1 and len(rows) == 5
    assert [r for r in rows if "ultra" in r] == [r for r in rows if "gpt-6-astra" in r and "ultra" in r and "ĐẠT" in r]
    assert [r for r in rows if "TRƯỢT" in r] == [r for r in rows if "gpt-6-luna" in r and "high" in r]


def test_an_unconfirmed_slug_fails_the_check_and_does_not_vanish(tmp_path, monkeypatch, capsys):
    code, rows = reviewer_main(tmp_path, monkeypatch, capsys, {"models": ["gpt-6-nova"], "efforts": ["high"]},
                               {"gpt-6-nova": ["high"]})
    assert code == 1 and rows == []
