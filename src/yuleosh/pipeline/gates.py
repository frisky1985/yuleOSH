#!/usr/bin/env python3

# @req RS-001  @req SWR-001.1
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""
Pipeline 编排层 — 25 Gate 视图 (方案 B, 2026-08-19 老板第五轮拍板；M1 新增 SYS 系统层 G0；
后续补齐 VAL.1 / MAN.6 / MAN.5 / 管理支撑组 ACQ.4 / REU.2 / PIM.3 / SPL.2、
HWE.1~4 / MLE.1~4、SUP.1/8/9/10、MAN.1/2/4 及剩余 13 域).

执行层保持 102 子步骤（外部 agent 独立超时 / P0 门禁 / --from-step /
step_cache 全保留；M1 头部插入 SYS 系统层 6 步）；编排层新增 GATES 视图，
对外稳定契约（对齐 ASPICE 过程域，含 SYS 系统层 G0），一旦约定不再变动
（分层原则 R1-R4，见 RULES.md §12）。

gate status = 内部子步骤最差状态（见 GATE_STATUS_ORDER, worst-wins）。

证据时效性 (2026-09-23): 每个步骤产物 JSON 自带 ``session`` 字段记录产出
它的 run 名。若该字段与本轮 session.name 不符 → 该产物是**旧轮次遗留的证据**,
门禁判 ``stale`` 而非 ``passed``/``skipped``。这堵住了 run 57fa80e754ed 的失效:
integration-test / misra-review 复用了两天前 run 的产物 (status=skipped),
门禁汇总仍报 worst=skipped、run 报 completed、控制台打 "all gates passed"。
REUSABLE_STEPS (spec-check / codegen-deploy) 复用是设计允许的, 豁免此判定。

GATES ↔ PIPELINE_STEPS 契约（R3 守护，由 tests/test_step_handlers_init_deep.py
的 GATES 契约测试断言）:
  - 全覆盖: 每个 24 子步骤恰好属于一个 gate
  - 无重复: gate 内 step_keys 无重复
  - 无悬挂: gate 内 step_key 必须存在于 PIPELINE_STEPS
  - 顺序一致: gate 边界不跨越 PIPELINE_STEPS 顺序（子步骤按 pipeline 顺序）
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger("pipeline.gates")

__all__ = [
    "GATES",
    "GATE_STATUS_ORDER",
    "aggregate_gate_status",
    "artifact_index",
    "classify_run_outcome",
    "declared_na_gates",
    "load_gate_summary",
    "validate_gates_contract",
    "write_gate_summary",
]

# ═══════════════════════════════════════════════════════════════════════
# 编排层 11 Gate（对外稳定契约 — 变更须老板/架构评审拍板, R2）
# ═══════════════════════════════════════════════════════════════════════

