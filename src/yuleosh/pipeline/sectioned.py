"""分阶段长文档生成（方案 C，2026-12-29）。

架构设计 / 开发计划 / 测试计划这类「一次成篇」的文档，需求越多越容易在
尾部被 ``max_tokens`` 截断；单纯加大预算的边际收益有限——推理模型的
``reasoning_tokens`` 会随输入增长而膨胀，需求 65 条时 20000 也可能不够。

结构性解法与已验证的 codegen file-by-file 同构：

1. **规划**：只让 LLM 输出章节清单（短输出，安全）；
2. **逐章**：每章一次调用，prompt 只含原始上下文 + 本章要点 + 已完成章节
   名（不塞已写正文，避免上下文自膨胀）；
3. **汇总**：确定性拼接，无 LLM 参与，顺序与规划一致；
4. **审计**：章节数、需求 ID 覆盖率、硬截断信号；缺口写 sidecar 报告，
   覆盖率过低则 fail-closed（不假装完整）。

开关 ``YULEOSH_SECTIONED_DOCS=0`` 可回退到一次性生成（``longdoc``）。
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Sequence

from yuleosh.pipeline.doc_truncation import (
    detect_truncation,
    truncation_retry_suffix,
)
from yuleosh.pipeline.session import PipelineSession, PipelineStepError

log = logging.getLogger("pipeline.sectioned")

# 只认 `### SECTION: 标题 — 要点`（显式标记）。普通标题不视为章节清单，
# 避免把一次性生成的正文误解析成计划，从而保证旧路径可回退。
_SECTION_LINE_RE = re.compile(
    r"^#{2,4}\s*SECTION\s*[:：]\s*"
    r"(?P<title>[^\n—–]+?)\s*"
    r"(?:[—–]\s*(?P<detail>[^\n]+))?$",
    re.MULTILINE | re.IGNORECASE,
)

DEFAULT_MAX_SECTIONS = 10
DEFAULT_MIN_SECTIONS = 3
DEFAULT_MIN_COVERAGE = 0.5
ENV_DISABLE = "YULEOSH_SECTIONED_DOCS"
#: 单章预算上限（重试时上调到这里为止）。2027-01-02 Phase 5 实测：同一型号
#: 模型在同一预算下重试几乎必然再次截断（architecture 连续两章截断），
#: 上调预算比重复同样的请求更有意义。
MAX_SECTION_TOKENS = 14000


def sectioned_enabled() -> bool:
    return os.environ.get(ENV_DISABLE, "1").strip() != "0"


def _tally(usage_sink: dict | None, result) -> None:
    """Accumulate token usage across the per-section calls."""
    if usage_sink is None:
        return
    usage = (result or {}).get("usage") or {}
    try:
        usage_sink["total_tokens"] = usage_sink.get("total_tokens", 0) + int(
            usage.get("total_tokens", 0) or 0
        )
    except (TypeError, ValueError):  # pragma: no cover - malformed usage
        pass


def plan_sections(
    session: PipelineSession,
    step: str,
    system_prompt: str,
    user_prompt: str,
    *,
    max_sections: int = DEFAULT_MAX_SECTIONS,
    max_tokens: int = 4096,
    call_llm,
    usage_sink: dict | None = None,
    strict: bool = False,
) -> list[tuple[str, str]]:
    """Ask the LLM for a section list only — short output, cannot truncate badly."""
    prompt = (
        f"{user_prompt}\n\n"
        "## 本次任务：只输出文档章节清单（严禁输出正文/代码）\n"
        f"为该文档规划章节，最多 {max_sections} 章，每行一个：\n"
        "### SECTION: <章节标题> — <本章要覆盖的内容要点>\n"
        "要求：\n"
        "1. 章节必须覆盖需求的全部领域，不得遗漏安全、诊断、电源等维度；\n"
        "2. 单章内容量控制在一次输出可完成（约 60~150 行），内容多的领域拆成"
        "多章；\n"
        "3. 章节不得重复，标题需能独立辨识；\n"
        "4. 只输出章节行，不要解释、不要代码块。\n"
    )
    if strict:
        prompt += (
            "\n## ⚠️ 格式纠正（上一次输出无效）\n"
            "上一次输出没有包含任何 `### SECTION: <标题> — <要点>` 行。\n"
            "这次必须只输出章节行：每行以 `### SECTION: ` 开头，标题后用 ` — `"
            " 接一句话要点；不要输出正文、标题层级、代码块或任何解释。\n"
        )
    result = call_llm(session, system_prompt, prompt, max_tokens=max_tokens)
    _tally(usage_sink, result)
    text = str((result or {}).get("content", "") or "")

    plan: list[tuple[str, str]] = []
    seen: set[str] = set()
    for match in _SECTION_LINE_RE.finditer(text):
        title = match.group("title").strip().strip("`*")
        if not title or title in seen:
            continue
        # 过滤「本次任务」这类提示行残留
        if title.startswith(("本次任务", "要求", "章节")):
            continue
        seen.add(title)
        plan.append((title, (match.group("detail") or "").strip()))
        if len(plan) >= max_sections:
            break
    return plan


def generate_section(
    session: PipelineSession,
    step: str,
    system_prompt: str,
    user_prompt: str,
    *,
    title: str,
    detail: str,
    done_titles: Sequence[str],
    max_lines: int = 150,
    max_tokens: int = 8000,
    call_llm,
    usage_sink: dict | None = None,
) -> str:
    """Generate exactly one chapter; retry once when the chapter is truncated."""

    def _prompt(lines: int, *, compress: bool = False) -> str:
        text = (
            f"{user_prompt}\n\n"
            "## 本次任务：只写一章\n"
            f"章节标题：{title}\n"
            f"本章要点：{detail or '（见上方需求）'}\n"
            f"已完成章节：{', '.join(done_titles) or '（无）'}\n"
            "要求：\n"
            f"1. 只输出本章正文，篇幅 {max(20, lines // 2)}~{lines} 行；\n"
            f"2. 以 `## {title}` 作为本章标题，不要输出文档一级标题；\n"
            "3. 不得省略、不得使用省略号/TODO/占位实现，表格必须闭合；\n"
            "4. 不要重复其它章节已写的内容。\n"
        )
        if compress:
            # 表格型章节容易在 1 万 tokens 处仍收不了口（实测 test-planning /
            # development 各丢 2 章）：重试时明确要求"聚合而不是铺开"。
            text += (
                "5. 上一版因内容过多被截断：本章必须压缩到能完整收口——"
                "每个需求最多 1 行、每张表不超过 20 行、单元格不超过 60 字；"
                "宁可合并同类条目，也不得留半截表格。\n"
            )
        return text

    prompt = _prompt(max_lines)
    body = ""
    signals: list[str] = []
    budget = max_tokens
    for attempt in range(2):
        result = call_llm(session, system_prompt, prompt, max_tokens=budget)
        _tally(usage_sink, result)
        body = str((result or {}).get("content", "") or "").strip()
        signals = detect_truncation(body)
        if not signals:
            return body
        if attempt == 0:
            # 同一预算重试 = 大概率再截断一次；把预算上调后再试（有上限，
            # 避免一步吃掉整轮时间预算），同时压缩章节体量。
            raised = min(int(budget * 1.6), MAX_SECTION_TOKENS)
            retry_lines = max(60, max_lines // 2)
            log.warning(
                "sectioned '%s': 章节「%s」被截断（%s）— 预算 %d→%d、"
                "篇幅上限 %d→%d 行，重试 1/1",
                step, title, "; ".join(signals), budget, raised,
                max_lines, retry_lines,
            )
            budget = raised
            prompt = _prompt(retry_lines, compress=True) + truncation_retry_suffix(
                signals,
                extra_rules=(f"本章必须完整闭合，控制在 {retry_lines} 行以内",),
            )
    log.warning(
        "sectioned '%s': 章节「%s」重试后仍被截断（%s）— 丢弃该章",
        step, title, "; ".join(signals),
    )
    return ""


def _ensure_heading(body: str, heading: str) -> str:
    """章节标题由工具补齐：模型漏写或自拟标题时不得影响机器契约。"""
    lines = body.splitlines()
    first = next((ln for ln in lines if ln.strip()), "")
    if heading.lower() in first.lower():
        return body
    if re.match(r"^#{1,3}\s+", first.strip()):
        # 模型自拟了一个标题（如 `## 1. 测试策略`）：丢掉它，换成契约标题。
        start = lines.index(first) + 1
        body = "\n".join(lines[start:]).strip()
    return f"## {heading}\n\n{body}"


def generate_heading_sections(
    session: PipelineSession,
    step: str,
    system_prompt: str,
    user_prompt: str,
    *,
    headings: Sequence[str],
    title: str,
    max_tokens: int = 20000,
    call_llm,
    usage_sink: dict | None = None,
) -> tuple[str, dict]:
    """按**机器给定**的章节标题逐章生成（2027-01-02）。

    为什么不让模型自己规划章节名：``test-planning`` 的校验要求章节标题逐字为
    ``Test Strategy`` / ``Traceability Matrix`` / ``Coverage Targets`` /
    ``Test Environment``，而章节规划器把标题翻译成「1. 测试策略与层级分配」——
    内容齐全但标题对不上，整份计划被判"缺章节"。章节标题是**输出契约**的一
    部分，不该交给模型即兴命名。

    任何一章失败就整体放弃（返回空串），由调用方回退到单次生成 —— 缺一章的
    测试计划不能当作完整交付。
    """
    per_section = max(4096, min(MAX_SECTION_TOKENS, max_tokens // max(2, len(headings))))
    sections: list[str] = []
    done: list[str] = []
    for heading in headings:
        body = generate_section(
            session, step, system_prompt, user_prompt,
            title=heading,
            detail=f"本节必须完整覆盖系统提示中 `{heading}` 的要求",
            done_titles=done,
            max_tokens=per_section,
            call_llm=call_llm,
            usage_sink=usage_sink,
        )
        if not body:
            log.warning("sectioned '%s': 契约章节「%s」生成失败 — 回退单次生成",
                        step, heading)
            return "", {}
        sections.append(_ensure_heading(body, heading))
        done.append(heading)
    document = assemble(title, sections)
    return document, {
        "sections": len(sections),
        "mode": "heading-locked",
        "usage": usage_sink or {},
    }


def assemble(title: str, sections: Sequence[str]) -> str:
    body = "\n\n".join(s.strip() for s in sections if s.strip())
    return f"# {title}\n\n{body}\n"


def audit_document(
    document: str,
    required_ids: Sequence[str] = (),
    *,
    section_count: int,
) -> dict:
    """Deterministic audit: sections, requirement-ID coverage, truncation."""
    missing = [rid for rid in required_ids if rid and rid.upper() not in document.upper()]
    total = len(required_ids)
    covered = total - len(missing)
    return {
        "sections": section_count,
        "requirements_total": total,
        "requirements_covered": covered,
        "missing_ids": missing,
        "coverage_pct": (covered / total * 100.0) if total else 100.0,
        "truncation_signals": detect_truncation(document),
    }


def generate_sectioned_document(
    session: PipelineSession,
    step: str,
    system_prompt: str,
    user_prompt: str,
    *,
    title: str,
    required_ids: Sequence[str] = (),
    max_tokens: int = 20000,
    max_sections: int = DEFAULT_MAX_SECTIONS,
    min_sections: int = DEFAULT_MIN_SECTIONS,
    min_coverage: float = DEFAULT_MIN_COVERAGE,
    call_llm,
) -> tuple[str, dict]:
    """Plan → per-section → assemble → audit.

    Returns ``("", {})`` when planning yielded too few sections — the caller
    falls back to single-shot generation so the pipeline never gets stuck.
    """
    if not sectioned_enabled():
        return "", {}

    usage: dict = {}

    try:
        plan = plan_sections(
            session, step, system_prompt, user_prompt,
            max_sections=max_sections,
            max_tokens=max(2048, max_tokens // 6),
            call_llm=call_llm,
            usage_sink=usage,
        )
    except Exception as exc:  # 规划失败 → 回退单次生成
        log.warning("sectioned '%s': 章节规划失败（%s）— 回退单次生成", step, exc)
        return "", {}

    if len(plan) < min_sections:
        log.warning(
            "sectioned '%s': 只规划出 %d 章（< %d）— 用格式纠正提示重试一次",
            step, len(plan), min_sections,
        )
        try:
            plan = plan_sections(
                session, step, system_prompt, user_prompt,
                max_sections=max_sections,
                max_tokens=max(2048, max_tokens // 6),
                call_llm=call_llm,
                usage_sink=usage,
                strict=True,
            )
        except Exception as exc:  # noqa: BLE001 — 重试失败按规划不足处理
            log.warning("sectioned '%s': 章节规划重试失败（%s）", step, exc)
            plan = []

    if len(plan) < min_sections:
        log.warning(
            "sectioned '%s': 只规划出 %d 章（< %d）— 回退单次生成",
            step, len(plan), min_sections,
        )
        return "", {}

    per_section_tokens = max(4096, min(8000, max_tokens // 3))
    sections: list[str] = []
    done: list[str] = []
    for section_title, detail in plan:
        body = generate_section(
            session, step, system_prompt, user_prompt,
            title=section_title,
            detail=detail,
            done_titles=done,
            max_tokens=per_section_tokens,
            call_llm=call_llm,
            usage_sink=usage,
        )
        if body:
            sections.append(body)
            done.append(section_title)

    if len(sections) < min_sections:
        log.warning(
            "sectioned '%s': 仅 %d 章成功（< %d）— 回退单次生成",
            step, len(sections), min_sections,
        )
        return "", {}

    document = assemble(title, sections)
    audit = audit_document(document, required_ids, section_count=len(sections))

    if audit["truncation_signals"]:
        raise PipelineStepError(
            f"{step}: 分阶段汇总后的文档仍被判定截断 — "
            + "; ".join(audit["truncation_signals"])
        )

    if required_ids and audit["coverage_pct"] < min_coverage * 100:
        raise PipelineStepError(
            f"{step}: 需求覆盖率 {audit['coverage_pct']:.1f}% < "
            f"{min_coverage * 100:.0f}%（缺 {len(audit['missing_ids'])} 条）— "
            "拒绝把不完整文档标记成功"
        )

    if audit["missing_ids"]:
        _write_gap_report(session, step, audit)

    log.info(
        "sectioned '%s': %d 章，需求覆盖 %.1f%%（%d/%d）",
        step, len(sections), audit["coverage_pct"],
        audit["requirements_covered"], audit["requirements_total"],
    )
    audit["usage"] = usage
    audit["mode"] = "sectioned"
    return document, audit


def _write_gap_report(session: PipelineSession, step: str, audit: dict) -> None:
    """Persist a coverage-gap sidecar so gaps are auditable, never silent."""
    try:
        session_dir = Path(getattr(session, "session_dir", ".") or ".")
        path = session_dir / f"{step}-coverage-gap.json"
        path.write_text(
            json.dumps(
                {
                    "step": step,
                    "mode": "sectioned",
                    "sections": audit["sections"],
                    "requirements_total": audit["requirements_total"],
                    "coverage_pct": round(audit["coverage_pct"], 2),
                    "missing_ids": audit["missing_ids"],
                    "message": (
                        "分阶段生成已完成，但仍有需求条目未在文档中出现；"
                        "请人工补齐或重新规划章节。"
                    ),
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        log.warning("sectioned '%s': 覆盖率缺口报告 → %s", step, path)
    except OSError as exc:  # pragma: no cover - defensive
        log.warning("sectioned '%s': 写覆盖率缺口报告失败: %s", step, exc)


def requirement_ids(requirements: Sequence[dict]) -> list[str]:
    """Extract requirement IDs (``SCM-POS-001`` / ``SR-001``) from parsed spec."""
    ids: list[str] = []
    for req in requirements or ():
        name = str((req or {}).get("name", "")).strip()
        if name and name not in ids:
            ids.append(name)
    return ids
