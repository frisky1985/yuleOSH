# @tests src/yuleosh/pipeline/scope.py, src/yuleosh/api/pipeline.py
# @tests src/yuleosh/compliance/profile.py, src/yuleosh/compliance/bp_gp_mapping.py
# @tests src/yuleosh/evidence/aspice_check.py, src/yuleosh/evidence/compliance.py

import hashlib
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from yuleosh.pipeline.gates import GATES
from yuleosh.pipeline.scope import (
    PROFILE_PROCESS_IDS,
    ScopeError,
    build_scope,
    load_project_scope,
    save_project_scope,
)
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS


ALL_PROCESSES = list(dict.fromkeys(
    pid for gate in GATES for pid in gate["process_ids"]
))
ALL_STEPS = [entry[0] for entry in PIPELINE_STEPS]
AUTH_USER = {
    "user_id": 7,
    "org_id": 3,
    "email": "owner@example.com",
    "role": "admin",
}


def _save_scope(project_dir: Path, profile="SWE", **overrides):
    payload = {
        "profile": profile,
        "reason": "Product increment only needs this scope",
        **overrides,
    }
    return save_project_scope(
        project_dir, payload, actor=AUTH_USER["email"], osh_home=project_dir,
    )


@pytest.mark.parametrize("profile", [
    "SWE", "SYS_SWE", "VDA", "HWE", "MLE", "ORG",
])
def test_named_profiles_derive_stable_gate_and_step_intersections(profile):
    scope = build_scope(profile, reason="scope test", actor="tester")

    assert scope["profile"] == profile
    assert scope["process_ids"]
    assert scope["gate_ids"]
    assert scope["step_keys"]
    assert set(scope["process_ids"]) == set(PROFILE_PROCESS_IDS[profile])
    assert len(scope["process_ids"]) == len(set(scope["process_ids"]))
    assert len(scope["gate_ids"]) == len(set(scope["gate_ids"]))
    assert len(scope["step_keys"]) == len(set(scope["step_keys"]))
    assert scope["step_keys"] == [s for s in ALL_STEPS if s in scope["step_keys"]]
    for gate_id in scope["gate_ids"]:
        gate = next(g for g in GATES if g["gate"] == gate_id)
        assert set(gate["process_ids"]) & set(scope["process_ids"])
        assert set(gate["step_keys"]) & set(scope["step_keys"])
    assert scope["delivery_eligible"] is False
    assert scope["unselected_status"] == "not-run"
    assert scope["not_applicable"] == {
        "process_ids": [], "gate_ids": [], "step_keys": [],
    }
    assert "not official" in scope["scope_note"]
    json.dumps(scope)


def test_profile_process_sets_are_explicit_and_do_not_overclaim_vda():
    assert PROFILE_PROCESS_IDS["SWE"] == tuple(f"SWE.{i}" for i in range(1, 7))
    assert PROFILE_PROCESS_IDS["SYS_SWE"] == (
        *(f"SYS.{i}" for i in range(1, 6)),
        *(f"SWE.{i}" for i in range(1, 7)),
    )
    assert PROFILE_PROCESS_IDS["HWE"] == tuple(f"HWE.{i}" for i in range(1, 5))
    assert PROFILE_PROCESS_IDS["MLE"] == tuple(f"MLE.{i}" for i in range(1, 5))
    assert set(PROFILE_PROCESS_IDS["VDA"]) == {
        *(f"SYS.{i}" for i in range(1, 6)),
        *(f"SWE.{i}" for i in range(1, 6 + 1)),
        "SUP.1", "SUP.8", "SUP.9", "SUP.10", "MAN.3", "ACQ.4",
    }
    assert "SUP.2" not in PROFILE_PROCESS_IDS["VDA"]
    assert set(PROFILE_PROCESS_IDS["ORG"]) >= {
        "MAN.1", "MAN.3", "PIM.1", "PIM.3", "REU.1", "REU.2",
    }
    assert not set(PROFILE_PROCESS_IDS["ORG"]) & {"SYS.1", "SWE.1", "HWE.1", "MLE.1"}


