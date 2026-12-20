#!/usr/bin/env python3

# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Workflow, machine checks, signed review, and work-product traceability."""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import math
import os
import re
import shutil
import signal
import stat
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

from yuleosh.evidence.workproduct_store import (
    TYPE_PREFIXES,
    ImmutableBaseline,
    WorkProductStore,
)


APPROVAL_ROLES = {"admin", "reviewer", "quality_manager"}
BASELINE_ROLES = {"admin", "quality_manager"}
EDIT_ROLES = {"admin", "developer", "reviewer", "quality_manager"}
REVIEW_DECISIONS = {"APPROVED", "REJECTED"}
ALLOWED_RELATIONS = {
    "derived_from", "satisfies", "implements", "verifies", "executes", "caused_by",
}
_ALLOWED_TYPE_LINKS = {
    ("DesignItem", "Requirement"): {"derived_from", "satisfies"},
    ("Requirement", "Requirement"): {"derived_from"},
    ("CodeChange", "DesignItem"): {"implements"},
    ("TestCase", "Requirement"): {"verifies"},
    ("TestCase", "DesignItem"): {"verifies"},
    ("TestRun", "TestCase"): {"executes"},
    ("Defect", "CodeChange"): {"caused_by"},
}
_REVIEW_FIELDS = (
    "object_id",
    "revision",
    "content_sha256",
    "decision",
    "actor_id",
    "role",
    "comment",
    "signed_at",
)
_DETAILED_TYPES = {"Requirement", "DesignItem", "CodeChange", "TestCase"}
_MIN_TOTAL_CHARS = 200
_MIN_SECTION_CHARS = 40
_DEFAULT_TEST_TIMEOUT_SECONDS = 120
_MAX_TEST_TIMEOUT_SECONDS = 3600
_TEST_RUN_EXECUTIONS = {"EXECUTED", "IMPORTED", "SKIPPED", "NOT_RUN"}
_TEST_RUN_RESULTS = {"PASS", "FAIL", "SKIPPED", "NOT_RUN"}
_NON_EXECUTING_SOURCES = {
    "external", "import", "imported", "sil", "mock", "sim", "simulated", "simulation",
}
_EXTERNAL_EVIDENCE_SOURCES = {"external", "import", "imported"}
_TEST_RUN_JSON_FIELDS = (
    "evidence_id",
    "source",
    "execution",
    "result",
    "argv",
    "cwd",
    "started_at",
    "finished_at",
    "exit_code",
    "timeout_seconds",
    "timed_out",
)


class InvalidTransition(ValueError):
    """Raised when a work-product state transition is not permitted."""


