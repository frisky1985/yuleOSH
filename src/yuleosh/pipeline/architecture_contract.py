#!/usr/bin/env python3

# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Architecture 输出契约 (arch-v1)。

架构文档是 codegen 的直接上游：缺章 / 截断会导致接口漂移与实现返工。
章节集参考 ASPICE SWE.2 的架构设计要素（模块、接口、运行时、
错误处理、资源预算、需求追溯）。
"""

from __future__ import annotations

from yuleosh.pipeline.artifact_contract import (
    ArtifactContract,
    SectionSpec,
    build_patch_prompt as _build_patch_prompt,
    is_contract_document,
    load_contract_text as _load_contract_text,
    merge_patch as _merge_patch,
    missing_section_keys as _missing_section_keys,
    render_contract as _render_contract,
    validate_contract as _validate_contract,
)

CONTRACT_VERSION = "arch-v1"

#: arch-v1 标准章节集。顺序即输出顺序；与 build_architecture_prompt
#: 既有的 1~6 条要求一一对应，避免出现两套互相竞争的大纲。
DEFAULT_SECTIONS: tuple[SectionSpec, ...] = (
    SectionSpec("01", "overview", "1. 项目概览与技术栈 (Project Overview)", 150, 1200),
    SectionSpec("02", "structure", "2. 目录结构与模块职责 (Directory Structure)", 150, 1800),
    SectionSpec("03", "contexts", "3. 限界上下文与领域边界 (Bounded Contexts)", 120, 1500),
    SectionSpec("04", "adr", "4. 架构决策记录 (Architecture Decision Records)", 200, 2000),
    SectionSpec("05", "design", "5. 关键设计考量 (Key Design Considerations)", 150, 1800),
    SectionSpec("06", "units", "6. 设计单元与接口 (Design Units & Interfaces)", 200, 2500),
)

ARCHITECTURE_CONTRACT = ArtifactContract("architecture", CONTRACT_VERSION, DEFAULT_SECTIONS)


def render_contract(sections: tuple[SectionSpec, ...] = DEFAULT_SECTIONS) -> str:
    contract = ArtifactContract("architecture", CONTRACT_VERSION, tuple(sections))
    return _render_contract(contract)


def load_contract_text(project_dir=None) -> str:
    return _load_contract_text(project_dir, ARCHITECTURE_CONTRACT)


def validate_contract(
    doc: str,
    sections: tuple[SectionSpec, ...] = DEFAULT_SECTIONS,
    *,
    strict: bool | None = None,
) -> list[dict]:
    contract = ArtifactContract("architecture", CONTRACT_VERSION, tuple(sections))
    return _validate_contract(doc, contract, strict=strict)


def missing_section_keys(
    issues,
    sections: tuple[SectionSpec, ...] = DEFAULT_SECTIONS,
) -> list[str]:
    contract = ArtifactContract("architecture", CONTRACT_VERSION, tuple(sections))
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
        contract=ARCHITECTURE_CONTRACT,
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
    contract = ArtifactContract("architecture", CONTRACT_VERSION, tuple(sections))
    return _merge_patch(doc, patch, contract)


__all__ = [
    "ARCHITECTURE_CONTRACT",
    "CONTRACT_VERSION",
    "DEFAULT_SECTIONS",
    "build_patch_prompt",
    "is_contract_document",
    "load_contract_text",
    "merge_patch",
    "missing_section_keys",
    "render_contract",
    "validate_contract",
]