def test_full_custom_applies_process_gate_and_step_intersection():
    scope = build_scope(
        "FULL_CUSTOM",
        process_ids=["SWE.1", "HWE.1"],
        gate_ids=["G1", "G17"],
        step_keys=["prd", "prd-review"],
        reason="Only software requirements are in this increment",
        actor="owner@example.com",
        recorded_at="2026-12-04T10:00:00+00:00",
    )

    assert scope["process_ids"] == ["SWE.1"]
    assert scope["gate_ids"] == ["G1"]
    assert scope["step_keys"] == ["prd", "prd-review"]
    assert "HWE.1" in scope["unselected_process_ids"]
    assert "G17" in scope["unselected_gate_ids"]
    assert scope["recorded_at"] == "2026-12-04T10:00:00+00:00"


@pytest.mark.parametrize("kwargs", [
    {"process_ids": ["SWE.1", "SWE.1"]},
    {"gate_ids": ["G1", "G1"]},
    {"step_keys": ["prd", "prd"]},
    {"process_ids": ["UNKNOWN.1"]},
    {"gate_ids": ["G99"]},
    {"step_keys": ["not-a-step"]},
    {"process_ids": []},
    {"process_ids": "SWE.1"},
    {"gate_ids": [1]},
    {"step_keys": [None]},
])
def test_full_custom_rejects_unknown_duplicate_empty_and_non_list_inputs(kwargs):
    with pytest.raises(ScopeError):
        build_scope(
            "FULL_CUSTOM", reason="invalid input test", actor="tester", **kwargs,
        )


def test_empty_custom_intersection_fails_closed():
    with pytest.raises(ScopeError, match="empty|intersection"):
        build_scope(
            "FULL_CUSTOM", process_ids=["SWE.1"], gate_ids=["G17"],
            reason="mismatched selectors", actor="tester",
        )


def test_named_profile_does_not_accept_ad_hoc_tailoring():
    with pytest.raises(ScopeError, match="FULL_CUSTOM"):
        build_scope(
            "SWE", gate_ids=["G1"], reason="invalid override", actor="tester",
        )


def test_scope_round_trip_uses_server_actor_and_project_config_path(tmp_path):
    saved = _save_scope(
        tmp_path, "FULL_CUSTOM", process_ids=["SWE.1"], actor="client-spoof",
    )
    loaded = load_project_scope(tmp_path, osh_home=tmp_path)

    assert saved["configured"] is True
    assert loaded == saved
    assert loaded["actor"] == AUTH_USER["email"]
    assert loaded["reason"] == "Product increment only needs this scope"
    assert loaded["recorded_at"]
    assert loaded["legacy"] is False
    assert (tmp_path / ".osh" / "pipeline-scope.json").is_file()


def test_missing_scope_is_explicit_legacy_full_without_claiming_configuration(tmp_path):
    scope = load_project_scope(tmp_path, osh_home=tmp_path)

    assert scope["configured"] is False
    assert scope["legacy"] is True
    assert scope["profile"] == "legacy_full"
    assert len(scope["gate_ids"]) == 25
    assert len(scope["step_keys"]) == 104
    assert scope["delivery_eligible"] is True
    assert not (tmp_path / ".osh" / "pipeline-scope.json").exists()


@pytest.mark.parametrize("body", [None, [], "SWE", 3])
def test_scope_save_rejects_non_object_payload(tmp_path, body):
    with pytest.raises(ScopeError, match="object"):
        save_project_scope(
            tmp_path, body, actor="server@example.com", osh_home=tmp_path,
        )


def test_scope_save_requires_reason_and_server_actor(tmp_path):
    with pytest.raises(ScopeError, match="reason"):
        save_project_scope(
            tmp_path, {"profile": "SWE", "reason": "  "},
            actor="server@example.com", osh_home=tmp_path,
        )
    with pytest.raises(ScopeError, match="actor"):
        save_project_scope(
            tmp_path, {"profile": "SWE", "reason": "needed"},
            actor=" ", osh_home=tmp_path,
        )


