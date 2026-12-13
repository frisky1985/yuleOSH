# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""九章视图与 9×9 步位预算（九九归一）回归。"""

from yuleosh.pipeline.chapters import (
    CHAPTER_LIMIT,
    STEP_BUDGET,
    budget,
    build_chapters,
    chapter_of,
    validate_chapters,
)
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS


def _keys() -> list[str]:
    return [entry[0] for entry in PIPELINE_STEPS]


def test_nine_chapters_cover_pipeline():
    keys = _keys()
    chapters = build_chapters(keys)
    assert len(chapters) == 9
    assert [s for chapter in chapters for s in chapter["steps"]] == keys


def test_each_chapter_within_nine_steps():
    chapters = build_chapters(_keys())
    assert all(len(chapter["steps"]) <= CHAPTER_LIMIT for chapter in chapters)


def test_budget_has_room():
    info = budget(_keys())
    assert info["used"] <= STEP_BUDGET
    assert info["reserved"] == STEP_BUDGET - info["used"]
    assert info["used"] == len(PIPELINE_STEPS)


def test_contract_holds():
    assert validate_chapters(_keys()) == []


def test_chapter_lookup():
    keys = _keys()
    assert chapter_of("sys-requirements", keys)["name"] == "立基"
    assert chapter_of("final-report", keys)["name"] == "归一"
    assert chapter_of("not-a-step", keys) is None


def test_step_budget_is_enforced():
    keys = _keys()
    over = keys + [f"extra-{i}" for i in range(STEP_BUDGET - len(keys) + 1)]
    assert any("budget exceeded" in v for v in validate_chapters(over))


def test_chapter_step_limit_is_enforced():
    keys = _keys()
    oversized = (("超大章", keys[0], keys[9]),)
    assert any("exceeds limit" in v for v in validate_chapters(keys, ranges=oversized))
