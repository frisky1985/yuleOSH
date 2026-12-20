#!/usr/bin/env python3

# @tests src/yuleosh/evidence/workproduct_service.py
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Tests for work-product workflow, substantive checks, and traceability."""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path

import pytest

from yuleosh.evidence.workproduct_service import (
    APPROVAL_ROLES,
    EDIT_ROLES,
    InvalidTransition,
    PermissionDenied,
    WorkProductService,
    verify_review_signature,
)
from yuleosh.evidence.workproduct_store import WorkProductStore


SECTION_TEXT = {
    "statement": (
        "当驾驶员请求的驱动扭矩超过当前车速与电池允许边界时，系统应在五十毫秒内限制扭矩，"
        "并向驾驶员显示明确的受限状态，同时保留请求值用于诊断。"
    ),
    "rationale": (
        "该约束用于避免动力电池过流和传动系统冲击，保证驾驶员能够识别限制原因，"
        "并为后续安全分析保留可复现的输入与输出证据。"
    ),
    "constraints": (
        "控制周期固定为十毫秒，限制逻辑不得依赖云端连接；所有阈值必须来自已标定参数，"
        "发生传感器失效时采用保守安全值并记录诊断状态。"
    ),
    "acceptance": [
        "当请求扭矩超过允许上限时，系统应在五十毫秒内将输出限制到上限，并记录受限原因。",
        "当请求扭矩低于允许下限时，系统应输出请求值，误差不得超过一牛米且不得显示受限状态。",
    ],
    "design": (
        "扭矩协调器接收驾驶员请求、车速和电池边界，经仲裁后输出目标扭矩；限制状态与原因"
        "通过独立状态通道发布，诊断模块同步记录每次仲裁结果。"
    ),
    "interface_data": (
        "输入接口包含请求扭矩、车速、电池功率边界及信号有效位，输出接口包含目标扭矩、"
        "限制状态和原因码；数据采用定点格式并携带毫秒时间戳。"
    ),
    "verification": (
        "验证应覆盖正常请求、越界请求、边界抖动和传感器失效，检查输出响应时间、限制精度"
        "与诊断记录，并保存每轮测试输入和实际输出作为追溯证据。"
    ),
    "change": (
        "本次变更在扭矩协调器中增加电池边界仲裁，替换原先只考虑驾驶员请求的处理路径，"
        "同时扩展限制原因码和诊断日志，不改变既有通信标识符。"
    ),
    "implementation": (
        "在仲裁任务读取有效电池边界后计算允许区间，对请求值执行饱和处理；无效边界触发"
        "保守默认值，结果写入输出缓冲区并生成包含输入快照的诊断记录。所有写入均通过"
        "原子快照交换完成，避免通信任务读取到部分更新的数据，边界条件由静态断言保护。"
    ),
    "preconditions": (
        "控制器已完成标定并处于可驱动状态，车速与电池边界信号有效，测试台能够采集目标扭矩"
        "和限制原因；诊断记录区已清空且时间同步误差小于一毫秒。"
    ),
    "steps": (
        "1. 设置允许上限为一百牛米并发送一百二十牛米请求，持续一百毫秒。\n"
        "   预期：五十毫秒内目标扭矩稳定为一百牛米，原因码表示电池边界限制。\n"
        "2. 保持相同边界并发送八十牛米请求，持续一百毫秒。\n"
        "   预期：目标扭矩等于八十牛米，误差不超过一牛米且不出现限制原因。"
    ),
    "traceability": (
        "用例追溯扭矩边界限制需求及扭矩协调器设计项；测试记录必须保存需求版本、设计版本、"
        "标定文件摘要和原始采集日志，便于从执行结果反向定位工作产品。"
    ),
}


def detailed_document(kind: str) -> str:
    headings = {
        "Requirement": [
            ("需求陈述", SECTION_TEXT["statement"]),
            ("需求理由", SECTION_TEXT["rationale"]),
            ("设计约束", SECTION_TEXT["constraints"]),
            ("验收标准", "\n".join(
                f"{index}. {criterion}"
                for index, criterion in enumerate(SECTION_TEXT["acceptance"], 1)
            )),
        ],
        "DesignItem": [
            ("设计说明", SECTION_TEXT["design"]),
            ("接口与数据", SECTION_TEXT["interface_data"]),
            ("设计约束", SECTION_TEXT["constraints"]),
            ("验证考虑", SECTION_TEXT["verification"]),
        ],
        "CodeChange": [
            ("变更说明", SECTION_TEXT["change"]),
            ("实现细节", SECTION_TEXT["implementation"]),
            ("验证考虑", SECTION_TEXT["verification"]),
        ],
        "TestCase": [
            ("前置条件", SECTION_TEXT["preconditions"]),
            ("具体测试步骤", SECTION_TEXT["steps"]),
            ("可追溯信息", SECTION_TEXT["traceability"]),
        ],
    }
    return "\n\n".join(
        f"## {heading}\n{content}" for heading, content in headings[kind]
    )


def detailed_dict_document(kind: str) -> dict:
    documents = {
        "Requirement": {
            "requirement_statement": SECTION_TEXT["statement"],
            "rationale": SECTION_TEXT["rationale"],
            "constraints": SECTION_TEXT["constraints"],
            "acceptance_criteria": SECTION_TEXT["acceptance"],
        },
        "DesignItem": {
            "design_description": SECTION_TEXT["design"],
            "interface_data": SECTION_TEXT["interface_data"],
            "design_constraints": SECTION_TEXT["constraints"],
            "verification_considerations": SECTION_TEXT["verification"],
        },
        "CodeChange": {
            "change_summary": SECTION_TEXT["change"],
            "implementation_details": SECTION_TEXT["implementation"],
            "verification": SECTION_TEXT["verification"],
        },
        "TestCase": {
            "preconditions": SECTION_TEXT["preconditions"],
            "test_steps": [
                {
                    "action": "设置允许上限为一百牛米并发送一百二十牛米请求，持续采集输出。",
                    "expected": "五十毫秒内目标扭矩稳定为一百牛米，原因码表示电池边界限制。",
                },
                {
                    "action": "保持相同边界并发送八十牛米请求，持续采集输出和限制状态。",
                    "expected": "目标扭矩等于八十牛米，误差不超过一牛米且不出现限制原因。",
                },
            ],
            "traceability": SECTION_TEXT["traceability"],
        },
    }
    return copy.deepcopy(documents[kind])


def empty_document(kind: str) -> str:
    headings = {
        "Requirement": ("需求陈述", "需求理由", "验收标准"),
        "DesignItem": ("设计说明", "接口与数据", "设计约束"),
        "CodeChange": ("变更说明", "实现细节", "验证考虑"),
        "TestCase": ("前置条件", "具体测试步骤", "预期结果", "可追溯信息"),
    }
    return "\n\n".join(f"## {heading}\n待补充" for heading in headings[kind])


@pytest.fixture
def store(tmp_path: Path) -> WorkProductStore:
    return WorkProductStore(tmp_path)


@pytest.fixture
def service(store: WorkProductStore) -> WorkProductService:
    return WorkProductService(store)


def _ready(service: WorkProductService, kind: str = "Requirement") -> dict:
    created = service.create(kind, kind, detailed_document(kind), actor="editor")
    service.machine_check(created["id"], actor="checker")
    return service.submit_review(created["id"], actor="editor")


def test_create_get_list_and_revise_delegate_to_store(service: WorkProductService):
    created = service.create(
        "Requirement", "R1", detailed_document("Requirement"), actor="ai-agent"
    )

    assert created["status"] == "DRAFT"
    assert service.get(created["id"]) == created
    assert [item["id"] for item in service.list()] == [created["id"]]
    revised = service.revise(
        created["id"], {"title": "R1 revised"}, actor="editor"
    )
    assert revised["revision"] == 2
    assert revised["status"] == "DRAFT"
    assert service.store.load_revision(created["id"], 1) == created


def test_only_human_can_approve_after_checks(service: WorkProductService):
    created = service.create(
        "Requirement", "R1", detailed_document("Requirement"), actor="editor"
    )
    checked = service.machine_check(created["id"], actor="checker")
    assert checked["status"] == "MACHINE_CHECKED"
    submitted = service.submit_review(created["id"], actor="editor")
    assert submitted["status"] == "READY_FOR_REVIEW"
    with pytest.raises(PermissionDenied):
        service.review(created["id"], "APPROVED", actor="ai-agent", role="ai_agent")

    reviewed = service.review(
        created["id"], "APPROVED", actor="human-reviewer", role="reviewer",
        comment="证据完整，同意该版本。",
    )
    assert reviewed["status"] == "APPROVED"
    assert reviewed["review"]["content_sha256"] == reviewed["content_sha256"]
    assert reviewed["review"]["revision"] == reviewed["revision"]
    assert verify_review_signature(reviewed["review"], reviewed)
    assert APPROVAL_ROLES == {"admin", "reviewer", "quality_manager"}
    assert EDIT_ROLES == {"admin", "developer", "reviewer", "quality_manager"}


def test_short_or_sectionless_candidate_is_not_ready(service: WorkProductService):
    created = service.create("Requirement", "R1", "摘要", actor="ai-agent")

    result = service.machine_check(created["id"], actor="checker")

    assert result["status"] == "DRAFT"
    assert result["summary"]["blocking"] > 0
    assert result["machine_check"]["summary"]["blocking"] > 0
    assert result["machine_check"]["issues"]
    assert [event["action"] for event in service.store.events(created["id"])] == [
        "created", "machine_check_failed",
    ]


@pytest.mark.parametrize("kind", ["Requirement", "DesignItem", "CodeChange", "TestCase"])
def test_detailed_markdown_candidates_pass_machine_check(
    service: WorkProductService, kind: str
):
    created = service.create(kind, kind, detailed_document(kind), actor="ai-agent")

    result = service.machine_check(created["id"], actor="checker")

    assert result["status"] == "MACHINE_CHECKED"
    assert result["summary"] == result["machine_check"]["summary"]
    assert result["summary"]["blocking"] == 0
    assert result["summary"]["pass"] > 0
    report = result["machine_check"]
    assert report["content_sha256"] == created["content_sha256"]
    assert report["revision"] == created["revision"]
    assert report["actor"] == "checker"
    assert report["timestamp"]
    assert report["checks"]


@pytest.mark.parametrize("kind", ["Requirement", "DesignItem", "CodeChange", "TestCase"])
def test_equivalent_dict_sections_pass_machine_check(
    service: WorkProductService, kind: str
):
    created = service.create(kind, kind, detailed_dict_document(kind), actor="editor")
    result = service.machine_check(created["id"], actor="checker")
    assert result["status"] == "MACHINE_CHECKED"
    assert result["summary"]["blocking"] == 0


@pytest.mark.parametrize("kind", ["Requirement", "DesignItem", "CodeChange", "TestCase"])
def test_empty_required_sections_fail_for_each_type(
    service: WorkProductService, kind: str
):
    created = service.create(kind, kind, empty_document(kind), actor="editor")
    result = service.machine_check(created["id"], actor="checker")
    assert result["status"] == "DRAFT"
    assert result["summary"]["blocking"] > 0


def test_acceptance_requires_multiple_decidable_items(service: WorkProductService):
    document = detailed_document("Requirement").split("## 验收标准", 1)[0] + (
        "## 验收标准\n1. 当请求超限时，系统应在一个控制周期内将输出限制到标定上限并记录原因。"
    )
    created = service.create("Requirement", "R1", document, actor="editor")
    result = service.machine_check(created["id"], actor="checker")
    assert result["status"] == "DRAFT"
    assert any("acceptance" in issue["check"] for issue in result["issues"])


def test_acceptance_entries_must_contain_a_decidable_expectation(
    service: WorkProductService,
):
    document = detailed_document("Requirement").split("## 验收标准", 1)[0] + (
        "## 验收标准\n1. 相关处理符合要求且文档内容十分完整。\n"
        "2. 功能表现达到预期并且接口行为整体良好。"
    )
    created = service.create("Requirement", "R1", document, actor="editor")
    result = service.machine_check(created["id"], actor="checker")
    assert result["status"] == "DRAFT"
    assert any("decidable" in issue["check"] for issue in result["issues"])


@pytest.mark.parametrize("mode", ["single_step", "missing_expected"])
def test_test_steps_require_two_steps_and_expected_results(
    service: WorkProductService, mode: str
):
    if mode == "single_step":
        steps = "1. 发送一个有效请求并采集输出。预期：输出应等于标定值且误差小于一牛米。"
    else:
        steps = (
            "1. 发送第一个有效请求并保持输入稳定，同时采集控制器输出。\n"
            "2. 修改请求到另一个有效值并保持输入稳定，再次采集控制器输出。"
        )
    document = detailed_document("TestCase").replace(SECTION_TEXT["steps"], steps)
    created = service.create("TestCase", "T1", document, actor="editor")
    result = service.machine_check(created["id"], actor="checker")
    assert result["status"] == "DRAFT"
    assert result["summary"]["blocking"] > 0


@pytest.mark.parametrize("kind", ["Review", "Defect"])
def test_other_types_only_require_nonempty_content_and_valid_hash(
    service: WorkProductService, kind: str
):
    nonempty = service.create(kind, kind, {"note": "Recorded evidence"}, actor="editor")
    empty = service.create(kind, f"{kind} empty", {}, actor="editor")
    assert service.machine_check(nonempty["id"], actor="checker")["status"] == (
        "MACHINE_CHECKED"
    )
    assert service.machine_check(empty["id"], actor="checker")["status"] == "DRAFT"


def test_machine_check_detects_document_hash_tampering(service: WorkProductService):
    created = service.create("Defect", "D1", {"note": "Original"}, actor="editor")
    current_path = service.store.objects_dir / f"{created['id']}.json"
    tampered = json.loads(current_path.read_text(encoding="utf-8"))
    tampered["document"] = {"note": "Changed without a revision"}
    current_path.write_text(json.dumps(tampered), encoding="utf-8")

    result = service.machine_check(created["id"], actor="checker")
    assert result["status"] == "DRAFT"
    assert any(issue["check"] == "content_hash" for issue in result["issues"])
    assert result["machine_check"]["computed_content_sha256"] != (
        result["machine_check"]["content_sha256"]
    )


def test_cannot_skip_machine_check_or_submission(service: WorkProductService):
    created = service.create(
        "Requirement", "R1", detailed_document("Requirement"), actor="editor"
    )
    with pytest.raises(InvalidTransition):
        service.submit_review(created["id"], actor="editor")
    with pytest.raises(InvalidTransition):
        service.review(created["id"], "APPROVED", actor="human", role="reviewer")

    service.machine_check(created["id"], actor="checker")
    with pytest.raises(InvalidTransition):
        service.review(created["id"], "APPROVED", actor="human", role="reviewer")
    service.submit_review(created["id"], actor="editor")
    with pytest.raises(InvalidTransition):
        service.submit_review(created["id"], actor="editor")
    with pytest.raises(ValueError):
        service.review(created["id"], "COMMENTED", actor="human", role="reviewer")


@pytest.mark.parametrize("actor", ["ai", "AI-Agent", "Agent", "ai_agent", " agent "])
@pytest.mark.parametrize("decision", ["APPROVED", "REJECTED"])
def test_ai_actor_cannot_approve_or_reject_even_with_human_role(
    service: WorkProductService, actor: str, decision: str
):
    ready = _ready(service)
    with pytest.raises(PermissionDenied):
        service.review(ready["id"], decision, actor=actor, role="reviewer")
    assert service.get(ready["id"])["status"] == "READY_FOR_REVIEW"


def test_ai_agent_role_cannot_review_with_human_actor(service: WorkProductService):
    ready = _ready(service)
    with pytest.raises(PermissionDenied):
        service.review(ready["id"], "APPROVED", actor="human", role="AI_AGENT")


@pytest.mark.parametrize("role", ["developer", "viewer", "", "REVIEWER "])
def test_review_rejects_roles_without_approval_authority(
    service: WorkProductService, role: str
):
    ready = _ready(service)
    with pytest.raises(PermissionDenied):
        service.review(ready["id"], "APPROVED", actor="human", role=role)


def test_review_signature_binds_every_review_field(service: WorkProductService):
    ready = _ready(service)
    reviewed = service.review(
        ready["id"], "APPROVED", actor="reviewer-1", role="reviewer",
        comment="signed comment",
    )
    review = reviewed["review"]
    assert set(review) == {
        "object_id", "revision", "content_sha256", "decision", "actor_id",
        "role", "comment", "signed_at", "signature",
    }
    assert verify_review_signature(review)
    mutations = {
        "object_id": "REQ-20261220-deadbeef",
        "revision": review["revision"] + 1,
        "content_sha256": "0" * 64,
        "decision": "REJECTED",
        "actor_id": "attacker",
        "role": "admin",
        "comment": "changed",
        "signed_at": "2000-01-01T00:00:00+00:00",
        "signature": "0" * 64,
    }
    for field, value in mutations.items():
        changed = dict(review)
        changed[field] = value
        assert not verify_review_signature(changed), field


def test_revise_after_approval_isolates_old_review_and_machine_check(
    service: WorkProductService,
):
    ready = _ready(service)
    approved = service.review(
        ready["id"], "APPROVED", actor="human", role="quality_manager"
    )
    old_revision_path = (
        service.store.revisions_dir / ready["id"] / f"{ready['revision']}.json"
    )
    old_bytes = old_revision_path.read_bytes()
    old_review = approved["review"]

    revised = service.revise(
        ready["id"],
        {"document": detailed_document("Requirement").replace("驾驶员", "系统操作员")},
        actor="editor",
    )

    assert revised["revision"] == approved["revision"] + 1
    assert revised["status"] == "DRAFT"
    assert revised["review"] is None
    assert revised["machine_check"] is None
    assert revised["review_history"][-1] == old_review
    assert revised["machine_check_history"][-1]["content_sha256"] == (
        approved["content_sha256"]
    )
    assert old_revision_path.read_bytes() == old_bytes
    assert verify_review_signature(old_review, service.store.load_revision(ready["id"], 1))
    assert not verify_review_signature(old_review, revised)
    with pytest.raises(InvalidTransition):
        service.submit_review(ready["id"], actor="editor")


def test_rejected_candidate_must_be_revised_and_checked_again(
    service: WorkProductService,
):
    ready = _ready(service)
    rejected = service.review(
        ready["id"], "REJECTED", actor="human", role="reviewer", comment="补充边界证据"
    )
    assert rejected["status"] == "REJECTED"
    with pytest.raises(InvalidTransition):
        service.machine_check(ready["id"], actor="checker")
    with pytest.raises(InvalidTransition):
        service.submit_review(ready["id"], actor="editor")

    revised = service.revise(
        ready["id"], {"document": detailed_document("Requirement") + "\n\n补充边界证据。"},
        actor="editor",
    )
    assert revised["status"] == "DRAFT"
    assert revised["review"] is None
    assert revised["review_history"][-1]["decision"] == "REJECTED"
    assert service.machine_check(ready["id"], actor="checker")["status"] == (
        "MACHINE_CHECKED"
    )
    service.submit_review(ready["id"], actor="editor")
    approved = service.review(
        ready["id"], "APPROVED", actor="human-2", role="admin"
    )
    assert approved["review"]["revision"] == revised["revision"]
    assert approved["review"]["content_sha256"] == revised["content_sha256"]
    assert [event["action"] for event in service.store.events(ready["id"])] == [
        "created", "machine_checked", "submitted_for_review", "rejected",
        "revised", "machine_checked", "submitted_for_review", "approved",
    ]


def test_state_actions_keep_revision_and_immutable_file_unchanged(
    service: WorkProductService,
):
    created = service.create(
        "Requirement", "R1", detailed_document("Requirement"), actor="editor"
    )
    revision_path = service.store.revisions_dir / created["id"] / "1.json"
    original_bytes = revision_path.read_bytes()

    checked = service.machine_check(created["id"], actor="checker")
    submitted = service.submit_review(created["id"], actor="editor")
    approved = service.review(created["id"], "APPROVED", actor="human", role="reviewer")

    assert {checked["revision"], submitted["revision"], approved["revision"]} == {1}
    assert revision_path.read_bytes() == original_bytes
    assert service.store.load_revision(created["id"], 1) == created
    events = service.store.events(created["id"])
    assert [event["action"] for event in events] == [
        "created", "machine_checked", "submitted_for_review", "approved",
    ]
    assert [event["actor"] for event in events] == [
        "editor", "checker", "editor", "human",
    ]
    assert all(event["revision"] == 1 for event in events)


def test_machine_report_bound_to_other_hash_cannot_be_submitted(
    service: WorkProductService,
):
    created = service.create(
        "Requirement", "R1", detailed_document("Requirement"), actor="editor"
    )
    service.machine_check(created["id"], actor="checker")
    current_path = service.store.objects_dir / f"{created['id']}.json"
    stale = json.loads(current_path.read_text(encoding="utf-8"))
    stale["machine_check"]["content_sha256"] = "0" * 64
    current_path.write_text(json.dumps(stale), encoding="utf-8")

    with pytest.raises(InvalidTransition):
        service.submit_review(created["id"], actor="editor")
    assert service.get(created["id"])["status"] == "MACHINE_CHECKED"
    assert "submitted_for_review" not in [
        event["action"] for event in service.store.events(created["id"])
    ]


def test_restart_preserves_state_review_reports_and_events(
    service: WorkProductService, tmp_path: Path
):
    ready = _ready(service)
    approved = service.review(ready["id"], "APPROVED", actor="human", role="reviewer")

    reopened = WorkProductService(WorkProductStore(tmp_path))
    loaded = reopened.get(ready["id"])
    assert loaded == approved
    assert loaded["status"] == "APPROVED"
    assert loaded["machine_check"]["content_sha256"] == loaded["content_sha256"]
    assert verify_review_signature(loaded["review"], loaded)
    assert reopened.trace(ready["id"])["object"] == loaded
    assert [event["action"] for event in reopened.store.events(ready["id"])] == [
        "created", "machine_checked", "submitted_for_review", "approved",
    ]


@pytest.mark.parametrize(
    "source_type,target_type,relation",
    [
        ("DesignItem", "Requirement", "derived_from"),
        ("DesignItem", "Requirement", "satisfies"),
        ("Requirement", "Requirement", "derived_from"),
        ("CodeChange", "DesignItem", "implements"),
        ("TestCase", "Requirement", "verifies"),
        ("TestCase", "DesignItem", "verifies"),
        ("TestRun", "TestCase", "executes"),
        ("Defect", "CodeChange", "caused_by"),
    ],
)
def test_every_legal_link_records_versions_and_supports_reverse_trace(
    service: WorkProductService, source_type: str, target_type: str, relation: str
):
    source = service.create(source_type, "source", {"detail": "source"}, actor="editor")
    target = service.create(target_type, "target", {"detail": "target"}, actor="editor")

    linked = service.link(source["id"], target["id"], relation, actor="editor")

    assert linked["revision"] == source["revision"] + 1
    assert linked["status"] == "DRAFT"
    edge = linked["links"][0]
    assert edge == {
        "target_id": target["id"],
        "target_revision": target["revision"],
        "target_content_sha256": target["content_sha256"],
        "relation": relation,
    }
    outgoing = service.trace(source["id"])["outgoing"][0]
    incoming = service.trace(target["id"])["incoming"][0]
    assert outgoing == incoming
    assert outgoing["source"] == source["id"]
    assert outgoing["target"] == target["id"]
    assert outgoing["source_revision"] == linked["revision"]
    assert outgoing["source_content_sha256"] == linked["content_sha256"]
    assert outgoing["target_revision"] == target["revision"]
    assert outgoing["target_content_sha256"] == target["content_sha256"]
    assert service.store.events(source["id"])[-1]["action"] == "linked"
    assert service.store.events(source["id"])[-1]["revision"] == linked["revision"]


def test_trace_walks_requirement_design_code_and_test_case_run(
    service: WorkProductService,
):
    requirement = service.create("Requirement", "R", {"detail": "r"}, actor="editor")
    design = service.create("DesignItem", "D", {"detail": "d"}, actor="editor")
    code = service.create("CodeChange", "C", {"detail": "c"}, actor="editor")
    case = service.create("TestCase", "T", {"detail": "t"}, actor="editor")
    run = service.create("TestRun", "TR", {"detail": "tr"}, actor="editor")
    service.link(design["id"], requirement["id"], "derived_from", actor="editor")
    service.link(code["id"], design["id"], "implements", actor="editor")
    service.link(case["id"], requirement["id"], "verifies", actor="editor")
    service.link(run["id"], case["id"], "executes", actor="editor")

    assert service.trace(requirement["id"])["incoming"][0]["source"] == design["id"]
    design_trace = service.trace(design["id"])
    assert design_trace["outgoing"][0]["target"] == requirement["id"]
    assert design_trace["incoming"][0]["source"] == code["id"]
    case_trace = service.trace(case["id"])
    assert case_trace["incoming"][0]["source"] == run["id"]
    assert case_trace["incoming"][0]["source_revision"] == 2
    assert case_trace["incoming"][0]["target_revision"] == case_trace["object"]["revision"]
    assert case_trace["incoming"][0]["target_revision"] == 2


def test_link_rejects_self_unknown_duplicate_and_unknown_relation(
    service: WorkProductService,
):
    design = service.create("DesignItem", "D", {"detail": "d"}, actor="editor")
    requirement = service.create("Requirement", "R", {"detail": "r"}, actor="editor")
    with pytest.raises(ValueError, match="self"):
        service.link(design["id"], design["id"], "derived_from", actor="editor")
    with pytest.raises(FileNotFoundError):
        service.link(
            design["id"], "REQ-20261220-deadbeef", "derived_from", actor="editor"
        )
    with pytest.raises(ValueError, match="relation"):
        service.link(design["id"], requirement["id"], "depends_on", actor="editor")
    assert service.get(design["id"])["revision"] == 1

    service.link(design["id"], requirement["id"], "derived_from", actor="editor")
    with pytest.raises(ValueError, match="duplicate"):
        service.link(design["id"], requirement["id"], "derived_from", actor="editor")
    assert service.get(design["id"])["revision"] == 2
    assert len(service.get(design["id"])["links"]) == 1
    assert [event["action"] for event in service.store.events(design["id"])] == [
        "created", "linked",
    ]


@pytest.mark.parametrize(
    "source_type,target_type,relation",
    [
        ("Requirement", "DesignItem", "satisfies"),
        ("CodeChange", "Requirement", "implements"),
        ("TestRun", "Requirement", "executes"),
        ("Defect", "TestCase", "caused_by"),
        ("DesignItem", "Requirement", "implements"),
    ],
)
def test_link_rejects_illegal_type_chains_without_adding_revision(
    service: WorkProductService, source_type: str, target_type: str, relation: str
):
    source = service.create(source_type, "source", {"detail": "s"}, actor="editor")
    target = service.create(target_type, "target", {"detail": "t"}, actor="editor")
    with pytest.raises(ValueError):
        service.link(source["id"], target["id"], relation, actor="editor")
    assert service.get(source["id"])["revision"] == 1
    assert [event["action"] for event in service.store.events(source["id"])] == [
        "created"
    ]


@pytest.mark.parametrize("problem", ["missing", "duplicate", "self", "illegal"])
def test_machine_check_blocks_broken_or_illegal_existing_links(
    service: WorkProductService, problem: str
):
    source_type = "Requirement" if problem == "illegal" else "DesignItem"
    target_type = "DesignItem" if problem == "illegal" else "Requirement"
    relation = "satisfies" if problem == "illegal" else "derived_from"
    source = service.create(
        source_type, "source", detailed_document(source_type), actor="editor"
    )
    target = service.create(
        target_type, "target", detailed_document(target_type), actor="editor"
    )
    target_id = target["id"]
    target_revision = target["revision"]
    target_hash = target["content_sha256"]
    if problem == "missing":
        target_id = "REQ-20261220-deadbeef"
        target_hash = "0" * 64
    elif problem == "self":
        target_id = source["id"]
        target_hash = source["content_sha256"]
    edge = {
        "target_id": target_id,
        "target_revision": target_revision,
        "target_content_sha256": target_hash,
        "relation": relation,
    }
    links = [edge, copy.deepcopy(edge)] if problem == "duplicate" else [edge]
    service.store.revise(source["id"], {"links": links}, actor="editor")

    result = service.machine_check(source["id"], actor="checker")
    assert result["status"] == "DRAFT"
    assert any(issue["check"].startswith("link") for issue in result["issues"])


def test_linking_approved_object_creates_new_draft_and_clears_current_approval(
    service: WorkProductService,
):
    target = service.create(
        "Requirement", "R", detailed_document("Requirement"), actor="editor"
    )
    ready = _ready(service, "DesignItem")
    approved = service.review(ready["id"], "APPROVED", actor="human", role="reviewer")

    linked = service.link(
        approved["id"], target["id"], "satisfies", actor="editor"
    )
    assert linked["revision"] == 2
    assert linked["status"] == "DRAFT"
    assert linked["review"] is None
    assert linked["machine_check"] is None
    assert linked["review_history"][-1]["revision"] == 1
    with pytest.raises(InvalidTransition):
        service.submit_review(approved["id"], actor="editor")


@pytest.mark.parametrize(
    "actor",
    [
        "ai-agent:writer",
        "ai_agent:writer",
        "AI-Agent/Writer",
        "agent:reviewer",
        "agent/worker",
    ],
)
def test_namespaced_ai_actor_cannot_review(
    service: WorkProductService, actor: str
):
    ready = _ready(service)
    with pytest.raises(PermissionDenied):
        service.review(ready["id"], "APPROVED", actor=actor, role="reviewer")
    assert service.get(ready["id"])["status"] == "READY_FOR_REVIEW"


@pytest.mark.parametrize("actor", ["Agent Smith", "Aiden Agent", "Agency Reviewer"])
def test_ordinary_human_actor_names_can_review(
    service: WorkProductService, actor: str
):
    ready = _ready(service)
    reviewed = service.review(ready["id"], "APPROVED", actor=actor, role="reviewer")
    assert reviewed["status"] == "APPROVED"
    assert reviewed["review"]["actor_id"] == actor


@pytest.mark.parametrize("operation", ["machine_check", "submit_review", "review"])
def test_metadata_action_cannot_overwrite_a_concurrent_new_revision(
    service: WorkProductService, monkeypatch: pytest.MonkeyPatch, operation: str
):
    created = service.create(
        "Requirement", "R1", detailed_document("Requirement"), actor="editor"
    )
    if operation in {"submit_review", "review"}:
        service.machine_check(created["id"], actor="checker")
    if operation == "review":
        service.submit_review(created["id"], actor="editor")

    entered = threading.Event()
    release = threading.Event()
    original_update = service.store.update_metadata

    def paused_update(*args, **kwargs):
        entered.set()
        assert release.wait(timeout=5)
        return original_update(*args, **kwargs)

    monkeypatch.setattr(service.store, "update_metadata", paused_update)
    errors = []

    def run_operation():
        try:
            if operation == "machine_check":
                service.machine_check(created["id"], actor="checker")
            elif operation == "submit_review":
                service.submit_review(created["id"], actor="editor")
            else:
                service.review(
                    created["id"], "APPROVED", actor="human", role="reviewer"
                )
        except Exception as exc:  # noqa: BLE001 - capture thread result for assertion
            errors.append(exc)

    thread = threading.Thread(target=run_operation)
    thread.start()
    assert entered.wait(timeout=5)
    try:
        revised = service.revise(
            created["id"],
            {"document": detailed_document("Requirement") + "\n\n修订后的补充说明。"},
            actor="editor",
        )
    finally:
        release.set()
    thread.join(timeout=5)

    assert not thread.is_alive()
    assert len(errors) == 1
    assert isinstance(errors[0], ValueError)
    current = service.get(created["id"])
    assert current == revised
    assert current["revision"] == 2
    assert current["status"] == "DRAFT"
    assert current["review"] is None
    assert current["machine_check"] is None
    assert service.store.events(created["id"])[-1]["action"] == "revised"
    assert service.store.events(created["id"])[-1]["revision"] == 2


def test_double_review_has_exactly_one_winner(
    service: WorkProductService, monkeypatch: pytest.MonkeyPatch
):
    ready = _ready(service)
    barrier = threading.Barrier(2)
    original_update = service.store.update_metadata

    def synchronized_update(*args, **kwargs):
        barrier.wait(timeout=5)
        return original_update(*args, **kwargs)

    monkeypatch.setattr(service.store, "update_metadata", synchronized_update)
    results = []
    errors = []

    def approve(actor):
        try:
            results.append(
                service.review(
                    ready["id"], "APPROVED", actor=actor, role="reviewer"
                )
            )
        except Exception as exc:  # noqa: BLE001 - capture thread result for assertion
            errors.append(exc)

    threads = [threading.Thread(target=approve, args=(actor,)) for actor in ("h1", "h2")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert all(not thread.is_alive() for thread in threads)
    assert len(results) == 1
    assert len(errors) == 1
    assert isinstance(errors[0], ValueError)
    assert service.get(ready["id"])["status"] == "APPROVED"
    actions = [event["action"] for event in service.store.events(ready["id"])]
    assert actions.count("approved") == 1


def test_concurrent_service_revises_do_not_overwrite_each_other(
    service: WorkProductService, monkeypatch: pytest.MonkeyPatch
):
    created = service.create(
        "Requirement", "R1", detailed_document("Requirement"), actor="editor"
    )
    barrier = threading.Barrier(2)
    original_revise = service._revise_with_propagation

    def synchronized_revise(*args, **kwargs):
        barrier.wait(timeout=5)
        return original_revise(*args, **kwargs)

    monkeypatch.setattr(service, "_revise_with_propagation", synchronized_revise)
    results = []
    errors = []

    def revise_title(title):
        try:
            results.append(service.revise(created["id"], {"title": title}, actor=title))
        except Exception as exc:  # noqa: BLE001 - capture thread result for assertion
            errors.append(exc)

    threads = [threading.Thread(target=revise_title, args=(title,)) for title in ("v2a", "v2b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert len(results) == 1
    assert len(errors) == 1
    assert isinstance(errors[0], ValueError)
    assert service.get(created["id"])["revision"] == 2
    assert [event["action"] for event in service.store.events(created["id"])] == [
        "created", "revised",
    ]


def test_link_and_revise_have_exactly_one_revision_winner(
    service: WorkProductService, monkeypatch: pytest.MonkeyPatch
):
    source = service.create("DesignItem", "D1", {"detail": "source"}, actor="editor")
    target = service.create("Requirement", "R1", {"detail": "target"}, actor="editor")
    barrier = threading.Barrier(2)
    original_revise = service._revise_with_propagation

    def synchronized_revise(*args, **kwargs):
        barrier.wait(timeout=5)
        return original_revise(*args, **kwargs)

    monkeypatch.setattr(service, "_revise_with_propagation", synchronized_revise)
    results = []
    errors = []

    def run_link():
        try:
            results.append(
                service.link(source["id"], target["id"], "derived_from", actor="editor")
            )
        except Exception as exc:  # noqa: BLE001 - capture thread result for assertion
            errors.append(exc)

    def run_revise():
        try:
            results.append(service.revise(source["id"], {"title": "D2"}, actor="editor"))
        except Exception as exc:  # noqa: BLE001 - capture thread result for assertion
            errors.append(exc)

    threads = [threading.Thread(target=run_link), threading.Thread(target=run_revise)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert len(results) == 1
    assert len(errors) == 1
    assert isinstance(errors[0], ValueError)
    current = service.get(source["id"])
    assert current["revision"] == 2
    actions = [event["action"] for event in service.store.events(source["id"])]
    assert actions[0] == "created"
    assert len(actions) == 2
    assert actions[1] in {"linked", "revised"}


@pytest.mark.parametrize(
    "expected_body,valid",
    [
        ("", False),
        ("。。。", False),
        ("过短", False),
        ("控制器应在五十毫秒内输出正确限制状态并记录对应诊断原因。", True),
    ],
)
def test_markdown_step_expectation_requires_actual_content(
    service: WorkProductService, expected_body: str, valid: bool
):
    document = detailed_document("TestCase").replace(
        "五十毫秒内目标扭矩稳定为一百牛米，原因码表示电池边界限制。",
        expected_body,
    ).replace(
        "目标扭矩等于八十牛米，误差不超过一牛米且不出现限制原因。",
        expected_body,
    ) + (
        "\n\n测试执行前后均需核对控制器标定版本、采集通道配置和时间同步状态，"
        "并将每一步的输入、输出、限制原因及原始日志文件一并保存，确保复查人员"
        "能够依据相同环境重复执行并独立判断结果是否满足要求。"
    )
    created = service.create("TestCase", "T1", document, actor="editor")

    result = service.machine_check(created["id"], actor="checker")

    assert result["status"] == ("MACHINE_CHECKED" if valid else "DRAFT")
    if not valid:
        assert any(issue["check"] == "test_step_expected" for issue in result["issues"])


@pytest.mark.parametrize(
    "filler,repetitions",
    [
        ("待补充", 25),
        ("1234567890", 25),
        ("TODO TBD placeholder lorem ipsum N/A ", 12),
    ],
)
def test_placeholder_and_numeric_filler_cannot_pass_detail_checks(
    service: WorkProductService, filler: str, repetitions: int
):
    document = "\n\n".join(
        f"## {heading}\n{filler * repetitions}"
        for heading in ("变更说明", "实现细节", "验证考虑")
    )
    created = service.create("CodeChange", "C1", document, actor="editor")

    result = service.machine_check(created["id"], actor="checker")

    assert result["status"] == "DRAFT"
    assert result["summary"]["blocking"] > 0


def test_normal_numeric_acceptance_criteria_still_pass(
    service: WorkProductService,
):
    criteria = (
        "## 验收标准\n"
        "1. 请求120牛米且上限100牛米时，系统应在50毫秒内输出100牛米并记录正确原因码。\n"
        "2. 请求80牛米且上限100牛米时，系统应输出80牛米，误差不得超过1牛米。"
    )
    document = detailed_document("Requirement").split("## 验收标准", 1)[0] + criteria
    created = service.create("Requirement", "R1", document, actor="editor")

    result = service.machine_check(created["id"], actor="checker")

    assert result["status"] == "MACHINE_CHECKED"
    assert result["summary"]["blocking"] == 0


def test_revise_accepts_valid_versioned_links(service: WorkProductService):
    source = service.create("DesignItem", "D1", {"detail": "source"}, actor="editor")
    target = service.create("Requirement", "R1", {"detail": "target"}, actor="editor")
    edge = {
        "target_id": target["id"],
        "target_revision": target["revision"],
        "target_content_sha256": target["content_sha256"],
        "relation": "satisfies",
    }

    revised = service.revise(source["id"], {"links": [edge]}, actor="editor")

    assert revised["revision"] == 2
    assert revised["status"] == "DRAFT"
    assert revised["links"] == [edge]
    assert service.store.events(source["id"])[-1]["action"] == "revised"


@pytest.mark.parametrize(
    "problem",
    ["self", "missing", "duplicate", "illegal", "revision", "sha", "relation"],
)
def test_revise_rejects_invalid_links_before_creating_revision(
    service: WorkProductService, problem: str
):
    source = service.create("DesignItem", "D1", {"detail": "source"}, actor="editor")
    target = service.create("Requirement", "R1", {"detail": "target"}, actor="editor")
    edge = {
        "target_id": target["id"],
        "target_revision": target["revision"],
        "target_content_sha256": target["content_sha256"],
        "relation": "derived_from",
    }
    if problem == "self":
        edge.update(
            target_id=source["id"], target_content_sha256=source["content_sha256"]
        )
    elif problem == "missing":
        edge.update(target_id="REQ-20261220-deadbeef", target_content_sha256="0" * 64)
    elif problem == "illegal":
        edge["relation"] = "implements"
    elif problem == "revision":
        edge["target_revision"] = 2
    elif problem == "sha":
        edge["target_content_sha256"] = "0" * 64
    elif problem == "relation":
        edge["relation"] = "depends_on"
    links = [edge, copy.deepcopy(edge)] if problem == "duplicate" else [edge]

    with pytest.raises(ValueError):
        service.revise(source["id"], {"links": links}, actor="editor")

    assert service.get(source["id"]) == source
    assert [event["action"] for event in service.store.events(source["id"])] == [
        "created"
    ]


def test_review_signature_verification_recomputes_target_document_hash(
    service: WorkProductService,
):
    ready = _ready(service)
    approved = service.review(
        ready["id"], "APPROVED", actor="human", role="reviewer"
    )
    tampered = copy.deepcopy(approved)
    tampered["document"] += "\n\n批准后被替换的内容。"
    assert tampered["content_sha256"] == approved["content_sha256"]
    assert approved["review"]["content_sha256"] == tampered["content_sha256"]

    assert verify_review_signature(approved["review"], approved)
    assert not verify_review_signature(approved["review"], tampered)


@pytest.mark.parametrize("initially_checked", [False, True])
def test_same_state_concurrent_machine_checks_have_one_history_winner(
    service: WorkProductService,
    monkeypatch: pytest.MonkeyPatch,
    initially_checked: bool,
):
    document = (
        detailed_document("Requirement") if initially_checked else "摘要"
    )
    created = service.create("Requirement", "R1", document, actor="editor")
    if initially_checked:
        service.machine_check(created["id"], actor="setup-checker")

    barrier = threading.Barrier(2)
    original_update = service.store.update_metadata

    def synchronized_update(*args, **kwargs):
        barrier.wait(timeout=5)
        return original_update(*args, **kwargs)

    monkeypatch.setattr(service.store, "update_metadata", synchronized_update)
    results = []
    errors = []

    def check(actor):
        try:
            results.append(service.machine_check(created["id"], actor=actor))
        except Exception as exc:  # noqa: BLE001 - capture thread result for assertion
            errors.append(exc)

    threads = [
        threading.Thread(target=check, args=(actor,)) for actor in ("checker-a", "checker-b")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert all(not thread.is_alive() for thread in threads)
    assert len(results) == 1
    assert len(errors) == 1
    assert isinstance(errors[0], ValueError)
    assert "history conflict" in str(errors[0])
    current = service.get(created["id"])
    expected_reports = 2 if initially_checked else 1
    assert len(current["machine_check_history"]) == expected_reports
    assert len(current["history"]) == expected_reports + 1
    actions = [event["action"] for event in service.store.events(created["id"])]
    expected_action = "machine_checked" if initially_checked else "machine_check_failed"
    assert actions == ["created", *([expected_action] * expected_reports)]
    assert current["status"] == ("MACHINE_CHECKED" if initially_checked else "DRAFT")


@pytest.mark.parametrize("actor", [None, "", "   ", 123, []])
def test_review_requires_a_nonempty_string_actor(
    service: WorkProductService, actor
):
    ready = _ready(service)
    original_events = service.store.events(ready["id"])

    with pytest.raises(PermissionDenied):
        service.review(ready["id"], "APPROVED", actor=actor, role="reviewer")

    assert service.get(ready["id"]) == ready
    assert service.store.events(ready["id"]) == original_events


@pytest.mark.parametrize("actor", ["bot", "Bot", "BOT"])
@pytest.mark.parametrize("decision", ["APPROVED", "REJECTED"])
def test_exact_bot_actor_cannot_approve_or_reject(
    service: WorkProductService, actor: str, decision: str
):
    ready = _ready(service)
    original_events = service.store.events(ready["id"])

    with pytest.raises(PermissionDenied):
        service.review(ready["id"], decision, actor=actor, role="reviewer")

    assert service.get(ready["id"]) == ready
    assert service.store.events(ready["id"]) == original_events


@pytest.mark.parametrize("form", ["dict", "markdown"])
@pytest.mark.parametrize("with_action", [False, True])
def test_test_steps_require_actions_independent_of_expected_results(
    service: WorkProductService, form: str, with_action: bool
):
    if form == "dict":
        document = detailed_dict_document("TestCase")
        if not with_action:
            document["test_steps"] = [
                {
                    "expected": "控制器应在五十毫秒内输出正确限制状态并记录对应诊断原因。"
                },
                {
                    "expected": "控制器应在请求低于边界时输出请求值并清除既有限制状态。"
                },
            ]
    else:
        document = detailed_document("TestCase")
        if not with_action:
            steps = (
                "1. 预期：控制器应在五十毫秒内输出正确限制状态并记录对应诊断原因。\n"
                "2. 预期：控制器应在请求低于边界时输出请求值并清除既有限制状态。"
            )
            document = document.replace(SECTION_TEXT["steps"], steps)
    supplement = (
        "测试执行还需核对标定版本、采集通道和时间同步状态，逐步保存输入、输出及"
        "原始日志，确保复查人员能够在相同环境下独立重复执行并核对限制原因。"
    )
    if form == "dict":
        document["traceability"] += supplement
    else:
        document += "\n\n" + supplement
    created = service.create("TestCase", "T1", document, actor="editor")

    result = service.machine_check(created["id"], actor="checker")

    assert result["status"] == ("MACHINE_CHECKED" if with_action else "DRAFT")
    if not with_action:
        assert any(issue["check"] == "test_step_actions" for issue in result["issues"])


@pytest.mark.parametrize("signature", ["é" * 64, "g" * 64, "a" * 63, "a" * 65])
def test_review_signature_rejects_invalid_hex_format_without_raising(
    service: WorkProductService, signature: str
):
    ready = _ready(service)
    approved = service.review(
        ready["id"], "APPROVED", actor="human", role="reviewer"
    )
    invalid = dict(approved["review"], signature=signature)

    assert not verify_review_signature(invalid, approved)


@pytest.mark.parametrize("relation", [[], {}])
@pytest.mark.parametrize("method", ["link", "revise"])
def test_nonstring_relation_is_value_error_without_revision_or_event(
    service: WorkProductService, relation, method: str
):
    source = service.create("DesignItem", "D1", {"detail": "source"}, actor="editor")
    target = service.create("Requirement", "R1", {"detail": "target"}, actor="editor")
    original_events = service.store.events(source["id"])

    with pytest.raises(ValueError):
        if method == "link":
            service.link(source["id"], target["id"], relation, actor="editor")
        else:
            service.revise(
                source["id"],
                {"links": [{
                    "target_id": target["id"],
                    "target_revision": target["revision"],
                    "target_content_sha256": target["content_sha256"],
                    "relation": relation,
                }]},
                actor="editor",
            )

    assert service.get(source["id"]) == source
    assert service.store.events(source["id"]) == original_events


@pytest.mark.parametrize("role", [None, [], 123, {}])
def test_nonstring_review_role_is_permission_denied_without_events(
    service: WorkProductService, role
):
    ready = _ready(service)
    original_events = service.store.events(ready["id"])

    with pytest.raises(PermissionDenied):
        service.review(ready["id"], "APPROVED", actor="human", role=role)

    assert service.get(ready["id"]) == ready
    assert service.store.events(ready["id"]) == original_events