def test_scope_path_traversal_and_symlink_escape_are_rejected(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    with pytest.raises(ScopeError, match="within"):
        save_project_scope(
            outside, {"profile": "SWE", "reason": "escape"},
            actor="server@example.com", osh_home=home,
        )
    assert not (outside / ".osh" / "pipeline-scope.json").exists()

    project = home / "project"
    project.mkdir()
    (project / ".osh").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ScopeError, match="within"):
        save_project_scope(
            project, {"profile": "SWE", "reason": "escape"},
            actor="server@example.com", osh_home=home,
        )


def test_corrupt_saved_scope_fails_closed(tmp_path):
    path = tmp_path / ".osh" / "pipeline-scope.json"
    path.parent.mkdir()
    path.write_text('{"profile": "SWE", "process_ids": "not-a-list"}', encoding="utf-8")

    with pytest.raises(ScopeError):
        load_project_scope(tmp_path, osh_home=tmp_path)


def test_scope_api_requires_auth_returns_unconfigured_and_ignores_client_actor(tmp_path, monkeypatch):
    from yuleosh.api.pipeline import handle_pipeline

    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setattr("yuleosh.api.pipeline.AUTH_ENABLED", True, raising=False)
    unauth, status = handle_pipeline("GET", "scope", {}, {"project_dir": str(tmp_path)})
    assert status == 401

    result, status = handle_pipeline(
        "GET", "scope", {}, {"project_dir": str(tmp_path)}, current_user=AUTH_USER,
    )
    assert status == 200
    assert result["data"]["configured"] is False
    assert result["data"]["scope"]["profile"] == "legacy_full"
    assert {p["profile"] for p in result["data"]["profiles"]} == {
        "SWE", "SYS_SWE", "VDA", "HWE", "MLE", "ORG", "FULL_CUSTOM",
    }

    bad, status = handle_pipeline(
        "PUT", "scope", {"project_dir": str(tmp_path), "profile": "SWE"}, {},
        current_user=AUTH_USER,
    )
    assert status == 400
    assert "reason" in bad["error"]

    result, status = handle_pipeline(
        "PUT", "scope", {
            "project_dir": str(tmp_path), "profile": "SWE",
            "reason": "software-only increment", "actor": "spoofed@example.com",
        }, {}, current_user=AUTH_USER,
    )
    assert status == 200
    assert result["data"]["scope"]["actor"] == AUTH_USER["email"]


def test_scope_api_rejects_project_outside_osh_home(tmp_path, monkeypatch):
    from yuleosh.api.pipeline import handle_pipeline

    home = tmp_path / "home"
    home.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setenv("OSH_HOME", str(home))
    result, status = handle_pipeline(
        "PUT", "scope", {
            "project_dir": str(outside), "profile": "SWE", "reason": "escape",
        }, {}, current_user=AUTH_USER,
    )
    assert status == 403
    assert "within" in result["error"]


def _green_state():
    return {
        "pipeline_name": "agent-pipeline",
        "status": "completed",
        "steps": [
            {"step_id": entry[0], "name": entry[2], "agent": entry[1], "status": "passed"}
            for entry in PIPELINE_STEPS
        ],
    }


def _write_green_summary(project_dir, run_id="scoped-run"):
    session_dir = project_dir / ".osh" / "sessions" / run_id
    session_dir.mkdir(parents=True)
    (session_dir / "gate-summary.json").write_text(json.dumps({
        "worst_gate_status": "passed",
        "gates": [
            {"gate": gate["gate"], "status": "passed", "advisory": gate.get("advisory", False)}
            for gate in GATES
        ],
    }), encoding="utf-8")


def test_scoped_run_is_never_deliverable_even_with_otherwise_green_evidence(tmp_path):
    from yuleosh.api.pipeline import build_pipeline_read_model

    _write_green_summary(tmp_path)
    scope = _save_scope(tmp_path, "SWE")
    payload = build_pipeline_read_model(
        _green_state(),
        run={"run_id": "scoped-run", "mode": "scoped", "scope": scope},
        project_dir=tmp_path,
    )

    assert payload["scope"] == "SWE"
    assert payload["scope_declaration"] == scope
    assert payload["is_partial"] is True
    assert payload["outcome"]["outcome"] == "unverified"
    assert "scope" in payload["outcome"]["reason"]


