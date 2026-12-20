#!/usr/bin/env python3

"""Desktop defect persistence and WorkProductService adapter tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from yuleosh.desktop import issues, workspace
from yuleosh.evidence.workproduct_service import WorkProductService
from yuleosh.evidence.workproduct_store import WorkProductStore


@pytest.fixture
def project_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path / "workspace"))
    project = workspace.create_project("defects")
    project_dir = workspace._project_dir(project["id"])
    service = WorkProductService(WorkProductStore(project_dir), project_id=project["id"])
    return project["id"], service


def test_issue_persists_links_and_test_run_and_requires_verification(project_service):
    project_id, service = project_service
    case = service.create("TestCase", "case", {"purpose": "defect adapter"}, actor="author")
    run = service.register_test_run(
        "external", [case["id"]], "IMPORTED", "FAIL", b"failure", actor="tester"
    )
    links = [{"target_id": case["id"], "relation": "verifies"}]

    defect = service.create_defect(
        "测试失败 <高risk>", actor="tester", severity="high", links=links,
        test_run_id=run["id"], description="中文缺陷",
    )

    assert defect["kind"] == "Defect"
    assert defect["links"] == links
    assert defect["test_run_id"] == run["id"]
    listed = service.list_defects()
    assert listed[0]["kind"] == "Defect"
    assert listed[0]["links"] == links
    assert listed[0]["test_run_id"] == run["id"]
    loaded = service.get_defect(defect["id"])
    assert loaded["description"] == "中文缺陷"
    assert loaded["links"] == links

    with pytest.raises(issues.InvalidTransition):
        service.transition_defect(defect["id"], "closed", actor="quality")
    service.transition_defect(defect["id"], "analyzed", actor="quality", root_cause="根因")
    service.transition_defect(defect["id"], "resolved", actor="quality", resolution="修复")
    with pytest.raises(issues.InvalidTransition):
        service.transition_defect(defect["id"], "closed", actor="quality")
    verified = service.transition_defect(
        defect["id"], "verified", actor="quality", verification="重新测试通过"
    )
    assert verified["verification_signature"]["actor_id"] == "quality"
    closed = service.transition_defect(defect["id"], "closed", actor="quality")
    assert closed["status"] == "closed"
    assert closed["closed_at"]
    assert service.get_defect(defect["id"])["signature"]["signature_valid"] is True


def test_desktop_issue_type_boundaries_and_kind(project_service):
    project_id, _ = project_service
    issue = issues.create_issue(project_id, {"title": "plain", "links": None, "test_run_id": None})
    assert issue["kind"] == "Defect"
    assert issue["links"] == []
    assert issue["test_run_id"] == ""
    assert issues.get_issue(project_id, issue["id"])["kind"] == "Defect"
    assert issues.list_issues(project_id)[0]["kind"] == "Defect"

    for body in ({"title": "bad", "links": {}}, {"title": "bad", "test_run_id": 123}):
        with pytest.raises(ValueError):
            issues.create_issue(project_id, body)


def test_service_validates_defect_business_targets(project_service):
    _, service = project_service
    req = service.create("Requirement", "req", {"text": "target"}, actor="author")
    with pytest.raises(FileNotFoundError):
        service.create_defect("missing link", actor="tester", links=[{"target_id": "REQ-20261220-deadbeef"}])
    with pytest.raises(FileNotFoundError):
        service.create_defect("missing run", actor="tester", test_run_id="TRUN-20261220-deadbeef")
    with pytest.raises(ValueError):
        service.create_defect("not a run", actor="tester", test_run_id=req["id"])
    defect = service.create_defect("valid", actor="tester", links=[req["id"]])
    assert defect["links"] == [req["id"]]


def test_service_without_project_has_empty_defects_and_clear_write_errors(tmp_path: Path):
    service = WorkProductService(WorkProductStore(tmp_path))
    assert service.list_defects() == []
    with pytest.raises(ValueError, match="project_id"):
        service.create_defect("no project", actor="tester")
    with pytest.raises(ValueError, match="project_id"):
        service.get_defect("ISSUE-20261220-deadbe")
    with pytest.raises(ValueError, match="project_id"):
        service.transition_defect("ISSUE-20261220-deadbe", "rejected", actor="tester")


def test_corrupt_desktop_issue_is_reported_without_breaking_compatibility(project_service):
    project_id, service = project_service
    issue_dir = issues._issue_dir(project_id, create=True)
    corrupt = issue_dir / "ISSUE-20261220-bad00.json"
    corrupt.write_text("{broken-critical-issue", encoding="utf-8")

    assert issues.list_issues(project_id) == []
    scanned = issues.scan_issues(project_id)
    assert scanned["issues"] == []
    assert scanned["integrity_errors"][0]["id"] == corrupt.stem
    assert scanned["integrity_errors"][0]["kind"] == "Defect"
    assert scanned["integrity_errors"][0]["details"]["error"]

    entry = next(item for item in service.queue() if item["id"] == corrupt.stem)
    assert entry["kind"] == "Defect"
    assert entry["anomaly"] == "EVIDENCE_INTEGRITY"
    assert entry["priority"] == 0
    process = service.aspice_view()["processes"]["SUP.9"]
    assert process["status"] == "ATTENTION"
    assert process["integrity_errors"][0]["id"] == corrupt.stem
