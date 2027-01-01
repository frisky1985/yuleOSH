#!/usr/bin/env python3

# @req RS-006
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""
yuleOSH — Embedded AI Development Platform CLI

Usage:
    yuleosh init [dir]                       — Initialize project
    yuleosh project init [--template <name>] — Initialize project from template
    yuleosh template list                    — List available templates
    yuleosh template init <project-name>     — Create new project from starter template
    yuleosh spec validate <file>             — Validate OpenSpec spec
    yuleosh spec diff <old> <new>            — Diff two specs
    yuleosh pipeline run [--mock] <spec>     — Run full Agent pipeline
    yuleosh pipeline status [name]           — Show pipeline status
    yuleosh review auto                      — Auto-review changes
    yuleosh review task <name> [kind]        — Review specific task
    yuleosh ci run <layer>                   — Run CI layer (1/2/2.5/3)
    yuleosh evidence pack                    — Generate ASPICE compliance pack
    yuleosh evidence chain [--check|--json]  — Generate/validate evidence chain (chain.json + HTML)
    yuleosh audit evidence [-o <dir>]        — Generate CL2 audit evidence bundle
    yuleosh stats [--json]                   — Show project statistics
    yuleosh gap close [--yes|--no|--list]    — ASPICE 差距 → 改进工单 (受控生成)
    yuleosh ui                              — Start dashboard server (:8080)
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

# OSH_HOME defaults to CWD for pip-installed environments;
# in dev mode, set OSH_HOME explicitly or rely on the project root.
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
OSH_HOME = os.environ.get(
    "OSH_HOME",
    os.getcwd(),
)

# In dev-mode (source tree), add src/ to sys.path so package imports work.
# For pip-installed mode the package is already on sys.path.
SRC_DIR = Path(SCRIPT_DIR).resolve().parent.parent.parent / "src"  # yuleosh/cli/ -> ../../ -> src/
if SRC_DIR.exists() and str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

# ANSI color constants for CLI output
_GREEN = "\033[92m"
_YELLOW = "\033[93m"
_RESET = "\033[0m"


# ── A5 (v3.8.0): command groups extracted to cli/commands/*.py ─────────
# Re-exported here so existing imports (tests, plugins) keep working
# (SHALL-A5.5: no circular import — the command modules never import
# cli.main; they bootstrap their own sys.path mirror).
from yuleosh.cli.commands.traceability import (  # noqa: E402
    cmd_traceability_report,
    cmd_traceability_export,
    cmd_traceability_matrix,
    cmd_traceability_check,
)
from yuleosh.cli.commands.misra import (  # noqa: E402
    cmd_misra_deviate,
    cmd_misra_trend,
    cmd_misra_profile_list,
    cmd_misra_profile_set,
    cmd_misra_report,
    _parse_dev_id,
    _cli_add_deviation,
    _interactive_add_deviation,
    _print_misra_report_summary,
    _render_misra_report_html,
)
from yuleosh.cli.commands.swe6 import (  # noqa: E402
    cmd_swe6_status,
    cmd_swe6_check,
)
from yuleosh.cli.commands.review_diff import cmd_review_diff  # noqa: E402
from yuleosh.cli.commands.reverse import (  # noqa: E402
    build_parser as _build_reverse,
    cmd_reverse_scan,
)
from yuleosh.cli.commands.compliance import (  # noqa: E402
    build_parser as _build_compliance,
    cmd_compliance_check,
)

# gap (v3.9.0): ASPICE 差距 → 改进工单（受控生成，需人工确认）
from yuleosh.cli.commands.gap import (  # noqa: E402
    cmd_gap_close,
    build_parser as _build_gap,
)

# ── A5: remaining command groups extracted to cli/commands/misc.py ─────
from yuleosh.cli.commands.misc import (  # noqa: E402
    cmd_template_list,
    cmd_ecu_template_list,
    cmd_template_init,
    _interactive_template_init,
    _ensure_tool_deps,
    cmd_init_autosar,
    cmd_init,
    cmd_spec_merge,
    cmd_spec_slice,
    cmd_spec_run_slices,
    cmd_spec_validate,
    cmd_spec_diff,
    cmd_spec_generate,
    cmd_spec_cp,
    cmd_pipeline_run,
    cmd_pipeline_status,
    cmd_pipeline_provenance,
    cmd_autonomy_scan,
    cmd_autonomy_ticket_add,
    cmd_autonomy_ticket_list,
    cmd_autonomy_ticket_accept,
    cmd_autonomy_router,
    cmd_autonomy_recall_query,
    cmd_review_auto,
    cmd_review_task,
    cmd_demo_uart,
    cmd_ci_run,
    cmd_evidence_pack,
    _cmd_coverage_c,
    cmd_audit_sync_check,
    _cmd_coverage_gate,
    _cmd_coverage_trend,
    cmd_audit_code_style,
    cmd_audit_evidence,
    cmd_audit_verify,
    cmd_kpi_status,
    cmd_kpi_baseline_save,
    cmd_kpi_baseline_compare,
    cmd_stats,
    cmd_kpi_ci_alert,
)


def ensure_osh_home():
    os.environ.setdefault("OSH_HOME", OSH_HOME)


# ── A5 (v3.8.0): remaining command groups moved to cli/commands/misc.py ─
# All command functions below the A5 header are re-exported from
# cli/commands/misc.py (see the import block near the top).
# ── Parser ──────────────────────────────────────────────────────────────