def test_aspice_gap_check_and_bp_gp_mapping_consume_the_same_project_scope(tmp_path):
    _save_scope(tmp_path, "FULL_CUSTOM", process_ids=["SWE.1"])
    report = {
        "generated_at": "2026-12-04T00:00:00",
        "project_dir": str(tmp_path),
        "standard": "ASPICE",
        "version": "3.1",
        "summary": {"total_bps": 3, "passed": 0, "partial": 0, "failed": 3},
        "swe_sections": {
            key: {
                "id": pid, "title": pid, "description": "",
                "base_practices": [{
                    "id": f"{pid}.BP1", "title": "custom check", "status": "❌",
                    "passed_checks": 0, "failed_checks": 1, "total_checks": 1,
                    "details": ["  ❌ missing"],
                }],
            }
            for key, pid in [("swe.1", "SWE.1"), ("swe.2", "SWE.2"), ("hwe.1", "HWE.1")]
        },
    }
    with mock.patch("yuleosh.evidence.aspice_check.ComplianceChecker") as checker_cls:
        checker_cls.return_value.run.return_value = report
        from yuleosh.evidence.aspice_check import aspice_gap_check
        gap = json.loads(aspice_gap_check(str(tmp_path), output_format="json"))

    assert gap["scope"]["process_ids"] == ["SWE.1"]
    assert gap["scope"]["reason"] == "Product increment only needs this scope"
    assert gap["summary"]["total_bps"] == 1
    assert {g["swe_id"] for g in gap["gaps"]} == {"SWE.1"}
    assert "SWE.2" in gap["uncovered_processes"]
    assert gap["standard_claim"]["content_status"] == "custom/partial/unverified"
    assert gap["not_applicable_processes"] == []

    from yuleosh.compliance.bp_gp_mapping import build_bp_gp_rp_map
    capability = build_bp_gp_rp_map(project_dir=tmp_path)
    assert [area["id"] for area in capability["areas"]] == ["SWE.1"]
    assert capability["scope"]["process_ids"] == gap["scope"]["process_ids"]
    assert capability["uncovered_processes"] == gap["uncovered_processes"]
    assert capability["authority"] == "yuleOSH"
    assert capability["content_status"] == "custom/partial/unverified"
    assert "not" in capability["capability_boundary"]["note"].lower()


def test_compliance_pack_records_scope_and_sha256_but_not_browser_local_work_log(tmp_path):
    from yuleosh.evidence.compliance import pack_compliance_zip

    _save_scope(tmp_path, "FULL_CUSTOM", process_ids=["SWE.1"])
    evidence_dir = tmp_path / ".osh" / "evidence"
    evidence_dir.mkdir(parents=True)
    local_log = tmp_path / ".osh" / "traceability-local-work-log.json"
    local_log.write_text(json.dumps([{"op": "mark_reviewed", "req_ids": ["REQ-1"]}]))
    collector = SimpleNamespace(project_dir=str(tmp_path), evidence_dir=evidence_dir)

    zip_path = Path(pack_compliance_zip(collector))
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        assert "scope-declaration.json" in names
        declaration = json.loads(archive.read("scope-declaration.json"))
        manifest = json.loads(archive.read("manifest.json"))
        entry = next(e for e in manifest["files"] if e["path"] == "scope-declaration.json")
        assert hashlib.sha256(archive.read(entry["path"])).hexdigest() == entry["sha256"]
        assert not any("local-work-log" in name or "auditLog" in name for name in names)

    assert declaration["scope"]["process_ids"] == ["SWE.1"]
    assert declaration["scope"]["reason"] == "Product increment only needs this scope"
    assert declaration["standard_claim"]["content_status"] == "custom/partial/unverified"
    assert declaration["not_applicable_processes"] == []
    assert manifest["scope"]["process_ids"] == ["SWE.1"]


