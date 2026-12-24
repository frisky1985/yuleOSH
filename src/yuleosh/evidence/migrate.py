# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Byte-exact migration between the local evidence library and PostgreSQL.

The source directory is opened read-only.  Every revision, pointer, event and
artifact digest is recomputed before and after the transfer; any mismatch
aborts instead of producing a "successful" migration with drifted evidence.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from yuleosh.evidence.backend import LocalBackend
from yuleosh.evidence.workproduct_store import (
    IntegrityError,
    RevisionConflict,
    _atomic_write,
    _fsync_dir,
    _json_bytes,
    _sha,
    current_sha,
    event_sha,
    record_sha,
)

_REVISION_KEY = re.compile(r"^objects/([^/]+)/revisions/(\d+)\.json$")
_ARTIFACT_PREFIX = "objects/{}/artifacts/"
_FIXED_ARTIFACTS = {"stdout": "stdout.bin", "stderr": "stderr.bin", "execution": "execution.json"}


def _require(files: dict[str, bytes], name: str) -> bytes:
    raw = files.get(name)
    if not isinstance(raw, (bytes, bytearray)):
        raise IntegrityError(f"snapshot file missing: {name}")
    return bytes(raw)


def _load_json(raw: bytes, name: str) -> Any:
    try:
        return json.loads(raw)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise IntegrityError(f"snapshot JSON unreadable: {name}: {exc}") from exc


def _check_artifacts(files: dict[str, bytes], record: dict) -> None:
    artifacts = record.get("artifacts") or {}
    if not isinstance(artifacts, dict):
        raise IntegrityError("artifacts must be an object")
    prefix = _ARTIFACT_PREFIX.format(record["id"])
    for stream, meta in artifacts.items():
        if not isinstance(stream, str) or not isinstance(meta, dict):
            raise IntegrityError("unknown execution artifact")
        rel = meta.get("path")
        if not isinstance(rel, str) or not rel.startswith(prefix):
            raise IntegrityError("execution artifact path identity mismatch")
        suffix = rel[len(prefix):]
        if not suffix or "/" in suffix or "\\" in suffix or ".." in suffix:
            raise IntegrityError("execution artifact path identity mismatch")
        if stream in _FIXED_ARTIFACTS and suffix != _FIXED_ARTIFACTS[stream]:
            raise IntegrityError("execution artifact path identity mismatch")
        raw = files.get(rel)
        if raw is None:
            raise IntegrityError(f"execution artifact missing: {rel}")
        if meta.get("sha256") != _sha(raw) or meta.get("size") != len(raw):
            raise IntegrityError(f"execution artifact SHA/size mismatch: {rel}")


def validate_snapshot(files: dict[str, bytes]) -> dict:
    """Recompute every digest independently; return a comparable summary."""
    events = [
        _load_json(line, "events.jsonl")
        for line in _require(files, "events.jsonl").splitlines() if line.strip()
    ]
    head = _load_json(_require(files, "event-head.json"), "event-head.json")
    previous = ""
    for index, event in enumerate(events, 1):
        if not isinstance(event, dict) or event.get("sequence") != index:
            raise IntegrityError("event sequence truncation or reordering detected")
        if event.get("previous_event_sha256", "") != previous:
            raise IntegrityError("event hash chain is broken")
        if event.get("event_sha256") != event_sha(event):
            raise IntegrityError("event SHA mismatch")
        previous = event["event_sha256"]
    if int(head.get("sequence", -1)) != len(events) or head.get("event_sha256", "") != previous:
        raise IntegrityError("event head indicates truncation or an incomplete commit")

    revisions: dict[str, set[int]] = {}
    for key in files:
        match = _REVISION_KEY.match(key)
        if match:
            revisions.setdefault(match.group(1), set()).add(int(match.group(2)))

    revision_shas: dict[str, str] = {}
    records: dict[tuple[str, int], dict] = {}
    for object_id, numbers in revisions.items():
        current = _load_json(_require(files, f"objects/{object_id}/current.json"),
                             f"objects/{object_id}/current.json")
        if current.get("id") != object_id:
            raise IntegrityError("current pointer path identity mismatch")
        if current.get("current_sha256") != current_sha(current):
            raise IntegrityError("current pointer SHA mismatch")
        if current.get("revision") not in numbers:
            raise IntegrityError("current revision is missing from the snapshot")
        for revision in sorted(numbers):
            name = f"objects/{object_id}/revisions/{revision}.json"
            record = _load_json(_require(files, name), name)
            if record.get("id") != object_id or record.get("revision") != revision:
                raise IntegrityError("record path identity mismatch")
            if record.get("record_sha256") != record_sha(record):
                raise IntegrityError(f"record SHA mismatch: {object_id}@{revision}")
            if revision == current.get("revision"):
                if current.get("object_type") != record.get("object_type"):
                    raise IntegrityError("current/record type mismatch")
                if current.get("sha256") != record.get("record_sha256"):
                    raise IntegrityError("current/record SHA mismatch")
            _check_artifacts(files, record)
            records[(object_id, revision)] = record
            revision_shas[f"{object_id}@{revision}"] = record["record_sha256"]

    for event in events:
        key = (str(event.get("object_id") or ""), event.get("revision"))
        record = records.get(key)
        if record is None:
            raise IntegrityError("event references a missing object/revision")
        if event.get("record_sha256") != record.get("record_sha256"):
            raise IntegrityError("event/record SHA mismatch")

    return {
        "objects": len(revisions),
        "revisions": len(records),
        "events": len(events),
        "revision_sha256": revision_shas,
        "event_sha256": [event["event_sha256"] for event in events],
        "head": {"sequence": int(head["sequence"]), "event_sha256": head["event_sha256"]},
    }


