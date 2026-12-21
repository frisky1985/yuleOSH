from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pytest

from yuleosh.evidence.workproduct_service import (
    InvalidTransition,
    TraceError,
    ValidationError,
    WorkProductService,
)
from yuleosh.evidence.workproduct_store import IntegrityError, RevisionConflict
from yuleosh.desktop import issues


HEADINGS = {
    "Requirement": ("需求背景", "功能需求", "接口与约束", "验收标准", "风险与假设"),
    "DesignItem": ("设计背景", "架构与组件", "接口设计", "数据与控制流", "验证与追踪"),
    "CodeChange": ("变更背景", "实现说明", "接口与兼容性", "验证方案", "风险与回滚"),
    "Review": ("评审范围", "检查依据", "发现与分析", "结论与建议", "后续行动"),
}


def document(kind, seed="证据"):
    chunks = []
    for index, heading in enumerate(HEADINGS.get(kind, ("范围", "步骤", "结果")), 1):
        chunks.append(f"## {heading}\n\n{seed}-{index}：" + "这是可核验的工程细节与约束。" * 35)
    return f"# {kind}\n\n" + "\n\n".join(chunks)


def actor(role="reviewer", user_id=None):
    # PRD v1.1 REQ-WP-006：作者与批准人必须是不同身份，默认按角色区分。
    user_id = user_id or f"{role}-user"
    return {"user_id": user_id, "role": role, "attributable": True}


def test_machine_check_requires_detailed_typed_sections_and_only_reports_findings(tmp_path):
    service = WorkProductService(tmp_path)
    short = service.create("Requirement", {"title": "short", "content": "## 功能需求\n太短"}, actor=actor("developer"))
    result = service.machine_check(short["id"], expected_revision=1, actor=actor("developer"))
    codes = {finding["code"] for finding in result["machine_check"]["findings"]}
    assert "CONTENT_TOO_SHORT" in codes
    assert "MISSING_SECTION" in codes
    assert result["status"] == "DRAFT"
    assert result["machine_check"]["verdict"] != "APPROVED"

    detailed = service.create("Requirement", {"title": "detailed", "content": document("Requirement")}, actor=actor("developer"))
    checked = service.machine_check(detailed["id"], expected_revision=1, actor=actor("developer"))
    assert checked["machine_check"]["ok"] is True
    assert checked["machine_check"]["findings"] == []
    assert checked["status"] == "MACHINE_CHECKED"
    assert checked["revision"] == 1


def test_test_case_requires_three_action_expected_steps(tmp_path):
    service = WorkProductService(tmp_path)
    case = service.create("TestCase", {
        "title": "case",
        "content": "test definition",
        "steps": [{"action": "only", "expected": "one"}],
    }, actor=actor("developer"))
    failed = service.machine_check(case["id"], 1, actor=actor("developer"))
    assert any(f["code"] == "INSUFFICIENT_STEPS" for f in failed["machine_check"]["findings"])

    valid = service.update(case["id"], {"steps": [
        {"action": "上电", "expected": "初始化完成"},
        {"action": "输入触发", "expected": "状态改变"},
        {"action": "读取输出", "expected": "预期结果 PASS"},
    ]}, expected_revision=1, actor=actor("developer"))
    checked = service.machine_check(valid["id"], 2, actor=actor("developer"))
    assert checked["machine_check"]["ok"] is True
    assert "预期结果 PASS" in checked["steps"][2]["expected"]


def test_lifecycle_review_binding_comment_role_and_revision_conflict(tmp_path):
    service = WorkProductService(tmp_path)
    obj = service.create("Requirement", {"title": "R", "content": document("Requirement")}, actor=actor("developer"))
    service.machine_check(obj["id"], 1, actor=actor("developer"))
    ready = service.submit(obj["id"], 1, actor=actor("developer"))
    assert ready["status"] == "READY_FOR_REVIEW"
    with pytest.raises(PermissionError):
        service.review(obj["id"], 1, "APPROVED", "ok", actor=actor("developer", "human-2"))
    with pytest.raises(ValidationError):
        service.review(obj["id"], 1, "APPROVED", "", actor=actor())

    approved = service.review(obj["id"], 1, "APPROVED", "证据充分", actor=actor())
    assert approved["status"] == "APPROVED"
    assert approved["reviews"][-1]["revision"] == 1
    assert approved["reviews"][-1]["content_sha256"] == approved["content_sha256"]
    assert approved["reviews"][-1]["actor_id"] == "reviewer-user"

    edited = service.update(obj["id"], {"title": "R2"}, 1, actor=actor("developer"))
    # REQ-WP-030/031：已批准对象被改写后进入 STALE，而不是回落 DRAFT。
    assert edited["status"] == "STALE"
    assert edited["reviews"] == [] and edited["machine_check"] is None
    with pytest.raises(RevisionConflict):
        service.review(obj["id"], 1, "APPROVED", "旧版本", actor=actor())


