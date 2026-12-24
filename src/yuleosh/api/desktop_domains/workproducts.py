# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Desktop API for governed engineering work products."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
from pathlib import Path
from typing import Any

from yuleosh.desktop import issues as issue_domain, workspace
from yuleosh.evidence.audit_pack import AuditPackError, create_audit_pack, verify_audit_pack
from yuleosh.evidence.acceptance_review import ReviewRecordError
from yuleosh.evidence.workproduct_ai import AIGenerationError, WorkProductAI
from yuleosh.evidence.workproduct_service import (
    InvalidTransition,
    TraceError,
    ValidationError,
    WorkProductService,
)
from yuleosh.evidence.workproduct_store import (
    IntegrityError,
    NotFoundError,
    RecoveryRequired,
    RevisionConflict,
)
from yuleosh.api.desktop_common import _json, _query_one
from ._deps import desktop_user as _desktop_user


def _actor(user: dict) -> dict:
    from yuleosh.rbac.model import get_role_from_user_info
    return {
        "user_id": str(user.get("user_id") or user.get("email") or user.get("sub") or ""),
        "email": str(user.get("email") or ""),
        "role": get_role_from_user_info(user),
        "attributable": True,
    }


def _deny(user: dict | None, resource: str, action: str) -> tuple | None:
    if not user or not str(user.get("user_id") or user.get("email") or user.get("sub") or ""):
        return _json({"ok": False, "error": "Authentication required"}, 401)
    if resource:
        from yuleosh.rbac.model import check_role
        if not check_role(user, resource, action):
            from yuleosh.audit.governance import record_denied
            record_denied(user, resource, action)
            return _json({"ok": False, "error": f"Permission denied: {resource}.{action}"}, 403)
    return None


def _baseline_deny(user: dict) -> tuple | None:
    from yuleosh.rbac.model import get_role_from_user_info
    if get_role_from_user_info(user) not in ("admin", "quality_manager"):
        return _json({"ok": False, "error": "Baseline freeze requires admin or quality_manager"}, 403)
    return None


def _sod_exemption_deny(user: dict) -> tuple | None:
    from yuleosh.rbac.model import get_role_from_user_info
    if get_role_from_user_info(user) != "admin":
        return _json({"ok": False, "error": "SoD exemption registration requires admin"}, 403)
    return None


def _service(project_id: str) -> WorkProductService:
    workspace._load_meta(project_id)
    return WorkProductService(workspace._project_dir(project_id), project_id=project_id)


def _editable(body: dict) -> dict:
    ignored = {
        "expected_revision", "actor", "actor_id", "created_by", "role", "object_type", "type",
    }
    return {k: v for k, v in body.items() if k not in ignored}


def _expected(body: dict) -> int:
    value = body.get("expected_revision")
    if value is None:
        raise ValidationError("expected_revision is required")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError("expected_revision must be an integer") from exc


def _pack_verify_path(project_id: str, raw: str) -> Path:
    project = workspace._project_dir(project_id).resolve()
    path = Path(raw)
    if not path.is_absolute():
        path = project / path
    path = path.resolve()
    try:
        path.relative_to(project)
    except ValueError as exc:
        raise ValidationError("audit pack path must stay inside the project") from exc
    return path