def _assert_same_evidence(expected: dict, actual: dict) -> None:
    if (expected["objects"], expected["revisions"], expected["events"]) != (
        actual["objects"], actual["revisions"], actual["events"],
    ):
        raise IntegrityError(
            f"evidence counts changed: expected {expected}, got {actual}"
        )
    if expected["revision_sha256"] != actual["revision_sha256"]:
        raise IntegrityError("revision SHA-256 values changed during migration")
    if expected["event_sha256"] != actual["event_sha256"]:
        raise IntegrityError("event hash chain changed during migration")


def migrate_local_to_postgres(project_dir: str | Path, dsn: str | None, project_id: str,
                              *, object_store: Any = None) -> dict:
    """Copy one project's evidence into PostgreSQL without changing any digest."""
    source = LocalBackend(project_dir, read_only=True)
    before = source.verify_integrity()
    source_events = source.events_path.read_bytes()
    files = source.export_files()
    expected = validate_snapshot(files)

    from yuleosh.evidence.postgres_backend import PostgresBackend

    target = PostgresBackend(dsn, project_id, object_store=object_store)
    target.import_snapshot(files)
    after = target.verify_integrity()
    actual = {
        "objects": after["objects"], "revisions": len(expected["revision_sha256"]),
        "events": after["events"],
        "revision_sha256": {
            key: target.get(object_id, int(revision))["record_sha256"]
            for key, (object_id, revision) in _revision_index(expected).items()
        },
        "event_sha256": [event["event_sha256"] for event in target.events()],
    }
    _assert_same_evidence(expected, actual)
    if before["objects"] != after["objects"] or before["events"] != after["events"]:
        raise IntegrityError("source and target counts disagree")
    if source.events_path.read_bytes() != source_events:
        raise IntegrityError("source event log changed during migration")
    return {
        "ok": True, "source": str(Path(project_dir).resolve()), "project_id": project_id,
        "objects": expected["objects"], "revisions": expected["revisions"],
        "events": expected["events"], "head": expected["head"],
        "revision_sha256": expected["revision_sha256"],
        "event_sha256": expected["event_sha256"],
    }


def _revision_index(summary: dict) -> dict[str, tuple[str, int]]:
    return {
        key: (key.rsplit("@", 1)[0], int(key.rsplit("@", 1)[1]))
        for key in summary["revision_sha256"]
    }


def restore_snapshot_to_local(files: dict[str, bytes], project_dir: str | Path) -> dict:
    """Restore a snapshot into an empty local project and re-verify every digest."""
    summary = validate_snapshot(files)
    root = Path(project_dir).resolve() / ".osh" / "workproducts"
    if root.exists() and any(root.iterdir()):
        raise RevisionConflict(f"restore target is not empty: {root}")
    root.mkdir(parents=True, exist_ok=True)
    _atomic_write(root / ".lock", b"")
    for name, raw in files.items():
        target = root / name
        _atomic_write(target, raw)
    _fsync_dir(root)
    restored = LocalBackend(project_dir)
    integrity = restored.verify_integrity()
    actual = {
        "objects": integrity["objects"], "revisions": len(summary["revision_sha256"]),
        "events": integrity["events"],
        "revision_sha256": {
            key: restored.get(object_id, revision)["record_sha256"]
            for key, (object_id, revision) in _revision_index(summary).items()
        },
        "event_sha256": [event["event_sha256"] for event in restored.events()],
    }
    _assert_same_evidence(summary, actual)
    return {"ok": True, "restored_to": str(Path(project_dir).resolve()), **summary}


