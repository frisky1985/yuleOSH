# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Backend contract for revisioned engineering evidence.

``EvidenceBackend`` names the operations the work-product domain relies on.
``LocalBackend`` is the existing project-local implementation; a server
metadata backend must satisfy the same contract so the domain logic cannot
drift into two implementations.

The contract deliberately excludes storage-internal helpers (WAL, object
directories).  Lock-scoped operations below never take the lock themselves, so
the domain service stays identical across backends.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, ContextManager, Protocol, runtime_checkable

from yuleosh.evidence.workproduct_store import WorkProductStore


@runtime_checkable
class EvidenceBackend(Protocol):
    """Operations shared by every evidence backend."""

    def locked(self, recover: bool = False) -> ContextManager["EvidenceBackend"]:
        ...

    def verify_integrity(self) -> dict:
        ...

    def get(self, object_id: str, revision: int | None = None) -> dict:
        ...

    def list(self, object_type: str | None = None) -> list[dict]:
        ...

    def events(self, object_id: str | None = None) -> list[dict]:
        ...

    def create(self, object_type: str, data: dict[str, Any], actor: Any = "",
               *, object_id: str | None = None, status: str = "DRAFT",
               artifact_bytes: dict[str, bytes] | None = None,
               event_type: str = "created", details: dict | None = None,
               validator: Callable[[dict], Any] | None = None) -> dict:
        ...

    def update(self, object_id: str, data: dict[str, Any], expected_revision: int,
               actor: Any = "", *, event_type: str = "updated",
               validator: Callable[[dict], Any] | None = None) -> dict:
        ...

    def update_many(self, updates: list[dict[str, Any]], actor: Any = "",
                    validator: Callable[[dict], Any] | None = None) -> list[dict]:
        ...

    def transition(self, object_id: str, expected_revision: int, pointer: dict[str, Any],
                   actor: Any = "", *, event_type: str = "transition",
                   details: dict | None = None,
                   validator: Callable[[dict], Any] | None = None) -> dict:
        ...

    def read_raw(self, run_id: str, stream: str) -> bytes:
        ...

    def snapshot_files(self, baseline_id: str | None = None) -> dict[str, bytes]:
        ...

    # -- lock-scoped operations used by ``WorkProductService`` ---------------
    # These never acquire a lock themselves: callers hold ``locked()`` (or run
    # inside a validator), which is how cross-object checks stay atomic.

    def current(self, object_id: str) -> dict:
        ...

    def at_revision(self, object_id: str, revision: int) -> dict:
        ...

    def object_ids(self) -> list[str]:
        ...

    def read_events(self) -> list[dict]:
        ...

    def read_raw_unlocked(self, run_id: str, stream: str) -> bytes:
        ...

    def integrity(self) -> dict:
        ...

    def new_object(self, object_type: str, data: dict[str, Any], actor: Any,
                   object_id: str | None, status: str) -> dict:
        ...

    def commit_entries(self, entries: list[dict[str, Any]], actor: Any,
                       validator: Callable[[dict], Any] | None) -> list[dict]:
        ...

    def staging_dir(self, run_id: str) -> "Path":
        ...


class LocalBackend(WorkProductStore):
    """Project-local backend; behaviour and on-disk format are unchanged."""

    backend_name = "local"

    def __init__(self, project_dir: str | os.PathLike[str], read_only: bool = False):
        super().__init__(project_dir, read_only=read_only)

    def current(self, object_id: str) -> dict:
        return self._load_current_unlocked(object_id)

    def at_revision(self, object_id: str, revision: int) -> dict:
        return self._load_record_unlocked(object_id, revision)

    def object_ids(self) -> list[str]:
        return self._object_ids_unlocked()

    def read_events(self) -> list[dict]:
        return self._read_events_unlocked()

    def read_raw_unlocked(self, run_id: str, stream: str) -> bytes:
        return self._read_raw_unlocked(run_id, stream)

    def integrity(self) -> dict:
        return self._verify_integrity_unlocked()

    def new_object(self, object_type: str, data: dict[str, Any], actor: Any,
                   object_id: str | None, status: str) -> dict:
        return self._new_object(object_type, data, actor, object_id, status)

    def commit_entries(self, entries: list[dict[str, Any]], actor: Any,
                       validator: Callable[[dict], Any] | None) -> list[dict]:
        return self._run_transaction(entries, actor, validator)

    def staging_dir(self, run_id: str) -> Path:
        return self.root / "staging" / run_id
