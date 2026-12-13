"""Fail-closed activity results derived from existing pipeline session facts."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from yuleosh.pipeline.gates import GATE_STATUS_ORDER, aggregate_gate_status
from yuleosh.pipeline.process_coverage import ProcessActivity, build_coverage_matrix


def _status_rank(status: str) -> int:
    """Lower index = worse status (see ``GATE_STATUS_ORDER``). Unknown → worst."""
    try:
        return GATE_STATUS_ORDER.index(status)
    except ValueError:
        return 0


@dataclass(frozen=True)
class ActivityResult:
    activity_id: str
    step_key: str
    process_id: str
    gate_id: str
    status: str
    generation_status: str
    verification_status: str
    verification_channel: str
    verified_by: str | None
    producer: str | None
    verifier: str | None
    independence_level: str | None
    evidence_refs: tuple[str, ...]
    evidence_status: str
    started_at: str | None
    completed_at: str | None
    failure_reasons: tuple[str, ...]
    cached: bool
    input_digest: str | None
    checker_version: str | None

    def to_dict(self) -> dict:
        return {
            "activity_id": self.activity_id,
            "step_key": self.step_key,
            "process_id": self.process_id,
            "gate_id": self.gate_id,
            "status": self.status,
            "generation_status": self.generation_status,
            "verification_status": self.verification_status,
            "verification_channel": self.verification_channel,
            "verified_by": self.verified_by,
            "producer": self.producer,
            "verifier": self.verifier,
            "independence_level": self.independence_level,
            "evidence_refs": list(self.evidence_refs),
            "evidence_status": self.evidence_status,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "failure_reasons": list(self.failure_reasons),
            "cached": self.cached,
            "input_digest": self.input_digest,
            "checker_version": self.checker_version,
        }


def _plan_reason(decision: Mapping) -> str:
    reason = str(decision.get("reason") or decision.get("action") or "planned")
    approver = str(decision.get("approved_by") or "").strip()
    return f"{reason}; approved by {approver}" if approver else reason


def _plan_decisions(run_plan: Mapping | None) -> dict[str, Mapping]:
    raw = (run_plan or {}).get("decisions", [])
    return {
        str(decision.get("step_key")): decision
        for decision in raw
        if isinstance(decision, Mapping) and decision.get("step_key")
    }


def _artifact_verdict(path: str | None) -> str:
    if not path:
        return ""
    try:
        target = Path(path)
        if not target.is_file() or target.suffix.lower() != ".json":
            return ""
        data = json.loads(target.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    if data.get("skipped") is True:
        return "skipped"
    status = str(data.get("status", "")).strip().lower()
    if status in {"failed", "incomplete", "error"}:
        return "failed"
    if status == "skipped":
        return "skipped"
    if status in {"warn", "warning"}:
        return "warning"
    if status == "retry":
        return "retry"
    return ""


def _output_path(step: Mapping | None, artifacts: Mapping[str, str], key: str) -> str | None:
    if step and step.get("output_path"):
        return str(step["output_path"])
    value = artifacts.get(key)
    return str(value) if value else None


def _generation_status(step: Mapping | None, skip_reason: str | None) -> str:
    if step is None:
        return "skipped" if skip_reason is not None else "not_run"
    raw = str(step.get("status", "pending")).strip().lower()
    if raw == "failed":
        return "failed"
    if raw == "skipped" or skip_reason is not None:
        return "skipped"
    if raw != "completed":
        return "not_run"
    verdict = _artifact_verdict(step.get("output_path"))
    if verdict in {"failed", "skipped"}:
        return verdict
    return "completed"


def _verification_state(
    step: Mapping | None,
    ledger_entry: Mapping | None,
    skip_reason: str | None,
) -> tuple[str, list[str]]:
    if step is None:
        return ("skipped", [skip_reason]) if skip_reason is not None else ("not_run", [])
    raw = str(step.get("status", "pending")).strip().lower()
    reasons = [str(error) for error in step.get("errors", [])]
    if raw == "failed":
        return "failed", reasons
    if raw == "skipped" or skip_reason is not None:
        if skip_reason:
            reasons.append(skip_reason)
        return "skipped", reasons
    if raw != "completed":
        return "not_run", reasons

    verdict = _artifact_verdict(step.get("output_path"))
    if verdict:
        return verdict, reasons
    if not ledger_entry:
        return "unverified", reasons + ["missing verification record"]
    ledger_step_status = str(ledger_entry.get("step_status", "")).strip().lower()
    if ledger_step_status == "failed":
        return "failed", reasons + [str(ledger_entry.get("reason") or "verification failed")]
    level = str(ledger_entry.get("level", "")).strip().lower()
    if level == "none":
        reason = str(ledger_entry.get("reason") or "verification did not run")
        reasons.append(reason)
        if ledger_step_status in {"skipped", "blocked"}:
            return "skipped", reasons
        return "unverified", reasons
    if level not in {"isolated", "degraded"}:
        return "unverified", reasons + ["unknown verification independence level"]
    return "passed", reasons


def _evidence(paths: Sequence[str | None]) -> tuple[tuple[str, ...], str, list[str]]:
    refs = tuple(dict.fromkeys(str(path) for path in paths if path))
    missing: list[str] = []
    for path in refs:
        try:
            target = Path(path)
            usable = target.is_file() and target.stat().st_size > 0
        except OSError:
            usable = False
        if not usable:
            missing.append(f"missing or empty evidence: {path}")
    if not refs:
        missing.append("missing evidence reference")
    return refs, ("available" if refs and not missing else "missing"), missing


def _verification_overall(status: str, evidence_status: str) -> str:
    if status == "passed" and evidence_status != "available":
        return "unverified"
    return status


def _generation_overall(
    generation_status: str,
    verification_status: str,
    evidence_status: str,
) -> str:
    if generation_status == "not_applicable":
        return "not_applicable"
    if "failed" in {generation_status, verification_status}:
        return "failed"
    if generation_status == "skipped":
        return "skipped"
    if generation_status == "not_run":
        return "not_run"
    if verification_status in {"not_run", "skipped", "warning", "retry", "unverified"}:
        return verification_status
    if verification_status == "passed" and evidence_status == "available":
        return "passed"
    return "unverified"


def build_activity_results(
    steps: Sequence[dict],
    verification_independence: Mapping[str, dict] | None = None,
    artifacts: Mapping[str, str] | None = None,
    activities: Sequence[ProcessActivity] | None = None,
    diff_skip_decisions: Sequence[dict] | None = None,
    run_plan: Mapping | None = None,
) -> list[ActivityResult]:
    from yuleosh.pipeline.step_handlers import PIPELINE_STEPS

    coverage = list(activities) if activities is not None else build_coverage_matrix()
    coverage_by_id = {activity.activity_id: activity for activity in coverage}
    step_by_key = {
        str(step.get("name")): step
        for step in steps
        if isinstance(step, dict) and step.get("name")
    }
    ledger = verification_independence or {}
    artifact_paths = artifacts or {}
    agents = {step[0]: step[1] for step in PIPELINE_STEPS}
    skip_reasons = {
        str(decision.get("step")): str(decision.get("reason") or "diff skip")
        for decision in (diff_skip_decisions or [])
        if isinstance(decision, dict) and decision.get("step")
    }
    planned = _plan_decisions(run_plan)
    skip_reasons.update({
        key: _plan_reason(decision)
        for key, decision in planned.items()
        if decision.get("action") == "skipped"
    })
    results: list[ActivityResult] = []

    for activity in coverage:
        step = step_by_key.get(activity.step_key)
        skip_reason = skip_reasons.get(activity.step_key)
        output_path = _output_path(step, artifact_paths, activity.step_key)
        # Internal verifier sub-activities keep their own ledger keyed by
        # activity_id; all other activities use their step_key.
        ledger_key = (
            activity.activity_id
            if activity.parent_step_key is not None
            else activity.step_key
        )
        own_ledger = ledger.get(ledger_key) or {}
        own_errors = [str(error) for error in (step or {}).get("errors", [])]
        own_plan = planned.get(activity.step_key, {})
        own_na = own_plan.get("action") == "not_applicable"

        if activity.activity_type == "verification":
            if own_na:
                verification_status = "not_applicable"
                reasons = [_plan_reason(own_plan)]
            else:
                verification_status, reasons = _verification_state(
                    step, own_ledger, skip_reason
                )
            evidence_path = own_ledger.get("evidence") or output_path
            evidence_refs, evidence_status, evidence_reasons = _evidence([evidence_path])
            if verification_status in {"not_run", "skipped", "not_applicable"}:
                evidence_reasons = []
                evidence_status = "not_applicable"
            status = (
                "not_applicable" if verification_status == "not_applicable"
                else _verification_overall(verification_status, evidence_status)
            )
            results.append(ActivityResult(
                activity_id=activity.activity_id,
                step_key=activity.step_key,
                process_id=activity.process_id,
                gate_id=activity.gate_id,
                status=status,
                generation_status="not_applicable",
                verification_status=verification_status,
                verification_channel=activity.verification_channel,
                verified_by=None,
                producer=None,
                verifier=str(
                    own_ledger.get("verifier")
                    or (step or {}).get("agent")
                    or agents[activity.step_key]
                ),
                independence_level=own_ledger.get("level"),
                evidence_refs=evidence_refs,
                evidence_status=evidence_status,
                started_at=(step or {}).get("started_at"),
                completed_at=(step or {}).get("completed_at"),
                failure_reasons=tuple(dict.fromkeys(own_errors + reasons + evidence_reasons)),
                cached=bool((step or {}).get("cached", False)),
                input_digest=own_ledger.get("input_digest")
                or (step or {}).get("input_digest"),
                checker_version=own_ledger.get("checker_version"),
            ))
            continue

        if own_na:
            generation_status = "not_applicable"
            reasons = own_errors + [_plan_reason(own_plan)]
        else:
            generation_status = _generation_status(step, skip_reason)
            reasons = own_errors + ([skip_reason] if skip_reason else [])
        verifier_activity = coverage_by_id.get(activity.verified_by or "")
        verifier_step = None
        verifier_ledger: Mapping = {}
        verification_status = "not_run"
        verification_path = None
        if verifier_activity is not None:
            verifier_step = step_by_key.get(verifier_activity.step_key)
            verifier_ledger_key = (
                verifier_activity.activity_id
                if verifier_activity.parent_step_key is not None
                else verifier_activity.step_key
            )
            verifier_ledger = ledger.get(verifier_ledger_key) or {}
            verifier_plan = planned.get(verifier_activity.step_key, {})
            if verifier_plan.get("action") == "not_applicable":
                verification_status = "not_applicable"
                verifier_reasons = [_plan_reason(verifier_plan)]
            else:
                verification_status, verifier_reasons = _verification_state(
                    verifier_step,
                    verifier_ledger,
                    skip_reasons.get(verifier_activity.step_key),
                )
            reasons.extend(
                f"{verifier_activity.step_key}: {reason}"
                for reason in verifier_reasons
            )
            verification_path = (
                verifier_ledger.get("evidence")
                or _output_path(verifier_step, artifact_paths, verifier_activity.step_key)
            )
        elif generation_status == "completed":
            reasons.append("no verification activity linked")
            verification_status = "unverified"

        evidence_refs, evidence_status, evidence_reasons = _evidence([
            output_path, verification_path,
        ])
        if generation_status in {"not_run", "skipped", "not_applicable"}:
            evidence_reasons = []
            evidence_status = "not_applicable"
        status = _generation_overall(
            generation_status, verification_status, evidence_status
        )
        verifier_key = verifier_activity.step_key if verifier_activity else None
        results.append(ActivityResult(
            activity_id=activity.activity_id,
            step_key=activity.step_key,
            process_id=activity.process_id,
            gate_id=activity.gate_id,
            status=status,
            generation_status=generation_status,
            verification_status=verification_status,
            verification_channel=(
                verifier_activity.verification_channel
                if verifier_activity else "unassigned"
            ),
            verified_by=activity.verified_by,
            producer=str((step or {}).get("agent") or agents[activity.step_key]),
            verifier=(
                str(
                    verifier_ledger.get("verifier")
                    or (verifier_step or {}).get("agent")
                    or agents[verifier_key]
                )
                if verifier_key else None
            ),
            independence_level=verifier_ledger.get("level"),
            evidence_refs=evidence_refs,
            evidence_status=evidence_status,
            started_at=(step or {}).get("started_at"),
            completed_at=(step or {}).get("completed_at"),
            failure_reasons=tuple(dict.fromkeys(reasons + evidence_reasons)),
            cached=bool((step or {}).get("cached", False)),
            input_digest=(step or {}).get("input_digest"),
            checker_version=verifier_ledger.get("checker_version"),
        ))
    return results


def aggregate_activity_gate_status(
    results: Sequence[ActivityResult],
    activities: Sequence[ProcessActivity] | None = None,
) -> dict[str, str]:
    coverage = list(activities) if activities is not None else build_coverage_matrix()
    result_by_id = {result.activity_id: result for result in results}
    step_statuses: dict[str, str] = {}
    for activity in coverage:
        result = result_by_id.get(activity.activity_id)
        if result is None:
            mapped = "not-run"
        else:
            mapped = {
                "not_run": "not-run",
                "unverified": "not-run",
                "not_applicable": "not-run",
            }.get(result.status, result.status)
        # A physical step may map to several logical activities (e.g. a
        # generation + its internal verifier). Take the worst status so a
        # passed child cannot mask a missing/failed parent (worst-wins).
        existing = step_statuses.get(activity.step_key)
        if existing is None or _status_rank(mapped) < _status_rank(existing):
            step_statuses[activity.step_key] = mapped
    return aggregate_gate_status(step_statuses)


__all__ = [
    "ActivityResult",
    "aggregate_activity_gate_status",
    "build_activity_results",
]
