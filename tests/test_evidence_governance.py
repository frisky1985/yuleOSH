#!/usr/bin/env python3

"""Governance, frozen baselines, anomaly queues, and ASPICE evidence views."""

from __future__ import annotations

import copy
import hashlib
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from yuleosh.evidence.workproduct_service import (
    ImmutableBaseline,
    InvalidTransition,
    PermissionDenied,
    WorkProductService,
)
from yuleosh.evidence.workproduct_store import WorkProductStore


TEXT = {
    "statement": "系统应限制驱动扭矩并记录原因，在请求超过边界时于五十毫秒内响应，同时向驾驶员显示明确状态并保存诊断输入输出。",
    "rationale": "该约束避免动力电池过流和传动系统冲击，保证限制原因可以复查，并为后续安全分析保留可复现的输入与输出证据。",
    "constraints": "控制周期固定为十毫秒，逻辑不得依赖云端连接，所有阈值必须来自标定参数，传感器失效时采用保守安全值并记录诊断状态。",
    "acceptance": "1. 请求超过上限时系统应在五十毫秒内限制到上限并记录原因。\n2. 请求低于下限时系统应输出请求值，误差不得超过一牛米。",
    "design": "扭矩协调器接收驾驶员请求、车速和电池边界，经仲裁后输出目标扭矩；限制状态与原因通过独立通道发布并同步记录诊断结果。",
    "interface": "输入接口包含请求扭矩、车速、电池边界及有效位，输出接口包含目标扭矩、限制状态和原因码，数据携带毫秒时间戳。",
    "verification": "验证覆盖正常请求、越界请求、边界抖动和传感器失效，检查响应时间与限制精度，并保存每轮测试输入和实际输出证据。",
    "change": "本次变更增加电池边界仲裁，替换原先只考虑驾驶员请求的处理路径，同时扩展限制原因码和诊断日志，不改变既有通信标识符。",
    "implementation": "仲裁任务读取有效电池边界后计算允许区间，对请求执行饱和处理；无效边界触发保守默认值，结果写入输出缓冲区并生成诊断记录。",
    "preconditions": "控制器已完成标定并处于可驱动状态，车速与电池边界信号有效，测试台能够采集目标扭矩和限制原因且时间同步正常。",
    "steps": "1. 设置上限并发送超限请求，持续采集输出。预期：五十毫秒内扭矩稳定到上限并记录限制原因。\n2. 保持边界并发送正常请求，持续采集输出。预期：目标扭矩等于请求值且误差不超限。",
    "traceability": "用例追溯扭矩边界限制需求及协调器设计项，测试记录保存需求版本、设计版本、标定摘要和原始采集日志以便复查。",
}


def detailed_document(kind: str, suffix: str = "") -> str:
    sections = {
        "Requirement": [("需求陈述", TEXT["statement"]), ("需求理由", TEXT["rationale"]), ("设计约束", TEXT["constraints"]), ("验收标准", TEXT["acceptance"])],
        "DesignItem": [("设计说明", TEXT["design"]), ("接口与数据", TEXT["interface"]), ("设计约束", TEXT["constraints"]), ("验证考虑", TEXT["verification"])],
        "CodeChange": [("变更说明", TEXT["change"]), ("实现细节", TEXT["implementation"]), ("验证考虑", TEXT["verification"])],
        "TestCase": [("前置条件", TEXT["preconditions"]), ("具体测试步骤", TEXT["steps"]), ("可追溯信息", TEXT["traceability"])],
    }
    supplement = "所有评审与执行证据均须保留明确版本、内容摘要、责任人和时间，复查人员应能依据原始记录独立重现结论并识别任何后续变更。"
    return "\n\n".join(f"## {heading}\n{body}" for heading, body in sections[kind]) + "\n\n" + supplement + suffix


@pytest.fixture
def service(tmp_path: Path) -> WorkProductService:
    return WorkProductService(WorkProductStore(tmp_path))


