
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""WorkspaceManager 状态层测试：snapshot 按 agent 分组 + 事件投影 reducer。

对应验收点 A5 / A6。
"""
import json

import pytest

from yuleosh.store import Store
from yuleosh.workspace.manager import WorkspaceManager
from yuleosh.agent_registry import AGENT_ROLES, get_step_agent_map


@pytest.fixture()
def store(tmp_path):
    Store.reset()
    s = Store(str(tmp_path / "ws.db"))
    yield s
    s.close()
    Store.reset()


@pytest.fixture()
def mgr(store):
    return WorkspaceManager(store=store)


def _insert_run(store, run_id, project_id, run_status, steps,
                started_at="2026-01-01T00:00:00", finished_at=None):
    snapshot = json.dumps({"pipeline_name": "p", "status": run_status, "steps": steps})
    store.conn.execute(
        "INSERT INTO pipeline_runs (run_id, pipeline_name, op, status, started_at, "
        "finished_at, snapshot, project_id) VALUES (?,?,?,?,?,?,?,?)",
        (run_id, "p", "run", run_status, started_at, finished_at, snapshot, project_id),
    )
    store.conn.commit()


def _step(step_id, status="pending", name=None, output_path=None, agent=""):
    return {"step_id": step_id, "name": name or step_id, "agent": agent,
            "status": status, "output_path": output_path}


# ── A6: get_snapshot 返回 8 列并按 agent 分组 ─────────────────────────

def test_snapshot_no_run_has_8_idle_columns(mgr, store):
    store.ensure_workspace_for_project(5)
    snap = mgr.get_snapshot(mgr.get_or_create_for_project(5)["id"])
    assert snap is not None
    assert len(snap["columns"]) == 8
    assert [c["agent"] for c in snap["columns"]] == list(AGENT_ROLES.keys())
    assert all(c["status"] == "idle" for c in snap["columns"])
    assert snap["active_run"] is None
    assert len(snap["projects"]) == 1
    assert snap["projects"][0]["project_id"] == str(5)
    assert snap["active_project_id"] == str(5)
    assert snap["workspace"]["status"] == "idle"


def test_snapshot_groups_steps_by_agent(mgr, store):
    store.ensure_workspace_for_project(5)
    ws_id = mgr.get_or_create_for_project(5)["id"]
    _insert_run(store, "r1", 5, "running", [
        _step("sys-requirements", "passed"),        # 小明
        _step("sys-verification", "running"),       # 小克
        _step("prd-review", "pending"),             # 小马
    ])
    snap = mgr.get_snapshot(ws_id)
    cols = {c["agent"]: c for c in snap["columns"]}

    assert len(snap["columns"]) == 8
    # 小明：有一步 passed → done
    assert cols["小明"]["status"] == "done"
    assert [s["step_id"] for s in cols["小明"]["steps"]] == ["sys-requirements"]
    # 小克：有一步 running → running，且 current_step 指向它
    assert cols["小克"]["status"] == "running"
    assert cols["小克"]["current_step"]["step_id"] == "sys-verification"
    assert cols["小克"]["current_step"]["status"] == "running"
    # 小马：pending → idle
    assert cols["小马"]["status"] == "idle"
    assert [s["step_id"] for s in cols["小马"]["steps"]] == ["prd-review"]
    # 无 step 的 agent 保持 idle、steps 为空
    assert cols["Codex"]["steps"] == []
    assert cols["Codex"]["status"] == "idle"

    assert snap["active_run"]["run_id"] == "r1"
    assert snap["active_run"]["status"] == "running"


def test_snapshot_artifact_from_output_path(mgr, store):
    store.ensure_workspace_for_project(5)
    ws_id = mgr.get_or_create_for_project(5)["id"]
    _insert_run(store, "r1", 5, "completed", [
        _step("sys-requirements", "passed", output_path="/tmp/srs.md"),
    ])
    snap = mgr.get_snapshot(ws_id)
    xiaoming = next(c for c in snap["columns"] if c["agent"] == "小明")
    assert xiaoming["artifacts"]
    assert xiaoming["artifacts"][0]["path"] == "/tmp/srs.md"


# ── A5: project_id NULL 的 run 不被纳入 ───────────────────────────────

def test_snapshot_excludes_null_project_run(mgr, store):
    store.ensure_workspace_for_project(5)
    ws_id = mgr.get_or_create_for_project(5)["id"]
    _insert_run(store, "r-null", None, "running", [_step("sys-requirements", "running")])
    snap = mgr.get_snapshot(ws_id)
    assert snap["active_run"] is None
    assert all(c["status"] == "idle" for c in snap["columns"])


# ── 取最新 run ────────────────────────────────────────────────────────

def test_snapshot_picks_latest_run(mgr, store):
    store.ensure_workspace_for_project(5)
    ws_id = mgr.get_or_create_for_project(5)["id"]
    _insert_run(store, "r-old", 5, "completed", [_step("sys-requirements", "passed")],
                started_at="2026-01-01T00:00:00")
    _insert_run(store, "r-new", 5, "running", [_step("sys-verification", "running")],
                started_at="2026-02-01T00:00:00")
    snap = mgr.get_snapshot(ws_id)
    assert snap["active_run"]["run_id"] == "r-new"


# ── workspace.status 从 run 推导 ──────────────────────────────────────

@pytest.mark.parametrize("run_status,expected", [
    ("running", "running"),
    ("failed", "failed"),
    ("completed", "done"),
])
def test_snapshot_workspace_status_derived(mgr, store, run_status, expected):
    store.ensure_workspace_for_project(5)
    ws_id = mgr.get_or_create_for_project(5)["id"]
    _insert_run(store, "r1", 5, run_status, [_step("sys-requirements", "passed")])
    snap = mgr.get_snapshot(ws_id)
    assert snap["workspace"]["status"] == expected


def test_get_or_create_is_idempotent(mgr):
    a = mgr.get_or_create_for_project(77)
    b = mgr.get_or_create_for_project(77)
    assert a["id"] == b["id"]


# ── 事件投影 reducer（与前端 useWorkspace reducer 对齐） ───────────────

def _idle_snapshot(mgr, store):
    store.ensure_workspace_for_project(5)
    return mgr.get_snapshot(mgr.get_or_create_for_project(5)["id"])


def test_apply_event_stage_start_marks_column_running(mgr, store):
    snap = _idle_snapshot(mgr, store)
    snap["active_run"] = {"run_id": "r1", "status": "running", "steps": []}
    ev = {"payload": {"kind": "stage_start", "run_id": "r1",
                      "step_key": "sys-verification", "step_title": "集成验证",
                      "agent": "小克"}}
    new = mgr.apply_event(snap, ev)
    col = next(c for c in new["columns"] if c["agent"] == "小克")
    assert col["status"] == "running"
    assert col["current_step"]["step_id"] == "sys-verification"
    # 其它列不动
    assert next(c for c in new["columns"] if c["agent"] == "小明")["status"] == "idle"


def test_apply_event_ignores_other_run(mgr, store):
    snap = _idle_snapshot(mgr, store)
    snap["active_run"] = {"run_id": "r1", "status": "running", "steps": []}
    ev = {"payload": {"kind": "stage_start", "run_id": "r-other",
                      "step_key": "sys-verification", "agent": "小克"}}
    new = mgr.apply_event(snap, ev)
    col = next(c for c in new["columns"] if c["agent"] == "小克")
    assert col["status"] == "idle"  # 未被污染


def test_apply_event_run_done_sets_workspace_status(mgr, store):
    snap = _idle_snapshot(mgr, store)
    snap["active_run"] = {"run_id": "r1", "status": "running", "steps": []}
    snap["workspace"]["status"] = "running"
    ev = {"payload": {"kind": "run_done", "run_id": "r1", "status": "failed"}}
    new = mgr.apply_event(snap, ev)
    assert new["workspace"]["status"] == "failed"
    assert new["active_run"]["status"] == "failed"
