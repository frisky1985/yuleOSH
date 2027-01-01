"""P2 internal verifiers for S.U.P.E.R analysis, PRD and architecture.

The three LLM generation steps no longer lean only on neighbouring review
steps.  Their deterministic child verifiers re-read the source spec and fail
closed on missing coverage, invented traceability, incomplete documents or
architecture drift.  Mock mode uses the same contract; it is not exempt.
"""

from __future__ import annotations
from types import SimpleNamespace

import hashlib
import json
from pathlib import Path

import pytest

from yuleosh.pipeline import internal_verification as iv
from yuleosh.pipeline.orchestrator import _mock_llm_client
from yuleosh.pipeline.process_coverage import (
    build_coverage_matrix,
    validate_coverage_matrix,
)
from yuleosh.pipeline.session import PipelineSession, PipelineStepError
from yuleosh.pipeline.step_handlers.analysis import (
    step_hermes_prd,
    step_super_analysis,
)
from yuleosh.pipeline.step_handlers.execution import step_claude_arch

PRD_ARCH_STEPS = ("super-analysis", "prd", "architecture")
_HANDLERS = {
    "super-analysis": step_super_analysis,
    "prd": step_hermes_prd,
    "architecture": step_claude_arch,
}

SPEC = """# Window anti-pinch

## 需求

### SR-001: Obstacle detection
- The system SHALL detect an obstacle in the window path.

### SR-002: Reversal
- The system SHALL reverse the motor when an obstacle is detected.

### Scenario: pinch reversal
GIVEN an obstacle is detected
WHEN the window is closing
THEN the motor reverses
"""


@pytest.fixture()
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("OSH_SESSIONS_DIR", str(tmp_path / "sessions"))
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC, encoding="utf-8")
    s = PipelineSession(
        "p2-prd-arch", str(spec), llm_client=_mock_llm_client()
    )
    s.project_dir = str(tmp_path)
    s.mock_mode = True
    return s


def _generate(session, steps=PRD_ARCH_STEPS) -> dict[str, str]:
    paths: dict[str, str] = {}
    for key in steps:
        path = _HANDLERS[key](session)
        session.artifacts[key] = path
        paths[key] = path
    return paths


def _replace(path: str, old: str, new: str, *, all_occurrences: bool = False) -> None:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    assert old in text, f"expected {old!r} in {path}"
    count = -1 if all_occurrences else 1
    p.write_text(text.replace(old, new, count), encoding="utf-8")


def _remove_lines(path: str, needle: str) -> None:
    p = Path(path)
    lines = p.read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if needle not in line]
    assert kept != lines, f"expected a line containing {needle!r} in {path}"
    p.write_text("\n".join(kept) + "\n", encoding="utf-8")


def test_matrix_declares_prd_and_architecture_internal_verifiers():
    matrix = build_coverage_matrix()
    parents = [a for a in matrix if a.parent_step_key is None]
    children = [a for a in matrix if a.parent_step_key is not None]

    assert len(parents) == 104
    assert len(matrix) == 114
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
    assert validate_coverage_matrix(matrix) == []

    by_id = {a.activity_id: a for a in matrix}
    for step in PRD_ARCH_STEPS:
        parent = by_id[step]
        child = by_id[f"{step}.verify"]
        assert parent.verified_by == f"{step}.verify"
        assert child.parent_step_key == step
        assert child.step_key == step
        assert child.activity_type == "verification"
        assert child.verification_channel == "deterministic"
        assert child.gate_id == parent.gate_id
        assert child.process_ids == parent.process_ids
        assert child.required_evidence


@pytest.mark.parametrize("step_key", PRD_ARCH_STEPS)
def test_prd_arch_verifier_passes_on_real_mock_handler_output(session, step_key):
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


def test_super_analysis_rejects_missing_requirement_trace(session):
    paths = _generate(session)
    _remove_lines(paths["super-analysis"], "- SR-002 —")

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(
            session, "super-analysis", paths["super-analysis"]
        )


def test_super_analysis_rejects_invented_requirement_trace(session):
    paths = _generate(session)
    with Path(paths["super-analysis"]).open("a", encoding="utf-8") as stream:
        stream.write("\n- SR-999 — invented requirement\n")

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(
            session, "super-analysis", paths["super-analysis"]
        )


def test_super_analysis_rejects_tampered_source_metadata(session):
    paths = _generate(session)
    _replace(paths["super-analysis"], "> Source spec:", "> Source:")

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(
            session, "super-analysis", paths["super-analysis"]
        )


