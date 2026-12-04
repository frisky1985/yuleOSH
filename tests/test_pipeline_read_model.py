# @tests src/yuleosh/pipeline/gates.py, src/yuleosh/api/pipeline.py

import json

import pytest

from yuleosh.pipeline.gates import GATES, validate_gates_contract
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS


def _build_read_model(state, run=None, project_dir=None):
    from yuleosh.api import pipeline as api_pipeline

    builder = getattr(api_pipeline, "build_pipeline_read_model", None)
    assert callable(builder), "checkpoint read-model builder is missing"
    return builder(state, run=run, project_dir=project_dir)


def _state(status="completed", overrides=None):
    overrides = overrides or {}
    return {
        "pipeline_name": "agent-pipeline",
        "status": status,
        "steps": [
            {
                "step_id": entry[0],
                "name": entry[2],
                "agent": entry[1],
                "status": overrides.get(entry[0], "passed"),
                "completed_at": "2026-01-01T00:00:01",
            }
            for entry in PIPELINE_STEPS
        ],
    }


def _write_gate_summary(project_dir, run_id="run-1", overrides=None):
    overrides = overrides or {}
    gates = []
    for gate in GATES:
        gates.append({
            "gate": gate["gate"],
            "status": overrides.get(gate["gate"], "passed"),
            "advisory": gate.get("advisory", False),
        })
    worst = next(
        (status for status in ("failed", "stale", "not-run", "retry", "warning", "skipped")
         if any(g["status"] == status for g in gates)),
        "passed",
    )
    session_dir = project_dir / ".osh" / "sessions" / run_id
    session_dir.mkdir(parents=True)
    (session_dir / "gate-summary.json").write_text(json.dumps({
        "schema": "gate-summary-v1",
        "worst_gate_status": worst,
        "gates": gates,
    }), encoding="utf-8")


def _persist_real_session(project_dir, monkeypatch, *, config=None,
                          traceability=None, signoffs=None):
    from yuleosh.pipeline.gates import classify_run_outcome, load_gate_summary
    from yuleosh.pipeline.session import PipelineSession

    monkeypatch.setenv("OSH_HOME", str(project_dir))
    monkeypatch.delenv("OSH_SESSIONS_DIR", raising=False)
    monkeypatch.setenv("OSH_TRACE_GATE", "1")
    session = PipelineSession(
        "agent-pipeline", str(project_dir / "spec.md"),
        run_id="run-1", config=config,
    )
    session.status = "completed"
    summary = load_gate_summary(
        project_dir / ".osh" / "sessions" / "run-1" / "gate-summary.json")
    session.gate_verdict = classify_run_outcome(
        session.status, session.errors, summary,
        config=session.config, traceability=traceability, signoffs=signoffs,
    )
    session._save()
    return session


def test_gate_contract_has_explicit_process_stage_and_delivery_metadata():
    assert len(GATES) == 25
    assert len(PIPELINE_STEPS) == 104
    assert validate_gates_contract([entry[0] for entry in PIPELINE_STEPS]) == []
    assert len({gate["gate"] for gate in GATES}) == len(GATES)

    for gate in GATES:
        process_ids = gate.get("process_ids")
        assert isinstance(process_ids, list) and process_ids, gate["gate"]
        assert len(process_ids) == len(set(process_ids)), gate["gate"]
        assert all(isinstance(pid, str) and pid for pid in process_ids)
        assert isinstance(gate.get("stage"), str) and gate["stage"], gate["gate"]
        assert isinstance(gate.get("delivery_required"), bool), gate["gate"]

    assert GATES[0]["process_ids"] == ["SYS.1", "SYS.2", "SYS.3", "SYS.4", "SYS.5"]
    assert GATES[17]["process_ids"] == ["HWE.1", "HWE.2", "HWE.3", "HWE.4"]
    assert GATES[18]["process_ids"] == ["MLE.1", "MLE.2", "MLE.3", "MLE.4"]
    assert GATES[4]["delivery_required"] is False
    assert GATES[1]["delivery_required"] is True


def test_gate_contract_rejects_duplicate_gate_ids(monkeypatch):
    from yuleosh.pipeline import gates as gates_module

    monkeypatch.setattr(gates_module, "GATES", [*GATES, dict(GATES[0])])
    violations = validate_gates_contract([entry[0] for entry in PIPELINE_STEPS])
    assert any("duplicate gate" in violation for violation in violations)


