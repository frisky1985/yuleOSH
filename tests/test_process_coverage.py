"""P0 process-domain coverage matrix contract tests."""

from dataclasses import replace

import pytest

from yuleosh.compliance.compliance_checker import _merge_profiles
from yuleosh.evidence.aspice_check import ASPICE_FULL_PROFILES
from yuleosh.pipeline.gates import GATES
from yuleosh.pipeline.process_coverage import (
    build_coverage_matrix,
    validate_coverage_matrix,
)
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS


def _by_step(matrix):
    return {activity.step_key: activity for activity in matrix}


def test_matrix_covers_every_registered_step_exactly_once_in_pipeline_order():
    matrix = build_coverage_matrix()

    step_keys = [step[0] for step in PIPELINE_STEPS]
    parents = [activity for activity in matrix if activity.parent_step_key is None]
    assert len(matrix) == 114
    assert len(parents) == 104
    # Top-level steps remain unique and in PIPELINE_STEPS order.
    assert [activity.step_key for activity in parents] == step_keys
    assert [activity.activity_id for activity in parents] == step_keys
    assert {activity.gate_id for activity in matrix} == {
        gate["gate"] for gate in GATES
    }
    assert len(GATES) == 25
    assert validate_coverage_matrix(matrix) == []


def test_internal_verifier_children_close_the_unlinked_generation_gap():
    matrix = build_coverage_matrix()
    by_id = {activity.activity_id: activity for activity in matrix}

    children = [a for a in matrix if a.parent_step_key is not None]
    assert {a.activity_id for a in children} == {
        "test-planning.verify",
        "final-report.verify",
        "sys-requirements.verify",
        "sys-architecture.verify",
        "sys-verification.verify",
        "sys-integration.verify",
        "sys-validation.verify",
        "super-analysis.verify",
        "prd.verify",
        "architecture.verify",
    }
    for child in children:
        assert child.parent_step_key == child.step_key
        assert child.activity_type == "verification"
        assert child.verification_channel == "deterministic"
        assert child.verified_by is None
        # Children must be valid activities too (gate / process / evidence).
        assert child.gate_id
        assert child.process_ids
        assert child.required_evidence

    # The previously-unlinked generation activities now point at their internal
    # deterministic verifier instead of an arbitrary neighbouring step.
    assert by_id["test-planning"].verified_by == "test-planning.verify"
    assert by_id["final-report"].verified_by == "final-report.verify"
    for step in (
        "sys-requirements", "sys-architecture", "sys-verification",
        "sys-integration", "sys-validation",
    ):
        assert by_id[step].verified_by == f"{step}.verify"
        assert by_id[step].verified_by != "sys-req-review"
    assert not [
        activity.activity_id
        for activity in matrix
        if activity.activity_type == "generation" and not activity.verified_by
    ]


def test_validator_rejects_arbitrary_duplicate_step_coverage():
    matrix = build_coverage_matrix()
    by_id = {activity.activity_id: activity for activity in matrix}
    # ``development`` has no declared internal verifier, so an undeclared child
    # sharing its step_key must be rejected even if it is named like a verifier.
    parent = by_id["development"]

    fake = replace(
        parent,
        activity_id="development.verify",
        parent_step_key=parent.step_key,
        activity_type="verification",
        verification_channel="deterministic",
    )
    violations = validate_coverage_matrix(list(matrix) + [fake])
    assert any(
        "duplicate step coverage" in v or "internal verifier" in v
        for v in violations
    )


def test_validator_rejects_internal_verifier_without_a_parent():
    matrix = build_coverage_matrix()
    by_id = {activity.activity_id: activity for activity in matrix}
    child = by_id["test-planning.verify"]

    # Drop the parent; the orphaned child must be flagged.
    pruned = [a for a in matrix if a.activity_id != "test-planning"]
    violations = validate_coverage_matrix(pruned)
    assert any("missing step coverage" in v for v in violations)
    assert any("test-planning" in v for v in violations)


