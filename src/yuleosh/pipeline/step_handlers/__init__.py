#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""
Pipeline Step Handlers package.

Re-exports all step handler functions from sub-modules, plus the
pipeline step registry (PIPELINE_STEPS), handler resolution, and
LLM key check.

Import paths preserved:
  from yuleosh.pipeline.step_handlers import step_spec_check  (works)
  from yuleosh.pipeline.step_handlers import PIPELINE_STEPS    (works)
  from yuleosh.pipeline.step_handlers import _check_llm_key    (works)

69 子步骤执行层（2026-12-13 精简：36 对「生成 + 确定性门禁」已合并为单步，
门禁证据照常产出；含 SYS 系统层 6 步、ACQ.4/REU.2/PIM.3/SPL.2 8 步、HWE/MLE 16 步、
SUP.1/8/9/10 8 步、MAN.1/2/3/4 8 步及 ACQ.1~3/SPL.1/SUP.2~7/PIM.1~2/REU.1 26 步）
+ 25 Gate 编排层
（2026-08-19 老板八轮拍板 checkpoint v9；M1 增补 SYS 层 G0；后续补齐 MAN.5/MAN.6/VAL.1、管理支撑组、
HWE.1~4/MLE.1~4 与 SUP.1/8/9/10/MAN.3，最后补齐剩余 13 域）:
  - 执行层 PIPELINE_STEPS = 69 个子步骤（含 SYS.1~SYS.5 系统层 6 步与
    test-case-gen / test-codegen；后者补 SWE.4 测试生成能力）; checkpoint/resume /
    step_cache / --from-step 全按实际步骤数
  - 编排层 GATES（yuleosh.pipeline.gates）: 25 Gate 对外稳定契约,
    gate status = 内部子步骤最差状态; 报告聚合 gate-summary.json
