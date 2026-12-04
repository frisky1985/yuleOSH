# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Evidence chain verification (audit chain)."""

from __future__ import annotations

from yuleosh.desktop import tracing, workspace

from yuleosh.api.desktop_common import _json


def _dispatch_evidence_chain(project_id: str, method: str) -> tuple:
    """Validate the evidence chain against the project artifacts.

    The desktop matrix is regenerated first when missing so the chain always
    has a truth source to validate (``collect_chain`` reads
    ``.osh/evidence/traceability-matrix.json``).
    """
    if method != "GET":
        return _json({"ok": False, "error": "Method not allowed"}, 405)

    try:
        workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    try:
        if tracing.load_matrix(project_id) is None:
            tracing.refresh(project_id)
        from yuleosh.evidence.chain import collect_chain

        chain = collect_chain(str(workspace._project_dir(project_id)))
    except (ValueError, OSError) as e:
        return _json({"ok": False, "error": f"Evidence chain failed: {e}"}, 500)

    summary = chain.get("summary") or {}
    metrics = chain.get("metrics") or {}
    problems = chain.get("problems") or []
    v_model = chain.get("v_model") or {}
    return _json({
        "ok": True,
        "status": summary.get("status"),
        "summary": summary,
        "metrics": metrics,
        "generated_at": chain.get("generated_at"),
        "source": chain.get("source"),
        "problems": problems[:50],
        "problem_total": len(problems),
        "gates": chain.get("gates") or [],
        "v_model": {
            "pairs": len(v_model.get("pairs") or []),
            "required_pairs": v_model.get("required_pairs", 0),
            "required_passed": v_model.get("required_passed", 0),
        },
    })
