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
