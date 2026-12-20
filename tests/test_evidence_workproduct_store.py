#!/usr/bin/env python3

# @tests src/yuleosh/evidence/workproduct_store.py
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Tests for the persistent ASPICE work-product and revision store."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from yuleosh.evidence.workproduct_store import WorkProductStore


TYPE_PREFIXES = {
    "Requirement": "REQ",
    "DesignItem": "DSN",
    "CodeChange": "CODE",
    "TestCase": "TC",
    "TestRun": "TRUN",
    "Review": "REV",
    "Defect": "DEF",
    "Baseline": "BSL",
}


def _document(statement: str) -> dict:
    return {
        "statement": statement,
        "acceptance_criteria": ["The stored statement is readable."],
    }


def _document_sha256(document) -> str:
    payload = json.dumps(document, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _revision_path(store: WorkProductStore, object_id: str, revision: int) -> Path:
    return store.root / "revisions" / object_id / f"{revision}.json"


def test_create_persists_current_object_and_immutable_revision_one(tmp_path: Path):
    store = WorkProductStore(tmp_path)
    document = _document("The system shall retain requirement history.")

    created = store.create(
        "Requirement", "Retain requirement history", document, actor="alice"
    )

    assert store.root == tmp_path / "evidence" / "workbench"
    assert re.fullmatch(r"REQ-\d{8}-[0-9a-f]{8}", created["id"])
    assert created["type"] == "Requirement"
    assert created["title"] == "Retain requirement history"
    assert created["document"] == document
    assert created["revision"] == 1
    assert created["status"] == "DRAFT"
    assert created["content_sha256"] == _document_sha256(document)
    assert created["history"][0]["action"] == "created"
    assert created["history"][0]["revision"] == 1
    assert created["history"][0]["actor"] == "alice"
    assert created["links"] == []
    assert created["fields"] == {}
    assert created["supersedes"] is None

    current_path = store.root / "objects" / f"{created['id']}.json"
    revision_path = _revision_path(store, created["id"], 1)
    assert json.loads(current_path.read_text(encoding="utf-8")) == created
    assert json.loads(revision_path.read_text(encoding="utf-8")) == created
    assert store.load(created["id"]) == created
    assert store.load_revision(created["id"], 1) == created

    events = store.events()
    assert len(events) == 1
    assert events[0]["action"] == "created"
    assert events[0]["object_id"] == created["id"]
    assert events[0]["actor"] == "alice"
    assert events[0]["revision"] == 1
    assert events[0]["timestamp"]


def test_revise_creates_revision_two_without_changing_revision_one(tmp_path: Path):
    store = WorkProductStore(tmp_path)
    old_document = _document("Old candidate content")
    created = store.create("Requirement", "Old title", old_document, actor="alice")
    new_document = _document("New candidate content with more detail")

    revised = store.revise(
        created["id"],
        {
            "title": "New title",
            "document": new_document,
            "fields": {"source": "human-review"},
            "status": "APPROVED",
        },
        actor="bob",
    )

    assert revised["revision"] == 2
    assert revised["title"] == "New title"
    assert revised["document"] == new_document
    assert revised["document"] != old_document
    assert revised["fields"] == {"source": "human-review"}
    assert revised["status"] == "DRAFT"
    assert revised["supersedes"] == {"id": created["id"], "revision": 1}
    assert revised["content_sha256"] == _document_sha256(new_document)
    assert revised["content_sha256"] != created["content_sha256"]
    assert [entry["action"] for entry in revised["history"]] == ["created", "revised"]
    assert revised["history"][-1]["actor"] == "bob"
    assert revised["history"][-1]["revision"] == 2

    revision_one = store.load_revision(created["id"], 1)
    revision_two = store.load_revision(created["id"], 2)
    assert revision_one == created
    assert revision_one["document"] == old_document
    assert revision_one["revision"] == 1
    assert revision_two == revised
    assert store.load(created["id"]) == revised

    events = store.events(created["id"])
    assert [event["action"] for event in events] == ["created", "revised"]
    assert [event["revision"] for event in events] == [1, 2]
    assert [event["actor"] for event in events] == ["alice", "bob"]


@pytest.mark.parametrize(
    "object_type,prefix",
    [(kind, prefix) for kind, prefix in TYPE_PREFIXES.items() if kind != "Baseline"],
)
def test_supported_types_generate_their_id_prefix(
    tmp_path: Path, object_type: str, prefix: str
):
    created = WorkProductStore(tmp_path).create(
        object_type, object_type, {"candidate": True}, actor="author"
    )

    assert created["id"].startswith(f"{prefix}-")
    assert re.fullmatch(rf"{prefix}-\d{{8}}-[0-9a-f]{{8}}", created["id"])


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        "..",
        "../REQ-20261220-deadbeef",
        "REQ/20261220/deadbeef",
        "REQ\\20261220\\deadbeef",
        "REQ-20261220-short",
        "UNKNOWN-20261220-deadbeef",
        "req-20261220-deadbeef",
    ],
)
def test_invalid_object_ids_are_rejected(tmp_path: Path, bad_id: str):
    store = WorkProductStore(tmp_path)

    with pytest.raises(ValueError):
        store.load(bad_id)
    with pytest.raises(ValueError):
        store.load_revision(bad_id, 1)
    with pytest.raises(ValueError):
        store.revise(bad_id, {"title": "bad"}, actor="mallory")
    with pytest.raises(ValueError):
        store.events(bad_id)