def _build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for the yuleOSH CLI."""
    parser = argparse.ArgumentParser(
        prog="yuleosh",
        description="yuleOSH — Embedded AI Development Platform CLI",
    )
    sub = parser.add_subparsers(dest="command", help="Available commands")

    # init
    p_init = sub.add_parser("init", help="Initialize a yuleOSH project directory")
    p_init.add_argument("dir", nargs="?", default=".", help="Project directory")
    p_init.add_argument("--template", "-t", default=None,
                        help="ECU template: bcm, dcu, vcu, bms, eps")
    p_init.add_argument("--name", default=None,
                        help="Project name (defaults to dir basename when --template is set)")
    p_init.add_argument("--mcu", default=None,
                        help="Target MCU: S32K312, S32K344, S32K324, S32K314")
    p_init.add_argument("--asil", default=None,
                        help="ASIL safety level: QM, ASIL_B, ASIL_C, ASIL_D")
    p_init.add_argument("--output", "-o", default=None,
                        help="Output parent directory (default: current dir)")

    # init-autosar
    p_init_asr = sub.add_parser("init-autosar", help="Initialize a complete yuleASR AUTOSAR BSW project")
    p_init_asr.add_argument("project_name", help="Project name")
    p_init_asr.add_argument("--dir", "-d", default=".", help="Parent directory for the project")
    p_init_asr.add_argument("--yuleasr-home", default=None, help="Path to yuleASR BSW platform checkout")

    # project
    p_project = sub.add_parser("project", help="Project management")
    pjsub = p_project.add_subparsers(dest="project_sub")
    p_proj_init = pjsub.add_parser("init", help="Initialize project from template")
    p_proj_init.add_argument("--template", "-t", default=None, help="Template name")
    p_proj_init.add_argument("project_dir", nargs="?", default=None, help="Target project directory")

    # template
    p_template = sub.add_parser("template", help="Project template management")
    tsub = p_template.add_subparsers(dest="template_sub")
    tsub.add_parser("list", help="List all available templates")
    tsub.add_parser("list-ecus", help="List all available ECU templates")
    p_template_init = tsub.add_parser("init", help="Create project from template")
    p_template_init.add_argument("--from", dest="from_template", default=None, help="Template name or path")
    p_template_init.add_argument("project_name", help="Project name")

    # spec
    p_spec = sub.add_parser("spec", help="OpenSpec management")
    ssub = p_spec.add_subparsers(dest="spec_sub")
    p_spec_val = ssub.add_parser("validate", help="Validate an OpenSpec file")
    p_spec_val.add_argument("file", help="Spec file path")
    p_spec_diff = ssub.add_parser("diff", help="Diff two OpenSpec files")
    p_spec_diff.add_argument("old", help="Old spec file")
    p_spec_diff.add_argument("new", help="New spec file")
    p_spec_gen = ssub.add_parser(
        "generate",
        help="Generate an OpenSpec spec draft from natural language or a prompt",
    )
    p_spec_gen.add_argument("input", help="Input text or path to a text file")
    p_spec_gen.add_argument(
        "--mode", choices=["extract", "decompose"], default="extract",
        help="extract: prompt→spec (default); decompose: existing spec→executable requirements",
    )
    p_spec_gen.add_argument(
        "--auto", action="store_true",
        help="Auto mode: write directly to spec.md (only if OpenSpec self-validation passes); no human confirmation needed",
    )
    p_spec_gen.add_argument("--project-dir", default=OSH_HOME, help="Project root (for knowledge injection)")
    p_spec_gen.add_argument("--output", default=None, help="Output draft path (default: <project-dir>/spec.draft.md)")
    p_spec_merge = ssub.add_parser("merge", help="Merge a spec-delta file into the main spec")
    p_spec_merge.add_argument("delta_file", help="Spec-delta markdown file path")
    p_spec_merge.add_argument("--dry-run", action="store_true", help="Validate without writing")
    p_spec_merge.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    # 子 spec 切片（2026-12-29）：长 spec → 最小可交付单元，逐份执行
    p_spec_slice = ssub.add_parser(
        "slice",
        help="Split a long spec into minimal sub-specs (deterministic, auditable)",
    )
    p_spec_slice.add_argument("file", nargs="?", default=None,
                              help="Parent spec (default: <project-dir>/spec.md)")
    p_spec_slice.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_spec_slice.add_argument("--out", default="subspecs", help="Output directory")
    p_spec_slice.add_argument("--json", action="store_true", help="Print the slice index as JSON")
    p_spec_run_slices = ssub.add_parser(
        "run-slices",
        help="Execute sub-specs one by one (single-slice codegen per run)",
    )
    p_spec_run_slices.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_spec_run_slices.add_argument("--slices-dir", default="subspecs", help="Sub-spec directory")
    p_spec_run_slices.add_argument("--max", type=int, default=None,
                                   help="Only execute the first N slices")
    p_spec_run_slices.add_argument("--resume", action="store_true",
                                   help="Skip slices already verified in subspec-run.json")
    p_spec_run_slices.add_argument("--fault-injection", action="store_true",
                                   help="Inject a known fault per slice; derived tests must turn red")
    p_spec_run_slices.add_argument("--skip-derived-tests", action="store_true",
                                   help="Do not derive/run slice tests (escape hatch, weaker evidence)")
    # Change Proposal (OpenSpec evolution) — RULES §13
    p_spec_cp = ssub.add_parser("cp", help="Change Proposal (OpenSpec spec evolution)")
    cpsub = p_spec_cp.add_subparsers(dest="cp_sub")
    p_cp_propose = cpsub.add_parser("propose", help="Create a new change proposal")
    p_cp_propose.add_argument("change_id", help="Change proposal ID (e.g. cp-001)")
    p_cp_propose.add_argument("--title", default="Untitled change", help="Proposal title")
    p_cp_propose.add_argument("--affects", default="core", help="Affected capability(s)")
    p_cp_propose.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_cp_list = cpsub.add_parser("list", help="List change proposals")
    p_cp_list.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_cp_status = cpsub.add_parser("status", help="Show a change proposal status")
    p_cp_status.add_argument("change_id", help="Change proposal ID")
    p_cp_status.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_cp_approve = cpsub.add_parser("approve", help="Approve a proposed change (→ approved)")
    p_cp_approve.add_argument("change_id", help="Change proposal ID")
    p_cp_approve.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_cp_implement = cpsub.add_parser("implement", help="Mark approved change implemented (→ implemented)")
    p_cp_implement.add_argument("change_id", help="Change proposal ID")
    p_cp_implement.add_argument("--pipeline-run", default="", help="Pipeline run id (evidence required for archive)")
    p_cp_implement.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_cp_archive = cpsub.add_parser("archive", help="Archive implemented change (→ archived)")
    p_cp_archive.add_argument("change_id", help="Change proposal ID")
    p_cp_archive.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_cp_validate = cpsub.add_parser("validate", help="Validate a change proposal structure")
    p_cp_validate.add_argument("change_id", help="Change proposal ID")
    p_cp_validate.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_cp_review = cpsub.add_parser("review", help="Review pending change proposals via LLM (standalone)")
    p_cp_review.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_cp_auto = cpsub.add_parser("auto", help="Auto-run pipeline for approved-unimplemented CPs")
    p_cp_auto.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_cp_auto.add_argument("--mock", action="store_true", help="Run pipeline in mock mode (no LLM)")

    # pipeline
    p_pipe = sub.add_parser("pipeline", help="Agent pipeline management")
    psub = p_pipe.add_subparsers(dest="pipeline_sub")
    p_pipe_run = psub.add_parser("run", help="Run the full Agent pipeline")
    p_pipe_run.add_argument("--mock", action="store_true", help="Run in mock mode (no real LLM)")
    p_pipe_run.add_argument("--from-step", type=int, default=0,
                            help="Resume from step N (restores prior artifacts from last run)")
    p_pipe_run.add_argument("--profile", default=None, help="Pipeline profile override")
    p_pipe_run.add_argument("--only", action="append", default=None, metavar="STEP_OR_GATE",
                            help="Run only selected steps/Gates; repeatable or comma-separated")
    p_pipe_run.add_argument("--skip", action="append", default=None, metavar="STEP_OR_GATE",
                            help="Explicitly skip steps/Gates; protected Gates remain mandatory")
    p_pipe_run.add_argument("--not-applicable", action="append", default=None,
                            metavar="STEP_OR_GATE",
                            help="Declare steps/Gates N/A; requires --reason and --approved-by")
    p_pipe_run.add_argument("--reason", default="", help="Reason for user skip/N-A decisions")
    p_pipe_run.add_argument("--approved-by", default=None, help="Approver for N-A decisions")
    p_pipe_run.add_argument("--dry-run", action="store_true",
                            help="Preview the RunPlan without creating a session or executing steps")
    p_pipe_run.add_argument("--strict-audit", action="store_true",
                            help="Strict LLM provenance: fix greedy params and fail a step when evidence is missing")
    p_pipe_run.add_argument("spec", help="Specification file path")
    p_pipe_status = psub.add_parser("status", help="Show pipeline status")
    p_pipe_status.add_argument("name", nargs="?", help="Pipeline session name")
    p_pipe_prov = psub.add_parser(
        "provenance", help="Audit LLM call provenance of a run (R1-R7)",
    )
    p_pipe_prov.add_argument(
        "target", nargs="?", default="",
        help="run id / session dir / session.json (default: latest run)",
    )
    p_pipe_prov.add_argument("--json", action="store_true", help="Output JSON report")
    p_pipe_prov.add_argument(
        "--strict", action="store_true",
        help="Enforce strict-audit rules (fixed params, sidecar evidence required)",
    )

    # mcp — Model Context Protocol server (route B: proxy over local HTTP API)
    p_mcp = sub.add_parser("mcp", help="Model Context Protocol server")
    msub = p_mcp.add_subparsers(dest="mcp_sub")
    p_mcp_serve = msub.add_parser("serve", help="Serve yuleOSH tools over MCP (stdio)")
    p_mcp_serve.add_argument(
        "--api-base", default=None,
        help="yuleOSH HTTP API base URL (default: $YULEOSH_API_BASE or http://127.0.0.1:8080)")

    # autonomy — 任务协调层（工单 / Router / 历史召回）
    p_auto = sub.add_parser("autonomy", help="Autonomy layer (tickets / router / recall)")
    asub = p_auto.add_subparsers(dest="autonomy_sub")
    asub.add_parser("scan", help="Scan signals and create tickets (OSH_AUTONOMY_MODE)")
    p_auto_ticket = asub.add_parser("ticket", help="Manage autonomy tickets")
    tsub = p_auto_ticket.add_subparsers(dest="ticket_sub")
    p_auto_t_add = tsub.add_parser("add", help="Create a ticket manually")
    p_auto_t_add.add_argument("--kind", default="manual", help="Ticket kind")
    p_auto_t_add.add_argument("--spec", default=None, help="Spec path (default: project spec)")
    p_auto_t_add.add_argument("--note", default="", help="Ticket note")
    p_auto_t_list = tsub.add_parser("list", help="List tickets")
    p_auto_t_list.add_argument("--status", default=None, help="Filter by status")
    p_auto_t_accept = tsub.add_parser("accept", help="Accept a pending ticket")
    p_auto_t_accept.add_argument("ticket_id", help="Ticket ID")
    p_auto_router = asub.add_parser("router", help="Run accepted tickets via run_pipeline")
    p_auto_router.add_argument("--once", action="store_true", help="Run one batch and exit")
    p_auto_router.add_argument("--cycles", type=int, default=1, help="Number of cycles")
    p_auto_router.add_argument("--interval", type=float, default=5.0, help="Idle poll interval (s)")
    p_auto_recall = asub.add_parser("recall", help="Query historical runs by spec fingerprint")
    recsub = p_auto_recall.add_subparsers(dest="recall_sub")
    p_auto_rec_q = recsub.add_parser("query", help="Show recall hints for a spec")
    p_auto_rec_q.add_argument("spec", nargs="?", default=None, help="Spec path")
    p_auto_rec_q.add_argument("--json", action="store_true", help="Output JSON")

    # review
    p_review = sub.add_parser("review", help="Code review management")
    rsub = p_review.add_subparsers(dest="review_sub")
    rsub.add_parser("auto", help="Auto-review recent changes")
    p_review_task = rsub.add_parser("task", help="Review a specific task")
    p_review_task.add_argument("name", help="Task name")
    p_review_task.add_argument("kind", nargs="?", default="feature", help="Task kind")
    from yuleosh.cli.commands.review_diff import build_parser as _build_review_diff
    _build_review_diff(rsub)

    # ci
    p_ci = sub.add_parser("ci", help="CI pipeline management")
    csub = p_ci.add_subparsers(dest="ci_sub")
    p_ci_run = csub.add_parser("run", help="Run a CI layer")
    p_ci_run.add_argument("layer", help="CI layer (1/2/2.5/3)")

    # evidence / ev — ASPICE compliance evidence
    p_ev = sub.add_parser("ev", help="ASPICE compliance evidence & gap check")
    evsub = p_ev.add_subparsers(dest="ev_sub")
    p_ev_check = evsub.add_parser("check", help="Interactive ASPICE compliance gap check (C1)")
    p_ev_check.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_ev_check.add_argument("--format", choices=["markdown", "json"], default="markdown", help="Output format")
    p_ev_check.add_argument("--save", action="store_true", help="Save report to .osh/evidence/aspice-gap-report.md")

    # evidence
    p_evidence = sub.add_parser("evidence", help="CL2 audit evidence pack & check (G-50)")
    evisub = p_evidence.add_subparsers(dest="evidence_sub")
    p_ev_pack = evisub.add_parser("pack", help="Generate evidence bundle")
    p_ev_pack.add_argument("--project-dir", default=OSH_HOME)
    p_ev_pack.add_argument("--output", "-o", default=None, help="Output directory")
    p_ev_check = evisub.add_parser("check", help="Check evidence bundle integrity")
    p_ev_check.add_argument("bundle_dir", help="Path to evidence bundle directory")
    p_ev_check.add_argument("--json", action="store_true")
    p_ev_chain = evisub.add_parser(
        "chain", help="Generate/validate ASPICE evidence chain (chain.json + HTML overview)")
    p_ev_chain.add_argument("--project-dir", default=OSH_HOME)
    p_ev_chain.add_argument("--evidence-dir", default=None, help="Evidence output dir (default: .osh/evidence)")
    p_ev_chain.add_argument("--check", action="store_true", help="Validate only, do not render HTML")
    p_ev_chain.add_argument("--render", action="store_true", help="Render HTML overview (default)")
    p_ev_chain.add_argument("--json", action="store_true", help="Print chain JSON")
    p_ev_migrate = evisub.add_parser(
        "migrate", help="Migrate one project's evidence into the central PostgreSQL store")
    p_ev_migrate.add_argument("--source", required=True, help="Local project directory")
    p_ev_migrate.add_argument("--project-id", required=True, help="Target project id")
    p_ev_migrate.add_argument("--dsn", default=None,
                              help="PostgreSQL DSN (default: YULEOSH_EVIDENCE_DSN)")
    p_ev_migrate.add_argument("--object-store", default=None,
                              help="Optional content-addressed object store root")
    p_ev_backup = evisub.add_parser(
        "backup", help="Export one PostgreSQL project's evidence into a snapshot directory")
    p_ev_backup.add_argument("--project-id", required=True, help="Source project id")
    p_ev_backup.add_argument("--output", required=True, help="Empty snapshot directory")
    p_ev_backup.add_argument("--dsn", default=None,
                             help="PostgreSQL DSN (default: YULEOSH_EVIDENCE_DSN)")
    p_ev_restore = evisub.add_parser(
        "restore", help="Restore a snapshot into an empty project and re-verify every digest")
    p_ev_restore.add_argument("--snapshot", required=True, help="Snapshot directory")
    p_ev_restore.add_argument("--project-id", required=True, help="Target project id")
    p_ev_restore.add_argument("--dsn", default=None,
                              help="PostgreSQL DSN (default: YULEOSH_EVIDENCE_DSN)")
    p_ev_restore.add_argument("--object-store", default=None,
                              help="Optional content-addressed object store root")
    p_ev_restore.add_argument("--local", default=None, dest="local_dir",
                              help="Restore into this empty local project instead of PostgreSQL")

    # config — Profile 变更审计 (Sprint E)
    p_config = sub.add_parser("config", help="Configuration management (Sprint E)")
    csub = p_config.add_subparsers(dest="config_sub")
    p_cfg_profile = csub.add_parser("profile", help="Pipeline profile management")
    cp_sub = p_cfg_profile.add_subparsers(dest="profile_sub")
    p_cp_audit = cp_sub.add_parser("audit", help="View profile change audit log")
    p_cp_audit.add_argument("--limit", type=int, default=50, help="Max entries")
    p_cp_audit.add_argument("--json", action="store_true", help="Output as JSON")

    # stats
    p_stats = sub.add_parser("stats", help="Show project statistics")
    p_stats.add_argument("--json", action="store_true", help="Output as JSON")

    # demo
    p_demo = sub.add_parser("demo", help="Create and run demo projects")
    dsub = p_demo.add_subparsers(dest="demo_sub")
    p_demo_wow = dsub.add_parser("wow", help="🚀 \"Wow Moment\" — Brake Light / Wiper Control demo (D3)")
    p_demo_wow.add_argument("--example", choices=["brake-light", "wiper-control"], default="brake-light",
                              help="Demo example (default: brake-light)")
    p_demo_wow.add_argument("--dir", default=".", help="Working directory")
    p_demo_quick = dsub.add_parser("quick", help="Quick pipeline from one-line requirement")
    p_demo_quick.add_argument("requirement", help="One-line user requirement (e.g. '写一个刹车灯控制')")
    p_demo_quick.add_argument("--dir", default=".", help="Working directory for the demo")
    p_demo_uart = dsub.add_parser("uart", help="STM32F4 ↔ ESP32 UART communication demo")
    p_demo_uart.add_argument("--dir", default=None, help="Target directory for the demo project")
    p_demo_uart.add_argument("--build", action="store_true", help="Build and run the demo after creating it")
    p_demo_uart.add_argument("--skip-cmake", action="store_true", help="Skip CMake environment check")

    # traceability (A5: commands extracted to cli/commands/traceability.py)
    from yuleosh.cli.commands.traceability import build_parser as _build_traceability
    _build_traceability(sub)

    # consistency/baseline (T-004: cross-run consistency verification)
    from yuleosh.cli.commands.consistency import build_parser as _build_consistency
    _build_consistency(sub)

    # gap (v3.9.0): ASPICE 差距 → 改进工单（受控生成）
    _build_gap(sub)

    # misra
    # hook
    from yuleosh.hooks.cli import build_hook_subparser
    build_hook_subparser(sub)

    # plan (Ultra-Plan Agent)
    from yuleosh.plan.cli import build_plan_subparser
    build_plan_subparser(sub)

    # kb (knowledge base)
    from yuleosh.kb.cli import build_kb_subparser, build_lesson_subparser
    build_kb_subparser(sub)

    # lesson (工单→Lessons Learned 一键沉淀) — 顶层命令 yuleosh lesson create
    build_lesson_subparser(sub)

    # memory (cross-session fact store + session search)
    from yuleosh.memory.cli import build_memory_subparser, build_session_subparser
    build_memory_subparser(sub)
    build_session_subparser(sub)

    # kg (knowledge graph)
    p_kg = sub.add_parser("kg", help="Knowledge Graph management")
    kgsub = p_kg.add_subparsers(dest="kg_sub")
    p_kg_build = kgsub.add_parser("build", help="Incremental knowledge graph build")
    p_kg_build.add_argument("files", nargs="*", default=None, help="Changed file paths")
    p_kg_build.add_argument("--build-id", "-b", default=None, help="Build identifier")
    p_kg_build.add_argument("--auto", action="store_true", help="Auto-detect changes from git diff")
    p_kg_build.add_argument("--ci", action="store_true", help="CI mode (auto-detect + snapshot)")
    p_kg_build.add_argument("--files", type=str, default=None, help="Comma-separated file paths")
    p_kg_build.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_kg_incremental = kgsub.add_parser(
        "incremental", help="One-shot incremental chain (checkpoint→build→ci-hook→verify)")
    p_kg_incremental.add_argument("--changed-files", type=str, default=None,
                                  help="Comma-separated changed file paths")
    p_kg_incremental.add_argument("--auto", action="store_true", help="Auto-detect changes from git diff")
    p_kg_incremental.add_argument("--base-ref", default="HEAD~1", help="Git base ref for --auto")
    p_kg_incremental.add_argument("--build-id", "-b", default=None, help="Build identifier")
    p_kg_incremental.add_argument("--test-json", default=None, help="pytest JSON report path")
    p_kg_incremental.add_argument("--junit", default=None, help="JUnit XML report path")
    p_kg_incremental.add_argument("--no-verify", action="store_true",
                                  help="Skip writing test results back to KG")
    p_kg_incremental.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_kg_bootstrap = kgsub.add_parser("bootstrap", help="Full bootstrap from traceability data")
    p_kg_bootstrap.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_kg_snapshot = kgsub.add_parser("snapshot", help="Snapshot management")
    ssub = p_kg_snapshot.add_subparsers(dest="snapshot_sub")
    p_kg_snap_list = ssub.add_parser("list", help="List graph snapshots")
    p_kg_snap_list.add_argument("--limit", type=int, default=20, help="Maximum snapshots to show")
    p_kg_snap_list.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_kg_snap_diff = ssub.add_parser("diff", help="Diff two snapshots")
    p_kg_snap_diff.add_argument("build_a", help="First build ID")
    p_kg_snap_diff.add_argument("build_b", help="Second build ID")
    p_kg_snap_diff.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_kg_query = kgsub.add_parser("query", help="Knowledge Graph queries")
    qsub = p_kg_query.add_subparsers(dest="query_sub")
    p_kg_query_impact = qsub.add_parser("impact", help="Impact analysis for changed files")
    p_kg_query_impact.add_argument("file_path", help="File path(s) to analyze (comma-separated)")
    p_kg_query_impact.add_argument("--layer", default=None, help="Test layer filter (unit/integration/sil/hil)")
    p_kg_query_impact.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    # KG Merge Gate (P2: KG-42)
    p_kg_check_merge = kgsub.add_parser("check-merge", help="KG merge gate — validate PR before merge")
    p_kg_check_merge.add_argument("--base-ref", default="HEAD~1", help="Git base ref for change detection")
    p_kg_check_merge.add_argument("--min-confidence", type=float, default=None,
                                    help="Minimum traceability confidence threshold")
    p_kg_check_merge.add_argument("--min-coverage", type=float, default=None,
                                    help="Minimum requirement coverage threshold")
    p_kg_check_merge.add_argument("--no-build", action="store_true",
                                    help="Skip incremental KG build")
    p_kg_check_merge.add_argument("--fail-on-warning", action="store_true",
                                    help="Fail on warnings, not just errors")
    p_kg_check_merge.add_argument("--output", "-o", default=None,
                                    help="Output report file path")
    p_kg_check_merge.add_argument("--json", action="store_true",
                                    help="Output as JSON")
    p_kg_check_merge.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")

    p_kg_stats = kgsub.add_parser("stats", help="Show graph statistics")
    p_kg_stats.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_kg_stats.add_argument("--json", action="store_true", help="Output as JSON")

    # P3: device management — HIL device pool
    from yuleosh.device.cli import build_device_parser
    build_device_parser(sub)

    # reverse (B-M1 / B1-11): C AST 逆向扫描报告
    _build_reverse(sub)

    # compliance (A-M1 / A1-07): 按 profile 运行标准合规检查
    _build_compliance(sub)

    # P2: kg report — RTM + Metrics
    p_kg_report = kgsub.add_parser("report", help="Generate reports from KG (P2)")
    rsub = p_kg_report.add_subparsers(dest="report_sub")
    p_kg_report_rtm = rsub.add_parser("rtm", help="Generate traceability matrix")
    p_kg_report_rtm.add_argument("--format", choices=["markdown", "html", "csv"],
                                   default="markdown", help="Output format (default: markdown)")
    p_kg_report_rtm.add_argument("--layer", choices=["unit", "integration", "sil", "hil", "system"],
                                  default=None, help="Test layer filter")
    p_kg_report_rtm.add_argument("--output", "-o", default=None, help="Output file path")
    p_kg_report_rtm.add_argument("--title", default=None, help="Report title")
    p_kg_report_rtm.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_kg_report_metrics = rsub.add_parser("metrics", help="Generate metrics report")
    p_kg_report_metrics.add_argument("--format", choices=["text", "json"],
                                      default="text", help="Output format (default: text)")
    p_kg_report_metrics.add_argument("--trend", type=int, default=5,
                                      help="Number of snapshots for trend analysis")
    p_kg_report_metrics.add_argument("--output", "-o", default=None, help="Output file path")
    p_kg_report_metrics.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")

    # P2: kg events — Event bus
    p_kg_events = kgsub.add_parser("events", help="Event bus operations (P2)")
    evsub = p_kg_events.add_subparsers(dest="events_sub")
    p_kg_events_listen = evsub.add_parser("listen", help="Listen for KG events")
    p_kg_events_listen.add_argument("--filter", default=None, help="Event type filter")
    p_kg_events_listen.add_argument("--duration", type=int, default=None,
                                     help="Listen duration in seconds")
    p_kg_events_listen.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")
    p_kg_events_history = evsub.add_parser("history", help="Show event history")
    p_kg_events_history.add_argument("--filter", default=None, help="Event type filter")
    p_kg_events_history.add_argument("--limit", type=int, default=50, help="Max events to show")
    p_kg_events_history.add_argument("--project-dir", default=OSH_HOME, help="Project root directory")

    # methodology (L3 方法论宿主包) — build_parser in cli/commands/methodology.py
    from yuleosh.cli.commands.methodology import build_parser as _build_methodology
    _build_methodology(sub)

    # coverage
    p_coverage = sub.add_parser("coverage", help="Code coverage management")
    csub = p_coverage.add_subparsers(dest="coverage_sub")
    p_coverage_c = csub.add_parser("c", help="Generate C/C++ code coverage report via gcov/lcov")
    p_coverage_c.add_argument("--build-dir", default=".",
                               help="Build directory containing .gcda/.gcno files")
    p_coverage_c.add_argument("--src-dir", default="src",
                               help="Source directory for filtering")
    p_coverage_gate = csub.add_parser("gate", help="Run coverage gate with fail-under threshold")
    p_coverage_gate.add_argument("--fail-under", type=int, default=50,
                                  help="Coverage percentage threshold (default 60)")

    p_coverage_trend = csub.add_parser("trend", help="Show coverage trend over time")
    p_coverage_trend.add_argument("--days", type=int, default=30,
                                   help="Filter entries within N days (default 30)")
    p_coverage_trend.add_argument("--lines", "-n", type=int, default=50,
                                   help="Number of entries to show")
    p_coverage_trend.add_argument("--json", action="store_true",
                                   help="Output as JSON")

    # audit
    p_audit = sub.add_parser("audit", help="CL2 audit evidence management")
    asub = p_audit.add_subparsers(dest="audit_sub")
    p_audit_evidence = asub.add_parser("evidence", help="Generate CL2 audit evidence bundle (with ZIP export)")
    p_audit_evidence.add_argument("--output-dir", "-o", default=None,
                                   help="Output directory for audit bundle (default: .yuleosh/audit/)")
    p_audit_evidence.add_argument("--zip", action="store_true", default=True,
                                   help="Package evidence into a .zip archive (default: true)")
    p_audit_evidence.add_argument("--no-zip", action="store_false", dest="zip",
                                   help="Skip .zip packaging")
    p_audit_sync = asub.add_parser("sync-check", help="Doc sync gate — verify docs updated with code")
    p_audit_sync.add_argument("--project-dir", default=OSH_HOME,
                               help="Project root directory")
    p_audit_sync.add_argument("--base-ref", default="HEAD",
                               help="Git base reference for diff (default: HEAD)")
    p_audit_sync.add_argument("--save", action="store_true", default=True,
                               help="Save evidence to .yuleosh/reports/docsync-evidence.json")

    p_audit_style = asub.add_parser("code-style", help="SWC 软件编程规范 code-style scan (C)")
    p_audit_style.add_argument("--project-dir", default=OSH_HOME,
                                help="Project root directory")
    p_audit_style.add_argument("--save", action="store_true", default=True,
                                help="Save report to .yuleosh/reports/code-style-report.json")
    p_audit_style.add_argument("--block", action="store_true",
                                help="Exit non-zero when violations found (for pre-commit hook)")
    p_audit_style.add_argument("--json", action="store_true",
                                help="Output JSON")

    p_audit_verify = asub.add_parser(
        "verify", help="Verify audit log hash-chain integrity (tamper detection)")
    p_audit_verify.add_argument("--tenant", default="",
                                 help="Tenant slug to verify (default: global log)")
    p_audit_verify.add_argument("--from-date", default="",
                                 help="Start date YYYY-MM-DD (default: 30 days ago)")
    p_audit_verify.add_argument("--to-date", default="",
                                 help="End date YYYY-MM-DD (default: today)")
    p_audit_verify.add_argument("--json", action="store_true",
                                 help="Output as JSON")

    # autosar
    p_autosar = sub.add_parser("autosar", help="AUTOSAR management (parse, gen-stub)")
    asub = p_autosar.add_subparsers(dest="autosar_sub")
    from yuleosh.autosar.stubgen import register_cli as register_autosar_stub_cli
    register_autosar_stub_cli(asub)

    # swe6 (A5: commands extracted to cli/commands/swe6.py)
    from yuleosh.cli.commands.swe6 import build_parser as _build_swe6
    _build_swe6(sub)

    # skills (v3.4.0)
    p_skills = sub.add_parser("skills", help="Skills 技能库管理 (v3.4.0)")
    sksub = p_skills.add_subparsers(dest="skills_sub")
    p_skills_list = sksub.add_parser("list", help="List all registered skills")
    p_skills_list.add_argument("--json", action="store_true", help="Output as JSON")
    p_skills_list.add_argument("--tag", default=None,
                               help="Only skills carrying this tag (e.g. automotive)")
    p_skills_list.add_argument("--limit", type=int, default=0,
                               help="Maximum entries to print (0 = all)")
    p_skills_search = sksub.add_parser("search", help="Search skills by keyword")
    p_skills_search.add_argument("keyword", help="Case-insensitive keyword")
    p_skills_search.add_argument("--limit", type=int, default=20,
                                 help="Maximum matches (default 20)")
    p_skills_show = sksub.add_parser("show", help="Show full skill content")
    p_skills_show.add_argument("name", help="Skill name (e.g. autosar-coding)")

    # agents: bundled role-constraint packs (automotive)
    p_agents = sub.add_parser("agents", help="Agent 角色约束包管理")
    asub = p_agents.add_subparsers(dest="agents_sub")
    asub.add_parser("list", help="List bundled agent role packs")
    p_agents_install = asub.add_parser(
        "install-pack", help="Install a role pack into .yuleosh/agents/")
    p_agents_install.add_argument("--pack", default="automotive",
                                  help="Pack name (default: automotive)")
    p_agents_install.add_argument("--project", default=".",
                                  help="Target project root (default: cwd)")
    p_agents_install.add_argument("--force", action="store_true",
                                  help="Overwrite existing role files")

    # knowledge (方案 B, v3.12.x): 沉淀知识索引 pending/approve/reject/audit
    from yuleosh.knowledge.cli import build_knowledge_subparser

    build_knowledge_subparser(sub)

    # misra (A5: commands extracted to cli/commands/misra.py)
    from yuleosh.cli.commands.misra import build_parser as _build_misra
    _build_misra(sub)

    # kpi
    p_kpi = sub.add_parser("kpi", help="KPI 基线管理")
    ksub = p_kpi.add_subparsers(dest="kpi_sub")
    p_kpi_status = ksub.add_parser("status", help="Show current KPI dashboard")
    p_kpi_baseline_save = ksub.add_parser("baseline-save", help="Save current state as KPI baseline")
    p_kpi_baseline_compare = ksub.add_parser("baseline-compare", help="Compare current state against baseline")
    # G-49: Process stability KPI
    p_kpi_process = ksub.add_parser("process", help="Process stability KPIs (G-49)")
    p_kpi_proc_sub = p_kpi_process.add_subparsers(dest="process_sub")
    p_kpi_proc_status = p_kpi_proc_sub.add_parser("status", help="Show process stability status")
    p_kpi_proc_status.add_argument("--days", type=int, default=14, help="Analysis window days")
    p_kpi_proc_status.add_argument("--json", action="store_true")
    p_kpi_proc_baseline = p_kpi_proc_sub.add_parser("baseline", help="Generate process stability baseline report")
    p_kpi_proc_baseline.add_argument("--label", default="", help="Report label")
    p_kpi_status.add_argument("--json", action="store_true", help="Output as JSON")
    p_kpi_baseline = ksub.add_parser("baseline", help="KPI baseline commands")
    bsub = p_kpi_baseline.add_subparsers(dest="baseline_sub")
    p_kpi_bl_save = bsub.add_parser("save", help="Save current state as KPI baseline")
    p_kpi_bl_save.add_argument("--label", default="", help="Baseline label (e.g. sprint-12)")
    p_kpi_bl_save.add_argument("--json", action="store_true", help="Output as JSON")
    p_kpi_bl_compare = bsub.add_parser("compare", help="Compare current state against baseline")
    p_kpi_bl_compare.add_argument("--json", action="store_true", help="Output as JSON")
    # MP-16: KPI baseline CI alert
    p_kpi_ci_alert = ksub.add_parser("ci-alert", help="Check KPI thresholds and emit CI warnings (MP-16)")
    p_kpi_ci_alert.add_argument("--json", action="store_true", help="Output as JSON")

    # Sprint E: 缺陷逃逸率
    p_kpi_defect_escape = ksub.add_parser("defect-escape", help="缺陷逃逸率采集 (Sprint E)")
    de_sub = p_kpi_defect_escape.add_subparsers(dest="defect_escape_sub")
    p_de_record = de_sub.add_parser("record", help="记录缺陷逃逸数据")
    p_de_record.add_argument("--total", type=int, required=True, help="总缺陷数")
    p_de_record.add_argument("--escaped", type=int, required=True, help="逃逸缺陷数")
    p_de_record.add_argument("--stage", default="customer", help="逃逸阶段 (default: customer)")
    p_de_record.add_argument("--desc", default="", help="描述")
    p_de_status = de_sub.add_parser("status", help="查看缺陷逃逸率")
    p_de_status.add_argument("--days", type=int, default=90, help="分析周期天数")
    p_de_status.add_argument("--json", action="store_true", help="Output as JSON")

    # onboard
    from yuleosh.cli.onboard import build_onboard_parser
    build_onboard_parser(sub)

    # loop
    from yuleosh.loop_engine.cli import build_loop_subparser
    build_loop_subparser(sub)

    # ui
    p_ui = sub.add_parser("ui", help="Start the web dashboard")
    p_ui.add_argument("--host", default=None, help="Bind host (default: 127.0.0.1)")
    p_ui.add_argument("--port", type=int, default=None, help="Bind port (default: 8080)")
    p_ui.add_argument("--frontend", default=None, help="Static UI export directory")
    p_ui.add_argument("--open", dest="open_browser", action="store_true",
                      help="Open the UI in the default browser after startup")
    ui_auth = p_ui.add_mutually_exclusive_group()
    ui_auth.add_argument("--no-auth", dest="no_auth", action="store_true",
                         default=None, help="Disable authentication")
    ui_auth.add_argument("--require-auth", dest="no_auth", action="store_false",
                         default=None, help="Require authentication even on loopback")

    return parser


def _resolve_ecu_template(name: str) -> dict | None:
    """Resolve an ECU template by name, returning its metadata or None."""
    try:
        from yuleosh.templates.ecus import get_template
        return get_template(name)
    except ImportError:
        return None


# ── Dispatch ────────────────────────────────────────────────────────────


def main():
    ensure_osh_home()

    parser = _build_parser()
    args = parser.parse_args()

    if args.command is None:
        parser.print_help()
        sys.exit(1)

    # Dispatch
    if args.command == "init":
        if args.template:
            # ECU template-based init (Jinja2 rendering)
            from yuleosh.templates.ecus import init_project, list_ecu_templates

            template_name = args.template
            project_name = args.name or os.path.basename(os.path.abspath(args.dir))
            if not project_name or project_name == ".":
                project_name = template_name + "-project"
            output_dir = args.output or os.path.dirname(os.path.abspath(args.dir))
            if output_dir == ".":
                output_dir = os.getcwd()

            # Determine MCU from template defaults if not provided
            tpl_meta = _resolve_ecu_template(template_name)
            mcu = args.mcu or (tpl_meta.get("mcu", "S32K312") if tpl_meta else "S32K312")
            asil = args.asil or (tpl_meta.get("asil", "ASIL_B") if tpl_meta else "ASIL_B")

            init_project(template_name, project_name, mcu, asil, output_dir=output_dir)
        else:
            cmd_init(args.dir)

    elif args.command == "init-autosar":
        cmd_init_autosar(args.project_name, parent_dir=args.dir, yuleasr_home=args.yuleasr_home)

    elif args.command == "project":
        if args.project_sub == "init":
            # Determine project directory name
            template_name = args.template
            project_dir = args.project_dir or (template_name + "-project" if template_name else "my-project")
            cmd_template_init(project_dir, parent_dir=".", template_name=template_name)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "template":
        if args.template_sub == "list":
            cmd_template_list()
        elif args.template_sub == "list-ecus":
            cmd_ecu_template_list()
        elif args.template_sub == "init":
            template_name = getattr(args, "from_template", None)
            cmd_template_init(args.project_name, parent_dir=".", template_name=template_name)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "spec":
        if args.spec_sub == "validate":
            cmd_spec_validate(args.file)
        elif args.spec_sub == "diff":
            cmd_spec_diff(args.old, args.new)
        elif args.spec_sub == "generate":
            cmd_spec_generate(args)
        elif args.spec_sub == "merge":
            cmd_spec_merge(
                args.delta_file,
                project_dir=getattr(args, "project_dir", None),
                dry_run=getattr(args, "dry_run", False),
            )
        elif args.spec_sub == "cp":
            cmd_spec_cp(args)
        elif args.spec_sub == "slice":
            cmd_spec_slice(args)
        elif args.spec_sub == "run-slices":
            cmd_spec_run_slices(args)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "pipeline":
        if args.pipeline_sub == "run":
            cmd_pipeline_run(
                args.spec, mock=args.mock,
                from_step=getattr(args, "from_step", 0),
                profile=args.profile, only=args.only, skip=args.skip,
                not_applicable=args.not_applicable, reason=args.reason,
                approved_by=args.approved_by, dry_run=args.dry_run,
                strict_audit=getattr(args, "strict_audit", False),
            )
        elif args.pipeline_sub == "status":
            cmd_pipeline_status(args.name)
        elif args.pipeline_sub == "provenance":
            cmd_pipeline_provenance(
                args.target, as_json=args.json, strict=args.strict,
            )
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "autonomy":
        if args.autonomy_sub == "scan":
            cmd_autonomy_scan()
        elif args.autonomy_sub == "ticket":
            if args.ticket_sub == "add":
                cmd_autonomy_ticket_add(args.kind, args.spec, args.note)
            elif args.ticket_sub == "list":
                cmd_autonomy_ticket_list(args.status)
            elif args.ticket_sub == "accept":
                cmd_autonomy_ticket_accept(args.ticket_id)
            else:
                parser.print_help()
                sys.exit(1)
        elif args.autonomy_sub == "router":
            cmd_autonomy_router(
                once=args.once, cycles=args.cycles, interval=args.interval)
        elif args.autonomy_sub == "recall":
            if args.recall_sub == "query":
                cmd_autonomy_recall_query(args.spec, as_json=args.json)
            else:
                parser.print_help()
                sys.exit(1)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "review":
        if args.review_sub == "auto":
            cmd_review_auto()
        elif args.review_sub == "task":
            cmd_review_task(args.name, args.kind)
        elif args.review_sub == "diff":
            cmd_review_diff(args)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "coverage":
        if args.coverage_sub == "c":
            _cmd_coverage_c(args.build_dir, args.src_dir)
        elif args.coverage_sub == "gate":
            _cmd_coverage_gate(args)
        elif args.coverage_sub == "trend":
            _cmd_coverage_trend(args)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "demo":
        if args.demo_sub == "wow":
            from yuleosh.api.demo_wow import main as demo_wow_main
            demo_wow_main(example=args.example, work_dir=args.dir)
        elif args.demo_sub == "quick":
            from yuleosh.api.demo_quick import main as demo_quick_main
            demo_quick_main(args.requirement, args.dir)
        elif args.demo_sub == "uart":
            cmd_demo_uart(args.dir, args.build, args.skip_cmake)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "ci":
        if args.ci_sub == "run":
            cmd_ci_run(args.layer)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "ev":
        if args.ev_sub == "check":
            from yuleosh.evidence.aspice_check import aspice_gap_check
            report = aspice_gap_check(
                project_dir=args.project_dir,
                output_format=args.format,
            )
            print(report)
            if args.save:
                save_path = os.path.join(args.project_dir, ".osh", "evidence", "aspice-gap-report.md")
                os.makedirs(os.path.dirname(save_path), exist_ok=True)
                with open(save_path, "w", encoding="utf-8") as f:
                    f.write(report)
                print(f"\n📄 Report saved: {save_path}")
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "evidence":
        if args.evidence_sub == "pack":
            from yuleosh.evidence.evidence_check import pack_evidence_bundle
            manifest = pack_evidence_bundle(
                project_dir=getattr(args, "project_dir", OSH_HOME),
                output_dir=getattr(args, "output", None),
            )
            bundle_dir = args.output or os.path.join(OSH_HOME, ".yuleosh", "evidence-bundle")
            print(f"\n  Manifest: {bundle_dir}/audit-manifest.json")
        elif args.evidence_sub == "check":
            from yuleosh.evidence.evidence_check import check_evidence_integrity
            result = check_evidence_integrity(args.bundle_dir)
            if args.json:
                print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
            else:
                print(f"\n  🔍 Evidence Bundle Integrity Check")
                print(f"  {'=' * 55}")
                print(f"  Bundle: {args.bundle_dir}")
                print(f"  Status: {'✅ VALID' if result['valid'] else '❌ INVALID'}")
                print()
                for check in result.get("checks", []):
                    icon = "✅" if check["status"] == "PASS" else "❌"
                    print(f"  {icon} {check['check']}: {check['detail']}")
                for warn in result.get("warnings", []):
                    print(f"  ⚠️  {warn}")
                for err in result.get("errors", []):
                    print(f"  ❌ {err}")
                print()
            if not result.get("valid", True):
                sys.exit(1)
        elif args.evidence_sub == "chain":
            from yuleosh.evidence.chain import cmd_evidence_chain
            sys.exit(cmd_evidence_chain(
                project_dir=args.project_dir,
                evidence_dir=args.evidence_dir,
                check_only=args.check,
                render=args.render or not args.check,
                as_json=args.json,
            ))
        elif args.evidence_sub == "migrate":
            from yuleosh.cli.commands.evidence import cmd_evidence
            sys.exit(cmd_evidence(args))
        elif args.evidence_sub in ("backup", "restore"):
            from yuleosh.cli.commands.evidence import cmd_evidence
            sys.exit(cmd_evidence(args))
        else:
            # Legacy — show brief status
            print("📦 Generate ASPICE compliance evidence")
            cmd_evidence_pack()

    elif args.command == "audit":
        if args.audit_sub == "evidence":
            cmd_audit_evidence(output_dir=args.output_dir, create_zip=getattr(args, "zip", True))
        elif args.audit_sub == "sync-check":
            cmd_audit_sync_check(
                project_dir=args.project_dir,
                base_ref=args.base_ref,
                save=getattr(args, "save", True),
            )
        elif args.audit_sub == "code-style":
            cmd_audit_code_style(
                project_dir=args.project_dir,
                save=getattr(args, "save", True),
                block=getattr(args, "block", False),
                json_out=getattr(args, "json", False),
            )
        elif args.audit_sub == "verify":
            cmd_audit_verify(
                tenant=getattr(args, "tenant", ""),
                from_date=getattr(args, "from_date", ""),
                to_date=getattr(args, "to_date", ""),
                as_json=getattr(args, "json", False),
            )
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "traceability":
        if args.traceability_sub == "report":
            cmd_traceability_report(args)
        elif args.traceability_sub == "matrix":
            cmd_traceability_matrix(args)
        elif args.traceability_sub == "export":
            cmd_traceability_export(args)
        elif args.traceability_sub == "check":
            cmd_traceability_check(args)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "config":
        if args.config_sub == "profile":
            if args.profile_sub == "audit":
                from yuleosh.ci.profile import get_profile_audit_log, record_profile_change
                print(get_profile_audit_log(
                    OSH_HOME,
                    limit=args.limit,
                    as_json=args.json,
                ))
            else:
                parser.print_help()
                sys.exit(1)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "stats":
        cmd_stats(json_output=args.json)

    elif args.command == "hook":
        from yuleosh.hooks.cli import handle_hook_command
        sys.exit(handle_hook_command(args))

    elif args.command == "plan":
        from yuleosh.plan.cli import handle_plan_command
        sys.exit(handle_plan_command(args))

    elif args.command == "kb":
        from yuleosh.kb.cli import handle_kb_command
        sys.exit(handle_kb_command(args))

    elif args.command == "lesson":
        from yuleosh.kb.cli import handle_lesson_command
        sys.exit(handle_lesson_command(args))

    elif args.command == "memory":
        from yuleosh.memory.cli import handle_memory_command
        sys.exit(handle_memory_command(args))

    elif args.command == "session":
        from yuleosh.memory.cli import handle_session_command
        sys.exit(handle_session_command(args))

    elif args.command == "kpi":
        if args.kpi_sub == "status":
            cmd_kpi_status(args)
        elif args.kpi_sub == "baseline-save":
            cmd_kpi_baseline_save(args)
        elif args.kpi_sub == "baseline":
            if args.baseline_sub == "save":
                cmd_kpi_baseline_save(args)
            elif args.baseline_sub == "compare":
                cmd_kpi_baseline_compare(args)
            else:
                parser.print_help()
                sys.exit(1)
        elif args.kpi_sub == "process":
            # G-49: Process stability KPIs
            from yuleosh.ci.kpi import get_process_stability_summary, generate_process_baseline_report
            if args.process_sub == "status":
                print(get_process_stability_summary(
                    OSH_HOME,
                    days=args.days,
                    as_json=args.json,
                ))
            elif args.process_sub == "baseline":
                report_path = generate_process_baseline_report(OSH_HOME, label=args.label)
                print(f"\n  ✅ Process stability baseline report generated")
                print(f"     Location: {report_path}")
                print()
            else:
                print("Usage: yuleosh kpi process status|baseline")
        elif args.kpi_sub == "ci-alert":
            cmd_kpi_ci_alert(args)
        elif args.kpi_sub == "defect-escape":
            from yuleosh.ci.kpi import record_defect_escape, get_defect_escape_summary
            if args.defect_escape_sub == "record":
                result = record_defect_escape(
                    OSH_HOME,
                    total_defects=args.total,
                    escaped_defects=args.escaped,
                    stage=args.stage,
                    description=args.desc,
                )
                print(f"\n  ✅ 缺陷逃逸数据已记录")
                print(f"     逃逸率: {result['escape_rate']:.1f}% ({result['escaped_defects']}/{result['total_defects']})")
                print(f"     阶段:   {result['stage']}")
                print()
            elif args.defect_escape_sub == "status":
                print(get_defect_escape_summary(
                    OSH_HOME,
                    days=args.days,
                    as_json=args.json,
                ))
            else:
                print("Usage: yuleosh kpi defect-escape record|status")
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "autosar":
        if args.autosar_sub == "gen-stub":
            from yuleosh.autosar.stubgen import _handle_gen_stub_command
            _handle_gen_stub_command(args)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "swe6":
        if args.swe6_sub == "status":
            cmd_swe6_status(args)
        elif args.swe6_sub == "check":
            cmd_swe6_check(args)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "skills":
        from yuleosh.skills.cli import handle_skills_command
        sys.exit(handle_skills_command(args))

    elif args.command == "agents":
        from yuleosh.agent_packs import handle_agents_command
        sys.exit(handle_agents_command(args))

    elif args.command == "knowledge":
        # 方案 B (2026-08-07): 沉淀知识索引 pending/approve/reject/audit
        from yuleosh.knowledge.cli import handle_knowledge_command
        sys.exit(handle_knowledge_command(args))

    elif args.command == "misra":
        if args.misra_sub == "trend":
            cmd_misra_trend(args)
        elif args.misra_sub == "report":
            cmd_misra_report(args)
        elif args.misra_sub == "deviate":
            cmd_misra_deviate(args)
        elif args.misra_sub == "profile":
            if args.profile_sub == "list":
                cmd_misra_profile_list()
            elif args.profile_sub == "set":
                cmd_misra_profile_set(args.name)
            else:
                parser.print_help()
                sys.exit(1)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "kg":
        from yuleosh.knowledge_graph.kg_cli import (
            cmd_build, cmd_bootstrap, cmd_snapshot_list, cmd_snapshot_diff,
            cmd_query_impact, cmd_stats as kg_cmd_stats, cmd_report, cmd_events,
            cmd_incremental,
        )
        from yuleosh.knowledge_graph.merge_gate import cmd_check_merge
        if args.kg_sub == "build":
            cmd_build(args)
        elif args.kg_sub == "incremental":
            cmd_incremental(args)
        elif args.kg_sub == "bootstrap":
            cmd_bootstrap(args)
        elif args.kg_sub == "snapshot":
            if args.snapshot_sub == "list":
                cmd_snapshot_list(args)
            elif args.snapshot_sub == "diff":
                cmd_snapshot_diff(args)
            else:
                parser.print_help()
                sys.exit(1)
        elif args.kg_sub == "query":
            if args.query_sub == "impact":
                cmd_query_impact(args)
            else:
                parser.print_help()
                sys.exit(1)
        elif args.kg_sub == "stats":
            kg_cmd_stats(args)
        elif args.kg_sub == "report":
            cmd_report(args)
        elif args.kg_sub == "events":
            cmd_events(args)
        elif args.kg_sub == "check-merge":
            cmd_check_merge(args)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "onboard":
        from yuleosh.cli.onboard import handle_onboard_command
        handle_onboard_command(args)

    elif args.command == "device":
        from yuleosh.device.cli import handle_device_command
        handle_device_command(args)

    elif args.command == "loop":
        from yuleosh.loop_engine.cli import handle_loop_command
        sys.exit(handle_loop_command(args))

    elif args.command == "methodology":
        from yuleosh.cli.commands.methodology import cmd_methodology_check, cmd_methodology_init
        if args.methodology_sub == "init":
            cmd_methodology_init(args.dir, force=args.force)
        elif args.methodology_sub == "check":
            cmd_methodology_check(args.dir, json_out=args.json)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "gap":
        # v3.9.0: ASPICE 差距 → 改进工单（受控生成）
        if args.gap_sub == "close":
            cmd_gap_close(args)
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "ui":
        from yuleosh.ui.launcher import run as ui_run
        ui_run(
            host=getattr(args, "host", None),
            port=getattr(args, "port", None),
            frontend=getattr(args, "frontend", None),
            open_browser=getattr(args, "open_browser", False),
            no_auth=getattr(args, "no_auth", None),
        )

    elif args.command == "mcp":
        if getattr(args, "mcp_sub", None) == "serve":
            from yuleosh.mcp.server import serve as mcp_serve
            mcp_serve(base=getattr(args, "api_base", None))
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command in ("consistency", "baseline"):
        # consistency / baseline 子命令通过 set_defaults(func=...) 绑定处理函数
        func = getattr(args, "func", None)
        if func is not None:
            sys.exit(func(args))
        parser.print_help()
        sys.exit(1)

    elif args.command == "reverse":
        if getattr(args, "reverse_sub", None) == "scan":
            sys.exit(cmd_reverse_scan(args))
        else:
            parser.print_help()
            sys.exit(1)

    elif args.command == "compliance":
        if getattr(args, "compliance_sub", None) == "check":
            sys.exit(cmd_compliance_check(args))
        else:
            parser.print_help()
            sys.exit(1)


if __name__ == "__main__":
    main()
