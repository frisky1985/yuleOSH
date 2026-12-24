"""Byte-exact migration and backup/restore drill for the evidence library."""

from __future__ import annotations

import hashlib
import json
import tempfile
import uuid
from pathlib import Path

import pytest

from yuleosh.evidence.backend import LocalBackend
from yuleosh.evidence.migrate import (
    migrate_local_to_postgres,
    restore_snapshot_to_local,
    validate_snapshot,
)
from yuleosh.evidence.workproduct_store import IntegrityError, RevisionConflict


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _seed_project(project_dir: Path) -> LocalBackend:
    backend = LocalBackend(project_dir)
    requirement = backend.create(
        "Requirement",
        {"title": "REQ-MIG-1", "content": "迁移正文" * 50, "metadata": {"n": 1}},
        actor="alice",
    )
    backend.update(requirement["id"], {
        "title": "REQ-MIG-1", "content": "迁移正文" * 60, "metadata": {"n": 2},
    }, expected_revision=1, actor="alice")
    run_id = "RUN-MIG-1"
    stdout = b"real stdout bytes\n"
    artifacts = {"stdout": {
        "path": f"objects/{run_id}/artifacts/stdout.bin",
        "sha256": _digest(stdout), "size": len(stdout),
    }}
    backend.create(
        "TestRun", {"title": "run", "content": "", "artifacts": artifacts},
        actor="runner", object_id=run_id, status="PASS",
        artifact_bytes={artifacts["stdout"]["path"]: stdout},
        event_type="test-executed",
    )
    return backend


@pytest.fixture
def pg_dsn():
    pgserver = pytest.importorskip("pgserver")

    global _SERVER
    if _SERVER is None:
        _SERVER = pgserver.get_server(tempfile.mkdtemp(prefix="yuleosh-pg-mig-"))
    return _SERVER.get_uri()


_SERVER = None


def test_migration_preserves_every_digest_and_leaves_source_untouched(tmp_path, pg_dsn):
    project_dir = tmp_path / "source"
    source = _seed_project(project_dir)
    before_events = (project_dir / ".osh" / "workproducts" / "events.jsonl").read_bytes()
    before_revision = json.loads(
        (project_dir / ".osh" / "workproducts" / "objects"
         / "RUN-MIG-1" / "revisions/1.json").read_bytes()
    )["record_sha256"]

    project_id = f"proj-{uuid.uuid4().hex[:12]}"
    summary = migrate_local_to_postgres(project_dir, pg_dsn, project_id)

    assert summary["objects"] == 2
    assert summary["revisions"] == 3
    assert summary["events"] == 3
    assert summary["head"]["sequence"] == 3

    from yuleosh.evidence.postgres_backend import PostgresBackend

    target = PostgresBackend(pg_dsn, project_id)
    assert target.verify_integrity() == {"ok": True, "objects": 2, "events": 3}
    assert target.get("RUN-MIG-1", 1)["record_sha256"] == before_revision
    assert target.read_raw("RUN-MIG-1", "stdout") == b"real stdout bytes\n"
    assert [e["event_sha256"] for e in target.events()] == summary["event_sha256"]

    # Source is read-only throughout.
    assert (project_dir / ".osh" / "workproducts" / "events.jsonl").read_bytes() == before_events
    assert source.get("RUN-MIG-1")["revision"] == 1


def test_migration_refuses_a_non_empty_target(tmp_path, pg_dsn):
    project_dir = tmp_path / "source"
    _seed_project(project_dir)
    project_id = f"proj-{uuid.uuid4().hex[:12]}"
    migrate_local_to_postgres(project_dir, pg_dsn, project_id)

    with pytest.raises(RevisionConflict):
        migrate_local_to_postgres(project_dir, pg_dsn, project_id)


def test_tampered_snapshot_is_rejected_before_writing(tmp_path, pg_dsn):
    project_dir = tmp_path / "source"
    source = _seed_project(project_dir)
    files = source.export_files()
    files["objects/RUN-MIG-1/artifacts/stdout.bin"] = b"fake stdout bytes\n"

    with pytest.raises(IntegrityError):
        validate_snapshot(files)

    from yuleosh.evidence.postgres_backend import PostgresBackend

    project_id = f"proj-{uuid.uuid4().hex[:12]}"
    target = PostgresBackend(pg_dsn, project_id)
    with pytest.raises(IntegrityError):
        target.import_snapshot(files)
    assert target.verify_integrity() == {"ok": True, "objects": 0, "events": 0}


def test_cli_migrate_reports_failures_as_failures(tmp_path, capsys):
    from yuleosh.cli.commands.evidence import cmd_evidence

    class Args:
        evidence_sub = "migrate"
        source = str(tmp_path / "missing")
        project_id = "proj-cli"
        dsn = None
        object_store = None

    assert cmd_evidence(Args) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert "not found" in payload["error"]


def test_cli_migrate_succeeds_against_postgres(tmp_path, pg_dsn, capsys):
    from yuleosh.cli.commands.evidence import cmd_evidence

    project_dir = tmp_path / "source"
    _seed_project(project_dir)

    class Args:
        evidence_sub = "migrate"
        source = str(project_dir)
        project_id = f"proj-{uuid.uuid4().hex[:12]}"
        object_store = None

    Args.dsn = pg_dsn
    assert cmd_evidence(Args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["objects"] == 2
    assert payload["events"] == 3


def test_backup_restore_drill_rebuilds_an_independently_verifiable_audit_pack(tmp_path, pg_dsn):
    project_dir = tmp_path / "source"
    _seed_project(project_dir)
    project_id = f"proj-{uuid.uuid4().hex[:12]}"
    summary = migrate_local_to_postgres(project_dir, pg_dsn, project_id)

    from yuleosh.evidence.postgres_backend import PostgresBackend

    backup = PostgresBackend(pg_dsn, project_id).export_files()
    restored_dir = tmp_path / "restored"
    restored = restore_snapshot_to_local(backup, restored_dir)

    assert (restored["objects"], restored["revisions"], restored["events"]) == (
        summary["objects"], summary["revisions"], summary["events"],
    )
    assert restored["revision_sha256"] == summary["revision_sha256"]
    assert restored["event_sha256"] == summary["event_sha256"]

    from yuleosh.evidence.audit_pack import create_audit_pack, verify_audit_pack
    from yuleosh.evidence.workproduct_service import WorkProductService

    service = WorkProductService(restored_dir, project_id="restored")
    verification = verify_audit_pack(create_audit_pack(service).read_bytes())
    assert verification["ok"] is True
    assert verification["entries"] > 0
