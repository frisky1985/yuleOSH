# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""Tests for yuleosh.memory.banks (Hindsight bank isolation)."""
from __future__ import annotations

import pytest

from yuleosh.memory.banks import BankManager
from yuleosh.memory.store import MemoryStore


@pytest.fixture()
def store(tmp_path):
    s = MemoryStore(db_path=str(tmp_path / "m.db"))
    yield s
    s.close()


@pytest.fixture()
def bm(store):
    return BankManager(store)


def test_default_bank_preexists(bm):
    b = bm.get("default")
    assert b is not None
    assert b["bank_id"] == "default"


def test_ensure_creates_and_idempotent(bm):
    b = bm.ensure("proj-alpha", name="Alpha")
    assert b["bank_id"] == "proj-alpha"
    # ensure on existing must NOT overwrite name
    b2 = bm.ensure("proj-alpha", name="Alpha Renamed")
    assert b2["name"] == "Alpha"
    assert len(bm.list()) >= 2


def test_list_includes_default(bm):
    ids = {b["bank_id"] for b in bm.list()}
    assert "default" in ids


def test_disposition_default_and_update(bm):
    bm.ensure("proj-beta")
    d = bm.get("proj-beta")["disposition"]
    assert d == {"skepticism": 3, "literalism": 3, "empathy": 3}
    bm.set_disposition("proj-beta", skepticism=5)
    updated = bm.get("proj-beta")["disposition"]
    assert updated["skepticism"] == 5
    assert updated["empathy"] == 3  # untouched traits preserved


def test_set_disposition_missing_bank_returns_none(bm):
    assert bm.set_disposition("nope", skepticism=4) is None


def test_get_missing_returns_none(bm):
    assert bm.get("does-not-exist") is None
