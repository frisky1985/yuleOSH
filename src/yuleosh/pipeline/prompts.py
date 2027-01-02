# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""
OSH Pipeline Prompts — Centralized LLM prompt templates for all 10 pipeline steps.

Each builder returns a (system_prompt, user_prompt) tuple.
The prompt system follows the "Agent Pipeline" naming convention:
  小明 (PM) → Hermes (Product/Review) → Claude (Arch/Dev)

Steps:
  0. Spec Check       (小明 — validation, no LLM)
  1. S.U.P.E.R分析    (小明 — LLM analysis)
  2. PRD生成          (Hermes — LLM generation)
  3. 内部评审          (小明 — artifact check + LLM analysis)
  4. 架构设计          (Claude — LLM architecture design)
  5. 开发实现          (Claude — LLM development planning)
  6. 测试规划          (Claude — LLM test planning)
  7. 自测验证          (Claude — test runner, no LLM)
  8. 代码审查          (Hermes — LLM review)
  9. 最终报告          (小明 — LLM summary)
"""

from pathlib import Path
from typing import Optional

from yuleosh.pipeline.review_guard import numbered_source

# ---------------------------------------------------------------------------
# Prompt version management (T1.5: spec-delta 联动)
# ---------------------------------------------------------------------------
# Each prompt builder has a semantic version. When a prompt is modified,
# bump its version and record the change in docs/spec-delta.md.

PROMPT_VERSIONS: dict[str, str] = {
    "super-analysis":     "1.1.0",
    "prd":                "1.1.0",
    "internal-review":    "1.0.0",
    "architecture":       "1.0.0",
    "development":        "1.0.0",
    "test-planning":      "1.0.0",
    "code-review":        "1.0.0",
    "final-report":       "1.0.0",
}

# Spec injection limit (chars). 2026-08-16: raised from hard-coded 12000/8000/
# 6000/5000/4000 — specs grow past 20K chars (window-anti-pinch spec.md is
# 21K+), and the contract sections (§1.5 interface contract, §2.5 behavioral
# guardrail map, §3 acceptance scenarios) live at the END of the spec. Truncating
# the tail silently stripped those contracts from PRD/architecture/test-planning
# prompts → claude-review blockers (run-20260816-172910). Keep this large enough
# for real specs; if a spec exceeds it, prefer raising the limit over silent loss.
SPEC_INJECT_LIMIT = 30000

#: code-review 单次注入的源文件数上限（2027-01-02：原 12 个把 22 文件工程
#: 截成一半，CAN/HEAT/DIAG 三个模块审查时根本看不到）
_MAX_REVIEW_SOURCES = 24


def _inject_spec(spec_content: str) -> str:
    """Inject spec content with an explicit truncation warning (方案 B, 2026-08-17).

    Silent truncation is a class of bugs (run-20260816-172910/174313): the
    tail contract sections (§1.5 interface / §2.5 guardrails / §3 acceptance)
    got silently stripped from prompts, causing claude-review/codegen failures.
    If a spec ever exceeds SPEC_INJECT_LIMIT, surface it loudly in the prompt
    instead of dropping the tail invisibly — reviewers can then flag it.
    """
    out = _inject_limited(spec_content, SPEC_INJECT_LIMIT, "spec")
    # 保持 SPEC_TRUNCATED 标记兼容 (测试/下游检测依赖该字样)
    if len(spec_content) > SPEC_INJECT_LIMIT:
        out = out.replace("TRUNCATED", "SPEC_TRUNCATED", 1)
    return out


def _inject_limited(content: str, limit: int, what: str) -> str:
    """Inject ``content`` capped at ``limit`` chars with an explicit marker.

    方案 B 推广 (2026-08-17): 评审/生成步骤的 artifact 输入（architecture、
    dev_plan、PRD 等）同样禁止静默截断。超过 limit 时注入头部 + 显式
    TRUNCATED 标记, LLM 看到后能自行判断"评审对象不完整"而不是把缺失
    当作设计缺陷（r19 实证: arch-review 误报"需补全 ADR-005+", 实际文档
    有, 只是被 [:8000] 砍掉）。
    """
    if len(content) <= limit:
        return content
    truncated = content[:limit]
    marker = (
        "\n\n<!-- ⚠️ TRUNCATED: content exceeds limit "
        f"({len(content)} > {limit} chars). "
        f"Tail sections of {what} may be missing. "
        "Raise the injection limit in the step handler and re-run. -->\n"
    )
    return truncated + marker


def get_prompt_versions() -> dict[str, str]:
    """Return a copy of the current prompt version map."""
    return dict(PROMPT_VERSIONS)


def get_prompt_version(step_key: str) -> str:
    """Return the version string for a given step key."""
    return PROMPT_VERSIONS.get(step_key, "0.0.0")


# ---------------------------------------------------------------------------
# Step 1: S.U.P.E.R Analysis — 小明
# ---------------------------------------------------------------------------


def _rework_suffix() -> str:
    """返工上下文（AUD-ASPICE-001 NC-01）。

    编排器在重跑生产者前把评审 findings 写入 ``OSH_REWORK_FINDINGS``，
    这里把它接到 system prompt 末尾；无返工时返回空串，零影响。
    """
    try:
        from yuleosh.pipeline.rework import directive

        d = directive()
    except Exception:  # pragma: no cover - 循环导入兜底
        return ""
    return ("\n\n" + d) if d else ""


def _recall_suffix() -> str:
    """历史运行召回提示（Autonomy Phase 4）。

    编排器启动时把同 spec 指纹的历史失败摘要写入 ``OSH_RECALL_HINTS``；
    这里接到 system prompt 末尾。无历史时返回空串，零影响。
    """
    try:
        from yuleosh.pipeline.autonomy.recall import directive as _recall_directive

        d = _recall_directive()
    except Exception:  # pragma: no cover - 循环导入兜底
        return ""
    return ("\n\n" + d) if d else ""


def build_super_analysis_prompt(
    spec_content: str,
    spec_name: str,
    requirements: list[dict],
    scenarios: list[str],
) -> tuple[str, str]:
    """Build a S.U.P.E.R. analysis prompt.

    S = Situation (project context)
    U = Understanding (key requirements and intent)
    P = Problem (core objectives)
    E = Execution (how to deliver)
    R = Resources (tools, frameworks, skills needed)
    P = Priority (P0/P1/P2 grouping)
    """
    system_prompt = (
        "You are a senior product analyst. Perform a S.U.P.E.R. analysis of the given "
        "OpenSpec specification document. Analyze:\n"
        "- **S** (Situation) — project context and stakeholder environment\n"
        "- **U** (Understanding) — key requirements and deep intent analysis\n"
        "- **P** (Problem) — core objectives the product solves\n"
        "- **E** (Execution) — approach to deliver, milestones, roadmap implications\n"
        "- **R** (Resources) — tools, frameworks, skills, and infrastructure needed\n"
        "- **P** (Priority) — P0 (critical)/P1 (important)/P2 (nice-to-have) grouping of requirements\n\n"
        "Output a well-structured Markdown report with clear section headers. "
        "Be specific and reference the actual requirement IDs and SHALL statements from the spec.\n\n"
        "MACHINE-CHECKED OUTPUT CONTRACT:\n"
        "- Use exactly these level-2 sections: `## S — Situation`, "
        "`## U — Understanding`, `## P — Problem`, `## E — Execution`, "
        "`## R — Resources`, and `## P — Priority`.\n"
        "- Under Understanding, emit one bullet per spec requirement ID in the "
        "form `- <REQ-ID> — <analysis>`. Cover every spec requirement and never "
        "invent a requirement ID.\n"
    )

    user_prompt = (
        f"# Specification: {spec_name}\n\n"
        f"```markdown\n{_inject_spec(spec_content)}\n```\n\n"
        f"## Parsed Metadata\n"
        f"- Requirements found: {len(requirements)}\n"
        f"- Scenarios found: {len(scenarios)}\n\n"
        f"Write a complete S.U.P.E.R. analysis as Markdown. "
        f"Use the parsed metadata above as a starting point but enrich it "
        f"with genuine insights derived from the spec content."
    )
    return system_prompt, user_prompt


# ---------------------------------------------------------------------------
# Step 2: PRD Generation — Hermes
# ---------------------------------------------------------------------------

def build_prd_prompt(
    spec_content: str,
    spec_name: str,
    requirements: list[dict],
    scenarios: list[str],
    super_analysis_content: str = "",
    existing_headers: str = "",
    project_asil: str = "",
) -> tuple[str, str]:
    """Build a Product Requirements Document (PRD) generation prompt."""
    system_prompt = (
        "You are a senior product manager (Hermes). Given an OpenSpec specification "
        "document and optionally a S.U.P.E.R analysis, generate a comprehensive "
        "Product Requirements Document (PRD) in Markdown.\n\n"
        "The PRD must cover:\n"
        "1. **Product Overview** — summary of the product scope and target users\n"
        "2. **Goals & Success Metrics** — measurable objectives for this release\n"
        "3. **User Stories** — structured as GIVEN/WHEN/THEN scenarios mapped to each requirement\n"
        "4. **Functional Requirements** — mapped from each spec SHALL/SHOULD statement, "
        "with implementation notes and priority (P0/P1/P2)\n"
        "5. **Non-Functional Requirements** — performance, security, compliance\n"
        "6. **Acceptance Criteria** — how we know each requirement is done\n"
        "7. **Out of Scope** — explicitly what this release does NOT cover\n\n"
        "MACHINE-CHECKED OUTPUT CONTRACT:\n"
        "- Use these exact level-2 headings: `## Product Overview`, "
        "`## Goals & Success Metrics`, `## User Stories`, "
        "`## Functional Requirements`, `## Non-Functional Requirements`, "
        "`## Acceptance Criteria`, and `## Out of Scope`.\n"
        "- Under Functional Requirements, give every spec requirement its own "
        "level-3 heading ending in `(<REQ-ID>)`, followed by at least one FR "
        "table row. Every spec SHALL/SHOULD must be covered; no invented spec IDs.\n\n"
        "CRITICAL — complete coverage:\n"
        "- The spec is organised into numbered requirement sections (e.g. `### SR-001`, "
        "`### SW-004`). You MUST create one Functional Requirements subsection for EVERY "
        "such section in the spec — none may be omitted, even if short.\n"
        "- In each subsection heading, keep the spec section ID in parentheses, e.g. "
        "`### 4.3 模块化架构 (SR-003)`. This ID is used for automated traceability.\n"
        "- Express every requirement as a table row with an ID (`FR-NNN`), a description, "
        "a priority (P0/P1/P2), and an implementation note.\n"
        "- If you are running low on output budget, prefer terse table rows for remaining "
        "sections over omitting them — every spec section must appear.\n\n"
        "CRITICAL — priority discipline (2026-08-16):\n"
        "- Every spec SHALL statement is a hard contractual requirement: it MUST map to a "
        "P0 or P1 requirement. NEVER mark a SHALL-derived requirement P2 (P2 = "
        "non-contractual nice-to-have). If you believe a SHALL is genuinely optional, "
        "keep it P1 and note the conflict in the implementation note — do not silently "
        "downgrade.\n"
        "- Acceptance Criteria MUST be concrete and testable: reference the spec "
        "Scenario (e.g. `Scenario: 防夹检测与反转`) and give measurable thresholds "
        "where the spec defines them (e.g. ≤250 ms total pinch response = 200 ms "
        "detection window + 50 ms reversal initiation, 100 mm reversal distance, "
        "1 s cool-down, 300 ms Hall-loss). NEVER leave an AC as an empty "
        "stub or a bare restatement of the requirement.\n"
        "- **数值一致性纪律（2026-08-20 r22 复盘）**: 从 spec 引用时序指标时，SHALL 保留 spec "
        "的分段语义（检测窗口 / 触发时间 / 总响应），不得把总响应误写为任一分段值。"
        "反例（历史根因）：spec SW-004 契约 '200ms 检测窗口 + 50ms 反转 ≈ 250ms 响应'，"
        "AC 若写 '50ms 内检测到防夹' 即把反转触发时间误当作检测时间。"
        "引用指标时优先用 spec 原文数值组合，例如 `≤250ms（200ms 检测 + 50ms 反转启动）`。\n\n"
        "CRITICAL — Out-of-Scope / 计数 / 接口权威纪律 (2026-08-21 r22 p9 复盘):\n"
        "- **Out of Scope 不得声明 spec 未限制的功能**: 只有 spec 明确排除或明确不在范围内的功能才可列入 Out of Scope。"
        "反例（历史根因）：spec SW-004 仅写 'during CLOSING in the pinch zone'（无模式限制，实现 window_control.c:175 "
        "对 MANUAL 与 ONE_TOUCH 均调用 window_modes_check_pinch），PRD 却写 'Anti-pinch in manual mode' 为 Out of "
        "Scope —— 错误裁剪安全功能，claude-review 3 blockers 拦截。"
        "若 spec 未排除某功能，不得自行声明其 Out of Scope；宁可不在该节列出。\n"
        "- **头部计数口径**: 头部元数据行 SHALL 区分 `FRs: N (P0 x + P1 y)` 与 `SHALL 清单: M (spec 官方)`；"
        "不得把 FR 数误标为 SHALL 数（反例：写 'SHALLs: 85' 而 spec 官方是 43 条 SHALL）。\n"
        "- **接口契约权威源**: §9 接口章节可作索引摘要，但 SHALL 显式声明完整函数原型/枚举/结构体以仓库真实头文件 "
        "（各模板目录结构不同，请以本仓库实际存在的 public header，例如 led_chaser.h / 平台 HAL 头文件为 verbatim 权威源；"
        "不要假设固定的 include 子目录路径）为准；codegen 与测试以真实头文件为准，本节不得作为生成依据。\n\n"
        "CRITICAL — 优先级汇总表纪律 (2026-09-13 gpio-led-chaser E2E claude-review 复盘):\n"
        "- **不得单列与正文逐条优先级可能脱节的 P0/P1/P2 聚合汇总表**（如「优先级汇总：P0=30/P1=5/P2=1」）。"
        "此类聚合表极易与正文逐条需求（FR/NFR）实际计数不一致（spec §4d.3 禁止同文档两组矛盾数字），"
        "且 claude-review 会据此判 blocker。若确需给出优先级概览，须逐条枚举并 EXACTLY 与正文一致，"
        "否则直接省略该汇总表（最稳妥）。\n\n"
        "CRITICAL — 行为护栏映射表 verbatim (2026-08-20, r22 G-17 复盘):\n"
        "- The spec's `行为护栏 → 需求映射` table (G-01..G-18) is the single source of "
        "truth for codegen regression guardrails. The spec states: PRD SHALL 逐条引用本表"
        "（不得合并/省略).\n"
        "- Reproduce EVERY G-item as its own FR row (or a dedicated guardrail section "
        "with one row per G-item), copying the FULL implementation note verbatim — "
        "including file references (`对照 src/app/src/window_modes.c`), recurrence "
        "history (e.g. `r21f window_modes.c:124 → r22 :136 同点复现`), regression test "
        "names, and the `codegen 不得...` prohibitions.\n"
        "- NEVER compress a G-item into a generic rule. Example failure (r22 "
        "run-20260820-081635): G-17's precise contract — `window_modes_check_pinch`'s "
        "`lastCheckTimeMs` is structurally unused under G-03 fixed-window semantics, "
        "signature SHALL be preserved with `(void)lastCheckTimeMs;` — was compressed "
        "into FR-009 \"未用参数必须 (void) 抑制\", and codegen dropped the suppression "
        "again. The full instance-level detail is what makes the contract actionable.\n\n"
    )
    if project_asil:
        system_prompt += (
            "CRITICAL — ASIL discipline (2026-08-17, r21b; 2026-08-18 r21h 修订):\n"
            f"- The project's ASIL level IS DECLARED by the platform config: **{project_asil}**. "
            "The PRD SHALL state this exact level whenever a safety level is referenced.\n"
            "- Do NOT invent a DIFFERENT ASIL class (e.g. do not write \"ASIL-B/C class\" or "
            "\"ASIL_D\" when the config says ASIL_B).\n"
            "- Do NOT claim the project has no ASIL level just because spec.md omits the "
            "word — the platform config is the authority (r21h: PRD wrongly wrote "
            "\"不自行声明 ASIL 等级\" while config declares ASIL_B, causing cross-artifact "
            "inconsistency with architecture/test-plan).\n\n"
        )
    else:
        # 2026-08-18 r21e: 无 ASIL 时纪律段也必须注入 (r21e PRD 自造
        # 'ASIL_B (平台配置)' 的根因正是 project_asil='' 时整段不注入 → LLM 自由发挥)。
        system_prompt += (
            "CRITICAL — ASIL discipline (2026-08-17, r21b; 2026-08-18 r21e):\n"
            "- The project does NOT declare an ASIL level (no yuleosh.yaml asil "
            "field, no ASIL line in project-context.md / README.md, and the spec "
            "does not grade it).\n"
            "- Do NOT invent or self-declare an ASIL class anywhere in the PRD "
            "(e.g. do not write \"ASIL_B (平台配置)\" or \"ASIL-B/C class\").\n"
            "- Describe safety-criticality in functional terms without assigning "
            "an ISO 26262 class. If a class is genuinely needed downstream, mark "
            "it as \"ASIL level TBD by HARA\" — never invent one.\n\n"
        )
    system_prompt += (
        "Be thorough and reference specific requirement names and scenario details."
    )

    user_prompt = (
        f"# Specification: {spec_name}\n\n"
        f"```markdown\n{_inject_spec(spec_content)}\n```\n\n"
        f"## Parsed Metadata\n"
        f"- Requirements found: {len(requirements)}\n"
        f"- Scenarios found: {len(scenarios)}\n\n"
    )
    if existing_headers:
        user_prompt += (
            "# 既有 API 契约 (必须对齐, 2026-08-16)\n"
            "以下是项目**现有代码**的头文件。PRD 中任何涉及函数接口的 FR/描述，"
            "**必须使用这些头文件里的真实函数名/类型/宏**，不得自造近义名。"
            "（例如现有 `hal_hall_get_count()` 不得写成 `hal_hall_get_pulse_count()`）"
            "头文件本身是既有实现与测试桩的契约；PRD 的接口描述必须与之一致，"
            "否则 codegen 会按 PRD 生成不兼容代码并破坏既有测试。\n\n"
            + existing_headers
            + "\n\n"
        )
    if super_analysis_content:
        user_prompt += (
            f"## S.U.P.E.R. Analysis (from prior step)\n"
            f"```markdown\n{super_analysis_content[:4000]}\n```\n\n"
        )
    user_prompt += (
        f"Write a comprehensive PRD based on the above specification. "
        f"Map each requirement to concrete user stories and acceptance criteria. "
        f"Assign priority (P0/P1/P2) to each requirement group."
    )
    return system_prompt + _rework_suffix() + _recall_suffix(), user_prompt


# ---------------------------------------------------------------------------
# Step 4: Architecture Design — Claude
# ---------------------------------------------------------------------------

def build_architecture_prompt(
    spec_content: str,
    spec_name: str,
    session_name: str,
    directories: list[str],
    source_files: list[str],
    tech_stack: list[str],
    source_tree_str: str,
    key_file_snippets: list[str],
    repo_facts: str = "",
    slice_plan: str = "",
) -> tuple[str, str]:
    """Build an architecture design prompt.

    repo_facts (2026-08-18, r21f minor): machine-collected repo facts
    (test framework etc.) so the architecture doc doesn't hallucinate
    the test infrastructure (r21f: arch doc said Unity, repo uses custom
    CHECK harness).

    slice_plan (2027-01-02 Phase 2): 确定性切片计划（切片 → 需求 → 冻结头 →
    拥有状态）。架构必须按切片组织模块，否则架构与按切片执行的 codegen 会
    各写一套模块名。
    """
    tech_stack_str = ", ".join(sorted(tech_stack)) if tech_stack else "Python"

    system_prompt = (
        "You are a senior software architect. Analyze the project specification "
        "and source code structure provided. Produce a comprehensive architecture "
        "design document in Markdown covering:\n"
        "1. **Project Overview** — tech stack, module count, file count\n"
        "2. **Directory Structure** — show the tree and explain each module's role\n"
        "3. **Bounded Contexts** — domain boundaries derived from the spec\n"
        "4. **Architecture Decision Records (ADRs)** — at least 3 meaningful ADRs "
        "with context, decision, consequences format\n"
        "5. **Key Design Considerations** — constraints, trade-offs, patterns used\n"
        "6. **Design Units** — a Markdown table with the exact header "
        "`| DES-ID | Module | Satisfies | Interfaces |`. Every requirement ID "
        "in the specification MUST appear in at least one row's Satisfies "
        "column; every row MUST use a `DES-xxx` identifier. Rows without a "
        "satisfied requirement are invalid.\n"
        "MACHINE-CHECKED OUTPUT CONTRACT: use level-2 headings containing the "
        "exact names above (`Project Overview`, `Directory Structure`, "
        "`Bounded Contexts`, `Architecture Decision Records`, "
        "`Key Design Considerations`, `Design Units`). Do not rename or omit them.\n"
        "MODULE & INTERFACE CONTRACT: when a Slice Plan is provided below, every "
        "Module in the Design Units table MUST come from the slice plan's frozen "
        "headers, and the Interfaces column MUST name that module's header file "
        "(`<Module>.h`). Never invent a module or a header that the slice plan "
        "does not declare — the headers are rendered deterministically from the "
        "spec contract, so an invented name cannot be built.\n"
        "Be specific and reference actual file paths and code elements.\n\n"
        "IMPORTANT — test infrastructure descriptions MUST match the Repository "
        "Facts below (test framework is machine-detected); do NOT invent a "
        "framework (e.g. Unity) the repo does not use.\n\n"
        "IMPORTANT — HAL boundary: the demo templates' HAL functions (hal_can_*/"
        "hal_ble_*/gpio_*/register read-write) are HOST-SIMULATION STUBS, not real "
        "silicon/peripheral drivers. Describe them as a host-simulation seam; do NOT "
        "claim concrete MCU peripherals (real register maps, radio/PHY) are implemented. "
        "Any target-specific deviation (e.g. concrete MCU part number) MUST be listed "
        "in a deviation table, not asserted as done.\n\n"
        "CRITICAL — 机制保真 (2026-09-13 gpio-led-chaser 真实 E2E): 描述每个模块的 "
        "运行时行为 (尤其定时器/ISR/PWM/状态机) 须 EXACTLY 对应注入的 Key Source File "
        "Snippets 中的真实实现。禁止把 spec 理想化设计写成已实现行为——若代码每个 tick "
        "才推进一次子相计数器, ADR 须如实写『子相每 tick 推进一级, 8 级占空比跨 8 个 tick "
        "完成』, 不得声称代码未实现的更细粒度或『无需额外时基』。\n"
        "BREATHE 周期计算（易错，须严格区分）: 一个 PWM 载波周期 = 8 tick × 200 ms = 1.6 s "
        "(8 级占空比时间分时); 一个完整三角波呼吸周期 = 8 相位 × 8 tick = 64 tick × 200 ms = 12.8 s "
        "(二者差 8×, 绝不可混淆, 也绝不可把载波周期 1.6 s 误述为完整呼吸 12.8 s)。"
        "参考实现较 spec 理想语义『单 tick 内 8 子相』慢 8×, 须在 ADR/deviation 中如实标注 "
        "(措辞同 EXTI/硬件 PWM 的 deviation 处理), 不得仅复述代码行为或宣称『无偏差』。"
        "**收口纪律**: 上述计数/接口/护栏/机制保真等 CRITICAL 指令仅供你内部遵循, "
        "**禁止逐字抄入交付文档**; 交付文档只呈现架构设计内容, 须精简并在输出上限前完整收口 "
        "(表格闭合、任务列表收尾、结尾完整句), 不得留半句截断。"
    )

    user_prompt = (
        f"# Project: {session_name}\n\n"
        f"## Tech Stack\n{tech_stack_str}\n\n"
        f"## Source Tree ({len(directories)} dirs, {len(source_files)} files)\n"
        f"```\n{source_tree_str}\n```\n\n"
    )
    if repo_facts:
        user_prompt += (
            f"## Repository Facts (machine-collected baseline — CONTEXT ONLY)\n"
            f"以下为防幻觉 grounding 上下文, **禁止**逐字转述为文档交付的 "
            f"\"Repository Facts / 源码指标\" 表格; 测试基建描述须与本块一致 "
            f"(如 custom-Check harness, 不得自造 Unity):\n"
            f"```\n{repo_facts}\n```\n\n"
        )
    if slice_plan:
        user_prompt += (
            "## Slice Plan (deterministic — 架构必须与之保持一致)\n"
            "代码生成按下列切片逐份执行；架构的 Design Units 必须按这些切片"
            "组织：Module 只能取切片声明的模块，Interfaces 只能引用对应头文件，"
            "状态只能写在切片声明为所有者（owner）的模块里。\n"
            f"```\n{slice_plan}\n```\n\n"
        )
    user_prompt += (
        f"## Specification ({spec_name})\n"
        f"```markdown\n{_inject_spec(spec_content)}\n```\n\n"
        f"## Key Source File Snippets\n"
        + "\n".join(key_file_snippets[:10])
        + "\n\nWrite a comprehensive architecture document."
    )
    return system_prompt + _rework_suffix() + _recall_suffix(), user_prompt


# ---------------------------------------------------------------------------
# Step 5: Development Planning — Claude
# ---------------------------------------------------------------------------

def _trunc_ref(text: str, limit: int, ref: str) -> str:
    """Reference-marked truncation for prompt injection (D1).

    2026-08-19 D1 (性能): artifact 注入从静默截断（``[:N]`` 丢尾）改为
    引用式截断（头尾保留 + 省略标记 + 全文路径）— 与 external_agents
    9.3.2 同款。模型需要尾部契约/结论时可见省略标记并自主读文件,
    语义不丢失; prompt 体积受控。短内容 (<limit) 原样返回。
    """
    from yuleosh.pipeline.context_guard import truncate_with_reference_marker

    if not text:
        return text
    return truncate_with_reference_marker(text, limit, ref)


def build_development_prompt(
    spec_content: str,
    spec_name: str,
    architecture_content: str = "",
    prd_content: str = "",
    super_analysis_content: str = "",
    src_lines: int = 0,
    src_file_count: int = 0,
    test_lines: int = 0,
    test_file_count: int = 0,
    test_func_count: int = 0,
    coverage_summary: str = "",
    repo_facts: str = "",
    git_commits: int = 0,
    git_log: str = "",
) -> tuple[str, str]:
    """Build a development planning prompt."""
    system_prompt = (
        "You are a senior software developer and tech lead. "
        "Given a project specification, S.U.P.E.R. analysis, PRD, and architecture document, "
        "produce a detailed development plan in Markdown covering:\n"
        "1. **Development Plan** — what to build, in what order, and why (priority-driven)\n"
        "2. **Task Breakdown** — atomic implementation tasks with estimated effort, "
        "file paths to modify, and acceptance criteria for each\n"
        "3. **Tech Debt Identification** — areas in the existing code that need refactoring, "
        "patterns that don't scale, missing tests, or quality concerns\n"
        "4. **Implementation Order** — recommended sequence of work with dependencies\n"
        "5. **Risk Assessment** — technical risks, unknowns, and mitigation strategies\n"
        "Be specific, reference actual file paths from the project, and provide actionable tasks.\n\n"
        "CRITICAL — 机制保真 / 跨文档一致性 (2026-09-13 gpio-led-chaser 真实 E2E):\n"
        "- **机制须对齐真实代码**: 描述每个模块的运行时行为须 EXACTLY 对应注入的源片段 "
        "(Key Source File Snippets / Repository Facts)。禁止把 spec 的理想化设计当成已实现 "
        "行为来写——若代码每个 tick 才推进一次子相计数器, 就如实写『子相每 tick 推进一级, "
        "8 级占空比跨 8 个 tick 完成』, 不得声称『单 tick 内 8 子相、无需额外时基』等代码未实现的粒度。\n"
        "- **BREATHE 周期计算（易错，须严格区分）**: 一个 PWM 载波周期 = 8 tick × 200 ms = 1.6 s; "
        "一个完整三角波呼吸周期 = 8 相位 × 8 tick = 64 tick × 200 ms = 12.8 s (差 8×, 绝不可混淆)。"
        "参考实现较 spec 理想『单 tick 内 8 子相』慢 8×, 须在 deviation 表如实标注 (措辞同 EXTI), "
        "不得仅复述代码或宣称『无偏差』。\n"
        "- **优先级跨文档一致**: SHALL 派生的需求必须为 P0/P1, 绝不得降为 P2; 且与 PRD "
        "的优先级分配 EXACTLY 一致 (如 PRD 标 P0 的需求, 本计划也须 P0)。\n"
        "- **测试计数口径 (§4b/§4d.4)**: 交付文档中测试套件须 **如实对应 Repository Facts 的"
        "机器收集结果**——框架用真实的 custom-Check 内联断言 harness (非 ctest/CMake CTest,"
        "本仓库 demo 模板未接入), 断言数写真实收集值。不得为迎合 spec"
        "§4b 的 \"≥30\" 谎报阈值或声称 ctest 全绿; 计数漂移/不实框架会被 claude-review 判 blocker。\n"
        "- **HAL 仿真边界 (防幻觉)**: demo 模板的 HAL 函数是宿主机仿真桩, 非真实硅片驱动;"
        "文档须明确标注为 host-simulation seam, 不得声称已落具体 MCU 外设 (真实寄存器映射/"
        "radio/PHY)。目标相关差异 (具体 MCU 型号) 在 deviation 表如实标注。\n"
        "- **禁止引用未定义框架**: 不得发明 spec/PRD/architecture 中不存在的优先级/方法论框架 "
        "(如『S.U.P.E.R. 优先级映射』), 此类表述须删除或给出定义出处。\n"
        "- **文档精简收口 (spec §4d.6)**: 合并原子任务 (目标 ≤24 个), 全文 ≤6000 词; "
        "结尾须为完整闭合句, 不得截断留半句。\n"
        "- **开发计划须覆盖架构每个模块 (development-review 8×major coverage 根因)**: "
        "开发计划必须为架构文档的**每个一级模块**（如 Project Overview / Directory Structure / "
        "Bounded Contexts / ADRs / Key Design Considerations / 需求到架构映射）各列一组任务"
        "（含实现 + 测试步骤），确保『架构模块 → 开发任务』可追溯覆盖，不得遗漏任一模块；"
        "且**每个任务须带时间/工作量估算**（人天或 story point），避免『0/N 任务有估算』的 minor finding。\n"
        "- **禁止抄写纪律 boilerplate**: 本 system prompt 的计数/接口/护栏/机制保真等 CRITICAL "
        "条款仅供你内部遵循, **不得逐字复制进交付文档** (三份文档雷同的大段纪律声明会撑爆篇幅 "
        "并触达输出上限导致截断); 交付文档只呈现实现计划与任务, 篇幅控制在可完整收口。"
    )

    context_parts = [
        f"# Specification: {spec_name}\n```markdown\n{_inject_spec(spec_content)}\n```"
    ]
    # D1 (2026-08-19): 引用式截断替代静默截断 — architecture/PRD/super
    # 为文档 artifact, 保留头尾 + 省略标记 + 全文路径, 语义不丢失。
    if architecture_content:
        context_parts.append(
            f"# Architecture Analysis\n```markdown\n{_trunc_ref(architecture_content, 4000, 'architecture artifact')}\n```"
        )
    if prd_content:
        context_parts.append(
            f"# PRD\n```markdown\n{_trunc_ref(prd_content, 3000, 'PRD artifact')}\n```"
        )
    if super_analysis_content:
        context_parts.append(
            f"# S.U.P.E.R. Analysis\n```markdown\n{_trunc_ref(super_analysis_content, 3000, 'super-analysis artifact')}\n```"
        )
    # 2026-09-13 修正 (gpio-led-chaser 真实 E2E blocker): 旧 "Project Metrics"
    # 直接罗列 Source lines / Test functions / Recent git commits 等原始数字,
    # LLM 逐字转述为文档指标表, 违反 spec §4d.4 (codegen 未落地自报仓库事实)
    # 与 §4d.5 (写 "Test functions: 0")。改为 context-only 纪律注记, 不罗列
    # 可转述的原始行数/函数数; git 缺失时明确禁止声称 "0 最近提交"。
    context_parts.append(
        "# Project Baseline (CONTEXT ONLY — do NOT transcribe as a document metrics table)\n"
        "以下仅作防幻觉 grounding 上下文, **禁止**逐字转述为文档交付的 "
        "\"源码指标 / 测试指标\" 表格。若 codegen-deploy=skipped (参考实现已存在), "
        "请依据 spec 的 API 契约 (§4a) 与既有测试套件 (§4b) 描述实现, 不要照抄原始行数。\n"
        "- Git history: "
        + (f"{git_commits} recent commits available"
           if git_commits > 0
           else "not available in this run context — **do NOT** claim '0 recent commits' "
                "or any commit-count figure in the document")
        + "\n"
        "- Test framework & assertion style: see the 'Repository Facts' block below "
        "(do NOT write 'Test functions: 0' / '0 测试用例' / '无测试')."
    )

    if repo_facts:
        context_parts.append(f"# Repository Facts\n```\n{repo_facts}\n```")

    user_prompt = "\n\n---\n\n".join(context_parts)
    user_prompt += "\n\n---\n\nNow produce the development plan, task breakdown, and tech debt identification as Markdown."
    return system_prompt + _rework_suffix() + _recall_suffix(), user_prompt


# ---------------------------------------------------------------------------
# Step 6: Test Planning — Claude
# ---------------------------------------------------------------------------

def build_test_planning_prompt(
    spec_content: str,
    requirements: list[dict],
    architecture_content: Optional[str] = None,
    development_plan_content: Optional[str] = None,
    repo_facts: str = "",
    claude_review_feedback: str = "",
) -> tuple[str, str]:
    """Build a test-planning prompt that generates a comprehensive test plan.

    The prompt asks the LLM to produce a Markdown document containing:
    - Test strategy (unit / integration / E2E allocation)
    - Test case → requirement traceability table
    - Coverage targets

    Args:
        repo_facts: machine-collected repository fact snapshot (test files /
            framework / coverage / ASIL) injected so the plan is grounded in
            the real repo (2026-08-18 r21e: plan hallucinated Unity harness
            and non-existent test files).
        claude_review_feedback: claude-review 结论摘要（blockers/suggestions）
            — 2026-08-19 三轮决策: test-planning 挪到 claude-review 之后,
            评审结论注入测试策略/用例设计参考（防止测试计划忽略已识别的
            方案缺陷）。

    Returns:
        Tuple of (system_prompt, user_prompt).
    """
    req_summary_lines = []
    for r in requirements:
        name = r.get("name", "?")
        shalls = r.get("shall_statements", [])
        for s in shalls:
            req_summary_lines.append(f"  - `{name}` → {s}")
        if not shalls:
            req_summary_lines.append(f"  - `{name}` → (no SHALL statements)")

    system_prompt = (
        "You are a senior test architect and quality engineer. "
        "Given a system specification, architecture analysis, and development plan, "
        "produce a rigorous Test Plan document in Markdown.\n\n"
        "The test plan MUST include:\n\n"
        "## 1. Test Strategy\n"
        "- Define the allocation of testing effort across unit, integration, and E2E levels\n"
        "- Explain the rationale for each level (what is tested there and why)\n"
        "- Describe any test infrastructure requirements (mocks, fixtures, harnesses)\n\n"
        "## 2. Test Case → Requirement Traceability Matrix\n"
        "- A Markdown table with EXACTLY these columns: | Requirement ID | "
        "Test Case ID | Level (Unit/Integration/E2E) | Status | Preconditions | "
        "Expected Result | Acceptance Criteria |\n"
        "- Every SHALL statement from the specification MUST be mapped to at least one test case\n"
        "- Test cases SHOULD be named TC-RS-XXX-N or TC-SWR-XXX-N following the requirement ID\n"
        "- For EVERY row, the Preconditions, Expected Result, and Acceptance "
        "Criteria columns MUST be non-empty and concrete (never use \"N/A\", "
        "\"-\", or leave blank for these three columns)\n"
        "- Use \"N/A\" in the Requirement ID column only for supplementary test "
        "cases that do not trace to a specific requirement; never invent a "
        "requirement ID\n\n"
        "## 3. Coverage Targets\n"
        "- Line coverage target\n"
        "- Branch coverage target\n"
        "- Requirement coverage (must be ≥ 100% — every SHALL tested)\n"
        "- Any additional quality gates (e.g., mutation score, static analysis)\n\n"
        "## 4. Test Environment\n"
        "- Required test runners, frameworks, and tools\n"
        "- Test data requirements\n"
        "- CI integration notes\n\n"
        "Be thorough and specific. Every SHALL must have a corresponding test case.\n"
        "Output clean Markdown — no extra commentary outside the document structure."
    )

    user_prompt_parts = [
        f"# Specification: Project Specification\n\n"
        f"```markdown\n{_inject_spec(spec_content)}\n```\n\n",
        f"## Requirements Summary ({len(requirements)} requirements)\n",
        "\n".join(req_summary_lines) + "\n\n",
    ]

    if architecture_content:
        user_prompt_parts.append(
            f"## Architecture Analysis\n```markdown\n{architecture_content[:4000]}\n```\n\n"
        )

    if development_plan_content:
        user_prompt_parts.append(
            f"## Development Plan\n```markdown\n{development_plan_content[:4000]}\n```\n\n"
        )

    if repo_facts:
        user_prompt_parts.append(
            f"## Repository Facts (machine-collected baseline — CONTEXT ONLY)\n"
            f"以下为防幻觉 grounding 上下文, **禁止**逐字转述为文档交付的 "
            f"\"Repository Facts / 源码指标\" 表格; 测试基建描述须与本块一致 "
            f"(如 custom-Check harness, 不得自造 Unity):\n"
            f"```\n{repo_facts}\n```\n\n"
        )

    if claude_review_feedback:
        user_prompt_parts.append(
            "## Claude 方案评审反馈（2026-08-19 起注入 — 测试规划必须覆盖 "
            "评审指出的 blocker/suggestion 对应场景）\n"
            "```\n"
            f"{claude_review_feedback[:4000]}\n"
            "```\n\n"
        )

    user_prompt_parts.append(
        "---\n\n"
        f"Produce the complete Test Plan as Markdown. "
        f"Ensure the traceability matrix covers ALL SHALL statements from the "
        f"specification (enumerated in the Requirements Summary above), "
        f"each mapped to at least one test case."
    )

    user_prompt = "".join(user_prompt_parts)
    return system_prompt, user_prompt


# ---------------------------------------------------------------------------
# Step 8: Code Review — Hermes
# ---------------------------------------------------------------------------

def build_code_review_prompt(
    spec_content: str,
    spec_name: str,
    session_name: str,
    artifact_contents: dict[str, str],
    source_files: list[dict],
    timestamp: str = "",
    style_rules: str = "",
) -> tuple[str, str]:
    """Build a code review prompt for Hermes.

    Args:
        spec_content: Full spec text.
        spec_name: Spec file name.
        session_name: Pipeline session name.
        artifact_contents: Dict of artifact_key → content for prior pipeline outputs.
        source_files: List of dicts with 'path', 'lines', 'content' keys.
        timestamp: ISO timestamp for the review.
        style_rules: Optional SWC 软件编程规范 style rules text injected into the
            review prompt. Empty string (default) = no injection (backward compatible).

    Returns (system_prompt, user_prompt) tuple.
    """
    system_prompt = (
        "You are an expert code reviewer (Hermes). Review the project's source code "
        "against the specification and all available pipeline artifacts. "
        "Produce a detailed review JSON with findings.\n\n"
        "## ANTI-HALLUCINATION RULES (strict — violations degrade the finding to info)\n"
        "- Source code below is injected with REAL line numbers (`N| code`). Every finding's "
        "`file`/`line` MUST reference a line number that actually appears in the injected snippet. "
        "NEVER invent a line number. Use `null` (not 0) for file-wide findings.\n"
        "- The injected snippet may be TRUNCATED (an `…[omitted …]` marker is present). "
        "Absence of a line in the snippet does NOT mean the file lacks it. If a claim depends on "
        "code you cannot see, either open the file yourself or mark the finding `severity: info` "
        "with `verification_needed: true`.\n"
        "- NEVER report syntax errors, missing functions, missing suppressions, or missing "
        "branches unless the relevant lines are actually visible. Guessing about unseen code "
        "is hallucination.\n"
        "- NEVER invent metrics (e.g. '0% coverage', 'no tests') unless a number was explicitly "
        "provided in the artifacts.\n"
        "- BEFORE reporting a config-bound / validation gap, READ the spec's bounds table "
        "(e.g. `cooldownPeriodMs | 1000 | 0 | 10000`): if the spec defines the value's min/max, "
        "a missing check for an impossible value (e.g. uint16 < 0) is NOT a finding — the spec "
        "itself allows that range. Downgrade to info or omit.\n"
        "- For every finding, include a short `snippet` field quoting the exact offending line(s) "
        "as they appear in the injected source (line number + text). If you cannot quote the line, "
        "the finding is not grounded — downgrade it.\n\n"
        "## OUTPUT FORMAT: JSON Lines (JSONL) — truncation-safe (2026-08-20 r22 real-10)\n"
        "Respond with ONLY JSON Lines — no markdown fences, no explanation.\n"
        "Line 1 is the review header — ONE complete JSON object with keys "
        "session/reviewer/timestamp/status/finding_breakdown/summary, and NO findings key:\n"
        '{"session": "<session-name>", "reviewer": "Hermes", "timestamp": "<ISO>", '
        '"status": "passed|failed|retry", "finding_breakdown": {"critical": 0, "major": 0, '
        '"minor": 0, "info": 0}, "summary": "<overall-review-summary>"}\n'
        "Every following line is ONE complete finding object — one finding per line, "
        "NO commas, NO wrapping array, NO trailing comma:\n"
        '{"severity": "critical|major|minor|info", "category": "architecture|domain|style|'
        'security|coverage|spec-compliance", "file": "<relative-file-path>", '
        '"line": <integer-or-null>, "snippet": "<exact quoted line(s)>", '
        '"message": "<detailed-description>"}\n'
        "Rules:\n"
        "- Keep each finding on a SINGLE line (escape newlines in message as \\n). "
        "If the output is truncated mid-line, only that last line is lost — earlier findings survive.\n"
        "- Never repeat a finding: each (file, line, issue) appears at most once.\n"
        "- If you have no findings, output ONLY the header line.\n"
    )

    artifact_sections = []
    for key, content in artifact_contents.items():
        # 2026-08-20 r22 real-4: artifact 静默截断 [:3000] 改为引用式截断,
        # 保留尾部 (覆盖率/结论字段常在尾部), 语义不丢失。
        artifact_sections.append(f"### {key}\n```\n{_trunc_ref(content, 4000, f'{key} artifact')}\n```")

    source_sections = []
    for sf in source_files:
        # 2026-08-20 r22 real-4: 行号注入 + 引用式截断。原注入无行号 →
        # LLM 只能猜行号 (hal_hall.c:54 文件仅 53 行); 原内容在调用方已
        # [:3000] 静默截断 → 文件后部契约不可见 → 系统性幻觉。行号前缀
        # 让 finding 的 file:line 可溯源, validate_review_findings 兜底。
        numbered = numbered_source(sf.get("content", ""))
        # .c 实现给足预算 (覆盖 command/process 全文), .h 只给轮廓
        per_file = 16000 if str(sf["path"]).endswith(".c") else 4000
        snippet = _trunc_ref(numbered, per_file, sf["path"])
        source_sections.append(
            f"### {sf['path']} ({sf['lines']} lines)\n```c\n{snippet}\n```"
        )

    if len(source_sections) > _MAX_REVIEW_SOURCES:
        # 2027-01-02 真跑：22 个源文件被硬截到 12 个，`ScmPosition.h` 之后的
        # ScmCan/ScmHeating/ScmDiag 完全不可见，审查只能写"无法验证"
        # —— 覆盖面丢失且提示不指名。这里提高上限，并把**未注入的文件名**
        # 明确列出，让模型知道哪些模块不允许下结论。
        omitted = [sf["path"] for sf in source_files[_MAX_REVIEW_SOURCES:]]
        source_sections = source_sections[:_MAX_REVIEW_SOURCES]
        source_sections.append(
            "*(以下文件未注入本次审查，禁止对其下结论: "
            + ", ".join(omitted) + ")*")

    user_prompt = (
        f"# Specification: {spec_name}\n"
        f"```markdown\n{_inject_spec(spec_content)}\n```\n\n"
        f"# Pipeline Artifacts\n"
        + "\n".join(artifact_sections)
        + "\n\n# Source Code\n"
        + "\n".join(source_sections)
        + "\n\n---\n\n"
        + (f"# SWC 软件编程规范 Style Rules\n{style_rules}\n\n---\n\n" if style_rules else "")
        + f"Review session: {session_name}\n"
        f"Timestamp: {timestamp}\n\n"
        "Produce the JSON review. Check:\n"
        "- Does the code satisfy all spec SHALL/SHOULD statements?\n"
        "- Are there any architecture violations or layering issues?\n"
        "- Code style, security, and test coverage concerns?\n"
        "- Quality of the development plan and architecture design?"
    )
    return system_prompt, user_prompt


# ---------------------------------------------------------------------------
# Step 9: Final Report — 小明
# ---------------------------------------------------------------------------

def build_final_report_prompt(
    session_name: str,
    session_status: str,
    spec_path: str,
    steps: list[dict],
    errors: list[str],
    artifact_paths: dict[str, str],
    artifact_summaries: dict[str, str],
) -> tuple[str, str]:
    """Build a final report prompt that asks the LLM to summarize the pipeline run.

    Args:
        session_name: Pipeline session name.
        session_status: "completed" or "failed".
        spec_path: Path to the specification file.
        steps: List of step dicts with name, agent, status, etc.
        errors: List of error messages.
        artifact_paths: Dict of artifact_key → file path.
        artifact_summaries: Dict of artifact_key → short content summary.

    Returns (system_prompt, user_prompt) tuple.
    """
    completed = sum(1 for s in steps if s.get("status") == "completed")
    failed = sum(1 for s in steps if s.get("status") == "failed")

    system_prompt = (
        "You are a project manager (小明) generating the final pipeline report. "
        "Given a summary of a completed ASPICE-compliant pipeline run, produce "
        "a concise, well-structured Markdown report covering:\n\n"
        "1. **Executive Summary** — 2-3 sentence overview of the pipeline outcome\n"
        "2. **Pipeline Result** — overall status, steps completed vs total\n"
        "3. **Key Findings** — most important insights from the pipeline run\n"
        "4. **Artifact Inventory** — each artifact with a 1-line description\n"
        "5. **Next Steps** — recommended follow-up actions\n\n"
        "Be concise but thorough. Highlight any risks or issues. "
        "Output clean Markdown only."
    )

    step_list = []
    status_icon = {"completed": "✅", "running": "🔄", "pending": "⏳", "failed": "❌"}
    for s in steps:
        icon = status_icon.get(s.get("status", ""), "❓")
        step_list.append(
            f"  {icon} Step {s.get('step', '?')} [{s.get('agent', '?')}] "
            f"{s.get('name', '?')}: {s.get('status', '?')}"
        )

    artifacts_list = []
    for key, path in artifact_paths.items():
        summary = artifact_summaries.get(key, "(no summary)")
        artifacts_list.append(f"  - **{key}**: `{path}` — {summary}")

    errors_list = []
    for e in errors:
        errors_list.append(f"  - ❌ {e}")

    user_prompt = (
        f"# Pipeline: {session_name}\n\n"
        f"**Status**: {session_status}\n"
        f"**Spec**: {spec_path}\n"
        f"**Steps**: {completed}/{len(steps)} completed, {failed} failed\n\n"
        f"## Steps\n" + "\n".join(step_list) + "\n\n"
        f"## Artifacts\n" + "\n".join(artifacts_list) + "\n"
    )
    if errors_list:
        user_prompt += f"\n## Errors\n" + "\n".join(errors_list) + "\n"
    user_prompt += (
        "\n\nGenerate the final pipeline report in Markdown. "
        "Include an executive summary, key findings, artifact inventory, and next steps."
    )
    return system_prompt, user_prompt


# ---------------------------------------------------------------------------
# Step 3: Internal Review — 小明
# ---------------------------------------------------------------------------

def build_internal_review_prompt(
    session_name: str,
    spec_content: str,
    spec_name: str,
    artifact_paths: dict[str, str],
    artifact_summaries: dict[str, str],
) -> tuple[str, str]:
    """Build an internal review prompt for 小明 to assess artifact quality.

    Args:
        session_name: Pipeline session name.
        spec_content: Full spec text.
        spec_name: Spec file name.
        artifact_paths: Dict of artifact_key → file path.
        artifact_summaries: Dict of artifact_key → short content summary.

    Returns (system_prompt, user_prompt) tuple.
    """
    system_prompt = (
        "You are a quality assurance lead (小明) performing an internal review of "
        "pipeline artifacts. Assess:\n"
        "1. **Completeness** — all required artifacts present?\n"
        "2. **Consistency** — do artifacts align with each other and the spec?\n"
        "3. **Quality** — is each artifact thorough and well-structured?\n"
        "4. **Traceability** — do requirements trace through all artifacts?\n\n"
        "Output a Markdown review report with findings and a PASS/FAIL/WARN verdict "
        "for each artifact. Be specific about issues found."
    )

    artifacts_list = []
    for key, path in artifact_paths.items():
        summary = artifact_summaries.get(key, "(no summary)")
        artifacts_list.append(f"  - **{key}** → `{path}`: {summary}")

    user_prompt = (
        f"# Internal Review: {session_name}\n\n"
        f"## Specification ({spec_name})\n"
        f"```markdown\n{_inject_spec(spec_content)}\n```\n\n"
        f"## Generated Artifacts\n" + "\n".join(artifacts_list) + "\n\n"
        f"Write an internal review report. For each artifact, give a verdict (PASS/FAIL/WARN) "
        f"and provide specific feedback. Include an overall assessment at the top."
    )
    return system_prompt, user_prompt
