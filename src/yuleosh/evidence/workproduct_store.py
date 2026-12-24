# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Crash-safe, revisioned storage for engineering work products.

The store deliberately uses only the Python standard library.  A single
project-local ``fcntl`` lock serialises readers and writers across store
instances and processes.  Every multi-file transaction is described by a WAL
before any destination is touched; an unfinished transaction is rolled back
when the store is next opened.
"""

from __future__ import annotations

import base64
import contextlib
import copy
import fcntl
import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterator


OBJECT_TYPES = (
    "Requirement", "DesignItem", "CodeChange", "TestCase", "TestRun",
    "Review", "Defect", "Baseline",
    # REQ-WP-016：v1.1 扩展为 11 类。
    "Architecture", "Component", "Release",
)


class WorkProductError(Exception):
    """Base class for work-product failures."""


class NotFoundError(WorkProductError, FileNotFoundError):
    pass


class RevisionConflict(WorkProductError):
    pass


class IntegrityError(WorkProductError):
    pass


class RecoveryRequired(WorkProductError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(
        value, ensure_ascii=False, sort_keys=True, indent=2,
    ) + "\n").encode("utf-8")


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _actor_id(actor: Any) -> str:
    if isinstance(actor, dict):
        return str(
            actor.get("user_id") or actor.get("email") or actor.get("sub") or ""
        ).strip()
    return str(actor or "").strip()


def record_sha(record: dict) -> str:
    body = {k: v for k, v in record.items() if k != "record_sha256"}
    return _sha(_canonical(body))


def definition_sha(record: dict) -> str:
    return _sha(_canonical({
        "title": record.get("title", ""),
        "metadata": record.get("metadata", {}),
        "content": record.get("content", ""),
        "steps": record.get("steps"),
    }))


def current_sha(current: dict) -> str:
    return _sha(_canonical({k: v for k, v in current.items() if k != "current_sha256"}))


def event_sha(event: dict) -> str:
    return _sha(_canonical({k: v for k, v in event.items() if k != "event_sha256"}))


def candidate_record(record: dict, current: dict) -> dict:
    """Merge an immutable revision with its current pointer for machine checks."""
    candidate = copy.deepcopy(record)
    for key, value in current.items():
        if key not in ("sha256", "object_type", "id", "revision"):
            candidate[key] = copy.deepcopy(value)
    candidate.update({
        "sha256": record["record_sha256"], "record_sha256": record["record_sha256"],
        "object_id": record["id"], "type": record["object_type"],
    })
    return candidate


def build_new_object(object_type: str, data: dict, actor: Any,
                     object_id: str | None, status: str) -> dict:
    if object_type not in OBJECT_TYPES:
        raise ValueError(f"Unknown object type: {object_type}")
    object_id = object_id or f"WP-{uuid.uuid4().hex[:16]}"
    now = _now()
    immutable = {
        "id", "object_id", "object_type", "type", "revision", "sha256",
        "record_sha256", "content_sha256", "definition_sha256", "status",
        "machine_check", "reviews", "test_run_ids", "current_sha256",
        "created_at", "created_by", "updated_at", "updated_by",
    }
    record = {k: copy.deepcopy(v) for k, v in data.items() if k not in immutable}
    record.update({
        "id": object_id, "object_type": object_type, "revision": 1,
        "title": str(data.get("title") or ""),
        "content": str(data.get("content") or ""),
        "metadata": copy.deepcopy(data.get("metadata") or {}),
        "created_at": now, "created_by": _actor_id(actor),
        "updated_at": now, "updated_by": _actor_id(actor),
    })
    record["content_sha256"] = _sha(record["content"].encode("utf-8"))
    record["definition_sha256"] = definition_sha(record)
    record["record_sha256"] = record_sha(record)
    return record


def build_new_revision(current: dict, data: dict, actor: Any) -> dict:
    immutable = {
        "id", "object_id", "object_type", "type", "revision", "sha256",
        "record_sha256", "content_sha256", "definition_sha256", "created_at",
        "created_by", "updated_at", "updated_by", "status", "machine_check",
        "reviews", "test_run_ids", "current_sha256",
    }
    excluded = immutable | set(data)
    record = {k: copy.deepcopy(v) for k, v in current.items() if k not in excluded}
    for key, value in data.items():
        if key not in immutable:
            record[key] = copy.deepcopy(value)
    record.update({
        "id": current["id"],
        "object_type": current["object_type"],
        "revision": current["revision"] + 1,
        "created_at": current.get("created_at") or _now(),
        "created_by": current.get("created_by") or _actor_id(actor),
        "updated_at": _now(),
        "updated_by": _actor_id(actor),
    })
    record.setdefault("title", "")
    record.setdefault("content", "")
    record.setdefault("metadata", {})
    record["content_sha256"] = _sha(str(record.get("content") or "").encode("utf-8"))
    record["definition_sha256"] = definition_sha(record)
    record["record_sha256"] = record_sha(record)
    return record


def _fsync_dir(path: Path) -> None:
    fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_write(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    try:
        with tmp.open("xb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        _fsync_dir(path.parent)
    finally:
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()


class WorkProductStore:
    """Store rooted at ``<project>/.osh/workproducts``."""

    def __init__(self, project_dir: str | os.PathLike[str], read_only: bool = False):
        self.project_dir = Path(project_dir).resolve()
        self.root = self.project_dir / ".osh" / "workproducts"
        self.objects_dir = self.root / "objects"
        self.wal_dir = self.root / "wal"
        self.events_path = self.root / "events.jsonl"
        self.head_path = self.root / "event-head.json"
        self.lock_path = self.root / ".lock"
        self.recovery_path = self.root / "recovery-required"
        self.read_only = read_only
        if read_only:
            # Migration reads must not touch the source directory at all.
            if not self.root.is_dir() or not self.lock_path.is_file():
                raise NotFoundError(f"Work product store not found: {self.root}")
        else:
            self.root.mkdir(parents=True, exist_ok=True)
            self.objects_dir.mkdir(exist_ok=True)
            self.wal_dir.mkdir(exist_ok=True)
            self.lock_path.touch(exist_ok=True)
        with self.locked(recover=not read_only):
            if not read_only:
                if not self.events_path.exists():
                    _atomic_write(self.events_path, b"")
                if not self.head_path.exists():
                    _atomic_write(self.head_path, _json_bytes({"sequence": 0, "event_sha256": ""}))
            self._verify_integrity_unlocked()

    @contextlib.contextmanager
    def locked(self, recover: bool = False) -> Iterator["WorkProductStore"]:
        with self.lock_path.open("rb" if self.read_only else "a+b") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                if self.recovery_path.exists():
                    raise RecoveryRequired(
                        f"recovery-required: manual recovery needed at {self.recovery_path}"
                    )
                if recover:
                    for wal_path in sorted(self.wal_dir.glob("*.json")):
                        try:
                            wal = json.loads(wal_path.read_text(encoding="utf-8"))
                            self._rollback_wal(wal)
                            wal_path.unlink()
                            _fsync_dir(self.wal_dir)
                        except Exception as exc:
                            self._mark_recovery_required(exc)
                            raise RecoveryRequired(
                                f"recovery-required: could not recover {wal_path.name}: {exc}"
                            ) from exc
                yield self
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def _mark_recovery_required(self, exc: Exception) -> None:
        marker = self.root / "recovery-required"
        try:
            _atomic_write(marker, _json_bytes({
                "status": "recovery-required", "created_at": _now(), "error": str(exc),
            }))
            _fsync_dir(self.root)
        except Exception:
            # The original recovery error is more useful than a secondary marker error.
            pass

    def _check_safe_relative(self, rel: str) -> None:
        pure = PurePosixPath(rel)
        if pure.is_absolute() or not pure.parts or any(p in ("", ".", "..") for p in pure.parts):
            raise IntegrityError(f"unsafe path identity: {rel}")
        if "\\" in rel:
            raise IntegrityError(f"unsafe path identity: {rel}")

    def _object_dir(self, object_id: str) -> Path:
        if not object_id or object_id in (".", "..") or any(c in object_id for c in "/\\"):
            raise NotFoundError(f"Invalid object id: {object_id}")
        return self.objects_dir / object_id

    def _current_path(self, object_id: str) -> Path:
        return self._object_dir(object_id) / "current.json"

    def _revision_path(self, object_id: str, revision: int) -> Path:
        return self._object_dir(object_id) / "revisions" / f"{int(revision)}.json"

    def _read_json(self, path: Path) -> dict:
        if path.is_symlink() or not path.is_file():
            raise IntegrityError(f"missing or unsafe JSON record: {path}")
        try:
            raw = path.read_bytes()
            value = json.loads(raw)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise IntegrityError(f"unreadable JSON record: {path}: {exc}") from exc
        if not isinstance(value, dict):
            raise IntegrityError(f"JSON record must be an object: {path}")
        return value

    def _record_sha(self, record: dict) -> str:
        return record_sha(record)

    def _definition_sha(self, record: dict) -> str:
        return definition_sha(record)

    def _current_sha(self, current: dict) -> str:
        return current_sha(current)

    def _event_sha(self, event: dict) -> str:
        return event_sha(event)

    def _read_events_unlocked(self) -> list[dict]:
        if self.events_path.is_symlink() or not self.events_path.is_file():
            raise IntegrityError("event log missing or unsafe")
        try:
            lines = self.events_path.read_bytes().splitlines()
            events = [json.loads(line) for line in lines if line.strip()]
        except (OSError, json.JSONDecodeError, UnicodeError) as exc:
            raise IntegrityError(f"event log unreadable: {exc}") from exc
        head = self._read_json(self.head_path)
        previous = ""
        for index, event in enumerate(events, 1):
            if not isinstance(event, dict) or event.get("sequence") != index:
                raise IntegrityError("event sequence truncation or reordering detected")
            if event.get("previous_event_sha256", "") != previous:
                raise IntegrityError("event hash chain is broken")
            if event.get("event_sha256") != self._event_sha(event):
                raise IntegrityError("event SHA mismatch")
            previous = event["event_sha256"]
        if int(head.get("sequence", -1)) != len(events) or head.get("event_sha256", "") != previous:
            raise IntegrityError("event head indicates truncation or an incomplete commit")
        return events

    def _load_record_unlocked(self, object_id: str, revision: int) -> dict:
        path = self._revision_path(object_id, revision)
        if not path.exists():
            raise NotFoundError(f"Revision not found: {object_id}@{revision}")
        record = self._read_json(path)
        if record.get("id") != object_id or record.get("revision") != revision:
            raise IntegrityError("record path identity mismatch")
        if record.get("record_sha256") != self._record_sha(record):
            raise IntegrityError(f"record SHA mismatch: {object_id}@{revision}")
        return record

    def _load_current_unlocked(self, object_id: str) -> dict:
        path = self._current_path(object_id)
        if not path.exists():
            raise NotFoundError(f"Work product not found: {object_id}")
        current = self._read_json(path)
        if current.get("id") != object_id:
            raise IntegrityError("current pointer path identity mismatch")
        if current.get("current_sha256") != self._current_sha(current):
            raise IntegrityError("current pointer SHA mismatch")
        revision = current.get("revision")
        if not isinstance(revision, int) or revision < 1:
            raise IntegrityError("invalid current revision")
        record = self._load_record_unlocked(object_id, revision)
        if current.get("object_type") != record.get("object_type"):
            raise IntegrityError("current/record type mismatch")
        if current.get("sha256") != record.get("record_sha256"):
            raise IntegrityError("current/record SHA mismatch")
        merged = copy.deepcopy(record)
        for key, value in current.items():
            if key not in ("sha256", "object_type", "id", "revision"):
                merged[key] = copy.deepcopy(value)
        merged["sha256"] = record["record_sha256"]
        merged["record_sha256"] = record["record_sha256"]
        merged["object_id"] = object_id
        merged["type"] = record["object_type"]
        return merged

    def _object_ids_unlocked(self) -> list[str]:
        if self.objects_dir.is_symlink() or not self.objects_dir.is_dir():
            raise IntegrityError("objects directory missing or unsafe")
        result = []
        for path in sorted(self.objects_dir.iterdir()):
            if path.name.startswith("."):
                continue
            if path.is_symlink() or not path.is_dir():
                raise IntegrityError("unsafe object path identity")
            result.append(path.name)
        return result

    def _verify_artifacts_unlocked(self, record: dict) -> None:
        artifacts = record.get("artifacts") or {}
        if not isinstance(artifacts, dict):
            raise IntegrityError("artifacts must be an object")
        object_id = record["id"]
        for stream, meta in artifacts.items():
            if not isinstance(stream, str) or not isinstance(meta, dict):
                raise IntegrityError("unknown execution artifact")
            # REQ-WP-094：允许外部报告原件，但路径必须落在本对象 artifacts/ 单层之下，
            # 且固定流名仍必须对应其约定文件名，不放宽身份约束。
            expected_rel = meta.get("path")
            prefix = f"objects/{object_id}/artifacts/"
            if not isinstance(expected_rel, str) or not expected_rel.startswith(prefix):
                raise IntegrityError("execution artifact path identity mismatch")
            suffix = expected_rel[len(prefix):]
            if not suffix or "/" in suffix or "\\" in suffix or ".." in suffix:
                raise IntegrityError("execution artifact path identity mismatch")
            fixed = {"stdout": "stdout.bin", "stderr": "stderr.bin", "execution": "execution.json"}
            if stream in fixed and suffix != fixed[stream]:
                raise IntegrityError("execution artifact path identity mismatch")
            path = self.root / expected_rel
            if path.is_symlink() or not path.is_file():
                raise IntegrityError(f"execution artifact missing: {expected_rel}")
            raw = path.read_bytes()
            if meta.get("sha256") != _sha(raw) or meta.get("size") != len(raw):
                raise IntegrityError(f"execution artifact SHA/size mismatch: {expected_rel}")

    def _verify_integrity_unlocked(self) -> dict:
        events = self._read_events_unlocked()
        ids = self._object_ids_unlocked()
        for object_id in ids:
            current = self._load_current_unlocked(object_id)
            revisions_dir = self._object_dir(object_id) / "revisions"
            if revisions_dir.is_symlink() or not revisions_dir.is_dir():
                raise IntegrityError("revisions directory missing or unsafe")
            for path in sorted(revisions_dir.glob("*.json")):
                try:
                    revision = int(path.stem)
                except ValueError as exc:
                    raise IntegrityError("invalid revision path identity") from exc
                if path.name != f"{revision}.json":
                    raise IntegrityError("non-canonical revision path identity")
                record = self._load_record_unlocked(object_id, revision)
                self._verify_artifacts_unlocked(record)
        for event in events:
            object_id = str(event.get("object_id") or "")
            revision = event.get("revision")
            if object_id not in ids or not isinstance(revision, int):
                raise IntegrityError("event references a missing object/revision")
            record = self._load_record_unlocked(object_id, revision)
            if event.get("record_sha256") != record.get("record_sha256"):
                raise IntegrityError("event/record SHA mismatch")
            self._verify_artifacts_unlocked(record)
        return {"ok": True, "objects": len(ids), "events": len(events)}

    def verify_integrity(self) -> dict:
        with self.locked(recover=True):
            return self._verify_integrity_unlocked()

    def get(self, object_id: str, revision: int | None = None) -> dict:
        with self.locked(recover=True):
            self._verify_integrity_unlocked()
            if revision is not None:
                record = self._load_record_unlocked(object_id, revision)
                current = self._load_current_unlocked(object_id)
                if current["revision"] == revision:
                    return current
                record["object_id"] = object_id
                record["type"] = record["object_type"]
                record["sha256"] = record["record_sha256"]
                record["status"] = "HISTORICAL"
                return record
            return self._load_current_unlocked(object_id)

    def list(self, object_type: str | None = None) -> list[dict]:
        with self.locked(recover=True):
            self._verify_integrity_unlocked()
            result = [self._load_current_unlocked(oid) for oid in self._object_ids_unlocked()]
        if object_type is not None:
            result = [item for item in result if item["object_type"] == object_type]
        return sorted(result, key=lambda item: (item.get("created_at", ""), item["id"]))

    def events(self, object_id: str | None = None) -> list[dict]:
        with self.locked(recover=True):
            events = self._read_events_unlocked()
            self._verify_integrity_unlocked()
        if object_id is not None:
            events = [event for event in events if event.get("object_id") == object_id]
        return events

    def _new_revision(self, current: dict, data: dict, actor: Any) -> dict:
        return build_new_revision(current, data, actor)

    def _new_object(self, object_type: str, data: dict, actor: Any,
                    object_id: str | None, status: str) -> dict:
        if object_type not in OBJECT_TYPES:
            raise ValueError(f"Unknown object type: {object_type}")
        object_id = object_id or f"WP-{uuid.uuid4().hex[:16]}"
        self._object_dir(object_id)  # validate the id
        return build_new_object(object_type, data, actor, object_id, status)

    def _prepare_transaction(self, entries: list[dict], actor: Any,
                             validator: Callable[[dict], Any] | None) -> tuple[dict, list[dict]]:
        events = self._read_events_unlocked()
        previous_hash = events[-1]["event_sha256"] if events else ""
        event_raw = self.events_path.read_bytes()
        operations: dict[str, dict[str, bytes | None]] = {}

        def put(path: Path, after: bytes) -> None:
            rel = path.relative_to(self.root).as_posix()
            self._check_safe_relative(rel)
            if rel not in operations:
                operations[rel] = {"before": path.read_bytes() if path.exists() else None}
            operations[rel]["after"] = after

        new_events = []
        candidates = []
        seen_ids = set()
        for entry in entries:
            record = entry["record"]
            object_id = record["id"]
            if object_id in seen_ids:
                raise ValueError(f"Duplicate object in transaction: {object_id}")
            seen_ids.add(object_id)
            current = entry["current"]
            current["current_sha256"] = self._current_sha(current)
            candidate = candidate_record(record, current)
            if validator is not None:
                validator(copy.deepcopy(candidate))
            candidates.append(candidate)
            put(self._revision_path(object_id, record["revision"]), _json_bytes(record))
            put(self._current_path(object_id), _json_bytes(current))
            self._verify_artifacts_unlocked(candidate) if not entry.get("artifact_bytes") else None
            for rel, raw in (entry.get("artifact_bytes") or {}).items():
                path = self.root / rel
                put(path, raw)
            event = {
                "sequence": len(events) + len(new_events) + 1,
                "event_id": uuid.uuid4().hex,
                "timestamp": _now(),
                "event_type": entry.get("event_type") or "updated",
                "object_id": object_id,
                "object_type": record["object_type"],
                "revision": record["revision"],
                "record_sha256": record["record_sha256"],
                "actor": _actor_id(actor),
                "previous_event_sha256": previous_hash,
                "details": copy.deepcopy(entry.get("details") or {}),
            }
            event["event_sha256"] = self._event_sha(event)
            previous_hash = event["event_sha256"]
            new_events.append(event)
            event_raw += _canonical(event) + b"\n"
        put(self.events_path, event_raw)
        put(self.head_path, _json_bytes({
            "sequence": len(events) + len(new_events), "event_sha256": previous_hash,
        }))
        wal = {
            "id": uuid.uuid4().hex, "phase": "prepared", "created_at": _now(),
            "operations": [
                {"path": rel, "before": base64.b64encode(op["before"]).decode("ascii") if op["before"] is not None else None,
                 "after": base64.b64encode(op["after"]).decode("ascii") if op["after"] is not None else None}
                for rel, op in operations.items()
            ],
        }
        return wal, candidates

    def _write_wal(self, wal: dict) -> Path:
        path = self.wal_dir / f"{wal['id']}.json"
        _atomic_write(path, _json_bytes(wal))
        _fsync_dir(self.root)
        return path

    def _apply_wal(self, wal: dict) -> None:
        for op in wal["operations"]:
            rel = op["path"]
            self._check_safe_relative(rel)
            path = self.root / rel
            raw = base64.b64decode(op["after"]) if op["after"] is not None else None
            if raw is None:
                with contextlib.suppress(FileNotFoundError):
                    path.unlink()
            else:
                _atomic_write(path, raw)
        _fsync_dir(self.root)

    def _rollback_wal(self, wal: dict) -> None:
        for op in reversed(wal.get("operations", [])):
            rel = op["path"]
            self._check_safe_relative(rel)
            path = self.root / rel
            before = base64.b64decode(op["before"]) if op.get("before") is not None else None
            if before is None:
                # Only newly-created paths have no 'before'.  Existing immutable
                # history always has bytes in the WAL and is never deleted.
                with contextlib.suppress(FileNotFoundError):
                    path.unlink()
            else:
                _atomic_write(path, before)
        _fsync_dir(self.root)

    def _commit_wal(self, wal: dict) -> None:
        self._apply_wal(wal)
        path = self.wal_dir / f"{wal['id']}.json"
        path.unlink()
        _fsync_dir(self.wal_dir)
        _fsync_dir(self.root)

    def _run_transaction(self, entries: list[dict], actor: Any,
                         validator: Callable[[dict], Any] | None) -> list[dict]:
        wal, candidates = self._prepare_transaction(entries, actor, validator)
        self._write_wal(wal)
        try:
            self._commit_wal(wal)
        except Exception as exc:
            try:
                self._rollback_wal(wal)
                with contextlib.suppress(FileNotFoundError):
                    (self.wal_dir / f"{wal['id']}.json").unlink()
                _fsync_dir(self.wal_dir)
            except Exception as rollback_exc:
                self._mark_recovery_required(rollback_exc)
                raise RecoveryRequired(
                    f"recovery-required: transaction rollback failed: {rollback_exc}"
                ) from rollback_exc
            raise exc
        return candidates

    def create(self, object_type: str, data: dict[str, Any], actor: Any = "",
               *, object_id: str | None = None, status: str = "DRAFT",
               artifact_bytes: dict[str, bytes] | None = None,
               event_type: str = "created", details: dict | None = None,
               validator: Callable[[dict], Any] | None = None) -> dict:
        with self.locked(recover=True):
            self._verify_integrity_unlocked()
            record = self._new_object(object_type, data, actor, object_id, status)
            if self._object_dir(record["id"]).exists():
                raise RevisionConflict(f"Object already exists: {record['id']}")
            current = {
                "id": record["id"], "object_type": object_type, "revision": 1,
                "sha256": record["record_sha256"], "status": status,
                "machine_check": None, "reviews": [], "test_run_ids": [],
                "updated_at": record["updated_at"], "updated_by": record["updated_by"],
            }
            return self._run_transaction([{
                "record": record, "current": current, "artifact_bytes": artifact_bytes or {},
                "event_type": event_type, "details": details,
            }], actor, validator)[0]

    def update_many(self, updates: list[dict[str, Any]], actor: Any = "",
                    validator: Callable[[dict], Any] | None = None) -> list[dict]:
        if not isinstance(updates, list) or not updates:
            raise ValueError("updates must be a non-empty list")
        with self.locked(recover=True):
            self._verify_integrity_unlocked()
            entries = []
            seen = set()
            for spec in updates:
                object_id = str(spec.get("object_id") or "")
                if object_id in seen:
                    raise ValueError(f"Duplicate object in transaction: {object_id}")
                seen.add(object_id)
                current_merged = self._load_current_unlocked(object_id)
                expected = spec.get("expected_revision")
                if expected is None or int(expected) != current_merged["revision"]:
                    raise RevisionConflict(
                        f"Revision conflict for {object_id}: expected {expected}, current {current_merged['revision']}"
                    )
                data = spec.get("data")
                pointer = spec.get("pointer")
                if current_merged["object_type"] == "Baseline":
                    raise ValueError("Baseline is immutable")
                if current_merged["object_type"] == "TestRun":
                    # 执行证据本身不可改写；仅允许登记双向追溯链接（REQ-WP-056）。
                    touched = set((data or {}).keys()) | set((pointer or {}).keys())
                    if touched - {"links"}:
                        raise ValueError("TestRun is immutable except for trace links")
                if (data is None) == (pointer is None):
                    raise ValueError("exactly one of data or pointer is required")
                if data is not None:
                    if not isinstance(data, dict):
                        raise ValueError("data must be an object")
                    record = self._new_revision(current_merged, data, actor)
                    if self._revision_path(object_id, record["revision"]).exists():
                        raise RevisionConflict(
                            f"Revision publication conflict: {object_id}@{record['revision']} already exists"
                        )
                    # status / machine_check / reviews / test_run_ids 属于 current 指针层。
                    # 未显式指定时继承既有值：仅更新链接不应清空机器校验或真实执行结果，
                    # 也不应把 TestRun 的 PASS/FAIL/TIMEOUT 覆盖成 DRAFT。
                    current = {
                        "id": object_id, "object_type": record["object_type"],
                        "revision": record["revision"], "sha256": record["record_sha256"],
                        "status": spec.get("status") or current_merged.get("status") or "DRAFT",
                        "machine_check": spec["machine_check"] if "machine_check" in spec
                        else current_merged.get("machine_check"),
                        "reviews": copy.deepcopy(spec["reviews"]) if "reviews" in spec
                        else list(current_merged.get("reviews") or []),
                        "test_run_ids": copy.deepcopy(spec["test_run_ids"]) if "test_run_ids" in spec
                        else list(current_merged.get("test_run_ids") or []),
                        "updated_at": record["updated_at"], "updated_by": record["updated_by"],
                    }
                else:
                    if not isinstance(pointer, dict):
                        raise ValueError("pointer must be an object")
                    record = self._load_record_unlocked(object_id, current_merged["revision"])
                    current = {k: copy.deepcopy(v) for k, v in current_merged.items()
                               if k in ("status", "machine_check", "reviews", "test_run_ids")}
                    current.update({
                        "id": object_id, "object_type": record["object_type"],
                        "revision": record["revision"], "sha256": record["record_sha256"],
                        "updated_at": _now(), "updated_by": _actor_id(actor),
                    })
                    for key, value in pointer.items():
                        if key not in ("id", "object_type", "revision", "sha256"):
                            current[key] = copy.deepcopy(value)
                entries.append({
                    "record": record, "current": current,
                    "event_type": spec.get("event_type") or ("updated" if data is not None else "transition"),
                    "details": spec.get("details"),
                })
            return self._run_transaction(entries, actor, validator)

    def update(self, object_id: str, data: dict[str, Any], expected_revision: int,
               actor: Any = "", *, event_type: str = "updated",
               validator: Callable[[dict], Any] | None = None) -> dict:
        return self.update_many([{
            "object_id": object_id, "expected_revision": expected_revision,
            "data": data, "event_type": event_type,
        }], actor, validator)[0]

    def transition(self, object_id: str, expected_revision: int, pointer: dict[str, Any],
                   actor: Any = "", *, event_type: str = "transition",
                   details: dict | None = None,
                   validator: Callable[[dict], Any] | None = None) -> dict:
        return self.update_many([{
            "object_id": object_id, "expected_revision": expected_revision,
            "pointer": pointer, "event_type": event_type, "details": details,
        }], actor, validator)[0]

    def read_raw(self, run_id: str, stream: str) -> bytes:
        with self.locked(recover=True):
            self._verify_integrity_unlocked()
            return self._read_raw_unlocked(run_id, stream)

    def _read_raw_unlocked(self, run_id: str, stream: str) -> bytes:
        names = {"stdout": "stdout.bin", "stderr": "stderr.bin", "execution": "execution.json"}
        run = self._load_current_unlocked(run_id)
        if run["object_type"] != "TestRun":
            raise NotFoundError(f"TestRun not found: {run_id}")
        meta = (run.get("artifacts") or {}).get(stream)
        if not isinstance(meta, dict):
            raise ValueError(f"unknown artifact stream: {stream}")
        # REQ-WP-094：外部报告原件也需可读取，故按 artifacts 元数据取路径，
        # 但仍强制"路径必须落在本对象 artifacts/ 单层之下"，不放宽身份校验。
        prefix = f"objects/{run_id}/artifacts/"
        expected = meta.get("path")
        if not isinstance(expected, str) or not expected.startswith(prefix):
            raise IntegrityError("raw path identity mismatch")
        suffix = expected[len(prefix):]
        if not suffix or "/" in suffix or "\\" in suffix or ".." in suffix:
            raise IntegrityError("raw path identity mismatch")
        if stream in names and suffix != names[stream]:
            raise IntegrityError("raw path identity mismatch")
        raw = (self.root / expected).read_bytes()
        if meta.get("sha256") != _sha(raw) or meta.get("size") != len(raw):
            raise IntegrityError("raw SHA/size mismatch")
        return raw

    def snapshot_files(self, baseline_id: str | None = None) -> dict[str, bytes]:
        """Return a consistent snapshot while holding the same transaction lock."""
        with self.locked(recover=True):
            integrity = self._verify_integrity_unlocked()
            files: dict[str, bytes] = {
                "events.jsonl": self.events_path.read_bytes(),
                "event-head.json": self.head_path.read_bytes(),
            }
            selected: set[tuple[str, int]] = set()
            if baseline_id:
                baseline = self._load_current_unlocked(baseline_id)
                if baseline["object_type"] != "Baseline":
                    raise NotFoundError(f"Baseline not found: {baseline_id}")
                files[f"objects/{baseline_id}/revisions/{baseline['revision']}.json"] = self._revision_path(
                    baseline_id, baseline["revision"]
                ).read_bytes()
                files[f"objects/{baseline_id}/current.json"] = self._current_path(baseline_id).read_bytes()
                for member in baseline.get("members", []):
                    selected.add((member["object_id"], int(member["revision"])))
            for object_id in self._object_ids_unlocked():
                current = self._load_current_unlocked(object_id)
                selected.add((object_id, current["revision"]))
            for object_id, revision in sorted(selected):
                record_path = self._revision_path(object_id, revision)
                files[f"objects/{object_id}/revisions/{revision}.json"] = record_path.read_bytes()
                current_path = self._current_path(object_id)
                if current_path.exists():
                    files[f"objects/{object_id}/current.json"] = current_path.read_bytes()
                record = self._load_record_unlocked(object_id, revision)
                for meta in (record.get("artifacts") or {}).values():
                    rel = meta["path"]
                    files[rel] = (self.root / rel).read_bytes()
            files["snapshot-integrity.json"] = _json_bytes(integrity)
            return files

    def export_files(self) -> dict[str, bytes]:
        """Export every revision, pointer, event and artifact for migration.

        Unlike ``snapshot_files`` (current revisions only), this is a complete
        byte-exact copy: restored SHAs must equal the source SHAs.
        """
        with self.locked(recover=True):
            self._verify_integrity_unlocked()
            files: dict[str, bytes] = {
                "events.jsonl": self.events_path.read_bytes(),
                "event-head.json": self.head_path.read_bytes(),
            }
            for object_id in self._object_ids_unlocked():
                files[f"objects/{object_id}/current.json"] = self._current_path(object_id).read_bytes()
                revisions_dir = self._object_dir(object_id) / "revisions"
                for path in sorted(revisions_dir.glob("*.json")):
                    revision = int(path.stem)
                    files[f"objects/{object_id}/revisions/{revision}.json"] = path.read_bytes()
                    record = self._load_record_unlocked(object_id, revision)
                    for meta in (record.get("artifacts") or {}).values():
                        files[meta["path"]] = (self.root / meta["path"]).read_bytes()
            return files
