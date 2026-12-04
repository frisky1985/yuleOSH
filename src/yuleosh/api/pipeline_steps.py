# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Pipeline steps list endpoint — returns all defined pipeline steps.

Each step is enriched with read-only metadata (owning gate, phase, ASPICE
process trace) sourced from :mod:`yuleosh.pipeline.step_metadata`. The
existing ``index/key/agent/name`` fields are preserved for backward
compatibility; execution is unaffected.

``list_pipeline_steps()`` is the single source of truth for this payload so
both the legacy standalone handler (``handle_pipeline_steps``) and the live
HTTP route (``yuleosh.api.pipeline._list_pipeline_steps``) stay in sync.
"""

from . import json_ok


def list_pipeline_steps() -> dict:
    """Build the ``/api/v1/pipeline/steps`` response payload (envelope-free)."""
    from yuleosh.pipeline.step_handlers import PIPELINE_STEPS
    from yuleosh.pipeline.step_metadata import (
        DISCLAIMER,
        phase_manifest,
        step_metadata,
    )

    steps = []
    for idx, (step_key, agent, name, _handler) in enumerate(PIPELINE_STEPS, start=1):
        meta = step_metadata(step_key)
        steps.append({
            "index": idx,
            "key": step_key,
            "agent": agent,
            "name": name,
            "gate": meta["gate"],
            "gate_name": meta["gate_name"],
            "advisory": meta["advisory"],
            "phase": meta["phase"],
            "phase_name": meta["phase_name"],
            "phase_order": meta["phase_order"],
            "aspice_process": meta["aspice_process"],
            "is_custom": meta["is_custom"],
        })

    return {
        "steps": steps,
        "count": len(steps),
        "phases": phase_manifest(),
        "disclaimer": DISCLAIMER,
    }


def handle_pipeline_steps(method: str, **kwargs):
    """GET /api/v1/pipeline/steps — standalone envelope wrapper (tests/direct call)."""
    return json_ok(list_pipeline_steps())
