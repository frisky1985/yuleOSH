# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""G1/G2 baseline sign-off handlers (AUD-ASPICE-001 NC-09)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from yuleosh.desktop import workspace
from yuleosh.evidence import signoff

from yuleosh.api.desktop_common import _json
from ._deps import (
    authorize_review_action as _authorize_review_action,
    desktop_user as _desktop_user,
    review_actor as _review_actor,
)

log = logging.getLogger("yuleosh.api.signoffs")

# 基线放行必须由具名责任人电子签批（evidence/signoff.py），agent 只有否决权。
# 桌面端复用同一签批实现：验签结果 / 签批历史 / agent 预审建议在此暴露。

_SIGNOFF_SUGGESTED = {
    "G1": ("requirements/requirements.md",),
    "G2": ("design/design.md", "design/architecture.md"),
}


def _suggested_signoff_artifact(proj_dir: Path, gate: str) -> str:
    for rel in _SIGNOFF_SUGGESTED.get(gate, ()):
        if (proj_dir / rel).is_file():
            return rel
    if gate == "G2":
        design_dir = proj_dir / "design"
        if design_dir.is_dir():
            for f in sorted(design_dir.rglob("*")):
                if f.is_file():
                    return f.relative_to(proj_dir).as_posix()
    return _SIGNOFF_SUGGESTED.get(gate, ("",))[0]


def _signoff_gate_view(project_id: str, gate: str) -> dict:
    proj_dir = workspace._project_dir(project_id)
    status = signoff.verify_gate(proj_dir, gate)
    recommendation = None
    rec_path = signoff.latest_recommendation(proj_dir, gate)
    if rec_path:
        try:
            rec = signoff.load_recommendation(rec_path)
            recommendation = {
                "path": str(rec_path),
                "verdict": rec.get("verdict", ""),
                "generated_by": rec.get("generated_by", ""),
                "blocking_items": rec.get("blocking_items", []),
                "generated_at": rec.get("generated_at", ""),
            }
        except ValueError:
            recommendation = None
    return {
        **status,
        "history": signoff.history(proj_dir, gate)[-10:],
        "recommendation": recommendation,
        "suggested_artifact": _suggested_signoff_artifact(proj_dir, gate),
    }


def _signoff_report(project_id: str) -> dict:
    from yuleosh.project_meta import ProjectMeta

    proj_dir = workspace._project_dir(project_id)
    try:
        required = ProjectMeta.load(proj_dir).requires_signoff
    except Exception:  # noqa: BLE001 — 元数据缺失不影响只读展示
        required = False
    return {
        "required": required,
        "gates": {g: _signoff_gate_view(project_id, g) for g in signoff.REQUIRED_GATES},
    }


def _dispatch_signoffs(project_id: str, method: str, parts: list, body: Any,
                       handler=None) -> tuple:
    """Handle /projects/{id}/signoffs[/{gate}]."""
    try:
        workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    data = body if isinstance(body, dict) else {}
    gate = (parts[0] if parts else "").upper()

    try:
        if not gate:
            if method != "GET":
                return _json({"ok": False, "error": "Method not allowed"}, 405)
            return _json({"ok": True, **_signoff_report(project_id)})

        if gate not in signoff.REQUIRED_GATES:
            return _json({
                "ok": False,
                "error": f"gate 必须是 {list(signoff.REQUIRED_GATES)} 之一",
            }, 400)

        if method == "GET":
            return _json({"ok": True, "gate": gate,
                          **_signoff_gate_view(project_id, gate)})

        if method != "POST":
            return _json({"ok": False, "error": "Method not allowed"}, 405)

        # 签批 = 放行动作：可归责身份 + 角色门禁。
        user = _desktop_user(handler)
        decision = str(data.get("decision") or "approved").strip().lower()
        action = "reject" if decision == "rejected" else "approve"
        denied = _authorize_review_action(user, action, "基线签批")
        if denied:
            return denied

        # ADR-003 P2：存在未裁决的评审结论冲突时阻断放行（驳回不受阻）。
        if action == "approve":
            try:
                from yuleosh.workspace.manager import open_conflicts_for_project
                conflicts = open_conflicts_for_project(project_id)
            except Exception as e:  # noqa: BLE001 — 冲突检查失败不应让签批 500
                log.warning("conflict check failed (non-fatal): %s", e)
                conflicts = []
            if conflicts:
                return _json({
                    "ok": False,
                    "error": "open_conflicts",
                    "conflicts": conflicts,
                }, 409)

        artifact = str(data.get("artifact") or "").strip()
        if not artifact:
            return _json({"ok": False, "error": "artifact is required"}, 400)
        proj_dir = workspace._project_dir(project_id).resolve()
        target = (proj_dir / artifact).resolve()
        if not target.is_relative_to(proj_dir):
            return _json({"ok": False, "error": "artifact 必须位于工程目录内"}, 400)
        if not target.is_file():
            return _json({"ok": False, "error": f"产物不存在: {artifact}"}, 400)

        reviewer = _review_actor(user)
        role = str((user or {}).get("role") or "reviewer")
        record = signoff.record_signoff(
            proj_dir, gate, target, reviewer=reviewer, role=role,
            decision=decision,
            comment=str(data.get("comment") or ""),
            tag=bool(data.get("tag", True)),
            based_on_recommendation=data.get("based_on_recommendation") or None,
            override_reason=str(data.get("override_reason") or ""),
        )
        return _json({
            "ok": True,
            "record": record,
            "status": signoff.verify_gate(proj_dir, gate),
        }, 201)
    except ValueError as e:
        return _json({"ok": False, "error": str(e)}, 400)
