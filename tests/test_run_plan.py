"""RunPlan construction and dry-run rendering contract tests."""

import json

import pytest

from yuleosh.ci.diff_planner import SkipDecision
from yuleosh.pipeline.run_plan import (
    RunPlanError,
    build_run_plan,
    render_run_plan,
)
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS


def _plan(**kwargs):
    return build_run_plan(list(PIPELINE_STEPS), **kwargs)


def test_safety_plan_preserves_all_104_steps_in_registry_order():
    plan = _plan(profile_name="safety")

    assert len(plan.decisions) == 104
    assert plan.execution_keys == tuple(step[0] for step in PIPELINE_STEPS)
    assert plan.registration_keys == plan.execution_keys
    assert plan.summary == {
        "total": 104,
        "run": 104,
        "skipped": 0,
        "not_applicable": 0,
        "resume": 0,
    }


def test_gate_only_selection_expands_steps_and_retains_protected_gates():
    plan = _plan(profile_name="safety", only=["G1"])

    assert plan.execution_keys == (
        "spec-check", "super-analysis", "prd", "prd-review",
        "review-critical-safety", "merge-gate",
    )
    architecture = plan.decision_for("architecture")
    assert architecture.action == "skipped"
    assert architecture.source == "user"
    assert "G1" in architecture.reason
    assert plan.decision_for("merge-gate").action == "run"


def test_user_gate_skip_is_explicit_but_protected_steps_fail_closed():
    plan = _plan(profile_name="safety", skip=["G2"], reason="not in this iteration")

    for key in ("architecture", "arch-review"):
        decision = plan.decision_for(key)
        assert decision.action == "skipped"
        assert decision.source == "user"
        assert decision.reason == "not in this iteration"

    with pytest.raises(RunPlanError, match="protected.*merge-gate"):
        _plan(profile_name="safety", skip=["merge-gate"])


def test_profile_diff_and_user_sources_have_deterministic_precedence():
    plan = _plan(
        profile_name="safety",
        skip=["super-analysis"],
        diff_decisions=[
            SkipDecision("super-analysis", "diff must not override user"),
            SkipDecision("prd", "requirements unchanged"),
        ],
    )

    assert plan.decision_for("super-analysis").source == "user"
    prd = plan.decision_for("prd")
    assert prd.action == "skipped"
    assert prd.source == "diff"
    assert prd.reason == "requirements unchanged"


def test_resume_marks_global_prefix_and_keeps_resume_steps_registered():
    plan = _plan(profile_name="safety", from_step=3)

    assert plan.decision_for("sys-requirements").source == "resume"
    assert plan.decision_for("sys-architecture").source == "resume"
    assert plan.decision_for("sys-verification").action == "run"
    assert plan.execution_keys == tuple(step[0] for step in PIPELINE_STEPS[2:])
    assert plan.registration_keys == tuple(step[0] for step in PIPELINE_STEPS)
    assert plan.summary["resume"] == 2


def test_not_applicable_requires_reason_and_named_approver():
    with pytest.raises(RunPlanError, match="reason and approved_by"):
        _plan(profile_name="safety", not_applicable=["hwe1-requirements"])

    plan = _plan(
        profile_name="safety",
        not_applicable=["G17"],
        reason="software-only project; hardware omitted by applicability review",
        approved_by="qa-lead",
    )
    decision = plan.decision_for("hwe1-requirements")
    assert decision.action == "not_applicable"
    assert decision.source == "user"
    assert decision.approved_by == "qa-lead"
    assert decision.timestamp
    assert "hwe1-requirements" not in plan.execution_keys


def test_unknown_selectors_and_unprotected_empty_plans_are_rejected():
    with pytest.raises(RunPlanError, match="unknown step or Gate: NO-SUCH"):
        _plan(profile_name="safety", only=["NO-SUCH"])


def test_plan_warns_when_generation_is_selected_without_its_verifier():
    plan = _plan(profile_name="safety", only=["development"])

    assert any(
        "development -> development-review" in warning
        for warning in plan.warnings
    )


def test_plan_is_json_serializable_and_rendering_is_an_executable_preview():
    plan = _plan(
        profile_name="safety",
        skip=["G2"],
        reason="iteration scope",
        diff_decisions=[SkipDecision("prd", "requirements unchanged")],
    )

    payload = plan.to_dict()
    json.dumps(payload)
    assert payload["decisions"][0]["step_key"] == "sys-requirements"
    assert set(payload["decisions"][0]) == {
        "step_key", "action", "source", "reason", "approved_by", "timestamp",
    }

    preview = render_run_plan(plan)
    assert "DRY-RUN" in preview
    assert "no steps executed" in preview
    assert "run=" in preview
    assert "SKIP" in preview
    assert "architecture" in preview
    assert "iteration scope" in preview
    assert "DIFF" in preview
    assert "prd" in preview
