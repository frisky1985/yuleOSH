"""Detailed AI candidates with provenance and no model-failure fallback."""

from __future__ import annotations

import hashlib

import pytest

from yuleosh.desktop import workspace
from yuleosh.evidence.workproduct_ai import AIGenerationError, WorkProductAI
from yuleosh.evidence.workproduct_service import DETAILED_KINDS
from yuleosh.evidence.workproduct_store import RevisionConflict
from yuleosh.llm.providers.base import LLMResponse


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path / "workspace"))
    return workspace.create_project("AI candidates")["id"]


def rich(kind):
    headings = {
        "Requirement": ["背景与目标", "范围", "功能需求", "接口与数据", "异常与边界", "验收标准", "追溯与依赖"],
        "DesignItem": ["设计目标", "上下文", "架构设计", "接口设计", "数据设计", "异常与边界", "验证方案", "追溯与依赖"],
        "CodeChange": ["变更目标", "影响范围", "实现说明", "接口变化", "异常与边界", "验证方案", "回滚方案", "追溯与依赖"],
        "TestCase": ["测试目标", "前置条件", "测试数据", "测试步骤", "预期结果", "异常与边界", "追溯与依赖"],
    }[kind]
    paragraph = (
        "AI 生成的详细候选内容逐条说明输入、处理、输出、约束、接口、异常和验收证据，"
        "所有结论仍需项目人员结合真实上下文检查，不能将候选文本视为执行结果或合规批准。"
    ) * 10
    text = "\n\n".join(f"## {heading}\n\n{paragraph}" for heading in headings)
    if kind == "TestCase":
        text += (
            "\n\n1. 步骤一\n动作：输入合法报文。\n预期：返回 ACK，预期校验可记录 PASS 字样。"
            "\n2. 步骤二\n动作：输入非法报文。\n预期：拒绝并记录错误码。"
            "\n3. 步骤三\n动作：断开并恢复通信。\n预期：先降级再恢复同步。"
        )
    return text


class FakeClient:
    output = ""
    error = None
    callback = None
    prompt = None
    system_prompt = None
    config = None

    @classmethod
    async def call(cls, prompt, system_prompt=None, task_type=None, config=None):
        cls.prompt = prompt
        cls.system_prompt = system_prompt
        cls.config = config
        if cls.callback:
            cls.callback()
        return LLMResponse(
            content=cls.output, model="detailed-model-x", provider="test-provider",
            token_usage={"prompt": 321, "completion": 654, "total": 975},
            cost=0.125, duration_s=1.5, error=cls.error,
        )


@pytest.fixture(autouse=True)
def reset_fake():
    FakeClient.output = ""
    FakeClient.error = None
    FakeClient.callback = None
    FakeClient.prompt = None
    FakeClient.system_prompt = None
    FakeClient.config = None


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(DETAILED_KINDS))
async def test_generates_detailed_candidate_with_complete_provenance(project, kind):
    FakeClient.output = rich(kind)
    ai = WorkProductAI(project, client=FakeClient)

    candidate = await ai.generate(kind, f"{kind} 候选", "项目上下文与真实约束", actor="developer")

    assert candidate["status"] == "MACHINE_CHECKED"
    assert candidate["content"] == FakeClient.output
    assert candidate["review_decision"] is None
    provenance = candidate["ai_provenance"]
    assert provenance["provider"] == "test-provider"
    assert provenance["model"] == "detailed-model-x"
    assert provenance["prompt_sha256"] == hashlib.sha256(FakeClient.prompt.encode()).hexdigest()
    assert provenance["output_sha256"] == hashlib.sha256(FakeClient.output.encode()).hexdigest()
    assert provenance["candidate_content_sha256"] == candidate["content_sha256"]
    assert provenance["token_usage"]["total"] == 975
    assert provenance["cost"] == 0.125
    assert provenance["human_approval_required"] is True
    assert "项目上下文与真实约束" in FakeClient.prompt
    assert FakeClient.config.fallback_enabled is False


@pytest.mark.asyncio
async def test_generate_new_revision_preserves_old_immutable_content(project):
    ai = WorkProductAI(project, client=FakeClient)
    original = ai.service.create("Requirement", "既有需求", "旧正文", object_id="REQ-AI-REV")
    FakeClient.output = rich("Requirement")

    candidate = await ai.generate(
        "Requirement", "既有需求", "新上下文", actor="developer",
        object_id=original["id"], expected_revision=original["revision"],
    )

    assert candidate["id"] == original["id"]
    assert candidate["revision"] > original["revision"]
    assert candidate["content"] == FakeClient.output
    assert ai.service.store.get(original["id"], revision=1)["content"] == "旧正文"
    assert candidate["ai_provenance"]["generated_by"] == "developer"


@pytest.mark.asyncio
async def test_short_or_placeholder_model_output_is_rejected_without_fallback(project):
    FakeClient.output = "## 背景与目标\n\n待补充"
    ai = WorkProductAI(project, client=FakeClient)

    with pytest.raises(AIGenerationError) as error:
        await ai.generate("Requirement", "短候选", "上下文")
    assert "CONTENT_TOO_SHORT" in str(error.value)
    assert "PLACEHOLDER_CONTENT" in str(error.value)
    assert ai.service.list() == []


@pytest.mark.asyncio
async def test_model_failure_does_not_create_canned_document(project):
    FakeClient.output = ""
    FakeClient.error = "provider unavailable"
    ai = WorkProductAI(project, client=FakeClient)

    with pytest.raises(AIGenerationError, match="provider unavailable"):
        await ai.generate("DesignItem", "失败候选", "上下文")
    assert ai.service.list() == []


@pytest.mark.asyncio
async def test_forged_approval_is_rejected_but_expected_pass_is_not_removed(project):
    ai = WorkProductAI(project, client=FakeClient)
    FakeClient.output = rich("TestCase") + "\n\n本测试已由 AI 批准。"

    with pytest.raises(AIGenerationError, match="FORGED_APPROVAL_CLAIM"):
        await ai.generate("TestCase", "伪造批准", "上下文")
    assert ai.service.list() == []

    FakeClient.output = rich("TestCase")
    candidate = await ai.generate("TestCase", "合法预期", "上下文")
    assert "预期校验可记录 PASS 字样" in candidate["content"]


@pytest.mark.asyncio
async def test_stale_expected_revision_cannot_be_overwritten_after_model_returns(project):
    ai = WorkProductAI(project, client=FakeClient)
    original = ai.service.create("Requirement", "并发候选", "旧正文", object_id="REQ-AI-CAS")
    FakeClient.output = rich("Requirement")

    def concurrent_edit():
        ai.service.revise(original["id"], original["revision"], content="人类同时编辑的新正文")

    FakeClient.callback = concurrent_edit
    with pytest.raises(RevisionConflict):
        await ai.generate(
            "Requirement", "并发候选", "上下文", object_id=original["id"],
            expected_revision=original["revision"],
        )
    assert ai.service.store.get(original["id"])["content"] == "人类同时编辑的新正文"
