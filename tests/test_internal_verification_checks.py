"""P1 internal deterministic verifier — pure check contract tests.

These tests exercise ``verify_test_plan`` and the final-report execution-facts
checks without spinning up the full orchestrator.  They are the RED side of
the generation/verification split: a generated artifact that passes the LLM
prompt contract must still fail the pipeline when the deterministic checker
rejects it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from yuleosh.pipeline.internal_verification import (
    build_execution_facts,
    verify_final_report,
    verify_test_plan,
)
from yuleosh.pipeline.session import PipelineSession
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS

AGENTS = {step[0]: step[1] for step in PIPELINE_STEPS}

VALID_COLUMNS = (
    "requirement_id", "test_case_id", "level", "status",
    "preconditions", "expected_result", "acceptance_criteria",
)

REQUIREMENTS = ["REQ-001", "REQ-002"]


def _row(req="REQ-001", tc="TC-1", level="Unit", status="passed",
         pre="p", exp="e", acc="a"):
    return f"| {req} | {tc} | {level} | {status} | {pre} | {exp} | {acc} |"


def _plan(extra_sections: str = "", rows: list[str] | None = None,
          columns: tuple[str, ...] = VALID_COLUMNS,
          coverage: str = "Unit\n- Integration\n- E2E") -> str:
    rows = rows if rows is not None else [
        _row("REQ-001", "TC-REQ-001-1"),
        _row("REQ-002", "TC-REQ-002-1", level="Integration"),
    ]
    header = "| " + " | ".join(columns) + " |"
    sep = "| " + " | ".join("---" for _ in columns) + " |"
    body = "\n".join(rows)
    return f"""# Test Plan

## Test Strategy
Black-box + structural checks.

## Traceability Matrix

{header}
{sep}
{body}

## Coverage Targets
- {coverage.replace(chr(10), chr(10) + '- ')}

