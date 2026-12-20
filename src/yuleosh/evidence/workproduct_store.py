# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Transactional on-disk storage for governed work products.

A project lock covers reads and writes.  Mutations publish immutable revisions,
current pointers and a hash-chained event log under a recoverable transaction
journal.  Optimistic revision checks prevent stale reviewers and editors from
overwriting newer decisions.
"""

from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import re
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from yuleosh.desktop import workspace


class RevisionConflict(RuntimeError):
    """The caller's expected revision is no longer current."""


class StorageRollbackError(RuntimeError):
    """A failed mutation could not be rolled back completely."""

    def __init__(self, original: BaseException, failures: list[str]):
        self.original = original
        self.failures = failures
        super().__init__(
            f"Storage rollback failed after {original}; recovery required: {'; '.join(failures)}"
        )


_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_KIND_PREFIX = {
    "Requirement": "REQ", "DesignItem": "DES", "CodeChange": "COD",
    "TestCase": "TST", "TestRun": "RUN", "Review": "REV",
    "Defect": "DEF", "Baseline": "BASE",
}
_PROTECTED = {
    "id", "kind", "revision", "created_at", "created_by", "updated_at",
    "updated_by", "content_sha256", "record_sha256",
}
_ZERO_SHA = "0" * 64


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_bytes(data: Any) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _digest(data: dict[str, Any]) -> str:
    payload = {key: value for key, value in data.items() if key != "record_sha256"}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _event_digest(event: dict[str, Any]) -> str:
    payload = {key: value for key, value in event.items() if key != "event_sha256"}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class WorkProductStore:
    """Store one project's work products below ``.osh/workproducts``."""

    def __init__(self, project_id: str):
        workspace._load_meta(project_id)
        self.project_id = project_id
        self.root = workspace._project_dir(project_id) / ".osh" / "workproducts"

    @staticmethod
    def _validate_id(object_id: str) -> str:
        if not isinstance(object_id, str) or not _ID_RE.fullmatch(object_id) or ".." in object_id:
            raise ValueError(f"Invalid work-product id: {object_id!r}")
        return object_id

    def _object_dir(self, object_id: str) -> Path:
        return self.root / "objects" / self._validate_id(object_id)

    def _revision_path(self, object_id: str, revision: int) -> Path:
        return self.root / "revisions" / self._validate_id(object_id) / f"{int(revision):08d}.json"

    @property
    def _events_path(self) -> Path:
        return self.root / "events.json"

    @property
    def _transactions_dir(self) -> Path:
        return self.root / "transactions"

    @property
    def _recovery_marker(self) -> Path:
        return self.root / "recovery-required.json"

    @staticmethod
    def _fsync_dir(path: Path) -> None:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        fd = os.open(path, flags)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self.root.mkdir(parents=True, exist_ok=True)
        lock_path = self.root / ".store.lock"
        with lock_path.open("a+b") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                if self._recovery_marker.exists():
                    raise RuntimeError(f"Work-product storage requires recovery: {self._recovery_marker}")
                self._recover_transactions()
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _atomic_write(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(_json_bytes(data))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, path)
            self._fsync_dir(path.parent)
        finally:
            if temp.exists():
                temp.unlink()

    def _write_new_revision(self, path: Path, data: dict[str, Any],
                            on_created: Callable[[], None] | None = None) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise FileExistsError(str(path))
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(_json_bytes(data))
                handle.flush()
                os.fsync(handle.fileno())
            os.link(temp, path)
            if on_created is not None:
                on_created()
            self._fsync_dir(path.parent)
        finally:
            if temp.exists():
                temp.unlink()

    def _delete_revision(self, path: Path) -> None:
        path.unlink(missing_ok=True)
        self._fsync_dir(path.parent)

    def _read_record(self, path: Path) -> dict[str, Any]:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Corrupt work-product record: {path}") from exc
        if not isinstance(record, dict) or record.get("record_sha256") != _digest(record):
            raise ValueError(f"Corrupt work-product record: {path}")
        return record

    def _read_events(self) -> list[dict[str, Any]]:
        if not self._events_path.exists():
            if any((self.root / "objects").glob("*/current.json")):
                raise ValueError("Corrupt work-product event log: events are missing")
            return []
        try:
            events = json.loads(self._events_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Corrupt work-product event log: {self._events_path}") from exc
        if not isinstance(events, list):
            raise ValueError("Corrupt work-product event log: expected a list")
        previous_sha = _ZERO_SHA
        for index, event in enumerate(events, 1):
            valid = isinstance(event, dict) and event.get("sequence") == index
            valid = valid and event.get("previous_sha256") == previous_sha
            valid = valid and event.get("event_sha256") == _event_digest(event)
            valid = valid and isinstance(event.get("object_id"), str)
            valid = valid and isinstance(event.get("revision"), int) and event["revision"] > 0
            if not valid:
                raise ValueError(f"Corrupt work-product event log at sequence {index}")
            revision_path = self._revision_path(event["object_id"], event["revision"])
            if not revision_path.is_file():
                raise ValueError(f"Corrupt work-product event log: missing revision at sequence {index}")
            record = self._read_record(revision_path)
            if record["id"] != event["object_id"] or record["revision"] != event["revision"]:
                raise ValueError(f"Corrupt work-product event identity at sequence {index}")
            if record["record_sha256"] != event.get("record_sha256"):
                raise ValueError(f"Corrupt work-product event revision digest at sequence {index}")
            previous_sha = event["event_sha256"]
        latest = {event["object_id"]: event for event in events}
        for current_path in (self.root / "objects").glob("*/current.json"):
            current = self._read_record(current_path)
            event = latest.get(current["id"])
            if not event or event["revision"] != current["revision"] or event["record_sha256"] != current["record_sha256"]:
                raise ValueError(
                    f"Corrupt work-product event log: current revision is not covered for {current['id']}"
                )
        return events

    def _get_unlocked(self, object_id: str, revision: int | None) -> dict[str, Any]:
        path = self._revision_path(object_id, revision) if revision is not None else self._object_dir(object_id) / "current.json"
        if not path.is_file():
            suffix = f" revision {revision}" if revision is not None else ""
            raise FileNotFoundError(f"Work product not found: {object_id}{suffix}")
        record = self._read_record(path)
        if record.get("id") != object_id or (revision is not None and record.get("revision") != revision):
            raise ValueError(f"Work-product identity mismatch: {path}")
        if revision is None:
            historical = self._revision_path(object_id, record["revision"])
            if not historical.is_file() or self._read_record(historical)["record_sha256"] != record["record_sha256"]:
                raise ValueError(f"Work-product identity mismatch: current revision is not immutable history")
        return copy.deepcopy(record)

    def get(self, object_id: str, revision: int | None = None) -> dict[str, Any]:
        self._validate_id(object_id)
        with self._locked():
            return self._get_unlocked(object_id, revision)

    def list(self, kind: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        with self._locked():
            objects = self.root / "objects"
            if not objects.is_dir():
                return []
            result = []
            for current in sorted(objects.glob("*/current.json")):
                record = self._get_unlocked(current.parent.name, None)
                if kind is not None and record.get("kind") != kind:
                    continue
                if status is not None and record.get("status") != status:
                    continue
                result.append(record)
            return result

    def events(self, object_id: str | None = None) -> list[dict[str, Any]]:
        if object_id is not None:
            self._validate_id(object_id)
        with self._locked():
            events = self._read_events()
        if object_id is not None:
            events = [event for event in events if event.get("object_id") == object_id]
        return copy.deepcopy(events)

    @staticmethod
    def _new_record(kind: str, title: str, content: str, actor: str, object_id: str,
                    metadata: dict[str, Any] | None) -> dict[str, Any]:
        now = _now()
        record = {
            "id": object_id, "kind": kind, "title": title, "content": content,
            "status": "DRAFT", "revision": 1,
            "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
            "links": {"upstream": [], "downstream": []},
            "metadata": copy.deepcopy(metadata or {}), "ai_provenance": None,
            "machine_check": None, "review_decision": None, "stale_reasons": [],
            "baseline_id": None, "created_at": now, "created_by": actor,
            "updated_at": now, "updated_by": actor,
        }
        record["record_sha256"] = _digest(record)
        return record

    @staticmethod
    def _event(events: list[dict[str, Any]], record: dict[str, Any], actor: str,
               action: str, details: dict[str, Any]) -> dict[str, Any]:
        event = {
            "sequence": len(events) + 1, "timestamp": _now(),
            "object_id": record["id"], "kind": record["kind"],
            "revision": record["revision"], "action": action, "actor": actor,
            "details": copy.deepcopy(details), "record_sha256": record["record_sha256"],
            "previous_sha256": events[-1]["event_sha256"] if events else _ZERO_SHA,
        }
        event["event_sha256"] = _event_digest(event)
        return event

    def create(self, kind: str, title: str, content: str, actor: str = "local",
               object_id: str | None = None, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        if not isinstance(title, str) or not title.strip():
            raise ValueError("title is required")
        if not isinstance(content, str):
            raise ValueError("content must be text")
        object_id = self._validate_id(
            object_id or f"{_KIND_PREFIX.get(kind, 'WP')}-{uuid.uuid4().hex[:10].upper()}"
        )
        record = self._new_record(kind, title.strip(), content, actor, object_id, metadata)
        with self._locked():
            if (self._object_dir(object_id) / "current.json").exists():
                raise ValueError(f"Work product already exists: {object_id}")
            events = self._read_events()
            event = self._event(events, record, actor, "created", {})
            self._commit_locked([(None, record)], events + [event], events)
        return copy.deepcopy(record)

    def revise(self, object_id: str, expected_revision: int, updates: dict[str, Any],
               actor: str = "local", action: str = "revised",
               details: dict[str, Any] | None = None,
               validator: Callable[[], None] | None = None) -> dict[str, Any]:
        return self.update_many([{
            "id": object_id, "expected_revision": expected_revision, "updates": updates,
            "actor": actor, "action": action, "details": details or {},
        }], validator=validator)[0]

    def update_many(self, operations: list[dict[str, Any]],
                    validator: Callable[[], None] | None = None) -> list[dict[str, Any]]:
        if not operations:
            return []
        ids = [operation.get("id") for operation in operations]
        if len(set(ids)) != len(ids):
            raise ValueError("An object may only occur once in a transaction")
        with self._locked():
            events = self._read_events()
            prepared: list[tuple[dict[str, Any], dict[str, Any], str, dict[str, Any]]] = []
            for operation in operations:
                object_id = self._validate_id(operation["id"])
                current_path = self._object_dir(object_id) / "current.json"
                if not current_path.is_file():
                    raise FileNotFoundError(f"Work product not found: {object_id}")
                current = self._read_record(current_path)
                expected = operation["expected_revision"]
                if current["revision"] != expected:
                    raise RevisionConflict(
                        f"{object_id}: expected revision {expected}, current is {current['revision']}"
                    )
                updates = operation.get("updates") or {}
                if _PROTECTED.intersection(updates):
                    raise ValueError("Protected work-product fields cannot be revised")
                new = copy.deepcopy(current)
                new.update(copy.deepcopy(updates))
                new["revision"] = current["revision"] + 1
                new["updated_at"] = _now()
                actor = operation.get("actor") or "local"
                new["updated_by"] = actor
                if not isinstance(new.get("content"), str):
                    raise ValueError("content must be text")
                new["content_sha256"] = hashlib.sha256(new["content"].encode("utf-8")).hexdigest()
                new["record_sha256"] = _digest(new)
                prepared.append((current, new, actor, operation))
            if validator is not None:
                validator()
            new_events = list(events)
            for _current, new, actor, operation in prepared:
                new_events.append(self._event(
                    new_events, new, actor, operation.get("action") or "revised",
                    operation.get("details") or {},
                ))
            self._commit_locked(
                [(current, new) for current, new, _actor, _operation in prepared],
                new_events, events,
            )
        return [copy.deepcopy(new) for _current, new, _actor, _operation in prepared]

    def _commit_locked(self, changes: list[tuple[dict[str, Any] | None, dict[str, Any]]],
                       new_events: list[dict[str, Any]], old_events: list[dict[str, Any]]) -> None:
        self._transactions_dir.mkdir(parents=True, exist_ok=True)
        journal_path = self._transactions_dir / f"{uuid.uuid4().hex}.json"
        journal = {
            "version": 1, "created_at": _now(),
            "currents": [
                {
                    "path": str((self._object_dir(new["id"]) / "current.json").relative_to(self.root)),
                    "previous": previous,
                }
                for previous, new in changes
            ],
            "revisions": [
                {
                    "path": str(self._revision_path(new["id"], new["revision"]).relative_to(self.root)),
                    "record_sha256": new["record_sha256"],
                }
                for _previous, new in changes
            ],
            "previous_events": old_events,
        }
        self._atomic_write(journal_path, journal)
        created: list[dict[str, str]] = []
        try:
            for intended, (_previous, new) in zip(journal["revisions"], changes):
                path = self.root / intended["path"]
                self._write_new_revision(path, new, on_created=lambda item=intended: created.append(item))
            for _previous, new in changes:
                self._atomic_write(self._object_dir(new["id"]) / "current.json", new)
            self._atomic_write(self._events_path, new_events)
        except BaseException as exc:
            rollback_journal = copy.deepcopy(journal)
            rollback_journal["revisions"] = created
            failures = self._rollback_journal(rollback_journal)
            if failures:
                self._mark_recovery(exc, failures)
                raise StorageRollbackError(exc, failures) from exc
            journal_path.unlink(missing_ok=True)
            self._fsync_dir(self._transactions_dir)
            raise
        journal_path.unlink()
        self._fsync_dir(self._transactions_dir)

    def _rollback_journal(self, journal: dict[str, Any]) -> list[str]:
        failures: list[str] = []
        for intended in reversed(journal.get("revisions", [])):
            path = self.root / intended["path"]
            try:
                if path.exists():
                    if intended.get("record_sha256"):
                        try:
                            record = self._read_record(path)
                        except ValueError:
                            continue
                        if record["record_sha256"] != intended["record_sha256"]:
                            continue
                    self._delete_revision(path)
            except OSError as exc:
                failures.append(f"delete revision {path}: {exc}")
        for current in reversed(journal.get("currents", [])):
            path = self.root / current["path"]
            try:
                previous = current.get("previous")
                if previous is None:
                    path.unlink(missing_ok=True)
                    self._fsync_dir(path.parent)
                else:
                    WorkProductStore._atomic_write(self, path, previous)
            except OSError as exc:
                failures.append(f"restore current {path}: {exc}")
        try:
            WorkProductStore._atomic_write(self, self._events_path, journal.get("previous_events", []))
        except OSError as exc:
            failures.append(f"restore events: {exc}")
        return failures

    def _recover_transactions(self) -> None:
        if not self._transactions_dir.is_dir():
            return
        for journal_path in sorted(self._transactions_dir.glob("*.json")):
            try:
                journal = json.loads(journal_path.read_text(encoding="utf-8"))
                failures = self._rollback_journal(journal)
                if failures:
                    raise OSError("; ".join(failures))
                journal_path.unlink()
                self._fsync_dir(self._transactions_dir)
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                failures = getattr(exc, "failures", []) or [str(exc)]
                self._mark_recovery(exc, failures)
                raise StorageRollbackError(exc, failures) from exc

    def _mark_recovery(self, original: BaseException, failures: list[str]) -> None:
        WorkProductStore._atomic_write(self, self._recovery_marker, {
            "created_at": _now(), "original_error": str(original), "failures": failures,
        })
