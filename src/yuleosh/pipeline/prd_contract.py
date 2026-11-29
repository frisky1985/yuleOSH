#!/usr/bin/env python3

# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""PRD 输出契约 (prd-v1)。

通用机制（章节标记 / 结束哨兵 / 校验 / 定向补全）在
``yuleosh.pipeline.artifact_contract``；本模块只声明 PRD 的章节集，
并保留原有函数签名，避免调用方与测试改动。

兼容性：历史无标记产物按 legacy 处理（只记录不重试）；设置
``OSH_PRD_CONTRACT_STRICT=1`` 可强制要求标记与哨兵。
"""

from __future__ import annotations

from yuleosh.pipeline.artifact_contract import (
    SENTINEL,
    ArtifactContract,
    SectionSpec,
    blocking_issues,
    build_patch_prompt as _build_patch_prompt,
    ensure_sentinel,
    is_contract_document,
    load_contract_text as _load_contract_text,
    merge_patch as _merge_patch,
    missing_section_keys as _missing_section_keys,
    parse_section_keys,
    render_contract as _render_contract,
    strict_mode,
    validate_contract as _validate_contract,
)

CONTRACT_VERSION = "prd-v1"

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

PRD_CONTRACT = ArtifactContract("prd", CONTRACT_VERSION, DEFAULT_SECTIONS)


def render_contract(sections: tuple[SectionSpec, ...] = DEFAULT_SECTIONS) -> str:
    return _render_contract(ArtifactContract("prd", CONTRACT_VERSION, tuple(sections)))


def load_contract_text(project_dir=None) -> str:
    return _load_contract_text(project_dir, PRD_CONTRACT)


def validate_contract(
    doc: str,
    sections: tuple[SectionSpec, ...] = DEFAULT_SECTIONS,
    *,
    strict: bool | None = None,
) -> list[dict]:
    contract = ArtifactContract("prd", CONTRACT_VERSION, tuple(sections))
    return _validate_contract(doc, contract, strict=strict)


def missing_section_keys(
    issues,
    sections: tuple[SectionSpec, ...] = DEFAULT_SECTIONS,
) -> list[str]:
    contract = ArtifactContract("prd", CONTRACT_VERSION, tuple(sections))
    return _missing_section_keys(issues, contract)


def build_patch_prompt(
    missing_keys: list[str],
    *,
    spec_content: str,
    doc: str,
    missing_spec_ids: list[str] | None = None,
    contract_text: str = "",
) -> tuple[str, str]:
    return _build_patch_prompt(
        missing_keys,
        contract=PRD_CONTRACT,
        spec_content=spec_content,
        doc=doc,
        missing_spec_ids=missing_spec_ids,
        contract_text=contract_text,
    )


def merge_patch(
    doc: str,
    patch: str,
    sections: tuple[SectionSpec, ...] = DEFAULT_SECTIONS,
) -> str:
    contract = ArtifactContract("prd", CONTRACT_VERSION, tuple(sections))
    return _merge_patch(doc, patch, contract)


__all__ = [
    "CONTRACT_VERSION",
    "DEFAULT_SECTIONS",
    "PRD_CONTRACT",
    "SENTINEL",
    "blocking_issues",
    "build_patch_prompt",
    "ensure_sentinel",
    "is_contract_document",
    "load_contract_text",
    "merge_patch",
    "missing_section_keys",
    "parse_section_keys",
    "render_contract",
    "strict_mode",
    "validate_contract",
]
