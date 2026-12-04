# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Change-request handlers (SUP.10)."""

from __future__ import annotations

from typing import Any

from yuleosh.desktop import change_control, workspace

from yuleosh.api.desktop_common import _json
from ._deps import (
    authorize_review_action as _authorize_review_action,
    desktop_user as _desktop_user,
)


def _dispatch_change_requests(project_id: str, method: str, parts: list, body: Any,
                              handler=None) -> tuple:
    """Handle /projects/{id}/change-requests[/{cr_id}[/{action}]]."""
    try:
        workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    cr_id = parts[0] if parts else ""
    action = parts[1] if len(parts) > 1 else ""
    data = body if isinstance(body, dict) else {}

    if cr_id and (".." in cr_id or "/" in cr_id or "\\" in cr_id):
        return _json({"ok": False, "error": f"Invalid change request id: {cr_id}"}, 400)

    try:
        if not cr_id:
            if method == "GET":
                items = change_control.list_change_requests(project_id)
                for item in items:
                    item["signature"] = change_control.cr_signature_state(item)
                return _json({"ok": True, "change_requests": items})
            if method == "POST":
                cr = change_control.create_change_request(project_id, data)
                return _json({"ok": True, "change_request": cr}, 201)
            return _json({"ok": False, "error": "Method not allowed"}, 405)

        if not action:
            if method == "GET":
                cr = change_control.load_change_request(project_id, cr_id)
                cr["signature"] = change_control.cr_signature_state(cr)
                return _json({"ok": True, "change_request": cr})
            return _json({"ok": False, "error": "Method not allowed"}, 405)

        if action == "analyze" and method == "POST":
            impact = change_control.analyze_impact(project_id, cr_id, data)
            cr = change_control.load_change_request(project_id, cr_id)
            cr["signature"] = change_control.cr_signature_state(cr)
            return _json({"ok": True, "impact": impact, "change_request": cr})

        if action == "transition" and method == "POST":
            target = str(data.get("status") or "").strip().lower()
            # 批准/拒绝 = 变更请求签批，需可归责身份与角色权限。
            if target in ("approved", "rejected"):
                user = _desktop_user(handler)
                denied = _authorize_review_action(
                    user, "approve" if target == "approved" else "reject",
                    "变更请求签批",
                )
                if denied:
                    return denied
                data = dict(data)
                data["actor_id"] = str((user or {}).get("user_id") or "local")
                data["signer_role"] = str((user or {}).get("role") or "admin")
            cr = change_control.transition(project_id, cr_id, data)
            cr["signature"] = change_control.cr_signature_state(cr)
            return _json({"ok": True, "change_request": cr})

        return _json({"ok": False, "error": f"Unknown change-request action: {action}"}, 404)
    except FileNotFoundError as e:
        return _json({"ok": False, "error": str(e)}, 404)
    except change_control.InvalidTransition as e:
        return _json({"ok": False, "error": str(e)}, 409)
    except ValueError as e:
        return _json({"ok": False, "error": str(e)}, 400)
