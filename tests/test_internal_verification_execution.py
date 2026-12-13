"""P1 internal verifier end-to-end execution tests.

Exercises the orchestrator wiring for ``test-planning.verify`` and
``final-report.verify``: real handlers (in mock mode) produce generation
artifacts that the deterministic checkers then evaluate; the child
verification ledger is keyed by ``activity_id`` and drives gate status with
worst-wins / fail-closed semantics.
"""

from contextlib import ExitStack
from pathlib import Path
from unittest import mock

import pytest

from yuleosh.pipeline.activity_results import build_activity_results
from yuleosh.pipeline.orchestrator import run_pipeline
from yuleosh.pipeline.process_coverage import build_coverage_matrix


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch):
    monkeypatch.setattr("yuleosh.pipeline.session._store", None)
    monkeypatch.setattr("yuleosh.pipeline.orchestrator._notify", None)


@pytest.fixture
def osh_home(tmp_path, monkeypatch):
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("OSH_SESSIONS_DIR", str(tmp_path / ".osh" / "sessions"))
    for key in (
        "OSH_DEVELOPMENT_MODE",
        "LLM_API_KEY",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    return tmp_path


def _make_spec(tmp_path):
    spec = tmp_path / "spec.md"
    spec.write_text(
        "# Spec\n\n### SR-001: Power\n\n- The system SHALL power on.\n",
        encoding="utf-8",
    )
    return spec


def _identity_filter(steps, profile, project_dir=""):
    return steps


def _ok_handler(output_path):
    def _handler(session):
        return str(output_path)

    return _handler


def _final_report_handler(output_path):
    def _handler(session):
        Path(output_path).write_text(
            "# Final Report\n\nGenerated summary.\n", encoding="utf-8"
        )
        from yuleosh.pipeline.internal_verification import attach_execution_facts

        attach_execution_facts(session, str(output_path))
        return str(output_path)

    return _handler


def _run(spec_path, *, steps, mock_mode=True, profile="safety", **kwargs):
    with ExitStack() as stack:
        stack.enter_context(mock.patch("yuleosh.pipeline.run.PIPELINE_STEPS", steps))
        stack.enter_context(
            mock.patch("yuleosh.pipeline.run._check_llm_key", return_value="sk-test")
        )
        stack.enter_context(
            mock.patch("yuleosh.pipeline.orchestrator._detect_and_bootstrap", return_value=None)
        )
        stack.enter_context(
            mock.patch(
                "yuleosh.pipeline.orchestrator.load_agent_constraints",
                return_value=("constraints", "builtin_fallback"),
            )
        )
        stack.enter_context(
            mock.patch(
                "yuleosh.pipeline.orchestrator.load_agent_constraints_by_role",
                return_value={},
            )
        )
        stack.enter_context(
            mock.patch("yuleosh.ci.profile.validate_active_profile", return_value=(True, "ok"))
        )
        stack.enter_context(
            mock.patch("yuleosh.ci.profile.get_current_profile", return_value=profile)
        )
        stack.enter_context(
            mock.patch("yuleosh.ci.profile.filter_steps_for_profile", side_effect=_identity_filter)
        )
        return run_pipeline(str(spec_path), name="iv-exec", mock=mock_mode, profile=profile, **kwargs)


def _activity_results(session):
    activities = build_coverage_matrix()
    results = build_activity_results(
        session.steps, session.verification_independence, session.artifacts,
        activities=activities,
    )
    return {r.activity_id: r for r in results}


# ---------------------------------------------------------------------------
# 1. Full mock pipeline completes green with both internal verifiers passed.
# ---------------------------------------------------------------------------


def test_mock_pipeline_completes_green_with_internal_verifiers(osh_home, tmp_path):
    from yuleosh.pipeline.step_handlers.execution import step_test_planning
    from yuleosh.pipeline.step_handlers.review import step_final_report

    spec = _make_spec(tmp_path)
    out = tmp_path / "spec-out.md"
    out.write_text("ok", encoding="utf-8")
    steps = [
        ("spec-check", "小明", "合规检查", _ok_handler(out)),
        ("test-planning", "Claude", "测试计划", step_test_planning),
        ("final-report", "小明", "最终报告", step_final_report),
    ]
    session = _run(spec, steps=steps)

    assert session.status == "completed"
    assert session.errors == []

    ledger = session.verification_independence or {}
    for child_id in ("test-planning.verify", "final-report.verify"):
        verdict = ledger[child_id]
        assert verdict["step_status"] == "completed", (child_id, verdict)
        assert verdict["verifier"] == f"{child_id}-checker", child_id
        assert verdict["checker_version"] == "p1-v1", child_id
        assert verdict["input_digest"].startswith("sha256:"), child_id
        assert verdict["evidence"], child_id

    session_dir = Path(session.session_dir)
    assert any(session_dir.glob("test-planning-verification.json"))
    assert (session_dir / "final-report-facts.json").exists()
    assert (session_dir / "final-report.md").exists()

    # Both parent activities report passed (requires a passing child verdict).
    by_id = _activity_results(session)
    assert by_id["test-planning"].status == "passed"
    assert by_id["final-report"].status == "passed"


def test_mock_prd_architecture_pipeline_completes_with_internal_verifiers(
    osh_home, tmp_path
):
    """Real PRD/architecture handlers in mock mode satisfy the same P2 contract."""
    from yuleosh.pipeline.step_handlers.analysis import (
        step_hermes_prd,
        step_super_analysis,
    )
    from yuleosh.pipeline.step_handlers.execution import step_claude_arch

    spec = _make_spec(tmp_path)
    steps = [
        ("super-analysis", "小明", "S.U.P.E.R", step_super_analysis),
        ("prd", "Hermes", "PRD", step_hermes_prd),
        ("architecture", "Claude", "架构设计", step_claude_arch),
    ]
    session = _run(spec, steps=steps)

    assert session.status == "completed"
    assert session.errors == []
    ledger = session.verification_independence or {}
    for child_id in (
        "super-analysis.verify", "prd.verify", "architecture.verify"
    ):
        verdict = ledger[child_id]
        assert verdict["step_status"] == "completed", (child_id, verdict)
        assert verdict["verifier"] == f"{child_id}-checker", child_id
        assert verdict["checker_version"] == "p2-v1", child_id
        assert verdict["input_digest"].startswith("sha256:"), child_id

    by_id = _activity_results(session)
    for parent_id in ("super-analysis", "prd", "architecture"):
        assert by_id[parent_id].status == "passed", parent_id


# ---------------------------------------------------------------------------
# 2. A bad/injected test plan blocks the pipeline at test-planning.verify.
# ---------------------------------------------------------------------------


def test_bad_test_plan_blocks_at_internal_verification(osh_home, tmp_path):
    spec = _make_spec(tmp_path)
    out = tmp_path / "spec-out.md"
    out.write_text("ok", encoding="utf-8")

    def _bad_plan(session):
        plan = Path(session.session_dir) / "test-plan.md"
        plan.write_text(
            "# Bad Plan\n\nNo strategy, no traceability matrix, no coverage targets.\n",
            encoding="utf-8",
        )
        return str(plan)

    from yuleosh.pipeline.step_handlers.review import step_final_report

    steps = [
        ("spec-check", "小明", "合规检查", _ok_handler(out)),
        ("test-planning", "Claude", "测试计划", _bad_plan),
        ("final-report", "小明", "最终报告", step_final_report),
    ]
    session = _run(spec, steps=steps)

    assert session.status == "failed"
    assert any("test-planning.verify" in e for e in session.errors)
    ledger = session.verification_independence or {}
    assert ledger["test-planning.verify"]["step_status"] == "failed"
    # fail-closed: final-report never ran.
    assert "final-report.verify" not in ledger


# ---------------------------------------------------------------------------
# 3. Cached test-planning without a fresh child verdict → gate not green.
# ---------------------------------------------------------------------------


def test_cached_test_planning_without_fresh_verdict_is_not_green(
    osh_home, tmp_path, monkeypatch
):
    from yuleosh.pipeline import step_cache
    from yuleosh.pipeline.session import PipelineSession
    from yuleosh.pipeline.step_handlers.execution import step_test_planning
    from yuleosh.pipeline.step_handlers.review import step_final_report

    # test-planning is normally an LLM step (not cacheable); force it cacheable
    # so the orchestrator cache-hit path is exercised.
    real_is_cacheable = step_cache.is_cacheable
    monkeypatch.setattr(
        step_cache,
        "is_cacheable",
        lambda key: key == "test-planning" or real_is_cacheable(key),
    )
    monkeypatch.delenv("OSH_NO_CACHE", raising=False)

    spec = _make_spec(tmp_path)
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "main.c").write_text("int main(void){return 0;}\n", encoding="utf-8")

    # Prime the cache with the same fingerprint the orchestrator will compute.
    primer = PipelineSession("prime", str(spec))
    primer.project_dir = str(tmp_path)
    fingerprint = step_cache.compute_fingerprint(primer, "test-planning")
    cached_plan = tmp_path / "cached-plan.md"
    cached_plan.write_text("# Cached Test Plan\n", encoding="utf-8")
    step_cache.store(str(tmp_path), "test-planning", fingerprint, cached_plan)

    steps = [
        ("test-planning", "Claude", "测试计划", step_test_planning),
        ("final-report", "小明", "最终报告", step_final_report),
    ]
    session = _run(spec, steps=steps)

    tp_step = next(s for s in session.steps if s["name"] == "test-planning")
    assert tp_step["cached"] is True

    ledger = session.verification_independence or {}
    # Cache hit skips run_internal_verification → no fresh child verdict.
    assert "test-planning.verify" not in ledger
    # final-report still ran and verified itself.
    assert ledger.get("final-report.verify", {}).get("step_status") == "completed"
    # Without a fresh child verdict the test-planning activity must not be green.
    by_id = _activity_results(session)
    assert by_id["test-planning"].status != "passed"
    assert by_id["test-planning"].cached is True