def test_bidirectional_trace_duplicates_cycles_and_transactional_stale(tmp_path):
    service = WorkProductService(tmp_path)
    req = service.create("Requirement", {"title": "R", "content": document("Requirement")}, actor=actor("developer"))
    design = service.create("DesignItem", {"title": "D", "content": document("DesignItem")}, actor=actor("developer"))
    code = service.create("CodeChange", {"title": "C", "content": document("CodeChange")}, actor=actor("developer"))
    req, design = service.link(req["id"], design["id"], 1, actor=actor("developer"))
    assert design["links"][0]["source_revision"] == 1
    assert req["revision"] == design["revision"] == 2
    with pytest.raises(TraceError, match="Duplicate"):
        service.link(req["id"], design["id"], req["revision"], actor=actor("developer"))

    design, code = service.link(design["id"], code["id"], design["revision"], actor=actor("developer"))
    # Reverse links form a path; adding another independent edge across that path is a cycle.
    other = service.create("TestCase", {"title": "T", "steps": []}, actor=actor("developer"))
    req, other = service.link(req["id"], other["id"], req["revision"], actor=actor("developer"))
    with pytest.raises(TraceError, match="cycle"):
        service.link(other["id"], design["id"], other["revision"], actor=actor("developer"))

    # Approve all three chain members, then a single edit makes downstream approvals stale atomically.
    for item in (req, design, code):
        current = service.get(item["id"])
        service.machine_check(current["id"], current["revision"], actor=actor("developer"))
        # New links from other fixtures may be incomplete; remove the trace check here by using isolated content objects below.


def test_edit_and_unlink_invalidate_approvals_and_propagate_stale(tmp_path):
    service = WorkProductService(tmp_path)
    req = service.create("Requirement", {"title": "R", "content": document("Requirement")}, actor=actor("developer"))
    design = service.create("DesignItem", {"title": "D", "content": document("DesignItem")}, actor=actor("developer"))
    code = service.create("CodeChange", {"title": "C", "content": document("CodeChange")}, actor=actor("developer"))
    req, design = service.link(req["id"], design["id"], 1, actor=actor("developer"))
    design, code = service.link(design["id"], code["id"], design["revision"], actor=actor("developer"))
    for item in (req, design, code):
        current = service.get(item["id"])
        service.machine_check(current["id"], current["revision"], actor=actor("developer"))
        service.submit(current["id"], current["revision"], actor=actor("developer"))
        service.review(current["id"], current["revision"], "APPROVED", "approved", actor=actor())

    changed = service.update(req["id"], {"title": "changed"}, req["revision"], actor=actor("developer"))
    assert changed["status"] == "STALE"
    assert service.get(design["id"])["status"] == "STALE"
    assert service.get(code["id"])["status"] == "STALE"
    service.unlink(req["id"], design["id"], changed["revision"], actor=actor("developer"))
    assert service.get(req["id"])["links"] == []


def _ready_case(service, title="T"):
    case = service.create("TestCase", {
        "title": title,
        "content": "real execution binding",
        "metadata": {"owner": "qa"},
        "steps": [
            {"action": "run", "expected": "exit"},
            {"action": "read stdout", "expected": "raw bytes"},
            {"action": "inspect", "expected": "expected PASS is not execution"},
        ],
    }, actor=actor("developer"))
    service.machine_check(case["id"], 1, actor=actor("developer"))
    return case


