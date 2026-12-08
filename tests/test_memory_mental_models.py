# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""Tests for yuleosh.memory.mental_models (Hindsight pages / standing answers)."""
from __future__ import annotations

import pytest

from yuleosh.memory.mental_models import MentalModelEngine
from yuleosh.memory.observations import Consolidator
from yuleosh.memory.store import MemoryStore


@pytest.fixture()
def store(tmp_path):
    s = MemoryStore(db_path=str(tmp_path / "m.db"))
    yield s
    s.close()


def test_refresh_writes_and_get_is_pure_db_read(store):
    store.remember("build uses cmake", entity="build", trust=0.8)
    store.remember("build uses cmake and ninja", entity="build", trust=0.7)
    Consolidator(store).consolidate(bank_id="default")
    eng = MentalModelEngine(store)
    result = eng.refresh("what is the build system?", bank_id="default")
    assert result["answer"]
    assert "build" in result["answer"]
    assert isinstance(result["source_observation_ids"], list)

    mm = eng.get("what is the build system?", bank_id="default")
    assert mm is not None
    assert mm["answer"] == result["answer"]
    assert mm["id"] == result["id"]


def test_get_missing_returns_none(store):
    eng = MentalModelEngine(store)
    assert eng.get("never asked", bank_id="default") is None


def test_refresh_upsert_updates_answer(store):
    store.remember("build uses cmake", entity="build", trust=0.8)
    eng = MentalModelEngine(store)
    r1 = eng.refresh("build system?", bank_id="default")

    store.remember("build uses cmake and ninja generator", entity="build",
                   trust=0.9)
    Consolidator(store).consolidate(bank_id="default")
    r2 = eng.refresh("build system?", bank_id="default")

    assert r2["id"] == r1["id"]
    assert r2["answer"] != r1["answer"]
    assert r2["last_refreshed_at"] >= r1["last_refreshed_at"]


def test_list_mental_models(store):
    store.remember("uart baud 115200", entity="uart")
    eng = MentalModelEngine(store)
    eng.refresh("uart config?", bank_id="default")
    models = eng.list(bank_id="default")
    assert any(m["question"] == "uart config?" for m in models)


def test_refresh_with_llm_fn(store):
    store.remember("build uses cmake", entity="build")
    eng = MentalModelEngine(store)

    def fake_llm(question, context):
        return f"LLM says: {question}"

    r = eng.refresh("build?", bank_id="default", llm_fn=fake_llm)
    assert r["answer"].startswith("LLM says:")


def test_refresh_llm_failure_falls_back_to_deterministic(store):
    store.remember("build uses cmake", entity="build")
    eng = MentalModelEngine(store)

    def boom(question, context):
        raise RuntimeError("llm down")

    r = eng.refresh("build?", bank_id="default", llm_fn=boom)
    assert r["answer"]  # deterministic fallback, no crash


def test_bank_isolation(store):
    store.remember("alpha build uses bazel", entity="build", bank_id="alpha")
    store.remember("beta build uses make", entity="build", bank_id="beta")
    eng = MentalModelEngine(store)
    a = eng.refresh("build?", bank_id="alpha")
    b = eng.refresh("build?", bank_id="beta")
    assert a["id"] != b["id"]
    assert "bazel" in a["answer"]
    assert "make" in b["answer"]
