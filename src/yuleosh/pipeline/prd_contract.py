#!/usr/bin/env python3

# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""PRD 输出契约 (prd-v1)。

把「PRD 必须完整」从一句 prompt 要求变成**可机检的契约**：

  输入边界  — 契约渲染进 system prompt（章节骨架 + 结束哨兵 + 失败语义）
  输出骨架  — 每个章节以 ``<!-- SECTION:NN id=... -->`` 开始
  不变量    — 章节齐全 / 哨兵存在 / 无占位符 / 章节不空
  失败语义  — 缺失章节只做**定向补全**，不整篇重写

本模块是纯逻辑（不调用 LLM），便于单测；编排接入见
``step_handlers.analysis.step_hermes_prd``。

兼容性（重要）
--------------
历史产物（没有 SECTION 标记）按「legacy 格式」处理：只记录
``contract_compliance=legacy``，不因缺标记而触发重试，避免旧测试与旧
session 行为突变。设置环境变量 ``OSH_PRD_CONTRACT_STRICT=1`` 可强制要求
标记与哨兵。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

CONTRACT_VERSION = "prd-v1"

#: 结束哨兵 —— 没收到它 = 输出不完整（比任何启发式都可靠）
SENTINEL = "<!-- END_OF_PRD -->"

#: 章节起始标记（HTML 注释，渲染后不可见）
SECTION_RE = re.compile(
    r"<!--\s*SECTION:(\d{2})\s+id=([A-Za-z0-9_-]+)[^>]*-->"
)

#: 占位符（出现即视为未完成）
PLACEHOLDER_RE = re.compile(r"\bTBD\b|\bTODO\b|待补充|待定|同上|占位符")

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9_]+")


@dataclass(frozen=True)
class SectionSpec:
    """一个契约章节。"""

    number: str          # "01".."07"
    key: str             # 稳定标识（合并时用不到 number，用 key 更稳）
    title: str           # 逐字标题
    min_words: int       # 硬下限（advisory，仅告警不阻塞）
    max_tokens: int      # 该章定向补全时的预算


#: prd-v1 标准章节集。顺序即输出顺序。
DEFAULT_SECTIONS: tuple[SectionSpec, ...] = (
    SectionSpec("01", "overview", "1. 产品概述 (Product Overview)", 150, 1200),
    SectionSpec("02", "goals", "2. 目标与成功指标 (Goals & Success Metrics)", 100, 900),
    SectionSpec("03", "stories", "3. 用户故事 (User Stories)", 120, 1500),
    SectionSpec("04", "fr", "4. 功能需求 (Functional Requirements)", 250, 4000),
    SectionSpec("05", "nfr", "5. 非功能需求 (Non-Functional Requirements)", 120, 1200),
    SectionSpec("06", "ac", "6. 验收标准 (Acceptance Criteria)", 150, 2000),
    SectionSpec("07", "out-of-scope", "7. 不在范围内 (Out of Scope)", 50, 600),
)

_SECTIONS_BY_KEY = {s.key: s for s in DEFAULT_SECTIONS}


# ---------------------------------------------------------------------------
# 契约渲染（进 system prompt）
# ---------------------------------------------------------------------------

def render_contract(sections: Iterable[SectionSpec] = DEFAULT_SECTIONS) -> str:
    """渲染契约块：骨架 + 强制规则 + 失败语义。控制在 ~700 tokens。"""
    lines = [
        "# OUTPUT CONTRACT — PRD (prd-v1)",
        "以下契约优先级高于其他风格要求。违反任一 MUST 即视为输出不完整。",
        "",
        "## MUST",
        "- 章节集合、顺序、标题必须与下方骨架逐字一致；不得增删章节或改名。",
        "- 每个章节第一行必须是对应的 `<!-- SECTION:NN id=<key> -->` 标记。",
        f"- 文档最后一行必须是 `{SENTINEL}`；不得在其后追加任何内容。",
        "- 禁止占位符（TBD / TODO / 待补充 / 待定 / 同上）；无法确定时写"
        "明确假设并标注 `[ASSUMPTION]`。",
        "- 功能需求章必须为 spec 中每一个编号章节（SR-xxx / SW-xxx）"
        "至少产出一行，并在行内保留该编号。",
        "- 不要输出契约之外的内容（无前言、无总结、无 ```` ``` ```` 包裹）。",
        "",
        "## OUTPUT SKELETON",
    ]
    for s in sections:
        lines.append(f"<!-- SECTION:{s.number} id={s.key} min_words={s.min_words} -->")
        lines.append(f"## {s.title}")
        lines.append(f"（本节不少于 {s.min_words} 字）")
    lines.append(SENTINEL)
    lines += [
        "",
        "## FAILURE PROTOCOL",
        "某章确实无法完成时，输出对应标记 + 标题，并在正文写"
        "`[INCOMPLETE] <原因>`；绝对禁止省略章节标记，也禁止跳过该章继续。",
    ]
    return "\n".join(lines)