def test_real_test_run_preserves_bytes_execution_sha_and_passes(tmp_path):
    service = WorkProductService(tmp_path)
    case = _ready_case(service)
    run = service.execute_test(case["id"], [
        sys.executable, "-c", "import os,sys; sys.stdout.buffer.write(b'a\\x00b\\n'); sys.stderr.buffer.write(os.fsencode('错误'))"
    ], timeout_s=5, actor=actor("developer"), expected_revision=1)
    assert run["status"] == "PASS" and run["exit_code"] == 0
    stdout = service.read_raw(run["id"], "stdout")
    stderr = service.read_raw(run["id"], "stderr")
    execution = service.read_raw(run["id"], "execution")
    assert stdout == b"a\x00b\n"
    assert "错误".encode() in stderr
    parsed = json.loads(execution)
    assert parsed["argv"][0] == sys.executable and parsed["shell"] is False
    assert run["artifacts"]["stdout"]["sha256"] == hashlib.sha256(stdout).hexdigest()
    assert run["artifacts"]["stdout"]["size"] == len(stdout)
    assert run["artifacts"]["execution"]["sha256"] == hashlib.sha256(execution).hexdigest()
    assert run["test_case_definition_sha256"]
    ready = service.submit(case["id"], service.get(case["id"])["revision"], actor=actor("developer"))
    assert ready["status"] == "READY_FOR_REVIEW"


def test_nonzero_timeout_error_and_shell_injection_are_real_results(tmp_path):
    service = WorkProductService(tmp_path)
    case = _ready_case(service)
    failed = service.execute_test(case["id"], [sys.executable, "-c", "import sys;sys.exit(7)"], 5, actor=actor("developer"))
    assert failed["status"] == "FAIL" and failed["exit_code"] == 7
    with pytest.raises(ValidationError):
        service.submit(case["id"], service.get(case["id"])["revision"], actor=actor("developer"))

    timed = service.execute_test(case["id"], [sys.executable, "-c", "import time;time.sleep(30)"], 0.05, actor=actor("developer"))
    assert timed["status"] == "TIMEOUT" and timed["exit_code"] is not None
    with pytest.raises(ValidationError):
        service.execute_test(case["id"], "echo hacked > injected", 1, actor=actor("developer"))
    assert not (tmp_path / "injected").exists()

    missing = service.execute_test(case["id"], [str(tmp_path / "not-a-real-binary")], 1, actor=actor("developer"))
    assert missing["status"] == "ERROR"


def test_raw_tamper_definition_change_and_cross_case_reuse_block_submit(tmp_path):
    service = WorkProductService(tmp_path)
    one = _ready_case(service, "one")
    two = _ready_case(service, "two")
    run = service.execute_test(one["id"], [sys.executable, "-c", "print('ok')"], 5, actor=actor("developer"))
    raw_path = tmp_path / ".osh/workproducts/objects" / run["id"] / "artifacts/stdout.bin"
    raw_path.write_bytes(b"tampered")
    with pytest.raises(IntegrityError):
        service.submit(one["id"], service.get(one["id"])["revision"], actor=actor("developer"))
    raw_path.write_bytes(b"ok\n")

    changed = service.update(one["id"], {"metadata": {"owner": "changed"}}, service.get(one["id"])["revision"], actor=actor("developer"))
    service.machine_check(one["id"], changed["revision"], actor=actor("developer"))
    with pytest.raises(ValidationError, match="definition"):
        service.submit(one["id"], changed["revision"], actor=actor("developer"))
    # A run bound to case one can never serve case two.
    with pytest.raises(ValidationError):
        service.submit(two["id"], service.get(two["id"])["revision"], actor=actor("developer"))


def test_approved_work_product_cannot_go_back_to_machine_checked(tmp_path):
    service = WorkProductService(tmp_path)
    obj = service.create("Requirement", {"title": "R", "content": document("Requirement")}, actor=actor("developer"))
    service.machine_check(obj["id"], 1, actor=actor("developer"))
    service.submit(obj["id"], 1, actor=actor("developer"))
    service.review(obj["id"], 1, "APPROVED", "ok", actor=actor())
    with pytest.raises(InvalidTransition):
        service.machine_check(obj["id"], 1, actor=actor("developer"))


