# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Governed work-product lifecycle and versioned traceability.

Machine checks assess documentation structure and evidence consistency only.
They never make a compliance decision.  Approval and rejection are explicit,
attributable human decisions bound to one immutable revision.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import signal
import subprocess
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from yuleosh.desktop import issues, workspace

from .workproduct_store import RevisionConflict, WorkProductStore


KINDS = (
    "Requirement", "DesignItem", "CodeChange", "TestCase", "TestRun",
    "Review", "Defect", "Baseline",
)
DETAILED_KINDS = {"Requirement", "DesignItem", "CodeChange", "TestCase"}
STATUSES = (
    "DRAFT", "MACHINE_CHECKED", "READY_FOR_REVIEW", "APPROVED", "REJECTED",
    "BASELINED", "STALE",
)
REQUIRED_SECTIONS = {
    "Requirement": ("背景与目标", "范围", "功能需求", "接口与数据", "异常与边界", "验收标准", "追溯与依赖"),
    "DesignItem": ("设计目标", "上下文", "架构设计", "接口设计", "数据设计", "异常与边界", "验证方案", "追溯与依赖"),
    "CodeChange": ("变更目标", "影响范围", "实现说明", "接口变化", "异常与边界", "验证方案", "回滚方案", "追溯与依赖"),
    "TestCase": ("测试目标", "前置条件", "测试数据", "测试步骤", "预期结果", "异常与边界", "追溯与依赖"),
}
TRACE_EDGES = {
    "Requirement": {"DesignItem", "TestCase"},
    "DesignItem": {"CodeChange", "TestCase"},
    "CodeChange": {"TestCase", "TestRun", "Defect"},
    "TestCase": {"TestRun", "Defect"},
    "TestRun": {"Defect"},
    "Defect": {"CodeChange", "TestCase"},
    "Review": set(),
    "Baseline": set(),
}
CHECKER_VERSION = "substantive-markdown-v1"
EXCEPTION_CATEGORIES = (
    "EVIDENCE_INTEGRITY", "STALE", "TEST_FAILED", "CHECK_FAILED",
    "REJECTED", "TRACE_DRIFT", "MISSING_TRACE", "REVIEW_PENDING",
)
MIN_SUBSTANTIVE_CHARACTERS = 1200
_PLACEHOLDER = re.compile(r"(?:^|\n)\s*(?:TBD|TODO|FIXME|待补充|待定|lorem ipsum|xxx)\s*(?:\n|$)", re.IGNORECASE)
_FORGED_APPROVAL = re.compile(r"(?:AI|模型|系统)?\s*(?:已|予以)(?:审批|批准|放行)|\bAPPROVED\b", re.IGNORECASE)
_PASS_CLAIM = re.compile(r"\bPASS(?:ED)?\b|测试(?:已)?通过|执行成功", re.IGNORECASE)
_AI_ACTOR = re.compile(r"(?:^|[-_\s])(?:ai|assistant|llm|bot|machine)(?:$|[-_\s])|人工智能|模型", re.IGNORECASE)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _entry(object_id: str, revision: int) -> dict[str, Any]:
    return {"id": object_id, "revision": int(revision)}


def _entry_id(value: str | dict[str, Any]) -> str:
    return value if isinstance(value, str) else str(value["id"])


def _entry_revision(value: str | dict[str, Any]) -> int | None:
    return None if isinstance(value, str) else int(value["revision"])


