"""真实 PipelineSession 到静态 Demo ReplayBundle 的导出契约。"""

import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from yuleosh.pipeline.gates import write_gate_summary
from yuleosh.pipeline.replay import (
    ReplayValidationError,
    build_replay_manifest,
    export_replay_bundle,
)
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS


def _make_real_session(tmp_path: Path, run_id: str = "real-run-001") -> Path:
    project = tmp_path / "gpio-led-chaser"
    session_dir = project / ".osh" / "sessions" / run_id
    session_dir.mkdir(parents=True)
    spec = project / "docs" / "spec.md"
    spec.parent.mkdir(parents=True)
    spec.write_text("# GPIO demo\n\nThe system SHALL chase LEDs.\n", encoding="utf-8")

    steps = []
    for index, (key, agent, action, _handler) in enumerate(PIPELINE_STEPS, start=1):
        steps.append({
            "step": index,
            "name": key,
            "agent": agent,
            "action": action,
            "status": "pending",
            "started_at": None,
            "completed_at": None,
            "output_path": None,
            "errors": [],
        })
    first_key = PIPELINE_STEPS[0][0]
    steps[0].update({
        "status": "completed",
        "started_at": "2026-12-06T10:00:00",
        "completed_at": "2026-12-06T10:00:02",
        "output_path": "first.md",
    })
    (session_dir / "first.md").write_text("# 真实步骤产物\n", encoding="utf-8")

    session = {
        "name": "gpio-real-demo",
        "run_id": run_id,
        "project_dir": str(project),
        "spec_path": str(spec),
        "status": "completed",
        "current_step": 0,
        "created_at": "2026-12-06T10:00:00",
        "updated_at": "2026-12-06T10:00:02",
        "steps": steps,
        "artifacts": {first_key: "first.md"},
        "errors": [],
        "mock_mode": False,
        "gate_verdict": {"outcome": "unverified", "reason": "remaining steps not run"},
    }
    (session_dir / "session.json").write_text(
        json.dumps(session, ensure_ascii=False), encoding="utf-8"
    )
    write_gate_summary(SimpleNamespace(
        name=session["name"],
        session_dir=session_dir,
        steps=steps,
        project_dir=str(project),
    ))
    return session_dir


def _edit_session(session_dir: Path, **changes) -> None:
    path = session_dir / "session.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload.update(changes)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_manifest_preserves_real_identity_steps_and_artifact_hash(tmp_path):
    session_dir = _make_real_session(tmp_path)

    manifest = build_replay_manifest(session_dir, source_commit="abc123")

    assert manifest["schema"] == "yuleosh-demo-replay/1.0"
    assert manifest["run"]["id"] == "real-run-001"
    assert manifest["run"]["project"] == "gpio-led-chaser"
    assert manifest["run"]["source_commit"] == "abc123"
    assert manifest["run"]["outcome"] == "unverified"
    assert len(manifest["steps"]) == 104
    assert manifest["steps"][0]["status"] == "completed"
    assert manifest["steps"][1]["status"] == "not-run"
    assert manifest["timeline_supported"] is True
    assert len(manifest["gates"]) == 25

    artifact = next(a for a in manifest["artifacts"] if a.get("step_key") == PIPELINE_STEPS[0][0])
    assert artifact["name"] == "first.md"
    assert artifact["url"].startswith("artifacts/")
    assert artifact["sha256"] == hashlib.sha256(
        (session_dir / "first.md").read_bytes()
    ).hexdigest()
    assert manifest["run"]["spec_sha256"] == hashlib.sha256(
        (tmp_path / "gpio-led-chaser" / "docs" / "spec.md").read_bytes()
    ).hexdigest()


def test_failed_run_and_unexecuted_steps_remain_failed_and_not_run(tmp_path):
    session_dir = _make_real_session(tmp_path)
    session_path = session_dir / "session.json"
    session = json.loads(session_path.read_text(encoding="utf-8"))
    session["status"] = "failed"
    session["gate_verdict"] = {"outcome": "red", "reason": "real failure"}
    session["steps"][0].update({"status": "failed", "errors": ["compiler exited 1"]})
    session_path.write_text(json.dumps(session), encoding="utf-8")

    manifest = build_replay_manifest(session_dir)

    assert manifest["run"]["status"] == "failed"
    assert manifest["run"]["outcome"] == "red"
    assert manifest["steps"][0]["status"] == "failed"
    assert manifest["steps"][0]["errors"] == ["compiler exited 1"]
    assert all(step["status"] == "not-run" for step in manifest["steps"][1:])


