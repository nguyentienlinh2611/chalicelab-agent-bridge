"""Luật dùng chung của tham số run: thứ gì không đúng dạng thì coi như không được phép."""
from pathlib import Path

import pytest

from agent_bridge import options

EMPTY = {"executor": {"models": [], "efforts": []}, "reviewer": {"models": [], "efforts": []}}


def test_allowed_keeps_only_well_formed_values():
    raw = {"executor": {"models": ["sonnet", "opus", "bad model", 7, "x" * 65], "efforts": ["medium", "ultra", "High"]},
           "reviewer": {"models": ["gpt-6-astra"], "efforts": ["xhigh", "ultra"]}, "other": {"models": ["x"]}}
    assert options.allowed(raw) == {"executor": {"models": ["sonnet", "opus"], "efforts": ["medium"]},
                                    "reviewer": {"models": ["gpt-6-astra"], "efforts": ["xhigh", "ultra"]}}


@pytest.mark.parametrize("bad", [None, "everything", [], 3, {"executor": "sonnet"}, {"executor": {"models": "sonnet"}},
                                 {"reviewer": {"efforts": {"high": True}}}])
def test_allowed_treats_a_malformed_block_as_nothing_allowed(bad):
    assert options.allowed(bad) == EMPTY


def test_worst_case_matches_the_spec_formula():
    assert options.worst_case_seconds(3, 900) == 7740   # ví dụ trong spec: khoảng 129 phút
    assert options.worst_case_seconds(1, 120) == 900


PROFILES = Path(__file__).parents[1] / "deploy/box/profiles"


def test_variants_differ_from_base_only_by_name_and_effort(tmp_path):
    (tmp_path / "claude_executor_bogus.md").write_text("cũ")          # biến thể của một mức đã bỏ
    names = options.write_variants(PROFILES, tmp_path)
    assert sorted(names) == sorted(p.stem for p in tmp_path.glob("*.md")) and len(names) == 11
    for role, base in options.BASE.items():
        base_lines = (PROFILES / f"{base}.md").read_text().splitlines()
        key, field = options.EFFORT_FIELD[role]
        for effort in options.EFFORTS[role]:
            name = options.variant_name(role, effort)
            assert name == f"{base}_{effort}"
            lines = (tmp_path / f"{name}.md").read_text().splitlines()
            i = lines.index(f"{key}:")
            assert lines[i + 1] == f"  {field}: {effort}" and lines[i + 2] == "---" and lines.index("---", 1) == i + 2
            restored = [f"name: {base}" if x == f"name: {name}" else x for x in lines[:i] + lines[i + 2:]]
            assert restored == base_lines                               # công cụ, quyền, codexProfile, lời dặn: y nguyên


def test_variant_refuses_a_base_that_already_sets_the_field():
    base = (PROFILES / "claude_executor.md").read_text()
    with pytest.raises(ValueError):
        options.variant_text(base.replace("permissionMode:", "claudeConfig:\n  effort: low\npermissionMode:"), "executor", "high")
    with pytest.raises(ValueError):
        options.variant_text(base, "executor", "ultra")                 # mức không có ở vai này
    with pytest.raises(ValueError):
        options.variant_text(base.replace("name: claude_executor", "name: khac"), "executor", "high")
