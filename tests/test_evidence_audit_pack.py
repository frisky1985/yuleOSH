#!/usr/bin/env python3

"""Read-only, manifest-verifiable ASPICE audit-pack export tests."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import threading
import time
import zipfile
from pathlib import Path

import pytest

from test_evidence_governance import approve, canonical_hash, detailed_document
from yuleosh.desktop import issues, workspace
from yuleosh.evidence.audit_pack import export_audit_pack
from yuleosh.evidence.workproduct_service import WorkProductService
from yuleosh.evidence.workproduct_store import WorkProductStore


@pytest.fixture
def project_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path / "workspace"))
    project = workspace.create_project("audit")
    project_dir = workspace._project_dir(project["id"])
    return project["id"], WorkProductService(
        WorkProductStore(project_dir), project_id=project["id"]
    )


def populate(service: WorkProductService) -> dict:
    req = approve(
        service, "Requirement", "需求 <script>alert('中文')</script> & 审核"
    )
    design = approve(service, "DesignItem", "设计", links=[(req, "derived_from")])
    case = approve(
        service, "TestCase", "单元用例", level="UNIT",
        links=[(req, "verifies"), (design, "verifies")],
    )
    run = service.register_test_run(
        "external", [case["id"]], "IMPORTED", "PASS", b"raw \xff log\n", actor="tester"
    )
    defect = service.create_defect(
        "审核缺陷", actor="tester", severity="high", links=[case["id"]],
        test_run_id=run["id"], description="完整缺陷字段",
    )
    baseline = service.create_baseline(
        "冻结基线", [req["id"], design["id"], case["id"]],
        actor="quality", role="quality_manager",
    )
    return {"req": req, "design": design, "case": case, "run": run, "defect": defect, "baseline": baseline}


def test_audit_pack_has_complete_verifiable_readonly_manifest_after_restart(project_service):
    project_id, service = project_service
    items = populate(service)
    project_dir = Path(service.store.project_dir)
    (project_dir / ".env").write_text("API_KEY=DO_NOT_EXPORT_ENV", encoding="utf-8")
    (project_dir / "settings.json").write_text('{"api_key":"DO_NOT_EXPORT_SETTINGS"}', encoding="utf-8")
    (project_dir / "other.txt").write_text("DO_NOT_EXPORT_OTHER_PROJECT_FILE", encoding="utf-8")
    (service.store.root / "settings.json").write_text("DO_NOT_EXPORT_STORE_SETTINGS", encoding="utf-8")

    reopened = WorkProductService(WorkProductStore(project_dir), project_id=project_id)
    result = export_audit_pack(reopened)
    archive_path = Path(result["path"])
    assert archive_path.is_file()
    assert archive_path.parent == project_dir / "evidence" / "audit-packs"

    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        assert archive.testzip() is None
        assert len(names) == len(set(names))
        assert {"index.html", "manifest.json", "aspice.json", "traceability.json", "defects.json"} <= set(names)
        assert f"objects/{items['req']['id']}.json" in names
        assert f"revisions/{items['req']['id']}/1.json" in names
        assert f"baselines/{items['baseline']['id']}/baseline.json" in names
        assert f"baselines/{items['baseline']['id']}/snapshots/{items['req']['id']}.json" in names
        assert f"defects/{items['defect']['id']}.json" in names
        assert f"test-runs/{items['run']['id']}/execution.json" in names
        assert f"test-runs/{items['run']['id']}/raw.log" in names
        assert archive.read(f"test-runs/{items['run']['id']}/raw.log") == b"raw \xff log\n"

        manifest = json.loads(archive.read("manifest.json"))
        assert result["file_count"] == manifest["file_count"] == len(names) - 1
        assert result["manifest_sha256"] == manifest["manifest_sha256"]
        assert len(manifest["files"]) == manifest["file_count"]
        assert {entry["path"] for entry in manifest["files"]} == set(names) - {"manifest.json"}
        for entry in manifest["files"]:
            payload = archive.read(entry["path"])
            assert entry["sha256"] == hashlib.sha256(payload).hexdigest()
            assert entry["size"] == len(payload)
        digest_body = {"file_count": manifest["file_count"], "files": manifest["files"]}
        assert manifest["manifest_sha256"] == canonical_hash(digest_body)
        assert "canonical" in manifest["manifest_sha256_rule"]
        assert "manifest.json" in manifest["manifest_sha256_rule"]

        for info in archive.infolist():
            assert stat.S_IMODE(info.external_attr >> 16) == 0o444
            assert not info.is_dir()
            assert "\\" not in info.filename
            assert not info.filename.startswith("/")
            assert ".." not in Path(info.filename).parts

        index = archive.read("index.html").decode("utf-8")
        assert "非ASPICE合规认证" in index
        assert "&lt;script&gt;" in index
        assert "<script>alert" not in index
        assert "需求 &lt;script&gt;" in index
        aspice = json.loads(archive.read("aspice.json"))
        assert "非ASPICE合规认证" in aspice["disclaimer"]
        defect = json.loads(archive.read(f"defects/{items['defect']['id']}.json"))
        assert defect["description"] == "完整缺陷字段"
        assert defect["test_run_id"] == items["run"]["id"]

        all_payload = b"\n".join(archive.read(name) for name in names)
        for forbidden in (b"DO_NOT_EXPORT_ENV", b"DO_NOT_EXPORT_SETTINGS", b"DO_NOT_EXPORT_OTHER_PROJECT_FILE", b"DO_NOT_EXPORT_STORE_SETTINGS", b".env", b"API_KEY"):
            assert forbidden not in all_payload


def test_default_export_never_recursively_includes_previous_audit_packs(project_service):
    _, service = project_service
    approve(service, "Requirement", "普通需求")
    first = export_audit_pack(service)
    second = export_audit_pack(service)

    assert first["path"] != second["path"]
    with zipfile.ZipFile(second["path"]) as archive:
        assert not any("audit-packs" in name or name.endswith(".zip") for name in archive.namelist())
        assert Path(first["path"]).name not in archive.read("index.html").decode("utf-8")


def test_tampered_raw_evidence_is_exported_and_remains_attention(project_service):
    _, service = project_service
    case = approve(service, "TestCase", "case", level="UNIT")
    run = service.register_test_run("external", [case["id"]], "IMPORTED", "PASS", b"original", actor="tester")
    Path(run["fields"]["raw_log_path"]).write_bytes(b"tampered")

    assert service.queue()[0]["id"] == run["id"]
    assert service.queue()[0]["priority"] == 0
    assert service.aspice_view()["processes"]["SWE.4"]["status"] == "ATTENTION"
    result = export_audit_pack(service)

    with zipfile.ZipFile(result["path"]) as archive:
        assert archive.read(f"test-runs/{run['id']}/raw.log") == b"tampered"
        integrity = json.loads(archive.read(f"test-runs/{run['id']}/integrity.json"))
        assert integrity["complete"] is False
        queue = json.loads(archive.read("queue.json"))
        assert queue[0]["id"] == run["id"]
        aspice = json.loads(archive.read("aspice.json"))
        assert aspice["processes"]["SWE.4"]["status"] == "ATTENTION"


def test_partially_recorded_run_exports_real_unreferenced_bytes_without_empty_placeholders(
    project_service, monkeypatch: pytest.MonkeyPatch
):
    _, service = project_service
    case = service.create("TestCase", "case", {"purpose": "partial"}, actor="author")

    def fail_revise(*args, **kwargs):
        raise RuntimeError("injected revise failure")

    monkeypatch.setattr(service, "revise", fail_revise)
    original = b"ORIGINAL-RAW-BYTES\x00\xff"
    with pytest.raises(RuntimeError, match="injected revise"):
        service.register_test_run(
            "external", [case["id"]], "IMPORTED", "FAIL", original, actor="tester"
        )
    run = next(item for item in service.list() if item["type"] == "TestRun")
    evidence_id = run["document"]["evidence_id"]
    root = service._test_runs_root()
    (root / evidence_id / "settings.json").write_text("DO_NOT_EXPORT", encoding="utf-8")
    (root / "not-a-32hex-id").mkdir()
    (root / "not-a-32hex-id" / "raw.log").write_text("DO_NOT_EXPORT", encoding="utf-8")

    result = export_audit_pack(service)
    with zipfile.ZipFile(result["path"]) as archive:
        names = set(archive.namelist())
        raw_path = f"test-runs/unreferenced/{evidence_id}/raw.log"
        json_path = f"test-runs/unreferenced/{evidence_id}/execution.json"
        assert raw_path in names
        assert json_path in names
        assert archive.read(raw_path) == original
        assert f"test-runs/{run['id']}/raw.log" not in names
        assert f"test-runs/{run['id']}/execution.json" not in names
        integrity = json.loads(
            archive.read(f"test-runs/unreferenced/{evidence_id}/integrity.json")
        )
        assert integrity["unreferenced"] is True
        assert integrity["files"] == ["execution.json", "raw.log"]
        run_integrity = json.loads(
            archive.read(f"test-runs/{run['id']}/integrity.json")
        )
        assert run_integrity["raw_log_exported"] is False
        assert run_integrity["execution_json_exported"] is False
        manifest = json.loads(archive.read("manifest.json"))
        entry = next(item for item in manifest["files"] if item["path"] == raw_path)
        assert entry["sha256"] == hashlib.sha256(original).hexdigest()
        assert entry["size"] == len(original)
        assert all("settings.json" not in name for name in names)
        assert all("not-a-32hex-id" not in name for name in names)
        assert b"DO_NOT_EXPORT" not in b"\n".join(archive.read(name) for name in names)


def test_audit_pack_contains_workproduct_and_defect_integrity_errors(project_service):
    project_id, service = project_service
    corrupt = service.create("Requirement", "corrupt", {"text": "candidate"}, actor="author")
    (service.store.objects_dir / f"{corrupt['id']}.json").write_text(
        "{broken", encoding="utf-8"
    )
    issue_dir = issues._issue_dir(project_id, create=True)
    (issue_dir / "ISSUE-20261220-bad01.json").write_text("{broken", encoding="utf-8")

    result = export_audit_pack(service)
    with zipfile.ZipFile(result["path"]) as archive:
        integrity = json.loads(archive.read("integrity.json"))
        assert integrity["status"] == "ATTENTION"
        assert integrity["workproduct"][0]["id"] == corrupt["id"]
        assert integrity["defect"][0]["id"] == "ISSUE-20261220-bad01"
        assert integrity["workproduct"][0]["details"]["error"]
        assert integrity["defect"][0]["details"]["error"]
        aspice = json.loads(archive.read("aspice.json"))
        assert aspice["status"] == "ATTENTION"
        queue = json.loads(archive.read("queue.json"))
        assert {item["id"] for item in queue if item["priority"] == 0} >= {
            corrupt["id"], "ISSUE-20261220-bad01"
        }


def test_export_builds_consistent_snapshot_before_concurrent_revise(
    project_service, monkeypatch: pytest.MonkeyPatch
):
    _, service = project_service
    from yuleosh.evidence import audit_pack as audit_module

    req = approve(service, "Requirement", "snapshot")
    original_revision = req["revision"]
    original_add = audit_module._add
    snapshot_started = threading.Event()
    finish_snapshot = threading.Event()

    def paused_add(files, path, payload):
        original_add(files, path, payload)
        if path == "traceability.json":
            snapshot_started.set()
            assert finish_snapshot.wait(timeout=5)

    monkeypatch.setattr(audit_module, "_add", paused_add)
    export_result = []
    export_errors = []

    def run_export():
        try:
            export_result.append(export_audit_pack(service))
        except Exception as exc:  # noqa: BLE001
            export_errors.append(exc)

    export_thread = threading.Thread(target=run_export)
    export_thread.start()
    assert snapshot_started.wait(timeout=5)
    revise_done = threading.Event()

    def run_revise():
        try:
            service.revise(req["id"], {"title": "after snapshot"}, actor="editor")
        finally:
            revise_done.set()

    revise_thread = threading.Thread(target=run_revise)
    revise_thread.start()
    revise_was_blocked = not revise_done.wait(timeout=0.2)
    finish_snapshot.set()
    export_thread.join(timeout=8)
    revise_thread.join(timeout=8)

    assert not export_thread.is_alive()
    assert not revise_thread.is_alive()
    assert export_errors == []
    assert revise_was_blocked
    assert service.get(req["id"])["revision"] == original_revision + 1
    with zipfile.ZipFile(export_result[0]["path"]) as archive:
        current = json.loads(archive.read(f"objects/{req['id']}.json"))
        assert current["revision"] == original_revision
        trace = json.loads(archive.read("traceability.json"))
        assert trace["objects"][req["id"]]["object"]["revision"] == original_revision
        assert f"revisions/{req['id']}/{original_revision + 1}.json" not in archive.namelist()
        exported_events = [
            json.loads(archive.read(name))
            for name in archive.namelist() if name.startswith("events/")
        ]
        assert all(event["action"] != "revised" for event in exported_events)


def test_unreferenced_raw_permission_error_aborts_export_without_zip(
    project_service, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    _, service = project_service
    from yuleosh.evidence import audit_pack as audit_module

    root = service._test_runs_root()
    evidence_dir = root / ("a" * 32)
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "raw.log").write_bytes(b"protected")
    real_open = os.open

    def denied_open(path, flags, *args, **kwargs):
        if Path(path) == evidence_dir / "raw.log":
            raise PermissionError("injected raw permission denial")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(audit_module.os, "open", denied_open)
    destination = tmp_path / "permission-denied.zip"
    with pytest.raises(PermissionError, match="permission denial"):
        export_audit_pack(service, destination)
    assert not destination.exists()
