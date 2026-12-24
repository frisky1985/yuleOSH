# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Governed engineering work-product lifecycle and real evidence execution."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import platform
import re
import signal
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from yuleosh.desktop import signature as signing
from yuleosh.evidence.backend import LocalBackend
from yuleosh.evidence.workproduct_store import (
    IntegrityError,
    NotFoundError,
    RevisionConflict,
    _actor_id,
    _canonical,
    _json_bytes,
    _now,
    _sha,
)


DOCUMENT_SECTIONS = {
    "Requirement": ("需求背景", "功能需求", "接口与约束", "验收标准", "风险与假设"),
    "DesignItem": ("设计背景", "架构与组件", "接口设计", "数据与控制流", "验证与追踪"),
    "Architecture": ("架构背景", "组件划分", "接口与交互", "资源与分配", "验证与追踪"),
    "Component": ("组件背景", "实现边界", "接口与数据", "约束与异常", "单元验证"),
    "CodeChange": ("变更背景", "实现说明", "接口与兼容性", "验证方案", "风险与回滚"),
    "Review": ("评审范围", "检查依据", "发现与分析", "结论与建议", "后续行动"),
    "TestCase": ("测试目标", "前置条件", "测试数据", "测试步骤", "预期结果", "异常与边界"),
}

# REQ-WP-150/151：AI 只起草这四类材料；Review 的结论属于人类职责，AI 不得生成。
AI_DOCUMENT_TYPES = ("Requirement", "DesignItem", "CodeChange", "TestCase")
# REQ-WP-016：新增对象同样按详实文档受机器校验（Release 走结构化基线引用校验）。
DETAILED_DOCUMENT_TYPES = AI_DOCUMENT_TYPES + ("Architecture", "Component")
# REQ-WP-017：DesignItem 迁移期以 design_layer 区分架构与详细设计。
DESIGN_LAYERS = ("architecture", "detailed_design")
REVIEW_ROLES = {"admin", "reviewer", "quality_manager"}
BASELINE_ROLES = {"admin", "quality_manager"}
REPORT_KINDS = ("cppcheck", "junit", "cobertura")
# REQ-WP-190：执行类证据的性质取值；非 REAL 一律不得作为验证证据。
EXECUTION_MODES = ("REAL", "SIMULATED", "STUBBED", "NOT_EXECUTED")
# REQ-WP-134：测试层级决定执行证据归属的 BP；未声明层级则不占位任何层级。
TEST_LEVELS = ("UNIT", "INTEGRATION", "QUALIFICATION")
TEST_LEVEL_MAPPING = {
    "UNIT": ("SWE.4", "SWE.4.BP1"),
    "INTEGRATION": ("SWE.5", "SWE.5.BP3"),
    "QUALIFICATION": ("SWE.6", "SWE.6.BP2"),
}


def _parse_external_report(kind: str, raw: bytes) -> list[dict]:
    """解析外部工具报告，结果保留回指原件的位置（文件/行）供审核复核。

    REQ-WP-097：解析只读取原件，绝不改写；解析失败方保留原件并标记 parse_error。
    """
    root = ET.fromstring(raw)
    if kind == "cppcheck":
        findings = []
        for error in root.iter("error"):
            location = error.find("location")
            line = location.get("line") if location is not None else None
            findings.append({
                "id": error.get("id"),
                "severity": error.get("severity"),
                "message": error.get("msg"),
                "file": location.get("file") if location is not None else None,
                "line": int(line) if isinstance(line, str) and line.isdigit() else None,
            })
        return findings
    if kind == "junit":
        findings = []
        for case in root.iter("testcase"):
            # SKIPPED 不是 PASS：未执行不得被计为通过。
            if case.find("failure") is not None:
                verdict = "FAIL"
            elif case.find("error") is not None:
                verdict = "ERROR"
            elif case.find("skipped") is not None:
                verdict = "SKIPPED"
            else:
                verdict = "PASS"
            findings.append({
                "name": case.get("name"),
                "classname": case.get("classname"),
                "file": case.get("file"),
                "line": int(case.get("line")) if (case.get("line") or "").isdigit() else None,
                "status": verdict,
            })
        return findings
    if kind == "cobertura":
        findings = []
        for element in root.iter("class"):
            findings.append({
                "name": element.get("name"),
                "filename": element.get("filename"),
                "line_rate": element.get("line-rate"),
                "branch_rate": element.get("branch-rate"),
            })
        return findings
    raise ValueError(f"unsupported report kind: {kind}")
QUEUE_CATEGORIES = (
    "EVIDENCE_INTEGRITY", "STALE", "TEST_FAILED", "CHECK_FAILED",
    "REJECTED", "TRACE_DRIFT", "MISSING_TRACE", "REVIEW_PENDING",
    # REQ-WP-120：v1.1 由 8 类扩为 10 类。
    "AI_UNREVIEWED", "BP_UNMAPPED",
)
# REQ-WP-210：等级与类别正交，不新增第 11 类，也不表示质量评分。
QUEUE_LEVELS = {
    "BLOCKING": (
        "EVIDENCE_INTEGRITY", "STALE", "TEST_FAILED", "CHECK_FAILED",
        "REJECTED", "TRACE_DRIFT",
    ),
    "PENDING": ("MISSING_TRACE", "REVIEW_PENDING", "AI_UNREVIEWED", "BP_UNMAPPED"),
    "INFO": (),
}
QUEUE_ACTIONS = {
    "EVIDENCE_INTEGRITY": "核对对象、事件链与原始证据 SHA，修复后重新校验",
    "STALE": "查看失效原因与影响清单，更新材料并重新评审",
    "TEST_FAILED": "读取 stdout/stderr/execution 原件；修复后以 retry_of 新建执行",
    "CHECK_FAILED": "逐项处理机器发现，再对当前定义重新校验",
    "REJECTED": "查看人工意见，创建新修订并重新送审",
    "TRACE_DRIFT": "核对链接两端精确修订与 SHA，重新确认或修订追溯",
    "MISSING_TRACE": "在产生下游对象后建立双向版本化链接",
    "REVIEW_PENDING": "由非作者的可归责评审人核对材料后作出决定",
    "AI_UNREVIEWED": "人工核对并接管 AI 候选，再进入正常评审旅程",
    "BP_UNMAPPED": "补充 process_area/bp；无法映射时保留缺口，不伪造归属",
}

# REQ-WP-044/047：决策签名绑定评审正文，验签时排除签名自身字段。
_SIGNATURE_EXCLUDED = ("signature", "decision_signature")

# Links are stored at both ends.  The matrix is symmetric unless stated otherwise.
_TRACE_PAIRS = {
    frozenset(("Requirement", "DesignItem")),
    frozenset(("Requirement", "TestCase")),
    frozenset(("DesignItem", "CodeChange")),
    frozenset(("DesignItem", "TestCase")),
    frozenset(("CodeChange", "TestCase")),
    frozenset(("CodeChange", "Review")),
    frozenset(("TestCase", "TestRun")),
    frozenset(("TestCase", "Review")),
    frozenset(("Requirement", "Review")),
    frozenset(("DesignItem", "Review")),
    frozenset(("TestRun", "Review")),
    # REQ-WP-016：架构 / 详细设计 / 发布对象的追溯关系。
    frozenset(("Requirement", "Architecture")),
    frozenset(("Architecture", "Component")),
    frozenset(("Component", "CodeChange")),
    frozenset(("Component", "TestCase")),
    frozenset(("Architecture", "Review")),
    frozenset(("Component", "Review")),
    frozenset(("Release", "Baseline")),
}
for _other in ("Requirement", "DesignItem", "Architecture", "Component",
               "CodeChange", "TestCase", "TestRun"):
    _TRACE_PAIRS.add(frozenset(("Defect", _other)))


class ValidationError(ValueError):
    pass


class InvalidTransition(ValueError):
    pass


class TraceError(ValidationError):
    pass


def _non_whitespace(value: str) -> int:
    return len(re.sub(r"\s+", "", value or ""))


def _placeholders(content: str) -> list[str]:
    return [
        marker for marker in ("TODO", "TBD", "待补充", "占位内容", "lorem ipsum", "placeholder")
        if marker.lower() in content.lower()
    ]


def _markdown_steps(content: str) -> list[dict]:
    """Parse numbered steps that carry both 动作/预期 lines (REQ-WP-015(b))."""
    steps: list[dict] = []
    current: dict | None = None
    for line in content.splitlines():
        stripped = line.strip()
        if re.match(r"^\d+[.、)]\s*\S", stripped):
            if current:
                steps.append(current)
            current = {"action": "", "expected": ""}
            continue
        if current is None:
            continue
        action = re.match(r"^(?:动作|操作|步骤)\s*[：:]\s*(\S.*)$", stripped)
        expected = re.match(r"^(?:预期|预期结果|期望)\s*[：:]\s*(\S.*)$", stripped)
        if action:
            current["action"] = action.group(1).strip()
        elif expected:
            current["expected"] = expected.group(1).strip()
    if current:
        steps.append(current)
    return steps


def _test_case_findings(obj: dict) -> list[dict]:
    """TestCase accepts structured steps OR a detailed Markdown definition (REQ-WP-015)."""
    findings: list[dict] = []
    content = str(obj.get("content") or "") if not isinstance(obj.get("content"), dict) else ""
    structured = obj.get("steps")
    if structured is None and isinstance(obj.get("content"), dict):
        structured = obj["content"].get("steps")

    structured_steps = structured if isinstance(structured, list) else []
    markdown_steps = _markdown_steps(content)
    has_structured = len(structured_steps) >= 3
    has_markdown = len(markdown_steps) >= 3
    if not has_structured and not has_markdown:
        findings.append({
            "code": "INSUFFICIENT_STEPS", "severity": "error",
            "message": "TestCase 至少需要 3 个步骤（结构化 steps 或编号 Markdown 步骤）",
            "actual": max(len(structured_steps), len(markdown_steps)),
        })
        return findings

    for index, step in enumerate(structured_steps, 1):
        if not isinstance(step, dict) or not str(step.get("action") or "").strip() \
                or not str(step.get("expected") or "").strip():
            findings.append({
                "code": "INVALID_STEP", "severity": "error", "step": index,
                "message": f"步骤 {index} 必须同时包含非空 action 和 expected",
            })
    for index, step in enumerate(markdown_steps, 1):
        if not step["action"] or not step["expected"]:
            findings.append({
                "code": "INVALID_STEP", "severity": "error", "step": index,
                "message": f"步骤 {index} 必须同时给出「动作：」和「预期：」",
            })

    # 以详实文档形态提交时，章节齐备性同样受检（短结构化用例不套用文档门槛）。
    if _non_whitespace(content) >= 1200:
        for section in DOCUMENT_SECTIONS["TestCase"]:
            if not re.search(rf"^#{{1,6}}\s+.*{re.escape(section)}", content, re.MULTILINE):
                findings.append({
                    "code": "MISSING_SECTION", "severity": "error",
                    "message": f"缺少 TestCase 必需章节：{section}", "section": section,
                })
    placeholders = _placeholders(content)
    if placeholders:
        findings.append({
            "code": "PLACEHOLDER_CONTENT", "severity": "error",
            "message": "文档仍包含占位标记", "markers": placeholders,
        })
    return findings