def test_well_formed_but_unknown_object_id_raises_file_not_found(tmp_path: Path):
    store = WorkProductStore(tmp_path)
    unknown_id = "REQ-20261220-deadbeef"

    with pytest.raises(FileNotFoundError):
        store.load(unknown_id)
    with pytest.raises(FileNotFoundError):
        store.load_revision(unknown_id, 1)
    with pytest.raises(FileNotFoundError):
        store.revise(unknown_id, {"title": "missing"}, actor="bob")
    with pytest.raises(FileNotFoundError):
        store.events(unknown_id)


def test_existing_revision_is_never_overwritten(tmp_path: Path):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")
    duplicate = _revision_path(store, created["id"], 2)
    duplicate.parent.mkdir(parents=True, exist_ok=True)
    duplicate.write_text('{"sentinel": "keep me"}', encoding="utf-8")

    with pytest.raises(FileExistsError):
        store.revise(created["id"], {"document": _document("v2")}, actor="bob")

    assert duplicate.read_text(encoding="utf-8") == '{"sentinel": "keep me"}'
    assert store.load(created["id"]) == created
    assert [event["action"] for event in store.events()] == ["created"]


def test_corrupt_current_json_fails_load_and_list_explicitly(tmp_path: Path):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")
    current_path = store.root / "objects" / f"{created['id']}.json"
    current_path.write_text("{not-json", encoding="utf-8")

    with pytest.raises(json.JSONDecodeError):
        store.load(created["id"])
    with pytest.raises(json.JSONDecodeError):
        store.list()


def test_corrupt_revision_json_fails_explicitly(tmp_path: Path):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")
    _revision_path(store, created["id"], 1).write_text("[broken", encoding="utf-8")

    with pytest.raises(json.JSONDecodeError):
        store.load_revision(created["id"], 1)


def test_corrupt_event_json_fails_explicitly(tmp_path: Path):
    store = WorkProductStore(tmp_path)
    store.create("Requirement", "Title", _document("v1"), actor="alice")
    event_path = next((store.root / "events").glob("*.json"))
    event_path.write_text("not-json", encoding="utf-8")

    with pytest.raises(json.JSONDecodeError):
        store.events()


def test_list_event_order_custom_events_and_restart_are_stable(tmp_path: Path):
    store = WorkProductStore(tmp_path)
    requirement = store.create(
        "Requirement", "Requirement", _document("v1"), actor="alice"
    )
    design = store.create("DesignItem", "Design", {"diagram": "v1"}, actor="alice")
    revised = store.revise(
        requirement["id"], {"document": _document("v2")}, actor="bob"
    )
    custom = store.append_event(
        action="review-noted",
        object_id=requirement["id"],
        actor="carol",
        revision=2,
    )

    reopened = WorkProductStore(tmp_path)
    assert [item["id"] for item in reopened.list()] == sorted(
        [requirement["id"], design["id"]]
    )
    assert reopened.load(requirement["id"]) == revised
    assert reopened.load_revision(requirement["id"], 1) == requirement
    assert [event["action"] for event in reopened.events()] == [
        "created",
        "created",
        "revised",
        "review-noted",
    ]
    assert reopened.events()[-1] == custom
    assert [event["action"] for event in reopened.events(requirement["id"])] == [
        "created",
        "revised",
        "review-noted",
    ]
    assert [event["sequence"] for event in reopened.events()] == [1, 2, 3, 4]


