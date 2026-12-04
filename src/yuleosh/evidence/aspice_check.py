"""
yuleOSH ASPICE Gap Check — Interactive compliance checklist (C1).

Provides ``aspice_gap_check()`` that runs the existing ``ComplianceChecker``
but formats output as **"what you're missing"** (gap-oriented) rather than
"what I found".  Organized by SWE.1~SWE.6, showing each BP and actionable
steps to close the gap.

Usage:
    from yuleosh.evidence.aspice_check import aspice_gap_check
    report = aspice_gap_check(project_dir)
    print(report)

CLI:
    yuleosh ev check [--project-dir <path>] [--format markdown|json]
"""

import json
import os
from pathlib import Path
from typing import Optional

# @req RS-005

from yuleosh.compliance.compliance_checker import ComplianceChecker
from yuleosh.compliance.profile import load_profile, ProfileNotFoundError, ProfileError


# 默认合规标准 profile（A1-08：gap check 改读 profile）
_DEFAULT_PROFILE = "aspice_v3.1"

# P2: 完整评估域组合 —— 工程过程(SWE) + 系统过程(SYS) + 支持/管理(SUP/MAN)
# + 确认(VAL) + 度量/风险(MAN.5/6) + 管理支撑(ACQ/REU/PIM/SPL) + 硬件/机器学习(HWE/MLE)。
# 传入 ComplianceChecker(profile_names=...) 即可单次遍历覆盖全部过程域。
# ``aspice_sup_man_v3.1`` 置于末尾: 其 SUP.1/8/9/10 与 MAN.3 为 4-BP 完整版,
# 覆盖 ``aspice_support_mgmt_v3.1`` 中同名的 2-BP 旧定义（_merge_profiles 后加载者优先）。
ASPICE_FULL_PROFILES = [
    "aspice_v3.1",
    "aspice_sys_v3.1",
    "aspice_support_mgmt_v3.1",
    "aspice_mgmt_support_v3.1",
    "aspice_val_v3.1",
    "aspice_man_v3.1",
    "aspice_hwe_mle_v3.1",
    "aspice_sup_man_v3.1",
    # 剩余 13 域（ACQ.1~3 / SPL.1 / SUP.2~7 / PIM.1~2 / REU.1）；
    # 各域键与既有 profile 不冲突，合并安全。
    "aspice_remaining_v3.1",
]


# ------------------------------------------------------------------ #
# Gap-oriented messages for each BP: what to DO, not what you have
# ------------------------------------------------------------------ #

