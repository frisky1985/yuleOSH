"""PRD-facing acceptance gaps beyond the implementation's unit fixtures."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from yuleosh.evidence.audit_pack import create_audit_pack, verify_audit_pack
from yuleosh.evidence.workproduct_ai import AIGenerationError, WorkProductAI
from yuleosh.evidence.workproduct_service import (
    InvalidTransition, TraceError, ValidationError, WorkProductService,
)
from yuleosh.evidence.workproduct_store import IntegrityError


HEADINGS = {
    "Requirement": ("需求背景", "功能需求", "接口与约束", "验收标准", "风险与假设"),
    "DesignItem": ("设计背景", "架构与组件", "接口设计", "数据与控制流", "验证与追踪"),
    "CodeChange": ("变更背景", "实现说明", "接口与兼容性", "验证方案", "风险与回滚"),
    "Architecture": ("架构背景", "组件划分", "接口与交互", "资源与分配", "验证与追踪"),
    "Component": ("组件背景", "实现边界", "接口与数据", "约束与异常", "单元验证"),
    "Review": ("评审范围", "检查依据", "发现与分析", "结论与建议", "后续行动"),
    "TestCase": ("测试目标", "前置条件", "测试数据", "测试步骤", "预期结果", "异常与边界"),
}


# AI 候选会拒绝重复填充，故用互不重复的句子构造详实正文。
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


def document(kind="Requirement"):
    text = "\n\n".join(
        f"## {heading}\n\n{_body(index)}"
        for index, heading in enumerate(HEADINGS[kind])
    )
    if kind == "TestCase":
        text += (
            "\n\n1. 步骤一\n动作：输入合法报文。\n预期：返回 ACK，预期判定可描述为 PASS。"
            "\n2. 步骤二\n动作：输入非法报文。\n预期：拒绝并记录错误码。"
            "\n3. 步骤三\n动作：恢复通信。\n预期：重新同步且保存日志。"
        )
    return text


def actor(role="reviewer", uid=None):
    # PRD v1.1 REQ-WP-006：作者与批准人必须是不同身份，默认按角色区分。
    uid = uid or f"{role}-user"
    return {"user_id": uid, "email": f"{uid}@example.test", "role": role, "attributable": True}


def test_execution_records_provenance_anchors_and_flags_incomplete(tmp_path):
    """REQ-WP-092/093/095/096：执行必须留下 commit、工具版本与环境锚点。"""
    service = WorkProductService(tmp_path)
    case = service.create(
        "TestCase", {"title": "锚点用例", "content": document("TestCase")}, actor=actor("developer")
    )

    run = service.execute_test(
        case["id"], [sys.executable, "-c", "print('ok')"], actor=actor("developer")
    )

    # tmp_path 不是 git 仓库且未声明被测工具版本：必须判为溯源不完整，而不是留空。
    assert run["commit_sha"] == "unknown"
    assert run["provenance_incomplete"] is True
    assert run["execution_mode"] == "REAL"
    assert run["tool_versions"]["python"]
    assert run["tool_versions"]["executable"] == sys.executable
    assert run["env"]["platform"]


def test_execution_with_commit_and_tool_versions_is_provenance_complete(tmp_path):
    """REQ-WP-092/093/096：锚点齐全时才允许被当作可入基线的证据。"""
    service = WorkProductService(tmp_path)
    case = service.create(
        "TestCase", {"title": "完整溯源用例", "content": document("TestCase")}, actor=actor("developer")
    )

    run = service.execute_test(
        case["id"], [sys.executable, "-c", "print('ok')"], actor=actor("developer"),
        commit_sha="abc123def456", tool_versions={"cppcheck": "2.13.0"},
    )

    assert run["commit_sha"] == "abc123def456"
    assert run["tool_versions"]["cppcheck"] == "2.13.0"
    assert run["provenance_incomplete"] is False
    assert run["execution_mode"] == "REAL"


def _approved_case_with_run(service, case_id, dev):
    """先执行建链，再按当前修订完成机器校验、送审与人工批准。"""
    current = service.get(case_id)
    service.machine_check(case_id, current["revision"], actor=dev)
    current = service.get(case_id)
    service.submit(case_id, current["revision"], actor=dev)
    current = service.get(case_id)
    return service.review(
        case_id, current["revision"], "APPROVED",
        comment="人工批准：已核对执行证据", actor=actor("reviewer", "human-2"),
    )


def test_baseline_rejects_case_backed_by_incomplete_provenance_run(tmp_path):
    """REQ-WP-096：执行证据缺 commit/工具版本时，依赖它的成员不得入基线。"""
    service = WorkProductService(tmp_path)
    dev = actor("developer")
    case = service.create(
        "TestCase", {"title": "基线溯源门禁", "content": document("TestCase")}, actor=dev
    )
    run = service.execute_test(case["id"], [sys.executable, "-c", "print('ok')"], actor=dev)
    assert run["provenance_incomplete"] is True
    approved = _approved_case_with_run(service, case["id"], dev)
    assert approved["status"] == "APPROVED"

    with pytest.raises(IntegrityError, match="incomplete-provenance"):
        service.freeze_baseline("BL", [case["id"]], actor=actor("quality_manager", "qm-1"))


def test_baseline_accepts_case_with_complete_provenance_run(tmp_path):
    """对照组：锚点齐全时基线可正常冻结，证明门禁不是一律拒绝。"""
    service = WorkProductService(tmp_path)
    dev = actor("developer")
    case = service.create(
        "TestCase", {"title": "完整溯源可入基线", "content": document("TestCase")}, actor=dev
    )
    service.execute_test(
        case["id"], [sys.executable, "-c", "print('ok')"], actor=dev,
        commit_sha="abc123def456", tool_versions={"cppcheck": "2.13.0"},
    )
    approved = _approved_case_with_run(service, case["id"], dev)
    assert approved["status"] == "APPROVED"

    baseline = service.freeze_baseline("BL", [case["id"]], actor=actor("quality_manager", "qm-1"))

    assert baseline["status"] == "BASELINED"
    assert baseline["members"][0]["object_id"] == case["id"]


CPPCHECK_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<results version="2">
  <errors>
    <error id="arrayIndexOutOfBounds" severity="error" msg="Index out of bounds">
      <location file="src/brake.c" line="42"/>
    </error>
  </errors>
</results>"""

JUNIT_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="unit" tests="2">
    <testcase name="passes" classname="t.A" file="tests/test_a.py" line="10"/>
    <testcase name="skipped" classname="t.A" file="tests/test_a.py" line="20"><skipped/></testcase>
  </testsuite>