def _dispatch(project_id: str, method: str, parts: list[str], body: Any,
              query: dict, handler=None, *, service: WorkProductService | None = None,
              user: dict | None = None, access_check: bool = True) -> tuple:
    if user is None:
        user = _desktop_user(handler)
    denied = _deny(user, "", "")
    if denied:
        return denied
    if access_check:
        from yuleosh.api.desktop_domains._access import project_access_error
        access_error = project_access_error(project_id, user)
        if access_error:
            return _json({"ok": False, "error": access_error[0]}, access_error[1])
    actor = _actor(user)
    service = service or _service(project_id)
    data = body if isinstance(body, dict) else {}

    if not parts:
        if method == "GET":
            kind = _query_one(query, "type") or None
            values = service.list(kind)
            return _json({"ok": True, "workproducts": values, "objects": values, "total": len(values)})
        if method == "POST":
            denied = _deny(user, "code", "edit")
            if denied:
                return denied
            kind = str(data.get("object_type") or data.get("type") or data.get("kind") or "")
            if kind == "Defect":
                raise ValidationError("Use the defects endpoint so SUP.9 issue state is preserved")
            obj = service.create(kind, _editable(data), actor=actor)
            return _json({"ok": True, "workproduct": obj, "object": obj}, 201)
        return _json({"ok": False, "error": "Method not allowed"}, 405)

    head = parts[0]

    if head == "queue" and len(parts) == 1:
        if method != "GET":
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        return _json({"ok": True, **service.exception_queue()})

    if head == "aspice" and len(parts) == 1:
        if method != "GET":
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        return _json({"ok": True, **service.aspice_mapping()})

    if head == "notifications" and len(parts) == 1:
        if method != "GET":
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        return _json({"ok": True, **service.notifications(actor)})

    if head == "completion" and len(parts) == 1:
        if method != "GET":
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        raw_scope = _query_one(query, "member_ids") or ""
        member_ids = [item.strip() for item in raw_scope.split(",") if item.strip()]
        return _json({"ok": True, **service.completion_contract(member_ids)})

    if head == "acceptance-reviews" and len(parts) == 1:
        if method == "GET":
            return _json({"ok": True, "reviews": service.acceptance_reviews()})
        if method == "POST":
            # REQ-WP-205：独立评审记录属于审核材料，按 evidence.export 授权。
            denied = _deny(user, "evidence", "export")
            if denied:
                return denied
            archived = service.archive_acceptance_review(data, actor=actor)
            return _json({"ok": True, "review": archived}, 201)
        return _json({"ok": False, "error": "Method not allowed"}, 405)

    if head == "projections" and len(parts) == 1:
        if method == "GET":
            status = service.projection_status()
            return _json({"ok": True, "projection": status, **status})
        if method == "POST":
            denied = _deny(user, "code", "edit")
            if denied:
                return denied
            status = service.refresh_projections()
            return _json({"ok": True, "projection": status, **status})
        return _json({"ok": False, "error": "Method not allowed"}, 405)

    if head == "generate" and len(parts) == 1:
        if method != "POST":
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        denied = _deny(user, "code", "edit")
        if denied:
            return denied
        kind = str(data.get("object_type") or data.get("type") or "")
        if not kind and data.get("object_id"):
            kind = service.get(str(data["object_id"]))["object_type"]
        obj = asyncio.run(WorkProductAI(service).generate(kind, data, actor=actor))
        return _json({"ok": True, "workproduct": obj, "object": obj}, 200 if data.get("object_id") else 201)

    if head == "test-runs":
        if len(parts) == 2 and parts[1] == "execute":
            if method != "POST":
                return _json({"ok": False, "error": "Method not allowed"}, 405)
            denied = _deny(user, "test", "run")
            if denied:
                return denied
            run = service.execute_test(
                str(data.get("test_case_id") or ""), data.get("argv"),
                data.get("timeout_s", 60), actor=actor,
                expected_revision=data.get("expected_revision"),
                external_reports=data.get("external_reports"),
                execution_mode=data.get("execution_mode", "REAL"),
                test_level=data.get("test_level"), retry_of=data.get("retry_of"),
            )
            return _json({"ok": True, "test_run": run, "workproduct": run}, 201)
        if len(parts) == 3 and parts[2] == "raw":
            if method != "GET":
                return _json({"ok": False, "error": "Method not allowed"}, 405)
            stream = _query_one(query, "stream")
            raw = service.read_raw(parts[1], stream)
            return _json({
                "ok": True, "run_id": parts[1], "stream": stream,
                "data_base64": base64.b64encode(raw).decode("ascii"),
                "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw),
            })
        return _json({"ok": False, "error": "Unknown test-runs action"}, 404)

    if head == "baselines":
        if len(parts) == 2 and parts[1] == "diff":
            if method != "GET":
                return _json({"ok": False, "error": "Method not allowed"}, 405)
            diff = service.diff_baselines(_query_one(query, "from"), _query_one(query, "to"))
            return _json({"ok": True, "diff": diff, **diff})
        if len(parts) == 1:
            if method == "GET":
                values = service.list("Baseline")
                return _json({"ok": True, "baselines": values, "total": len(values)})
            if method == "POST":
                denied = _baseline_deny(user)
                if denied:
                    return denied
                baseline = service.freeze_baseline(
                    str(data.get("title") or data.get("name") or ""), data.get("member_ids"),
                    actor=actor, expected_revisions=data.get("expected_revisions"),
                )
                return _json({"ok": True, "baseline": baseline, "workproduct": baseline}, 201)
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        if len(parts) == 2:
            if method != "GET":
                return _json({"ok": False, "error": "Method not allowed"}, 405)
            baseline = service.get(parts[1])
            if baseline["object_type"] != "Baseline":
                raise NotFoundError("Baseline not found")
            return _json({"ok": True, "baseline": baseline})
        return _json({"ok": False, "error": "Unknown baselines action"}, 404)

    if head == "defects":
        if len(parts) == 1:
            if method == "GET":
                values = service.list("Defect")
                return _json({"ok": True, "defects": values, "total": len(values)})
            if method == "POST":
                denied = _deny(user, "code", "edit")
                if denied:
                    return denied
                defect = service.create_defect(data, actor=actor)
                return _json({"ok": True, "defect": defect, "workproduct": defect}, 201)
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        if len(parts) == 3 and parts[2] == "transition":
            if method != "POST":
                return _json({"ok": False, "error": "Method not allowed"}, 405)
            action = "approve" if str(data.get("status") or "").lower() in ("verified", "closed") else "edit"
            denied = _deny(user, "review" if action == "approve" else "code", action)
            if denied:
                return denied
            defect = service.transition_defect(parts[1], data, actor=actor)
            return _json({"ok": True, "defect": defect, "workproduct": defect})
        if len(parts) == 2 and method == "GET":
            defect = service.get(parts[1])
            if defect["object_type"] != "Defect":
                raise NotFoundError("Defect not found")
            return _json({"ok": True, "defect": defect})
        return _json({"ok": False, "error": "Unknown defects action"}, 404)

    if head == "audit-pack":
        if len(parts) == 1:
            if method != "POST":
                return _json({"ok": False, "error": "Method not allowed"}, 405)
            denied = _deny(user, "evidence", "export")
            if denied:
                return denied
            path = create_audit_pack(service, baseline_id=data.get("baseline_id"))
            raw = path.read_bytes()
            return _json({
                "ok": True, "path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
                "size": len(raw), "content_base64": base64.b64encode(raw).decode("ascii"),
            }, 201)
        if len(parts) == 2 and parts[1] == "verify":
            if method != "POST":
                return _json({"ok": False, "error": "Method not allowed"}, 405)
            denied = _deny(user, "evidence", "export")
            if denied:
                return denied
            if data.get("content_base64"):
                try:
                    source = base64.b64decode(data["content_base64"], validate=True)
                except Exception as exc:
                    raise ValidationError("Invalid audit pack base64") from exc
            else:
                source = _pack_verify_path(project_id, str(data.get("path") or ""))
            verification = verify_audit_pack(source)
            return _json({"ok": True, "verification": verification})
        return _json({"ok": False, "error": "Unknown audit-pack action"}, 404)

    object_id = head
    if len(parts) == 1:
        if method == "GET":
            obj = service.get(object_id)
            return _json({"ok": True, "workproduct": obj, "object": obj})
        if method == "PATCH":
            denied = _deny(user, "code", "edit")
            if denied:
                return denied
            obj = service.update(object_id, _editable(data), _expected(data), actor=actor)
            return _json({"ok": True, "workproduct": obj, "object": obj})
        if method == "DELETE":
            denied = _deny(user, "code", "edit")
            if denied:
                return denied
            obj = service.withdraw_draft(object_id, str(data.get("reason") or ""), actor=actor)
            return _json({"ok": True, "workproduct": obj, "object": obj})
        return _json({"ok": False, "error": "Method not allowed"}, 405)

    action = parts[1]
    if len(parts) == 2 and action == "sod-exemption":
        if method == "GET":
            return _json({"ok": True, "exemptions": service.sod_exemptions(object_id)})
        if method != "POST":
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        denied = _sod_exemption_deny(user)
        if denied:
            return denied
        exemption = service.register_sod_exemption(
            object_id, _expected(data), str(data.get("author_id") or ""),
            str(data.get("reason") or ""), str(data.get("expires_at") or ""), actor=actor,
        )
        return _json({"ok": True, "exemption": exemption}, 201)

    if len(parts) == 3 and action == "impact" and parts[2] == "exclusions":
        if method != "POST":
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        denied = _deny(user, "review", "approve")
        if denied:
            return denied
        exclusion = service.exclude_impact(
            object_id, str(data.get("target_id") or ""), str(data.get("reason") or ""),
            _expected(data), actor=actor,
        )
        return _json({"ok": True, "exclusion": exclusion}, 201)

    if len(parts) == 2 and action in ("events", "trace", "impact"):
        if method != "GET":
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        if action == "events":
            return _json({"ok": True, "events": service.events(object_id)})
        return _json({"ok": True, **getattr(service, action)(object_id)})

    if len(parts) == 2 and action in ("machine-check", "submit", "review"):
        if method != "POST":
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        if action == "review":
            denied = _deny(user, "review", "reject" if str(data.get("decision") or data.get("status") or "").upper() == "REJECTED" else "approve")
        else:
            denied = _deny(user, "code", "edit")
        if denied:
            return denied
        if action == "machine-check":
            obj = service.machine_check(object_id, _expected(data), actor=actor)
        elif action == "submit":
            obj = service.submit(object_id, _expected(data), actor=actor)
        else:
            obj = service.review(
                object_id, _expected(data), str(data.get("decision") or data.get("status") or ""),
                str(data.get("comment") or ""), actor=actor,
            )
        return _json({"ok": True, "workproduct": obj, "object": obj})

    if action == "trace" and len(parts) in (2, 3) and method in ("POST", "DELETE"):
        denied = _deny(user, "code", "edit")
        if denied:
            return denied
        target_id = parts[2] if len(parts) == 3 else str(data.get("target_id") or "")
        if not target_id:
            raise ValidationError("target_id is required")
        if method == "POST":
            source, target = service.link(
                object_id, target_id, _expected(data), actor=actor,
                target_expected_revision=data.get("target_expected_revision"),
            )
        else:
            source, target = service.unlink(object_id, target_id, _expected(data), actor=actor)
        return _json({"ok": True, "source": source, "target": target})

    return _json({"ok": False, "error": "Unknown workproducts action"}, 404)


def _dispatch_workproducts(project_id: str, method: str, parts: list[str], body: Any,
                           query: dict, handler=None, *,
                           service: WorkProductService | None = None,
                           user: dict | None = None,
                           access_check: bool = True) -> tuple:
    try:
        return _dispatch(project_id, method, parts, body, query, handler,
                         service=service, user=user, access_check=access_check)
    except FileNotFoundError as exc:
        return _json({"ok": False, "error": str(exc)}, 404)
    except (RevisionConflict, InvalidTransition, issue_domain.InvalidTransition, IntegrityError, RecoveryRequired) as exc:
        return _json({"ok": False, "error": str(exc)}, 409)
    except PermissionError as exc:
        return _json({"ok": False, "error": str(exc)}, 403)
    except (ValidationError, TraceError, AIGenerationError, AuditPackError, ReviewRecordError, ValueError) as exc:
        return _json({"ok": False, "error": str(exc)}, 400)
