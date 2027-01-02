"""切片产物回灌为部署代码（slice_deploy）。

主流水线不开 ``generate-code`` 时 codegen-deploy 一律 skipped，下游
qualification / coverage / TRACE 无代码可评 → 一条"全绿"的流水线其实什么都没
验。回灌让已验证的切片产物（冻结头 + 派生测试 + 故障注入）成为本次 run 的
部署代码，并把切片的验证事实写进报告。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from yuleosh.pipeline.slice_deploy import (
    ENV_SLICE_SOURCE,
    deploy_slice_code,
    slice_source_enabled,
)


def _project(tmp_path: Path, *, overall: str = "verified",
             verified: int = 2, total: int = 2) -> SimpleNamespace:
    base = tmp_path / "artifacts" / "generated-code"
    code_root = base / "subspecs"
    (code_root / "ScmPlatform").mkdir(parents=True)
    (code_root / "ScmPlatform" / "ScmPlatform.c").write_text(
        "int ScmPlatform_Init(void) { return 0; }\n", encoding="utf-8")
    (code_root / "ScmPlatform" / "ScmPlatform.h").write_text(
        "int ScmPlatform_Init(void);\n", encoding="utf-8")
    (code_root / "ScmCan").mkdir()
    (code_root / "ScmCan" / "ScmCan.c").write_text(
        "int ScmCan_Init(void) { return 0; }\n", encoding="utf-8")
    (code_root / "tests").mkdir()
    (code_root / "tests" / "test_ScmPlatform.c").write_text(
        "int main(void) { return 0; }\n", encoding="utf-8")
    summary = {
        "overall": overall,
        "slice_count": total,
        "verified": verified,
        "slices": [
            {"slice_id": "00-plat", "status": "verified",
             "files": ["ScmPlatform/ScmPlatform.c"], "tests": {"modules": [{}]}},
            {"slice_id": "01-can", "status": "verified",
             "files": ["ScmCan/ScmCan.c"], "tests": {"modules": [{}]}},
        ],
        "fault_injection": [{"slice_id": "00-plat", "injected": True,
                             "turned_red": True}],
    }
    (base / "subspec-run.json").write_text(json.dumps(summary), encoding="utf-8")
    return SimpleNamespace(project_dir=str(tmp_path), name="t")


def test_deploy_copies_sources_but_not_slice_tests(tmp_path):
    session = _project(tmp_path)

    report = deploy_slice_code(tmp_path, session)

    assert report is not None
    assert report["status"] == "deployed"
    assert report["source"] == "slices"
    deployed = set(report["deployed"])
    assert "src/generated/ScmPlatform/ScmPlatform.c" in deployed
    assert "src/generated/ScmCan/ScmCan.c" in deployed
    assert not any("tests/" in item for item in deployed)
    assert (tmp_path / "src" / "generated" / "ScmPlatform" / "ScmPlatform.h").exists()


def test_report_carries_slice_verification_facts(tmp_path):
    session = _project(tmp_path)

    report = deploy_slice_code(tmp_path, session)

    assert report["slices"]["verified"] == 2
    assert report["slices"]["total"] == 2
    assert report["slices"]["fault_injection"][0]["turned_red"] is True
    assert len(report["slices"]["details"]) == 2


def test_report_carries_contract_gaps(tmp_path):
    """实现自述缺失接口要随部署报告一起进证据链（契约不完整的根因）。"""
    session = _project(tmp_path)
    summary_path = tmp_path / "artifacts" / "generated-code" / "subspec-run.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    summary["contract_gaps"] = ["ScmPosition_PeriodicControlEntry"]
    summary_path.write_text(json.dumps(summary), encoding="utf-8")

    report = deploy_slice_code(tmp_path, session)

    assert report["slices"]["contract_gaps"] == [
        "ScmPosition_PeriodicControlEntry"]


def test_no_deploy_when_slices_not_all_verified(tmp_path):
    session = _project(tmp_path, overall="failed", verified=1, total=2)

    assert deploy_slice_code(tmp_path, session) is None
    assert not (tmp_path / "src" / "generated").exists()


def test_no_deploy_without_slice_run(tmp_path):
    session = SimpleNamespace(project_dir=str(tmp_path), name="t")
    assert deploy_slice_code(tmp_path, session) is None


def test_env_flag_gates_slice_source(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_SLICE_SOURCE, raising=False)
    assert slice_source_enabled() is False
    monkeypatch.setenv(ENV_SLICE_SOURCE, "1")
    assert slice_source_enabled() is True
