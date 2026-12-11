# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""v3: 流水线收尾写回项目记忆（默认关闭）。"""
from __future__ import annotations

import pytest

from yuleosh.memory import pipeline_writeback as wb
from yuleosh.memory.store import MemoryStore
from yuleosh.store import Store


@pytest.fixture()
def env(tmp_path, monkeypatch):
    mem_db = tmp_path / "mem.db"
    app_db = tmp_path / "store.db"
    monkeypatch.setenv("YULEOSH_MEMORY_DB", str(mem_db))
    monkeypatch.setenv("YULEOSH_DB", str(app_db))
    ms = MemoryStore(db_path=str(mem_db))
    st = Store(db_path=str(app_db))
    yield ms, st
    ms.close()


class _FakeSession:
    """最小 session 替身，只提供 writeback 读取的字段。"""

    def __init__(self, project_dir, status: str = "completed",
                 run_id: str = "abc123", steps: list | None = None,
                 errors: list | None = None):
        self.name = "demo"
        self.project_dir = str(project_dir)
        self.run_id = run_id
        self.steps = steps if steps is not None else [
            {"step": "prd", "status": "completed"},
            {"step": "dev", "status": "completed"},
            {"step": "qa", "status": "skipped"},
            {"step": "report", "status": "failed"},
        ]
        self.artifacts = {"architecture": "arch.md", "prd": "prd.md"}
        self.errors = errors if errors is not None else []
        self.status = status


def test_writeback_disabled_by_default(env, tmp_path, monkeypatch):
    ms, st = env
    monkeypatch.delenv("YULEOSH_MEMORY_PIPELINE_WRITEBACK", raising=False)
    st.ensure_workspace_for_project("p1")
    d = tmp_path / "p1"
    d.mkdir()

    assert wb.writeback_enabled() is False
    assert wb.writeback_run_summary(_FakeSession(d)) is None
    assert ms.list_facts() == []


def test_writeback_writes_project_bank_only(env, tmp_path, monkeypatch):
    ms, st = env
    monkeypatch.setenv("YULEOSH_MEMORY_PIPELINE_WRITEBACK", "1")
    ws = st.ensure_workspace_for_project("p1")
    d = tmp_path / "p1"
    d.mkdir()

    fact = wb.writeback_run_summary(_FakeSession(d))

    assert fact is not None
    assert fact["bank_id"] == "project:p1"
    assert fact["category"] == "pipeline-run"
    assert fact["source"] == "pipeline"
    assert fact["tags"] == "pipeline,run-summary"
    assert fact["trust"] == pytest.approx(0.6)
    assert "2/4 步通过" in fact["content"]
    assert "abc123" in fact["content"]
    assert "architecture" in fact["content"]
    # 只写项目 bank，workspace 共享 bank / default 均不受影响
    assert [f["id"] for f in ms.list_facts(bank_id="project:p1")] == [fact["id"]]
    assert ms.list_facts(bank_id=f"ws:{ws['id']}") == []
    assert len(ms.list_facts()) == 1


def test_writeback_skips_without_workspace(env, tmp_path, monkeypatch):
    ms, _st = env
    monkeypatch.setenv("YULEOSH_MEMORY_PIPELINE_WRITEBACK", "1")
    d = tmp_path / "unbound"
    d.mkdir()

    assert wb.writeback_run_summary(_FakeSession(d)) is None
    assert ms.list_facts() == []


# ── v4：幂等去重 / 限额归档 / 失败写回 ────────────────────────────────


def test_writeback_dedup_same_run(env, tmp_path, monkeypatch):
    ms, st = env
    monkeypatch.setenv("YULEOSH_MEMORY_PIPELINE_WRITEBACK", "1")
    st.ensure_workspace_for_project("p1")
    d = tmp_path / "p1"
    d.mkdir()
    s = _FakeSession(d)

    first = wb.writeback_run_summary(s)
    second = wb.writeback_run_summary(s)

    assert first is not None
    assert second is None
    assert len(ms.list_facts(bank_id="project:p1", category="pipeline-run")) == 1


def test_writeback_caps_run_facts_and_archives_oldest(env, tmp_path, monkeypatch):
    ms, st = env
    monkeypatch.setenv("YULEOSH_MEMORY_PIPELINE_WRITEBACK", "1")
    monkeypatch.setattr(wb, "_MAX_RUN_FACTS", 2)
    st.ensure_workspace_for_project("p1")
    d = tmp_path / "p1"
    d.mkdir()

    for rid in ("r1", "r2", "r3"):
        assert wb.writeback_run_summary(_FakeSession(d, run_id=rid)) is not None

    active = ms.list_facts(bank_id="project:p1", category="pipeline-run")
    contents = [f["content"] for f in active]
    assert len(active) == 2
    assert any("run r3" in c for c in contents)
    assert any("run r2" in c for c in contents)
    assert not any("run r1" in c for c in contents)

    all_facts = ms.list_facts(bank_id="project:p1", category="pipeline-run",
                              include_archived=True)
    assert len(all_facts) == 3
    archived = [f for f in all_facts if f["status"] == "archived"]
    assert len(archived) == 1
    assert "run r1" in archived[0]["content"]


def test_writeback_failed_run_records_failed_steps(env, tmp_path, monkeypatch):
    ms, st = env
    monkeypatch.setenv("YULEOSH_MEMORY_PIPELINE_WRITEBACK", "1")
    st.ensure_workspace_for_project("p1")
    d = tmp_path / "p1"
    d.mkdir()
    s = _FakeSession(
        d, status="failed",
        steps=[{"step": "prd", "status": "completed"},
               {"step": "dev", "status": "failed"}],
        errors=["LLM timeout after 30s"],
    )

    fact = wb.writeback_run_summary(s)

    assert fact is not None
    assert "失败" in fact["content"]
    assert "1/2 步失败" in fact["content"]
    assert "dev" in fact["content"]
    assert "LLM timeout" in fact["content"]
    assert fact["tags"] == "pipeline,run-summary,failed"
    assert fact["bank_id"] == "project:p1"


def test_writeback_ignores_non_final_status(env, tmp_path, monkeypatch):
    ms, st = env
    monkeypatch.setenv("YULEOSH_MEMORY_PIPELINE_WRITEBACK", "1")
    st.ensure_workspace_for_project("p1")
    d = tmp_path / "p1"
    d.mkdir()

    assert wb.writeback_run_summary(_FakeSession(d, status="running")) is None
    assert ms.list_facts() == []


def test_writeback_aggregates_large_artifact_lists(env, tmp_path, monkeypatch):
    """产物 key 超过 8 个时聚合，避免摘要臃肿到被注入总预算截断（验收 F1）。"""
    ms, st = env
    monkeypatch.setenv("YULEOSH_MEMORY_PIPELINE_WRITEBACK", "1")
    st.ensure_workspace_for_project("p1")
    d = tmp_path / "p1"
    d.mkdir()
    s = _FakeSession(d)
    s.artifacts = {f"step-{i:02d}": f"a{i}.md" for i in range(12)}

    fact = wb.writeback_run_summary(s)

    assert fact is not None
    assert "等 12 项" in fact["content"]
    assert "step-11" not in fact["content"]  # 只列前 8 个
    assert "（run abc123）" in fact["content"]
    assert len(fact["content"]) < 300