"""

from yuleosh.pipeline.step_handlers.spec import step_spec_check
from yuleosh.pipeline.step_handlers.analysis import (
    step_super_analysis,
    step_hermes_prd,
    step_internal_review,
)
from yuleosh.pipeline.step_handlers.execution import (
    step_claude_arch,
    step_claude_dev,
    step_codegen_deploy,
    step_test_planning,
    step_claude_test,
)
from yuleosh.pipeline.step_handlers.external_agents import (
    step_codex_verify,
    step_claude_review,
)
from yuleosh.pipeline.step_handlers.review import (
    step_hermes_review,
    step_final_report,
)
from yuleosh.pipeline.step_handlers.review_prd import step_review_prd
from yuleosh.pipeline.step_handlers.review_misra_ci import step_review_misra_ci
from yuleosh.pipeline.step_handlers.review_test_coverage import step_review_test_coverage
from yuleosh.pipeline.step_handlers.review_arch import step_review_arch
from yuleosh.pipeline.step_handlers.review_code import step_review_code
from yuleosh.pipeline.step_handlers.review_selftest import step_review_selftest
from yuleosh.pipeline.step_handlers.test_integration import step_integration_test
from yuleosh.pipeline.step_handlers.test_qualification import step_test_qualification
from yuleosh.pipeline.step_handlers.test_c_unit import step_c_unit_test
from yuleosh.pipeline.step_handlers.test_codegen import step_test_codegen
from yuleosh.pipeline.step_handlers.test_case_gen import step_test_case_gen
from yuleosh.pipeline.step_handlers.review_development import step_review_development
from yuleosh.pipeline.step_handlers.review_linker import step_review_linker
from yuleosh.pipeline.step_handlers.review_startup import step_review_startup
from yuleosh.pipeline.step_handlers.review_rtos import step_review_rtos
from yuleosh.pipeline.step_handlers.review_memory import step_review_memory
from yuleosh.pipeline.step_handlers.review_bsp import step_review_bsp  # noqa: F401
from yuleosh.pipeline.step_handlers.review_build import step_review_build  # noqa: F401
from yuleosh.pipeline.step_handlers.review_power import step_review_power  # noqa: F401
from yuleosh.pipeline.step_handlers.review_stack import step_review_stack
from yuleosh.pipeline.step_handlers.review_mmio import step_review_mmio
from yuleosh.pipeline.step_handlers.review_critical_safety import step_review_critical_safety
# 2026-08-19 第八轮新增 4 专项（并入 code-review 超集组, 不注册为独立步骤）
from yuleosh.pipeline.step_handlers.review_interrupt import step_review_interrupt
from yuleosh.pipeline.step_handlers.review_nvm import step_review_nvm
from yuleosh.pipeline.step_handlers.review_watchdog import step_review_watchdog
from yuleosh.pipeline.step_handlers.review_timing import step_review_timing
# 2026-08-19 八轮决策: 合并 handler（PIPELINE_STEPS 引用, 旧 handler 保留不删）
from yuleosh.pipeline.step_handlers.verify_loop import step_verify_loop
from yuleosh.pipeline.step_handlers.code_review_unified import step_code_review_unified
from yuleosh.pipeline.step_handlers.review_embedded_build import step_review_embedded_build
from yuleosh.pipeline.step_handlers.review_embedded_runtime import step_review_embedded_runtime
from yuleosh.pipeline.step_handlers.review_embedded_peripheral import step_review_embedded_peripheral
from yuleosh.pipeline.step_handlers.review_embedded_realtime import step_review_embedded_realtime
from yuleosh.pipeline.step_handlers.qemu_verify import step_qemu_verify

# System-layer (SYS.1~SYS.5) step handlers — M1 / Phase A (V 模型左半)
from yuleosh.pipeline.step_handlers.sys_layer import (
    step_sys_requirements,
    step_sys_architecture,
    step_sys_verification,
    step_sys_integration,
    step_sys_validation,
    step_review_sys,
)
from yuleosh.pipeline.step_handlers.validation import (
    step_val_validation,
    step_review_val,
)
from yuleosh.pipeline.step_handlers.measurement import (
    step_measurement,
    step_review_measurement,
)
from yuleosh.pipeline.step_handlers.risk import (
    step_risk_assessment,
    step_review_risk,
)
from yuleosh.pipeline.step_handlers.hwe_mle import (
    step_hwe1_requirements,
    step_review_hwe1,
    step_hwe2_design,
    step_review_hwe2,
    step_hwe3_implementation,
    step_review_hwe3,
    step_hwe4_verification,
    step_review_hwe4,
    step_mle1_requirements,
    step_review_mle1,
    step_mle2_approach,
    step_review_mle2,
    step_mle3_training,
    step_review_mle3,
    step_mle4_evaluation,
    step_review_mle4,
)
from yuleosh.pipeline.step_handlers.sup_man import (
    step_sup1_quality,
    step_review_sup1,
    step_sup8_config,
    step_review_sup8,
    step_sup9_problem,
    step_review_sup9,
    step_sup10_change,
    step_review_sup10,
    step_man1_charter,
    step_review_man1,
    step_man2_requirements,
    step_review_man2,
    step_man3_project,
    step_review_man3,
    step_man4_quality,
    step_review_man4,
)
from yuleosh.pipeline.step_handlers.mgmt_support import (
    step_acq4_monitoring,
    step_review_acq4,
    step_reu2_reuse,
    step_review_reu2,
    step_pim3_improvement,
    step_review_pim3,
    step_spl2_release,
    step_review_spl2,
)
from yuleosh.pipeline.step_handlers.remaining_processes import (
    step_acq1_preparation,
    step_review_acq1,
    step_acq2_selection,
    step_review_acq2,
    step_acq3_contract,
    step_review_acq3,
    step_spl1_tendering,
    step_review_spl1,
    step_sup2_verification,
    step_review_sup2,
    step_sup3_validation,
    step_review_sup3,
    step_sup4_joint_review,
    step_review_sup4,
    step_sup5_audit,
    step_review_sup5,
    step_sup6_evaluation,
    step_review_sup6,
    step_sup7_documentation,
    step_review_sup7,
    step_pim1_establishment,
    step_review_pim1,
    step_pim2_assessment,
    step_review_pim2,
    step_reu1_assets,
    step_review_reu1,
)

# QEMU firmware emulation test (L2)
from yuleosh.pipeline.step_handlers.test_qemu import QemuTestHandler

# C coverage gate check (L2)
from yuleosh.pipeline.step_handlers.c_coverage_gate import coverage_gate_step

# Fault Injection testing (SWE.5 / SWE.6)
from yuleosh.pipeline.step_handlers.fault_inject import step_fault_injection

# KG Merge Gate (KG-42) — 第九轮: 扩展为 CM Gate（小仓）
from yuleosh.knowledge_graph.merge_gate import step_merge_gate

from yuleosh.pipeline.stages import _check_llm_key

# 编排层 22 Gate（方案 B, 2026-08-19）
from yuleosh.pipeline.gates import (
    DETERMINISTIC_GATE_PAIRS,
    GATES,
    MERGED_REVIEW_KEYS,
    validate_gates_contract,
    write_gate_summary,
)


# Lazy import for step class registry
# Sprint 3 eliminated the dual-path; always use legacy step functions
_have_step_classes = False


__all__ = [
    "step_spec_check",
    "step_super_analysis",
    "step_sys_requirements",
    "step_sys_architecture",
    "step_sys_verification",
    "step_sys_integration",
    "step_sys_validation",
    "step_review_sys",
    "step_hermes_prd",
    "step_internal_review",
    "step_claude_arch",
    "step_claude_dev",
    "step_test_planning",
    "step_claude_test",
    "step_codex_verify",
    "step_claude_review",
    "step_review_arch",
    "step_review_code",
    "step_review_selftest",
    "step_integration_test",
    "step_hermes_review",
    "step_final_report",
    "step_review_prd",
    "step_review_misra_ci",
    "step_review_development",
    "step_review_test_coverage",
    "step_review_linker",
    "step_review_startup",
    "step_review_rtos",
    "step_review_memory",
    "step_review_stack",
    "step_review_mmio",
    "step_review_critical_safety",
    "step_review_interrupt",
    "step_review_nvm",
    "step_review_watchdog",
    "step_review_timing",
    "step_verify_loop",
    "step_code_review_unified",
    "step_review_embedded_build",
    "step_review_embedded_runtime",
    "step_review_embedded_peripheral",
    "step_review_embedded_realtime",
    "step_qemu_verify",
    "step_fault_injection",
    "step_merge_gate",
    "step_test_qualification",
    "step_c_unit_test",
    "step_risk_assessment",
    "step_review_risk",
    "step_acq4_monitoring",
    "step_review_acq4",
    "step_reu2_reuse",
    "step_review_reu2",
    "step_pim3_improvement",
    "step_review_pim3",
    "step_spl2_release",
    "step_review_spl2",
    "QemuTestHandler",
    "qemu_run",
    "coverage_gate_step",
    "PIPELINE_STEPS",
    "GATES",
    "write_gate_summary",
    "validate_gates_contract",
    "_check_llm_key",
    "_resolve_handler",
]


def _resolve_handler(step_key: str, legacy_fn) -> callable:
    """Return the legacy step function (Sprint 3 eliminated the dual-path)."""
    return legacy_fn


# Create handler instances for pipeline step registration
qemu_run = QemuTestHandler()


# ═══════════════════════════════════════════════════════════════
# yuleOSH Pipeline — ASPICE V-Model 对齐（30 子步骤执行层）
#
# 2026-08-19 老板八轮拍板（checkpoint v9）: 合理下限合并，不牺牲能力。
# 36 → 24 步；旧 handler 文件保留不删（子逻辑复用）；外部 agent 独立
# 超时/重试保留（verify-loop 内部 codex-verify 仍独立调用）；
# P0 门禁（review-critical-safety）独立步骤；--from-step 按 30 步编号。
# M1（2026-10-08）: 头部插入 SYS 系统层 6 步（G0），补齐 V 模型左半
# （SYS.1~SYS.5 系统需求/架构/验证/集成/确认），贯通需求→开发→测试。
#
# 编排层 22 Gate 视图见 yuleosh.pipeline.gates.GATES（对外稳定契约）。
# ═══════════════════════════════════════════════════════════════
_STEP_ROWS = [
    # ── G0 系统层 (SYS.1~SYS.5, V 模型左半) — M1 / Phase A ──
    # 确定性生成 + 确定性评审（非 LLM 判绿）；产物 docs/system-*.md 与
    # aspice_sys_v3.1.yaml evidence 路径对齐。sys-req-review 为确定性门禁。
    ("sys-requirements", "小明", "系统需求获取 (SYS.1)", step_sys_requirements),
    ("sys-architecture", "Claude", "系统架构设计 (SYS.2)", step_sys_architecture),
    ("sys-verification", "小克", "系统验证规划 (SYS.3)", step_sys_verification),
    ("sys-integration", "小克", "系统集成测试规划 (SYS.4)", step_sys_integration),
    ("sys-validation", "小明", "系统确认 (SYS.5)", step_sys_validation),
    ("sys-req-review", "小克", "系统需求/架构评审 (确定性门禁)", step_review_sys),

    # ── G1 SWE.1 Requirements ──────────────────────────────
    ("spec-check", "小明", "OpenSpec 合规检查", step_spec_check),
    ("super-analysis", "小明", "S.U.P.E.R 启动分析",
     _resolve_handler("super-analysis", step_super_analysis)),
    ("prd", "Hermes", "产品需求分析",
     _resolve_handler("prd", step_hermes_prd)),
    ("prd-review", "小马", "PRD 质量审查",
     _resolve_handler("prd-review", step_review_prd)),

    # ── G2 SWE.2 Architecture Design ───────────────────────
    ("architecture", "Claude", "架构设计",
     _resolve_handler("architecture", step_claude_arch)),
    ("arch-review", "小克", "架构审查", step_review_arch),

    # ── G3 SWE.3 Detailed Design & Code ────────────────────
    ("development", "Claude", "开发计划与代码实现",
     _resolve_handler("development", step_claude_dev)),
    ("development-review", "小克", "开发产物审查", step_review_development),
    ("codegen-deploy", "小明", "代码产物部署",
     step_codegen_deploy),
    ("internal-code-review", "小克", "代码实现预审", step_review_code),

    # ── G4 方案评审（外部 agent）───────────────────────────
    # 2026-08-19 三轮决策: claude-review 提前到 test-planning 前 —
    # 方案评审应在测试规划前完成（评审结论注入 test-planning prompt）
    ("claude-review", "Claude", "Claude 方案评审 (外部 agent)", step_claude_review),

    # ── G5 测试规划 ────────────────────────────────────────
    # 挪后: 读 claude-review 结论（blockers/suggestions 注入 prompt）
    ("test-planning", "Claude", "测试规划",
     _resolve_handler("test-planning", step_test_planning)),
    # 2026-11-16 CL2 真跑: 流水线只"执行"测试从不"生成"测试 → 覆盖永远 0%。
    # test-case-gen 产结构化用例（RTM join），test-codegen 产可执行 C 测试。
    ("test-case-gen", "小克", "结构化测试用例生成 (RTM)",
     step_test_case_gen),
    ("test-codegen", "小克", "单元测试代码生成 (SWE.4 覆盖证据)",
     step_test_codegen),

    # ── G6 SWE.4 Unit Testing ──────────────────────────────
    # verify-loop = 合并 self-test + codex-verify（内部顺序调用, 任一 failed → failed）
    # 2026-12-13 评审独立性: self-test-review 拆为独立步骤，归 verifier(Codex)，
    # 不再由生产者小克自审。
    ("verify-loop", "小克", "自测 + Codex 验证 (合并)", step_verify_loop),
    ("self-test-review", "Codex", "自测结果独立审查", step_review_selftest),
    ("c-unit-test", "小克", "C 单元测试 (Unity)", step_c_unit_test),

    # ── G7 SWE.5 Integration Testing ───────────────────────
    # code-review 超集 = 集成审查 + 4 嵌入式专项组（build/runtime/peripheral/realtime）
    ("code-review", "小克", "集成代码审查 + 嵌入式专项 (合并超集)",
     step_code_review_unified),
    # misra-review 前置（测试前评估，避免测试白跑）
    ("misra-review", "小马", "MISRA 合规审查",
     _resolve_handler("misra-review", step_review_misra_ci)),
    ("integration-test", "小克", "接口集成测试", step_integration_test),
    # qemu-verify = 合并 qemu-run + c-coverage-gate
    ("qemu-verify", "小克", "QEMU 仿真 + 覆盖率门禁 (合并)", step_qemu_verify),
    # coverage-review 保持测试后（依赖覆盖率数据）
    ("coverage-review", "小马", "测试覆盖审查",
     _resolve_handler("coverage-review", step_review_test_coverage)),

    # ── G8 安全门禁 ────────────────────────────────────────
    # ⛔ P0 CRITICAL GATE: 确定性 cppcheck 非 LLM，保留独立阻断
    ("review-critical-safety", "小明", "关键安全异常阻塞检查 (P0 GATE)",
     step_review_critical_safety),
    ("fault-injection", "小克", "故障注入测试 (SWE.5/SWE.6)", step_fault_injection),

    # ── G9 合并门禁（CM Gate, 小仓）────────────────────────
    # 第九轮决策 (2026-08-19): merge-gate 扩展为 CM Gate — KG 图一致性/
    # 置信度检查 + 4 项确定性 CM 检查（工作区/提交规范/产物泄漏/部署护栏）
    ("merge-gate", "小仓", "CM Gate — KG 一致性 + 仓库管理检查", step_merge_gate),

    # ── G10 SWE.6 Qualification Testing ────────────────────
    ("test-qualification", "小明", "合格性测试", step_test_qualification),

    # ── G11 VAL.1 Product Validation ───────────────────────
    ("val-validation", "小明", "产品确认计划/报告 (VAL.1)", step_val_validation),
    ("val-review", "小克", "产品确认评审 (确定性门禁)", step_review_val),

    # ── G12 MAN.6 Measurement ──────────────────────────────
    ("measurement", "小仓", "测量计划/报告 (MAN.6)", step_measurement),
    ("measurement-review", "小克", "测量评审 (确定性门禁)", step_review_measurement),

    # ── G13 MAN.5 Risk Management ──────────────────────────
    ("risk-assessment", "小仓", "风险评估与登记 (MAN.5)", step_risk_assessment),
    ("risk-review", "小克", "风险评审 (确定性门禁)", step_review_risk),

    # ── G14 ACQ.4 Supplier Monitoring ──────────────────────
    ("acq4-monitoring", "小仓", "供应商监控 (ACQ.4)", step_acq4_monitoring),
    ("acq4-review", "小克", "供应商监控评审 (确定性门禁)", step_review_acq4),

    # ── G15 REU.2 Reuse Management ─────────────────────────
    ("reu2-reuse", "小仓", "复用识别与评估 (REU.2)", step_reu2_reuse),
    ("reu2-review", "小克", "复用评审 (确定性门禁)", step_review_reu2),

    # ── G16 PIM.3 Process Improvement ──────────────────────
    ("pim3-improvement", "小仓", "过程改进 (PIM.3)", step_pim3_improvement),
    ("pim3-review", "小克", "过程改进评审 (确定性门禁)", step_review_pim3),

    # ── G17 HWE.1~HWE.4 硬件工程 ─────────────────────────
    # 范围由客观文件信号识别（链接脚本/CubeMX/板级目录/CAN 矩阵/启动代码）；
    # 无信号即如实记录「无硬件范围」，不臆造条目。验证结论须引用真实证据。
    ("hwe1-requirements", "小仓", "硬件需求分析 (HWE.1)", step_hwe1_requirements),
    ("hwe1-review", "小克", "硬件需求评审 (确定性门禁)", step_review_hwe1),
    ("hwe2-design", "小仓", "硬件设计 (HWE.2)", step_hwe2_design),
    ("hwe2-review", "小克", "硬件设计评审 (确定性门禁)", step_review_hwe2),
    ("hwe3-implementation", "小仓", "硬件实现核对 (HWE.3)", step_hwe3_implementation),
    ("hwe3-review", "小克", "硬件实现评审 (确定性门禁)", step_review_hwe3),
    ("hwe4-verification", "小仓", "硬件验证 (HWE.4)", step_hwe4_verification),
    ("hwe4-review", "小克", "硬件验证评审 (确定性门禁)", step_review_hwe4),

    # ── G18 MLE.1~MLE.4 机器学习工程 ─────────────────────
    # 范围由模型文件/训练脚本/数据集目录识别；「已评估」须引用含非空
    # metrics 的评估证据文件，训练指标只由人工填写。
    ("mle1-requirements", "小仓", "机器学习需求分析 (MLE.1)", step_mle1_requirements),
    ("mle1-review", "小克", "机器学习需求评审 (确定性门禁)", step_review_mle1),
    ("mle2-approach", "小仓", "机器学习方案 (MLE.2)", step_mle2_approach),
    ("mle2-review", "小克", "机器学习方案评审 (确定性门禁)", step_review_mle2),
    ("mle3-training", "小仓", "机器学习训练记录 (MLE.3)", step_mle3_training),
    ("mle3-review", "小克", "机器学习训练评审 (确定性门禁)", step_review_mle3),
    ("mle4-evaluation", "小仓", "机器学习评估 (MLE.4)", step_mle4_evaluation),
    ("mle4-review", "小克", "机器学习评估评审 (确定性门禁)", step_review_mle4),

    # ── G19 SUP 支持过程 ──────────────────────────────────
    ("sup1-quality", "小仓", "质量保证计划 (SUP.1)", step_sup1_quality),
    ("sup1-review", "小克", "质量保证评审 (确定性门禁)", step_review_sup1),
    ("sup8-config", "小仓", "配置管理与基线 (SUP.8)", step_sup8_config),
    ("sup8-review", "小克", "配置管理评审 (确定性门禁)", step_review_sup8),
    ("sup9-problem", "小仓", "问题与缺陷记录 (SUP.9)", step_sup9_problem),
    ("sup9-review", "小克", "问题解决评审 (确定性门禁)", step_review_sup9),
    ("sup10-change", "小仓", "变更请求记录 (SUP.10)", step_sup10_change),
    ("sup10-review", "小克", "变更请求评审 (确定性门禁)", step_review_sup10),

    # ── G20 MAN 管理过程 ────────────────────────────────
    ("man1-charter", "小仓", "项目章程 (MAN.1)", step_man1_charter),
    ("man1-review", "小克", "项目章程评审 (确定性门禁)", step_review_man1),
    ("man2-requirements", "小仓", "需求基线与变更 (MAN.2)", step_man2_requirements),
    ("man2-review", "小克", "需求管理评审 (确定性门禁)", step_review_man2),
    ("man3-project", "小仓", "项目计划与里程碑 (MAN.3)", step_man3_project),
    ("man3-review", "小克", "项目管理评审 (确定性门禁)", step_review_man3),
    ("man4-quality", "小仓", "质量管理 (MAN.4)", step_man4_quality),
    ("man4-review", "小克", "质量管理评审 (确定性门禁)", step_review_man4),

    # ── G21 ACQ/SPL 采购与供应 ─────────────────────────────
    ("acq1-preparation", "小仓", "采购准备 (ACQ.1)", step_acq1_preparation),
    ("acq1-review", "小克", "采购准备评审 (确定性门禁)", step_review_acq1),
    ("acq2-selection", "小仓", "供应商选择 (ACQ.2)", step_acq2_selection),
    ("acq2-review", "小克", "供应商选择评审 (确定性门禁)", step_review_acq2),
    ("acq3-contract", "小仓", "合同协议 (ACQ.3)", step_acq3_contract),
    ("acq3-review", "小克", "合同协议评审 (确定性门禁)", step_review_acq3),
    ("spl1-tendering", "小仓", "供方投标 (SPL.1)", step_spl1_tendering),
    ("spl1-review", "小克", "供方投标评审 (确定性门禁)", step_review_spl1),

    # ── G22 SUP 扩展支持过程 ──────────────────────────────
    ("sup2-verification", "小仓", "验证 (SUP.2)", step_sup2_verification),
    ("sup2-review", "小克", "验证评审 (确定性门禁)", step_review_sup2),
    ("sup3-validation", "小仓", "确认 (SUP.3)", step_sup3_validation),
    ("sup3-review", "小克", "确认评审 (确定性门禁)", step_review_sup3),
    ("sup4-joint-review", "小仓", "联合评审 (SUP.4)", step_sup4_joint_review),
    ("sup4-review", "小克", "联合评审门禁 (确定性)", step_review_sup4),
    ("sup5-audit", "小仓", "审计 (SUP.5)", step_sup5_audit),
    ("sup5-review", "小克", "审计评审 (确定性门禁)", step_review_sup5),
    ("sup6-evaluation", "小仓", "产品评价 (SUP.6)", step_sup6_evaluation),
    ("sup6-review", "小克", "产品评价评审 (确定性门禁)", step_review_sup6),
    ("sup7-documentation", "小仓", "文档管理 (SUP.7)", step_sup7_documentation),
    ("sup7-review", "小克", "文档管理评审 (确定性门禁)", step_review_sup7),

    # ── G23 PIM/REU 组织过程 ──────────────────────────────
    ("pim1-establishment", "小仓", "过程建立 (PIM.1)", step_pim1_establishment),
    ("pim1-review", "小克", "过程建立评审 (确定性门禁)", step_review_pim1),
    ("pim2-assessment", "小仓", "过程评估 (PIM.2)", step_pim2_assessment),
    ("pim2-review", "小克", "过程评估评审 (确定性门禁)", step_review_pim2),
    ("reu1-assets", "小仓", "复用资产管理 (REU.1)", step_reu1_assets),
    ("reu1-review", "小克", "复用资产评审 (确定性门禁)", step_review_reu1),

    # ── G24 SPL.2 Product Release ──────────────────────────
    ("spl2-release", "小仓", "产品发布清单 (SPL.2)", step_spl2_release),
    ("spl2-review", "小克", "发布评审 (确定性门禁)", step_review_spl2),
    ("final-report", "小明", "最终报告", step_final_report),
]

# ── 评审独立性：developer 不得承担评审 ───────────────────────────────
# 2026-12-13：修复「小克（developer）既生产又评审」的角色冲突。小克 名下的
# ``*-review`` 步骤统一改由 verifier（Codex）承担。这里只改**角色归属**，
# 不改执行通道：确定性解析 / 工具链子进程 / LLM 自评审仍由
# ``verification_independence.CHANNEL_MAP`` 如实分级，两者不互相替代。
_REVIEWER_AGENT = "Codex"
_DEVELOPER_AGENT = "小克"

_OWNED_ROWS = [
    (
        key,
        _REVIEWER_AGENT
        if agent == _DEVELOPER_AGENT and key.endswith("-review")
        else agent,
        name,
        handler,
    )
    for key, agent, name, handler in _STEP_ROWS
]

# ── 合并：确定性「生成 + 门禁」对（2026-12-13 精简）─────────────────
# 36 对步骤同进程、同输入、同 Gate，门禁只对产物做结构化校验（不调 LLM）。
# 拆成两个节点只增加 checkpoint 与中间态，不增加判断力，故合并为一步。
# 门禁照常执行并写独立证据文件；任一半失败 → 整步失败（原 Gate 的 AND 语义）。
_ROW_BY_KEY = {row[0]: row for row in _OWNED_ROWS}


def _generation_then_gate(generator, gate):
    """把生成步骤与其确定性门禁合并为单个 handler。"""

    def _merged(session):
        output = generator(session)
        gate(session)
        return output

    _merged.__name__ = getattr(generator, "__name__", "merged_step")
    _merged.__doc__ = getattr(generator, "__doc__", None)
    return _merged


PIPELINE_STEPS = []
for _key, _agent, _name, _handler in _OWNED_ROWS:
    if _key in MERGED_REVIEW_KEYS:
        continue
    _gate_key = DETERMINISTIC_GATE_PAIRS.get(_key)
    if _gate_key is not None:
        _handler = _generation_then_gate(_handler, _ROW_BY_KEY[_gate_key][3])
        _name = f"{_name}（生成+门禁）"
    PIPELINE_STEPS.append((_key, _agent, _name, _handler))


def _step_keys() -> list[str]:
    """Return the ordered step keys of PIPELINE_STEPS."""
    return [s[0] for s in PIPELINE_STEPS]
