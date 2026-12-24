"""WorkProductService running entirely on the PostgreSQL backend."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import uuid

import pytest

from yuleosh.evidence.postgres_backend import PostgresBackend
from yuleosh.evidence.workproduct_service import WorkProductService

pgserver = pytest.importorskip("pgserver")

_SERVER = None


def _dsn() -> str:
    global _SERVER
    if _SERVER is None:
        _SERVER = pgserver.get_server(tempfile.mkdtemp(prefix="yuleosh-pg-svc-"))
    return _SERVER.get_uri()


HEADINGS = {
    "Requirement": ("需求背景", "功能需求", "接口与约束", "验收标准", "风险与假设"),
}


def document(kind: str) -> str:
    chunks = []
    for index, heading in enumerate(HEADINGS[kind], 1):
        chunks.append(f"## {heading}\n\n证据-{index}：" + "这是可核验的工程细节与约束。" * 35)
    return f"# {kind}\n\n" + "\n\n".join(chunks)


def actor(role="reviewer", user_id=None):
    return {"user_id": user_id or f"{role}-user", "role": role, "attributable": True}


@pytest.fixture
def pg_service(tmp_path):
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    store = PostgresBackend(_dsn(), f"proj-{uuid.uuid4().hex[:12]}")
    service = WorkProductService(project_dir, store=store, project_id=store.project_id)
    return service, store, project_dir


def test_full_review_and_baseline_lifecycle_runs_on_postgres(pg_service):
    service, store, project_dir = pg_service
    obj = service.create("Requirement", {"title": "R", "content": document("Requirement")},
                         actor=actor("developer"))
    service.machine_check(obj["id"], 1, actor=actor("developer"))
    service.submit(obj["id"], 1, actor=actor("developer"))
    approved = service.review(obj["id"], 1, "APPROVED", "ok", actor=actor("quality_manager"))
    assert approved["status"] == "APPROVED"

    baseline = service.freeze_baseline("BL-PG", [obj["id"]], actor=actor("quality_manager"))
    assert baseline["members"][0]["sha256"] == approved["sha256"]
    assert service.get(obj["id"])["status"] == "BASELINED"

    assert {item["id"] for item in service.list()} == {obj["id"], baseline["id"]}
    event_types = [event["event_type"] for event in service.events(obj["id"])]
    assert event_types[0] == "created" and "reviewed" in event_types
    assert store.verify_integrity() == {"ok": True, "objects": 2, "events": 6}
    assert not (project_dir / ".osh" / "workproducts" / "objects").exists()


def test_real_execution_and_unlocked_validation_run_on_postgres(pg_service):
    service, store, _ = pg_service
    case = service.create("TestCase", {
        "title": "T",
        "content": "real execution binding",
        "metadata": {"owner": "qa"},
        "steps": [
            {"action": "run", "expected": "exit"},
            {"action": "read stdout", "expected": "raw bytes"},
            {"action": "inspect", "expected": "PASS is not a claim"},
        ],
    }, actor=actor("developer"))
    service.machine_check(case["id"], 1, actor=actor("developer"))
    run = service.execute_test(case["id"], [
        sys.executable, "-c",
        "import os,sys; sys.stdout.buffer.write(b'a\\x00b\\n'); sys.stderr.buffer.write(os.fsencode('错误'))",
    ], timeout_s=10, actor=actor("developer"), expected_revision=1)

    assert run["status"] == "PASS"
    stdout = service.read_raw(run["id"], "stdout")
    assert stdout == b"a\x00b\n"
    assert run["artifacts"]["stdout"]["sha256"] == hashlib.sha256(stdout).hexdigest()
    # submit re-reads TestRuns and artifacts under the lock (unlocked API path).
    ready = service.submit(case["id"], service.get(case["id"])["revision"],
                           actor=actor("developer"))
    assert ready["status"] == "READY_FOR_REVIEW"
    assert store.verify_integrity()["objects"] == 2


def test_audit_pack_export_from_postgres_verifies(pg_service):
    from yuleosh.evidence.audit_pack import create_audit_pack, verify_audit_pack

    service, _, project_dir = pg_service
    obj = service.create("Requirement", {"title": "R", "content": document("Requirement")},
                         actor=actor("developer"))
    pack = create_audit_pack(service)
    assert pack.is_file()
    assert pack.parent == project_dir / ".osh" / "workproducts" / "audit-packs"
    verification = verify_audit_pack(pack.read_bytes())
    assert verification["ok"] is True
    assert verification["project_id"] == service.project_id


def test_server_api_reads_and_writes_through_postgres(tmp_path, monkeypatch):
    from yuleosh.store import Store

    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    dsn = _dsn()
    monkeypatch.setenv("YULEOSH_EVIDENCE_DSN", dsn)
    Store().init_project("proj-online", org_id=7)

    from yuleosh.api.evidence import handle_evidence

    user = {"user_id": "u-admin", "org_id": 7, "email": "admin@example.com", "role": "admin"}
    created, status = handle_evidence("POST", "workproducts/proj-online", {
        "object_type": "Requirement", "title": "REQ-ONLINE", "content": "在线写入",
    }, {}, current_user=user)
    assert status == 201
    object_id = created["workproduct"]["id"]

    listed, status = handle_evidence("GET", "workproducts/proj-online", {}, {},
                                     current_user=user)
    assert status == 200
    assert [item["id"] for item in listed["workproducts"]] == [object_id]

    store = PostgresBackend(dsn, "proj-online")
    assert store.get(object_id)["title"] == "REQ-ONLINE"
    assert store.verify_integrity() == {"ok": True, "objects": 1, "events": 1}
    # The online path must not leave a second copy in the server-local layout.
    assert not (tmp_path / "projects" / "proj-online" / ".osh"
                / "workproducts" / "objects").exists()
