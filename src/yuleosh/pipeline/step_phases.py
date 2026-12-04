# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Pipeline step → V 模型 / ASPICE 阶段映射（纯展示元数据）。

这里只回答"某个 step 在界面上归到哪个阶段"，不参与编排、顺序、checkpoint、
重跑与证据包生成。把它放在 ``PIPELINE_STEPS`` 旁边，是为了让注册表同时成为
执行与展示的唯一事实来源，避免前端再维护一份会漂移的步骤清单。
"""

from __future__ import annotations

import re

# ── 展示阶段（顺序即界面顺序）──────────────────────────────────────────────
# branch: left=V 左半（需求/设计）、bottom=单元验证、right=右半（集成/确认）、
#         support=管理与支持过程（默认折叠）
PHASES: list[dict[str, str]] = [
    {"id": "sys", "name": "系统需求与架构", "aspice": "SYS.1–SYS.5", "branch": "left"},
    {"id": "swe1", "name": "软件需求分析", "aspice": "SWE.1", "branch": "left"},
    {"id": "swe2", "name": "软件架构设计", "aspice": "SWE.2", "branch": "left"},
    {"id": "swe3", "name": "详细设计与实现", "aspice": "SWE.3", "branch": "left"},
    {"id": "swe4", "name": "单元验证", "aspice": "SWE.4", "branch": "bottom"},
    {"id": "swe5", "name": "集成验证", "aspice": "SWE.5", "branch": "right"},
    {"id": "swe6", "name": "合格性测试", "aspice": "SWE.6", "branch": "right"},
    {"id": "val", "name": "产品确认", "aspice": "VAL.1", "branch": "right"},
    {"id": "release", "name": "发布与报告", "aspice": "SPL.2", "branch": "right"},
    {
        "id": "support",
        "name": "管理与支持过程",
        "aspice": "MAN / SUP / ACQ / REU / PIM / HWE / MLE",
        "branch": "support",
    },
]
PHASE_IDS = {p["id"] for p in PHASES}

# ── 核心研发链：step key → ASPICE 过程域 ───────────────────────────────────
# 支撑过程（sup/man/acq/spl/reu/pim/hwe/mle）由 key 前缀自动推导，无需逐条列出。
_CORE_ASPICE: dict[str, str] = {
    "sys-requirements": "SYS.1",
    "sys-architecture": "SYS.2",
    "sys-verification": "SYS.3",
    "sys-integration": "SYS.4",
    "sys-validation": "SYS.5",
    "sys-req-review": "SYS.2",
    "spec-check": "SWE.1",
    "super-analysis": "SWE.1",
    "prd": "SWE.1",
    "prd-review": "SWE.1",
    "architecture": "SWE.2",
    "arch-review": "SWE.2",
    "development": "SWE.3",
    "development-review": "SWE.3",
    "codegen-deploy": "SWE.3",
    "internal-code-review": "SWE.3",
    "claude-review": "SWE.3",
    "test-planning": "SWE.4",
    "test-case-gen": "SWE.4",
    "test-codegen": "SWE.4",
    "verify-loop": "SWE.4",
    "c-unit-test": "SWE.4",
    "code-review": "SWE.5",
    "misra-review": "SWE.5",
    "integration-test": "SWE.5",
    "qemu-verify": "SWE.5",
    "coverage-review": "SWE.5",
    "review-critical-safety": "SWE.5",
    "fault-injection": "SWE.5",
    "test-qualification": "SWE.6",
    "val-validation": "VAL.1",
    "val-review": "VAL.1",
    "measurement": "MAN.6",
    "measurement-review": "MAN.6",
    "risk-assessment": "MAN.5",
    "risk-review": "MAN.5",
    "merge-gate": "SUP.8",
    "spl2-release": "SPL.2",
    "spl2-review": "SPL.2",
    "final-report": "SPL.2",
}

# 支撑过程前缀 → ASPICE 过程组（key 形如 sup10-change / hwe2-review）
_SUPPORT_PREFIXES = ("sup", "man", "acq", "spl", "reu", "pim", "hwe", "mle")
_SUPPORT_KEY_RE = re.compile(r"^([a-z]+)(\d+)-")

# ASPICE 过程域 → 展示阶段
_ASPICE_TO_PHASE: dict[str, str] = {
    "SYS": "sys",
    "SWE.1": "swe1",
    "SWE.2": "swe2",
    "SWE.3": "swe3",
    "SWE.4": "swe4",
    "SWE.5": "swe5",
    "SWE.6": "swe6",
    "VAL": "val",
    "SPL.2": "release",
}


def aspice_for(step_key: str) -> str:
    """返回 step 对应的 ASPICE 过程域（未知 key 返回 ``""``）。"""
    if step_key in _CORE_ASPICE:
        return _CORE_ASPICE[step_key]
    m = _SUPPORT_KEY_RE.match(step_key)
    if m and m.group(1) in _SUPPORT_PREFIXES:
        return f"{m.group(1).upper()}.{m.group(2)}"
    return ""


def phase_for(step_key: str) -> str:
    """返回 step 的展示阶段 id；未识别的一律归入 ``support``。"""
    aspice = aspice_for(step_key)
    family = aspice.split(".")[0]
    return _ASPICE_TO_PHASE.get(aspice) or _ASPICE_TO_PHASE.get(family) or "support"


def step_phase_meta(step_key: str) -> dict[str, str]:
    """``/api/v1/pipeline/steps`` 使用的展示元数据。"""
    aspice = aspice_for(step_key)
    return {"phase": phase_for(step_key), "aspice": aspice or "—"}
