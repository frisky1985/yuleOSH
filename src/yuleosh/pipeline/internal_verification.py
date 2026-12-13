"""Deterministic verification subactivities for generated pipeline artifacts."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from yuleosh.pipeline.session import PipelineStepError
from yuleosh.pipeline.step_handlers.audit_utils import record_step_verdict
from yuleosh.pipeline.verification_independence import record

CHECKER_VERSION = "p1-v1"
_INTERNAL_STEPS = frozenset({"test-planning", "final-report"})
_TRACE_COLUMNS = {
    "requirement_id": "requirement id",
    "test_case_id": "test case id",
    "level": "level",
    "status": "status",
    "preconditions": "preconditions",
    "expected_result": "expected result",
    "acceptance_criteria": "acceptance criteria",
}


def _check(check_id: str, passed: bool, detail: str) -> dict:
    return {"id": check_id, "passed": bool(passed), "detail": detail}


def _sha256(path: Path) -> str | None:
    try:
        if not path.is_file():
            return None
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _read_text(path: Path) -> str:
    try:
        if not path.is_file():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _traceability_table(text: str) -> tuple[dict[str, int], list[dict[str, str]]]:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if "|" not in line or "requirement id" not in line.lower():
            continue
        headers = [cell.strip() for cell in line.strip().strip("|").split("|")]
        columns: dict[str, int] = {}
        for column_index, header in enumerate(headers):
            normalised = header.lower()
            for key, expected in _TRACE_COLUMNS.items():
                if key == "level" and normalised.startswith("level"):
                    columns[key] = column_index
                elif normalised == expected:
                    columns[key] = column_index
        if "test_case_id" not in columns:
            continue
        rows: list[dict[str, str]] = []
        for raw in lines[index + 2:]:
            if "|" not in raw or not raw.strip().startswith("|"):
                break
            cells = [cell.strip() for cell in raw.strip().strip("|").split("|")]
            cells.extend([""] * (len(headers) - len(cells)))
            if not any(cells):
                continue
            rows.append({
                key: cells[column_index] if column_index < len(cells) else ""
                for key, column_index in columns.items()
            })
        return columns, rows
    return {}, []


def verify_test_plan(plan_path, requirements) -> dict:
    path = Path(plan_path)
    text = _read_text(path)
    headings = [
        line.strip().lower() for line in text.splitlines()
        if line.lstrip().startswith("#")
    ]
    required_sections = {
        "test_strategy": any("test strategy" in heading for heading in headings),
        "traceability": any(
            "traceability" in heading and "requirement" in heading
            for heading in headings
        ),
        "coverage_targets": any("coverage targets" in heading for heading in headings),
        "test_environment": any("test environment" in heading for heading in headings),
    }
    columns, rows = _traceability_table(text)
    expected_ids = sorted({
        str(requirement.get("name", "")).upper()
        for requirement in requirements
        if requirement.get("name")
    })
    traced_ids = sorted({
        match.upper()
        for row in rows
        for match in re.findall(r"\b[A-Za-z]{2,4}-\d+\b", row.get("requirement_id", ""))
    })
    missing_ids = sorted(set(expected_ids) - set(traced_ids))
    unknown_ids = sorted(set(traced_ids) - set(expected_ids))
    missing_columns = sorted(set(_TRACE_COLUMNS) - set(columns))
    complete_rows = [
        row for row in rows
        if row.get("requirement_id") and row.get("test_case_id")
    ]
    oracle_gaps = [
        row.get("test_case_id") or f"row {index}"
        for index, row in enumerate(rows, start=1)
        if any(not row.get(key) for key in (
            "preconditions", "expected_result", "acceptance_criteria"
        ))
    ]
    lower = text.lower()
    checks = [
        _check("artifact_nonempty", bool(text.strip()), str(path)),
        _check(
            "required_sections",
            all(required_sections.values()),
            ", ".join(key for key, present in required_sections.items() if not present)
            or "all required sections present",
        ),
        _check(
            "test_levels",
            all(level in lower for level in ("unit", "integration", "e2e")),
            "unit, integration and E2E levels required",
        ),
        _check(
            "coverage_targets",
            all(metric in lower for metric in (
                "line coverage", "branch coverage", "requirement coverage"
            )),
            "line, branch and requirement coverage targets required",
        ),
        _check(
            "test_case_rows",
            bool(rows) and len(complete_rows) == len(rows) and not missing_columns,
            f"rows={len(rows)}; missing_columns={missing_columns}",
        ),
        _check(
            "requirement_traceability",
            not missing_ids and not unknown_ids,
            f"missing={missing_ids}; unknown={unknown_ids}",
        ),
        _check(
            "test_oracles",
            bool(rows) and not oracle_gaps and not missing_columns,
            f"rows missing preconditions/expected result/acceptance criteria: {oracle_gaps}",
        ),
    ]
    return {
        "status": "passed" if all(check["passed"] for check in checks) else "failed",
        "checker_version": CHECKER_VERSION,
        "artifact": str(path),
        "requirement_ids": expected_ids,
        "traced_requirement_ids": traced_ids,
        "test_case_count": len(rows),
        "checks": checks,
    }


def _artifact_facts(artifacts) -> dict:
    facts = {}
    for key, raw_path in sorted((artifacts or {}).items()):
        if key == "final-report":
            continue
        path = Path(str(raw_path))
        exists = path.is_file()
        try:
            size = path.stat().st_size if exists else 0
        except OSError:
            size = 0
        facts[str(key)] = {
            "path": str(path),
            "exists": exists,
            "size": size,
            "sha256": _sha256(path) if exists else None,
        }
    return facts


def build_execution_facts(session) -> dict:
    """Build stable pre-report facts; the report cannot include its own future verdict."""
    from yuleosh.pipeline.activity_results import (
        aggregate_activity_gate_status,
        build_activity_results,
    )
    from yuleosh.pipeline.process_coverage import build_coverage_matrix

    steps = [
        step for step in (getattr(session, "steps", []) or [])
        if (step.get("name") or step.get("key")) != "final-report"
    ]
    step_facts = [{
        "step": step.get("step"),
        "name": step.get("name") or step.get("key"),
        "agent": step.get("agent"),
        "status": step.get("status", "pending"),
        "output_path": step.get("output_path"),
        "errors": list(step.get("errors", [])),
    } for step in steps]
    artifacts = _artifact_facts(getattr(session, "artifacts", {}))
    coverage = [
        activity for activity in build_coverage_matrix()
        if activity.step_key != "final-report"
    ]
    activity_results = build_activity_results(
        steps,
        verification_independence=getattr(session, "verification_independence", {}),
        artifacts=getattr(session, "artifacts", {}),
        diff_skip_decisions=getattr(session, "diff_skip_decisions", []),
        run_plan=getattr(session, "run_plan", None),
        activities=coverage,
    )
    gate_statuses = aggregate_activity_gate_status(activity_results, coverage)
    gate_statuses.pop("G24", None)
    run_plan = getattr(session, "run_plan", None)
    run_plan_summary = None
    if isinstance(run_plan, dict):
        run_plan_summary = run_plan.get("summary")
        if run_plan_summary is None:
            decisions = run_plan.get("decisions", [])
            run_plan_summary = dict(Counter(
                str(decision.get("action", "run")) for decision in decisions
            ))
            run_plan_summary["total"] = len(decisions)
    return {
        "schema_version": 1,
        "scope": "before final-report self-verification",
        "session": getattr(session, "name", ""),
        "session_status": getattr(session, "status", ""),
        "spec_path": getattr(session, "spec_path", ""),
        "steps": step_facts,
        "status_counts": dict(sorted(Counter(
            step["status"] for step in step_facts
        ).items())),
        "gate_statuses": gate_statuses,
        "artifacts": artifacts,
        "errors": list(getattr(session, "errors", []) or []),
        "run_plan_summary": run_plan_summary,
    }


def attach_execution_facts(session, report_path) -> str:
    facts_path = Path(session.session_dir) / "final-report-facts.json"
    facts = build_execution_facts(session)
    try:
        facts_path.write_text(json.dumps(facts, indent=2, sort_keys=True), encoding="utf-8")
        available = sum(
            1 for artifact in facts["artifacts"].values()
            if artifact["exists"] and artifact["size"] > 0
        )
        block = (
            "\n\n## Execution Facts\n\n"
            f"- Scope: {facts['scope']}\n"
            f"- Session status: {facts['session_status']}\n"
            f"- Step status counts: `{json.dumps(facts['status_counts'], sort_keys=True)}`\n"
            f"- Gate statuses: `{json.dumps(facts['gate_statuses'], sort_keys=True)}`\n"
            f"- Nonempty artifact evidence: {available}/{len(facts['artifacts'])}\n"
            "- Machine-readable facts: `final-report-facts.json`\n"
        )
        with Path(report_path).open("a", encoding="utf-8") as stream:
            stream.write(block)
    except OSError as exc:
        raise PipelineStepError(f"Cannot write final report execution facts: {exc}")
    return str(facts_path)


def verify_final_report(session, report_path) -> dict:
    path = Path(report_path)
    text = _read_text(path)
    facts_path = path.parent / "final-report-facts.json"
    actual = build_execution_facts(session)
    try:
        reported = json.loads(facts_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        reported = None
        facts_error = str(exc)
    else:
        facts_error = ""
    evidence_ok = all(
        artifact["exists"] and artifact["size"] > 0 and artifact["sha256"]
        for artifact in actual["artifacts"].values()
    )
    try:
        from yuleosh.audit.model import AuditLog

        audit = AuditLog(data_root=os.environ.get("YULEOSH_AUDIT_ROOT") or None).verify()
        audit_ok = bool(audit.get("valid"))
        audit_detail = str(audit.get("reason") or f"checked={audit.get('checked', 0)}")
    except Exception as exc:  # verification must fail closed when audit is unreadable
        audit = {"valid": False, "reason": str(exc)}
        audit_ok = False
        audit_detail = str(exc)
    narrative = text.split("## Execution Facts", 1)[0].lower()
    success_patterns = (
        r"\bpipeline\s*:\s*(?:pass|passed)\b",
        r"(?<!not )\ball gates (?:are )?passed\b",
        r"(?<!not )\ball steps (?:are )?passed\b",
        r"\boverall(?:\s+status)?\s*:\s*(?:pass|passed)\b",
        r"全部通过|所有门禁通过|全部门禁通过|流水线通过|全部步骤通过",
    )
    success_claims = [
        match.group(0)
        for pattern in success_patterns
        if (match := re.search(pattern, narrative))
    ]
    actual_success = (
        actual["session_status"] == "completed"
        and all(step["status"] == "completed" for step in actual["steps"])
        and all(status == "passed" for status in actual["gate_statuses"].values())
    )
    contradictory_claims = [] if actual_success else success_claims
    checks = [
        _check("artifact_nonempty", bool(text.strip()), str(path)),
        _check(
            "facts_reference",
            "## Execution Facts" in text and "final-report-facts.json" in text,
            "report must reference its machine-readable execution facts",
        ),
        _check(
            "execution_facts",
            reported == actual,
            facts_error or "reported facts must equal independently recomputed facts",
        ),
        _check(
            "narrative_claims",
            not contradictory_claims,
            f"contradictory success claims: {contradictory_claims}",
        ),
        _check(
            "artifact_evidence",
            evidence_ok,
            "all registered pre-report artifacts must exist, be nonempty and hashable",
        ),
        _check("audit_chain", audit_ok, audit_detail),
    ]
    return {
        "status": "passed" if all(check["passed"] for check in checks) else "failed",
        "checker_version": CHECKER_VERSION,
        "artifact": str(path),
        "facts_path": str(facts_path),
        "checks": checks,
        "actual_facts": actual,
        "reported_facts": reported,
        "audit": audit,
    }


def run_internal_verification(session, step_key: str, output_path) -> str | None:
    if step_key not in _INTERNAL_STEPS:
        return None
    activity_id = f"{step_key}.verify"
    try:
        if step_key == "test-planning":
            from yuleosh.pipeline.stages import _parse_spec

            requirements = _parse_spec(session.spec_path).get("requirements", [])
            report = verify_test_plan(output_path, requirements)
        else:
            report = verify_final_report(session, output_path)
    except Exception as exc:
        report = {
            "status": "failed",
            "checker_version": CHECKER_VERSION,
            "artifact": str(output_path),
            "checks": [_check("verifier_error", False, str(exc))],
        }
    report["generated_at"] = datetime.now().isoformat()
    input_digest = _sha256(Path(str(output_path)))
    report["input_digest"] = input_digest
    evidence_path = Path(session.session_dir) / f"{step_key}-verification.json"
    try:
        evidence_path.write_text(
            json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
        )
    except OSError as exc:
        raise PipelineStepError(f"Cannot write internal verification evidence: {exc}")
    passed = report["status"] == "passed"
    reasons = [
        f"{check['id']}: {check['detail']}"
        for check in report["checks"] if not check["passed"]
    ]
    verdict = record(
        session,
        activity_id,
        "completed" if passed else "failed",
        evidence_path,
        "; ".join(reasons),
    )
    if verdict is not None:
        verdict["verifier"] = f"{activity_id}-checker"
        verdict["checker_version"] = CHECKER_VERSION
        verdict["input_digest"] = input_digest
    save = getattr(session, "_save", None)
    if callable(save):
        save()
    record_step_verdict(
        session, activity_id, report["status"], [str(output_path), str(evidence_path)]
    )
    if not passed:
        raise PipelineStepError(
            f"internal verification failed: {activity_id}: {'; '.join(reasons)}; "
            f"evidence={evidence_path}"
        )
    return str(evidence_path)


__all__ = [
    "CHECKER_VERSION",
    "attach_execution_facts",
    "build_execution_facts",
    "run_internal_verification",
    "verify_final_report",
    "verify_test_plan",
]
