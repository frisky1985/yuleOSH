"""Lifecycle, substantive-content checks, and versioned bidirectional traceability."""

from __future__ import annotations

import pytest

from yuleosh.desktop import workspace
from yuleosh.evidence.workproduct_service import WorkProductService
from yuleosh.evidence.workproduct_store import RevisionConflict


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path / "workspace"))
    return workspace.create_project("Lifecycle")["id"]


def rich_document(kind: str) -> str:
    headings = {
        "Requirement": ["背景与目标", "范围", "功能需求", "接口与数据", "异常与边界", "验收标准", "追溯与依赖"],
        "DesignItem": ["设计目标", "上下文", "架构设计", "接口设计", "数据设计", "异常与边界", "验证方案", "追溯与依赖"],
        "CodeChange": ["变更目标", "影响范围", "实现说明", "接口变化", "异常与边界", "验证方案", "回滚方案", "追溯与依赖"],
        "TestCase": ["测试目标", "前置条件", "测试数据", "测试步骤", "预期结果", "异常与边界", "追溯与依赖"],
    }[kind]
    paragraph = (
        "本章节描述可独立检查和验收的工程内容，明确输入、处理、输出、责任人、约束与证据。"
        "实现时必须保留边界条件和失败路径，评审人员应依据项目上下文判断完整性，机器结果不构成合规批准。"
    )
    sections = [f"## {heading}\n\n{paragraph}\n\n{paragraph}" for heading in headings]
    if kind == "TestCase":
        sections.extend([
            "1. 步骤一\n动作：输入合法报文并启动控制器。\n预期：状态机进入运行态，接口返回 ACK，允许在预期中出现 PASS 字样。",
            "2. 步骤二\n动作：输入超范围报文并记录总线响应。\n预期：控制器拒绝报文，输出明确错误码且不改变安全状态。",
            "3. 步骤三\n动作：中断通信后恢复连接。\n预期：系统按超时策略进入降级，恢复后重新同步且保存完整日志。",
        ])
    return "\n\n".join(sections)


def test_short_or_placeholder_content_cannot_enter_review(project):
    service = WorkProductService(project)
    item = service.create("Requirement", "过短需求", "TBD\n待补充", object_id="REQ-SHORT")

    checked = service.machine_check(item["id"], item["revision"], actor="checker")

    assert checked["status"] == "DRAFT"
    assert checked["machine_check"]["ok"] is False
    codes = {issue["code"] for issue in checked["machine_check"]["issues"]}
    assert "CONTENT_TOO_SHORT" in codes
    assert "MISSING_SECTION" in codes
    assert "PLACEHOLDER_CONTENT" in codes
    with pytest.raises(ValueError, match="machine check"):
        service.submit(item["id"], checked["revision"], actor="developer")


def test_detailed_test_case_passes_machine_check_without_treating_expected_pass_as_execution(project):
    service = WorkProductService(project)
    item = service.create("TestCase", "通信边界测试", rich_document("TestCase"), object_id="TC-DETAIL")

    checked = service.machine_check(item["id"], item["revision"])

    assert checked["status"] == "MACHINE_CHECKED"
    assert checked["machine_check"]["ok"] is True
    assert checked["machine_check"]["content_sha256"] == checked["content_sha256"]
    assert "execution" not in checked["machine_check"]
    ready = service.submit(item["id"], checked["revision"], actor="developer")
    assert ready["status"] == "READY_FOR_REVIEW"


def test_editing_after_check_invalidates_check_and_old_approval_cannot_land(project):
    service = WorkProductService(project)
    item = service.create("Requirement", "评审竞争", rich_document("Requirement"), object_id="REQ-CAS")
    checked = service.machine_check(item["id"], 1)
    ready = service.submit(item["id"], checked["revision"])

    edited = service.revise(item["id"], ready["revision"], content=ready["content"] + "\n\n新增约束：掉电后保持输出关闭。")
    assert edited["status"] == "DRAFT"
    assert edited["machine_check"]["valid"] is False
    with pytest.raises(ValueError, match="current content"):
        service.submit(item["id"], edited["revision"])

    checked2 = service.machine_check(item["id"], edited["revision"])
    ready2 = service.submit(item["id"], checked2["revision"])
    approved = service.review(item["id"], ready2["revision"], "APPROVED", "已逐条核对验收标准", actor="human-reviewer", role="reviewer")
    with pytest.raises(RevisionConflict):
        service.review(item["id"], ready2["revision"], "REJECTED", "迟到的旧评审", actor="other-human", role="reviewer")
    assert service.store.get(item["id"])["status"] == "APPROVED"
    assert approved["review_decision"]["actor"] == "human-reviewer"