_FIX_GUIDANCE: dict[str, list[str]] = {
    # SWE.1 — Software Requirements Analysis
    "SWE.1.BP1": [
        "📄 创建 `docs/software-requirements.md` 或 `docs/requirements.md`",
        "🔖 每条需求分配唯一标识符（REQ-xxx），包含 SHALL 语句",
        "🔗 将每条需求追溯至系统需求",
    ],
    "SWE.1.BP2": [
        "📂 在 `specs/` 目录下按功能区域组织需求文件",
        "🏷️  为每条需求定义属性（优先级、状态）",
    ],
    "SWE.1.BP3": [
        "📝 创建 `docs/impact-analysis.md`，记录变更影响分析",
        "📊 每次需求变更时更新影响分析，覆盖进度、资源和风险",
    ],

    # SWE.2 — Software Architectural Design
    "SWE.2.BP1": [
        "🏗️  创建 `docs/architecture.md` 或 `ARCHITECTURE.md`，覆盖全部软件需求",
        "🧩 明确组件边界和接口定义",
    ],
    "SWE.2.BP2": [
        "📐 在 `include/` 目录中定义外部接口的头文件",
        "📏 接口规范中包括数据类型和范围定义",
    ],
    "SWE.2.BP3": [
        "🔍 创建 `docs/architecture-review.md`，记录架构审查过程",
        "✅ 审查发现项需跟踪至闭环",
    ],

    # SWE.3 — Software Detailed Design and Unit Construction
    "SWE.3.BP1": [
        "💻 确保 `src/` 目录包含全部源代码",
        "📏 遵循已定义的编码规范（.clang-format / pyproject.toml）",
        "✂️  每个函数保持单一职责，鼓励函数 < 50 行",
    ],
    "SWE.3.BP2": [
        "🧪 在 `tests/` 目录为每个软件单元创建单元测试",
        "🔀 测试覆盖正常、边界和错误条件",
        "🔗 测试用例需可追溯至需求",
    ],
    "SWE.3.BP3": [
        "📋 创建 `docs/design-review.md`，记录每个组件的设计审查",
        "✅ 审查覆盖正确性、一致性和可测试性",
    ],

    # SWE.4 — Software Unit Verification
    "SWE.4.BP1": [
        "🧪 运行全部单元测试并确认 100% 通过",
        "📊 语句覆盖率 ≥ 80%（运行 coverage trend 检查）",
        "🌿 分支/条件覆盖率 ≥ 70%",
        "⚙️  在 `.yuleosh/ci/` 中配置 CI 执行记录",
    ],
    "SWE.4.BP2": [
        "📎 创建需求→单元测试的追溯矩阵（运行 `yuleosh evidence pack`）",
        "🔄 保持追溯矩阵最新，每次需求变更后重新生成",
    ],
    "SWE.4.BP3": [
        "📝 记录失败测试的分析结果和修复计划",
        "🔄 定义回归测试策略（建议在 ci-config.yaml 中配置）",
    ],

    # SWE.5 — Software Integration and Integration Test
    "SWE.5.BP1": [
        "📄 创建 `docs/integration-strategy.md`，定义集成序列",
        "🧩 识别所需的桩/驱动（stubs/drivers）",
    ],
    "SWE.5.BP2": [
        "🔧 确保集成构建每次成功",
        "📋 遵循已定义的集成策略进行集成",
    ],
    "SWE.5.BP3": [
        "🧪 在 `tests/integration/` 中创建集成测试",
        "🔀 集成测试覆盖组件间接口和数据流",
        "✅ 全部集成测试通过",
    ],

    # SWE.6 — Software Qualification Test
    "SWE.6.BP1": [
        "📄 创建 `docs/qualification-strategy.md`，覆盖所有需求",
        "🎯 为每条需求定义验收标准",
    ],
    "SWE.6.BP2": [
        "🧪 运行全部合格性测试并确认通过",
        "🎯 在目标环境或等效环境中执行测试",
        "📦 归档测试证据（运行 `yuleosh audit evidence`）",
    ],
    "SWE.6.BP3": [
        "📎 创建需求→合格性测试的追溯（验收矩阵）",
        "📊 运行 `yuleosh evidence pack` 生成需求覆盖率报告",
        "🔍 标识并记录覆盖缺口",
    ],
    # SUP.1 — Quality Assurance
    "SUP.1.BP1": [
        "📄 创建 `docs/qa-plan.md`，定义质量保证计划（评审、审计、门禁）",
        "🔖 明确 QA 角色、审计频率与出口准则",
    ],
    "SUP.1.BP2": [
        "📋 在 `.osh/ci/qa-audit.json` 记录 QA 审计结果",
        "🔄 每个里程碑至少执行一次独立 QA 审计",
    ],
    "SUP.1.BP3": [
        "📝 在 `docs/review-records.md` 记录工作产品评审结果",
        "✅ 评审发现项跟踪至闭环",
    ],

    # SUP.8 — Configuration Management
    "SUP.8.BP1": [
        "🔧 确保项目使用版本控制系统（git）管理全部配置项",
        "📂 源代码、文档、构建脚本均纳入版本控制",
    ],
    "SUP.8.BP2": [
        "🏷️ 在 `releases/` 目录管理发布基线",
        "🔖 每次发布打 tag，基线可追溯",
    ],

    # SUP.9 — Problem Resolution
    "SUP.9.BP1": [
        "📄 创建 `docs/known-issues.md`，记录问题与缺陷",
        "🔖 每个问题分配唯一 ID、描述、严重度与状态",
    ],
    "SUP.9.BP2": [
        "✅ 在 `docs/known-issues.md` 记录问题修复与关闭证据",
        "🔄 定期审查未关闭问题，推动闭环",
    ],

    # SUP.10 — Change Request Management
    "SUP.10.BP1": [
        "📄 创建 `docs/change-requests.md`，记录变更请求",
        "🔖 每个 CR 分配唯一 ID、标题、状态",
    ],
    "SUP.10.BP2": [
        "📊 在 `docs/change-requests.md` 记录 CR 分析与决策",
        "✅ 变更实施后更新状态并追溯至受影响的工作产品",
    ],

    # MAN.1 — Project Management
    "MAN.1.BP1": [
        "📄 创建 `docs/project-plan.md`，含进度计划与里程碑",
        "🔖 定义 WBS 分解、出口准则与负责人",
    ],
    "MAN.1.BP2": [
        "📊 在 `docs/project-plan.md` 记录进度跟踪与偏差",
        "🔄 定期更新项目状态，对比计划与实际",
    ],

    # MAN.2 — Requirements Management
    "MAN.2.BP1": [
        "📄 确保 `docs/requirements.md` 建立需求基线",
        "🔖 需求纳入版本控制，变更可追溯",
    ],
    "MAN.2.BP2": [
        "📊 记录需求变更历史与版本信息",
        "🔗 需求变更追溯至受影响的设计、代码与测试",
    ],

    # MAN.3 — Risk Management
    "MAN.3.BP1": [
        "📄 创建 `docs/risk-register.md`，记录已识别风险",
        "🔖 每个风险含 ID、描述、可能性、影响与缓解措施",
    ],
    "MAN.3.BP2": [
        "📊 在 `docs/risk-register.md` 记录风险评估与处置进展",
        "🔄 定期审查风险登记册，更新状态",
    ],
}

