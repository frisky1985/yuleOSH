"""PR2：工作产品治理动作的端点级权限矩阵回归。

只固化既有授权语义，不改变生产逻辑；若矩阵与实际行为不符，说明门禁存在缺陷。
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from yuleosh.api import desktop


HEADINGS = ("需求背景", "功能需求", "接口与约束", "验收标准", "风险与假设")


def document():
    return "# Requirement\n\n" + "\n\n".join(
        f"## {heading}\n\n{heading}：" + "这是可核验的工程细节与约束。" * 35
        for heading in HEADINGS
    )


def _user(role: str) -> dict:
    return {"user_id": f"{role}-1", "email": f"{role}@example.test", "role": role}


DEV = _user("developer")
REVIEWER = _user("reviewer")
QM = _user("quality_manager")
ADMIN = _user("admin")
AUDITOR = _user("auditor")
VIEWER = _user("viewer")
ANONYMOUS = None


def _project(monkeypatch, tmp_path, name="P"):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path))
    payload, status = desktop.handle_desktop("POST", "projects", {"name": name}, {})
    assert status == 201
    return payload["project"]["id"]


def _call(pid, method, tail, body=None, user=DEV):
    path = f"projects/{pid}/workproducts/{tail}".rstrip("/")
    original = desktop._desktop_user
    desktop._desktop_user = lambda handler: user
    try:
        return desktop.handle_desktop(method, path, body or {}, {}, handler=SimpleNamespace(headers={}))
    finally:
        desktop._desktop_user = original


def _create(pid, user=DEV, kind="Requirement", **extra):
    body = {"object_type": kind, "title": f"{kind}-{user['role'] if user else 'anon'}", "content": document()}
    body.update(extra)
    payload, status = _call(pid, "POST", "", body, user=user)
    assert status == 201, payload
    return payload["workproduct"]


def _ready_for_review(pid, user=DEV):
    obj = _create(pid, user)
    payload, status = _call(
        pid, "POST", f"{obj['id']}/machine-check", {"expected_revision": obj["revision"]}, user=user,
    )
    assert status == 200, payload
    current = payload["workproduct"]
    payload, status = _call(
        pid, "POST", f"{obj['id']}/submit", {"expected_revision": current["revision"]}, user=user,
    )
    assert status == 200, payload
    return obj["id"], payload["workproduct"]["revision"]


def _approved(pid):
    obj_id, revision = _ready_for_review(pid)
    payload, status = _call(
        pid, "POST", f"{obj_id}/review",
        {"expected_revision": revision, "decision": "APPROVED", "comment": "批准"},
        user=REVIEWER,
    )
    assert status == 200, payload
    return obj_id


def _acceptance_record(reviewer_id: str) -> dict:
    start = datetime.now(timezone.utc)
    return {
        "reviewer": {
            "id": reviewer_id, "role": "QA Lead",
            "independent": True, "attestation": "本人未参与该项目实现，独立完成评审。",
        },
        "started_at": start.isoformat(),
        "ended_at": (start + timedelta(minutes=30)).isoformat(),
        "scope": ["AC-32"],
        "steps": [{"action": "复算审核包", "observed": "全部条目 SHA 一致"}],
        "blockers": [],
        "findings": [],
        "artifacts": [{"path": "docs/acceptance/audit-pack.zip", "sha256": "a" * 64}],
    }


@pytest.mark.parametrize("user,expected", [
    (ADMIN, 201), (DEV, 201),
    (REVIEWER, 403), (QM, 403), (AUDITOR, 403), (VIEWER, 403),
    (ANONYMOUS, 401),
])
def test_create_requires_code_edit(monkeypatch, tmp_path, user, expected):
    pid = _project(monkeypatch, tmp_path)
    _, status = _call(
        pid, "POST", "",
        {"object_type": "Requirement", "title": "t", "content": document()},
        user=user,
    )
    assert status == expected


@pytest.mark.parametrize("user,expected", [
    (ADMIN, 200), (DEV, 200),
    (REVIEWER, 403), (QM, 403), (AUDITOR, 403), (VIEWER, 403),
    (ANONYMOUS, 401),
])
def test_machine_check_requires_code_edit(monkeypatch, tmp_path, user, expected):
    pid = _project(monkeypatch, tmp_path)
    obj = _create(pid)
    _, status = _call(
        pid, "POST", f"{obj['id']}/machine-check",
        {"expected_revision": obj["revision"]}, user=user,
    )
    assert status == expected


@pytest.mark.parametrize("user,expected", [
    (ADMIN, 200), (DEV, 200),
    (REVIEWER, 403), (QM, 403), (AUDITOR, 403), (VIEWER, 403),
    (ANONYMOUS, 401),
])
def test_submit_requires_code_edit(monkeypatch, tmp_path, user, expected):
    pid = _project(monkeypatch, tmp_path)
    obj = _create(pid)
    payload, _ = _call(
        pid, "POST", f"{obj['id']}/machine-check",
        {"expected_revision": obj["revision"]}, user=DEV,
    )
    revision = payload["workproduct"]["revision"]
    _, status = _call(
        pid, "POST", f"{obj['id']}/submit", {"expected_revision": revision}, user=user,
    )
    assert status == expected


@pytest.mark.parametrize("user,expected", [
    (ADMIN, 200), (REVIEWER, 200), (QM, 200),
    (DEV, 403), (AUDITOR, 403), (VIEWER, 403),
    (ANONYMOUS, 401),
])
def test_review_requires_review_approve(monkeypatch, tmp_path, user, expected):
    pid = _project(monkeypatch, tmp_path)
    obj_id, revision = _ready_for_review(pid)
    _, status = _call(
        pid, "POST", f"{obj_id}/review",
        {"expected_revision": revision, "decision": "APPROVED", "comment": "检查依据充分"},
        user=user,
    )
    assert status == expected


@pytest.mark.parametrize("user,expected", [
    (ADMIN, 201), (QM, 201),
    (DEV, 403), (REVIEWER, 403), (AUDITOR, 403), (VIEWER, 403),
    (ANONYMOUS, 401),
])
def test_baseline_requires_quality_manager(monkeypatch, tmp_path, user, expected):
    pid = _project(monkeypatch, tmp_path)
    obj_id = _approved(pid)
    _, status = _call(
        pid, "POST", "baselines", {"title": "BL", "member_ids": [obj_id]}, user=user,
    )
    assert status == expected


@pytest.mark.parametrize("user,expected", [
    (ADMIN, 201), (REVIEWER, 201), (QM, 201), (AUDITOR, 201),
    (DEV, 403), (VIEWER, 403),
    (ANONYMOUS, 401),
])
def test_acceptance_review_requires_evidence_export(monkeypatch, tmp_path, user, expected):
    pid = _project(monkeypatch, tmp_path)
    record = _acceptance_record(f"reviewer-{user['role'] if user else 'anon'}@example.test")
    _, status = _call(pid, "POST", "acceptance-reviews", record, user=user)
    assert status == expected


@pytest.mark.parametrize("user,expected", [
    (ADMIN, 201), (REVIEWER, 201), (QM, 201), (AUDITOR, 201),
    (DEV, 403), (VIEWER, 403),
    (ANONYMOUS, 401),
])
def test_audit_pack_requires_evidence_export(monkeypatch, tmp_path, user, expected):
    pid = _project(monkeypatch, tmp_path)
    _create(pid)
    _, status = _call(pid, "POST", "audit-pack", {}, user=user)
    assert status == expected


@pytest.mark.parametrize("user,expected", [
    (DEV, 200), (VIEWER, 200), (AUDITOR, 200),
    (ANONYMOUS, 401),
])
def test_read_requires_identity_but_not_write_role(monkeypatch, tmp_path, user, expected):
    pid = _project(monkeypatch, tmp_path)
    _, status = _call(pid, "GET", "", None, user=user)
    assert status == expected


@pytest.mark.parametrize("user,expected", [
    (ADMIN, 201), (DEV, 201),
    (REVIEWER, 403), (QM, 403), (AUDITOR, 403), (VIEWER, 403),
    (ANONYMOUS, 401),
])
def test_execute_requires_test_run(monkeypatch, tmp_path, user, expected):
    pid = _project(monkeypatch, tmp_path)
    case = _create(
        pid, kind="TestCase", content="test definition",
        steps=[
            {"action": "上电", "expected": "初始化完成"},
            {"action": "输入触发", "expected": "状态改变"},
            {"action": "读取输出", "expected": "预期结果 PASS"},
        ],
    )
    _, status = _call(
        pid, "POST", "test-runs/execute",
        {"test_case_id": case["id"], "argv": [sys.executable, "-c", "print('ok')"]},
        user=user,
    )
    assert status == expected