# ---------------------------------------------------------------------------
# 4. Resume (--from-step) skip records the internal child as skipped.
# ---------------------------------------------------------------------------


def test_resume_skip_records_internal_child_skipped(osh_home, tmp_path):
    spec = _make_spec(tmp_path)
    out = tmp_path / "out.md"
    out.write_text("ok", encoding="utf-8")
    final = tmp_path / "final.md"
    steps = [
        ("spec-check", "小明", "合规检查", _ok_handler(out)),
        ("test-planning", "Claude", "测试计划", _ok_handler(out)),
        ("final-report", "小明", "最终报告", _final_report_handler(final)),
    ]
    # from_step=3 is only honored when a prior session for the same spec exists;
    # mock one so steps 1 & 2 are resume-skipped and only final-report runs.
    fake_prev = ("2026-01-01T00:00:00", Path("/nonexistent"), {"artifacts": {}})
    with mock.patch(
        "yuleosh.pipeline.orchestrator._find_previous_session", return_value=fake_prev
    ):
        session = _run(spec, steps=steps, from_step=3)

    assert session.status == "completed"
    ledger = session.verification_independence or {}
    assert ledger["test-planning.verify"]["step_status"] == "skipped"
    # The skip record is written by the orchestrator, not the checker.
    assert (
        ledger["test-planning.verify"].get("verifier") != "test-planning.verify-checker"
    )
