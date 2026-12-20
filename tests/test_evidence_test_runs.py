#!/usr/bin/env python3

# @tests src/yuleosh/evidence/workproduct_service.py
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Tests for executed/imported test-run evidence and integrity checks."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

from yuleosh.evidence.workproduct_service import InvalidTransition, WorkProductService
from yuleosh.evidence.workproduct_store import WorkProductStore


@pytest.fixture
def service(tmp_path: Path) -> WorkProductService:
    return WorkProductService(WorkProductStore(tmp_path))


@pytest.fixture
def case(service: WorkProductService) -> dict:
    return service.create("TestCase", "case", {"purpose": "exercise evidence"}, actor="author")


def _execute(
    service: WorkProductService, case: dict, code: str = "print('ok')", source: str = "host", **kwargs
):
    return service.execute_test_run(
        source=source,
        case_ids=[case["id"]],
        argv=[sys.executable, "-c", code],
        actor="runner",
        **kwargs,
    )


def _register(
    service: WorkProductService,
    case: dict,
    execution: str = "IMPORTED",
    result: str = "PASS",
    raw_log: bytes = b"externalPASS\r\n",
    source: str = "external",
):
    return service.register_test_run(
        source=source,
        case_ids=[case["id"]],
        execution=execution,
        result=result,
        raw_log=raw_log,
        actor="importer",
    )


def _assert_complete(run: dict) -> None:
    assert run["type"] == "TestRun"
    assert run["status"] == "MACHINE_CHECKED"
    assert run["status"] != "APPROVED"
    assert run["summary"]["blocking"] == 0
    for name in ("raw_json", "raw_log"):
        path = Path(run["fields"][f"{name}_path"])
        payload = path.read_bytes()
        assert path.is_absolute()
        assert path.is_file()
        assert len(payload) == run["fields"][f"{name}_bytes"]
        assert hashlib.sha256(payload).hexdigest() == run["fields"][f"{name}_sha256"]


def _rewrite_current(service: WorkProductService, run: dict, changes: dict) -> None:
    path = service.store.objects_dir / f"{run['id']}.json"
    current = json.loads(path.read_text(encoding="utf-8"))
    current.update(changes)
    path.write_text(json.dumps(current), encoding="utf-8")


