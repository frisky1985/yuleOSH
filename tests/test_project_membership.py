"""M2.2：严格模式下项目归属隔离，复用组织成员语义。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from yuleosh.api import desktop


A = {"user_id": "a", "email": "a@example.test", "role": "developer", "org_id": "org-1"}
B = {"user_id": "b", "email": "b@example.test", "role": "reviewer", "org_id": "org-1"}
C = {"user_id": "c", "email": "c@example.test", "role": "developer", "org_id": "org-2"}
ADMIN = {"user_id": "root", "email": "root@example.test", "role": "admin", "org_id": "org-2"}


def _call(method, path, body=None, user=A):
    original = desktop._desktop_user
    desktop._desktop_user = lambda handler: user
    try:
        return desktop.handle_desktop(method, path, body or {}, {}, handler=SimpleNamespace(headers={}))
    finally:
        desktop._desktop_user = original


def _project(monkeypatch, tmp_path, user=A):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path))
    payload, status = _call("POST", "projects", {"name": "P"}, user=user)
    assert status == 201, payload
    return payload["project"]["id"]


def _meta_path(tmp_path, pid) -> Path:
    return tmp_path / pid / "project.json"


def test_project_records_owner_and_org(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    meta = json.loads(_meta_path(tmp_path, pid).read_text(encoding="utf-8"))
    assert meta["org_id"] == "org-1"
    assert meta["owner"] == "a"


def test_same_org_member_can_access(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")

    _, status = _call("GET", f"projects/{pid}/workproducts", user=B)
    assert status == 200


def test_other_org_is_denied(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")

    payload, status = _call("GET", f"projects/{pid}/workproducts", user=C)
    assert status == 403, payload
    assert "project" in payload["error"].lower()


def test_admin_can_access_across_orgs(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")

    _, status = _call("GET", f"projects/{pid}/workproducts", user=ADMIN)
    assert status == 200


def test_legacy_project_without_owner_is_admin_only(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    path = _meta_path(tmp_path, pid)
    meta = json.loads(path.read_text(encoding="utf-8"))
    meta.pop("org_id", None)
    meta.pop("owner", None)
    path.write_text(json.dumps(meta), encoding="utf-8")
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")

    _, denied = _call("GET", f"projects/{pid}/workproducts", user=C)
    assert denied == 403

    _, allowed = _call("GET", f"projects/{pid}/workproducts", user=ADMIN)
    assert allowed == 200


def test_non_strict_mode_keeps_demo_access(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "0")

    _, status = _call("GET", f"projects/{pid}/workproducts", user=C)
    assert status == 200


def test_numeric_org_membership_is_verified(monkeypatch, tmp_path):
    monkeypatch.setenv("OSH_HOME", str(tmp_path / "osh"))
    from yuleosh.store import Store

    store = Store()
    store.create_user(1, "b@example.test", "reviewer")

    a1 = {**A, "org_id": "1"}
    pid = _project(monkeypatch, tmp_path, user=a1)
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")

    member = {**B, "org_id": "1"}
    _, allowed = _call("GET", f"projects/{pid}/workproducts", user=member)
    assert allowed == 200

    outsider = {"user_id": "x", "email": "x@example.test", "role": "developer", "org_id": "1"}
    payload, denied = _call("GET", f"projects/{pid}/workproducts", user=outsider)
    assert denied == 403, payload
    assert "member" in payload["error"].lower()


def test_strict_mode_requires_identity_to_create_project(monkeypatch, tmp_path):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path))
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")

    payload, status = _call("POST", "projects", {"name": "P"}, user=None)
    assert status == 401, payload
