# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""ADR-003 P2：评审结论冲突 → conflict 事件 + 人工裁决 + 阻断签批。

规则：同一 run 内 review 类步骤同时出现「通过」与「失败」= 互斥结论。
  - 幂等：同一组 claims 只落一条 open 冲突
  - 非 review 步骤的失败（如 merge-gate）不算结论冲突
  - 裁决必须给 decision + rationale，可归责；未裁决的冲突阻断基线签批
"""
import json

import pytest

import yuleosh.api.workspaces as wsapi
from yuleosh.store import Store
from yuleosh.workspace import WorkspaceManager
from yuleosh.workspace.manager import WorkspaceError, open_conflicts_for_project


@pytest.fixture()
def store(tmp_path):
    Store.reset()
    s = Store(str(tmp_path / "conflicts.db"))
    yield s
    s.close()
    Store.reset()


@pytest.fixture()
def mem_store(tmp_path):
    from yuleosh.memory.store import MemoryStore
    m = MemoryStore(db_path=str(tmp_path / "conflicts-mem.db"))
    yield m
    m.close()


@pytest.fixture()
def mgr(store, mem_store):
    return WorkspaceManager(store=store, memory_store=mem_store)


@pytest.fixture()
def use_mgr(monkeypatch, mgr):
    monkeypatch.setattr(wsapi, "get_workspace_manager", lambda: mgr)


def _step(step_id, agent, status, output_path=None):
    return {
        "step_id": step_id, "name": step_id, "agent": agent, "status": status,
        "started_at": "2026-12-13T10:00:00", "completed_at": "2026-12-13T10:01:00",
        "duration_s": 60, "error": None, "output_path": output_path,
    }


def _seed_run(store, steps, pid="p1", run_id="r1"):
    ws = store.ensure_workspace_for_project(pid)
    store.conn.execute(
        "INSERT INTO pipeline_runs (run_id, pipeline_name, op, status, started_at, "
        "snapshot, project_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (run_id, "full", "run", "completed", "2026-12-13T10:00:00",
         json.dumps({"steps": steps}), pid),
    )
    store.conn.commit()
    return ws


DISAGREE = [
    _step("development-review", "小克", "passed", "/p/dev-review.md"),
    _step("claude-review", "Claude", "failed", "/p/claude-review.md"),
]


def _call(method, path_tail, body=None, query=None, handler=None):
    return wsapi.handle_workspaces(method, path_tail, body or {}, query or {}, handler)


# ── 检测规则 ─────────────────────────────────────────────────────────

def test_detect_creates_conflict_when_reviews_disagree(mgr, store):
    ws = _seed_run(store, DISAGREE)
    data = mgr.detect_conflicts(ws["id"])
    assert len(data["conflicts"]) == 1
    c = data["conflicts"][0]
    assert c["kind"] == "conflict"
    assert c["status"] == "open"
    assert c["artifact_ref"] == "/p/claude-review.md"
    assert {(c["agent"], c["verdict"]) for c in c["claims"]} == {
        ("小克", "pass"), ("Claude", "fail")}
    assert "小克「development-review」通过" in c["text"]
    assert "Claude「claude-review」失败" in c["text"]
    assert c["resolution"] is None


def test_detect_is_idempotent(mgr, store):
    ws = _seed_run(store, DISAGREE)
    mgr.detect_conflicts(ws["id"])
    mgr.detect_conflicts(ws["id"])
    conflicts = store.list_collab_messages(ws["id"], run_id="r1", kind="conflict")
    assert len(conflicts) == 1


def test_reviews_agreeing_produce_no_conflict(mgr, store):
    ws = _seed_run(store, [
        _step("development-review", "小克", "passed", "/p/a.md"),
        _step("claude-review", "Claude", "passed", "/p/b.md"),
    ])
    assert mgr.detect_conflicts(ws["id"])["conflicts"] == []


def test_non_review_failure_is_not_conflict(mgr, store):
    ws = _seed_run(store, [
        _step("development-review", "小克", "passed", "/p/a.md"),
        _step("merge-gate", "小仓", "failed", "/p/gate.md"),
    ])
    assert mgr.detect_conflicts(ws["id"])["conflicts"] == []


def test_running_review_is_not_a_verdict(mgr, store):
    ws = _seed_run(store, [
        _step("development-review", "小克", "passed", "/p/a.md"),
        _step("claude-review", "Claude", "running"),
    ])
    assert mgr.detect_conflicts(ws["id"])["conflicts"] == []


# ── 裁决 ─────────────────────────────────────────────────────────────

def _open_conflict(mgr, store):
    ws = _seed_run(store, DISAGREE)
    return ws, mgr.detect_conflicts(ws["id"])["conflicts"][0]


def test_resolve_records_decision_and_actor(mgr, store):
    ws, c = _open_conflict(mgr, store)
    out = mgr.resolve_conflict(
        ws["id"], c["id"], "accept_fail", "架构评审发现接口不兼容",
        user={"email": "lead@yuleosh.com"})
    rec = out["conflict"]
    assert rec["status"] == "resolved"
    assert rec["resolution"]["decision"] == "accept_fail"
    assert rec["resolution"]["by"] == "lead@yuleosh.com"
    assert rec["resolution"]["rationale"] == "架构评审发现接口不兼容"


def test_resolve_requires_valid_decision_and_rationale(mgr, store):
    ws, c = _open_conflict(mgr, store)
    with pytest.raises(WorkspaceError) as e:
        mgr.resolve_conflict(ws["id"], c["id"], "whatever", "理由")
    assert e.value.code == "invalid_decision"
    with pytest.raises(WorkspaceError) as e:
        mgr.resolve_conflict(ws["id"], c["id"], "accept_pass", "  ")
    assert e.value.code == "rationale_required"


def test_resolve_again_conflicts_409(mgr, store):
    ws, c = _open_conflict(mgr, store)
    mgr.resolve_conflict(ws["id"], c["id"], "override", "以客户要求为准")
    with pytest.raises(WorkspaceError) as e:
        mgr.resolve_conflict(ws["id"], c["id"], "override", "再来一次")
    assert e.value.code == "conflict_already_resolved"
    assert e.value.status == 409


def test_resolve_unknown_message_404(mgr, store):
    ws = store.ensure_workspace_for_project("p1")
    with pytest.raises(WorkspaceError) as e:
        mgr.resolve_conflict(ws["id"], 9999, "override", "x")
    assert e.value.status == 404


def test_resolve_rejects_non_conflict_message(mgr, store):
    ws = _seed_run(store, [_step("qa-run", "小马", "passed")])
    asked = mgr.ask_question(ws["id"], "小马", "进展？")
    qid = asked["messages"][0]["id"]
    with pytest.raises(WorkspaceError) as e:
        mgr.resolve_conflict(ws["id"], qid, "override", "x")
    assert e.value.status == 404


# ── 阻断签批 ─────────────────────────────────────────────────────────

def test_open_conflicts_for_project_blocks_until_resolved(mgr, store, monkeypatch):
    monkeypatch.setattr("yuleosh.workspace.manager.get_workspace_manager", lambda: mgr)
    ws = _seed_run(store, DISAGREE)
    open_items = open_conflicts_for_project("p1")
    assert len(open_items) == 1
    assert open_items[0]["status"] == "open"

    mgr.resolve_conflict(ws["id"], open_items[0]["id"], "accept_pass", "以自动化评审为准")
    assert open_conflicts_for_project("p1") == []


def test_project_without_workspace_has_no_conflicts(store, monkeypatch):
    mgr = WorkspaceManager(store=store)
    monkeypatch.setattr("yuleosh.workspace.manager.get_workspace_manager", lambda: mgr)
    assert open_conflicts_for_project("no-such-project") == []


def test_signoff_blocked_by_open_conflicts(monkeypatch):
    """签批 handler：存在未裁决冲突时 approve 返回 409（gate 接线验证）。"""
    from yuleosh.api.desktop_domains import signoffs

    monkeypatch.setattr(signoffs.workspace, "_load_meta", lambda pid: {})
    monkeypatch.setattr(signoffs, "_desktop_user", lambda handler: {"user_id": "u1"})
    monkeypatch.setattr(
        signoffs, "_authorize_review_action", lambda user, action, what: None)
    monkeypatch.setattr(
        "yuleosh.workspace.manager.open_conflicts_for_project",
        lambda pid: [{"id": 1, "status": "open", "text": "评审结论冲突"}])

    data, status = signoffs._dispatch_signoffs(
        "p1", "POST", ["G1"], {"decision": "approved", "artifact": "requirements/x.md"}, None)
    assert status == 409
    assert data["error"] == "open_conflicts"


# ── API ──────────────────────────────────────────────────────────────

def test_get_conflicts_and_resolve_via_api(use_mgr, store):
    ws = _seed_run(store, DISAGREE)
    data, status = _call("GET", f"{ws['id']}/conflicts")
    assert status == 200
    conflicts = data["data"]["conflicts"]
    assert len(conflicts) == 1

    data, status = _call("POST", f"{ws['id']}/conflicts/{conflicts[0]['id']}/resolve",
                         {"decision": "accept_fail", "rationale": "接口不兼容"})
    assert status == 200
    assert data["data"]["conflict"]["status"] == "resolved"

    data, _ = _call("GET", f"{ws['id']}/conflicts")
    assert data["data"]["conflicts"][0]["status"] == "resolved"


def test_get_conflicts_is_idempotent_via_api(use_mgr, store):
    ws = _seed_run(store, DISAGREE)
    _call("GET", f"{ws['id']}/conflicts")
    data, _ = _call("GET", f"{ws['id']}/conflicts")
    assert len(data["data"]["conflicts"]) == 1


def test_resolve_requires_decision(use_mgr, store):
    ws = _seed_run(store, DISAGREE)
    data, status = _call("GET", f"{ws['id']}/conflicts")
    cid = data["data"]["conflicts"][0]["id"]
    data, status = _call("POST", f"{ws['id']}/conflicts/{cid}/resolve", {})
    assert status == 400


def test_resolve_demo_readonly(use_mgr, store, monkeypatch):
    ws = _seed_run(store, DISAGREE)
    data, _ = _call("GET", f"{ws['id']}/conflicts")
    cid = data["data"]["conflicts"][0]["id"]
    monkeypatch.setattr("yuleosh.ui.auth.AUTH_ENABLED", True)
    monkeypatch.setattr(
        "yuleosh.api.desktop._desktop_user",
        lambda handler: {"user_id": "u1", "org_id": 9, "email": "demo@yuleosh.com"})
    monkeypatch.setattr("yuleosh.demo_cloud_sync.is_demo_org", lambda s, org: True)
    data, status = _call("POST", f"{ws['id']}/conflicts/{cid}/resolve",
                         {"decision": "override", "rationale": "x"}, handler=object())
    assert status == 403
    assert data["error"] == "demo_readonly"


def test_conflicts_method_not_allowed(use_mgr, store):
    ws = store.ensure_workspace_for_project("p1")
    _data, status = _call("POST", f"{ws['id']}/conflicts", {})
    assert status == 405
