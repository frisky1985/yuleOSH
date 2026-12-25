"""P1 internal verifier orchestration contract.

``run_internal_verification`` runs after a generation handler succeeds and is
the fail-closed gate: a generated artifact only turns the step green when the
deterministic checker passes and leaves an evidence record keyed by the child
activity_id (not the parent step_key).
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from yuleosh.pipeline import internal_verification as iv
from yuleosh.pipeline.session import PipelineSession, PipelineStepError
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS

AGENTS = {step[0]: step[1] for step in PIPELINE_STEPS}

SPEC = """# Project Specification

### SR-001: Power-on self test
- The system SHALL run a self-test on power-on.

### SR-002: Watchdog feed
- The firmware SHALL feed the watchdog every 100ms.
"""

VALID_PLAN = """# Test Plan: demo

## Test Strategy
Unit + integration + E2E allocation.

## Traceability Matrix

| Requirement ID | Test Case ID | Level | Status | Preconditions | Expected Result | Acceptance Criteria |
|---|---|---|---|---|---|---|
| SR-001 | TC-SR-001-1 | Unit | passed | power applied | self-test runs | self-test completes |
| SR-002 | TC-SR-002-1 | Integration | passed | clock running | watchdog fed | no reset occurs |

## Coverage Targets
- Unit: 80%
- Integration: 100%
- E2E: 100%

## Test Environment
QEMU + host compiler.
"""


@pytest.fixture()
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("OSH_SESSIONS_DIR", str(tmp_path / "sessions"))
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC, encoding="utf-8")
    s = PipelineSession("iv-run", str(spec))
    return s


def _write_plan(session, text: str) -> str:
    path = session.session_dir / "test-plan.md"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_run_internal_verification_passes_and_records_child_ledger(session):
    plan_path = _write_plan(session, VALID_PLAN)

    evidence = iv.run_internal_verification(session, "test-planning", plan_path)

    assert evidence is not None
    assert Path(evidence).is_file()
    payload = json.loads(Path(evidence).read_text(encoding="utf-8"))
    assert payload["status"] == "passed"

    # Ledger is keyed by the child activity_id, NOT the parent step_key.
    ledger = session.verification_independence
    assert "test-planning.verify" in ledger
    assert "test-planning" not in ledger
    child = ledger["test-planning.verify"]
    assert child["level"] == "isolated"
    assert child["channel"] == "deterministic"
    assert child["step_status"] == "completed"
    assert child["verifier"] == "test-planning.verify-checker"
    assert child["checker_version"] == "p1-v1"
    expected_digest = "sha256:" + hashlib.sha256(
        Path(plan_path).read_bytes()).hexdigest()
    assert child["input_digest"] == expected_digest
    assert child["evidence"] == evidence


def test_run_internal_verification_fails_closed_on_bad_plan(session):
    bad = VALID_PLAN.replace("## Test Environment", "## Not The Environment")
    plan_path = _write_plan(session, bad)

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(session, "test-planning", plan_path)

    evidence = session.session_dir / "test-planning-verification.json"
    assert evidence.is_file()
    payload = json.loads(evidence.read_text(encoding="utf-8"))
    assert payload["status"] == "failed"
    child = session.verification_independence["test-planning.verify"]
    assert child["step_status"] == "failed"
    assert child["level"] == "none"


def test_run_internal_verification_is_noop_for_unrelated_steps(session):
    plan_path = _write_plan(session, VALID_PLAN)
    result = iv.run_internal_verification(session, "development", plan_path)
    assert result is None
    assert "development.verify" not in session.verification_independence


def test_run_internal_verification_passes_final_report_with_facts(session):
    arch = session.session_dir / "architecture.md"
    arch.write_text("# arch", encoding="utf-8")
    report = session.session_dir / "final-report.md"
    report.write_text("# Final Report\n\nbody\n", encoding="utf-8")
    session.add_step("architecture", AGENTS["architecture"], "arch")
    session.add_step("final-report", AGENTS["final-report"], "report")
    session.steps[0].update({"name": "architecture", "status": "completed",
                             "output_path": str(arch)})
    session.steps[1].update({"name": "final-report", "status": "completed",
                             "output_path": str(report)})
    session.set_artifact("architecture", str(arch))
    session.set_artifact("final-report", str(report))

    iv.attach_execution_facts(session, str(report))
    evidence = iv.run_internal_verification(session, "final-report", str(report))

    assert evidence is not None
    payload = json.loads(Path(evidence).read_text(encoding="utf-8"))
    assert payload["status"] == "passed"
    assert session.verification_independence["final-report.verify"]["step_status"] == "completed"


def test_run_internal_verification_fails_final_report_without_facts(session):
    report = session.session_dir / "final-report.md"
    report.write_text("# Final Report\n\nno facts\n", encoding="utf-8")
    session.add_step("final-report", AGENTS["final-report"], "report")
    session.steps[0].update({"name": "final-report", "status": "completed",
                             "output_path": str(report)})
    session.set_artifact("final-report", str(report))

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(session, "final-report", str(report))


# ---------------------------------------------------------------------------
# verify_super_analysis — per-section trace uniqueness
# ---------------------------------------------------------------------------

def _super_doc(session, understanding: str, priority: str) -> str:
    return f"""# S.U.P.E.R Analysis