def load_contract_text(project_dir: str | Path | None = None) -> str:
    """返回注入 prompt 的契约文本。

    项目可通过 ``<project>/.yuleosh/prompts/prd_contract.md`` 覆盖默认契约
    （例如 autosar 项目增加安全章节）。覆盖文件仅替换提示词文本；结构校验
    仍使用 ``DEFAULT_SECTIONS``（v1 限制，自定义章节需改代码）。
    """
    if project_dir:
        override = Path(project_dir) / ".yuleosh" / "prompts" / "prd_contract.md"
        if override.is_file():
            try:
                text = override.read_text(encoding="utf-8").strip()
                if text:
                    return text
            except OSError:
                pass
    return render_contract()


def strict_mode() -> bool:
    """``OSH_PRD_CONTRACT_STRICT=1`` 时，缺标记/缺哨兵即为阻塞错误。"""
    return os.environ.get("OSH_PRD_CONTRACT_STRICT", "").strip().lower() in (
        "1", "true", "yes", "on",
    )


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------

def is_contract_document(doc: str) -> bool:
    """文档是否使用了契约标记（决定是否启用结构性校验）。"""
    return bool(doc) and bool(SECTION_RE.search(doc))


def _section_bodies(doc: str) -> dict[str, tuple[str, str]]:
    """返回 ``{number: (id, body)}``；body 不含标记与哨兵。"""
    matches = list(SECTION_RE.finditer(doc))
    out: dict[str, tuple[str, str]] = {}
    for idx, m in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(doc)
        body = doc[m.end():end]
        sentinel_at = body.find(SENTINEL)
        if sentinel_at != -1:
            body = body[:sentinel_at]
        out[m.group(1)] = (m.group(2), body.strip())
    return out


def parse_section_keys(doc: str) -> dict[str, str]:
    """返回 ``{key: body}``（供外部按 key 取用）。"""
    return {
        key: body for key, body in _section_bodies(doc).values()
    }


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------

def _word_count(text: str) -> int:
    return len(_CJK_RE.findall(text)) + len(_LATIN_WORD_RE.findall(text))


def validate_contract(
    doc: str,
    sections: Iterable[SectionSpec] = DEFAULT_SECTIONS,
    *,
    strict: bool | None = None,
) -> list[dict]:
    """校验 PRD 是否满足契约。

    返回 issue 列表，每项::

        {"code": str, "severity": "blocking"|"advisory",
         "section": str|None, "message": str}

    ``blocking`` 会驱动定向补全；``advisory`` 只进报告。
    """
    sections = tuple(sections)
    strict = strict_mode() if strict is None else strict
    issues: list[dict] = []

    if not doc or not doc.strip():
        return [_issue("empty", "blocking", None, "PRD 输出为空")]

    if not is_contract_document(doc):
        if strict:
            issues.append(_issue(
                "no_contract_markers", "blocking", None,
                "输出未使用契约 SECTION 标记（strict 模式要求）",
            ))
        else:
            issues.append(_issue(
                "legacy_format", "advisory", None,
                "输出未使用契约标记，按 legacy 文档处理（不触发结构重试）",
            ))
        return issues

    bodies = _section_bodies(doc)
    by_number = {s.number: s for s in sections}

    for num, spec in by_number.items():
        if num not in bodies:
            issues.append(_issue(
                "missing_section", "blocking", spec.key,
                f"缺少章节 {num} ({spec.title})",
            ))
            continue
        found_key, body = bodies[num]
        if found_key != spec.key:
            issues.append(_issue(
                "section_id_mismatch", "blocking", spec.key,
                f"章节 {num} 的 id 应为 '{spec.key}'，实际为 '{found_key}'",
            ))
        if PLACEHOLDER_RE.search(body):
            issues.append(_issue(
                "placeholder", "blocking", spec.key,
                f"章节 {num} 含占位符（{PLACEHOLDER_RE.search(body).group(0)}）",
            ))
        if _word_count(body) < spec.min_words:
            issues.append(_issue(
                "too_short", "advisory", spec.key,
                f"章节 {num} 仅 {_word_count(body)} 字，低于建议下限 "
                f"{spec.min_words}",
            ))

    extra = sorted(set(bodies) - set(by_number))
    if extra:
        issues.append(_issue(
            "unknown_section", "advisory", None,
            f"存在契约外章节编号: {', '.join(extra)}",
        ))

    if not doc.rstrip().endswith(SENTINEL):
        issues.append(_issue(
            "missing_sentinel", "blocking", None,
            f"文档末尾缺少结束哨兵 {SENTINEL}（输出可能被截断）",
        ))

    return issues


def blocking_issues(issues: Iterable[dict]) -> list[dict]:
    return [i for i in issues if i.get("severity") == "blocking"]


def missing_section_keys(issues: Iterable[dict]) -> list[str]:
    """从 issue 中提取需要补全的章节 key（保持契约顺序）。"""
    wanted = {
        i.get("section") for i in issues
        if i.get("code") in ("missing_section", "section_id_mismatch")
    }
    return [s.key for s in DEFAULT_SECTIONS if s.key in wanted]