GATES: list[dict] = [
    {
        # M1 / Phase A: V 模型左半（系统层）门禁，插入管道头部。
        # 确定性步骤（SYS 文档生成 + 结构评审），非 LLM 判绿。
        "gate": "G0",
        "name": "SYS 系统层 Gate",
        "process_ids": ["SYS.1", "SYS.2", "SYS.3", "SYS.4", "SYS.5"],
        "stage": "system",
        "delivery_required": True,
        "step_keys": [
            "sys-requirements", "sys-architecture", "sys-verification",
            "sys-integration", "sys-validation", "sys-req-review",
        ],
    },
    {
        "gate": "G1",
        "name": "SWE.1 需求 Gate",
        "process_ids": ["SWE.1"],
        "stage": "requirements",
        "delivery_required": True,
        "step_keys": ["spec-check", "super-analysis", "prd", "prd-review"],
    },
    {
        "gate": "G2",
        "name": "SWE.2 架构 Gate",
        "process_ids": ["SWE.2"],
        "stage": "architecture",
        "delivery_required": True,
        "step_keys": ["architecture", "arch-review"],
    },
    {
        "gate": "G3",
        "name": "SWE.3 实现 Gate",
        "process_ids": ["SWE.3"],
        "stage": "implementation",
        "delivery_required": True,
        "step_keys": [
            "development", "development-review", "codegen-deploy",
            "internal-code-review",
        ],
    },
    {
        "gate": "G4",
        "name": "方案评审 Gate",
        "process_ids": ["SWE.2"],
        "stage": "architecture-review",
        "delivery_required": False,
        "step_keys": ["claude-review"],
        # 咨询性门禁: claude-review 是基于 LLM 的主观方案评审, 其 blocker
        # 不阻断整体合格性 (worst_gate_status 不计入)。仍照常执行并展示 verdict,
        # 作为改进信号而非硬失败。客观门禁 (G1-G3/G5-G10) 才是硬通过标准。
        "advisory": True,
    },
    {
        "gate": "G5",
        "name": "测试规划 Gate",
        "process_ids": ["SWE.4", "SWE.5", "SWE.6"],
        "stage": "test-planning",
        "delivery_required": True,
        "step_keys": ["test-planning"],
    },
    {
        "gate": "G6",
        "name": "SWE.4 单元验证 Gate",
        "process_ids": ["SWE.4"],
        "stage": "unit-verification",
        "delivery_required": True,
        "step_keys": ["test-case-gen", "test-codegen", "verify-loop",
                      "c-unit-test"],
    },
    {
        "gate": "G7",
        "name": "SWE.5 集成 Gate",
        "process_ids": ["SWE.5"],
        "stage": "integration-verification",
        "delivery_required": True,
        "step_keys": [
            "code-review", "misra-review", "integration-test",
            "qemu-verify", "coverage-review",
        ],
    },
    {
        "gate": "G8",
        "name": "安全门禁 Gate",
        "process_ids": ["SUP.1", "SUP.2"],
        "stage": "safety-verification",
        "delivery_required": True,
        "step_keys": ["review-critical-safety", "fault-injection"],
    },
    {
        "gate": "G9",
        "name": "合并门禁 Gate",
        "process_ids": ["SUP.8"],
        "stage": "merge",
        "delivery_required": True,
        "step_keys": ["merge-gate"],
    },
    {
        "gate": "G10",
        "name": "SWE.6 合格性 Gate",
        "process_ids": ["SWE.6"],
        "stage": "qualification",
        "delivery_required": True,
        "step_keys": ["test-qualification"],
    },
    {
        # VAL.1：产品级确认（预期使用场景 + 目标环境），与 SYS.5 系统确认互补。
        # 门禁只校验证据结构；"未执行"不会被判绿（见 validation.py）。
        "gate": "G11",
        "name": "VAL.1 确认 Gate",
        "process_ids": ["VAL.1"],
        "stage": "validation",
        "delivery_required": True,
        "step_keys": ["val-validation", "val-review"],
    },
    {
        # MAN.6：度量项定义、真实数据采集与阈值判定。
        # 无数据项不会被推断为通过（见 measurement.py）。
        "gate": "G12",
        "name": "MAN.6 测量 Gate",
        "process_ids": ["MAN.6"],
        "stage": "measurement",
        "delivery_required": True,
        "step_keys": ["measurement", "measurement-review"],
    },
    {
        # MAN.5：风险识别、评估、应对与监控。自动风险来自 MAN.6 FAIL
        # 度量项与流水线失败记录，人工条目在登记文件中维护。
        # 自动识别的高风险在人工分级前列为「待分级」，不阻断自动化流水线；
        # 人工登记的高风险缺责任人/缓解措施/评审日 → 门禁 RED（见 risk.py）。
        "gate": "G13",
        "name": "MAN.5 风险管理 Gate",
        "process_ids": ["MAN.5"],
        "stage": "risk-management",
        "delivery_required": True,
        "step_keys": ["risk-assessment", "risk-review"],
    },
    {
        # ACQ.4：第三方依赖盘点为供应商清单的初始输入；评估结论由人维护。
        "gate": "G14",
        "name": "ACQ.4 供应商监控 Gate",
        "process_ids": ["ACQ.4"],
        "stage": "supplier-monitoring",
        "delivery_required": True,
        "step_keys": ["acq4-monitoring", "acq4-review"],
    },
    {
        # REU.2：内部组件自动识别为复用候选，复用决策由人签署。
        "gate": "G15",
        "name": "REU.2 复用管理 Gate",
        "process_ids": ["REU.2"],
        "stage": "reuse-management",
        "delivery_required": True,
        "step_keys": ["reu2-reuse", "reu2-review"],
    },
    {
        # PIM.3：改进项只从客观输入派生（MAN.6 FAIL / MAN.5 高风险）。
        "gate": "G16",
        "name": "PIM.3 过程改进 Gate",
        "process_ids": ["PIM.3"],
        "stage": "process-improvement",
        "delivery_required": True,
        "step_keys": ["pim3-improvement", "pim3-review"],
    },
    {
        # HWE.1~HWE.4：硬件工程。范围由客观文件信号识别（链接脚本/
        # CubeMX/板级目录/CAN 矩阵/启动代码）；无信号即如实记录「无硬件
        # 范围」。验证结论必须引用真实存在的证据文件（见 hwe_mle.py）。
        "gate": "G17",
        "name": "HWE 硬件工程 Gate",
        "process_ids": ["HWE.1", "HWE.2", "HWE.3", "HWE.4"],
        "stage": "hardware-engineering",
        "delivery_required": True,
        "step_keys": [
            "hwe1-requirements", "hwe1-review",
            "hwe2-design", "hwe2-review",
            "hwe3-implementation", "hwe3-review",
            "hwe4-verification", "hwe4-review",
        ],
    },
    {
        # MLE.1~MLE.4：机器学习工程。范围由模型文件/训练脚本/数据集目录
        # 识别；「已评估」须引用含非空 metrics 的评估证据文件，训练指标
        # 只由人工填写，不生成任何数值（见 hwe_mle.py）。
        "gate": "G18",
        "name": "MLE 机器学习工程 Gate",
        "process_ids": ["MLE.1", "MLE.2", "MLE.3", "MLE.4"],
        "stage": "machine-learning-engineering",
        "delivery_required": True,
        "step_keys": [
            "mle1-requirements", "mle1-review",
            "mle2-approach", "mle2-review",
            "mle3-training", "mle3-review",
            "mle4-evaluation", "mle4-review",
        ],
    },
    {
        # SUP.1/8/9/10：支持过程。问题、变更、审计记录只来自真实结构化记录；
        # 配置基线记录逐项 SHA256 与清单摘要，评审步骤重算比对（见 sup_man.py）。
        "gate": "G19",
        "name": "SUP 支持过程 Gate",
        "process_ids": ["SUP.1", "SUP.8", "SUP.9", "SUP.10"],
        "stage": "support",
        "delivery_required": True,
        "step_keys": [
            "sup1-quality", "sup1-review",
            "sup8-config", "sup8-review",
            "sup9-problem", "sup9-review",
            "sup10-change", "sup10-review",
        ],
    },
    {
        # MAN.3：项目计划与里程碑。里程碑只来自 .osh/project/milestones.json；
        # 已完成里程碑必须提供完成证据，否则门禁 RED（见 sup_man.py）。
        "gate": "G20",
        "name": "MAN 管理过程 Gate",
        "process_ids": ["MAN.1", "MAN.2", "MAN.3", "MAN.4"],
        "stage": "management",
        "delivery_required": True,
        "step_keys": [
            "man1-charter", "man1-review",
            "man2-requirements", "man2-review",
            "man3-project", "man3-review",
            "man4-quality", "man4-review",
        ],
    },
    {
        # ACQ.1~3 / SPL.1：采购与供方过程。记录只来自显式扫描源；
        # 终态必须带决策/签署/评标证据，否则门禁 RED（见 remaining_processes.py）。
        "gate": "G21",
        "name": "ACQ/SPL 采购与供应 Gate",
        "process_ids": ["ACQ.1", "ACQ.2", "ACQ.3", "SPL.1"],
        "stage": "acquisition-supply",
        "delivery_required": True,
        "step_keys": [
            "acq1-preparation", "acq1-review",
            "acq2-selection", "acq2-review",
            "acq3-contract", "acq3-review",
            "spl1-tendering", "spl1-review",
        ],
    },
    {
        # SUP.2~7：验证/确认/联合评审/审计/产品评价/文档管理。
        # 扫描不到记录时如实记录「无条目」，终态必须带证据。
        "gate": "G22",
        "name": "SUP 扩展支持过程 Gate",
        "process_ids": ["SUP.2", "SUP.3", "SUP.4", "SUP.5", "SUP.6", "SUP.7"],
        "stage": "extended-support",
        "delivery_required": True,
        "step_keys": [
            "sup2-verification", "sup2-review",
            "sup3-validation", "sup3-review",
            "sup4-joint-review", "sup4-review",
            "sup5-audit", "sup5-review",
            "sup6-evaluation", "sup6-review",
            "sup7-documentation", "sup7-review",
        ],
    },
    {
        # PIM.1~2 / REU.1：组织级过程建立/评估与复用资产管理。
        "gate": "G23",
        "name": "PIM/REU 组织过程 Gate",
        "process_ids": ["PIM.1", "PIM.2", "REU.1"],
        "stage": "organizational",
        "delivery_required": True,
        "step_keys": [
            "pim1-establishment", "pim1-review",
            "pim2-assessment", "pim2-review",
            "reu1-assets", "reu1-review",
        ],
    },
    {
        # SPL.2：发布清单带 SHA256 摘要，批准状态默认「待批准」。
        # final-report 归入本 Gate，使最终报告收录发布结论。
        "gate": "G24",
        "name": "SPL.2 产品发布 Gate",
        "process_ids": ["SPL.2"],
        "stage": "release",
        "delivery_required": True,
        "step_keys": ["spl2-release", "spl2-review", "final-report"],
    },
]

