"""Unified work-product persistence: immutable revisions and ordered events."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from yuleosh.desktop import workspace
from yuleosh.evidence.workproduct_store import (
    RevisionConflict,
    StorageRollbackError,
    WorkProductStore,
)


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path / "workspace"))
    return workspace.create_project("Evidence store")["id"]


def test_revisions_are_immutable_and_events_are_ordered(project):
    store = WorkProductStore(project)
    created = store.create(
        "Requirement", "点亮尾灯", "初始需求正文", actor="developer",
        object_id="REQ-001",
    )
    revised = store.revise(
        "REQ-001", expected_revision=1,
        updates={"content": "修订后的需求正文", "status": "MACHINE_CHECKED"},
        actor="developer", action="machine_checked",
    )

    assert created["revision"] == 1
    assert revised["revision"] == 2
    assert revised["content_sha256"] != created["content_sha256"]
    assert store.get("REQ-001", revision=1)["content"] == "初始需求正文"
    assert store.get("REQ-001")["content"] == "修订后的需求正文"
    events = store.events("REQ-001")
    assert [event["sequence"] for event in events] == [1, 2]
    assert [event["action"] for event in events] == ["created", "machine_checked"]
    assert events[1]["revision"] == 2


def test_stale_writer_from_another_store_instance_cannot_overwrite(project):
    first = WorkProductStore(project)
    second = WorkProductStore(project)
    first.create("DesignItem", "架构", "v1", object_id="DES-001")
    stale = second.get("DES-001")
    first.revise("DES-001", stale["revision"], {"content": "v2"}, action="revised")

    with pytest.raises(RevisionConflict):
        second.revise("DES-001", stale["revision"], {"content": "stale edit"})

    assert second.get("DES-001")["content"] == "v2"


def test_failed_event_commit_rolls_back_current_and_new_revision(project, monkeypatch):
    store = WorkProductStore(project)
    original = store.create("Requirement", "需求", "v1", object_id="REQ-ROLLBACK")
    original_write = store._atomic_write

    def fail_events(path, data):
        if path.name == "events.json":
            raise OSError("simulated event disk failure")
        return original_write(path, data)

    monkeypatch.setattr(store, "_atomic_write", fail_events)
    with pytest.raises(OSError, match="simulated event"):
        store.revise("REQ-ROLLBACK", 1, {"content": "must not survive"})
    monkeypatch.setattr(store, "_atomic_write", original_write)

    assert store.get("REQ-ROLLBACK") == original
    assert store.get("REQ-ROLLBACK", revision=1) == original
    with pytest.raises(FileNotFoundError):
        store.get("REQ-ROLLBACK", revision=2)
    assert len(store.events("REQ-ROLLBACK")) == 1


def test_update_many_is_atomic_across_linked_objects(project, monkeypatch):
    store = WorkProductStore(project)
    req = store.create("Requirement", "需求", "r1", object_id="REQ-A")
    design = store.create("DesignItem", "设计", "d1", object_id="DES-A")
    original_write = store._atomic_write
    current_writes = 0

    def fail_second_current(path, data):
        nonlocal current_writes
        if path.name == "current.json":
            current_writes += 1
            if current_writes == 2:
                raise OSError("simulated second object failure")
        return original_write(path, data)

    monkeypatch.setattr(store, "_atomic_write", fail_second_current)
    with pytest.raises(OSError, match="second object"):
        store.update_many([
            {"id": req["id"], "expected_revision": 1,
             "updates": {"links": {"downstream": ["DES-A"]}}, "action": "linked"},
            {"id": design["id"], "expected_revision": 1,
             "updates": {"links": {"upstream": ["REQ-A"]}}, "action": "linked"},
        ])
    monkeypatch.setattr(store, "_atomic_write", original_write)

    assert store.get("REQ-A")["links"] == {"upstream": [], "downstream": []}
    assert store.get("DES-A")["links"] == {"upstream": [], "downstream": []}
    assert store.get("REQ-A")["revision"] == 1
    assert store.get("DES-A")["revision"] == 1
    assert [event["action"] for event in store.events()] == ["created", "created"]


def test_concurrent_writers_never_duplicate_revision_or_event_sequence(project):
    store = WorkProductStore(project)
    store.create("CodeChange", "实现", "v1", object_id="COD-A")

    def write(index):
        writer = WorkProductStore(project)
        while True:
            current = writer.get("COD-A")
            try:
                return writer.revise(
                    "COD-A", current["revision"], {"content": f"content-{index}"},
                    actor=f"writer-{index}", action="revised",
                )
            except RevisionConflict:
                continue

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(write, range(12)))

    assert sorted(item["revision"] for item in results) == list(range(2, 14))
    events = store.events("COD-A")
    assert [event["sequence"] for event in events] == list(range(1, 14))
    assert store.get("COD-A")["revision"] == 13


def test_corrupt_current_record_is_not_silently_accepted(project):
    store = WorkProductStore(project)
    store.create("Review", "评审", "body", object_id="REV-A")
    path = store._object_dir("REV-A") / "current.json"
    path.write_text("{broken", encoding="utf-8")

    with pytest.raises(ValueError, match="Corrupt work-product"):
        store.get("REV-A")


def test_revision_files_are_never_overwritten(project):
    store = WorkProductStore(project)
    store.create("TestCase", "用例", "body", object_id="TST-A")
    revision_path = store._revision_path("TST-A", 1)
    before = json.loads(revision_path.read_text(encoding="utf-8"))

    with pytest.raises(FileExistsError):
        store._write_new_revision(revision_path, {**before, "content": "tampered"})

    assert json.loads(revision_path.read_text(encoding="utf-8")) == before


def test_revision_collision_never_deletes_preexisting_history(project):
    store = WorkProductStore(project)
    store.create("Requirement", "需求", "v1", object_id="REQ-COLLISION")
    collision = store._revision_path("REQ-COLLISION", 2)
    collision.parent.mkdir(parents=True, exist_ok=True)
    collision.write_bytes(b"preexisting immutable bytes")

    with pytest.raises(FileExistsError):
        store.revise("REQ-COLLISION", 1, {"content": "v2"})

    assert collision.read_bytes() == b"preexisting immutable bytes"
    assert store.get("REQ-COLLISION")["revision"] == 1


def test_reader_waits_for_multi_object_commit(project):
    writer = WorkProductStore(project)
    reader = WorkProductStore(project)
    writer.create("Requirement", "A", "a1", object_id="REQ-READ")
    writer.create("DesignItem", "B", "b1", object_id="DES-READ")
    entered_second_write = threading.Event()
    release_second_write = threading.Event()
    original_write = writer._atomic_write

    def pause_second_current(path, data):
        if path.name == "current.json" and path.parent.name == "DES-READ":
            entered_second_write.set()
            release_second_write.wait(2)
        return original_write(path, data)

    writer._atomic_write = pause_second_current
    operations = [
        {"id": "REQ-READ", "expected_revision": 1, "updates": {"content": "a2"}},
        {"id": "DES-READ", "expected_revision": 1, "updates": {"content": "b2"}},
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        write_result = pool.submit(writer.update_many, operations)
        assert entered_second_write.wait(1)
        read_result = pool.submit(reader.get, "REQ-READ")
        try:
            time.sleep(0.08)
            assert not read_result.done(), "reader observed a transaction before its commit completed"
        finally:
            release_second_write.set()
        write_result.result(timeout=2)
        assert read_result.result(timeout=2)["revision"] == 2
    assert reader.get("DES-READ")["revision"] == 2


def test_rollback_failure_is_explicit_and_blocks_later_writes(project, monkeypatch):
    store = WorkProductStore(project)
    store.create("Requirement", "需求", "v1", object_id="REQ-ROLLBACK-FAIL")
    original_write = store._atomic_write

    def fail_events(path, data):
        if path.name == "events.json":
            raise OSError("event failure")
        return original_write(path, data)

    def fail_revision_delete(path):
        raise OSError("revision delete failure")

    monkeypatch.setattr(store, "_atomic_write", fail_events)
    monkeypatch.setattr(store, "_delete_revision", fail_revision_delete)
    with pytest.raises(StorageRollbackError, match="rollback"):
        store.revise("REQ-ROLLBACK-FAIL", 1, {"content": "v2"})
    assert (store.root / "recovery-required.json").is_file()


def test_crash_between_current_and_event_is_recovered_before_read(project):
    store = WorkProductStore(project)
    original = store.create("Requirement", "需求", "v1", object_id="REQ-CRASH")
    script = r'''
import os
from yuleosh.evidence.workproduct_store import WorkProductStore
store = WorkProductStore(%r)
original = store._atomic_write
def crash_after_current(path, data):
    original(path, data)
    if path.name == "current.json":
        os._exit(0)
store._atomic_write = crash_after_current
store.revise("REQ-CRASH", 1, {"content": "uncommitted"})
''' % project
    subprocess.run([sys.executable, "-c", script], check=True, timeout=10)

    assert store.get("REQ-CRASH") == original
    assert len(store.events("REQ-CRASH")) == 1
    with pytest.raises(FileNotFoundError):
        store.get("REQ-CRASH", revision=2)


def test_event_log_hash_chain_detects_tampering_and_missing_log(project):
    store = WorkProductStore(project)
    store.create("Requirement", "需求", "v1", object_id="REQ-EVENT")
    store.revise("REQ-EVENT", 1, {"content": "v2"})
    events_path = store.root / "events.json"
    events = json.loads(events_path.read_text(encoding="utf-8"))
    events[0]["actor"] = "forged-actor"
    events_path.write_text(json.dumps(events), encoding="utf-8")

    with pytest.raises(ValueError, match="event"):
        store.events()

    events_path.unlink()
    with pytest.raises(ValueError, match="event"):
        store.events()


def test_post_create_revision_failure_is_rolled_back_and_retryable(project, monkeypatch):
    store = WorkProductStore(project)
    store.create("Requirement", "需求", "v1", object_id="REQ-POST-CREATE")
    original_fsync = store._fsync_dir
    failed = False

    def fail_once_after_revision_link(path):
        nonlocal failed
        if path == store._revision_path("REQ-POST-CREATE", 2).parent and not failed:
            failed = True
            raise OSError("post-link directory fsync failure")
        return original_fsync(path)

    monkeypatch.setattr(store, "_fsync_dir", fail_once_after_revision_link)
    with pytest.raises(OSError, match="post-link"):
        store.revise("REQ-POST-CREATE", 1, {"content": "v2"})
    monkeypatch.setattr(store, "_fsync_dir", original_fsync)

    with pytest.raises(FileNotFoundError):
        store.get("REQ-POST-CREATE", revision=2)
    assert store.get("REQ-POST-CREATE")["revision"] == 1
    assert store.revise("REQ-POST-CREATE", 1, {"content": "v2"})["revision"] == 2


def test_event_prefix_truncation_cannot_continue_on_new_chain(project):
    store = WorkProductStore(project)
    store.create("Requirement", "需求", "v1", object_id="REQ-TRUNCATE")
    store.revise("REQ-TRUNCATE", 1, {"content": "v2"})
    events_path = store.root / "events.json"
    events = json.loads(events_path.read_text(encoding="utf-8"))
    events_path.write_text(json.dumps(events[:1]), encoding="utf-8")

    with pytest.raises(ValueError, match="current"):
        store.events()
    with pytest.raises(ValueError, match="current"):
        store.revise("REQ-TRUNCATE", 2, {"content": "v3"})


def test_revision_identity_must_match_path(project):
    store = WorkProductStore(project)
    store.create("Requirement", "需求", "v1", object_id="REQ-IDENTITY")
    misplaced = store._revision_path("REQ-IDENTITY", 2)
    misplaced.write_bytes(store._revision_path("REQ-IDENTITY", 1).read_bytes())

    with pytest.raises(ValueError, match="identity"):
        store.get("REQ-IDENTITY", revision=2)
