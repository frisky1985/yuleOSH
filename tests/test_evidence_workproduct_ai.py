#!/usr/bin/env python3

# @tests src/yuleosh/evidence/workproduct_ai.py
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Tests for detailed, traceable AI work-product candidate generation."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from yuleosh.evidence import workproduct_ai
from yuleosh.evidence.workproduct_ai import CandidateGenerationError, generate_candidate
from yuleosh.evidence.workproduct_service import PermissionDenied, WorkProductService
from yuleosh.evidence.workproduct_store import WorkProductStore


APPENDIX = (
    "候选编制时逐项核对了输入上下文中的标识、接口约束和验证目标，正文中的每条陈述都用于"
    "帮助后续工程人员理解设计意图，而不是替代真实执行记录。需求、设计、实现和用例之间采用"
    "明确标识建立联系，任何新增关系都必须在持久化前接受服务层的目标存在性、关系类型、版本"
    "和内容摘要校验。编制人员还需检查边界输入、无效信号、资源不足以及并发访问等情形，说明"
    "系统应采取的保守行为、诊断信息和恢复条件。对于需要数值判定的内容，正文给出输入条件、"
    "可观察输出、允许误差和时间边界，使独立复核者能够重复判定而无需依赖生成者的口头解释。"
    "候选版本不包含真实评审签名，也不代表任何人员已经同意其技术结论；后续机器校验只检查"
    "文档结构、实质内容和追溯关系，不能代替领域专家对正确性与充分性的判断。若上下文存在"
    "冲突或信息缺口，应在对应章节明确指出需要人工确认的假设及其影响，不能虚构外部工具已经"
    "给出的结果。文档修改后必须形成新的内容版本，并重新执行独立校验和送审流程，旧版本的"
    "审阅记录不得被解释为对新版本仍然有效。保存下来的模型名称、提供方、输入与输出摘要以及"
    "令牌用量仅用于追踪候选产生过程，其中不包含访问凭据或环境变量。工程团队应把原始模型"
    "文本与清洗后的最终正文区分开，以便审计清洗数量、复核内容变化并重新计算全部摘要。"
    "验收活动仍需依据批准的测试环境、标定数据和采集步骤开展，实际日志、退出码及结果文件"
    "应由独立执行流程写入证据库。任何预期结果都只是后续执行的判定依据，不能被当成本次"
    "生成已经完成的执行事实。通过上述约束，候选可以提供足够详实的讨论起点，同时保持人工"
    "决策、真实执行证据和不可变历史之间的清晰边界。"
)

