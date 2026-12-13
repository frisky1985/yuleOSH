# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""流水线九章 —— 9×9 步位预算（2026-12-13）。

取意「九九归一」：九章共 81 个步位，当前执行层 69 步，余 12 位作为后续
能力预留。任何扩张都必须先通过 :func:`validate_chapters`，不得无声突破。

九章是**导航与预算视图**，不改变执行顺序与 Gate 契约：

- 章内步骤按 ``PIPELINE_STEPS`` 顺序连续排列；
- 每章不超过 9 步（9×9 之数）；
- 第九章「归一」以 ``final-report`` 收束。

设计边界：不为凑满 81 而制造步骤。步位是上限，不是指标；空位比假步骤
更有价值。
"""

from __future__ import annotations

#: 九章步位总预算（9×9）。
STEP_BUDGET = 81

#: 单章步数上限。
CHAPTER_LIMIT = 9

#: (章名, 起始 step_key, 结束 step_key) —— 闭区间，顺序即执行顺序。
CHAPTER_RANGES: tuple[tuple[str, str, str], ...] = (
    ("立基", "sys-requirements", "super-analysis"),
    ("明需", "prd", "internal-code-review"),
    ("谋测", "claude-review", "c-unit-test"),
    ("集成", "code-review", "fault-injection"),
    ("守门", "merge-gate", "pim3-improvement"),
    ("拓域", "hwe1-requirements", "mle4-evaluation"),
    ("治事", "sup1-quality", "man4-quality"),
    ("供方", "acq1-preparation", "sup4-joint-review"),
    ("归一", "sup5-audit", "final-report"),
)


def build_chapters(step_keys: list[str]) -> list[dict]:
    """按 :data:`CHAPTER_RANGES` 把有序步骤切成九章。

    Returns
    -------
    list[dict]
        ``[{"index": 1, "name": "立基", "steps": [...]}, ...]``
    """
    position = {key: i for i, key in enumerate(step_keys)}
    chapters: list[dict] = []
    for index, (name, first, last) in enumerate(CHAPTER_RANGES, start=1):
        if first not in position or last not in position:
            missing = first if first not in position else last
            raise ValueError(f"chapter {name}: unknown step key {missing}")
        start, end = position[first], position[last]
        if start > end:
            raise ValueError(f"chapter {name}: {first} appears after {last}")
        chapters.append({
            "index": index,
            "name": name,
            "steps": list(step_keys[start:end + 1]),
        })
    return chapters


def chapter_of(step_key: str, step_keys: list[str]) -> dict | None:
    """返回步骤所属的章；未知步骤返回 ``None``。"""
    for chapter in build_chapters(step_keys):
        if step_key in chapter["steps"]:
            return chapter
    return None


def validate_chapters(step_keys: list[str],
                      ranges: tuple[tuple[str, str, str], ...] | None = None
                      ) -> list[str]:
    """校验九章视图：章数、连续性、全覆盖、单章上限与总预算。

    Returns
    -------
    list[str]
        Contract violations; empty means the nine-chapter contract holds.
    """
    ranges = CHAPTER_RANGES if ranges is None else ranges
    violations: list[str] = []
    position = {key: i for i, key in enumerate(step_keys)}

    if len(ranges) != CHAPTER_LIMIT:
        violations.append(f"expected {CHAPTER_LIMIT} chapters, got {len(ranges)}")
    if len(step_keys) > STEP_BUDGET:
        violations.append(
            f"step budget exceeded: {len(step_keys)} > {STEP_BUDGET}"
        )

    expected_start = 0
    for name, first, last in ranges:
        if first not in position or last not in position:
            missing = first if first not in position else last
            violations.append(f"chapter {name}: unknown step key {missing}")
            continue
        start, end = position[first], position[last]
        if start > end:
            violations.append(f"chapter {name}: {first} appears after {last}")
            continue
        size = end - start + 1
        if size > CHAPTER_LIMIT:
            violations.append(
                f"chapter {name}: {size} steps exceeds limit {CHAPTER_LIMIT}"
            )
        if start != expected_start:
            violations.append(
                f"chapter {name}: starts at index {start}, expected {expected_start}"
            )
        expected_start = end + 1

    if expected_start != len(step_keys):
        violations.append(
            f"chapters cover {expected_start} of {len(step_keys)} steps"
        )
    return violations


def budget(step_keys: list[str]) -> dict:
    """返回步位占用情况（已用 / 上限 / 余位）。"""
    used = len(step_keys)
    return {
        "used": used,
        "limit": STEP_BUDGET,
        "reserved": max(STEP_BUDGET - used, 0),
        "chapters": len(CHAPTER_RANGES),
        "chapter_limit": CHAPTER_LIMIT,
    }
