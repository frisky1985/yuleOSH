"""Project pipeline scope and explicit tailoring declarations.

The 25-Gate/104-Step contract remains the only execution catalogue.  A scope
selects an intersection of that catalogue; it never declares an unselected
process to be officially not applicable under ASPICE.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

from yuleosh.pipeline.gates import GATES
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS

SCOPE_SCHEMA = "pipeline-scope-v1"
SCOPE_RELATIVE_PATH = Path(".osh") / "pipeline-scope.json"
STANDARD_CLAIM = {
    "authority": "yuleOSH",
    "content_status": "custom/partial/unverified",
    "note": (
        "yuleOSH custom checks only; not an official ASPICE mapping, "
        "certification, or capability-level assessment."
    ),
}

PROFILE_PROCESS_IDS: dict[str, tuple[str, ...]] = {
    "SWE": tuple(f"SWE.{i}" for i in range(1, 7)),
    "SYS_SWE": (
        *(f"SYS.{i}" for i in range(1, 6)),
        *(f"SWE.{i}" for i in range(1, 7)),
    ),
    # The name selects yuleOSH's interpretation of a VDA-like engineering
    # scope.  It is not a claim of official VDA conformity or completeness.
    "VDA": (
        *(f"SYS.{i}" for i in range(1, 6)),
        *(f"SWE.{i}" for i in range(1, 7)),
        "SUP.1", "SUP.8", "SUP.9", "SUP.10", "MAN.3", "ACQ.4",
    ),
    "HWE": tuple(f"HWE.{i}" for i in range(1, 5)),
    "MLE": tuple(f"MLE.{i}" for i in range(1, 5)),
    "ORG": (
        *(f"ACQ.{i}" for i in range(1, 5)),
        *(f"MAN.{i}" for i in range(1, 7)),
        *(f"PIM.{i}" for i in range(1, 4)),
        "REU.1", "REU.2", "SPL.1", "SPL.2",
        *(f"SUP.{i}" for i in range(1, 11)),
    ),
    "FULL_CUSTOM": (),
}

_PROFILE_LABELS = {
    "SWE": "软件工程（SWE.1–SWE.6）",
    "SYS_SWE": "系统与软件工程（SYS + SWE）",
    "VDA": "VDA -like 自定义工程范围（非官方映射）",
    "HWE": "硬件工程（ASPICE 4.0 扩展，自定义检查）",
    "MLE": "机器学习工程（ASPICE 4.0 扩展，自定义检查）",
    "ORG": "组织、管理、采购与支持过程",
    "FULL_CUSTOM": "显式自定义裁剪",
}


class ScopeError(ValueError):
    """Invalid, unsafe, or unreadable project scope."""


def _catalogue():
    process_ids = list(dict.fromkeys(
        pid for gate in GATES for pid in gate["process_ids"]
    ))
    gate_ids = [str(gate["gate"]) for gate in GATES]
    step_keys = [entry[0] for entry in PIPELINE_STEPS]
    return process_ids, gate_ids, step_keys


def _selector(name: str, value, known: list[str]) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or not value:
        raise ScopeError(f"{name} must be a non-empty list")
    if any(not isinstance(item, str) or not item.strip() for item in value):
        raise ScopeError(f"{name} entries must be non-empty strings")
    normalized = [item.strip() for item in value]
    if len(normalized) != len(set(normalized)):
        raise ScopeError(f"duplicate {name} entries are not allowed")
    unknown = [item for item in normalized if item not in known]
    if unknown:
        raise ScopeError(f"unknown {name}: {', '.join(unknown)}")
    return normalized


def _result(profile: str, process_ids: list[str], gate_ids: list[str],
            step_keys: list[str], *, reason: str, actor: str,
            recorded_at: str, configured: bool = True, legacy: bool = False,
            delivery_eligible: bool = False) -> dict:
    all_processes, all_gates, all_steps = _catalogue()
    selected_processes = set(process_ids)
    selected_gates = set(gate_ids)
    selected_steps = set(step_keys)
    return {
        "schema": SCOPE_SCHEMA,
        "configured": configured,
        "legacy": legacy,
        "profile": profile,
        "process_ids": process_ids,
        "gate_ids": gate_ids,
        "step_keys": step_keys,
        "reason": reason,
        "actor": actor,
        "recorded_at": recorded_at,
        "delivery_eligible": delivery_eligible,
        "unselected_process_ids": [p for p in all_processes if p not in selected_processes],
        "unselected_gate_ids": [g for g in all_gates if g not in selected_gates],
        "unselected_step_keys": [s for s in all_steps if s not in selected_steps],
        "unselected_status": "not-run",
        "not_applicable": {"process_ids": [], "gate_ids": [], "step_keys": []},
        "scope_note": (
            "Unselected items are not-run/not-covered by this project scope; "
            "they are not official ASPICE not-applicable declarations."
        ),
        "standard_claim": dict(STANDARD_CLAIM),
    }


def build_scope(profile: str, *, process_ids=None, gate_ids=None, step_keys=None,
                reason: str, actor: str, recorded_at: str | None = None) -> dict:
    """Build a stable scope by intersecting process, Gate, and Step selectors."""
    if not isinstance(profile, str) or profile.strip().upper() not in PROFILE_PROCESS_IDS:
        raise ScopeError(f"unknown scope profile: {profile!r}")
    profile = profile.strip().upper()
    if not isinstance(reason, str) or not reason.strip():
        raise ScopeError("a non-empty scope reason is required")
    if not isinstance(actor, str) or not actor.strip():
        raise ScopeError("a server-side actor is required")
    if recorded_at is not None and not isinstance(recorded_at, str):
        raise ScopeError("recorded_at must be a string")

    all_processes, all_gates, all_steps = _catalogue()
    selected_processes = _selector("process_ids", process_ids, all_processes)
    selected_gates = _selector("gate_ids", gate_ids, all_gates)
    selected_steps = _selector("step_keys", step_keys, all_steps)
    if profile != "FULL_CUSTOM":
        if any(value is not None for value in (selected_processes, selected_gates, selected_steps)):
            raise ScopeError("explicit tailoring is only supported by FULL_CUSTOM")
        process_filter = set(PROFILE_PROCESS_IDS[profile])
    else:
        if all(value is None for value in (selected_processes, selected_gates, selected_steps)):
            raise ScopeError("FULL_CUSTOM requires at least one explicit selector")
        process_filter = set(selected_processes) if selected_processes is not None else None

    gate_filter = set(selected_gates) if selected_gates is not None else None
    step_filter = set(selected_steps) if selected_steps is not None else None
    matches: list[tuple[dict, list[str]]] = []
    for gate in GATES:
        gate_processes = set(gate["process_ids"])
        if process_filter is not None and not gate_processes & process_filter:
            continue
        if gate_filter is not None and gate["gate"] not in gate_filter:
            continue
        owned_steps = [
            step for step in gate["step_keys"]
            if step_filter is None or step in step_filter
        ]
        if step_filter is not None and not owned_steps:
            continue
        matches.append((gate, owned_steps))

    if not matches:
        raise ScopeError("scope selection has an empty Gate/Step intersection")
    owned_step_keys = {step for _gate, steps in matches for step in steps}
    final_steps = [step for step in all_steps if step in owned_step_keys]
    final_gates = [gate["gate"] for gate, _steps in matches]
    represented = {
        pid for gate, _steps in matches for pid in gate["process_ids"]
        if process_filter is None or pid in process_filter
    }
    final_processes = [pid for pid in all_processes if pid in represented]
    if not final_processes or not final_gates or not final_steps:
        raise ScopeError("scope selection has an empty process/Gate/Step intersection")

    return _result(
        profile, final_processes, final_gates, final_steps,
        reason=reason.strip(), actor=actor.strip(),
        recorded_at=recorded_at if recorded_at is not None else datetime.now(UTC).isoformat(),
    )


def legacy_full_scope() -> dict:
    processes, gates, steps = _catalogue()
    return _result(
        "legacy_full", processes, gates, steps,
        reason="No project scope configured; legacy API compatibility only.",
        actor="system", recorded_at="", configured=False, legacy=True,
        delivery_eligible=True,
    )


def available_scopes() -> list[dict]:
    """Return serializable profile previews for the UI without saving anything."""
    result = []
    for profile in PROFILE_PROCESS_IDS:
        try:
            scope = build_scope(
                profile,
                process_ids=list(PROFILE_PROCESS_IDS[profile]) if profile == "FULL_CUSTOM" else None,
                reason="Profile definition preview", actor="system", recorded_at="",
            )
        except ScopeError:
            # FULL_CUSTOM has no predetermined selection and must be explicitly
            # tailored by the user; expose its label without a runnable preview.
            if profile != "FULL_CUSTOM":
                raise
            scope = {"process_ids": [], "gate_ids": [], "step_keys": []}
        result.append({
            "profile": profile,
            "label": _PROFILE_LABELS[profile],
            "process_ids": scope["process_ids"],
            "gate_ids": scope["gate_ids"],
            "step_keys": scope["step_keys"],
        })
    return result


def _scope_path(project_dir: str | Path, osh_home: str | Path | None = None) -> Path:
    if not isinstance(project_dir, (str, Path)) or not str(project_dir).strip():
        raise ScopeError("project_dir is required")
    try:
        project = Path(project_dir).expanduser().resolve()
        home = Path(
            osh_home or os.environ.get("OSH_HOME") or project
        ).expanduser().resolve()
        project.relative_to(home)
    except (OSError, ValueError) as exc:
        raise ScopeError("project_dir must be within OSH_HOME") from exc
    if not project.is_dir():
        raise ScopeError("project_dir must be an existing directory")
    path = project / SCOPE_RELATIVE_PATH
    try:
        path.resolve().relative_to(project)
    except (OSError, ValueError) as exc:
        raise ScopeError("scope path must remain within the project") from exc
    return path


def load_scope_for_evidence(project_dir: str | Path) -> dict:
    """Load a collector's already-resolved project without inventing a config."""
    project = Path(project_dir)
    if not project.is_dir():
        return legacy_full_scope()
    return load_project_scope(project, osh_home=project)