# gate status 聚合优先级 (worst-wins, 越靠前越严重):
#   failed  — 有步骤明确失败 (含 incomplete/error)
#   stale   — 产物来自旧 run: 证据过期, 复用了不该复用的验证结果
#   not-run — 本轮无该门禁任何步骤记录 (无证据: 未执行/部分执行/漏跑)
#   retry   — 步骤要求重试
#   warning — 有告警级 verdict
#   skipped — 本轮确实执行过, 但因环境不适用而跳过 (n-a)
#   passed  — 门禁内全部步骤真实执行且通过
GATE_STATUS_ORDER = [
    "failed", "stale", "not-run", "retry", "warning", "skipped", "passed",
]

# 门禁状态语义三分类 (供 run 结论分级使用):
#   verified   — 全部硬门禁 passed, 本轮证据完整 → 可放行
#   unverified — 无失败, 但存在 stale / not-run / skipped / retry / warning
#                → 证据链不完整, 不可当 GREEN 放行
#   failed     — 至少一个硬门禁 failed → 不可放行
_OUTCOME_BLOCKING = ("failed",)
_OUTCOME_UNVERIFIED = ("stale", "not-run", "retry", "warning", "skipped")


def gate_for_step(step_key: str) -> dict | None:
    """Return the gate dict owning ``step_key`` (None if not in any gate)."""
    for g in GATES:
        if step_key in g["step_keys"]:
            return g
    return None


def aggregate_gate_status(step_statuses: dict[str, str]) -> dict[str, str]:
    """Aggregate per-step statuses into per-gate status (worst-wins).

    Parameters
    ----------
    step_statuses : dict[str, str]
        Mapping step_key -> status (e.g. from session.steps).
        Unknown steps are ignored; missing steps contribute nothing.

    Returns
    -------
    dict[str, str]
        Mapping gate key (e.g. "G1") -> aggregated status.
    """
    result: dict[str, str] = {}
    for g in GATES:
        statuses: list[str] = []
        for key in g["step_keys"]:
            st = step_statuses.get(key, "").strip().lower()
            if st:
                statuses.append(st)
        result[g["gate"]] = _worst_status(statuses)
    return result


def _worst_status(statuses: list[str]) -> str:
    """Worst-wins merge of statuses (see ``GATE_STATUS_ORDER``).

    Fail-closed semantics (2026-09-23): an empty status list means the gate
    has **no evidence at all** in this run and returns ``"not-run"`` — it no
    longer claims ``"passed"``.  A gate is green only when every one of its
    steps actually ran and passed; a partially executed run therefore shows
    its untouched gates as ``not-run`` instead of silently green.
    """
    if not statuses:
        return "not-run"
    # failed/incomplete → failed (fail-closed: 无法完成判定按失败)
    if any(s in ("failed", "incomplete", "error") for s in statuses):
        return "failed"
    # 证据过期 (复用了旧轮次产物) outranks not-run/skipped: 它伪装成"已执行"。
    if any(s == "stale" for s in statuses):
        return "stale"
    # pending 由 session.add_step 初始写入, 同样意味着该步骤没跑。
    if any(s in ("not-run", "pending") for s in statuses):
        return "not-run"
    if any(s == "retry" for s in statuses):
        return "retry"
    if any(s == "warning" for s in statuses):
        return "warning"
    # skipped outranks passed (per GATE_STATUS_ORDER): a gate where any
    # step did not actually run is not a green gate.  Previously this
    # required *all* steps to be skipped, so a gate mixing passed and
    # skipped steps reported "passed" while listing skipped children.
    if any(s == "skipped" for s in statuses):
        return "skipped"
    return "passed"


def _is_freshness_exempt(step_key: str) -> bool:
    """Whether ``step_key`` may legitimately carry an older session's artifact.

    ``REUSABLE_STEPS`` (spec / 代码 / 生成物类) are *designed* to be reused
    across runs when their input fingerprint is unchanged, so their artifact
    recording an older ``session`` name is expected — not evidence of a
    stale verification result.  Verification artifacts are never exempt.
    """
    try:
        from yuleosh.pipeline.step_cache import REUSABLE_STEPS
    except Exception:  # pragma: no cover - step_cache is a sibling module
        return False
    return step_key in REUSABLE_STEPS


def _sha256_file(path: Path) -> str:
    """Return SHA-256 hex digest of a file, or '' if unreadable."""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


#: Artifacts excluded from the session-wide integrity index: the summary
#: itself (a file cannot contain its own digest) and ``session.json`` (the
#: orchestrator rewrites it on every step transition, so including it would
#: make two identical runs produce different fingerprints).
_ARTIFACT_INDEX_EXCLUDED = frozenset({"gate-summary.json", "session.json"})


def artifact_index(sdir: Path,
                   exclude: frozenset[str] = _ARTIFACT_INDEX_EXCLUDED,
                   ) -> dict[str, str]:
    """SHA-256 of **every** artifact file under ``sdir`` (P0-B, 2026-09-23).

    Why the whole directory rather than the gate-mapped steps: per-gate
    digests only cover artifacts that resolve to a gate's step key.  In run
    ``57fa80e754ed`` that left **35 of 50** artifacts without tamper evidence
    — ``c-coverage-gate.json`` (a GATE_BLOCK step), the twelve ``review-*.json``
    sub-reports, ``embedded-*.json``, ``ctest-junit.xml`` — and
    ``cli/commands/consistency.py``, which replays these digests into a
    baseline fingerprint, could not detect any of them being rewritten.

    Public because ``cli/commands/consistency.py`` scans the same directory:
    one implementation keeps the archived snapshot (``gate-summary.json``'s
    ``artifact_index``) and the live re-scan from drifting apart — the very
    divergence that produced this defect.

    Keys are paths relative to ``sdir``, so nested artifacts stay distinct.
    Dot-files are skipped (editor/OS noise such as ``.DS_Store``); never
    raises — an unreadable directory yields an empty index.
    """
    index: dict[str, str] = {}
    try:
        paths = sorted(p for p in Path(sdir).rglob("*") if p.is_file())
    except OSError:  # pragma: no cover - unreadable session dir
        return index
    for path in paths:
        if path.name in exclude or path.name.startswith("."):
            continue
        digest = _sha256_file(path)
        if digest:
            try:
                index[str(path.relative_to(sdir))] = digest
            except ValueError:  # pragma: no cover - defensive
                index[path.name] = digest
    return index


