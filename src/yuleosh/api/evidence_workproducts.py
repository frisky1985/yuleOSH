# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Server-side work-product API.

The request surface is the desktop dispatcher itself; only project resolution,
access control and the service root differ.  There is intentionally no second
implementation of the work-product contract.
"""

from __future__ import annotations

import os
from pathlib import Path

from yuleosh.api import json_error
from yuleosh.evidence.workproduct_service import WorkProductService


def _query_one(query: dict, key: str) -> str:
    value = (query or {}).get(key)
    if isinstance(value, list):
        return str(value[0]) if value else ""
    return str(value or "")


def server_project_dir(project_id: str) -> Path:
    """Server-managed project root (same ``.osh/workproducts`` layout)."""
    from yuleosh.api import OSH_HOME, resolve_osh_home

    return Path(resolve_osh_home(OSH_HOME)) / "projects" / project_id


_BACKENDS: dict[tuple[str, str], object] = {}


def _service_for(project_id: str) -> WorkProductService:
    """PostgreSQL when a DSN is configured, else the server-local store."""
    dsn = os.environ.get("YULEOSH_EVIDENCE_DSN", "").strip()
    if dsn:
        from yuleosh.evidence.postgres_backend import PostgresBackend

        key = (dsn, project_id)
        store = _BACKENDS.get(key)
        if store is None:
            store = PostgresBackend(dsn, project_id)
            _BACKENDS[key] = store
        return WorkProductService(
            server_project_dir(project_id), store=store, project_id=project_id,
        )
    return WorkProductService(server_project_dir(project_id), project_id=project_id)


def _valid_project_id(raw: str) -> bool:
    return bool(raw) and all(c.isalnum() or c in "-_" for c in raw)


def handle_evidence_workproducts(method: str, path_tail: str, body: dict, query: dict,
                                 handler=None, **kwargs) -> tuple:
    """Dispatch ``/api/v1/evidence/workproducts/<project_id>/...``.

    Only reachable through the already-authenticated ``handle_evidence`` route;
    ``current_user`` is injected there.
    """
    user = kwargs.get("current_user") or {}
    parts = [part for part in str(path_tail or "").split("/") if part]
    project_id = parts[0] if parts else _query_one(query, "project_id")
    if not _valid_project_id(project_id):
        return json_error("A valid project_id is required", 400)

    from yuleosh.store import Store

    project = Store().get_project(project_id)
    if project is None:
        return json_error(f"Project not found: {project_id}", 404)

    from yuleosh.api.desktop_domains._access import access_error_for_meta

    access_error = access_error_for_meta(
        {"org_id": project.get("org_id"), "owner": project.get("owner")}, user,
    )
    if access_error:
        return json_error(access_error[0], access_error[1])

    service = _service_for(project_id)
    from yuleosh.api.desktop_domains.workproducts import _dispatch_workproducts

    return _dispatch_workproducts(
        project_id, method, parts[1:], body, query, handler,
        service=service, user=user, access_check=False,
    )
