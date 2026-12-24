# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Backend contract for revisioned engineering evidence.

``EvidenceBackend`` names the operations the work-product domain relies on.
``LocalBackend`` is the existing project-local implementation; a server
metadata backend must satisfy the same contract so the domain logic cannot
drift into two implementations.

The contract deliberately excludes storage-internal helpers (WAL, object
directories, projections).  Domain code that composes multi-object
transactions keeps using those helpers through ``LocalBackend`` until the
server backend lands.
"""

from __future__ import annotations

import os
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


class LocalBackend(WorkProductStore):
    """Project-local backend; behaviour and on-disk format are unchanged."""

    backend_name = "local"

    def __init__(self, project_dir: str | os.PathLike[str], read_only: bool = False):
        super().__init__(project_dir, read_only=read_only)
