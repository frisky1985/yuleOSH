"""Same-point audit ZIP snapshots with independently verifiable file hashes."""

from __future__ import annotations

import hashlib
import json
import sys
import zipfile

import pytest

from yuleosh.desktop import workspace
from yuleosh.evidence.audit_pack import build_audit_pack, verify_audit_pack
from yuleosh.evidence.workproduct_service import WorkProductService


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path / "workspace"))
    return workspace.create_project("Audit packs")["id"]


def rich_requirement():
    paragraph = "审核包需求的详实内容，覆盖范围、输入输出、接口、异常、责任和人工验收依据。" * 18
    return "\n\n".join(
        f"## {heading}\n\n{paragraph}"
        for heading in ["背景与目标", "范围", "功能需求", "接口与数据", "异常与边界", "验收标准", "追溯与依赖"]
    )


def approve(service, object_id):
    current = service.store.get(object_id)
    checked = service.machine_check(object_id, current["revision"])
    ready = service.submit(object_id, checked["revision"])
    return service.review(object_id, ready["revision"], "APPROVED", "人工审核确认", actor="human", role="admin")


def test_audit_pack_hashes_every_payload_and_preserves_raw_bytes(project):
    service = WorkProductService(project)
    case = service.create("TestCase", "原始审核证据", "TestRun 自身不要求 1200 字")
    run = service.execute_test_run(
        case["id"], [sys.executable, "-c", "import os;os.write(1,b'\\xff\\x00audit')"],
        object_id="RUN-AUDIT-RAW",
    )

    result = build_audit_pack(project)
    verification = verify_audit_pack(result["path"])

    assert verification["ok"] is True, verification["problems"]
    assert result["manifest"]["hash_algorithm"] == "SHA-256"
    assert result["manifest"]["files"]
    with zipfile.ZipFile(result["path"]) as archive:
        raw_name = f"executions/{run['id']}/stdout.bin"
        raw = archive.read(raw_name)
        assert raw == b"\xff\x00audit"
        entry = next(item for item in result["manifest"]["files"] if item["path"] == raw_name)
        assert entry["sha256"] == hashlib.sha256(raw).hexdigest()
        assert entry["size"] == len(raw)
        manifest = json.loads(archive.read("manifest.json"))
        assert {item["path"] for item in manifest["files"]} | {"manifest.json"} == set(archive.namelist())
        snapshot = json.loads(archive.read("snapshot.json"))
        assert snapshot["judgment_owner"] == "HUMAN"
        assert snapshot["aspice"]["certification"] is False


def test_tampered_zip_entry_fails_independent_verification(project, tmp_path):
    service = WorkProductService(project)
    service.create("Review", "审核记录", "人工记录")
    original = build_audit_pack(project)["path"]
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(original) as source, zipfile.ZipFile(tampered, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            if name == "snapshot.json":
                data = b'{"forged": true}'
            target.writestr(name, data)

    verification = verify_audit_pack(tampered)
    assert verification["ok"] is False
    assert any("snapshot.json" in problem and "sha256" in problem for problem in verification["problems"])


def test_baseline_pack_contains_frozen_member_not_later_stale_content(project):
    service = WorkProductService(project)
    req = service.create("Requirement", "冻结需求", rich_requirement(), object_id="REQ-AUDIT-BASE")
    approved = approve(service, req["id"])
    baseline = service.create_baseline("AUDIT-B1", [req["id"]], actor="human", role="quality_manager")
    service.revise(req["id"], service.store.get(req["id"])["revision"], content=req["content"] + "\n\n基线后新增内容。")

    result = build_audit_pack(project, baseline_id=baseline["id"])

    with zipfile.ZipFile(result["path"]) as archive:
        frozen = json.loads(archive.read(f"baseline/members/{req['id']}.json"))
        current = json.loads(archive.read(f"workproducts/current/{req['id']}.json"))
        assert frozen["record_sha256"] == approved["record_sha256"]
        assert frozen["content"] == approved["content"]
        assert frozen["status"] == "APPROVED"
        assert current["status"] == "STALE"
        assert "基线后新增内容" in current["content"]
    assert verify_audit_pack(result["path"])["ok"] is True