def test_prd_rejects_missing_spec_section(session):
    paths = _generate(session)
    _replace(paths["prd"], "SR-002", "SR-999", all_occurrences=True)

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(session, "prd", paths["prd"])


def test_prd_rejects_uncovered_shall_even_when_section_id_remains(session):
    paths = _generate(session)
    # Keep the (SR-002) heading but remove its only functional requirement row.
    _remove_lines(paths["prd"], "| FR-002 |")

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(session, "prd", paths["prd"])


def test_prd_rejects_missing_out_of_scope_section(session):
    paths = _generate(session)
    _replace(paths["prd"], "## Out of Scope", "## Scope Notes")

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(session, "prd", paths["prd"])


def test_architecture_rejects_orphan_requirement(session):
    paths = _generate(session)
    _remove_lines(paths["architecture"], "| DES-002 |")

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(session, "architecture", paths["architecture"])


def test_architecture_rejects_dangling_requirement_reference(session):
    paths = _generate(session)
    _replace(paths["architecture"], "| SR-002 |", "| SR-999 |")

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(session, "architecture", paths["architecture"])


def test_architecture_rejects_scope_drift(session):
    paths = _generate(session)
    with Path(paths["architecture"]).open("a", encoding="utf-8") as stream:
        stream.write("\nThe design introduces Rte_Write and SchM components.\n")

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(session, "architecture", paths["architecture"])


def test_architecture_rejects_missing_design_units_section(session):
    paths = _generate(session)
    _replace(paths["architecture"], "## Design Units", "## Units")

    with pytest.raises(PipelineStepError):
        iv.run_internal_verification(session, "architecture", paths["architecture"])


def test_provider_unavailable_skip_is_inherited_not_failed(session, tmp_path):
    paths = _generate(session)
    skipped = tmp_path / "prd.json"
    skipped.write_text(json.dumps({
        "status": "skipped",
        "category": "llm_provider_unavailable",
        "reason": "provider unavailable",
    }), encoding="utf-8")

    evidence = iv.run_internal_verification(session, "prd", str(skipped))

    assert evidence is not None
    child = session.verification_independence["prd.verify"]
    assert child["step_status"] == "skipped"
    assert child["level"] == "none"
    assert "provider unavailable" in child["reason"]


def test_prd_arch_verifier_remains_noop_for_unmapped_step(session):
    paths = _generate(session)
    result = iv.run_internal_verification(
        session, "development", paths["architecture"]
    )
    assert result is None
    assert "development.verify" not in session.verification_independence


# ── 2027-01-02: design 表容错 + drift 基线感知 ─────────────────────────


def test_design_rows_tolerate_backticks_and_bold():
    """`DES-001` / **DES-001** 是合法表格写法，不能判非法。"""
    from yuleosh.pipeline.internal_verification import _parse_table_under

    text = """### Design Units

| DES-ID | Module | Satisfies | Interfaces |
| --- | --- | --- | --- |
| `DES-POS-001` | ScmPosition | **SCM-POS-001** | ScmPosition.h |
"""
    columns, rows = _parse_table_under(text, "design units")

    assert rows[0]["des_id"] == "DES-POS-001"
    assert rows[0]["satisfies"] == "SCM-POS-001"


def test_drift_rule_is_baseline_aware(tmp_path):
    """AUTOSAR 模板工程里出现 Rte_/BSW 不算过度设计；纯 C 工程仍算。"""
    from yuleosh.pipeline.step_handlers.review_arch import (
        _deterministic_drift_findings,
    )

    arch = "架构使用 Rte_ 与 BSW 组件"
    spec = "系统 SHALL 控制座椅"

    flagged = _deterministic_drift_findings(spec, arch)
    assert any(f["rule"] == "ARCH-DRIFT-AUTOSAR" for f in flagged)

    assert _deterministic_drift_findings(spec, arch, baseline_autosar=True) == []


def test_project_baseline_detects_bsw(tmp_path):
    from yuleosh.pipeline.internal_verification import _project_baseline_is_autosar

    (tmp_path / "src" / "bsw").mkdir(parents=True)
    (tmp_path / "src" / "bsw" / "Std_Types.h").write_text("// x\n", encoding="utf-8")

    session = SimpleNamespace(project_dir=str(tmp_path))
    assert _project_baseline_is_autosar(session) is True

    plain = tmp_path / "plain"
    (plain / "src").mkdir(parents=True)
    assert _project_baseline_is_autosar(
        SimpleNamespace(project_dir=str(plain))
    ) is False