def _statuses_from_session_steps(steps) -> dict[str, str]:
    """Build ``{step_key: status}`` from ``session.steps`` entries.

    ``session.steps`` entries look like::

        {"step": 1, "name": "spec-check", "agent": ..., "status": "completed"}

    The step key lives in ``"name"`` — ``"step"`` is the 1-based ordinal.
    Reading ``"step"`` (the previous behaviour) produced integer keys that
    never match ``GATES`` step_keys, so every gate collapsed to ``passed``
    no matter what actually ran (bug fixed 2026-09-03).
    """
    statuses: dict[str, str] = {}
    for entry in steps or []:
        if not isinstance(entry, dict):
            continue
        key = ""
        for field in ("name", "step_key", "step"):
            val = entry.get(field)
            if isinstance(val, str) and val.strip():
                key = val.strip()
                break
        if key:
            statuses[key] = entry.get("status", "")
    return statuses


# Artifact filenames that do not follow the "<step_key>.json" convention.
# Without these, the corresponding gate never sees its step's real verdict
# and silently stays "passed" (2026-09-03).
#
# 2026-09-23 (P0-A): the table only covered 4 of 11 such steps, so the other
# 7 gates read **no artifact at all** and their status rested entirely on the
# orchestrator's own ``session.steps`` bookkeeping.  Worst case was G10:
# ``ci/gate_policy.py`` lists ``test-qualification`` as a GATE_BLOCK step, yet
# its only evidence (``qualification-test.json``) was never opened by the gate
# — a run could block on a verdict the gate had not read.  ``session_prune``
# had already recorded this gap in a comment; the divergence is now closed.
#
# Relationship to ``_scan_artifact_step_map`` (measured, not assumed): for a
# JSON artifact that records its producer in a ``step`` field the scan is a
# redundant second path, so deleting e.g. the ``test-qualification`` entry
# does *not* break G10.  The Markdown entries are load-bearing — a ``.md``
# file has no ``step`` field to scan, so removing ``prd``/``final-report``
# makes the gate read nothing at all again (verified by mutation).
_ARTIFACT_CANDIDATES: dict[str, tuple[str, ...]] = {
    "code-review": ("code-review-unified.json",),
    "review-critical-safety": ("critical-safety-report.json",),
    "merge-gate": ("merge-gate-report.json",),
    "fault-injection": ("fault-injection-report.md", "fault-injection.json"),
    # P0-A additions (2026-09-23):
    "super-analysis": ("startup-analysis.md",),
    "prd": ("prd.md",),
    "architecture": ("architecture.md",),
    "development": ("development-plan.md",),
    "test-planning": ("test-plan.md",),
    "test-qualification": ("qualification-test.json", "qualification-test.md"),
    "val-validation": ("validation-plan.md", "validation-report.md"),
    "val-review": ("validation-report.md",),
    "measurement": ("measurement-plan.md", "measurement-report.md"),
    "measurement-review": ("measurement-report.md",),
    "risk-assessment": ("risk-report.md", "risk-register.yaml"),
    "risk-review": ("risk-report.md",),
    "acq4-monitoring": ("supplier-monitoring-report.md", "supplier-register.yaml"),
    "acq4-review": ("supplier-monitoring-report.md",),
    "reu2-reuse": ("reuse-report.md", "reuse-register.yaml"),
    "reu2-review": ("reuse-report.md",),
    "pim3-improvement": (
        "process-improvement-report.md", "process-improvement-register.yaml"),
    "pim3-review": ("process-improvement-report.md",),
    "hwe1-requirements": ("hw-requirements.md", "hw-item-register.yaml"),
    "hwe1-review": ("hw-requirements.md",),
    "hwe2-design": ("hw-design.md",),
    "hwe2-review": ("hw-design.md",),
    "hwe3-implementation": ("hw-implementation-report.md",),
    "hwe3-review": ("hw-implementation-report.md",),
    "hwe4-verification": ("hw-verification-report.md",),
    "hwe4-review": ("hw-verification-report.md",),
    "mle1-requirements": ("ml-requirements.md", "ml-item-register.yaml"),
    "mle1-review": ("ml-requirements.md",),
    "mle2-approach": ("ml-approach.md",),
    "mle2-review": ("ml-approach.md",),
    "mle3-training": ("ml-training-report.md",),
    "mle3-review": ("ml-training-report.md",),
    "mle4-evaluation": ("ml-evaluation-report.md",),
    "mle4-review": ("ml-evaluation-report.md",),
    "sup1-quality": ("qa-plan.md", "qa-record-register.yaml"),
    "sup1-review": ("qa-plan.md",),
    "sup8-config": ("configuration-management.md", "configuration-items.yaml",
                    "pipeline-baseline.json"),
    "sup8-review": ("configuration-management.md",),
    "sup9-problem": ("known-issues.md", "issue-register.yaml"),
    "sup9-review": ("known-issues.md",),
    "sup10-change": ("change-requests.md", "change-request-register.yaml"),
    "sup10-review": ("change-requests.md",),
    "man1-charter": ("project-charter.md",),
    "man1-review": ("project-charter.md",),
    "man2-requirements": ("requirements-baseline.md", "requirements-change-log.yaml"),
    "man2-review": ("requirements-baseline.md",),
    "man3-project": ("project-plan.md",),
    "man3-review": ("project-plan.md",),
    "man4-quality": ("quality-management.md", "quality-register.yaml"),
    "man4-review": ("quality-management.md",),
    "acq1-preparation": ("acquisition-plan.md", "acquisition-requirements.yaml"),
    "acq1-review": ("acquisition-plan.md",),
    "acq2-selection": ("supplier-selection.md", "supplier-selection.yaml"),
    "acq2-review": ("supplier-selection.md",),
    "acq3-contract": ("contract-agreement.md", "contract-register.yaml"),
    "acq3-review": ("contract-agreement.md",),
    "spl1-tendering": ("tender-plan.md", "tender-register.yaml"),
    "spl1-review": ("tender-plan.md",),
    "sup2-verification": ("verification-plan.md", "verification-register.yaml"),
    "sup2-review": ("verification-plan.md",),
    "sup3-validation": ("product-validation.md", "product-validation.yaml"),
    "sup3-review": ("product-validation.md",),
    "sup4-joint-review": ("joint-review-report.md", "joint-review-register.yaml"),
    "sup4-review": ("joint-review-report.md",),
    "sup5-audit": ("audit-report.md", "audit-register.yaml"),
    "sup5-review": ("audit-report.md",),
    "sup6-evaluation": ("product-evaluation.md", "product-evaluation.yaml"),
    "sup6-review": ("product-evaluation.md",),
    "sup7-documentation": ("documentation-plan.md", "document-index.yaml"),
    "sup7-review": ("documentation-plan.md",),
    "pim1-establishment": ("process-definition.md", "process-assets.yaml"),
    "pim1-review": ("process-definition.md",),
    "pim2-assessment": ("process-assessment.md", "process-assessment.yaml"),
    "pim2-review": ("process-assessment.md",),
    "reu1-assets": ("reuse-asset-library.md", "reuse-assets.yaml"),
    "reu1-review": ("reuse-asset-library.md",),
    "spl2-release": ("release-plan.md", "release-manifest.yaml"),
    "spl2-review": ("release-plan.md",),
    "final-report": ("final-report.md",),
}