def _issue(code: str, severity: str, section: str | None, message: str) -> dict:
    return {
        "code": code,
        "severity": severity,
        "section": section,
        "message": message,
    }


# ---------------------------------------------------------------------------
# 定向补全
# ---------------------------------------------------------------------------

def build_patch_prompt(
    missing_keys: list[str],
    *,
    spec_content: str,
    doc: str,
    missing_spec_ids: list[str] | None = None,
    contract_text: str = "",
) -> tuple[str, str]:
    """构造「只补缺失章节」的 prompt（system, user）。

    与整篇重写相比：输入更短、失败面更小、旧章节不会因重写而丢失。
    """
    specs = [_SECTIONS_BY_KEY[k] for k in missing_keys if k in _SECTIONS_BY_KEY]
    contract_text = contract_text.strip() or render_contract()
    system_prompt = (
        contract_text
        + "\n\n## PATCH MODE\n"
        "你只输出下列缺失章节，使用契约规定的标记与逐字标题。\n"
        "不要重复已有章节，不要输出解释、道歉或代码块围栏。\n"
    )
    existing = ", ".join(
        f"{num}:{key}" for num, (key, _) in sorted(_section_bodies(doc).items())
    ) or "（无）"
    lines = [
        "# 任务：补齐 PRD 缺失章节（定向补全）",
        "",
        "## 已有章节（不要重复）",
        existing,
        "",
        "## 需要补全的章节",
    ]
    for s in specs:
        lines.append(f"- {s.number} / id={s.key} / 标题: {s.title}")
    if missing_spec_ids:
        lines += [
            "",
            "## 功能需求必须覆盖的 spec 编号",
            ", ".join(missing_spec_ids),
            "（在 04 功能需求章节中逐条出现，行内保留编号）",
        ]
    lines += [
        "",
        "## Specification（原文）",
        "```markdown",
        spec_content[:12000],
        "```",
    ]
    return system_prompt, "\n".join(lines)


def merge_patch(
    doc: str,
    patch: str,
    sections: Iterable[SectionSpec] = DEFAULT_SECTIONS,
) -> str:
    """把补全结果合并回原文档。

    - patch 带契约标记：按章节编号原位替换 / 追加缺失章节
    - patch 无契约标记（legacy 模型）：作为补充章节追加
    - 合并后保证哨兵在最后一行
    """
    sections = tuple(sections)
    if not patch or not patch.strip():
        return ensure_sentinel(doc)
    if not doc or not doc.strip():
        return ensure_sentinel(patch.strip())

    patch_bodies = _section_bodies(patch)
    if not patch_bodies:
        merged = _append_legacy_patch(doc, patch)
        return ensure_sentinel(merged)

    merged = doc
    for num, (key, body) in sorted(patch_bodies.items()):
        block = f"{_marker(num, key)}\n{body.strip()}\n"
        merged = _replace_or_insert_section(merged, num, block)
    return ensure_sentinel(merged)


def ensure_sentinel(doc: str) -> str:
    """保证文档最后一行是哨兵（且正文中只有一份）。"""
    body = doc.replace(SENTINEL, "").rstrip()
    return f"{body}\n{SENTINEL}\n"


def _marker(num: str, key: str) -> str:
    spec = next((s for s in DEFAULT_SECTIONS if s.number == num), None)
    min_words = spec.min_words if spec else 0
    return f"<!-- SECTION:{num} id={key} min_words={min_words} -->"


def _section_spans(doc: str) -> list[tuple[int, int, str]]:
    matches = list(SECTION_RE.finditer(doc))
    spans: list[tuple[int, int, str]] = []
    for idx, m in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(doc)
        sentinel_at = doc.find(SENTINEL, m.end())
        if sentinel_at != -1 and sentinel_at < end:
            end = sentinel_at
        spans.append((m.start(), end, m.group(1)))
    return spans


def _replace_or_insert_section(doc: str, num: str, block: str) -> str:
    spans = _section_spans(doc)
    for start, end, found_num in spans:
        if found_num == num:
            return doc[:start] + block + doc[end:]

    # 新章节：插到哨兵前，保持契约顺序
    order = {s.number: i for i, s in enumerate(DEFAULT_SECTIONS)}
    insert_at = doc.rfind(SENTINEL)
    if insert_at == -1:
        insert_at = len(doc)
    prefix = doc[:insert_at]
    suffix = doc[insert_at:]
    later = [
        s for s in spans
        if order.get(s[2], 99) > order.get(num, 99) and s[0] < insert_at
    ]
    if later:
        pos = min(s[0] for s in later)
        return prefix[:pos] + block + "\n" + prefix[pos:] + suffix
    return prefix.rstrip() + "\n\n" + block + "\n" + suffix


def _append_legacy_patch(doc: str, patch: str) -> str:
    block = "## 补充章节（自动补全）\n\n" + patch.strip() + "\n"
    insert_at = doc.rfind(SENTINEL)
    if insert_at == -1:
        return doc.rstrip() + "\n\n" + block
    return doc[:insert_at].rstrip() + "\n\n" + block + "\n" + doc[insert_at:]
