# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Quality-assurance audit workflow (ASPICE SUP.1 minimal loop).

QA audits are first-class on-disk entities stored under::

    {project}/.osh/ci/qa-audit-{AUDIT-ID}.json

so the SUP.1 compliance check (``_has_qa_records``) can consume real audit
records instead of a hand-written markdown file.

Each audit carries a scope, auditor, date, and a list of nonconformity
findings.  A finding has its own lifecycle::

    open -> acknowledged -> resolved -> closed

Findings that are never closed keep the audit ``open``; an audit is
``closed`` only when every finding is closed (fail-closed: no fake-green
"all good" without evidence of resolution).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from yuleosh.desktop import workspace

QA_DIR = Path(".osh") / "ci"

AUDIT_STATUSES = ("open", "pending_approval", "closed")
FINDING_STATUSES = ("open", "acknowledged", "resolved", "closed")

_FINDING_TRANSITIONS = {
    "open": {"acknowledged", "resolved", "closed"},
    "acknowledged": {"resolved", "closed"},
    "resolved": {"closed"},
    "closed": set(),
}

SEVERITIES = ("low", "medium", "high", "critical")

# 电子签名覆盖的审计内容：标题、范围、审计员与不符合项。
# approval / status / updated_at 是签名之后写入的派生字段，必须排除，
# 否则签名在其自身写入时就会失效。
_SIGNATURE_EXCLUDED = ("approval", "status", "updated_at")


def _content_digest(audit: dict) -> str:
    """审计内容摘要：签批所绑定的是这一版审计内容。"""
    content = {k: v for k, v in audit.items() if k not in _SIGNATURE_EXCLUDED}
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _build_signature(audit: dict, actor_id: str, role: str) -> dict:
    """构造电子签名：记录签批人、角色、时间与内容摘要。"""
    digest = _content_digest(audit)
    signed_at = _now()
    payload = {
        "audit_id": audit.get("id", ""),
        "actor_id": actor_id,
        "role": role,
        "signed_at": signed_at,
        "content_sha256": digest,
    }
    signature = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return {
        "actor_id": actor_id,
        "role": role,
        "signed_at": signed_at,
        "content_sha256": digest,
        "signature": signature,
    }


def signature_state(audit: dict) -> dict:
    """校验已有签名：未签名 / 有效 / 内容已变更。"""
    sig = (audit.get("approval") or {}).get("signature") or {}
    signed = bool(sig.get("signature"))
    current = _content_digest(audit)
    valid = bool(signed and sig.get("content_sha256") == current)
    return {
        "signed": signed,
        "signature_valid": valid,
        "content_changed": bool(signed and not valid),
        "signer_role": sig.get("role", ""),
        "signed_at": sig.get("signed_at", ""),
    }


def _qa_dir(project_id: str, create: bool = False) -> Path:
    d = workspace._project_dir(project_id) / QA_DIR
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def _audit_path(project_id: str, audit_id: str) -> Path:
    if not audit_id or ".." in audit_id or "/" in audit_id or "\\" in audit_id:
        raise ValueError(f"Invalid audit id: {audit_id}")
    return _qa_dir(project_id) / f"qa-audit-{audit_id}.json"


def _now() -> str:
    return datetime.now().isoformat()


def _new_id(prefix: str = "QA") -> str:
    return f"{prefix}-{datetime.now():%Y%m%d}-{uuid.uuid4().hex[:6]}"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _audit_status(audit: dict) -> str:
    """Derive audit status from findings and management approval.

    Lifecycle::

        open -> pending_approval (all findings closed, awaiting sign-off)
             -> closed           (explicit approval recorded)

    Fail-closed: an audit is never closed without an explicit ``approver``,
    even when it has no findings (an empty audit is not evidence of quality).
    """
    findings = audit.get("findings", [])
    approval = audit.get("approval") or {}
    findings_closed = (
        all(f.get("status") == "closed" for f in findings) if findings else True
    )
    if approval.get("approved_by") and findings_closed:
        return "closed"
    if findings and findings_closed:
        return "pending_approval"
    return "open"


# ── Public API ────────────────────────────────────────────────────────────

