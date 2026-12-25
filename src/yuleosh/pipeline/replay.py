#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Export a real pipeline session as a static, self-contained replay bundle.

The ``/demo`` page used to animate a hard-coded script.  This module turns an
actual run's ``session.json`` (plus ``gate-summary.json`` and the artifacts it
produced) into a data bundle the page can replay:

  <bundle>/manifest.json      — run metadata, all 104 registered steps, gates,
                                artifact index, source spec, evidence pack
  <bundle>/artifacts/*        — previewable artifacts (text-like only)
  <bundle>/source-spec.*      — the spec the run consumed
  <bundle>/evidence-pack.zip  — tamper-evident archive of the above

Design rules (deliberate, do not weaken):

* **No mock data.**  A session with ``mock_mode`` true is refused: a replay
  that claims to be a real run must be one.
* **Fidelity over polish.**  Step status is copied verbatim from the session;
  steps the run never reached are ``not-run``.  A failed run stays failed.
* **No path escape.**  Artifact paths must resolve inside the session dir or
  project dir; anything else raises instead of leaking files.
* **Tamper evidence.**  Every exported file carries a SHA-256, and
  :func:`validate_replay_bundle` re-hashes the bundle after the fact.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

SCHEMA = "yuleosh-demo-replay/1.0"

# Text-like extensions safe to publish as static previews.  Binary artifacts
# (executables, images, databases) are deliberately excluded.
ALLOWED_PREVIEW_EXTS = frozenset({
    ".md", ".json", ".txt", ".log", ".yaml", ".yml",
    ".csv", ".xml", ".html", ".c", ".h",
})

TERMINAL_STATUSES = frozenset({"completed", "failed", "skipped"})
STEP_STATUSES = frozenset({"completed", "failed", "skipped", "pending", "running", "not-run"})

ARTIFACT_DIR = "artifacts"
MANIFEST_NAME = "manifest.json"
EVIDENCE_PACK_NAME = "evidence-pack.zip"
SOURCE_SPEC_NAME = "source-spec"
# LLM 调用溯源侧车证据（与 pipeline.llm_provenance.SIDECAR_NAME 同名）。
LLM_PROVENANCE_NAME = "llm-provenance.json"


class ReplayValidationError(ValueError):
    """Raised when a session cannot be exported or a bundle fails validation."""


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReplayValidationError(f"cannot read JSON {path}: {exc}") from exc


def _safe_name(key: str, suffix: str) -> str:
    """Deterministic, filesystem-safe file name for an artifact key."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", str(key)).strip("._") or "artifact"
    return f"{stem}{suffix}"


def _registry_steps() -> list[dict]:
    """The 104-step pipeline registry, in execution order."""
    from yuleosh.pipeline.step_handlers import PIPELINE_STEPS

    return [
        {"index": i + 1, "key": key, "agent": agent, "name": action}
        for i, (key, agent, action, _handler) in enumerate(PIPELINE_STEPS)
    ]


def _allowed_roots(session_dir: Path, project_dir: Path | None) -> list[Path]:
    roots = [Path(session_dir).resolve()]
    if project_dir is not None:
        try:
            roots.append(Path(project_dir).resolve())
        except OSError:  # pragma: no cover - defensive
            pass
    return roots


def _resolve_inside(path: Path, roots: list[Path]) -> Path:
    resolved = Path(path).resolve()
    if not any(resolved == root or resolved.is_relative_to(root) for root in roots):
        raise ReplayValidationError(
            f"artifact path escapes the session/project directory: {path}"
        )
    return resolved


def _parse_ts(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# manifest
# ---------------------------------------------------------------------------

def build_replay_manifest(
    session_dir: str | Path,
    *,
    project: str,
    source_commit: str | None = None,
    artifact_base_url: str = "/demo-replay",
    artifact_names: dict[str, str] | None = None,
    source_spec_name: str | None = None,
    evidence_pack_name: str | None = None,
    bundle_dir: str | Path | None = None,
) -> dict:
    """Build the replay manifest for ``session_dir`` without writing anything.

    ``artifact_names`` maps artifact key → exported file name (relative to
    ``<bundle>/artifacts``).  When omitted, a deterministic name is derived
    from the key plus the source file's extension.

    Raises :class:`ReplayValidationError` for mock runs, unreadable sessions,
    or artifact paths outside the session/project directory.
    """
    session_dir = Path(session_dir).resolve()
    session_path = session_dir / "session.json"
    if not session_path.exists():
        raise ReplayValidationError(f"session.json not found in {session_dir}")

    session = _read_json(session_path)
    if not isinstance(session, dict):
        raise ReplayValidationError("session.json must be a JSON object")

    if session.get("mock_mode"):
        raise ReplayValidationError(
            "refusing to export a mock run: replay data must come from a real run"
        )

    project_dir = session.get("project_dir")
    roots = _allowed_roots(session_dir, Path(project_dir) if project_dir else None)

    raw_artifacts = session.get("artifacts") or {}
    if not isinstance(raw_artifacts, dict):
        raise ReplayValidationError("session.artifacts must be an object")

    artifacts: dict[str, dict] = {}
    for key, raw_path in raw_artifacts.items():
        path = _resolve_inside(Path(str(raw_path)), roots)
        suffix = path.suffix.lower()
        if suffix not in ALLOWED_PREVIEW_EXTS:
            continue
        if not path.is_file():
            continue
        name = (artifact_names or {}).get(key) or _safe_name(key, path.suffix)
        artifacts[str(key)] = {
            "url": f"{artifact_base_url.rstrip('/')}/{ARTIFACT_DIR}/{name}",
            "size": path.stat().st_size,
            "sha256": _sha256_file(path),
            "source_path": str(path),
        }

    # Step fidelity: registry order is the contract; the session only overlays
    # the statuses it actually recorded.
    by_key: dict[str, dict] = {}
    unmapped: list[str] = []
    registry_keys = {s["key"] for s in _registry_steps()}
    for step in session.get("steps") or []:
        if not isinstance(step, dict):
            continue
        key = str(step.get("name") or "")
        if key in registry_keys:
            by_key.setdefault(key, step)
        elif key:
            unmapped.append(key)

    steps: list[dict] = []
    for entry in _registry_steps():
        recorded = by_key.get(entry["key"], {})
        status = str(recorded.get("status") or "not-run")
        if status not in STEP_STATUSES:
            status = "not-run"
        errors = recorded.get("errors") or []
        steps.append({
            "index": entry["index"],
            "key": entry["key"],
            "agent": recorded.get("agent") or entry["agent"],
            "name": entry["name"],
            "status": status,
            "started_at": recorded.get("started_at"),
            "completed_at": recorded.get("completed_at"),
            "errors": [str(e) for e in errors] if isinstance(errors, list) else [str(errors)],
            "artifact_ids": [entry["key"]] if entry["key"] in artifacts else [],
        })

    # Timeline is only truthful when every finished step has both endpoints.
    terminal = [s for s in steps if s["status"] in TERMINAL_STATUSES]
    timeline_supported = bool(terminal) and all(
        _parse_ts(s["started_at"]) and _parse_ts(s["completed_at"]) for s in terminal
    )

    gates = None
    gate_path = session_dir / "gate-summary.json"
    if gate_path.exists():
        gates = _read_json(gate_path)

    # LLM 调用溯源（provenance）：只透传运行真实落下的证据。旧 session 没有
    # 该字段时置 None —— replay 绝不伪造「有调用记录」。
    provenance_summary = None
    prov = session.get("llm_provenance")
    if isinstance(prov, dict):
        prov_calls = prov.get("calls")
        prov_calls = prov_calls if isinstance(prov_calls, list) else []
        prov_bindings = prov.get("artifact_bindings")
        prov_bindings = prov_bindings if isinstance(prov_bindings, list) else []
        sidecar = session_dir / LLM_PROVENANCE_NAME
        provenance_summary = {
            "policy": (prov.get("policy") or {}).get("mode")
            if isinstance(prov.get("policy"), dict)
            else None,
            "calls": len(prov_calls),
            "artifact_bindings": len(prov_bindings),
            "sidecar_sha256": _sha256_file(sidecar) if sidecar.is_file() else None,
        }

    spec_path = session.get("spec_path")
    source_spec = None
    spec_sha = None
    if spec_path and Path(str(spec_path)).is_file():
        spec_file = Path(str(spec_path)).resolve()
        spec_sha = _sha256_file(spec_file)
        if source_spec_name:
            source_spec = {
                "url": f"{artifact_base_url.rstrip('/')}/{source_spec_name}",
                "sha256": spec_sha,
                "size": spec_file.stat().st_size,
            }

    evidence_pack = None
    if evidence_pack_name:
        pack_root = Path(bundle_dir) if bundle_dir is not None else session_dir
        pack_path = pack_root / evidence_pack_name
        if pack_path.is_file():
            evidence_pack = {
                "url": f"{artifact_base_url.rstrip('/')}/{evidence_pack_name}",
                "sha256": _sha256_file(pack_path),
                "size": pack_path.stat().st_size,
            }

    verdict = session.get("gate_verdict") or {}
    return {
        "schema": SCHEMA,
        "base_url": artifact_base_url.rstrip("/"),
        "run": {
            "id": str(session.get("run_id") or ""),
            "name": str(session.get("name") or ""),
            "project": str(project),
            "status": str(session.get("status") or ""),
            "outcome": str((verdict or {}).get("outcome") or "unknown"),
            "reason": str((verdict or {}).get("reason") or ""),
            "created_at": session.get("created_at"),
            "updated_at": session.get("updated_at"),
            "source_commit": source_commit,
            "spec_sha256": spec_sha,
            "mock_mode": bool(session.get("mock_mode", False)),
            "token_usage_total": session.get("token_usage_total"),
            "unmapped_steps": unmapped,
            # LLM 调用溯源摘要（policy / 调用数 / 产物绑定数 / 侧车哈希）。
            "llm_provenance": provenance_summary,
        },
        "steps": steps,
        "gates": gates,
        "artifacts": artifacts,
        "source_spec": source_spec,
        "evidence_pack": evidence_pack,
        "timeline_supported": timeline_supported,
    }


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------

def export_replay_bundle(
    session_dir: str | Path,
    output_dir: str | Path,
    *,
    project: str,
    source_commit: str | None = None,
    artifact_base_url: str = "/demo-replay",
) -> dict:
    """Write a full replay bundle to ``output_dir`` and return its manifest.

    The directory is recreated so stale files from a previous export never
    linger (a removed step must not keep showing an old artifact).
    """
    session_dir = Path(session_dir).resolve()
    output_dir = Path(output_dir)

    # Validate before touching the output dir so a bad session leaves the
    # previous bundle intact.
    preflight = build_replay_manifest(
        session_dir, project=project, source_commit=source_commit,
        artifact_base_url=artifact_base_url,
    )

    if output_dir.exists():
        shutil.rmtree(output_dir)
    artifacts_dir = output_dir / ARTIFACT_DIR
    artifacts_dir.mkdir(parents=True)

    names: dict[str, str] = {}
    used: set[str] = set()
    for key, info in preflight["artifacts"].items():
        src = Path(info["source_path"])
        name = _safe_name(key, src.suffix)
        if name in used:
            stem, suffix = name[: -len(src.suffix)], src.suffix
            n = 2
            while f"{stem}-{n}{suffix}" in used:
                n += 1
            name = f"{stem}-{n}{suffix}"
        used.add(name)
        names[key] = name
        shutil.copy2(src, artifacts_dir / name)

    # Source spec (kept as .md so browsers render it inline).
    source_spec_name = None
    spec_path = None
    session = _read_json(session_dir / "session.json")
    if session.get("spec_path") and Path(str(session["spec_path"])).is_file():
        spec_path = Path(str(session["spec_path"])).resolve()
        source_spec_name = f"{SOURCE_SPEC_NAME}{spec_path.suffix or '.md'}"
        shutil.copy2(spec_path, output_dir / source_spec_name)

    # Evidence pack: session state + gate summary + every exported file.
    pack_path = output_dir / EVIDENCE_PACK_NAME
    with zipfile.ZipFile(pack_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(session_dir / "session.json", "session.json")
        gate_path = session_dir / "gate-summary.json"
        if gate_path.is_file():
            zf.write(gate_path, "gate-summary.json")
        prov_path = session_dir / LLM_PROVENANCE_NAME
        if prov_path.is_file():
            zf.write(prov_path, LLM_PROVENANCE_NAME)
        for name in sorted(used):
            zf.write(artifacts_dir / name, f"{ARTIFACT_DIR}/{name}")
        if source_spec_name:
            zf.write(output_dir / source_spec_name, source_spec_name)

    manifest = build_replay_manifest(
        session_dir,
        project=project,
        source_commit=source_commit,
        artifact_base_url=artifact_base_url,
        artifact_names=names,
        source_spec_name=source_spec_name,
        evidence_pack_name=EVIDENCE_PACK_NAME,
        bundle_dir=output_dir,
    )
    (output_dir / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    validate_replay_bundle(output_dir)
    return manifest


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------

def _assert_sha(path: Path, expected: str, label: str) -> None:
    if not path.is_file():
        raise ReplayValidationError(f"{label} is missing: {path}")
    actual = _sha256_file(path)
    if expected and actual != expected:
        raise ReplayValidationError(
            f"{label} hash mismatch: expected {expected[:12]}…, got {actual[:12]}…"
        )


def _safe_relative_url(url: str, base: str = "") -> str:
    """Return the bundle-relative path for a manifest URL.

    Absolute URLs, ``..`` segments, and URLs outside the declared bundle
    ``base`` are rejected — a bundle must never be able to point at arbitrary
    files on disk.
    """
    if "://" in url:
        raise ReplayValidationError(f"artifact URL must be relative: {url}")
    rel = url if url.startswith("/") else "/" + url
    if ".." in Path(rel).parts:
        raise ReplayValidationError(f"artifact URL escapes the bundle: {url}")
    base = (base or "").rstrip("/")
    if base:
        if rel == base:
            rel = "/"
        elif rel.startswith(base + "/"):
            rel = rel[len(base):]
        else:
            raise ReplayValidationError(
                f"artifact URL is outside the bundle base {base!r}: {url}"
            )
    return rel.lstrip("/")


def validate_replay_bundle(bundle_dir: str | Path) -> dict:
    """Re-hash a bundle and raise :class:`ReplayValidationError` on any drift."""
    bundle_dir = Path(bundle_dir)
    manifest_path = bundle_dir / MANIFEST_NAME
    if not manifest_path.is_file():
        raise ReplayValidationError(f"manifest.json not found in {bundle_dir}")
    manifest = _read_json(manifest_path)
    if not isinstance(manifest, dict):
        raise ReplayValidationError("manifest.json must be a JSON object")
    if manifest.get("schema") != SCHEMA:
        raise ReplayValidationError(f"unexpected schema: {manifest.get('schema')!r}")

    run = manifest.get("run") or {}
    if not run.get("id"):
        raise ReplayValidationError("manifest.run.id is empty")
    if run.get("mock_mode"):
        raise ReplayValidationError("manifest describes a mock run")

    steps = manifest.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ReplayValidationError("manifest.steps must be a non-empty list")
    expected_count = len(_registry_steps())
    if len(steps) != expected_count:
        raise ReplayValidationError(
            f"expected {expected_count} steps, found {len(steps)}"
        )
    for step in steps:
        if not isinstance(step, dict):
            raise ReplayValidationError("step entries must be objects")
        if step.get("status") not in STEP_STATUSES:
            raise ReplayValidationError(f"invalid step status: {step.get('status')!r}")
        for field in ("index", "key", "agent", "name"):
            if field not in step:
                raise ReplayValidationError(f"step missing required field: {field}")

    if not isinstance(manifest.get("timeline_supported"), bool):
        raise ReplayValidationError("timeline_supported must be a boolean")

    base = str(manifest.get("base_url") or "")
    artifacts = manifest.get("artifacts") or {}
    if not isinstance(artifacts, dict):
        raise ReplayValidationError("manifest.artifacts must be an object")
    for key, info in artifacts.items():
        if not isinstance(info, dict):
            raise ReplayValidationError(f"artifact {key} must be an object")
        rel = _safe_relative_url(str(info.get("url") or ""), base)
        _assert_sha(bundle_dir / rel, str(info.get("sha256") or ""), f"artifact {key}")

    spec = manifest.get("source_spec")
    if spec:
        rel = _safe_relative_url(str(spec.get("url") or ""), base)
        _assert_sha(bundle_dir / rel, str(spec.get("sha256") or ""), "source spec")

    pack = manifest.get("evidence_pack")
    if pack:
        rel = _safe_relative_url(str(pack.get("url") or ""), base)
        pack_path = bundle_dir / rel
        _assert_sha(pack_path, str(pack.get("sha256") or ""), "evidence pack")
        if not zipfile.is_zipfile(pack_path):
            raise ReplayValidationError("evidence pack is not a valid ZIP archive")
        try:
            with zipfile.ZipFile(pack_path) as zf:
                bad = zf.testzip()
        except zipfile.BadZipFile as exc:
            raise ReplayValidationError(f"evidence pack is corrupt: {exc}") from exc
        if bad:
            raise ReplayValidationError(f"evidence pack member is corrupt: {bad}")

    # LLM 调用溯源侧车：manifest 声明了哈希就必须能在证据包里复算出来，
    # 否则视为证据缺失（不静默通过）。
    prov = run.get("llm_provenance")
    if isinstance(prov, dict) and prov.get("sidecar_sha256"):
        pack_info = manifest.get("evidence_pack") or {}
        rel = _safe_relative_url(str(pack_info.get("url") or ""), base)
        try:
            with zipfile.ZipFile(bundle_dir / rel) as zf:
                blob = zf.read(LLM_PROVENANCE_NAME)
        except (KeyError, zipfile.BadZipFile, OSError) as exc:
            raise ReplayValidationError(
                "evidence pack is missing the LLM provenance sidecar"
            ) from exc
        actual = hashlib.sha256(blob).hexdigest()
        if actual != prov["sidecar_sha256"]:
            raise ReplayValidationError(
                "LLM provenance sidecar hash mismatch: "
                f"expected {str(prov['sidecar_sha256'])[:12]}…, got {actual[:12]}…"
            )

    return manifest
