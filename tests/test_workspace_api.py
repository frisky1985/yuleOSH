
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
def mem_store(tmp_path):
    from yuleosh.memory.store import MemoryStore
    m = MemoryStore(db_path=str(tmp_path / "api-mem.db"))
    yield m
    m.close()


@pytest.fixture()
def mgr(store, mem_store):
    return WorkspaceManager(store=store, memory_store=mem_store)


@pytest.fixture()
def use_mgr(monkeypatch, mgr):
    monkeypatch.setattr(wsapi, "get_workspace_manager", lambda: mgr)


def _call(method, path_tail, body=None, query=None):
    return wsapi.handle_workspaces(method, path_tail, body or {}, query or {}, None)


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


# ── v2: 多项目端点 ────────────────────────────────────────────────────

def test_get_project_pure_does_not_change_persisted_active(use_mgr, store, mgr):
    data, status = _call("GET", "by-project/p1")
    wid = data["data"]["workspace"]["id"]
    mgr.add_project(wid, "p2")
    mgr.set_active_project(wid, "p2")
    before = store.get_workspace(wid)["active_project_id"]
    # 纯 GET 查看 p1，不应改持久化 active
    _call("GET", f"{wid}/projects/p1")
    assert store.get_workspace(wid)["active_project_id"] == before


def test_get_project_non_member_404(use_mgr):
    data, status = _call("GET", "by-project/p1")
    wid = data["data"]["workspace"]["id"]
    data, status = _call("GET", f"{wid}/projects/ghost")
    assert status == 404


def test_post_add_project(use_mgr):
    data, status = _call("GET", "by-project/p1")
    wid = data["data"]["workspace"]["id"]
    data, status = _call("POST", f"{wid}/projects", body={"project_id": "p2"})
    assert status == 200
    assert {p["project_id"] for p in data["data"]["projects"]} >= {"p1", "p2"}


def test_post_add_duplicate_409(use_mgr):
    data, status = _call("GET", "by-project/p1")
    wid = data["data"]["workspace"]["id"]
    data, status = _call("POST", f"{wid}/projects", body={"project_id": "p1"})
    assert status == 409
    assert data["error"] == "project_already_member"


def test_post_add_missing_id_400(use_mgr):
    data, status = _call("GET", "by-project/p1")
    wid = data["data"]["workspace"]["id"]
    data, status = _call("POST", f"{wid}/projects", body={})
    assert status == 400


def test_put_active_project(use_mgr):
    data, status = _call("GET", "by-project/p1")
    wid = data["data"]["workspace"]["id"]
    _call("POST", f"{wid}/projects", body={"project_id": "p2"})
    data, status = _call("PUT", f"{wid}/active-project", body={"project_id": "p2"})
    assert status == 200
    assert data["data"]["active_project_id"] == "p2"


def test_put_active_non_member_404(use_mgr):
    data, status = _call("GET", "by-project/p1")
    wid = data["data"]["workspace"]["id"]
    data, status = _call("PUT", f"{wid}/active-project", body={"project_id": "ghost"})
    assert status == 404


def test_delete_project(use_mgr):
    data, status = _call("GET", "by-project/p1")
    wid = data["data"]["workspace"]["id"]
    _call("POST", f"{wid}/projects", body={"project_id": "p2"})
    data, status = _call("DELETE", f"{wid}/projects/p2")
    assert status == 200
    assert {p["project_id"] for p in data["data"]["projects"]} == {"p1"}


def test_memory_endpoints(use_mgr):
    data, status = _call("GET", "by-project/p1")
    wid = data["data"]["workspace"]["id"]
    # 写一条项目记忆
    data, status = _call("POST", f"{wid}/memory",
                         body={"scope": "project", "project_id": "p1", "content": "x"})
    assert status == 200
    # 拉取分区
    data, status = _call("GET", f"{wid}/memory", query={"project_id": ["p1"]})
    assert status == 200
    assert any(f["content"] == "x" for f in data["data"]["project"])
    # 共享到 workspace
    fid = data["data"]["project"][0]["id"]
    data, status = _call("POST", f"{wid}/memory/share",
                         body={"project_id": "p1", "fact_id": fid})
    assert status == 200
    data, status = _call("GET", f"{wid}/memory", query={"project_id": ["p1"]})
    assert any(f["content"] == "x" for f in data["data"]["shared"])


def test_memory_archive(use_mgr):
    data, _ = _call("GET", "by-project/p1")
    wid = data["data"]["workspace"]["id"]
    data, _ = _call("POST", f"{wid}/memory",
                    body={"scope": "project", "project_id": "p1", "content": "x"})
    fid = data["data"]["id"]

    data, status = _call("DELETE", f"{wid}/memory/{fid}",
                         query={"project_id": ["p1"]})
    assert status == 200
    assert data["data"]["status"] == "archived"

    # 归档后不再出现在面板分区（list_facts 默认排除 archived）
    data, _ = _call("GET", f"{wid}/memory", query={"project_id": ["p1"]})
    assert all(f["id"] != fid for f in data["data"]["project"])

    # 重复归档 → 409（可恢复语义，不是删除）
    _, status = _call("DELETE", f"{wid}/memory/{fid}",
                      query={"project_id": ["p1"]})
    assert status == 409

    # 撤销归档后恢复 active，并重新出现在项目分区。
    data, status = _call("POST", f"{wid}/memory/{fid}/restore",
                         query={"project_id": ["p1"]})
    assert status == 200
    assert data["data"]["status"] == "active"
    data, _ = _call("GET", f"{wid}/memory", query={"project_id": ["p1"]})
    assert any(f["id"] == fid for f in data["data"]["project"])

    # 重复恢复 → 409，不能把恢复当成无条件写入。
    _, status = _call("POST", f"{wid}/memory/{fid}/restore",
                      query={"project_id": ["p1"]})
    assert status == 409


def test_memory_archive_rejects_foreign_bank(use_mgr, mem_store):
    data, _ = _call("GET", "by-project/p1")
    wid = data["data"]["workspace"]["id"]
    other = mem_store.remember("其它项目的事实", bank_id="project:other")

    _, status = _call("DELETE", f"{wid}/memory/{other['id']}",
                      query={"project_id": ["p1"]})
    assert status == 403
    # 越权归档不得生效
    assert mem_store.get_fact(other["id"])["status"] == "active"


def test_memory_archive_requires_project_id(use_mgr):
    data, _ = _call("GET", "by-project/p1")
    wid = data["data"]["workspace"]["id"]
    _, status = _call("DELETE", f"{wid}/memory/1")
    assert status == 400
