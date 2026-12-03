#!/usr/bin/env python3

# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Governance aggregation API — mounted at /api/v1/governance/.

Read-only governance cockpit backend (Web UI 聚焦治理, 2026-12-03):
aggregates the on-disk run evidence (session.json + gate-summary.json +
the four output-contract reports) into a single run-centric view for
auditors / QA / reviewers.  No pipeline triggering, no rerun, no verdict
re-computation — the persisted ``session.gate_verdict`` is served as-is
(never inferred), keeping the UI a trust surface rather than an operator
console.

Endpoints:
    GET /api/v1/governance/runs            — run list (verdict + gate status)
    GET /api/v1/governance/runs/<run_id>   — full governance detail for one run

Session discovery, run-id traversal guards and tenant scoping reuse
:mod:`yuleosh.api.artifacts` helpers (single source of truth for the
``OSH_SESSIONS_DIR`` / ``<project>/.osh/sessions`` layout).
"""

import json
import logging
from pathlib import Path
from typing import Any, Optional

from . import json_ok, json_error
from .middleware import require_auth
from .artifacts import (
    _iter_sessions,
    _safe_run_id,
    _session_dir,
    _session_meta,
    _project_for_session,
)

log = logging.getLogger("api.governance")

# (contract key, report filename) — the P0/P1/P2 output contracts.
CONTRACT_REPORTS = (
    ("prd", "prd-contract-report.json"),
    ("architecture", "architecture-contract-report.json"),
    ("test-planning", "test-plan-contract-report.json"),
    ("final-report", "final-report-contract-report.json"),
)


def _load_json(path: Path) -> tuple[Optional[dict], bool]:
    """Read a JSON object file. Returns (data, degraded).

    Missing file -> (None, False); unreadable/corrupt/non-dict -> (None, True).
    A corrupt report must never take the whole aggregation down.
    """
    if not path.is_file():
        return None, False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        log.debug("Unreadable JSON %s — marked degraded", path)
        return None, True
    return (data, False) if isinstance(data, dict) else (None, True)


def _visible_to_user(meta: dict, user: dict) -> bool:
    """Tenant scoping: admin sees all; others only their own org.

    Legacy runs without org ownership (org_id absent/0/None) are admin-only,
    mirroring the evidence/artifact access rules.
    """
    if (user.get("role") or "") == "admin":
        return True
    org_id = meta.get("org_id")
    if org_id in (None, 0, "", "0"):
        return False
    user_org = user.get("org_id")
    return user_org not in (None, 0, "", "0") and str(org_id) == str(user_org)


def _verdict_of(meta: dict) -> dict:
    verdict = meta.get("gate_verdict")
    return verdict if isinstance(verdict, dict) else {}


def _run_summary(run_id: str, session_dir: Path, meta: dict) -> dict:
    verdict = _verdict_of(meta)
    errors = meta.get("errors")
    return {
        "run_id": run_id,
        "name": meta.get("name") or run_id,
        "status": meta.get("status", "unknown"),
        "project_dir": _project_for_session(session_dir),
        "spec_path": meta.get("spec_path") or "",
        "created_at": meta.get("created_at", ""),
        "updated_at": meta.get("updated_at", ""),
        "org_id": meta.get("org_id"),
        "mock_mode": bool(meta.get("mock_mode")),
        "outcome": verdict.get("outcome"),
        "worst_gate_status": verdict.get("worst_gate_status"),
        "errors_count": len(errors) if isinstance(errors, list) else 0,
        # session.json existed but was unreadable -> _session_meta gave {}.
        "degraded": not meta,
    }


def _runs_list(user: dict) -> tuple[dict, int]:
    runs = []
    for run_id, session_dir, meta in _iter_sessions():
        if not (session_dir / "session.json").is_file():
            continue  # not a run directory (stray folder) — skip silently
        if not _visible_to_user(meta, user):
            continue
        runs.append(_run_summary(run_id, session_dir, meta))
    runs.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
    payload = {"runs": runs, "count": len(runs), "note": None}
    if not runs:
        payload["note"] = "未发现任何运行记录（sessions 目录为空或不可见）"
    return json_ok(payload)


def _contract_report(session_dir: Path, key: str, filename: str) -> dict:
    data, degraded = _load_json(session_dir / filename)
    if data is None:
        return {
            "key": key, "file": filename, "available": False,
            "degraded": degraded,
        }
    issues = data.get("issues")
    issues = issues if isinstance(issues, list) else []
    blocking = [i for i in issues
                if isinstance(i, dict) and i.get("severity") == "blocking"]
    return {
        "key": key,
        "file": filename,
        "available": True,
        "degraded": False,
        "contract_version": data.get("contract_version"),
        "compliance": data.get("compliance"),
        "issues": issues,
        "issues_count": len(issues),
        "blocking_count": len(blocking),
        "patched_sections": data.get("patched_sections") or data.get("patch_rounds") or [],
    }


def _run_detail(run_id: str, user: dict) -> tuple[dict, int]:
    if not _safe_run_id(run_id):
        return json_error(f"非法 run_id: {run_id}", 400)
    session_dir = _session_dir(run_id)
    if session_dir is None:
        return json_error(f"run not found: {run_id}", 404)
    meta = _session_meta(session_dir)
    if not _visible_to_user(meta, user):
        # 404 (not 403): do not leak existence of other tenants' runs.
        return json_error(f"run not found: {run_id}", 404)

    warnings = []
    if not meta:
        warnings.append("session.json 缺失或不可读，运行概要信息不完整")

    gate_summary, gates_degraded = _load_json(session_dir / "gate-summary.json")
    if gates_degraded:
        warnings.append("gate-summary.json 不可读")
    gates = None
    if gate_summary is not None:
        gates = {
            "available": True,
            "gates": gate_summary.get("gates") or [],
            "worst_gate_status": gate_summary.get("worst_gate_status"),
            "not_run_gates": gate_summary.get("not_run_gates") or [],
            "stale_gates": gate_summary.get("stale_gates") or [],
            "artifact_index_count": gate_summary.get("artifact_index_count", 0),
        }
    else:
        gates = {"available": False, "degraded": gates_degraded}

    contracts = [
        _contract_report(session_dir, key, filename)
        for key, filename in CONTRACT_REPORTS
    ]

    steps = meta.get("steps")
    steps = steps if isinstance(steps, list) else []
    completed = sum(1 for s in steps
                    if isinstance(s, dict) and s.get("status") == "completed")

    errors = meta.get("errors")
    detail = _run_summary(run_id, session_dir, meta)
    detail.update({
        "verdict": meta.get("gate_verdict"),  # persisted verdict, served as-is
        "gates": gates,
        "contracts": contracts,
        "errors": errors if isinstance(errors, list) else [],
        "steps_total": len(steps),
        "steps_completed": completed,
        "warnings": warnings,
        "links": {
            "final_report_preview": (
                f"/api/v1/artifacts/preview?run={run_id}&file=final-report.md"
                if (session_dir / "final-report.md").is_file() else None
            ),
            "evidence_pack": f"/api/v1/artifacts/evidence-pack?run={run_id}",
        },
    })
    return json_ok(detail)


@require_auth
def handle_governance(method: str, path_tail: str, body: dict, query: dict,
                      handler: Any = None, **kwargs) -> Optional[tuple[dict, int]]:
    """Route /api/v1/governance/... requests.

    ``**kwargs`` absorbs the ``current_user`` injected by require_auth
    (user_id / org_id / email / role).
    """
    user = kwargs.get("current_user") or {}
    if method == "GET" and path_tail == "runs":
        return _runs_list(user)
    if method == "GET" and path_tail.startswith("runs/"):
        return _run_detail(path_tail[len("runs/"):], user)
    return json_error(f"Unknown governance sub-path or method: {method} {path_tail}", 404)