def test_only_human_can_make_review_decision_and_rejection_requires_comment(project):
    service = WorkProductService(project)
    item = service.create("DesignItem", "人工评审", rich_document("DesignItem"), object_id="DES-HUMAN")
    checked = service.machine_check(item["id"], 1)
    ready = service.submit(item["id"], checked["revision"])

    with pytest.raises(PermissionError, match="human"):
        service.review(item["id"], ready["revision"], "APPROVED", "模型自批", actor="ai-assistant", role="reviewer")
    with pytest.raises(ValueError, match="comment"):
        service.review(item["id"], ready["revision"], "REJECTED", "", actor="human", role="reviewer")

    rejected = service.review(item["id"], ready["revision"], "REJECTED", "接口超时策略不完整", actor="human", role="reviewer")
    revised = service.revise(item["id"], rejected["revision"], content=rejected["content"] + "\n\n补充超时与重试。")
    assert revised["status"] == "DRAFT"


def test_bidirectional_links_record_versions_and_reject_invalid_graph(project):
    service = WorkProductService(project)
    req = service.create("Requirement", "需求", rich_document("Requirement"), object_id="REQ-LINK")
    des = service.create("DesignItem", "设计", rich_document("DesignItem"), object_id="DES-LINK")
    run = service.create("TestRun", "不允许的执行目标", "{}", object_id="RUN-LINK")

    linked_req, linked_des = service.link(req["id"], des["id"], actor="developer")

    assert linked_req["links"]["downstream"] == [{"id": des["id"], "revision": linked_des["revision"]}]
    assert linked_des["links"]["upstream"] == [{"id": req["id"], "revision": linked_req["revision"]}]
    trace = service.trace(des["id"])
    assert trace["upstream"][0]["id"] == req["id"]
    assert trace["upstream"][0]["linked_revision"] == linked_req["revision"]
    with pytest.raises(ValueError, match="not allowed"):
        service.link(req["id"], run["id"])
    with pytest.raises(ValueError, match="already linked"):
        service.link(req["id"], des["id"])


def test_trace_detects_linked_revision_drift(project):
    service = WorkProductService(project)
    req = service.create("Requirement", "需求", rich_document("Requirement"), object_id="REQ-DRIFT")
    des = service.create("DesignItem", "设计", rich_document("DesignItem"), object_id="DES-DRIFT")
    service.link(req["id"], des["id"])
    current_des = service.store.get(des["id"])
    service.revise(des["id"], current_des["revision"], content=current_des["content"] + "\n\n新增设计约束。")

    downstream = service.trace(req["id"])["downstream"][0]
    assert downstream["linked_revision"] < downstream["current_revision"]
    assert downstream["is_current"] is False


def test_change_transaction_marks_all_approved_descendants_stale(project):
    service = WorkProductService(project)
    ids = []
    for kind, object_id in [
        ("Requirement", "REQ-STALE"), ("DesignItem", "DES-STALE"),
        ("CodeChange", "COD-STALE"), ("TestCase", "TC-STALE"),
    ]:
        service.create(kind, object_id, rich_document(kind), object_id=object_id)
        ids.append(object_id)
    for upstream, downstream in zip(ids, ids[1:]):
        service.link(upstream, downstream)
    for object_id in ids:
        current = service.store.get(object_id)
        service.store.revise(object_id, current["revision"], {"status": "APPROVED"}, action="test_approved")

    changed = service.revise(ids[0], service.store.get(ids[0])["revision"], content=rich_document("Requirement") + "\n\n新增安全目标。")

    assert changed["status"] == "STALE"
    for object_id in ids:
        current = service.store.get(object_id)
        assert current["status"] == "STALE"
        assert current["stale_reasons"]
    impact = service.impact(ids[0])
    assert [item["id"] for item in impact["descendants"]] == ids[1:]


def test_unlink_invalidates_approved_trace_decisions(project):
    service = WorkProductService(project)
    req = service.create("Requirement", "需求", rich_document("Requirement"), object_id="REQ-UNLINK")
    des = service.create("DesignItem", "设计", rich_document("DesignItem"), object_id="DES-UNLINK")
    service.link(req["id"], des["id"])
    for object_id in (req["id"], des["id"]):
        current = service.store.get(object_id)
        service.store.revise(object_id, current["revision"], {
            "status": "APPROVED",
            "review_decision": {"valid": True, "actor": "human"},
        })

    unlinked_req, unlinked_des = service.unlink(req["id"], des["id"])

    assert unlinked_req["status"] == "STALE"
    assert unlinked_des["status"] == "STALE"
    assert unlinked_req["review_decision"]["valid"] is False
    assert unlinked_des["review_decision"]["valid"] is False
    assert unlinked_req["links"]["downstream"] == []
    assert unlinked_des["links"]["upstream"] == []


def test_cycles_are_rejected(project):
    service = WorkProductService(project)
    req = service.create("Requirement", "需求", rich_document("Requirement"), object_id="REQ-CYCLE")
    des = service.create("DesignItem", "设计", rich_document("DesignItem"), object_id="DES-CYCLE")
    code = service.create("CodeChange", "代码", rich_document("CodeChange"), object_id="COD-CYCLE")
    service.link(req["id"], des["id"])
    service.link(des["id"], code["id"])

    # The type graph also rejects this edge; cycle validation must remain explicit for future types.
    with pytest.raises(ValueError):
        service.link(code["id"], req["id"])
