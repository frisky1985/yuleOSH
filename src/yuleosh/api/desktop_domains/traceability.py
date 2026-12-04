# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Traceability handlers (P3)."""

from __future__ import annotations

from typing import Any

from yuleosh.desktop import tracing, workspace

from yuleosh.api.desktop_common import _json, _query_one


def _dispatch_traceability(project_id: str, method: str, parts: list,
                           body: Any, query: dict) -> tuple:
    """Handle /projects/{id}/traceability[/refresh|/reverse]."""
    try:
        workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    action = parts[0] if parts else ""
    data = body if isinstance(body, dict) else {}
    raw_threshold = _query_one(query, "threshold") if query else ""
    try:
        threshold = float(raw_threshold) if raw_threshold else None
    except ValueError:
        return _json({"ok": False, "error": "threshold must be a number"}, 400)

    try:
        if not action:
            if method != "GET":
                return _json({"ok": False, "error": "Method not allowed"}, 405)
            matrix = tracing.load_matrix(project_id)
            if matrix is None:
                return _json({
                    "ok": False,
                    "error": "No traceability matrix. POST /traceability/refresh first.",
                }, 404)
            return _json({
                "ok": True,
                "summary": matrix.get("summary", {}),
                "requirements": matrix.get("requirements", []),
                "orphaned_test_files": matrix.get("orphaned_test_files", []),
                "baseline": matrix.get("baseline"),
                "generated": matrix.get("generated"),
                "gate": tracing.gate_verdict(matrix, threshold=threshold),
            })

        if action == "refresh" and method == "POST":
            result = tracing.refresh(project_id, data)
            return _json({
                "ok": True,
                "summary": result["matrix"]["summary"],
                "json": result["json"],
                "snapshot": result["snapshot"],
                "baseline": result["baseline"],
                "gate": tracing.gate_verdict(result["matrix"], threshold=threshold),
            }, 201)

        if action == "reverse" and method == "GET":
            file_path = _query_one(query, "file")
            if not file_path:
                return _json({"ok": False, "error": "query param 'file' is required"}, 400)
            return _json({"ok": True, **tracing.reverse_lookup(project_id, file_path)})

        return _json({"ok": False, "error": f"Unknown traceability action: {action}"}, 404)
    except FileNotFoundError as e:
        return _json({"ok": False, "error": str(e)}, 404)
    except ValueError as e:
        return _json({"ok": False, "error": str(e)}, 400)
