"""Export one real PipelineSession as a verifiable static demo replay bundle."""

from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from pathlib import Path
from typing import Any

from yuleosh.pipeline.gates import load_gate_summary
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS

SCHEMA = "yuleosh-demo-replay/1.0"
_PREVIEW_EXTENSIONS = {
    ".md", ".markdown", ".json", ".txt", ".log", ".yaml", ".yml",
    ".csv", ".xml", ".html", ".htm", ".rst", ".adoc", ".c", ".h",
}
_TERMINAL_STEP_STATUSES = {"completed", "failed", "skipped"}


class ReplayValidationError(ValueError):
    """Raised when a session cannot be represented honestly as a real replay."""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _read_session(session_dir: Path) -> dict[str, Any]:
    try:
        data = json.loads((session_dir / "session.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReplayValidationError(f"unreadable session.json: {exc}") from exc
    if not isinstance(data, dict):
        raise ReplayValidationError("session.json must contain an object")
    return data


def _resolve_within_session(session_dir: Path, raw_path: str) -> Path:
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = session_dir / candidate
    resolved = candidate.resolve()
    try:
        resolved.relative_to(session_dir)
    except ValueError as exc:
        raise ReplayValidationError(
            f"artifact must stay inside the session directory: {raw_path}"
        ) from exc
    return resolved


def _normalise_steps(session: dict[str, Any]) -> list[dict[str, Any]]:
    raw_steps = session.get("steps")
    if not isinstance(raw_steps, list) or len(raw_steps) != len(PIPELINE_STEPS):
        raise ReplayValidationError("session steps do not match the PIPELINE_STEPS registry")

    steps: list[dict[str, Any]] = []
    for index, (raw, registered) in enumerate(zip(raw_steps, PIPELINE_STEPS), start=1):
        key, agent, action, _handler = registered
        if not isinstance(raw, dict) or raw.get("name") != key:
            raise ReplayValidationError(
                f"session steps do not match the PIPELINE_STEPS registry at #{index}"
            )
        status = str(raw.get("status") or "pending")
        if status == "pending":
            status = "not-run"
        steps.append({
            "index": index,
            "key": key,
            "agent": str(raw.get("agent") or agent),
            "name": str(raw.get("action") or action),
            "status": status,
            "started_at": raw.get("started_at"),
            "completed_at": raw.get("completed_at"),
            "errors": [str(item) for item in raw.get("errors") or []],
            "artifact_ids": [],
        })
    return steps


def _timeline_supported(steps: list[dict[str, Any]]) -> bool:
    return all(
        step.get("started_at") and step.get("completed_at")
        for step in steps
        if step["status"] in _TERMINAL_STEP_STATUSES
    )


def _artifact_candidates(
    session_dir: Path,
    raw_steps: list[dict[str, Any]],
    steps: list[dict[str, Any]],
) -> list[tuple[Path, str | None, int | None]]:
    candidates: list[tuple[Path, str | None, int | None]] = []
    seen: set[Path] = set()

    def add(path: Path, step_key: str | None, step_index: int | None) -> None:
        if path not in seen:
            seen.add(path)
            candidates.append((path, step_key, step_index))

    for raw, step in zip(raw_steps, steps):
        output_path = raw.get("output_path")
        if not output_path:
            continue
        path = _resolve_within_session(session_dir, str(output_path))
        if path.suffix.lower() not in _PREVIEW_EXTENSIONS:
            continue
        if not path.is_file():
            raise ReplayValidationError(f"registered artifact is missing: {output_path}")
        add(path, step["key"], step["index"])

    for name in ("gate-summary.json", "final-report.md"):
        path = session_dir / name
        if path.is_file():
            add(path, None, None)
    return candidates


def build_replay_manifest(session_dir: str | Path, source_commit: str = "") -> dict[str, Any]:
    """Read a real session and return its static replay manifest without writing files."""
    session_dir = Path(session_dir).resolve()
    session = _read_session(session_dir)

    if session.get("mock_mode") is not False:
        raise ReplayValidationError("only non-mock runs can be exported")
    run_id = str(session.get("run_id") or "")
    if not run_id or run_id != session_dir.name:
        raise ReplayValidationError("session run_id must match its session directory")
    if session.get("status") not in {"completed", "failed"}:
        raise ReplayValidationError("only terminal completed/failed runs can be exported")

    steps = _normalise_steps(session)
    gate_summary = load_gate_summary(session_dir / "gate-summary.json")
    if gate_summary.get("schema") != "gate-summary-v1" or not gate_summary.get("gates"):
        raise ReplayValidationError("a readable gate-summary.json is required")

    artifacts: list[dict[str, Any]] = []
    step_by_index = {step["index"]: step for step in steps}
    for path, step_key, step_index in _artifact_candidates(session_dir, session["steps"], steps):
        artifact_id = f"artifact-{len(artifacts) + 1:03d}"
        suffix = path.suffix.lower()
        relative_path = path.relative_to(session_dir).as_posix()
        digest = _sha256_file(path)
        expected_digest = (gate_summary.get("artifact_index") or {}).get(relative_path)
        if expected_digest and expected_digest != digest:
            raise ReplayValidationError(f"artifact hash differs from gate summary: {relative_path}")
        record = {
            "id": artifact_id,
            "step_key": step_key,
            "name": path.name,
            "source_path": relative_path,
            "url": f"artifacts/{len(artifacts) + 1:03d}{suffix}",
            "size": path.stat().st_size,
            "sha256": digest,
        }
        artifacts.append(record)
        if step_index is not None:
            step_by_index[step_index]["artifact_ids"].append(artifact_id)

    spec_path = Path(str(session.get("spec_path") or "")).resolve()
    project_dir = Path(str(session.get("project_dir") or session_dir.parents[2])).resolve()
    try:
        spec_path.relative_to(project_dir)
    except ValueError as exc:
        raise ReplayValidationError("source spec must stay inside the project directory") from exc
    if not spec_path.is_file():
        raise ReplayValidationError("source spec is missing")
    spec_sha256 = _sha256_file(spec_path)
    verdict = session.get("gate_verdict") or {}
    registry_payload = [[key, agent, action] for key, agent, action, _h in PIPELINE_STEPS]

    return {
        "schema": SCHEMA,
        "run": {
            "id": run_id,
            "name": str(session.get("name") or run_id),
            "project": project_dir.name,
            "status": session["status"],
            "outcome": str(verdict.get("outcome") or "unknown"),
            "reason": str(verdict.get("reason") or ""),
            "created_at": session.get("created_at"),
            "updated_at": session.get("updated_at"),
            "source_commit": source_commit,
            "spec_sha256": spec_sha256,
        },
        "registry_sha256": _sha256_bytes(
            json.dumps(registry_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ),
        "source_spec": {
            "name": spec_path.name,
            "url": "artifacts/source-spec.md",
            "size": spec_path.stat().st_size,
            "sha256": spec_sha256,
        },
        "timeline_supported": _timeline_supported(steps),
        "steps": steps,
        "gates": gate_summary["gates"],
        "gate_verdict": verdict,
        "artifacts": artifacts,
        "errors": [str(item) for item in session.get("errors") or []],
    }


def export_replay_bundle(
    session_dir: str | Path,
    output_dir: str | Path,
    source_commit: str = "",
) -> dict[str, Any]:
    """Export a real session to static files and verify all copied bytes and ZIP entries."""
    session_dir = Path(session_dir).resolve()
    output_dir = Path(output_dir).resolve()
    manifest = build_replay_manifest(session_dir, source_commit=source_commit)
    output_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir = output_dir / "artifacts"
    if artifacts_dir.exists():
        shutil.rmtree(artifacts_dir)
    artifacts_dir.mkdir()

    for artifact in manifest["artifacts"]:
        source = _resolve_within_session(session_dir, artifact["source_path"])
        target = output_dir / artifact["url"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if _sha256_file(target) != artifact["sha256"]:
            raise ReplayValidationError(f"copied artifact hash mismatch: {artifact['name']}")

    session = _read_session(session_dir)
    source_spec = Path(str(session.get("spec_path") or "")).resolve()
    spec_target = output_dir / manifest["source_spec"]["url"]
    shutil.copyfile(source_spec, spec_target)
    if _sha256_file(spec_target) != manifest["source_spec"]["sha256"]:
        raise ReplayValidationError("copied source spec hash mismatch")

    pack_path = output_dir / "evidence-pack.zip"
    with zipfile.ZipFile(pack_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "manifest.json",
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        )
        for artifact in manifest["artifacts"]:
            archive.write(output_dir / artifact["url"], artifact["url"])
        archive.write(spec_target, manifest["source_spec"]["url"])

    manifest["evidence_pack"] = {
        "url": pack_path.name,
        "size": pack_path.stat().st_size,
        "sha256": _sha256_file(pack_path),
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    reloaded = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
    if reloaded["run"]["id"] != manifest["run"]["id"]:
        raise ReplayValidationError("exported manifest run_id mismatch")
    with zipfile.ZipFile(pack_path) as archive:
        if archive.testzip() is not None:
            raise ReplayValidationError("evidence ZIP integrity check failed")
    return reloaded
