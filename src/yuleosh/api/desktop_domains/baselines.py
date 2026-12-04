# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Baseline handlers (SUP.8)."""

from __future__ import annotations

from typing import Any

from yuleosh.desktop import baseline, workspace

from yuleosh.api.desktop_common import _json, _query_one


def _dispatch_baselines(project_id: str, method: str, parts: list,
                        body: Any, query: dict) -> tuple:
    """Handle /projects/{id}/baselines[/diff|/{name}]."""
    try:
        workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    name = parts[0] if parts else ""
    data = body if isinstance(body, dict) else {}

    try:
        if not name:
            if method == "GET":
                return _json({"ok": True, "baselines": baseline.list_baselines(project_id)})
            if method == "POST":
                snap = baseline.public_baseline(baseline.create_baseline(project_id, data))
                return _json({"ok": True, "baseline": snap}, 201)
            return _json({"ok": False, "error": "Method not allowed"}, 405)

        if name == "diff":
            if method != "GET":
                return _json({"ok": False, "error": "Method not allowed"}, 405)
            from_name = _query_one(query, "from")
            to_name = _query_one(query, "to")
            if not from_name or not to_name:
                return _json({"ok": False, "error": "query params 'from' and 'to' are required"}, 400)
            diff = baseline.diff_baselines(project_id, from_name, to_name)
            return _json({"ok": True, "diff": diff})

        if method == "GET":
            return _json({
                "ok": True,
                "baseline": baseline.public_baseline(baseline.load_baseline(project_id, name)),
            })
        return _json({"ok": False, "error": "Method not allowed"}, 405)
    except FileNotFoundError as e:
        return _json({"ok": False, "error": str(e)}, 404)
    except baseline.BaselineConflict as e:
        return _json({"ok": False, "error": str(e)}, 409)
    except ValueError as e:
        return _json({"ok": False, "error": str(e)}, 400)
