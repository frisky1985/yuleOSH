"""长文档截断检测与截断重试（fail-closed）单元测试。"""

from __future__ import annotations

import pytest

from yuleosh.pipeline import longdoc
from yuleosh.pipeline.doc_truncation import (
    detect_truncation,
    find_missing_headings,
    finish_reason_signal,
    truncation_retry_suffix,
)
from yuleosh.pipeline.session import PipelineStepError


# ── detect_truncation ────────────────────────────────────────────────


def test_empty_text_is_truncation():
    assert detect_truncation("") == ["输出为空"]
    assert detect_truncation("   \n\t ") == ["输出为空"]


def test_complete_document_has_no_signal():
    doc = (
        "# 架构\n\n## 1. 概述\n\n正文。\n\n"
        "## 2. 覆盖矩阵\n\n| 需求 | 单元 |\n| --- | --- |\n| R1 | A |\n\n"
        "## 3. 结论\n\n完成。\n"
    )
    assert detect_truncation(doc) == []


def test_unclosed_table_row_detected():
    doc = "# 架构\n\n## 覆盖矩阵\n\n| 需求 | 单元 |\n| --- | --- |\n| R1 | A"
    signals = detect_truncation(doc)
    assert any("未闭合表格行" in s for s in signals)


def test_orphan_half_table_row_detected():
    doc = "# 架构\n\n## 覆盖矩阵\n\n| AC-003 |"
    signals = detect_truncation(doc)
    assert any("表格半行" in s for s in signals)


def test_unclosed_code_fence_detected():
    doc = "# 设计\n\n```c\nint main(void) { return 0; }\n"
    signals = detect_truncation(doc)
    assert any("代码块围栏" in s for s in signals)


def test_closed_code_fence_not_reported():
    doc = "# 设计\n\n```c\nint main(void) { return 0; }\n```\n\n结束。\n"
    assert detect_truncation(doc) == []


def test_missing_headings_soft_signal():
    assert find_missing_headings("# 架构\n", ["Out of Scope"]) == ["Out of Scope"]
    assert find_missing_headings("# 架构\n## Out of Scope\n", ["Out of Scope"]) == []


def test_retry_suffix_carries_signals_and_rules():
    suffix = truncation_retry_suffix(
        ["未闭合表格行"], extra_rules=["必须包含 Design Units 章节"]
    )
    assert "输出截断警告" in suffix
    assert "未闭合表格行" in suffix
    assert "必须包含 Design Units 章节" in suffix


# ── call_document_llm ────────────────────────────────────────────────


def test_retries_once_then_succeeds(monkeypatch):
    prompts: list[str] = []

    def fake_call(session, system_prompt, user_prompt, **kwargs):
        prompts.append(user_prompt)
        if len(prompts) == 1:
            return {"content": "| 需求 | 单元 |\n| --- | --- |\n| R1 | A",
                    "usage": {"total_tokens": 10}}
        return {"content": "# 架构\n\n## 结论\n\n完成。\n",
                "usage": {"total_tokens": 20}}

    monkeypatch.setattr(longdoc, "_call_llm", fake_call)

    content, result = longdoc.call_document_llm(
        None, "architecture", "sys", "原始 prompt", max_tokens=20000
    )

    assert content.startswith("# 架构")
    assert result["usage"]["total_tokens"] == 20
    assert len(prompts) == 2
    assert "输出截断警告" in prompts[1]


def test_fail_closed_when_still_truncated(monkeypatch):
    calls: list[str] = []

    def fake_call(session, system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        return {"content": "", "usage": {"total_tokens": 5}}

    monkeypatch.setattr(longdoc, "_call_llm", fake_call)

    with pytest.raises(PipelineStepError) as excinfo:
        longdoc.call_document_llm(
            None, "test-planning", "sys", "原始 prompt", max_tokens=20000
        )

    assert "拒绝写入半截文档" in str(excinfo.value)
    assert len(calls) == longdoc.MAX_ATTEMPTS


def test_no_retry_when_document_complete(monkeypatch):
    calls: list[str] = []

    def fake_call(session, system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        return {"content": "# 架构\n\n## 结论\n\n完成。\n", "usage": {}}

    monkeypatch.setattr(longdoc, "_call_llm", fake_call)

    longdoc.call_document_llm(None, "architecture", "sys", "p", max_tokens=100)
    assert len(calls) == 1


# ── 权威截断信号 finish_reason（2026-12-31）─────────────────────────


def test_finish_reason_length_is_truncation_signal():
    assert finish_reason_signal("length")
    assert finish_reason_signal("LENGTH")
    assert finish_reason_signal("stop") == []
    assert finish_reason_signal("") == []


def test_finish_reason_length_forces_retry_even_if_text_looks_complete(monkeypatch):
    """正文看起来闭合（无表格半行/围栏成对），但服务端说撞到上限 → 仍要重试。"""
    prompts: list[str] = []

    def fake_call(session, system_prompt, user_prompt, **kwargs):
        prompts.append(user_prompt)
        return {
            "content": "# 架构\n\n## 结论\n\n完成。\n",
            "usage": {},
            "finish_reason": "length",
        }

    monkeypatch.setattr(longdoc, "_call_llm", fake_call)

    with pytest.raises(PipelineStepError) as excinfo:
        longdoc.call_document_llm(None, "architecture", "sys", "p", max_tokens=100)

    assert len(prompts) == longdoc.MAX_ATTEMPTS
    assert "finish_reason=length" in str(excinfo.value)
