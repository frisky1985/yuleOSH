from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from yuleosh.api import desktop
from yuleosh.evidence.audit_pack import AuditPackError, create_audit_pack, verify_audit_pack
from yuleosh.evidence.workproduct_ai import AIGenerationError, WorkProductAI
from yuleosh.evidence.workproduct_service import WorkProductService
from yuleosh.evidence.workproduct_store import RevisionConflict


HEADINGS = ("需求背景", "功能需求", "接口与约束", "验收标准", "风险与假设")

# 用互不重复的句子构造详实正文：AI 校验会拒绝重复填充凑字数。
_SENTENCES = (
    "系统在收到合法报文后五十毫秒内完成解析并返回确认响应。",
    "当校验失败时接口返回错误码并保留原始输入以便追溯。",
    "设计将状态机与通信层分离以便单元测试和故障注入验证。",
    "所有外部输入在进入业务逻辑前必须经过边界检查和长度限制。",
    "变更需提供接口兼容性说明、回滚步骤与验收证据清单。",
    "风险主要集中在实时性抖动与内存占用并需要持续度量。",
    "追溯关系需双向记录对象标识、修订号与内容摘要。",
    "异常路径要求记录时间戳、操作者标识与可复核的原始证据。",
    "性能目标为峰值负载下处理器占用不超过六成且时延不超过一百毫秒。",
    "接口约束包括数据格式、超时策略、重试上限与幂等性要求。",
    "验收标准必须可判定并禁止使用主观描述或占位符代替具体阈值。",
    "配置参数集中管理且修改需走变更流程并保留审批记录。",
)


def _body(seed: int, sentences: int = 12) -> str:
    lines = []
    for start in range(0, sentences, 3):
        chunk = "".join(
            _SENTENCES[(seed * 5 + start + offset) % len(_SENTENCES)] for offset in range(3)
        )
        lines.append(f"- {chunk}")
    return "\n".join(lines)


def long_doc(kind="Requirement"):
    headings = HEADINGS if kind == "Requirement" else ("评审范围", "检查依据", "发现与分析", "结论与建议", "后续行动")
    return "\n\n".join(f"## {heading}\n\n{_body(index)}" for index, heading in enumerate(headings))


def actor(role="developer", uid="user-1"):
    return {"user_id": uid, "email": f"{uid}@example.test", "role": role}


class FakeClient:
    response = None
    calls = []

    @classmethod
    async def call(cls, **kwargs):
        cls.calls.append(kwargs)
        if isinstance(cls.response, Exception):
            raise cls.response
        return cls.response


@pytest.fixture(autouse=True)
def reset_fake():
    FakeClient.calls = []
    FakeClient.response = SimpleNamespace(
        content=long_doc(), provider="openai", model="gpt-test",
        token_usage={"total": 123}, cost=0.25, duration_s=1.5, error=None,
    )


def test_ai_generates_real_content_with_complete_provenance(tmp_path):
    service = WorkProductService(tmp_path)
    ai = WorkProductAI(service, llm_client=FakeClient)
    obj = asyncio.run(ai.generate("Requirement", {"title": "AI requirement", "context": {"req": " braking "}}, actor=actor()))
    # REQ-WP-024：AI 生成物以 AI_DRAFT 独立入库，与人工草稿区分。
    assert obj["status"] == "AI_DRAFT"
    assert obj["metadata"]["ai_provenance"]["provider"] == "openai"
    prov = obj["metadata"]["ai_provenance"]
    assert prov["raw_output_sha256"] == hashlib.sha256(long_doc().encode()).hexdigest()
    assert prov["candidate_content_sha256"] == hashlib.sha256(obj["content"].encode()).hexdigest()
    assert prov["human_approval_required"] is True
    assert FakeClient.calls[0]["prompt"].count("2200") >= 1
    assert FakeClient.calls[0]["system_prompt"]