def _artifact_paths(sdir: Path | None, step_key: str) -> list[Path]:
    """Return candidate artifact paths for ``step_key`` (existing ones only)."""
    if sdir is None:
        return []
    names = [f"{step_key}.json", *_ARTIFACT_CANDIDATES.get(step_key, ())]
    paths = [Path(sdir) / n for n in names]
    return [p for p in paths if p.exists()]


#: 系统层 (SYS.1~SYS.5) 的产物按 ASPICE 文档规范落在 ``<project>/docs/``，
#: 不在 session 目录内。门禁若只扫 session 目录，这 5 步的产物永远"找不到"，
#: 被降级成 ``not-run``，G0 因此永不闭环（ASPICE 注册表 AUD-ASPICE-001 F-04）。
_PROJECT_ARTIFACT_CANDIDATES: dict[str, tuple[str, ...]] = {
    "sys-requirements": ("docs/system-requirements.md",),
    "sys-architecture": ("docs/system-architecture.md",),
    "sys-verification": ("docs/system-verification.md",),
    "sys-integration": ("docs/system-integration.md",),
    "sys-validation": ("docs/system-validation.md",),
    "sys-req-review": (".osh/evidence/sys-review.json",
                       "docs/system-requirements.md"),
}


def _project_artifact_paths(project_dir: Path | str | None,
                            step_key: str) -> list[Path]:
    """Return project-level artifact paths for ``step_key`` (existing only)."""
    if project_dir is None:
        return []
    root = Path(project_dir)
    names = _PROJECT_ARTIFACT_CANDIDATES.get(step_key, ())
    paths = [root / n for n in names]
    return [p for p in paths if p.is_file()]


def _artifact_verdict(sdir: Path | None, step_key: str,
                      expected_session: str = "") -> str:
    """Derive a gate verdict from a step's own artifact JSON.

    Returns ``"stale"``, ``"skipped"``, ``"failed"``, or ``""`` (unknown —
    the caller then keeps the status recorded in ``session.steps``).

    Why this exists
    ---------------
    Step handlers that skip real work (mock mode, no generated code,
    diff pruning) write ``{"status": "skipped"}`` / ``{"skipped": true}``
    into *their own artifact*, but the orchestrator still marks the step
    ``completed`` in ``session.steps``.  Aggregating only ``session.steps``
    therefore reports every gate as ``passed`` for work that never ran.
    Reading the artifact restores the real verdict.

    Freshness (2026-09-23): a *leftover* artifact from an earlier run looks
    exactly like fresh evidence.  ``expected_session`` (the current session
    name) is compared against the ``session`` field the producing run wrote
    into the artifact; a mismatch yields ``"stale"``.  Steps in
    ``REUSABLE_STEPS`` are exempt — their reuse is by design.

    Only explicit skip / stale / explicit-false signals are honoured;
    anything else returns ``""`` so unknown schemas never flip a passing step.
    """
    freshness_checked = expected_session and not _is_freshness_exempt(step_key)
    for path in _artifact_paths(sdir, step_key):
        if path.suffix == ".json":
            verdict = _verdict_from_json(
                path, expected_session if freshness_checked else "")
        else:
            # Markdown artifacts (e.g. the fault-injection report) carry no
            # status field; an explicit skip banner is the only signal.
            verdict = _verdict_from_text(path)
        if verdict:
            return verdict
    return ""


