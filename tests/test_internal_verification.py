"""P1 logical verification activities inside stable pipeline steps."""

import json

import pytest

from yuleosh.pipeline.activity_results import (
    aggregate_activity_gate_status,
    build_activity_results,
)
from yuleosh.pipeline.process_coverage import (
    build_coverage_matrix,
    validate_coverage_matrix,
)
from yuleosh.pipeline.run_plan import build_run_plan, render_run_plan
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS


def _activities(step_key):
    by_id = {activity.activity_id: activity for activity in build_coverage_matrix()}
    return [by_id[step_key], by_id[f"{step_key}.verify"]]


def _completed_step(step_key, output_path):
    return {
        "name": step_key,
        "agent": "Claude",
        "status": "completed",
        "output_path": str(output_path),
        "errors": [],
    }


def _ledger(activity_id, evidence_path, status="completed"):
    return {
        activity_id: {
            "channel": "deterministic",
            "level": "isolated" if status == "completed" else "none",
            "step_status": status,
            "evidence": str(evidence_path),
            "verifier": f"{activity_id}-checker",
            "checker_version": "p1-v1",
            "reason": "" if status == "completed" else "verification failed",
        }
    }


@pytest.mark.parametrize("step_key,gate_id", [
    ("test-planning", "G5"),
    ("final-report", "G24"),
])
def test_internal_verifier_adds_logical_activity_without_adding_pipeline_step(
    step_key, gate_id
):
    matrix = build_coverage_matrix()
    by_id = {activity.activity_id: activity for activity in matrix}
    parent = by_id[step_key]
    verifier = by_id[f"{step_key}.verify"]

    assert len(PIPELINE_STEPS) == 104
    assert len(matrix) == 106
    assert parent.parent_step_key is None
    assert parent.verified_by == verifier.activity_id
    assert verifier.step_key == step_key
    assert verifier.parent_step_key == step_key
    assert verifier.gate_id == gate_id
    assert verifier.activity_type == "verification"
    assert verifier.verification_channel == "deterministic"
    assert verifier.practice_ids == parent.practice_ids
    assert verifier.required_evidence
    assert verifier.to_dict()["parent_step_key"] == step_key
    assert validate_coverage_matrix(matrix) == []


def test_internal_verifier_uses_its_own_ledger_and_checker_identity(tmp_path):
    step_key = "test-planning"
    activities = _activities(step_key)
    plan = tmp_path / "test-plan.md"
    plan.write_text("# Test Plan\n")
    evidence = tmp_path / "test-planning-verification.json"
    evidence.write_text(json.dumps({"status": "completed"}))

    results = build_activity_results(
        [_completed_step(step_key, plan)],
        verification_independence=_ledger(f"{step_key}.verify", evidence),
        activities=activities,
    )
    parent, verifier = results

    assert parent.status == "passed"
    assert parent.generation_status == "completed"
    assert parent.verification_status == "passed"
    assert parent.verified_by == f"{step_key}.verify"
    assert parent.verifier == f"{step_key}.verify-checker"
    assert parent.checker_version == "p1-v1"
    assert verifier.status == "passed"
    assert verifier.generation_status == "not_applicable"
    assert verifier.verification_status == "passed"
    assert verifier.evidence_refs == (str(evidence),)
    assert aggregate_activity_gate_status(results, activities)["G5"] == "passed"


def test_missing_generation_evidence_cannot_be_hidden_by_passing_subactivity(tmp_path):
    step_key = "test-planning"
    activities = _activities(step_key)
    evidence = tmp_path / "verification.json"
    evidence.write_text(json.dumps({"status": "completed"}))

    results = build_activity_results(
        [_completed_step(step_key, tmp_path / "missing-plan.md")],
        verification_independence=_ledger(f"{step_key}.verify", evidence),
        activities=activities,
    )

    assert results[0].status == "unverified"
    assert results[1].status == "passed"
    assert aggregate_activity_gate_status(results, activities)["G5"] == "not-run"


def test_failed_internal_verification_marks_parent_and_gate_failed(tmp_path):
    step_key = "final-report"
    activities = _activities(step_key)
    report = tmp_path / "final-report.md"
    report.write_text("# Final Report\n")
    evidence = tmp_path / "final-report-verification.json"
    evidence.write_text(json.dumps({"status": "failed"}))

    results = build_activity_results(
        [_completed_step(step_key, report)],
        verification_independence=_ledger(
            f"{step_key}.verify", evidence, status="failed"
        ),
        activities=activities,
    )

    assert results[0].status == "failed"
    assert results[0].verification_status == "failed"
    assert results[1].status == "failed"
    assert aggregate_activity_gate_status(results, activities)["G24"] == "failed"


def test_dry_run_renders_internal_verification_with_parent_decision():
    plan = build_run_plan(PIPELINE_STEPS, only=["test-planning"])

    preview = render_run_plan(plan)
    subactivities = {}
    for line in preview.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1].endswith(".verify"):
            subactivities[parts[1]] = parts[0]

    assert subactivities["test-planning.verify"] == "VERIFY"
    assert subactivities["final-report.verify"] == "SKIP"


def test_cached_generation_without_fresh_internal_verdict_is_not_green(tmp_path):
    step_key = "test-planning"
    activities = _activities(step_key)
    plan = tmp_path / "test-plan.md"
    plan.write_text("# Test Plan\n")
    step = _completed_step(step_key, plan)
    step["cached"] = True

    results = build_activity_results([step], activities=activities)

    assert results[0].cached is True
    assert results[0].status == "unverified"
    assert results[1].status == "unverified"
    assert results[1].verification_status == "unverified"
    assert aggregate_activity_gate_status(results, activities)["G5"] == "not-run"
