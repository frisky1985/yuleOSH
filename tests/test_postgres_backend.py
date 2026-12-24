"""PostgreSQL metadata backend behaviour that the local store cannot express."""

from __future__ import annotations

import json
import tempfile
import threading
import uuid

import pytest

from yuleosh.evidence.backend import LocalBackend
from yuleosh.evidence.workproduct_store import RevisionConflict

pgserver = pytest.importorskip("pgserver")

from yuleosh.evidence.postgres_backend import PostgresBackend  # noqa: E402

_SERVER = None


def _dsn() -> str:
    global _SERVER
    if _SERVER is None:
        _SERVER = pgserver.get_server(tempfile.mkdtemp(prefix="yuleosh-pg-spec-"))
    return _SERVER.get_uri()


def _backend(project_id: str | None = None) -> PostgresBackend:
    return PostgresBackend(_dsn(), project_id or f"proj-{uuid.uuid4().hex[:12]}")


def _data(title="REQ-1", n=1):
    return {
        "title": title,
        "content": f"revision {n} " + "证据内容" * 40,
        "metadata": {"n": n},
    }


def _conn():
    import psycopg2

    return psycopg2.connect(_dsn())


def test_events_and_revisions_cannot_be_mutated():
    backend = _backend()
    obj = backend.create("Requirement", _data(), actor="alice")
    conn = _conn()
    try:
        with conn:
            with conn.cursor() as cur:
                with pytest.raises(Exception, match="append-only"):
                    cur.execute(
                        "UPDATE evidence_events SET actor = 'mallory' WHERE project_id = %s",
                        (backend.project_id,),
                    )
                conn.rollback()
                with pytest.raises(Exception, match="append-only"):
                    cur.execute(
                        "DELETE FROM evidence_revisions WHERE project_id = %s AND object_id = %s",
                        (backend.project_id, obj["id"]),
                    )
                conn.rollback()
    finally:
        conn.close()
    assert backend.verify_integrity() == {"ok": True, "objects": 1, "events": 1}


def test_cross_instance_cas_race_has_exactly_one_winner():
    project_id = f"proj-{uuid.uuid4().hex[:12]}"
    first = _backend(project_id).create("Requirement", _data(), actor="alice")
    barrier = threading.Barrier(3)
    outcomes: list[str] = []

    def contend(name: str) -> None:
        store = _backend(project_id)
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
    assert _backend(project_id).get(first["id"])["revision"] == 2


def test_derived_views_expose_baselines_and_reviews():
    backend = _backend()
    requirement = backend.create("Requirement", _data(), actor="alice")
    review = {
        "id": uuid.uuid4().hex, "decision": "APPROVED", "actor_id": "bob",
        "role": "reviewer", "reviewed_at": "2026-12-24T00:00:00+00:00",
        "revision": 1, "content_sha256": requirement["content_sha256"],
        "record_sha256": requirement["record_sha256"],
    }
    backend.transition(requirement["id"], 1, {"status": "APPROVED", "reviews": [review]},
                       actor="bob", event_type="reviewed")
    backend.create(
        "Baseline",
        {"title": "BL", "content": "frozen", "metadata": {},
         "members": [{"object_id": requirement["id"], "revision": 1,
                      "sha256": requirement["sha256"]}]},
        actor="alice", status="BASELINED", object_id="BL-VIEW-1",
    )

    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT baseline_id, revision, record_sha256, members FROM evidence_baselines "
                "WHERE project_id = %s",
                (backend.project_id,),
            )
            rows = cur.fetchall()
            cur.execute(
                "SELECT object_id, review_id, decision, actor_id, role FROM evidence_reviews "
                "WHERE project_id = %s",
                (backend.project_id,),
            )
            reviews = cur.fetchall()
    finally:
        conn.close()

    assert len(rows) == 1
    assert rows[0][0] == "BL-VIEW-1"
    assert rows[0][1] == 1
    assert rows[0][3][0]["object_id"] == requirement["id"]
    assert reviews == [(requirement["id"], review["id"], "APPROVED", "bob", "reviewer")]


def test_projects_are_isolated_from_each_other():
    first, second = _backend(), _backend()
    obj = first.create("Requirement", _data(), actor="alice", object_id="WP-SHARED")

    assert first.get("WP-SHARED")["title"] == "REQ-1"
    with pytest.raises(Exception):
        second.get("WP-SHARED")
    assert second.list() == []
    assert second.verify_integrity() == {"ok": True, "objects": 0, "events": 0}
    assert first.get(obj["id"])["revision"] == 1


def test_definition_sha_matches_the_local_backend(tmp_path):
    data = {
        "title": "同一份材料", "content": "正文" * 200,
        "metadata": {"design_layer": "detailed_design", "n": 3},
        "steps": None,
    }
    local = LocalBackend(tmp_path).create("DesignItem", data, actor="alice",
                                          object_id="WP-PARITY")
    remote = _backend().create("DesignItem", data, actor="alice", object_id="WP-PARITY")

    assert remote["definition_sha256"] == local["definition_sha256"]
    assert remote["content_sha256"] == local["content_sha256"]


def test_snapshot_matches_local_layout_and_event_chain(tmp_path):
    backend = _backend()
    requirement = backend.create("Requirement", _data(), actor="alice",
                                 object_id="WP-SNAP-1")
    backend.update(requirement["id"], _data(n=2), expected_revision=1, actor="alice")

    local = LocalBackend(tmp_path)
    local.create("Requirement", _data(), actor="alice", object_id="WP-SNAP-1")
    local.update("WP-SNAP-1", _data(n=2), expected_revision=1, actor="alice")

    remote_files = backend.snapshot_files()
    local_files = local.snapshot_files()
    assert set(remote_files) == set(local_files)

    rel = "objects/WP-SNAP-1/revisions/2.json"
    remote_record = json.loads(remote_files[rel])
    local_record = json.loads(local_files[rel])
    assert remote_record["record_sha256"] == backend.get("WP-SNAP-1")["sha256"]
    assert remote_record["definition_sha256"] == local_record["definition_sha256"]
    assert remote_record["content_sha256"] == local_record["content_sha256"]
    pointer = json.loads(remote_files["objects/WP-SNAP-1/current.json"])
    assert set(pointer) == {
        "id", "object_type", "revision", "sha256", "status", "machine_check",
        "reviews", "test_run_ids", "updated_at", "updated_by", "current_sha256",
    }
    assert pointer["sha256"] == backend.get("WP-SNAP-1")["sha256"]
    assert pointer["revision"] == 2

    remote_events = [json.loads(line) for line in remote_files["events.jsonl"].splitlines()]
    assert [(e["sequence"], e["event_type"]) for e in remote_events] == [
        (1, "created"), (2, "updated"),
    ]
    assert remote_events[-1]["event_sha256"] == backend.events()[-1]["event_sha256"]
    assert json.loads(remote_files["event-head.json"])["sequence"] == 2
    assert json.loads(remote_files["snapshot-integrity.json"]) == {
        "ok": True, "objects": 1, "events": 2,
    }
