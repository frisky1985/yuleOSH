"""Serializable, fail-closed execution plans for the stable pipeline registry."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from yuleosh.ci.profile import ALWAYS_INCLUDE
from yuleosh.pipeline.gates import GATES


class RunPlanError(ValueError):
    """Raised when requested selectors or decisions would create an invalid plan."""


@dataclass(frozen=True)
class PlanDecision:
    step_key: str
    action: str
    source: str
    reason: str
    approved_by: str | None = None
    timestamp: str | None = None

    def to_dict(self) -> dict:
        return {
            "step_key": self.step_key,
            "action": self.action,
            "source": self.source,
            "reason": self.reason,
            "approved_by": self.approved_by,
            "timestamp": self.timestamp,
        }


@dataclass(frozen=True)
class RunPlan:
    profile: str
    decisions: tuple[PlanDecision, ...]
    warnings: tuple[str, ...] = ()
    spec_path: str | None = None

    def decision_for(self, step_key: str) -> PlanDecision:
        return self._by_key[step_key]

    @property
    def _by_key(self) -> dict[str, PlanDecision]:
        return {decision.step_key: decision for decision in self.decisions}

    @property
    def execution_keys(self) -> tuple[str, ...]:
        return tuple(
            decision.step_key for decision in self.decisions
            if decision.action == "run"
        )

    @property
    def registration_keys(self) -> tuple[str, ...]:
        return tuple(
            decision.step_key for decision in self.decisions
            if decision.action == "run" or decision.source == "resume"
        )

    @property
    def summary(self) -> dict[str, int]:
        return {
            "total": len(self.decisions),
            "run": sum(d.action == "run" for d in self.decisions),
            "skipped": sum(d.action == "skipped" for d in self.decisions),
            "not_applicable": sum(
                d.action == "not_applicable" for d in self.decisions
            ),
            "resume": sum(d.source == "resume" for d in self.decisions),
        }

    def select_steps(self, steps: Sequence[tuple]) -> list[tuple]:
        selected = set(self.registration_keys)
        return [step for step in steps if step[0] in selected]

    def diff_decisions(self) -> list[dict]:
        return [
            {"step": d.step_key, "reason": d.reason}
            for d in self.decisions
            if d.source == "diff"
        ]

    def to_dict(self) -> dict:
        return {
            "spec_path": self.spec_path,
            "profile": self.profile,
            "summary": self.summary,
            "warnings": list(self.warnings),
            "decisions": [decision.to_dict() for decision in self.decisions],
        }


def _selector_values(selectors: Sequence[str] | None) -> list[str]:
    values: list[str] = []
    for selector in selectors or []:
        values.extend(part.strip() for part in str(selector).split(",") if part.strip())
    return values


def _expand_selectors(
    selectors: Sequence[str] | None,
    known_steps: set[str],
) -> set[str]:
    gates = {gate["gate"].upper(): set(gate["step_keys"]) for gate in GATES}
    expanded: set[str] = set()
    for value in _selector_values(selectors):
        if value in known_steps:
            expanded.add(value)
        elif value.upper() in gates:
            expanded.update(gates[value.upper()])
        else:
            raise RunPlanError(f"unknown step or Gate: {value}")
    return expanded


def _timestamp() -> str:
    return datetime.now(UTC).isoformat()


def _decision(
    step_key: str,
    action: str,
    source: str,
    reason: str,
    approved_by: str | None = None,
) -> PlanDecision:
    return PlanDecision(
        step_key=step_key,
        action=action,
        source=source,
        reason=reason,
        approved_by=approved_by,
        timestamp=_timestamp() if action != "run" else None,
    )


def _verifier_decision(
    activity,
    matrix_by_id: dict,
    by_key: dict[str, PlanDecision],
) -> PlanDecision | None:
    """Resolve the RunPlan decision for a generation activity's verifier.

    ``activity.verified_by`` is an *activity_id*; for internal verifier
    sub-activities that id (e.g. ``test-planning.verify``) is **not** a
    pipeline step key, so it must be mapped through the coverage matrix to the
    verifier activity's ``step_key`` before looking up the decision.  Internal
    verifiers share their parent's step_key, so they inherit the parent's
    decision.
    """
    verifier_activity = matrix_by_id.get(activity.verified_by)
    if verifier_activity is None:
        return None
    return by_key.get(verifier_activity.step_key)


def _pair_warnings(decisions: Sequence[PlanDecision]) -> tuple[str, ...]:
    from yuleosh.pipeline.process_coverage import build_coverage_matrix

    matrix = build_coverage_matrix()
    by_key = {decision.step_key: decision for decision in decisions}
    matrix_by_id = {activity.activity_id: activity for activity in matrix}
    warnings: list[str] = []
    for activity in matrix:
        if activity.activity_type != "generation" or not activity.verified_by:
            continue
        generation = by_key.get(activity.step_key)
        verifier = _verifier_decision(activity, matrix_by_id, by_key)
        if (
            generation and verifier
            and generation.action == "run"
            and verifier.action == "skipped"
        ):
            warnings.append(
                f"verification incomplete: {activity.step_key} -> "
                f"{activity.verified_by} ({verifier.source}: {verifier.reason})"
            )
    return tuple(warnings)


def _internal_verification_preview(
    decisions: Sequence[PlanDecision],
) -> list[str]:
    """Render lines previewing each internal verifier sub-activity, inheriting
    its parent step's RunPlan decision (run -> VERIFY, skipped -> SKIP,
    not_applicable -> N/A)."""
    from yuleosh.pipeline.process_coverage import _INTERNAL_VERIFIERS

    by_key = {decision.step_key: decision for decision in decisions}
    labels = {"run": "VERIFY", "skipped": "SKIP", "not_applicable": "N/A"}
    lines: list[str] = []
    for child_id, parent_step in _INTERNAL_VERIFIERS.items():
        decision = by_key.get(parent_step)
        if decision is None:
            continue
        label = labels.get(decision.action, decision.action.upper())
        lines.append(f"{label} {child_id} [internal:{decision.source}]")
    return lines


def build_run_plan(
    steps: Sequence[tuple],
    *,
    profile_name: str = "safety",
    project_dir: str = "",
    only: Sequence[str] | None = None,
    skip: Sequence[str] | None = None,
    not_applicable: Sequence[str] | None = None,
    reason: str = "",
    approved_by: str | None = None,
    diff_decisions: Sequence[Any] = (),
    from_step: int = 0,
    spec_path: str | None = None,
) -> RunPlan:
    """Build a 104-entry plan without executing handlers or creating a session."""
    step_keys = [str(step[0]) for step in steps]
    known_steps = set(step_keys)
    if len(known_steps) != len(step_keys):
        raise RunPlanError("duplicate step keys in registry")

    try:
        from yuleosh.ci.profile import filter_steps_for_profile

        profile_steps = filter_steps_for_profile(
            list(steps), profile_name, project_dir
        )
    except ImportError:
        profile_steps = list(steps)
    profile_keys = {step[0] for step in profile_steps}
    only_keys = _expand_selectors(only, known_steps)
    skip_keys = _expand_selectors(skip, known_steps)
    na_keys = _expand_selectors(not_applicable, known_steps)
    protected = set(ALWAYS_INCLUDE)

    protected_skip = sorted((skip_keys | na_keys) & protected)
    if protected_skip:
        raise RunPlanError(
            "protected steps cannot be skipped: " + ", ".join(protected_skip)
        )
    if na_keys and (not reason.strip() or not (approved_by or "").strip()):
        raise RunPlanError(
            "not_applicable decisions require a reason and approved_by"
        )

    only_text = ", ".join(_selector_values(only))
    decisions: dict[str, PlanDecision] = {}
    for key in step_keys:
        if key not in profile_keys:
            decisions[key] = _decision(
                key, "skipped", "profile", f"profile '{profile_name}' excluded step"
            )
        elif only and key not in only_keys and key not in protected:
            decisions[key] = _decision(
                key, "skipped", "user", f"not selected by --only {only_text}"
            )
        elif only and key in protected and key not in only_keys:
            decisions[key] = _decision(
                key, "run", "policy", "protected by ALWAYS_INCLUDE"
            )
        else:
            decisions[key] = _decision(
                key, "run", "registry", f"selected by profile '{profile_name}'"
            )

    for key in sorted(skip_keys):
        decisions[key] = _decision(
            key, "skipped", "user", reason.strip() or "excluded by user"
        )
    for key in sorted(na_keys):
        decisions[key] = _decision(
            key, "not_applicable", "user", reason.strip(), approved_by.strip()
        )

    for item in diff_decisions or ():
        if isinstance(item, Mapping):
            key = str(item.get("step") or item.get("step_key") or "")
            item_reason = str(item.get("reason") or "diff skip")
        else:
            key = str(getattr(item, "step_key", ""))
            item_reason = str(getattr(item, "reason", "diff skip"))
        if key not in known_steps:
            raise RunPlanError(f"unknown step or Gate: {key}")
        if key not in protected and decisions[key].action == "run":
            decisions[key] = _decision(key, "skipped", "diff", item_reason)

    if from_step < 0:
        raise RunPlanError("from_step must be zero or positive")
    for index, key in enumerate(step_keys, start=1):
        if index < from_step and decisions[key].action == "run":
            decisions[key] = _decision(
                key, "skipped", "resume", f"before --from-step {from_step}"
            )

    ordered = tuple(decisions[key] for key in step_keys)
    if not any(decision.action == "run" for decision in ordered):
        raise RunPlanError("no steps remaining after RunPlan filtering")
    return RunPlan(
        profile=profile_name,
        decisions=ordered,
        warnings=_pair_warnings(ordered),
        spec_path=spec_path,
    )


def render_run_plan(plan: RunPlan) -> str:
    """Render all non-default decisions; this function never executes a plan."""
    summary = plan.summary
    lines = [
        "DRY-RUN RunPlan — no steps executed",
        (
            f"profile={plan.profile} total={summary['total']} run={summary['run']} "
            f"skipped={summary['skipped']} "
            f"not_applicable={summary['not_applicable']} resume={summary['resume']}"
        ),
    ]
    if plan.warnings:
        lines.append("Warnings:")
        lines.extend(f"  WARN {warning}" for warning in plan.warnings)
        lines.append("")
    internal_preview = _internal_verification_preview(plan.decisions)
    if internal_preview:
        lines.append("Internal verification:")
        lines.extend(f"  {preview}" for preview in internal_preview)
        lines.append("")
    lines.append("Execute:")
    for decision in plan.decisions:
        if decision.action == "run":
            lines.append(f"RUN     {decision.step_key} [{decision.source}]")
    lines.append("Decisions:")
    for decision in plan.decisions:
        if decision.action == "run" and decision.source != "policy":
            continue
        if decision.action == "not_applicable":
            label = "N/A"
        else:
            label = {
                "user": "SKIP", "diff": "DIFF", "profile": "PROFILE",
                "resume": "RESUME", "policy": "KEEP",
            }.get(decision.source, decision.source.upper())
        lines.append(
            f"{label:7} {decision.step_key} [{decision.source}] {decision.reason}"
        )
    return "\n".join(lines)


def create_pipeline_run_plan(
    spec_path: str,
    *,
    profile: str | None = None,
    only: Sequence[str] | None = None,
    skip: Sequence[str] | None = None,
    not_applicable: Sequence[str] | None = None,
    reason: str = "",
    approved_by: str | None = None,
    from_step: int = 0,
) -> RunPlan:
    """Create the same plan used by execution, without constructing a session."""
    import os

    from yuleosh.pipeline.run import PIPELINE_STEPS

    project_dir = os.environ.get(
        "OSH_HOME", os.path.dirname(os.path.abspath(spec_path))
    )
    validation_warnings: list[str] = []
    try:
        from yuleosh.ci.profile import get_current_profile, validate_active_profile

        active_profile = profile or get_current_profile(project_dir)
        valid, message = validate_active_profile(
            project_dir, profile_name=active_profile
        )
        if not valid:
            validation_warnings.append(
                f"profile validation: {message}; falling back to safety"
            )
            active_profile = "safety"
    except ImportError as exc:
        validation_warnings.append(
            f"profile validation: {exc}; falling back to safety"
        )
        active_profile = "safety"
    except Exception as exc:
        validation_warnings.append(
            f"profile validation: {exc}; falling back to safety"
        )
        active_profile = "safety"
    diff_decisions = []
    from yuleosh.ci.diff_planner import (
        collect_changed_files,
        get_step_file_globs,
        is_enabled,
        plan_skips,
    )
    from yuleosh.ci.gate_policy import load_gate_policy

    if is_enabled():
        diff_decisions = plan_skips(
            list(PIPELINE_STEPS),
            collect_changed_files(project_dir),
            gate_policy=load_gate_policy(project_dir),
            file_globs=get_step_file_globs(),
        )
    plan = build_run_plan(
        list(PIPELINE_STEPS),
        profile_name=active_profile,
        project_dir=project_dir,
        only=only,
        skip=skip,
        not_applicable=not_applicable,
        reason=reason,
        approved_by=approved_by,
        diff_decisions=diff_decisions,
        from_step=from_step,
        spec_path=spec_path,
    )
    if validation_warnings:
        plan = RunPlan(
            profile=plan.profile,
            decisions=plan.decisions,
            warnings=tuple(validation_warnings) + plan.warnings,
            spec_path=plan.spec_path,
        )
    return plan


__all__ = [
    "PlanDecision",
    "RunPlan",
    "RunPlanError",
    "build_run_plan",
    "create_pipeline_run_plan",
    "render_run_plan",
]
