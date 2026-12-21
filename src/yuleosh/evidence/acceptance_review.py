# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""独立模拟评审记录的校验与归档（REQ-WP-205）。

本模块**不产生评审结论**：它只校验"由谁、花多久、看了什么、哪些未通过"是否
填写完整且可归责，然后把记录原样归档。是否通过、能否放行仍由人判断。
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from yuleosh.evidence.workproduct_store import _sha


SCHEMA = "yuleosh-independent-review-v1"
ACCEPTANCE_DIR = Path(".osh") / "acceptance"

# REQ-WP-043 的同类约束：非归责占位符不得作为评审人。
NON_ATTRIBUTABLE = {"ai", "system", "local", "agent", "assistant", "bot", "automation"}
VERDICTS = ("PASS", "FAIL", "BLOCKED", "NOT_VERIFIED")
FINDING_ID = re.compile(r"^(REQ-WP-\d{3}|AC-\d{2})$")


class ReviewRecordError(ValueError):
    """评审记录不满足可归档要求。"""


def review_template() -> dict:
    """给独立评审人的空记录骨架；字段含义即填写要求。"""
    return {
        "schema": SCHEMA,
        "reviewer": {
            "id": "", "role": "", "independent": False,
            "attestation": "我未参与本模块的实现，本次评审由我独立完成。",
        },
        "started_at": "", "ended_at": "",
        "scope": [],
        "steps": [{"action": "", "observed": ""}],
        "blockers": [],
        "findings": [{"id": "AC-32", "verdict": "NOT_VERIFIED", "reason": "", "evidence": ""}],
        "artifacts": [{"path": "", "sha256": ""}],
        "notes": "",
    }


def _text(value: Any, field: str, minimum: int = 1) -> str:
    text = str(value or "").strip()
    if len(text) < minimum:
        raise ReviewRecordError(f"{field} 不能为空（至少 {minimum} 个字符）")
    return text


def _moment(value: Any, field: str) -> datetime:
    text = _text(value, field)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ReviewRecordError(f"{field} 必须是 ISO-8601 时间：{text}") from exc
    if parsed.tzinfo is None:
        raise ReviewRecordError(f"{field} 必须带时区，避免跨时区耗时失真")
    return parsed


def _sha256(value: Any, field: str) -> str:
    text = _text(value, field)
    if not re.fullmatch(r"[0-9a-f]{64}", text.lower()):
        raise ReviewRecordError(f"{field} 必须是 64 位十六进制 SHA-256")
    return text.lower()


