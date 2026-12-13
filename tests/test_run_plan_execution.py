"""RunPlan integration with execution facts and derived activity results."""

import json
from pathlib import Path
from unittest.mock import patch

from yuleosh.pipeline.activity_results import build_activity_results
from yuleosh.pipeline.process_coverage import _INTERNAL_VERIFIERS, build_coverage_matrix
from yuleosh.pipeline.run_plan import build_run_plan, render_run_plan
from yuleosh.pipeline.session import PipelineSession
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS


def _result(results, key):
    return next(result for result in results if result.step_key == key)


def test_profile_and_user_skips_are_derived_without_phantom_step_rows():
    plan = build_run_plan(
        list(PIPELINE_STEPS), profile_name="safety", only=["G1"]
    )

    results = build_activity_results([], run_plan=plan.to_dict())
    generation = _result(results, "architecture")
    verification = _result(results, "arch-review")

    assert generation.generation_status == "skipped"
    assert generation.status == "skipped"
    assert any("--only G1" in reason for reason in generation.failure_reasons)
    assert generation.evidence_status == "not_applicable"
    assert verification.verification_status == "skipped"
    assert verification.status == "skipped"
    assert verification.evidence_status == "not_applicable"


def test_approved_not_applicable_is_distinct_from_skipped():
    plan = build_run_plan(
        list(PIPELINE_STEPS), profile_name="safety", not_applicable=["G17"],
        reason="software-only project applicability review", approved_by="qa-lead",
    )

    results = build_activity_results([], run_plan=plan.to_dict())
    generation = _result(results, "hwe1-requirements")
    verification = _result(results, "hwe1-review")

    assert generation.generation_status == "not_applicable"
    assert generation.verification_status == "not_applicable"
    assert generation.status == "not_applicable"
    assert generation.evidence_status == "not_applicable"
    assert any("qa-lead" in reason for reason in generation.failure_reasons)
    assert verification.verification_status == "not_applicable"
    assert verification.status == "not_applicable"


def test_session_serializes_run_plan_and_derives_its_activity_view(tmp_path, monkeypatch):
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    session = PipelineSession("run-plan-session", str(tmp_path / "spec.md"))
    session.run_plan = build_run_plan(
        list(PIPELINE_STEPS), profile_name="safety", skip=["G2"],
        reason="iteration scope",
    ).to_dict()

    payload = session.to_dict()

    assert payload["run_plan"]["summary"]["total"] == 104
    assert payload["run_plan"]["decisions"][0]["step_key"] == "sys-requirements"
    architecture = next(
        result for result in payload["activity_results"]
        if result["step_key"] == "architecture"
    )
    assert architecture["status"] == "skipped"
    session._save()
    stored = json.loads((session.session_dir / "session.json").read_text())
    assert stored["run_plan"]["profile"] == "safety"


def test_orchestrator_executes_only_run_entries_and_persists_plan(tmp_path, monkeypatch):
    from yuleosh.pipeline.orchestrator import run_pipeline

    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    spec = tmp_path / "spec.md"
    spec.write_text("# Test Spec\n", encoding="utf-8")
    calls = []

    def handler_for(step_key):
        def handler(session):
            calls.append(step_key)
            path = Path(session.session_dir) / f"{step_key}.json"
            path.write_text('{"status": "completed"}', encoding="utf-8")
            return str(path)
        return handler

    steps = [
        ("alpha", "Agent", "Alpha", handler_for("alpha")),
        ("beta", "Agent", "Beta", handler_for("beta")),
    ]
    with patch("yuleosh.pipeline.run.PIPELINE_STEPS", steps):
        session = run_pipeline(
            str(spec), mock=True, skip_steps=["beta"], plan_reason="focused run"
        )

    assert calls == ["alpha"]
    assert [step["name"] for step in session.steps] == ["alpha"]
    assert session.run_plan["summary"] == {
        "total": 2, "run": 1, "skipped": 1, "not_applicable": 0, "resume": 0,
    }
    beta = next(
        decision for decision in session.run_plan["decisions"]
        if decision["step_key"] == "beta"
    )
    assert beta["action"] == "skipped"
    assert beta["source"] == "user"
    assert beta["reason"] == "focused run"


