# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Compliance audit handlers (P5)."""

from __future__ import annotations

from typing import Any

from yuleosh.desktop import audit, templates, workspace

from yuleosh.api.desktop_common import _json


def _compliance_documents(project_id: str) -> list[dict]:
    """Status of the ASPICE evidence documents the checker looks for."""
    proj_dir = workspace._project_dir(project_id)
    docs = []
    for name, (filename, title, _gen) in templates.TEMPLATES.items():
        path = proj_dir / "docs" / filename
        docs.append({
            "name": name,
            "title": title,
            "path": f"docs/{filename}",
            "exists": path.is_file(),
        })
    return docs


def _dispatch_compliance(project_id: str, method: str, parts: list, body: Any) -> tuple:
    """Handle /projects/{id}/compliance[/run]."""
    try:
        workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    action = parts[0] if parts else ""

    if not action:
        if method != "GET":
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        summary = audit.get_latest_summary(project_id)
        if summary is None:
            # 查询成功但尚未审计：返回 200 空态，避免前端把「暂无结果」当成错误。
            return _json({
                "ok": True,
                "summary": None,
                "documents": _compliance_documents(project_id),
            })
        return _json({
            "ok": True,
            "summary": summary,
            "documents": _compliance_documents(project_id),
        })

    if action == "run":
        if method != "POST":
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        summary = audit.run_compliance_audit(project_id, body)
        return _json({
            "ok": summary["ok"],
            "summary": summary,
            "documents": _compliance_documents(project_id),
        }, 200)

    if action == "documents":
        if method != "GET":
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        docs = _compliance_documents(project_id)
        return _json({
            "ok": True,
            "documents": docs,
            "missing": [d["name"] for d in docs if not d["exists"]],
        })

    if action == "dashboard":
        if method != "GET":
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        from pathlib import Path as _Path
        dash = _Path(audit._reports_dir(project_id)) / "aspice-dashboard.html"
        if not dash.is_file():
            return _json({
                "ok": False,
                "error": "No dashboard yet. POST /compliance/run first.",
            }, 404)
        return _json({
            "ok": True,
            "path": str(dash),
            "html": dash.read_text(encoding="utf-8"),
        })

    return _json({"ok": False, "error": f"Unknown compliance action: {action}"}, 404)
