"""P0 generation/verification activity result contract tests."""

import json
from dataclasses import replace

import pytest

from yuleosh.pipeline.activity_results import (
    aggregate_activity_gate_status,
    build_activity_results,
)
from yuleosh.pipeline.process_coverage import build_coverage_matrix
from yuleosh.pipeline.session import PipelineSession
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS
from yuleosh.pipeline.verification_independence import record


GENERATION_KEY = "sup4-joint-review"
VERIFICATION_KEY = "sup4-review"
PAIR = tuple(
    activity
    for activity in build_coverage_matrix()
    if activity.step_key in {GENERATION_KEY, VERIFICATION_KEY}
)
AGENTS = {step[0]: step[1] for step in PIPELINE_STEPS}


def _evidence(tmp_path, name):
    path = tmp_path / name
    path.write_text('{"status": "completed"}', encoding="utf-8")
    return str(path)


def _step(step_key, status="completed", output_path=None, cached=False):
    step = {
        "name": step_key,
        "agent": AGENTS[step_key],
        "status": status,
        "started_at": "2026-12-13T10:00:00",
        "completed_at": "2026-12-13T10:01:00" if status != "pending" else None,
        "output_path": output_path,
        "errors": ["generation failed"] if status == "failed" else [],
    }
    if cached:
        step["cached"] = True
    return step


def _completed_pair(tmp_path, cached=False):
    generation_path = _evidence(tmp_path, "joint-review.json")
    verification_path = _evidence(tmp_path, "sup4-review.json")
    steps = [
        _step(GENERATION_KEY, output_path=generation_path, cached=cached),
        _step(VERIFICATION_KEY, output_path=verification_path, cached=cached),
    ]
    ledger = {
        VERIFICATION_KEY: {
            "level": "isolated",
            "channel": "deterministic",
            "step_status": "completed",
            "evidence": verification_path,
        }
    }
    return steps, ledger


def _result(results, step_key):
    return next(result for result in results if result.step_key == step_key)


def test_generation_and_independent_verification_are_required_for_green(tmp_path):
    steps, ledger = _completed_pair(tmp_path)

    results = build_activity_results(steps, ledger, activities=PAIR)
    generation = _result(results, GENERATION_KEY)
    verification = _result(results, VERIFICATION_KEY)

    assert PAIR[0].verified_by == VERIFICATION_KEY
    assert generation.generation_status == "completed"
    assert generation.verification_status == "passed"
    assert generation.status == "passed"
    assert generation.producer == AGENTS[GENERATION_KEY]
    assert generation.verifier == AGENTS[VERIFICATION_KEY]
    assert generation.verification_channel == "deterministic"
    assert len(generation.evidence_refs) == 2
    assert generation.input_digest is None
    assert generation.checker_version is None
    assert verification.generation_status == "not_applicable"
    assert verification.verification_status == "passed"
    assert verification.status == "passed"
    assert aggregate_activity_gate_status(results, activities=PAIR)["G22"] == "passed"


def test_completed_generation_with_failed_verification_fails_gate(tmp_path):
    generation_path = _evidence(tmp_path, "joint-review.json")
    verification_path = _evidence(tmp_path, "sup4-review.json")
    steps = [
        _step(GENERATION_KEY, output_path=generation_path),
        _step(VERIFICATION_KEY, status="failed", output_path=verification_path),
    ]
    ledger = {
        VERIFICATION_KEY: {
            "level": "none",
            "channel": "deterministic",
            "step_status": "failed",
            "reason": "structure check failed",
            "evidence": verification_path,
        }
    }

    results = build_activity_results(steps, ledger, activities=PAIR)

    assert _result(results, GENERATION_KEY).generation_status == "completed"
    assert _result(results, GENERATION_KEY).verification_status == "failed"
    assert _result(results, GENERATION_KEY).status == "failed"
    assert _result(results, VERIFICATION_KEY).status == "failed"
    assert aggregate_activity_gate_status(results, activities=PAIR)["G22"] == "failed"


@pytest.mark.parametrize("missing", ["ledger", "verification_evidence", "generation_evidence"])
def test_missing_verification_record_or_evidence_is_not_green(tmp_path, missing):
    steps, ledger = _completed_pair(tmp_path)
    if missing == "ledger":
        ledger = {}
    elif missing == "verification_evidence":
        steps[1]["output_path"] = str(tmp_path / "absent-review.json")
        ledger[VERIFICATION_KEY]["evidence"] = steps[1]["output_path"]
    else:
        steps[0]["output_path"] = str(tmp_path / "absent-generation.json")

    results = build_activity_results(steps, ledger, activities=PAIR)
    generation = _result(results, GENERATION_KEY)

    assert generation.status != "passed"
    assert generation.status == "unverified"
    if missing == "ledger":
        assert generation.evidence_status == "available"
    else:
        assert generation.evidence_status == "missing"
    assert aggregate_activity_gate_status(results, activities=PAIR)["G22"] == "not-run"


