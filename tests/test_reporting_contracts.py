#!/usr/bin/env python3

# @tests src/yuleosh/pipeline/reporting_contracts.py
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""P2: test-planning / final-report 输出契约（单测 + handler 集成）。"""

from pathlib import Path
from unittest import mock

from yuleosh.pipeline.artifact_contract import SENTINEL, validate_contract
from yuleosh.pipeline.reporting_contracts import (
    FINAL_REPORT_CONTRACT,
    FINAL_REPORT_SECTIONS,
    TEST_PLANNING_CONTRACT,
    TEST_PLANNING_SECTIONS,
)
from yuleosh.pipeline.session import PipelineSession
from yuleosh.pipeline.step_handlers.execution import step_test_planning
from yuleosh.pipeline.step_handlers.review import step_final_report


def _doc(sections, *, omit: str | None = None) -> str:
    parts = []
    for s in sections:
        if s.key == omit:
            continue
        parts.append(
            f"<!-- SECTION:{s.number} id={s.key} -->\n"
            f"## {s.title}\n本节内容：{s.key} 的说明与依据。\n"
        )
    parts.append(SENTINEL)
    return "\n".join(parts)


def _section(section) -> str:
    return (
        f"<!-- SECTION:{section.number} id={section.key} -->\n"
        f"## {section.title}\n定向补全的章节内容。\n"
    )


def _result(content: str) -> dict:
    return {
        "content": content,
        "usage": {"total_tokens": 100, "prompt_tokens": 60,
                  "completion_tokens": 40},
        "model": "test-model",
    }


class TestContractDefinitions:
    def test_test_planning_sections_aligned(self):
        keys = [s.key for s in TEST_PLANNING_SECTIONS]
        assert keys == ["strategy", "traceability", "coverage", "environment"]
        assert TEST_PLANNING_CONTRACT.version == "test-plan-v1"

    def test_final_report_sections_aligned(self):
        keys = [s.key for s in FINAL_REPORT_SECTIONS]
        assert keys == ["summary", "result", "findings", "artifacts", "next-steps"]
        assert FINAL_REPORT_CONTRACT.version == "report-v1"

    def test_complete_docs_have_no_blocking_issues(self):
        for contract, sections in (
            (TEST_PLANNING_CONTRACT, TEST_PLANNING_SECTIONS),
            (FINAL_REPORT_CONTRACT, FINAL_REPORT_SECTIONS),
        ):
            issues = validate_contract(_doc(sections), contract)
            assert [i for i in issues if i["severity"] == "blocking"] == []


class TestTestPlanningHandlerContract:
    def test_missing_section_targeted_patch(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OSH_HOME", str(tmp_path))
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        spec = tmp_path / "spec.md"
        spec.write_text(
            "# Spec\n## SR-001\nSR-001: The system SHALL blink LED.\n"
        )
        session = PipelineSession("tp-contract", str(spec))

        coverage = next(s for s in TEST_PLANNING_SECTIONS if s.key == "coverage")
        first = _doc(TEST_PLANNING_SECTIONS, omit="coverage")
        with mock.patch(
            "yuleosh.pipeline.step_handlers.execution._call_llm",
            side_effect=[_result(first), _result(_section(coverage))],
        ) as call:
            out = step_test_planning(session)

        assert call.call_count == 2
        assert "定向补全的章节内容" in Path(out).read_text()
        report = (session.session_dir / "test-plan-contract-report.json").read_text()
        assert '"compliance": "ok"' in report
        assert '"patched_sections": [' in report

    def test_legacy_output_no_extra_call(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OSH_HOME", str(tmp_path))
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        spec = tmp_path / "spec.md"
        spec.write_text("# Spec\nSR-001: The system SHALL x.\n")
        session = PipelineSession("tp-legacy", str(spec))

        with mock.patch(
            "yuleosh.pipeline.step_handlers.execution._call_llm",
            return_value=_result("## 1. Test Strategy\n自由格式\n"),
        ) as call:
            step_test_planning(session)

        assert call.call_count == 1
        report = (session.session_dir / "test-plan-contract-report.json").read_text()
        assert '"compliance": "legacy"' in report


class TestFinalReportHandlerContract:
    def test_missing_section_targeted_patch(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OSH_HOME", str(tmp_path))
        spec = tmp_path / "spec.md"
        spec.write_text("# Spec\n")
        session = PipelineSession("fr-contract", str(spec))

        findings = next(s for s in FINAL_REPORT_SECTIONS if s.key == "findings")
        first = _doc(FINAL_REPORT_SECTIONS, omit="findings")
        with mock.patch(
            "yuleosh.pipeline.step_handlers.review._call_llm",
            side_effect=[_result(first), _result(_section(findings))],
        ) as call:
            out = step_final_report(session)

        assert call.call_count == 2
        assert "定向补全的章节内容" in Path(out).read_text()
        report = (
            session.session_dir / "final-report-contract-report.json"
        ).read_text()
        assert '"compliance": "ok"' in report
