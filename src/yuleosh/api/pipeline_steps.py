# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Pipeline steps list endpoint — returns all defined pipeline steps."""

from . import json_ok


def handle_pipeline_steps(method: str, **kwargs):
    """GET /api/v1/pipeline/steps — return all pipeline step definitions.

    除执行用的 ``index/key/agent/name`` 外，额外返回**展示用**的
    ``phase`` / ``aspice`` 与阶段清单 ``phases``（见 ``step_phases``）。
    这些字段不参与编排，前端只用来做 V 模型 / ASPICE 分组。
    """
    from yuleosh.pipeline.step_handlers import PIPELINE_STEPS
    from yuleosh.pipeline.step_phases import PHASES, step_phase_meta

    steps = []
    for idx, (step_key, agent, name, _handler) in enumerate(PIPELINE_STEPS, start=1):
        steps.append({
            "index": idx,
            "key": step_key,
            "agent": agent,
            "name": name,
            **step_phase_meta(step_key),
        })

    return json_ok({
        "steps": steps,
        "count": len(steps),
        "phases": PHASES,
    })