def approve(service: WorkProductService, kind: str, title: str | None = None, **kwargs) -> dict:
    obj = service.create(kind, title or kind, detailed_document(kind), actor="author")
    if kwargs.get("level"):
        obj = service.revise(obj["id"], {"fields": {"level": kwargs["level"]}}, actor="author")
    for target, relation in kwargs.get("links", []):
        obj = service.link(obj["id"], target["id"], relation, actor="author")
    service.machine_check(obj["id"], actor="checker")
    service.submit_review(obj["id"], actor="author")
    return service.review(obj["id"], "APPROVED", actor="human", role="reviewer")


def approved_chain(service: WorkProductService) -> tuple[dict, dict, dict]:
    req = approve(service, "Requirement", "REQ")
    design = approve(service, "DesignItem", "DSN", links=[(req, "derived_from")])
    code = approve(service, "CodeChange", "CODE", links=[(design, "implements")])
    return req, design, code


def canonical_hash(value) -> str:
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def test_recursive_impact_marks_only_approved_or_baselined_downstream_stale(service):
    req, design, code = approved_chain(service)
    draft_case = service.create("TestCase", "draft", detailed_document("TestCase"), actor="author")
    service.link(draft_case["id"], req["id"], "verifies", actor="author")
    old_design_revision = service.store.load_revision(design["id"], design["revision"])
    old_code_revision = service.store.load_revision(code["id"], code["revision"])

    service.revise(req["id"], {"document": detailed_document("Requirement", "\n新增修订。")}, actor="editor")

    assert service.get(design["id"])["status"] == "STALE"
    assert service.get(code["id"])["status"] == "STALE"
    assert service.get(draft_case["id"])["status"] == "DRAFT"
    assert service.store.load_revision(design["id"], design["revision"]) == old_design_revision
    assert service.store.load_revision(code["id"], code["revision"]) == old_code_revision
    assert [e["action"] for e in service.store.events(design["id"])].count("marked_stale") == 1
    assert [e["action"] for e in service.store.events(code["id"])].count("marked_stale") == 1

    service.revise(req["id"], {"title": "REQ again"}, actor="editor")
    assert [e["action"] for e in service.store.events(design["id"])].count("marked_stale") == 1
    assert [e["action"] for e in service.store.events(code["id"])].count("marked_stale") == 1


def test_impact_bfs_is_deterministic_and_cycle_safe(service):
    req, design, code = approved_chain(service)
    case = service.create("TestCase", "case", detailed_document("TestCase"), actor="author")
    service.link(case["id"], design["id"], "verifies", actor="author")
    run = service.create("TestRun", "run", {"note": "candidate"}, actor="author")
    service.link(run["id"], case["id"], "executes", actor="author")

    first = service.impact(req["id"])
    second = service.impact(req["id"])

    assert first == second
    assert [item["id"] for item in first] == sorted(
        [item["id"] for item in first], key=lambda oid: (next(x["distance"] for x in first if x["id"] == oid), oid)
    )
    by_id = {item["id"]: item for item in first}
    assert by_id[design["id"]]["distance"] == 1
    assert by_id[design["id"]]["via"] == req["id"]
    assert by_id[code["id"]]["distance"] == 2
    assert by_id[run["id"]]["distance"] == 3
    for item in first:
        assert {"id", "type", "status", "revision", "content_sha256", "distance", "via"} <= item.keys()
    assert req["id"] not in by_id


def test_stale_link_blocks_submit_and_trace_marks_it(service):
    case = approve(service, "TestCase", "unit")
    run = service.register_test_run("external", [case["id"]], "IMPORTED", "PASS", b"pass", actor="importer")
    assert service.trace(run["id"])["outgoing"][0]["stale"] is False

    service.revise(case["id"], {"document": detailed_document("TestCase", "\n新测试边界。")}, actor="editor")

    assert service.trace(run["id"])["outgoing"][0]["stale"] is True
    with pytest.raises(InvalidTransition):
        service.submit_review(run["id"], actor="author")
    checked = service.machine_check(run["id"], actor="checker")
    assert checked["status"] == "DRAFT"
    assert any(issue["check"].startswith("link_") for issue in checked["issues"])


