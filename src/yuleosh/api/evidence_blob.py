# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Signed, session-less download of a single evidence artifact.

The capability URL binds project, object, stream, digest and expiry.  No
session is accepted here: an invalid, expired or tampered signature fails
closed, and the served bytes are re-hashed against the signed digest.
"""

from __future__ import annotations

import base64
import os
from urllib.parse import urlencode

from yuleosh.api import json_error

_CONTENT_TYPES = {
    "stdout": "text/plain; charset=utf-8",
    "stderr": "text/plain; charset=utf-8",
    "execution": "application/json; charset=utf-8",
}


def _query_one(query: dict, key: str) -> str:
    value = (query or {}).get(key)
    if isinstance(value, list):
        return str(value[0]) if value else ""
    return str(value or "")


def resolve_signed_artifact(project_id: str, object_id: str, stream: str,
                            query: dict, *, now: float | None = None) -> tuple[bytes, dict]:
    """Verify the signed URL and return ``(bytes, response headers)``."""
    from yuleosh.evidence.object_store import SignatureError, verify_artifact_url
    from yuleosh.evidence.workproduct_store import NotFoundError

    secret = os.environ.get("YULEOSH_EVIDENCE_URL_SECRET", "").strip()
    if not secret:
        raise SignatureError("signed artifact URLs are disabled: no signing secret configured")
    sha256 = _query_one(query, "sha256")
    if not sha256:
        raise SignatureError("signed URL is missing sha256")

    from yuleosh.api.evidence_workproducts import _service_for

    service = _service_for(project_id)
    try:
        run = service.get(object_id)
    except NotFoundError as exc:
        raise NotFoundError(f"artifact not found: {object_id}/{stream}") from exc
    if run.get("object_type") != "TestRun":
        raise NotFoundError(f"artifact not found: {object_id}/{stream}")
    meta = (run.get("artifacts") or {}).get(stream)
    if not isinstance(meta, dict):
        raise NotFoundError(f"artifact not found: {object_id}/{stream}")
    if meta.get("sha256") != sha256:
        raise SignatureError("artifact digest does not match the signed URL")

    token = urlencode({
        "expires": _query_one(query, "expires"),
        "sig": _query_one(query, "sig"),
    })
    verify_artifact_url(
        secret, f"/api/v1/evidence-blob/x?{token}",
        project_id=project_id, object_id=object_id, stream=stream, sha256=sha256, now=now,
    )

    raw = service.read_raw(object_id, stream)
    return raw, {
        "Content-Type": _CONTENT_TYPES.get(stream, "application/octet-stream"),
        "Content-Length": str(len(raw)),
        "X-Evidence-SHA256": sha256,
        "Cache-Control": "private, max-age=0, no-store",
    }


def handle_evidence_blob(method: str, path_tail: str, body: dict, query: dict,
                         handler=None) -> tuple:
    """``GET /api/v1/evidence-blob/<project>/<object>/<stream>`` without a session."""
    if method != "GET":
        return json_error("Method not allowed", 405)
    parts = [part for part in str(path_tail or "").split("/") if part]
    if len(parts) != 3:
        return json_error("Unknown artifact request", 404)
    project_id, object_id, stream = parts
    if not project_id or any(c not in "-_" and not c.isalnum() for c in project_id):
        return json_error("A valid project_id is required", 400)

    from yuleosh.evidence.object_store import SignatureError
    from yuleosh.evidence.workproduct_store import IntegrityError, NotFoundError

    try:
        raw, headers = resolve_signed_artifact(project_id, object_id, stream, query)
    except SignatureError as exc:
        return json_error(str(exc), 403)
    except NotFoundError:
        return json_error("Artifact not found", 404)
    except (IntegrityError, ValueError):
        return json_error("Artifact unavailable", 409)

    if handler is None:
        return ({
            "ok": True, "sha256": headers["X-Evidence-SHA256"], "size": len(raw),
            "content_base64": base64.b64encode(raw).decode("ascii"),
        }, 200)
    handler.send_response(200)
    for name, value in headers.items():
        handler.send_header(name, value)
    handler.end_headers()
    handler.wfile.write(raw)
    return None
