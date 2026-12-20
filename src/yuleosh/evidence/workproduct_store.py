#!/usr/bin/env python3

# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Persistent work products, immutable revisions, and ordered evidence events."""

from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import re
import tempfile
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


TYPE_PREFIXES = {
    "Requirement": "REQ",
    "DesignItem": "DSN",
    "CodeChange": "CODE",
    "TestCase": "TC",
    "TestRun": "TRUN",
    "Review": "REV",
    "Defect": "DEF",
    "Baseline": "BSL",
}

_ID_RE = re.compile(
    rf"^({'|'.join(re.escape(prefix) for prefix in TYPE_PREFIXES.values())})"
    r"-(\d{8})-([0-9a-f]{8})$"
)
_IMMUTABLE_CHANGE_FIELDS = {
    "id",
    "type",
    "revision",
    "content_sha256",
    "history",
    "supersedes",
}
_MANAGED_METADATA_FIELDS = {
    "status",
    "review",
    "machine_check",
    "review_history",
    "machine_check_history",
}
_CREATE_METADATA_FIELDS = {"origin", "generation", "fields"}


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _document_sha256(document) -> str:
    payload = json.dumps(document, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class ImmutableBaseline(ValueError):
    """Raised when attempting to revise a frozen baseline."""


class WorkProductStore:
    """File-backed work-product storage rooted at ``evidence/workbench``."""

    def __init__(self, project_dir: Path):
        self.project_dir = Path(project_dir)
        self.root = self.project_dir / "evidence" / "workbench"
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.root / ".write.lock"
        self._write_thread_lock = threading.RLock()
        self.objects_dir = self.root / "objects"
        self.revisions_dir = self.root / "revisions"
        self.events_dir = self.root / "events"
        for directory in (self.objects_dir, self.revisions_dir, self.events_dir):
            directory.mkdir(parents=True, exist_ok=True)

    def create(self, type, title, document, actor, metadata=None, links=None) -> dict:
        """Create a current work product and its immutable first revision."""
        if not isinstance(type, str) or type not in TYPE_PREFIXES:
            raise ValueError(f"unsupported work-product type: {type!r}")
        if type == "Baseline":
            raise ValueError(
                "Baseline objects require the dedicated create_baseline workflow"
            )
        with self._write_lock():
            return self._create_locked(
                type, title, document, actor, metadata=metadata, links=links
            )

    @staticmethod
    def _create_metadata(metadata) -> dict:
        if metadata is None:
            return {}
        if not isinstance(metadata, dict):
            raise ValueError("create metadata must be an object")
        unsupported = set(metadata) - _CREATE_METADATA_FIELDS
        if unsupported:
            raise ValueError(
                f"unsupported or managed create metadata fields: {sorted(unsupported)}"
            )
        if "origin" in metadata and (
            not isinstance(metadata["origin"], str) or not metadata["origin"].strip()
        ):
            raise ValueError("origin metadata must be a non-empty string")
        if "generation" in metadata and not isinstance(metadata["generation"], dict):
            raise ValueError("generation metadata must be an object")
        if "fields" in metadata and not isinstance(metadata["fields"], dict):
            raise ValueError("fields metadata must be an object")
        return copy.deepcopy(metadata)

    def _create_locked(
        self, type, title, document, actor, metadata=None, links=None
    ) -> dict:
        metadata = self._create_metadata(metadata)
        if links is None:
            links = []
        if not isinstance(links, list):
            raise ValueError("links must be a list")
        object_id = self._new_id(type)
        history_entry = {
            "action": "created",
            "actor": str(actor),
            "timestamp": _timestamp(),
            "revision": 1,
        }
        work_product = {
            "id": object_id,
            "type": type,
            "title": title,
            "document": copy.deepcopy(document),
            "revision": 1,
            "status": "DRAFT",
            "content_sha256": _document_sha256(document),
            "history": [history_entry],
            "links": copy.deepcopy(links),
            "fields": {},
            "supersedes": None,
            "review": None,
            "machine_check": None,
            "review_history": [],
            "machine_check_history": [],
        }
        work_product.update(metadata)
        revision_path = self._revision_path(object_id, 1)
        current_path = self._current_path(object_id)
        revision_existed = revision_path.exists()
        current_existed = current_path.exists()
        revision_attempted = False
        current_attempted = False
        try:
            revision_attempted = True
            self._write_json(revision_path, work_product, overwrite=False)
            current_attempted = True
            self._write_json(current_path, work_product, overwrite=False)
            self._append_event_locked(
                action="created", object_id=object_id, actor=actor, revision=1
            )
        except Exception:
            if current_attempted and not current_existed:
                current_path.unlink(missing_ok=True)
            if revision_attempted and not revision_existed:
                revision_path.unlink(missing_ok=True)
            raise
        return copy.deepcopy(work_product)

    def revise(
        self, object_id, changes, actor, action="revised", expected_revision=None
    ) -> dict:
        """Create the next revision from the current object, leaving history intact."""
        action = str(action).strip()
        if not action:
            raise ValueError("revision event action is required")
        with self._write_lock():
            return self._revise_locked(
                object_id, changes, actor, action, expected_revision
            )

    def _revise_locked(
        self, object_id, changes, actor, action="revised", expected_revision=None
    ) -> dict:
        current = self.load(object_id)
        if current["type"] == "Baseline":
            raise ImmutableBaseline("frozen baselines cannot be revised")
        if expected_revision is not None and current["revision"] != expected_revision:
            raise ValueError(
                f"revision conflict: expected {expected_revision}, "
                f"current {current['revision']}"
            )
        revised = copy.deepcopy(current)
        for key, value in changes.items():
            if key in _IMMUTABLE_CHANGE_FIELDS:
                raise ValueError(f"field {key!r} is managed by the store")
            revised[key] = copy.deepcopy(value)

        old_revision = current["revision"]
        new_revision = old_revision + 1
        revised["revision"] = new_revision
        revised["status"] = "DRAFT"
        revised["supersedes"] = {"id": object_id, "revision": old_revision}
        revised["content_sha256"] = _document_sha256(revised["document"])
        revised["history"].append({
            "action": action,
            "actor": str(actor),
            "timestamp": _timestamp(),
            "revision": new_revision,
        })

        revision_path = self._revision_path(object_id, new_revision)
        current_path = self._current_path(object_id)
        revision_existed = revision_path.exists()
        current_existed = current_path.exists()
        revision_attempted = False
        current_attempted = False
        try:
            revision_attempted = True
            self._write_json(revision_path, revised, overwrite=False)
            current_attempted = True
            self._write_json(current_path, revised)
            self._append_event_locked(
                action=action,
                object_id=object_id,
                actor=actor,
                revision=new_revision,
            )
        except Exception:
            if current_attempted and current_existed:
                self._write_json(current_path, current)
            if revision_attempted and not revision_existed:
                revision_path.unlink(missing_ok=True)
            raise
        return copy.deepcopy(revised)

    def update_metadata(
        self, object_id, changes, actor, action,
        expected_revision=None, expected_status=None, expected_history_length=None,
    ) -> dict:
        """Atomically update managed current-state metadata without a new revision."""
        if (
            not isinstance(changes, dict)
            or not changes
            or set(changes) - _MANAGED_METADATA_FIELDS
        ):
            raise ValueError(
                "only managed metadata fields may be updated: "
                f"{sorted(_MANAGED_METADATA_FIELDS)}"
            )
        action = str(action).strip()
        if not action:
            raise ValueError("metadata event action is required")
        with self._write_lock():
            current = self.load(object_id)
            if current["type"] == "Baseline":
                raise ImmutableBaseline("frozen baselines cannot change metadata")
            if expected_revision is not None and current["revision"] != expected_revision:
                raise ValueError(
                    f"revision conflict: expected {expected_revision}, "
                    f"current {current['revision']}"
                )
            if expected_status is not None and current["status"] != expected_status:
                raise ValueError(
                    f"status conflict: expected {expected_status!r}, "
                    f"current {current['status']!r}"
                )
            if (
                expected_history_length is not None
                and len(current["history"]) != expected_history_length
            ):
                raise ValueError(
                    f"history conflict: expected length {expected_history_length}, "
                    f"current {len(current['history'])}"
                )
            updated = copy.deepcopy(current)
            for key, value in changes.items():
                updated[key] = copy.deepcopy(value)
            updated["history"].append({
                "action": action,
                "actor": str(actor),
                "timestamp": _timestamp(),
                "revision": current["revision"],
            })
            current_path = self._current_path(object_id)
            current_attempted = False
            try:
                current_attempted = True
                self._write_json(current_path, updated)
                self._append_event_locked(
                    action=action,
                    object_id=object_id,
                    actor=actor,
                    revision=current["revision"],
                )
            except Exception:
                if current_attempted:
                    self._write_json(current_path, current)
                raise
            return copy.deepcopy(updated)

    def load(self, object_id: str) -> dict:
        """Load the current object, raising for unsafe IDs, missing files, or bad JSON."""
        return self._load_json(self._current_path(object_id), "work_product")

    def load_revision(self, object_id: str, revision: int) -> dict:
        """Load one immutable revision without falling back to the current object."""
        return self._load_json(self._revision_path(object_id, revision), "work_product")

    def list(self) -> list[dict]:
        """Return all current objects in stable ID order."""
        paths = sorted(self.objects_dir.glob("*.json"), key=lambda path: path.name)
        return [self._load_json(path, "work_product") for path in paths]

    def append_event(self, action, object_id, actor, revision=None) -> dict:
        """Persist one event as an immutable JSON file with a stable sequence."""
        with self._write_lock():
            return self._append_event_locked(action, object_id, actor, revision)

    def _append_event_locked(self, action, object_id, actor, revision=None) -> dict:
        current = self.load(object_id)
        action = str(action).strip()
        if not action:
            raise ValueError("event action is required")
        if revision is None:
            revision = current["revision"]
        self._validate_revision(revision)
        self.load_revision(object_id, revision)

        sequence = self._next_event_sequence()
        event = {
            "sequence": sequence,
            "action": action,
            "object_id": object_id,
            "actor": str(actor),
            "timestamp": _timestamp(),
            "revision": revision,
        }
        path = self.events_dir / f"{sequence:020d}.json"
        event_existed = path.exists()
        event_attempted = False
        try:
            event_attempted = True
            self._write_json(path, event, overwrite=False)
        except Exception:
            if event_attempted and not event_existed:
                path.unlink(missing_ok=True)
            raise
        return copy.deepcopy(event)

    def events(self, object_id: str | None = None) -> list[dict]:
        """Return events in sequence order, optionally restricted to one object."""
        if object_id is not None:
            self._validate_object_id(object_id)
            self.load(object_id)
        paths = sorted(self.events_dir.glob("*.json"), key=lambda path: path.name)
        loaded = [self._load_json(path, "event") for path in paths]
        if object_id is not None:
            loaded = [event for event in loaded if event["object_id"] == object_id]
        return loaded

    @contextmanager
    def _write_lock(self):
        with self._write_thread_lock:
            with self.lock_path.open("a+b") as lock_file:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _new_id(self, object_type: str) -> str:
        prefix = TYPE_PREFIXES[object_type]
        while True:
            date = datetime.now(timezone.utc).strftime("%Y%m%d")
            object_id = f"{prefix}-{date}-{uuid.uuid4().hex[:8]}"
            if not self._current_path(object_id).exists():
                return object_id

    @staticmethod
    def _validate_object_id(object_id: str) -> None:
        if not isinstance(object_id, str):
            raise ValueError("object ID must be a store-generated string")
        match = _ID_RE.fullmatch(object_id)
        if match is None:
            raise ValueError(f"invalid work-product object ID: {object_id!r}")
        try:
            datetime.strptime(match.group(2), "%Y%m%d")
        except ValueError as exc:
            raise ValueError(f"invalid work-product object ID date: {object_id!r}") from exc

    @staticmethod
    def _validate_revision(revision: int) -> None:
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise ValueError(f"revision must be a positive integer, got {revision!r}")

    def _current_path(self, object_id: str) -> Path:
        self._validate_object_id(object_id)
        return self.objects_dir / f"{object_id}.json"

    def _revision_path(self, object_id: str, revision: int) -> Path:
        self._validate_object_id(object_id)
        self._validate_revision(revision)
        return self.revisions_dir / object_id / f"{revision}.json"

    @staticmethod
    def _load_json(path: Path, kind: str) -> dict:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"invalid {kind} JSON structure in {path}: expected object")
        if kind == "event":
            required = {
                "sequence", "action", "object_id", "actor", "timestamp", "revision",
            }
            field_types = {
                "sequence": int,
                "action": str,
                "object_id": str,
                "actor": str,
                "timestamp": str,
                "revision": int,
            }
        else:
            required = {
                "id", "type", "title", "document", "revision", "status",
                "content_sha256", "history", "links", "fields", "supersedes",
            }
            field_types = {
                "id": str,
                "type": str,
                "title": str,
                "revision": int,
                "status": str,
                "content_sha256": str,
                "history": list,
                "links": list,
                "fields": dict,
                "supersedes": (dict, type(None)),
            }
        missing = sorted(required - data.keys())
        if missing:
            raise ValueError(
                f"invalid {kind} JSON structure in {path}: missing fields {missing}"
            )
        for field, expected_type in field_types.items():
            value = data[field]
            valid = type(value) is int if expected_type is int else isinstance(
                value, expected_type
            )
            if not valid:
                raise ValueError(
                    f"invalid {kind} JSON structure in {path}: "
                    f"field {field!r} has invalid type"
                )
        if data["revision"] < 1 or (kind == "event" and data["sequence"] < 1):
            raise ValueError(
                f"invalid {kind} JSON structure in {path}: non-positive sequence/revision"
            )
        return data

    def _next_event_sequence(self) -> int:
        sequences = [int(path.stem) for path in self.events_dir.glob("*.json")]
        return max(sequences, default=0) + 1

    @staticmethod
    def _write_json(path: Path, data: dict, overwrite: bool = True) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not overwrite and path.exists():
            raise FileExistsError(path)
        content = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            if not overwrite and path.exists():
                raise FileExistsError(path)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