BASE_SECTIONS = {
    "Requirement": [
        ("需求陈述", "当驾驶员请求扭矩超过动力电池当前允许边界时，扭矩协调器应在五十毫秒内把输出限制到有效上限，并同步发布限制原因。请求低于边界时应保留原请求值，输出误差不得超过一牛米，诊断记录需包含请求快照、有效边界、最终输出和仲裁原因。"),
        ("需求理由", "该需求用于降低电池过流与传动系统冲击，避免驾驶员无法识别动力受限原因。限制过程需要在控制器本地完成，不能依赖云端连接；清晰的诊断快照还支持安全分析、故障复现以及后续对需求实现覆盖情况的独立检查。"),
        ("约束条件", "控制任务周期固定为十毫秒，所有边界值来自带有版本标识的标定参数。车速或电池边界无效时应采用保守安全值并设置诊断标志，限制逻辑不得修改通信标识符，不得阻断其他周期性任务，也不得在未知信号质量时输出未经验证的扭矩。"),
        ("验收准则", "1. 当请求为一百二十牛米且有效上限为一百牛米时，系统应在五十毫秒内输出一百牛米并记录电池边界限制原因。\n2. 当请求为八十牛米且有效上限为一百牛米时，系统应输出八十牛米，误差不得超过一牛米且不得显示限制状态。"),
        ("追溯与依赖", "本需求追溯至动力系统安全目标 REQ-SAF-TORQUE-001，并依赖电池边界接口 REQ-BCU-LIMIT-002、车速有效性接口 REQ-VSM-QUALITY-003。下游设计应分别引用上述标识，测试用例需覆盖正常请求、越界请求和边界失效三种路径。"),
    ],
    "DesignItem": [
        ("设计概述", "扭矩协调器采用分层仲裁结构，信号适配层负责检查请求、车速和电池边界的新鲜度，决策层计算允许区间并执行饱和处理，发布层输出目标扭矩、限制状态和原因码。各层通过只读快照交换数据，使十毫秒控制任务与诊断记录任务获得一致输入。"),
        ("接口定义", "输入接口 TorqueRequest 包含请求值、时间戳和有效位，BatteryLimit 包含上下限、来源标识和质量标志，VehicleSpeed 使用统一物理单位。输出接口 TorqueCommand 包含目标值、限制状态、原因码和序列号，所有接口均规定范围、超时周期、无效值及版本兼容要求。"),
        ("数据与控制流", "控制任务首先冻结同一周期的输入快照，随后依次完成有效性判定、边界选择、请求饱和和原因生成，最后原子发布输出。诊断消费者只读取已提交快照，不参与仲裁；当通信任务延迟时，控制任务继续使用最新完整快照，并记录丢弃的过期序列号。"),
        ("异常处理", "电池边界丢失或超出物理范围时采用标定保守值，车速无效时禁止解除既有限制，输入序列不连续时保留上一有效状态一个周期并累计诊断计数。连续异常达到阈值后进入降级模式，恢复必须连续收到多个有效快照，避免状态在边界附近反复切换。"),
        ("需求覆盖", "设计元素 Arbiter.ValidateInputs 覆盖信号质量检查，Arbiter.SelectLimit 覆盖边界选择，Arbiter.Saturate 对应越界限制需求，Publisher.Emit 对应状态和原因发布。追溯关系引用 REQ-SAF-TORQUE-001 与 REQ-BCU-LIMIT-002，并为每个元素列出后续验证用例标识。"),
        ("设计约束", "仲裁代码不得进行动态内存分配，不得访问网络或文件系统，单周期 worst-case 执行预算为两毫秒。共享快照采用无锁单写多读协议，定点换算保持既有精度；新增原因码必须向后兼容，所有默认参数均需关联标定版本并通过静态范围检查。"),
    ],
    "CodeChange": [
        ("变更说明", "本次变更在扭矩协调器中增加电池边界仲裁与有效性检查，替换仅依据驾驶员请求直接输出的旧路径，同时扩展限制原因码和诊断快照。既有通信标识、任务周期和正常请求路径保持不变，修改范围限定在仲裁模块、接口适配器及相应单元测试。"),
        ("实现细节", "ValidateInputs 先核对时间戳、有效位和物理范围，SelectLimit 在有效边界与保守默认值之间作出确定选择，Saturate 使用同一精度执行上下限处理。输出通过原子快照一次性提交，诊断记录保存输入序列号、选中边界和原因；静态断言保护定点范围，避免中间换算溢出。"),
        ("接口与数据影响", "TorqueCommand 新增原因码字段但保留既有字段偏移和总线标识，旧接收方可忽略扩展字段。内部快照新增电池边界来源和质量标志，持久化诊断记录增加模式版本；所有物理量单位与缩放系数不变，配置表新增保守默认值并附独立标定标识。"),
        ("异常处理", "无效边界不会传播到输出计算，而是触发保守默认值和明确诊断原因；序列号跳变时丢弃不完整快照并增加计数。若诊断缓冲区已满，控制输出仍按安全边界完成，同时记录丢失计数，异常路径不得动态分配内存或延长控制任务执行时间。"),
        ("验证方案", "单元验证分别构造正常、越上限、越下限、边界失效、序列跳变和缓冲区已满输入，逐步检查输出、原因码与诊断快照。边界测试应证明响应不超过五十毫秒，正常路径误差不超过一牛米；静态检查还需覆盖整数范围和共享快照一致性。"),
        ("需求覆盖", "变更提交关联 REQ-SAF-TORQUE-001 和设计元素 Arbiter.Saturate，接口扩展对应 REQ-BCU-LIMIT-002。代码评审检查表逐项引用实现函数和验证用例 TC-TORQUE-101、TC-TORQUE-102，后续真实执行记录必须绑定相同代码版本与需求内容摘要。"),
    ],
    "TestCase": [
        ("前置条件", "控制器已加载与需求版本匹配的软件和标定，车速、电池边界与请求接口均可独立激励，采集台能够记录目标扭矩、限制状态和原因码。诊断区已清空，各节点时间同步误差小于一毫秒，测试人员已核对输入通道量程与初始输出。"),
        ("测试步骤", "1. 设置有效上限为一百牛米并发送一百二十牛米请求，持续采集输出和诊断快照。\n   预期：五十毫秒内目标扭矩应稳定为一百牛米，原因码应表示电池边界限制且结果判定可标记为 PASS。\n2. 保持相同上限并发送八十牛米请求，重新采集完整输出序列。\n   预期：目标扭矩应等于八十牛米，误差不得超过一牛米且不得出现限制原因。"),
        ("预期结果", "两组激励均应得到与数值边界一致的输出，响应时间、限制原因和诊断快照必须能够相互对应。采集日志需保留每个采样点的请求值、上限、输出值和时间戳，任何超调、超时或原因不一致都应判定为失败，而不是依据整体趋势作出宽松解释。"),
        ("追溯信息", "用例标识 TC-TORQUE-101 验证 REQ-SAF-TORQUE-001，并覆盖设计元素 Arbiter.SelectLimit 与 Arbiter.Saturate。执行记录必须绑定需求版本、设计版本、代码提交、标定摘要和原始日志摘要，确保能够从结果反向定位全部输入工作产品。"),
        ("测试数据", "第一组请求序列在一百二十牛米处保持一百毫秒，第二组请求为八十牛米并保持相同时长，有效上限均为一百牛米，采样周期为一毫秒。另准备九十九、一百和一百零一牛米边界输入用于复测，所有数值均以物理单位记录，不使用未经说明的归一化值。"),
        ("异常与清理", "若激励通道断开或采集时间戳失步，应中止当前序列并保留原始日志，不得把缺失采样解释为满足预期。每组结束后撤销扭矩请求、恢复初始标定和安全输出状态，核对临时诊断计数并导出日志；清理失败必须单独记录并在下一组开始前解决。"),
    ],
}