## Test Environment
QEMU + host compiler.
{extra_sections}
"""


def _write_plan(tmp_path: Path, text: str) -> str:
    path = tmp_path / "test-plan.md"
    path.write_text(text, encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------------------
# verify_test_plan — positive
# ---------------------------------------------------------------------------

def test_verify_test_plan_passes_a_complete_plan(tmp_path):
    result = verify_test_plan(_write_plan(tmp_path, _plan()), REQUIREMENTS)

    assert result["status"] == "passed"
    assert result["test_case_count"] == 2
    assert set(result["traced_requirement_ids"]) == {"REQ-001", "REQ-002"}
    assert all(check["passed"] for check in result["checks"])


def test_verify_test_plan_accepts_na_supplementary_case_with_no_requirements(tmp_path):
    text = _plan(rows=[_row(req="N/A", tc="TC-SUP-001")])
    result = verify_test_plan(_write_plan(tmp_path, text), [])

    assert result["status"] == "passed"
    assert result["test_case_count"] == 1


# ---------------------------------------------------------------------------
# verify_test_plan — negative (fail-closed)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("missing", [
    "Test Strategy", "Traceability Matrix", "Coverage Targets", "Test Environment",
])
def test_verify_test_plan_fails_when_a_required_section_is_missing(tmp_path, missing):
    text = _plan().replace(f"## {missing}", "## Renamed Section")
    result = verify_test_plan(_write_plan(tmp_path, text), REQUIREMENTS)

    assert result["status"] == "failed"
    assert any(missing in (c.get("detail") or "") for c in result["checks"])


def test_verify_test_plan_fails_when_a_test_level_is_absent(tmp_path):
    text = _plan(coverage="Unit\n- Integration")  # no E2E
    result = verify_test_plan(_write_plan(tmp_path, text), REQUIREMENTS)

    assert result["status"] == "failed"


def test_verify_test_plan_fails_when_a_required_column_is_missing(tmp_path):
    cols = tuple(c for c in VALID_COLUMNS if c != "acceptance_criteria")
    result = verify_test_plan(_write_plan(tmp_path, _plan(columns=cols)), REQUIREMENTS)

    assert result["status"] == "failed"


def test_verify_test_plan_fails_when_a_row_is_missing_expected_result(tmp_path):
    rows = [_row(), _row("REQ-002", exp="")]
    result = verify_test_plan(_write_plan(tmp_path, _plan(rows=rows)), REQUIREMENTS)

    assert result["status"] == "failed"


def test_verify_test_plan_fails_when_a_requirement_has_no_test_case(tmp_path):
    rows = [_row("REQ-001")]  # REQ-002 never traced
    result = verify_test_plan(_write_plan(tmp_path, _plan(rows=rows)), REQUIREMENTS)

    assert result["status"] == "failed"
    assert "REQ-002" in str(result["checks"])


def test_verify_test_plan_fails_on_unknown_requirement_id(tmp_path):
    rows = [_row("REQ-001"), _row("REQ-999")]
    result = verify_test_plan(_write_plan(tmp_path, _plan(rows=rows)), REQUIREMENTS)

    assert result["status"] == "failed"
    assert "REQ-999" in str(result["checks"])


def test_verify_test_plan_fails_when_there_are_no_test_cases(tmp_path):
    result = verify_test_plan(_write_plan(tmp_path, _plan(rows=[])), REQUIREMENTS)

    assert result["status"] == "failed"


def test_verify_test_plan_fails_on_nonexistent_file(tmp_path):
    result = verify_test_plan(str(tmp_path / "does-not-exist.md"), REQUIREMENTS)

    assert result["status"] == "failed"


# ---------------------------------------------------------------------------
# final-report execution facts — build / attach / verify round-trip
# ---------------------------------------------------------------------------

def _make_session(tmp_path: Path) -> PipelineSession:
    import os
    os.environ["OSH_HOME"] = str(tmp_path)
    os.environ["OSH_SESSIONS_DIR"] = str(tmp_path / "sessions")
    session = PipelineSession("iv-facts", str(tmp_path / "spec.md"))
    return session


def _artifact_file(tmp_path: Path, name: str, content: str = "{}") -> str:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return str(path)


def test_build_execution_facts_excludes_final_report_self_reference(tmp_path):
    session = _make_session(tmp_path)
    session.add_step("architecture", AGENTS["architecture"], "arch")
    session.add_step("final-report", AGENTS["final-report"], "report")
    arch_path = _artifact_file(tmp_path, "architecture.md", "# arch")
    report_path = _artifact_file(tmp_path, "final-report.md", "# report")
    session.steps[0].update({"name": "architecture", "status": "completed",
                             "output_path": arch_path})
    session.steps[1].update({"name": "final-report", "status": "completed",
                             "output_path": report_path})
    session.set_artifact("architecture", arch_path)
    session.set_artifact("final-report", report_path)

    facts = build_execution_facts(session)

    step_names = {s["name"] for s in facts["steps"]}
    assert "final-report" not in step_names
    assert "architecture" in step_names
    assert "final-report" not in facts["artifacts"]
    assert "architecture" in facts["artifacts"]
    assert facts["artifacts"]["architecture"]["exists"] is True
    assert facts["artifacts"]["architecture"]["size"] > 0
    assert len(facts["artifacts"]["architecture"]["sha256"]) == 64


def test_verify_final_report_passes_when_reported_facts_match_actual(tmp_path):
    session = _make_session(tmp_path)
    session.add_step("architecture", AGENTS["architecture"], "arch")
    session.add_step("final-report", AGENTS["final-report"], "report")
    arch_path = _artifact_file(tmp_path, "architecture.md", "# arch")
    report_path = tmp_path / "final-report.md"
    report_path.write_text("# Final Report\n\nbody\n", encoding="utf-8")
    session.steps[0].update({"name": "architecture", "status": "completed",
                             "output_path": arch_path})
    session.steps[1].update({"name": "final-report", "status": "completed",
                             "output_path": str(report_path)})
    session.set_artifact("architecture", arch_path)
    session.set_artifact("final-report", str(report_path))

    from yuleosh.pipeline.internal_verification import attach_execution_facts
    attach_execution_facts(session, str(report_path))

    result = verify_final_report(session, str(report_path))
    assert result["status"] == "passed"
    assert (tmp_path / "final-report-facts.json").is_file()


def test_verify_final_report_fails_when_report_omits_execution_facts(tmp_path):
    session = _make_session(tmp_path)
    session.add_step("architecture", AGENTS["architecture"], "arch")
    session.add_step("final-report", AGENTS["final-report"], "report")
    arch_path = _artifact_file(tmp_path, "architecture.md", "# arch")
    report_path = tmp_path / "final-report.md"
    report_path.write_text("# Final Report\n\nno facts here\n", encoding="utf-8")
    session.steps[0].update({"name": "architecture", "status": "completed",
                             "output_path": arch_path})
    session.steps[1].update({"name": "final-report", "status": "completed",
                             "output_path": str(report_path)})
    session.set_artifact("architecture", arch_path)
    session.set_artifact("final-report", str(report_path))

    result = verify_final_report(session, str(report_path))
    assert result["status"] == "failed"


def test_verify_final_report_fails_when_narrative_contradicts_failed_facts(tmp_path):
    session = _make_session(tmp_path)
    session.add_step("architecture", AGENTS["architecture"], "arch")
    session.add_step("final-report", AGENTS["final-report"], "report")
    arch_path = _artifact_file(tmp_path, "architecture.md", "# arch")
    report_path = tmp_path / "final-report.md"
    session.steps[0].update({"name": "architecture", "status": "failed",
                             "output_path": arch_path,
                             "errors": ["generation failed"]})
    session.steps[1].update({"name": "final-report", "status": "completed",
                             "output_path": str(report_path)})
    session.set_artifact("architecture", arch_path)
    session.set_artifact("final-report", str(report_path))
    session.errors.append("generation failed")
    session.status = "failed"

    from yuleosh.pipeline.internal_verification import attach_execution_facts
    attach_execution_facts(session, str(report_path))
    # Inject a lying narrative on top of truthful facts.
    report_path.write_text(
        report_path.read_text(encoding="utf-8")
        + "\n\nConclusion: the pipeline passed and all gates passed.\n",
        encoding="utf-8",
    )

    result = verify_final_report(session, str(report_path))
    assert result["status"] == "failed"


def test_verify_final_report_fails_when_a_pre_report_artifact_is_missing(tmp_path):
    session = _make_session(tmp_path)
    session.add_step("architecture", AGENTS["architecture"], "arch")
    session.add_step("final-report", AGENTS["final-report"], "report")
    arch_path = str(tmp_path / "architecture.md")  # never written
    report_path = tmp_path / "final-report.md"
    report_path.write_text("# report\n", encoding="utf-8")
    session.steps[0].update({"name": "architecture", "status": "completed",
                             "output_path": arch_path})
    session.steps[1].update({"name": "final-report", "status": "completed",
                             "output_path": str(report_path)})
    session.set_artifact("architecture", arch_path)
    session.set_artifact("final-report", str(report_path))

    from yuleosh.pipeline.internal_verification import attach_execution_facts
    attach_execution_facts(session, str(report_path))

    result = verify_final_report(session, str(report_path))
    assert result["status"] == "failed"


def test_execution_facts_are_stable_json(tmp_path):
    session = _make_session(tmp_path)
    session.add_step("architecture", AGENTS["architecture"], "arch")
    arch_path = _artifact_file(tmp_path, "architecture.md", "# arch")
    session.steps[0].update({"name": "architecture", "status": "completed",
                             "output_path": arch_path})
    session.set_artifact("architecture", arch_path)

    a = build_execution_facts(session)
    b = build_execution_facts(session)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
