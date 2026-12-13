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
    result = iv.run_internal_verification(session, "architecture", plan_path)
    assert result is None
    assert "architecture.verify" not in session.verification_independence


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