def test_not_run_skipped_failed_and_not_applicable_remain_distinct(tmp_path):
    not_run = build_activity_results([], activities=PAIR)
    assert _result(not_run, GENERATION_KEY).status == "not_run"
    assert _result(not_run, VERIFICATION_KEY).generation_status == "not_applicable"
    assert _result(not_run, VERIFICATION_KEY).verification_status == "not_run"

    skipped_path = _evidence(tmp_path, "skipped.json")
    skipped = build_activity_results([
        _step(GENERATION_KEY, status="skipped", output_path=skipped_path),
        _step(VERIFICATION_KEY, status="skipped", output_path=skipped_path),
    ], activities=PAIR)
    assert _result(skipped, GENERATION_KEY).status == "skipped"
    assert _result(skipped, VERIFICATION_KEY).status == "skipped"

    failed = build_activity_results([
        _step(GENERATION_KEY, status="failed", output_path=skipped_path),
    ], activities=PAIR)
    assert _result(failed, GENERATION_KEY).status == "failed"


def test_diff_pruning_is_reported_as_skipped_not_not_run_or_passed():
    results = build_activity_results(
        [],
        activities=PAIR,
        diff_skip_decisions=[{"step": GENERATION_KEY, "reason": "unchanged inputs"}],
    )

    generation = _result(results, GENERATION_KEY)
    assert generation.generation_status == "skipped"
    assert generation.status == "skipped"
    assert "unchanged inputs" in generation.failure_reasons
    assert aggregate_activity_gate_status(results, activities=PAIR)["G22"] == "not-run"


def test_cached_completion_preserves_result_and_cache_provenance(tmp_path):
    steps, ledger = _completed_pair(tmp_path, cached=True)

    results = build_activity_results(steps, ledger, activities=PAIR)

    assert _result(results, GENERATION_KEY).status == "passed"
    assert _result(results, GENERATION_KEY).cached is True
    assert _result(results, VERIFICATION_KEY).status == "passed"
    assert _result(results, VERIFICATION_KEY).cached is True


def test_missing_activity_in_gate_cannot_be_replaced_by_passed_sibling(tmp_path):
    steps, ledger = _completed_pair(tmp_path)
    results = build_activity_results(steps, ledger, activities=PAIR)
    generation_only = [_result(results, GENERATION_KEY)]

    gate_status = aggregate_activity_gate_status(generation_only, activities=PAIR)

    assert gate_status["G22"] == "not-run"


def test_result_serializes_traceability_and_known_checker_metadata(tmp_path):
    steps, ledger = _completed_pair(tmp_path)
    steps[0]["input_digest"] = "sha256:abc"
    ledger[VERIFICATION_KEY]["checker_version"] = "review-v1"

    results = build_activity_results(steps, ledger, activities=PAIR)
    payload = _result(results, GENERATION_KEY).to_dict()

    assert payload["activity_id"] == GENERATION_KEY
    assert payload["process_id"] == "SUP.4"
    assert payload["gate_id"] == "G22"
    assert payload["verified_by"] == VERIFICATION_KEY
    assert payload["input_digest"] == "sha256:abc"
    assert payload["checker_version"] == "review-v1"
    assert payload["independence_level"] == "isolated"
    assert json.loads(json.dumps(payload))["status"] == "passed"


def test_session_serializes_derived_results_without_mutating_execution_facts(tmp_path, monkeypatch):
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("OSH_SESSIONS_DIR", str(tmp_path / "sessions"))
    session = PipelineSession("activity-results", str(tmp_path / "spec.md"))
    generation_path = _evidence(tmp_path, "session-generation.json")
    verification_path = _evidence(tmp_path, "session-verification.json")
    session.add_step(GENERATION_KEY, AGENTS[GENERATION_KEY], "generate")
    session.add_step(VERIFICATION_KEY, AGENTS[VERIFICATION_KEY], "verify")
    session.steps[0].update(_step(GENERATION_KEY, output_path=generation_path))
    session.steps[1].update(_step(VERIFICATION_KEY, output_path=verification_path))
    verdict = record(session, VERIFICATION_KEY, "completed", verification_path)

    assert verdict["evidence"] == verification_path
    payload = session.to_dict()
    results = payload["activity_results"]
    generation = next(item for item in results if item["step_key"] == GENERATION_KEY)
    verification = next(item for item in results if item["step_key"] == VERIFICATION_KEY)

    assert len(results) == 106
    assert sum(item["activity_id"].endswith(".verify") for item in results) == 2
    assert generation["status"] == "passed"
    assert verification["status"] == "passed"
    assert "generation_status" not in session.steps[0]
    assert "verification_status" not in session.steps[0]
