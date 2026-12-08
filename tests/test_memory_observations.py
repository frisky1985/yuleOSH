# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""Tests for yuleosh.memory.observations (Hindsight consolidated beliefs)."""
from __future__ import annotations

import pytest

from yuleosh.memory.observations import Consolidator
from yuleosh.memory.store import MemoryStore


@pytest.fixture()
def store(tmp_path):
    s = MemoryStore(db_path=str(tmp_path / "m.db"))
    yield s
    s.close()


@pytest.fixture()
def cons(store):
    return Consolidator(store)


def test_consolidate_groups_same_entity_into_observation(store, cons):
    store.remember("coverage gate 阈值 70%", entity="coverage", trust=0.7)
    store.remember("coverage gate 阈值 70% 已生效", entity="coverage", trust=0.6)
    store.remember("uart baud 115200", entity="uart")
    summary = cons.consolidate(bank_id="default")
    assert summary["created"] >= 2
    assert summary["facts"] == 3
    obs = cons.list_observations(bank_id="default", entity="coverage")
    assert len(obs) == 1
    assert obs[0]["proof_count"] == 2
    assert len(obs[0]["evidence"]) == 2
    # evidence carries the original fact ids + quotes
    eids = {e["fact_id"] for e in obs[0]["evidence"]}
    assert len(eids) == 2


def test_refine_does_not_overwrite_belief(store, cons):
    store.remember("build uses cmake", entity="build", trust=0.8)
    cons.consolidate(bank_id="default")
    obs = cons.list_observations(entity="build")[0]
    first_belief = obs["belief"]
    first_proof = obs["proof_count"]

    store.remember("build uses cmake and ninja", entity="build", trust=0.5)
    summary = cons.consolidate(bank_id="default")
    assert summary["refined"] >= 1

    obs2 = cons.list_observations(entity="build")[0]
    assert obs2["id"] == obs["id"]
    assert obs2["belief"] == first_belief  # never overwritten
    assert obs2["proof_count"] > first_proof


def test_refine_single_new_evidence_via_refine_observation(store, cons):
    f1 = store.remember("can bus 500k", entity="can", trust=0.7)
    store.remember("can bus 500k baud", entity="can", trust=0.6)
    cons.consolidate(bank_id="default")
    obs = cons.list_observations(entity="can")[0]
    proof_before = obs["proof_count"]

    f3 = store.remember("can bus 500k confirmed", entity="can", trust=0.9)
    updated = cons.refine_observation(obs["id"], f3["id"])
    assert updated is not None
    assert updated["proof_count"] == proof_before + 1

    # idempotent: re-refining same fact adds nothing
    again = cons.refine_observation(obs["id"], f3["id"])
    assert again["proof_count"] == updated["proof_count"]


def test_consolidate_respects_bank_isolation(store, cons):
    store.remember("alpha fact one", entity="a", bank_id="alpha")
    store.remember("alpha fact one too", entity="a", bank_id="alpha")
    store.remember("beta fact one", entity="a", bank_id="beta")
    s_alpha = cons.consolidate(bank_id="alpha")
    s_beta = cons.consolidate(bank_id="beta")
    assert s_alpha["facts"] == 2
    assert s_beta["facts"] == 1
    # alpha has its own observation; beta is separate
    alpha_obs = cons.list_observations(bank_id="alpha")
    beta_obs = cons.list_observations(bank_id="beta")
    assert {o["id"] for o in alpha_obs}.isdisjoint({o["id"] for o in beta_obs})


def test_get_observation_includes_evidence(store, cons):
    store.remember("spi mode 3", entity="spi", trust=0.8)
    cons.consolidate(bank_id="default")
    obs = cons.list_observations(entity="spi")[0]
    full = cons.get_observation(obs["id"])
    assert full is not None
    assert "evidence" in full and len(full["evidence"]) >= 1
