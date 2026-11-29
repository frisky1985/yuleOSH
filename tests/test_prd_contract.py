#!/usr/bin/env python3

# @tests src/yuleosh/pipeline/prd_contract.py
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""PRD 输出契约 (prd-v1) 单测。

覆盖：
  - render_contract: 章节骨架 + 结束哨兵
  - validate_contract: 缺章 / 缺哨兵 / 占位符 / legacy / strict
  - merge_patch: 原位替换 / 追加缺失章节 / legacy 补丁 / 哨兵归一
  - step_hermes_prd 集成: 合规一次通过；缺章走定向补全而非整篇重写
"""

import json
from unittest import mock

from yuleosh.pipeline.prd_contract import (
    DEFAULT_SECTIONS,
    SENTINEL,
    ensure_sentinel,
    is_contract_document,
    merge_patch,
    missing_section_keys,
    render_contract,
    validate_contract,
)

BODY = "本段为契约测试正文，描述产品范围、目标与验收口径，字数足够用于结构校验。" * 3


def _section(num: str, key: str, title: str, body: str = BODY) -> str:
    return f"<!-- SECTION:{num} id={key} -->\n## {title}\n{body}\n"


def _valid_prd(*, omit: str | None = None, sentinel: bool = True) -> str:
    parts = []
    for s in DEFAULT_SECTIONS:
        if s.key == omit:
            continue
        parts.append(_section(s.number, s.key, s.title))
    if sentinel:
        parts.append(SENTINEL)
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# render_contract
# ---------------------------------------------------------------------------

class TestRenderContract:
    def test_every_section_has_marker_and_sentinel(self):
        text = render_contract()
        for s in DEFAULT_SECTIONS:
            assert f"<!-- SECTION:{s.number} id={s.key}" in text
        assert SENTINEL in text

    def test_contract_declares_version(self):
        assert "prd-v1" in render_contract()


# ---------------------------------------------------------------------------
# validate_contract
# ---------------------------------------------------------------------------

class TestValidateContract:
    def test_valid_document_has_no_blocking_issue(self):
        issues = validate_contract(_valid_prd())
        assert [i for i in issues if i["severity"] == "blocking"] == []

    def test_missing_chapter_is_blocking(self):
        issues = validate_contract(_valid_prd(omit="ac"))
        codes = {(i["code"], i["section"]) for i in issues}
        assert ("missing_section", "ac") in codes
        assert missing_section_keys(issues) == ["ac"]

    def test_missing_sentinel_is_blocking(self):
        issues = validate_contract(_valid_prd(sentinel=False))
        assert any(i["code"] == "missing_sentinel" for i in issues)

    def test_placeholder_is_blocking(self):
        doc = _valid_prd().replace(BODY, "待补充", 1)
        issues = validate_contract(doc)
        assert any(i["code"] == "placeholder" for i in issues)

    def test_legacy_document_not_blocking(self):
        issues = validate_contract("# PRD\n## 1. 概述\n内容\n")
        assert [i for i in issues if i["severity"] == "blocking"] == []
        assert any(i["code"] == "legacy_format" for i in issues)

    def test_strict_mode_requires_markers(self):
        issues = validate_contract("# PRD\n内容\n", strict=True)
        assert any(i["code"] == "no_contract_markers" for i in issues)

    def test_empty_document(self):
        issues = validate_contract("")
        assert issues and issues[0]["code"] == "empty"

    def test_is_contract_document(self):
        assert is_contract_document(_valid_prd())
        assert not is_contract_document("# PRD\n")


# ---------------------------------------------------------------------------
# merge_patch
# ---------------------------------------------------------------------------

class TestMergePatch:
    def test_replace_existing_section_in_place(self):
        doc = _valid_prd()
        patch = _section("02", "goals", "2. 目标与成功指标 (Goals & Success Metrics)",
                         "新的目标内容。")
        merged = merge_patch(doc, patch)
        section = merged.split("<!-- SECTION:02")[1].split("<!-- SECTION:03")[0]
        assert "新的目标内容" in section
        assert merged.count("<!-- SECTION:02") == 1

    def test_insert_missing_section_before_sentinel(self):
        doc = _valid_prd(omit="ac")
        patch = _section("06", "ac", "6. 验收标准 (Acceptance Criteria)")
        merged = merge_patch(doc, patch)
        assert "<!-- SECTION:06 id=ac" in merged
        assert merged.rstrip().endswith(SENTINEL)
        before_sentinel = merged.split(SENTINEL)[0]
        assert "<!-- SECTION:06 id=ac" in before_sentinel

    def test_legacy_patch_appended_under_supplement_heading(self):
        doc = _valid_prd()
        merged = merge_patch(doc, "### 4.9 补充需求 (SW-004)\n| FR-020 | 防夹 | P0 |")
        assert "补充章节" in merged
        assert "SW-004" in merged
        assert merged.rstrip().endswith(SENTINEL)

    def test_sentinel_deduplicated(self):
        merged = ensure_sentinel(f"# PRD\n{SENTINEL}\n正文\n{SENTINEL}")
        assert merged.count(SENTINEL) == 1
        assert merged.rstrip().endswith(SENTINEL)


# ---------------------------------------------------------------------------
# step_hermes_prd integration
# ---------------------------------------------------------------------------

def _mk_session(tmp_path, spec_text: str):
    from yuleosh.pipeline.session import PipelineSession

    spec = tmp_path / "spec.md"
    spec.write_text(spec_text)
    return PipelineSession("test-prd-contract", str(spec))


def _llm_result(content: str):
    return {
        "content": content,
        "model": "mock",
        "usage": {"total_tokens": 10, "prompt_tokens": 6, "completion_tokens": 4},
    }


class TestStepHermesPrdContract:
    def test_compliant_prd_single_call_and_report(self, tmp_path):
        from yuleosh.pipeline.step_handlers.analysis import step_hermes_prd

        session = _mk_session(tmp_path, "# 示例规格\n\n本产品为演示用途。\n")
        with mock.patch("yuleosh.pipeline.step_handlers.analysis._parse_spec") as mp:
            mp.return_value = {"requirements": [], "scenarios": []}
            with mock.patch("yuleosh.pipeline.step_handlers.analysis._call_llm") as ml:
                ml.return_value = _llm_result(_valid_prd())
                step_hermes_prd(session)

        assert ml.call_count == 1
        report = json.loads(
            (session.session_dir / "prd-contract-report.json").read_text()
        )
        assert report["contract_version"] == "prd-v1"
        assert report["compliance"] == "ok"
        assert not (session.session_dir / "prd-coverage-gap.json").exists()

    def test_missing_chapter_patched_not_regenerated(self, tmp_path):
        """缺 02 章 → 第二次调用是定向补全，合并后不再缺章（2 次调用）。"""
        from yuleosh.pipeline.step_handlers.analysis import step_hermes_prd

        session = _mk_session(tmp_path, "# 示例规格\n\n本产品为演示用途。\n")
        first = _valid_prd(omit="goals")
        patch = _section(
            "02", "goals", "2. 目标与成功指标 (Goals & Success Metrics)",
            "补充的目标与成功指标。",
        )
        calls = []

        def _side_effect(session_, system, user, **kwargs):
            calls.append(user)
            return _llm_result(first if len(calls) == 1 else patch)

        with mock.patch("yuleosh.pipeline.step_handlers.analysis._parse_spec") as mp:
            mp.return_value = {"requirements": [], "scenarios": []}
            with mock.patch("yuleosh.pipeline.step_handlers.analysis._call_llm") as ml:
                ml.side_effect = _side_effect
                step_hermes_prd(session)

        assert ml.call_count == 2
        assert "PATCH MODE" in calls[1] or "定向补全" in calls[1]
        prd = (session.session_dir / "prd.md").read_text()
        assert prd.count("<!-- SECTION:02") == 1
        assert "补充的目标与成功指标" in prd
        assert not (session.session_dir / "prd-coverage-gap.json").exists()
