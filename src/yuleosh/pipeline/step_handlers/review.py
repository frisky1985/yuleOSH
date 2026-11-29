#!/usr/bin/env python3

# @req RS-003  @req SWR-003.1
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""
Review / final-report step handlers.

Exports:
  step_hermes_review  — AI-powered code review
  step_final_report   — AI-powered final report generation
"""

import json
import logging
import os
from datetime import datetime
from pathlib import Path

from yuleosh.pipeline.session import PipelineSession, PipelineStepError
from yuleosh.pipeline.stages import timed_step, _call_llm, _try_parse_hermes_json
from yuleosh.pipeline.prompts import (
    build_code_review_prompt,
    build_final_report_prompt,
)

from yuleosh.pipeline.step_handlers.audit_utils import record_step_verdict

log = logging.getLogger("pipeline.step_handlers.review")

__all__ = ["step_hermes_review", "step_final_report"]


@timed_step
def step_hermes_review(session: PipelineSession) -> str:
    """Step 8: Hermes — AI-powered code review.

    Reads spec + all artifacts (architecture, test report, development plan, etc.),
    sends to LLM, and produces a real code review with findings.
    """
    try:
        print("  🔮 [Hermes] Running AI-powered code review...")
        # ── Mock mode: skip real review ──────────────────────────
        from yuleosh.pipeline.step_handlers.mock_skip import is_mock, write_mock_skip
        if is_mock(session):
            print("  ⏭️  [Hermes] 集成代码审查跳过 — mock 模式")
            return write_mock_skip(
                session, "code-review",
                "mock mode — no real code to review",
            )

        # ── 审查锚定 (2026-08-12): 本次 run 无代码部署 → honest skip ──
        from yuleosh.pipeline.deploy_state import maybe_skip_code_review
        _deploy_skip = maybe_skip_code_review(session, 'code-review', reviewer="小克")
        if _deploy_skip:
            print(f"  ⏭️  [小克] 集成代码审查跳过 — 本次 run 无代码部署")
            return _deploy_skip

        log.info("Running AI-powered code review")

        project_dir = Path(os.environ.get("OSH_HOME", ".")).resolve()

        # --- Read spec ---
        spec_path = Path(session.spec_path)
        spec_content = spec_path.read_text() if spec_path.exists() else "(spec file not found)"

        # --- Collect all available artifacts ---
        artifact_contents = {}
        for key in ["architecture", "development", "self-test", "prd", "super-analysis", "review-result"]:
            if key in session.artifacts:
                ap = Path(session.artifacts[key])
                if ap.exists():
                    artifact_contents[key] = ap.read_text()

        # --- Scan actual source files ---
        # 审查锚定 + diff 聚焦 (2026-08-12): 有部署时只喂本次部署的变更文件
        # (deployed_files 来自 codegen-deploy.json), 省 token 且审查对象是
        # 「本次 run 引入的代码」而非整个 src/ 基线。兼容 .c/.h 嵌入式项目
        # (旧实现只扫 .py → C 项目 LLM 审查输入恒空)。
        from yuleosh.pipeline.deploy_state import deployed_files as _deployed_files
        _deployed = set(_deployed_files(project_dir))
        _candidates: list[Path] = []
        src_dir = project_dir / "src"
        if src_dir.exists():
            for root, dirs, files in os.walk(src_dir):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
                for f in sorted(files):
                    if f.endswith((".py", ".c", ".h")):
                        _candidates.append(Path(root) / f)
        if _deployed:
            _selected = [
                p for p in _candidates
                if str(p.relative_to(project_dir)) in _deployed
            ]
            if not _selected:
                # 部署文件不在 src/ 下 → 回退全量（避免审查输入空）
                log.info("code-review: deployed files not under src/ — "
                         "falling back to full src scan")
                _selected = _candidates
        else:
            _selected = _candidates
        source_files = []
        for fpath in _selected:
            rel = str(fpath.relative_to(project_dir))
            # 2026-08-20 r22 real-4: 原 content[:3000] 静默截断 → 评审 LLM
            # 看不到文件中后部契约 → 系统性幻觉 (window_modes.c 的 (void)
            # 抑制 / reverse 的 FAULT 分支全在 3000 字符外)。保留全文,
            # 由 prompts.build_code_review_prompt 统一做引用式截断 + 行号注入。
            content = fpath.read_text() if fpath.exists() and fpath.stat().st_size < 20000 else ""
            source_files.append({"path": rel, "lines": len(content.splitlines()), "content": content})

        # --- Build LLM prompt ---
        # SWC 软件编程规范语义规则注入（有 swc-c-rules.yaml 才注入, 无则保持原行为）
        style_rules = ""
        try:
            from yuleosh.ci.stages.code_style import format_style_rules_for_review
            style_rules = format_style_rules_for_review(Path(project_dir) / "swc-c-rules.yaml")
        except Exception:  # noqa: BLE001 — 注入失败不阻断 review
            style_rules = ""

        system_prompt, user_prompt = build_code_review_prompt(
            spec_content=spec_content,
            spec_name=Path(session.spec_path).name,
            session_name=session.name,
            artifact_contents=artifact_contents,
            source_files=source_files,
            timestamp=datetime.now().isoformat(),
            style_rules=style_rules,
        )

        try:
            result = _call_llm(session, system_prompt, user_prompt, max_tokens=6144)
        except Exception as e:
            log.error(f"LLM call failed during code review: {e}")
            raise PipelineStepError(
                f"Code review LLM call failed: {e}\n"
                f"Spec: {session.spec_path}"
            )

        raw = result["content"].strip()
        usage = result.get("usage", {})
        log.info(
            "LLM returned %d tokens (prompt=%s, completion=%s)",
            usage.get("total_tokens", "?"),
            usage.get("prompt_tokens", "?"),
            usage.get("completion_tokens", "?"),
        )
        session.token_usage_total += usage.get("total_tokens", 0)
        session.token_usage_steps.append({"step": "code-review", "usage": usage})

        # Parse with robust fallback (handles markdown fences, leading text, etc.)
        review = _try_parse_hermes_json(raw, session.name)

        # 2026-08-20 r22 real-4 复盘: 幻觉自动验证 — file:line 存在性检查,
        # 幻觉 finding 降级 info + hallucinated 标记, 不阻塞 pipeline。
        # 2026-08-20 r22 real-8: 重复膨胀去重。
        # 2026-11-29 P1: schema 契约 + 需求引用校验（无证据 blocker / 编造
        # FR/SR 编号 → 降级，不再阻塞）。
        from yuleosh.pipeline.review_guard import sanitize_review

        upstream_text = ""
        try:
            upstream_text = Path(session.spec_path).read_text(encoding="utf-8")
        except OSError:
            pass
        sanitize_review(review, source_files, upstream_text=upstream_text)

        # Ensure required fields
        review.setdefault("session", session.name)
        review.setdefault("reviewer", "Hermes")
        review.setdefault("timestamp", datetime.now().isoformat())
        review.setdefault("status", "passed")
        review.setdefault("findings", [])
        review.setdefault("finding_breakdown", {"critical": 0, "major": 0, "minor": 0, "info": 0})
        review.setdefault("summary", "")

        out_path = session.session_dir / "code-review.json"
        try:
            with open(out_path, "w") as f:
                json.dump(review, f, indent=2, ensure_ascii=False)
        except (OSError, IOError) as e:
            log.error(f"Cannot write code review: {e}")
            raise PipelineStepError(f"Cannot write code review: {e}")
        print(f"  ✅ [Hermes] AI code review completed ({len(review['findings'])} findings, status={review['status']})")
        log.info(f"AI code review: {len(review['findings'])} findings, status={review['status']}")
        record_step_verdict(session, "code-review", review["status"], [str(out_path)])
        return str(out_path)
    except PipelineStepError:
        raise
    except Exception as e:
        log.error(f"Code review step failed: {e}")
        raise PipelineStepError(f"Code review step failed: {e}")


@timed_step
def step_final_report(session: PipelineSession) -> str:
    """Step 9: 小明 — AI-powered final report generation.

    Uses LLM to summarize the entire pipeline run with executive summary,
    key findings, artifact inventory, and next steps.
    Falls back to template if LLM is unavailable.
    """
    try:
        print("  📋 [小明] Generating AI-powered final report...")
        log.info("Generating final report")

        out_path = session.session_dir / "final-report.md"

        # Read artifact summaries (first 100 chars of each artifact)
        artifact_summaries: dict[str, str] = {}
        for key, path in session.artifacts.items():
            try:
                content = Path(path).read_text()[:200]
                first_line = content.split("\n", 1)[0].strip("# ").strip()
                artifact_summaries[key] = first_line or "(binary/empty)"
            except Exception:
                artifact_summaries[key] = "(cannot read)"

        # report-v1 输出契约（P2）：章节骨架 + 结束哨兵 + 缺章定向补全。
        from yuleosh.pipeline.artifact_contract import (
            blocking_issues as _contract_blocking,
            build_patch_prompt as _build_patch,
            is_contract_document as _is_contract_doc,
            load_contract_text as _load_contract_text,
            merge_patch as _merge_patch,
            missing_section_keys as _missing_keys,
            validate_contract as _validate_contract,
        )
        from yuleosh.pipeline.reporting_contracts import (
            FINAL_REPORT_CONTRACT,
            FINAL_REPORT_CONTRACT_VERSION,
        )

        contract_text = _load_contract_text(
            session.project_dir, FINAL_REPORT_CONTRACT
        )
        system_prompt, user_prompt = build_final_report_prompt(
            session_name=session.name,
            session_status=session.status,
            spec_path=session.spec_path,
            steps=session.steps,
            errors=session.errors,
            artifact_paths=session.artifacts,
            artifact_summaries=artifact_summaries,
            contract_text=contract_text,
        )

        try:
            usage_total = {
                "total_tokens": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
            }
            contract_issues: list[dict] = []
            patched_sections: list[str] = []

            def _add_usage(res: dict) -> None:
                u = res.get("usage") or {}
                for k in usage_total:
                    try:
                        usage_total[k] += int(u.get(k, 0) or 0)
                    except (TypeError, ValueError):
                        pass

            result = _call_llm(session, system_prompt, user_prompt, max_tokens=6144)
            llm_report = result["content"]
            _add_usage(result)

            contract_issues = _validate_contract(llm_report, FINAL_REPORT_CONTRACT)
            patch_keys = _missing_keys(contract_issues, FINAL_REPORT_CONTRACT)
            if (
                _contract_blocking(contract_issues)
                and patch_keys
                and _is_contract_doc(llm_report)
            ):
                try:
                    try:
                        upstream_text = Path(session.spec_path).read_text(
                            encoding="utf-8"
                        )
                    except OSError:
                        upstream_text = ""
                    p_sys, p_user = _build_patch(
                        patch_keys,
                        contract=FINAL_REPORT_CONTRACT,
                        spec_content=upstream_text,
                        doc=llm_report,
                        contract_text=contract_text,
                    )
                    patch_result = _call_llm(
                        session, p_sys, p_user, max_tokens=4000
                    )
                    llm_report = _merge_patch(
                        llm_report, patch_result["content"], FINAL_REPORT_CONTRACT
                    )
                    _add_usage(patch_result)
                    patched_sections = patch_keys
                    contract_issues = _validate_contract(
                        llm_report, FINAL_REPORT_CONTRACT
                    )
                except Exception as pe:  # noqa: BLE001 - 补全失败不丢主报告
                    log.warning(
                        "Final report targeted patch failed (non-fatal): %s", pe
                    )

            has_blocking = bool(_contract_blocking(contract_issues))
            try:
                (session.session_dir / "final-report-contract-report.json").write_text(
                    json.dumps(
                        {
                            "contract_version": FINAL_REPORT_CONTRACT_VERSION,
                            "compliance": (
                                "legacy"
                                if not _is_contract_doc(llm_report)
                                else ("partial" if has_blocking else "ok")
                            ),
                            "issues": contract_issues,
                            "patched_sections": patched_sections,
                        },
                        indent=2,
                        ensure_ascii=False,
                    )
                )
            except OSError as e:
                log.warning("Cannot write final-report contract report: %s", e)

            log.info(
                "LLM returned %d tokens for final report (prompt=%s, completion=%s)",
                usage_total["total_tokens"],
                usage_total["prompt_tokens"],
                usage_total["completion_tokens"],
            )
            session.token_usage_total += usage_total["total_tokens"]
            session.token_usage_steps.append(
                {"step": "final-report", "usage": usage_total}
            )

            full_output = (
                f"# Final Report: {session.name}\n\n"
                f"> Generated by: LLM ({result.get('model', 'unknown')})\n"
                f"> Tokens: {usage_total['total_tokens']} "
                f"(prompt {usage_total['prompt_tokens']} + "
                f"completion {usage_total['completion_tokens']})\n\n"
                f"{llm_report}"
            )
            try:
                out_path.write_text(full_output)
            except OSError as e:
                log.error(f"Cannot write final report: {e}")
                raise PipelineStepError(f"Cannot write final report: {e}")
        except (RuntimeError, PipelineStepError) as llm_err:
            # Fallback to template-based report if LLM fails
            log.warning(f"LLM call for final report failed, using template fallback: {llm_err}")
            lines = [
                f"# Final Report: {session.name}",
                f"",
                f"**Status**: {session.status}",
                f"**Spec**: {session.spec_path}",
                f"**Created**: {session.created_at}",
                f"**Completed**: {session.updated_at}",
                f"",
                f"> ⚠\ufe0f AI-powered summary unavailable \u2014 LLM call failed",
                f"",
                f"## Pipeline Steps",
                f"",
            ]
            for step in session.steps:
                status_icon = {"completed": "\u2705", "running": "\U0001f504", "pending": "\u23f3", "failed": "\u274c"}
                icon = status_icon.get(step["status"], "\u2753")
                lines.append(
                    f"{icon} **Step {step['step']}** [{step['agent']}] "
                    f"{step['name']}: {step['status']}"
                )
            if session.errors:
                lines.extend(["", "## Errors", ""])
                for e in session.errors:
                    lines.append(f"- \u274c {e}")
            lines.extend(["", "## Artifacts", ""])
            for key, path in session.artifacts.items():
                lines.append(f"- **{key}**: {path}")
            try:
                out_path.write_text("\n".join(lines))
            except OSError as e:
                log.error(f"Cannot write final report: {e}")
                raise PipelineStepError(f"Cannot write final report: {e}")

        print(f"  ✅ Final report at {out_path}")
        log.info(f"Final report generated at {out_path}")
        return str(out_path)
    except PipelineStepError:
        raise
    except Exception as e:
        log.error(f"Final report step failed: {e}")
        raise PipelineStepError(f"Final report step failed: {e}")