def test_missing_resume_source_rebuilds_plan_without_resume_skips(tmp_path, monkeypatch):
    from yuleosh.pipeline.orchestrator import run_pipeline

    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    spec = tmp_path / "spec.md"
    spec.write_text("# Test Spec\n", encoding="utf-8")
    calls = []

    def handler_for(step_key):
        def handler(session):
            calls.append(step_key)
            path = Path(session.session_dir) / f"{step_key}.json"
            path.write_text('{"status": "completed"}', encoding="utf-8")
            return str(path)
        return handler

    steps = [
        ("alpha", "Agent", "Alpha", handler_for("alpha")),
        ("beta", "Agent", "Beta", handler_for("beta")),
    ]
    with patch("yuleosh.pipeline.run.PIPELINE_STEPS", steps):
        session = run_pipeline(str(spec), mock=True, from_step=2)

    assert calls == ["alpha", "beta"]
    assert session.run_plan["summary"]["resume"] == 0
    assert all(
        decision["source"] != "resume"
        for decision in session.run_plan["decisions"]
    )


# ---------------------------------------------------------------------------
# P1: internal verifier sub-activities inherit their parent's RunPlan decision
# ---------------------------------------------------------------------------


def _internal_preview_lines(plan) -> list[str]:
    """Return the rendered 'Internal verification:' preview lines."""
    rendered = render_run_plan(plan)
    in_block = False
    lines: list[str] = []
    for line in rendered.splitlines():
        if line.strip() == "Internal verification:":
            in_block = True
            continue
        if in_block:
            if not line.strip():
                break
            lines.append(line)
    return lines


def test_render_run_plan_shows_internal_verifiers_when_parent_runs():
    plan = build_run_plan(list(PIPELINE_STEPS), profile_name="safety")
    preview = _internal_preview_lines(plan)

    assert any(
        "VERIFY test-planning.verify [internal:registry]" in line for line in preview
    )
    assert any(
        "VERIFY final-report.verify [internal:registry]" in line for line in preview
    )
    # Match the complete activity token: ``architecture.verify`` must not also
    # match the distinct ``sys-architecture.verify`` activity.
    for child_id in _INTERNAL_VERIFIERS:
        assert sum(
            len(line.split()) > 1 and line.split()[1] == child_id
            for line in preview
        ) == 1


def test_render_run_plan_internal_verifier_inherits_user_skip():
    plan = build_run_plan(
        list(PIPELINE_STEPS), profile_name="safety",
        skip=["final-report"], reason="focused run",
    )
    preview = _internal_preview_lines(plan)

    assert any(
        "SKIP final-report.verify [internal:user]" in line for line in preview
    )
    assert not any("VERIFY final-report.verify" in line for line in preview)
    # Sibling internal verifier still runs with its parent.
    assert any(
        "VERIFY test-planning.verify [internal:registry]" in line for line in preview
    )


def test_render_run_plan_internal_verifier_inherits_not_applicable():
    plan = build_run_plan(
        list(PIPELINE_STEPS), profile_name="safety",
        not_applicable=["test-planning"],
        reason="no testable software in this scope", approved_by="qa-lead",
    )
    preview = _internal_preview_lines(plan)

    assert any(
        "N/A test-planning.verify [internal:user]" in line for line in preview
    )
    assert not any("VERIFY test-planning.verify" in line for line in preview)


def test_pair_warnings_resolves_verifier_by_activity_not_step_key():
    """_pair_warnings must look up the verifier activity's step_key, not use
    verified_by (which is an activity_id) directly as a decision key.

    For a non-internal pair (development -> development-review), skipping the
    verifier while the generation runs must still emit a warning.  Internal
    verifiers share the parent's step_key, so they resolve to the same
    decision and never produce a spurious warning.
    """
    plan = build_run_plan(
        list(PIPELINE_STEPS), profile_name="safety",
        skip=["development-review"], reason="review deferred",
    )
    assert any(
        "development" in w and "development-review" in w for w in plan.warnings
    ), plan.warnings
    # Internal verifier parents are not flagged as incomplete when they run.
    assert not any("test-planning.verify" in w for w in plan.warnings)
    assert not any("final-report.verify" in w for w in plan.warnings)