def test_all_standard_profiles_are_custom_partial_unverified_and_extensions_are_4_0():
    from yuleosh.compliance.profile import load_profile
    from yuleosh.evidence.aspice_check import ASPICE_FULL_PROFILES

    for name in ASPICE_FULL_PROFILES:
        profile = load_profile(name)
        meta = profile.meta
        assert meta.authority == "yuleOSH"
        assert meta.content_status == "custom/partial/unverified"
        assert meta.reference_version
        assert "not" in meta.source_note.lower()
        template_meta = profile.to_template_dict()["meta"]
        for field in ("authority", "content_status", "reference_version", "source_note"):
            assert template_meta[field] == getattr(meta, field)
        if name in ("aspice_hwe_mle_v3.1", "aspice_val_v3.1"):
            assert meta.version == "4.0"
            assert "4.0" in meta.reference_version
        else:
            assert meta.version == "3.1"
            assert "3.1" in meta.reference_version


def test_desktop_audit_summary_and_report_generator_use_saved_scope(tmp_path):
    from yuleosh.desktop import audit

    scope = _save_scope(tmp_path, "FULL_CUSTOM", process_ids=["SWE.1"])
    report = {
        "generated_at": "2026-12-04T00:00:00",
        "project_dir": str(tmp_path),
        "standard": "ASPICE", "version": "3.1",
        "summary": {"total_bps": 2, "passed": 0, "partial": 0, "failed": 2},
        "swe_sections": {
            "swe.1": {"id": "SWE.1", "title": "one", "description": "", "base_practices": []},
            "swe.2": {"id": "SWE.2", "title": "two", "description": "", "base_practices": []},
        },
    }
    checker = mock.MagicMock()
    checker.run.return_value = report
    checker.generate_report_markdown.return_value = "custom scoped report"
    rpt = SimpleNamespace(
        overall_score="NI", dimensions=[], overall_coverage_pct=0.0,
        total_gaps=0, total_evidences=0,
    )
    generator = mock.MagicMock()
    generator.generate_aspice_report.return_value = rpt

    with (
        mock.patch.object(audit, "_project_meta", return_value={"name": "P", "version": "1"}),
        mock.patch.object(audit, "_project_dir", return_value=tmp_path),
        mock.patch.object(audit, "_collect_workflow_summary", return_value={}),
        mock.patch("yuleosh.compliance.compliance_checker.ComplianceChecker", return_value=checker) as checker_cls,
        mock.patch("yuleosh.evidence.generator.EvidenceCollector"),
        mock.patch("yuleosh.desktop.tracing.refresh"),
        mock.patch("yuleosh.desktop.qa.list_audits", return_value=[]),
        mock.patch("yuleosh.desktop.issues.list_issues", return_value=[]),
        mock.patch("yuleosh.desktop.project_mgmt.list_milestones", return_value=[]),
        mock.patch("yuleosh.desktop.project_mgmt.list_risks", return_value=[]),
        mock.patch("yuleosh.evidence.compliance.pack_compliance_zip", return_value=str(tmp_path / "pack.zip")),
        mock.patch("yuleosh.report.audit_report.AuditReportGenerator", return_value=generator),
    ):
        summary = audit.run_compliance_audit("p1")

    assert summary["scope"] == scope
    assert summary["uncovered_processes"] == scope["unselected_process_ids"]
    assert summary["standard_claim"]["content_status"] == "custom/partial/unverified"
    assert set(report["swe_sections"]) == {"swe.1"}
    assert checker_cls.call_args.kwargs["profile_names"]
    assert generator.generate_aspice_report.call_args.kwargs["process_ids"] == ["SWE.1"]
    declaration = json.loads(
        (tmp_path / ".osh" / "evidence" / "scope-declaration.json").read_text()
    )
    assert declaration["scope"] == scope


@pytest.mark.parametrize("profile", ["SWE", "SYS_SWE", "VDA", "HWE", "MLE", "ORG"])
def test_bp_gp_mapping_covers_every_process_in_named_scope(tmp_path, profile):
    from yuleosh.compliance.bp_gp_mapping import build_bp_gp_rp_map

    scope = _save_scope(tmp_path, profile)
    capability = build_bp_gp_rp_map(project_dir=tmp_path)
    area_ids = [area["id"] for area in capability["areas"]]

    assert len(area_ids) == len(set(area_ids))
    assert set(area_ids) == set(scope["process_ids"])
    assert all(area["bps"] for area in capability["areas"])
    if profile in ("HWE", "MLE"):
        assert any("4.0" in version for version in capability["reference_versions"])