@pytest.mark.parametrize("content", [
    "", "too short",
    long_doc() + "\n\nSTATUS: APPROVED\n测试执行结果：PASS",
    long_doc() + "\n\n本文档已批准，批准人：张三。",
    long_doc() + "\n\nApproved by reviewer Alice.",
    long_doc() + "\n\n测试已执行，结果 PASS。",
])
def test_ai_rejects_missing_short_or_fabricated_governance_without_fallback(tmp_path, content):
    service = WorkProductService(tmp_path)
    FakeClient.response = SimpleNamespace(content=content, provider="openai", model="m", token_usage={}, cost=0, duration_s=0, error=None)
    with pytest.raises(AIGenerationError):
        asyncio.run(WorkProductAI(service, llm_client=FakeClient).generate("Requirement", {"title": "X"}, actor=actor()))
    assert service.list() == []


def test_ai_expected_result_pass_is_not_removed(tmp_path):
    content = long_doc() + "\n\n预期结果：PASS（这是测试步骤的预期，不是执行声明）"
    FakeClient.response = SimpleNamespace(content=content, provider="openai", model="m", token_usage={}, cost=0, duration_s=0, error=None)
    obj = asyncio.run(WorkProductAI(WorkProductService(tmp_path), llm_client=FakeClient).generate("Requirement", {"title": "X"}, actor=actor()))
    assert "预期结果：PASS" in obj["content"]


def test_ai_candidate_revision_uses_cas_after_model_returns(tmp_path):
    service = WorkProductService(tmp_path)
    original = service.create("Requirement", {"title": "original", "content": long_doc()}, actor=actor())

    class RacingClient:
        @classmethod
        async def call(cls, **kwargs):
            service.update(original["id"], {"title": "human edit"}, 1, actor=actor("developer", "human"))
            return FakeClient.response

    with pytest.raises(RevisionConflict):
        asyncio.run(WorkProductAI(service, llm_client=RacingClient).generate(
            "Requirement", {"object_id": original["id"], "expected_revision": 1}, actor=actor()
        ))
    assert service.get(original["id"])["title"] == "human edit"


def test_audit_pack_snapshot_manifest_and_independent_verification(tmp_path):
    service = WorkProductService(tmp_path)
    obj = service.create("Requirement", {"title": "R", "content": long_doc()}, actor=actor())
    service.machine_check(obj["id"], 1, actor=actor())
    path = create_audit_pack(service)
    result = verify_audit_pack(path)
    assert result["ok"] is True and result["entries"] > 3
    with zipfile.ZipFile(path) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        assert "manifest.json" not in manifest["entries"]
        for name, meta in manifest["entries"].items():
            raw = zf.read(name)
            assert meta == {"sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}


def test_audit_pack_annotates_prd_version_and_unimplemented_items(tmp_path):
    """PRD §20.3 前置义务：审核包必须标注适用 PRD 版本与未实现项。"""
    service = WorkProductService(tmp_path)
    service.create("Requirement", {"title": "R", "content": long_doc()}, actor=actor())
    path = create_audit_pack(service)

    assert verify_audit_pack(path)["ok"] is True
    with zipfile.ZipFile(path) as zf:
        status = json.loads(zf.read("prd-status.json"))
        index = zf.read("index.html").decode("utf-8")

    assert status["version"] == "v1.1.0"
    assert status["document"].endswith("spec-workproduct-evidence.md")
    assert status["complete"] is False
    requirements = {item["requirement"] for item in status["unimplemented"]}
    assert "REQ-WP-205" in requirements
    # 已交付或已实现项不得混入未实现清单，否则审核人员无法据包内标注判断完成度。
    assert "REQ-WP-204" not in requirements
    assert "REQ-WP-048" not in requirements
    assert "REQ-WP-099" not in requirements
    assert "Q-9" in status["open_questions"]
    assert "v1.1.0" in index and "未实现" in index


def test_audit_pack_verifies_real_execution_and_execution_json_tamper(tmp_path):
    import sys
    service = WorkProductService(tmp_path)
    case = service.create("TestCase", {"title": "T", "steps": [
        {"action": "a1", "expected": "e1"}, {"action": "a2", "expected": "e2"}, {"action": "a3", "expected": "e3"},
    ]}, actor=actor())
    run = service.execute_test(case["id"], [sys.executable, "-c", "print('raw')"], 5, actor=actor())
    path = create_audit_pack(service)
    assert verify_audit_pack(path)["ok"] is True
    execution = service.store.root / "objects" / run["id"] / "artifacts/execution.json"
    execution.write_bytes(execution.read_bytes().replace(b'"exit_code": 0', b'"exit_code": 9'))
    with pytest.raises(Exception):
        service.submit(case["id"], 1, actor=actor())


def test_audit_pack_rejects_extra_missing_unsafe_and_tampered_entries(tmp_path):
    service = WorkProductService(tmp_path)
    service.create("Requirement", {"title": "R", "content": long_doc()}, actor=actor())
    path = create_audit_pack(service)

    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(tampered, "w") as target:
        for item in source.infolist():
            raw = source.read(item.filename)
            if item.filename.endswith("current.json"):
                raw = raw.replace(b'"revision": 1', b'"revision": 2')
            target.writestr(item, raw)
    with pytest.raises(AuditPackError):
        verify_audit_pack(tampered)

    extra = tmp_path / "extra.zip"
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(extra, "w") as target:
        for item in source.infolist():
            target.writestr(item, source.read(item.filename))
        target.writestr("unexpected.txt", "extra")
    with pytest.raises(AuditPackError, match="extra"):
        verify_audit_pack(extra)

    unsafe = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(unsafe, "w") as target:
        target.writestr("manifest.json", json.dumps({"entries": {"../escape": {"sha256": "x", "size": 1}}}))
        target.writestr("../escape", "x")
    with pytest.raises(AuditPackError, match="unsafe"):
        verify_audit_pack(unsafe)


def _project(monkeypatch, tmp_path):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path))
    payload, status = desktop.handle_desktop("POST", "projects", {"name": "P"}, {})
    assert status == 201
    return payload["project"]["id"]


