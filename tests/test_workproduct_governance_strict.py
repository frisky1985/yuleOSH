"""REQ-WP-204/205 治理前置：严格模式下治理动作必须可归责。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from yuleosh.api import desktop
from yuleosh.ui import auth as ui_auth
from yuleosh.ui import auth_extended


SETUP = {"user_id": "setup-1", "email": "setup@example.test", "role": "developer", "org_id": "org-1"}


def _project(monkeypatch, tmp_path):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path))
    original = desktop._desktop_user
    desktop._desktop_user = lambda handler: SETUP
    try:
        payload, status = desktop.handle_desktop("POST", "projects", {"name": "P"}, {})
    finally:
        desktop._desktop_user = original
    assert status == 201
    return payload["project"]["id"]


def _handler(token: str | None = None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return SimpleNamespace(headers=headers)


def _call(pid, method, tail, body=None, handler=None):
    path = f"projects/{pid}/workproducts/{tail}".rstrip("/")
    return desktop.handle_desktop(method, path, body or {}, {}, handler=handler)


@pytest.mark.parametrize("raw,expected", [
    ("1", True), ("true", True), ("YES", True), ("on", True),
    ("0", False), ("false", False), ("", False),
])
def test_governance_strict_flag_parsing(monkeypatch, raw, expected):
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", raw)
    assert desktop._governance_strict() is expected


def test_strict_mode_rejects_anonymous_governance(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setattr(ui_auth, "AUTH_ENABLED", False)
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")

    cases = [
        ("POST", "obj-1/review", {"expected_revision": 1, "decision": "APPROVED", "comment": "x"}),
        ("POST", "baselines", {"title": "B", "member_ids": ["obj-1"]}),
        ("POST", "acceptance-reviews", {}),
        ("POST", "audit-pack", {}),
        ("POST", "test-runs/execute", {"test_case_id": "obj-1", "argv": ["true"]}),
        # 严格模式不提供匿名读取豁免
        ("GET", "", None),
    ]
    for method, tail, body in cases:
        payload, status = _call(pid, method, tail, body, handler=_handler())
        assert status == 401, (method, tail, status, payload)
        assert payload["ok"] is False


def test_strict_mode_rejects_in_process_call_without_handler(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setattr(ui_auth, "AUTH_ENABLED", False)
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")

    payload, status = _call(
        pid, "POST", "obj-1/review",
        {"expected_revision": 1, "decision": "APPROVED", "comment": "x"},
        handler=None,
    )
    assert status == 401, payload


def test_strict_mode_allows_authenticated_actor(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setattr(ui_auth, "AUTH_ENABLED", True)
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")
    monkeypatch.setattr(
        auth_extended, "verify_token",
        lambda token: {"user_id": "dev-1", "email": "dev@example.test", "role": "developer",
                       "org_id": "org-1"},
    )

    payload, status = _call(
        pid, "POST", "",
        {"object_type": "Requirement", "title": "严格模式可创建"},
        handler=_handler("token"),
    )
    assert status == 201, payload


def test_strict_mode_allows_quality_manager_to_export_audit_pack(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setattr(ui_auth, "AUTH_ENABLED", True)
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")
    monkeypatch.setattr(
        auth_extended, "verify_token",
        lambda token: {"user_id": "qm-1", "email": "qm@example.test", "role": "quality_manager",
                       "org_id": "org-1"},
    )

    payload, status = _call(pid, "POST", "audit-pack", {}, handler=_handler("token"))
    assert status == 201, payload
    assert payload["ok"] is True


def test_strict_mode_without_token_still_rejects(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setattr(ui_auth, "AUTH_ENABLED", True)
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")

    _, status = _call(pid, "POST", "audit-pack", {}, handler=_handler())
    assert status == 401


def test_non_strict_desktop_keeps_local_dev_default(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setattr(ui_auth, "AUTH_ENABLED", False)
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "0")

    payload, status = _call(
        pid, "POST", "",
        {"object_type": "Requirement", "title": "本地开发默认可用"},
        handler=_handler(),
    )
    assert status == 201, payload