class PermissionDenied(PermissionError):
    """Raised when an actor or role lacks approval authority."""


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _aware_timestamp(value) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _document_sha256(document) -> str:
    payload = json.dumps(document, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _canonical_sha256(value) -> str:
    payload = json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _review_digest(review: dict) -> str:
    body = {field: review[field] for field in _REVIEW_FIELDS}
    payload = json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def verify_review_signature(review: dict, target: dict | None = None) -> bool:
    """Verify a review signature and optionally its exact work-product binding."""
    if not isinstance(review, dict) or any(field not in review for field in _REVIEW_FIELDS):
        return False
    signature = review.get("signature")
    if not isinstance(signature, str) or re.fullmatch(r"[0-9a-f]{64}", signature) is None:
        return False
    try:
        expected = _review_digest(review)
    except (TypeError, ValueError):
        return False
    if not hmac.compare_digest(signature, expected):
        return False
    if target is not None:
        if not isinstance(target, dict) or "document" not in target:
            return False
        try:
            computed = _document_sha256(target["document"])
        except (TypeError, ValueError):
            return False
        return (
            review["object_id"] == target.get("id")
            and review["revision"] == target.get("revision")
            and computed == target.get("content_sha256") == review["content_sha256"]
        )
    return True


def _normalize(value) -> str:
    return re.sub(r"[\W_]+", "", str(value).strip().casefold())


_SECTION_ALIASES = {
    "statement": {
        "需求陈述", "需求说明", "需求描述", "requirement statement", "statement",
        "requirement", "description",
    },
    "rationale": {"需求理由", "理由", "需求依据", "rationale", "justification"},
    "constraints": {
        "约束", "约束条件", "设计约束", "constraints", "design constraints",
    },
    "acceptance": {
        "验收标准", "验收准则", "验收条件", "acceptance criteria",
        "acceptance criterion", "acceptance",
    },
    "description": {
        "设计说明", "设计概述", "设计描述", "design description", "design overview",
        "design",
    },
    "interface_data": {
        "接口与数据", "接口和数据", "接口数据", "接口定义", "接口", "数据定义",
        "数据设计", "数据", "interface and data", "interface data", "interfaces",
        "interface", "interface definition", "data", "data design",
    },
    "verification": {
        "验证考虑", "验证", "验证说明", "验证方案", "测试与验证", "verification",
        "verification considerations", "validation",
    },
    "change": {
        "变更说明", "变更概述", "变更描述", "change summary", "change description",
        "change",
    },
    "implementation": {
        "实现细节", "实现说明", "implementation details", "implementation",
    },
    "preconditions": {
        "前置条件", "测试前置条件", "preconditions", "precondition", "prerequisites",
    },
    "steps": {"具体测试步骤", "测试步骤", "test steps", "steps", "test procedure"},
    "expected": {
        "预期结果", "总体预期结果", "每步预期结果", "expected results",
        "expected result", "expected",
    },
    "traceability": {
        "可追溯信息", "追溯信息", "需求追溯", "traceability",
        "traceability information", "trace",
    },
}
_ALIAS_TO_SECTION = {
    _normalize(alias): section
    for section, aliases in _SECTION_ALIASES.items()
    for alias in aliases
}
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", re.MULTILINE)
_ITEM_RE = re.compile(r"^\s*(?:\d+[.)、]|[-*+])\s+(.+?)\s*$")
_STEP_RE = re.compile(r"^\s*\d+[.)、]\s+.+$")
_EXPECTATION_DELIMITER_RE = re.compile(
    r"(?:预期(?:结果)?|expected(?:\s+results?)?)\s*[:：=]", re.IGNORECASE
)
_DECIDABLE_RE = re.compile(
    r"应|必须|不得|等于|误差|返回|至少|不超过|小于|大于|记录|显示|断言|"
    r"\b(?:shall|must|expected|assert|return|equal|within|record)\b",
    re.IGNORECASE,
)
_PLACEHOLDER_RE = re.compile(
    r"待\s*补\s*充|待\s*定\s*稿|待\s*定|暂\s*无|(?<!\w)略(?!\w)|"
    r"todo|tbd|placeholder|lorem\s*ipsum|n\s*[-–—/]\s*a",
    re.IGNORECASE,
)


def _text(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return "\n".join(_text(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return "\n".join(_text(item) for item in value)
    if value is None:
        return ""
    return str(value)


def _content_text(document) -> str:
    if not isinstance(document, str):
        return _text(document)
    return "\n".join(
        line for line in document.splitlines() if _HEADING_RE.fullmatch(line) is None
    )


def _substantive_length(value) -> int:
    cleaned = _PLACEHOLDER_RE.sub("", _text(value))
    return sum(character.isalpha() for character in cleaned)


def _sections(document) -> dict:
    sections: dict[str, object] = {}
    if isinstance(document, dict):
        items = document.items()
    elif isinstance(document, str):
        parsed: list[tuple[str, list[str]]] = []
        current: tuple[str, list[str]] | None = None
        for line in document.splitlines():
            heading = _HEADING_RE.fullmatch(line)
            if heading:
                current = (heading.group(1), [])
                parsed.append(current)
            elif current is not None:
                current[1].append(line)
        items = ((heading, "\n".join(lines)) for heading, lines in parsed)
    else:
        return sections

    for key, value in items:
        section = _ALIAS_TO_SECTION.get(_normalize(key))
        if section is None:
            continue
        if section in sections:
            previous = sections[section]
            if not isinstance(previous, list) or isinstance(value, list):
                sections[section] = [previous, value]
            else:
                previous.append(value)
        else:
            sections[section] = value
    return sections


def _items(value) -> list:
    if isinstance(value, (list, tuple)):
        flattened = []
        for item in value:
            if isinstance(item, (list, tuple)):
                flattened.extend(_items(item))
            else:
                flattened.append(item)
        return flattened
    if isinstance(value, str):
        return [
            match.group(1)
            for line in value.splitlines()
            if (match := _ITEM_RE.fullmatch(line)) is not None
        ]
    return []


def _step_blocks(value) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [_text(item) for item in _items(value)]
    if not isinstance(value, str):
        return []
    blocks: list[list[str]] = []
    for line in value.splitlines():
        if _STEP_RE.fullmatch(line):
            blocks.append([line])
        elif blocks:
            blocks[-1].append(line)
    return ["\n".join(block) for block in blocks]


def _step_action(step) -> str:
    if isinstance(step, dict):
        return "\n".join(
            _text(value)
            for key, value in step.items()
            if _ALIAS_TO_SECTION.get(_normalize(key)) != "expected"
        )
    text = _text(step)
    delimiter = _EXPECTATION_DELIMITER_RE.search(text)
    return text[:delimiter.start()] if delimiter is not None else text


def _has_step_expectation(step) -> bool:
    if isinstance(step, dict):
        if any(_normalize(key) in _ALIAS_TO_SECTION for key in step):
            for key in step:
                if _ALIAS_TO_SECTION.get(_normalize(key)) == "expected":
                    if _substantive_length(step[key]) >= 10:
                        return True
        return False
    text = _text(step)
    return any(
        _substantive_length(text[match.end():]) >= 10
        for match in _EXPECTATION_DELIMITER_RE.finditer(text)
    )


def _new_check(checks, name, passed, message, severity="blocking"):
    checks.append({
        "check": name,
        "status": "PASS" if passed else "FAIL",
        "severity": severity,
        "message": message,
    })


def _check_section(checks, sections, name, label):
    present = name in sections
    length = _substantive_length(sections.get(name)) if present else 0
    _new_check(
        checks,
        f"section_{name}",
        present and length >= _MIN_SECTION_CHARS,
        f"{label} requires at least {_MIN_SECTION_CHARS} substantive characters",
    )


def _check_alternative_sections(checks, sections, names, label):
    passed = any(
        _substantive_length(sections.get(name)) >= _MIN_SECTION_CHARS for name in names
    )
    _new_check(
        checks,
        f"section_{'_or_'.join(names)}",
        passed,
        f"{label} requires one substantive section: {', '.join(names)}",
    )


def _check_acceptance(checks, sections):
    items = _items(sections.get("acceptance"))
    detailed_items = [_text(item) for item in items if _substantive_length(item) >= 15]
    _new_check(
        checks,
        "acceptance_items",
        len(items) >= 2 and len(detailed_items) == len(items),
        "acceptance criteria require at least two detailed list entries",
    )
    _new_check(
        checks,
        "acceptance_decidable",
        bool(items) and all(_DECIDABLE_RE.search(item) for item in detailed_items)
        and len(detailed_items) == len(items),
        "each acceptance criterion must state a decidable expectation",
    )


def _check_test_steps(checks, sections):
    raw_steps = sections.get("steps")
    steps = _items(raw_steps)
    actions_valid = (
        len(steps) >= 2
        and all(_substantive_length(_step_action(step)) >= 10 for step in steps)
    )
    _new_check(
        checks,
        "test_step_count",
        actions_valid,
        "a test case requires at least two concrete actions",
    )
    _new_check(
        checks,
        "test_step_actions",
        bool(steps) and all(_substantive_length(_step_action(step)) >= 10 for step in steps),
        "each test step requires a substantive action independent of its expectation",
    )
    overall_expected = _substantive_length(sections.get("expected")) >= _MIN_SECTION_CHARS
    blocks = _step_blocks(raw_steps)
    expectation_items = _items(raw_steps) if isinstance(raw_steps, (list, tuple)) else blocks
    per_step = (
        len(steps) >= 2
        and len(blocks) >= 2
        and all(_has_step_expectation(step) for step in expectation_items)
    )
    _new_check(
        checks,
        "test_step_expected",
        overall_expected or per_step,
        "each step needs an expected result, or a substantive overall expected result",
    )


def _typed_content_checks(kind: str, document) -> list[dict]:
    checks: list[dict] = []
    total = _substantive_length(_content_text(document))
    _new_check(
        checks,
        "total_content",
        total >= _MIN_TOTAL_CHARS,
        f"document requires at least {_MIN_TOTAL_CHARS} substantive characters",
    )
    sections = _sections(document)
    if kind == "Requirement":
        _check_section(checks, sections, "statement", "requirement statement")
        _check_alternative_sections(
            checks, sections, ("rationale", "constraints"), "requirement rationale"
        )
        _check_section(checks, sections, "acceptance", "acceptance criteria")
        _check_acceptance(checks, sections)
    elif kind == "DesignItem":
        _check_section(checks, sections, "description", "design description")
        _check_section(checks, sections, "interface_data", "interfaces and data")
        _check_alternative_sections(
            checks, sections, ("constraints", "verification"), "design constraint/verification"
        )
    elif kind == "CodeChange":
        _check_section(checks, sections, "change", "change description")
        _check_section(checks, sections, "implementation", "implementation details")
        _check_section(checks, sections, "verification", "verification")
    elif kind == "TestCase":
        _check_section(checks, sections, "preconditions", "preconditions")
        _check_section(checks, sections, "steps", "test steps")
        _check_section(checks, sections, "traceability", "traceability")
        _check_test_steps(checks, sections)
    return checks


def _test_run_source(source) -> str:
    if not isinstance(source, str) or not source.strip():
        raise ValueError("test-run source must be a non-empty string")
    return source.strip()


def _source_key(source: str) -> str:
    return re.sub(r"[\s_-]+", "", source.casefold())


def _test_run_argv(argv) -> list[str]:
    if not isinstance(argv, list) or not argv:
        raise ValueError("argv must be a non-empty list of non-empty strings")
    if any(not isinstance(item, str) or not item.strip() for item in argv):
        raise ValueError("argv must be a non-empty list of non-empty strings")
    return list(argv)


def _test_run_timeout(timeout_seconds):
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, (int, float))
        or not math.isfinite(timeout_seconds)
        or not 0 < timeout_seconds <= _MAX_TEST_TIMEOUT_SECONDS
    ):
        raise ValueError(
            f"timeout_seconds must be a positive number no greater than "
            f"{_MAX_TEST_TIMEOUT_SECONDS}"
        )
    return timeout_seconds


def _raw_log_bytes(raw_log) -> bytes:
    if isinstance(raw_log, str):
        raise ValueError("raw_log must be bytes-like")
    try:
        return memoryview(raw_log).tobytes()
    except (TypeError, ValueError) as exc:
        raise ValueError("raw_log must be bytes-like") from exc


def _output_bytes(output) -> bytes:
    if output is None:
        return b""
    if isinstance(output, bytes):
        return output
    if isinstance(output, str):
        return output.encode("utf-8")
    return bytes(output)


def _execution_result(execution, result) -> tuple[str, str]:
    if not isinstance(execution, str) or not isinstance(result, str):
        raise ValueError("execution and result must be strings")
    execution = execution.strip().upper()
    result = result.strip().upper()
    if execution not in _TEST_RUN_EXECUTIONS or result not in _TEST_RUN_RESULTS:
        raise ValueError("unsupported test-run execution or result")
    if result == "PASS" and execution not in {"EXECUTED", "IMPORTED"}:
        raise ValueError("PASS requires EXECUTED or IMPORTED evidence")
    if result == "FAIL" and execution not in {"EXECUTED", "IMPORTED"}:
        raise ValueError("FAIL requires EXECUTED or IMPORTED evidence")
    if execution in {"EXECUTED", "IMPORTED"} and result not in {"PASS", "FAIL"}:
        raise ValueError(f"{execution} requires PASS or FAIL")
    if execution == "SKIPPED" and result != "SKIPPED":
        raise ValueError("SKIPPED execution requires SKIPPED result")
    if execution == "NOT_RUN" and result != "NOT_RUN":
        raise ValueError("NOT_RUN execution requires NOT_RUN result")
    return execution, result


def _valid_execution_result(execution, result) -> bool:
    try:
        _execution_result(execution, result)
    except (TypeError, ValueError):
        return False
    return True


class WorkProductService:
    """Domain service backed by a :class:`WorkProductStore`."""

    def __init__(self, store: WorkProductStore, project_id: str | None = None):
        if project_id is not None and (
            not isinstance(project_id, str) or not project_id.strip()
        ):
            raise ValueError("project_id must be a non-empty string or None")
        self.store = store
        self.project_id = project_id.strip() if isinstance(project_id, str) else None

    def create(
        self, type, title, document, actor,
        *, origin=None, generation=None, fields=None, links=None,
    ) -> dict:
        metadata = {}
        if origin is not None:
            metadata["origin"] = origin
        if generation is not None:
            metadata["generation"] = generation
        if fields is not None:
            metadata["fields"] = fields
        if links is None and not metadata:
            return self.store.create(type, title, document, actor)
        if not isinstance(type, str) or type not in TYPE_PREFIXES or type == "Baseline":
            return self.store.create(
                type, title, document, actor, metadata=metadata, links=links
            )
        initial_links = [] if links is None else copy.deepcopy(links)
        with self.store._write_lock():
            self._validate_links({"id": None, "type": type}, initial_links)
            return self.store._create_locked(
                type, title, document, actor,
                metadata=metadata, links=initial_links,
            )

    def get(self, object_id: str) -> dict:
        return self.store.load(object_id)

    def list(self) -> list[dict]:
        return self.store.list()

    @staticmethod
    def _file_integrity_error(path: Path, error: Exception) -> dict:
        object_id = path.stem
        kind = next(
            (
                object_type for object_type, prefix in TYPE_PREFIXES.items()
                if object_id.startswith(f"{prefix}-")
            ),
            "WorkProduct",
        )
        return {
            "id": object_id,
            "kind": kind,
            "title": object_id,
            "status": "CORRUPT",
            "anomaly": "EVIDENCE_INTEGRITY",
            "priority": 0,
            "revision": None,
            "content_sha256": None,
            "details": {"error": f"{path}: {error}"},
        }

    def _list_with_integrity(self) -> dict:
        objects = []
        errors = []
        for path in sorted(self.store.objects_dir.glob("*.json"), key=lambda item: item.name):
            try:
                objects.append(self.store._load_json(path, "work_product"))
            except (json.JSONDecodeError, OSError, TypeError, ValueError) as exc:
                errors.append(self._file_integrity_error(path, exc))
        return {"objects": objects, "integrity_errors": errors}

    def _desktop_defects_with_integrity(self) -> dict:
        if self.project_id is None:
            return {"issues": [], "integrity_errors": []}
        from yuleosh.desktop import issues

        return issues.scan_issues(self.project_id)

    def _require_project_id(self) -> str:
        if self.project_id is None:
            raise ValueError("defect operation requires project_id")
        return self.project_id

    def list_defects(self) -> list[dict]:
        if self.project_id is None:
            return []
        from yuleosh.desktop import issues

        return issues.list_issues(self.project_id)

    def get_defect(self, defect_id: str) -> dict:
        from yuleosh.desktop import issues

        return issues.get_issue(self._require_project_id(), defect_id)

    def create_defect(
        self, title=None, actor="local", severity="medium", description="",
        owner="unassigned", links=None, test_run_id=None, reported_by=None,
    ) -> dict:
        from yuleosh.desktop import issues

        self._require_project_id()
        if isinstance(title, dict):
            body = copy.deepcopy(title)
            title = body.get("title")
            severity = body.get("severity", severity)
            description = body.get("description", description)
            owner = body.get("owner", owner)
            links = body.get("links", links)
            test_run_id = body.get("test_run_id", test_run_id)
            reported_by = body.get("reported_by", reported_by)
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("defect actor must be a non-empty string")
        links = [] if links is None else links
        if not isinstance(links, list):
            raise ValueError("defect links must be a list")
        for link in links:
            target_id = link if isinstance(link, str) else (
                link.get("target_id") if isinstance(link, dict) else None
            )
            if not isinstance(target_id, str) or not target_id:
                raise ValueError("each defect link must name a target work product")
            self.store.load(target_id)
        if test_run_id is None:
            test_run_id = ""
        if not isinstance(test_run_id, str):
            raise ValueError("test_run_id must be a string or empty")
        test_run_id = test_run_id.strip()
        if test_run_id:
            run = self.store.load(test_run_id)
            if run["type"] != "TestRun":
                raise ValueError("test_run_id must identify an existing TestRun")
        return issues.create_issue(self.project_id, {
            "title": title,
            "severity": severity,
            "description": description,
            "owner": owner,
            "reported_by": reported_by or actor,
            "links": links,
            "test_run_id": test_run_id,
        })

    def transition_defect(self, defect_id, status=None, actor="local", **fields) -> dict:
        from yuleosh.desktop import issues

        self._require_project_id()
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("defect actor must be a non-empty string")
        if isinstance(status, dict):
            body = copy.deepcopy(status)
            status = body.pop("status", None)
            body.update(fields)
        else:
            body = dict(fields)
        body["status"] = status
        body["actor_id"] = actor.strip()
        if status == "verified":
            body.setdefault("verified_by", actor.strip())
        return issues.transition(self.project_id, defect_id, body)

    def revise(self, object_id, changes, actor) -> dict:
        expected_revision = self.store.load(object_id)["revision"]
        changes = copy.deepcopy(dict(changes))
        if {"review_history", "machine_check_history"} & set(changes):
            raise ValueError("review and machine-check histories are managed metadata")

        def prepare(target):
            prepared = copy.deepcopy(changes)
            if "links" in prepared:
                self._validate_links(target, prepared["links"])
            prepared["review"] = None
            prepared["machine_check"] = None
            return prepared

        return self._revise_with_propagation(
            object_id, prepare, actor, action="revised",
            expected_revision=expected_revision,
        )

    def _restore_revision_transaction(
        self, current_files: dict[Path, bytes], revisions_before: set[Path],
        events_before: set[Path],
    ) -> None:
        for path in set(self.store.objects_dir.glob("*.json")) - set(current_files):
            path.unlink(missing_ok=True)
        for path, payload in current_files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
        new_revisions = set(self.store.revisions_dir.rglob("*.json")) - revisions_before
        for path in sorted(new_revisions, key=lambda item: len(item.parts), reverse=True):
            path.unlink(missing_ok=True)
            parent = path.parent
            if parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
        for path in set(self.store.events_dir.glob("*.json")) - events_before:
            path.unlink(missing_ok=True)

    def _revise_with_propagation(
        self, object_id, prepare, actor, action: str, expected_revision: int,
    ) -> dict:
        with self.store._write_lock():
            target = self.store.load(object_id)
            if target["type"] == "Baseline":
                raise ImmutableBaseline("frozen baselines cannot be revised")
            if target["revision"] != expected_revision:
                raise ValueError(
                    f"revision conflict: expected {expected_revision}, "
                    f"current {target['revision']}"
                )
            current_files = {
                path: path.read_bytes() for path in self.store.objects_dir.glob("*.json")
            }
            revisions_before = set(self.store.revisions_dir.rglob("*.json"))
            events_before = set(self.store.events_dir.glob("*.json"))
            try:
                changes = prepare(target)
                revised = self.store._revise_locked(
                    object_id, changes, actor, action=action,
                    expected_revision=target["revision"],
                )
                for item in self.impact(object_id):
                    if item["status"] not in {"APPROVED", "BASELINED"}:
                        continue
                    current = self.store.load(item["id"])
                    if current["status"] not in {"APPROVED", "BASELINED"}:
                        continue
                    self._update_metadata_locked(
                        current, {"status": "STALE"}, actor, "marked_stale"
                    )
                return revised
            except Exception:
                self._restore_revision_transaction(
                    current_files, revisions_before, events_before
                )
                raise

    def _project_dir(self) -> Path:
        return self.store.project_dir.resolve()

    def _test_runs_root(self) -> Path:
        project_dir = self._project_dir()
        root = project_dir / "evidence" / "workbench" / "test-runs"
        try:
            resolved = root.resolve()
            resolved.relative_to(project_dir)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError(
                "test-runs evidence root must resolve inside the project directory"
            ) from exc
        return resolved

    def _run_cwd(self, cwd, require_directory: bool = True) -> Path:
        project_dir = self._project_dir()
        if cwd is None:
            return project_dir
        try:
            candidate = Path(cwd)
            if not candidate.is_absolute():
                candidate = project_dir / candidate
            resolved = candidate.resolve()
            resolved.relative_to(project_dir)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            raise ValueError("test-run cwd must resolve inside the project directory") from exc
        if require_directory and not resolved.is_dir():
            raise ValueError("test-run cwd must be an existing project directory")
        return resolved

    def _test_case_links(self, case_ids) -> list[dict]:
        if not isinstance(case_ids, (list, tuple)) or not case_ids:
            raise ValueError("case_ids must be a non-empty list of TestCase IDs")
        links = []
        seen = set()
        for case_id in case_ids:
            if not isinstance(case_id, str) or not case_id:
                raise ValueError("each test-case ID must be a non-empty string")
            if case_id in seen:
                raise ValueError("case_ids must not contain duplicates")
            seen.add(case_id)
            case = self.store.load(case_id)
            if case["type"] != "TestCase":
                raise ValueError(f"test run can only execute TestCase objects: {case_id}")
            bound = self.store.load_revision(case_id, case["revision"])
            if (
                case["content_sha256"] != bound["content_sha256"]
                or _document_sha256(case["document"]) != case["content_sha256"]
                or _document_sha256(bound["document"]) != bound["content_sha256"]
            ):
                raise ValueError(f"TestCase revision content SHA-256 is invalid: {case_id}")
            links.append({
                "target_id": case_id,
                "target_revision": case["revision"],
                "target_content_sha256": case["content_sha256"],
                "relation": "executes",
            })
        return links

    @staticmethod
    def _write_new_evidence(path: Path, payload: bytes) -> None:
        with path.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())

    def _record_test_run(
        self, fields: dict, links: list[dict], raw_log: bytes, actor, import_info,
    ) -> dict:
        evidence_root = self._test_runs_root()
        evidence_root.mkdir(parents=True, exist_ok=True)
        while True:
            evidence_id = uuid.uuid4().hex
            evidence_dir = evidence_root / evidence_id
            try:
                evidence_dir.mkdir()
                break
            except FileExistsError:
                continue

        fields = dict(fields, evidence_id=evidence_id)
        raw_log_path = evidence_dir / "raw.log"
        raw_json_path = evidence_dir / "execution.json"
        try:
            self._write_new_evidence(raw_log_path, raw_log)
            execution = {
                key: fields.get(key) for key in _TEST_RUN_JSON_FIELDS
            }
            execution.update({
                "output": raw_log.decode("utf-8", errors="replace"),
                "imported": fields["execution"] == "IMPORTED",
                "import": copy.deepcopy(import_info),
            })
            raw_json = (
                json.dumps(execution, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
            ).encode("utf-8")
            self._write_new_evidence(raw_json_path, raw_json)
            fields.update({
                "raw_json_path": str(raw_json_path),
                "raw_json_sha256": hashlib.sha256(raw_json).hexdigest(),
                "raw_json_bytes": len(raw_json),
                "raw_log_path": str(raw_log_path),
                "raw_log_sha256": hashlib.sha256(raw_log).hexdigest(),
                "raw_log_bytes": len(raw_log),
            })
            document = {
                "source": fields["source"],
                "execution": fields["execution"],
                "result": fields["result"],
                "evidence_id": evidence_id,
            }
            created = self.store.create(
                "TestRun", f"Test run {evidence_id}", document, actor=actor
            )
        except Exception:
            shutil.rmtree(evidence_dir)
            raise
        current = self.revise(
            created["id"], {"fields": fields, "links": links}, actor=actor
        )
        return self.machine_check(current["id"], actor=actor)

    def execute_test_run(
        self,
        source,
        case_ids,
        argv,
        actor,
        timeout_seconds=_DEFAULT_TEST_TIMEOUT_SECONDS,
        cwd=None,
    ) -> dict:
        source = _test_run_source(source)
        if _source_key(source) in _NON_EXECUTING_SOURCES:
            raise ValueError(
                f"source {source!r} cannot be EXECUTED; use explicit IMPORTED evidence"
            )
        argv = _test_run_argv(argv)
        timeout_seconds = _test_run_timeout(timeout_seconds)
        self._test_runs_root()
        run_cwd = self._run_cwd(cwd)
        links = self._test_case_links(case_ids)
        started_at = _timestamp()
        timed_out = False
        process = subprocess.Popen(
            argv,
            cwd=run_cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=False,
            shell=False,
            start_new_session=os.name == "posix",
        )
        try:
            raw_log = _output_bytes(process.communicate(timeout=timeout_seconds)[0])
            exit_code = process.returncode
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
            raw_log = _output_bytes(process.communicate()[0])
            exit_code = None
            timed_out = True
        finished_at = _timestamp()
        result = "PASS" if not timed_out and exit_code == 0 else "FAIL"
        fields = {
            "source": source,
            "execution": "EXECUTED",
            "result": result,
            "argv": argv,
            "cwd": str(run_cwd),
            "started_at": started_at,
            "finished_at": finished_at,
            "exit_code": exit_code,
            "timeout_seconds": timeout_seconds,
            "timed_out": timed_out,
        }
        return self._record_test_run(fields, links, raw_log, actor, import_info=None)

    def register_test_run(
        self, source, case_ids, execution, result, raw_log, actor,
    ) -> dict:
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("test-run actor must be a non-empty string")
        source = _test_run_source(source)
        execution, result = _execution_result(execution, result)
        if (
            _source_key(source) in _EXTERNAL_EVIDENCE_SOURCES
            and execution != "IMPORTED"
        ):
            raise ValueError(f"source {source!r} requires IMPORTED evidence")
        if execution == "EXECUTED":
            raise ValueError(
                "EXECUTED requires execute_test_run; external evidence must use IMPORTED"
            )
        raw_log = _raw_log_bytes(raw_log)
        links = self._test_case_links(case_ids)
        import_info = {"actor": actor, "recorded_at": _timestamp()}
        fields = {
            "source": source,
            "execution": execution,
            "result": result,
            "argv": [],
            "cwd": None,
            "started_at": None,
            "finished_at": None,
            "exit_code": None,
            "timeout_seconds": None,
            "timed_out": False,
        }
        return self._record_test_run(fields, links, raw_log, actor, import_info=import_info)

    def _link_problem(self, source: dict, link, seen: set) -> str | None:
        if not isinstance(link, dict):
            return "link must be an object"
        target_id = link.get("target_id")
        relation = link.get("relation")
        if not isinstance(target_id, str):
            return "target_id must be a string"
        if not isinstance(relation, str):
            return "relation must be a string"
        identity = (target_id, relation)
        if identity in seen:
            return "duplicate link"
        seen.add(identity)
        if target_id == source["id"]:
            return "self link is not allowed"
        if relation not in ALLOWED_RELATIONS:
            return f"unknown relation: {relation!r}"
        try:
            linked_target = self.store.load(target_id)
        except (FileNotFoundError, ValueError) as exc:
            return f"missing link target: {exc}"
        allowed = _ALLOWED_TYPE_LINKS.get((source["type"], linked_target["type"]), set())
        if relation not in allowed:
            return f"illegal {source['type']} -> {linked_target['type']} {relation} link"
        try:
            bound = self.store.load_revision(target_id, link.get("target_revision"))
        except (FileNotFoundError, ValueError) as exc:
            return f"missing target revision: {exc}"
        if bound["content_sha256"] != link.get("target_content_sha256"):
            return "target content SHA-256 does not match"
        if (
            linked_target.get("revision") != link.get("target_revision")
            or linked_target.get("content_sha256") != link.get("target_content_sha256")
        ):
            return "link target is stale: bound revision/SHA differs from current target"
        if _document_sha256(linked_target.get("document")) != linked_target.get(
            "content_sha256"
        ):
            return "current link target content SHA-256 is invalid"
        return None

    def _validate_links(self, source: dict, links) -> None:
        if not isinstance(links, list):
            raise ValueError("links must be a list")
        seen = set()
        for link in links:
            problem = self._link_problem(source, link, seen)
            if problem is not None:
                raise ValueError(problem)

    def _link_checks(self, target: dict) -> list[dict]:
        checks: list[dict] = []
        links = target.get("links", [])
        if not isinstance(links, list):
            _new_check(checks, "links", False, "links must be a list")
            return checks
        if not links:
            _new_check(checks, "links", True, "no broken links; links are optional")
            return checks
        seen = set()
        for index, link in enumerate(links):
            name = f"link_{index}"
            problem = self._link_problem(target, link, seen)
            if problem is not None:
                _new_check(checks, name, False, problem)
            else:
                _new_check(
                    checks, name, True, "link target and immutable revision are available"
                )
        return checks

    def _test_run_executes_valid(self, target: dict) -> bool:
        links = target.get("links")
        if not isinstance(links, list):
            return False
        valid = 0
        for link in links:
            if not isinstance(link, dict) or link.get("relation") != "executes":
                continue
            if self._link_problem(target, link, set()) is not None:
                continue
            bound = self.store.load_revision(
                link["target_id"], link["target_revision"]
            )
            if (
                bound["type"] == "TestCase"
                and _document_sha256(bound["document"]) == bound["content_sha256"]
            ):
                valid += 1
        return valid >= 1

    def _test_run_evidence_file(self, fields: dict, prefix: str) -> tuple[bytes | None, list[dict]]:
        checks: list[dict] = []
        path_value = fields.get(f"{prefix}_path")
        try:
            if not isinstance(path_value, str) or not path_value:
                raise ValueError("evidence path must be a non-empty string")
            path = Path(path_value)
            if not path.is_absolute():
                raise ValueError("evidence path must be absolute")
            resolved = path.resolve()
            resolved.relative_to(self._test_runs_root())
        except (OSError, RuntimeError, TypeError, ValueError):
            _new_check(
                checks,
                f"test_run_{prefix}_path",
                False,
                f"{prefix} must resolve inside the test-runs evidence root",
            )
            return None, checks
        _new_check(
            checks,
            f"test_run_{prefix}_path",
            True,
            "evidence path is contained in the test-runs root",
        )
        try:
            descriptor = os.open(resolved, os.O_RDONLY | os.O_NONBLOCK)
            try:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                    raise ValueError("evidence must be a regular file")
                with os.fdopen(descriptor, "rb") as stream:
                    descriptor = -1
                    payload = stream.read()
            finally:
                if descriptor >= 0:
                    os.close(descriptor)
        except (OSError, ValueError) as exc:
            _new_check(checks, f"test_run_{prefix}", False, f"evidence is unreadable: {exc}")
            return None, checks
        expected_bytes = fields.get(f"{prefix}_bytes")
        expected_sha = fields.get(f"{prefix}_sha256")
        metadata_valid = (
            type(expected_bytes) is int
            and expected_bytes >= 0
            and isinstance(expected_sha, str)
            and len(payload) == expected_bytes
            and hashlib.sha256(payload).hexdigest() == expected_sha
        )
        _new_check(
            checks,
            f"test_run_{prefix}",
            metadata_valid,
            "evidence byte count and SHA-256 must match the current fields",
        )
        return payload, checks

    def _test_run_checks_impl(self, target: dict) -> list[dict]:
        checks: list[dict] = []
        fields = target.get("fields")
        if not isinstance(fields, dict):
            _new_check(checks, "test_run_fields", False, "TestRun fields must be an object")
            return checks
        required = {
            *_TEST_RUN_JSON_FIELDS,
            "raw_json_path", "raw_json_sha256", "raw_json_bytes",
            "raw_log_path", "raw_log_sha256", "raw_log_bytes",
        }
        _new_check(
            checks,
            "test_run_fields",
            not required - fields.keys(),
            "TestRun execution and raw-evidence fields are required",
        )
        document = target.get("document")
        document_valid = isinstance(document, dict) and all(
            key in document
            and type(document[key]) is type(fields.get(key))
            and document[key] == fields.get(key)
            for key in ("source", "execution", "result", "evidence_id")
        )
        _new_check(
            checks,
            "test_run_document",
            document_valid,
            "TestRun document summary must exactly match source/execution/result/evidence_id fields",
        )
        evidence_id = fields.get("evidence_id")
        _new_check(
            checks,
            "test_run_evidence_id",
            isinstance(evidence_id, str)
            and re.fullmatch(r"[0-9a-f]{32}", evidence_id) is not None,
            "evidence_id must be 32 lowercase hexadecimal characters",
        )
        source = fields.get("source")
        source_valid = isinstance(source, str) and bool(source.strip())
        _new_check(checks, "test_run_source_type", source_valid, "source must be non-empty")
        execution = fields.get("execution")
        result = fields.get("result")
        canonical_execution_result = all(
            isinstance(value, str)
            and value == value.strip()
            and value == value.upper()
            for value in (execution, result)
        )
        _new_check(
            checks,
            "test_run_execution_result",
            canonical_execution_result and _valid_execution_result(execution, result),
            "execution/result must be canonical uppercase and a supported, consistent combination",
        )
        source_key = _source_key(source) if source_valid else ""
        source_allowed = (
            not (
                execution == "EXECUTED"
                and source_key in _NON_EXECUTING_SOURCES
            )
            and (
                source_key not in _EXTERNAL_EVIDENCE_SOURCES
                or execution == "IMPORTED"
            )
        )
        _new_check(
            checks,
            "test_run_source",
            source_allowed,
            "external sources require IMPORTED; simulated sources cannot claim EXECUTED",
        )

        executed_valid = True
        if execution == "EXECUTED":
            try:
                _test_run_argv(fields.get("argv"))
                argv_valid = True
            except (TypeError, ValueError):
                argv_valid = False
            cwd = fields.get("cwd")
            try:
                cwd_valid = (
                    isinstance(cwd, str)
                    and Path(cwd).is_absolute()
                    and self._run_cwd(cwd, require_directory=False) is not None
                )
            except (OSError, RuntimeError, TypeError, ValueError):
                cwd_valid = False
            try:
                _test_run_timeout(fields.get("timeout_seconds"))
                timeout_valid = True
            except (TypeError, ValueError):
                timeout_valid = False
            exit_code = fields.get("exit_code")
            timed_out = fields.get("timed_out")
            started_at = _aware_timestamp(fields.get("started_at"))
            finished_at = _aware_timestamp(fields.get("finished_at"))
            times_valid = (
                started_at is not None
                and finished_at is not None
                and finished_at >= started_at
            )
            if type(timed_out) is not bool:
                outcome_valid = False
            elif timed_out:
                outcome_valid = exit_code is None and result == "FAIL"
            else:
                outcome_valid = (
                    type(exit_code) is int
                    and ((exit_code == 0 and result == "PASS") or (exit_code != 0 and result == "FAIL"))
                )
            executed_valid = (
                argv_valid and cwd_valid and timeout_valid and times_valid and outcome_valid
            )
        _new_check(
            checks,
            "test_run_executed",
            executed_valid,
            "EXECUTED metadata must agree with argv, cwd, timeout, exit code, and result",
        )
        non_executed_valid = execution == "EXECUTED" or (
            type(fields.get("argv")) is list
            and fields["argv"] == []
            and all(
                fields.get(key) is None
                for key in (
                    "cwd", "started_at", "finished_at", "exit_code", "timeout_seconds",
                )
            )
            and fields.get("timed_out") is False
        )
        _new_check(
            checks,
            "test_run_non_executed",
            non_executed_valid,
            "non-EXECUTED runs must have empty argv, no execution metadata, and timed_out=False",
        )
        try:
            executes_valid = self._test_run_executes_valid(target)
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            executes_valid = False
        _new_check(
            checks,
            "test_run_executes",
            executes_valid,
            "at least one valid executes link to an immutable TestCase revision is required",
        )

        raw_log, log_checks = self._test_run_evidence_file(fields, "raw_log")
        raw_json, json_checks = self._test_run_evidence_file(fields, "raw_json")
        checks.extend(log_checks)
        checks.extend(json_checks)
        execution_data = None
        json_valid = False
        if raw_json is not None:
            try:
                execution_data = json.loads(raw_json.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                execution_data = None
            if isinstance(execution_data, dict):
                fields_match = all(
                    key in execution_data
                    and type(execution_data[key]) is type(fields.get(key))
                    and execution_data[key] == fields.get(key)
                    for key in _TEST_RUN_JSON_FIELDS
                )
                output_match = (
                    raw_log is not None
                    and execution_data.get("output")
                    == raw_log.decode("utf-8", errors="replace")
                )
                import_valid = execution_data.get("imported") is (execution == "IMPORTED")
                if execution == "IMPORTED":
                    import_info = execution_data.get("import")
                    import_valid = (
                        import_valid
                        and isinstance(import_info, dict)
                        and isinstance(import_info.get("actor"), str)
                        and bool(import_info["actor"].strip())
                        and _aware_timestamp(import_info.get("recorded_at")) is not None
                    )
                json_valid = fields_match and output_match and import_valid
        _new_check(
            checks,
            "test_run_execution_json",
            json_valid,
            "execution.json must be parseable and agree with fields, output, and import status",
        )
        return checks

    def _test_run_checks(self, target: dict) -> list[dict]:
        try:
            return self._test_run_checks_impl(target)
        except Exception as exc:  # noqa: BLE001 - malformed evidence must become a blocking check
            checks: list[dict] = []
            _new_check(checks, "test_run_evidence", False, f"invalid TestRun evidence: {exc}")
            return checks

    def machine_check(self, object_id, actor) -> dict:
        target = self.store.load(object_id)
        if target["status"] not in {"DRAFT", "MACHINE_CHECKED"}:
            raise InvalidTransition(
                f"machine check requires DRAFT or MACHINE_CHECKED, got {target['status']}"
            )
        computed_hash = _document_sha256(target["document"])
        checks: list[dict] = []
        _new_check(
            checks, "content_hash", computed_hash == target["content_sha256"],
            "document hash must match the current revision",
        )
        if target["type"] in _DETAILED_TYPES:
            checks.extend(_typed_content_checks(target["type"], target["document"]))
        else:
            _new_check(
                checks, "content_nonempty", _substantive_length(target["document"]) > 0,
                "work-product document must not be empty",
            )
        if target["type"] == "TestRun":
            checks.extend(self._test_run_checks(target))
        checks.extend(self._link_checks(target))
        issues = [
            {
                "check": check["check"],
                "severity": check["severity"],
                "message": check["message"],
            }
            for check in checks
            if check["status"] != "PASS"
        ]
        summary = {
            "blocking": sum(
                check["status"] != "PASS" and check["severity"] == "blocking"
                for check in checks
            ),
            "warning": sum(
                check["status"] != "PASS" and check["severity"] == "warning"
                for check in checks
            ),
            "pass": sum(check["status"] == "PASS" for check in checks),
        }
        report = {
            "object_id": object_id,
            "type": target["type"],
            "revision": target["revision"],
            "content_sha256": target["content_sha256"],
            "computed_content_sha256": computed_hash,
            "summary": summary,
            "checks": checks,
            "issues": issues,
            "actor": str(actor),
            "timestamp": _timestamp(),
        }
        passed = summary["blocking"] == 0
        history = [*target.get("machine_check_history", []), copy.deepcopy(report)]
        updated = self.store.update_metadata(
            object_id,
            {
                "status": "MACHINE_CHECKED" if passed else "DRAFT",
                "machine_check": report,
                "machine_check_history": history,
            },
            actor=actor,
            action="machine_checked" if passed else "machine_check_failed",
            expected_revision=target["revision"],
            expected_status=target["status"],
            expected_history_length=len(target["history"]),
        )
        updated["summary"] = copy.deepcopy(summary)
        updated["checks"] = copy.deepcopy(checks)
        updated["issues"] = copy.deepcopy(issues)
        return updated

    def _has_current_machine_report(self, target: dict, checks=None) -> bool:
        report = target.get("machine_check")
        current = bool(
            isinstance(report, dict)
            and report.get("object_id") == target["id"]
            and report.get("revision") == target["revision"]
            and report.get("content_sha256") == target["content_sha256"]
            and report.get("computed_content_sha256") == target["content_sha256"]
            and report.get("summary", {}).get("blocking") == 0
            and _document_sha256(target["document"]) == target["content_sha256"]
        )
        if not current:
            return False
        if checks is None:
            checks = self._link_checks(target)
            if target["type"] == "TestRun":
                checks.extend(self._test_run_checks(target))
        return not any(
            check["status"] != "PASS" and check["severity"] == "blocking"
            for check in checks
        )

    def submit_review(self, object_id, actor) -> dict:
        target = self.store.load(object_id)
        if target["status"] != "MACHINE_CHECKED":
            raise InvalidTransition("only MACHINE_CHECKED objects can be submitted")
        if not self._has_current_machine_report(target):
            raise InvalidTransition(
                "machine-check report must bind the current revision and content SHA-256"
            )
        return self.store.update_metadata(
            object_id, {"status": "READY_FOR_REVIEW"}, actor=actor,
            action="submitted_for_review",
            expected_revision=target["revision"],
            expected_status="MACHINE_CHECKED",
            expected_history_length=len(target["history"]),
        )

    @staticmethod
    def _is_ai_actor(actor: str) -> bool:
        normalized = re.sub(r"[\s_]+", "-", actor.strip().casefold())
        return normalized in {"ai", "ai-agent", "agent", "bot"} or normalized.startswith(
            (
                "ai:", "ai/", "ai-agent:", "ai-agent/", "agent:", "agent/",
                "bot:", "bot/",
            )
        )

    def review(self, object_id, decision, actor, role, comment="") -> dict:
        if not isinstance(actor, str) or not actor.strip():
            raise PermissionDenied("review actor must be a non-empty string")
        if not isinstance(role, str):
            raise PermissionDenied("review role must be a string")
        actor_id = actor.strip()
        normalized_role = role.strip().casefold()
        if not actor_id or self._is_ai_actor(actor_id) or normalized_role == "ai_agent":
            raise PermissionDenied("AI or anonymous actors cannot review work products")
        if role not in APPROVAL_ROLES:
            raise PermissionDenied(f"role {role!r} cannot approve or reject work products")
        decision = str(decision).strip().upper()
        if decision not in REVIEW_DECISIONS:
            raise ValueError("decision must be APPROVED or REJECTED")
        target = self.store.load(object_id)
        if target["status"] != "READY_FOR_REVIEW":
            raise InvalidTransition("only READY_FOR_REVIEW objects can be reviewed")
        if not self._has_current_machine_report(target):
            raise InvalidTransition("current machine-check evidence is missing or stale")
        review = {
            "object_id": object_id,
            "revision": target["revision"],
            "content_sha256": target["content_sha256"],
            "decision": decision,
            "actor_id": actor_id,
            "role": role,
            "comment": str(comment),
            "signed_at": _timestamp(),
        }
        review["signature"] = _review_digest(review)
        history = [*target.get("review_history", []), copy.deepcopy(review)]
        return self.store.update_metadata(
            object_id,
            {"status": decision, "review": review, "review_history": history},
            actor=actor_id,
            action="approved" if decision == "APPROVED" else "rejected",
            expected_revision=target["revision"],
            expected_status="READY_FOR_REVIEW",
            expected_history_length=len(target["history"]),
        )

    def link(self, source_id, target_id, relation, actor) -> dict:
        expected_revision = self.store.load(source_id)["revision"]

        def prepare(source):
            target = self.store.load(target_id)
            edge = {
                "target_id": target_id,
                "target_revision": target["revision"],
                "target_content_sha256": target["content_sha256"],
                "relation": relation,
            }
            links = [*source.get("links", []), edge]
            self._validate_links(source, links)
            return {"links": links, "review": None, "machine_check": None}

        return self._revise_with_propagation(
            source_id, prepare, actor, action="linked",
            expected_revision=expected_revision,
        )

    def _trace_edge(self, source: dict, link: dict) -> dict:
        edge = {
            "source": source["id"],
            "target": link["target_id"],
            "relation": link["relation"],
            "source_revision": source["revision"],
            "source_content_sha256": source["content_sha256"],
            "target_revision": link["target_revision"],
            "target_content_sha256": link["target_content_sha256"],
        }
        try:
            target = self.store.load(link["target_id"])
            edge["current_target_revision"] = target["revision"]
            edge["current_target_content_sha256"] = target["content_sha256"]
            edge["stale"] = (
                target["revision"] != link.get("target_revision")
                or target["content_sha256"] != link.get("target_content_sha256")
            )
        except (FileNotFoundError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            edge["current_target_revision"] = None
            edge["current_target_content_sha256"] = None
            edge["stale"] = True
        return edge

    def trace(self, object_id) -> dict:
        current = self.store.load(object_id)
        outgoing = [self._trace_edge(current, link) for link in current.get("links", [])]
        incoming = [
            self._trace_edge(item, link)
            for item in self._list_with_integrity()["objects"]
            for link in item.get("links", [])
            if link.get("target_id") == object_id
        ]
        return {"object": current, "outgoing": outgoing, "incoming": incoming}

    def impact(self, object_id: str) -> list[dict]:
        """Return all current downstream objects reachable through incoming links."""
        self.store.load(object_id)
        objects = {item["id"]: item for item in self.store.list()}
        incoming: dict[str, list[str]] = {}
        for source_id, source in objects.items():
            links = source.get("links", [])
            if not isinstance(links, list):
                continue
            for link in links:
                if isinstance(link, dict) and isinstance(link.get("target_id"), str):
                    incoming.setdefault(link["target_id"], []).append(source_id)
        for sources in incoming.values():
            sources.sort()

        visited = {object_id}
        queue: list[tuple[str, int]] = [(object_id, 0)]
        impacted: list[dict] = []
        cursor = 0
        while cursor < len(queue):
            upstream_id, distance = queue[cursor]
            cursor += 1
            for source_id in incoming.get(upstream_id, []):
                if source_id in visited:
                    continue
                visited.add(source_id)
                source = objects[source_id]
                impacted.append({
                    "id": source_id,
                    "type": source["type"],
                    "status": source["status"],
                    "revision": source["revision"],
                    "content_sha256": source["content_sha256"],
                    "distance": distance + 1,
                    "via": upstream_id,
                })
                queue.append((source_id, distance + 1))
        impacted.sort(key=lambda item: (item["distance"], item["id"]))
        return impacted

    @staticmethod
    def _queue_item(
        item: dict, anomaly: str, priority: int, details: dict,
        kind: str | None = None,
    ) -> dict:
        return {
            "id": item.get("id"),
            "kind": kind or item.get("type") or item.get("kind"),
            "title": item.get("title", ""),
            "status": item.get("status"),
            "anomaly": anomaly,
            "priority": priority,
            "revision": item.get("revision"),
            "content_sha256": item.get("content_sha256"),
            "details": copy.deepcopy(details),
        }

    @staticmethod
    def _is_unresolved_defect(item: dict) -> bool:
        return str(item.get("status", "open")).casefold() not in {"closed", "rejected"}

    @staticmethod
    def _defect_severity(item: dict) -> str:
        fields = item.get("fields")
        document = item.get("document")
        severity = item.get("severity")
        if severity is None and isinstance(fields, dict):
            severity = fields.get("severity")
        if severity is None and isinstance(document, dict):
            severity = document.get("severity")
        return str(severity or "medium").casefold()

    def queue(self) -> list[dict]:
        """Merge work-product and desktop-defect anomalies in fixed priority order."""
        snapshot = self._list_with_integrity()
        entries: list[dict] = copy.deepcopy(snapshot["integrity_errors"])
        for item in snapshot["objects"]:
            status = item.get("status")
            is_baseline = item["type"] == "Baseline"
            details: dict = {}
            try:
                hash_valid = _document_sha256(item.get("document")) == item.get(
                    "content_sha256"
                )
            except (TypeError, ValueError):
                hash_valid = False
            link_failures = [
                check for check in self._link_checks(item)
                if check["status"] != "PASS" and check["severity"] == "blocking"
            ]
            stale_link = any("stale" in check["message"] for check in link_failures)
            test_checks: list[dict] = []
            evidence_failures: list[dict] = []
            if item["type"] == "TestRun":
                test_checks = [
                    check for check in self._test_run_checks(item)
                    if check["status"] != "PASS" and check["severity"] == "blocking"
                ]
                evidence_failures = [
                    check for check in test_checks
                    if check["check"].startswith((
                        "test_run_raw_log", "test_run_raw_json",
                        "test_run_execution_json",
                    ))
                ]

            baseline_error = None
            if is_baseline:
                try:
                    self.load_baseline(item["id"])
                except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                    baseline_error = str(exc)
                    details["reason"] = baseline_error

            approval_invalid = False
            if not is_baseline and status in {"APPROVED", "BASELINED"}:
                signature_valid = verify_review_signature(item.get("review"), item)
                if signature_valid:
                    signature_valid = item["review"].get("decision") == "APPROVED"
                machine_valid = False
                if signature_valid:
                    try:
                        machine_valid = self._has_current_machine_report(
                            item, checks=[*link_failures, *test_checks]
                        )
                    except (AttributeError, KeyError, OSError, TypeError, ValueError):
                        machine_valid = False
                approval_invalid = not signature_valid or not machine_valid

            if not hash_valid:
                details["reason"] = "current document SHA-256 does not match"
            if approval_invalid:
                details["review"] = copy.deepcopy(item.get("review"))
                details.setdefault("reason", "current approval or machine-check evidence is invalid")
            if evidence_failures:
                details["checks"] = copy.deepcopy(evidence_failures)
            if link_failures:
                details["links"] = copy.deepcopy(link_failures)
            if test_checks:
                details.setdefault("test_run_checks", copy.deepcopy(test_checks))

            priority = None
            anomaly = None
            if baseline_error is not None:
                priority = 0
                anomaly = "EVIDENCE_INTEGRITY"
            elif approval_invalid:
                priority = 0
                anomaly = "INVALID_APPROVAL"
            elif not hash_valid or evidence_failures:
                priority = 0
                anomaly = "EVIDENCE_INTEGRITY"
            elif item["type"] == "TestRun" and (
                item.get("fields", {}).get("result") == "FAIL"
                if isinstance(item.get("fields"), dict) else False
            ):
                priority = 1
                anomaly = "TEST_RUN_FAILED"
            elif item["type"] == "Defect" and self._is_unresolved_defect(item) and (
                self._defect_severity(item) in {"critical", "high"}
            ):
                priority = 2
                anomaly = "HIGH_RISK_DEFECT"
                details["severity"] = self._defect_severity(item)
            elif status == "STALE" or stale_link:
                priority = 3
                anomaly = "STALE"
            elif status == "REJECTED":
                priority = 4
                anomaly = "REJECTED"
            elif status == "DRAFT" and isinstance(item.get("machine_check"), dict) and (
                item["machine_check"].get("summary", {}).get("blocking", 0) > 0
            ):
                priority = 5
                anomaly = "MACHINE_CHECK_FAILED"
                details["machine_check"] = copy.deepcopy(item["machine_check"].get("issues", []))
            elif status == "READY_FOR_REVIEW":
                priority = 6
                anomaly = "READY_FOR_REVIEW"
            elif status == "DRAFT":
                priority = 7
                anomaly = "DRAFT"
            if priority is not None:
                entries.append(self._queue_item(item, anomaly, priority, details))

        desktop_defects = self._desktop_defects_with_integrity()
        entries.extend(copy.deepcopy(desktop_defects["integrity_errors"]))
        for defect in desktop_defects["issues"]:
            if (
                self._defect_severity(defect) in {"critical", "high"}
                and self._is_unresolved_defect(defect)
            ):
                entries.append(self._queue_item(
                    defect, "HIGH_RISK_DEFECT", 2,
                    {"severity": self._defect_severity(defect)}, kind="Defect",
                ))
        entries.sort(key=lambda item: (item["priority"], str(item["kind"]), str(item["id"])))
        return entries

    def _validate_baseline_member(self, target: dict) -> None:
        if target.get("status") != "APPROVED":
            raise InvalidTransition(
                f"baseline member must be currently APPROVED: {target.get('id')}"
            )
        if not verify_review_signature(target.get("review"), target) or (
            target["review"].get("decision") != "APPROVED"
        ):
            raise InvalidTransition(
                f"baseline member has an invalid approval signature: {target.get('id')}"
            )
        if not self._has_current_machine_report(target):
            raise InvalidTransition(
                f"baseline member machine-check or linked evidence is stale: {target.get('id')}"
            )

    def _update_metadata_locked(
        self, target: dict, changes: dict, actor, action: str,
    ) -> dict:
        current = self.store.load(target["id"])
        if current["revision"] != target["revision"]:
            raise ValueError(f"revision conflict while updating {target['id']}")
        if current["status"] != target["status"]:
            raise ValueError(f"status conflict while updating {target['id']}")
        if len(current["history"]) != len(target["history"]):
            raise ValueError(f"history conflict while updating {target['id']}")
        updated = copy.deepcopy(current)
        updated.update(copy.deepcopy(changes))
        updated["history"].append({
            "action": action,
            "actor": str(actor),
            "timestamp": _timestamp(),
            "revision": current["revision"],
        })
        path = self.store._current_path(current["id"])
        self.store._write_json(path, updated)
        try:
            self.store._append_event_locked(
                action=action, object_id=current["id"], actor=actor,
                revision=current["revision"],
            )
        except Exception:
            self.store._write_json(path, current)
            raise
        return updated

    def create_baseline(self, title, object_ids, actor, role) -> dict:
        """Freeze approved current revisions and transition their current state."""
        if not isinstance(actor, str) or not actor.strip() or self._is_ai_actor(actor):
            raise PermissionDenied("baseline creator must be a human actor")
        if not isinstance(role, str) or role not in BASELINE_ROLES:
            raise PermissionDenied("baseline creation requires admin or quality_manager")
        if not isinstance(object_ids, list) or not object_ids:
            raise ValueError("object_ids must be a non-empty list")
        if any(not isinstance(object_id, str) or not object_id for object_id in object_ids):
            raise ValueError("object_ids must contain non-empty strings")
        if len(set(object_ids)) != len(object_ids):
            raise ValueError("object_ids must be unique")
        actor = actor.strip()

        with self.store._write_lock():
            targets = [self.store.load(object_id) for object_id in object_ids]
            for target in targets:
                self._validate_baseline_member(target)
            snapshots = {target["id"]: copy.deepcopy(target) for target in targets}
            manifest = [
                {
                    "id": target["id"],
                    "revision": target["revision"],
                    "content_sha256": target["content_sha256"],
                    "snapshot_sha256": _canonical_sha256(snapshots[target["id"]]),
                }
                for target in targets
            ]
            created_at = _timestamp()
            document = {
                "manifest": manifest,
                "manifest_sha256": _canonical_sha256(manifest),
                "snapshots": snapshots,
                "created_by": actor,
                "created_at": created_at,
            }
            events_before = set(self.store.events_dir.glob("*.json"))
            baseline = None
            updated_targets: list[dict] = []
            try:
                baseline = self.store._create_locked(
                    "Baseline", title, document, actor=actor
                )
                for original in targets:
                    self._update_metadata_locked(
                        original, {"status": "BASELINED"}, actor, "baselined"
                    )
                    updated_targets.append(original)
                self._update_metadata_locked(
                    baseline, {"status": "BASELINED"}, actor, "baseline_created"
                )
            except Exception:
                for original in updated_targets:
                    self.store._write_json(
                        self.store._current_path(original["id"]), original
                    )
                if baseline is not None:
                    self.store._current_path(baseline["id"]).unlink(missing_ok=True)
                    revision_path = self.store._revision_path(baseline["id"], 1)
                    revision_path.unlink(missing_ok=True)
                    if revision_path.parent.is_dir():
                        revision_path.parent.rmdir()
                for path in set(self.store.events_dir.glob("*.json")) - events_before:
                    path.unlink(missing_ok=True)
                raise
        return self.load_baseline(baseline["id"])

    def load_baseline(self, baseline_id: str) -> dict:
        baseline = self.store.load(baseline_id)
        if baseline.get("type") != "Baseline":
            raise ValueError(f"object is not a Baseline: {baseline_id}")
        if baseline.get("status") != "BASELINED":
            raise ValueError(f"baseline current status is not BASELINED: {baseline_id}")
        document = baseline.get("document")
        if not isinstance(document, dict) or _document_sha256(document) != baseline.get(
            "content_sha256"
        ):
            raise ValueError(f"baseline document hash is invalid: {baseline_id}")
        manifest = document.get("manifest")
        snapshots = document.get("snapshots")
        if not isinstance(manifest, list) or not manifest or not isinstance(snapshots, dict):
            raise ValueError(f"baseline manifest/snapshots are invalid: {baseline_id}")
        seen = set()
        for entry in manifest:
            if not isinstance(entry, dict):
                raise ValueError(f"baseline manifest entry is invalid: {baseline_id}")
            object_id = entry.get("id")
            if not isinstance(object_id, str) or object_id in seen:
                raise ValueError(f"baseline manifest IDs are invalid: {baseline_id}")
            seen.add(object_id)
            snapshot = snapshots.get(object_id)
            if not isinstance(snapshot, dict):
                raise ValueError(f"baseline snapshot is missing: {object_id}")
            if (
                snapshot.get("id") != object_id
                or snapshot.get("revision") != entry.get("revision")
                or snapshot.get("content_sha256") != entry.get("content_sha256")
                or _document_sha256(snapshot.get("document")) != entry.get("content_sha256")
                or _canonical_sha256(snapshot) != entry.get("snapshot_sha256")
            ):
                raise ValueError(f"baseline snapshot hash is invalid: {object_id}")
        if seen != set(snapshots) or _canonical_sha256(manifest) != document.get(
            "manifest_sha256"
        ):
            raise ValueError(f"baseline manifest SHA-256 is invalid: {baseline_id}")
        result = copy.deepcopy(baseline)
        result.update({
            "manifest": copy.deepcopy(manifest),
            "snapshots": copy.deepcopy(snapshots),
            "manifest_sha256": document["manifest_sha256"],
            "created_by": document.get("created_by"),
            "created_at": document.get("created_at"),
        })
        return result

    def list_baselines(self) -> list[dict]:
        return [
            self.load_baseline(item["id"])
            for item in self.store.list()
            if item["type"] == "Baseline"
        ]

    def revise_baseline(self, baseline_id: str, changes, actor=None) -> dict:
        baseline = self.store.load(baseline_id)
        if baseline.get("type") != "Baseline":
            raise ValueError(f"object is not a Baseline: {baseline_id}")
        raise ImmutableBaseline("frozen baselines cannot be revised")

    def _approved_evidence(self, target: dict) -> bool:
        try:
            return (
                target.get("status") in {"APPROVED", "BASELINED"}
                and verify_review_signature(target.get("review"), target)
                and target["review"].get("decision") == "APPROVED"
                and self._has_current_machine_report(target)
            )
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            return False

    @staticmethod
    def _link_is_current(link: dict, target: dict) -> bool:
        return (
            link.get("target_revision") == target.get("revision")
            and link.get("target_content_sha256") == target.get("content_sha256")
        )

    def _has_link(self, source: dict, objects: dict, target_type: str, incoming=False) -> bool:
        if not self._approved_evidence(source):
            return False
        if incoming:
            for candidate in objects.values():
                if candidate["type"] != target_type or not self._approved_evidence(candidate):
                    continue
                if any(
                    isinstance(link, dict)
                    and link.get("target_id") == source["id"]
                    and self._link_is_current(link, source)
                    for link in candidate.get("links", [])
                ):
                    return True
            return False
        for link in source.get("links", []):
            if not isinstance(link, dict):
                continue
            target = objects.get(link.get("target_id"))
            if (
                target is not None
                and target["type"] == target_type
                and self._approved_evidence(target)
                and self._link_is_current(link, target)
            ):
                return True
        return False

    def _development_process(
        self, name: str, objects: dict, kind: str, queue_by_id: dict,
    ) -> dict:
        items = sorted(
            (item for item in objects.values() if item["type"] == kind),
            key=lambda item: item["id"],
        )
        gaps = []
        for item in items:
            missing = []
            if kind == "Requirement" and not self._has_link(
                item, objects, "DesignItem", incoming=True
            ):
                missing.append("no downstream DesignItem")
            elif kind == "DesignItem":
                if not self._has_link(item, objects, "Requirement"):
                    missing.append("no Requirement link")
                if not self._has_link(item, objects, "CodeChange", incoming=True):
                    missing.append("no downstream CodeChange")
            elif kind == "CodeChange" and not self._has_link(
                item, objects, "DesignItem"
            ):
                missing.append("no DesignItem link")
            for reason in missing:
                gaps.append({"object_id": item["id"], "reason": reason})
        approved = sum(self._approved_evidence(item) for item in items)
        attention = any(
            item["status"] == "STALE"
            or queue_by_id.get(item["id"], {}).get("priority") in {0, 1, 3}
            for item in items
        )
        if not items:
            status = "MISSING"
        elif attention:
            status = "ATTENTION"
        elif gaps or approved != len(items):
            status = "IN_PROGRESS"
        else:
            status = "READY_FOR_HUMAN_REVIEW"
        return {
            "process": name,
            "work_product_type": kind,
            "status": status,
            "total": len(items),
            "approved": approved,
            "traceability_gaps": gaps,
        }

    @staticmethod
    def _run_sort_key(run: dict, created_sequences: dict) -> tuple[int, str, str]:
        fields = run.get("fields") if isinstance(run.get("fields"), dict) else {}
        timestamp = (
            fields.get("finished_at") or fields.get("started_at")
            or (
                run.get("history", [{}])[0].get("timestamp", "")
                if isinstance(run.get("history"), list) and run.get("history")
                else ""
            )
        )
        return created_sequences.get(run["id"], 0), str(timestamp or ""), run["id"]

    def _test_process(
        self, name: str, level: str, objects: dict, created_sequences: dict,
    ) -> dict:
        cases = sorted(
            (
                item for item in objects.values()
                if item["type"] == "TestCase"
                and isinstance(item.get("fields"), dict)
                and str(item["fields"].get("level", "")).upper() == level
            ),
            key=lambda item: item["id"],
        )
        runs = [
            item for item in objects.values()
            if item["type"] == "TestRun" and isinstance(item.get("fields"), dict)
            and item["fields"].get("execution") in {"EXECUTED", "IMPORTED"}
        ]
        rows = []
        for case in cases:
            linked_runs = [
                run for run in runs
                if any(
                    isinstance(link, dict)
                    and link.get("relation") == "executes"
                    and link.get("target_id") == case["id"]
                    for link in run.get("links", [])
                )
            ]
            latest = max(
                linked_runs, key=lambda run: self._run_sort_key(run, created_sequences)
            ) if linked_runs else None
            checks = self._test_run_checks(latest) if latest is not None else []
            complete = bool(latest is not None) and not any(
                check["status"] != "PASS" and check["severity"] == "blocking"
                for check in checks
            )
            result = latest["fields"].get("result") if latest is not None else "MISSING"
            case_approved = self._approved_evidence(case)
            rows.append({
                "test_case_id": case["id"],
                "level": level,
                "test_case_status": case["status"],
                "test_case_approved": case_approved,
                "latest_test_run_id": latest["id"] if latest is not None else None,
                "result": result,
                "evidence_complete": complete,
                "checks": copy.deepcopy(checks),
            })
        passed = sum(
            row["result"] == "PASS" and row["evidence_complete"] for row in rows
        )
        failed = sum(row["result"] == "FAIL" for row in rows)
        missing = sum(row["latest_test_run_id"] is None for row in rows)
        incomplete = sum(not row["evidence_complete"] for row in rows)
        if not rows:
            status = "MISSING"
        elif any(
            row["result"] == "FAIL"
            or (row["latest_test_run_id"] is not None and not row["evidence_complete"])
            or row["test_case_status"] == "STALE"
            for row in rows
        ):
            status = "ATTENTION"
        elif passed != len(rows) or not all(row["test_case_approved"] for row in rows):
            status = "IN_PROGRESS"
        else:
            status = "READY_FOR_HUMAN_REVIEW"
        return {
            "process": name,
            "level": level,
            "status": status,
            "total": len(rows),
            "passed": passed,
            "failed": failed,
            "missing": missing,
            "incomplete": incomplete,
            "cases": rows,
        }

    def aspice_view(self) -> dict:
        """Return evidence readiness only; this is not an ASPICE certification."""
        workproducts = self._list_with_integrity()
        objects = {item["id"]: item for item in workproducts["objects"]}
        desktop_defects = self._desktop_defects_with_integrity()
        integrity_errors = [
            *copy.deepcopy(workproducts["integrity_errors"]),
            *copy.deepcopy(desktop_defects["integrity_errors"]),
        ]
        queue_by_id = {item["id"]: item for item in self.queue()}
        events = self.store.events()
        created_sequences = {
            event["object_id"]: event["sequence"]
            for event in events if event["action"] == "created"
        }
        processes = {
            "SWE.1": self._development_process(
                "SWE.1", objects, "Requirement", queue_by_id
            ),
            "SWE.2": self._development_process(
                "SWE.2", objects, "DesignItem", queue_by_id
            ),
            "SWE.3": self._development_process(
                "SWE.3", objects, "CodeChange", queue_by_id
            ),
            "SWE.4": self._test_process("SWE.4", "UNIT", objects, created_sequences),
            "SWE.5": self._test_process("SWE.5", "INTEGRATION", objects, created_sequences),
            "SWE.6": self._test_process("SWE.6", "QUALIFICATION", objects, created_sequences),
        }

        baseline_objects = sorted(
            (item for item in objects.values() if item["type"] == "Baseline"),
            key=lambda item: item["id"],
        )
        invalid_baselines = [
            {"id": item["id"], "error": item["details"]["error"]}
            for item in workproducts["integrity_errors"]
            if item["kind"] == "Baseline"
        ]
        for baseline in baseline_objects:
            try:
                self.load_baseline(baseline["id"])
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                invalid_baselines.append({"id": baseline["id"], "error": str(exc)})
        processes["SUP.8"] = {
            "process": "SUP.8",
            "status": (
                "ATTENTION" if invalid_baselines
                else "MISSING" if not baseline_objects
                else "READY_FOR_HUMAN_REVIEW"
            ),
            "total": len(baseline_objects) + len(invalid_baselines),
            "baselines": [item["id"] for item in baseline_objects],
            "invalid": invalid_baselines,
        }

        defects = [item for item in objects.values() if item["type"] == "Defect"]
        defects.extend(desktop_defects["issues"])
        defect_integrity_errors = [
            *copy.deepcopy(desktop_defects["integrity_errors"]),
            *(
                copy.deepcopy(item) for item in workproducts["integrity_errors"]
                if item["kind"] == "Defect"
            ),
        ]
        unresolved = [item for item in defects if self._is_unresolved_defect(item)]
        high_risk = [
            item for item in unresolved
            if self._defect_severity(item) in {"critical", "high"}
        ]
        processes["SUP.9"] = {
            "process": "SUP.9",
            "status": (
                "ATTENTION" if defect_integrity_errors or high_risk
                else "MISSING" if not defects
                else "IN_PROGRESS" if unresolved
                else "READY_FOR_HUMAN_REVIEW"
            ),
            "total": len(defects) + len(defect_integrity_errors),
            "unresolved": len(unresolved),
            "high_risk_unresolved": len(high_risk),
            "defect_ids": sorted(str(item.get("id")) for item in unresolved),
            "integrity_errors": defect_integrity_errors,
        }

        change_events = [
            event for event in events
            if event["action"] in {"revised", "linked", "marked_stale"}
        ]
        stale = [item["id"] for item in objects.values() if item["status"] == "STALE"]
        processes["SUP.10"] = {
            "process": "SUP.10",
            "status": (
                "ATTENTION" if stale or integrity_errors
                else "READY_FOR_HUMAN_REVIEW" if change_events
                else "MISSING"
            ),
            "stale": len(stale),
            "stale_object_ids": sorted(stale),
            "change_events": len(change_events),
            "events": copy.deepcopy(change_events),
            "integrity_errors": copy.deepcopy(integrity_errors),
        }
        return {
            "disclaimer": "证据状态视图，非ASPICE合规认证 / Evidence status view, not an ASPICE compliance certification.",
            "status": "ATTENTION" if integrity_errors else "IN_PROGRESS",
            "integrity_errors": integrity_errors,
            "processes": processes,
        }
