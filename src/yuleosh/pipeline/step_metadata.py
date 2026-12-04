#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Pipeline step metadata: phase grouping + ASPICE process traceability.

Pure read-only metadata — does **not** affect pipeline execution, gate
aggregation, or evidence collection. It exists so the ``/pipeline/steps``
API can hand the UI a stable, honest view of the 104 execution steps:

* ``phase``   — groups the 25 gates into 8 navigable phases (UI IA).
* ``gate``    — which of the 25 orchestration gates owns the step.
* ``aspice_process`` — the ASPICE process area the step produces evidence
  for (traceability aid), or ``自定义`` for yuleOSH-specific checks.

Honesty contract
----------------
This mapping is a **traceability aid**, not a compliance claim. It does
**not** assert that any step achieves an official ASPICE Base Practice
or capability level. Steps whose gate is ``is_custom`` are yuleOSH
orchestration checks with no direct ASPICE BP counterpart, and are
labelled ``自定义`` so the UI never misrepresents them as standard
practice coverage.
"""

from __future__ import annotations

from yuleosh.pipeline.gates import GATES, gate_for_step

# ─── Phase manifest (ordered): 8 phases grouping the 25 gates ────────────
# Every gate id appears in exactly one phase; order is the V-model flow.
PHASES: list[dict] = [
    {"id": "sys", "name": "系统层", "order": 1,
     "gates": ["G0"]},
    {"id": "req-arch", "name": "需求与架构", "order": 2,
     "gates": ["G1", "G2"]},
    {"id": "impl", "name": "实现与方案评审", "order": 3,
     "gates": ["G3", "G4"]},
    {"id": "unit", "name": "测试规划与单元验证", "order": 4,
     "gates": ["G5", "G6"]},
    {"id": "integ", "name": "集成与安全门禁", "order": 5,
     "gates": ["G7", "G8", "G9"]},
    {"id": "qual", "name": "合格性与确认", "order": 6,
     "gates": ["G10", "G11"]},
    {"id": "mgmt-eng", "name": "管理与专项工程", "order": 7,
     "gates": ["G12", "G13", "G14", "G15", "G16", "G17", "G18"]},
    {"id": "sup-rel", "name": "支持过程与发布", "order": 8,
     "gates": ["G19", "G20", "G21", "G22", "G23", "G24"]},
]

# Gate → ASPICE process area + whether it is a yuleOSH-custom check.
# ``custom=True`` gates are orchestration/quality mechanisms that do not
# map 1:1 to an official ASPICE Base Practice; the UI must surface this.
GATE_ASPICE: dict[str, dict] = {
    "G0":  {"process": "SYS", "custom": False},
    "G1":  {"process": "SWE.1", "custom": False},
    "G2":  {"process": "SWE.2", "custom": False},
    "G3":  {"process": "SWE.3", "custom": False},
    # 外部 LLM 方案评审 — 咨询性门禁（advisory），不阻断合格性
    "G4":  {"process": "自定义", "custom": True},
    "G5":  {"process": "SWE.4", "custom": False},
    "G6":  {"process": "SWE.4", "custom": False},
    "G7":  {"process": "SWE.5", "custom": False},
    # 关键安全异常阻塞检查 — yuleOSH 确定性门禁
    "G8":  {"process": "自定义", "custom": True},
    # CM Gate：KG 一致性 + 仓库管理检查（部分映射 SUP.8，部分自定义）
    "G9":  {"process": "SUP.8 / 自定义", "custom": True},
    "G10": {"process": "SWE.6", "custom": False},
    "G11": {"process": "VAL.1", "custom": False},
    "G12": {"process": "MAN.6", "custom": False},
    "G13": {"process": "MAN.5", "custom": False},
    "G14": {"process": "ACQ.4", "custom": False},
    "G15": {"process": "REU.2", "custom": False},
    "G16": {"process": "PIM.3", "custom": False},
    "G17": {"process": "HWE", "custom": False},
    "G18": {"process": "MLE", "custom": False},
    "G19": {"process": "SUP", "custom": False},
    "G20": {"process": "MAN", "custom": False},
    "G21": {"process": "ACQ / SPL", "custom": False},
    "G22": {"process": "SUP", "custom": False},
    "G23": {"process": "PIM / REU", "custom": False},
    "G24": {"process": "SPL.2", "custom": False},
}

# Shown by the API + UI so the mapping is never read as a compliance claim.
DISCLAIMER = (
    "步骤→阶段/ASPICE 映射仅用于证据追溯与界面分组，不代表任何官方 ASPICE "
    "Base Practice 达标或能力等级评定；标记为「自定义」的门禁为 yuleOSH "
    "自有编排检查，无对应官方 Base Practice。"
)

# ─── Derived lookup tables ────────────────────────────────────────────────

_PHASE_BY_GATE: dict[str, dict] = {g: p for p in PHASES for g in p["gates"]}
_GATE_BY_ID: dict[str, dict] = {g["gate"]: g for g in GATES}


def phase_for_gate(gate_id: str) -> dict | None:
    """Return the phase manifest entry owning ``gate_id`` (or None)."""
    return _PHASE_BY_GATE.get(gate_id)


def step_metadata(step_key: str) -> dict:
    """Return phase/gate/ASPICE metadata for a single step key.

    Always returns a dict with stable keys; unknown steps degrade to an
    ``未映射`` / custom entry rather than raising, so the API is robust
    to registry drift.
    """
    gate = gate_for_step(step_key)
    if gate is None:
        return {
            "gate": None,
            "gate_name": None,
            "advisory": False,
            "phase": None,
            "phase_name": None,
            "phase_order": None,
            "aspice_process": "未映射",
            "is_custom": True,
        }
    gate_id = gate["gate"]
    phase = _PHASE_BY_GATE.get(gate_id, {})
    aspice = GATE_ASPICE.get(gate_id, {"process": "未映射", "custom": True})
    return {
        "gate": gate_id,
        "gate_name": gate.get("name"),
        "advisory": bool(gate.get("advisory")),
        "phase": phase.get("id"),
        "phase_name": phase.get("name"),
        "phase_order": phase.get("order"),
        "aspice_process": aspice["process"],
        "is_custom": bool(aspice["custom"]),
    }


def phase_manifest() -> list[dict]:
    """Return ordered phases with live gate + step counts and gate detail.

    Counts are computed from ``GATES`` at call time, so they always match
    the real registry (no stale hardcoded numbers).
    """
    out: list[dict] = []
    for phase in PHASES:
        gates = [_GATE_BY_ID[gid] for gid in phase["gates"] if gid in _GATE_BY_ID]
        step_count = sum(len(g["step_keys"]) for g in gates)
        out.append({
            "id": phase["id"],
            "name": phase["name"],
            "order": phase["order"],
            "gate_count": len(gates),
            "step_count": step_count,
            "gates": [
                {
                    "gate": g["gate"],
                    "name": g.get("name"),
                    "step_count": len(g["step_keys"]),
                    "advisory": bool(g.get("advisory")),
                    "aspice_process": GATE_ASPICE.get(g["gate"], {}).get("process"),
                }
                for g in gates
            ],
        })
    return out
