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
