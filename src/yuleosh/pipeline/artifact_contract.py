#!/usr/bin/env python3

# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""通用产物输出契约（artifact contract）。

把「长文档必须完整」从 prompt 要求变成**可机检契约**：

  输入边界  — 契约渲染进 system prompt（章节骨架 + 结束哨兵 + 失败语义）
  输出骨架  — 每章以 ``<!-- SECTION:NN id=... -->`` 开始
  不变量    — 章节齐全 / 哨兵存在 / 无占位符 / 章节不空
  失败语义  — 缺失章节只做**定向补全**，不整篇重写

本模块是纯逻辑（不调用 LLM）。PRD / Architecture 等产物各自声明
``ArtifactContract``；PRD 的兼容包装见 ``prd_contract.py``。

兼容性
------
历史产物（没有 SECTION 标记）按 ``legacy`` 处理：只记录
``contract_compliance=legacy``，不因缺标记触发重试。设置
``OSH_PRD_CONTRACT_STRICT=1`` 可强制要求标记与哨兵。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

#: 结束哨兵 —— 没收到它 = 输出不完整
SENTINEL = "<!-- END_OF_ARTIFACT -->"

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
    """契约中的一个章节。"""

    number: str          # "01".."NN"
    key: str             # 稳定标识
    title: str           # 逐字标题
    min_words: int       # 建议下限（advisory）
    max_tokens: int      # 定向补全预算


@dataclass(frozen=True)
class ArtifactContract:
    """一份产物的输出契约。"""

    name: str                       # "prd" / "architecture"
    version: str                    # "prd-v1" / "arch-v1"
    sections: tuple[SectionSpec, ...]


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------

def render_contract(contract: ArtifactContract) -> str:
    """渲染契约块：骨架 + 强制规则 + 失败语义。"""
    lines = [
        f"# OUTPUT CONTRACT — {contract.name.upper()} ({contract.version})",
        "以下契约优先级高于其他风格要求。违反任一 MUST 即视为输出不完整。",
        "",
        "## MUST",
        "- 章节集合、顺序、标题必须与下方骨架逐字一致；不得增删章节或改名。",
        "- 每个章节第一行必须是对应的 `<!-- SECTION:NN id=<key> -->` 标记。",
        f"- 文档最后一行必须是 `{SENTINEL}`；不得在其后追加任何内容。",
        "- 禁止占位符（TBD / TODO / 待补充 / 待定 / 同上）；无法确定时写"
        "明确假设并标注 `[ASSUMPTION]`。",
        "- 不要输出契约之外的内容（无前言、无总结、无代码块围栏）。",
        "",
        "## OUTPUT SKELETON",
    ]
    for s in contract.sections:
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


def load_contract_text(
    project_dir: str | Path | None,
    contract: ArtifactContract,
) -> str:
    """返回注入 prompt 的契约文本。

    项目可通过 ``<project>/.yuleosh/prompts/<name>_contract.md`` 覆盖默认
    契约（例如 autosar 项目增加安全章节）。覆盖文件仅替换提示词文本；
    结构校验仍使用 ``contract.sections``（v1 限制）。
    """
    if project_dir:
        override = (
            Path(project_dir) / ".yuleosh" / "prompts"
            / f"{contract.name}_contract.md"
        )
        if override.is_file():
            try:
                text = override.read_text(encoding="utf-8").strip()
                if text:
                    return text
            except OSError:
                pass
    return render_contract(contract)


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
    """返回 ``{key: body}``。"""
    return {key: body for key, body in _section_bodies(doc).values()}


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------

def _word_count(text: str) -> int:
    return len(_CJK_RE.findall(text)) + len(_LATIN_WORD_RE.findall(text))


def validate_contract(
    doc: str,
    contract: ArtifactContract,
    *,
    strict: bool | None = None,
) -> list[dict]:
    """校验产物是否满足契约。

    返回 issue 列表，每项::

        {"code": str, "severity": "blocking"|"advisory",
         "section": str|None, "message": str}
    """
    strict = strict_mode() if strict is None else strict
    issues: list[dict] = []

    if not doc or not doc.strip():
        return [_issue("empty", "blocking", None, f"{contract.name} 输出为空")]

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
    by_number = {s.number: s for s in contract.sections}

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
        placeholder = PLACEHOLDER_RE.search(body)
        if placeholder:
            issues.append(_issue(
                "placeholder", "blocking", spec.key,
                f"章节 {num} 含占位符（{placeholder.group(0)}）",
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


def missing_section_keys(
    issues: Iterable[dict],
    contract: ArtifactContract,
) -> list[str]:
    """从 issue 中提取需要补全的章节 key（保持契约顺序）。"""
    wanted = {
        i.get("section") for i in issues
        if i.get("code") in ("missing_section", "section_id_mismatch")
    }
    return [s.key for s in contract.sections if s.key in wanted]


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
    contract: ArtifactContract,
    spec_content: str,
    doc: str,
    missing_spec_ids: list[str] | None = None,
    contract_text: str = "",
) -> tuple[str, str]:
    """构造「只补缺失章节」的 prompt（system, user）。"""
    by_key = {s.key: s for s in contract.sections}
    specs = [by_key[k] for k in missing_keys if k in by_key]
    contract_text = contract_text.strip() or render_contract(contract)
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
        f"# 任务：补齐 {contract.name} 缺失章节（定向补全）",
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
            "## 必须覆盖的 spec 编号",
            ", ".join(missing_spec_ids),
            "（在对应章节中逐条出现，行内保留编号）",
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
    contract: ArtifactContract,
) -> str:
    """把补全结果合并回原文档。"""
    if not patch or not patch.strip():
        return ensure_sentinel(doc)
    if not doc or not doc.strip():
        return ensure_sentinel(patch.strip())

    patch_bodies = _section_bodies(patch)
    if not patch_bodies:
        return ensure_sentinel(_append_legacy_patch(doc, patch))

    merged = doc
    for num, (key, body) in sorted(patch_bodies.items()):
        block = f"{_marker(num, key, contract)}\n{body.strip()}\n"
        merged = _replace_or_insert_section(merged, num, block, contract)
    return ensure_sentinel(merged)


def ensure_sentinel(doc: str) -> str:
    """保证文档最后一行是哨兵（且正文中只有一份）。"""
    body = doc.replace(SENTINEL, "").rstrip()
    return f"{body}\n{SENTINEL}\n"


def _marker(num: str, key: str, contract: ArtifactContract) -> str:
    spec = next((s for s in contract.sections if s.number == num), None)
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


def _replace_or_insert_section(
    doc: str,
    num: str,
    block: str,
    contract: ArtifactContract,
) -> str:
    spans = _section_spans(doc)
    for start, end, found_num in spans:
        if found_num == num:
            return doc[:start] + block + doc[end:]

    order = {s.number: i for i, s in enumerate(contract.sections)}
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