def machine_findings(obj: dict) -> list[dict]:
    """Return findings only; this function never makes an approval decision."""
    findings: list[dict] = []
    kind = obj.get("object_type") or obj.get("type")
    if kind == "TestCase":
        return _test_case_findings(obj)
    if kind in DOCUMENT_SECTIONS:
        content = str(obj.get("content") or "")
        if _non_whitespace(content) < 1200:
            findings.append({
                "code": "CONTENT_TOO_SHORT", "severity": "error",
                "message": f"详实文档需要至少 1200 非空白字符，当前 {_non_whitespace(content)}",
                "actual": _non_whitespace(content), "required": 1200,
            })
        for section in DOCUMENT_SECTIONS[kind]:
            if not re.search(rf"^#{{1,6}}\s+.*{re.escape(section)}", content, re.MULTILINE):
                findings.append({
                    "code": "MISSING_SECTION", "severity": "error",
                    "message": f"缺少 {kind} 必需章节：{section}", "section": section,
                })
        placeholders = _placeholders(content)
        if placeholders:
            findings.append({
                "code": "PLACEHOLDER_CONTENT", "severity": "error",
                "message": "文档仍包含占位标记", "markers": placeholders,
            })
    return findings


class WorkProductService:
    def __init__(self, project_dir: str | os.PathLike[str],
                 store: "LocalBackend | None" = None,
                 project_id: str | None = None):
        self.project_dir = Path(project_dir).resolve()
        self.project_id = project_id or self.project_dir.name
        self.store = store or LocalBackend(self.project_dir)

    def create(self, object_type: str, data: dict[str, Any] | None = None,
               actor: Any = None, status: str = "DRAFT", **fields: Any) -> dict:
        # REQ-WP-024：AI 生成物以 AI_DRAFT 独立入库，创建时不允许直接给批准态。
        if status not in ("DRAFT", "AI_DRAFT"):
            raise ValidationError(f"invalid initial status: {status}")
        payload = dict(data or {})
        payload.update(fields)
        if object_type == "Baseline":
            raise InvalidTransition("Baselines must be frozen from approved members")
        if object_type == "TestRun":
            raise InvalidTransition("TestRun records can only be created by real execution")
        if not str(payload.get("title") or "").strip():
            raise ValidationError("title is required")
        if object_type == "DesignItem":
            self._validate_design_layer(payload.get("metadata") or {})
        if object_type == "Release":
            # REQ-WP-018：发布对象只引用已冻结基线，不直接包含可编辑对象。
            payload.update(self._validate_release(payload))
        return self.store.create(object_type, payload, actor=actor or "", status=status)

    @staticmethod
    def _validate_design_layer(metadata: dict) -> None:
        """REQ-WP-017：迁移期用 design_layer 区分架构与详细设计。"""
        layer = (metadata or {}).get("design_layer")
        if layer is None:
            return
        if str(layer) not in DESIGN_LAYERS:
            raise ValidationError(
                "metadata.design_layer must be one of " + ", ".join(DESIGN_LAYERS)
            )

    def _validate_release(self, payload: dict, current: dict | None = None) -> dict:
        """校验 Release 的基线引用，并把冻结成员快照固定到 metadata（REQ-WP-018）。"""
        merged = dict(current or {})
        merged.update(payload or {})
        baseline_ids = merged.get("baseline_ids")
        if not isinstance(baseline_ids, list) or not baseline_ids:
            raise ValidationError("Release requires baseline_ids referencing frozen baselines")
        normalized = [str(item).strip() for item in baseline_ids]
        if any(not item for item in normalized) or len(set(normalized)) != len(normalized):
            raise ValidationError("Release baseline_ids must be non-empty unique identifiers")
        if not str(merged.get("target_env") or "").strip():
            raise ValidationError("Release requires target_env")
        if not str(merged.get("release_notes") or "").strip():
            raise ValidationError("Release requires release_notes")
        resolved = []
        for baseline_id in normalized:
            try:
                baseline = self.store.get(baseline_id)
            except NotFoundError as exc:
                raise ValidationError(f"Release references unknown baseline: {baseline_id}") from exc
            if baseline.get("object_type") != "Baseline" or baseline.get("status") != "BASELINED":
                raise ValidationError(
                    f"Release may only reference frozen baselines: {baseline_id}"
                )
            resolved.append({
                "baseline_id": baseline["id"],
                "revision": baseline["revision"],
                "sha256": baseline["sha256"],
                "members": [
                    {"object_id": member.get("object_id"),
                     "revision": member.get("revision"),
                     "sha256": member.get("sha256")}
                    for member in baseline.get("members") or []
                ],
            })
        metadata = dict(merged.get("metadata") or {})
        metadata["release"] = {"baselines": resolved, "resolved_at": _now()}
        return {
            "baseline_ids": normalized,
            "target_env": str(merged["target_env"]).strip(),
            "release_notes": str(merged["release_notes"]).strip(),
            "metadata": metadata,
        }

    def get(self, object_id: str, revision: int | None = None) -> dict:
        return self.store.get(object_id, revision)

    def list(self, object_type: str | None = None) -> list[dict]:
        return self.store.list(object_type)

    def projection_status(self) -> dict:
        """REQ-WP-067~069：对象存储为准；投影过期只上报，不回写。"""
        from yuleosh.evidence.workproduct_projections import projection_status
        return projection_status(self.store.list(), self.project_dir)

    def acceptance_reviews(self) -> list[dict]:
        """REQ-WP-205：已归档的独立模拟评审记录。"""
        from yuleosh.evidence.acceptance_review import list_review_records
        return list_review_records(self.project_dir)

    def archive_acceptance_review(self, record: dict, actor: Any = None) -> dict:
        """REQ-WP-205：校验并归档独立评审记录；机制不代替人下结论。"""
        from yuleosh.evidence.acceptance_review import archive_review_record
        result = archive_review_record(self.project_dir, record)
        result["archived_by"] = _actor_id(actor) or "unknown"
        return result

    def refresh_projections(self) -> dict:
        """REQ-WP-068/077：显式由真相源重建只读 Markdown/Excel/KG 投影。"""
        from yuleosh.evidence.workproduct_projections import refresh_projections
        return refresh_projections(self.store.list(), self.project_dir)

    def events(self, object_id: str) -> list[dict]:
        self.store.get(object_id)
        return self.store.events(object_id)

    def withdraw_draft(self, object_id: str, reason: str, actor: Any = None) -> dict:
        """REQ-WP-212：撤回未提交草稿；不可变修订与事件始终保留。"""
        current = self.store.get(object_id)
        if current.get("status") != "DRAFT":
            raise InvalidTransition(
                "Only an unsubmitted DRAFT can be withdrawn; AI_DRAFT requires human takeover first"
            )
        if not _actor_id(actor):
            raise PermissionError("Withdrawal requires an attributable actor")
        if not str(reason or "").strip():
            raise ValidationError("A withdrawal reason is required")
        withdrawal = {
            "by": _actor_id(actor), "at": _now(), "reason": str(reason).strip(),
            "record_sha256": current["record_sha256"],
        }
        return self.store.transition(
            object_id, current["revision"],
            {"status": "WITHDRAWN", "withdrawal": withdrawal}, actor=actor,
            event_type="draft-withdrawn", details=withdrawal,
        )

    def update(self, object_id: str, data: dict[str, Any], expected_revision: int,
               actor: Any = None) -> dict:
        current = self.store.get(object_id)
        if current["revision"] != expected_revision:
            raise RevisionConflict(f"Revision conflict: expected {expected_revision}, current {current['revision']}")
        if current["object_type"] in ("Baseline", "TestRun"):
            raise InvalidTransition(f"{current['object_type']} is immutable")
        if current.get("status") == "WITHDRAWN":
            raise InvalidTransition("A withdrawn draft is read-only; its history is retained")
        if not isinstance(data, dict) or not data:
            raise ValidationError("At least one editable field is required")
        forbidden = {"id", "object_type", "status", "reviews", "machine_check", "created_by", "actor", "actor_id"}
        if forbidden.intersection(data):
            raise ValidationError("Governance and identity fields cannot be edited directly")
        if current["object_type"] == "DesignItem":
            metadata = dict(current.get("metadata") or {})
            metadata.update(dict(data.get("metadata") or {}))
            self._validate_design_layer(metadata)
        if current["object_type"] == "Release":
            data = {**data, **self._validate_release(data, current)}
        plan = self._edit_with_stale_plan(current, data, actor)
        return self.store.update_many(plan, actor=actor or "", validator=None)[0]

    def _edit_with_stale_plan(self, current: dict, data: dict, actor: Any = None) -> list[dict]:
        objects = {item["id"]: item for item in self.store.list()}
        # REQ-WP-030/031：已批准或已基线化的对象被改写后进入 STALE，
        # 不得回落 DRAFT —— 否则会丢失「曾经获批、现已失效」的审计语义。
        target_status = "STALE" if current.get("status") in ("APPROVED", "BASELINED") else "DRAFT"
        edits = dict(data)
        if current.get("status") == "AI_DRAFT":
            # REQ-WP-026：人工编辑即视为接管 AI 草稿，须留下接管事实。
            metadata = dict(current.get("metadata") or {})
            metadata.update(dict(edits.get("metadata") or {}))
            metadata["human_takeover"] = {"by": _actor_id(actor), "at": _now()}
            edits["metadata"] = metadata
        if target_status == "STALE":
            edits["stale_reason"] = {
                "code": "EDITED_AFTER_APPROVAL",
                "message": "对象在获批后被修改，既有批准不再适用于当前修订。",
                "previous_status": current.get("status"),
                "at": _now(),
            }
        plan = [{
            "object_id": current["id"], "expected_revision": current["revision"],
            "data": edits, "status": target_status,
            # 内容变化后旧的校验绿灯与人工批准不再适用，显式清空指针层记录。
            "machine_check": None, "reviews": [],
            "event_type": "content-updated",
        }]
        stale = self._stale_objects(objects, {current["id"]})
        for object_id in sorted(stale):
            item = objects[object_id]
            plan.append({
                "object_id": object_id, "expected_revision": item["revision"],
                "pointer": {"status": "STALE"}, "event_type": "stale",
                "details": {"caused_by": current["id"]},
            })
        return plan

    def _stale_objects(self, objects: dict[str, dict], seeds: set[str]) -> set[str]:
        queue = list(seeds)
        visited = set(seeds)
        stale = set()
        while queue:
            source_id = queue.pop(0)
            source = objects[source_id]
            for link in source.get("links", []) or []:
                other_id = link.get("target_id") or link.get("source_id")
                if not other_id or other_id in visited or other_id not in objects:
                    continue
                visited.add(other_id)
                other = objects[other_id]
                if other["object_type"] != "Baseline":
                    if other.get("status") in ("APPROVED", "BASELINED"):
                        stale.add(other_id)
                    queue.append(other_id)
        return stale

    def machine_check(self, object_id: str, expected_revision: int, actor: Any = None) -> dict:
        current = self.store.get(object_id)
        if current["revision"] != expected_revision:
            raise RevisionConflict(f"Revision conflict: expected {expected_revision}, current {current['revision']}")
        if current.get("status") not in ("DRAFT", "STALE", "AI_DRAFT") or current["object_type"] in ("Baseline", "TestRun"):
            raise InvalidTransition(f"Cannot machine-check {current.get('status')} {current['object_type']}")
        findings = machine_findings(current)
        ok = not findings
        check = {
            "ok": ok, "findings": findings, "checked_at": _now(),
            "revision": current["revision"], "content_sha256": current["content_sha256"],
            "definition_sha256": current["definition_sha256"],
            "verdict": "MACHINE_CHECKED" if ok else "CHECK_FAILED",
            "note": "机器校验仅产生发现，不代表人工批准或 ASPICE 合规结论",
        }
        next_status = "MACHINE_CHECKED" if ok else "DRAFT"
        if current.get("status") == "AI_DRAFT":
            # REQ-WP-026：机器校验不等于人工接管，AI 草稿状态保持不变。
            next_status = "AI_DRAFT"
        return self.store.transition(
            object_id, expected_revision,
            {"status": next_status, "machine_check": check},
            actor=actor or "", event_type="machine-check", details={"findings": len(findings)},
            validator=lambda candidate: self._check_machine_binding(candidate),
        )

    def _check_machine_binding(self, candidate: dict) -> None:
        check = candidate.get("machine_check") or {}
        # 绑定以工程定义摘要为准：链接、状态、评审记录的变化不改变内容定义，
        # 因此不会让已经做过的内容校验失效（REQ-WP-072）。
        if check.get("definition_sha256") != candidate["definition_sha256"]:
            raise RevisionConflict("Machine check no longer binds the current definition")

    def _validate_link(self, item: dict, link: dict, unlocked: bool) -> list[dict]:
        findings = []
        other_id = link.get("target_id") or link.get("source_id")
        expected_revision = link.get("target_revision") if link.get("target_id") else link.get("source_revision")
        expected_sha = link.get("target_sha256") if link.get("target_id") else link.get("source_sha256")
        try:
            if unlocked:
                other = self.store._load_current_unlocked(other_id)
                other_at_link = self.store._load_record_unlocked(other_id, int(expected_revision))
            else:
                other = self.store.get(other_id)
                other_at_link = self.store.get(other_id, int(expected_revision))
            if other_at_link["record_sha256"] != expected_sha:
                raise IntegrityError("linked immutable revision/SHA drift")
            # Link-only edits create revisions too.  They do not drift a link as
            # long as the linked engineering definition is unchanged; title,
            # metadata, steps or content edits do change definition_sha256.
            if other["definition_sha256"] != other_at_link["definition_sha256"]:
                raise IntegrityError("linked definition revision drift")
            reciprocal = next((l for l in other.get("links", []) if l.get("id") == link.get("id")), None)
            if reciprocal is None:
                raise IntegrityError("missing reverse link")
            back_revision = reciprocal.get("target_revision") if reciprocal.get("target_id") else reciprocal.get("source_revision")
            back_sha = reciprocal.get("target_sha256") if reciprocal.get("target_id") else reciprocal.get("source_sha256")
            if unlocked:
                item_at_link = self.store._load_record_unlocked(item["id"], int(back_revision))
            else:
                item_at_link = self.store.get(item["id"], int(back_revision))
            if item_at_link["record_sha256"] != back_sha or item["definition_sha256"] != item_at_link["definition_sha256"]:
                raise IntegrityError("reverse linked definition revision/SHA drift")
        except (NotFoundError, IntegrityError, KeyError) as exc:
            findings.append({
                "code": "TRACE_DRIFT", "message": str(exc), "link_id": link.get("id"),
                "object_id": other_id,
            })
        return findings

    def _runs_for_case(self, case_id: str, unlocked: bool) -> list[dict]:
        if unlocked:
            ids = self.store._object_ids_unlocked()
            values = [self.store._load_current_unlocked(oid) for oid in ids]
        else:
            values = self.store.list()
        return [item for item in values if item["object_type"] == "TestRun" and item.get("test_case_id") == case_id]

    def _validate_run(self, run: dict, case: dict | None, unlocked: bool) -> list[dict]:
        findings = []
        if case is not None:
            if run.get("test_case_id") != case["id"]:
                return [{"code": "CROSS_TEST_CASE_REUSE", "message": "TestRun 禁止跨 TestCase 复用"}]
            if run.get("test_case_definition_sha256") != case["definition_sha256"]:
                findings.append({"code": "TEST_DEFINITION_CHANGED", "message": "TestCase definition changed; old run cannot be submitted"})
            if run.get("test_case_content_sha256") != case["content_sha256"]:
                findings.append({"code": "TEST_CONTENT_CHANGED", "message": "TestCase content SHA differs from run"})
        artifacts = run.get("artifacts") or {}
        for stream in ("stdout", "stderr", "execution"):
            try:
                if unlocked:
                    meta = artifacts[stream]
                    raw = (self.store.root / meta["path"]).read_bytes()
                    if _sha(raw) != meta["sha256"] or len(raw) != meta["size"]:
                        raise IntegrityError(f"{stream} raw SHA/size mismatch")
                else:
                    raw = self.store.read_raw(run["id"], stream)
                    meta = artifacts[stream]
                if stream == "execution":
                    execution = json.loads(raw)
                    if execution.get("status") != run.get("status") or execution.get("exit_code") != run.get("exit_code"):
                        raise IntegrityError("execution JSON status/exit code mismatch")
                    if execution.get("shell") is not False or not isinstance(execution.get("argv"), list):
                        raise IntegrityError("execution JSON does not prove shell=False argv execution")
            except (OSError, KeyError, ValueError, json.JSONDecodeError, IntegrityError) as exc:
                findings.append({"code": "EVIDENCE_INTEGRITY", "message": str(exc), "run_id": run["id"]})
        return findings

    def _evidence_findings(self, candidate: dict, unlocked: bool) -> list[dict]:
        findings = []
        for link in candidate.get("links", []) or []:
            findings.extend(self._validate_link(candidate, link, unlocked))
        check = candidate.get("machine_check") or {}
        if not check.get("ok") or check.get("findings") \
                or check.get("definition_sha256") != candidate["definition_sha256"]:
            findings.append({"code": "CHECK_FAILED", "message": "Current definition has no successful machine check"})
        # Recompute detailed checks rather than trusting a persisted green flag.
        detailed = machine_findings(candidate)
        findings.extend(detailed)
        cases = []
        if candidate["object_type"] == "TestCase":
            cases.append(candidate)
        for link in candidate.get("links", []) or []:
            other_id = link.get("target_id") or link.get("source_id")
            try:
                other = self.store._load_current_unlocked(other_id) if unlocked else self.store.get(other_id)
                if other["object_type"] == "TestCase":
                    cases.append(other)
                elif other["object_type"] == "TestRun":
                    findings.extend(self._validate_run(other, None, unlocked))
                    if other.get("status") != "PASS":
                        findings.append({"code": "TEST_FAILED", "message": "Linked TestRun is not PASS"})
            except NotFoundError:
                pass
        seen_cases = set()
        for case in cases:
            if case["id"] in seen_cases:
                continue
            seen_cases.add(case["id"])
            runs = self._runs_for_case(case["id"], unlocked)
            if not runs:
                findings.append({"code": "NOT_RUN", "message": "TestCase has no real TestRun; NOT_RUN is not PASS"})
                continue
            valid_pass = False
            for run in runs:
                run_findings = self._validate_run(run, case, unlocked)
                findings.extend(run_findings)
                if not run_findings and run.get("status") == "PASS" and run.get("exit_code") == 0:
                    valid_pass = True
            if not valid_pass:
                findings.append({"code": "TEST_FAILED", "message": "No authentic PASS run binds the current TestCase definition"})
        return findings

    def submit(self, object_id: str, expected_revision: int, actor: Any = None) -> dict:
        current = self.store.get(object_id)
        if current["revision"] != expected_revision:
            raise RevisionConflict(f"Revision conflict: expected {expected_revision}, current {current['revision']}")
        if current.get("status") != "MACHINE_CHECKED":
            raise InvalidTransition("Only MACHINE_CHECKED work products can be submitted")
        findings = self._evidence_findings(current, unlocked=False)
        if findings:
            raise ValidationError(json.dumps({"message": "Evidence validation failed", "findings": findings}, ensure_ascii=False))

        def validate(candidate):
            locked_findings = self._evidence_findings(candidate, unlocked=True)
            if locked_findings:
                raise ValidationError(json.dumps({"message": "Evidence changed under store lock", "findings": locked_findings}, ensure_ascii=False))

        return self.store.transition(
            object_id, expected_revision, {"status": "READY_FOR_REVIEW"}, actor=actor or "",
            event_type="submitted", validator=validate,
        )

    def register_sod_exemption(self, object_id: str, expected_revision: int,
                               author_id: str, reason: str, expires_at: str,
                               actor: dict | None = None) -> dict:
        """REQ-WP-008：由 admin 登记仅覆盖一个对象修订与作者的 SoD 豁免。"""
        current = self.store.get(object_id)
        approver = _actor_id(actor)
        if ((actor or {}).get("role") != "admin" or not approver
                or approver.lower() in ("ai", "system", "local")
                or (actor or {}).get("attributable") is False):
            raise PermissionError("SoD exemption registration requires an attributable admin")
        reason = str(reason or "").strip()
        if not reason:
            raise ValidationError("An SoD exemption reason is required")
        author_id = str(author_id or "").strip()
        if not author_id or author_id != str(current.get("created_by") or ""):
            raise ValidationError("author_id must match the work product author")
        raw_expiry = str(expires_at or "").strip()
        try:
            expiry = datetime.fromisoformat(raw_expiry.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValidationError("expires_at must be an ISO-8601 datetime") from exc
        if expiry.tzinfo is None or expiry.utcoffset() is None:
            raise ValidationError("expires_at must include a timezone")
        if expiry <= datetime.now(timezone.utc):
            raise ValidationError("expires_at must be in the future")
        if current["revision"] != int(expected_revision):
            raise RevisionConflict(
                f"Revision conflict: expected {expected_revision}, current {current['revision']}"
            )
        exemption = {
            "id": f"SOD-{uuid.uuid4().hex}",
            "reason": reason,
            "scope": {
                "object_id": object_id, "revision": current["revision"], "author_id": author_id,
            },
            "valid_from": _now(),
            "expires_at": expiry.isoformat(),
            "approved_by": approver,
        }
        self.store.transition(
            object_id, current["revision"], {}, actor=actor,
            event_type="sod-exemption-registered", details=exemption,
        )
        return exemption

    def sod_exemptions(self, object_id: str) -> list[dict]:
        """列出对象的事件链豁免记录；事件 SHA 随记录供审核复核。"""
        self.store.get(object_id)
        return self._sod_exemptions_from_events(self.store.events(object_id), object_id)

    def _sod_exemptions_from_events(self, events: list[dict], object_id: str) -> list[dict]:
        records = []
        for event in events:
            if event.get("event_type") != "sod-exemption-registered" or event.get("object_id") != object_id:
                continue
            record = copy.deepcopy(event.get("details") or {})
            record.update({
                "event_id": event.get("event_id"),
                "event_sha256": event.get("event_sha256"),
                "registered_at": event.get("timestamp"),
            })
            records.append(record)
        return records

    def _active_sod_exemption(self, object_id: str, revision: int, author_id: str,
                              events: list[dict] | None = None) -> dict | None:
        exemptions = (
            self.sod_exemptions(object_id) if events is None
            else self._sod_exemptions_from_events(events, object_id)
        )
        for exemption in exemptions:
            scope = exemption.get("scope") or {}
            if scope != {"object_id": object_id, "revision": revision, "author_id": author_id}:
                continue
            expiry = datetime.fromisoformat(str(exemption.get("expires_at") or "").replace("Z", "+00:00"))
            if expiry > datetime.now(timezone.utc):
                return exemption
        return None

    def _record_sod_denial(self, current: dict, actor: dict | None,
                           exemption_id: str | None = None) -> None:
        details = {
            "reason": "AUTHOR_SELF_APPROVAL",
            "message": "作者不得在无有效豁免时批准自己的对象。",
            "decision": "APPROVED",
        }
        if exemption_id:
            details["exemption_id"] = exemption_id
        self.store.transition(
            current["id"], current["revision"], {}, actor=actor,
            event_type="sod-review-denied", details=details,
        )

    def review(self, object_id: str, expected_revision: int, decision: str,
               comment: str, actor: dict | None = None) -> dict:
        current = self.store.get(object_id)
        if current["revision"] != expected_revision:
            raise RevisionConflict(f"Revision conflict: expected {expected_revision}, current {current['revision']}")
        if current.get("status") != "READY_FOR_REVIEW":
            raise InvalidTransition("Only READY_FOR_REVIEW work products can be reviewed")
        actor_id = _actor_id(actor)
        role = str((actor or {}).get("role") or "")
        if not actor_id or actor_id.lower() in ("ai", "system", "local") or (actor or {}).get("attributable") is False:
            raise PermissionError("An attributable human identity is required")
        if role not in REVIEW_ROLES:
            raise PermissionError("Approval/rejection requires admin, reviewer or quality_manager")
        if not str(comment or "").strip():
            raise ValidationError("A review comment is required")
        decision = str(decision or "").upper()
        if decision not in ("APPROVED", "REJECTED"):
            raise ValidationError("decision must be APPROVED or REJECTED")
        # REQ-WP-006/007/008：默认禁止自批；只有未过期且精确绑定本修订的 admin 豁免可例外。
        sod_exemption = None
        if decision == "APPROVED" and str(current.get("created_by") or "") == actor_id:
            sod_exemption = self._active_sod_exemption(object_id, current["revision"], actor_id)
            if sod_exemption is None:
                self._record_sod_denial(current, actor)
                raise PermissionError("Author cannot approve their own work product (SoD)")
        findings = self._evidence_findings(current, unlocked=False)
        if findings:
            raise ValidationError(json.dumps({"message": "Evidence validation failed", "findings": findings}, ensure_ascii=False))

        def validate(candidate):
            locked_findings = self._evidence_findings(candidate, unlocked=True)
            if locked_findings:
                raise ValidationError(json.dumps({"message": "Evidence changed under store lock", "findings": locked_findings}, ensure_ascii=False))
            if sod_exemption is not None:
                # REQ-WP-007/008：有效期必须在同一事务锁内复核，关闭预检后过期的窗口。
                locked_exemption = self._active_sod_exemption(
                    object_id, candidate["revision"], actor_id,
                    events=self.store._read_events_unlocked(),
                )
                if locked_exemption is None or locked_exemption.get("id") != sod_exemption.get("id"):
                    raise PermissionError("SoD exemption is not active for this approval")

        review = {
            "id": uuid.uuid4().hex, "decision": decision, "comment": comment.strip(),
            "actor_id": actor_id, "role": role, "reviewed_at": _now(),
            "revision": current["revision"], "content_sha256": current["content_sha256"],
            "record_sha256": current["record_sha256"],
        }
        if sod_exemption is not None:
            review["sod_exemption_id"] = sod_exemption["id"]
        review["signature"] = _sha(_canonical(review))
        # REQ-WP-044/045：另附可离线独立验签的决策签名，覆盖决策与正文摘要。
        review["decision_signature"] = self._sign_review(object_id, review, actor_id, role)
        reviews = list(current.get("reviews") or []) + [review]
        details = {"decision": decision, "review_id": review["id"]}
        if sod_exemption is not None:
            details["sod_exemption_id"] = sod_exemption["id"]
        try:
            return self.store.transition(
                object_id, expected_revision, {"status": decision, "reviews": reviews}, actor=actor,
                event_type="reviewed", details=details, validator=validate,
            )
        except PermissionError:
            if sod_exemption is not None:
                self._record_sod_denial(current, actor, sod_exemption["id"])
            raise

    def _sign_review(self, object_id: str, review: dict, actor_id: str, role: str) -> dict:
        """生成决策签名；签名器失败时显式记录 unsigned，不阻断人工决定留痕。"""
        body = {k: v for k, v in review.items() if k not in _SIGNATURE_EXCLUDED}
        try:
            signature = signing.build(
                "workproduct-review", object_id, body, _SIGNATURE_EXCLUDED, actor_id, role,
            )
        except Exception as exc:
            reason = f"SIGNER_UNAVAILABLE: {type(exc).__name__}: {exc}"
        else:
            if isinstance(signature, dict) and str(signature.get("signature") or "").strip():
                return signature
            reason = "SIGNER_UNAVAILABLE: 签名器未返回签名，签名密钥不可用或签名器未配置"
        return {
            "kind": "workproduct-review", "actor_id": actor_id, "role": role,
            "content_sha256": signing.content_digest(body, _SIGNATURE_EXCLUDED),
            "status": "unsigned", "unsigned": True, "reason": reason,
        }

    def review_signature_state(self, object_id: str, review_id: str | None = None) -> dict:
        """离线可复核的验签结果；内容被改后 signature_valid 必须为 False（REQ-WP-046/047）。"""
        item = self.store.get(object_id)
        reviews = list(item.get("reviews") or [])
        if review_id:
            reviews = [r for r in reviews if r.get("id") == review_id]
        states = []
        for review in reviews:
            body = {k: v for k, v in review.items() if k not in _SIGNATURE_EXCLUDED}
            state = signing.state(review.get("decision_signature"), body, _SIGNATURE_EXCLUDED)
            states.append({
                "review_id": review.get("id"),
                "decision": review.get("decision"),
                "revision": review.get("revision"),
                **state,
            })
        return {"object_id": object_id, "reviews": states}

    def takeover_ai_draft(self, object_id: str, expected_revision: int, actor: Any = None) -> dict:
        """REQ-WP-026：人工显式接管 AI 草稿，转为普通 DRAFT 后才可继续流程。"""
        current = self.store.get(object_id)
        if current["revision"] != expected_revision:
            raise RevisionConflict(f"Revision conflict: expected {expected_revision}, current {current['revision']}")
        if current.get("status") != "AI_DRAFT":
            raise InvalidTransition("Only AI_DRAFT objects can be taken over")
        actor_id = _actor_id(actor)
        if not actor_id or actor_id.lower() in ("ai", "system", "local") or (actor or {}).get("attributable") is False:
            raise PermissionError("An attributable human identity is required to take over AI drafts")
        metadata = dict(current.get("metadata") or {})
        metadata["human_takeover"] = {"by": actor_id, "at": _now()}
        return self.store.transition(
            object_id, expected_revision, {"status": "DRAFT", "metadata": metadata}, actor=actor,
            event_type="ai-draft-taken-over", details={"taken_over_by": actor_id},
        )

    def _check_pair(self, source: dict, target: dict) -> None:
        if source["id"] == target["id"]:
            raise TraceError("Self links are not allowed")
        if frozenset((source["object_type"], target["object_type"])) not in _TRACE_PAIRS:
            raise TraceError(f"Trace type matrix rejects {source['object_type']} -> {target['object_type']}")

    def _reject_parallel_design(self, source: dict, target: dict) -> None:
        """REQ-WP-017：同一需求不得同时用 DesignItem 与 Architecture 表达。"""
        pair = {source["object_type"], target["object_type"]}
        requirement = next(
            (item for item in (source, target) if item["object_type"] == "Requirement"), None,
        )
        if requirement is None:
            return
        if "DesignItem" in pair:
            conflicting = "Architecture"
        elif "Architecture" in pair:
            conflicting = "DesignItem"
        else:
            return
        for link in requirement.get("links", []) or []:
            other_id = link.get("target_id") or link.get("source_id")
            if not other_id:
                continue
            try:
                other = self.store.get(other_id)
            except NotFoundError:
                continue
            if other.get("object_type") == conflicting:
                raise TraceError(
                    "DesignItem 与 Architecture 不得并行表达同一需求（REQ-WP-017）"
                )

    def _graph_path_exists(self, objects: dict[str, dict], start: str, goal: str) -> bool:
        queue = [start]
        seen = {start}
        while queue:
            current = queue.pop(0)
            if current == goal:
                return True
            for link in objects.get(current, {}).get("links", []) or []:
                other = link.get("target_id") or link.get("source_id")
                if other and other not in seen:
                    seen.add(other)
                    queue.append(other)
        return False

    def link(self, source_id: str, target_id: str, expected_revision: int,
             actor: Any = None, target_expected_revision: int | None = None) -> tuple[dict, dict]:
        source = self.store.get(source_id)
        target = self.store.get(target_id)
        if source["revision"] != expected_revision:
            raise RevisionConflict("Source revision conflict")
        if target_expected_revision is not None and target["revision"] != target_expected_revision:
            raise RevisionConflict("Target revision conflict")
        self._check_pair(source, target)
        self._reject_parallel_design(source, target)
        if any((l.get("target_id") or l.get("source_id")) == target_id for l in source.get("links", []) or []):
            raise TraceError("Duplicate trace link")
        objects = {item["id"]: item for item in self.store.list()}
        if self._graph_path_exists(objects, target_id, source_id):
            raise TraceError("Trace link would create a cycle")
        link_id = uuid.uuid4().hex
        source_link = {
            "id": link_id, "target_id": target_id, "target_revision": target["revision"],
            "target_sha256": target["sha256"], "created_at": _now(), "created_by": _actor_id(actor),
        }
        target_link = {
            "id": link_id, "source_id": source_id, "source_revision": source["revision"],
            "source_sha256": source["sha256"], "created_at": _now(), "created_by": _actor_id(actor),
        }
        updates = [
            {"object_id": source_id, "expected_revision": source["revision"],
             "data": {"links": list(source.get("links", []) or []) + [source_link]}, "event_type": "trace-linked"},
            {"object_id": target_id, "expected_revision": target["revision"],
             "data": {"links": list(target.get("links", []) or []) + [target_link]}, "event_type": "trace-linked"},
        ]
        stale = self._stale_objects(objects, {source_id, target_id})
        for object_id in sorted(stale):
            item = objects[object_id]
            updates.append({"object_id": object_id, "expected_revision": item["revision"],
                            "pointer": {"status": "STALE"}, "event_type": "stale"})
        changed = self.store.update_many(updates, actor=actor or "")
        return changed[0], changed[1]

    def unlink(self, source_id: str, target_id: str, expected_revision: int,
               actor: Any = None) -> tuple[dict, dict]:
        source = self.store.get(source_id)
        target = self.store.get(target_id)
        if source["revision"] != expected_revision:
            raise RevisionConflict("Source revision conflict")
        link = next((l for l in source.get("links", []) or [] if l.get("target_id") == target_id), None)
        if link is None:
            raise NotFoundError("Trace link not found")
        updates = [
            {"object_id": source_id, "expected_revision": source["revision"],
             "data": {"links": [l for l in source.get("links", []) if l.get("id") != link["id"]]},
             "event_type": "trace-unlinked"},
            {"object_id": target_id, "expected_revision": target["revision"],
             "data": {"links": [l for l in target.get("links", []) if l.get("id") != link["id"]]},
             "event_type": "trace-unlinked"},
        ]
        objects = {item["id"]: item for item in self.store.list()}
        stale = self._stale_objects(objects, {source_id, target_id})
        for object_id in sorted(stale):
            item = objects[object_id]
            updates.append({"object_id": object_id, "expected_revision": item["revision"],
                            "pointer": {"status": "STALE"}, "event_type": "stale"})
        changed = self.store.update_many(updates, actor=actor or "")
        return changed[0], changed[1]

    def trace(self, object_id: str) -> dict:
        item = self.store.get(object_id)
        links = []
        for link in item.get("links", []) or []:
            findings = self._validate_link(item, link, unlocked=False)
            links.append({**link, "valid": not findings, "findings": findings})
        return {"object_id": object_id, "revision": item["revision"], "links": links}

    def impact(self, object_id: str) -> dict:
        objects = {item["id"]: item for item in self.store.list()}
        if object_id not in objects:
            raise NotFoundError(object_id)
        source = objects[object_id]
        queue = [(object_id, 0, [object_id])]
        seen = {object_id}
        impacted = []
        while queue:
            current_id, depth, path = queue.pop(0)
            for link in objects[current_id].get("links", []) or []:
                other_id = link.get("target_id") or link.get("source_id")
                if not other_id or other_id in seen or other_id not in objects:
                    continue
                seen.add(other_id)
                next_path = path + [other_id]
                impacted.append({
                    "object_id": other_id, "depth": depth + 1,
                    "status": objects[other_id]["status"], "link_id": link["id"],
                    "path": next_path,
                    "reason": "上游对象或其追溯定义发生变化，需要人工复核影响",
                })
                queue.append((other_id, depth + 1, next_path))

        # REQ-WP-214：排除记录绑定来源精确修订；新修订使旧排除自动失效。
        exclusions = []
        active_targets = set()
        for event in self.store.events(object_id):
            if event.get("event_type") != "impact-excluded":
                continue
            details = dict(event.get("details") or {})
            active = (
                details.get("source_revision") == source["revision"]
                and details.get("source_record_sha256") == source["record_sha256"]
            )
            entry = {
                **details, "event_id": event.get("event_id"),
                "recorded_at": event.get("timestamp"), "active": active,
            }
            exclusions.append(entry)
            if active:
                active_targets.add(str(details.get("target_id") or ""))
        return {
            "object_id": object_id, "revision": source["revision"],
            "impacted": [item for item in impacted if item["object_id"] not in active_targets],
            "excluded": exclusions,
            "note": "排除仅表示经人工评审暂不列入当前影响清单，不删除追溯或历史记录",
        }

    def exclude_impact(self, object_id: str, target_id: str, reason: str,
                       expected_revision: int, actor: dict | None = None) -> dict:
        """REQ-WP-214：以审计事件记录人工影响排除，不删除任何追溯关系。"""
        actor_id = _actor_id(actor)
        if not actor_id or str((actor or {}).get("role") or "") not in REVIEW_ROLES:
            raise PermissionError("Impact exclusion requires an attributable review role")
        if not str(reason or "").strip():
            raise ValidationError("An impact exclusion reason is required")
        current = self.store.get(object_id)
        if current["revision"] != expected_revision:
            raise RevisionConflict("Impact source revision conflict")
        analysis = self.impact(object_id)
        if target_id not in {item["object_id"] for item in analysis["impacted"]}:
            raise ValidationError("target_id is not an active impacted object")
        details = {
            "source_id": object_id, "target_id": target_id,
            "source_revision": current["revision"],
            "source_record_sha256": current["record_sha256"],
            "reason": str(reason).strip(), "actor_id": actor_id,
            "role": str(actor.get("role") or ""),
        }
        self.store.transition(
            object_id, expected_revision, {}, actor=actor,
            event_type="impact-excluded", details=details,
        )
        return details

    def notifications(self, actor: dict | None = None) -> dict:
        """REQ-WP-213：从同一事件链派生项目内任务通知，不另造审批动作。"""
        objects = {item["id"]: item for item in self.store.list()}
        actor_id = _actor_id(actor)
        role = str((actor or {}).get("role") or "")
        entries = []
        for event in self.store.events():
            event_type = event.get("event_type")
            details = event.get("details") or {}
            current = objects.get(str(event.get("object_id") or ""))
            if current is None or current.get("status") == "WITHDRAWN":
                continue
            recipients: list[str] = []
            roles: list[str] = []
            message = ""
            if event_type == "submitted":
                roles = sorted(REVIEW_ROLES)
                message = "工作产品已提交，等待独立人工评审"
            elif event_type == "reviewed" and details.get("decision") == "REJECTED":
                recipients = [str(current.get("created_by") or "")]
                message = "工作产品被人工退回，请查看意见并创建新修订"
            elif event_type == "stale":
                recipients = [str(current.get("created_by") or "")]
                message = "关联材料变化导致证据失效，请查看影响并重新评审"
            elif event_type == "defect-transition" and str(details.get("status") or "").lower() == "reopened":
                recipients = [str(current.get("created_by") or "")]
                message = "缺陷已重开，请核对新的证据与处理任务"
            elif event_type == "baseline-frozen":
                roles = sorted(BASELINE_ROLES)
                message = "基线已由质量角色冻结，可查看精确成员清单"
            else:
                continue
            if actor is not None and actor_id not in recipients and role not in roles:
                continue
            entries.append({
                "id": event.get("event_id"), "event_type": event_type,
                "object_id": current["id"], "revision": event.get("revision"),
                "created_at": event.get("timestamp"), "recipients": recipients,
                "roles": roles, "message": message,
                # 只有打开材料的任务入口，不提供 approve/reject/baseline 动作。
                "action": {"type": "open_object", "object_id": current["id"]},
            })
        entries.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
        return {
            "items": entries, "notifications": entries, "total": len(entries),
            "project_id": self.project_id, "channel": "IN_APP",
            "external_delivery": "NOT_CONFIGURED",
        }

    def completion_contract(self, member_ids: list[str]) -> dict:
        """REQ-WP-215：报告评审旅程完成条件；绝不产出合规或放行结论。"""
        if not isinstance(member_ids, list) or not member_ids:
            raise ValidationError("completion requires a non-empty member_ids scope")
        scope = [str(item).strip() for item in member_ids]
        if any(not item for item in scope) or len(set(scope)) != len(scope):
            raise ValidationError("completion scope must contain unique object ids")
        objects = {item["id"]: item for item in self.store.list()}
        missing = [object_id for object_id in scope if object_id not in objects]
        currents = [objects[object_id] for object_id in scope if object_id in objects]
        scope_set = set(scope)
        blockers = [
            item for item in self.exception_queue()["items"]
            if item["level"] == "BLOCKING"
            and (not item.get("object_id") or item["object_id"] in scope_set)
        ]
        unreadable = []
        run_ids = {item["id"] for item in currents if item["object_type"] == "TestRun"}
        for item in currents:
            if item["object_type"] == "TestCase":
                run_ids.update(run["id"] for run in self._runs_for_case(item["id"], unlocked=False))
        for run_id in sorted(run_ids):
            run = self.store.get(run_id)
            for stream in (run.get("artifacts") or {}):
                try:
                    self.store.read_raw(run_id, stream)
                except (OSError, IntegrityError, ValueError) as exc:
                    unreadable.append({"run_id": run_id, "stream": stream, "error": str(exc)})
        exact_baselines = []
        for baseline in objects.values():
            if baseline["object_type"] != "Baseline":
                continue
            members = {member["object_id"]: member for member in baseline.get("members") or []}
            if all(
                object_id in members
                and members[object_id].get("revision") == objects[object_id]["revision"]
                and members[object_id].get("sha256") == objects[object_id]["sha256"]
                for object_id in scope
                if object_id in objects
            ) and not missing:
                exact_baselines.append(baseline["id"])
        all_decided = not missing and all(
            item.get("status") in ("APPROVED", "BASELINED") for item in currents
        )
        all_approved = not missing and all(item.get("status") == "APPROVED" for item in currents)
        no_blockers = not blockers and not missing
        evidence_readable = not unreadable
        complete = bool(all_decided and no_blockers and evidence_readable and exact_baselines)
        checks = [
            {"id": "scope_resolved", "ok": not missing, "missing": missing},
            {"id": "human_decisions", "ok": all_decided,
             "statuses": {item["id"]: item.get("status") for item in currents}},
            {"id": "no_blocking_gaps", "ok": no_blockers, "items": blockers},
            {"id": "raw_evidence_readable", "ok": evidence_readable, "errors": unreadable},
            {"id": "exact_baseline", "ok": bool(exact_baselines), "baseline_ids": exact_baselines},
        ]
        return {
            "scope": scope, "checks": checks, "complete": complete,
            "ready_for_baseline": bool(all_approved and no_blockers and evidence_readable),
            "certification": False, "compliant": None,
            "statement": "complete 仅表示材料评审与精确基线旅程完成，不表示 ASPICE 合规或放行",
        }

    def execute_test(self, test_case_id: str, argv: list[str], timeout_s: float = 60,
                     actor: Any = None, expected_revision: int | None = None,
                     tool_versions: dict | None = None, commit_sha: str | None = None,
                     external_reports: list[dict] | None = None,
                     execution_mode: str = "REAL",
                     test_level: str | None = None,
                     retry_of: str | None = None) -> dict:
        if not isinstance(argv, list) or not argv or any(not isinstance(arg, str) or not arg or "\x00" in arg for arg in argv):
            raise ValidationError("argv must be a non-empty list of non-empty strings; shell execution is forbidden")
        # REQ-WP-190：执行性质必须显式声明；未声明时不默认当成真实执行。
        if execution_mode not in EXECUTION_MODES:
            raise ValidationError(f"invalid execution_mode: {execution_mode}")
        # REQ-WP-134：层级必须是白名单取值；未声明时沿用用例映射，不猜测层级。
        if test_level is not None and str(test_level).strip().upper() not in TEST_LEVELS:
            raise ValidationError(f"invalid test_level: {test_level}")
        try:
            timeout = float(timeout_s)
        except (TypeError, ValueError) as exc:
            raise ValidationError("timeout_s must be positive") from exc
        if timeout <= 0:
            raise ValidationError("timeout_s must be positive")
        case = self.store.get(test_case_id)
        if case["object_type"] != "TestCase":
            raise ValidationError("test_case_id must identify a TestCase")
        # REQ-WP-211：重试是新的不可变执行，显式指向同一用例的既有 run。
        attempt = 1
        if retry_of is not None:
            previous = self.store.get(str(retry_of))
            if previous["object_type"] != "TestRun" or previous.get("test_case_id") != test_case_id:
                raise ValidationError("retry_of must identify a TestRun of the same TestCase")
            attempt = int(previous.get("attempt") or 1) + 1
            retry_of = previous["id"]
        # REQ-WP-134：层级决定执行证据归属；未声明层级时不占用任何层级 BP。
        level = str(test_level).strip().upper() if test_level else None
        if level in TEST_LEVEL_MAPPING:
            run_area, run_bp = TEST_LEVEL_MAPPING[level]
        else:
            run_area, run_bp = case.get("process_area"), case.get("bp")
        if expected_revision is not None and case["revision"] != expected_revision:
            raise RevisionConflict("TestCase revision conflict")
        # REQ-WP-092/093/095：执行前采集溯源锚点；无法确定时显式记为 unknown，不猜测。
        if commit_sha is None:
            try:
                probe = subprocess.run(
                    ["git", "rev-parse", "HEAD"], cwd=str(self.project_dir),
                    capture_output=True, text=True, timeout=5, check=False,
                )
                commit_sha = probe.stdout.strip() if probe.returncode == 0 and probe.stdout.strip() else "unknown"
            except (OSError, subprocess.SubprocessError):
                commit_sha = "unknown"
        versions = {"python": platform.python_version(), "executable": argv[0]}
        if tool_versions:
            versions.update({str(key): str(value) for key, value in tool_versions.items()})
        env_snapshot = {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": sys.version.split()[0],
        }
        # REQ-WP-096：缺 commit 或未声明被测工具版本即溯源不完整，禁止进入基线。
        provenance_incomplete = commit_sha == "unknown" or not tool_versions
        run_id = f"RUN-{uuid.uuid4().hex[:16]}"
        # REQ-WP-094：读取外部报告原件；路径必须落在项目内，禁止目录穿越。
        report_specs = []
        base_dir = self.project_dir.resolve()
        for index, spec in enumerate(external_reports or []):
            if not isinstance(spec, dict):
                raise ValidationError("external_reports items must be objects")
            kind = str(spec.get("kind") or "").strip().lower()
            relative = str(spec.get("path") or "").strip()
            if kind not in REPORT_KINDS:
                raise ValidationError(f"unsupported external report kind: {kind}")
            if not relative:
                raise ValidationError("external report path is required")
            target = (base_dir / relative).resolve()
            if target != base_dir and base_dir not in target.parents:
                raise ValidationError(f"external report escapes project: {relative}")
            if not target.is_file():
                raise FileNotFoundError(f"external report not found: {relative}")
            safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", target.name) or f"report-{index}.xml"
            report_specs.append({
                "kind": kind, "source": relative, "raw": target.read_bytes(),
                "artifact": f"report_{index}_{safe_name}",
            })
        staging = self.store.root / "staging" / run_id
        staging.mkdir(parents=True, exist_ok=False)
        stdout_path = staging / "stdout.bin"
        stderr_path = staging / "stderr.bin"
        started_at = _now()
        started = time.monotonic()
        status = "ERROR"
        exit_code = None
        timed_out = False
        error = None
        tool_status = "AVAILABLE"
        try:
            with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
                try:
                    process = subprocess.Popen(
                        argv, cwd=str(self.project_dir), shell=False,
                        stdout=out, stderr=err, start_new_session=True,
                    )
                    try:
                        exit_code = process.wait(timeout=timeout)
                        status = "PASS" if exit_code == 0 else "FAIL"
                    except subprocess.TimeoutExpired:
                        timed_out = True
                        status = "TIMEOUT"
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        exit_code = process.wait()
                except (OSError, ValueError) as exc:
                    error = str(exc)
                    # REQ-WP-193：工具缺失单独标记，不得记为 PASS 或用 SKIPPED 淡化。
                    if isinstance(exc, FileNotFoundError):
                        tool_status = "TOOL_UNAVAILABLE"
                    err.write(str(exc).encode("utf-8", "replace"))
        finally:
            duration = time.monotonic() - started
        stdout = stdout_path.read_bytes() if stdout_path.exists() else b""
        stderr = stderr_path.read_bytes() if stderr_path.exists() else b""
        # REQ-WP-094/097/098：解析外部报告；失败仅标记 parse_error，原件必须保留。
        parsed_reports = []
        for spec in report_specs:
            entry = {
                "kind": spec["kind"], "source_report": spec["source"],
                "artifact": spec["artifact"],
                "sha256": _sha(spec["raw"]), "size": len(spec["raw"]),
                "parser": spec["kind"], "parsed": False,
                "findings": [], "findings_count": 0, "parse_error": None,
                "measurement_status": "NOT_APPLICABLE" if spec["kind"] == "junit" else "UNMEASURED",
                "tool_version": (versions or {}).get(spec["kind"]),
            }
            try:
                entry["findings"] = _parse_external_report(spec["kind"], spec["raw"])
                entry["findings_count"] = len(entry["findings"])
                entry["parsed"] = True
            except Exception as exc:  # 任何解析问题都不得吞掉原件，只记录原因
                entry["parse_error"] = f"{type(exc).__name__}: {exc}"
            # REQ-WP-194：解析成功不等于测量成功；空报告或缺失比率仍为未测量。
            if entry["parsed"] and spec["kind"] == "cppcheck":
                entry["measurement_status"] = "MEASURED"
            elif entry["parsed"] and spec["kind"] == "cobertura":
                root = ET.fromstring(spec["raw"])
                if any(root.get(name) not in (None, "") for name in ("line-rate", "branch-rate")) or any(
                    finding.get("line_rate") not in (None, "")
                    or finding.get("branch_rate") not in (None, "")
                    for finding in entry["findings"]
                ):
                    entry["measurement_status"] = "MEASURED"
            parsed_reports.append(entry)
        execution = {
            "run_id": run_id, "test_case_id": test_case_id,
            "test_case_revision": case["revision"],
            "test_case_definition_sha256": case["definition_sha256"],
            "argv": list(argv), "shell": False, "cwd": str(self.project_dir),
            "start_new_session": True, "started_at": started_at, "completed_at": _now(),
            "duration_s": duration, "timeout_s": timeout, "timed_out": timed_out,
            "exit_code": exit_code, "status": status, "error": error,
            "stdout": {"sha256": _sha(stdout), "size": len(stdout)},
            "stderr": {"sha256": _sha(stderr), "size": len(stderr)},
            "commit_sha": commit_sha,
            "tool_versions": versions,
            "env": env_snapshot,
            "provenance_incomplete": provenance_incomplete,
            "execution_mode": execution_mode,
            "test_level": level,
            "retry_of": retry_of, "attempt": attempt,
            "tool_status": tool_status,
            "external_reports": parsed_reports,
            "interpretation": "PASS only when the real process exit code is zero; NOT_RUN/SKIPPED are not PASS",
        }
        execution_raw = _json_bytes(execution)
        artifact_bytes = {
            f"objects/{run_id}/artifacts/stdout.bin": stdout,
            f"objects/{run_id}/artifacts/stderr.bin": stderr,
            f"objects/{run_id}/artifacts/execution.json": execution_raw,
        }
        artifacts = {
            name: {"path": rel, "sha256": _sha(raw), "size": len(raw)}
            for name, rel, raw in (
                ("stdout", f"objects/{run_id}/artifacts/stdout.bin", stdout),
                ("stderr", f"objects/{run_id}/artifacts/stderr.bin", stderr),
                ("execution", f"objects/{run_id}/artifacts/execution.json", execution_raw),
            )
        }
        # REQ-WP-094：外部报告原件与执行原始字节同等对待，一并归档并计入 SHA。
        for spec in report_specs:
            rel = f"objects/{run_id}/artifacts/{spec['artifact']}"
            artifact_bytes[rel] = spec["raw"]
            artifacts[spec["artifact"]] = {
                "path": rel, "sha256": _sha(spec["raw"]), "size": len(spec["raw"]),
            }
        data = {
            "title": f"Execution of {case.get('title') or test_case_id}",
            "content": "",
            "metadata": {"executor": "subprocess", "shell": False},
            "test_case_id": test_case_id, "test_case_revision": case["revision"],
            "test_case_sha256": case["sha256"],
            "test_case_content_sha256": case["content_sha256"],
            "test_case_title_sha256": _sha(str(case.get("title") or "").encode()),
            "test_case_metadata_sha256": _sha(_canonical(case.get("metadata") or {})),
            "test_case_definition_sha256": case["definition_sha256"],
            "argv": list(argv), "exit_code": exit_code, "execution_status": status,
            "duration_s": duration, "timeout_s": timeout, "artifacts": artifacts,
            "commit_sha": commit_sha, "tool_versions": versions, "env": env_snapshot,
            "provenance_incomplete": provenance_incomplete, "execution_mode": execution_mode,
            "retry_of": retry_of, "attempt": attempt,
            "tool_status": tool_status,
            # REQ-WP-134：声明测试层级时按层级归属 BP；未声明时沿用用例映射。
            "test_level": level, "process_area": run_area, "bp": run_bp,
            # REQ-WP-098：派生指标随附来源报告与工具版本；明细见 execution.json 原件。
            "external_reports": [
                {k: v for k, v in entry.items() if k != "findings"}
                for entry in parsed_reports
            ],
        }

        def validate_run(candidate):
            latest = self.store._load_current_unlocked(test_case_id)
            if expected_revision is not None and latest["revision"] != expected_revision:
                raise RevisionConflict("TestCase changed while the process was running")
            if latest["definition_sha256"] != case["definition_sha256"]:
                raise RevisionConflict("TestCase definition changed while the process was running")
            for stream, meta in candidate["artifacts"].items():
                raw = artifact_bytes[meta["path"]]
                if _sha(raw) != meta["sha256"] or len(raw) != meta["size"]:
                    raise IntegrityError(f"Raw {stream} changed before commit")

        try:
            run = self.store.create(
                "TestRun", data, actor=actor or "", object_id=run_id, status=status,
                artifact_bytes=artifact_bytes, event_type="test-executed",
                details={"status": status, "exit_code": exit_code}, validator=validate_run,
            )
        finally:
            for path in (stdout_path, stderr_path):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
            try:
                staging.rmdir()
                staging.parent.rmdir()
            except OSError:
                pass
        # REQ-WP-056：真实执行后自动建立 TestCase ↔ TestRun 双向版本化链接，
        # 避免执行证据与用例脱钩而需要人工补链。
        self._link_run_to_case(test_case_id, run["id"], actor)
        return self.store.get(run["id"])

    def _link_run_to_case(self, case_id: str, run_id: str, actor: Any = None) -> None:
        case = self.store.get(case_id)
        if any(link.get("target_id") == run_id for link in case.get("links", []) or []):
            return
        self.link(case_id, run_id, case["revision"], actor=actor)

    def read_raw(self, run_id: str, stream: str) -> bytes:
        return self.store.read_raw(run_id, stream)

    def freeze_baseline(self, title: str, member_ids: list[str], actor: dict,
                        expected_revisions: dict[str, int] | None = None) -> dict:
        if str((actor or {}).get("role") or "") not in BASELINE_ROLES or not _actor_id(actor):
            raise PermissionError("Baseline freeze requires admin or quality_manager")
        if not str(title or "").strip() or not isinstance(member_ids, list) or not member_ids:
            raise ValidationError("Baseline title and non-empty member_ids are required")
        if len(set(member_ids)) != len(member_ids):
            raise ValidationError("Duplicate baseline member")
        expected_revisions = expected_revisions or {}
        with self.store.locked(recover=True):
            self.store._verify_integrity_unlocked()
            members = []
            currents = []
            for object_id in member_ids:
                item = self.store._load_current_unlocked(object_id)
                if object_id in expected_revisions and item["revision"] != int(expected_revisions[object_id]):
                    raise RevisionConflict(f"Baseline member revision conflict: {object_id}")
                if item.get("status") != "APPROVED":
                    raise InvalidTransition(f"Baseline member must be currently APPROVED: {object_id}")
                # REQ-WP-210：在锁内重算 BLOCKING 证据缺口，禁止把损坏、漂移或
                # 当前定义未通过校验的对象冻结进基线；失败由 WAL 保证无半成品。
                blocking_findings = (
                    self._validate_run(item, None, unlocked=True)
                    if item["object_type"] == "TestRun"
                    else self._evidence_findings(item, unlocked=True)
                )
                if blocking_findings:
                    raise IntegrityError(json.dumps({
                        "message": f"Baseline member has blocking gaps: {object_id}",
                        "findings": blocking_findings,
                    }, ensure_ascii=False))
                approval = next((r for r in reversed(item.get("reviews", []) or [])
                                 if r.get("decision") == "APPROVED" and r.get("revision") == item["revision"]
                                 and r.get("record_sha256") == item["record_sha256"]), None)
                if approval is None:
                    raise IntegrityError(f"Approval does not bind current member revision: {object_id}")
                # REQ-WP-049：无有效决策签名的批准不得纳入基线。
                approval_body = {
                    k: v for k, v in approval.items() if k not in _SIGNATURE_EXCLUDED
                }
                signed = signing.state(
                    approval.get("decision_signature"), approval_body, _SIGNATURE_EXCLUDED,
                )
                if not signed["signed"]:
                    raise IntegrityError(f"Approval lacks a decision signature: {object_id}")
                if not signed["signature_valid"]:
                    raise IntegrityError(f"Approval signature is invalid: {object_id}")
                # REQ-WP-096：溯源不完整的执行证据不得进入基线。
                if item.get("provenance_incomplete"):
                    raise IntegrityError(f"Baseline member lacks provenance anchors: {object_id}")
                # REQ-WP-191：仅执行类产物校验 execution_mode；文档类对象不适用。
                if item["object_type"] == "TestRun" and item.get("execution_mode") != "REAL":
                    raise IntegrityError(f"Baseline member is not a real execution: {object_id}")
                # REQ-WP-096：成员依赖的执行证据若溯源不完整，该成员同样不得入基线，
                # 否则基线会固化"结果对应哪版代码、哪个工具都说不清"的证据。
                # 关联关系以 TestRun.test_case_id 为准（与机器校验的证据归集口径一致）。
                for run in self._runs_for_case(object_id, unlocked=True):
                    if run.get("provenance_incomplete"):
                        raise IntegrityError(
                            f"Baseline member relies on incomplete-provenance execution: {run['id']}"
                        )
                    # REQ-WP-191/193：非真实执行或工具不可用的证据不得进入基线。
                    if run.get("execution_mode") != "REAL":
                        raise IntegrityError(
                            f"Baseline member relies on non-real execution: {run['id']} "
                            f"({run.get('execution_mode')})"
                        )
                    if run.get("tool_status") == "TOOL_UNAVAILABLE":
                        raise IntegrityError(
                            f"Baseline member relies on unavailable tool: {run['id']}"
                        )
                members.append({
                    "object_id": object_id, "object_type": item["object_type"],
                    "revision": item["revision"], "sha256": item["sha256"],
                    "content_sha256": item["content_sha256"], "title": item.get("title"),
                })
                currents.append(item)
            baseline_id = f"BL-{uuid.uuid4().hex[:16]}"
            frozen_by = _actor_id(actor)
            sod_warnings = []
            if all(str(item.get("created_by") or "") == frozen_by for item in currents):
                # REQ-WP-009：这是职责分离风险提示，不阻断也不替代人工判断。
                sod_warnings.append({
                    "code": "FREEZER_AUTHORED_ALL_MEMBERS",
                    "message": "冻结人是集合内全部成员的作者；请复核职责分离风险。",
                    "frozen_by": frozen_by,
                })
            record = self.store._new_object("Baseline", {
                "title": title.strip(), "content": "Frozen exact approved member revisions",
                "metadata": {"frozen_by": frozen_by}, "members": members,
                "sod_warnings": sod_warnings,
                "process_area": "SUP.8", "bp": "SUP.8.BP3",
            }, actor, baseline_id, "BASELINED")
            current = {
                "id": baseline_id, "object_type": "Baseline", "revision": 1,
                "sha256": record["record_sha256"], "status": "BASELINED",
                "machine_check": None, "reviews": [], "test_run_ids": [],
                "updated_at": record["updated_at"], "updated_by": record["updated_by"],
            }
            entries = [{"record": record, "current": current, "event_type": "baseline-frozen"}]
            for item in currents:
                old_record = self.store._load_record_unlocked(item["id"], item["revision"])
                pointer = {k: copy.deepcopy(item.get(k)) for k in ("machine_check", "reviews", "test_run_ids")}
                pointer.update({
                    "id": item["id"], "object_type": item["object_type"],
                    "revision": item["revision"], "sha256": item["sha256"],
                    "status": "BASELINED", "updated_at": _now(), "updated_by": _actor_id(actor),
                })
                entries.append({"record": old_record, "current": pointer,
                                "event_type": "baselined", "details": {"baseline_id": baseline_id}})
            results = self.store._run_transaction(entries, actor, validator=None)
            return results[0]

    def diff_baselines(self, from_id: str, to_id: str) -> dict:
        first = self.store.get(from_id)
        second = self.store.get(to_id)
        if first["object_type"] != "Baseline" or second["object_type"] != "Baseline":
            raise ValidationError("Both ids must be baselines")
        left = {m["object_id"]: m for m in first.get("members", [])}
        right = {m["object_id"]: m for m in second.get("members", [])}
        changed = [{"object_id": oid, "from": left[oid], "to": right[oid]}
                   for oid in sorted(left.keys() & right.keys())
                   if left[oid]["revision"] != right[oid]["revision"] or left[oid]["sha256"] != right[oid]["sha256"]]
        return {
            "from": from_id, "to": to_id,
            "added": [right[oid] for oid in sorted(right.keys() - left.keys())],
            "removed": [left[oid] for oid in sorted(left.keys() - right.keys())],
            "changed": changed,
        }

    def create_defect(self, data: dict, actor: dict) -> dict:
        from yuleosh.desktop import issues
        issue_body = dict(data)
        issue_body["reported_by"] = _actor_id(actor)
        issue = issues.create_issue(self.project_id, issue_body)
        source_id = str(data.get("source_id") or "")
        metadata = {"issue_id": issue["id"]}
        if source_id:
            metadata["source_id"] = source_id
        payload = {
            "title": data.get("title"), "content": data.get("description", ""),
            "metadata": metadata, "issue_status": issue["status"],
            "process_area": data.get("process_area") or "SUP.9",
            "bp": data.get("bp") or "SUP.9.BP1",
        }
        defect = self.store.create(
            "Defect", payload, actor=actor, status="open", event_type="defect-opened",
        )
        # REQ-WP-113：缺陷与来源对象建立版本化追溯链接。
        if source_id:
            source = self.store.get(source_id)
            self.link(source_id, defect["id"], source["revision"], actor=actor)
        return self.store.get(defect["id"])

    def transition_defect(self, defect_id: str, data: dict, actor: dict) -> dict:
        from yuleosh.desktop import issues
        defect = self.store.get(defect_id)
        if defect["object_type"] != "Defect":
            raise NotFoundError("Defect not found")
        issue_id = defect["metadata"]["issue_id"]
        body = dict(data)
        if str(body.get("status") or "").lower() == "verified":
            body["actor_id"] = _actor_id(actor)
            body["signer_role"] = str(actor.get("role") or "")
            body["verified_by"] = _actor_id(actor)
        else:
            body.pop("actor_id", None)
            body.pop("signer_role", None)
        issue = issues.transition(self.project_id, issue_id, body)
        return self.store.transition(
            defect_id, defect["revision"], {"status": issue["status"], "issue": issue},
            actor=actor, event_type="defect-transition", details={"status": issue["status"]},
        )

    def exception_queue(self) -> dict:
        items = []
        counts = {category: 0 for category in QUEUE_CATEGORIES}
        level_counts = {level: 0 for level in QUEUE_LEVELS}
        objects_by_id: dict[str, dict] = {}

        def add(category, object_id=None, message=""):
            counts[category] += 1
            level = next(
                name for name, categories in QUEUE_LEVELS.items() if category in categories
            )
            level_counts[level] += 1
            current = objects_by_id.get(str(object_id or "")) or {}
            entry = {
                "category": category, "object_id": object_id, "message": message,
                "level": level, "severity": level,
                "title": current.get("title") or object_id or "项目级证据完整性",
                "status": current.get("status") or "UNKNOWN",
                "kind": current.get("object_type") or "Project",
                "object_revision": current.get("revision"),
                "suggested_action": QUEUE_ACTIONS[category],
                "effect": {
                    "BLOCKING": "阻断相关提交与基线冻结",
                    "PENDING": "按对象生命周期处理；不单独视为合规或放行结论",
                    "INFO": "仅提示，不阻断状态流转",
                }[level],
                "evidence": (
                    {"kind": "test_run_raw", "run_id": object_id,
                     "api": f"/workproducts/test-runs/{object_id}/raw"}
                    if current.get("object_type") == "TestRun"
                    else {"kind": "workproduct", "object_id": object_id,
                          "revision": current.get("revision")}
                ),
            }
            items.append(entry)

        try:
            self.store.verify_integrity()
            objects = self.store.list()
            objects_by_id = {item["id"]: item for item in objects}
        except IntegrityError as exc:
            add("EVIDENCE_INTEGRITY", message=str(exc))
            return {
                "items": items, "queue": items, "counts": counts,
                "level_counts": level_counts, "total": len(items),
            }
        for item in objects:
            status = item.get("status")
            # 撤回只退出活动工作面；其修订、事件和撤回理由仍可审计。
            if status == "WITHDRAWN":
                continue
            if status == "STALE":
                add("STALE", item["id"], "Linked evidence changed")
            # REQ-WP-127：溯源不完整的执行归入证据完整性，不新增第 11 类。
            if item["object_type"] == "TestRun" and item.get("provenance_incomplete"):
                add("EVIDENCE_INTEGRITY", item["id"],
                    "Execution lacks commit/tool provenance anchors")
            # REQ-WP-126：AI 生成且尚未被人工接管的材料必须可被单独筛出。
            meta = item.get("metadata") or {}
            if (
                status in ("DRAFT", "AI_DRAFT")
                and meta.get("ai_provenance")
                and not meta.get("human_takeover")
            ):
                add("AI_UNREVIEWED", item["id"],
                    "AI-generated candidate awaiting human takeover")
            # REQ-WP-125/019：缺少过程域/BP 映射，无法进入 ASPICE 过程域视图。
            if item["object_type"] in (
                "Requirement", "DesignItem", "Architecture", "Component",
                "CodeChange", "TestCase", "Release",
            ):
                if not item.get("process_area") or not item.get("bp"):
                    add("BP_UNMAPPED", item["id"],
                        "No process_area/bp mapping; cannot enter the ASPICE BP view")
            if item["object_type"] == "TestRun" and status != "PASS":
                add("TEST_FAILED", item["id"], f"Real execution result: {status}")
            check = item.get("machine_check") or {}
            # REQ-WP-073：不信任持久化的绿色标记，按当前定义重算。
            recomputed = machine_findings(item) if item["object_type"] in DETAILED_DOCUMENT_TYPES else []
            if recomputed or not check.get("ok") or check.get("findings") \
                    or check.get("definition_sha256") != item["definition_sha256"]:
                if item["object_type"] in DETAILED_DOCUMENT_TYPES:
                    add("CHECK_FAILED", item["id"], "Machine check does not cover the current definition")
            if status == "REJECTED":
                add("REJECTED", item["id"], "Human review rejected this revision")
            if status == "READY_FOR_REVIEW":
                add("REVIEW_PENDING", item["id"], "Awaiting attributable human review")
            if item["object_type"] in (
                "Requirement", "DesignItem", "Architecture", "Component", "CodeChange", "TestCase",
            ) and not item.get("links"):
                add("MISSING_TRACE", item["id"], "No versioned trace links")
            for link in item.get("links", []) or []:
                findings = self._validate_link(item, link, unlocked=False)
                if findings:
                    add("TRACE_DRIFT", item["id"], findings[0]["message"])
        # 问题记录损坏同样属于证据完整性异常：逐文件上报，单个坏文件不拖垮队列。
        from yuleosh.desktop import issues
        try:
            issue_report = issues.scan_issues(self.project_id)
        except (FileNotFoundError, OSError):
            issue_report = {"integrity_errors": []}
        for entry in issue_report["integrity_errors"]:
            add("EVIDENCE_INTEGRITY", entry.get("id"),
                f"Corrupt issue record: {entry['details']['error']}")
        level_order = {"BLOCKING": 0, "PENDING": 1, "INFO": 2}
        items.sort(key=lambda entry: (
            level_order[entry["level"]], QUEUE_CATEGORIES.index(entry["category"]),
            str(entry.get("object_id") or ""),
        ))
        return {
            "items": items, "queue": items, "counts": counts,
            "level_counts": level_counts, "total": len(items),
            "note": "等级表示处置影响，不是质量评分或 ASPICE 合规结论",
        }

    def aspice_mapping(self, profile_dir: str | os.PathLike[str] | None = None) -> dict:
        # REQ-WP-130/134~139：BP 清单来自版本化 profile，视图只陈述证据与缺口。
        from yuleosh.evidence.aspice_view import build_aspice_view
        return build_aspice_view(
            [item for item in self.store.list() if item.get("status") != "WITHDRAWN"],
            project_dir=self.project_dir, profile_dir=profile_dir,
        )
