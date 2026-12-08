# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""Tests for Reflector.synthesize (Hindsight deeper reflection)."""
from __future__ import annotations

import pytest

from yuleosh.memory.observations import Consolidator
from yuleosh.memory.reflect import Reflector
from yuleosh.memory.store import MemoryStore


@pytest.fixture()
def store(tmp_path):
    s = MemoryStore(db_path=str(tmp_path / "m.db"))
    yield s
    s.close()


def test_synthesize_touches_observations(store, tmp_path):
    store.remember("uart dma channel 3", entity="uart")
    store.remember("uart dma priority high", entity="uart")
    Consolidator(store).consolidate(bank_id="default")
    r = Reflector(store=store, project_dir=str(tmp_path))
    summary = r.synthesize(bank_id="default", dry_run=False)
    assert summary["observations_touched"] >= 1
    assert summary["dry_run"] is False


def test_synthesize_dry_run_does_not_write(store, tmp_path):
    store.remember("spi mode 3", entity="spi")
    Consolidator(store).consolidate(bank_id="default")
    before = Consolidator(store).list_observations(bank_id="default")
    r = Reflector(store=store, project_dir=str(tmp_path))
    summary = r.synthesize(bank_id="default", dry_run=True)
    assert summary["observations_touched"] == 0
    after = Consolidator(store).list_observations(bank_id="default")
    # no new observations created in dry-run
    assert len(after) == len(before)


def test_synthesize_with_question_writes_mental_model(store, tmp_path):
    store.remember("can bus baud 500k", entity="can")
    Consolidator(store).consolidate(bank_id="default")
    r = Reflector(store=store, project_dir=str(tmp_path))
    summary = r.synthesize(bank_id="default", question="can config?",
                           dry_run=False)
    assert "mental_model_id" in summary
    from yuleosh.memory.mental_models import MentalModelEngine
    mm = MentalModelEngine(store).get("can config?", bank_id="default")
    assert mm is not None


def test_synthesize_literalism_affects_threshold(store, tmp_path):
    # high literalism just parameterizes; synthesize must not crash.
    from yuleosh.memory.banks import BankManager
    BankManager(store).ensure("default")
    BankManager(store).set_disposition("default", literalism=5)
    store.remember("i2c speed 400k", entity="i2c")
    Consolidator(store).consolidate(bank_id="default")
    r = Reflector(store=store, project_dir=str(tmp_path))
    summary = r.synthesize(bank_id="default", dry_run=False)
    assert isinstance(summary["observations_touched"], int)