@pytest.mark.parametrize("mode", ["unknown", None])
def test_unknown_mode_cannot_be_green(tmp_path, mode):
    _write_gate_summary(tmp_path)

    payload = _build_read_model(
        _state(), run={"run_id": "run-1", "mode": mode}, project_dir=tmp_path)

    assert payload["mode"] == "unknown"
    assert payload["is_partial"] is True
    assert payload["outcome"]["outcome"] == "unverified"


def test_complete_full_run_exposes_stable_read_model_and_legacy_fields(tmp_path):
    _write_gate_summary(tmp_path)
    state = _state()

    payload = _build_read_model(
        state, run={"run_id": "run-1", "mode": "full"}, project_dir=tmp_path)

    assert {"processes", "gates", "steps", "scope", "mode", "outcome", "run_id"} <= set(payload)
    assert payload["run_id"] == "run-1"
    assert payload["mode"] == "full"
    assert payload["scope"] == "legacy_full"
    assert payload["is_partial"] is False
    assert payload["outcome"]["outcome"] == "green"
    assert payload["steps"] == state["steps"]
    assert payload["state"]["status"] == "completed"
    assert len(payload["gates"]) == 25
    assert payload["gates"][0]["process_ids"] == GATES[0]["process_ids"]
    process = next(p for p in payload["processes"] if p["process_id"] == "SYS.1")
    assert process["gate_ids"] == ["G0"]
    assert process["status"] == "passed"


@pytest.mark.parametrize("mode", ["selected", "inject", "scoped"])
def test_partial_run_modes_never_grant_green_even_with_green_summary(tmp_path, mode):
    _write_gate_summary(tmp_path)
    payload = _build_read_model(
        _state(), run={"run_id": "run-1", "mode": mode}, project_dir=tmp_path)

    assert payload["mode"] == mode
    assert payload["is_partial"] is True
    assert payload["outcome"]["outcome"] != "green"


@pytest.mark.parametrize("mode", ["full", "resume"])
def test_full_and_resume_partiality_comes_from_actual_steps(tmp_path, mode):
    _write_gate_summary(tmp_path)
    state = _state(overrides={"spec-check": "pending"})
    pending_step = next(s for s in state["steps"] if s["step_id"] == "spec-check")
    pending_step["completed_at"] = None

    payload = _build_read_model(
        state, run={"run_id": "run-1", "mode": mode}, project_dir=tmp_path)

    assert payload["is_partial"] is True
    assert pending_step["status"] == "pending"  # legacy step payload unchanged
    legacy_step = next(s for s in payload["steps"] if s["step_id"] == "spec-check")
    assert legacy_step["status"] == "pending"
    gate = next(g for g in payload["gates"] if g["gate"] == "G1")
    assert gate["status"] == "not-run"
    assert payload["outcome"]["outcome"] == "unverified"


def test_failed_step_is_distinct_and_fail_closed(tmp_path):
    _write_gate_summary(tmp_path)
    state = _state(status="failed", overrides={"spec-check": "failed"})
    payload = _build_read_model(
        state, run={"run_id": "run-1", "mode": "full"}, project_dir=tmp_path)

    gate = next(g for g in payload["gates"] if g["gate"] == "G1")
    assert gate["status"] == "failed"
    assert payload["outcome"]["outcome"] == "red"


def test_stale_gate_is_distinct_and_fail_closed(tmp_path):
    _write_gate_summary(tmp_path, overrides={"G7": "stale"})
    payload = _build_read_model(
        _state(), run={"run_id": "run-1", "mode": "full"}, project_dir=tmp_path)

    gate = next(g for g in payload["gates"] if g["gate"] == "G7")
    process = next(p for p in payload["processes"] if p["process_id"] == "SWE.5")
    assert gate["status"] == "stale"
    assert process["status"] == "stale"
    assert payload["is_partial"] is True
    assert payload["outcome"]["outcome"] == "unverified"


@pytest.mark.parametrize("bad_status", ["corrupted", {"unexpected": "value"}])
def test_unknown_gate_summary_status_is_fail_closed(tmp_path, bad_status):
    _write_gate_summary(tmp_path, overrides={"G7": bad_status})

    payload = _build_read_model(
        _state(), run={"run_id": "run-1", "mode": "full"}, project_dir=tmp_path)

    gate = next(g for g in payload["gates"] if g["gate"] == "G7")
    assert gate["status"] == "not-run"
    assert payload["outcome"]["outcome"] == "unverified"


