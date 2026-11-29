#!/usr/bin/env python3

# @tests src/yuleosh/pipeline/artifact_contract.py
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""通用产物契约 (artifact_contract) + architecture 契约单测。"""

from yuleosh.pipeline.architecture_contract import (
    CONTRACT_VERSION as ARCH_VERSION,
    DEFAULT_SECTIONS as ARCH_SECTIONS,
    load_contract_text as load_arch_contract,
    merge_patch as merge_arch_patch,
    missing_section_keys as arch_missing_keys,
    validate_contract as validate_arch,
)
from yuleosh.pipeline.artifact_contract import (
    SENTINEL,
    ArtifactContract,
    SectionSpec,
    ensure_sentinel,
    is_contract_document,
    render_contract,
)

BODY = "本节描述系统行为、接口与约束，内容足够用于结构校验。" * 4

DEMO = ArtifactContract(
    "demo",
    "demo-v1",
    (
        SectionSpec("01", "overview", "1. 概览", 10, 500),
        SectionSpec("02", "design", "2. 设计", 10, 500),
    ),
)


def _section(num: str, key: str, title: str, body: str = BODY) -> str:
    return f"<!-- SECTION:{num} id={key} -->\n## {title}\n{body}\n"


def _demo_doc(*, omit: str | None = None, sentinel: bool = True) -> str:
    parts = []
    for s in DEMO.sections:
        if s.key == omit:
            continue
        parts.append(_section(s.number, s.key, s.title))
    if sentinel:
        parts.append(SENTINEL)
    return "\n".join(parts)


class TestGenericContract:
    def test_render_contains_name_version_sections_sentinel(self):
        text = render_contract(DEMO)
        assert "DEMO (demo-v1)" in text
        assert "<!-- SECTION:01 id=overview" in text
        assert "<!-- SECTION:02 id=design" in text
        assert SENTINEL in text

    def test_valid_document_passes(self):
        from yuleosh.pipeline.artifact_contract import validate_contract

        issues = validate_contract(_demo_doc(), DEMO)
        assert [i for i in issues if i["severity"] == "blocking"] == []

    def test_missing_section_blocking(self):
        from yuleosh.pipeline.artifact_contract import validate_contract

        issues = validate_contract(_demo_doc(omit="design"), DEMO)
        assert any(i["code"] == "missing_section" for i in issues)

    def test_missing_sentinel_blocking(self):
        from yuleosh.pipeline.artifact_contract import validate_contract

        issues = validate_contract(_demo_doc(sentinel=False), DEMO)
        assert any(i["code"] == "missing_sentinel" for i in issues)

    def test_legacy_format_not_blocking(self):
        from yuleosh.pipeline.artifact_contract import validate_contract

        issues = validate_contract("# Demo\n自由格式\n", DEMO)
        assert [i for i in issues if i["severity"] == "blocking"] == []

    def test_ensure_sentinel_deduplicates(self):
        doc = ensure_sentinel(f"# X\n{SENTINEL}\n正文\n{SENTINEL}")
        assert doc.count(SENTINEL) == 1
        assert doc.rstrip().endswith(SENTINEL)


class TestArchitectureContract:
    def test_sections_are_unique_and_ordered(self):
        numbers = [s.number for s in ARCH_SECTIONS]
        keys = [s.key for s in ARCH_SECTIONS]
        assert numbers == [f"{i:02d}" for i in range(1, len(ARCH_SECTIONS) + 1)]
        assert len(keys) == len(set(keys))

    def test_version(self):
        assert ARCH_VERSION == "arch-v1"

    def test_missing_chapter_detected(self):
        doc = "\n".join(
            _section(s.number, s.key, s.title)
            for s in ARCH_SECTIONS if s.key != "contexts"
        ) + f"\n{SENTINEL}\n"
        issues = validate_arch(doc)
        assert arch_missing_keys(issues) == ["contexts"]

    def test_patch_merges_missing_chapter(self):
        doc = "\n".join(
            _section(s.number, s.key, s.title)
            for s in ARCH_SECTIONS if s.key != "adr"
        ) + f"\n{SENTINEL}\n"
        patch = _section("04", "adr", "4. 架构决策记录 (Architecture Decision Records)",
                         "ADR-001: 采用分层架构。")
        merged = merge_arch_patch(doc, patch)
        assert merged.count("<!-- SECTION:04") == 1
        assert "ADR-001" in merged
        assert merged.rstrip().endswith(SENTINEL)
        assert [i for i in validate_arch(merged) if i["severity"] == "blocking"] == []

    def test_project_override(self, tmp_path):
        override = tmp_path / ".yuleosh" / "prompts"
        override.mkdir(parents=True)
        (override / "architecture_contract.md").write_text("# 自定义架构契约\n")
        assert load_arch_contract(tmp_path) == "# 自定义架构契约"

    def test_default_when_no_override(self, tmp_path):
        text = load_arch_contract(tmp_path)
        assert "OUTPUT CONTRACT" in text
        assert is_contract_document(text)