_DEFAULT_FIX = [
    "📋 查看过程组文档，确认此 BP 的产出物",
    "📎 检查 `.osh/evidence/` 中是否已有部分证据",
]


def apply_project_scope(report: dict, project_dir: str, scope: dict | None = None) -> dict:
    """Filter the existing checker report and attach the shared scope declaration."""
    from yuleosh.pipeline.scope import (
        STANDARD_CLAIM, load_scope_for_evidence, scope_declaration,
    )

    scope = scope or load_scope_for_evidence(project_dir)
    if scope["configured"]:
        selected = set(scope["process_ids"])
        known_processes = set(scope["process_ids"]) | set(scope["unselected_process_ids"])
        sections = {}
        for key, section in (report.get("swe_sections") or {}).items():
            process_id = str(section.get("id") or "")
            # Non-ASPICE custom profiles have no catalogue entry and retain their
            # explicit profile behaviour; all known ASPICE processes obey scope.
            if process_id in selected or process_id not in known_processes:
                sections[key] = section
        report["swe_sections"] = sections
        summary = {"total_bps": 0, "passed": 0, "partial": 0, "failed": 0}
        for section in sections.values():
            for bp in section.get("base_practices") or []:
                summary["total_bps"] += 1
                status = bp.get("status")
                summary["passed" if status == "✅" else "partial" if status == "⚠️" else "failed"] += 1
        report["summary"] = summary
    declaration = scope_declaration(scope)
    report["scope"] = scope
    report["uncovered_processes"] = declaration["uncovered_processes"]
    report["not_applicable_processes"] = []
    report["standard_claim"] = dict(STANDARD_CLAIM)
    return report


def aspice_gap_check(
    project_dir: str = None,
    output_format: str = "markdown",
    template_path: Optional[str] = None,
    profile_name: Optional[str] = None,
    profile_names: Optional[list] = None,
) -> str:
    """Run ASPICE gap-oriented compliance check (A1-08: profile 驱动).

    Instead of saying "what exists", this function reports **what is
    still missing** — organized by SWE.1~SWE.6, per BP, with actionable
    remediation steps.

    Parameters
    ----------
    project_dir : str, optional
        Project root directory. Defaults to OSH_HOME or CWD.
    output_format : str
        ``"markdown"`` (default) or ``"json"``.
    template_path : str, optional
        [向后兼容] 显式 yaml 模板路径；若提供则优先生效。
    profile_name : str, optional
        单 profile 名（不含 .yaml）。显式指定时经 ``load_profile`` 加载。
        默认 ``None`` —— 使用 ``ASPICE_FULL_PROFILES`` 组合评估
        （SWE + SYS + SUP/MAN），覆盖全 V 模型。
    profile_names : list, optional
        多 profile 合并评估（P2）。优先级高于 ``profile_name``。

    Returns
    -------
    str
        Formatted gap report (Markdown or JSON).

    Raises
    ------
    ProfileNotFoundError
        当 ``profile_name`` 对应的 profile 不存在时透传（调用方可据此提示清单）。
    """
    if project_dir is None:
        project_dir = os.environ.get("OSH_HOME", os.getcwd())

    # 构造 ComplianceChecker：template_path 优先，否则 profile_names（多 profile
    # 合并评估，P2），再否则显式 profile_name（单 profile 向后兼容），
    # 默认使用 ASPICE_FULL_PROFILES（SWE+SYS+SUP/MAN 组合评估）。
    if template_path:
        checker = ComplianceChecker(
            project_dir=project_dir,
            template_path=Path(template_path),
        )
    elif profile_names:
        checker = ComplianceChecker(project_dir=project_dir, profile_names=profile_names)
    elif profile_name is not None:
        profile = load_profile(profile_name)
        checker = ComplianceChecker(project_dir=project_dir, profile=profile)
    else:
        checker = ComplianceChecker(
            project_dir=project_dir, profile_names=ASPICE_FULL_PROFILES,
        )
    report = checker.run()
    report = apply_project_scope(report, str(project_dir))

    if output_format == "json":
        return _format_gap_json(report)

    return _format_gap_markdown(report, project_dir)


