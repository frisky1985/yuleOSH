#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Tests for the /demo real-run replay exporter."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from yuleosh.pipeline.replay import (
    SCHEMA,
    ReplayValidationError,
    build_replay_manifest,
    export_replay_bundle,
    validate_replay_bundle,
)
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS

KEYS = [k for (k, _agent, _action, _handler) in PIPELINE_STEPS]


def _make_session(tmp_path: Path, *, steps=None, artifacts=None,
                  mock_mode=False, verdict=None, spec_text="# spec\n",
                  gate_summary=None):
    project = tmp_path / "proj"
    session_dir = project / ".osh" / "sessions" / "runabc123"
    session_dir.mkdir(parents=True)
    spec_path = project / "docs" / "spec.md"
    spec_path.parent.mkdir(parents=True)
    spec_path.write_text(spec_text, encoding="utf-8")

    session = {
        "name": "gpio-led-chaser",
        "run_id": "runabc123",
        "project_dir": str(project),
        "spec_path": str(spec_path),
        "status": "completed",
        "created_at": "2026-12-07T00:00:00",
        "updated_at": "2026-12-07T00:10:00",
        "steps": steps or [],
        "artifacts": artifacts or {},
        "errors": [],
        "mock_mode": mock_mode,
        "gate_verdict": verdict,
        "token_usage_total": 1234,
    }
    (session_dir / "session.json").write_text(
        json.dumps(session, ensure_ascii=False), encoding="utf-8"
    )
    if gate_summary is not None:
        (session_dir / "gate-summary.json").write_text(
            json.dumps(gate_summary), encoding="utf-8"
        )
    return project, session_dir, spec_path


def _step(key, status="completed", start="2026-12-07T00:00:01",
          end="2026-12-07T00:00:02", errors=None):
    return {
        "step": KEYS.index(key) + 1,
        "name": key,
        "agent": "小明",
        "action": "x",
        "status": status,
        "started_at": start,
        "completed_at": end,
        "output_path": None,
        "errors": errors or [],
    }


# ---------------------------------------------------------------------------
# manifest fidelity
# ---------------------------------------------------------------------------

def test_manifest_contains_every_registered_step(tmp_path):
    _project, session_dir, _spec = _make_session(
        tmp_path, steps=[_step(KEYS[0]), _step(KEYS[1])]
    )
    manifest = build_replay_manifest(session_dir, project="gpio-led-chaser")

    assert manifest["schema"] == SCHEMA
    assert len(manifest["steps"]) == len(PIPELINE_STEPS) == 104
    assert [s["index"] for s in manifest["steps"]] == list(range(1, 105))
    assert manifest["steps"][0]["key"] == KEYS[0]
    # Steps the run never reached must be honest about it.
    assert manifest["steps"][2]["status"] == "not-run"
    assert manifest["steps"][2]["started_at"] is None


def test_status_fidelity_is_verbatim(tmp_path):
    steps = [
        _step(KEYS[0], "completed"),
        _step(KEYS[1], "failed", errors=["boom"]),
        _step(KEYS[2], "skipped"),
    ]
    _project, session_dir, _spec = _make_session(tmp_path, steps=steps)
    manifest = build_replay_manifest(session_dir, project="p")

    assert [s["status"] for s in manifest["steps"][:3]] == [
        "completed", "failed", "skipped",
    ]
    assert manifest["steps"][1]["errors"] == ["boom"]


def test_mock_run_is_refused(tmp_path):
    _project, session_dir, _spec = _make_session(
        tmp_path, steps=[_step(KEYS[0])], mock_mode=True
    )
    with pytest.raises(ReplayValidationError, match="mock"):
        build_replay_manifest(session_dir, project="p")


def test_outcome_comes_from_gate_verdict(tmp_path):
    _project, session_dir, _spec = _make_session(
        tmp_path,
        steps=[_step(KEYS[0])],
        verdict={"outcome": "unverified", "reason": "G2 failed"},
    )
    manifest = build_replay_manifest(session_dir, project="p")
    assert manifest["run"]["outcome"] == "unverified"
    assert manifest["run"]["reason"] == "G2 failed"


def test_timeline_requires_timestamps_on_every_terminal_step(tmp_path):
    ok = [_step(KEYS[0]), _step(KEYS[1])]
    _p, session_dir, _s = _make_session(tmp_path, steps=ok)
    assert build_replay_manifest(session_dir, project="p")["timeline_supported"] is True

    broken = [_step(KEYS[0]), _step(KEYS[1], end=None)]
    project2 = tmp_path / "p2"
    project2.mkdir()
    _p2, session_dir2, _s2 = _make_session(
        project2, steps=broken
    )
    assert build_replay_manifest(session_dir2, project="p")["timeline_supported"] is False


