"""Deterministic P1 checks for test plans and final reports."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from yuleosh.audit.model import AuditLog
from yuleosh.pipeline.internal_verification import (
    build_execution_facts,
    run_internal_verification,
    verify_final_report,
    verify_test_plan,
)
from yuleosh.pipeline.session import PipelineStepError


VALID_PLAN = """# Test Plan: demo

## 1. Test Strategy
Unit, Integration, and E2E levels are allocated by risk.

## 2. Test Case → Requirement Traceability Matrix
| Requirement ID | SHALL Description | Test Case ID | Test Case Description | Level (Unit/Integration/E2E) | Status | Preconditions | Expected Result | Acceptance Criteria |
|---|---|---|---|---|---|---|---|---|
| RS-001 | Authenticate users | TC-RS-001-1 | Valid login | Unit | planned | User exists | Login succeeds | Success is observed |

## 3. Coverage Targets
Line coverage 90%; branch coverage 80%; requirement coverage 100%.

## 4. Test Environment
pytest and CI runner.
"""

VALID_SPEC = """# Spec
### RS-001: Authentication
- The system SHALL authenticate users.
"""


def _check(report, check_id):
    return next(check for check in report["checks"] if check["id"] == check_id)


def _session(tmp_path, spec_text=VALID_SPEC):
    spec = tmp_path / "spec.md"
    spec.write_text(spec_text)
    return SimpleNamespace(
        name="p1-checks",
        status="completed",
        spec_path=str(spec),
        session_dir=tmp_path,
        steps=[],
        artifacts={},
        errors=[],
        verification_independence={},
        diff_skip_decisions=[],
        run_plan=None,
    )


def _write_plan(tmp_path, content=VALID_PLAN):
    path = tmp_path / "test-plan.md"
    path.write_text(content)
    return path


def _final_session_with_facts(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_AUDIT_ROOT", str(tmp_path / "audit"))
    session = _session(tmp_path)
    artifact = tmp_path / "prd.md"
    artifact.write_text("# PRD\n")
    session.steps = [{
        "step": 1,
        "name": "prd",
        "agent": "小明",
        "status": "completed",
        "output_path": str(artifact),
        "errors": [],
    }]
    session.artifacts = {"prd": str(artifact)}
    facts = build_execution_facts(session)
    facts_path = tmp_path / "final-report-facts.json"
    facts_path.write_text(json.dumps(facts, indent=2))
    report = tmp_path / "final-report.md"
    report.write_text(
        "# Final Report\n\n## Execution Facts\n\n"
        "Machine-readable facts: final-report-facts.json\n"
    )
    return session, report, facts_path, facts


def test_test_plan_verifier_accepts_traceable_plan_with_test_oracles(tmp_path):
    plan = _write_plan(tmp_path)

    report = verify_test_plan(
        plan, [{"name": "RS-001", "shall_statements": ["SHALL authenticate"]}]
    )

    assert report["status"] == "passed"
    assert report["test_case_count"] == 1
    assert report["traced_requirement_ids"] == ["RS-001"]
    assert all(check["passed"] for check in report["checks"])


@pytest.mark.parametrize("mutation,check_id", [
    (lambda text: "", "artifact_nonempty"),
    (lambda text: text.replace("## 3. Coverage Targets", "## 3. Targets"), "required_sections"),
    (lambda text: text.replace("| RS-001 |", "| RS-999 |"), "requirement_traceability"),
    (lambda text: text.replace("TC-RS-001-1", ""), "test_case_rows"),
    (lambda text: text.replace("| Success is observed |", "|  |"), "test_oracles"),
])
def test_test_plan_verifier_rejects_incomplete_or_untraceable_plans(
    tmp_path, mutation, check_id
):
    plan = _write_plan(tmp_path, mutation(VALID_PLAN))

    report = verify_test_plan(
        plan, [{"name": "RS-001", "shall_statements": ["SHALL authenticate"]}]
    )

    assert report["status"] == "failed"
    assert _check(report, check_id)["passed"] is False


def test_internal_verification_writes_evidence_ledger_and_audit_event(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("YULEOSH_AUDIT_ROOT", str(tmp_path / "audit"))
    session = _session(tmp_path)
    plan = _write_plan(tmp_path)

    evidence_path = run_internal_verification(session, "test-planning", plan)

    evidence = json.loads(Path(evidence_path).read_text())
    verdict = session.verification_independence["test-planning.verify"]
    assert evidence["status"] == "passed"
    assert len(evidence["input_digest"]) == 64
    assert verdict["level"] == "isolated"
    assert verdict["verifier"] == "test-planning.verify-checker"
    assert verdict["checker_version"] == "p1-v1"
    assert len(verdict["input_digest"]) == 64
    assert verdict["evidence"] == evidence_path


def test_internal_verification_failure_retains_failed_evidence(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_AUDIT_ROOT", str(tmp_path / "audit"))
    session = _session(tmp_path)
    plan = _write_plan(tmp_path, "# Test Plan\nNo required sections.\n")

    with pytest.raises(PipelineStepError, match="internal verification failed"):
        run_internal_verification(session, "test-planning", plan)

    evidence_path = tmp_path / "test-planning-verification.json"
    verdict = session.verification_independence["test-planning.verify"]
    assert json.loads(evidence_path.read_text())["status"] == "failed"
    assert verdict["level"] == "none"
    assert verdict["evidence"] == str(evidence_path)


def test_final_report_verifier_recomputes_steps_gates_and_artifact_hashes(
    tmp_path, monkeypatch
):
    session, report, _facts_path, _facts = _final_session_with_facts(
        tmp_path, monkeypatch
    )

    result = verify_final_report(session, report)

    assert result["status"] == "passed"
    assert _check(result, "execution_facts")["passed"] is True
    assert _check(result, "artifact_evidence")["passed"] is True
    assert result["actual_facts"]["artifacts"]["prd"]["exists"] is True


def test_final_report_verifier_rejects_narrative_that_contradicts_failed_facts(
    tmp_path, monkeypatch
):
    session, report, facts_path, _facts = _final_session_with_facts(
        tmp_path, monkeypatch
    )
    session.status = "failed"
    session.steps[0]["status"] = "failed"
    facts_path.write_text(json.dumps(build_execution_facts(session), indent=2))
    report.write_text(
        "# Final Report\nPipeline: PASS. All gates passed.\n\n"
        "## Execution Facts\nfinal-report-facts.json\n"
    )

    result = verify_final_report(session, report)

    assert result["status"] == "failed"
    assert result["actual_facts"]["gate_statuses"]["G1"] == "failed"
    assert _check(result, "narrative_claims")["passed"] is False


def test_final_report_verifier_accepts_honest_failed_execution(
    tmp_path, monkeypatch
):
    session, report, facts_path, _facts = _final_session_with_facts(
        tmp_path, monkeypatch
    )
    session.status = "failed"
    session.steps[0]["status"] = "failed"
    facts_path.write_text(json.dumps(build_execution_facts(session), indent=2))
    report.write_text(
        "# Final Report\nPipeline failed; see failed gates below.\n\n"
        "## Execution Facts\nfinal-report-facts.json\n"
    )

    result = verify_final_report(session, report)

    assert result["status"] == "passed"
    assert result["actual_facts"]["gate_statuses"]["G1"] == "failed"
    assert _check(result, "narrative_claims")["passed"] is True


@pytest.mark.parametrize("mutation,check_id", [
    (lambda facts: facts["steps"][0].update(status="failed"), "execution_facts"),
    (lambda facts: facts["gate_statuses"].update(G1="passed"), "execution_facts"),
    (
        lambda facts: facts["artifacts"]["prd"].update(sha256="0" * 64),
        "execution_facts",
    ),
])
def test_final_report_verifier_rejects_tampered_execution_facts(
    tmp_path, monkeypatch, mutation, check_id
):
    session, report, facts_path, facts = _final_session_with_facts(
        tmp_path, monkeypatch
    )
    mutation(facts)
    facts_path.write_text(json.dumps(facts, indent=2))

    result = verify_final_report(session, report)

    assert result["status"] == "failed"
    assert _check(result, check_id)["passed"] is False


def test_final_report_verifier_rejects_missing_facts_or_evidence(
    tmp_path, monkeypatch
):
    session, report, facts_path, _facts = _final_session_with_facts(
        tmp_path, monkeypatch
    )
    facts_path.unlink()
    Path(session.artifacts["prd"]).unlink()

    result = verify_final_report(session, report)

    assert result["status"] == "failed"
    assert _check(result, "execution_facts")["passed"] is False
    assert _check(result, "artifact_evidence")["passed"] is False


def test_final_report_verifier_rejects_broken_audit_hash_chain(
    tmp_path, monkeypatch
):
    session, report, _facts_path, _facts = _final_session_with_facts(
        tmp_path, monkeypatch
    )
    audit = AuditLog(data_root=str(tmp_path / "audit"))
    audit.record(actor="system", action="step.verdict", target="step:prd")
    audit_file = next((tmp_path / "audit" / "audit").glob("*.jsonl"))
    event = json.loads(audit_file.read_text().strip())
    event["actor"] = "tampered"
    audit_file.write_text(json.dumps(event) + "\n")

    result = verify_final_report(session, report)

    assert result["status"] == "failed"
    assert _check(result, "audit_chain")["passed"] is False


def test_final_report_handler_attaches_recomputable_execution_facts(
    tmp_path, monkeypatch
):
    from yuleosh.pipeline.session import PipelineSession
    from yuleosh.pipeline.step_handlers.review import step_final_report

    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("OSH_SESSIONS_DIR", str(tmp_path / "sessions"))
    monkeypatch.setenv("YULEOSH_AUDIT_ROOT", str(tmp_path / "audit"))
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n")
    session = PipelineSession("report-facts", str(spec))
    session.status = "completed"
    llm_result = {
        "content": "# Final Report\nNarrative summary.",
        "model": "mock",
        "usage": {},
    }

    with mock.patch(
        "yuleosh.pipeline.step_handlers.review._call_llm", return_value=llm_result
    ):
        report_path = Path(step_final_report(session))

    assert "final-report-facts.json" in report_path.read_text()
    assert (session.session_dir / "final-report-facts.json").is_file()
    assert verify_final_report(session, report_path)["status"] == "passed"


def test_test_planning_prompt_requires_machine_checkable_test_oracles():
    from yuleosh.pipeline.prompts import build_test_planning_prompt

    system, _user = build_test_planning_prompt(
        spec_content=VALID_SPEC,
        requirements=[{"name": "RS-001", "shall_statements": ["SHALL authenticate"]}],
    )

    for expected in ("Preconditions", "Expected Result", "Acceptance Criteria"):
        assert expected in system


def test_mock_llm_test_plan_satisfies_the_real_deterministic_verifier(tmp_path):
    from yuleosh.pipeline.orchestrator import _mock_llm_client
    from yuleosh.pipeline.prompts import build_test_planning_prompt

    requirements = [{"name": "RS-001", "shall_statements": ["SHALL authenticate"]}]
    system, user = build_test_planning_prompt(
        spec_content=VALID_SPEC, requirements=requirements
    )

    result = _mock_llm_client()(system, user)
    plan = _write_plan(tmp_path, result["content"])
    report = verify_test_plan(plan, requirements)

    assert report["status"] == "passed"
    assert report["traced_requirement_ids"] == ["RS-001"]


def test_mock_llm_test_plan_without_requirements_uses_supplementary_case(tmp_path):
    from yuleosh.pipeline.orchestrator import _mock_llm_client
    from yuleosh.pipeline.prompts import build_test_planning_prompt

    system, user = build_test_planning_prompt(spec_content="# Empty spec", requirements=[])
    result = _mock_llm_client()(system, user)
    plan = _write_plan(tmp_path, result["content"])

    report = verify_test_plan(plan, [])

    assert report["status"] == "passed"
    assert report["traced_requirement_ids"] == []
    assert report["test_case_count"] == 1
