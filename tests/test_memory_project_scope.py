# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""v3: 记忆注入按项目隔离 — bank 解析 + assembler / pipeline 接线。"""
from __future__ import annotations

import pytest

from yuleosh.memory.llm_context import assemble_memory_context
from yuleosh.memory.project_scope import (
    project_id_from_dir,
    resolve_bank_ids,
    resolve_bank_ids_for_dir,
)
from yuleosh.memory.store import MemoryStore
from yuleosh.store import Store


@pytest.fixture()
def env(tmp_path, monkeypatch):
    mem_db = tmp_path / "mem.db"
    app_db = tmp_path / "store.db"
    monkeypatch.setenv("YULEOSH_MEMORY_DB", str(mem_db))
    monkeypatch.setenv("YULEOSH_DB", str(app_db))
    monkeypatch.setenv("YULEOSH_MEMORY_LLM_ENABLED", "1")
    monkeypatch.setenv("YULEOSH_MEMORY_FUSED_RECALL", "1")
    monkeypatch.delenv("YULEOSH_MEMORY_MENTAL_MODELS", raising=False)
    ms = MemoryStore(db_path=str(mem_db))
    st = Store(db_path=str(app_db))
    yield ms, st
    ms.close()


def _cfg():
    from yuleosh.pipeline.knowledge_injection import PipelineKnowledgeConfig

    cfg = PipelineKnowledgeConfig()
    cfg.inject_skills = False
    cfg.inject_rag = False
    return cfg


# ── project_scope 解析 ────────────────────────────────────────────────


def test_project_id_from_dir(tmp_path):
    d = tmp_path / "proj-abc"
    d.mkdir()
    assert project_id_from_dir(d) == "proj-abc"


def test_resolve_bank_ids_none_when_no_workspace(env):
    _ms, st = env
    assert resolve_bank_ids("nope", store=st) is None
    assert resolve_bank_ids("", store=st) is None


def test_resolve_bank_ids_project_plus_shared(env):
    _ms, st = env
    ws = st.ensure_workspace_for_project("p1")
    assert resolve_bank_ids("p1", store=st) == [
        "project:p1",
        f"ws:{ws['id']}",
    ]


def test_resolve_bank_ids_for_dir(env, tmp_path):
    _ms, st = env
    ws = st.ensure_workspace_for_project("p1")
    d = tmp_path / "p1"
    d.mkdir()
    assert resolve_bank_ids_for_dir(d, store=st) == [
        "project:p1",
        f"ws:{ws['id']}",
    ]


# ── assembler 按 bank 隔离召回 ────────────────────────────────────────


def test_assembler_multi_bank_only_returns_scoped(env):
    ms, _st = env
    ms.remember("dma channel project fact", entity="dma", bank_id="project:p1")
    ms.remember("dma channel shared fact", entity="dma", bank_id="ws:7")
    ms.remember("dma channel default noise", entity="dma")  # default bank
    ctx = assemble_memory_context("dma channel", bank_ids=["project:p1", "ws:7"])
    assert "project fact" in ctx
    assert "shared fact" in ctx
    assert "default noise" not in ctx


# ── pipeline 注入按 project_dir 自动隔离 ──────────────────────────────


def test_assemble_pipeline_knowledge_scoped_by_project_dir(env, tmp_path):
    from yuleosh.pipeline.knowledge_injection import (
        assemble_pipeline_knowledge,
    )

    ms, st = env
    ws = st.ensure_workspace_for_project("p1")
    ms.remember("dma channel project fact", entity="dma", bank_id="project:p1")
    ms.remember("dma channel shared fact", entity="dma",
                bank_id=f"ws:{ws['id']}")
    ms.remember("dma channel default noise", entity="dma")
    d = tmp_path / "p1"
    d.mkdir()
    out = assemble_pipeline_knowledge(
        step_key="dev", prompt="dma channel", config=_cfg(),
        project_dir=str(d),
    )
    assert "project fact" in out
    assert "shared fact" in out
    assert "default noise" not in out


def test_assemble_pipeline_knowledge_legacy_when_no_workspace(env, tmp_path):
    from yuleosh.pipeline.knowledge_injection import (
        assemble_pipeline_knowledge,
    )

    ms, _st = env
    ms.remember("dma channel default fact", entity="dma")
    d = tmp_path / "unknown-project"
    d.mkdir()
    out = assemble_pipeline_knowledge(
        step_key="dev", prompt="dma channel", config=_cfg(),
        project_dir=str(d),
    )
    # 没有 workspace 绑定 → 保持原行为（检索全部 bank）
    assert "default fact" in out
