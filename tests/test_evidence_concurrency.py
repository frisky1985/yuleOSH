"""M3 acceptance: concurrent writers lose no evidence and never overwrite."""

from __future__ import annotations

import tempfile
import threading
import uuid

import pytest

from yuleosh.evidence.postgres_backend import PostgresBackend
from yuleosh.evidence.workproduct_service import WorkProductService
from yuleosh.evidence.workproduct_store import RevisionConflict

pgserver = pytest.importorskip("pgserver")

_SERVER = None


def _dsn() -> str:
    global _SERVER
    if _SERVER is None:
        _SERVER = pgserver.get_server(tempfile.mkdtemp(prefix="yuleosh-pg-conc-"))
    return _SERVER.get_uri()


def _service(project_id: str) -> WorkProductService:
    return WorkProductService(
        tempfile.mkdtemp(prefix="yuleosh-conc-"),
        store=PostgresBackend(_dsn(), project_id),
        project_id=project_id,
    )


def _data(title: str) -> dict:
    return {"title": title, "content": f"{title} 正文", "metadata": {}}


def test_concurrent_updates_have_one_winner_and_no_lost_event():
    project_id = f"proj-{uuid.uuid4().hex[:12]}"
    obj = _service(project_id).create("Requirement", _data("REQ-CONC"), actor="alice")
    barrier = threading.Barrier(3)
    outcomes: list[str] = []
    lock = threading.Lock()

    def contend(name: str) -> None:
        service = _service(project_id)
        barrier.wait()
        try:
            service.update(obj["id"], _data(f"REQ-{name}"), expected_revision=1, actor=name)
            outcome = "ok"
        except RevisionConflict:
            outcome = "conflict"
        with lock:
            outcomes.append(outcome)

    threads = [threading.Thread(target=contend, args=(name,)) for name in ("one", "two")]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join()

    assert sorted(outcomes) == ["conflict", "ok"]
    service = _service(project_id)
    assert service.get(obj["id"])["revision"] == 2
    events = service.events(obj["id"])
    assert [event["event_type"] for event in events] == ["created", "content-updated"]
    assert len({event["event_sha256"] for event in events}) == 2
    assert PostgresBackend(_dsn(), project_id).verify_integrity() == {
        "ok": True, "objects": 1, "events": 2,
    }


def test_concurrent_creates_keep_every_object_and_a_valid_event_chain():
    project_id = f"proj-{uuid.uuid4().hex[:12]}"
    barrier = threading.Barrier(3)
    errors: list[BaseException] = []

    def create(title: str) -> None:
        service = _service(project_id)
        barrier.wait()
        try:
            service.create("Requirement", _data(title), actor="alice")
        except BaseException as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=create, args=(f"REQ-PAR-{index}",)) for index in (1, 2)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join()

    assert errors == []
    service = _service(project_id)
    titles = sorted(item["title"] for item in service.list())
    assert titles == ["REQ-PAR-1", "REQ-PAR-2"]
    events = PostgresBackend(_dsn(), project_id).events()
    assert [event["sequence"] for event in events] == [1, 2]
    assert PostgresBackend(_dsn(), project_id).verify_integrity() == {
        "ok": True, "objects": 2, "events": 2,
    }