def list_audits(project_id: str) -> list[dict]:
    """List all QA audits (summary only, no findings body)."""
    workspace._load_meta(project_id)
    d = _qa_dir(project_id)
    audits = []
    if not d.is_dir():
        return audits
    for f in sorted(d.glob("qa-audit-*.json")):
        try:
            data = _load(f)
            sig = signature_state(data)
            audits.append({
                "id": data["id"],
                "title": data.get("title", ""),
                "auditor": data.get("auditor", ""),
                "auditor_role": data.get("auditor_role", ""),
                "scope": data.get("scope", ""),
                "date": data.get("date", ""),
                "status": _audit_status(data),
                "approved_by": (data.get("approval") or {}).get("approved_by", ""),
                "signer_role": sig["signer_role"],
                "signed": sig["signed"],
                "signature_valid": sig["signature_valid"],
                "content_changed": sig["content_changed"],
                "finding_count": len(data.get("findings", [])),
                "open_findings": sum(
                    1 for fn in data.get("findings", [])
                    if fn.get("status") != "closed"
                ),
            })
        except (json.JSONDecodeError, OSError, KeyError):
            continue
    return audits


def create_audit(project_id: str, body: dict[str, Any]) -> dict:
    """Create a QA audit record.

    body: ``title``, ``auditor``, ``scope``, optional ``findings`` list.
    """
    workspace._load_meta(project_id)
    title = (body.get("title") or "").strip()
    if not title:
        raise ValueError("title is required")

    audit_id = _new_id("QA")
    findings = []
    for f in (body.get("findings") or []):
        findings.append(_normalize_finding(f))

    audit = {
        "id": audit_id,
        "title": title,
        "auditor": (body.get("auditor") or "local").strip(),
        "auditor_role": (body.get("auditor_role") or "qa_engineer").strip(),
        "scope": (body.get("scope") or "").strip(),
        "date": body.get("date") or _now(),
        "status": "open",
        "approval": None,
        "findings": findings,
        "created_at": _now(),
        "updated_at": _now(),
    }
    audit["status"] = _audit_status(audit)
    _save(_audit_path(project_id, audit_id), audit)
    return audit


def get_audit(project_id: str, audit_id: str) -> dict:
    workspace._load_meta(project_id)
    path = _audit_path(project_id, audit_id)
    if not path.is_file():
        raise FileNotFoundError(f"Audit not found: {audit_id}")
    data = _load(path)
    data["status"] = _audit_status(data)
    data["signature"] = signature_state(data)
    return data


def add_finding(project_id: str, audit_id: str, body: dict[str, Any]) -> dict:
    """Append a nonconformity finding to an audit."""
    workspace._load_meta(project_id)
    path = _audit_path(project_id, audit_id)
    if not path.is_file():
        raise FileNotFoundError(f"Audit not found: {audit_id}")
    audit = _load(path)
    finding = _normalize_finding(body)
    audit.setdefault("findings", []).append(finding)
    audit["status"] = _audit_status(audit)
    audit["updated_at"] = _now()
    _save(path, audit)
    return finding


def transition_finding(
    project_id: str, audit_id: str, finding_id: str, body: dict[str, Any]
) -> dict:
    """Transition a finding's status through the state machine.

    body: ``status`` (target), optional ``resolution`` / ``verifier``.
    """
    workspace._load_meta(project_id)
    path = _audit_path(project_id, audit_id)
    if not path.is_file():
        raise FileNotFoundError(f"Audit not found: {audit_id}")
    audit = _load(path)

    target = (body.get("status") or "").strip().lower()
    if target not in FINDING_STATUSES:
        raise ValueError(f"Invalid finding status: {target}")

    finding = None
    for f in audit.get("findings", []):
        if f.get("id") == finding_id:
            finding = f
            break
    if finding is None:
        raise FileNotFoundError(f"Finding not found: {finding_id}")

    current = finding.get("status", "open")
    if target not in _FINDING_TRANSITIONS.get(current, set()):
        raise ValueError(
            f"Invalid finding transition: {current} -> {target}"
        )

    finding["status"] = target
    if target in ("resolved", "closed"):
        finding["resolution"] = (body.get("resolution") or finding.get("resolution") or "").strip()
        finding["resolved_at"] = _now()
    if target == "closed":
        finding["verifier"] = (body.get("verifier") or finding.get("verifier") or "local").strip()
        finding["closed_at"] = _now()
    finding["updated_at"] = _now()

    audit["status"] = _audit_status(audit)
    audit["updated_at"] = _now()
    _save(path, audit)
    return finding


