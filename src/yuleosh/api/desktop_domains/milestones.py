# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Milestone handlers (MAN.3 / P9)."""

from __future__ import annotations

from typing import Any

from yuleosh.desktop import project_mgmt, workspace

from yuleosh.api.desktop_common import _json


def _dispatch_milestones(project_id: str, method: str, parts: list, body: Any) -> tuple:
    """Handle /projects/{id}/milestones[/{ms_id}]."""
    try:
        workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    ms_id = parts[0] if parts else ""
    data = body if isinstance(body, dict) else {}

    try:
        if not ms_id:
            if method == "GET":
                return _json({"ok": True, "milestones": project_mgmt.list_milestones(project_id)})
            if method == "POST":
                return _json({"ok": True, "milestone": project_mgmt.add_milestone(project_id, data)}, 201)
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        if ms_id and (".." in ms_id or "/" in ms_id or "\\" in ms_id):
            return _json({"ok": False, "error": f"Invalid milestone id: {ms_id}"}, 400)
        if method in ("PUT", "PATCH", "POST"):
            return _json({
                "ok": True,
                "milestone": project_mgmt.update_milestone(project_id, ms_id, data),
            })
        return _json({"ok": False, "error": "Method not allowed"}, 405)
    except FileNotFoundError as e:
        return _json({"ok": False, "error": str(e)}, 404)
    except ValueError as e:
        return _json({"ok": False, "error": str(e)}, 400)
