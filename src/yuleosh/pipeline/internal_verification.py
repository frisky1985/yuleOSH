"""P1 internal deterministic verifiers.

Closes the generation/verification split for the two steps that previously had
no linked verifier (``test-planning`` and ``final-report``).  These checks are
deterministic and run *after* the generation handler produces its artifact: a
successful generation does **not** turn the step green unless the corresponding
``*.verify`` checker also passes and leaves a verification evidence record.

Fail-closed contract:
  * no verification record        -> unverified, not green
  * verification failed           -> failed, not green
  * evidence missing / tampered   -> failed, not green
  * reported facts != actual facts -> failed, not green
  * narrative contradicts facts   -> failed, not green
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any

from yuleosh.pipeline.session import PipelineStepError

#: Markdown sections a test plan must contain.
REQUIRED_TEST_PLAN_SECTIONS = (
    "Test Strategy",
    "Traceability Matrix",
    "Coverage Targets",
    "Test Environment",
)

#: Test levels that must be mentioned in the plan.
REQUIRED_TEST_LEVELS = ("Unit", "Integration", "E2E")

#: Columns the traceability matrix must expose.
REQUIRED_TRACE_COLUMNS = (
    "requirement_id",
    "test_case_id",
    "level",
    "status",
    "preconditions",
    "expected_result",
    "acceptance_criteria",
)

#: Marker treated as a deliberate non-requirement supplementary test case.
_NA_MARKER = "N/A"

#: Narrative phrases that claim an overall pass.  Only checked when the
#: underlying execution facts are *not* green — a truthful all-green report may
#: use them freely.
_PASS_NARRATIVE_PATTERNS = (
    re.compile(r"pipeline\s*:?\s*(pass|passed)", re.IGNORECASE),
    re.compile(r"all\s+gates?\s+(passed|pass)", re.IGNORECASE),
    re.compile(r"all\s+steps?\s+(passed|pass)", re.IGNORECASE),
    re.compile(r"overall[\s\S]{0,20}?(pass|passed)", re.IGNORECASE),
)
_PASS_NARRATIVE_ZH = (
    "全部通过", "所有门禁通过", "全部门禁通过", "流水线通过", "全部步骤通过",
)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _artifact_fact(path: str) -> dict[str, Any]:
    p = Path(path)
    fact: dict[str, Any] = {"path": str(path), "exists": False, "size": 0, "sha256": ""}
    if p.is_file():
        try:
            fact["exists"] = True
            fact["size"] = p.stat().st_size
            fact["sha256"] = _sha256_file(str(p))
        except OSError:
            fact["exists"] = False
    return fact


def _heading_lines(text: str) -> list[str]:
    return [
        line.strip()
        for line in text.splitlines()
        if re.match(r"^#{1,6}\s+", line.strip())
    ]


def _parse_traceability_table(text: str) -> tuple[list[str], list[dict[str, str]]]:
    """Return (columns, rows) for the first table under the Traceability Matrix
    heading.  Returns ([], []) when no table is found."""
    lines = text.splitlines()
    # Locate the traceability section.
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^#{1,6}\s+", line) and "traceability matrix" in line.lower():
            start = i + 1
            break
    if start is None:
        return [], []
    # Find the first table line after the heading.
    table_start = None
    for i in range(start, len(lines)):
        if lines[i].lstrip().startswith("|"):
            table_start = i
            break
    if table_start is None:
        return [], []
    table_lines = []
    for i in range(table_start, len(lines)):
        if not lines[i].lstrip().startswith("|"):
            break
        table_lines.append(lines[i].strip())
    if len(table_lines) < 2:
        return [], []
    def _norm(col: str) -> str:
        return re.sub(r"[\s\-]+", "_", col.strip().lower())

    columns = [_norm(c) for c in table_lines[0].strip("|").split("|")]
    rows: list[dict[str, str]] = []
    for raw in table_lines[2:]:  # skip header + separator
        cells = [c.strip() for c in raw.strip("|").split("|")]
        row: dict[str, str] = {}
        for idx, col in enumerate(columns):
            row[col] = cells[idx] if idx < len(cells) else ""
        rows.append(row)
    return columns, rows


def _check(name: str, passed: bool, detail: str = "") -> dict[str, Any]:
    return {"name": name, "passed": bool(passed), "detail": detail}


# ---------------------------------------------------------------------------
# Test plan verification
# ---------------------------------------------------------------------------

def verify_test_plan(plan_path: str, requirements: list[str]) -> dict[str, Any]:
    """Deterministically verify a generated test plan.

    Returns a dict with ``status`` ("passed"|"failed"), ``checks``,
    ``requirement_ids``, ``traced_requirement_ids`` and ``test_case_count``.
    """
    checks: list[dict[str, Any]] = []
    traced: set[str] = set()
    test_case_count = 0
    req_ids = list(requirements or [])

    path = Path(plan_path)
    text = ""
    file_ok = path.is_file()
    if file_ok:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            file_ok = False
    checks.append(_check("plan_file_readable", file_ok,
                         "" if file_ok else f"cannot read {plan_path}"))
    if not file_ok:
        return _verdict(checks, req_ids, sorted(traced), test_case_count)

    headings = _heading_lines(text)
    for section in REQUIRED_TEST_PLAN_SECTIONS:
        present = any(section.lower() in h.lower() for h in headings)
        checks.append(_check(
            f"section:{section}", present,
            "" if present else f"missing section: {section}",
        ))

    for level in REQUIRED_TEST_LEVELS:
        present = level.lower() in text.lower()
        checks.append(_check(
            f"level:{level}", present,
            "" if present else f"missing test level: {level}",
        ))

    columns, rows = _parse_traceability_table(text)
    missing_cols = [c for c in REQUIRED_TRACE_COLUMNS if c not in columns]
    checks.append(_check(
        "traceability_columns", not missing_cols,
        "" if not missing_cols else f"missing columns: {missing_cols}",
    ))

    test_case_count = len(rows)
    checks.append(_check(
        "has_test_cases", test_case_count > 0,
        "" if test_case_count > 0 else "traceability matrix has no test cases",
    ))

    incomplete_rows: list[str] = []
    for idx, row in enumerate(rows, start=1):
        req = (row.get("requirement_id") or "").strip()
        tc = (row.get("test_case_id") or "").strip()
        for col in ("preconditions", "expected_result", "acceptance_criteria"):
            if not (row.get(col) or "").strip():
                incomplete_rows.append(f"row {idx} missing {col}")
        if req and req.upper() != _NA_MARKER:
            traced.add(req)
        if not req and not tc:
            incomplete_rows.append(f"row {idx} missing requirement_id and test_case_id")
    checks.append(_check(
        "rows_complete", not incomplete_rows,
        "" if not incomplete_rows else "; ".join(incomplete_rows),
    ))

    missing_reqs = [r for r in req_ids if r not in traced]
    checks.append(_check(
        "requirements_covered", not missing_reqs,
        "" if not missing_reqs else f"requirements without test cases: {missing_reqs}",
    ))

    unknown = sorted(r for r in traced if r not in req_ids)
    checks.append(_check(
        "no_unknown_requirements", not unknown,
        "" if not unknown else f"unknown requirement ids: {unknown}",
    ))

    return _verdict(checks, req_ids, sorted(traced), test_case_count)


def _verdict(checks, req_ids, traced, count) -> dict[str, Any]:
    passed = all(c["passed"] for c in checks)
    return {
        "status": "passed" if passed else "failed",
        "checks": checks,
        "requirement_ids": req_ids,
        "traced_requirement_ids": traced,
        "test_case_count": count,
    }


# ---------------------------------------------------------------------------
# Final-report execution facts
# ---------------------------------------------------------------------------

def build_execution_facts(session) -> dict[str, Any]:
    """Stable pre-report execution facts.

    Deliberately excludes the ``final-report`` step and its own artifact so the
    report cannot self-reference its own (not-yet-produced) verification result.
    """
    steps: list[dict[str, Any]] = []
    for step in getattr(session, "steps", []) or []:
        if step.get("name") == "final-report":
            continue
        steps.append({
            "name": step.get("name"),
            "status": step.get("status"),
            "agent": step.get("agent"),
        })

    from yuleosh.pipeline.activity_results import (
        aggregate_activity_gate_status, build_activity_results,
    )
    results = build_activity_results(
        session.steps,
        getattr(session, "verification_independence", {}),
        getattr(session, "artifacts", {}),
        diff_skip_decisions=getattr(session, "diff_skip_decisions", []),
        run_plan=getattr(session, "run_plan", None),
    )
    gate_statuses = aggregate_activity_gate_status(results)

    artifacts: dict[str, Any] = {}
    for key, artifact_path in (getattr(session, "artifacts", {}) or {}).items():
        if key == "final-report":
            continue
        artifacts[key] = _artifact_fact(artifact_path)

    run_plan = getattr(session, "run_plan", None)
    run_plan_summary = None
    if isinstance(run_plan, dict):
        run_plan_summary = run_plan.get("summary")
    elif hasattr(run_plan, "get"):
        try:
            run_plan_summary = run_plan.get("summary")
        except Exception:
            run_plan_summary = None

    return {
        "session": {
            "name": getattr(session, "name", ""),
            "status": getattr(session, "status", ""),
        },
        "steps": steps,
        "status_counts": dict(Counter(s["status"] for s in steps)),
        "gate_statuses": gate_statuses,
        "artifacts": artifacts,
        "errors": list(getattr(session, "errors", []) or []),
        "run_plan_summary": run_plan_summary,
    }


def attach_execution_facts(session, report_path: str) -> str:
    """Write ``final-report-facts.json`` next to the report and append an
    ``## Execution Facts`` section to the report. Returns the facts path."""
    facts = build_execution_facts(session)
    facts_path = Path(report_path).with_name("final-report-facts.json")
    facts_path.write_text(
        json.dumps(facts, indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )
    report = Path(report_path)
    text = report.read_text(encoding="utf-8") if report.exists() else ""
    if "## Execution Facts" not in text:
        report.write_text(
            text + f"\n\n## Execution Facts\n\nFacts file: `{facts_path.name}`\n",
            encoding="utf-8",
        )
    return str(facts_path)


def _narrative_claims_pass(text: str) -> bool:
    if any(p.search(text) for p in _PASS_NARRATIVE_PATTERNS):
        return True
    return any(zh in text for zh in _PASS_NARRATIVE_ZH)


def verify_final_report(session, report_path: str) -> dict[str, Any]:
    """Recompute actual facts and verify the report is truthful and evidence is
    intact. Fail-closed: any mismatch fails the step."""
    checks: list[dict[str, Any]] = []

    actual = build_execution_facts(session)

    # 1. Reported facts file exists and matches actual facts exactly.
    facts_path = Path(report_path).with_name("final-report-facts.json")
    reported: dict[str, Any] | None = None
    if facts_path.is_file():
        try:
            reported = json.loads(facts_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            reported = None
    facts_match = reported is not None and reported == actual
    checks.append(_check(
        "execution_facts_match", facts_match,
        "" if facts_match else "reported execution facts do not equal actual facts",
    ))

    # 2. Report must reference the facts section.
    report_text = ""
    report_readable = False
    try:
        report_text = Path(report_path).read_text(encoding="utf-8")
        report_readable = True
    except OSError:
        report_readable = False
    checks.append(_check(
        "report_readable", report_readable,
        "" if report_readable else f"cannot read report {report_path}",
    ))
    has_section = "## Execution Facts" in report_text
    checks.append(_check(
        "report_has_execution_facts", has_section,
        "" if has_section else "report missing ## Execution Facts section",
    ))

    # 3. Every pre-report artifact must exist, be non-empty, and hash cleanly.
    broken_artifacts = [
        key for key, fact in actual["artifacts"].items()
        if not fact["exists"] or fact["size"] <= 0 or not fact["sha256"]
    ]
    checks.append(_check(
        "pre_report_artifacts_present", not broken_artifacts,
        "" if not broken_artifacts
        else f"missing/empty/non-hashable artifacts: {broken_artifacts}",
    ))

    # 4. Audit hash chain must verify (no tampering / reordering / deletion).
    chain_valid = True
    chain_detail = ""
    try:
        from yuleosh.audit.model import AuditLog
        audit_root = os.environ.get("YULEOSH_AUDIT_ROOT")
        result = AuditLog(data_root=audit_root).verify()
        chain_valid = bool(result.get("valid"))
        if not chain_valid:
            chain_detail = result.get("reason") or "audit hash chain broken"
    except Exception as exc:  # noqa: BLE001 — fail-closed on infra errors
        chain_valid = False
        chain_detail = f"audit verify error: {exc}"
    checks.append(_check(
        "audit_hash_chain", chain_valid,
        "" if chain_valid else chain_detail,
    ))

    # 5. Narrative must not contradict the facts.
    facts_are_green = (
        actual["session"]["status"] != "failed"
        and not any(s["status"] == "failed" for s in actual["steps"])
        and not any(v == "failed" for v in actual["gate_statuses"].values())
        and not actual["errors"]
    )
    narrative_ok = facts_are_green or not _narrative_claims_pass(report_text)
    checks.append(_check(
        "narrative_consistent_with_facts", narrative_ok,
        "" if narrative_ok else "report claims pass while facts are not green",
    ))

    passed = all(c["passed"] for c in checks)
    return {
        "status": "passed" if passed else "failed",
        "checks": checks,
        "facts_match": facts_match,
        "artifacts_checked": list(actual["artifacts"].keys()),
    }


def _failure_reason(result: dict[str, Any]) -> str:
    failed = [c for c in result.get("checks", []) if not c.get("passed")]
    details = [c.get("detail") or c.get("name") for c in failed]
    text = "; ".join(d for d in details if d)
    return (text[:500] or "verification failed")


def run_internal_verification(session, step_key: str, output_path: str) -> str | None:
    """Run the deterministic checker for a generation step that has an internal
    verifier sub-activity.

    Writes ``<step>-verification.json``, records the child ledger keyed by
    ``<step>.verify`` (activity_id, not step_key), records an audit verdict, and
    raises :class:`PipelineStepError` on failure so the step cannot go green.

    Returns the evidence path on success, or ``None`` for steps without an
    internal verifier.
    """
    from yuleosh.pipeline.process_coverage import _INTERNAL_VERIFIERS
    if step_key not in _INTERNAL_VERIFIERS.values():
        return None
    activity_id = f"{step_key}.verify"

    if step_key == "test-planning":
        requirements: list[str] = []
        try:
            from yuleosh.pipeline.stages import _parse_spec
            parsed = _parse_spec(getattr(session, "spec_path", ""))
            requirements = [
                r.get("name") for r in parsed.get("requirements", [])
                if r.get("name")
            ]
        except Exception:  # noqa: BLE001 — fail-closed: empty reqs still checked
            requirements = []
        result = verify_test_plan(output_path, requirements)
    elif step_key == "final-report":
        result = verify_final_report(session, output_path)
    else:  # pragma: no cover - guarded above
        return None

    evidence_path = Path(output_path).with_name(f"{step_key}-verification.json")
    evidence_path.write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    passed = result.get("status") == "passed"
    step_status = "completed" if passed else "failed"
    reason = None if passed else _failure_reason(result)

    try:
        input_digest = "sha256:" + _sha256_file(output_path)
    except OSError:
        input_digest = None

    from yuleosh.pipeline.verification_independence import record
    record(
        session,
        activity_id,
        step_status=step_status,
        artifact_path=str(evidence_path),
        reason=reason,
        verifier=f"{activity_id}-checker",
        checker_version="p1-v1",
        input_digest=input_digest,
    )

    try:
        from yuleosh.pipeline.step_handlers import record_step_verdict
        record_step_verdict(
            session, activity_id, "pass" if passed else "fail", [str(evidence_path)]
        )
    except Exception:  # noqa: BLE001 - audit recording is non-fatal
        pass

    if not passed:
        raise PipelineStepError(f"internal verification failed: {activity_id}")
    return str(evidence_path)