# ── 2027-01-02 Phase 2: 架构 ↔ 接口契约一致性 ──────────────────────────

CONTRACT_SPEC = """# Seat controller

## 需求

### SCM-PLAT-001: 平台模式
- The system SHALL keep a platform mode state machine

### SCM-POS-001: 位置控制
- The system SHALL drive the slide motor

## 接口契约

### ScmPlatform.h

```c
// @req SCM-PLAT-001
Std_ReturnType ScmPlatform_Init(void);
```

### ScmPosition.h

```c
// @req SCM-POS-001
Std_ReturnType ScmPosition_SetTarget(uint16_t target);
```

## 状态所有权

| 状态 | 类型 | 所有者 | 初值 | 需求 |
| --- | --- | --- | --- | --- |
| platform_mode | uint8_t | ScmPlatform | 0 | SCM-PLAT-001 |
"""

CONTRACT_ARCH = """# Seat controller — Architecture Design

## Project Overview
Seat controller platform.

## Directory Structure
| path | purpose |
|---|---|
| src/scm | controller |

## Bounded Contexts
- platform

## Architecture Decision Records
| id | decision |
|---|---|
| ADR-001 | static allocation |

## Key Design Considerations
- determinism

## Design Units
| DES-ID | Module | Satisfies | Interfaces |
|---|---|---|---|
| DES-001 | ScmPlatform | SCM-PLAT-001 | ScmPlatform.h · ScmPlatform_Init(void) |
| DES-002 | ScmPosition | SCM-POS-001 | ScmPosition.h · ScmPosition_SetTarget(uint16_t) |
"""


def _contract_session(tmp_path: Path) -> SimpleNamespace:
    spec = tmp_path / "spec.md"
    spec.write_text(CONTRACT_SPEC, encoding="utf-8")
    return SimpleNamespace(spec_path=str(spec), project_dir=str(tmp_path))


def _check(result, name):
    return next(c for c in result["checks"] if c["name"] == name)


def test_architecture_accepts_modules_from_spec_contract(tmp_path):
    session = _contract_session(tmp_path)
    doc = tmp_path / "architecture.md"
    doc.write_text(CONTRACT_ARCH, encoding="utf-8")

    result = iv.verify_architecture(session, str(doc))

    assert result["status"] == "passed", [
        c for c in result["checks"] if not c["passed"]
    ]


def test_architecture_rejects_invented_module(tmp_path):
    session = _contract_session(tmp_path)
    doc = tmp_path / "architecture.md"
    doc.write_text(
        CONTRACT_ARCH.replace("| ScmPosition | SCM-POS-001 |", "| SeatCtrl | SCM-POS-001 |"),
        encoding="utf-8",
    )

    result = iv.verify_architecture(session, str(doc))

    assert result["status"] == "failed"
    check = _check(result, "design_modules_match_contracts")
    assert not check["passed"]
    assert "SeatCtrl" in check["detail"]


def test_architecture_rejects_unreferenced_contract_header(tmp_path):
    session = _contract_session(tmp_path)
    doc = tmp_path / "architecture.md"
    doc.write_text(
        CONTRACT_ARCH.replace(
            "| ScmPosition.h · ScmPosition_SetTarget(uint16_t) |",
            "| ScmPosition_SetTarget |",
        ),
        encoding="utf-8",
    )

    result = iv.verify_architecture(session, str(doc))

    check = _check(result, "contract_headers_referenced")
    assert not check["passed"]
    assert "ScmPosition" in check["detail"]


def test_contract_checks_skipped_without_spec_contract(tmp_path):
    """没有接口契约的 spec 不应被这套检查凭空判红。"""
    spec = tmp_path / "spec.md"
    spec.write_text(
        "# demo\n\n### SR-001: x\n- The system SHALL do x\n", encoding="utf-8"
    )
    doc = tmp_path / "architecture.md"
    doc.write_text(
        CONTRACT_ARCH.replace("ScmPlatform.h · ScmPlatform_Init(void)", "IF-001")
        .replace("ScmPosition.h · ScmPosition_SetTarget(uint16_t)", "IF-002"),
        encoding="utf-8",
    )
    session = SimpleNamespace(spec_path=str(spec), project_dir=str(tmp_path))

    result = iv.verify_architecture(session, str(doc))

    names = {c["name"] for c in result["checks"]}
    assert "design_modules_match_contracts" not in names
    assert "contract_headers_referenced" not in names