def detailed_document(kind: str) -> str:
    return "\n\n".join(
        [*(f"## {heading}\n{body}" for heading, body in BASE_SECTIONS[kind]),
         f"## 候选编制说明\n{APPENDIX}"]
    )


def in_section(kind: str, heading: str, addition: str) -> str:
    marker = f"## {heading}\n"
    return detailed_document(kind).replace(marker, marker + addition + "\n", 1)


def response_for(kind: str, **overrides) -> dict:
    response = {
        "content": detailed_document(kind),
        "model": "evidence-model-v3",
        "provider": "evidence-provider",
        "usage": {"prompt_tokens": 321, "completion_tokens": 654, "total_tokens": 975},
    }
    response.update(overrides)
    return response


@pytest.fixture
def service(tmp_path: Path) -> WorkProductService:
    return WorkProductService(WorkProductStore(tmp_path))


def install_model(monkeypatch: pytest.MonkeyPatch, kind="DesignItem", **overrides):
    calls = []

    def fake_call(**kwargs):
        calls.append(kwargs)
        return response_for(kind, **overrides)

    monkeypatch.setattr(workproduct_ai, "_call_model", fake_call)
    return calls


def test_design_candidate_is_detailed_ai_draft_with_provenance(service, monkeypatch):
    calls = install_model(monkeypatch, "DesignItem")

    created = generate_candidate(
        service,
        kind="DesignItem",
        title="扭矩管理设计",
        context={"requirements": [{"id": "REQ-SAF-TORQUE-001", "statement": "限制扭矩"}]},
    )

    assert created["origin"] == "AI"
    assert created["status"] == "DRAFT"
    assert created["revision"] == 1
    assert created["review"] is None
    assert created["machine_check"] is None
    assert len(created["document"]) >= 1200
    for heading in ("## 设计概述", "## 接口定义", "## 数据与控制流", "## 异常处理", "## 需求覆盖"):
        assert heading in created["document"]
    assert created["generation"]["provider"] == "evidence-provider"
    assert created["generation"]["model"] == "evidence-model-v3"
    assert created["generation"]["task_type"] == "architecture_design"
    assert created["generation"]["prompt_sha256"] == hashlib.sha256(
        calls[0]["prompt"].encode("utf-8")
    ).hexdigest()
    assert created["generation"]["output_sha256"] == hashlib.sha256(
        detailed_document("DesignItem").encode("utf-8")
    ).hexdigest()
    assert created["generation"]["candidate_sha256"] == hashlib.sha256(
        created["document"].encode("utf-8")
    ).hexdigest()
    assert created["generation"]["token_usage"]["total_tokens"] == 975
    assert created["generation"]["generated_at"]
    assert created["generation"]["removed_unverified_claims"] == 0
    assert [item["type"] for item in service.list()] == ["DesignItem"]
    assert [event["action"] for event in service.store.events(created["id"])] == ["created"]


