# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Document template handlers (P4)."""

from __future__ import annotations

from typing import Any

from yuleosh.desktop import templates, workspace

from yuleosh.api.desktop_common import _json


def _dispatch_templates(project_id: str, method: str, body: Any) -> tuple:
    """Handle /projects/{id}/templates (GET list / POST generate)."""
    try:
        workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    if method == "GET":
        return _json({"ok": True, "templates": templates.list_templates()})

    if method == "POST":
        data = body if isinstance(body, dict) else {}
        names = data.get("templates") or None
        overwrite = bool(data.get("overwrite", False))
        if names is not None and not isinstance(names, list):
            return _json({"ok": False, "error": "templates must be a list"}, 400)
        try:
            results = templates.generate_doc_templates(project_id, names, overwrite=overwrite)
        except ValueError as e:
            return _json({"ok": False, "error": str(e)}, 400)
        created = [r["path"] for r in results if r.get("created")]
        skipped = [r["path"] for r in results if not r.get("created") and not r.get("error")]
        return _json({
            "ok": True,
            "results": results,
            "created": created,
            "skipped": skipped,
        }, 201)

    return _json({"ok": False, "error": "Method not allowed"}, 405)