def test_queue_prioritizes_integrity_failure_defect_stale_and_workflow(service, monkeypatch, tmp_path):
    from yuleosh.desktop import workspace

    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path / "workspace"))
    project = workspace.create_project("queue")
    project_dir = workspace._project_dir(project["id"])
    project_service = WorkProductService(WorkProductStore(project_dir), project_id=project["id"])

    invalid = approve(project_service, "Requirement", "invalid approval")
    invalid_path = project_service.store.objects_dir / f"{invalid['id']}.json"
    tampered = json.loads(invalid_path.read_text(encoding="utf-8"))
    tampered["document"] += "\n批准后篡改。"
    invalid_path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")

    fail_case = project_service.create("TestCase", "fail case", detailed_document("TestCase"), actor="author")
    failed_run = project_service.register_test_run("external", [fail_case["id"]], "IMPORTED", "FAIL", b"failure", actor="importer")
    defect = project_service.create_defect("critical defect", actor="tester", severity="critical")

    stale_req = approve(project_service, "Requirement", "stale source")
    stale_design = approve(project_service, "DesignItem", "stale downstream", links=[(stale_req, "derived_from")])
    project_service.revise(stale_req["id"], {"title": "new upstream"}, actor="editor")

    rejected = project_service.create("Requirement", "rejected", detailed_document("Requirement"), actor="author")
    project_service.machine_check(rejected["id"], actor="checker")
    project_service.submit_review(rejected["id"], actor="author")
    project_service.review(rejected["id"], "REJECTED", actor="human", role="reviewer")

    failed_check = project_service.create("Requirement", "bad content", "摘要", actor="author")
    project_service.machine_check(failed_check["id"], actor="checker")
    ready = project_service.create("Requirement", "ready", detailed_document("Requirement"), actor="author")
    project_service.machine_check(ready["id"], actor="checker")
    project_service.submit_review(ready["id"], actor="author")
    draft = project_service.create("Requirement", "draft", detailed_document("Requirement"), actor="author")
    normal = approve(project_service, "Requirement", "normal approved")

    queue = project_service.queue()
    by_id = {item["id"]: item for item in queue}
    expected = [invalid, failed_run, defect, stale_design, rejected, failed_check, ready, draft]
    assert [by_id[item["id"]]["priority"] for item in expected] == list(range(8))
    assert [item["priority"] for item in queue] == sorted(item["priority"] for item in queue)
    assert normal["id"] not in by_id
    assert by_id[stale_design["id"]]["anomaly"] == "STALE"
    for item in queue:
        assert {"id", "kind", "title", "status", "anomaly", "priority", "revision", "content_sha256", "details"} <= item.keys()

    project_service.transition_defect(defect["id"], "rejected", actor="quality")
    assert defect["id"] not in {item["id"] for item in project_service.queue()}


def test_raw_log_tampering_and_invalid_signature_have_highest_priority(service):
    req = approve(service, "Requirement")
    case = service.create("TestCase", "case", detailed_document("TestCase"), actor="author")
    run = service.register_test_run("external", [case["id"]], "IMPORTED", "FAIL", b"failure", actor="importer")
    Path(run["fields"]["raw_log_path"]).write_bytes(b"tampered")
    path = service.store.objects_dir / f"{req['id']}.json"
    current = json.loads(path.read_text(encoding="utf-8"))
    current["review"]["signature"] = "0" * 64
    path.write_text(json.dumps(current), encoding="utf-8")

    queue = service.queue()
    assert queue[0]["priority"] == queue[1]["priority"] == 0
    assert {queue[0]["id"], queue[1]["id"]} == {req["id"], run["id"]}


