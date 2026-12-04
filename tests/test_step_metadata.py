"""Tests for yuleosh.pipeline.step_metadata — phase + ASPICE mapping."""

from yuleosh.pipeline.gates import GATES
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS
from yuleosh.pipeline.step_metadata import (
    DISCLAIMER,
    GATE_ASPICE,
    PHASES,
    phase_manifest,
    phase_for_gate,
    step_metadata,
)


def test_every_gate_in_exactly_one_phase():
    """All 25 gates are covered by the phase manifest, no gate duplicated."""
    gate_ids = [g["gate"] for g in GATES]
    phase_gate_ids = [gid for p in PHASES for gid in p["gates"]]
    assert set(phase_gate_ids) == set(gate_ids)
    assert len(phase_gate_ids) == len(set(phase_gate_ids))  # no dup


def test_phases_ordered_and_contiguous():
    orders = [p["order"] for p in PHASES]
    assert orders == sorted(orders)
    assert orders == list(range(1, len(PHASES) + 1))


def test_every_step_maps_to_a_phase():
    """No orphan / unmapped steps among the 104 registered steps."""
    unmapped = []
    for step_key, _agent, _name, _handler in PIPELINE_STEPS:
        meta = step_metadata(step_key)
        if not meta["phase"] or not meta["gate"]:
            unmapped.append(step_key)
    assert unmapped == [], f"unmapped steps: {unmapped}"


def test_manifest_step_counts_match_registry():
    """Sum of per-phase step counts == total registered steps."""
    manifest = phase_manifest()
    total = sum(p["step_count"] for p in manifest)
    assert total == len(PIPELINE_STEPS)
    # each phase's own gate step_count sum equals its step_count
    for p in manifest:
        assert p["step_count"] == sum(g["step_count"] for g in p["gates"])


def test_manifest_matches_declared_phases():
    manifest = phase_manifest()
    assert [p["id"] for p in manifest] == [p["id"] for p in PHASES]
    for declared, actual in zip(PHASES, manifest):
        assert actual["name"] == declared["name"]
        assert actual["gate_count"] == len(declared["gates"])


def test_unknown_step_degrades_gracefully():
    meta = step_metadata("no-such-step-xyz")
    assert meta["gate"] is None
    assert meta["phase"] is None
    assert meta["aspice_process"] == "未映射"
    assert meta["is_custom"] is True


def test_custom_gates_flagged_honestly():
    # G4 (advisory external review), G8 (safety gate), G9 (CM gate) are custom
    for gate_id in ("G4", "G8", "G9"):
        assert GATE_ASPICE[gate_id]["custom"] is True, gate_id
    # A SWE.1 / SWE.5 gate is standard-mapped (not custom)
    for gate_id in ("G1", "G7"):
        assert GATE_ASPICE[gate_id]["custom"] is False, gate_id
    # spot-check a real step
    meta = step_metadata("spec-check")
    assert meta["gate"] == "G1"
    assert meta["aspice_process"] == "SWE.1"
    assert meta["is_custom"] is False


def test_phase_for_gate_roundtrip():
    for phase in PHASES:
        for gid in phase["gates"]:
            assert phase_for_gate(gid)["id"] == phase["id"]


def test_disclaimer_present():
    assert "不代表" in DISCLAIMER
    assert "自定义" in DISCLAIMER