def _format_gap_markdown(report: dict, project_dir: str) -> str:
    """Format gap check as Markdown — what you're MISSING, not what you have."""
    lines = [
        "# 🔍 yuleOSH ASPICE Compliance Gap Check",
        "",
        f"> **项目**: `{report['project_dir']}`",
        f"> **标准**: {report['standard']} v{report['version']}",
        f"> **生成时间**: {report['generated_at']}",
        "",
        "---",
        "",
    ]

    summary = report["summary"]

    if report.get("scope"):
        scope = report["scope"]
        lines.extend([
            "## 项目范围与标准声明",
            "",
            f"- Profile: `{scope['profile']}`（configured={scope['configured']}）",
            f"- 实际过程: {', '.join(scope['process_ids'])}",
            f"- 裁剪依据: {scope['reason']}",
            f"- 操作者: {scope['actor']}",
            f"- 未覆盖过程: {', '.join(report['uncovered_processes']) or '无'}",
            "- 未选择项仍为 not-run/not-covered，**不是官方 ASPICE N/A**。",
            "- 所有 BP/GP 检查均为 yuleOSH custom/partial/unverified，非官方完整映射或能力等级结论。",
            "",
        ])

    # ── Executive summary (gap-oriented) ─────────────────────────────────
    bps_not_fully_passed = summary["partial"] + summary["failed"]
    lines.append("## 📊 概要")
    lines.append("")
    lines.append(f"| 指标 | 数量 |")
    lines.append(f"|:-----|-----:|")
    lines.append(f"| 总 BP 数 | {summary['total_bps']} |")
    lines.append(f"| ✅ 完全就绪 | {summary['passed']} |")
    lines.append(f"| ⚠️  部分就绪 | {summary['partial']} |")
    lines.append(f"| ❌ 缺失/未开始 | {summary['failed']} |")
    lines.append("")

    if bps_not_fully_passed == 0:
        lines.append("🎉 **所有 Base Practices 均已就绪！**")
        lines.append("")
    else:
        lines.append(
            f"🚩 **{bps_not_fully_passed} 个 Base Practice 尚待补齐** — "
            f"详见下方逐项检查"
        )
        lines.append("")

    lines.append("---")
    lines.append("")

    # ── Per-SWE gap breakdown ────────────────────────────────────────────
    for swe_key in sorted(report["swe_sections"].keys()):
        section = report["swe_sections"][swe_key]
        swe_id = section["id"]
        swe_title = section["title"]
        description = section.get("description", "").strip()

        # Count gaps in this SWE
        gap_bps = [bp for bp in section["base_practices"] if bp["status"] != "✅"]

        lines.append(f"## {swe_id}: {swe_title}")
        if description:
            lines.append(f"> {description}")
            lines.append("")
        lines.append(f"**状态**: {len(gap_bps)}/{len(section['base_practices'])} BP 尚待补齐")
        lines.append("")

        for bp in section["base_practices"]:
            bp_id = bp["id"]
            bp_title = bp["title"]
            status = bp["status"]
            passed = bp["passed_checks"]
            total = bp["total_checks"]

            if status == "✅":
                # Fully passed — brief acknowledgment
                lines.append(f"### {bp_id}: {bp_title}")
                lines.append("")
                lines.append(f"**状态**: ✅ 已就绪 ({passed}/{total})")
                lines.append("")
                continue

            # GAP — show what's missing
            gap_count = total - passed
            lines.append(f"### {bp_id}: {bp_title}")
            lines.append("")
            lines.append(
                f"**状态**: {'⚠️  部分就绪' if status == '⚠️' else '❌ 缺失'} "
                f"({gap_count}/{total} 项未通过)"
            )
            lines.append("")

            # Show which checks failed
            lines.append("**❌ 缺失项**:")
            lines.append("")
            for detail in bp.get("details", []):
                if detail.startswith("  ❌"):
                    lines.append(f"- {detail.replace('  ❌ ', '').strip()}")
            lines.append("")

            # Show fix guidance
            fix_steps = _FIX_GUIDANCE.get(bp_id, _DEFAULT_FIX)
            lines.append("**✅ 修复步骤**:")
            lines.append("")
            for step in fix_steps:
                lines.append(f"- {step}")
            lines.append("")

            # Add yuleOSH CLI hints
            lines.append("**💡 相关 CLI 命令**:")
            lines.append("")
            _add_cli_hints(lines, bp_id)
            lines.append("")

        lines.append("---")
        lines.append("")

    # ── Footer with CLI summary ──────────────────────────────────────────
    lines.append("## 🚀 快速启动")
    lines.append("")
    lines.append("```bash")
    lines.append("# 生成证据包（补齐多数 BP 证据）")
    lines.append("yuleosh evidence pack")
    lines.append("")
    lines.append("# 生成 CL2 审计证据包")
    lines.append("yuleosh audit evidence")
    lines.append("")
    lines.append("# 查看覆盖趋势")
    lines.append("yuleosh coverage trend")
    lines.append("")
    lines.append("# 查看 MISRA 违规趋势")
    lines.append("yuleosh misra trend")
    lines.append("")
    lines.append("# 查看 KPI 仪表盘")
    lines.append("yuleosh kpi status")
    lines.append("```")
    lines.append("")
    lines.append("---")
    lines.append("*报告由 yuleOSH ASPICE Gap Check 生成*")

    return "\n".join(lines)