</testsuites>"""


def _write_report(project_dir, name, raw):
    (project_dir / "reports").mkdir(exist_ok=True)
    (project_dir / "reports" / name).write_bytes(raw)
    return f"reports/{name}"


def test_external_report_original_is_archived_with_sha_and_parsed_to_source_location(tmp_path):
    """REQ-WP-094/098：报告原件归档 + SHA，解析结果可回指原件文件与行号。"""
    relative = _write_report(tmp_path, "cppcheck.xml", CPPCHECK_XML)
    service = WorkProductService(tmp_path)
    case = service.create(
        "TestCase", {"title": "报告回指", "content": document("TestCase")}, actor=actor("developer")
    )

    run = service.execute_test(
        case["id"], [sys.executable, "-c", "print('ok')"], actor=actor("developer"),
        commit_sha="abc123", tool_versions={"cppcheck": "2.13.0"},
        external_reports=[{"kind": "cppcheck", "path": relative}],
    )

    report = run["external_reports"][0]
    assert report["parsed"] is True
    assert report["parse_error"] is None
    assert report["findings_count"] == 1
    assert report["source_report"] == relative
    assert report["sha256"] == hashlib.sha256(CPPCHECK_XML).hexdigest()
    assert report["tool_version"] == "2.13.0"
    # 原件以原始字节归档，可独立复算
    assert service.read_raw(run["id"], report["artifact"]) == CPPCHECK_XML
    # 解析明细保存在 execution 原件中，并回指文件与行
    execution = json.loads(service.read_raw(run["id"], "execution"))
    finding = execution["external_reports"][0]["findings"][0]
    assert finding["file"] == "src/brake.c"
    assert finding["line"] == 42


def test_junit_skipped_is_not_counted_as_pass(tmp_path):
    """REQ-WP-193 同源原则：未执行不得计为通过。"""
    relative = _write_report(tmp_path, "junit.xml", JUNIT_XML)
    service = WorkProductService(tmp_path)
    case = service.create(
        "TestCase", {"title": "junit 诚实性", "content": document("TestCase")}, actor=actor("developer")
    )

    run = service.execute_test(
        case["id"], [sys.executable, "-c", "print('ok')"], actor=actor("developer"),
        commit_sha="abc123", tool_versions={"pytest": "8.0.0"},
        external_reports=[{"kind": "junit", "path": relative}],
    )

    execution = json.loads(service.read_raw(run["id"], "execution"))
    statuses = [item["status"] for item in execution["external_reports"][0]["findings"]]
    assert statuses == ["PASS", "SKIPPED"]


def test_broken_report_keeps_original_and_records_parse_error(tmp_path):
    """REQ-WP-097：解析失败不得吞掉原件，只记录原因。"""
    broken = b"<results><errors>"
    relative = _write_report(tmp_path, "broken.xml", broken)
    service = WorkProductService(tmp_path)
    case = service.create(
        "TestCase", {"title": "解析失败", "content": document("TestCase")}, actor=actor("developer")
    )

    run = service.execute_test(
        case["id"], [sys.executable, "-c", "print('ok')"], actor=actor("developer"),
        commit_sha="abc123", tool_versions={"cppcheck": "2.13.0"},
        external_reports=[{"kind": "cppcheck", "path": relative}],
    )

    report = run["external_reports"][0]
    assert report["parsed"] is False
    assert report["findings_count"] == 0
    assert "ParseError" in report["parse_error"]
    assert service.read_raw(run["id"], report["artifact"]) == broken


def test_empty_cobertura_is_unmeasured_but_zero_rate_is_measured(tmp_path):
    """REQ-WP-194：报告可解析不等于有覆盖率指标，真实零率仍是测量值。"""
    service = WorkProductService(tmp_path)
    case = service.create(
        "TestCase", {"title": "覆盖率测量状态", "content": document("TestCase")}, actor=actor("developer")
    )
    empty = _write_report(tmp_path, "empty-cobertura.xml", b"<coverage/>")
    zero = _write_report(
        tmp_path, "zero-cobertura.xml",
        b'<coverage><class name="zero" filename="zero.c" line-rate="0" branch-rate="0"/></coverage>',
    )

    empty_run = service.execute_test(
        case["id"], [sys.executable, "-c", "print('empty')"], actor=actor("developer"),
        external_reports=[{"kind": "cobertura", "path": empty}],
    )
    zero_run = service.execute_test(
        case["id"], [sys.executable, "-c", "print('zero')"], actor=actor("developer"),
        external_reports=[{"kind": "cobertura", "path": zero}],
    )

    assert empty_run["external_reports"][0]["parsed"] is True
    assert empty_run["external_reports"][0]["measurement_status"] == "UNMEASURED"
    assert zero_run["external_reports"][0]["measurement_status"] == "MEASURED"

    for index, rate in enumerate(("0", "0.5")):
        root_report = _write_report(
            tmp_path, f"root-{index}.xml",
            f'<coverage line-rate="{rate}" branch-rate="{rate}"/>'.encode(),
        )
        root_run = service.execute_test(
            case["id"], [sys.executable, "-c", "print('root')"], actor=actor("developer"),
            external_reports=[{"kind": "cobertura", "path": root_report}],
        )
        assert root_run["external_reports"][0]["measurement_status"] == "MEASURED"


def test_external_report_rejects_path_escape_missing_file_and_unknown_kind(tmp_path):
    """REQ-WP-094：报告路径必须落在项目内，且类型受白名单限制。"""
    service = WorkProductService(tmp_path)
    case = service.create(
        "TestCase", {"title": "路径防护", "content": document("TestCase")}, actor=actor("developer")
    )
    argv = [sys.executable, "-c", "print('ok')"]

    with pytest.raises(ValidationError, match="escapes project"):
        service.execute_test(
            case["id"], argv, actor=actor("developer"),
            external_reports=[{"kind": "cppcheck", "path": "../outside.xml"}],
        )
    with pytest.raises(FileNotFoundError):
        service.execute_test(
            case["id"], argv, actor=actor("developer"),
            external_reports=[{"kind": "cppcheck", "path": "reports/missing.xml"}],
        )
    with pytest.raises(ValidationError, match="unsupported external report kind"):
        service.execute_test(
            case["id"], argv, actor=actor("developer"),
            external_reports=[{"kind": "unknown", "path": "reports/x.xml"}],
        )


def test_audit_pack_detects_tampered_external_report_original(tmp_path):
    """AC-27：审核包复算必须能发现报告原件被改动。"""
    from yuleosh.evidence.audit_pack import create_audit_pack, verify_audit_pack

    relative = _write_report(tmp_path, "cppcheck.xml", CPPCHECK_XML)
    service = WorkProductService(tmp_path)
    case = service.create(
        "TestCase", {"title": "审核包报告复算", "content": document("TestCase")}, actor=actor("developer")
    )
    run = service.execute_test(
        case["id"], [sys.executable, "-c", "print('ok')"], actor=actor("developer"),
        commit_sha="abc123", tool_versions={"cppcheck": "2.13.0"},
        external_reports=[{"kind": "cppcheck", "path": relative}],
    )
    report = run["external_reports"][0]
    pack = create_audit_pack(service)
    assert verify_audit_pack(pack)["ok"] is True

    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(pack) as source, zipfile.ZipFile(tampered, "w") as target:
        for item in source.infolist():
            raw = source.read(item.filename)
            if item.filename.endswith(report["artifact"]):
                raw = raw.replace(b'line="42"', b'line="99"')
            target.writestr(item, raw)

    with pytest.raises(Exception):
        verify_audit_pack(tampered)


def test_execution_mode_must_be_declared_and_non_real_cannot_enter_baseline(tmp_path):
    """REQ-WP-190/191：执行性质必须显式声明，非 REAL 不得进入基线。"""
    service = WorkProductService(tmp_path)
    dev = actor("developer")
    case = service.create(
        "TestCase", {"title": "边界标注", "content": document("TestCase")}, actor=dev
    )

    with pytest.raises(ValidationError, match="invalid execution_mode"):
        service.execute_test(
            case["id"], [sys.executable, "-c", "print('ok')"], actor=dev,
            execution_mode="PRETEND",
        )

    run = service.execute_test(
        case["id"], [sys.executable, "-c", "print('ok')"], actor=dev,
        commit_sha="abc123", tool_versions={"pytest": "8.0.0"}, execution_mode="SIMULATED",
    )
    assert run["execution_mode"] == "SIMULATED"
    approved = _approved_case_with_run(service, case["id"], dev)
    assert approved["status"] == "APPROVED"

    with pytest.raises(IntegrityError, match="non-real execution"):
        service.freeze_baseline("BL", [case["id"]], actor=actor("quality_manager", "qm-1"))


def test_missing_tool_is_flagged_unavailable_and_never_pass(tmp_path):
    """REQ-WP-193：工具缺失不得记为 PASS，也不得淡化处理。"""
    service = WorkProductService(tmp_path)
    dev = actor("developer")
    case = service.create(
        "TestCase", {"title": "工具缺失", "content": document("TestCase")}, actor=dev
    )

    run = service.execute_test(
        case["id"], ["/nonexistent/tool-xyz"], actor=dev,
        commit_sha="abc123", tool_versions={"tool": "0.0"},
    )

    assert run["tool_status"] == "TOOL_UNAVAILABLE"
    assert run["execution_status"] == "ERROR"
    assert run["execution_status"] != "PASS"


def test_audit_pack_lists_non_real_executions_separately(tmp_path):
    """REQ-WP-195：审核包必须单列非真实执行项。"""
    from yuleosh.evidence.audit_pack import create_audit_pack

    service = WorkProductService(tmp_path)
    dev = actor("developer")
    case = service.create(
        "TestCase", {"title": "非真实清单", "content": document("TestCase")}, actor=dev
    )
    run = service.execute_test(
        case["id"], [sys.executable, "-c", "print('ok')"], actor=dev,
        commit_sha="abc123", tool_versions={"pytest": "8.0.0"}, execution_mode="STUBBED",
    )

    pack = create_audit_pack(service)
    with zipfile.ZipFile(pack) as zf:
        listed = json.loads(zf.read("non-real-executions.json"))

    assert listed["count"] == 1
    assert listed["items"][0]["object_id"] == run["id"]
    assert listed["items"][0]["execution_mode"] == "STUBBED"
    assert "不构成质量或合规结论" in listed["statement"]


def test_queue_expands_to_ten_categories_with_ai_and_bp_signals(tmp_path):
    """REQ-WP-120/125/126/128：队列恒含 10 类，AI 未复核与 BP 未映射可被单独筛出。"""
    service = WorkProductService(tmp_path)
    dev = actor("developer")
    ai_item = service.create("Requirement", {
        "title": "AI 候选", "content": document("Requirement"),
        "metadata": {"ai_provenance": {"provider": "p", "model": "m"}},
    }, actor=dev)
    mapped = service.create("Requirement", {
        "title": "已映射需求", "content": document("Requirement"),
        "process_area": "SWE.1", "bp": "SWE.1.BP1",
    }, actor=dev)

    queue = service.exception_queue()

    assert set(queue["counts"]) == {
        "EVIDENCE_INTEGRITY", "STALE", "TEST_FAILED", "CHECK_FAILED",
        "REJECTED", "TRACE_DRIFT", "MISSING_TRACE", "REVIEW_PENDING",
        "AI_UNREVIEWED", "BP_UNMAPPED",
    }
    assert len(queue["counts"]) == 10

    by_category = {}
    for item in queue["items"]:
        by_category.setdefault(item["category"], []).append(item["object_id"])

    assert ai_item["id"] in by_category["AI_UNREVIEWED"]
    assert ai_item["id"] in by_category["BP_UNMAPPED"]
    # 已声明映射的对象不应再报 BP_UNMAPPED
    assert mapped["id"] not in by_category.get("BP_UNMAPPED", [])
    # 每一项都必须能定位到对象，便于一键跳转原始证据
    assert all(item.get("object_id") for item in queue["items"])


def test_queue_flags_incomplete_provenance_under_integrity(tmp_path):
    """REQ-WP-127：溯源不完整的执行归入 EVIDENCE_INTEGRITY，不新增类别。"""
    service = WorkProductService(tmp_path)
    dev = actor("developer")
    case = service.create(
        "TestCase", {"title": "溯源缺失", "content": document("TestCase")}, actor=dev
    )
    run = service.execute_test(case["id"], [sys.executable, "-c", "print('ok')"], actor=dev)
    assert run["provenance_incomplete"] is True

    queue = service.exception_queue()
    integrity_ids = [
        item["object_id"] for item in queue["items"]
        if item["category"] == "EVIDENCE_INTEGRITY"
    ]
    assert run["id"] in integrity_ids


def test_author_cannot_approve_own_work_product(tmp_path):
    """REQ-WP-006/007：作者不得批准自己的对象，违反即拒绝。"""
    service = WorkProductService(tmp_path)
    # 使用同时具备评审权限的角色，确保拦截来自 SoD 而非角色权限。
    author = actor("quality_manager", "qm-same")
    req = service.create(
        "Requirement", {"title": "SoD", "content": document("Requirement")}, actor=author
    )
    service.machine_check(req["id"], 1, actor=author)
    service.submit(req["id"], 1, actor=author)

    with pytest.raises(PermissionError, match="SoD"):
        service.review(req["id"], 1, "APPROVED", "自己批准自己", actor=author)
    denial = next(event for event in service.events(req["id"]) if event["event_type"] == "sod-review-denied")
    assert denial["actor"] == "qm-same" and denial["revision"] == 1
    assert denial["details"]["reason"] == "AUTHOR_SELF_APPROVAL"
    assert service.get(req["id"])["status"] == "READY_FOR_REVIEW"


def test_sod_exemption_requires_admin_reason_and_future_expiry(tmp_path):
    """REQ-WP-008：只有 admin 能登记，理由、作者与未来有效期均不可省略。"""
    service = WorkProductService(tmp_path)
    author = actor("quality_manager", "qm-same")
    req = service.create(
        "Requirement", {"title": "SoD", "content": document("Requirement")}, actor=author,
    )
    args = (req["id"], 1, "qm-same", "组织批准的兼任", "2999-01-01T00:00:00+00:00")
    with pytest.raises(PermissionError, match="admin"):
        service.register_sod_exemption(*args, actor=actor("reviewer", "reviewer-1"))
    for placeholder in ("ai", "system", "local"):
        with pytest.raises(PermissionError, match="attributable"):
            service.register_sod_exemption(*args, actor=actor("admin", placeholder))
    with pytest.raises(ValidationError, match="reason"):
        service.register_sod_exemption(req["id"], 1, "qm-same", "", args[-1], actor=actor("admin", "admin-1"))
    with pytest.raises(ValidationError, match="expires_at"):
        service.register_sod_exemption(
            req["id"], 1, "qm-same", "已过期", "2000-01-01T00:00:00+00:00",
            actor=actor("admin", "admin-1"),
        )


def test_sod_exemption_allows_only_scoped_approval_and_enters_audit_pack(tmp_path):
    """REQ-WP-008/AC-22：有效豁免允许该修订自批，并作为独立审核材料保留。"""
    service = WorkProductService(tmp_path)
    author = actor("quality_manager", "qm-same")
    req = service.create(
        "Requirement", {"title": "SoD", "content": document("Requirement")}, actor=author,
    )
    service.machine_check(req["id"], 1, actor=author)
    service.submit(req["id"], 1, actor=author)
    exemption = service.register_sod_exemption(
        req["id"], 1, "qm-same", "组织批准的紧急兼任", "2999-01-01T00:00:00+00:00",
        actor=actor("admin", "admin-1"),
    )

    assert exemption["scope"] == {"object_id": req["id"], "revision": 1, "author_id": "qm-same"}
    assert exemption["approved_by"] == "admin-1"
    assert service.sod_exemptions(req["id"])[0]["id"] == exemption["id"]
    approved = service.review(req["id"], 1, "APPROVED", "在豁免范围内完成独立内容核对", actor=author)
    assert approved["reviews"][-1]["sod_exemption_id"] == exemption["id"]
    assert service.review_signature_state(req["id"])["reviews"][-1]["signature_valid"] is True
    assert any(event["event_type"] == "sod-exemption-registered" for event in service.events(req["id"]))

    pack = create_audit_pack(service)
    with zipfile.ZipFile(pack) as archive:
        listed = json.loads(archive.read("sod-exemptions.json"))
        index = archive.read("index.html").decode("utf-8")
    assert listed["count"] == 1
    assert listed["items"][0]["reason"] == "组织批准的紧急兼任"
    assert listed["items"][0]["approved_by"] == "admin-1"
    assert listed["items"][0]["event_sha256"]
    assert "SoD 豁免" in index and "组织批准的紧急兼任" in index
    assert verify_audit_pack(pack)["ok"] is True


def test_sod_exemption_cannot_cross_object_revision_or_expiry(tmp_path, monkeypatch):
    """REQ-WP-006/008：豁免不扩散到其他对象、后续修订或过期后的批准。"""
    service = WorkProductService(tmp_path)
    author = actor("quality_manager", "qm-same")
    req = service.create("Requirement", {"title": "R1", "content": document()}, actor=author)
    other = service.create("Requirement", {"title": "R2", "content": document()}, actor=author)
    for item in (req, other):
        service.machine_check(item["id"], 1, actor=author)
        service.submit(item["id"], 1, actor=author)
    service.register_sod_exemption(
        req["id"], 1, "qm-same", "仅限 R1 rev1", "2999-01-01T00:00:00+00:00",
        actor=actor("admin", "admin-1"),
    )
    with pytest.raises(PermissionError, match="SoD"):
        service.review(other["id"], 1, "APPROVED", "不应套用其他对象豁免", actor=author)

    service.review(req["id"], 1, "APPROVED", "首次豁免批准", actor=author)
    changed = service.update(req["id"], {"title": "R1 rev2"}, 1, actor=author)
    service.machine_check(req["id"], changed["revision"], actor=author)
    service.submit(req["id"], changed["revision"], actor=author)
    with pytest.raises(PermissionError, match="SoD"):
        service.review(req["id"], 2, "APPROVED", "旧豁免不得覆盖新修订", actor=author)

    service.register_sod_exemption(
        req["id"], 2, "qm-same", "rev2 限时兼任", "2999-01-01T00:00:00+00:00",
        actor=actor("admin", "admin-1"),
    )

    import yuleosh.evidence.workproduct_service as service_module

    class ExpiredClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(3000, 1, 1, tzinfo=timezone.utc)

    monkeypatch.setattr(service_module, "datetime", ExpiredClock)
    with pytest.raises(PermissionError, match="SoD"):
        service.review(req["id"], 2, "APPROVED", "过期豁免不得生效", actor=author)


def test_sod_exemption_expiry_is_rechecked_under_store_lock(tmp_path, monkeypatch):
    """REQ-WP-007/008：预检后到提交前过期的豁免不得获批，且拒绝留痕。"""
    service = WorkProductService(tmp_path)
    author = actor("quality_manager", "qm-same")
    req = service.create("Requirement", {"title": "锁内复核", "content": document()}, actor=author)
    service.machine_check(req["id"], 1, actor=author)
    service.submit(req["id"], 1, actor=author)
    exemption = service.register_sod_exemption(
        req["id"], 1, "qm-same", "提交窗口内过期", "2999-01-01T00:00:00+00:00",
        actor=actor("admin", "admin-1"),
    )

    import yuleosh.evidence.workproduct_service as service_module

    class CrossingClock(datetime):
        calls = 0

        @classmethod
        def now(cls, tz=None):
            cls.calls += 1
            year = 2026 if cls.calls == 1 else 3000
            return datetime(year, 1, 1, tzinfo=timezone.utc)

    monkeypatch.setattr(service_module, "datetime", CrossingClock)
    with pytest.raises(PermissionError, match="SoD"):
        service.review(req["id"], 1, "APPROVED", "提交时豁免已过期", actor=author)
    assert CrossingClock.calls >= 2, "有效期必须在事务锁内再次检查"
    denial = next(event for event in service.events(req["id"])
                  if event["event_type"] == "sod-review-denied")
    assert denial["details"]["exemption_id"] == exemption["id"]
    assert service.get(req["id"])["status"] == "READY_FOR_REVIEW"


def test_baseline_warns_when_freezer_authored_every_member(tmp_path):
    """REQ-WP-009：冻结人兼任全部成员作者时，基线详情必须显式提示。"""
    service = WorkProductService(tmp_path)
    first = _approved(service)
    second = _approved(service)
    freezer = actor("quality_manager", "developer-user")

    baseline = service.freeze_baseline("作者集中风险", [first["id"], second["id"]], actor=freezer)

    assert baseline["sod_warnings"][0]["code"] == "FREEZER_AUTHORED_ALL_MEMBERS"
    assert "全部成员" in baseline["sod_warnings"][0]["message"]
    detail = service.get(baseline["id"])
    assert detail["sod_warnings"] == baseline["sod_warnings"]


def test_review_decision_carries_verifiable_signature(tmp_path):
    """REQ-WP-044/045/046：决策带可离线验签的签名，且状态可查。"""
    service = WorkProductService(tmp_path)
    dev = actor("developer")
    req = service.create(
        "Requirement", {"title": "签名", "content": document("Requirement")}, actor=dev
    )
    service.machine_check(req["id"], 1, actor=dev)
    service.submit(req["id"], 1, actor=dev)
    approved = service.review(req["id"], 1, "APPROVED", "人工批准", actor=actor("reviewer"))

    review = approved["reviews"][-1]
    assert review["decision_signature"]["signature"]
    assert review["decision_signature"]["kind"] == "workproduct-review"

    state = service.review_signature_state(req["id"])
    assert state["reviews"][-1]["signed"] is True
    assert state["reviews"][-1]["signature_valid"] is True
    assert state["reviews"][-1]["signer_role"] == "reviewer"


def test_tampered_decision_content_invalidates_signature(tmp_path):
    """REQ-WP-047：决策内容事后变化，签名必须判定无效。"""
    from yuleosh.desktop import signature as signing

    service = WorkProductService(tmp_path)
    dev = actor("developer")
    req = service.create(
        "Requirement", {"title": "篡改验签", "content": document("Requirement")}, actor=dev
    )
    service.machine_check(req["id"], 1, actor=dev)
    service.submit(req["id"], 1, actor=dev)
    approved = service.review(req["id"], 1, "APPROVED", "原始意见", actor=actor("reviewer"))

    review = dict(approved["reviews"][-1])
    review["comment"] = "被篡改的批准意见"
    body = {
        k: v for k, v in review.items()
        if k not in ("signature", "decision_signature")
    }
    state = signing.state(
        review["decision_signature"], body, ("signature", "decision_signature")
    )

    assert state["signature_valid"] is False
    assert state["content_changed"] is True


def test_audit_index_distinguishes_unmeasured_coverage_from_real_zero():
    """REQ-WP-194：离线索引中的缺失指标不是 None、空白或伪造的 0。"""
    from yuleosh.evidence.audit_pack import _index_html, _prd_status

    index = _index_html([], {"processes": {
        "MISSING": {"coverage_pct": None},
        "ZERO": {"coverage_pct": 0},
    }}, [], [], _prd_status()).decode("utf-8")
    assert "<td>未测量</td>" in index
    assert "<td>0</td>" in index
    assert "<td>None</td>" not in index
    assert "未记录签名" in index
    assert "没有有效签名" not in index


def test_unavailable_signer_marks_unsigned_and_baseline_rejects_approval(tmp_path, monkeypatch):
    """REQ-WP-048/049：签名器不可用须显式留痕，且批准不得纳入基线。"""
    service = WorkProductService(tmp_path)
    dev = actor("developer")
    req = service.create(
        "Requirement", {"title": "无签名", "content": document("Requirement")}, actor=dev
    )
    service.machine_check(req["id"], 1, actor=dev)
    service.submit(req["id"], 1, actor=dev)

    def unavailable(*args, **kwargs):
        raise RuntimeError("signing key unavailable")

    monkeypatch.setattr("yuleosh.evidence.workproduct_service.signing.build", unavailable)
    approved = service.review(req["id"], 1, "APPROVED", "批准", actor=actor("reviewer"))
    signature = approved["reviews"][-1]["decision_signature"]
    assert approved["status"] == "APPROVED"
    assert signature["status"] == "unsigned"
    assert signature["unsigned"] is True
    assert "signing key unavailable" in signature["reason"]
    assert "signature" not in signature

    state = service.review_signature_state(req["id"])["reviews"][-1]
    assert state["signed"] is False
    assert state["signature_status"] == "unsigned"
    assert state["unsigned_reason"] == signature["reason"]

    pack = create_audit_pack(service)
    with zipfile.ZipFile(pack) as archive:
        index = archive.read("index.html").decode("utf-8")
    assert "unsigned" in index
    assert "signing key unavailable" in index

    with pytest.raises(IntegrityError, match="decision signature"):
        service.freeze_baseline(
            "BL", [req["id"]], actor=actor("quality_manager", "qm-1")
        )


def _fake_ai_client(text):
    class Client:
        @classmethod
        async def call(cls, **kwargs):
            return SimpleNamespace(
                content=text, provider="test", model="detailed-model",
                token_usage={"total": 10}, cost=0.0, duration_s=0.1, error=None,
            )
    return Client


def test_ai_draft_is_isolated_and_requires_human_takeover(tmp_path):
    """REQ-WP-024/025/026：AI 草稿独立状态、机器校验不等于接管、必须人工接管。"""
    service = WorkProductService(tmp_path)
    dev = actor("developer")
    draft = asyncio.run(WorkProductAI(service, _fake_ai_client(document("Requirement"))).generate(
        "Requirement", {"title": "AI 需求", "context": "真实约束"}, actor=dev,
    ))

    assert draft["status"] == "AI_DRAFT"
    # 不能直接送审
    with pytest.raises(Exception):
        service.submit(draft["id"], draft["revision"], actor=dev)
    # 机器校验不改变 AI_DRAFT 状态
    checked = service.machine_check(draft["id"], draft["revision"], actor=dev)
    assert checked["status"] == "AI_DRAFT"
    # 队列可单独筛出未复核的 AI 材料
    queue = service.exception_queue()
    assert any(
        item["category"] == "AI_UNREVIEWED" and item["object_id"] == draft["id"]
        for item in queue["items"]
    )
    # 人工接管后转为普通 DRAFT
    taken = service.takeover_ai_draft(draft["id"], checked["revision"], actor=dev)
    assert taken["status"] == "DRAFT"
    queue = service.exception_queue()
    assert not any(
        item["category"] == "AI_UNREVIEWED" and item["object_id"] == draft["id"]
        for item in queue["items"]
    )


def test_ai_draft_takeover_requires_attributable_human(tmp_path):
    """REQ-WP-026：AI 草稿不能被非人类身份接管。"""
    service = WorkProductService(tmp_path)
    dev = actor("developer")
    draft = asyncio.run(WorkProductAI(service, _fake_ai_client(document("Requirement"))).generate(
        "Requirement", {"title": "AI 需求", "context": "真实约束"}, actor=dev,
    ))

    with pytest.raises(PermissionError):
        service.takeover_ai_draft(
            draft["id"], draft["revision"],
            actor={"user_id": "ai", "role": "developer", "attributable": True},
        )


def test_editing_ai_draft_counts_as_human_takeover(tmp_path):
    """REQ-WP-026：编辑即视为人工接管，状态回落 DRAFT。"""
    service = WorkProductService(tmp_path)
    dev = actor("developer")
    draft = asyncio.run(WorkProductAI(service, _fake_ai_client(document("Requirement"))).generate(
        "Requirement", {"title": "AI 需求", "context": "真实约束"}, actor=dev,
    ))

    edited = service.update(
        draft["id"], {"content": document("Requirement") + "\n\n人工补充验收约束。"},
        draft["revision"], actor=dev,
    )

    assert edited["status"] == "DRAFT"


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
    # REQ-WP-024：AI 生成物以 AI_DRAFT 独立入库，与人工草稿区分。
    assert candidate["status"] == "AI_DRAFT"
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


def test_corrupt_issue_is_reported_without_hiding_other_defects(tmp_path, monkeypatch):
    """单个损坏的问题记录必须上报为证据完整性异常，其余记录照常可见。"""
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path))
    project = tmp_path / "p"
    project.mkdir()
    (project / "project.json").write_text(json.dumps({"id": "p", "name": "P"}), encoding="utf-8")
    service = WorkProductService(project, project_id="p")
    defect = service.create_defect({"title": "ok", "description": "valid"}, actor=actor("developer"))
    issue_dir = project / ".osh" / "issues"
    (issue_dir / "BROKEN.json").write_text("{not json", encoding="utf-8")

    from yuleosh.desktop import issues
    report = issues.scan_issues("p")
    assert [entry["id"] for entry in report["integrity_errors"]] == ["BROKEN"]
    assert defect["metadata"]["issue_id"] in [entry["id"] for entry in report["issues"]]

    queue = service.exception_queue()
    integrity = [item for item in queue["items"] if item["category"] == "EVIDENCE_INTEGRITY"]
    assert any(item["object_id"] == "BROKEN" for item in integrity)


def test_aspice_view_drills_down_to_bp_and_never_hides_empty_bp(tmp_path):
    """AC-28：过程域 → BP → 证据三层下钻；无证据 BP 如实显示而非隐藏。"""
    service = WorkProductService(tmp_path)
    req = service.create("Requirement", {
        "title": "R", "content": document(), "process_area": "SWE.1", "bp": "SWE.1.BP1",
    }, actor=actor("developer"))

    swe1 = service.aspice_mapping()["processes"]["SWE.1"]
    by_id = {bp["id"]: bp for bp in swe1["bps"]}
    assert by_id["SWE.1.BP1"]["evidence_count"] == 1
    assert by_id["SWE.1.BP1"]["evidence"][0]["object_id"] == req["id"]
    empty = [bp for bp in swe1["bps"] if bp["id"] != "SWE.1.BP1"]
    assert empty, "profile 中 SWE.1 应有多个 BP"
    assert all(bp["missing"] and bp["gap"].startswith("无证据") for bp in empty)
    assert swe1["bp_with_evidence"] == 1
    assert swe1["coverage_pct"] < 100
    assert any("无证据" in gap["message"] for gap in swe1["gaps"])
    assert swe1["certification"] is False and swe1["compliant"] is None


def test_man3_maps_existing_project_assets_without_new_objects(tmp_path, monkeypatch):
    """AC-29：MAN.3 复用项目计划/里程碑/风险/问题记录，不另造项目管理对象。"""
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path))
    project = tmp_path / "p"
    project.mkdir()
    (project / "project.json").write_text(json.dumps({"id": "p", "name": "P"}), encoding="utf-8")
    service = WorkProductService(project, project_id="p")
    (project / "docs").mkdir()
    (project / "docs" / "project-plan.md").write_text("# 项目计划\n\n真实计划内容。\n", encoding="utf-8")
    (project / ".osh" / "project").mkdir(parents=True)
    (project / ".osh" / "project" / "milestones.json").write_text(json.dumps([
        {"id": "MS-1", "title": "里程碑一", "status": "in_progress", "target_date": "2027-01-01"},
        {"id": "MS-2", "title": "里程碑二", "status": "not_started", "target_date": "2027-02-01"},
    ]), encoding="utf-8")
    (project / ".osh" / "risks").mkdir(parents=True)
    (project / ".osh" / "risks" / "RSK-1.json").write_text(json.dumps({
        "id": "RSK-1", "description": "进度风险", "status": "open", "level": "medium",
    }), encoding="utf-8")
    defect = service.create_defect({"title": "进度偏差", "description": "里程碑延期"}, actor=actor("developer"))

    man3 = service.aspice_mapping()["processes"]["MAN.3"]
    by_id = {bp["id"]: bp for bp in man3["bps"]}
    assert by_id["MAN.3.BP1"]["evidence"][0]["path"] == "docs/project-plan.md"
    assert by_id["MAN.3.BP1"]["evidence"][0]["sha256"]
    assert {item["id"] for item in by_id["MAN.3.BP3"]["evidence"]} == {"MS-1", "MS-2"}
    assert [item["id"] for item in by_id["MAN.3.BP2"]["evidence"]] == ["MS-1"]
    bp4_kinds = {item["kind"] for item in by_id["MAN.3.BP4"]["evidence"]}
    assert bp4_kinds == {"risk", "issue_record"}
    assert any(item.get("object_id") == defect["id"] for item in by_id["MAN.3.BP4"]["evidence"])
    allowed = {"project_file", "milestone", "milestone_progress", "risk", "issue_record"}
    assert all(item["kind"] in allowed for bp in man3["bps"] for item in bp["evidence"])


def test_bp_catalog_comes_from_versioned_profile_file(tmp_path):
    """REQ-WP-137：BP 清单必须来自 profile 文件，换文件即换清单。"""
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "custom.yaml").write_text(
        "swe.1:\n"
        "  id: \"SWE.1\"\n"
        "  title: \"自定义 SWE.1\"\n"
        "  base_practices:\n"
        "    - id: \"SWE.1.BP9\"\n"
        "      title: \"自定义实践\"\n"
        "      output_evidence:\n"
        "        - type: \"document\"\n"
        "          path: \"docs/custom.md\"\n",
        encoding="utf-8",
    )
    view = WorkProductService(tmp_path / "project").aspice_mapping(profile_dir=profiles)
    swe1 = view["processes"]["SWE.1"]
    assert [bp["id"] for bp in swe1["bps"]] == ["SWE.1.BP9"]
    assert swe1["bp_count"] == 1
    assert view["processes"]["MAN.3"]["bp_count"] == 0
    assert any("BP 定义文件" in gap["message"] for gap in view["processes"]["MAN.3"]["gaps"])
    assert view["bp_catalog"]["source_files"] == ["custom.yaml"]


def test_audit_pack_carries_bp_level_aspice_coverage(tmp_path):
    """REQ-WP-139：BP 级覆盖结果随审核包离线可读。"""
    service = WorkProductService(tmp_path)
    service.create("Requirement", {
        "title": "R", "content": document(), "process_area": "SWE.1", "bp": "SWE.1.BP1",
    }, actor=actor("developer"))
    path = create_audit_pack(service)
    with zipfile.ZipFile(path) as zf:
        aspice = json.loads(zf.read("aspice.json"))
    assert "MAN.3" in aspice["processes"]
    swe1 = aspice["processes"]["SWE.1"]
    assert any(bp["id"] == "SWE.1.BP1" and bp["evidence_count"] == 1 for bp in swe1["bps"])
    assert all("bps" in process for process in aspice["processes"].values())


def _approved(service, kind="Requirement"):
    obj = service.create(kind, {"title": f"approved-{kind}", "content": document(kind)},
                         actor=actor("developer"))
    service.machine_check(obj["id"], 1, actor=actor("developer"))
    service.submit(obj["id"], 1, actor=actor("developer"))
    return service.review(obj["id"], 1, "APPROVED", "人工确认", actor=actor("reviewer", "reviewer-1"))


def test_architecture_and_component_are_machine_checked_documents(tmp_path):
    """REQ-WP-016：新增架构/组件对象按详实文档受机器校验，并可映射到 BP。"""
    service = WorkProductService(tmp_path)
    cases = {"Architecture": ("SWE.2", "SWE.2.BP1"), "Component": ("SWE.3", "SWE.3.BP1")}
    for kind, (area, bp) in cases.items():
        obj = service.create(kind, {
            "title": kind, "content": document(kind), "process_area": area, "bp": bp,
        }, actor=actor("developer"))
        assert obj["object_type"] == kind
        checked = service.machine_check(obj["id"], 1, actor=actor("developer"))
        assert checked["machine_check"]["ok"] is True

    short = service.create("Architecture", {"title": "短", "content": "# 架构背景\n\n不完整"},
                           actor=actor("developer"))
    failed = service.machine_check(short["id"], 1, actor=actor("developer"))
    assert failed["machine_check"]["ok"] is False


def test_release_only_references_frozen_baselines(tmp_path):
    """REQ-WP-018：Release 只引用已冻结基线，并固定成员修订快照。"""
    service = WorkProductService(tmp_path)
    approved = _approved(service)
    baseline = service.freeze_baseline("BL-1", [approved["id"]], actor=actor("admin", "admin-1"))
    base_payload = {"title": "R", "target_env": "AUTOSAR", "release_notes": "首发"}

    for baseline_ids in ([], ["NOPE"], [baseline["id"], baseline["id"]], [approved["id"]]):
        with pytest.raises(ValidationError):
            service.create("Release", {**base_payload, "baseline_ids": baseline_ids},
                           actor=actor("developer"))

    release = service.create("Release", {
        **base_payload, "baseline_ids": [baseline["id"]],
    }, actor=actor("developer"))
    resolved = release["metadata"]["release"]["baselines"][0]
    assert resolved["baseline_id"] == baseline["id"]
    assert resolved["members"][0] == {
        "object_id": approved["id"], "revision": approved["revision"],
        "sha256": approved["sha256"],
    }
    with pytest.raises(ValidationError):
        service.update(release["id"], {"baseline_ids": [approved["id"]]}, 1,
                       actor=actor("developer"))


def test_design_layer_and_no_parallel_design_expression(tmp_path):
    """REQ-WP-017：design_layer 取值受控，且同一需求不得并行表达两套设计。"""
    service = WorkProductService(tmp_path)
    with pytest.raises(ValidationError):
        service.create("DesignItem", {
            "title": "D", "content": document("DesignItem"),
            "metadata": {"design_layer": "layered"},
        }, actor=actor("developer"))

    design = service.create("DesignItem", {
        "title": "D", "content": document("DesignItem"),
        "metadata": {"design_layer": "architecture"},
    }, actor=actor("developer"))
    requirement = service.create("Requirement", {
        "title": "R", "content": document(),
    }, actor=actor("developer"))
    service.link(requirement["id"], design["id"], 1, actor=actor("developer"))

    architecture = service.create("Architecture", {
        "title": "A", "content": document("Architecture"),
    }, actor=actor("developer"))
    current = service.get(requirement["id"])
    with pytest.raises(TraceError):
        service.link(requirement["id"], architecture["id"], current["revision"],
                     actor=actor("developer"))


def test_extended_types_enter_bp_view_and_unmapped_queue(tmp_path):
    """REQ-WP-019：新类型同样进入 BP 视图；缺映射时进入 BP_UNMAPPED。"""
    service = WorkProductService(tmp_path)
    architecture = service.create("Architecture", {
        "title": "A", "content": document("Architecture"),
        "process_area": "SWE.2", "bp": "SWE.2.BP1",
    }, actor=actor("developer"))
    unmapped = service.create("Component", {
        "title": "C", "content": document("Component"),
    }, actor=actor("developer"))

    swe2 = service.aspice_mapping()["processes"]["SWE.2"]
    bp = next(item for item in swe2["bps"] if item["id"] == "SWE.2.BP1")
    assert any(entry.get("object_id") == architecture["id"] for entry in bp["evidence"])

    queue = service.exception_queue()
    unmapped_ids = {item["object_id"] for item in queue["items"]
                    if item["category"] == "BP_UNMAPPED"}
    assert unmapped["id"] in unmapped_ids
    assert architecture["id"] not in unmapped_ids


def test_projection_staleness_never_writes_back_to_authority(tmp_path):
    """AC-25：对象变化令投影过期；仍以对象存储为准，不能反向修正。"""
    from yuleosh.evidence.workproduct_projections import MARKDOWN_PATH

    service = WorkProductService(tmp_path)
    requirement = service.create("Requirement", {
        "title": "原始需求", "content": document(), "process_area": "SWE.1", "bp": "SWE.1.BP1",
    }, actor=actor("developer"))
    generated = service.refresh_projections()
    assert generated["stale"] is False
    assert generated["write_back"] is False
    assert {item["role_label"] for item in generated["roles"]} == {
        "权威", "投影", "校验器", "采集器",
    }

    updated = service.update(requirement["id"], {"title": "对象存储中的新标题"}, 1,
                             actor=actor("developer"))
    status = service.projection_status()
    assert status["source_changed"] is True
    assert all(item["stale"] for item in status["artifacts"])
    assert service.get(requirement["id"])["title"] == "对象存储中的新标题"
    # 旧投影仍保留旧内容，状态检查不会偷偷重建或回写任何一侧。
    assert "原始需求" in (tmp_path / MARKDOWN_PATH).read_text(encoding="utf-8")
    assert updated["revision"] == 2


def test_markdown_excel_and_kg_tampering_is_detected_without_store_mutation(tmp_path):
    """AC-25：三类投影被直接改动时均标过期，权威记录保持逐字节不变。"""
    from yuleosh.evidence.workproduct_projections import EXCEL_PATH, GRAPH_PATH, MARKDOWN_PATH

    service = WorkProductService(tmp_path)
    requirement = service.create("Requirement", {"title": "R", "content": document()},
                                 actor=actor("developer"))
    service.refresh_projections()
    authoritative = (service.store.objects_dir / requirement["id"] / "current.json").read_bytes()

    for relative in (MARKDOWN_PATH, EXCEL_PATH, GRAPH_PATH):
        service.refresh_projections()
        path = tmp_path / relative
        path.write_bytes(path.read_bytes() + b"projection-tamper")
        status = service.projection_status()
        artifact = next(item for item in status["artifacts"] if item["path"] == relative.as_posix())
        assert artifact["stale"] is True
        assert "PROJECTION_CONTENT_CHANGED" in artifact["reasons"]
        assert status["write_back"] is False
        assert (service.store.objects_dir / requirement["id"] / "current.json").read_bytes() == authoritative


def test_one_real_requirement_end_to_end_slice_with_raw_evidence(tmp_path, monkeypatch):
    """AC-32：一条真实需求贯通 SWE.1→2→3→4，并覆盖 SUP.8/9/10。"""
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path))
    project = tmp_path / "p"
    project.mkdir()
    (project / "project.json").write_text(json.dumps({"id": "p", "name": "P"}), encoding="utf-8")
    service = WorkProductService(project, project_id="p")
    developer = actor("developer", "slice-author")

    requirement = service.create("Requirement", {
        "title": "RS-005 追溯矩阵与 ASPICE 合规包",
        "content": document(),
        "metadata": {
            "requirement_id": "RS-005", "source": "docs/spec.md:139-142",
            "statement": "The system SHALL generate a traceability matrix (Req ↔ Design ↔ Code ↔ Test) "
                         "on each release; The system SHALL export a compliance pack for ASPICE audit",
        },
        "process_area": "SWE.1", "bp": "SWE.1.BP1",
    }, actor=developer)
    # Q-8 已决：首期示范链路使用真实需求 RS-005，而不是虚构用例。
    assert requirement["metadata"]["requirement_id"] == "RS-005"
    architecture = service.create("Architecture", {
        "title": "通信状态机与报文解析器架构", "content": document("Architecture"),
        "process_area": "SWE.2", "bp": "SWE.2.BP1",
    }, actor=developer)
    component = service.create("Component", {
        "title": "报文确认组件详细设计", "content": document("Component"),
        "process_area": "SWE.3", "bp": "SWE.3.BP1",
    }, actor=developer)
    change = service.create("CodeChange", {
        "title": "实现报文确认与非法报文拒绝", "content": document("CodeChange"),
        "process_area": "SUP.10", "bp": "SUP.10.BP1",
    }, actor=developer)
    case = service.create("TestCase", {
        "title": "报文确认软件集成测试", "content": document("TestCase"),
        "process_area": "SWE.4", "bp": "SWE.4.BP3",
    }, actor=developer)

    def connect(left: dict, right: dict) -> None:
        source = service.get(left["id"])
        target = service.get(right["id"])
        service.link(source["id"], target["id"], source["revision"], actor=developer,
                     target_expected_revision=target["revision"])

    for left, right in (
        (requirement, architecture), (architecture, component),
        (component, change), (change, case),
    ):
        connect(left, right)

    current_case = service.get(case["id"])
    run = service.execute_test(
        case["id"], [sys.executable, "-c", "print('ACK within 50ms')"],
        actor=developer, expected_revision=current_case["revision"],
        commit_sha="0123456789abcdef0123456789abcdef01234567",
        tool_versions={"python": sys.version.split()[0]},
    )
    assert run["execution_status"] == "PASS"
    assert run["process_area"] == "SWE.4" and run["bp"] == "SWE.4.BP3"

    def approve_current(object_id: str) -> None:
        current = service.get(object_id)
        service.machine_check(object_id, current["revision"], actor=developer)
        service.submit(object_id, current["revision"], actor=developer)
        service.review(object_id, current["revision"], "APPROVED", "人工核对定义、接口与证据",
                       actor=actor("reviewer", "slice-reviewer"))

    defect = service.create_defect({
        "title": "非法报文场景需补充压力验证", "description": "评审发现的后续验证缺口",
        "source_id": run["id"],
    }, actor=developer)

    for item in (requirement, architecture, component, change, case):
        approve_current(item["id"])

    baseline_members = [requirement, architecture, component, change, case]
    statuses = {item["id"]: service.get(item["id"])["status"] for item in baseline_members}
    assert set(statuses.values()) == {"APPROVED"}, statuses
    baseline = service.freeze_baseline(
        "通信确认链路基线",
        [item["id"] for item in baseline_members],
        actor=actor("quality_manager", "slice-quality"),
    )

    for left, right in (
        (requirement, architecture), (architecture, component),
        (component, change), (change, case),
    ):
        trace = service.trace(left["id"])
        linked = next(item for item in trace["links"] if item.get("target_id") == right["id"])
        assert linked["valid"] is True

    expected = (
        ("SWE.1", "SWE.1.BP1", requirement["id"]),
        ("SWE.2", "SWE.2.BP1", architecture["id"]),
        ("SWE.3", "SWE.3.BP1", component["id"]),
        ("SWE.4", "SWE.4.BP3", case["id"]),
        ("SWE.4", "SWE.4.BP3", run["id"]),
        ("SUP.8", "SUP.8.BP3", baseline["id"]),
        ("SUP.9", "SUP.9.BP1", defect["id"]),
        ("SUP.10", "SUP.10.BP1", change["id"]),
    )
    view = service.aspice_mapping()
    for area_id, bp_id, object_id in expected:
        process = view["processes"][area_id]
        bp = next(item for item in process["bps"] if item["id"] == bp_id)
        evidence = next(item for item in bp["evidence"] if item.get("object_id") == object_id)
        current = service.get(object_id)
        assert evidence["evidence_ref"] == {
            "object_id": object_id, "revision": current["revision"], "sha256": current["sha256"],
        }

    run_evidence = next(
        item for item in view["processes"]["SWE.4"]["bps"][2]["evidence"]
        if item.get("object_id") == run["id"]
    )
    assert {item["name"] for item in run_evidence["artifacts"]} >= {"stdout", "stderr", "execution"}
    for artifact in run_evidence["artifacts"]:
        raw = service.read_raw(run["id"], artifact["name"])
        assert hashlib.sha256(raw).hexdigest() == artifact["sha256"]
        assert artifact["api_path"].endswith(f"/raw/{artifact['name']}")

    # REQ-WP-204：同一条真实链路可导出并被独立复算，而非只存在在线视图。
    pack = create_audit_pack(service, tmp_path / "slice-audit.zip")
    assert verify_audit_pack(pack)["ok"] is True


def test_test_level_assigns_execution_evidence_to_verification_bp(tmp_path):
    """REQ-WP-134：单元/集成/资格执行分别归入 SWE.4/5/6，未声明层级不占位。"""
    from yuleosh.evidence.aspice_view import load_bp_catalog
    from yuleosh.evidence.workproduct_service import TEST_LEVEL_MAPPING

    catalog = load_bp_catalog()
    for area_id, bp_id in TEST_LEVEL_MAPPING.values():
        assert bp_id in [bp["id"] for bp in catalog[area_id]["bps"]]

    service = WorkProductService(tmp_path)
    developer = actor("developer", "level-author")
    case = service.create("TestCase", {
        "title": "层级用例", "content": document("TestCase"),
    }, actor=developer)
    current = service.get(case["id"])

    run = service.execute_test(
        case["id"], [sys.executable, "-c", "print('unit')"], actor=developer,
        expected_revision=current["revision"], tool_versions={"python": "3.12"},
        commit_sha="a" * 40, test_level="UNIT",
    )
    assert run["test_level"] == "UNIT"
    assert (run["process_area"], run["bp"]) == ("SWE.4", "SWE.4.BP1")

    swe4 = service.aspice_mapping()["processes"]["SWE.4"]
    bp1 = next(bp for bp in swe4["bps"] if bp["id"] == "SWE.4.BP1")
    assert [item["object_id"] for item in bp1["evidence"]] == [run["id"]]

    # 未声明层级：沿用用例映射（此处用例未映射），不得被算作任何验证层证据。
    plain = service.execute_test(
        case["id"], [sys.executable, "-c", "print('plain')"], actor=developer,
        tool_versions={"python": "3.12"}, commit_sha="b" * 40,
    )
    assert plain["test_level"] is None and plain["bp"] is None
    swe5 = service.aspice_mapping()["processes"]["SWE.5"]
    assert not any(item.get("object_id") == plain["id"]
                   for bp in swe5["bps"] for item in bp["evidence"])

    with pytest.raises(ValidationError):
        service.execute_test(case["id"], [sys.executable, "-c", "pass"],
                             actor=developer, test_level="SYSTEM")


def test_every_view_bp_gets_real_evidence_in_end_to_end_slice(tmp_path, monkeypatch):
    """AC-32 扩展：视图内 34 个 BP 均可追到真实文件或受治理对象。"""
    from yuleosh.evidence.aspice_view import VIEW_PROCESSES

    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path))
    project = tmp_path / "bp-slice"
    project.mkdir()
    (project / "project.json").write_text(json.dumps({"id": "bp-slice", "name": "BP"}), encoding="utf-8")

    # BP 定义声明的产出文件：此处为示范项目真实存在的文件（含真实 SHA）。
    documents = {
        "docs/software-requirements.md": "# 软件需求\n\nREQ-001 报文确认时延不超过 50ms。\n",
        "docs/project-plan.md": "# 项目计划\n\n里程碑与资源安排。\n",
        "docs/impact-analysis.md": "# 影响分析\n\n范围：通信组件；风险：实时性抖动。\n",
        "docs/architecture.md": "# 软件架构\n\n状态机与通信层分离。\n",
        "docs/architecture-review.md": "# 架构评审\n\n发现 2 项，均已关闭。\n",
        "docs/design-review.md": "# 详细设计评审\n\n覆盖正确性、一致性、可测性。\n",
        "docs/integration-strategy.md": "# 集成策略\n\n自底向上，先通信层后业务层。\n",
        "docs/qualification-strategy.md": "# 资格测试策略\n\n覆盖全部软件需求与验收准则。\n",
        "docs/configuration-management.md": "# 配置管理\n\n版本控制与状态记录规则。\n",
        "docs/configuration-items.yaml": "items:\n  - id: CI-1\n    path: src/\n",
        "docs/known-issues.md": "# 已知问题\n\nISS-1 待补充压力验证。\n",
        "docs/issue-register.yaml": "issues:\n  - id: ISS-1\n    status: closed\n",
        "docs/change-requests.md": "# 变更请求\n\nCR-1 增加非法报文拒绝。\n",
        "docs/change-request-register.yaml": "changes:\n  - id: CR-1\n    status: implemented\n",
        ".osh/evidence/traceability-matrix.md": "# 双向追溯矩阵\n\nREQ-001 -> TC-unit\n",
        ".osh/evidence/acceptance-matrix.md": "# 验收矩阵\n\nREQ-001 -> TC-qualification\n",
    }
    for relative, body in documents.items():
        path = project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    (project / ".osh" / "project").mkdir(parents=True)
    (project / ".osh" / "project" / "milestones.json").write_text(json.dumps([
        {"id": "MS-1", "title": "M1", "status": "completed", "target_date": "2027-01-01"},
    ]), encoding="utf-8")
    (project / ".osh" / "risks").mkdir(parents=True)
    (project / ".osh" / "risks" / "RSK-1.json").write_text(json.dumps({
        "id": "RSK-1", "description": "进度风险", "status": "open", "level": "medium",
    }), encoding="utf-8")

    service = WorkProductService(project, project_id="bp-slice")
    developer = actor("developer", "bp-author")

    # 目录型产出证据（src/、tests/、include/、.osh/ci/）无法按文件登记，
    # 由受治理对象承担：架构接口、组件实现、单元用例与集成变更。
    service.create("Architecture", {
        "title": "外部接口定义", "content": document("Architecture"),
        "process_area": "SWE.2", "bp": "SWE.2.BP2",
    }, actor=developer)
    service.create("Requirement", {
        "title": "需求结构与属性划分", "content": document(),
        "process_area": "SWE.1", "bp": "SWE.1.BP2",
    }, actor=developer)
    service.create("Component", {
        "title": "报文确认组件实现", "content": document("Component"),
        "process_area": "SWE.3", "bp": "SWE.3.BP1",
    }, actor=developer)
    unit_case = service.create("TestCase", {
        "title": "单元用例：报文确认", "content": document("TestCase"),
        "process_area": "SWE.3", "bp": "SWE.3.BP2",
    }, actor=developer)
    service.create("CodeChange", {
        "title": "集成构建：通信层合入", "content": document("CodeChange"),
        "process_area": "SWE.5", "bp": "SWE.5.BP2",
    }, actor=developer)
    service.create("Review", {
        "title": "单元验证结果评审", "content": document("Review"),
        "process_area": "SWE.4", "bp": "SWE.4.BP3",
    }, actor=developer)
    for level, title, target in (
        ("UNIT", "单元验证", unit_case),
        ("INTEGRATION", "集成测试", service.create("TestCase", {
            "title": "集成测试用例", "content": document("TestCase"),
        }, actor=developer)),
        ("QUALIFICATION", "资格测试", service.create("TestCase", {
            "title": "资格测试用例", "content": document("TestCase"),
        }, actor=developer)),
    ):
        run = service.execute_test(
            target["id"], [sys.executable, "-c", f"print('{level}')"], actor=developer,
            expected_revision=service.get(target["id"])["revision"],
            tool_versions={"python": "3.12"}, commit_sha="c" * 40, test_level=level,
        )
        assert run["bp"]

    defect = service.create_defect({"title": "压力验证缺口", "description": "评审发现"}, actor=developer)
    assert defect["bp"] == "SUP.9.BP1"

    def approve(object_id: str) -> None:
        current = service.get(object_id)
        service.machine_check(object_id, current["revision"], actor=developer)
        service.submit(object_id, current["revision"], actor=developer)
        service.review(object_id, current["revision"], "APPROVED", "人工核对定义与证据",
                       actor=actor("reviewer", "bp-reviewer"))

    approve(unit_case["id"])
    service.freeze_baseline("切片基线", [unit_case["id"]], actor=actor("quality_manager", "bp-quality"))

    view = service.aspice_mapping()
    assert view["checks_evaluated"] is False
    assert view["coverage_scope"] == "demo_slice_only"
    for area_id in VIEW_PROCESSES:
        process = view["processes"][area_id]
        uncovered = [bp["id"] for bp in process["bps"] if bp["missing"]]
        assert not uncovered, f"{area_id} 仍有 BP 无证据：{uncovered}"
        assert process["bp_with_evidence"] == process["bp_count"]
        # 证据存在不等于 check 通过，逐 BP 必须显式声明未评估。
        assert all(bp["checks_evaluated"] is False for bp in process["bps"])

    # 空白项目必须 0 覆盖：覆盖率来自真实证据，不是默认值。
    empty = WorkProductService(tmp_path / "empty")
    empty_view = empty.aspice_mapping()
    assert sum(p["bp_with_evidence"] for p in empty_view["processes"].values()) == 0
    assert all(bp["missing"] for p in empty_view["processes"].values() for bp in p["bps"])


def test_view_covers_all_profile_areas_with_explicit_evidence_models(tmp_path):
    """REQ-WP-186：视图覆盖 profile 内全部过程域，但逐过程域标注证据模型。"""
    from yuleosh.evidence.aspice_view import VIEW_PROCESSES, load_bp_catalog

    catalog = load_bp_catalog()
    view = WorkProductService(tmp_path).aspice_mapping()

    # 与 PRD 一致的 176 个 BP / 47 个过程域；数量漂移必须由 profile 变更显式解释。
    assert view["process_area_count"] == len(catalog) == 47
    assert view["bp_total"] == sum(len(entry["bps"]) for entry in catalog.values()) == 176
    # 核心 10 个过程域仍排在最前，既有视图次序不被弱化。
    assert view["scope"][:10] == list(VIEW_PROCESSES)

    models = {area: entry["evidence_model"] for area, entry in view["processes"].items()}
    assert models["SWE.4"] == "workproduct"
    assert models["MAN.5"] == "risk_reuse"
    assert models["SUP.1"] == "file_only"
    for area in ("SYS.1", "HWE.1", "MLE.1"):
        assert models[area] == "deferred"
        assert view["processes"][area]["deferred"] is True

    # 没有任何证据时，全量 176 个 BP 都必须显示为缺口，且不产生合规声明。
    assert view["bp_with_evidence_total"] == 0
    assert all(bp["missing"] for entry in view["processes"].values() for bp in entry["bps"])
    assert view["certification"] is False and view["checks_evaluated"] is False
    sys_gap = next(bp for bp in view["processes"]["SYS.1"]["bps"] if bp["missing"])
    assert "暂缓" in sys_gap["gap"]


def test_man5_reuses_existing_risk_records(tmp_path):
    """MAN.5 复用既有风险登记，不另造风险对象；无 mitigation 不得算作响应证据。"""
    project = tmp_path / "risk-project"
    project.mkdir()
    (project / ".osh" / "risks").mkdir(parents=True)
    (project / ".osh" / "risks" / "RSK-1.json").write_text(json.dumps({
        "id": "RSK-1", "description": "实时性抖动", "level": "high",
        "status": "open", "mitigation": "增加缓冲并持续度量",
    }), encoding="utf-8")
    (project / ".osh" / "risks" / "RSK-2.json").write_text(json.dumps({
        "id": "RSK-2", "description": "内存占用", "level": "low", "status": "open",
    }), encoding="utf-8")

    view = WorkProductService(project, project_id="risk-project").aspice_mapping()
    by_id = {bp["id"]: bp for bp in view["processes"]["MAN.5"]["bps"]}

    assert {item["id"] for item in by_id["MAN.5.BP2"]["evidence"]} == {"RSK-1", "RSK-2"}
    # RSK-2 没有 mitigation，不能充当风险响应证据。
    assert [item["id"] for item in by_id["MAN.5.BP3"]["evidence"]] == ["RSK-1"]
    assert {item["id"] for item in by_id["MAN.5.BP4"]["evidence"]} == {"RSK-1", "RSK-2"}
    # BP1 是责任与升级路径的文档，风险记录不能替代。
    assert by_id["MAN.5.BP1"]["missing"] is True


def _review_record(**overrides):
    record = {
        "reviewer": {
            "id": "independent-qm", "role": "quality_manager", "independent": True,
            "attestation": "我未参与本模块的实现，本次评审由我独立完成。",
        },
        "started_at": "2026-12-21T09:00:00+08:00",
        "ended_at": "2026-12-21T10:35:00+08:00",
        "scope": ["AC-32", "REQ-WP-205"],
        "steps": [{"action": "解压审核包并复算 manifest", "observed": "复算 SHA 与 manifest 一致"}],
        "blockers": [{"description": "SWE.6 缺少资格测试原始日志，无法核对"}],
        "findings": [
            {"id": "AC-32", "verdict": "PASS", "reason": "链路可逐跳跳回原始证据",
             "evidence": "index.html#AC-32"},
            {"id": "REQ-WP-205", "verdict": "NOT_VERIFIED", "reason": "独立评审尚未执行完",
             "evidence": ""},
        ],
        "artifacts": [{"path": "audit-pack.zip", "sha256": "a" * 64}],
        "notes": "",
    }
    record.update(overrides)
    return record


def test_independent_review_record_is_validated_and_archived(tmp_path):
    """REQ-WP-205：记录耗时/受阻点/未通过项后不可变归档，机制不替人下结论。"""
    from yuleosh.evidence.acceptance_review import list_review_records

    service = WorkProductService(tmp_path)
    archived = service.archive_acceptance_review(_review_record(), actor=actor("reviewer", "r1"))

    assert archived["path"].startswith(".osh/acceptance/independent-review-")
    assert archived["duration_minutes"] == 95.0
    assert archived["counts"] == {
        "steps": 1, "blockers": 1, "pass": 1, "fail": 0, "blocked": 0, "not_verified": 1,
    }
    # 记录不是验收结论：conclusion 必须为空，等待人工评审会决定。
    assert archived["record"]["conclusion"] is None
    raw = (tmp_path / archived["path"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == archived["sha256"]

    # 再次归档产生新文件，不覆盖既有材料。
    second = service.archive_acceptance_review(_review_record(), actor=actor("reviewer", "r1"))
    assert second["path"] != archived["path"]
    assert len(list_review_records(tmp_path)) == 2


def test_independent_review_rejects_unattributable_or_unverified_claims(tmp_path):
    """REQ-WP-205/043：AI、未声明独立、无依据的 PASS 都不得归档。"""
    from yuleosh.evidence.acceptance_review import ReviewRecordError, validate_review_record

    cases = {
        "ai 评审人": _review_record(reviewer={
            "id": "ai", "role": "quality_manager", "independent": True,
            "attestation": "我未参与本模块的实现，本次评审由我独立完成。",
        }),
        "未声明独立": _review_record(reviewer={
            "id": "someone", "role": "quality_manager", "independent": False,
            "attestation": "我未参与本模块的实现，本次评审由我独立完成。",
        }),
        "PASS 无依据": _review_record(findings=[
            {"id": "AC-32", "verdict": "PASS", "reason": "看起来没问题", "evidence": ""},
        ]),
        "零耗时": _review_record(started_at="2026-12-21T09:00:00+08:00",
                                 ended_at="2026-12-21T09:00:00+08:00"),
        "空步骤": _review_record(steps=[]),
        "非法编号": _review_record(findings=[
            {"id": "随便写的", "verdict": "NOT_VERIFIED", "reason": "没有编号", "evidence": ""},
        ]),
    }
    for label, record in cases.items():
        with pytest.raises(ReviewRecordError):
            validate_review_record(record)
            pytest.fail(f"{label} 不应通过校验")


def test_committed_rs005_sample_pack_is_independently_recomputable():
    """REQ-WP-204/AC-32：仓库内 RS-005 示范链路审核包可被独立复算。"""
    pack = Path(__file__).resolve().parents[1] / "docs" / "acceptance" / "audit-pack-RS-005.zip"
    assert pack.is_file(), "示范链路审核包样例缺失"
    result = verify_audit_pack(pack)
    assert result["ok"] is True

    raw = pack.read_bytes()
    receipt = json.loads(
        (pack.parent / "audit-pack-RS-005.receipt.json").read_text(encoding="utf-8")
    )
    assert receipt["requirement"] == "RS-005"
    assert receipt["sha256"] == hashlib.sha256(raw).hexdigest()
    assert receipt["size"] == len(raw)

    with zipfile.ZipFile(pack) as archive:
        names = set(archive.namelist())
        index = archive.read("index.html").decode("utf-8")
    assert {"manifest.json", "aspice.json", "index.html", "integrity.json"} <= names
    # 索引必须写明"完整性不等于人工批准"，避免被当成放行材料。
    assert "人工" in index and "certification=false" in index


def test_committed_rs004_real_project_pack_is_independently_recomputable():
    """REQ-WP-204：真实仓库需求 RS-004 的审核包可独立复算且标注待评审边界。"""
    pack = Path(__file__).resolve().parents[1] / "docs" / "acceptance" / "audit-pack-RS-004.zip"
    assert pack.is_file(), "真实项目审核包样例缺失"
    result = verify_audit_pack(pack)
    assert result["ok"] is True

    raw = pack.read_bytes()
    receipt = json.loads(
        (pack.parent / "audit-pack-RS-004.receipt.json").read_text(encoding="utf-8")
    )
    assert receipt["requirement"] == "RS-004"
    assert receipt["source"] == "docs/spec.md:109-137"
    assert receipt["sha256"] == hashlib.sha256(raw).hexdigest()
    assert receipt["size"] == len(raw)
    assert receipt["chain"]["Baseline"] is None
    assert "尚未经人工批准" in receipt["boundary"]

    with zipfile.ZipFile(pack) as archive:
        names = set(archive.namelist())
        index = archive.read("index.html").decode("utf-8")
        status = json.loads(archive.read("prd-status.json"))
    assert {"manifest.json", "aspice.json", "index.html", "integrity.json"} <= names
    # 真实数据不等于已验收：包内必须保留未实现项与"待人工评审"边界。
    assert status["complete"] is False
    assert "REQ-WP-205" in {item["requirement"] for item in status["unimplemented"]}
    assert "人工" in index and "certification=false" in index


def test_rs004_review_request_matches_pack_without_claiming_conclusion():
    """REQ-WP-205：评审请求只含材料与清单，独立性声明与结论由评审人本人填写。"""
    base = Path(__file__).resolve().parents[1] / "docs" / "acceptance"
    request = json.loads(
        (base / "independent-review-request-RS-004.json").read_text(encoding="utf-8")
    )
    raw = (base / "audit-pack-RS-004.zip").read_bytes()

    assert request["kind"] == "independent-review-request"
    assert request["material"]["pack_sha256"] == hashlib.sha256(raw).hexdigest()
    assert request["material"]["pack_size"] == len(raw)
    assert request["reviewer"]["name"] == "张三"
    assert request["reviewer"]["role"] == "QA Lead"
    # 准备阶段不得替评审人声明独立性，也不得预填任何结论。
    assert request["record_template"]["reviewer"]["independent"] is False
    assert request["record_template"]["findings"] == []
    assert request["record_template"]["blockers"] == []
    assert "未归档任何评审记录" in request["boundary"]


def test_queue_has_three_levels_actions_and_blocking_order(tmp_path):
    """REQ-WP-210：十类异常保持不变，但每项必须有等级、建议与处置影响。"""
    service = WorkProductService(tmp_path)
    obj = service.create("Requirement", {
        "title": "短需求", "content": "## 功能需求\n不足",
    }, actor=actor("developer"))
    service.machine_check(obj["id"], 1, actor=actor("developer"))
    result = service.exception_queue()
    assert set(result["counts"]) == {
        "EVIDENCE_INTEGRITY", "STALE", "TEST_FAILED", "CHECK_FAILED", "REJECTED",
        "TRACE_DRIFT", "MISSING_TRACE", "REVIEW_PENDING", "AI_UNREVIEWED", "BP_UNMAPPED",
    }
    by_category = {item["category"]: item for item in result["items"]}
    assert by_category["CHECK_FAILED"]["level"] == "BLOCKING"
    assert by_category["MISSING_TRACE"]["level"] == "PENDING"
    assert by_category["BP_UNMAPPED"]["level"] == "PENDING"
    assert all(item["suggested_action"] and item["effect"] for item in result["items"])
    assert result["items"][0]["level"] == "BLOCKING"
    assert result["level_counts"]["INFO"] == 0
    assert "质量评分" in result["note"]


def test_every_execution_on_same_commit_is_retained_not_overwritten(tmp_path):
    """REQ-WP-099：同一 commit 的多次执行全部保留为独立记录，不得只留最新一次。"""
    service = WorkProductService(tmp_path)
    dev = actor("developer")
    case = service.create("TestCase", {
        "title": "重复执行留痕", "content": document("TestCase"),
    }, actor=dev)

    runs = [
        service.execute_test(
            case["id"], [sys.executable, "-c", f"print('run-{index}')"], actor=dev,
            commit_sha="abc123def456", tool_versions={"python": "3.12.0"},
        )
        for index in range(3)
    ]

    assert len({run["id"] for run in runs}) == 3
    assert {run["commit_sha"] for run in runs} == {"abc123def456"}
    for index, run in enumerate(runs):
        # 原始字节按执行独立归档：后一次执行不得覆盖前一次的 stdout。
        assert service.read_raw(run["id"], "stdout") == f"run-{index}\n".encode()
        assert service.get(run["id"])["status"] == "PASS"
    # 全部执行仍在对象存储中，并与同一 TestCase 分别建链。
    listed = {item["id"] for item in service.list("TestRun")}
    assert {run["id"] for run in runs} <= listed
    links = {link.get("target_id") for link in service.get(case["id"]).get("links") or []}
    assert {run["id"] for run in runs} <= links

    pack = create_audit_pack(service)
    with zipfile.ZipFile(pack) as zf:
        names = set(zf.namelist())
    for run in runs:
        assert any(name.startswith(f"objects/{run['id']}/revisions/") for name in names)


def test_failed_execution_retry_creates_new_immutable_run(tmp_path):
    """REQ-WP-211：重试保留失败原件，并显式记录 retry_of 与递增 attempt。"""
    service = WorkProductService(tmp_path)
    case = service.create("TestCase", {
        "title": "重试用例", "content": document("TestCase"),
    }, actor=actor("developer"))
    failed = service.execute_test(
        case["id"], [sys.executable, "-c", "import sys;sys.exit(7)"], actor=actor("developer"),
    )
    retried = service.execute_test(
        case["id"], [sys.executable, "-c", "print('fixed')"], actor=actor("developer"),
        retry_of=failed["id"],
    )
    assert failed["status"] == "FAIL" and failed["attempt"] == 1
    assert retried["status"] == "PASS" and retried["attempt"] == 2
    assert retried["retry_of"] == failed["id"] and retried["id"] != failed["id"]
    assert service.get(failed["id"])["status"] == "FAIL"
    assert service.read_raw(retried["id"], "stdout") == b"fixed\n"

    other = service.create("TestCase", {
        "title": "其他用例", "content": document("TestCase"),
    }, actor=actor("developer"))
    with pytest.raises(ValidationError, match="same TestCase"):
        service.execute_test(
            other["id"], [sys.executable, "-c", "print('bad')"],
            actor=actor("developer"), retry_of=failed["id"],
        )


def test_only_unsubmitted_draft_can_be_withdrawn_with_retained_history(tmp_path):
    """REQ-WP-212：撤回不是物理删除；其他状态只能走既有生命周期。"""
    service = WorkProductService(tmp_path)
    draft = service.create("Requirement", {"title": "撤回我", "content": "草稿"},
                           actor=actor("developer"))
    withdrawn = service.withdraw_draft(draft["id"], "误建草稿", actor=actor("developer"))
    assert withdrawn["status"] == "WITHDRAWN"
    assert withdrawn["withdrawal"]["reason"] == "误建草稿"
    assert service.get(draft["id"], 1)["record_sha256"] == draft["record_sha256"]
    assert any(event["event_type"] == "draft-withdrawn" for event in service.events(draft["id"]))
    assert service.get(draft["id"])["status"] == "WITHDRAWN"
    with pytest.raises(InvalidTransition, match="read-only"):
        service.update(draft["id"], {"title": "再改"}, withdrawn["revision"], actor=actor("developer"))

    ai_draft = service.create("Requirement", {"title": "AI", "content": "候选"},
                              actor=actor("developer"), status="AI_DRAFT")
    with pytest.raises(InvalidTransition, match="human takeover"):
        service.withdraw_draft(ai_draft["id"], "不允许直接删 AI 草稿", actor=actor("developer"))
    with pytest.raises(InvalidTransition):
        service.machine_check(draft["id"], withdrawn["revision"], actor=actor("developer"))


def test_impact_exclusion_is_reasoned_audited_and_expires_on_new_revision(tmp_path):
    """REQ-WP-214：排除不删除链接，来源新修订后自动失效。"""
    service = WorkProductService(tmp_path)
    source = service.create("Requirement", {"title": "源", "content": document("Requirement")},
                            actor=actor("developer"))
    target = service.create("Architecture", {"title": "下游", "content": document("Architecture")},
                            actor=actor("developer"))
    linked, _ = service.link(source["id"], target["id"], source["revision"],
                             actor=actor("developer"), target_expected_revision=target["revision"])
    exclusion = service.exclude_impact(
        source["id"], target["id"], "仅文字澄清，不影响架构接口",
        linked["revision"], actor=actor("reviewer", "impact-reviewer"),
    )
    current = service.impact(source["id"])
    assert current["impacted"] == []
    assert current["excluded"][0]["active"] is True
    assert current["excluded"][0]["reason"] == exclusion["reason"]
    assert len(service.get(source["id"])["links"]) == 1

    updated = service.update(source["id"], {"title": "实质需求变化"}, linked["revision"],
                             actor=actor("developer"))
    refreshed = service.impact(source["id"])
    assert [item["object_id"] for item in refreshed["impacted"]] == [target["id"]]
    assert refreshed["excluded"][0]["active"] is False
    assert any(event["event_type"] == "impact-excluded" for event in service.events(source["id"]))
    assert updated["revision"] > linked["revision"]


def test_notifications_are_scoped_and_completion_requires_exact_baseline(tmp_path):
    """REQ-WP-213/215：通知只给任务入口；complete 不是合规或放行。"""
    service = WorkProductService(tmp_path)
    approved = _approved(service)
    before = service.completion_contract([approved["id"]])
    assert before["ready_for_baseline"] is True and before["complete"] is False
    assert before["certification"] is False and before["compliant"] is None

    submitted = service.notifications(actor("reviewer", "reviewer-1"))
    assert any(item["event_type"] == "submitted" for item in submitted["items"])
    assert all(item["action"]["type"] == "open_object" for item in submitted["items"])

    baseline = service.freeze_baseline("完成基线", [approved["id"]],
                                       actor=actor("quality_manager", "qm-complete"))
    after = service.completion_contract([approved["id"]])
    assert after["complete"] is True
    assert after["ready_for_baseline"] is False  # 成员已进入 BASELINED，不再待冻结。
    inbox = service.notifications(actor("quality_manager", "qm-complete"))
    assert any(item["object_id"] == baseline["id"] and item["event_type"] == "baseline-frozen"
               for item in inbox["items"])

    rejected = service.create("Requirement", {"title": "退回", "content": document("Requirement")},
                              actor=actor("developer"))
    service.machine_check(rejected["id"], 1, actor=actor("developer"))
    service.submit(rejected["id"], 1, actor=actor("developer"))
    service.review(rejected["id"], 1, "REJECTED", "需要补充验收证据",
                   actor=actor("reviewer", "reviewer-1"))
    author_inbox = service.notifications(actor("developer"))
    assert any(item["object_id"] == rejected["id"] for item in author_inbox["items"])
    assert all(item["object_id"] != approved["id"] or item["event_type"] != "submitted"
               for item in author_inbox["items"])

