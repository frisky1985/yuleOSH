"""Phase 5 — LLM 调用遥测与聚合（调参依据）。

遥测不是审计证据（那是 llm-provenance 的职责）：这里只回答"哪一步最贵、
哪一步在重试、截断率多少、慢在哪"，供按步骤调 max_tokens / 超时。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from yuleosh.pipeline import telemetry


def _session(tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(session_dir=str(tmp_path / "session"))


def test_record_call_appends_jsonl_and_writes_summary(tmp_path):
    session = _session(tmp_path)

    record = telemetry.record_call(
        session,
        step="architecture",
        model="doubao",
        usage={"total_tokens": 1200, "prompt_tokens": 900, "completion_tokens": 300},
        finish_reason="stop",
        content="## Project Overview\n\nok",
        prompt_chars=8000,
        duration_ms=1500,
    )

    assert record is not None
    jsonl = tmp_path / "session" / telemetry.JSONL_NAME
    assert jsonl.exists() and len(jsonl.read_text("utf-8").strip().splitlines()) == 1
    summary = __import__("json").loads(
        (tmp_path / "session" / telemetry.SUMMARY_NAME).read_text("utf-8")
    )
    assert summary["calls"] == 1
    assert summary["total_tokens"] == 1200
    assert summary["steps"]["architecture"]["duration_ms"] == 1500


def test_truncation_is_flagged_from_finish_reason_and_content(tmp_path):
    session = _session(tmp_path)

    telemetry.record_call(
        session, step="architecture", finish_reason="length",
        content="## Design Units\n\n| DES-001 |", duration_ms=10,
    )
    telemetry.record_call(
        session, step="architecture", finish_reason="stop",
        content="正常收口的一段文本。", duration_ms=10,
    )

    rows = telemetry.load_records(tmp_path / "session" / telemetry.JSONL_NAME)
    assert rows[0]["truncated"] is True
    assert rows[1]["truncated"] is False
    summary = telemetry.summarize(tmp_path / "session" / telemetry.JSONL_NAME)
    assert summary["truncated_calls"] == 1
    assert summary["truncation_rate"] == 0.5
    assert summary["retry_steps"] == ["architecture"]


def test_summary_reports_slowest_and_failed_calls(tmp_path):
    session = _session(tmp_path)
    telemetry.record_call(session, step="a", duration_ms=10, status="success")
    telemetry.record_call(session, step="b", duration_ms=500, status="failed",
                          error="timeout")

    summary = telemetry.summarize(tmp_path / "session" / telemetry.JSONL_NAME)

    assert summary["slowest"]["step"] == "b"
    assert summary["failed_calls"] == 1


def test_telemetry_is_silent_without_session_dir(tmp_path):
    assert telemetry.record_call(SimpleNamespace(), step="x") is None


def test_telemetry_can_be_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv(telemetry.ENV_DISABLE, "0")
    session = _session(tmp_path)
    assert telemetry.record_call(session, step="x") is None
    assert not (tmp_path / "session" / telemetry.JSONL_NAME).exists()


def test_llm_call_records_telemetry_through_pipeline(tmp_path):
    """_call_llm 必须把遥测落到 session_dir（含 finish_reason/usage）。"""
    from yuleosh.pipeline.stages.llm import _call_llm

    session = SimpleNamespace(
        session_dir=str(tmp_path),
        mock_mode=True,
        llm_client=lambda system, user, **kw: {
            "content": "## Project Overview\n\nok",
            "usage": {"total_tokens": 30, "prompt_tokens": 20,
                      "completion_tokens": 10},
            "finish_reason": "length",
            "model": "doubao",
        },
        pipeline_knowledge_step_key="architecture",
        agent_constraints="",
    )

    _call_llm(session, "sys", "user", max_tokens=100)

    rows = telemetry.load_records(tmp_path / telemetry.JSONL_NAME)
    assert rows, "遥测文件必须被写入"
    assert rows[-1]["step"] == "architecture"
    assert rows[-1]["finish_reason"] == "length"
    assert rows[-1]["truncated"] is True
    assert rows[-1]["usage"]["total_tokens"] == 30


# ── 合格性测试：无部署代码时如实跳过（2027-01-02）────────────────────


def test_qualification_skips_when_no_code_was_deployed(tmp_path, monkeypatch):
    from yuleosh.pipeline.session import PipelineSession
    from yuleosh.pipeline.step_handlers.test_qualification import (
        _deploy_status,
        step_test_qualification,
    )

    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    spec = tmp_path / "spec.md"
    spec.write_text(
        "# demo\n\n### Scenario: 冷启动进入 ACC\n"
        "- GIVEN the mode is OFF\n- WHEN ignition ACC arrives\n- THEN mode is ACC\n",
        encoding="utf-8",
    )
    session = PipelineSession("qual", str(spec))
    session.project_dir = str(tmp_path)
    session.session_dir = tmp_path / "session"
    session.session_dir.mkdir()

    assert _deploy_status(tmp_path) == "absent"
    out = step_test_qualification(session)
    payload = __import__("json").loads(Path(out).read_text("utf-8"))
    assert payload["status"] == "skipped"
    assert payload["verdict"] == "skipped"
    assert "无部署代码" in payload["reason"]


def test_qualification_still_fails_when_code_exists_but_no_tests(tmp_path):
    from yuleosh.pipeline.step_handlers.test_qualification import _deploy_status

    report = tmp_path / ".yuleosh" / "reports" / "codegen-deploy.json"
    report.parent.mkdir(parents=True)
    report.write_text('{"status": "deployed"}', encoding="utf-8")

    assert _deploy_status(tmp_path) == "deployed"


def test_scenario_name_keeps_chinese_title():
    from yuleosh.pipeline.step_handlers.test_qualification import Scenario

    scenario = Scenario(
        "### Scenario: 冷启动进入 ACC\n- GIVEN a\n- WHEN b\n- THEN c"
    )
    assert scenario.name == "冷启动进入 ACC"
