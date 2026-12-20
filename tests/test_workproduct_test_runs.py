"""Real TestRun execution with raw-byte evidence and fail-closed integrity checks."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pytest

from yuleosh.desktop import workspace
from yuleosh.evidence.workproduct_service import WorkProductService


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_DESKTOP_HOME", str(tmp_path / "workspace"))
    return workspace.create_project("Real test runs")["id"]


def detailed_test_case() -> str:
    paragraph = "用于验证真实执行证据的详细工程说明，包含输入输出、失败路径、责任边界和人工评审依据。" * 30
    return "\n\n".join([
        "## 测试目标", paragraph, "## 前置条件", paragraph, "## 测试数据", paragraph,
        "## 测试步骤",
        "1. 步骤一\n动作：执行被测命令。\n预期：输出与真实返回码一致，预期文本可写 PASS。",
        "2. 步骤二\n动作：提供失败输入。\n预期：记录失败而非改写为通过。",
        "3. 步骤三\n动作：篡改原始输出。\n预期：完整性校验拒绝送审。",
        "## 预期结果", paragraph, "## 异常与边界", paragraph, "## 追溯与依赖", paragraph,
    ])


def test_execution_preserves_non_utf8_raw_bytes_and_real_exit_code(project):
    service = WorkProductService(project)
    case = service.create("TestCase", "原始输出", detailed_test_case(), object_id="TC-RAW")
    argv = [sys.executable, "-c", "import os; os.write(1, b'\\xff\\x00stdout'); os.write(2, b'\\xfestderr')"]

    run = service.execute_test_run(case["id"], argv, actor="developer", object_id="RUN-RAW")

    assert run["execution"]["status"] == "PASS"
    assert run["execution"]["exit_code"] == 0
    assert run["execution"]["argv"] == argv
    assert run["execution"]["shell"] is False
    stdout = service.execution_file(run, "stdout").read_bytes()
    stderr = service.execution_file(run, "stderr").read_bytes()
    assert stdout == b"\xff\x00stdout"
    assert stderr == b"\xfestderr"
    assert hashlib.sha256(stdout).hexdigest() == run["execution"]["stdout_sha256"]
    assert hashlib.sha256(stderr).hexdigest() == run["execution"]["stderr_sha256"]
    execution_json = json.loads(service.execution_file(run, "execution").read_text(encoding="utf-8"))
    assert execution_json["stdout_sha256"] == run["execution"]["stdout_sha256"]
    assert execution_json["status"] == "PASS"
    assert service.trace(case["id"])["downstream"][0]["is_current"] is True


def test_metacharacters_are_arguments_not_shell_commands(project, tmp_path):
    service = WorkProductService(project)
    case = service.create("TestCase", "无 shell", detailed_test_case())
    sentinel = tmp_path / "must-not-exist"

    run = service.execute_test_run(
        case["id"], ["/bin/echo", f"hello; touch {sentinel}"], actor="developer",
    )

    assert run["execution"]["status"] == "PASS"
    assert not sentinel.exists()
    assert b"hello; touch" in service.execution_file(run, "stdout").read_bytes()


def test_nonzero_exit_and_missing_executable_are_not_pass(project):
    service = WorkProductService(project)
    case = service.create("TestCase", "失败诚实性", detailed_test_case())

    failed = service.execute_test_run(case["id"], [sys.executable, "-c", "import sys; sys.exit(7)"])
    missing = service.execute_test_run(case["id"], ["/definitely/not/an/executable"])

    assert failed["execution"]["status"] == "FAIL"
    assert failed["execution"]["exit_code"] == 7
    assert missing["execution"]["status"] == "ERROR"
    assert missing["execution"]["exit_code"] is None
    assert "/definitely/not/an/executable" in missing["execution"]["error"]


def test_timeout_kills_entire_process_group(project, tmp_path):
    service = WorkProductService(project)
    case = service.create("TestCase", "进程组超时", detailed_test_case())
    sentinel = tmp_path / "child-survived"
    child_code = (
        "import time; "
        f"time.sleep(0.5); open({str(sentinel)!r}, 'w').write('survived')"
    )
    parent_code = (
        "import subprocess,sys,time; "
        f"subprocess.Popen([sys.executable, '-c', {child_code!r}]); "
        "time.sleep(30)"
    )

    started = time.monotonic()
    run = service.execute_test_run(case["id"], [sys.executable, "-c", parent_code], timeout_s=0.15)
    time.sleep(0.65)

    assert run["execution"]["status"] == "TIMEOUT"
    assert run["execution"]["timed_out"] is True
    assert run["execution"]["exit_code"] != 0
    assert time.monotonic() - started < 3
    assert not sentinel.exists()


def _checked_case_with_run(service, object_id="TC-INTEGRITY"):
    case = service.create("TestCase", "送审前完整性", detailed_test_case(), object_id=object_id)
    checked = service.machine_check(case["id"], case["revision"])
    run = service.execute_test_run(case["id"], [sys.executable, "-c", "print('real output')"])
    return service.store.get(case["id"]), run


def test_submit_recomputes_hashes_and_rejects_tampered_raw_output(project):
    service = WorkProductService(project)
    case, run = _checked_case_with_run(service)
    service.execution_file(run, "stdout").write_bytes(b"tampered")

    with pytest.raises(ValueError, match="stdout_sha256"):
        service.submit(case["id"], case["revision"])

    # Restoring real bytes makes the same evidence valid again; no status was invented.
    service.execution_file(run, "stdout").write_bytes(b"real output\n")
    ready = service.submit(case["id"], case["revision"])
    assert ready["status"] == "READY_FOR_REVIEW"


def test_review_rechecks_evidence_after_submission(project):
    service = WorkProductService(project)
    case, run = _checked_case_with_run(service)
    ready = service.submit(case["id"], case["revision"])
    service.execution_file(run, "stderr").write_bytes(b"late tamper")

    with pytest.raises(ValueError, match="stderr_sha256"):
        service.review(case["id"], ready["revision"], "APPROVED", "人工复核", actor="human", role="reviewer")


def test_unexecuted_or_skipped_run_cannot_be_treated_as_pass(project):
    service = WorkProductService(project)
    case = service.create("TestCase", "未运行", detailed_test_case(), object_id="TC-NOT-RUN")
    service.machine_check(case["id"], case["revision"])
    run = service.create("TestRun", "尚未执行", "{}", object_id="RUN-NOT-RUN")
    service.link(case["id"], run["id"])
    current = service.store.get(case["id"])

    problems = service.execution_evidence_problems(current)
    assert any("not been executed" in problem for problem in problems)
    with pytest.raises(ValueError, match="not been executed"):
        service.submit(case["id"], current["revision"])


def test_run_cannot_be_reused_for_another_test_case(project):
    service = WorkProductService(project)
    first = service.create("TestCase", "用例 A", detailed_test_case(), object_id="TC-IDENTITY-A")
    second = service.create("TestCase", "用例 B", detailed_test_case(), object_id="TC-IDENTITY-B")
    run = service.execute_test_run(first["id"], [sys.executable, "-c", "print('A')"], object_id="RUN-IDENTITY-A")

    with pytest.raises(ValueError, match="belongs to"):
        service.link(second["id"], run["id"])


def test_editing_test_definition_invalidates_previous_run(project):
    service = WorkProductService(project)
    case, _run = _checked_case_with_run(service, "TC-DEFINITION")
    changed = service.revise(case["id"], case["revision"], content=case["content"] + "\n\n4. 步骤四\n动作：新增边界。\n预期：必须重新执行。")
    checked = service.machine_check(case["id"], changed["revision"])

    with pytest.raises(ValueError, match="definition"):
        service.submit(case["id"], checked["revision"])


def test_execution_json_byte_reformat_is_detected(project):
    service = WorkProductService(project)
    case = service.create("TestCase", "执行文件字节完整性", detailed_test_case())
    run = service.execute_test_run(case["id"], [sys.executable, "-c", "print('ok')"])
    path = service.execution_file(run, "execution")
    document = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(document, sort_keys=True, separators=(",", ":")), encoding="utf-8")

    assert any("execution_json_sha256" in problem for problem in service.verify_execution(run))


def test_submit_rechecks_run_revision_after_initial_evidence_check(project, monkeypatch):
    service = WorkProductService(project)
    case, run = _checked_case_with_run(service, "TC-RACE-RUN")
    original = service.execution_evidence_problems
    raced = False

    def advance_run_after_first_check(record, **kwargs):
        nonlocal raced
        problems = original(record, **kwargs)
        if not raced:
            raced = True
            other = WorkProductService(project)
            latest = other.store.get(run["id"])
            other.store.revise(run["id"], latest["revision"], {"title": "并发改写运行"})
        return problems

    monkeypatch.setattr(service, "execution_evidence_problems", advance_run_after_first_check)
    with pytest.raises(ValueError, match="outdated execution revision"):
        service.submit(case["id"], case["revision"])


def test_review_rechecks_raw_bytes_after_initial_evidence_check(project, monkeypatch):
    service = WorkProductService(project)
    case, run = _checked_case_with_run(service, "TC-RACE-RAW")
    ready = service.submit(case["id"], case["revision"])
    original = service.execution_evidence_problems
    raced = False

    def tamper_after_first_check(record, **kwargs):
        nonlocal raced
        problems = original(record, **kwargs)
        if not raced:
            raced = True
            service.execution_file(service.store.get(run["id"]), "stdout").write_bytes(b"race tamper")
        return problems

    monkeypatch.setattr(service, "execution_evidence_problems", tamper_after_first_check)
    with pytest.raises(ValueError, match="stdout_sha256"):
        service.review(case["id"], ready["revision"], "APPROVED", "人工复核", actor="human", role="reviewer")


def test_execute_rejects_shell_style_command_string(project):
    service = WorkProductService(project)
    case = service.create("TestCase", "参数边界", detailed_test_case())

    with pytest.raises(ValueError, match="argv"):
        service.execute_test_run(case["id"], "echo unsafe")
