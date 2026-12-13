# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""ADR-003 P1：定向单 agent 问答 + collab_messages 审计表。

验收点：
  - 回答必须带工件引用；无引用 → grounded=False 且正文标注"无工件依据"
  - 涉及代码的问题，citations 必须含代码/报告工件，否则 ungrounded
  - 问答对落库、可按 run 回放；seq 在同一 (workspace, run) 内单调递增
  - demo 租户只读；开启认证但无身份 → 401
  - 上下文走 context_guard，超阈值降级并回写 context_mode
"""
import json

import pytest

import yuleosh.api.workspaces as wsapi
from yuleosh.store import Store
from yuleosh.workspace import WorkspaceManager
from yuleosh.workspace.manager import WorkspaceError


@pytest.fixture()
def store(tmp_path):
    Store.reset()
    s = Store(str(tmp_path / "questions.db"))
    yield s
    s.close()
    Store.reset()


@pytest.fixture()
def mem_store(tmp_path):
    from yuleosh.memory.store import MemoryStore
    m = MemoryStore(db_path=str(tmp_path / "questions-mem.db"))
    yield m
    m.close()


@pytest.fixture()
def mgr(store, mem_store):
    return WorkspaceManager(store=store, memory_store=mem_store)


@pytest.fixture()
def use_mgr(monkeypatch, mgr):
    monkeypatch.setattr(wsapi, "get_workspace_manager", lambda: mgr)


def _seed_run(store, steps, pid="p1", run_id="r1"):
    """写入一次 run 快照（steps 顺序即看板/时间线的顺序）。"""
    ws = store.ensure_workspace_for_project(pid)
    store.conn.execute(
        "INSERT INTO pipeline_runs (run_id, pipeline_name, op, status, started_at, "
        "snapshot, project_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (run_id, "full", "run", "completed", "2026-12-13T10:00:00",
         json.dumps({"steps": steps}), pid),
    )
    store.conn.commit()
    return ws


def _step(step_id, name, agent, status, output_path=None, error=None):
    return {
        "step_id": step_id, "name": name, "agent": agent, "status": status,
        "started_at": "2026-12-13T10:00:00", "completed_at": "2026-12-13T10:01:00",
        "duration_s": 60, "error": error, "output_path": output_path,
    }


def _call(method, path_tail, body=None, query=None, handler=None):
    return wsapi.handle_workspaces(method, path_tail, body or {}, query or {}, handler)


# ── 审计表 / 存储层 ───────────────────────────────────────────────────

def test_collab_messages_table_exists(store):
    cols = [r["name"] for r in store.conn.execute("PRAGMA table_info(collab_messages)")]
    for c in ("workspace_id", "project_id", "run_id", "seq", "actor", "role", "kind",
              "status", "artifact_ref", "evidence_id", "text", "created_at"):
        assert c in cols, c


def test_seq_increments_per_workspace_run(store):
    ws = store.ensure_workspace_for_project("p1")
    a = store.add_collab_message(ws["id"], "question", "q1", actor="u")
    b = store.add_collab_message(ws["id"], "answer", "a1", actor="小明", run_id="r1")
    c = store.add_collab_message(ws["id"], "answer", "a2", actor="小明", run_id="r1")
    d = store.add_collab_message(ws["id"], "answer", "a3", actor="小明", run_id="r2")
    assert [a["seq"], b["seq"], c["seq"], d["seq"]] == [1, 1, 2, 1]


def test_list_filters_by_run_and_kind(store):
    ws = store.ensure_workspace_for_project("p1")
    store.add_collab_message(ws["id"], "question", "q", actor="u", run_id="r1")
    store.add_collab_message(ws["id"], "answer", "a", actor="小明", run_id="r1")
    store.add_collab_message(ws["id"], "answer", "a2", actor="小明", run_id="r2")
    assert len(store.list_collab_messages(ws["id"], run_id="r1")) == 2
    assert [m["text"] for m in store.list_collab_messages(ws["id"], kind="question")] == ["q"]
    assert len(store.list_collab_messages(ws["id"], limit=1)) == 1


# ── manager： grounded / citations ───────────────────────────────────

def test_answer_cites_artifacts_and_persists_pair(mgr, store):
    ws = _seed_run(store, [
        _step("qa-run-1", "测试执行", "小马", "failed",
              output_path="/proj/qa/test-report.md", error="覆盖率不足"),
    ])
    res = mgr.ask_question(ws["id"], "小马", "覆盖率为什么不足？")
    assert res["grounded"] is True
    assert res["run_id"] == "r1"
    assert res["citations"] == [{"artifact": "/proj/qa/test-report.md", "evidence_id": None}]
    assert "覆盖率不足" in res["answer"]
    assert "依据工件" in res["answer"]

    msgs = store.list_collab_messages(ws["id"], run_id="r1")
    assert [m["kind"] for m in msgs] == ["question", "answer"]
    assert msgs[0]["text"] == "覆盖率为什么不足？"
    assert msgs[1]["status"] == "grounded"
    assert msgs[1]["artifact_ref"] == "/proj/qa/test-report.md"


def test_no_artifacts_marks_ungrounded(mgr, store):
    ws = _seed_run(store, [_step("qa-run-2", "测试执行", "小马", "passed")])
    res = mgr.ask_question(ws["id"], "小马", "这一步怎么过的？")
    assert res["grounded"] is False
    assert res["citations"] == []
    assert "无工件依据" in res["answer"]


def test_code_question_requires_code_artifact(mgr, store):
    # 只有非代码工件 → 涉及代码的问题不算落地
    ws = _seed_run(store, [
        _step("dev-run-1", "代码生成", "小克", "passed", output_path="/proj/design/sds.md"),
    ])
    res = mgr.ask_question(ws["id"], "小克", "这段生成代码为什么这样写？")
    assert res["code_grounded"] is False
    assert res["grounded"] is False
    assert "codegen-deploy" in res["answer"]

    # 有代码工件 → 落地
    ws2 = _seed_run(store, [
        _step("dev-run-2", "代码生成", "小克", "passed",
              output_path="/proj/artifacts/generated-code/s1/main.c"),
    ], pid="p2", run_id="r2")
    ok = mgr.ask_question(ws2["id"], "小克", "这段生成代码对应哪条需求？")
    assert ok["code_grounded"] is True
    assert ok["grounded"] is True


def test_unknown_agent_rejected(mgr, store):
    ws = store.ensure_workspace_for_project("p1")
    with pytest.raises(WorkspaceError) as e:
        mgr.ask_question(ws["id"], "张三", "hi")
    assert e.value.code == "unknown_agent"
    assert e.value.status == 400


@pytest.mark.parametrize("question", ["", "   "])
def test_empty_question_rejected(mgr, store, question):
    ws = store.ensure_workspace_for_project("p1")
    with pytest.raises(WorkspaceError) as e:
        mgr.ask_question(ws["id"], "小明", question)
    assert e.value.code == "empty_question"


def test_question_too_long_rejected(mgr, store):
    ws = store.ensure_workspace_for_project("p1")
    with pytest.raises(WorkspaceError) as e:
        mgr.ask_question(ws["id"], "小明", "x" * 2001)
    assert e.value.code == "question_too_long"


def test_non_member_project_rejected(mgr, store):
    ws = _seed_run(store, [_step("qa-run-3", "测试", "小马", "passed")])
    with pytest.raises(WorkspaceError) as e:
        mgr.ask_question(ws["id"], "小马", "怎么做？", project_id="p-other")
    assert e.value.code == "project_not_in_workspace"
    assert e.value.status == 404


def test_context_guard_degrades_under_small_window(mgr, store, monkeypatch):
    monkeypatch.setenv("YULEOSH_CONTEXT_WINDOW", "50")
    ws = _seed_run(store, [
        _step("qa-a", "用例A", "小马", "passed", output_path="/p/a.md"),
        _step("qa-b", "用例B", "小马", "passed", output_path="/p/b.md"),
    ])
    res = mgr.ask_question(ws["id"], "小马", "当前进展如何？")
    assert res["context_mode"] == "over_limit"
    assert len(res["citations"]) == 1  # 降级后只留 1 条引用
    assert "上下文水位" in res["answer"]


def test_list_collab_messages_requires_workspace(mgr):
    with pytest.raises(WorkspaceError) as e:
        mgr.list_collab_messages(9999)
    assert e.value.status == 404


# ── API ──────────────────────────────────────────────────────────────

def test_post_question_returns_grounded_answer(use_mgr, store):
    ws = _seed_run(store, [
        _step("qa-run-4", "测试执行", "小马", "failed",
              output_path="/proj/qa/report.md", error="用例 TC-3 失败"),
    ])
    data, status = _call("POST", f"{ws['id']}/questions",
                         {"agent": "小马", "question": "为什么失败？"})
    assert status == 200
    assert data["ok"] is True
    body = data["data"]
    assert body["grounded"] is True
    assert body["citations"][0]["artifact"] == "/proj/qa/report.md"
    assert [m["kind"] for m in body["messages"]] == ["question", "answer"]


def test_post_question_missing_fields_400(use_mgr, store):
    ws = store.ensure_workspace_for_project("p1")
    _data, status = _call("POST", f"{ws['id']}/questions", {"agent": "小马"})
    assert status == 400
    _data, status = _call("POST", f"{ws['id']}/questions", {"question": "?"})
    assert status == 400


def test_get_questions_replays_pair(use_mgr, store):
    ws = _seed_run(store, [_step("qa-run-5", "测试", "小马", "passed", output_path="/p/r.md")])
    _call("POST", f"{ws['id']}/questions", {"agent": "小马", "question": "进展？"})
    data, status = _call("GET", f"{ws['id']}/questions", query={"run_id": ["r1"]})
    assert status == 200
    kinds = [m["kind"] for m in data["data"]["messages"]]
    assert kinds == ["question", "answer"]


def test_questions_method_not_allowed(use_mgr, store):
    ws = store.ensure_workspace_for_project("p1")
    _data, status = _call("PUT", f"{ws['id']}/questions", {})
    assert status == 405


def test_demo_tenant_readonly(use_mgr, store, monkeypatch):
    ws = store.ensure_workspace_for_project("p1")
    monkeypatch.setattr("yuleosh.ui.auth.AUTH_ENABLED", True)
    monkeypatch.setattr(
        "yuleosh.api.desktop._desktop_user",
        lambda handler: {"user_id": "u1", "org_id": 9, "email": "demo@yuleosh.com"},
    )
    monkeypatch.setattr("yuleosh.demo_cloud_sync.is_demo_org", lambda s, org: True)
    data, status = _call("POST", f"{ws['id']}/questions",
                         {"agent": "小明", "question": "进展？"}, handler=object())
    assert status == 403
    assert data["error"] == "demo_readonly"


def test_auth_enabled_without_identity_401(use_mgr, store, monkeypatch):
    ws = store.ensure_workspace_for_project("p1")
    monkeypatch.setattr("yuleosh.ui.auth.AUTH_ENABLED", True)
    monkeypatch.setattr("yuleosh.api.desktop._desktop_user", lambda handler: None)
    _data, status = _call("POST", f"{ws['id']}/questions",
                          {"agent": "小明", "question": "进展？"}, handler=object())
    assert status == 401