def _add_cli_hints(lines: list[str], bp_id: str) -> None:
    """Add context-sensitive CLI hints for each BP."""
    bp_to_cli = {
        "SWE.1.BP1": (
            "`yuleosh spec validate docs/requirements.md` — 验证需求文件"
        ),
        "SWE.1.BP2": (
            "`yuleosh spec diff old.md new.md` — 对比需求变更"
        ),
        "SWE.2.BP1": (
            "`yuleosh pipeline run specs/spec.md` — 生成架构分析"
        ),
        "SWE.2.BP2": (
            "`yuleosh review task interface` — 审查接口设计"
        ),
        "SWE.3.BP1": (
            "`yuleosh review auto` — 自动审查代码"
        ),
        "SWE.3.BP2": (
            "`yuleosh test c --create-suite` — 创建 C 单元测试脚手架"
        ),
        "SWE.4.BP1": (
            "`yuleosh coverage trend` — 查看测试覆盖率趋势"
        ),
        "SWE.4.BP2": (
            "`yuleosh traceability matrix` — 生成追溯矩阵"
        ),
        "SWE.4.BP3": (
            "`yuleosh audit evidence` — 收集审计证据"
        ),
        "SWE.5.BP1": (
            "`yuleosh coverage c` — 查看集成覆盖率"
        ),
        "SWE.5.BP3": (
            "`yuleosh ci run 25` — 运行集成测试层"
        ),
        "SWE.6.BP1": (
            "`yuleosh ci run 3` — 运行合格性测试层"
        ),
        "SWE.6.BP2": (
            "`yuleosh audit evidence` — 归档测试证据"
        ),
        "SWE.6.BP3": (
            "`yuleosh evidence pack` — 生成完整证据包"
        ),
    }
    cli = bp_to_cli.get(bp_id)
    if cli:
        lines.append(f"- {cli}")
    lines.append("- 查阅 `yuleosh --help` 获取全部命令")


def _format_gap_json(report: dict) -> str:
    """Format gap check as JSON."""
    summary = report["summary"]
    summary["bps_not_fully_passed"] = summary["partial"] + summary["failed"]

    gap_detail: list[dict] = []
    for swe_key in sorted(report["swe_sections"].keys()):
        section = report["swe_sections"][swe_key]
        for bp in section["base_practices"]:
            if bp["status"] != "✅":
                gap_detail.append({
                    "swe_id": section["id"],
                    "swe_title": section["title"],
                    "bp_id": bp["id"],
                    "bp_title": bp["title"],
                    "status": bp["status"],
                    "failed_checks": bp["failed_checks"],
                    "total_checks": bp["total_checks"],
                    "missing_items": [
                        d.replace("  ❌ ", "").strip()
                        for d in bp.get("details", [])
                        if d.startswith("  ❌")
                    ],
                    "fix_steps": _FIX_GUIDANCE.get(bp["id"], _DEFAULT_FIX),
                })

    result = {
        "project_dir": report["project_dir"],
        "standard": report["standard"],
        "version": report["version"],
        "generated_at": report["generated_at"],
        "summary": summary,
        "gaps": gap_detail,
    }
    for key in ("scope", "uncovered_processes", "not_applicable_processes", "standard_claim"):
        if key in report:
            result[key] = report[key]
    return json.dumps(result, indent=2, ensure_ascii=False, default=str)
