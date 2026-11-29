# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""test-planning / final-report 输出契约（P2）。

通用机制见 ``artifact_contract``；本模块只声明章节集，供
``prompts.build_*_prompt`` 渲染骨架、``step_test_planning`` /
``step_final_report`` 做结构校验与定向补全。
"""

from __future__ import annotations

from yuleosh.pipeline.artifact_contract import ArtifactContract, SectionSpec

# ---------------------------------------------------------------------------
# test-plan-v1 — 与 build_test_planning_prompt 的既有四章要求一致
# ---------------------------------------------------------------------------

TEST_PLANNING_CONTRACT_VERSION = "test-plan-v1"

TEST_PLANNING_SECTIONS: tuple[SectionSpec, ...] = (
    SectionSpec("01", "strategy", "1. 测试策略 (Test Strategy)", 150, 1500),
    SectionSpec(
        "02",
        "traceability",
        "2. 测试用例-需求追溯矩阵 (Test Case → Requirement Traceability Matrix)",
        200,
        3500,
    ),
    SectionSpec("03", "coverage", "3. 覆盖目标 (Coverage Targets)", 80, 900),
    SectionSpec("04", "environment", "4. 测试环境 (Test Environment)", 100, 1000),
)

TEST_PLANNING_CONTRACT = ArtifactContract(
    "test-planning", TEST_PLANNING_CONTRACT_VERSION, TEST_PLANNING_SECTIONS
)

# ---------------------------------------------------------------------------
# report-v1 — 与 build_final_report_prompt 的既有五章要求一致
# ---------------------------------------------------------------------------

FINAL_REPORT_CONTRACT_VERSION = "report-v1"

FINAL_REPORT_SECTIONS: tuple[SectionSpec, ...] = (
    SectionSpec("01", "summary", "1. 执行摘要 (Executive Summary)", 80, 800),
    SectionSpec("02", "result", "2. Pipeline 结果 (Pipeline Result)", 80, 900),
    SectionSpec("03", "findings", "3. 关键发现 (Key Findings)", 100, 1200),
    SectionSpec("04", "artifacts", "4. 产物清单 (Artifact Inventory)", 60, 1000),
    SectionSpec("05", "next-steps", "5. 后续行动 (Next Steps)", 60, 900),
)

FINAL_REPORT_CONTRACT = ArtifactContract(
    "final-report", FINAL_REPORT_CONTRACT_VERSION, FINAL_REPORT_SECTIONS
)