SNAPSHOT_MANIFEST = "snapshot-manifest.json"


def write_snapshot(files: dict[str, bytes], snapshot_dir: str | Path) -> dict:
    """Write a full snapshot plus a manifest of every file digest.

    The manifest is a convenience index only: restore recomputes all record and
    event digests independently, so a forged manifest cannot legitimise drift.
    """
    summary = validate_snapshot(files)
    root = Path(snapshot_dir).resolve()
    if root.exists() and any(root.iterdir()):
        raise RevisionConflict(f"snapshot directory is not empty: {root}")
    root.mkdir(parents=True, exist_ok=True)
    file_digests: dict[str, str] = {}
    for name, raw in sorted(files.items()):
        if name == SNAPSHOT_MANIFEST or name.startswith("/") or ".." in Path(name).parts:
            raise IntegrityError(f"unsafe snapshot member: {name}")
        _atomic_write(root / name, raw)
        file_digests[name] = _sha(raw)
    manifest = {
        "format": "yuleosh-evidence-snapshot-v1",
        "files": file_digests,
        "summary": summary,
    }
    _atomic_write(root / SNAPSHOT_MANIFEST, _json_bytes(manifest))
    _fsync_dir(root)
    return {"snapshot_dir": str(root), **summary}


def read_snapshot(snapshot_dir: str | Path) -> dict[str, bytes]:
    """Read a snapshot directory, rejecting missing or altered members."""
    root = Path(snapshot_dir).resolve()
    manifest = _load_json(_require_file(root / SNAPSHOT_MANIFEST), SNAPSHOT_MANIFEST)
    if manifest.get("format") != "yuleosh-evidence-snapshot-v1":
        raise IntegrityError("unsupported snapshot format")
    digests = manifest.get("files")
    if not isinstance(digests, dict) or not digests:
        raise IntegrityError("snapshot manifest lists no evidence files")
    files: dict[str, bytes] = {}
    for name, expected in digests.items():
        raw = _require_file(root / name)
        if _sha(raw) != expected:
            raise IntegrityError(f"snapshot member digest mismatch: {name}")
        files[name] = raw
    # Independent recomputation: the manifest summary is never trusted.
    summary = validate_snapshot(files)
    if summary != manifest.get("summary"):
        raise IntegrityError("snapshot manifest summary does not match the evidence bytes")
    return files


def _require_file(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise IntegrityError(f"snapshot member missing or unsafe: {path}")
    return path.read_bytes()


def backup_postgres_to_snapshot(dsn: str | None, project_id: str,
                                snapshot_dir: str | Path) -> dict:
    """Export every revision/event/artifact of one project into a snapshot."""
    from yuleosh.evidence.postgres_backend import PostgresBackend

    backend = PostgresBackend(dsn, project_id)
    files = backend.export_files()
    return {"ok": True, "project_id": project_id, **write_snapshot(files, snapshot_dir)}


def restore_snapshot_to_postgres(snapshot_dir: str | Path, dsn: str | None, project_id: str,
                                 *, object_store: Any = None) -> dict:
    """Restore a snapshot into an empty PostgreSQL project and re-verify it."""
    from yuleosh.evidence.postgres_backend import PostgresBackend

    files = read_snapshot(snapshot_dir)
    expected = validate_snapshot(files)
    target = PostgresBackend(dsn, project_id, object_store=object_store)
    target.import_snapshot(files)
    integrity = target.verify_integrity()
    actual = {
        "objects": integrity["objects"], "revisions": len(expected["revision_sha256"]),
        "events": integrity["events"],
        "revision_sha256": {
            key: target.get(object_id, revision)["record_sha256"]
            for key, (object_id, revision) in _revision_index(expected).items()
        },
        "event_sha256": [event["event_sha256"] for event in target.events()],
    }
    _assert_same_evidence(expected, actual)
    if target.export_files() != files:
        raise IntegrityError("restored bytes differ from the snapshot")
    return {"ok": True, "restored_project": project_id, **expected}
