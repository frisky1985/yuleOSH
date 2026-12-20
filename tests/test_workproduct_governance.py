"""Exception queue, frozen baselines, defect reuse, and non-certification ASPICE views."""

from __future__ import annotations

import sys

import pytest

from yuleosh.desktop import issues, workspace
from yuleosh.evidence.workproduct_service import EXCEPTION_CATEGORIES, WorkProductService


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path / "workspace"))
    return workspace.create_project("Governance")["id"]


def rich(kind="Requirement"):
    headings = {
        "Requirement": ["背景与目标", "范围", "功能需求", "接口与数据", "异常与边界", "验收标准", "追溯与依赖"],
        "DesignItem": ["设计目标", "上下文", "架构设计", "接口设计", "数据设计", "异常与边界", "验证方案", "追溯与依赖"],
        "CodeChange": ["变更目标", "影响范围", "实现说明", "接口变化", "异常与边界", "验证方案", "回滚方案", "追溯与依赖"],
        "TestCase": ["测试目标", "前置条件", "测试数据", "测试步骤", "预期结果", "异常与边界", "追溯与依赖"],
    }[kind]
    paragraph = "详细的工程治理内容，说明输入、处理、输出、异常、责任、风险和可复核证据。" * 12
    text = "\n\n".join(f"## {heading}\n\n{paragraph}" for heading in headings)
    if kind == "TestCase":
        text += "\n\n1. 步骤一\n动作：执行合法输入。\n预期：返回合法结果。\n2. 步骤二\n动作：执行非法输入。\n预期：拒绝并记录。\n3. 步骤三\n动作：检查日志。\n预期：证据完整。"
    return text


def approve(service, object_id):
    current = service.store.get(object_id)
    checked = service.machine_check(object_id, current["revision"])
    ready = service.submit(object_id, checked["revision"])
    return service.review(object_id, ready["revision"], "APPROVED", "人工逐条复核通过", actor="human", role="quality_manager")


def test_baseline_freezes_exact_approved_revisions_and_never_rewrites_history(project):
    service = WorkProductService(project)
    req = service.create("Requirement", "需求", rich(), object_id="REQ-BASE")
    des = service.create("DesignItem", "设计", rich("DesignItem"), object_id="DES-BASE")
    service.link(req["id"], des["id"])
    approve(service, req["id"])
    approve(service, des["id"])
    approved_req = service.store.get(req["id"])
    original_content = approved_req["content"]

    baseline = service.create_baseline(
        "G1", [req["id"], des["id"]], actor="baseline-owner",
        role="quality_manager", comment="首次人工基线",
    )

    assert baseline["status"] == "BASELINED"
    assert baseline["metadata"]["name"] == "G1"
    assert service.store.get(req["id"])["status"] == "BASELINED"
    frozen = service.get_baseline(baseline["id"])
    frozen_req = next(item for item in frozen["members"] if item["id"] == req["id"])
    assert frozen_req["revision"] == approved_req["revision"]
    assert frozen_req["record_sha256"] == approved_req["record_sha256"]
    assert frozen_req["status"] == "APPROVED"

    service.revise(req["id"], service.store.get(req["id"])["revision"], content=original_content + "\n\n新需求。")
    assert service.store.get(req["id"])["status"] == "STALE"
    assert service.store.get(des["id"])["status"] == "STALE"
    frozen_again = service.get_baseline(baseline["id"])
    assert next(item for item in frozen_again["members"] if item["id"] == req["id"])["content"] == original_content
    with pytest.raises(ValueError, match="frozen"):
        service.revise(baseline["id"], baseline["revision"], content="rewrite history")


def test_baseline_requires_authorized_human_and_approved_current_content(project):
    service = WorkProductService(project)
    req = service.create("Requirement", "需求", rich(), object_id="REQ-BASE-ROLE")
    with pytest.raises(PermissionError):
        service.create_baseline("forbidden", [req["id"]], actor="viewer", role="viewer")
    with pytest.raises(ValueError, match="APPROVED"):
        service.create_baseline("draft", [req["id"]], actor="human", role="admin")

    approve(service, req["id"])
    baseline = service.create_baseline("allowed", [req["id"]], actor="human", role="admin")
    assert baseline["metadata"]["comment"]


def test_baseline_diff_distinguishes_content_and_record_changes(project):
    service = WorkProductService(project)
    req = service.create("Requirement", "需求", rich(), object_id="REQ-DIFF")
    approve(service, req["id"])
    first = service.create_baseline("B1", [req["id"]], actor="human", role="admin")
    service.revise(req["id"], service.store.get(req["id"])["revision"], content=rich() + "\n\n新增验收约束。")
    approve(service, req["id"])
    second = service.create_baseline("B2", [req["id"]], actor="human", role="admin")

    diff = service.baseline_diff(first["id"], second["id"])
    assert diff["changed"][0]["id"] == req["id"]
    assert diff["changed"][0]["content_changed"] is True
    assert diff["added"] == []
    assert diff["removed"] == []


