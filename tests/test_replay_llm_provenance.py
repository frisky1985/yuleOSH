"""replay bundle 的 LLM 溯源证据接线测试。

覆盖：
- manifest 透传 run.llm_provenance（调用数 / 绑定数 / 侧车哈希）
- 旧 session（无该字段）→ None，不伪造
- 导出 bundle 时侧车证据进入 evidence-pack，并可通过 validate 复算
- 侧车哈希被改写 → validate 判红
"""

# @tests src/yuleosh/pipeline/replay.py

import json
from pathlib import Path

import pytest

from yuleosh.pipeline.replay import (
    LLM_PROVENANCE_NAME,
    MANIFEST_NAME,
    ReplayValidationError,
    build_replay_manifest,
    export_replay_bundle,
    validate_replay_bundle,
)


def _make_session(tmp_path: Path, *, with_provenance=True):
    project = tmp_path / "proj"
    session_dir = project / ".osh" / "sessions" / "runprov01"
    session_dir.mkdir(parents=True)
    spec_path = project / "docs" / "spec.md"
    spec_path.parent.mkdir(parents=True)
    spec_path.write_text("# spec\n", encoding="utf-8")

    artifact = session_dir / "arch-review.md"
    artifact.write_text("# arch\n", encoding="utf-8")

    session = {
        "name": "prov-run",
        "run_id": "runprov01",
        "project_dir": str(project),
        "spec_path": str(spec_path),
        "status": "completed",
        "steps": [{
            "step": 1, "name": "arch-review", "agent": "小克", "action": "arch",
            "status": "completed", "started_at": "2026-12-07T00:00:01",
            "completed_at": "2026-12-07T00:00:02",
            "output_path": str(artifact), "errors": [],
        }],
        "artifacts": {"arch-review": str(artifact)},
        "errors": [],
        "mock_mode": False,
    }
    if with_provenance:
        session["llm_provenance"] = {
            "policy": {"mode": "record"},
            "calls": [{"call_id": "arch-review#1", "record_sha": "a" * 64}],
            "artifact_bindings": [{
                "step_key": "arch-review", "artifact_key": "arch-review",
                "sha256": "b" * 64, "call_id": "arch-review#1",
            }],
        }
        (session_dir / LLM_PROVENANCE_NAME).write_text(
            json.dumps({"schema": "yuleosh-llm-provenance/1.0", "calls": []}),
            encoding="utf-8",
        )
    (session_dir / "session.json").write_text(
        json.dumps(session, ensure_ascii=False), encoding="utf-8"
    )
    return project, session_dir


def test_manifest_exposes_provenance_summary(tmp_path):
    _project, session_dir = _make_session(tmp_path)
    manifest = build_replay_manifest(session_dir, project="prov-run")

    prov = manifest["run"]["llm_provenance"]
    assert prov["policy"] == "record"
    assert prov["calls"] == 1
    assert prov["artifact_bindings"] == 1
    assert prov["sidecar_sha256"]


def test_manifest_without_provenance_is_none(tmp_path):
    _project, session_dir = _make_session(tmp_path, with_provenance=False)
    manifest = build_replay_manifest(session_dir, project="prov-run")
    assert manifest["run"]["llm_provenance"] is None


def test_export_packs_sidecar_and_validates(tmp_path):
    _project, session_dir = _make_session(tmp_path)
    out = tmp_path / "bundle"
    manifest = export_replay_bundle(session_dir, out, project="prov-run")

    assert manifest["run"]["llm_provenance"]["sidecar_sha256"]
    import zipfile

    with zipfile.ZipFile(out / "evidence-pack.zip") as zf:
        assert LLM_PROVENANCE_NAME in zf.namelist()
    assert validate_replay_bundle(out)["run"]["llm_provenance"]["calls"] == 1


def test_validate_rejects_sidecar_hash_mismatch(tmp_path):
    _project, session_dir = _make_session(tmp_path)
    out = tmp_path / "bundle"
    export_replay_bundle(session_dir, out, project="prov-run")

    manifest_path = out / MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["run"]["llm_provenance"]["sidecar_sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ReplayValidationError, match="provenance sidecar hash mismatch"):
        validate_replay_bundle(out)