def test_mock_run_is_rejected(tmp_path):
    session_dir = _make_real_session(tmp_path)
    _edit_session(session_dir, mock_mode=True)

    with pytest.raises(ReplayValidationError, match="mock"):
        build_replay_manifest(session_dir)


def test_run_id_must_match_session_directory(tmp_path):
    session_dir = _make_real_session(tmp_path)
    _edit_session(session_dir, run_id="different-run")

    with pytest.raises(ReplayValidationError, match="run_id"):
        build_replay_manifest(session_dir)


def test_registry_mismatch_is_rejected(tmp_path):
    session_dir = _make_real_session(tmp_path)
    session_path = session_dir / "session.json"
    session = json.loads(session_path.read_text(encoding="utf-8"))
    session["steps"] = session["steps"][:-1]
    session_path.write_text(json.dumps(session), encoding="utf-8")

    with pytest.raises(ReplayValidationError, match="registry"):
        build_replay_manifest(session_dir)


def test_missing_gate_summary_is_rejected(tmp_path):
    session_dir = _make_real_session(tmp_path)
    (session_dir / "gate-summary.json").unlink()

    with pytest.raises(ReplayValidationError, match="gate-summary"):
        build_replay_manifest(session_dir)


def test_artifact_outside_session_is_rejected(tmp_path):
    session_dir = _make_real_session(tmp_path)
    outside = session_dir.parent / "outside.md"
    outside.write_text("outside", encoding="utf-8")
    session_path = session_dir / "session.json"
    session = json.loads(session_path.read_text(encoding="utf-8"))
    session["steps"][0]["output_path"] = "../outside.md"
    session_path.write_text(json.dumps(session), encoding="utf-8")

    with pytest.raises(ReplayValidationError, match="session"):
        build_replay_manifest(session_dir)


def test_missing_timestamps_disable_automatic_playback(tmp_path):
    session_dir = _make_real_session(tmp_path)
    session_path = session_dir / "session.json"
    session = json.loads(session_path.read_text(encoding="utf-8"))
    session["steps"][0]["started_at"] = None
    session_path.write_text(json.dumps(session), encoding="utf-8")

    manifest = build_replay_manifest(session_dir)

    assert manifest["timeline_supported"] is False


def test_gate_summary_artifact_index_detects_tampering(tmp_path):
    session_dir = _make_real_session(tmp_path)
    (session_dir / "first.md").write_text("tampered after gate summary", encoding="utf-8")

    with pytest.raises(ReplayValidationError, match="hash"):
        build_replay_manifest(session_dir)


def test_source_spec_is_exported_with_its_real_hash(tmp_path):
    session_dir = _make_real_session(tmp_path)
    output_dir = tmp_path / "public" / "demo-replay"

    exported = export_replay_bundle(session_dir, output_dir)

    source_spec = exported["source_spec"]
    original = tmp_path / "gpio-led-chaser" / "docs" / "spec.md"
    copied = output_dir / source_spec["url"]
    assert source_spec["name"] == "spec.md"
    assert source_spec["sha256"] == hashlib.sha256(original.read_bytes()).hexdigest()
    assert copied.read_bytes() == original.read_bytes()


def test_export_cli_writes_bundle(tmp_path):
    session_dir = _make_real_session(tmp_path)
    output_dir = tmp_path / "cli-output"
    script = Path(__file__).resolve().parent.parent / "scripts" / "export_demo_replay.py"

    result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--session-dir",
            str(session_dir),
            "--output-dir",
            str(output_dir),
            "--source-commit",
            "cli-commit",
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["run"]["id"] == "real-run-001"
    assert manifest["run"]["source_commit"] == "cli-commit"


def test_export_copies_exact_bytes_and_builds_verified_evidence_zip(tmp_path):
    session_dir = _make_real_session(tmp_path)
    output_dir = tmp_path / "public" / "demo-replay"

    exported = export_replay_bundle(session_dir, output_dir, source_commit="abc123")

    manifest_path = output_dir / "manifest.json"
    on_disk = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert on_disk == exported
    artifact = next(a for a in exported["artifacts"] if a.get("step_key") == PIPELINE_STEPS[0][0])
    copied = output_dir / artifact["url"]
    assert copied.read_bytes() == (session_dir / "first.md").read_bytes()
    assert hashlib.sha256(copied.read_bytes()).hexdigest() == artifact["sha256"]

    pack = output_dir / exported["evidence_pack"]["url"]
    assert hashlib.sha256(pack.read_bytes()).hexdigest() == exported["evidence_pack"]["sha256"]
    with zipfile.ZipFile(pack) as archive:
        assert archive.testzip() is None
        assert "manifest.json" in archive.namelist()
        assert artifact["url"] in archive.namelist()