def validate_review_record(record: Any) -> dict:
    """校验记录结构与可归责性，返回补充了派生字段的副本。"""
    if not isinstance(record, dict):
        raise ReviewRecordError("评审记录必须是对象")

    reviewer = record.get("reviewer")
    if not isinstance(reviewer, dict):
        raise ReviewRecordError("reviewer 必须是对象")
    reviewer_id = _text(reviewer.get("id"), "reviewer.id")
    if reviewer_id.lower() in NON_ATTRIBUTABLE:
        raise ReviewRecordError("评审人不得是 ai/system/local 等非归责占位符")
    if reviewer.get("independent") is not True:
        raise ReviewRecordError("必须声明 reviewer.independent=true（未参与实现）")
    role = _text(reviewer.get("role"), "reviewer.role")
    attestation = _text(reviewer.get("attestation"), "reviewer.attestation", 10)

    started = _moment(record.get("started_at"), "started_at")
    ended = _moment(record.get("ended_at"), "ended_at")
    minutes = (ended - started).total_seconds() / 60.0
    if minutes <= 0:
        raise ReviewRecordError("ended_at 必须晚于 started_at，耗时不能为零")

    steps = record.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ReviewRecordError("steps 至少需要 1 条评审动作记录")
    normalized_steps = [
        {
            "action": _text(step.get("action"), f"steps[{index}].action"),
            "observed": _text(step.get("observed"), f"steps[{index}].observed"),
        }
        for index, step in enumerate(steps)
        if isinstance(step, dict)
    ]
    if len(normalized_steps) != len(steps):
        raise ReviewRecordError("steps 的每一项都必须是对象")

    blockers = record.get("blockers") or []
    if not isinstance(blockers, list):
        raise ReviewRecordError("blockers 必须是数组（没有受阻点也要显式给出空数组）")
    normalized_blockers = [
        {"description": _text(item.get("description"), f"blockers[{index}].description")}
        for index, item in enumerate(blockers)
        if isinstance(item, dict)
    ]
    if len(normalized_blockers) != len(blockers):
        raise ReviewRecordError("blockers 的每一项都必须是对象")

    findings = record.get("findings") or []
    if not isinstance(findings, list):
        raise ReviewRecordError("findings 必须是数组")
    normalized_findings = []
    for index, item in enumerate(findings):
        if not isinstance(item, dict):
            raise ReviewRecordError(f"findings[{index}] 必须是对象")
        finding_id = _text(item.get("id"), f"findings[{index}].id").upper()
        if not FINDING_ID.fullmatch(finding_id):
            raise ReviewRecordError(f"findings[{index}].id 必须是 REQ-WP-xxx 或 AC-xx：{finding_id}")
        verdict = _text(item.get("verdict"), f"findings[{index}].verdict").upper()
        if verdict not in VERDICTS:
            raise ReviewRecordError(f"findings[{index}].verdict 必须是 {', '.join(VERDICTS)}")
        reason = _text(item.get("reason"), f"findings[{index}].reason", 5)
        evidence = str(item.get("evidence") or "").strip()
        # 判为 PASS 必须给出可复核依据，禁止"没找到证据就算通过"。
        if verdict == "PASS" and not evidence:
            raise ReviewRecordError(f"findings[{index}] 判为 PASS 时必须填 evidence")
        normalized_findings.append({
            "id": finding_id, "verdict": verdict, "reason": reason, "evidence": evidence,
        })

    artifacts = record.get("artifacts") or []
    if not isinstance(artifacts, list) or not artifacts:
        raise ReviewRecordError("artifacts 至少需要 1 项（被评审材料及其 SHA-256）")
    normalized_artifacts = [
        {
            "path": _text(item.get("path"), f"artifacts[{index}].path"),
            "sha256": _sha256(item.get("sha256"), f"artifacts[{index}].sha256"),
        }
        for index, item in enumerate(artifacts)
        if isinstance(item, dict)
    ]
    if len(normalized_artifacts) != len(artifacts):
        raise ReviewRecordError("artifacts 的每一项都必须是对象")

    scope = record.get("scope") or []
    if not isinstance(scope, list):
        raise ReviewRecordError("scope 必须是数组")
    normalized_scope = [
        str(item).strip().upper() for item in scope
        if FINDING_ID.fullmatch(str(item).strip().upper())
    ]
    if len(normalized_scope) != len(scope):
        raise ReviewRecordError("scope 只能包含 REQ-WP-xxx 或 AC-xx 编号")

    return {
        "schema": SCHEMA,
        "reviewer": {
            "id": reviewer_id, "role": role, "independent": True, "attestation": attestation,
        },
        "started_at": started.isoformat(),
        "ended_at": ended.isoformat(),
        "duration_minutes": round(minutes, 1),
        "scope": normalized_scope,
        "steps": normalized_steps,
        "blockers": normalized_blockers,
        "findings": normalized_findings,
        "artifacts": normalized_artifacts,
        "counts": {
            "steps": len(normalized_steps),
            "blockers": len(normalized_blockers),
            "pass": sum(1 for item in normalized_findings if item["verdict"] == "PASS"),
            "fail": sum(1 for item in normalized_findings if item["verdict"] == "FAIL"),
            "blocked": sum(1 for item in normalized_findings if item["verdict"] == "BLOCKED"),
            "not_verified": sum(1 for item in normalized_findings
                                if item["verdict"] == "NOT_VERIFIED"),
        },
        "notes": str(record.get("notes") or ""),
        # 记录本身不是验收结论：是否通过由后续人工评审会决定。
        "conclusion": None,
    }


def archive_review_record(project_dir: str | os.PathLike[str], record: Any) -> dict:
    """校验后归档为不可变文件；同名不覆盖。"""
    normalized = validate_review_record(record)
    directory = Path(project_dir).resolve() / ACCEPTANCE_DIR
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    name = f"independent-review-{stamp}-{uuid.uuid4().hex[:8]}.json"
    raw = (json.dumps(normalized, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    path = directory / name
    with path.open("xb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
    return {
        "path": (ACCEPTANCE_DIR / name).as_posix(),
        "sha256": _sha(raw),
        "size": len(raw),
        "duration_minutes": normalized["duration_minutes"],
        "counts": normalized["counts"],
        "record": normalized,
    }


def list_review_records(project_dir: str | os.PathLike[str]) -> list[dict]:
    """枚举已归档的独立评审记录（按文件名倒序，最新在前）。"""
    directory = Path(project_dir).resolve() / ACCEPTANCE_DIR
    if not directory.is_dir():
        return []
    records = []
    for path in sorted(directory.glob("independent-review-*.json"), reverse=True):
        try:
            raw = path.read_bytes()
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError):
            continue
        records.append({
            "path": (ACCEPTANCE_DIR / path.name).as_posix(),
            "sha256": _sha(raw),
            "size": len(raw),
            "reviewer": (data.get("reviewer") or {}).get("id"),
            "duration_minutes": data.get("duration_minutes"),
            "counts": data.get("counts") or {},
        })
    return records
