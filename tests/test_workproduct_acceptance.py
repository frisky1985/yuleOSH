"""PRD-facing acceptance gaps beyond the implementation's unit fixtures."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import zipfile
from types import SimpleNamespace

import pytest

from yuleosh.evidence.workproduct_ai import AIGenerationError, WorkProductAI
from yuleosh.evidence.workproduct_service import WorkProductService


HEADINGS = {
    "Requirement": ("需求背景", "功能需求", "接口与约束", "验收标准", "风险与假设"),
    "DesignItem": ("设计背景", "架构与组件", "接口设计", "数据与控制流", "验证与追踪"),
    "CodeChange": ("变更背景", "实现说明", "接口与兼容性", "验证方案", "风险与回滚"),
    "TestCase": ("测试目标", "前置条件", "测试数据", "测试步骤", "预期结果", "异常与边界"),
}


def document(kind="Requirement"):
    text = "\n\n".join(
        f"## {heading}\n\n" + "详细的输入、处理、输出、接口、异常、责任和人工验收证据。" * 18
        for heading in HEADINGS[kind]
    )
    if kind == "TestCase":
        text += (
            "\n\n1. 步骤一\n动作：输入合法报文。\n预期：返回 ACK，预期判定可描述为 PASS。"
            "\n2. 步骤二\n动作：输入非法报文。\n预期：拒绝并记录错误码。"
            "\n3. 步骤三\n动作：恢复通信。\n预期：重新同步且保存日志。"
        )
    return text


def actor(role="reviewer", uid="human-1"):
    return {"user_id": uid, "email": f"{uid}@example.test", "role": role, "attributable": True}


def test_markdown_test_case_is_a_detailed_document_with_steps(tmp_path):
    service = WorkProductService(tmp_path)
    case = service.create("TestCase", {"title": "Markdown 用例", "content": document("TestCase")}, actor=actor("developer"))

    checked = service.machine_check(case["id"], case["revision"], actor=actor("developer"))

    assert checked["status"] == "MACHINE_CHECKED"
    assert checked["machine_check"]["ok"] is True


def test_ai_supports_test_case_but_never_auto_approves_or_replaces_human_review(tmp_path):
    class Client:
        @classmethod
        async def call(cls, **kwargs):
            return SimpleNamespace(
                content=document("TestCase"), provider="test", model="detailed-model",
                token_usage={"total": 100}, cost=0.1, duration_s=0.2, error=None,
            )

    service = WorkProductService(tmp_path)
    candidate = asyncio.run(WorkProductAI(service, Client).generate(
        "TestCase", {"title": "AI 测试候选", "context": "真实通信约束"}, actor=actor("developer"),
    ))
    assert candidate["status"] == "DRAFT"
    assert candidate["reviews"] == []
    assert candidate["metadata"]["ai_provenance"]["human_approval_required"] is True

    with pytest.raises(AIGenerationError):
        asyncio.run(WorkProductAI(service, Client).generate(
            "Review", {"title": "AI 不得替代人类评审", "context": "x"}, actor=actor(),
        ))


def test_real_run_and_defect_have_versioned_bidirectional_source_links(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path))
    project = tmp_path / "p"
    project.mkdir()
    (project / "project.json").write_text(json.dumps({"id": "p", "name": "P"}), encoding="utf-8")
    service = WorkProductService(project, project_id="p")
    case = service.create("TestCase", {"title": "T", "content": document("TestCase")}, actor=actor("developer"))

    run = service.execute_test(case["id"], [sys.executable, "-c", "print('ok')"], actor=actor("developer"))

    case_trace = service.trace(case["id"])["links"]
    run_trace = service.trace(run["id"])["links"]
    assert any(link.get("target_id") == run["id"] and link["valid"] for link in case_trace)
    assert any(link.get("source_id") == case["id"] and link["valid"] for link in run_trace)

    defect = service.create_defect({
        "source_id": run["id"], "title": "边界缺陷", "description": "异常路径未记录", "severity": "high",
    }, actor=actor("developer"))
    assert defect["metadata"]["source_id"] == run["id"]
    assert any(link.get("target_id") == defect["id"] for link in service.trace(run["id"])["links"])


def test_editing_approved_or_baselined_item_is_stale_and_can_be_rechecked(tmp_path):
    service = WorkProductService(tmp_path)
    req = service.create("Requirement", {"title": "R", "content": document()}, actor=actor("developer"))
    service.machine_check(req["id"], 1, actor=actor("developer"))
    service.submit(req["id"], 1, actor=actor("developer"))
    service.review(req["id"], 1, "APPROVED", "人工确认", actor=actor())

    changed = service.update(req["id"], {"content": document() + "\n\n新增验收约束。"}, 1, actor=actor("developer"))
    assert changed["status"] == "STALE"
    categories = {item["category"] for item in service.exception_queue()["items"]}
    assert "STALE" in categories and "CHECK_FAILED" in categories
    checked = service.machine_check(req["id"], changed["revision"], actor=actor("developer"))
    assert checked["status"] == "MACHINE_CHECKED"
