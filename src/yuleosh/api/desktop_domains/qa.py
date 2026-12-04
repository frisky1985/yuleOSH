# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""QA audit handlers (SUP.1 / P7)."""

from __future__ import annotations

from typing import Any

from yuleosh.desktop import qa, workspace

from yuleosh.api.desktop_common import _json
from ._deps import (
    authorize_review_action as _authorize_review_action,
    desktop_user as _desktop_user,
)


def _dispatch_qa(project_id: str, method: str, parts: list, body: Any,
                 handler=None) -> tuple:
    """Handle /projects/{id}/qa[/{audit_id}[/findings[/{fid}/transition]]]."""
    try:
        workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    audit_id = parts[0] if parts else ""
    sub = parts[1] if len(parts) > 1 else ""
    fid = parts[2] if len(parts) > 2 else ""
    action = parts[3] if len(parts) > 3 else ""
    data = body if isinstance(body, dict) else {}

    try:
        if not audit_id:
            if method == "GET":
                return _json({"ok": True, "audits": qa.list_audits(project_id)})
            if method == "POST":
                return _json({"ok": True, "audit": qa.create_audit(project_id, data)}, 201)
            return _json({"ok": False, "error": "Method not allowed"}, 405)

        if audit_id == "export":
            if method == "GET":
                path = qa.export_report(project_id)
                return _json({"ok": True, "path": path})
            return _json({"ok": False, "error": "Method not allowed"}, 405)

        if audit_id and (".." in audit_id or "/" in audit_id or "\\" in audit_id):
            return _json({"ok": False, "error": f"Invalid audit id: {audit_id}"}, 400)

        if not sub:
            if method == "GET":
                return _json({"ok": True, "audit": qa.get_audit(project_id, audit_id)})
            return _json({"ok": False, "error": "Method not allowed"}, 405)

        if sub == "approve":
            if method == "POST":
                # 管理批准是质量结论的最终签批：需要可归责身份、角色门禁，
                # 并把签名绑定到当前审计内容（审计被改动后签名失效）。
                user = _desktop_user(handler)
                denied = _authorize_review_action(user, "approve", "QA 审计签批")
                if denied:
                    return denied
                payload = dict(data)
                payload["actor_id"] = str((user or {}).get("user_id") or "local")
                payload["signer_role"] = str((user or {}).get("role") or "admin")
                audit = qa.approve_audit(project_id, audit_id, payload)
                audit["signature"] = qa.signature_state(audit)
                return _json({"ok": True, "audit": audit})
            return _json({"ok": False, "error": "Method not allowed"}, 405)

        if sub == "findings":
            if not fid:
                if method == "POST":
                    return _json({
                        "ok": True, "finding": qa.add_finding(project_id, audit_id, data),
                    }, 201)
                return _json({"ok": False, "error": "Method not allowed"}, 405)
            if action == "transition" and method == "POST":
                return _json({
                    "ok": True,
                    "finding": qa.transition_finding(project_id, audit_id, fid, data),
                })
            return _json({"ok": False, "error": "Unknown findings action"}, 404)

        return _json({"ok": False, "error": f"Unknown qa action: {sub}"}, 404)
    except FileNotFoundError as e:
        return _json({"ok": False, "error": str(e)}, 404)
    except ValueError as e:
        return _json({"ok": False, "error": str(e)}, 400)