def test_skipped_step_is_not_a_pass(tmp_path):
    _write_gate_summary(tmp_path)
    state = _state(overrides={"spec-check": "skipped"})
    payload = _build_read_model(
        state, run={"run_id": "run-1", "mode": "full"}, project_dir=tmp_path)

    gate = next(g for g in payload["gates"] if g["gate"] == "G1")
    assert gate["status"] == "skipped"
    assert payload["is_partial"] is True
    assert payload["outcome"]["outcome"] == "unverified"


def test_read_model_preserves_orchestrator_awaiting_signoff_verdict(
        tmp_path, monkeypatch):
    _write_gate_summary(tmp_path)
    session = _persist_real_session(
        tmp_path, monkeypatch,
        signoffs={"G1": {"signed": False, "reason": "human review required"}},
    )
    assert session.gate_verdict["outcome"] == "awaiting-signoff"

    payload = _build_read_model(
        _state(), run={"run_id": "run-1", "mode": "full"}, project_dir=tmp_path)

    assert payload["outcome"] == session.gate_verdict


def test_read_model_preserves_orchestrator_traceability_verdict(
        tmp_path, monkeypatch):
    _write_gate_summary(tmp_path)
    session = _persist_real_session(
        tmp_path, monkeypatch,
        traceability={"total_requirements": 2, "with_test_coverage": 0},
    )
    assert session.gate_verdict["outcome"] == "unverified"
    assert session.gate_verdict["traceability"]["status"] == "failed"

    payload = _build_read_model(
        _state(), run={"run_id": "run-1", "mode": "full"}, project_dir=tmp_path)

    assert payload["outcome"] == session.gate_verdict


def test_full_run_preserves_explicitly_declared_na_gate_outcome(tmp_path, monkeypatch):
    _write_gate_summary(tmp_path, overrides={"G3": "skipped"})
    session = _persist_real_session(
        tmp_path, monkeypatch, config={"na_gates": ["G3"]})
    persisted = json.loads(
        (tmp_path / ".osh" / "sessions" / "run-1" / "session.json")
        .read_text(encoding="utf-8"))
    assert "config" not in persisted  # PipelineSession.to_dict 的真实持久化契约
    assert persisted["gate_verdict"]["outcome"] == "green"

    payload = _build_read_model(
        _state(), run={"run_id": "run-1", "mode": "full"}, project_dir=tmp_path)

    assert payload["is_partial"] is True
    assert payload["outcome"] == session.gate_verdict
    assert payload["outcome"]["declared_na"] == ["G3"]


def test_corrupted_declared_na_gate_cannot_reuse_stored_green(tmp_path, monkeypatch):
    _write_gate_summary(tmp_path, overrides={"G3": "skipped"})
    session = _persist_real_session(
        tmp_path, monkeypatch, config={"na_gates": ["G3"]})
    assert session.gate_verdict["outcome"] == "green"
    assert session.gate_verdict["declared_na"] == ["G3"]

    # stored GREEN 形成后，证据文件被损坏；所有 checkpoint steps 仍为 passed。
    summary_path = tmp_path / ".osh" / "sessions" / "run-1" / "gate-summary.json"
    corrupted = json.loads(summary_path.read_text(encoding="utf-8"))
    gate = next(g for g in corrupted["gates"] if g["gate"] == "G3")
    gate["status"] = "corrupted"
    corrupted["worst_gate_status"] = "corrupted"
    summary_path.write_text(json.dumps(corrupted), encoding="utf-8")

    payload = _build_read_model(
        _state(), run={"run_id": "run-1", "mode": "full"}, project_dir=tmp_path)

    assert payload["outcome"]["outcome"] == "unverified"
    assert any(
        g["gate"] == "G3" and g["status"] == "corrupted"
        for g in payload["outcome"]["blocking_gates"]
    )


def test_missing_gate_summary_cannot_be_green(tmp_path):
    payload = _build_read_model(
        _state(), run={"run_id": "missing", "mode": "full"}, project_dir=tmp_path)
    assert payload["outcome"]["outcome"] == "unverified"


def test_unknown_run_metadata_is_explicit(tmp_path):
    payload = _build_read_model(_state(), project_dir=tmp_path)
    assert payload["run_id"] is None
    assert payload["mode"] == "unknown"
    assert payload["scope"] == "unknown"
    assert payload["is_partial"] is True
    assert payload["outcome"]["outcome"] == "unverified"