def _verdict_from_json(path: Path, expected_session: str = "") -> str:
    """Read a JSON artifact and return ``stale``/``skipped``/``failed``/``""``."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    # Freshness first: a stale artifact can look perfectly green, which is
    # exactly how run 57fa80e754ed reported a skipped gate as evidence.
    # An artifact with no ``session`` field is left to the checks below so
    # unknown/legacy schemas never gain a verdict they did not earn.
    recorded = str(data.get("session", "")).strip()
    if expected_session and recorded and recorded != expected_session:
        return "stale"
    if data.get("skipped") is True or str(data.get("status", "")).strip().lower() == "skipped":
        return "skipped"
    # Explicit failure verdicts (e.g. merge-gate "passed": false,
    # c-coverage-gate "gate_passed": false).
    for key in ("passed", "gate_passed"):
        if key in data and data[key] is False:
            return "failed"
    return ""


def _verdict_from_text(path: Path) -> str:
    """Return ``skipped`` when a non-JSON artifact opens with a skip banner."""
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:400]
    except OSError:
        return ""
    return "skipped" if "skipped" in head.lower() else ""


def _scan_artifact_step_map(sdir: Path) -> dict[str, list[Path]]:
    """Index artifacts by the ``step`` field they record about themselves.

    ``_ARTIFACT_CANDIDATES`` is a *name* table: it can only cover artifact
    names somebody remembered to list.  Some steps also emit auxiliary files
    whose name maps to no step key at all (``c-coverage-gate.json``,
    ``review-*.json``, ``embedded-*.json``) but which do carry their producer
    in a ``step`` field.  Scanning that field lets a gate reach evidence the
    name table cannot express, and lets the P0-C completeness check avoid
    declaring a step artifact-less when it in fact produced one.

    Returns an empty map for an unreadable/missing directory (never raises).
    """
    index: dict[str, list[Path]] = {}
    try:
        candidates = sorted(Path(sdir).glob("*.json"))
    except OSError:  # pragma: no cover - unreadable session dir
        return index
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        key = str(data.get("step", "")).strip()
        if key:
            index.setdefault(key, []).append(path)
    return index


#: Statuses the orchestrator writes when it believes a step succeeded.  They
#: are *self-reported*: nothing in them proves an artifact was produced.
_SELF_REPORTED_SUCCESS = ("completed", "passed")


def _self_reported_success(status: str) -> bool:
    """Whether ``status`` is the orchestrator claiming a step succeeded."""
    return str(status).strip().lower() in _SELF_REPORTED_SUCCESS


def _apply_artifact_overlay(step_statuses: dict[str, str], sdir: Path,
                            expected_session: str = "",
                            project_dir: Path | str | None = None) -> list[str]:
    """Let each step's own artifact correct — or refute — its recorded status.

    Two defects are repaired here:

    1. **The artifact verdict wins** (2026-09-03).  A step handler that
       skipped real work writes ``skipped`` / ``passed:false`` into its own
       artifact while the orchestrator still records ``completed``;
       aggregating ``session.steps`` alone therefore reported green gates
       for work that never ran.
    2. **No artifact ⇒ no evidence** (P0-C, 2026-09-23).  When a step claims
       success but *no* artifact can be found for it, that claim is
       indistinguishable from "the step never ran", so it is downgraded to
       ``not-run`` rather than counting as ``passed``.  Before this,
       *deleting* a step's artifact left its gate green: missing evidence
       and passing evidence were the same observation.

    ``REUSABLE_STEPS`` are exempt from the downgrade — their artifacts are
    legitimately reused from an earlier run (see ``_is_freshness_exempt``).

    Returns the step keys downgraded to ``not-run`` (logging + tests);
    ``step_statuses`` is mutated in place.
    """
    downgraded: list[str] = []
    step_map = _scan_artifact_step_map(sdir)
    for key in list(step_statuses):
        verdict = _artifact_verdict(sdir, key, expected_session)
        if not verdict:
            # The name table cannot express every artifact (c-coverage-gate,
            # review-*/embedded-*); fall back to the ``step`` each file records.
            fresh = expected_session if not _is_freshness_exempt(key) else ""
            for path in step_map.get(key, []):
                verdict = (_verdict_from_json(path, fresh) if path.suffix == ".json"
                           else _verdict_from_text(path))
                if verdict:
                    break
        if verdict:
            step_statuses[key] = verdict
            continue
        if (_self_reported_success(step_statuses[key])
                and not _is_freshness_exempt(key)
                and not _artifact_paths(sdir, key)
                and not _project_artifact_paths(project_dir, key)
                and not step_map.get(key)):
            log.warning(
                "step %r claimed %r but produced no artifact — recorded as "
                "not-run (no evidence)", key, step_statuses[key])
            step_statuses[key] = "not-run"
            downgraded.append(key)
    return downgraded


def write_gate_summary(session, step_statuses: dict[str, str] | None = None,
                       output_path: str | None = None) -> str:
    """Aggregate the session's step statuses into gate-summary.json.

    Parameters
    ----------
    session : PipelineSession
        Active pipeline session (session_dir carries the output).
    step_statuses : dict[str, str], optional
        Per-step status override; defaults to reading ``session.steps``.
    output_path : str, optional
        Explicit output path (default ``<session_dir>/gate-summary.json``).

    Returns
    -------
    str
        Path to the written gate-summary.json.
    """
    sdir = getattr(session, "session_dir", None)

    if step_statuses is None:
        step_statuses = _statuses_from_session_steps(getattr(session, "steps", []))
        # Artifact-verdict overlay (2026-09-03): a skipped step is still
        # marked "completed" by the orchestrator, so session.steps alone
        # would report passed gates for work that never ran.  Let each
        # artifact correct its own verdict.  An explicit step_statuses
        # argument (tests / callers that already know better) is never
        # overridden.
        if sdir is not None:
            _expected = str(getattr(session, "name", "") or "")
            _pdir = getattr(session, "project_dir", None)
            _apply_artifact_overlay(step_statuses, Path(sdir), _expected, _pdir)

    gate_statuses = aggregate_gate_status(step_statuses)

    # worst_gate_status 只统计非咨询性 (硬) 门禁; 咨询性门禁 (如 G4 claude-review)
    # 即使 failed 也不阻断整体合格性。
    hard_statuses = [
        gate_statuses.get(g["gate"], "passed")
        for g in GATES
        if not g.get("advisory", False)
    ]

    summary = {
        "schema": "gate-summary-v1",
        "session": getattr(session, "name", ""),
        "timestamp": datetime.now(UTC).isoformat(),
        "orchestration": "10-stage gate orchestration over execution units",
        "gates": [],
        "worst_gate_status": _worst_status(hard_statuses),
    }
    for g in GATES:
        # Q3: per-step artifact digests for tamper evidence.
        #
        # P0-B (2026-09-23): the digest was computed from ``<step_key>.json``
        # only and never consulted ``_ARTIFACT_CANDIDATES``, so every gate
        # whose step writes a differently-named file ended up with an EMPTY
        # artifact_hashes — G5, G8, G9 and G10, i.e. precisely the gates
        # ``ci/gate_policy.py`` blocks on.  Resolve through
        # ``_artifact_paths`` so the candidate table applies here too.
        artifact_hashes: dict[str, str] = {}
        if sdir is not None:
            _pdir = getattr(session, "project_dir", None)
            for step_key in g["step_keys"]:
                resolved = (_artifact_paths(Path(sdir), step_key)
                            or _project_artifact_paths(_pdir, step_key))
                for path in resolved:
                    digest = _sha256_file(path)
                    if digest:
                        artifact_hashes[step_key] = digest
                        break
        gate_entry = {
            "gate": g["gate"],
            "name": g["name"],
            "status": gate_statuses.get(g["gate"], "passed"),
            "step_keys": g["step_keys"],
            "advisory": g.get("advisory", False),
        }
        if artifact_hashes:
            gate_entry["artifact_hashes"] = artifact_hashes
        summary["gates"].append(gate_entry)

    # P0-B (2026-09-23): per-gate digests only reach artifacts that map to a
    # gate step.  Everything else — ``c-coverage-gate.json`` (a GATE_BLOCK
    # step), the twelve ``review-*.json`` sub-reports, ``embedded-*.json``,
    # ``ctest-junit.xml`` — had no tamper evidence at all.  ``artifact_index``
    # closes that hole for the whole session directory; consumers that build a
    # baseline fingerprint (cli/commands/consistency.py) prefer it and fall
    # back to the per-gate digests for older summaries.
    summary["artifact_index"] = artifact_index(Path(sdir)) if sdir is not None else {}
    summary["artifact_index_count"] = len(summary["artifact_index"])

    # 未验证门禁显式列出 (2026-09-23, 显式不静默): worst_gate_status 是一个
    # 标量, 消费方容易只看它是否 == "failed" 而漏掉"没验证"。这两个列表让
    # "本轮哪些门禁没有有效证据" 一眼可见。
    summary["not_run_gates"] = [
        g["gate"] for g in GATES
        if not g.get("advisory", False)
        and gate_statuses.get(g["gate"], "not-run") == "not-run"
    ]
    summary["stale_gates"] = [
        g["gate"] for g in GATES
        if not g.get("advisory", False)
        and gate_statuses.get(g["gate"], "") == "stale"
    ]

    if output_path is None:
        if sdir is None:
            raise ValueError("session has no session_dir — pass output_path explicitly")
        output_path = str(Path(sdir) / "gate-summary.json")

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str),
                   encoding="utf-8")
    log.info("gate-summary written: %s (worst=%s)", out, summary["worst_gate_status"])
    return str(out)


def load_gate_summary(path: str | Path) -> dict:
    """Read back a ``gate-summary.json`` written by :func:`write_gate_summary`.

    Returns ``{}`` when the file is missing or unparsable, so callers can
    treat "no readable summary" as "no gate evidence" rather than crashing.
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def declared_na_gates(config: dict | None = None) -> set[str]:
    """Return gate keys the caller explicitly declared *not applicable*.

    Why this is explicit rather than inferred (2026-09-23)
    -----------------------------------------------------
    Some gates legitimately do not apply to a given run: planning mode never
    generates code (so G3's codegen gates are n/a), a project without a
    QEMU target has nothing to emulate, and so on.  But "the step skipped"
    is *not* sufficient evidence of that — the very same signal also covers
    "nobody ran it".  Inferring would put us back where we started.

    So the caller states it, and the statement becomes part of the record:

      1. ``session.config["na_gates"]`` — list[str] or comma-separated str
      2. ``OSH_NA_GATES`` environment variable — comma-separated, e.g. "G3,G4"

    Declaring a gate n/a exempts it from blocking GREEN **only while it is
    ``skipped`` or ``not-run``**.  ``failed``, ``stale``, ``retry`` and
    ``warning`` always block — a declared-n/a gate caught reusing stale
    evidence is exactly the failure this module exists to surface.
    """
    raw = None
    if isinstance(config, dict):
        raw = config.get("na_gates")
    if raw is None:
        raw = os.environ.get("OSH_NA_GATES", "")
    if not raw:
        return set()
    if isinstance(raw, str):
        items = raw.split(",")
    else:
        try:
            items = [str(x) for x in raw]
        except TypeError:
            return set()
    return {s.strip().upper() for s in items if s and s.strip()}