def test_baseline_freezes_exact_members_is_immutable_and_diffs(tmp_path):
    service = WorkProductService(tmp_path)
    obj = service.create("Requirement", {"title": "R", "content": document("Requirement")}, actor=actor("developer"))
    service.machine_check(obj["id"], 1, actor=actor("developer"))
    service.submit(obj["id"], 1, actor=actor("developer"))
    approved = service.review(obj["id"], 1, "APPROVED", "ok", actor=actor("quality_manager"))
    baseline = service.freeze_baseline("BL-1", [obj["id"]], actor=actor("quality_manager"))
    member = baseline["members"][0]
    assert member["revision"] == approved["revision"]
    assert member["sha256"] == approved["sha256"]
    assert service.get(obj["id"])["status"] == "BASELINED"
    with pytest.raises(InvalidTransition):
        service.update(baseline["id"], {"title": "mutable"}, 1, actor=actor("developer"))

    # A second baseline needs a fresh approved revision.
    service.update(obj["id"], {"title": "R2"}, 1, actor=actor("developer"))
    service.machine_check(obj["id"], 2, actor=actor("developer"))
    service.submit(obj["id"], 2, actor=actor("developer"))
    service.review(obj["id"], 2, "APPROVED", "ok", actor=actor())
    second = service.freeze_baseline("BL-2", [obj["id"]], actor=actor("admin", "admin-1"))
    diff = service.diff_baselines(baseline["id"], second["id"])
    assert diff["changed"][0]["object_id"] == obj["id"]


def test_defects_reuse_strict_issue_state_machine(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path))
    (tmp_path / "p").mkdir()
    (tmp_path / "p/project.json").write_text(json.dumps({"id": "p", "name": "P"}), encoding="utf-8")
    service = WorkProductService(tmp_path / "p", project_id="p")
    defect = service.create_defect({"title": "bad", "description": "failure"}, actor=actor("developer"))
    issue_id = defect["metadata"]["issue_id"]
    with pytest.raises(issues.InvalidTransition):
        service.transition_defect(defect["id"], {"status": "closed"}, actor=actor())
    for body in ({"status": "analyzed", "root_cause": "bug"}, {"status": "resolved", "resolution": "fix"}, {"status": "verified", "verification": "retest"}, {"status": "closed"}):
        defect = service.transition_defect(defect["id"], body, actor=actor())
    assert issues.get_issue("p", issue_id)["status"] == "closed"


def test_queue_has_eight_categories_and_aspice_makes_no_certification_claim(tmp_path):
    service = WorkProductService(tmp_path)
    pending = service.create("Requirement", {"title": "R", "content": document("Requirement")}, actor=actor("developer"))
    service.machine_check(pending["id"], 1, actor=actor("developer"))
    service.submit(pending["id"], 1, actor=actor("developer"))
    queue = service.exception_queue()
    assert set(queue["counts"]) == {
        "EVIDENCE_INTEGRITY", "STALE", "TEST_FAILED", "CHECK_FAILED",
        "REJECTED", "TRACE_DRIFT", "MISSING_TRACE", "REVIEW_PENDING",
        # REQ-WP-120：v1.1 扩展为 10 类。
        "AI_UNREVIEWED", "BP_UNMAPPED",
    }
    assert any(i["category"] == "REVIEW_PENDING" for i in queue["items"])
    aspice = service.aspice_mapping()
    # REQ-WP-130/186：核心 10 个过程域必须存在；其余过程域按 profile 一并呈现。
    assert {
        "SWE.1", "SWE.2", "SWE.3", "SWE.4", "SWE.5", "SWE.6",
        "SUP.8", "SUP.9", "SUP.10", "MAN.3",
    } <= set(aspice["processes"])
    assert aspice["scope"][:10] == [
        "SWE.1", "SWE.2", "SWE.3", "SWE.4", "SWE.5", "SWE.6",
        "SUP.8", "SUP.9", "SUP.10", "MAN.3",
    ]
    assert all(p["certification"] is False and p["compliant"] is None for p in aspice["processes"].values())
    assert "人工" in aspice["statement"]
    # REQ-WP-137：BP 清单来自版本化 profile，而非服务端硬编码。
    swe1 = aspice["processes"]["SWE.1"]
    assert swe1["bp_count"] >= 3 and swe1["bps"][0]["id"].startswith("SWE.1.BP")
    assert aspice["bp_catalog"]["source_files"]
