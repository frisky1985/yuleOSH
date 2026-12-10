# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""Tests for yuleosh.memory.recall (Hindsight 4-strategy fused recall)."""
from __future__ import annotations

import pytest

from yuleosh.memory.recall import FusedRecall
from yuleosh.memory.store import MemoryStore


@pytest.fixture()
def store(tmp_path):
    s = MemoryStore(db_path=str(tmp_path / "m.db"))
    yield s
    s.close()


@pytest.fixture()
def fr(store):
    return FusedRecall(store)


def test_fused_recall_hits_via_keyword_and_graph(store, fr):
    store.remember("uart dma uses channel 3", entity="uart", category="dma")
    store.remember("uart baud rate is 115200", entity="uart", category="dma")
    store.remember("spi clock polarity", entity="spi")
    hits = fr.recall_rich("uart dma", limit=5)
    assert len(hits) >= 1
    contents = {h["content"] for h in hits}
    assert any("uart" in c for c in contents)


def test_fused_recall_respects_limit(store, fr):
    for i in range(10):
        store.remember(f"coverage metric value {i}", entity="coverage")
    hits = fr.recall_rich("coverage", limit=3)
    assert len(hits) <= 3


def test_fused_recall_does_not_pollute_trust(store, fr):
    f = store.remember("coverage gate threshold 80", entity="coverage",
                       trust=0.5)
    fr.recall_rich("coverage")
    updated = store.get_fact(f["id"])
    assert updated["trust"] == pytest.approx(0.5)
    assert updated["recall_count"] == 0


def test_fused_recall_malformed_fts_degrades(store, fr):
    store.remember("normal fact content here", entity="x")
    # FTS5 MATCH may raise on malformed queries; must degrade, not crash.
    hits = fr.recall_rich("coverage「", limit=5)
    assert isinstance(hits, list)


def test_fused_recall_empty_query_returns_empty(store, fr):
    store.remember("something", entity="x")
    assert fr.recall_rich("", limit=5) == []


def test_fused_recall_bank_isolation(store, fr):
    store.remember("alpha secret", entity="a", bank_id="alpha")
    store.remember("beta secret", entity="b", bank_id="beta")
    only_alpha = fr.recall_rich("secret", bank_id="alpha", limit=10)
    contents = {h["content"] for h in only_alpha}
    assert "alpha secret" in contents
    assert "beta secret" not in contents


def test_fused_recall_rrf_ranks_combined_hits_first(store, fr):
    # A fact hit by BOTH keyword and graph should outrank one hit by graph only.
    store.remember("can bus baud 500k", entity="can", category="bus")
    store.remember("unrelated ethernet thing", entity="eth", category="bus")
    hits = fr.recall_rich("can bus", limit=5)
    assert hits
    assert "can" in hits[0]["content"]


# ── v3: multi-bank fusion (project + workspace shared) ────────────────


def test_fused_recall_multi_bank_merges_project_and_shared(store, fr):
    store.remember("dma channel 1 for project", entity="dma",
                   bank_id="project:p1")
    store.remember("dma channel 2 shared by workspace", entity="dma",
                   bank_id="ws:7")
    hits = fr.recall_rich("dma channel", bank_ids=["project:p1", "ws:7"],
                          limit=10)
    contents = {h["content"] for h in hits}
    assert "dma channel 1 for project" in contents
    assert "dma channel 2 shared by workspace" in contents


def test_fused_recall_multi_bank_excludes_other_banks(store, fr):
    store.remember("dma channel 1 project only", entity="dma",
                   bank_id="project:p1")
    store.remember("dma channel 2 workspace only", entity="dma",
                   bank_id="ws:7")
    store.remember("dma channel 9 foreign bank", entity="dma",
                   bank_id="other")
    hits = fr.recall_rich("dma channel", bank_ids=["project:p1", "ws:7"],
                          limit=10)
    contents = {h["content"] for h in hits}
    assert "dma channel 1 project only" in contents
    assert "dma channel 2 workspace only" in contents
    assert "dma channel 9 foreign bank" not in contents


def test_fused_recall_multi_bank_respects_limit(store, fr):
    for i in range(6):
        store.remember(f"coverage metric project {i}", entity="coverage",
                       bank_id="project:p1")
        store.remember(f"coverage metric shared {i}", entity="coverage",
                       bank_id="ws:7")
    hits = fr.recall_rich("coverage metric", bank_ids=["project:p1", "ws:7"],
                          limit=4)
    assert len(hits) <= 4


def test_fused_recall_empty_bank_ids_falls_back_to_all_banks(store, fr):
    store.remember("dma channel in alpha", entity="dma", bank_id="alpha")
    store.remember("dma channel in beta", entity="dma", bank_id="beta")
    hits = fr.recall_rich("dma channel", bank_ids=[], limit=10)
    contents = {h["content"] for h in hits}
    assert "dma channel in alpha" in contents
    assert "dma channel in beta" in contents


# ── v4 第一性原理验收回归：隔离泄漏 ─────────────────────────────────
# 缺陷：_like 的 token 兜底把 bank_id 拼进 OR 组（内容匹配即可跨 bank），
# 只有 scoped bank 里存在「归档副本」等特定状态时才会暴露，原有用例覆盖不到。


def test_like_fallback_never_leaks_other_bank(store, fr):
    store.remember("XYZZY 标记事实 仅属于 alpha", bank_id="project:alpha")
    # 验收 F4 现场：scoped bank 中只有一个已归档的同内容副本
    shared = store.remember("XYZZY 标记事实 仅属于 alpha", bank_id="ws:1")
    store.archive_fact(shared["id"])

    assert fr.recall_rich("XYZZY", bank_ids=["project:beta", "ws:1"],
                          limit=5) == []
    # 对照：alpha 自己必须召回到
    assert len(fr.recall_rich("XYZZY", bank_ids=["project:alpha"],
                              limit=5)) == 1


def test_like_fallback_single_bank_scope(store, fr):
    store.remember("XYZZY alpha 私有", bank_id="project:alpha")
    assert fr.recall_rich("XYZZY", bank_ids=["project:beta"], limit=5) == []


def test_assembler_legacy_token_fallback_keeps_single_bank_scope(store,
                                                                monkeypatch):
    """llm_context 的 legacy token 兜底在单 bank 限定时同样不得丢 bank_id。"""
    from yuleosh.memory.llm_context import MemoryContextAssembler

    monkeypatch.setenv("YULEOSH_MEMORY_FUSED_RECALL", "0")
    store.remember("XYZZY alpha 私有", bank_id="project:alpha")

    scoped = MemoryContextAssembler(store=store, bank_ids=["project:beta"])
    assert scoped._recall_facts("XYZZY") == []
    # 对照：不限定 bank 时 token 兜底仍能命中
    unscoped = MemoryContextAssembler(store=store)
    assert len(unscoped._recall_facts("XYZZY")) == 1
