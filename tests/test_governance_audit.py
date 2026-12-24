"""M2.4：授权拒绝必须进入不可变审计链，而不是只写日志。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from yuleosh.api import desktop
from yuleosh.ui import auth as ui_auth


DEV = {"user_id": "dev-1", "email": "dev@example.test", "role": "developer", "org_id": "org-1"}


def _project(monkeypatch, tmp_path):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path / "ws"))
    original = desktop._desktop_user
    desktop._desktop_user = lambda handler: DEV
    try:
        payload, status = desktop.handle_desktop("POST", "projects", {"name": "P"}, {})
    finally:
        desktop._desktop_user = original
    assert status == 201
    return payload["project"]["id"]


def _call(pid, method, tail, body, user=DEV):
    path = f"projects/{pid}/workproducts/{tail}".rstrip("/")
    original = desktop._desktop_user
    desktop._desktop_user = lambda handler: user
    try:
        return desktop.handle_desktop(
            method, path, body or {}, {}, handler=SimpleNamespace(headers={}),
        )
    finally:
        desktop._desktop_user = original


def _events(tmp_path) -> list[dict]:
    rows = []
    roots = [tmp_path / "data" / "audit", tmp_path / "audit"]
    for root in roots:
        for path in sorted(root.glob("*.jsonl")):
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rows.append(json.loads(line))
    return rows


def test_denied_review_is_recorded_in_audit_chain(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")

    _, status = _call(
        pid, "POST", "obj-1/review",
        {"expected_revision": 1, "decision": "APPROVED", "comment": "x"},
    )
    assert status == 403

    events = _events(tmp_path)
    denied = [e for e in events if e["action"] == "authz.denied"]
    assert len(denied) == 1
    assert denied[0]["actor"] == "dev@example.test"
    assert denied[0]["target"] == "review.approve"
    assert denied[0]["detail"]["role"] == "developer"
    assert denied[0]["hash"]


def test_non_strict_mode_does_not_write_governance_audit(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "0")

    _, status = _call(
        pid, "POST", "obj-1/review",
        {"expected_revision": 1, "decision": "APPROVED", "comment": "x"},
    )
    assert status == 403
    assert _events(tmp_path) == []
