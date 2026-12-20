# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Problem-resolution management (ASPICE SUP.9 minimal loop).

Issues/defects are first-class on-disk entities stored under::

    {project}/.osh/issues/{ISSUE-ID}.json

Each issue carries a severity, owner, root-cause analysis, resolution, and
a verification record.  The lifecycle is::

    open -> analyzed -> resolved -> verified -> closed
    open -> rejected (wontfix)

Fail-closed: an issue can only reach ``closed`` after ``verified`` (a fix
that was never verified does not count as resolved evidence).
"""

from __future__ import annotations

import copy
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from yuleosh.desktop import signature as signing, workspace

ISSUE_DIR = Path(".osh") / "issues"

STATUSES = ("open", "analyzed", "resolved", "verified", "closed", "rejected")

# 问题验证签名绑定根因/解决/验证内容；派生字段排除，避免状态流转使签名失效。
_ISSUE_SIGNATURE_EXCLUDED = (
    "status", "updated_at", "verified_by", "closed_at", "verification_signature",
)

_TRANSITIONS = {
    "open": {"analyzed", "rejected"},
    "analyzed": {"resolved", "rejected"},
    "resolved": {"verified", "analyzed"},
    "verified": {"closed"},
    "closed": set(),
    "rejected": set(),
}

SEVERITIES = ("low", "medium", "high", "critical")


class InvalidTransition(ValueError):
    """Raised when an issue status transition is not allowed."""


def _issue_dir(project_id: str, create: bool = False) -> Path:
    d = workspace._project_dir(project_id) / ISSUE_DIR
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def _issue_path(project_id: str, issue_id: str) -> Path:
    if not issue_id or ".." in issue_id or "/" in issue_id or "\\" in issue_id:
        raise ValueError(f"Invalid issue id: {issue_id}")
    return _issue_dir(project_id) / f"{issue_id}.json"


def _now() -> str:
    return datetime.now().isoformat()


def _new_id() -> str:
    return f"ISSUE-{datetime.now():%Y%m%d}-{uuid.uuid4().hex[:6]}"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


# ── Public API ────────────────────────────────────────────────────────────

def _integrity_error(path: Path, error: Exception) -> dict:
    return {
        "id": path.stem,
        "kind": "Defect",
        "title": path.stem,
        "status": "CORRUPT",
        "anomaly": "EVIDENCE_INTEGRITY",
        "priority": 0,
        "revision": None,
        "content_sha256": None,
        "details": {"error": f"{path}: {error}"},
    }


def scan_issues(project_id: str) -> dict:
    """Return valid issue summaries alongside per-file integrity failures."""
    workspace._load_meta(project_id)
    d = _issue_dir(project_id)
    result = {"issues": [], "integrity_errors": []}
    if not d.is_dir():
        return result
    for f in sorted(d.glob("*.json")):
        try:
            data = _load(f)
            if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not data["id"]:
                raise ValueError("issue record must be an object with a non-empty id")
            sig = issue_signature_state(data)
            summary = {**{k: data.get(k) for k in (
                "id", "title", "severity", "status", "owner",
                "created_at", "closed_at", "links", "test_run_id",
            )}, "kind": "Defect", "signed": sig["signed"],
                "signature_valid": sig["signature_valid"],
                "content_changed": sig["content_changed"],
                "signer_role": sig["signer_role"]}
            summary["links"] = copy.deepcopy(data.get("links") or [])
            summary["test_run_id"] = data.get("test_run_id") or ""
            result["issues"].append(summary)
        except (json.JSONDecodeError, OSError, AttributeError, TypeError, ValueError) as exc:
            result["integrity_errors"].append(_integrity_error(f, exc))
    return result


def list_issues(project_id: str) -> list[dict]:
    return scan_issues(project_id)["issues"]


def create_issue(project_id: str, body: dict[str, Any]) -> dict:
    workspace._load_meta(project_id)
    title = (body.get("title") or "").strip()
    if not title:
        raise ValueError("title is required")
    severity = (body.get("severity") or "medium").strip().lower()
    if severity not in SEVERITIES:
        severity = "medium"
    links = body.get("links")
    if links is None:
        links = []
    if not isinstance(links, list):
        raise ValueError("links must be a list")
    test_run_id = body.get("test_run_id")
    if test_run_id is None:
        test_run_id = ""
    if not isinstance(test_run_id, str):
        raise ValueError("test_run_id must be a string or empty")

    issue_id = _new_id()
    issue = {
        "id": issue_id,
        "kind": "Defect",
        "title": title,
        "description": (body.get("description") or "").strip(),
        "links": copy.deepcopy(links),
        "test_run_id": test_run_id.strip(),
        "severity": severity,
        "status": "open",
        "owner": (body.get("owner") or "unassigned").strip(),
        "reported_by": (body.get("reported_by") or "local").strip(),
        "verified_by": "",
        "root_cause": "",
        "resolution": "",
        "verification": "",
        "created_at": _now(),
        "updated_at": _now(),
        "closed_at": None,
    }
    _save(_issue_path(project_id, issue_id), issue)
    return issue


def get_issue(project_id: str, issue_id: str) -> dict:
    workspace._load_meta(project_id)
    path = _issue_path(project_id, issue_id)
    if not path.is_file():
        raise FileNotFoundError(f"Issue not found: {issue_id}")
    data = _load(path)
    signature = issue_signature_state(data)
    data["kind"] = "Defect"
    data["links"] = copy.deepcopy(data.get("links") or [])
    data["test_run_id"] = data.get("test_run_id") or ""
    data["signature"] = signature
    return data


def issue_signature_state(issue: dict) -> dict:
    """校验问题验证签名：未签名 / 有效 / 内容已变更。"""
    return signing.state(
        issue.get("verification_signature"), issue, _ISSUE_SIGNATURE_EXCLUDED
    )


def transition(project_id: str, issue_id: str, body: dict[str, Any]) -> dict:
    """Transition an issue's status.

    Depending on the target status, ``body`` may carry:
      * analyzed → ``root_cause``
      * resolved → ``resolution``
      * verified → ``verification``
    """
    workspace._load_meta(project_id)
    path = _issue_path(project_id, issue_id)
    if not path.is_file():
        raise FileNotFoundError(f"Issue not found: {issue_id}")
    issue = _load(path)

    target = (body.get("status") or "").strip().lower()
    if target not in STATUSES:
        raise ValueError(f"Invalid issue status: {target}")

    current = issue.get("status", "open")
    if target not in _TRANSITIONS.get(current, set()):
        raise InvalidTransition(f"Invalid issue transition: {current} -> {target}")

    now = _now()
    issue["status"] = target
    issue["updated_at"] = now

    if target == "analyzed":
        issue["root_cause"] = (body.get("root_cause") or issue.get("root_cause") or "").strip()
    elif target == "resolved":
        issue["resolution"] = (body.get("resolution") or issue.get("resolution") or "").strip()
    elif target == "verified":
        issue["verification"] = (body.get("verification") or issue.get("verification") or "").strip()
        issue["verified_by"] = (body.get("verified_by") or "local").strip()
        actor_id = (body.get("actor_id") or "").strip()
        if actor_id:
            issue["verification_signature"] = signing.build(
                "issue-verification", issue["id"], issue, _ISSUE_SIGNATURE_EXCLUDED,
                actor_id, (body.get("signer_role") or "admin").strip(),
            )
    elif target == "closed":
        # Fail-closed: must be verified before closing.
        if current != "verified":
            raise InvalidTransition("Issue must be verified before closing")
        issue["closed_at"] = now

    _save(path, issue)
    return issue


def export_report(project_id: str) -> str:
    """Export an issue-log markdown to ``.osh/evidence/issue-report.md``."""
    workspace._load_meta(project_id)
    issues = list_issues(project_id)
    proj_name = workspace._load_meta(project_id).get("name", project_id)

    lines = [
        f"# Issue Report — {proj_name}",
        "",
        f"> Generated: {_now()}",
        f"> Issues: {len(issues)}",
        "",
        "| ID | Title | Severity | Status | Owner |",
        "|---|---|---|---|---|",
    ]
    for i in issues:
        lines.append(
            f"| {i['id']} | {i['title']} | {i['severity']} | "
            f"{i['status']} | {i['owner']} |"
        )
    lines.append("")

    for i in issues:
        full = get_issue(project_id, i["id"])
        lines.append(f"## {i['id']}: {i['title']}")
        lines.append("")
        lines.append(f"- Severity: {full['severity']}")
        lines.append(f"- Status: {full['status']}")
        lines.append(f"- Owner: {full['owner']}")
        if full.get("description"):
            lines.append(f"- Description: {full['description']}")
        if full.get("root_cause"):
            lines.append(f"- Root Cause: {full['root_cause']}")
        if full.get("resolution"):
            lines.append(f"- Resolution: {full['resolution']}")
        if full.get("verification"):
            lines.append(f"- Verification: {full['verification']}")
        lines.append("")

    out = workspace._project_dir(project_id) / ".osh" / "evidence" / "issue-report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    return str(out)