class WorkProductService:
    def __init__(self, project_id: str):
        self.project_id = project_id
        self.store = WorkProductStore(project_id)

    def get(self, object_id: str, revision: int | None = None) -> dict[str, Any]:
        return self.store.get(object_id, revision)

    def list(self, kind: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        return self.store.list(kind, status)

    def create(
        self, kind: str, title: str, content: str = "", actor: str = "local",
        object_id: str | None = None, metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if kind not in KINDS:
            raise ValueError(f"Unsupported work-product kind: {kind}")
        return self.store.create(kind, title, content, actor, object_id, metadata)

    @staticmethod
    def inspect_content(kind: str, content: str) -> dict[str, Any]:
        """Return deterministic documentation findings; never an approval."""
        issues: list[dict[str, str]] = []
        if kind not in KINDS:
            raise ValueError(f"Unsupported work-product kind: {kind}")
        if kind in DETAILED_KINDS:
            substantive_length = len(re.sub(r"\s+", "", content))
            if substantive_length < MIN_SUBSTANTIVE_CHARACTERS:
                issues.append({
                    "code": "CONTENT_TOO_SHORT",
                    "message": f"详实正文至少 {MIN_SUBSTANTIVE_CHARACTERS} 个非空白字符，当前 {substantive_length}。",
                })
            for section in REQUIRED_SECTIONS[kind]:
                if not re.search(rf"^##+\s+{re.escape(section)}(?:\s|$)", content, re.MULTILINE):
                    issues.append({"code": "MISSING_SECTION", "message": f"缺少章节：{section}"})
            if _PLACEHOLDER.search(content):
                issues.append({"code": "PLACEHOLDER_CONTENT", "message": "正文仍含 TBD、TODO 或待补充等占位内容。"})
        if kind == "TestCase":
            steps = re.findall(r"(?m)^\d+[.、]\s*步骤", content)
            actions = re.findall(r"(?m)^动作[：:]\s*\S+", content)
            expectations = re.findall(r"(?m)^预期[：:]\s*\S+", content)
            if len(steps) < 3 or len(actions) < 3 or len(expectations) < 3:
                issues.append({
                    "code": "TEST_STEPS_INCOMPLETE",
                    "message": "至少提供 3 个编号步骤，每步包含明确动作和预期校验。",
                })
        if _FORGED_APPROVAL.search(content):
            issues.append({"code": "FORGED_APPROVAL_CLAIM", "message": "候选文档不得宣称已批准或放行。"})
        expected_section = False
        for line in content.splitlines():
            if re.match(r"^##+\s+", line):
                expected_section = "预期结果" in line
            if _PASS_CLAIM.search(line) and not (expected_section or "预期" in line):
                issues.append({
                    "code": "UNSUBSTANTIATED_EXECUTION_CLAIM",
                    "message": "正文中的 PASS/测试通过叙述不能替代真实 TestRun 执行证据。",
                })
                break
        return {
            "ok": not issues,
            "issues": issues,
            "checker_version": CHECKER_VERSION,
            "checked_at": _now(),
            "content_sha256": _sha256(content),
            "substantive_characters": len(re.sub(r"\s+", "", content)),
            "judgment": "MACHINE_FINDINGS_ONLY",
        }

    def machine_check(self, object_id: str, expected_revision: int,
                      actor: str = "local") -> dict[str, Any]:
        current = self.store.get(object_id)
        if current["status"] not in {"DRAFT", "REJECTED", "STALE", "MACHINE_CHECKED"}:
            raise ValueError(f"Cannot machine-check status {current['status']}")
        result = self.inspect_content(current["kind"], current["content"])
        result["valid"] = True
        return self.store.revise(
            object_id, expected_revision,
            {"machine_check": result, "status": "MACHINE_CHECKED" if result["ok"] else "DRAFT"},
            actor=actor, action="machine_checked" if result["ok"] else "machine_check_failed",
            details={"issue_count": len(result["issues"])},
        )

    def submit(self, object_id: str, expected_revision: int,
               actor: str = "local") -> dict[str, Any]:
        current = self.store.get(object_id)
        check = current.get("machine_check") or {}
        if check and check.get("content_sha256") != current["content_sha256"]:
            raise ValueError("Machine check does not match current content")
        if current["status"] != "MACHINE_CHECKED":
            raise ValueError("A passing machine check is required before review submission")
        if not check.get("ok") or not check.get("valid"):
            raise ValueError("A valid passing machine check is required")
        problems = self.execution_evidence_problems(current)
        if problems:
            raise ValueError("Execution evidence is incomplete: " + "; ".join(problems))
        return self.store.revise(
            object_id, expected_revision, {"status": "READY_FOR_REVIEW"},
            actor=actor, action="submitted_for_review",
            validator=self._evidence_validator(object_id),
        )

    def review(
        self, object_id: str, expected_revision: int, decision: str, comment: str,
        actor: str, role: str,
    ) -> dict[str, Any]:
        if not actor or _AI_ACTOR.search(actor):
            raise PermissionError("Review decisions require an attributable human reviewer")
        if role not in {"admin", "reviewer", "quality_manager"}:
            raise PermissionError("Review decisions require admin, reviewer, or quality_manager")
        decision = decision.upper()
        if decision not in {"APPROVED", "REJECTED"}:
            raise ValueError("Decision must be APPROVED or REJECTED")
        if not isinstance(comment, str) or not comment.strip():
            raise ValueError("A review comment is required")
        current = self.store.get(object_id)
        if current["revision"] != expected_revision:
            raise RevisionConflict(
                f"{object_id}: expected revision {expected_revision}, current is {current['revision']}"
            )
        if current["status"] != "READY_FOR_REVIEW":
            raise ValueError(f"Cannot review status {current['status']}")
        check = current.get("machine_check") or {}
        if not check.get("ok") or check.get("content_sha256") != current["content_sha256"]:
            raise ValueError("Current content has no valid passing machine check")
        problems = self.execution_evidence_problems(current)
        if problems:
            raise ValueError("Execution evidence is incomplete: " + "; ".join(problems))
        record = {
            "decision": decision,
            "comment": comment.strip(),
            "actor": actor,
            "role": role,
            "decided_at": _now(),
            "reviewed_revision": current["revision"],
            "content_sha256": current["content_sha256"],
            "valid": True,
            "judgment_owner": "HUMAN",
        }
        record["decision_sha256"] = _sha256(json.dumps(record, ensure_ascii=False, sort_keys=True))
        return self.store.revise(
            object_id, expected_revision,
            {"status": decision, "review_decision": record},
            actor=actor, action="approved" if decision == "APPROVED" else "rejected",
            details={"comment": comment.strip(), "role": role},
            validator=self._evidence_validator(object_id),
        )

    @staticmethod
    def _invalidated_decision(current: dict[str, Any], new_revision: int) -> dict[str, Any] | None:
        decision = current.get("review_decision")
        if not decision:
            return None
        changed = copy.deepcopy(decision)
        changed["valid"] = False
        changed["invalidated_by_revision"] = new_revision
        return changed

    @staticmethod
    def _invalidated_check(current: dict[str, Any], new_revision: int) -> dict[str, Any] | None:
        check = current.get("machine_check")
        if not check:
            return None
        changed = copy.deepcopy(check)
        changed["valid"] = False
        changed["invalidated_by_revision"] = new_revision
        return changed

    def revise(
        self, object_id: str, expected_revision: int, content: str | None = None,
        title: str | None = None, metadata: dict[str, Any] | None = None,
        actor: str = "local", ai_provenance: dict[str, Any] | None = None,
        action: str = "revised",
    ) -> dict[str, Any]:
        current = self.store.get(object_id)
        if current["kind"] == "Baseline":
            raise ValueError("A frozen baseline cannot be revised")
        updates: dict[str, Any] = {}
        if content is not None:
            updates["content"] = content
        if title is not None:
            if not title.strip():
                raise ValueError("title is required")
            updates["title"] = title.strip()
        if metadata is not None:
            updates["metadata"] = metadata
        if ai_provenance is not None:
            updates["ai_provenance"] = ai_provenance
        if not updates:
            raise ValueError("No changes supplied")
        new_revision = current["revision"] + 1
        updates["status"] = "STALE" if current["status"] in {"APPROVED", "BASELINED", "STALE"} else "DRAFT"
        if updates["status"] == "STALE":
            updates["stale_reasons"] = (current.get("stale_reasons") or []) + [{
                "source_id": object_id, "source_revision": new_revision,
                "path": [object_id], "detected_at": _now(),
                "reason": "OWN_CONTENT_OR_METADATA_CHANGED",
            }]
        updates["review_decision"] = self._invalidated_decision(current, new_revision)
        updates["machine_check"] = self._invalidated_check(current, new_revision)
        operations = [{
            "id": object_id, "expected_revision": expected_revision, "updates": updates,
            "actor": actor, "action": action,
            "details": {"content_changed": content is not None and content != current["content"]},
        }]
        operations.extend(self._stale_descendant_operations(object_id, new_revision, actor))
        return self.store.update_many(operations)[0]

    def _stale_descendant_operations(self, source_id: str, source_revision: int,
                                     actor: str) -> list[dict[str, Any]]:
        operations = []
        for descendant in self.impact(source_id)["descendants"]:
            current = self.store.get(descendant["id"])
            if current["status"] not in {"APPROVED", "BASELINED", "STALE"}:
                continue
            reason = {
                "source_id": source_id,
                "source_revision": source_revision,
                "path": descendant["path"],
                "detected_at": _now(),
                "reason": "UPSTREAM_REVISION_CHANGED",
            }
            new_revision = current["revision"] + 1
            operations.append({
                "id": current["id"], "expected_revision": current["revision"],
                "updates": {
                    "status": "STALE",
                    "stale_reasons": (current.get("stale_reasons") or []) + [reason],
                    "review_decision": self._invalidated_decision(current, new_revision),
                },
                "actor": actor, "action": "marked_stale", "details": reason,
            })
        return operations

    @staticmethod
    def _edge_allowed(source: dict[str, Any], target: dict[str, Any]) -> bool:
        if target["kind"] == "Review" and source["kind"] not in {"Review", "Baseline"}:
            return True
        return target["kind"] in TRACE_EDGES.get(source["kind"], set())

    def _creates_cycle(self, source_id: str, target_id: str) -> bool:
        seen = set()
        queue = deque([target_id])
        while queue:
            current_id = queue.popleft()
            if current_id == source_id:
                return True
            if current_id in seen:
                continue
            seen.add(current_id)
            current = self.store.get(current_id)
            queue.extend(_entry_id(item) for item in current["links"]["downstream"])
        return False

    def link(self, source_id: str, target_id: str, actor: str = "local") -> tuple[dict[str, Any], dict[str, Any]]:
        if source_id == target_id:
            raise ValueError("Self-links are not allowed")
        source = self.store.get(source_id)
        target = self.store.get(target_id)
        if not self._edge_allowed(source, target):
            raise ValueError(f"Trace edge {source['kind']} -> {target['kind']} is not allowed")
        if target_id in {_entry_id(item) for item in source["links"]["downstream"]}:
            raise ValueError("Objects are already linked")
        if source["kind"] == "TestCase" and target["kind"] == "TestRun" and target.get("execution"):
            binding_problems = self._run_binding_problems(source, target)
            if binding_problems:
                raise ValueError("; ".join(binding_problems))
        if self._creates_cycle(source_id, target_id):
            raise ValueError("Trace link would create a cycle")
        source_revision = source["revision"] + 1
        target_revision = target["revision"] + 1
        source_updates = {
            "links": {
                "upstream": copy.deepcopy(source["links"]["upstream"]),
                "downstream": source["links"]["downstream"] + [_entry(target_id, target_revision)],
            }
        }
        target_updates = {
            "links": {
                "upstream": target["links"]["upstream"] + [_entry(source_id, source_revision)],
                "downstream": copy.deepcopy(target["links"]["downstream"]),
            }
        }
        for current, updates in ((source, source_updates), (target, target_updates)):
            if current["status"] in {"APPROVED", "BASELINED"}:
                updates["status"] = "STALE"
                updates["review_decision"] = self._invalidated_decision(current, current["revision"] + 1)
        linked = self.store.update_many([
            {"id": source_id, "expected_revision": source["revision"], "updates": source_updates,
             "actor": actor, "action": "trace_linked", "details": {"target_id": target_id}},
            {"id": target_id, "expected_revision": target["revision"], "updates": target_updates,
             "actor": actor, "action": "trace_linked", "details": {"source_id": source_id}},
        ])
        return linked[0], linked[1]

    def unlink(self, source_id: str, target_id: str, actor: str = "local") -> tuple[dict[str, Any], dict[str, Any]]:
        source = self.store.get(source_id)
        target = self.store.get(target_id)
        if target_id not in {_entry_id(item) for item in source["links"]["downstream"]}:
            raise ValueError("Objects are not linked")
        source_updates = {"links": {
            "upstream": copy.deepcopy(source["links"]["upstream"]),
            "downstream": [item for item in source["links"]["downstream"] if _entry_id(item) != target_id],
        }}
        target_updates = {"links": {
            "upstream": [item for item in target["links"]["upstream"] if _entry_id(item) != source_id],
            "downstream": copy.deepcopy(target["links"]["downstream"]),
        }}
        for current, updates, other_id in (
            (source, source_updates, target_id), (target, target_updates, source_id),
        ):
            if current["status"] in {"APPROVED", "BASELINED"}:
                new_revision = current["revision"] + 1
                updates["status"] = "STALE"
                updates["review_decision"] = self._invalidated_decision(current, new_revision)
                updates["stale_reasons"] = (current.get("stale_reasons") or []) + [{
                    "source_id": other_id, "source_revision": new_revision,
                    "path": [other_id, current["id"]], "detected_at": _now(),
                    "reason": "TRACE_LINK_REMOVED",
                }]
        result = self.store.update_many([
            {"id": source_id, "expected_revision": source["revision"], "updates": source_updates,
             "actor": actor, "action": "trace_unlinked", "details": {"target_id": target_id}},
            {"id": target_id, "expected_revision": target["revision"], "updates": target_updates,
             "actor": actor, "action": "trace_unlinked", "details": {"source_id": source_id}},
        ])
        return result[0], result[1]

    def _trace_side(self, values: list[str | dict[str, Any]]) -> list[dict[str, Any]]:
        result = []
        for value in values:
            object_id = _entry_id(value)
            linked_revision = _entry_revision(value)
            current = self.store.get(object_id)
            result.append({
                "id": object_id, "kind": current["kind"], "title": current["title"],
                "status": current["status"], "linked_revision": linked_revision,
                "current_revision": current["revision"],
                "is_current": linked_revision == current["revision"],
            })
        return result

    def trace(self, object_id: str) -> dict[str, Any]:
        current = self.store.get(object_id)
        return {
            "object_id": object_id,
            "revision": current["revision"],
            "upstream": self._trace_side(current["links"]["upstream"]),
            "downstream": self._trace_side(current["links"]["downstream"]),
        }

    def impact(self, object_id: str) -> dict[str, Any]:
        root = self.store.get(object_id)
        descendants = []
        seen = {object_id}
        queue = deque([(object_id, [object_id])])
        while queue:
            current_id, path = queue.popleft()
            current = self.store.get(current_id)
            for value in current["links"]["downstream"]:
                child_id = _entry_id(value)
                if child_id in seen:
                    continue
                seen.add(child_id)
                child = self.store.get(child_id)
                child_path = path + [child_id]
                descendants.append({
                    "id": child_id, "kind": child["kind"], "title": child["title"],
                    "status": child["status"], "revision": child["revision"],
                    "depth": len(child_path) - 1, "path": child_path,
                })
                queue.append((child_id, child_path))
        return {"object_id": object_id, "revision": root["revision"], "descendants": descendants}

    @staticmethod
    def _test_case_definition_sha256(case: dict[str, Any]) -> str:
        definition = {
            "id": case["id"], "title": case["title"],
            "content_sha256": case["content_sha256"], "metadata": case.get("metadata") or {},
        }
        return _sha256(json.dumps(definition, ensure_ascii=False, sort_keys=True, separators=(",", ":")))

    @classmethod
    def _run_binding_problems(cls, case: dict[str, Any], run: dict[str, Any]) -> list[str]:
        execution = run.get("execution") or {}
        expected_id = case["id"]
        actual_id = execution.get("test_case_id") or run.get("metadata", {}).get("test_case_id")
        if actual_id != expected_id:
            return [f"{run['id']} belongs to test case {actual_id}, not {expected_id}"]
        problems = []
        if execution.get("test_case_content_sha256") != case["content_sha256"]:
            problems.append(f"{run['id']} test case definition content is outdated")
        if execution.get("test_case_definition_sha256") != cls._test_case_definition_sha256(case):
            problems.append(f"{run['id']} test case definition is outdated")
        return problems

    @staticmethod
    def _file_sha256(path: Path) -> tuple[str, int]:
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
        return digest.hexdigest(), size

    def execution_file(self, run: dict[str, Any], kind: str) -> Path:
        filenames = {"stdout": "stdout.bin", "stderr": "stderr.bin", "execution": "execution.json"}
        if kind not in filenames or run.get("kind") != "TestRun" or not run.get("execution"):
            raise ValueError("Unknown execution evidence file")
        execution = run["execution"]
        expected_directory = f"executions/{run['id']}"
        if execution.get("directory") != expected_directory:
            raise ValueError("Invalid execution evidence directory")
        path = (self.store.root / expected_directory / filenames[kind]).resolve()
        if path.parent != (self.store.root / expected_directory).resolve():
            raise ValueError("Execution evidence escapes its directory")
        return path

    def execute_test_run(
        self, test_case_id: str, argv: list[str], actor: str = "local",
        timeout_s: float = 30.0, object_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute argv without a shell and persist exact output bytes."""
        case = self.store.get(test_case_id)
        if case["kind"] != "TestCase":
            raise ValueError("TestRun must be attached to a TestCase")
        if not isinstance(argv, list) or not argv or not all(
            isinstance(argument, str) and argument and "\x00" not in argument for argument in argv
        ):
            raise ValueError("argv must be a non-empty list of non-empty strings")
        if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or not 0 < timeout_s <= 3600:
            raise ValueError("timeout_s must be between 0 and 3600")
        run = self.create(
            "TestRun", f"执行：{case['title']}", "", actor=actor, object_id=object_id,
            metadata={"test_case_id": test_case_id, "argv": list(argv)},
        )
        relative_directory = f"executions/{run['id']}"
        evidence_dir = self.store.root / relative_directory
        evidence_dir.mkdir(parents=True, exist_ok=False)
        stdout_path = evidence_dir / "stdout.bin"
        stderr_path = evidence_dir / "stderr.bin"
        started_at = _now()
        started = time.monotonic()
        timed_out = False
        error = ""
        exit_code: int | None = None
        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            try:
                process = subprocess.Popen(
                    argv, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                    shell=False, cwd=workspace._project_dir(self.project_id),
                    start_new_session=True,
                )
            except (OSError, ValueError) as exc:
                status = "ERROR"
                error = f"{type(exc).__name__}: {exc}"
            else:
                try:
                    exit_code = process.wait(timeout=float(timeout_s))
                    status = "PASS" if exit_code == 0 else "FAIL"
                except subprocess.TimeoutExpired:
                    timed_out = True
                    status = "TIMEOUT"
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    exit_code = process.wait()
        finished_at = _now()
        stdout_sha256, stdout_size = self._file_sha256(stdout_path)
        stderr_sha256, stderr_size = self._file_sha256(stderr_path)
        execution = {
            "run_id": run["id"], "test_case_id": test_case_id,
            "test_case_content_sha256": case["content_sha256"],
            "test_case_definition_sha256": self._test_case_definition_sha256(case),
            "argv": list(argv), "shell": False,
            "cwd": str(workspace._project_dir(self.project_id)),
            "started_at": started_at, "finished_at": finished_at,
            "duration_ms": round((time.monotonic() - started) * 1000, 3),
            "timeout_s": float(timeout_s), "timed_out": timed_out,
            "exit_code": exit_code, "status": status, "error": error,
            "directory": relative_directory,
            "stdout_file": "stdout.bin", "stderr_file": "stderr.bin",
            "stdout_sha256": stdout_sha256, "stderr_sha256": stderr_sha256,
            "stdout_size": stdout_size, "stderr_size": stderr_size,
            "runner": "argv-process-group-v1",
        }
        execution_path = evidence_dir / "execution.json"
        self.store._atomic_write(execution_path, execution)
        execution_json_sha256, execution_json_size = self._file_sha256(execution_path)
        execution["execution_json_sha256"] = execution_json_sha256
        execution["execution_json_size"] = execution_json_size
        executed = self.store.revise(
            run["id"], run["revision"],
            {
                "execution": execution,
                "content": json.dumps(
                    {"argv": argv, "status": status, "exit_code": exit_code},
                    ensure_ascii=False, indent=2,
                ),
            },
            actor=actor, action="test_executed",
            details={"status": status, "exit_code": exit_code, "timed_out": timed_out},
        )
        self.link(test_case_id, executed["id"], actor=actor)
        return self.store.get(run["id"])

    def verify_execution(self, run: dict[str, Any]) -> list[str]:
        execution = run.get("execution")
        if not execution:
            return [f"{run['id']} has not been executed"]
        problems = []
        status = execution.get("status")
        exit_code = execution.get("exit_code")
        if status not in {"PASS", "FAIL", "TIMEOUT", "ERROR"}:
            problems.append(f"{run['id']} has unknown execution status {status!r}")
        if status == "PASS" and (exit_code != 0 or execution.get("timed_out")):
            problems.append(f"{run['id']} PASS contradicts its exit code or timeout")
        if status == "FAIL" and exit_code == 0:
            problems.append(f"{run['id']} FAIL contradicts zero exit code")
        if status == "TIMEOUT" and not execution.get("timed_out"):
            problems.append(f"{run['id']} TIMEOUT lacks timeout evidence")
        for stream in ("stdout", "stderr"):
            try:
                path = self.execution_file(run, stream)
                digest, size = self._file_sha256(path)
            except (OSError, ValueError) as exc:
                problems.append(f"{run['id']} {stream} unreadable: {exc}")
                continue
            if digest != execution.get(f"{stream}_sha256"):
                problems.append(f"{run['id']} {stream}_sha256 mismatch")
            if size != execution.get(f"{stream}_size"):
                problems.append(f"{run['id']} {stream}_size mismatch")
        try:
            execution_path = self.execution_file(run, "execution")
            execution_bytes = execution_path.read_bytes()
            actual_execution_sha = hashlib.sha256(execution_bytes).hexdigest()
            if actual_execution_sha != execution.get("execution_json_sha256"):
                problems.append(f"{run['id']} execution_json_sha256 mismatch")
            if len(execution_bytes) != execution.get("execution_json_size"):
                problems.append(f"{run['id']} execution_json_size mismatch")
            document = json.loads(execution_bytes.decode("utf-8"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            problems.append(f"{run['id']} execution.json unreadable: {exc}")
        else:
            governed_document = {
                key: value for key, value in execution.items()
                if key not in {"execution_json_sha256", "execution_json_size"}
            }
            if document != governed_document:
                problems.append(f"{run['id']} execution.json does not match the governed revision")
        return problems

    def execution_evidence_problems(self, record: dict[str, Any],
                                    _unlocked: bool = False) -> list[str]:
        """Recheck linked real runs before submission/approval."""
        problems = []
        for value in record.get("links", {}).get("downstream", []):
            object_id = _entry_id(value)
            linked = self.store._get_unlocked(object_id, None) if _unlocked else self.store.get(object_id)
            if linked["kind"] != "TestRun":
                continue
            linked_revision = _entry_revision(value)
            if linked_revision != linked["revision"]:
                problems.append(f"{linked['id']} link targets an outdated execution revision")
            if record["kind"] == "TestCase":
                problems.extend(self._run_binding_problems(record, linked))
            problems.extend(self.verify_execution(linked))
            execution = linked.get("execution") or {}
            if execution.get("status") not in {"PASS", "FAIL"}:
                problems.append(f"{linked['id']} has no completed execution result")
        return problems

    def _evidence_validator(self, object_id: str):
        def validate() -> None:
            current = self.store._get_unlocked(object_id, None)
            problems = self.execution_evidence_problems(current, _unlocked=True)
            if problems:
                raise ValueError("Execution evidence is incomplete: " + "; ".join(problems))
        return validate

    @staticmethod
    def _queue_item(record: dict[str, Any], category: str, message: str,
                    remediation: str) -> dict[str, Any]:
        return {
            "category": category,
            "priority": EXCEPTION_CATEGORIES.index(category) + 1,
            "object_id": record["id"],
            "kind": record["kind"],
            "title": record["title"],
            "revision": record["revision"],
            "message": message,
            "remediation": remediation,
        }

    def exception_queue(self) -> list[dict[str, Any]]:
        """Return actionable findings, ordered by risk rather than document order."""
        try:
            records = self.store.list()
        except ValueError as exc:
            return [{
                "category": "EVIDENCE_INTEGRITY", "priority": 1,
                "object_id": "PROJECT", "kind": "Project", "title": self.project_id,
                "revision": 0, "message": str(exc),
                "remediation": "停止审批并恢复或重新核验损坏的存储记录。",
            }]
        queue: list[dict[str, Any]] = []
        required_upstream = {"DesignItem", "CodeChange", "TestCase", "TestRun", "Review", "Defect"}
        for record in records:
            if record["status"] == "STALE":
                queue.append(self._queue_item(
                    record, "STALE", "当前或上游修订已变化，既有批准不再有效。",
                    "查看影响分析，重新机器校验并由人类重新评审。",
                ))
            if record["kind"] in required_upstream and not record["links"]["upstream"]:
                queue.append(self._queue_item(
                    record, "MISSING_TRACE", "缺少必需的上游追溯关系。",
                    "连接合法上游工作产品并确认链接版本。",
                ))
            trace = self.trace(record["id"])
            if any(not item["is_current"] for side in ("upstream", "downstream") for item in trace[side]):
                queue.append(self._queue_item(
                    record, "TRACE_DRIFT", "追溯链接指向的修订已不是当前修订。",
                    "打开追溯视图，确认影响后重新建立当前版本链接。",
                ))
            if record["kind"] in DETAILED_KINDS:
                check = record.get("machine_check") or {}
                if not check.get("ok") or not check.get("valid") or check.get("content_sha256") != record["content_sha256"]:
                    queue.append(self._queue_item(
                        record, "CHECK_FAILED", "详实度校验未通过或已不适用于当前内容。",
                        "处理全部机器发现后重新校验；机器结果不代表人工批准。",
                    ))
            if record["status"] == "REJECTED":
                queue.append(self._queue_item(
                    record, "REJECTED", "人类评审已退回当前候选。",
                    "根据评审意见修订并重新进入校验与评审。",
                ))
            if record["status"] == "READY_FOR_REVIEW":
                queue.append(self._queue_item(
                    record, "REVIEW_PENDING", "候选修订正在等待人类评审。",
                    "由具备权限的人类评审者给出批准或退回意见。",
                ))
            if record["kind"] == "TestRun":
                execution = record.get("execution") or {}
                if execution.get("status") != "PASS":
                    queue.append(self._queue_item(
                        record, "TEST_FAILED", f"真实执行状态为 {execution.get('status', 'NOT_RUN')}。",
                        "查看原始 stdout/stderr，修复后创建新的真实 TestRun。",
                    ))
                problems = self.verify_execution(record)
                if problems:
                    queue.append(self._queue_item(
                        record, "EVIDENCE_INTEGRITY", "; ".join(problems),
                        "停止引用该证据，保留原始记录并重新执行测试。",
                    ))
        return sorted(queue, key=lambda item: (item["priority"], item["object_id"], item["category"]))

    def create_baseline(
        self, name: str, object_ids: list[str] | None = None, actor: str = "local",
        role: str = "admin", comment: str = "",
    ) -> dict[str, Any]:
        if role not in {"admin", "quality_manager"}:
            raise PermissionError("Baselines require admin or quality_manager")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Baseline name is required")
        if object_ids is None:
            object_ids = [record["id"] for record in self.store.list(status="APPROVED")]
        if not object_ids:
            raise ValueError("A baseline requires at least one APPROVED work product")
        if len(set(object_ids)) != len(object_ids):
            raise ValueError("Baseline object_ids must be unique")
        members = []
        records = []
        for object_id in object_ids:
            record = self.store.get(object_id)
            if record["status"] != "APPROVED":
                raise ValueError(f"{object_id} must be APPROVED before baselining")
            decision = record.get("review_decision") or {}
            check = record.get("machine_check") or {}
            if not decision.get("valid") or decision.get("content_sha256") != record["content_sha256"]:
                raise ValueError(f"{object_id} has no valid human approval for current content")
            if not check.get("ok") or not check.get("valid") or check.get("content_sha256") != record["content_sha256"]:
                raise ValueError(f"{object_id} has no valid machine check for current content")
            problems = self.execution_evidence_problems(record)
            if problems:
                raise ValueError(f"{object_id} execution evidence is invalid: {'; '.join(problems)}")
            records.append(record)
            members.append({
                "id": record["id"], "revision": record["revision"],
                "record_sha256": record["record_sha256"],
                "content_sha256": record["content_sha256"],
            })
        metadata = {
            "name": name.strip(), "members": members, "created_by": actor,
            "role": role, "comment": comment.strip() or "人工确认冻结该批准快照",
            "frozen_at": _now(), "judgment_owner": "HUMAN",
        }
        baseline = self.create(
            "Baseline", f"基线：{name.strip()}",
            json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True),
            actor=actor, metadata=metadata,
        )
        operations = [{
            "id": baseline["id"], "expected_revision": baseline["revision"],
            "updates": {"status": "BASELINED", "baseline_id": baseline["id"]},
            "actor": actor, "action": "baseline_frozen",
            "details": {"name": name.strip(), "member_count": len(members)},
        }]
        operations.extend({
            "id": record["id"], "expected_revision": record["revision"],
            "updates": {"status": "BASELINED", "baseline_id": baseline["id"]},
            "actor": actor, "action": "baselined", "details": {"baseline_id": baseline["id"]},
        } for record in records)
        self.store.update_many(operations)
        return self.store.get(baseline["id"])

    def get_baseline(self, baseline_id: str) -> dict[str, Any]:
        baseline = self.store.get(baseline_id)
        if baseline["kind"] != "Baseline" or baseline["status"] != "BASELINED":
            raise ValueError("Not an active frozen baseline")
        members = []
        problems = []
        for reference in baseline["metadata"]["members"]:
            member = self.store.get(reference["id"], reference["revision"])
            if member["record_sha256"] != reference["record_sha256"]:
                problems.append(f"{reference['id']} revision digest mismatch")
            members.append(member)
        return {
            "baseline": baseline, "members": members,
            "verification": {"ok": not problems, "problems": problems},
        }

    def baseline_diff(self, from_id: str, to_id: str) -> dict[str, Any]:
        source = self.get_baseline(from_id)
        target = self.get_baseline(to_id)
        source_members = {member["id"]: member for member in source["members"]}
        target_members = {member["id"]: member for member in target["members"]}
        changed = []
        unchanged = []
        for object_id in sorted(source_members.keys() & target_members.keys()):
            before = source_members[object_id]
            after = target_members[object_id]
            item = {
                "id": object_id, "from_revision": before["revision"],
                "to_revision": after["revision"],
                "content_changed": before["content_sha256"] != after["content_sha256"],
            }
            if before["record_sha256"] == after["record_sha256"]:
                unchanged.append(item)
            else:
                changed.append(item)
        return {
            "from": from_id, "to": to_id,
            "added": sorted(target_members.keys() - source_members.keys()),
            "removed": sorted(source_members.keys() - target_members.keys()),
            "changed": changed, "unchanged": unchanged,
        }

    def create_defect(
        self, source_id: str, title: str, description: str,
        severity: str = "medium", actor: str = "local",
    ) -> dict[str, Any]:
        source = self.store.get(source_id)
        issue = issues.create_issue(self.project_id, {
            "title": title, "description": description, "severity": severity,
            "reported_by": actor,
        })
        defect = self.create(
            "Defect", title, description, actor=actor,
            metadata={
                "issue_id": issue["id"], "issue_status": issue["status"],
                "source_id": source_id, "severity": issue["severity"],
            },
        )
        if not self._edge_allowed(source, defect):
            raise ValueError(f"Defect cannot be linked to {source['kind']}")
        self.link(source_id, defect["id"], actor=actor)
        return self.store.get(defect["id"])

    def transition_defect(
        self, defect_id: str, status: str, actor: str = "local",
        role: str = "developer", **fields: Any,
    ) -> dict[str, Any]:
        defect = self.store.get(defect_id)
        if defect["kind"] != "Defect":
            raise ValueError("Not a defect")
        body = dict(fields)
        body.update({
            "status": status, "actor_id": actor, "signer_role": role,
            "verified_by": fields.get("verified_by", actor),
        })
        issue = issues.transition(self.project_id, defect["metadata"]["issue_id"], body)
        metadata = copy.deepcopy(defect["metadata"])
        metadata["issue_status"] = issue["status"]
        for key in ("root_cause", "resolution", "verification"):
            metadata[key] = issue.get(key, "")
        self.store.revise(
            defect_id, defect["revision"], {"metadata": metadata}, actor=actor,
            action="defect_transitioned", details={"status": issue["status"], "issue_id": issue["id"]},
        )
        return self.store.get(defect_id)

    def aspice_view(self, records: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Map evidence to ASPICE areas without claiming process certification."""
        if records is None:
            records = self.store.list()
        mapping = {
            "SWE.1": {"Requirement"}, "SWE.2": {"DesignItem"}, "SWE.3": {"CodeChange"},
            "SWE.4": {"TestCase", "TestRun"}, "SWE.5": {"TestCase", "TestRun"},
            "SWE.6": {"TestCase", "TestRun"}, "SUP.8": {"Baseline"}, "SUP.9": {"Defect"},
        }
        areas = []
        for area_id in ("SWE.1", "SWE.2", "SWE.3", "SWE.4", "SWE.5", "SWE.6", "SUP.8", "SUP.9", "SUP.10"):
            if area_id == "SUP.10":
                selected = [record for record in records if record["status"] == "STALE" or record.get("stale_reasons")]
            else:
                selected = [record for record in records if record["kind"] in mapping[area_id]]
            covered = 0
            for record in selected:
                if record["status"] in {"APPROVED", "BASELINED"}:
                    covered += 1
                elif record["kind"] == "TestRun" and (record.get("execution") or {}).get("status") == "PASS" and not self.verify_execution(record):
                    covered += 1
                elif record["kind"] == "Defect" and record["metadata"].get("issue_status") == "closed":
                    covered += 1
            gaps = []
            if area_id not in {"SUP.9", "SUP.10"} and not selected:
                gaps.append("尚无该过程域的工作产品证据")
            if area_id not in {"SUP.9", "SUP.10"} and covered < len(selected):
                gaps.append("部分证据尚未人工批准、基线化或形成完整真实执行记录")
            areas.append({
                "id": area_id, "total": len(selected), "approved_or_baselined": covered,
                "evidence_ids": [record["id"] for record in selected], "gaps": gaps,
            })
        return {
            "assessment": "EVIDENCE_MAP_ONLY", "certification": False, "compliant": None,
            "disclaimer": "此视图仅映射证据与缺口，最终 ASPICE 合规性必须由具备职责的人员进行人工判断。",
            "process_areas": areas,
        }