def scope_declaration(scope: dict) -> dict:
    """Build the common, serializable evidence declaration for one scope."""
    return {
        "schema": "pipeline-scope-declaration-v1",
        "configured": scope["configured"],
        "scope": scope,
        "uncovered_processes": list(scope["unselected_process_ids"]),
        "not_applicable_processes": [],
        "standard_claim": dict(STANDARD_CLAIM),
        "note": (
            "Uncovered processes were not selected and remain not-run/not-covered; "
            "this is not an official ASPICE not-applicable determination."
        ),
    }


def load_project_scope(project_dir: str | Path, *, osh_home: str | Path | None = None) -> dict:
    """Load the sole persisted project scope, or an explicit legacy_full view."""
    path = _scope_path(project_dir, osh_home)
    if not path.exists():
        return legacy_full_scope()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ScopeError("pipeline scope is unreadable") from exc
    if not isinstance(raw, dict):
        raise ScopeError("pipeline scope must be a JSON object")
    if raw.get("schema") != SCOPE_SCHEMA or raw.get("configured") is not True:
        raise ScopeError("invalid pipeline scope schema")
    profile = raw.get("profile")
    selectors = {}
    if profile == "FULL_CUSTOM":
        selectors = {
            key: raw.get(key) for key in ("process_ids", "gate_ids", "step_keys")
        }
    rebuilt = build_scope(
        profile,
        **selectors,
        reason=raw.get("reason"), actor=raw.get("actor"),
        recorded_at=raw.get("recorded_at"),
    )
    for key in ("process_ids", "gate_ids", "step_keys"):
        if raw.get(key) != rebuilt[key]:
            raise ScopeError(f"saved scope {key} does not match its profile")
    if raw.get("legacy") is not False:
        raise ScopeError("saved scope cannot be marked legacy")
    return rebuilt


def save_project_scope(project_dir: str | Path, payload: dict, *, actor: str,
                       osh_home: str | Path | None = None) -> dict:
    """Validate and save scope with the authenticated server-side actor."""
    if not isinstance(payload, dict):
        raise ScopeError("scope payload must be a JSON object")
    if not isinstance(actor, str) or not actor.strip():
        raise ScopeError("a server-side actor is required")
    path = _scope_path(project_dir, osh_home)
    scope = build_scope(
        payload.get("profile"),
        process_ids=payload.get("process_ids"),
        gate_ids=payload.get("gate_ids"),
        step_keys=payload.get("step_keys"),
        reason=payload.get("reason"), actor=actor,
    )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        resolved = path.resolve()
        resolved.relative_to(path.parent.parent.resolve())
        path.write_text(
            json.dumps(scope, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
    except (OSError, ValueError) as exc:
        raise ScopeError("failed to save pipeline scope within the project") from exc
    return scope