def test_frozen_baseline_survives_member_revision_and_restart(service, tmp_path):
    req, design, _ = approved_chain(service)
    old_snapshots = {item["id"]: copy.deepcopy(item) for item in (service.get(req["id"]), service.get(design["id"]))}
    old_revision_bytes = {
        service.store.revisions_dir / oid / f"{item['revision']}.json":
        (service.store.revisions_dir / oid / f"{item['revision']}.json").read_bytes()
        for oid, item in old_snapshots.items()
    }

    baseline = service.create_baseline("B1", [req["id"], design["id"]], actor="quality", role="quality_manager")
    frozen = service.load_baseline(baseline["id"])
    assert frozen["manifest_sha256"] == canonical_hash(frozen["manifest"])
    assert frozen["snapshots"] == old_snapshots
    assert service.get(req["id"])["status"] == "BASELINED"
    assert service.get(design["id"])["status"] == "BASELINED"

    service.revise(req["id"], {"document": detailed_document("Requirement", "\n基线后修订。")}, actor="editor")
    reopened = WorkProductService(WorkProductStore(tmp_path))
    loaded = reopened.load_baseline(baseline["id"])
    assert loaded["manifest"] == frozen["manifest"]
    assert loaded["snapshots"] == frozen["snapshots"]
    assert loaded["manifest_sha256"] == frozen["manifest_sha256"]
    assert [item["id"] for item in reopened.list_baselines()] == [baseline["id"]]
    for revision_path, payload in old_revision_bytes.items():
        assert revision_path.read_bytes() == payload

    with pytest.raises(ImmutableBaseline):
        service.revise(baseline["id"], {"title": "rewrite"}, actor="editor")
    with pytest.raises(ImmutableBaseline):
        service.revise_baseline(baseline["id"], {"title": "rewrite"})


@pytest.mark.parametrize("actor,role", [("ai-agent", "quality_manager"), ("human", "reviewer"), ("human", "developer")])
def test_baseline_requires_human_admin_or_quality_manager(service, actor, role):
    req = approve(service, "Requirement")
    with pytest.raises(PermissionDenied):
        service.create_baseline("forbidden", [req["id"]], actor=actor, role=role)
    assert service.list_baselines() == []
    assert service.get(req["id"])["status"] == "APPROVED"


@pytest.mark.parametrize("ids", [[], None, "REQ-20261220-deadbeef"])
def test_baseline_requires_nonempty_unique_id_list(service, ids):
    req = approve(service, "Requirement")
    candidate = [req["id"], req["id"]] if ids is None else ids
    with pytest.raises(ValueError):
        service.create_baseline("bad ids", candidate, actor="quality", role="quality_manager")
    assert service.list_baselines() == []


def test_baseline_rejects_unapproved_or_stale_evidence_without_side_effects(service):
    req, design, _ = approved_chain(service)
    draft = service.create("Requirement", "draft", detailed_document("Requirement"), actor="author")
    with pytest.raises(InvalidTransition):
        service.create_baseline("not approved", [req["id"], draft["id"]], actor="quality", role="quality_manager")
    assert service.list_baselines() == []

    service.revise(req["id"], {"title": "upstream changed"}, actor="editor")
    with pytest.raises(InvalidTransition):
        service.create_baseline("stale", [design["id"]], actor="quality", role="quality_manager")
    assert service.list_baselines() == []
    assert service.get(design["id"])["status"] == "STALE"


def test_load_baseline_detects_manifest_or_snapshot_tampering(service):
    req = approve(service, "Requirement")
    baseline = service.create_baseline("B1", [req["id"]], actor="quality", role="admin")
    path = service.store.objects_dir / f"{baseline['id']}.json"
    original = path.read_bytes()
    for mutation in ("manifest", "snapshot"):
        tampered = json.loads(original.decode("utf-8"))
        if mutation == "manifest":
            tampered["document"]["manifest"][0]["content_sha256"] = "0" * 64
        else:
            tampered["document"]["snapshots"][req["id"]]["document"] += "篡改"
        path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(ValueError):
            service.load_baseline(baseline["id"])