@pytest.mark.parametrize("kind", ["Requirement", "DesignItem", "CodeChange", "TestCase"])
def test_each_generated_type_passes_independent_machine_check(service, monkeypatch, kind):
    install_model(monkeypatch, kind)

    created = generate_candidate(service, kind, f"{kind} 详实候选", {"id": f"{kind}-ROOT-1"})
    checked = service.machine_check(created["id"], actor="independent-checker")

    assert checked["status"] == "MACHINE_CHECKED"
    assert checked["summary"]["blocking"] == 0
    assert checked["machine_check"]["content_sha256"] == created["content_sha256"]


def test_prompt_has_canonical_context_trace_ids_and_typed_contract(service, monkeypatch):
    calls = install_model(monkeypatch, "Requirement")
    context = {"z": {"id": "REQ-Z-9"}, "a": [{"requirement_id": "REQ-A-1", "value": "边界"}]}

    generate_candidate(service, "Requirement", "扭矩边界需求", context)

    prompt = calls[0]["prompt"]
    canonical = json.dumps(
        context, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    assert canonical in prompt
    assert "REQ-Z-9" in prompt and "REQ-A-1" in prompt
    assert "完整详实Markdown" in prompt
    assert "禁止摘要/略/待定" in prompt
    assert "禁止编造已执行测试、批准、工具输出、合规结论" in prompt
    for heading in ("需求陈述", "需求理由", "约束条件", "验收准则", "追溯与依赖"):
        assert heading in prompt


def test_outer_fence_is_removed_and_raw_output_hash_is_preserved(service, monkeypatch, tmp_path):
    raw = "```markdown\n" + detailed_document("DesignItem") + "\n```"
    calls = install_model(monkeypatch, content=raw)
    context = {"id": "REQ-TRACE-1"}

    created = generate_candidate(service, "DesignItem", "围栏候选", context)
    generation = created["generation"]

    assert not created["document"].startswith("```")
    assert generation["output_sha256"] == hashlib.sha256(raw.encode("utf-8")).hexdigest()
    assert generation["candidate_sha256"] == hashlib.sha256(
        created["document"].encode("utf-8")
    ).hexdigest()
    assert generation["prompt_sha256"] == hashlib.sha256(
        calls[0]["prompt"].encode("utf-8")
    ).hexdigest()
    datetime.fromisoformat(generation["generated_at"])
    serialized = json.dumps(generation, ensure_ascii=False).casefold()
    assert "api_key" not in serialized and "environment" not in serialized
    reopened = WorkProductService(WorkProductStore(tmp_path))
    assert reopened.get(created["id"]) == created
    assert reopened.get(created["id"])["generation"] == generation


def test_object_response_token_usage_is_supported(service, monkeypatch):
    response = SimpleNamespace(
        content=detailed_document("TestCase"),
        model="object-model",
        provider="object-provider",
        token_usage={"prompt": 11, "completion": 22, "total": 33},
    )
    monkeypatch.setattr(workproduct_ai, "_call_model", lambda **kwargs: response)

    created = generate_candidate(
        service, "TestCase", "对象响应用例", {"id": "REQ-OBJECT-1"},
        fields={"level": "UNIT"},
    )

    assert created["generation"]["provider"] == "object-provider"
    assert created["generation"]["model"] == "object-model"
    assert created["generation"]["token_usage"] == response.token_usage
    assert created["fields"] == {"level": "UNIT"}


def test_links_are_validated_and_stored_in_first_revision(service, monkeypatch):
    target = service.create("Requirement", "目标", {"statement": "目标需求"}, actor="editor")
    install_model(monkeypatch, "DesignItem")
    links = [{"target_id": target["id"], "relation": "satisfies"}]

    created = generate_candidate(
        service, "DesignItem", "带链接设计", {"id": target["id"]}, links=links,
    )

    assert created["revision"] == 1
    assert created["links"] == [{
        "target_id": target["id"],
        "target_revision": target["revision"],
        "target_content_sha256": target["content_sha256"],
        "relation": "satisfies",
    }]
    assert service.machine_check(created["id"], actor="checker")["summary"]["blocking"] == 0


@pytest.mark.parametrize(
    "override",
    [
        {"error": "provider rejected request"},
        {"content": "   \n"},
        {"content": None},
    ],
)
def test_dict_error_or_empty_content_creates_nothing(service, monkeypatch, override):
    install_model(monkeypatch, **override)

    with pytest.raises(CandidateGenerationError):
        generate_candidate(service, "DesignItem", "失败候选", {"id": "REQ-1"})

    assert service.list() == []


def test_model_runtime_error_is_wrapped_without_fallback(service, monkeypatch):
    def fail(**kwargs):
        raise RuntimeError("transport unavailable")

    monkeypatch.setattr(workproduct_ai, "_call_model", fail)

    with pytest.raises(CandidateGenerationError, match="transport unavailable"):
        generate_candidate(service, "DesignItem", "失败候选", {"id": "REQ-1"})
    assert service.list() == []


@pytest.mark.parametrize(
    "content",
    [
        "## 设计概述\n内容过短。",
        detailed_document("DesignItem").replace("## 接口定义", "## 已移除章节", 1),
        detailed_document("DesignItem").replace(
            BASE_SECTIONS["DesignItem"][1][1], "   ", 1
        ),
        "\n\n".join(
            f"## {heading}\n{'扭矩管理设计内容完整且行为正确。' * 80}"
            for heading, _ in BASE_SECTIONS["CodeChange"]
        ),
        "以下是模型生成的候选，请查收。\n" + detailed_document("DesignItem"),
        detailed_document("DesignItem") + "\n\n如果需要，我可以继续补充其他章节。",
    ],
)
def test_short_missing_empty_repetitive_or_explanatory_output_creates_nothing(
    service, monkeypatch, content
):
    install_model(monkeypatch, content=content)

    with pytest.raises(CandidateGenerationError):
        generate_candidate(service, "DesignItem", "不合格候选", {"id": "REQ-1"})

    assert service.list() == []


def test_only_metadata_status_lines_are_cleaned(service, monkeypatch):
    forged = (
        "**状态**: **APPROVED**\n审批状态：PASS\n**执行状态: EXECUTED**\n"
        "评审结论: BASELINED\n\n" + detailed_document("DesignItem")
    )
    install_model(monkeypatch, content=forged)

    created = generate_candidate(service, "DesignItem", "清洗候选", {"id": "REQ-1"})

    assert created["generation"]["removed_unverified_claims"] == 4
    assert "APPROVED" not in created["document"]
    assert "审批状态" not in created["document"]
    assert created["generation"]["output_sha256"] == hashlib.sha256(
        forged.encode("utf-8")
    ).hexdigest()
    assert created["generation"]["candidate_sha256"] == hashlib.sha256(
        created["document"].encode("utf-8")
    ).hexdigest()


@pytest.mark.parametrize(
    "claim",
    [
        "本需求已获批准，可以直接发布。",
        "测试已经执行且通过，结果为 PASS。",
        "本候选已符合 ASPICE 要求。",
        "真实工具输出如下：PASS。",
    ],
)
def test_narrative_unverified_claims_are_rejected_not_cleaned(
    service, monkeypatch, claim
):
    content = detailed_document("DesignItem") + "\n\n" + claim
    install_model(monkeypatch, content=content)

    with pytest.raises(CandidateGenerationError):
        generate_candidate(service, "DesignItem", "伪造声明", {"id": "REQ-1"})
    assert service.list() == []


@pytest.mark.parametrize(
    "claim",
    [
        "本次测试执行结果为PASS。",
        "本次测试执行的结果是通过。",
        "测试结论是通过。",
        "测试执行结果：PASS。",
        "所有测试均通过。",
        "全部测试均已通过。",
        "所有用例均执行通过。",
        "通过了全部测试。",
        "The test execution result is PASS.",
        "Test conclusion: PASS.",
        "All tests passed.",
        "All tests have passed.",
        "All test cases were executed successfully.",
    ],
)
def test_additional_test_result_claims_create_no_candidate(service, monkeypatch, claim):
    install_model(monkeypatch, content=detailed_document("DesignItem") + "\n\n" + claim)

    with pytest.raises(CandidateGenerationError):
        generate_candidate(service, "DesignItem", "伪造测试结论", {"id": "REQ-1"})
    assert service.list() == []


def test_explicit_expected_result_phrases_are_not_rejected(service, monkeypatch):
    expected = (
        "预期测试结果为PASS。\n预期：通过。\n"
        "Expected test result: PASS.\nExpected: all tests passed."
    )
    install_model(monkeypatch, "TestCase", content=in_section("TestCase", "预期结果", expected))

    created = generate_candidate(service, "TestCase", "明确预期", {"id": "REQ-1"})

    for phrase in expected.splitlines():
        assert phrase in created["document"]
    assert service.machine_check(created["id"], actor="checker")["status"] == "MACHINE_CHECKED"


@pytest.mark.parametrize(
    "kind,heading",
    [
        ("TestCase", "预期结果"),
        ("Requirement", "验收准则"),
        ("CodeChange", "验证方案"),
        ("DesignItem", "验证考虑"),
    ],
)
def test_expected_sections_retain_pass_status_expectations(
    service, monkeypatch, kind, heading
):
    content = detailed_document(kind)
    if kind == "DesignItem":
        content += "\n\n## 验证考虑\n" + BASE_SECTIONS["DesignItem"][-1][1]
    content = content.replace(f"## {heading}\n", f"## {heading}\n状态: PASS\n", 1)
    install_model(monkeypatch, kind, content=content)

    created = generate_candidate(service, kind, "预期状态", {"id": "REQ-1"})

    assert "状态: PASS" in created["document"]
    assert created["generation"]["removed_unverified_claims"] == 0


@pytest.mark.parametrize("status", ["状态: PASS", "测试结论：通过"])
def test_actual_status_claims_in_body_are_rejected_not_cleaned(service, monkeypatch, status):
    install_model(monkeypatch, content=in_section("DesignItem", "设计概述", status))

    with pytest.raises(CandidateGenerationError):
        generate_candidate(service, "DesignItem", "正文实际状态", {"id": "REQ-1"})
    assert service.list() == []


@pytest.mark.parametrize(
    "row",
    [
        "| 状态 | APPROVED |",
        "| **状态** | **APPROVED** |",
        "| 测试结论 | PASS |",
        "| **测试结论** | **通过** |",
        "| 执行状态 = EXECUTED |",
        "| 状态 | = | PASS |",
    ],
)
def test_markdown_table_status_claims_are_rejected(service, monkeypatch, row):
    install_model(monkeypatch, content=detailed_document("DesignItem") + "\n\n" + row)

    with pytest.raises(CandidateGenerationError):
        generate_candidate(service, "DesignItem", "表格伪造状态", {"id": "REQ-1"})
    assert service.list() == []


def test_expected_result_tables_are_preserved(service, monkeypatch):
    table = (
        "| 用例 | 预期结果 |\n| --- | --- |\n"
        "| 边界限制 | 预期测试结果为PASS |\n"
        "| 预期状态 | PASS |\n| 预期：通过 | 通过 |\n"
        "| 预期结果 | PASS |"
    )
    install_model(monkeypatch, "TestCase", content=in_section("TestCase", "预期结果", table))

    created = generate_candidate(service, "TestCase", "预期表格", {"id": "REQ-1"})

    assert table in created["document"]
    assert created["generation"]["removed_unverified_claims"] == 0
    assert service.machine_check(created["id"], actor="checker")["status"] == "MACHINE_CHECKED"


@pytest.mark.parametrize(
    "prefix",
    [
        "状态：已批准\n\n",
        "状态：APPROVED\n\n",
        "## 候选元数据\n生成来源：模型辅助候选。\n状态：已批准\n\n",
    ],
)
def test_top_or_metadata_approved_status_is_cleaned_before_claim_scan(
    service, monkeypatch, prefix
):
    install_model(monkeypatch, content=prefix + detailed_document("DesignItem"))

    created = generate_candidate(service, "DesignItem", "批准状态清洗", {"id": "REQ-1"})

    assert created["generation"]["removed_unverified_claims"] == 1
    assert "状态：已批准" not in created["document"]
    assert "状态：APPROVED" not in created["document"]


def test_expected_pass_semantics_in_test_steps_are_not_removed(service, monkeypatch):
    install_model(monkeypatch, "TestCase")

    created = generate_candidate(service, "TestCase", "合理预期", {"id": "REQ-1"})

    assert "结果判定可标记为 PASS" in created["document"]
    assert created["generation"]["removed_unverified_claims"] == 0
    assert service.machine_check(created["id"], actor="checker")["status"] == "MACHINE_CHECKED"


@pytest.mark.parametrize(
    "kind,title,context",
    [
        ("Review", "非法类型", {}),
        ("DesignItem", "   ", {}),
        ("DesignItem", None, {}),
        ("DesignItem", "不可序列化", {"bad": object()}),
        ("DesignItem", "非有限数值", {"bad": float("nan")}),
    ],
)
def test_invalid_inputs_fail_before_model_call(service, monkeypatch, kind, title, context):
    called = False

    def fail_if_called(**kwargs):
        nonlocal called
        called = True
        raise AssertionError("model must not be called")

    monkeypatch.setattr(workproduct_ai, "_call_model", fail_if_called)

    with pytest.raises((ValueError, TypeError)):
        generate_candidate(service, kind, title, context)
    assert not called
    assert service.list() == []


@pytest.mark.parametrize(
    "links",
    [
        {"target_id": "REQ-20261220-deadbeef", "relation": "satisfies"},
        [{"target_id": "REQ-20261220-deadbeef", "relation": "satisfies"}],
        [{"target_id": "REQ-20261220-deadbeef", "relation": "implements"}],
    ],
)
def test_invalid_links_fail_before_model_and_leave_no_candidate(service, monkeypatch, links):
    install_model(monkeypatch, "DesignItem")

    with pytest.raises((ValueError, FileNotFoundError)):
        generate_candidate(service, "DesignItem", "非法链接", {"id": "REQ-1"}, links=links)
    assert service.list() == []


def test_generation_uses_actual_fallback_provider_and_model(service, monkeypatch):
    primary = SimpleNamespace(provider="primary-provider", model="primary-model")
    actual = SimpleNamespace(
        content=detailed_document("DesignItem"),
        model="fallback-model",
        provider="fallback-provider",
        token_usage={"prompt": 10, "completion": 20, "total": 30},
        error=None,
    )
    monkeypatch.setattr(workproduct_ai, "resolve_config", lambda *args: primary)
    monkeypatch.setattr(workproduct_ai.LLMClient, "call", mock.AsyncMock(return_value=actual))

    created = generate_candidate(service, "DesignItem", "回退溯源", {"id": "REQ-1"})

    assert created["generation"]["provider"] == "fallback-provider"
    assert created["generation"]["model"] == "fallback-model"
    assert created["generation"]["token_usage"] == {
        "prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30,
    }


def test_call_model_resolves_and_reuses_one_config(monkeypatch):
    config = SimpleNamespace(provider="configured-provider", model="configured-model")
    captured = {}
    monkeypatch.setattr(workproduct_ai, "resolve_config", lambda *args: config)

    def fake_sync(**kwargs):
        captured.update(kwargs)
        return {
            "content": "body", "model": "actual-model", "provider": "",
            "usage": {"total_tokens": 1},
        }

    monkeypatch.setattr(workproduct_ai.LLMClient, "call_sync", fake_sync)

    response = workproduct_ai._call_model("prompt", "system", "architecture_design")

    assert captured["config"] is config
    assert captured["prompt"] == "prompt"
    assert captured["system_prompt"] == "system"
    assert captured["task_type"] == "architecture_design"
    assert response["provider"] == "configured-provider"
    assert response["model"] == "actual-model"


def test_generation_never_approves_and_human_workflow_still_completes(service, monkeypatch):
    install_model(monkeypatch, "Requirement")
    created = generate_candidate(
        service, "Requirement", "人工闭环", {"id": "REQ-1"}, actor="ai-agent"
    )
    assert created["status"] == "DRAFT"
    with pytest.raises(Exception):
        service.submit_review(created["id"], actor="ai-agent")

    service.machine_check(created["id"], actor="checker")
    service.submit_review(created["id"], actor="editor")
    with pytest.raises(PermissionDenied):
        service.review(created["id"], "APPROVED", actor="ai-agent", role="reviewer")
    approved = service.review(
        created["id"], "APPROVED", actor="human-reviewer", role="reviewer",
        comment="人工核对需求、约束和验收判定后批准。",
    )

    assert approved["status"] == "APPROVED"
    assert approved["review"]["actor_id"] == "human-reviewer"
    assert approved["origin"] == "AI"
    assert [event["action"] for event in service.store.events(created["id"])] == [
        "created", "machine_checked", "submitted_for_review", "approved",
    ]
