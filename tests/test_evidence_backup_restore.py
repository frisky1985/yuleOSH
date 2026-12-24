"""M3.6 drill: snapshot backup, empty-environment restore, independent recompute."""

from __future__ import annotations

import hashlib
import json
import tempfile
import uuid

import pytest

from yuleosh.evidence.backend import LocalBackend
from yuleosh.evidence.migrate import (
    backup_postgres_to_snapshot,
    migrate_local_to_postgres,
    read_snapshot,
    restore_snapshot_to_postgres,
)
from yuleosh.evidence.postgres_backend import PostgresBackend
from yuleosh.evidence.workproduct_store import IntegrityError, RevisionConflict

pgserver = pytest.importorskip("pgserver")

_SERVER = None


def _dsn() -> str:
    global _SERVER
    if _SERVER is None:
        _SERVER = pgserver.get_server(tempfile.mkdtemp(prefix="yuleosh-pg-drill-"))
    return _SERVER.get_uri()


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _seed(project_dir) -> None:
    backend = LocalBackend(project_dir)
    requirement = backend.create(
        "Requirement",
        {"title": "REQ-DRILL", "content": "演练正文" * 50, "metadata": {"n": 1}},
        actor="alice",
    )
    backend.update(requirement["id"], {
        "title": "REQ-DRILL", "content": "演练正文" * 60, "metadata": {"n": 2},
    }, expected_revision=1, actor="alice")
    stdout = b"drill stdout bytes\n"
    artifacts = {"stdout": {
        "path": "objects/RUN-DRILL-1/artifacts/stdout.bin",
        "sha256": _digest(stdout), "size": len(stdout),
    }}
    backend.create(
        "TestRun", {"title": "run", "content": "", "artifacts": artifacts},
        actor="runner", object_id="RUN-DRILL-1", status="PASS",
        artifact_bytes={artifacts["stdout"]["path"]: stdout},
        event_type="test-executed",
    )


@pytest.fixture
def backed_up(tmp_path):
    """A migrated project plus its snapshot directory and summary."""
    source = tmp_path / "source"
    _seed(source)
    source_project = f"proj-{uuid.uuid4().hex[:12]}"
    migrate_local_to_postgres(source, _dsn(), source_project)
    snapshot_dir = tmp_path / "snapshot"
    summary = backup_postgres_to_snapshot(_dsn(), source_project, snapshot_dir)
    return source_project, snapshot_dir, summary


def test_backup_restore_into_empty_postgres_project_recomputes_everything(backed_up, tmp_path):
    source_project, snapshot_dir, summary = backed_up
    target_project = f"proj-{uuid.uuid4().hex[:12]}"

    restored = restore_snapshot_to_postgres(snapshot_dir, _dsn(), target_project)

    assert (restored["objects"], restored["revisions"], restored["events"]) == (
        summary["objects"], summary["revisions"], summary["events"],
    )
    assert restored["revision_sha256"] == summary["revision_sha256"]
    assert restored["event_sha256"] == summary["event_sha256"]
    assert restored["head"] == summary["head"]

    target = PostgresBackend(_dsn(), target_project)
    assert target.verify_integrity() == {"ok": True, "objects": 2, "events": 3}
    assert target.read_raw("RUN-DRILL-1", "stdout") == b"drill stdout bytes\n"
    # The audit pack is recomputable from the restored project alone.
    from yuleosh.evidence.audit_pack import create_audit_pack, verify_audit_pack
    from yuleosh.evidence.workproduct_service import WorkProductService

    service = WorkProductService(tmp_path / "restored", store=target,
                                 project_id=target_project)
    verification = verify_audit_pack(create_audit_pack(service).read_bytes())
    assert verification["ok"] is True
    assert verification["project_id"] == target_project
    assert verification["entries"] > 0


def test_restore_rejects_an_altered_snapshot_member(backed_up):
    _, snapshot_dir, _ = backed_up
    member = snapshot_dir / "objects" / "RUN-DRILL-1" / "artifacts" / "stdout.bin"
    member.write_bytes(b"tampered stdout bytes\n")
    target_project = f"proj-{uuid.uuid4().hex[:12]}"

    with pytest.raises(IntegrityError):
        restore_snapshot_to_postgres(snapshot_dir, _dsn(), target_project)
    assert PostgresBackend(_dsn(), target_project).verify_integrity() == {
        "ok": True, "objects": 0, "events": 0,
    }


def test_restore_rejects_a_forged_manifest_summary(backed_up):
    _, snapshot_dir, _ = backed_up
    manifest_path = snapshot_dir / "snapshot-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["summary"]["events"] = 0  # lie about the evidence without touching bytes
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(IntegrityError, match="summary"):
        read_snapshot(snapshot_dir)


def test_restore_rejects_a_non_empty_target(backed_up):
    _, snapshot_dir, _ = backed_up
    target_project = f"proj-{uuid.uuid4().hex[:12]}"
    restore_snapshot_to_postgres(snapshot_dir, _dsn(), target_project)

    with pytest.raises(RevisionConflict):
        restore_snapshot_to_postgres(snapshot_dir, _dsn(), target_project)


def test_backup_refuses_a_non_empty_snapshot_directory(backed_up, tmp_path):
    source_project, _, _ = backed_up
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "keep.txt").write_text("do not overwrite", encoding="utf-8")

    with pytest.raises(RevisionConflict):
        backup_postgres_to_snapshot(_dsn(), source_project, occupied)
    assert (occupied / "keep.txt").read_text(encoding="utf-8") == "do not overwrite"


def test_cli_backup_and_restore_round_trip(backed_up, tmp_path, capsys):
    from yuleosh.cli.commands.evidence import cmd_evidence

    source_project, snapshot_dir, summary = backed_up
    target_project = f"proj-{uuid.uuid4().hex[:12]}"

    class BackupArgs:
        evidence_sub = "backup"
        project_id = source_project
        output = str(tmp_path / "second-snapshot")
        dsn = _dsn()

    assert cmd_evidence(BackupArgs) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["ok"] is True
    assert second["revision_sha256"] == summary["revision_sha256"]

    class RestoreArgs:
        evidence_sub = "restore"
        snapshot = str(snapshot_dir)
        project_id = target_project
        dsn = _dsn()
        object_store = None
        local_dir = None

    assert cmd_evidence(RestoreArgs) == 0
    restored = json.loads(capsys.readouterr().out)
    assert restored["ok"] is True
    assert restored["event_sha256"] == summary["event_sha256"]


def test_cli_restore_failure_is_reported_as_failure(tmp_path, capsys):
    from yuleosh.cli.commands.evidence import cmd_evidence

    class RestoreArgs:
        evidence_sub = "restore"
        snapshot = str(tmp_path / "missing-snapshot")
        project_id = f"proj-{uuid.uuid4().hex[:12]}"
        dsn = _dsn()
        object_store = None
        local_dir = None

    assert cmd_evidence(RestoreArgs) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["command"] == "restore"


def test_cli_restore_into_empty_local_project(backed_up, tmp_path, capsys):
    from yuleosh.cli.commands.evidence import cmd_evidence

    _, snapshot_dir, summary = backed_up
    target_dir = tmp_path / "local-restored"

    class RestoreArgs:
        evidence_sub = "restore"
        snapshot = str(snapshot_dir)
        project_id = "proj-local-drill"
        dsn = None
        object_store = None
        local_dir = str(target_dir)

    assert cmd_evidence(RestoreArgs) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["revision_sha256"] == summary["revision_sha256"]
    assert LocalBackend(target_dir).verify_integrity() == {"ok": True, "objects": 2, "events": 3}
