"""M2.1：CI 服务账号只能执行，不能参与人类治理决策。"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from yuleosh.api import desktop
from yuleosh.rbac.model import check_role, get_role_from_user_info
from yuleosh.ui import auth as ui_auth


HEADINGS = ("需求背景", "功能需求", "接口与约束", "验收标准", "风险与假设")
TOKEN = "ci-service-token"


def document():
    return "# Requirement\n\n" + "\n\n".join(
        f"## {heading}\n\n{heading}：" + "这是可核验的工程细节与约束。" * 35
        for heading in HEADINGS
    )


DEV = {"user_id": "dev-1", "email": "dev@example.test", "role": "developer"}


def _project(monkeypatch, tmp_path):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path))
    payload, status = desktop.handle_desktop("POST", "projects", {"name": "P"}, {})
    assert status == 201
    return payload["project"]["id"]


def _handler(token: str | None = TOKEN):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return SimpleNamespace(headers=headers)


def _call(pid, method, tail, body=None, user=DEV):
    path = f"projects/{pid}/workproducts/{tail}".rstrip("/")
    original = desktop._desktop_user
    desktop._desktop_user = lambda handler: user
    try:
        return desktop.handle_desktop(method, path, body or {}, {}, handler=_handler())
    finally:
        desktop._desktop_user = original


def _call_real(pid, method, tail, body=None, token=TOKEN):
    path = f"projects/{pid}/workproducts/{tail}".rstrip("/")
    return desktop.handle_desktop(method, path, body or {}, {}, handler=_handler(token))


def test_service_token_resolves_to_ci_service(monkeypatch, tmp_path):
    monkeypatch.setenv("YULEOSH_CI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setattr(ui_auth, "AUTH_ENABLED", True)

    user = desktop._desktop_user(_handler(TOKEN))
    assert user is not None
    assert user["role"] == "ci_service"
    assert user["user_id"] == "ci-service"


def test_ci_service_role_permissions_are_execution_only():
    assert get_role_from_user_info({"role": "ci_service"}) == "ci_service"
    assert check_role({"role": "ci_service"}, "test", "run") is True
    assert check_role({"role": "ci_service"}, "test", "view") is True
    assert check_role({"role": "ci_service"}, "evidence", "view") is True
    assert check_role({"role": "ci_service"}, "review", "approve") is False
    assert check_role({"role": "ci_service"}, "evidence", "export") is False
    assert check_role({"role": "ci_service"}, "code", "edit") is False


def test_service_account_can_execute_but_not_govern(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setenv("YULEOSH_CI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setattr(ui_auth, "AUTH_ENABLED", True)

    case = _call(pid, "POST", "", {
        "object_type": "TestCase", "title": "case", "content": "test definition",
        "steps": [
            {"action": "上电", "expected": "初始化完成"},
            {"action": "输入触发", "expected": "状态改变"},
            {"action": "读取输出", "expected": "预期结果 PASS"},
        ],
    })[0]["workproduct"]

    payload, status = _call_real(pid, "POST", "test-runs/execute", {
        "test_case_id": case["id"], "argv": [sys.executable, "-c", "print('ok')"],
    })
    assert status == 201, payload

    for tail, body in [
        ("", {"object_type": "Requirement", "title": "x", "content": document()}),
        ("obj-1/review", {"expected_revision": 1, "decision": "APPROVED", "comment": "x"}),
        ("baselines", {"title": "BL", "member_ids": ["obj-1"]}),
        ("acceptance-reviews", {}),
        ("audit-pack", {}),
    ]:
        payload, status = _call_real(pid, "POST", tail, body)
        assert status == 403, (tail, status, payload)


def test_service_account_cannot_read_without_token(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setenv("YULEOSH_CI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setattr(ui_auth, "AUTH_ENABLED", False)
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")

    _, status = _call_real(pid, "GET", "", token=None)
    assert status == 401


def test_wrong_service_token_falls_back_to_anonymous(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setenv("YULEOSH_CI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setattr(ui_auth, "AUTH_ENABLED", False)
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")

    payload, status = _call_real(pid, "POST", "audit-pack", {}, token="not-the-token")
    assert status == 401, payload
