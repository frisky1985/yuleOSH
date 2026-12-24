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


_BACKENDS: dict[tuple[str, str, str], object] = {}
_OBJECT_STORES: dict[str, object] = {}


def _object_store(root: str):
    store = _OBJECT_STORES.get(root)
    if store is None:
        from yuleosh.evidence.object_store import FileObjectStore

        store = FileObjectStore(root)
        _OBJECT_STORES[root] = store
    return store


def _service_for(project_id: str) -> WorkProductService:
    """PostgreSQL when a DSN is configured, else the server-local store."""
    dsn = os.environ.get("YULEOSH_EVIDENCE_DSN", "").strip()
    if dsn:
        from yuleosh.evidence.postgres_backend import PostgresBackend

        object_root = os.environ.get("YULEOSH_EVIDENCE_OBJECT_ROOT", "").strip()
        if object_root and not os.path.isabs(object_root):
            raise ValueError("YULEOSH_EVIDENCE_OBJECT_ROOT must be an absolute path")
        key = (dsn, project_id, object_root)
        store = _BACKENDS.get(key)
        if store is None:
            store = PostgresBackend(
                dsn, project_id,
                object_store=_object_store(object_root) if object_root else None,
            )
            _BACKENDS[key] = store
        return WorkProductService(
            server_project_dir(project_id), store=store, project_id=project_id,
        )
    return WorkProductService(server_project_dir(project_id), project_id=project_id)


def _signed_url_response(project_id: str, method: str, parts: list[str], body: dict,
                         query: dict) -> tuple | None:
    """``POST .../test-runs/<run>/signed-url`` — issue a short-lived capability URL."""
    if len(parts) != 3 or parts[0] != "test-runs" or parts[2] != "signed-url":
        return None
    if method != "POST":
        return json_error("Method not allowed", 405)
    secret = os.environ.get("YULEOSH_EVIDENCE_URL_SECRET", "").strip()
    if not secret:
        return json_error(
            "Signed artifact URLs are disabled: YULEOSH_EVIDENCE_URL_SECRET is not set", 503,
        )
    run_id = parts[1]
    data = body if isinstance(body, dict) else {}
    stream = str(data.get("stream") or _query_one(query, "stream") or "stdout")
    try:
        ttl = int(data.get("ttl_s") or 300)
    except (TypeError, ValueError):
        return json_error("ttl_s must be an integer", 400)
    if not 1 <= ttl <= 3600:
        return json_error("ttl_s must be between 1 and 3600", 400)

    service = _service_for(project_id)
    from yuleosh.evidence.workproduct_store import NotFoundError

    try:
        run = service.get(run_id)
    except NotFoundError:
        return json_error(f"TestRun not found: {run_id}", 404)
    if run.get("object_type") != "TestRun":
        return json_error(f"TestRun not found: {run_id}", 404)
    meta = (run.get("artifacts") or {}).get(stream)
    if not isinstance(meta, dict):
        return json_error(f"Unknown artifact stream: {stream}", 404)

    import time

    from yuleosh.evidence.object_store import build_artifact_url

    expires_at = int(time.time()) + ttl
    base = f"/api/v1/evidence-blob/{project_id}/{run_id}/{stream}"
    url = build_artifact_url(
        secret, base, project_id=project_id, object_id=run_id, stream=stream,
        sha256=meta["sha256"], ttl_seconds=ttl,
    )
    return ({
        "ok": True, "url": url, "expires_at": expires_at, "sha256": meta["sha256"],
        "size": meta.get("size"), "stream": stream,
    }, 200)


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

    signed = _signed_url_response(project_id, method, parts[1:], body, query)
    if signed is not None:
        return signed

    service = _service_for(project_id)
    from yuleosh.api.desktop_domains.workproducts import _dispatch_workproducts

    return _dispatch_workproducts(
        project_id, method, parts[1:], body, query, handler,
        service=service, user=user, access_check=False,
    )