def test_aspice_view_reports_levels_latest_runs_and_attention(service):
    empty = service.aspice_view()
    assert "非ASPICE合规认证" in empty["disclaimer"]
    assert empty["processes"]["SWE.1"]["status"] == "MISSING"

    req, design, code = approved_chain(service)
    case = approve(service, "TestCase", "unit", level="UNIT", links=[(req, "verifies"), (design, "verifies")])
    passed = service.register_test_run("external", [case["id"]], "IMPORTED", "PASS", b"old pass", actor="importer")
    view = service.aspice_view()
    assert view["processes"]["SWE.1"]["approved"] == 1
    assert view["processes"]["SWE.2"]["approved"] == 1
    assert view["processes"]["SWE.3"]["approved"] == 1
    assert all(view["processes"][name]["status"] == "READY_FOR_HUMAN_REVIEW" for name in ("SWE.1", "SWE.2", "SWE.3", "SWE.4"))
    assert view["processes"]["SWE.5"]["status"] == "MISSING"
    assert view["processes"]["SWE.6"]["status"] == "MISSING"
    assert view["processes"]["SWE.4"]["cases"][0]["latest_test_run_id"] == passed["id"]

    failed = service.register_test_run("external", [case["id"]], "IMPORTED", "FAIL", b"new fail", actor="importer")
    view = service.aspice_view()
    assert view["processes"]["SWE.4"]["status"] == "ATTENTION"
    assert view["processes"]["SWE.4"]["cases"][0]["latest_test_run_id"] == failed["id"]
    assert view["processes"]["SWE.4"]["failed"] == 1

    Path(failed["fields"]["raw_log_path"]).write_bytes(b"corrupt")
    view = service.aspice_view()
    assert view["processes"]["SWE.4"]["status"] == "ATTENTION"
    assert view["processes"]["SWE.4"]["cases"][0]["evidence_complete"] is False
    assert "compliance_score" not in view
    assert all(p["status"] in {"MISSING", "IN_PROGRESS", "READY_FOR_HUMAN_REVIEW", "ATTENTION"} for p in view["processes"].values())


def test_generic_service_and_store_create_cannot_forge_baseline(service):
    from yuleosh.evidence.workproduct_store import ImmutableBaseline as StoreImmutableBaseline

    assert ImmutableBaseline is StoreImmutableBaseline
    for create in (
        lambda: service.create("Baseline", "forged", {"note": "fake"}, actor="attacker"),
        lambda: service.store.create("Baseline", "forged", {"note": "fake"}, actor="attacker"),
    ):
        with pytest.raises(ValueError, match="Baseline"):
            create()
        assert service.list() == []
        assert service.store.events() == []


def test_every_baseline_revise_entry_is_immutable_without_file_or_event_changes(service):
    req = approve(service, "Requirement")
    baseline = service.create_baseline(
        "frozen", [req["id"]], actor="quality", role="quality_manager"
    )
    before_files = {
        path: path.read_bytes() for path in service.store.root.rglob("*.json")
    }
    before_events = service.store.events()

    attempts = (
        lambda: service.revise(baseline["id"], {"title": "service"}, actor="attacker"),
        lambda: service.store.revise(
            baseline["id"], {"title": "store"}, actor="attacker", expected_revision=1
        ),
        lambda: service.store._revise_locked(
            baseline["id"], {"title": "locked"}, actor="attacker", expected_revision=1
        ),
        lambda: service.revise_baseline(baseline["id"], {"title": "dedicated"}),
    )
    for attempt in attempts:
        with pytest.raises(ImmutableBaseline):
            attempt()
        assert service.store.events() == before_events
        assert {
            path: path.read_bytes() for path in service.store.root.rglob("*.json")
        } == before_files
        assert not (service.store.revisions_dir / baseline["id"] / "2.json").exists()


def _forged_draft_baseline(service: WorkProductService) -> dict:
    req = approve(service, "Requirement")
    snapshot = copy.deepcopy(req)
    manifest = [{
        "id": req["id"],
        "revision": req["revision"],
        "content_sha256": req["content_sha256"],
        "snapshot_sha256": canonical_hash(snapshot),
    }]
    document = {
        "manifest": manifest,
        "manifest_sha256": canonical_hash(manifest),
        "snapshots": {req["id"]: snapshot},
        "created_by": "attacker",
        "created_at": "2026-12-20T00:00:00+00:00",
    }
    with service.store._write_lock():
        return service.store._create_locked(
            "Baseline", "forged DRAFT", document, actor="attacker"
        )