def test_exception_queue_covers_all_eight_categories(project):
    service = WorkProductService(project)
    assert len(EXCEPTION_CATEGORIES) == 8

    stale = service.create("Requirement", "失效", rich(), object_id="REQ-Q-STALE")
    current = service.store.get(stale["id"])
    service.store.revise(stale["id"], current["revision"], {"status": "STALE"})
    service.create("DesignItem", "缺上游", rich("DesignItem"), object_id="DES-Q-MISSING")

    req = service.create("Requirement", "漂移", rich(), object_id="REQ-Q-DRIFT")
    des = service.create("DesignItem", "漂移下游", rich("DesignItem"), object_id="DES-Q-DRIFT")
    service.link(req["id"], des["id"])
    service.revise(des["id"], service.store.get(des["id"])["revision"], content=rich("DesignItem") + "\n\n变更。")

    short = service.create("Requirement", "短文档", "待补充", object_id="REQ-Q-CHECK")
    service.machine_check(short["id"], short["revision"])

    pending = service.create("Requirement", "待评审", rich(), object_id="REQ-Q-PENDING")
    checked = service.machine_check(pending["id"], pending["revision"])
    service.submit(pending["id"], checked["revision"])

    rejected = service.create("Requirement", "已退回", rich(), object_id="REQ-Q-REJECTED")
    checked = service.machine_check(rejected["id"], rejected["revision"])
    ready = service.submit(rejected["id"], checked["revision"])
    service.review(rejected["id"], ready["revision"], "REJECTED", "人工退回补充", actor="human", role="reviewer")

    case = service.create("TestCase", "失败与篡改", rich("TestCase"), object_id="TC-Q-FAIL")
    run = service.execute_test_run(case["id"], [sys.executable, "-c", "import sys;sys.exit(2)"], object_id="RUN-Q-FAIL")
    service.execution_file(run, "stdout").write_bytes(b"tampered")

    queue = service.exception_queue()
    categories = {item["category"] for item in queue}
    assert categories == set(EXCEPTION_CATEGORIES)
    assert all(item["remediation"] for item in queue)
    assert queue == sorted(queue, key=lambda item: (item["priority"], item["object_id"], item["category"]))


def test_defects_reuse_verified_problem_resolution_state_machine(project):
    service = WorkProductService(project)
    code = service.create("CodeChange", "缺陷来源", rich("CodeChange"), object_id="COD-DEFECT")

    defect = service.create_defect(code["id"], "超时未处理", "通信中断后未进入降级", severity="high", actor="developer")
    issue_id = defect["metadata"]["issue_id"]
    assert issues.get_issue(project, issue_id)["status"] == "open"
    with pytest.raises(issues.InvalidTransition):
        service.transition_defect(defect["id"], "closed", actor="human")

    for status, fields in [
        ("analyzed", {"root_cause": "缺少超时分支"}),
        ("resolved", {"resolution": "增加超时与降级"}),
        ("verified", {"verification": "真实回归用例通过", "verified_by": "human"}),
        ("closed", {}),
    ]:
        defect = service.transition_defect(defect["id"], status, actor="human", **fields)
    assert defect["metadata"]["issue_status"] == "closed"
    assert issues.get_issue(project, issue_id)["status"] == "closed"


def test_aspice_view_is_an_evidence_map_not_a_compliance_certificate(project):
    service = WorkProductService(project)
    req = service.create("Requirement", "需求", rich(), object_id="REQ-ASPICE")
    approve(service, req["id"])
    service.create_baseline("B1", [req["id"]], actor="human", role="quality_manager")

    view = service.aspice_view()
    assert view["assessment"] == "EVIDENCE_MAP_ONLY"
    assert view["certification"] is False
    assert view["compliant"] is None
    assert "人工" in view["disclaimer"]
    swe1 = next(area for area in view["process_areas"] if area["id"] == "SWE.1")
    assert swe1["total"] == 1
    assert swe1["approved_or_baselined"] == 1
    assert any(area["id"] == "SUP.8" for area in view["process_areas"])
    assert {area["id"] for area in view["process_areas"]} == {
        "SWE.1", "SWE.2", "SWE.3", "SWE.4", "SWE.5", "SWE.6", "SUP.8", "SUP.9", "SUP.10",
    }