def approve_audit(
    project_id: str, audit_id: str, body: dict[str, Any]
) -> dict:
    """Record management sign-off and close the audit.

    body: ``approver`` (required), optional ``role`` / ``note``.
    ``actor_id`` / ``signer_role`` 由调用方（桌面 API）注入，用于生成绑定
    审计内容的电子签名；未提供时退化为无签名批准（兼容历史调用）。

    Fail-closed: approval is rejected while any finding is still open, and
    an audit without findings still requires an explicit approver.
    """
    workspace._load_meta(project_id)
    path = _audit_path(project_id, audit_id)
    if not path.is_file():
        raise FileNotFoundError(f"Audit not found: {audit_id}")
    audit = _load(path)

    approver = (body.get("approver") or "").strip()
    if not approver:
        raise ValueError("approver is required")
    findings = audit.get("findings", [])
    if findings and not all(f.get("status") == "closed" for f in findings):
        raise ValueError("All findings must be closed before approval")

    approval = {
        "approved_by": approver,
        "role": (body.get("role") or "qa_lead").strip(),
        "note": (body.get("note") or "").strip(),
        "approved_at": _now(),
    }
    actor_id = (body.get("actor_id") or "").strip()
    if actor_id:
        approval["signature"] = _build_signature(
            audit, actor_id, (body.get("signer_role") or "admin").strip()
        )
    audit["approval"] = approval
    audit["status"] = _audit_status(audit)
    audit["updated_at"] = _now()
    _save(path, audit)
    return audit


def export_report(project_id: str) -> str:
    """Export a QA audit summary markdown to ``.osh/evidence/qa-audit-report.md``.

    Returns the file path.
    """
    workspace._load_meta(project_id)
    audits = list_audits(project_id)
    proj_name = workspace._load_meta(project_id).get("name", project_id)

    lines = [
        f"# QA Audit Report — {proj_name}",
        "",
        f"> Generated: {_now()}",
        f"> Audits: {len(audits)}",
        "",
        "## Summary",
        "",
        "| Audit ID | Title | Status | Findings | Open |",
        "|---|---|---|---|---|",
    ]
    for a in audits:
        lines.append(
            f"| {a['id']} | {a['title']} | {a['status']} | "
            f"{a['finding_count']} | {a['open_findings']} |"
        )
    lines.append("")

    for a in audits:
        full = get_audit(project_id, a["id"])
        lines.append(f"## {a['id']}: {a['title']}")
        lines.append("")
        lines.append(f"- Auditor: {full.get('auditor', '')}")
        lines.append(f"- Scope: {full.get('scope', '')}")
        lines.append(f"- Date: {full.get('date', '')}")
        approval = full.get("approval") or {}
        if approval.get("approved_by"):
            sig = full.get("signature") or {}
            if sig.get("signature_valid"):
                validity = "有效"
            elif sig.get("signed"):
                validity = "内容已变更，需重签"
            else:
                validity = "未签名"
            lines.append(
                f"- Approved by: {approval.get('approved_by')} "
                f"({approval.get('role', '')}) at {approval.get('approved_at', '')}"
                f" · 签名：{validity}"
            )
        lines.append("")
        if full.get("findings"):
            lines.append("| Finding | Severity | Status | Description |")
            lines.append("|---|---|---|---|")
            for f in full["findings"]:
                lines.append(
                    f"| {f['id']} | {f.get('severity','')} | {f['status']} | "
                    f"{f.get('description','')} |"
                )
        else:
            lines.append("_No findings._")
        lines.append("")

    out = workspace._project_dir(project_id) / ".osh" / "evidence" / "qa-audit-report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    return str(out)


# ── Helpers ───────────────────────────────────────────────────────────────

def _normalize_finding(body: dict[str, Any]) -> dict:
    desc = (body.get("description") or body.get("title") or "").strip()
    if not desc:
        raise ValueError("finding description is required")
    severity = (body.get("severity") or "medium").strip().lower()
    if severity not in SEVERITIES:
        severity = "medium"
    return {
        "id": body.get("id") or _new_id("FN"),
        "description": desc,
        "severity": severity,
        "status": "open",
        "assigned_to": (body.get("assigned_to") or "unassigned").strip(),
        "created_at": _now(),
        "updated_at": _now(),
    }