def test_forged_draft_baseline_cannot_load_or_look_ready(service):
    forged = _forged_draft_baseline(service)
    assert forged["status"] == "DRAFT"
    with pytest.raises(ValueError, match="status"):
        service.load_baseline(forged["id"])
    assert service.aspice_view()["processes"]["SUP.8"]["status"] == "ATTENTION"


def test_baseline_corruption_and_forged_draft_are_visible_in_queue(service):
    forged = _forged_draft_baseline(service)
    forged_entry = next(item for item in service.queue() if item["id"] == forged["id"])
    assert forged_entry["priority"] in {0, 7}

    valid = service.create_baseline(
        "valid", [forged["document"]["manifest"][0]["id"]],
        actor="quality", role="quality_manager",
    )
    assert valid["id"] not in {item["id"] for item in service.queue()}
    path = service.store.objects_dir / f"{valid['id']}.json"
    tampered = json.loads(path.read_text(encoding="utf-8"))
    tampered["document"]["manifest_sha256"] = "0" * 64
    path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")

    entry = next(item for item in service.queue() if item["id"] == valid["id"])
    assert entry["priority"] == 0
    assert entry["anomaly"] == "EVIDENCE_INTEGRITY"
    assert service.queue()[0]["priority"] == 0


def test_second_member_baseline_failure_rolls_back_all_current_files_and_events(
    service, monkeypatch: pytest.MonkeyPatch
):
    first = approve(service, "Requirement", "first")
    second = approve(service, "Requirement", "second")
    before_objects = service.list()
    before_events = service.store.events()
    before_files = {
        path: path.read_bytes() for path in service.store.root.rglob("*.json")
    }
    original_update = service._update_metadata_locked

    def fail_second(target, changes, actor, action):
        if target["id"] == second["id"] and action == "baselined":
            raise RuntimeError("injected second member failure")
        return original_update(target, changes, actor, action)

    monkeypatch.setattr(service, "_update_metadata_locked", fail_second)
    with pytest.raises(RuntimeError, match="second member"):
        service.create_baseline(
            "must rollback", [first["id"], second["id"]],
            actor="quality", role="quality_manager",
        )

    assert service.list() == before_objects
    assert service.store.events() == before_events
    assert {
        path: path.read_bytes() for path in service.store.root.rglob("*.json")
    } == before_files
    assert not list(service.store.objects_dir.glob("BSL-*.json"))
    assert not list(service.store.revisions_dir.glob("BSL-*"))


def test_draft_downstream_design_does_not_complete_requirement_trace(service):
    req = approve(service, "Requirement")
    design = service.create(
        "DesignItem", "draft design", detailed_document("DesignItem"), actor="author"
    )
    service.link(design["id"], req["id"], "derived_from", actor="author")

    view = service.aspice_view()
    assert view["processes"]["SWE.1"]["status"] == "IN_PROGRESS"
    assert view["processes"]["SWE.1"]["traceability_gaps"]


def test_draft_upstream_requirement_does_not_complete_approved_design_trace(service):
    req = service.create(
        "Requirement", "draft req", detailed_document("Requirement"), actor="author"
    )
    design = approve(service, "DesignItem", links=[(req, "derived_from")])
    approve(service, "CodeChange", links=[(design, "implements")])

    view = service.aspice_view()
    assert view["processes"]["SWE.2"]["status"] == "IN_PROGRESS"
    assert any(
        gap["object_id"] == design["id"]
        for gap in view["processes"]["SWE.2"]["traceability_gaps"]
    )


def test_draft_design_does_not_complete_approved_code_trace(service):
    req = approve(service, "Requirement")
    design = service.create(
        "DesignItem", "draft design", detailed_document("DesignItem"), actor="author"
    )
    service.link(design["id"], req["id"], "derived_from", actor="author")
    code = approve(service, "CodeChange", links=[(design, "implements")])

    view = service.aspice_view()
    assert view["processes"]["SWE.3"]["status"] == "IN_PROGRESS"
    assert any(
        gap["object_id"] == code["id"]
        for gap in view["processes"]["SWE.3"]["traceability_gaps"]
    )