def _call(pid, method, tail, body=None, query=None, user=None):
    handler = SimpleNamespace()
    original = desktop._desktop_user
    desktop._desktop_user = lambda _handler: user
    try:
        return desktop.handle_desktop(method, f"projects/{pid}/workproducts/{tail}".rstrip("/"), body, query or {}, handler=handler)
    finally:
        desktop._desktop_user = original


def test_api_rbac_actor_and_vertical_slice(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    body = {"object_type": "Requirement", "title": "R", "content": long_doc(), "actor_id": "forged"}
    payload, status = _call(pid, "POST", "", body, user=None)
    assert status == 401
    payload, status = _call(pid, "POST", "", body, user=actor("viewer"))
    assert status == 403
    payload, status = _call(pid, "POST", "", body, user=actor())
    assert status == 201
    obj = payload["workproduct"]
    assert obj["created_by"] == "user-1" and obj["created_by"] != "forged"

    payload, status = _call(pid, "GET", "", user=actor("auditor", "audit"))
    assert status == 200 and len(payload["workproducts"]) == 1
    _, status = _call(pid, "PATCH", obj["id"], {"expected_revision": 1, "title": "no"}, user=actor("viewer"))
    assert status == 403

    _, status = _call(pid, "POST", f"{obj['id']}/machine-check", {"expected_revision": 1}, user=actor())
    assert status == 200
    _, status = _call(pid, "POST", f"{obj['id']}/submit", {"expected_revision": 1}, user=actor())
    assert status == 200
    payload, status = _call(pid, "POST", f"{obj['id']}/review", {"expected_revision": 1, "decision": "APPROVED", "comment": "ok", "actor_id": "fake"}, user=actor("reviewer", "review-human"))
    assert status == 200
    assert payload["workproduct"]["reviews"][-1]["actor_id"] == "review-human"
    payload, status = _call(pid, "POST", f"{obj['id']}/review", {"expected_revision": 1, "decision": "APPROVED", "comment": "old"}, user=actor("reviewer"))
    assert status == 409

    payload, status = _call(pid, "POST", "baselines", {"title": "BL", "member_ids": [obj["id"]]}, user=actor("quality_manager", "qm"))
    assert status == 201
    baseline = payload["baseline"]
    payload, status = _call(pid, "GET", f"baselines/{baseline['id']}", user=actor("viewer"))
    assert status == 200
    payload, status = _call(pid, "POST", "audit-pack", {}, user=actor("auditor", "auditor"))
    assert status == 201
    pack_path = payload["path"]
    payload, status = _call(pid, "POST", "audit-pack/verify", {"path": pack_path}, user=actor("auditor"))
    assert status == 200 and payload["verification"]["ok"] is True


def test_api_review_exposes_unsigned_reason_when_signer_returns_no_signature(monkeypatch, tmp_path):
    """REQ-WP-048：API 不得把签名器的空结果静默透传成正常签名。"""
    pid = _project(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "yuleosh.evidence.workproduct_service.signing.build", lambda *args, **kwargs: {},
    )
    payload, status = _call(pid, "POST", "", {
        "object_type": "Requirement", "title": "R", "content": long_doc(),
    }, user=actor())
    obj = payload["workproduct"]
    assert status == 201
    for action in ("machine-check", "submit"):
        _, status = _call(pid, "POST", f"{obj['id']}/{action}", {"expected_revision": 1}, user=actor())
        assert status == 200

    payload, status = _call(pid, "POST", f"{obj['id']}/review", {
        "expected_revision": 1, "decision": "APPROVED", "comment": "人工批准",
    }, user=actor("reviewer", "review-human"))
    assert status == 200
    signature = payload["workproduct"]["reviews"][-1]["decision_signature"]
    assert signature["status"] == "unsigned"
    assert signature["unsigned"] is True
    assert signature["reason"]
    assert "signature" not in signature


def test_api_sod_exemption_is_admin_only_and_supports_scoped_self_approval(monkeypatch, tmp_path):
    """REQ-WP-008/AC-22：豁免仅由 admin 登记，批准人来自请求身份。"""
    pid = _project(monkeypatch, tmp_path)
    author = actor("admin", "admin-author")
    payload, status = _call(pid, "POST", "", {
        "object_type": "Requirement", "title": "SoD API", "content": long_doc(),
    }, user=author)
    assert status == 201
    obj = payload["workproduct"]
    for action in ("machine-check", "submit"):
        _, status = _call(pid, "POST", f"{obj['id']}/{action}", {"expected_revision": 1}, user=author)
        assert status == 200

    waiver = {
        "expected_revision": 1, "author_id": "admin-author", "reason": "夜间紧急发布，组织已授权",
        "expires_at": "2999-01-01T00:00:00+00:00", "approved_by": "forged-admin",
    }
    _, status = _call(pid, "POST", f"{obj['id']}/sod-exemption", waiver,
                      user=actor("reviewer", "reviewer-1"))
    assert status == 403
    _, status = _call(pid, "POST", f"{obj['id']}/sod-exemption", waiver, user=actor("admin", "ai"))
    assert status == 403
    payload, status = _call(pid, "POST", f"{obj['id']}/sod-exemption", waiver,
                            user=actor("admin", "admin-approver"))
    assert status == 201
    exemption_id = payload["exemption"]["id"]
    assert payload["exemption"]["approved_by"] == "admin-approver"
    assert payload["exemption"]["scope"] == {
        "object_id": obj["id"], "revision": 1, "author_id": "admin-author",
    }

    payload, status = _call(pid, "GET", f"{obj['id']}/sod-exemption", user=actor("auditor", "audit-1"))
    assert status == 200 and len(payload["exemptions"]) == 1
    payload, status = _call(pid, "POST", f"{obj['id']}/review", {
        "expected_revision": 1, "decision": "APPROVED", "comment": "在已登记豁免范围内人工复核",
    }, user=author)
    assert status == 200
    assert payload["workproduct"]["reviews"][-1]["sod_exemption_id"] == exemption_id


def test_api_defect_rbac_and_strict_transitions(monkeypatch, tmp_path):
    pid = _project(monkeypatch, tmp_path)
    _, status = _call(pid, "POST", "defects", {"title": "bad"}, user=actor("viewer"))
    assert status == 403
    payload, status = _call(pid, "POST", "defects", {"title": "bad", "reported_by": "forged"}, user=actor())
    assert status == 201
    defect = payload["defect"]
    _, status = _call(pid, "POST", f"defects/{defect['id']}/transition", {"status": "closed"}, user=actor("reviewer", "human-reviewer"))
    assert status == 409
    _, status = _call(pid, "POST", f"defects/{defect['id']}/transition", {"status": "analyzed", "root_cause": "bug"}, user=actor())
    assert status == 200
    _, status = _call(pid, "POST", f"defects/{defect['id']}/transition", {"status": "resolved", "resolution": "fix"}, user=actor())
    assert status == 200
    _, status = _call(pid, "POST", f"defects/{defect['id']}/transition", {"status": "verified", "verification": "retest"}, user=actor())
    assert status == 403
    payload, status = _call(pid, "POST", f"defects/{defect['id']}/transition", {"status": "verified", "verification": "retest"}, user=actor("reviewer", "human-reviewer"))
    assert status == 200
    assert payload["defect"]["issue"]["verified_by"] == "human-reviewer"
    _, status = _call(pid, "POST", f"defects/{defect['id']}/transition", {"status": "closed"}, user=actor("reviewer", "human-reviewer"))
    assert status == 200


def test_api_execute_raw_405_404_and_queue_aspice(monkeypatch, tmp_path):
    import sys
    pid = _project(monkeypatch, tmp_path)
    case_body = {"object_type": "TestCase", "title": "T", "steps": [
        {"action": "a1", "expected": "e1"}, {"action": "a2", "expected": "e2"}, {"action": "a3", "expected": "e3"},
    ]}
    payload, _ = _call(pid, "POST", "", case_body, user=actor())
    case = payload["workproduct"]
    _call(pid, "POST", f"{case['id']}/machine-check", {"expected_revision": 1}, user=actor())
    payload, status = _call(pid, "POST", "test-runs/execute", {"test_case_id": case["id"], "expected_revision": 1, "argv": [sys.executable, "-c", "import sys;sys.stdout.buffer.write(b'xyz')"], "timeout_s": 5}, user=actor())
    assert status == 201
    run = payload["test_run"]
    from yuleosh.desktop import workspace
    Path(workspace._project_dir(pid), "zero-cobertura.xml").write_text(
        '<coverage><class name="zero" filename="zero.c" line-rate="0" branch-rate="0"/></coverage>'
    )
    payload, status = _call(pid, "POST", "test-runs/execute", {
        "test_case_id": case["id"], "argv": [sys.executable, "-c", "print('simulated')"],
        "execution_mode": "SIMULATED",
        "external_reports": [{"kind": "cobertura", "path": "zero-cobertura.xml"}],
    }, user=actor())
    assert status == 201 and payload["test_run"]["execution_mode"] == "SIMULATED"
    assert payload["test_run"]["external_reports"][0]["measurement_status"] == "MEASURED"
    payload, status = _call(pid, "POST", "test-runs/execute", {
        "test_case_id": case["id"], "argv": [sys.executable, "-c", "print('retry')"],
        "retry_of": run["id"],
    }, user=actor())
    assert status == 201 and payload["test_run"]["attempt"] == 2
    assert payload["test_run"]["retry_of"] == run["id"]
    payload, status = _call(pid, "GET", f"test-runs/{run['id']}/raw", query={"stream": "stdout"}, user=actor("viewer"))
    assert status == 200 and base64.b64decode(payload["data_base64"]) == b"xyz"
    assert payload["sha256"] == hashlib.sha256(b"xyz").hexdigest()
    _, status = _call(pid, "GET", f"test-runs/{run['id']}/raw", query={"stream": "bad"}, user=actor("viewer"))
    assert status == 400
    _, status = _call(pid, "DELETE", case["id"], user=actor())
    # DELETE 现在表示保留审计的草稿撤回；已机器校验/有执行证据的对象仍拒绝。
    assert status == 409
    _, status = _call(pid, "GET", "does-not-exist", user=actor())
    assert status == 404
    payload, status = _call(pid, "GET", "queue", user=actor("viewer"))
    assert status == 200 and "counts" in payload
    payload, status = _call(pid, "GET", "aspice", user=actor("auditor"))
    assert status == 200 and payload["certification"] is False and payload["compliant"] is None


def test_api_withdraw_notifications_completion_and_exclusion_permissions(monkeypatch, tmp_path):
    """REQ-WP-210~215：新运行期接口复用 RBAC，viewer 不得执行治理写操作。"""
    pid = _project(monkeypatch, tmp_path)
    payload, status = _call(pid, "POST", "", {
        "object_type": "Requirement", "title": "待撤回", "content": "草稿",
    }, user=actor("developer", "author-1"))
    assert status == 201
    obj = payload["workproduct"]

    _, status = _call(pid, "DELETE", obj["id"], {"reason": "无权限"}, user=actor("viewer"))
    assert status == 403
    _, status = _call(pid, "POST", f"{obj['id']}/impact/exclusions", {
        "target_id": "WP-other", "reason": "无权限", "expected_revision": 1,
    }, user=actor("viewer"))
    assert status == 403
    payload, status = _call(pid, "DELETE", obj["id"], {"reason": "误建草稿"},
                            user=actor("developer", "author-1"))
    assert status == 200 and payload["workproduct"]["status"] == "WITHDRAWN"

    payload, status = _call(pid, "GET", "notifications", user=actor("viewer"))
    assert status == 200 and payload["channel"] == "IN_APP"
    assert payload["external_delivery"] == "NOT_CONFIGURED"
    _, status = _call(pid, "GET", "completion", user=actor("viewer"))
    assert status == 400
    payload, status = _call(pid, "GET", "completion", query={"member_ids": obj["id"]},
                            user=actor("auditor"))
    assert status == 200 and payload["complete"] is False
    assert payload["certification"] is False and payload["compliant"] is None


def _fake(content: str) -> SimpleNamespace:
    return SimpleNamespace(
        content=content, provider="openai", model="m", token_usage={},
        cost=0, duration_s=0, error=None,
    )


def test_ai_strips_outer_fence_and_keeps_raw_output_hash(tmp_path):
    """AI 候选剥离外层 Markdown 围栏，但溯源保留模型原始输出。"""
    fenced = "```markdown\n" + long_doc() + "\n```"
    FakeClient.response = _fake(fenced)
    obj = asyncio.run(WorkProductAI(WorkProductService(tmp_path), llm_client=FakeClient).generate(
        "Requirement", {"title": "F"}, actor=actor()
    ))
    assert obj["content"] == long_doc().strip()
    prov = obj["metadata"]["ai_provenance"]
    assert prov["raw_output"] == fenced
    assert prov["raw_output_sha256"] == hashlib.sha256(fenced.encode()).hexdigest()


def test_ai_rejects_repetitive_filler_even_when_long_enough(tmp_path):
    """重复填充不能凑详实度：同一行重复出现必须拒绝且不落库。"""
    filler = "## 需求背景\n\n" + ("重复填充不能作为工程细节。" * 30 + "\n") * 4
    content = filler + "\n\n" + long_doc()
    service = WorkProductService(tmp_path)
    FakeClient.response = _fake(content)
    with pytest.raises(AIGenerationError):
        asyncio.run(WorkProductAI(service, llm_client=FakeClient).generate(
            "Requirement", {"title": "R"}, actor=actor()
        ))
    assert service.list() == []


def test_ai_rejects_markdown_table_status_claims(tmp_path):
    """Markdown 表格里的状态声明同样属于未经人工确认的结论。"""
    content = long_doc() + "\n\n| 项 | 值 |\n|---|---|\n| 状态 | APPROVED |"
    service = WorkProductService(tmp_path)
    FakeClient.response = _fake(content)
    with pytest.raises(AIGenerationError):
        asyncio.run(WorkProductAI(service, llm_client=FakeClient).generate(
            "Requirement", {"title": "R"}, actor=actor()
        ))
    assert service.list() == []


def test_ai_rejects_non_chinese_body_and_hollow_section(tmp_path):
    """中文主体占比不足或单章节空洞都应拒绝，而不是补模板兜底。"""
    english = "\n\n".join(
        f"## {heading}\n\n" + "Detailed engineering evidence with interfaces and acceptance criteria. " * 8
        for heading in HEADINGS
    )
    service = WorkProductService(tmp_path)
    FakeClient.response = _fake(english)
    with pytest.raises(AIGenerationError):
        asyncio.run(WorkProductAI(service, llm_client=FakeClient).generate(
            "Requirement", {"title": "R"}, actor=actor()
        ))
    assert service.list() == []

    hollow = long_doc().replace(
        "## 功能需求\n\n" + _body(1), "## 功能需求\n\n简"
    )
    FakeClient.response = _fake(hollow)
    with pytest.raises(AIGenerationError):
        asyncio.run(WorkProductAI(service, llm_client=FakeClient).generate(
            "Requirement", {"title": "R2"}, actor=actor()
        ))
    assert service.list() == []


def test_audit_pack_has_human_index_and_unreferenced_evidence(tmp_path):
    """审核包需含人类可读索引；盘上未被记录引用的原始证据也要如实打包。"""
    service = WorkProductService(tmp_path)
    obj = service.create("Requirement", {"title": "R", "content": long_doc()}, actor=actor())
    artifacts = service.store.root / "objects" / obj["id"] / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    (artifacts / "orphan.bin").write_bytes(b"raw-bytes-without-record")

    path = create_audit_pack(service)
    assert verify_audit_pack(path)["ok"] is True
    rel = f"unreferenced/objects/{obj['id']}/artifacts/orphan.bin"
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        assert rel in names
        index = zf.read("index.html").decode("utf-8")
        assert obj["id"] in index and "人工" in index
        assert "certification=false" in index
        manifest = json.loads(zf.read("manifest.json"))
        assert rel in manifest["entries"]
        extra = json.loads(zf.read("unreferenced-evidence.json"))
        assert extra["entries"] == [rel]


def test_projection_api_exposes_roles_and_requires_edit_permission_for_refresh(monkeypatch, tmp_path):
    """REQ-WP-076/077：API 标明资产角色；刷新是写操作，但只写投影。"""
    pid = _project(monkeypatch, tmp_path)
    payload, status = _call(pid, "POST", "", {
        "object_type": "Requirement", "title": "R", "content": long_doc(),
    }, user=actor())
    assert status == 201
    obj = payload["workproduct"]

    payload, status = _call(pid, "GET", "projections", user=actor("auditor", "auditor-1"))
    assert status == 200 and payload["stale"] is True
    assert {item["role"] for item in payload["roles"]} == {"authority", "projection", "checker", "collector"}

    _, status = _call(pid, "POST", "projections", {}, user=actor("viewer", "viewer-1"))
    assert status == 403
    payload, status = _call(pid, "POST", "projections", {}, user=actor())
    assert status == 200 and payload["stale"] is False and payload["write_back"] is False

    _, status = _call(pid, "PATCH", obj["id"], {"expected_revision": 1, "title": "R2"}, user=actor())
    assert status == 200
    payload, status = _call(pid, "GET", "projections", user=actor("auditor", "auditor-1"))
    assert status == 200 and payload["source_changed"] is True


def test_acceptance_review_api_requires_export_permission(monkeypatch, tmp_path):
    """REQ-WP-205：独立评审记录只能由可导出证据的角色提交，viewer 一律 403。"""
    from datetime import datetime, timedelta, timezone

    pid = _project(monkeypatch, tmp_path)
    started = datetime.now(timezone.utc) - timedelta(minutes=45)
    record = {
        "reviewer": {
            "id": "independent-qm", "role": "quality_manager", "independent": True,
            "attestation": "我未参与本模块的实现，本次评审由我独立完成。",
        },
        "started_at": started.isoformat(),
        "ended_at": datetime.now(timezone.utc).isoformat(),
        "scope": ["AC-32"],
        "steps": [{"action": "复算审核包 manifest", "observed": "一致"}],
        "blockers": [],
        "findings": [{"id": "AC-32", "verdict": "NOT_VERIFIED", "reason": "尚未核对完", "evidence": ""}],
        "artifacts": [{"path": "audit-pack.zip", "sha256": "b" * 64}],
    }

    _, status = _call(pid, "POST", "acceptance-reviews", record, user=actor("viewer", "v-1"))
    assert status == 403
    payload, status = _call(pid, "POST", "acceptance-reviews", record, user=actor("auditor", "a-1"))
    assert status == 201 and payload["review"]["duration_minutes"] >= 44

    payload, status = _call(pid, "GET", "acceptance-reviews", user=actor("auditor", "a-1"))
    assert status == 200 and len(payload["reviews"]) == 1
    assert payload["reviews"][0]["reviewer"] == "independent-qm"