def test_configured_scope_requires_matching_selected_retry(tmp_path, monkeypatch):
    from yuleosh.api import pipeline as api_pipeline

    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    scope = _save_scope(tmp_path, "FULL_CUSTOM", process_ids=["SWE.1"])
    outside_step = scope["unselected_step_keys"][0]
    monkeypatch.setattr(api_pipeline.threading, "Thread", mock.MagicMock())

    result, status = api_pipeline._retry_pipeline({
        "project_dir": str(tmp_path), "step_ids": [scope["step_keys"][0]],
    })
    assert status == 400
    assert "scope_profile" in result["error"]

    result, status = api_pipeline._retry_pipeline({
        "project_dir": str(tmp_path), "step_ids": [scope["step_keys"][0]],
        "scope_profile": "HWE",
    })
    assert status == 409
    assert "scope" in result["error"].lower()

    result, status = api_pipeline._retry_pipeline({
        "project_dir": str(tmp_path), "step_ids": [outside_step],
        "scope_profile": "FULL_CUSTOM",
    })
    assert status == 400
    assert "outside" in result["error"]

    result, status = api_pipeline._retry_pipeline({
        "project_dir": str(tmp_path), "step_ids": [scope["step_keys"][0]],
        "scope_profile": "FULL_CUSTOM",
    })
    assert status == 200
    assert result["data"]["mode"] == "scoped"
    assert result["data"]["scope"] == "FULL_CUSTOM"
    thread = api_pipeline.threading.Thread.call_args
    assert thread.kwargs["args"][-1] == scope
    api_pipeline._ENGINE_OP_ACTIVE.clear()


def test_configured_scope_fails_closed_on_full_or_unscoped_resume(tmp_path, monkeypatch):
    from yuleosh.api import pipeline as api_pipeline

    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setattr("yuleosh.api.OSH_HOME", str(tmp_path))
    _save_scope(tmp_path, "SWE")
    spec = tmp_path / "docs" / "spec.md"
    spec.parent.mkdir()
    spec.write_text("project: scoped", encoding="utf-8")
    monkeypatch.setattr(api_pipeline.threading, "Thread", mock.MagicMock())

    for call, body in (
        (api_pipeline._run_pipeline, {"project_dir": str(tmp_path), "spec": str(spec)}),
        (api_pipeline._rerun_pipeline, {"project_dir": str(tmp_path)}),
        (api_pipeline._resume_pipeline, {"project_dir": str(tmp_path)}),
    ):
        result, status = call(body)
        assert status == 409
        assert "scope" in result["error"].lower()
    api_pipeline.threading.Thread.assert_not_called()


def test_scoped_run_history_round_trips_declaration_and_old_rows_stay_legacy(tmp_path):
    from yuleosh.api.pipeline import build_pipeline_read_model
    from yuleosh.engine.checkpoint import CheckpointEngine

    scope = _save_scope(tmp_path, "FULL_CUSTOM", process_ids=["SWE.1"])
    state = _green_state()
    engine = CheckpointEngine("agent-pipeline", str(tmp_path), state_backend="sqlite")
    engine.record_run(
        "scoped-history", "retry", "scoped", scope["step_keys"],
        "completed", "2026-12-04T10:00:00+00:00", scope=scope,
    )
    engine.finish_run(
        "scoped-history", "completed", "2026-12-04T10:01:00+00:00", state,
    )

    row = engine.get_run("scoped-history")
    assert row["scope"] == scope
    assert engine.list_runs()[0]["scope"] == scope
    payload = build_pipeline_read_model(state, run=row, project_dir=tmp_path)
    assert payload["scope"] == "FULL_CUSTOM"
    assert payload["scope_declaration"] == scope
    assert payload["outcome"]["outcome"] == "unverified"

    engine.record_run(
        "old-history", "retry", "selected", ["prd"],
        "completed", "2026-12-04T09:00:00+00:00",
    )
    assert engine.get_run("old-history")["scope"] is None
