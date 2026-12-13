"""Orchestrator integration for P1 internal verification activities."""

import json
from pathlib import Path
from unittest.mock import patch

from yuleosh.pipeline.activity_results import build_activity_results
from yuleosh.pipeline.orchestrator import _execute_step
from yuleosh.pipeline.session import PipelineSession
from yuleosh.pipeline.step_handlers.review import step_final_report


VALID_SPEC = """# Spec
### RS-001: Authentication
- The system SHALL authenticate users.
"""
VALID_PLAN = """# Test Plan
## 1. Test Strategy
Unit, Integration, and E2E.
## 2. Test Case → Requirement Traceability Matrix
| Requirement ID | SHALL Description | Test Case ID | Test Case Description | Level (Unit/Integration/E2E) | Status | Preconditions | Expected Result | Acceptance Criteria |
|---|---|---|---|---|---|---|---|---|
| RS-001 | Authenticate | TC-RS-001-1 | Login | Unit | planned | User exists | Login succeeds | Success observed |
## 3. Coverage Targets
Line coverage 90%; branch coverage 80%; requirement coverage 100%.
## 4. Test Environment
pytest.
"""


def _session(tmp_path, monkeypatch, step_key):
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("OSH_SESSIONS_DIR", str(tmp_path / "sessions"))
    monkeypatch.setenv("YULEOSH_AUDIT_ROOT", str(tmp_path / "audit"))
    spec = tmp_path / "spec.md"
    spec.write_text(VALID_SPEC)
    session = PipelineSession(f"internal-{step_key}", str(spec))
    session.add_step(step_key, "Claude", step_key)
    return session


def _execute(session, step_key, handler, from_step=0):
    with (
        patch("yuleosh.pipeline.orchestrator._propagate_step_verdict", return_value="ok"),
        patch("yuleosh.pipeline.step_cache.is_cacheable", return_value=False),
        patch("yuleosh.realtime.emit_pipeline_stage_start"),
        patch("yuleosh.realtime.emit_pipeline_stage_end"),
        patch("yuleosh.realtime.emit_pipeline_file_produced"),
    ):
        return _execute_step(
            session, 0, step_key, "Claude", step_key, handler,
            session.spec_path, str(tmp_project(session)), from_step,
        )


def tmp_project(session):
    return Path(session.session_dir).parent.parent


def _results_by_id(session):
    return {
        result.activity_id: result
        for result in build_activity_results(
            session.steps,
            verification_independence=session.verification_independence,
            artifacts=session.artifacts,
            run_plan=session.run_plan,
        )
    }


def test_execute_step_runs_test_plan_verifier_after_generation(tmp_path, monkeypatch):
    session = _session(tmp_path, monkeypatch, "test-planning")

    def handler(current):
        path = current.session_dir / "test-plan.md"
        path.write_text(VALID_PLAN)
        return str(path)

    outcome = _execute(session, "test-planning", handler)

    results = _results_by_id(session)
    verdict = session.verification_independence["test-planning.verify"]
    assert outcome == "ok"
    assert session.steps[0]["status"] == "completed"
    assert results["test-planning"].status == "passed"
    assert results["test-planning.verify"].status == "passed"
    assert results["test-planning.verify"].input_digest == verdict["input_digest"]
    assert verdict["level"] == "isolated"
    assert Path(verdict["evidence"]).is_file()


def test_execute_step_fails_parent_and_preserves_failed_subactivity_evidence(
    tmp_path, monkeypatch
):
    session = _session(tmp_path, monkeypatch, "test-planning")

    def handler(current):
        path = current.session_dir / "test-plan.md"
        path.write_text("# Test Plan\nIncomplete\n")
        return str(path)

    outcome = _execute(session, "test-planning", handler)

    results = _results_by_id(session)
    verdict = session.verification_independence["test-planning.verify"]
    assert outcome == "failed"
    assert session.steps[0]["status"] == "failed"
    assert results["test-planning"].status == "failed"
    assert results["test-planning.verify"].status == "failed"
    assert verdict["level"] == "none"
    assert json.loads(Path(verdict["evidence"]).read_text())["status"] == "failed"


def test_resume_skip_marks_internal_verifier_skipped(tmp_path, monkeypatch):
    session = _session(tmp_path, monkeypatch, "test-planning")

    def handler(_current):
        raise AssertionError("resume-skipped handler must not execute")

    outcome = _execute(session, "test-planning", handler, from_step=2)

    results = _results_by_id(session)
    verdict = session.verification_independence["test-planning.verify"]
    assert outcome == "ok"
    assert session.steps[0]["status"] == "skipped"
    assert results["test-planning"].status == "skipped"
    assert results["test-planning.verify"].status == "skipped"
    assert verdict["level"] == "none"
    assert "resume" in verdict["reason"]


def test_final_report_step_passes_with_recomputable_facts(tmp_path, monkeypatch):
    session = _session(tmp_path, monkeypatch, "final-report")
    llm_result = {
        "content": "# Final Report\nNarrative.",
        "model": "mock",
        "usage": {},
    }

    with patch(
        "yuleosh.pipeline.step_handlers.review._call_llm", return_value=llm_result
    ):
        outcome = _execute(session, "final-report", step_final_report)

    results = _results_by_id(session)
    assert outcome == "ok"
    assert session.steps[0]["status"] == "completed"
    assert results["final-report"].status == "passed"
    assert results["final-report.verify"].status == "passed"
    assert (session.session_dir / "final-report-verification.json").is_file()


def test_final_report_step_fails_when_execution_facts_are_tampered(
    tmp_path, monkeypatch
):
    session = _session(tmp_path, monkeypatch, "final-report")
    llm_result = {
        "content": "# Final Report\nNarrative.",
        "model": "mock",
        "usage": {},
    }

    def tampering_handler(current):
        report = step_final_report(current)
        facts_path = current.session_dir / "final-report-facts.json"
        facts = json.loads(facts_path.read_text())
        facts["session_status"] = "failed"
        facts_path.write_text(json.dumps(facts))
        return report

    with patch(
        "yuleosh.pipeline.step_handlers.review._call_llm", return_value=llm_result
    ):
        outcome = _execute(session, "final-report", tampering_handler)

    results = _results_by_id(session)
    verdict = session.verification_independence["final-report.verify"]
    assert outcome == "failed"
    assert session.steps[0]["status"] == "failed"
    assert results["final-report"].status == "failed"
    assert results["final-report.verify"].status == "failed"
    assert verdict["level"] == "none"
    assert Path(verdict["evidence"]).is_file()
