# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Risk register handlers (MAN.3 / P9)."""

from __future__ import annotations

from typing import Any

from yuleosh.desktop import project_mgmt, workspace

from yuleosh.api.desktop_common import _json
from ._deps import (
    authorize_review_action as _authorize_review_action,
    desktop_user as _desktop_user,
)


def _dispatch_risks(project_id: str, method: str, parts: list, body: Any,
                    handler=None) -> tuple:
    """Handle /projects/{id}/risks[/{risk_id}[/transition]]."""
    try:
        workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    risk_id = parts[0] if parts else ""
    sub = parts[1] if len(parts) > 1 else ""
    data = body if isinstance(body, dict) else {}

    try:
        if not risk_id:
            if method == "GET":
                return _json({"ok": True, "risks": project_mgmt.list_risks(project_id)})
            if method == "POST":
                return _json({"ok": True, "risk": project_mgmt.create_risk(project_id, data)}, 201)
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        if risk_id and (".." in risk_id or "/" in risk_id or "\\" in risk_id):
            return _json({"ok": False, "error": f"Invalid risk id: {risk_id}"}, 400)
        if not sub:
            if method == "GET":
                return _json({"ok": True, "risk": project_mgmt.get_risk(project_id, risk_id)})
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        if sub == "transition" and method == "POST":
            # 风险关闭 = 管理验收，是审批链上的签批动作。
            if str(data.get("status") or "").strip().lower() == "closed":
                user = _desktop_user(handler)
                denied = _authorize_review_action(user, "approve", "风险验收签批")
                if denied:
                    return denied
                data = dict(data)
                data["actor_id"] = str((user or {}).get("user_id") or "local")
                data["signer_role"] = str((user or {}).get("role") or "admin")
            return _json({
                "ok": True, "risk": project_mgmt.transition_risk(project_id, risk_id, data),
            })
        return _json({"ok": False, "error": f"Unknown risks action: {sub}"}, 404)
    except FileNotFoundError as e:
        return _json({"ok": False, "error": str(e)}, 404)
    except ValueError as e:
        return _json({"ok": False, "error": str(e)}, 400)