def test_draft_test_case_with_pass_run_is_in_progress_not_ready(service):
    case = service.create(
        "TestCase", "draft case", detailed_document("TestCase"), actor="author"
    )
    service.revise(case["id"], {"fields": {"level": "UNIT"}}, actor="author")
    run = service.register_test_run(
        "external", [case["id"]], "IMPORTED", "PASS", b"pass", actor="tester"
    )

    row = service.aspice_view()["processes"]["SWE.4"]
    assert row["cases"][0]["latest_test_run_id"] == run["id"]
    assert row["cases"][0]["evidence_complete"] is True
    assert row["cases"][0]["test_case_approved"] is False
    assert row["status"] == "IN_PROGRESS"


def test_invalid_current_machine_report_on_approved_fail_run_is_priority_zero(service):
    case = service.create(
        "TestCase", "case", detailed_document("TestCase"), actor="author"
    )
    run = service.register_test_run(
        "external", [case["id"]], "IMPORTED", "FAIL", b"failure", actor="tester"
    )
    service.submit_review(run["id"], actor="author")
    approved = service.review(run["id"], "APPROVED", actor="human", role="reviewer")
    path = service.store.objects_dir / f"{run['id']}.json"
    tampered = json.loads(path.read_text(encoding="utf-8"))
    tampered["machine_check"]["revision"] = approved["revision"] + 1
    path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")

    entry = next(item for item in service.queue() if item["id"] == run["id"])
    assert entry["priority"] == 0
    assert entry["anomaly"] == "INVALID_APPROVAL"


def test_revise_and_second_downstream_stale_failure_rolls_back_entire_transaction(
    service, monkeypatch: pytest.MonkeyPatch
):
    req = approve(service, "Requirement", "upstream")
    first = approve(service, "DesignItem", "first", links=[(req, "derived_from")])
    second = approve(service, "DesignItem", "second", links=[(req, "derived_from")])
    assert {item["id"] for item in service.impact(req["id"])} == {first["id"], second["id"]}
    before_objects = service.list()
    before_events = service.store.events()
    before_files = {
        path: path.read_bytes() for path in service.store.root.rglob("*.json")
    }
    calls = 0
    original_service_update = service._update_metadata_locked
    original_store_update = service.store.update_metadata

    def service_update(target, changes, actor, action):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected second STALE failure")
        return original_service_update(target, changes, actor, action)

    def store_update(object_id, changes, actor, action, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected second STALE failure")
        return original_store_update(object_id, changes, actor, action, **kwargs)

    monkeypatch.setattr(service, "_update_metadata_locked", service_update)
    monkeypatch.setattr(service.store, "update_metadata", store_update)
    with pytest.raises(RuntimeError, match="second STALE"):
        service.revise(req["id"], {"title": "atomic revision"}, actor="editor")

    assert service.list() == before_objects
    assert service.store.events() == before_events
    assert {
        path: path.read_bytes() for path in service.store.root.rglob("*.json")
    } == before_files
    assert not (service.store.revisions_dir / req["id"] / "2.json").exists()
    assert service.get(first["id"])["status"] == "APPROVED"
    assert service.get(second["id"])["status"] == "APPROVED"


def test_two_upstream_revisions_converge_on_one_stale_event(
    service, monkeypatch: pytest.MonkeyPatch
):
    first = approve(service, "Requirement", "first upstream")
    second = approve(service, "Requirement", "second upstream")
    design = service.create(
        "DesignItem", "shared downstream", detailed_document("DesignItem"), actor="author"
    )
    service.link(design["id"], first["id"], "derived_from", actor="author")
    service.link(design["id"], second["id"], "satisfies", actor="author")
    service.machine_check(design["id"], actor="checker")
    service.submit_review(design["id"], actor="author")
    service.review(design["id"], "APPROVED", actor="human", role="reviewer")

    old_update_barrier = threading.Barrier(2)
    original_store_update = service.store.update_metadata

    def synchronized_old_update(*args, **kwargs):
        old_update_barrier.wait(timeout=3)
        return original_store_update(*args, **kwargs)

    monkeypatch.setattr(service.store, "update_metadata", synchronized_old_update)
    start = threading.Barrier(3)
    results = []
    errors = []

    def revise(req):
        start.wait(timeout=3)
        try:
            results.append(service.revise(req["id"], {"title": "concurrent"}, actor="editor"))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=revise, args=(req,)) for req in (first, second)]
    for thread in threads:
        thread.start()
    start.wait(timeout=3)
    for thread in threads:
        thread.join(timeout=6)

    assert all(not thread.is_alive() for thread in threads)
    assert errors == []
    assert len(results) == 2
    assert service.get(first["id"])["revision"] == 2
    assert service.get(second["id"])["revision"] == 2
    assert service.get(design["id"])["status"] == "STALE"
    assert [
        event["action"] for event in service.store.events(design["id"])
    ].count("marked_stale") == 1