def test_matrix_uses_authoritative_profile_merge_and_covers_all_processes_and_bps():
    matrix = build_coverage_matrix(profile_names=ASPICE_FULL_PROFILES)
    merged = _merge_profiles(ASPICE_FULL_PROFILES)
    areas = {
        area["id"]: area
        for key, area in merged.items()
        if key != "meta"
    }

    assert {pid for activity in matrix for pid in activity.process_ids} == set(areas)
    assert {bp for activity in matrix for bp in activity.practice_ids} == {
        practice["id"]
        for area in areas.values()
        for practice in area["base_practices"]
    }
    # Later profiles replace earlier short definitions; SUP.1 must have four BPs.
    sup1 = next(activity for activity in matrix if activity.step_key == "sup1-quality")
    assert sup1.practice_ids == tuple(
        practice["id"] for practice in areas["SUP.1"]["base_practices"]
    )
    assert len(sup1.practice_ids) == 4


def test_each_activity_resolves_gate_channel_practices_and_profile_evidence():
    matrix = build_coverage_matrix()

    for activity in matrix:
        assert activity.process_id == activity.process_ids[0]
        assert activity.gate_id
        assert activity.activity_type in {"generation", "verification"}
        assert activity.verification_channel
        assert activity.practice_ids
        assert activity.required_evidence
        assert all(
            practice.startswith(f"{process_id}.BP")
            for process_id in activity.process_ids
            for practice in activity.practice_ids
            if practice.startswith(f"{process_id}.")
        )
        assert all(
            evidence.path and evidence.type
            for evidence in activity.required_evidence
        )
        if activity.activity_type == "generation":
            assert activity.verification_channel == "not_applicable"
        else:
            assert activity.verification_channel != "not_applicable"


def test_acq1_evidence_comes_from_profile_not_step_naming_guesses():
    activity = _by_step(build_coverage_matrix())["acq1-preparation"]

    paths = {evidence.path for evidence in activity.required_evidence}
    assert "docs/acquisition-plan.md" in paths
    assert "docs/acquisition-requirements.yaml" in paths


def test_joint_review_generation_is_not_misclassified_as_its_verifier():
    activities = _by_step(build_coverage_matrix())

    generation = activities["sup4-joint-review"]
    verification = activities["sup4-review"]
    assert generation.process_id == "SUP.4"
    assert generation.activity_type == "generation"
    assert generation.verification_channel == "not_applicable"
    assert verification.process_id == "SUP.4"
    assert verification.activity_type == "verification"
    assert verification.verification_channel == "deterministic"


def test_cross_process_review_retains_all_process_links():
    activity = _by_step(build_coverage_matrix())["sys-req-review"]

    assert activity.process_id == "SYS.1"
    assert activity.process_ids == ("SYS.1", "SYS.2", "SYS.3", "SYS.4", "SYS.5")
    assert "SYS.1.BP1" in activity.practice_ids
    assert "SYS.5.BP2" in activity.practice_ids


def test_activity_rows_are_json_serializable_without_losing_trace_links():
    activity = _by_step(build_coverage_matrix())["sup4-review"]

    payload = activity.to_dict()
    assert payload["activity_id"] == "sup4-review"
    assert payload["process_id"] == "SUP.4"
    assert payload["gate_id"] == "G22"
    assert payload["verification_channel"] == "deterministic"
    assert payload["practice_ids"] == list(activity.practice_ids)
    assert payload["required_evidence"]
    assert set(payload["required_evidence"][0]) == {"type", "path", "description"}


@pytest.mark.parametrize("mutation, expected", [
    ("duplicate", "duplicate activity"),
    ("unknown_process", "unknown process"),
    ("dangling_step", "gate mismatch"),
    ("dangling_verifier", "unknown verifier"),
])
def test_validator_rejects_duplicate_unknown_and_dangling_links(mutation, expected):
    matrix = build_coverage_matrix()

    if mutation == "duplicate":
        matrix[1] = replace(matrix[1], activity_id=matrix[0].activity_id)
    elif mutation == "unknown_process":
        matrix[0] = replace(
            matrix[0], process_id="UNKNOWN.1", process_ids=("UNKNOWN.1",)
        )
    elif mutation == "dangling_verifier":
        matrix[0] = replace(matrix[0], verified_by="missing-review")
    else:
        matrix[0] = replace(matrix[0], gate_id="G24")

    violations = validate_coverage_matrix(matrix)
    assert any(expected in violation for violation in violations)