# 声明为 n/a 时可以被豁免的门禁状态 (见 declared_na_gates)。
_NA_EXEMPT_STATUSES = ("skipped", "not-run")


TRACE_GATE_KEY = "TRACE"
_DEFAULT_TRACE_MIN_COVERAGE = 60.0


def _trace_threshold(threshold: float | None) -> float:
    if threshold is None:
        raw = os.environ.get("OSH_TRACE_MIN_COVERAGE", str(_DEFAULT_TRACE_MIN_COVERAGE))
        try:
            threshold = float(raw)
        except (TypeError, ValueError):
            threshold = _DEFAULT_TRACE_MIN_COVERAGE
    return max(0.0, min(100.0, float(threshold)))


def traceability_gate(traceability: dict | None,
                      threshold: float | None = None) -> dict:
    """Evaluate traceability completeness as a quality gate (P3).

    ``traceability`` accepts either the matrix itself or its ``summary`` dict.
    A run with no parsed requirements cannot verify traceability, so it returns
    ``not-run`` (never a silent pass). Coverage below ``threshold`` (default
    ``OSH_TRACE_MIN_COVERAGE`` = 60, aligned with the compliance checker) or
    orphaned tests fails the gate. ``OSH_TRACE_GATE=0/false/no/off`` disables it.
    """
    disabled = os.environ.get("OSH_TRACE_GATE", "1").strip().lower() in (
        "0", "false", "no", "off")
    if disabled:
        return {
            "gate": TRACE_GATE_KEY,
            "status": "disabled",
            "reason": "traceability gate disabled via OSH_TRACE_GATE",
        }
    if not isinstance(traceability, dict):
        return {
            "gate": TRACE_GATE_KEY,
            "status": "not-run",
            "reason": "no traceability summary available",
        }

    summary = traceability.get("summary")
    if not isinstance(summary, dict):
        summary = traceability
    total = int(summary.get("total_requirements") or summary.get("total") or 0)
    covered = int(summary.get("with_test_coverage") or summary.get("with_test") or 0)
    coverage = float(
        summary.get("coverage_pct")
        if summary.get("coverage_pct") is not None
        else (covered / total * 100.0 if total else 0.0)
    )
    threshold = _trace_threshold(threshold)
    orphans = int(summary.get("orphaned_tests") or 0)

    if total <= 0:
        return {
            "gate": TRACE_GATE_KEY,
            "status": "not-run",
            "threshold": threshold,
            "total_requirements": 0,
            "with_test_coverage": 0,
            "coverage_pct": 0.0,
            "reason": "no requirements parsed — traceability not verifiable",
        }

    passed = coverage >= threshold and orphans == 0
    return {
        "gate": TRACE_GATE_KEY,
        "status": "passed" if passed else "failed",
        "threshold": threshold,
        "total_requirements": total,
        "with_test_coverage": covered,
        "coverage_pct": coverage,
        "orphaned_tests": orphans,
        "reason": (
            f"coverage {coverage:.1f}% >= {threshold:.1f}%"
            if passed else
            f"coverage {coverage:.1f}% < {threshold:.1f}%"
            + (f"; orphaned tests: {orphans}" if orphans else "")
        ),
    }


