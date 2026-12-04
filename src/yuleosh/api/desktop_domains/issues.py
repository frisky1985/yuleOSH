# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Issue / problem-resolution handlers (SUP.9 / P8)."""

from __future__ import annotations

from typing import Any

from yuleosh.desktop import issues, workspace

from yuleosh.api.desktop_common import _json
from ._deps import (
    authorize_review_action as _authorize_review_action,
    desktop_user as _desktop_user,
)


def _dispatch_issues(project_id: str, method: str, parts: list, body: Any,
                     handler=None) -> tuple:
    """Handle /projects/{id}/issues[/{issue_id}[/transition]]."""
    try:
        workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    issue_id = parts[0] if parts else ""
    sub = parts[1] if len(parts) > 1 else ""
    data = body if isinstance(body, dict) else {}

    try:
        if not issue_id:
            if method == "GET":
                return _json({"ok": True, "issues": issues.list_issues(project_id)})
            if method == "POST":
                return _json({"ok": True, "issue": issues.create_issue(project_id, data)}, 201)
            return _json({"ok": False, "error": "Method not allowed"}, 405)

        if issue_id == "export":
            if method == "GET":
                path = issues.export_report(project_id)
                return _json({"ok": True, "path": path})
            return _json({"ok": False, "error": "Method not allowed"}, 405)

        if issue_id and (".." in issue_id or "/" in issue_id or "\\" in issue_id):
            return _json({"ok": False, "error": f"Invalid issue id: {issue_id}"}, 400)

        if not sub:
            if method == "GET":
                return _json({"ok": True, "issue": issues.get_issue(project_id, issue_id)})
            return _json({"ok": False, "error": "Method not allowed"}, 405)

        if sub == "transition" and method == "POST":
            # 问题验证是对修复结论的签批，需可归责身份与角色权限。
            if str(data.get("status") or "").strip().lower() == "verified":
                user = _desktop_user(handler)
                denied = _authorize_review_action(user, "approve", "问题验证签批")
                if denied:
                    return denied
                data = dict(data)
                data["actor_id"] = str((user or {}).get("user_id") or "local")
                data["signer_role"] = str((user or {}).get("role") or "admin")
            return _json({
                "ok": True, "issue": issues.transition(project_id, issue_id, data),
            })

        return _json({"ok": False, "error": f"Unknown issues action: {sub}"}, 404)
    except FileNotFoundError as e:
        return _json({"ok": False, "error": str(e)}, 404)
    except issues.InvalidTransition as e:
        return _json({"ok": False, "error": str(e)}, 409)
    except ValueError as e:
        return _json({"ok": False, "error": str(e)}, 400)
