"""分阶段长文档生成（方案 C）单元测试。

覆盖：章节规划解析 → 逐章生成（含截断重试）→ 确定性汇总 → 需求覆盖率
审计 → 规划不足时回退一次性生成。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from yuleosh.pipeline import longdoc, sectioned
from yuleosh.pipeline.session import PipelineStepError


def _session(tmp_path) -> SimpleNamespace:
    spec = tmp_path / "spec.md"
    spec.write_text("# spec\n\n### SCM-POS-001: 位置调节\n- The system SHALL move.\n",
                    encoding="utf-8")
    return SimpleNamespace(
        project_dir=str(tmp_path),
        session_dir=tmp_path,
        name="seat",
        spec_path=str(spec),
    )


def _resp(text: str, tokens: int = 10) -> dict:
    return {"content": text, "usage": {"total_tokens": tokens}}


# ── 章节规划 ─────────────────────────────────────────────────────────


def test_plan_sections_requires_section_marker():
    calls: list[str] = []

    def fake(session, system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        return _resp(
            "## Project Overview\n"
            "### SECTION: 概述 — 系统边界与设计目标\n"
            "### SECTION: 位置控制 — 三轴电机与位置闭环\n"
            "### SECTION: 安全设计 — 防夹与降级\n"
        )

    plan = sectioned.plan_sections(
        None, "architecture", "sys", "上下文", call_llm=fake
    )

    assert [t for t, _ in plan] == ["概述", "位置控制", "安全设计"]
    assert plan[1][1].startswith("三轴电机")
    assert "只输出文档章节清单" in calls[0]


def test_plan_sections_ignores_plain_headings():
    def fake(session, system_prompt, user_prompt, **kwargs):
        return _resp("## 普通标题\n### 另一个标题\n正文\n")

    assert sectioned.plan_sections(None, "architecture", "s", "u", call_llm=fake) == []


def test_plan_sections_respects_max_sections():
    def fake(session, system_prompt, user_prompt, **kwargs):
        return _resp("".join(f"### SECTION: 章{i} — 要点{i}\n" for i in range(8)))

    plan = sectioned.plan_sections(
        None, "architecture", "s", "u", max_sections=4, call_llm=fake
    )
    assert len(plan) == 4


# ── 单章生成 ─────────────────────────────────────────────────────────


def test_generate_section_retries_when_truncated():
    calls: list[str] = []

    def fake(session, system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if len(calls) == 1:
            return _resp("## 概述\n| 字段 | 值\n")  # 未闭合表格
        return _resp("## 概述\n\n完整内容。\n")

    body = sectioned.generate_section(
        None, "architecture", "sys", "上下文",
        title="概述", detail="边界", done_titles=[], call_llm=fake,
    )

    assert "完整内容" in body
    assert len(calls) == 2
    assert "输出截断警告" in calls[1]


def test_generate_section_returns_empty_after_two_truncations():
    def fake(session, system_prompt, user_prompt, **kwargs):
        return _resp("## 概述\n| a | b\n")

    assert sectioned.generate_section(
        None, "architecture", "sys", "u",
        title="概述", detail="", done_titles=[], call_llm=fake,
    ) == ""


# ── 汇总与审计 ───────────────────────────────────────────────────────


def test_assemble_keeps_order_and_title():
    doc = sectioned.assemble("架构", ["## A\n\na", "## B\n\nb"])
    assert doc.startswith("# 架构")
    assert doc.index("## A") < doc.index("## B")


def test_audit_document_reports_missing_ids():
    audit = sectioned.audit_document(
        "## A\n\nSCM-POS-001 覆盖。\n", ["SCM-POS-001", "SCM-SAF-001"],
        section_count=1,
    )
    assert audit["requirements_covered"] == 1
    assert audit["missing_ids"] == ["SCM-SAF-001"]
    assert audit["coverage_pct"] == 50.0


# ── 端到端编排 ───────────────────────────────────────────────────────


def _fake_flow(sections: int = 3, ids: str = "SCM-POS-001"):
    calls: list[str] = []

    def fake(session, system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文档章节清单" in user_prompt:
            return _resp("".join(
                f"### SECTION: 章{i} — 要点{i}\n" for i in range(sections)
            ))
        return _resp(f"## 章\n\n{ids} 的要求已设计。\n")

    return fake, calls


def test_generate_sectioned_document_end_to_end(tmp_path):
    fake, calls = _fake_flow(3, ids="SCM-POS-001")

    doc, audit = sectioned.generate_sectioned_document(
        _session(tmp_path), "architecture", "sys", "上下文",
        title="架构", required_ids=["SCM-POS-001"], call_llm=fake,
    )

    assert doc.startswith("# 架构")
    assert audit["sections"] == 3
    assert audit["coverage_pct"] == 100.0
    assert len(calls) == 4, "1 次规划 + 3 次逐章"
    assert audit["usage"]["total_tokens"] == 40


def test_generate_sectioned_document_falls_back_when_plan_too_small(tmp_path):
    fake, calls = _fake_flow(1)

    doc, audit = sectioned.generate_sectioned_document(
        _session(tmp_path), "architecture", "sys", "上下文",
        title="架构", required_ids=[], call_llm=fake,
    )

    assert (doc, audit) == ("", {})
    assert len(calls) == 2, "规划 + 格式纠正重试后仍不足 → 交给调用方回退"


def test_generate_sectioned_document_fails_on_low_coverage(tmp_path):
    fake, _ = _fake_flow(3, ids="SCM-POS-001")

    with pytest.raises(PipelineStepError) as excinfo:
        sectioned.generate_sectioned_document(
            _session(tmp_path), "architecture", "sys", "上下文",
            title="架构",
            required_ids=["SCM-POS-001", "SCM-SAF-001", "SCM-MEM-001"],
            call_llm=fake,
        )

    assert "需求覆盖率" in str(excinfo.value)


def test_sectioned_disabled_by_env(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_SECTIONED_DOCS", "0")
    fake, calls = _fake_flow(3)

    doc, audit = sectioned.generate_sectioned_document(
        _session(tmp_path), "architecture", "sys", "上下文",
        title="架构", required_ids=[], call_llm=fake,
    )

    assert (doc, audit) == ("", {})
    assert calls == []


# ── longdoc.generate_document 回退 ───────────────────────────────────


def test_generate_document_falls_back_to_single_shot(tmp_path):
    """规划不可用（返回普通正文）→ 回退一次性生成，仍返回完整文档。"""
    calls: list[str] = []

    def fake(session, system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        return _resp("# 架构\n\n## 结论\n\n完成。\n")

    doc, result = longdoc.generate_document(
        _session(tmp_path), "architecture", "sys", "上下文",
        title="架构", max_tokens=20000, call_llm=fake,
    )

    assert doc.startswith("# 架构")
    assert result["content"] == doc
    assert len(calls) == 3, "规划 + 格式纠正重试 + 回退单次生成"


def test_generate_section_raises_budget_on_truncation_retry():
    """同一预算重试几乎必然再截断（真实模型实测），第二轮必须上调预算。"""
    budgets: list[int] = []

    def fake(session, system_prompt, user_prompt, **kwargs):
        budgets.append(kwargs.get("max_tokens", 0))
        if len(budgets) == 1:
            return _resp("## 概述\n| 字段 | 值\n")
        return _resp("## 概述\n\n完整内容。\n")

    sectioned.generate_section(
        None, "architecture", "sys", "上下文",
        title="概述", detail="边界", done_titles=[], max_tokens=6000,
        call_llm=fake,
    )

    assert budgets[0] == 6000
    assert budgets[1] > budgets[0]
    assert budgets[1] <= sectioned.MAX_SECTION_TOKENS


# ── 机器给定章节标题（2027-01-02）────────────────────────────────────


def test_heading_sections_lock_titles_against_model_naming():
    """章节标题是机器契约：模型不能把它翻译成「1. 测试策略与层级分配」。"""
    prompts: list[str] = []

    def fake(session, system_prompt, user_prompt, **kwargs):
        prompts.append(user_prompt)
        return _resp("本节内容。\n")

    document, audit = sectioned.generate_heading_sections(
        None, "test-planning", "sys", "上下文",
        headings=("Test Strategy", "Traceability Matrix"),
        title="Test Plan",
        call_llm=fake,
    )

    assert "## Test Strategy" in document
    assert "## Traceability Matrix" in document
    assert audit["mode"] == "heading-locked"
    assert len(prompts) == 2


def test_heading_sections_fall_back_when_a_section_fails():
    def fake(session, system_prompt, user_prompt, **kwargs):
        return _resp("")  # 空输出 = 失败

    document, audit = sectioned.generate_heading_sections(
        None, "test-planning", "sys", "上下文",
        headings=("Test Strategy", "Coverage Targets"),
        title="Test Plan",
        call_llm=fake,
    )

    assert document == ""
    assert audit == {}


def test_generate_document_uses_heading_lock_when_required(tmp_path):
    from yuleosh.pipeline.longdoc import generate_document

    session = SimpleNamespace(
        name="t", session_dir=str(tmp_path), spec_path=str(tmp_path / "spec.md"),
        mock_mode=True, agent_constraints="", project_dir=str(tmp_path),
    )

    def fake(session, system_prompt, user_prompt, **kwargs):
        return {"content": "正文。\n", "usage": {"total_tokens": 5}}

    document, result = generate_document(
        session, "test-planning", "sys", "user",
        title="Test Plan",
        max_tokens=8000,
        required_headings=("Test Strategy", "Test Environment"),
        call_llm=fake,
    )

    assert result["model"] == "heading-locked"
    assert "## Test Strategy" in document
    assert "## Test Environment" in document