# ---------------------------------------------------------------------------
# artifact handling
# ---------------------------------------------------------------------------

def test_only_previewable_extensions_are_exported(tmp_path):
    _project, session_dir, _spec = _make_session(tmp_path, steps=[_step(KEYS[0])])
    md = session_dir / "sys-requirements.md"
    md.write_text("# req\n", encoding="utf-8")
    binary = session_dir / "firmware.bin"
    binary.write_bytes(b"\x00\x01")

    artifacts = {KEYS[0]: str(md), "firmware": str(binary)}
    session_path = session_dir / "session.json"
    data = json.loads(session_path.read_text(encoding="utf-8"))
    data["artifacts"] = artifacts
    session_path.write_text(json.dumps(data), encoding="utf-8")

    manifest = build_replay_manifest(session_dir, project="p")
    assert KEYS[0] in manifest["artifacts"]
    assert "firmware" not in manifest["artifacts"]
    assert manifest["steps"][0]["artifact_ids"] == [KEYS[0]]


def test_artifact_path_escape_is_rejected(tmp_path):
    _project, session_dir, _spec = _make_session(tmp_path, steps=[_step(KEYS[0])])
    outside = tmp_path / "outside.md"
    outside.write_text("secret", encoding="utf-8")
    session_path = session_dir / "session.json"
    data = json.loads(session_path.read_text(encoding="utf-8"))
    data["artifacts"] = {"leak": str(outside)}
    session_path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ReplayValidationError, match="escapes"):
        build_replay_manifest(session_dir, project="p")


# ---------------------------------------------------------------------------
# export + validation
# ---------------------------------------------------------------------------

def _export(tmp_path, *, steps=None):
    _project, session_dir, spec = _make_session(
        tmp_path,
        steps=steps or [_step(KEYS[0]), _step(KEYS[1])],
        gate_summary={"schema": "gate-summary-v1", "gates": [], "worst_gate_status": "failed"},
    )
    md = session_dir / "sys-requirements.md"
    md.write_text("# req\n", encoding="utf-8")
    session_path = session_dir / "session.json"
    data = json.loads(session_path.read_text(encoding="utf-8"))
    data["artifacts"] = {KEYS[0]: str(md)}
    session_path.write_text(json.dumps(data), encoding="utf-8")

    out = tmp_path / "bundle"
    manifest = export_replay_bundle(
        session_dir, out, project="gpio-led-chaser", source_commit="abc1234"
    )
    return out, manifest, spec


def test_export_writes_complete_bundle(tmp_path):
    out, manifest, spec = _export(tmp_path)

    assert (out / "manifest.json").is_file()
    assert (out / "artifacts" / "sys-requirements.md").is_file()
    assert (out / "source-spec.md").is_file()
    assert (out / "evidence-pack.zip").is_file()
    assert manifest["run"]["source_commit"] == "abc1234"
    assert manifest["run"]["id"] == "runabc123"
    assert manifest["gates"]["worst_gate_status"] == "failed"
    expected = hashlib.sha256(spec.read_bytes()).hexdigest()
    assert manifest["run"]["spec_sha256"] == expected
    assert manifest["source_spec"]["sha256"] == expected
    assert manifest["evidence_pack"]["sha256"]

    # Validation round-trips without raising.
    assert validate_replay_bundle(out)["run"]["id"] == "runabc123"
    with zipfile.ZipFile(out / "evidence-pack.zip") as zf:
        names = set(zf.namelist())
    assert "session.json" in names
    assert "gate-summary.json" in names
    assert "artifacts/sys-requirements.md" in names


def test_validation_detects_artifact_tampering(tmp_path):
    out, _manifest, _spec = _export(tmp_path)
    target = out / "artifacts" / "sys-requirements.md"
    target.write_text("# tampered\n", encoding="utf-8")
    with pytest.raises(ReplayValidationError, match="hash mismatch"):
        validate_replay_bundle(out)


def test_validation_detects_broken_evidence_pack(tmp_path):
    out, _manifest, _spec = _export(tmp_path)
    pack = out / "evidence-pack.zip"
    pack.write_bytes(b"definitely not a zip")
    data = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    data["evidence_pack"]["sha256"] = hashlib.sha256(pack.read_bytes()).hexdigest()
    (out / "manifest.json").write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ReplayValidationError, match="ZIP"):
        validate_replay_bundle(out)


def test_validation_rejects_url_traversal(tmp_path):
    out, _manifest, _spec = _export(tmp_path)
    data = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    key = next(iter(data["artifacts"]))
    data["artifacts"][key]["url"] = "/demo-replay/../../etc/passwd"
    (out / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ReplayValidationError, match="escapes"):
        validate_replay_bundle(out)