def _document_sha256(document) -> str:
    payload = json.dumps(document, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _synchronize_fields(
    service: WorkProductService, run: dict, fields: dict, sync_document: bool = False
) -> None:
    path = Path(run["fields"]["raw_json_path"])
    execution = json.loads(path.read_text(encoding="utf-8"))
    for key in (
        "evidence_id", "source", "execution", "result", "argv", "cwd",
        "started_at", "finished_at", "exit_code", "timeout_seconds", "timed_out",
    ):
        execution[key] = copy.deepcopy(fields[key])
    execution["imported"] = fields["execution"] == "IMPORTED"
    payload = (json.dumps(execution, indent=2, sort_keys=True) + "\n").encode("utf-8")
    path.write_bytes(payload)
    fields["raw_json_bytes"] = len(payload)
    fields["raw_json_sha256"] = hashlib.sha256(payload).hexdigest()
    changes = {"fields": fields}
    if sync_document:
        document = copy.deepcopy(run["document"])
        for key in ("source", "execution", "result", "evidence_id"):
            document[key] = copy.deepcopy(fields[key])
        changes.update(document=document, content_sha256=_document_sha256(document))
    _rewrite_current(service, run, changes)


def test_execute_pass_persists_evidence_trace_and_survives_restart(
    service: WorkProductService, case: dict, tmp_path: Path
):
    run = _execute(service, case)

    _assert_complete(run)
    fields = run["fields"]
    assert fields["source"] == "host"
    assert fields["execution"] == "EXECUTED"
    assert fields["result"] == "PASS"
    assert fields["argv"][:2] == [sys.executable, "-c"]
    assert fields["exit_code"] == 0
    assert fields["timed_out"] is False
    assert fields["started_at"] and fields["finished_at"]
    assert Path(fields["raw_log_path"]).read_bytes() == b"ok\n"
    assert Path(fields["raw_log_path"]).name == "raw.log"
    assert Path(fields["raw_json_path"]).name == "execution.json"
    assert Path(fields["raw_log_path"]).parent == Path(fields["raw_json_path"]).parent
    assert Path(fields["raw_log_path"]).parent.parent == (
        tmp_path / "evidence" / "workbench" / "test-runs"
    )
    execution = json.loads(Path(fields["raw_json_path"]).read_text(encoding="utf-8"))
    assert execution["output"] == "ok\n"
    assert execution["exit_code"] == 0
    assert execution["result"] == "PASS"
    assert run["links"] == [{
        "target_id": case["id"],
        "target_revision": case["revision"],
        "target_content_sha256": case["content_sha256"],
        "relation": "executes",
    }]

    reopened = WorkProductService(WorkProductStore(tmp_path))
    loaded = reopened.get(run["id"])
    assert loaded["fields"] == fields
    assert Path(loaded["fields"]["raw_log_path"]).read_bytes() == b"ok\n"
    assert reopened.machine_check(run["id"], actor="recheck")["status"] == "MACHINE_CHECKED"


def test_execute_nonzero_is_fail_and_never_infers_pass_from_output(
    service: WorkProductService, case: dict
):
    run = _execute(service, case, "print('PASS in text'); raise SystemExit(7)")

    _assert_complete(run)
    assert run["fields"]["result"] == "FAIL"
    assert run["fields"]["exit_code"] == 7
    assert b"PASS in text" in Path(run["fields"]["raw_log_path"]).read_bytes()


def test_execute_combines_stdout_and_stderr(service: WorkProductService, case: dict):
    code = (
        "import sys; print('stdout-line', flush=True); "
        "print('stderr-line', file=sys.stderr, flush=True)"
    )
    run = _execute(service, case, code)

    assert run["fields"]["result"] == "PASS"
    assert Path(run["fields"]["raw_log_path"]).read_bytes() == b"stdout-line\nstderr-line\n"


def test_execute_timeout_is_honest_fail_with_captured_log(
    service: WorkProductService, case: dict
):
    run = _execute(
        service,
        case,
        "import time; print('before-timeout', flush=True); time.sleep(5)",
        timeout_seconds=0.2,
    )

    _assert_complete(run)
    assert run["fields"]["execution"] == "EXECUTED"
    assert run["fields"]["result"] == "FAIL"
    assert run["fields"]["timed_out"] is True
    assert run["fields"]["exit_code"] is None
    raw = Path(run["fields"]["raw_log_path"]).read_bytes()
    assert b"before-timeout" in raw
    execution = json.loads(Path(run["fields"]["raw_json_path"]).read_text(encoding="utf-8"))
    assert execution["timed_out"] is True
    assert execution["exit_code"] is None
    assert execution["output"].encode("utf-8") == raw


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups are required")
def test_execute_timeout_kills_grandchildren_in_the_process_group(
    service: WorkProductService, case: dict
):
    code = (
        "import subprocess, sys, time; "
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
        "print(child.pid, flush=True); time.sleep(60)"
    )

    run = _execute(service, case, code, timeout_seconds=0.3)

    assert run["fields"]["timed_out"] is True
    grandchild_pid = int(Path(run["fields"]["raw_log_path"]).read_text().strip())
    try:
        deadline = time.monotonic() + 2
        while True:
            try:
                os.kill(grandchild_pid, 0)
            except ProcessLookupError:
                break
            stat_path = Path(f"/proc/{grandchild_pid}/stat")
            if stat_path.exists() and stat_path.read_text().split()[2] == "Z":
                break
            if time.monotonic() >= deadline:
                pytest.fail("timed-out execution left its grandchild process alive")
            time.sleep(0.02)
    finally:
        try:
            os.kill(grandchild_pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


@pytest.mark.parametrize("argv", [[], "", "python -c pass", [sys.executable, ""], [sys.executable, "   "], [None]])
def test_execute_rejects_invalid_argv_without_starting_a_process(
    service: WorkProductService, case: dict, monkeypatch: pytest.MonkeyPatch, argv
):
    def forbidden(*args, **kwargs):
        raise AssertionError("subprocess must not start")

    monkeypatch.setattr("yuleosh.evidence.workproduct_service.subprocess.run", forbidden)
    with pytest.raises(ValueError):
        service.execute_test_run("host", [case["id"]], argv, actor="runner")
    assert not [item for item in service.list() if item["type"] == "TestRun"]


@pytest.mark.parametrize("timeout", [0, -1, True, False, "1", None, 3601, float("nan"), float("inf")])
def test_execute_rejects_invalid_timeout_without_starting_a_process(
    service: WorkProductService, case: dict, monkeypatch: pytest.MonkeyPatch, timeout
):
    def forbidden(*args, **kwargs):
        raise AssertionError("subprocess must not start")

    monkeypatch.setattr("yuleosh.evidence.workproduct_service.subprocess.run", forbidden)
    with pytest.raises(ValueError):
        _execute(service, case, timeout_seconds=timeout)
    assert not [item for item in service.list() if item["type"] == "TestRun"]


def test_execute_rejects_cwd_outside_project_without_starting_a_process(
    service: WorkProductService, case: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    outside = tmp_path.parent
    escape = tmp_path / "escape"
    escape.symlink_to(outside, target_is_directory=True)

    def forbidden(*args, **kwargs):
        raise AssertionError("subprocess must not start")

    monkeypatch.setattr("yuleosh.evidence.workproduct_service.subprocess.run", forbidden)
    for cwd in (outside, escape, tmp_path / ".." / "outside"):
        with pytest.raises(ValueError):
            _execute(service, case, cwd=cwd)
    assert not [item for item in service.list() if item["type"] == "TestRun"]


@pytest.mark.parametrize("operation", ["execute", "register"])
def test_test_runs_root_symlink_escape_is_rejected_before_recording(
    service: WorkProductService,
    case: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
):
    root = tmp_path / "evidence" / "workbench" / "test-runs"
    root.parent.mkdir(parents=True, exist_ok=True)
    outside = tmp_path.parent / f"{tmp_path.name}-outside-{operation}"
    outside.mkdir()
    root.symlink_to(outside, target_is_directory=True)

    def forbidden(*args, **kwargs):
        raise AssertionError("subprocess must not start")

    monkeypatch.setattr("yuleosh.evidence.workproduct_service.subprocess.Popen", forbidden)
    with pytest.raises(ValueError, match="evidence root"):
        if operation == "execute":
            _execute(service, case)
        else:
            _register(service, case)

    assert not [item for item in service.list() if item["type"] == "TestRun"]
    assert not list(outside.iterdir())


def test_machine_check_rejects_existing_run_when_test_runs_root_escapes(
    service: WorkProductService, case: dict, tmp_path: Path
):
    run = _execute(service, case)
    root = tmp_path / "evidence" / "workbench" / "test-runs"
    outside = tmp_path.parent / f"{tmp_path.name}-outside-existing"
    root.rename(outside)
    root.symlink_to(outside, target_is_directory=True)

    checked = service.machine_check(run["id"], actor="checker")

    assert checked["status"] == "DRAFT"
    assert checked["summary"]["blocking"] > 0


def test_execute_accepts_a_resolved_project_subdirectory_as_cwd(
    service: WorkProductService, case: dict, tmp_path: Path
):
    cwd = tmp_path / "subdir"
    cwd.mkdir()
    run = _execute(service, case, "import os; print(os.getcwd())", cwd=cwd)

    assert run["fields"]["cwd"] == str(cwd.resolve())
    assert Path(run["fields"]["raw_log_path"]).read_text().strip() == str(cwd.resolve())


@pytest.mark.parametrize("problem", ["empty", "duplicate", "unknown", "wrong_type", "string"])
def test_execute_validates_cases_before_starting_a_process(
    service: WorkProductService,
    case: dict,
    monkeypatch: pytest.MonkeyPatch,
    problem: str,
):
    case_ids = {
        "empty": [],
        "duplicate": [case["id"], case["id"]],
        "unknown": ["TC-20261220-deadbeef"],
        "string": case["id"],
    }.get(problem)
    if problem == "wrong_type":
        requirement = service.create("Requirement", "not-a-case", {"text": "no"}, actor="author")
        case_ids = [requirement["id"]]

    def forbidden(*args, **kwargs):
        raise AssertionError("subprocess must not start")

    monkeypatch.setattr("yuleosh.evidence.workproduct_service.subprocess.run", forbidden)
    with pytest.raises((ValueError, FileNotFoundError)):
        service.execute_test_run(
            "host", case_ids, [sys.executable, "-c", "print('bad')"], actor="runner"
        )
    assert not [item for item in service.list() if item["type"] == "TestRun"]


@pytest.mark.parametrize("source", ["external", "SIL", "mock", "simulated"])
def test_execute_rejects_external_and_simulated_sources(
    service: WorkProductService, case: dict, monkeypatch: pytest.MonkeyPatch, source: str
):
    def forbidden(*args, **kwargs):
        raise AssertionError("subprocess must not start")

    monkeypatch.setattr("yuleosh.evidence.workproduct_service.subprocess.run", forbidden)
    with pytest.raises(ValueError, match="IMPORTED"):
        _execute(service, case, source=source)
    assert not [item for item in service.list() if item["type"] == "TestRun"]


def test_register_imported_pass_preserves_arbitrary_bytes(
    service: WorkProductService, case: dict
):
    raw = b"\x00\xffexternal\r\nPASS\x00"
    run = _register(service, case, raw_log=raw)

    _assert_complete(run)
    assert run["fields"]["execution"] == "IMPORTED"
    assert run["fields"]["result"] == "PASS"
    assert run["fields"]["exit_code"] is None
    assert Path(run["fields"]["raw_log_path"]).read_bytes() == raw
    execution = json.loads(Path(run["fields"]["raw_json_path"]).read_text(encoding="utf-8"))
    assert execution["imported"] is True
    assert execution["import"]["actor"] == "importer"
    assert execution["result"] == "PASS"


def test_register_uses_explicit_result_not_log_text(service: WorkProductService, case: dict):
    run = _register(service, case, result="FAIL", raw_log=b"PASS")
    assert run["fields"]["result"] == "FAIL"
    assert run["status"] == "MACHINE_CHECKED"


@pytest.mark.parametrize(
    "execution,result,source",
    [("SKIPPED", "SKIPPED", "planner"), ("NOT_RUN", "NOT_RUN", "manual")],
)
def test_register_supports_honest_unexecuted_states(
    service: WorkProductService, case: dict, execution: str, result: str, source: str
):
    run = _register(
        service, case, execution=execution, result=result, raw_log=b"", source=source
    )
    _assert_complete(run)
    assert run["fields"]["execution"] == execution
    assert run["fields"]["result"] == result


@pytest.mark.parametrize(
    "execution,result",
    [("SKIPPED", "PASS"), ("NOT_RUN", "PASS"), ("SKIPPED", "FAIL"), ("NOT_RUN", "FAIL"), ("IMPORTED", "SKIPPED")],
)
def test_register_rejects_impossible_execution_result_combinations_before_create(
    service: WorkProductService, case: dict, execution: str, result: str
):
    with pytest.raises(ValueError) as exc_info:
        _register(service, case, execution=execution, result=result)
    if result == "PASS":
        assert "PASS requires EXECUTED" in str(exc_info.value)
    assert not [item for item in service.list() if item["type"] == "TestRun"]


@pytest.mark.parametrize("source", ["external", "SIL", "mock", "simulated", "host"])
def test_register_rejects_executed_records_without_real_execution(
    service: WorkProductService, case: dict, source: str
):
    with pytest.raises(ValueError):
        _register(service, case, source=source, execution="EXECUTED")
    assert not [item for item in service.list() if item["type"] == "TestRun"]


@pytest.mark.parametrize("raw_log", ["PASS", None, 123, object()])
def test_register_requires_bytes_like_raw_log(
    service: WorkProductService, case: dict, raw_log
):
    with pytest.raises(ValueError):
        _register(service, case, raw_log=raw_log)
    assert not [item for item in service.list() if item["type"] == "TestRun"]


def test_register_accepts_bytearray_and_memoryview(service: WorkProductService, case: dict):
    first = _register(service, case, raw_log=bytearray(b"first"))
    second = _register(service, case, raw_log=memoryview(b"second"))
    assert Path(first["fields"]["raw_log_path"]).read_bytes() == b"first"
    assert Path(second["fields"]["raw_log_path"]).read_bytes() == b"second"
    assert first["fields"]["raw_log_path"] != second["fields"]["raw_log_path"]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO support is required")
def test_machine_check_rejects_fifo_evidence_without_blocking(
    service: WorkProductService, case: dict
):
    run = _execute(service, case)
    fifo = Path(run["fields"]["raw_log_path"])
    fifo.unlink()
    os.mkfifo(fifo)
    outcome = {}

    def check() -> None:
        try:
            outcome["run"] = service.machine_check(run["id"], actor="checker")
        except BaseException as exc:  # pragma: no cover - surfaced by assertions below
            outcome["error"] = exc

    thread = threading.Thread(target=check, daemon=True)
    thread.start()
    thread.join(timeout=0.5)
    completed = not thread.is_alive()
    try:
        if not completed:
            with fifo.open("wb") as writer:
                writer.write(b"")
        thread.join(timeout=2)
    finally:
        fifo.unlink(missing_ok=True)

    assert completed, "machine check blocked while opening FIFO evidence"
    assert not thread.is_alive()
    assert "error" not in outcome
    assert outcome["run"]["status"] == "DRAFT"
    assert any(
        issue["check"] == "test_run_raw_log" for issue in outcome["run"]["issues"]
    )


@pytest.mark.parametrize("mutation", ["log", "json", "delete_log", "delete_json"])
def test_machine_check_blocks_tampered_or_missing_evidence(
    service: WorkProductService, case: dict, mutation: str
):
    run = _execute(service, case)
    log_path = Path(run["fields"]["raw_log_path"])
    json_path = Path(run["fields"]["raw_json_path"])
    if mutation == "log":
        log_path.write_bytes(b"tampered")
    elif mutation == "json":
        json_path.write_text('{"result": "PASS"}', encoding="utf-8")
    elif mutation == "delete_log":
        log_path.unlink()
    else:
        json_path.unlink()

    checked = service.machine_check(run["id"], actor="checker")
    assert checked["status"] == "DRAFT"
    assert checked["summary"]["blocking"] > 0
    assert checked["issues"]


@pytest.mark.parametrize("target", ["raw_log_path", "raw_json_path"])
@pytest.mark.parametrize("escape", ["dotdot", "symlink"])
def test_machine_check_blocks_evidence_path_escape_even_with_recomputed_metadata(
    service: WorkProductService, case: dict, tmp_path: Path, target: str, escape: str
):
    run = _execute(service, case)
    original = Path(run["fields"][target])
    outside = tmp_path / f"outside-{target}"
    outside.write_bytes(original.read_bytes())
    if escape == "dotdot":
        candidate = original.parent / ".." / ".." / ".." / outside.name
    else:
        candidate = original.parent / f"escape-{target}"
        candidate.symlink_to(outside)

    fields = copy.deepcopy(run["fields"])
    fields[target] = str(candidate)
    prefix = target.removesuffix("_path")
    payload = outside.read_bytes()
    fields[f"{prefix}_bytes"] = len(payload)
    fields[f"{prefix}_sha256"] = hashlib.sha256(payload).hexdigest()
    _rewrite_current(service, run, {"fields": fields})

    checked = service.machine_check(run["id"], actor="checker")
    assert checked["status"] == "DRAFT"
    assert any(issue["check"] == f"test_run_{prefix}_path" for issue in checked["issues"])


def test_machine_check_requires_at_least_one_executes_link(
    service: WorkProductService, case: dict
):
    run = _execute(service, case)
    revised = service.revise(run["id"], {"links": []}, actor="editor")

    checked = service.machine_check(revised["id"], actor="checker")
    assert checked["status"] == "DRAFT"
    assert any(issue["check"] == "test_run_executes" for issue in checked["issues"])


def test_generic_test_run_without_evidence_cannot_pass_nonempty_check(
    service: WorkProductService,
):
    run = service.create("TestRun", "incomplete", {"note": "not enough"}, actor="editor")
    checked = service.machine_check(run["id"], actor="checker")
    assert checked["status"] == "DRAFT"
    assert checked["summary"]["blocking"] > 0


@pytest.mark.parametrize(
    "field,value",
    [("argv", "not-a-list"), ("exit_code", True), ("timed_out", "no"), ("raw_log_bytes", "4"), ("raw_log_path", [])],
)
def test_machine_check_turns_bad_field_types_into_blocking_results(
    service: WorkProductService, case: dict, field: str, value
):
    run = _execute(service, case)
    fields = copy.deepcopy(run["fields"])
    fields[field] = value
    _rewrite_current(service, run, {"fields": fields})

    checked = service.machine_check(run["id"], actor="checker")
    assert checked["status"] == "DRAFT"
    assert checked["summary"]["blocking"] > 0


def test_machine_check_compares_execution_json_with_fields_not_only_hashes(
    service: WorkProductService, case: dict
):
    run = _execute(service, case)
    path = Path(run["fields"]["raw_json_path"])
    execution = json.loads(path.read_text(encoding="utf-8"))
    execution["result"] = "FAIL"
    payload = (json.dumps(execution, indent=2, sort_keys=True) + "\n").encode("utf-8")
    path.write_bytes(payload)
    fields = copy.deepcopy(run["fields"])
    fields["raw_json_bytes"] = len(payload)
    fields["raw_json_sha256"] = hashlib.sha256(payload).hexdigest()
    _rewrite_current(service, run, {"fields": fields})

    checked = service.machine_check(run["id"], actor="checker")
    assert checked["status"] == "DRAFT"
    assert any(issue["check"] == "test_run_execution_json" for issue in checked["issues"])


def test_machine_check_rejects_sil_masquerading_as_executed(
    service: WorkProductService, case: dict
):
    run = _execute(service, case)
    fields = copy.deepcopy(run["fields"])
    fields["source"] = "SIL"
    _rewrite_current(service, run, {"fields": fields})

    checked = service.machine_check(run["id"], actor="checker")
    assert checked["status"] == "DRAFT"
    assert any(issue["check"] == "test_run_source" for issue in checked["issues"])


@pytest.mark.parametrize(
    "execution,result,source",
    [
        ("executed", "PASS", "host"),
        (" EXECUTED ", " PASS ", "host"),
        ("executed", "PASS", "SIL"),
    ],
)
def test_machine_check_rejects_noncanonical_execution_and_result_even_when_synchronized(
    service: WorkProductService, case: dict, execution: str, result: str, source: str
):
    run = _execute(service, case, "raise SystemExit(9)")
    fields = copy.deepcopy(run["fields"])
    fields.update(execution=execution, result=result, source=source)
    _synchronize_fields(service, run, fields, sync_document=True)

    checked = service.machine_check(run["id"], actor="checker")

    assert checked["status"] == "DRAFT"
    assert any(
        issue["check"] == "test_run_execution_result" for issue in checked["issues"]
    )


def test_document_fail_to_pass_tampering_cannot_be_checked_or_approved(
    service: WorkProductService, case: dict
):
    run = _execute(service, case, "raise SystemExit(4)")
    document = copy.deepcopy(run["document"])
    document["result"] = "PASS"
    revised = service.revise(run["id"], {"document": document}, actor="attacker")

    checked = service.machine_check(revised["id"], actor="checker")

    assert checked["status"] == "DRAFT"
    assert any(issue["check"] == "test_run_document" for issue in checked["issues"])
    with pytest.raises(InvalidTransition):
        service.submit_review(revised["id"], actor="attacker")


@pytest.mark.parametrize(
    "key,value",
    [("source", "other-host"), ("execution", "IMPORTED"), ("evidence_id", "other-evidence")],
)
def test_machine_check_requires_every_document_summary_field_to_match(
    service: WorkProductService, case: dict, key: str, value: str
):
    run = _execute(service, case)
    document = copy.deepcopy(run["document"])
    document[key] = value
    revised = service.revise(run["id"], {"document": document}, actor="attacker")

    checked = service.machine_check(revised["id"], actor="checker")

    assert checked["status"] == "DRAFT"
    assert any(issue["check"] == "test_run_document" for issue in checked["issues"])


@pytest.mark.parametrize("document", [None, [], "text", {"source": "host"}])
def test_machine_check_safely_rejects_malformed_or_incomplete_document(
    service: WorkProductService, case: dict, document
):
    run = _execute(service, case)
    revised = service.revise(run["id"], {"document": document}, actor="attacker")

    checked = service.machine_check(revised["id"], actor="checker")

    assert checked["status"] == "DRAFT"
    assert any(issue["check"] == "test_run_document" for issue in checked["issues"])


@pytest.mark.parametrize("exit_code,expected", [(0, "PASS"), (5, "FAIL")])
def test_execute_preserves_non_utf8_output_and_uses_exit_code_for_result(
    service: WorkProductService, case: dict, exit_code: int, expected: str
):
    code = f"import os; os.write(1, b'\\xff'); raise SystemExit({exit_code})"

    run = _execute(service, case, code)

    assert run["fields"]["result"] == expected
    assert run["fields"]["exit_code"] == exit_code
    assert Path(run["fields"]["raw_log_path"]).read_bytes() == b"\xff"
    execution = json.loads(Path(run["fields"]["raw_json_path"]).read_text(encoding="utf-8"))
    assert execution["output"] == "\ufffd"


@pytest.mark.parametrize(
    "execution,result,source",
    [
        ("IMPORTED", "PASS", "external"),
        ("SKIPPED", "SKIPPED", "planner"),
        ("NOT_RUN", "NOT_RUN", "manual"),
    ],
)
@pytest.mark.parametrize(
    "field,value",
    [
        ("argv", ["fake-command"]),
        ("cwd", "/tmp"),
        ("started_at", "2026-01-01T00:00:00+00:00"),
        ("finished_at", "2026-01-01T00:00:01+00:00"),
        ("exit_code", 0),
        ("timeout_seconds", 10),
        ("timed_out", True),
    ],
)
def test_machine_check_rejects_forged_execution_metadata_on_non_executed_runs(
    service: WorkProductService,
    case: dict,
    execution: str,
    result: str,
    source: str,
    field: str,
    value,
):
    run = _register(
        service, case, execution=execution, result=result, source=source, raw_log=b"evidence"
    )
    fields = copy.deepcopy(run["fields"])
    fields[field] = value
    _synchronize_fields(service, run, fields)

    checked = service.machine_check(run["id"], actor="checker")

    assert checked["status"] == "DRAFT"
    assert any(issue["check"] == "test_run_non_executed" for issue in checked["issues"])


@pytest.mark.parametrize("field", ["started_at", "finished_at"])
@pytest.mark.parametrize("value", ["not-a-time", "2026-01-01T00:00:00"])
def test_machine_check_rejects_invalid_or_naive_executed_timestamps(
    service: WorkProductService, case: dict, field: str, value: str
):
    run = _execute(service, case)
    fields = copy.deepcopy(run["fields"])
    fields[field] = value
    _synchronize_fields(service, run, fields)

    checked = service.machine_check(run["id"], actor="checker")

    assert checked["status"] == "DRAFT"
    assert any(issue["check"] == "test_run_executed" for issue in checked["issues"])


def test_machine_check_rejects_reversed_executed_timestamps(
    service: WorkProductService, case: dict
):
    run = _execute(service, case)
    fields = copy.deepcopy(run["fields"])
    fields.update(
        started_at="2026-01-01T00:00:02+00:00",
        finished_at="2026-01-01T00:00:01+00:00",
    )
    _synchronize_fields(service, run, fields)

    checked = service.machine_check(run["id"], actor="checker")

    assert checked["status"] == "DRAFT"
    assert any(issue["check"] == "test_run_executed" for issue in checked["issues"])


@pytest.mark.parametrize("source", ["external", "import", "imported"])
@pytest.mark.parametrize("execution,result", [("SKIPPED", "SKIPPED"), ("NOT_RUN", "NOT_RUN")])
def test_register_rejects_unexecuted_states_for_external_evidence_sources(
    service: WorkProductService, case: dict, source: str, execution: str, result: str
):
    with pytest.raises(ValueError, match="IMPORTED"):
        _register(
            service, case, source=source, execution=execution, result=result, raw_log=b""
        )
    assert not [item for item in service.list() if item["type"] == "TestRun"]


@pytest.mark.parametrize("source", ["external", "import", "imported"])
def test_machine_check_requires_external_evidence_sources_to_be_imported(
    service: WorkProductService, case: dict, source: str
):
    run = _register(
        service, case, source="planner", execution="SKIPPED", result="SKIPPED", raw_log=b""
    )
    fields = copy.deepcopy(run["fields"])
    fields["source"] = source
    _synchronize_fields(service, run, fields, sync_document=True)

    checked = service.machine_check(run["id"], actor="checker")

    assert checked["status"] == "DRAFT"
    assert any(issue["check"] == "test_run_source" for issue in checked["issues"])


@pytest.mark.parametrize(
    "evidence_id", ["", "not-an-evidence-id", "A" * 32, "a" * 31, None]
)
def test_machine_check_rejects_invalid_evidence_id_even_when_synchronized(
    service: WorkProductService, case: dict, evidence_id
):
    run = _execute(service, case)
    fields = copy.deepcopy(run["fields"])
    fields["evidence_id"] = evidence_id
    _synchronize_fields(service, run, fields, sync_document=True)

    checked = service.machine_check(run["id"], actor="checker")

    assert checked["status"] == "DRAFT"
    assert any(issue["check"] == "test_run_evidence_id" for issue in checked["issues"])


@pytest.mark.parametrize(
    "key,value",
    [
        ("actor", None),
        ("actor", ""),
        ("actor", "   "),
        ("actor", 123),
        ("recorded_at", None),
        ("recorded_at", "not-a-time"),
        ("recorded_at", "2026-01-01T00:00:00"),
    ],
)
def test_machine_check_rejects_invalid_import_metadata_with_valid_hashes(
    service: WorkProductService, case: dict, key: str, value
):
    run = _register(service, case)
    path = Path(run["fields"]["raw_json_path"])
    execution = json.loads(path.read_text(encoding="utf-8"))
    execution["import"][key] = value
    payload = (json.dumps(execution, indent=2, sort_keys=True) + "\n").encode("utf-8")
    path.write_bytes(payload)
    fields = copy.deepcopy(run["fields"])
    fields["raw_json_bytes"] = len(payload)
    fields["raw_json_sha256"] = hashlib.sha256(payload).hexdigest()
    _rewrite_current(service, run, {"fields": fields})

    checked = service.machine_check(run["id"], actor="checker")

    assert checked["status"] == "DRAFT"
    assert any(issue["check"] == "test_run_execution_json" for issue in checked["issues"])


@pytest.mark.parametrize("actor", [None, "", "   ", 123])
def test_register_rejects_missing_or_non_string_actor(
    service: WorkProductService, case: dict, actor
):
    with pytest.raises(ValueError, match="actor"):
        service.register_test_run(
            source="external",
            case_ids=[case["id"]],
            execution="IMPORTED",
            result="PASS",
            raw_log=b"evidence",
            actor=actor,
        )

    assert not [item for item in service.list() if item["type"] == "TestRun"]


@pytest.mark.parametrize("failure", ["raw.log", "execution.json", "store.create"])
def test_recording_failure_removes_only_the_new_evidence_directory(
    service: WorkProductService,
    case: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
):
    root = tmp_path / "evidence" / "workbench" / "test-runs"
    before = set(root.iterdir()) if root.exists() else set()
    if failure == "store.create":
        def fail_create(*args, **kwargs):
            raise OSError("injected store.create failure")

        monkeypatch.setattr(service.store, "create", fail_create)
    else:
        original_write = service._write_new_evidence

        def fail_write(path: Path, payload: bytes) -> None:
            if path.name == failure:
                raise OSError(f"injected {failure} write failure")
            original_write(path, payload)

        monkeypatch.setattr(service, "_write_new_evidence", fail_write)

    with pytest.raises(OSError, match="injected"):
        _register(service, case)

    after = set(root.iterdir()) if root.exists() else set()
    assert after == before
    assert not [item for item in service.list() if item["type"] == "TestRun"]


@pytest.mark.parametrize("stage", ["revise", "machine_check"])
def test_post_create_failure_preserves_persisted_evidence(
    service: WorkProductService,
    case: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
):
    def fail(*args, **kwargs):
        raise RuntimeError(f"injected {stage} failure")

    monkeypatch.setattr(service, stage, fail)
    with pytest.raises(RuntimeError, match="injected"):
        _register(service, case)

    runs = [item for item in service.list() if item["type"] == "TestRun"]
    assert len(runs) == 1
    evidence_dir = (
        tmp_path
        / "evidence"
        / "workbench"
        / "test-runs"
        / runs[0]["document"]["evidence_id"]
    )
    assert (evidence_dir / "raw.log").read_bytes() == b"externalPASS\r\n"
    assert (evidence_dir / "execution.json").is_file()


def test_submit_revalidates_raw_evidence_without_changing_the_current_revision(
    service: WorkProductService, case: dict
):
    run = _execute(service, case)
    Path(run["fields"]["raw_log_path"]).write_bytes(b"tampered")
    before = service.get(run["id"])

    with pytest.raises(InvalidTransition):
        service.submit_review(run["id"], actor="author")

    assert service.get(run["id"]) == before


def test_review_revalidates_raw_evidence_without_changing_the_current_revision(
    service: WorkProductService, case: dict
):
    run = _execute(service, case)
    service.submit_review(run["id"], actor="author")
    Path(run["fields"]["raw_json_path"]).write_bytes(b'{"tampered": true}')
    before = service.get(run["id"])

    with pytest.raises(InvalidTransition):
        service.review(run["id"], "APPROVED", actor="reviewer", role="reviewer")

    assert service.get(run["id"]) == before