> Source spec: {session.spec_path}

## S — Situation
Context.

## U — Understanding
{understanding}

## P — Problem
Objectives.

## E — Execution
Milestones.

## R — Resources
Tools.

## P — Priority
{priority}
"""


def test_verify_super_analysis_allows_same_requirement_in_understanding_and_priority(
        session, tmp_path):
    """同一个需求在 Understanding 与 Priority 各出现一次是提示词要求的合法输出。"""
    doc = _super_doc(
        session,
        "- SR-001 — power-on self test is mandatory\n- SR-002 — watchdog feed is mandatory",
        "- SR-001 — P0\n- SR-002 — P1",
    )
    path = tmp_path / "super-analysis.md"
    path.write_text(doc, encoding="utf-8")

    result = iv.verify_super_analysis(session, str(path))

    assert result["status"] == "passed"
    check = next(c for c in result["checks"] if c["name"] == "trace_rows_unique")
    assert check["passed"] is True


def test_verify_super_analysis_rejects_duplicate_trace_within_one_section(
        session, tmp_path):
    """同一章节内重复追溯同一需求仍必须失败。"""
    doc = _super_doc(
        session,
        "- SR-001 — power-on self test\n- SR-001 — power-on self test (again)\n- SR-002 — watchdog",
        "- SR-001 — P0\n- SR-002 — P1",
    )
    path = tmp_path / "super-analysis.md"
    path.write_text(doc, encoding="utf-8")

    result = iv.verify_super_analysis(session, str(path))

    assert result["status"] == "failed"
    check = next(c for c in result["checks"] if c["name"] == "trace_rows_unique")
    assert check["passed"] is False
    assert "SR-001" in check["detail"]


# ---------------------------------------------------------------------------
# Compound requirement IDs (BCM-LIGHT-001 …)
# ---------------------------------------------------------------------------

COMPOUND_SPEC = """# BCM Specification

### BCM-LIGHT-001: Headlight Control
- The system SHALL control low beam via PWM.

### BCM-WIPER-001: Wiper Speed Control
- The system SHALL control wiper motor speeds.
"""

COMPOUND_PRD = """# PRD: bcm

> Generated from spec: {spec_path}

## Product Overview
BCM body controller.

## Goals & Success Metrics
- Wake-up under 50 ms.

## User Stories
### US-01: 前照灯 (BCM-LIGHT-001)

## Functional Requirements

### 3.1 前照灯控制 (BCM-LIGHT-001)

| 需求 ID | 描述 | 优先级 | 实现说明 |
|---|---|---|---|
| FR-001 | The system SHALL control low beam via PWM | P0 | duty mapping |

### 4.1 雨刮速度控制 (BCM-WIPER-001)

| 需求 ID | 描述 | 优先级 | 实现说明 |
|---|---|---|---|
| FR-002 | The system SHALL control wiper motor speeds | P0 | speed table |

## Non-Functional Requirements
- Real-time: 10 ms task cycle.

## Acceptance Criteria
- AC-01: low beam within 50 ms.

## Out of Scope
- Rear wiper.
"""


@pytest.fixture()
def compound_session(tmp_path, monkeypatch):
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("OSH_SESSIONS_DIR", str(tmp_path / "sessions"))
    spec = tmp_path / "spec.md"
    spec.write_text(COMPOUND_SPEC, encoding="utf-8")
    return PipelineSession("iv-compound", str(spec))


def test_verify_super_analysis_recognizes_compound_requirement_ids(
        compound_session, tmp_path):
    """中间段超过 4 个字母的需求 ID (BCM-LIGHT-001) 不能被追溯正则漏掉。"""
    doc = _super_doc(
        compound_session,
        "- BCM-LIGHT-001 — headlight is contractual\n"
        "- BCM-WIPER-001 — wiper speed is contractual",
        "- BCM-LIGHT-001 — P0\n- BCM-WIPER-001 — P1",
    )
    path = tmp_path / "super-analysis.md"
    path.write_text(doc, encoding="utf-8")

    result = iv.verify_super_analysis(compound_session, str(path))

    assert result["status"] == "passed"
    assert result["requirement_ids"] == ["BCM-LIGHT-001", "BCM-WIPER-001"]


def test_verify_prd_accepts_compound_requirement_ids(compound_session, tmp_path):
    """PRD 用 (BCM-LIGHT-001) 标注章节时，不得被判成 invented spec section。"""
    doc = COMPOUND_PRD.format(spec_path=compound_session.spec_path)
    path = tmp_path / "prd.md"
    path.write_text(doc, encoding="utf-8")

    result = iv.verify_prd(compound_session, str(path))

    failed = [c for c in result["checks"] if not c["passed"]]
    assert result["status"] == "passed", failed
    assert "BCM-LIGHT-001" in result["requirement_ids"]
    assert result["uncovered_shalls"] == []