def test_store_metadata_cannot_bypass_baseline_immutability(service):
    req = approve(service, "Requirement")
    baseline = service.create_baseline(
        "frozen", [req["id"]], actor="quality", role="quality_manager"
    )
    before = service.store.objects_dir.joinpath(f"{baseline['id']}.json").read_bytes()
    before_events = service.store.events()
    for changes in ({"status": "DRAFT"}, {"review": {"forged": True}}):
        with pytest.raises(ImmutableBaseline):
            service.store.update_metadata(
                baseline["id"], changes, actor="attacker", action="tampered"
            )
        assert service.store.objects_dir.joinpath(f"{baseline['id']}.json").read_bytes() == before
        assert service.store.events() == before_events


def test_latest_run_uses_created_sequence_not_uuid_for_equal_timestamps(
    service, monkeypatch: pytest.MonkeyPatch
):
    from yuleosh.evidence import workproduct_service as service_module
    from yuleosh.evidence import workproduct_store as store_module

    case = approve(service, "TestCase", "unit", level="UNIT")
    ids = iter([
        "1" * 32, "f" * 32,
        "2" * 32, "0" * 32,
    ])
    monkeypatch.setattr(
        service_module.uuid, "uuid4", lambda: SimpleNamespace(hex=next(ids))
    )
    constant = "2026-12-20T00:00:00+00:00"
    monkeypatch.setattr(service_module, "_timestamp", lambda: constant)
    monkeypatch.setattr(store_module, "_timestamp", lambda: constant)
    old = service.register_test_run(
        "external", [case["id"]], "IMPORTED", "PASS", b"old pass", actor="tester"
    )
    new = service.register_test_run(
        "external", [case["id"]], "IMPORTED", "FAIL", b"new fail", actor="tester"
    )
    assert new["id"] < old["id"]
    assert old["history"][0]["timestamp"] == new["history"][0]["timestamp"]

    process = service.aspice_view()["processes"]["SWE.4"]
    assert process["cases"][0]["latest_test_run_id"] == new["id"]
    assert process["cases"][0]["result"] == "FAIL"
    assert process["status"] == "ATTENTION"


def test_corrupt_current_object_isolated_as_integrity_error(service):
    corrupt = approve(service, "Requirement", "corrupt")
    draft = service.create(
        "CodeChange", "still queued", detailed_document("CodeChange"), actor="author"
    )
    path = service.store.objects_dir / f"{corrupt['id']}.json"
    path.write_text("{broken-json", encoding="utf-8")

    with pytest.raises(json.JSONDecodeError):
        service.store.list()
    queue = service.queue()
    corruption = next(item for item in queue if item["id"] == corrupt["id"])
    assert corruption["kind"] == "Requirement"
    assert corruption["anomaly"] == "EVIDENCE_INTEGRITY"
    assert corruption["priority"] == 0
    assert corruption["details"]["error"]
    assert any(item["id"] == draft["id"] and item["priority"] == 7 for item in queue)

    view = service.aspice_view()
    assert view["status"] == "ATTENTION"
    assert any(item["id"] == corrupt["id"] for item in view["integrity_errors"])
    assert view["processes"]["SUP.10"]["status"] == "ATTENTION"
    assert view["processes"]["SUP.10"]["integrity_errors"]
