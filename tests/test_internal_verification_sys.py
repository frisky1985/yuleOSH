"""P2 internal deterministic verifiers for the SYS layer (SYS.1–SYS.5).

Closes the generation/verification split for the five system-layer steps that
previously leaned on the neighbouring ``sys-req-review`` step.  Each step now
has its own internal deterministic verifier (``<step>.verify``) that runs
immediately after generation and fails closed: a generated SYS document does
not turn the step green unless it genuinely traces to its upstream source.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from yuleosh.pipeline import internal_verification as iv
from yuleosh.pipeline.process_coverage import (
    build_coverage_matrix,
    validate_coverage_matrix,
)
from yuleosh.pipeline.session import PipelineSession, PipelineStepError
from yuleosh.pipeline.step_handlers import (
    step_sys_architecture,
    step_sys_integration,
    step_sys_requirements,
    step_sys_validation,
    step_sys_verification,
)

SYS_STEPS = (
    "sys-requirements",
    "sys-architecture",
    "sys-verification",
    "sys-integration",
    "sys-validation",
)

_HANDLERS = {
    "sys-requirements": step_sys_requirements,
    "sys-architecture": step_sys_architecture,
    "sys-verification": step_sys_verification,
    "sys-integration": step_sys_integration,
    "sys-validation": step_sys_validation,
}

SPEC = """# Window anti-pinch

## 需求

### SR-001: Obstacle detection
- The system SHALL detect an obstacle in the window path.

