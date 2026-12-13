"""ASPICE process coverage for the registered pipeline activities.

Practice and evidence references describe traceability only.  They do not claim
that executing one step satisfies every referenced Base Practice.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

from yuleosh.compliance.compliance_checker import _merge_profiles
from yuleosh.compliance.profile import EvidenceSpec
from yuleosh.pipeline.gates import gate_for_step
from yuleosh.pipeline.verification_independence import channel_for


@dataclass(frozen=True)
class ProcessActivity:
    activity_id: str
    step_key: str
    process_id: str
    process_ids: tuple[str, ...]
    gate_id: str
    activity_type: str
    verification_channel: str
    verified_by: str | None
    practice_ids: tuple[str, ...]
    required_evidence: tuple[EvidenceSpec, ...]
    parent_step_key: str | None = None

    def to_dict(self) -> dict:
        return {
            "activity_id": self.activity_id,
            "step_key": self.step_key,
            "process_id": self.process_id,
            "process_ids": list(self.process_ids),
            "gate_id": self.gate_id,
            "activity_type": self.activity_type,
            "verification_channel": self.verification_channel,
            "verified_by": self.verified_by,
            "practice_ids": list(self.practice_ids),
            "required_evidence": [
                {
                    "type": evidence.type,
                    "path": evidence.path,
                    "description": evidence.description,
                }
                for evidence in self.required_evidence
            ],
            "parent_step_key": self.parent_step_key,
        }


_EXPLICIT_PROCESS_IDS: dict[str, tuple[str, ...]] = {
    "sys-requirements": ("SYS.1",),
    "sys-architecture": ("SYS.2",),
    "sys-verification": ("SYS.3",),
    "sys-integration": ("SYS.4",),
    "sys-validation": ("SYS.5",),
    "sys-req-review": ("SYS.1", "SYS.2", "SYS.3", "SYS.4", "SYS.5"),
    "spec-check": ("SWE.1",),
    "super-analysis": ("SWE.1",),
    "prd": ("SWE.1",),
    "prd-review": ("SWE.1",),
    "architecture": ("SWE.2",),
    "arch-review": ("SWE.2",),
    "development": ("SWE.3",),
    "development-review": ("SWE.3",),
    "codegen-deploy": ("SWE.3",),
    "internal-code-review": ("SWE.3",),
    "claude-review": ("SWE.2", "SWE.1", "SWE.3"),
    "test-planning": ("SWE.4", "SWE.5", "SWE.6"),
    "test-case-gen": ("SWE.4",),
    "test-codegen": ("SWE.4",),
    "verify-loop": ("SWE.4",),
    "c-unit-test": ("SWE.4",),
    "code-review": ("SWE.5", "SWE.3"),
    "misra-review": ("SWE.5",),
    "integration-test": ("SWE.5",),
    "qemu-verify": ("SWE.5",),
    "coverage-review": ("SWE.5",),
    "review-critical-safety": ("SWE.5", "SWE.6"),
    "fault-injection": ("SWE.5", "SWE.6"),
    "merge-gate": ("SUP.8",),
    "test-qualification": ("SWE.6",),
    "val-validation": ("VAL.1",),
    "val-review": ("VAL.1",),
    "measurement": ("MAN.6",),
    "measurement-review": ("MAN.6",),
    "risk-assessment": ("MAN.5",),
    "risk-review": ("MAN.5",),
    "final-report": ("SPL.2",),
}

_PROCESS_PREFIX = re.compile(r"^(acq|hwe|man|mle|pim|reu|spl|sup)(\d+)-")

_ADDITIONAL_VERIFICATION_STEPS = frozenset({
    "spec-check",
    "verify-loop",
    "c-unit-test",
    "integration-test",
    "qemu-verify",
    "review-critical-safety",
    "fault-injection",
    "merge-gate",
    "test-qualification",
})

_VERIFICATION_CHANNEL_OVERRIDES = {
    "spec-check": "toolchain",
    "code-review": "mixed",
    "qemu-verify": "toolchain",
    "coverage-review": "deterministic",
    "fault-injection": "toolchain",
    "merge-gate": "deterministic",
    "test-qualification": "mixed",
}

_VERIFIED_BY = {
    # P2: SYS-layer generation is verified by its own internal deterministic
    # checker (not the neighbouring ``sys-req-review`` step).
    "sys-requirements": "sys-requirements.verify",
    "sys-architecture": "sys-architecture.verify",
    "sys-verification": "sys-verification.verify",
    "sys-integration": "sys-integration.verify",
    "sys-validation": "sys-validation.verify",
    # P2: PRD-layer and architecture generation is checked immediately by an
    # internal deterministic verifier; the neighbouring LLM reviews remain
    # independent review steps but are no longer the sole generation gate.
    "super-analysis": "super-analysis.verify",
    "prd": "prd.verify",
    "architecture": "architecture.verify",
    "development": "development-review",
    "codegen-deploy": "internal-code-review",
    "test-case-gen": "verify-loop",
    "test-codegen": "c-unit-test",
    # P1: generation/verification split closed by internal deterministic
    # sub-activities (not arbitrary neighbouring steps).
    "test-planning": "test-planning.verify",
    "final-report": "final-report.verify",
}
_NO_AUTOMATIC_VERIFIER = frozenset()

#: Internal deterministic verifier sub-activities: child activity_id -> parent
#: step_key.  These are the ONLY activities allowed to share a step_key with a
#: parent; every other duplicate step coverage is rejected by the validator.
_INTERNAL_VERIFIERS: dict[str, str] = {
    "test-planning.verify": "test-planning",
    "final-report.verify": "final-report",
    # P2: SYS.1–SYS.5.
    "sys-requirements.verify": "sys-requirements",
    "sys-architecture.verify": "sys-architecture",
    "sys-verification.verify": "sys-verification",
    "sys-integration.verify": "sys-integration",
    "sys-validation.verify": "sys-validation",
    # P2: PRD layer and architecture.
    "super-analysis.verify": "super-analysis",
    "prd.verify": "prd",
    "architecture.verify": "architecture",
}


def _process_ids_for_step(step_key: str) -> tuple[str, ...]:
    explicit = _EXPLICIT_PROCESS_IDS.get(step_key)
    if explicit is not None:
        return explicit
    match = _PROCESS_PREFIX.match(step_key)
    if match:
        return (f"{match.group(1).upper()}.{int(match.group(2))}",)
    raise ValueError(f"no ASPICE process mapping for pipeline step: {step_key}")


def _activity_type(step_key: str) -> str:
    if step_key == "sup4-joint-review":
        return "generation"
    if step_key.endswith("-review") or step_key in _ADDITIONAL_VERIFICATION_STEPS:
        return "verification"
    return "generation"


def _verification_channel(step_key: str, activity_type: str) -> str:
    if activity_type == "generation":
        return "not_applicable"
    registered = channel_for(step_key)
    if registered is not None:
        return registered[0]
    return _VERIFICATION_CHANNEL_OVERRIDES.get(step_key, "unclassified")


def _profile_areas(profile_names: Sequence[str]) -> dict[str, dict]:
    merged = _merge_profiles(list(profile_names))
    return {
        str(area["id"]): area
        for key, area in merged.items()
        if key != "meta"
    }


@lru_cache(maxsize=8)
def _build_coverage_matrix(profile_names: tuple[str, ...]) -> tuple[ProcessActivity, ...]:
    from yuleosh.pipeline.step_handlers import PIPELINE_STEPS

    areas = _profile_areas(profile_names)
    activities: list[ProcessActivity] = []
    for step_key, _agent, _name, _handler in PIPELINE_STEPS:
        process_ids = _process_ids_for_step(step_key)
        unknown = [pid for pid in process_ids if pid not in areas]
        if unknown:
            raise ValueError(
                f"pipeline step {step_key} references unknown processes: {unknown}"
            )
        gate = gate_for_step(step_key)
        if gate is None:
            raise ValueError(f"pipeline step has no gate: {step_key}")

        practice_ids: list[str] = []
        evidence: list[EvidenceSpec] = []
        evidence_seen: set[tuple[str, str, str]] = set()
        for process_id in process_ids:
            for practice in areas[process_id].get("base_practices", []):
                practice_id = str(practice["id"])
                if practice_id not in practice_ids:
                    practice_ids.append(practice_id)
                for raw in practice.get("output_evidence", []):
                    item = EvidenceSpec(
                        type=str(raw["type"]),
                        path=str(raw["path"]),
                        description=str(raw.get("description", "")),
                    )
                    identity = (item.type, item.path, item.description)
                    if identity not in evidence_seen:
                        evidence_seen.add(identity)
                        evidence.append(item)

        activity_type = _activity_type(step_key)
        activities.append(ProcessActivity(
            activity_id=step_key,
            step_key=step_key,
            process_id=process_ids[0],
            process_ids=process_ids,
            gate_id=str(gate["gate"]),
            activity_type=activity_type,
            verification_channel=_verification_channel(step_key, activity_type),
            verified_by=None,
            practice_ids=tuple(practice_ids),
            required_evidence=tuple(evidence),
        ))

    linked: list[ProcessActivity] = []
    for activity in activities:
        verified_by = _VERIFIED_BY.get(activity.step_key)
        if (
            activity.activity_type == "generation"
            and activity.step_key not in _VERIFIED_BY
            and activity.step_key not in _NO_AUTOMATIC_VERIFIER
        ):
            candidates = [
                candidate.activity_id
                for candidate in activities
                if candidate.gate_id == activity.gate_id
                and candidate.process_id == activity.process_id
                and candidate.activity_type == "verification"
            ]
            if len(candidates) == 1:
                verified_by = candidates[0]
        linked.append(ProcessActivity(
            activity_id=activity.activity_id,
            step_key=activity.step_key,
            process_id=activity.process_id,
            process_ids=activity.process_ids,
            gate_id=activity.gate_id,
            activity_type=activity.activity_type,
            verification_channel=activity.verification_channel,
            verified_by=verified_by,
            practice_ids=activity.practice_ids,
            required_evidence=activity.required_evidence,
        ))

    # P1: append internal deterministic verifier sub-activities.  They share
    # their parent's step_key / process / gate / practice / evidence but are
    # distinct activity_ids so their verification ledger is tracked separately.
    by_step = {activity.step_key: activity for activity in linked}
    for child_id, parent_step in _INTERNAL_VERIFIERS.items():
        parent = by_step[parent_step]
        registered = channel_for(child_id)
        channel = registered[0] if registered is not None else "deterministic"
        linked.append(ProcessActivity(
            activity_id=child_id,
            step_key=parent.step_key,
            process_id=parent.process_id,
            process_ids=parent.process_ids,
            gate_id=parent.gate_id,
            activity_type="verification",
            verification_channel=channel,
            verified_by=None,
            practice_ids=parent.practice_ids,
            required_evidence=parent.required_evidence,
            parent_step_key=parent.step_key,
        ))
    return tuple(linked)


def build_coverage_matrix(
    profile_names: Sequence[str] | None = None,
) -> list[ProcessActivity]:
    if profile_names is None:
        from yuleosh.evidence.aspice_check import ASPICE_FULL_PROFILES
        profile_names = ASPICE_FULL_PROFILES
    return list(_build_coverage_matrix(tuple(profile_names)))


def validate_coverage_matrix(
    activities: Sequence[ProcessActivity],
    step_keys: Sequence[str] | None = None,
) -> list[str]:
    from yuleosh.evidence.aspice_check import ASPICE_FULL_PROFILES
    from yuleosh.pipeline.step_handlers import PIPELINE_STEPS

    expected_steps = list(step_keys) if step_keys is not None else [
        step[0] for step in PIPELINE_STEPS
    ]
    areas = _profile_areas(ASPICE_FULL_PROFILES)
    violations: list[str] = []
    activity_ids: set[str] = set()
    covered_steps: set[str] = set()
    covered_processes: set[str] = set()
    covered_practices: set[str] = set()
    activity_by_id = {activity.activity_id: activity for activity in activities}
    parent_step_keys = {
        activity.step_key for activity in activities if activity.parent_step_key is None
    }

    for activity in activities:
        if activity.activity_id in activity_ids:
            violations.append(f"duplicate activity: {activity.activity_id}")
        activity_ids.add(activity.activity_id)

        if activity.parent_step_key is None:
            # Top-level steps must be covered exactly once.
            if activity.step_key in covered_steps:
                violations.append(f"duplicate step coverage: {activity.step_key}")
            covered_steps.add(activity.step_key)
        else:
            # Internal verifier sub-activity: the only allowed duplicate of a
            # step_key.  It must be declared, self-consistent, and have a parent.
            if activity.activity_id not in _INTERNAL_VERIFIERS:
                violations.append(
                    f"undeclared internal verifier: {activity.activity_id}"
                )
            elif _INTERNAL_VERIFIERS[activity.activity_id] != activity.step_key:
                violations.append(
                    f"internal verifier parent mismatch: {activity.activity_id}"
                )
            if activity.parent_step_key != activity.step_key:
                violations.append(
                    f"internal verifier parent_step_key != step_key: "
                    f"{activity.activity_id}"
                )
            if activity.step_key not in parent_step_keys:
                violations.append(
                    f"internal verifier without parent: {activity.activity_id}"
                )

        gate = gate_for_step(activity.step_key)
        actual_gate = str(gate["gate"]) if gate is not None else None
        if activity.gate_id != actual_gate:
            violations.append(
                f"gate mismatch: {activity.step_key} -> {activity.gate_id}; "
                f"expected {actual_gate}"
            )
        if not activity.process_ids or activity.process_id != activity.process_ids[0]:
            violations.append(f"invalid primary process: {activity.step_key}")
        for process_id in activity.process_ids:
            if process_id not in areas:
                violations.append(f"unknown process: {process_id}")
            else:
                covered_processes.add(process_id)

        valid_practices = {
            str(practice["id"])
            for process_id in activity.process_ids
            if process_id in areas
            for practice in areas[process_id].get("base_practices", [])
        }
        if not activity.practice_ids:
            violations.append(f"missing practices: {activity.step_key}")
        for practice_id in activity.practice_ids:
            if practice_id not in valid_practices:
                violations.append(
                    f"practice/process mismatch: {activity.step_key} -> {practice_id}"
                )
            else:
                covered_practices.add(practice_id)
        if not activity.required_evidence:
            violations.append(f"missing required evidence: {activity.step_key}")
        if activity.activity_type not in {"generation", "verification"}:
            violations.append(f"unknown activity type: {activity.step_key}")
        if activity.activity_type == "generation" and (
            activity.verification_channel != "not_applicable"
        ):
            violations.append(f"generation has verification channel: {activity.step_key}")
        if activity.activity_type == "verification" and (
            activity.verification_channel in {"", "not_applicable", "unclassified"}
        ):
            violations.append(f"unclassified verification channel: {activity.step_key}")
        if activity.verified_by and activity.verified_by not in activity_by_id:
            violations.append(
                f"unknown verifier: {activity.step_key} -> {activity.verified_by}"
            )

    for step_key in expected_steps:
        if step_key not in covered_steps:
            violations.append(f"missing step coverage: {step_key}")
    for step_key in sorted(covered_steps - set(expected_steps)):
        violations.append(f"unknown pipeline step: {step_key}")
    if [a.step_key for a in activities if a.parent_step_key is None] != expected_steps:
        violations.append("step order mismatch")
    for process_id in sorted(set(areas) - covered_processes):
        violations.append(f"process has no activity: {process_id}")
    all_practices = {
        str(practice["id"])
        for area in areas.values()
        for practice in area.get("base_practices", [])
    }
    for practice_id in sorted(all_practices - covered_practices):
        violations.append(f"practice has no activity: {practice_id}")
    return violations


__all__ = [
    "ProcessActivity",
    "build_coverage_matrix",
    "validate_coverage_matrix",
]
