"""Contract tests every evidence backend must satisfy.

The same suite is parameterised over backend factories so a server backend
cannot drift from the local implementation.  Only contract operations are
used here; storage-internal helpers stay backend-private.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import uuid

import pytest

from yuleosh.evidence.backend import EvidenceBackend, LocalBackend
from yuleosh.evidence.workproduct_store import RevisionConflict

_PG_SERVER = None


def _local(tmp_path):
    return LocalBackend(tmp_path)


def _postgres(tmp_path):
    """Embedded PostgreSQL; the whole module skips when it is unavailable."""
    import pgserver

    global _PG_SERVER
    if _PG_SERVER is None:
        _PG_SERVER = pgserver.get_server(tempfile.mkdtemp(prefix="yuleosh-pg-"))
    from yuleosh.evidence.postgres_backend import PostgresBackend

    return PostgresBackend(_PG_SERVER.get_uri(), f"proj-{uuid.uuid4().hex[:12]}")


BACKEND_FACTORIES = [
    pytest.param(_local, id="local"),
    pytest.param(_postgres, id="postgres"),
]


@pytest.fixture(params=BACKEND_FACTORIES)
def backend(tmp_path, request):
    factory = request.param
    return factory(tmp_path)


def _data(title="REQ-1", n=1):
    return {
        "title": title,
        "content": f"revision {n} " + "证据内容" * 40,
        "metadata": {"n": n},
    }


def test_create_get_list_and_events_are_revisioned(backend):
    assert isinstance(backend, EvidenceBackend)
    first = backend.create("Requirement", _data(), actor="alice")

    assert first["revision"] == 1
    assert backend.get(first["id"])["title"] == "REQ-1"
    assert backend.verify_integrity() == {"ok": True, "objects": 1, "events": 1}
    assert [item["id"] for item in backend.list()] == [first["id"]]
    assert [item["id"] for item in backend.list("Requirement")] == [first["id"]]
    assert backend.list("TestCase") == []

    second = backend.update(first["id"], _data(n=2), expected_revision=1, actor="alice")
    assert second["revision"] == 2
    assert backend.get(first["id"], revision=1)["content"] == first["content"]
    assert backend.get(first["id"], revision=1)["status"] == "HISTORICAL"

    events = backend.events(first["id"])
    assert [event["event_type"] for event in events] == ["created", "updated"]
    assert [event["sequence"] for event in events] == [1, 2]
    assert backend.verify_integrity()["events"] == 2


def test_stale_expected_revision_is_rejected(backend):
    first = backend.create("Requirement", _data(), actor="alice")
    backend.update(first["id"], _data(n=2), expected_revision=1, actor="alice")

    with pytest.raises(RevisionConflict):
        backend.update(first["id"], _data(n=3), expected_revision=1, actor="mallory")
    assert backend.get(first["id"])["revision"] == 2


def test_multi_object_update_is_atomic(backend):
    a = backend.create("Requirement", _data("A"), actor="alice")
    b = backend.create("DesignItem", _data("B"), actor="alice")
    before_events = len(backend.events())

    def validator(candidate):
        if candidate["id"] == b["id"]:
            raise ValueError("evidence changed under lock")

    with pytest.raises(ValueError, match="under lock"):
        backend.update_many([
            {"object_id": a["id"], "expected_revision": 1, "data": _data("A", 2)},
            {"object_id": b["id"], "expected_revision": 1, "data": _data("B", 2)},
        ], actor="alice", validator=validator)

    assert backend.get(a["id"])["revision"] == 1
    assert backend.get(b["id"])["revision"] == 1
    assert len(backend.events()) == before_events


def test_pointer_transition_keeps_record_bytes(backend):
    obj = backend.create("Requirement", _data(), actor="alice")
    record_before = backend.get(obj["id"])

    moved = backend.transition(obj["id"], 1, {"status": "APPROVED"}, actor="reviewer",
                               event_type="approved")
    assert moved["revision"] == 1
    assert backend.get(obj["id"])["status"] == "APPROVED"
    assert backend.get(obj["id"])["sha256"] == record_before["sha256"]
    assert backend.events(obj["id"])[-1]["event_type"] == "approved"


def test_execution_artifacts_are_readable_and_sha_checked(backend):
    run_id = "RUN-CONTRACT-1"
    stdout = b"real stdout\n"
    stderr = b""
    artifacts = {
        "stdout": {
            "path": f"objects/{run_id}/artifacts/stdout.bin",
            "sha256": hashlib.sha256(stdout).hexdigest(),
            "size": len(stdout),
        },
        "stderr": {
            "path": f"objects/{run_id}/artifacts/stderr.bin",
            "sha256": hashlib.sha256(stderr).hexdigest(),
            "size": len(stderr),
        },
    }
    backend.create(
        "TestRun", {"title": "run", "content": "", "artifacts": artifacts},
        actor="runner", object_id=run_id, status="PASS",
        artifact_bytes={
            artifacts["stdout"]["path"]: stdout,
            artifacts["stderr"]["path"]: stderr,
        },
        event_type="test-executed",
    )

    assert backend.read_raw(run_id, "stdout") == stdout
    assert backend.read_raw(run_id, "stderr") == stderr
    with pytest.raises(ValueError):
        backend.read_raw(run_id, "execution")
    assert backend.verify_integrity() == {"ok": True, "objects": 1, "events": 1}


def test_snapshot_contains_event_log_and_object_records(backend, tmp_path):
    obj = backend.create("Requirement", _data(), actor="alice")
    snapshot = backend.snapshot_files()

    assert json.loads(snapshot["event-head.json"])["sequence"] == 1
    events = [json.loads(line) for line in snapshot["events.jsonl"].splitlines() if line]
    assert [event["object_id"] for event in events] == [obj["id"]]
    record = json.loads(snapshot[f"objects/{obj['id']}/revisions/1.json"])
    assert record["record_sha256"] == obj["sha256"]
    assert json.loads(snapshot["snapshot-integrity.json"]) == {
        "ok": True, "objects": 1, "events": 1,
    }


def test_lock_scoped_operations_match_between_backends(backend):
    with backend.locked(recover=True):
        first = backend.new_object("Requirement", _data(), "alice", "WP-LOCK-1", "DRAFT")
        second = backend.new_object("DesignItem", _data("D"), "alice", "WP-LOCK-2", "DRAFT")

        def current_of(record):
            return {
                "id": record["id"], "object_type": record["object_type"], "revision": 1,
                "sha256": record["record_sha256"], "status": "DRAFT",
                "machine_check": None, "reviews": [], "test_run_ids": [],
                "updated_at": record["updated_at"], "updated_by": record["updated_by"],
            }

        candidates = backend.commit_entries([
            {"record": first, "current": current_of(first), "event_type": "created"},
            {"record": second, "current": current_of(second), "event_type": "created"},
        ], "alice", None)

        assert [item["id"] for item in candidates] == ["WP-LOCK-1", "WP-LOCK-2"]
        assert backend.integrity() == {"ok": True, "objects": 2, "events": 2}
        assert backend.current("WP-LOCK-1")["title"] == "REQ-1"
        assert backend.at_revision("WP-LOCK-1", 1)["title"] == "REQ-1"
        assert backend.object_ids() == ["WP-LOCK-1", "WP-LOCK-2"]
        assert [event["object_id"] for event in backend.read_events()] == [
            "WP-LOCK-1", "WP-LOCK-2",
        ]

    staging = backend.staging_dir("RUN-STAGE-1")
    assert staging.name == "RUN-STAGE-1"
    assert staging.parent.name == "staging"
