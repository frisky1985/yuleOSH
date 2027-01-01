"""PRD 校验的假 uncovered：术语说明行不是需求。

真实模型跑座椅 spec 时，PRD 被判红只因为 spec 头部写了
``> Version 1.0 · RFC 2119（SHALL / SHOULD / MAY）`` —— 这一行被当成一条
未覆盖的 SHALL 语句。术语定义/版本行必须在抽取阶段就被排除，否则每一份
规范文档都会带着一条永远覆盖不了的"需求"。
"""

from __future__ import annotations

from yuleosh.pipeline.step_handlers.review_prd import _extract_shalls

SPEC = """# Seat controller

> Version 1.0 · RFC 2119（SHALL / SHOULD / MAY）· 编号体系 `SCM-<域>-NNN`

## 需求

### SCM-PLAT-001: 平台模式
- The system SHALL keep a platform mode state machine

### SCM-POS-001: 位置控制
- The system SHALL drive the slide motor
"""


def test_version_line_is_not_a_requirement():
    statements = [item["statement"] for item in _extract_shalls(SPEC)]

    assert all("RFC 2119" not in text for text in statements), statements
    assert len(statements) == 2
    assert any("platform mode state machine" in text for text in statements)


def test_glossary_enumeration_is_not_a_requirement():
    spec = """# demo

术语：SHALL / SHOULD / MAY 按 RFC 2119 解释。

### SR-001: x
- The system SHALL do x
"""
    statements = [item["statement"] for item in _extract_shalls(spec)]

    assert len(statements) == 1
    assert "do x" in statements[0]


def test_real_requirement_lines_still_extracted():
    spec = """# demo

- The system SHALL support CAN
- The module SHALL report DTC
"""
    statements = [item["statement"] for item in _extract_shalls(spec)]

    assert len(statements) == 2