### SR-002: Reversal
- The system SHALL reverse the motor when an obstacle is detected.
"""


@pytest.fixture()
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("OSH_SESSIONS_DIR", str(tmp_path / "sessions"))
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC, encoding="utf-8")
    s = PipelineSession("p2-sys", str(spec))
    s.project_dir = str(tmp_path)
    return s


def _generate(session, steps=SYS_STEPS) -> dict[str, str]:
    paths: dict[str, str] = {}
    for key in steps:
        paths[key] = _HANDLERS[key](session)
    return paths


def _mutate(path: str, old: str, new: str) -> None:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    assert old in text, f"expected {old!r} in {path}"
    p.write_text(text.replace(old, new, 1), encoding="utf-8")


# ---------------------------------------------------------------------------
# Coverage matrix: five declared children, top-level steps untouched
# ---------------------------------------------------------------------------

def test_matrix_declares_sys_internal_verifiers_without_new_top_level_steps():
    matrix = build_coverage_matrix()
    parents = [a for a in matrix if a.parent_step_key is None]
    children = [a for a in matrix if a.parent_step_key is not None]

    assert len(parents) == 104
    assert len(matrix) == 114
    assert {a.activity_id for a in children} == {
        "test-planning.verify",
        "final-report.verify",
        *{f"{step}.verify" for step in SYS_STEPS},
        "super-analysis.verify",
        "prd.verify",
        "architecture.verify",
    }
    assert validate_coverage_matrix(matrix) == []

    by_id = {a.activity_id: a for a in matrix}
    for step in SYS_STEPS:
        parent = by_id[step]
        child = by_id[f"{step}.verify"]
        # The neighbouring review step is no longer the verifier.
        assert parent.verified_by == f"{step}.verify"
        assert child.parent_step_key == step
        assert child.step_key == step
        assert child.activity_type == "verification"
        assert child.verification_channel == "deterministic"
        assert child.gate_id == parent.gate_id
        assert child.process_ids == parent.process_ids
        assert child.required_evidence


# ---------------------------------------------------------------------------
# Happy path: real handler output passes the deterministic checker
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("step_key", SYS_STEPS)
def test_sys_verifier_passes_on_real_handler_output(session, step_key):
    paths = _generate(session)

    evidence = iv.run_internal_verification(session, step_key, paths[step_key])

    assert evidence is not None
    payload = json.loads(Path(evidence).read_text(encoding="utf-8"))
    assert payload["status"] == "passed"

    child = session.verification_independence[f"{step_key}.verify"]
    assert child["level"] == "isolated"
    assert child["channel"] == "deterministic"
    assert child["step_status"] == "completed"
    assert child["verifier"] == f"{step_key}.verify-checker"
    assert child["checker_version"] == "p2-v1"
    expected = "sha256:" + hashlib.sha256(
        Path(paths[step_key]).read_bytes()).hexdigest()
    assert child["input_digest"] == expected


def test_sys_verifier_does_not_touch_parent_ledger_key(session):
    paths = _generate(session)
    iv.run_internal_verification(session, "sys-requirements", paths["sys-requirements"])

    ledger = session.verification_independence
    assert "sys-requirements.verify" in ledger
    assert "sys-requirements" not in ledger


# ---------------------------------------------------------------------------
# Fail-closed: tampered / untraceable SYS documents must not go green
# ---------------------------------------------------------------------------

def test_sys_requirements_rejects_unknown_spec_binding(session):
    paths = _generate(session)
    _mutate(paths["sys-requirements"], "← SR-002", "← SR-999")

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(
            session, "sys-requirements", paths["sys-requirements"]
        )
    payload = json.loads(
        (Path(paths["sys-requirements"]).parent
         / "sys-requirements-verification.json").read_text(encoding="utf-8")
    )
    assert payload["status"] == "failed"
    assert session.verification_independence["sys-requirements.verify"][
        "step_status"] == "failed"


def test_sys_requirements_rejects_missing_source_marker(session):
    paths = _generate(session)
    _mutate(paths["sys-requirements"], "> 派生来源 (机读): `spec-derived`", "")

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(
            session, "sys-requirements", paths["sys-requirements"]
        )


def test_sys_requirements_rejects_failed_bidirectional_alignment(session):
    paths = _generate(session)
    _mutate(
        paths["sys-requirements"],
        "✅ 双向比对通过（spec ↔ SYS 一一对应）",
        "❌ 双向比对未通过",
    )

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(
            session, "sys-requirements", paths["sys-requirements"]
        )


def test_sys_architecture_rejects_element_for_unknown_requirement(session):
    paths = _generate(session)
    _mutate(
        paths["sys-architecture"],
        "| SYS-REQ-002 | SE-02 | ✅ Covered |",
        "| SYS-REQ-002 | SE-02 | ✅ Covered |\n| SYS-REQ-999 | SE-99 | ✅ Covered |",
    )

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(
            session, "sys-architecture", paths["sys-architecture"]
        )


def test_sys_architecture_rejects_uncovered_requirement(session):
    paths = _generate(session)
    _mutate(
        paths["sys-architecture"],
        "| SE-02 | SYS-REQ-002 |",
        "|  |  |",
    )

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(
            session, "sys-architecture", paths["sys-architecture"]
        )


def test_sys_verification_rejects_uncovered_requirement(session):
    paths = _generate(session)
    _mutate(
        paths["sys-verification"],
        "| SYS-REQ-002 | V-SYS-002 | ✅ Covered |",
        "",
    )

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(
            session, "sys-verification", paths["sys-verification"]
        )


def test_sys_integration_rejects_uncovered_element(session):
    paths = _generate(session)
    _mutate(
        paths["sys-integration"],
        "| SE-02 | INT-002 | ✅ Covered |",
        "",
    )

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(
            session, "sys-integration", paths["sys-integration"]
        )


def test_sys_validation_rejects_no_upstream_source(tmp_path, monkeypatch):
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("OSH_SESSIONS_DIR", str(tmp_path / "sessions"))
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC, encoding="utf-8")
    s = PipelineSession("p2-sys-empty", str(spec))
    s.project_dir = str(tmp_path)

    doc = tmp_path / "docs" / "system-validation.md"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text(
        "# 系统确认 (SYS.5)\n\n"
        "> 派生来源 (机读): `none`\n\n"
        "## 确认覆盖矩阵\n\n"
        "| 需求 | 确认场景 | 覆盖状态 |\n"
        "|:-----|:---------|:---------|\n"
        "| — | — | ❌ Not Covered |\n",
        encoding="utf-8",
    )

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(s, "sys-validation", str(doc))


def test_sys_verifier_is_noop_for_steps_without_internal_verifier(session):
    paths = _generate(session)
    result = iv.run_internal_verification(
        session, "development", paths["sys-requirements"]
    )
    assert result is None
    assert all(
        not key.startswith("development")
        for key in session.verification_independence
    )
