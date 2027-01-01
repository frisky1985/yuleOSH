"""长文档 LLM 调用：截断检测 + 一次约束重试 + fail-closed。

architecture / development-plan / test-plan 这类「一次成篇」的文档，过去
只调用一次 LLM 就写盘：被 ``max_tokens`` 截断时同样标记成功，半截文档
静默流入下游（PRD 在 2026-08-16 已单独加过护栏，其余文档没有）。

本模块统一处理：调用 → 检测硬截断信号 → 带约束重试一次 → 仍截断则抛
``PipelineStepError``，绝不写半截文档。
"""

from __future__ import annotations

import logging
from typing import Sequence

from yuleosh.pipeline.doc_truncation import (
    detect_truncation,
    finish_reason_signal,
    truncation_retry_suffix,
)
from yuleosh.pipeline.session import PipelineSession, PipelineStepError
from yuleosh.pipeline.stages import _call_llm

log = logging.getLogger("pipeline.longdoc")

MAX_ATTEMPTS = 2


def call_document_llm(
    session: PipelineSession,
    step: str,
    system_prompt: str,
    user_prompt: str,
    *,
    max_tokens: int,
    extra_rules: Sequence[str] = (),
    call_llm=None,
) -> tuple[str, dict]:
    """Generate a long document, retrying once when the output is truncated.

    Returns ``(content, result)`` where ``result`` is the raw LLM response dict
    (model/usage 仍由调用点记录)。Raises ``PipelineStepError`` when both
    attempts are truncated — 静默写半截文档比失败更危险。

    ``call_llm`` 允许调用方注入自己的 ``_call_llm`` 引用（handler 与测试都
    在模块级 patch 该名字，注入后 patch 仍然生效）。
    """
    caller = call_llm or _call_llm
    content = ""
    result: dict = {}
    signals: list[str] = []

    for attempt in range(MAX_ATTEMPTS):
        prompt = user_prompt
        if attempt:
            prompt = user_prompt + truncation_retry_suffix(
                signals, extra_rules=extra_rules
            )
        result = caller(session, system_prompt, prompt, max_tokens=max_tokens)
        content = str(result.get("content", "") or "")
        # 权威信号优先：finish_reason=length 一定截断；只在服务端没给结论
        # 时才回落到花括号/表格/围栏启发式。
        signals = finish_reason_signal(result.get("finish_reason", "")) or (
            detect_truncation(content)
        )
        if not signals:
            return content, result
        if attempt + 1 < MAX_ATTEMPTS:
            log.warning(
                "step '%s': 输出被截断（%s）— 带约束重试 1/1",
                step,
                "; ".join(signals),
            )

    raise PipelineStepError(
        f"{step}: LLM 输出连续 {MAX_ATTEMPTS} 次被截断，拒绝写入半截文档 — "
        + "; ".join(signals)
    )


def generate_document(
    session: PipelineSession,
    step: str,
    system_prompt: str,
    user_prompt: str,
    *,
    title: str,
    required_ids: Sequence[str] = (),
    max_tokens: int,
    extra_rules: Sequence[str] = (),
    required_headings: Sequence[str] = (),
    call_llm=None,
) -> tuple[str, dict]:
    """Long-document entry point: 分阶段优先（方案 C），否则回退一次性生成。

    分阶段（章节清单 → 逐章 → 汇总 → 审计）从根本上避免单次长输出被截断；
    当章节规划不可用（模型不配合 / 章数不足）时回退到带截断重试的一次性
    生成，保证流水线不会卡死。

    ``required_headings``（2027-01-02）：章节标题本身是机器校验的一部分时
    （如 test-planning 的 Test Strategy / Traceability Matrix / Coverage
    Targets / Test Environment），章节清单由工具给定，不交给模型命名 ——
    否则模型会翻译成中文小标题，内容齐全却"缺章节"。
    """
    caller = call_llm or _call_llm

    from yuleosh.pipeline.sectioned import (
        generate_heading_sections,
        generate_sectioned_document,
    )

    if required_headings:
        usage: dict = {}
        document, audit = generate_heading_sections(
            session,
            step,
            system_prompt,
            user_prompt,
            headings=required_headings,
            title=title,
            max_tokens=max_tokens,
            call_llm=caller,
            usage_sink=usage,
        )
        if document:
            return document, {
                "content": document,
                "model": "heading-locked",
                "usage": audit.get("usage") or {},
                "sections": audit.get("sections"),
            }
    else:
        document, audit = generate_sectioned_document(
            session,
            step,
            system_prompt,
            user_prompt,
            title=title,
            required_ids=required_ids,
            max_tokens=max_tokens,
            call_llm=caller,
        )
        if document:
            return document, {
                "content": document,
                "model": "sectioned",
                "usage": audit.get("usage") or {},
                "sections": audit.get("sections"),
                "coverage_pct": audit.get("coverage_pct"),
            }

    return call_document_llm(
        session,
        step,
        system_prompt,
        user_prompt,
        max_tokens=max_tokens,
        extra_rules=extra_rules,
        call_llm=caller,
    )