def classify_run_outcome(session_status: str, errors=None,
                         gate_summary: dict | None = None,
                         na_gates=None, config: dict | None = None,
                         traceability: dict | None = None,
                         signoffs: dict | None = None) -> dict:
    """Decide the run-level verdict — the single place GREEN is granted.

    Returns::

        {"outcome": "green" | "unverified" | "red",
         "reason": str,
         "worst_gate_status": str,
         "blocking_gates": [{"gate": "G7", "status": "stale"}, ...],
         "declared_na": ["G3", ...]}

    ``green`` requires *all* of:

      1. ``session_status == "completed"``
      2. a readable gate summary (no evidence ⇒ no GREEN)
      3. no blocking gate: every non-advisory gate is ``passed``, or is
         skipped/not-run **and** explicitly declared n/a
      4. no step errors
      5. when ``signoffs`` is supplied, every required gate has a valid
         human sign-off; otherwise the outcome is ``awaiting-signoff``
         (CL2: automation never grants release on its own).

    Why (3) exists (2026-09-23): the orchestrator previously granted GREEN on
    (1) + (4) alone, so run 57fa80e754ed printed "GREEN — all gates passed"
    while G7 was entirely ``skipped`` and three of its artifacts were two
    days old.  A run is green only when its gates actually verified it.
    """
    gate_summary = gate_summary if isinstance(gate_summary, dict) else {}
    worst = str(gate_summary.get("worst_gate_status", "") or "")
    na = declared_na_gates(config) if na_gates is None else {
        str(s).strip().upper() for s in (na_gates or [])}

    gates = [g for g in (gate_summary.get("gates") or []) if isinstance(g, dict)]
    blocking: list[dict] = []
    declared_hits: list[str] = []
    for g in gates:
        if g.get("advisory", False):
            continue
        status = str(g.get("status", ""))
        if status == "passed":
            continue
        gate_key = str(g.get("gate", "")).upper()
        if gate_key in na and status in _NA_EXEMPT_STATUSES:
            declared_hits.append(gate_key)
            continue
        blocking.append({"gate": str(g.get("gate", "")), "status": status})

    # P3: 追溯完整率纳入质量门。无需求可解析 → not-run（不静默通过）；
    # 覆盖率不足或存在孤儿测试 → failed，结论降为 unverified（不授予 GREEN）。
    trace = traceability_gate(traceability) if traceability is not None else None
    if trace and trace.get("status") == "failed":
        blocking.append({"gate": TRACE_GATE_KEY, "status": "failed"})

    # AUD-ASPICE-001 NC-09: 关键基线（G1 需求 / G2 架构）必须人工签批。
    # 未签批 ≠ 红：自动化只能把证据准备好，放行结论为 awaiting-signoff。
    signoff_blocking: list[dict] = []
    for gate_key, info in (signoffs or {}).items():
        if isinstance(info, dict) and info.get("signed") is True:
            continue
        reason = ""
        if isinstance(info, dict):
            reason = str(info.get("reason") or "")
        signoff_blocking.append({
            "gate": str(gate_key).upper(),
            "status": "awaiting-signoff",
            "reason": reason,
        })

    def _result(outcome: str, reason: str) -> dict:
        result = {
            "outcome": outcome,
            "reason": reason,
            "worst_gate_status": worst,
            "blocking_gates": blocking + signoff_blocking,
            "declared_na": sorted(set(declared_hits)),
        }
        if trace is not None:
            result["traceability"] = trace
        if signoffs is not None:
            result["signoffs"] = signoffs
        return result

    if str(session_status) != "completed":
        return _result("red", f"session status = {session_status}")
    if not gates:
        return _result("unverified", "gate summary unavailable — no gate evidence")
    if blocking:
        detail = ", ".join(f"{b['gate']}={b['status']}" for b in blocking)
        return _result("unverified", f"gate evidence incomplete ({detail})")
    if signoff_blocking:
        detail = ", ".join(b["gate"] for b in signoff_blocking)
        return _result("awaiting-signoff",
                       f"human sign-off required for {detail}")
    if errors:
        return _result("unverified", f"{len(errors)} step verdict failure(s)")
    if worst != "passed" and not declared_hits:
        # 理论上到不了这里 (worst != passed 必有非 passed 门禁); 防御性兜底。
        return _result("unverified", f"worst gate status = {worst or 'unknown'}")
    if declared_hits:
        return _result("green",
                       "all applicable gates passed "
                       f"(declared n/a: {', '.join(sorted(set(declared_hits)))})")
    return _result("green", "all gates passed")


def validate_gates_contract(step_keys: list[str]) -> list[str]:
    """R3 契约守护: GATES ↔ PIPELINE_STEPS 全覆盖/无重复/无悬挂/顺序一致。

    Returns a list of contract violations (empty = contract holds).

    Rules:
      - every PIPELINE_STEPS key is covered by exactly one gate (全覆盖)
      - no duplicate step keys across gates (无重复)
      - every gate step key exists in PIPELINE_STEPS (无悬挂)
      - gate boundaries preserve PIPELINE_STEPS order: each gate's keys are
        contiguous in the pipeline order, and gates appear in ascending
        first-index order (顺序一致)
    """
    violations: list[str] = []

    seen_gates: set[str] = set()
    for g in GATES:
        gate_key = str(g.get("gate", "")).strip()
        if not gate_key:
            violations.append("gate missing gate id")
        elif gate_key in seen_gates:
            violations.append(f"duplicate gate: {gate_key}")
        seen_gates.add(gate_key)

    all_gate_keys: list[str] = []
    seen: set[str] = set()
    for g in GATES:
        for k in g["step_keys"]:
            if k in seen:
                violations.append(f"duplicate step key across gates: {k}")
            seen.add(k)
            all_gate_keys.append(k)

    # 全覆盖 + 无悬挂
    for k in step_keys:
        if k not in seen:
            violations.append(f"step not covered by any gate: {k}")
    for k in seen:
        if k not in step_keys:
            violations.append(f"gate references unknown step: {k}")

    # 顺序一致: 每个 gate 的 keys 在 pipeline 顺序中连续，且 gate 首索引递增
    index_of = {k: i for i, k in enumerate(step_keys)}
    gate_first: list[tuple[int, str]] = []
    for g in GATES:
        idxs = [index_of[k] for k in g["step_keys"] if k in index_of]
        if not idxs:
            continue
        if idxs != sorted(idxs):
            violations.append(f"gate {g['gate']} keys out of order: {g['step_keys']}")
        if max(idxs) - min(idxs) + 1 != len(idxs):
            violations.append(f"gate {g['gate']} keys not contiguous: {g['step_keys']}")
        gate_first.append((min(idxs), g["gate"]))
    if gate_first != sorted(gate_first):
        violations.append("gate first-index order does not follow PIPELINE_STEPS order")

    return violations
