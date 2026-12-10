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

    def __init__(self, project_dir, status: str = "completed"):
        self.name = "demo"
        self.project_dir = str(project_dir)
        self.run_id = "abc123"
        self.steps = [
            {"step": "prd", "status": "completed"},
            {"step": "dev", "status": "completed"},
            {"step": "qa", "status": "skipped"},
            {"step": "report", "status": "failed"},
        ]
        self.artifacts = {"architecture": "arch.md", "prd": "prd.md"}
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