def test_all_json_writes_use_same_directory_temporary_file_and_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = WorkProductStore(tmp_path)
    replace_calls: list[tuple[Path, Path]] = []
    real_replace = os.replace

    def recording_replace(src, dst):
        replace_calls.append((Path(src), Path(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(
        "yuleosh.evidence.workproduct_store.os.replace", recording_replace
    )
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")
    store.revise(created["id"], {"document": _document("v2")}, actor="bob")

    assert len(replace_calls) == 6
    for temporary, destination in replace_calls:
        assert temporary.parent == destination.parent
        assert temporary.name.endswith(".tmp")
        assert not temporary.exists()


def test_concurrent_append_event_has_unique_sequences_and_no_lost_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")
    real_replace = os.replace

    def slow_event_replace(src, dst):
        if Path(dst).parent == store.events_dir:
            time.sleep(0.05)
        real_replace(src, dst)

    monkeypatch.setattr(
        "yuleosh.evidence.workproduct_store.os.replace", slow_event_replace
    )
    stores = [WorkProductStore(tmp_path), WorkProductStore(tmp_path)]
    start = threading.Barrier(2)

    def append(concurrent_store: WorkProductStore, actor: str):
        start.wait(timeout=5)
        return concurrent_store.append_event(
            action="concurrent-note",
            object_id=created["id"],
            actor=actor,
            revision=1,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(append, concurrent_store, actor)
            for concurrent_store, actor in zip(stores, ("bob", "carol"))
        ]
        appended = [future.result(timeout=10) for future in futures]

    assert sorted(event["sequence"] for event in appended) == [2, 3]
    events = store.events()
    assert [event["sequence"] for event in events] == [1, 2, 3]
    assert {event["actor"] for event in events[1:]} == {"bob", "carol"}


def test_concurrent_revise_creates_distinct_revisions_and_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")
    real_replace = os.replace
    revision_dir = store.revisions_dir / created["id"]

    def slow_revision_and_event_replace(src, dst):
        if Path(dst).parent in (revision_dir, store.events_dir):
            time.sleep(0.05)
        real_replace(src, dst)

    monkeypatch.setattr(
        "yuleosh.evidence.workproduct_store.os.replace",
        slow_revision_and_event_replace,
    )
    stores = [WorkProductStore(tmp_path), WorkProductStore(tmp_path)]
    start = threading.Barrier(2)

    def revise(concurrent_store: WorkProductStore, title: str):
        start.wait(timeout=5)
        return concurrent_store.revise(
            created["id"], {"title": title}, actor=title
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(revise, concurrent_store, title)
            for concurrent_store, title in zip(stores, ("writer-a", "writer-b"))
        ]
        revisions = [future.result(timeout=10) for future in futures]

    assert sorted(item["revision"] for item in revisions) == [2, 3]
    assert store.load(created["id"])["revision"] == 3
    assert {
        store.load_revision(created["id"], 2)["title"],
        store.load_revision(created["id"], 3)["title"],
    } == {"writer-a", "writer-b"}
    events = store.events()
    assert [event["sequence"] for event in events] == [1, 2, 3]
    assert [event["action"] for event in events] == ["created", "revised", "revised"]
    assert [event["revision"] for event in events] == [1, 2, 3]


def test_create_event_failure_rolls_back_and_allows_clean_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = WorkProductStore(tmp_path)
    real_replace = os.replace
    failed = False

    def fail_create_event_once(src, dst):
        nonlocal failed
        if not failed and Path(dst).parent == store.events_dir:
            failed = True
            raise OSError("injected create event failure")
        real_replace(src, dst)

    monkeypatch.setattr(
        "yuleosh.evidence.workproduct_store.os.replace", fail_create_event_once
    )
    with pytest.raises(OSError, match="injected create event failure"):
        store.create("Requirement", "Title", _document("v1"), actor="alice")

    assert failed
    assert store.list() == []
    assert store.events() == []
    assert list(store.revisions_dir.rglob("*.json")) == []

    created = store.create("Requirement", "Title", _document("v1"), actor="alice")
    assert created["revision"] == 1
    assert store.load(created["id"]) == created
    assert store.load_revision(created["id"], 1) == created
    assert [event["sequence"] for event in store.events()] == [1]


def test_revise_current_failure_rolls_back_new_revision_and_allows_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")
    current_path = store.objects_dir / f"{created['id']}.json"
    revision_two = _revision_path(store, created["id"], 2)
    original_current = current_path.read_bytes()
    original_events = store.events()
    real_replace = os.replace
    failed = False

    def fail_current_once(src, dst):
        nonlocal failed
        if not failed and Path(dst) == current_path:
            failed = True
            raise OSError("injected current failure")
        real_replace(src, dst)

    monkeypatch.setattr(
        "yuleosh.evidence.workproduct_store.os.replace", fail_current_once
    )
    changes = {"document": _document("v2"), "title": "Revised"}
    with pytest.raises(OSError, match="injected current failure"):
        store.revise(created["id"], changes, actor="bob")

    assert failed
    assert current_path.read_bytes() == original_current
    assert not revision_two.exists()
    assert store.events() == original_events

    revised = store.revise(created["id"], changes, actor="bob")
    assert revised["revision"] == 2
    assert store.load_revision(created["id"], 1) == created
    assert store.load_revision(created["id"], 2) == revised
    assert [event["sequence"] for event in store.events()] == [1, 2]


def test_revise_event_failure_restores_current_and_allows_clean_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")
    current_path = store.objects_dir / f"{created['id']}.json"
    revision_two = _revision_path(store, created["id"], 2)
    original_current = current_path.read_bytes()
    original_events = store.events()
    real_replace = os.replace
    failed = False

    def fail_revise_event_once(src, dst):
        nonlocal failed
        if not failed and Path(dst).parent == store.events_dir:
            failed = True
            raise OSError("injected revise event failure")
        real_replace(src, dst)

    monkeypatch.setattr(
        "yuleosh.evidence.workproduct_store.os.replace", fail_revise_event_once
    )
    changes = {"document": _document("v2"), "title": "Revised"}
    with pytest.raises(OSError, match="injected revise event failure"):
        store.revise(created["id"], changes, actor="bob")

    assert failed
    assert current_path.read_bytes() == original_current
    assert not revision_two.exists()
    assert store.events() == original_events
    assert store.load(created["id"]) == created

    revised = store.revise(created["id"], changes, actor="bob")
    assert revised["revision"] == 2
    assert store.load_revision(created["id"], 1) == created
    assert store.load_revision(created["id"], 2) == revised
    assert [event["sequence"] for event in store.events()] == [1, 2]


def test_append_event_rejects_a_revision_that_does_not_exist(tmp_path: Path):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")

    with pytest.raises(FileNotFoundError):
        store.append_event(
            action="invalid-note",
            object_id=created["id"],
            actor="bob",
            revision=2,
        )
    assert [event["action"] for event in store.events()] == ["created"]


def test_structurally_invalid_current_json_fails_load_and_list_with_path(
    tmp_path: Path,
):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")
    current_path = store.objects_dir / f"{created['id']}.json"
    current_path.write_text("{}", encoding="utf-8")

    for operation in (lambda: store.load(created["id"]), store.list):
        with pytest.raises(ValueError) as exc_info:
            operation()
        assert str(current_path) in str(exc_info.value)

    wrong_types = dict(created)
    wrong_types["revision"] = "1"
    wrong_types["history"] = {}
    wrong_types["fields"] = []
    current_path.write_text(json.dumps(wrong_types), encoding="utf-8")
    with pytest.raises(ValueError) as exc_info:
        store.load(created["id"])
    assert str(current_path) in str(exc_info.value)


def test_structurally_invalid_revision_json_fails_with_path(tmp_path: Path):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")
    revision_path = _revision_path(store, created["id"], 1)
    revision_path.write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError) as exc_info:
        store.load_revision(created["id"], 1)
    assert str(revision_path) in str(exc_info.value)


def test_structurally_invalid_event_json_fails_with_path(tmp_path: Path):
    store = WorkProductStore(tmp_path)
    store.create("Requirement", "Title", _document("v1"), actor="alice")
    event_path = next(store.events_dir.glob("*.json"))
    event_path.write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError) as exc_info:
        store.events()
    assert str(event_path) in str(exc_info.value)


def test_update_metadata_is_atomic_current_only_and_appends_history_and_event(
    tmp_path: Path,
):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")
    revision_path = _revision_path(store, created["id"], 1)
    original_revision = revision_path.read_bytes()
    report = {"revision": 1, "summary": {"blocking": 0, "warning": 0, "pass": 1}}

    updated = store.update_metadata(
        created["id"],
        {"status": "MACHINE_CHECKED", "machine_check": report},
        actor="checker",
        action="machine_checked",
    )

    assert updated["revision"] == 1
    assert updated["status"] == "MACHINE_CHECKED"
    assert updated["machine_check"] == report
    assert updated["content_sha256"] == created["content_sha256"]
    assert updated["history"][-1]["action"] == "machine_checked"
    assert updated["history"][-1]["actor"] == "checker"
    assert updated["history"][-1]["revision"] == 1
    assert revision_path.read_bytes() == original_revision
    assert store.load_revision(created["id"], 1) == created
    assert store.events()[-1]["action"] == "machine_checked"
    assert store.events()[-1]["actor"] == "checker"


@pytest.mark.parametrize(
    "changes",
    [
        {"document": {"statement": "replacement"}},
        {"links": []},
        {"revision": 2},
        {"content_sha256": "0" * 64},
        {"history": []},
        {"title": "replacement"},
    ],
)
def test_update_metadata_rejects_unmanaged_fields_without_changes(
    tmp_path: Path, changes: dict
):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")

    with pytest.raises(ValueError, match="managed metadata"):
        store.update_metadata(
            created["id"], changes, actor="mallory", action="tampered"
        )
    assert store.load(created["id"]) == created
    assert [event["action"] for event in store.events()] == ["created"]


def test_update_metadata_event_failure_restores_current(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")
    current_path = store.objects_dir / f"{created['id']}.json"
    original_current = current_path.read_bytes()
    real_replace = os.replace
    failed = False

    def fail_event_once(src, dst):
        nonlocal failed
        if not failed and Path(dst).parent == store.events_dir:
            failed = True
            raise OSError("injected metadata event failure")
        real_replace(src, dst)

    monkeypatch.setattr("yuleosh.evidence.workproduct_store.os.replace", fail_event_once)
    with pytest.raises(OSError, match="injected metadata event failure"):
        store.update_metadata(
            created["id"], {"status": "READY_FOR_REVIEW"},
            actor="editor", action="submitted_for_review",
        )

    assert failed
    assert current_path.read_bytes() == original_current
    assert store.load(created["id"]) == created
    assert [event["action"] for event in store.events()] == ["created"]


def test_update_metadata_checks_revision_and_status_inside_write_lock(tmp_path: Path):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")

    with pytest.raises(ValueError, match="revision conflict"):
        store.update_metadata(
            created["id"], {"status": "READY_FOR_REVIEW"},
            actor="bob", action="submitted_for_review", expected_revision=2,
        )
    with pytest.raises(ValueError, match="status conflict"):
        store.update_metadata(
            created["id"], {"status": "READY_FOR_REVIEW"},
            actor="bob", action="submitted_for_review", expected_status="MACHINE_CHECKED",
        )
    assert store.load(created["id"]) == created
    assert [event["action"] for event in store.events()] == ["created"]

    updated = store.update_metadata(
        created["id"], {"status": "MACHINE_CHECKED"},
        actor="checker", action="machine_checked",
        expected_revision=1, expected_status="DRAFT",
    )
    assert updated["status"] == "MACHINE_CHECKED"
    assert updated["revision"] == 1


def test_revise_expected_revision_conflict_creates_no_revision_or_event(tmp_path: Path):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")

    with pytest.raises(ValueError, match="revision conflict"):
        store.revise(
            created["id"], {"document": _document("v2")}, actor="bob",
            expected_revision=2,
        )
    assert store.load(created["id"]) == created
    assert not _revision_path(store, created["id"], 2).exists()
    assert [event["action"] for event in store.events()] == ["created"]

    revised = store.revise(
        created["id"], {"document": _document("v2")}, actor="bob",
        expected_revision=1,
    )
    assert revised["revision"] == 2


def test_update_metadata_expected_history_length_conflict_has_no_side_effects(
    tmp_path: Path,
):
    store = WorkProductStore(tmp_path)
    created = store.create("Requirement", "Title", _document("v1"), actor="alice")

    with pytest.raises(ValueError, match="history conflict"):
        store.update_metadata(
            created["id"], {"status": "DRAFT"},
            actor="checker", action="machine_check_failed", expected_history_length=2,
        )
    assert store.load(created["id"]) == created
    assert [event["action"] for event in store.events()] == ["created"]

    updated = store.update_metadata(
        created["id"], {"status": "DRAFT"},
        actor="checker", action="machine_check_failed", expected_history_length=1,
    )
    assert len(updated["history"]) == 2
    assert [event["action"] for event in store.events()] == [
        "created", "machine_check_failed",
    ]
