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


def long_doc(kind="Requirement"):
    headings = HEADINGS if kind == "Requirement" else ("评审范围", "检查依据", "发现与分析", "结论与建议", "后续行动")
    return "\n\n".join(f"## {h}\n\n" + "真实模型生成的详细设计与验证证据。" * 45 for h in headings)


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
    payload, status = _call(pid, "GET", f"test-runs/{run['id']}/raw", query={"stream": "stdout"}, user=actor("viewer"))
    assert status == 200 and base64.b64decode(payload["data_base64"]) == b"xyz"
    assert payload["sha256"] == hashlib.sha256(b"xyz").hexdigest()
    _, status = _call(pid, "GET", f"test-runs/{run['id']}/raw", query={"stream": "bad"}, user=actor("viewer"))
    assert status == 400
    _, status = _call(pid, "DELETE", case["id"], user=actor())
    assert status == 405
    _, status = _call(pid, "GET", "does-not-exist", user=actor())
    assert status == 404
    payload, status = _call(pid, "GET", "queue", user=actor("viewer"))
    assert status == 200 and "counts" in payload
    payload, status = _call(pid, "GET", "aspice", user=actor("auditor"))
    assert status == 200 and payload["certification"] is False and payload["compliant"] is None
