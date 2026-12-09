
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Workspace API 端点测试。对应验收点 A7。"""
import importlib

import pytest

from yuleosh.store import Store
from yuleosh.workspace import WorkspaceManager
import yuleosh.api.workspaces as wsapi
from yuleosh.api import router


@pytest.fixture()
def store(tmp_path):
    Store.reset()
    s = Store(str(tmp_path / "api.db"))
    yield s
    s.close()
    Store.reset()


@pytest.fixture()
def mgr(store):
    return WorkspaceManager(store=store)


@pytest.fixture()
def use_mgr(monkeypatch, mgr):
    monkeypatch.setattr(wsapi, "get_workspace_manager", lambda: mgr)


def _call(method, path_tail):
    return wsapi.handle_workspaces(method, path_tail, None, {}, None)


def test_router_registers_workspaces_handler():
    assert "workspaces" in router._LAZY_HANDLERS
    mod_name, fn_name = router._LAZY_HANDLERS["workspaces"]
    mod = importlib.import_module(mod_name)
    assert hasattr(mod, fn_name)


def test_get_by_project_returns_snapshot(use_mgr):
    data, status = _call("GET", "by-project/5")
    assert status == 200
    assert data["ok"] is True
    snap = data["data"]
    assert len(snap["columns"]) == 8
    assert snap["active_project_id"] == str(5)
    assert snap["workspace"]["id"] is not None


def test_get_by_project_accepts_string_project_id(use_mgr):
    # project_id 是 TEXT：桌面字符串 uuid / 云端整数 id 都接受，隐式建 workspace。
    data, status = _call("GET", "by-project/abc-uuid-001")
    assert status == 200
    assert data["ok"] is True
    assert data["data"]["active_project_id"] == "abc-uuid-001"


def test_get_by_project_missing_id_404(use_mgr):
    data, status = _call("GET", "by-project")
    assert status == 404


def test_method_not_allowed_405(use_mgr):
    data, status = _call("POST", "by-project/5")
    assert status == 405


def test_get_workspace_project_returns_snapshot(use_mgr, store):
    store.ensure_workspace_for_project(5)
    ws_id = store.get_workspace_by_project(5)["id"]
    data, status = _call("GET", f"{ws_id}/projects/5")
    assert status == 200
    assert data["ok"] is True
    assert len(data["data"]["columns"]) == 8
