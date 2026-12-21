from __future__ import annotations

import base64
import fcntl
import json
import multiprocessing
import os
import threading
from pathlib import Path

import pytest

from yuleosh.evidence.workproduct_store import (
    IntegrityError,
    RecoveryRequired,
    RevisionConflict,
    WorkProductStore,
)


def _data(title="REQ-1", n=1):
    return {"title": title, "content": f"revision {n} " + "证据内容" * 40, "metadata": {"n": n}}


def test_revisions_are_immutable_and_cas_preserves_history(tmp_path):
    store = WorkProductStore(tmp_path)
    first = store.create("Requirement", _data(), actor="alice")
    revision_path = tmp_path / ".osh/workproducts/objects" / first["id"] / "revisions/1.json"
    original = revision_path.read_bytes()
    second = store.update(first["id"], _data(n=2), expected_revision=1, actor="alice")

    assert second["revision"] == 2
    assert store.get(first["id"], revision=1)["content"] == first["content"]
    assert revision_path.read_bytes() == original
    with pytest.raises(RevisionConflict):
        store.update(first["id"], _data(n=3), expected_revision=1, actor="mallory")
    assert store.get(first["id"])["revision"] == 2
    assert len(list((revision_path.parent).glob("*.json"))) == 2


def test_cross_instance_lock_allows_only_one_cas_winner(tmp_path):
    first = WorkProductStore(tmp_path).create("Requirement", _data(), actor="alice")
    barrier = threading.Barrier(3)
    outcomes = []

    def contend(name):
        store = WorkProductStore(tmp_path)
        barrier.wait()
        try:
            store.update(first["id"], _data(name), expected_revision=1, actor=name)
            outcomes.append("ok")
        except RevisionConflict:
            outcomes.append("conflict")

    threads = [threading.Thread(target=contend, args=(name,)) for name in ("one", "two")]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join()

    assert sorted(outcomes) == ["conflict", "ok"]
    assert WorkProductStore(tmp_path).get(first["id"])["revision"] == 2


def test_update_many_validator_failure_rolls_back_every_object(tmp_path):
    store = WorkProductStore(tmp_path)
    a = store.create("Requirement", _data("A"), actor="alice")
    b = store.create("DesignItem", _data("B"), actor="alice")
    before_events = (tmp_path / ".osh/workproducts/events.jsonl").read_bytes()

    def validator(candidate):
        if candidate["id"] == b["id"]:
            raise ValueError("evidence changed under lock")

    with pytest.raises(ValueError, match="under lock"):
        store.update_many([
            {"object_id": a["id"], "expected_revision": 1, "data": _data("A", 2)},
            {"object_id": b["id"], "expected_revision": 1, "data": _data("B", 2)},
        ], actor="alice", validator=validator)

    assert store.get(a["id"])["revision"] == 1
    assert store.get(b["id"])["revision"] == 1
    assert (tmp_path / ".osh/workproducts/events.jsonl").read_bytes() == before_events


def test_validator_runs_while_cross_instance_lock_is_held(tmp_path):
    store = WorkProductStore(tmp_path)
    obj = store.create("Requirement", _data(), actor="alice")
    seen = []

    def validator(candidate):
        lock = tmp_path / ".osh/workproducts/.lock"
        with lock.open("a+b") as fh:
            with pytest.raises(BlockingIOError):
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        seen.append(candidate["revision"])

    store.update(obj["id"], _data(n=2), expected_revision=1, actor="alice", validator=validator)
    assert seen == [2]


def test_record_current_event_and_path_tampering_is_fail_closed(tmp_path):
    store = WorkProductStore(tmp_path)
    obj = store.create("Requirement", _data(), actor="alice")
    root = tmp_path / ".osh/workproducts"
    record = root / "objects" / obj["id"] / "revisions/1.json"
    original = record.read_bytes()
    record.write_text(record.read_text().replace("REQ-1", "HACK"), encoding="utf-8")
    with pytest.raises(IntegrityError):
        WorkProductStore(tmp_path)

    record.write_bytes(original)
    assert WorkProductStore(tmp_path).get(obj["id"])["title"] == "REQ-1"


def test_current_pointer_tampering_is_detected(tmp_path):
    store = WorkProductStore(tmp_path)
    obj = store.create("Requirement", _data(), actor="alice")
    current = tmp_path / ".osh/workproducts/objects" / obj["id"] / "current.json"
    pointer = json.loads(current.read_text(encoding="utf-8"))
    pointer["status"] = "APPROVED"
    current.write_text(json.dumps(pointer), encoding="utf-8")
    with pytest.raises(IntegrityError, match="current"):
        WorkProductStore(tmp_path)


def test_preexisting_revision_publication_conflict_is_never_overwritten(tmp_path):
    store = WorkProductStore(tmp_path)
    obj = store.create("Requirement", _data(), actor="alice")
    revision = tmp_path / ".osh/workproducts/objects" / obj["id"] / "revisions/2.json"
    revision.write_bytes(b"existing historical evidence")
    with pytest.raises((RevisionConflict, IntegrityError)):
        store.update(obj["id"], _data(n=2), expected_revision=1, actor="alice")
    assert revision.read_bytes() == b"existing historical evidence"


def test_truncated_event_chain_cannot_continue(tmp_path):
    store = WorkProductStore(tmp_path)
    store.create("Requirement", _data("A"), actor="alice")
    store.create("Requirement", _data("B"), actor="alice")
    events = tmp_path / ".osh/workproducts/events.jsonl"
    lines = events.read_bytes().splitlines()
    events.write_bytes(lines[0] + b"\n")
    with pytest.raises(IntegrityError, match="event"):
        WorkProductStore(tmp_path)
    with pytest.raises(IntegrityError):
        store.create("Requirement", _data("C"), actor="alice")


def _crash_after_apply(project, object_id):
    store = WorkProductStore(project)
    original = store._apply_wal

    def crash(wal):
        original(wal)
        os._exit(0)

    store._apply_wal = crash
    store.update(object_id, _data(n=2), expected_revision=1, actor="crasher")


def test_prepared_wal_is_rolled_back_on_startup(tmp_path):
    if not hasattr(os, "fork"):
        pytest.skip("fork required for crash simulation")
    store = WorkProductStore(tmp_path)
    obj = store.create("Requirement", _data(), actor="alice")
    before = store.get(obj["id"])
    ctx = multiprocessing.get_context("fork")
    process = ctx.Process(target=_crash_after_apply, args=(str(tmp_path), obj["id"]))
    process.start()
    process.join(10)
    assert process.exitcode == 0

    recovered = WorkProductStore(tmp_path)
    assert recovered.get(obj["id"])["revision"] == before["revision"] == 1
    assert recovered.get(obj["id"], revision=1)["content"] == before["content"]


def test_rollback_failure_marks_recovery_required(tmp_path, monkeypatch):
    store = WorkProductStore(tmp_path)
    obj = store.create("Requirement", _data(), actor="alice")

    def fail_apply(wal):
        store._apply_wal_original(wal)
        raise OSError("simulated commit failure")

    store._apply_wal_original = store._apply_wal
    monkeypatch.setattr(store, "_apply_wal", fail_apply)
    monkeypatch.setattr(store, "_rollback_wal", lambda wal: (_ for _ in ()).throw(OSError("disk stuck")))
    with pytest.raises(RecoveryRequired, match="recovery-required"):
        store.update(obj["id"], _data(n=2), expected_revision=1, actor="alice")
    assert list((tmp_path / ".osh/workproducts").glob("recovery-required*"))
    with pytest.raises(RecoveryRequired):
        WorkProductStore(tmp_path)
