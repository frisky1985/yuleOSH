"""LLM 调用溯源（provenance）单元测试。

覆盖：
- 策略解析（默认 record / 严格 strict 的四种来源）
- record_call：字段、哈希链、侧车证据、mock 跳过
- bind_artifact：产物 → 调用绑定
- audit_run R1–R7：干净运行 pass、各类篡改/缺口 fail
"""

# @tests src/yuleosh/pipeline/llm_provenance.py

import json
from types import SimpleNamespace

import pytest

from yuleosh.pipeline import llm_provenance as prov
from yuleosh.pipeline.session import PipelineSession


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.delenv(prov.STRICT_AUDIT_ENV, raising=False)
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    s = PipelineSession("prov-test", str(spec))
    s.pipeline_knowledge_step_key = "arch-review"
    return s


def _record(session, step="arch-review", content="hello", temperature=0.3):
    return prov.record_call(
        session,
        step_key=step,
        system_prompt="sys",
        user_prompt="usr",
        content=content,
        model="deepseek-v4",
        provider="deepseek",
        usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        params={
            "temperature": temperature,
            "top_p": None,
            "max_tokens": 4096,
            "seed": None,
        },
        duration_ms=12,
    )


# ── 策略解析 ────────────────────────────────────────────────────────────

class TestResolvePolicy:

    def test_default_is_record(self, session):
        policy = prov.resolve_policy(session)
        assert policy["mode"] == prov.POLICY_RECORD
        assert policy["params"] is None

    def test_cli_flag_forces_strict(self, session):
        policy = prov.resolve_policy(session, strict_audit=True)
        assert policy["mode"] == prov.POLICY_STRICT
        assert policy["source"] == "cli"
        assert policy["params"]["temperature"] == 0.0

    def test_env_enables_strict(self, session, monkeypatch):
        monkeypatch.setenv(prov.STRICT_AUDIT_ENV, "1")
        assert prov.resolve_policy(session)["mode"] == prov.POLICY_STRICT

    def test_ci_config_enables_strict(self, session):
        ci = SimpleNamespace(llm=SimpleNamespace(strict_audit=True))
        assert prov.resolve_policy(session, ci_config=ci)["mode"] == prov.POLICY_STRICT

    def test_session_config_enables_strict(self, session):
        session.config = {"llm": {"strict_audit": True}}
        assert prov.resolve_policy(session)["mode"] == prov.POLICY_STRICT

    def test_apply_policy_record_keeps_caller_params(self):
        params = prov.apply_policy(
            {"mode": prov.POLICY_RECORD}, temperature=0.7, max_tokens=256
        )
        assert params["temperature"] == 0.7
        assert params["max_tokens"] == 256

    def test_apply_policy_strict_overrides(self):
        params = prov.apply_policy(
            {"mode": prov.POLICY_STRICT, "params": dict(prov.STRICT_PARAMS)},
            temperature=0.7, max_tokens=256,
        )
        assert params == {
            "temperature": 0.0, "top_p": 1.0, "max_tokens": 4096, "seed": 0,
        }


class TestClassifyDeterminism:

    def test_greedy_seeded_sampled(self):
        assert prov.classify_determinism(0.0, None) == "greedy"
        assert prov.classify_determinism(0.0, 7) == "greedy"
        assert prov.classify_determinism(0.3, 7) == "seeded"
        assert prov.classify_determinism(0.3, None) == "sampled"


# ── 记录 ────────────────────────────────────────────────────────────────

class TestRecordCall:

    def test_record_fields_and_hash_chain(self, session):
        first = _record(session, content="one")
        second = _record(session, content="two")

        assert first["seq"] == 1 and second["seq"] == 2
        assert first["call_id"] == "arch-review#1"
        assert second["prev_sha"] == first["record_sha"]
        assert second["record_sha"] == prov.compute_record_sha(
            second, first["record_sha"]
        )
        assert first["output"]["sha256"] == prov.sha256_text("one")
        assert first["prompt"]["system_sha256"] == prov.sha256_text("sys")

    def test_sidecar_written(self, session):
        _record(session)
        sidecar = prov.load_sidecar(session.session_dir)
        assert sidecar is not None
        assert sidecar["schema"] == prov.SCHEMA
        assert len(sidecar["calls"]) == 1

    def test_mock_session_not_recorded(self, session):
        session.mock_mode = True
        assert _record(session) is None
        assert session.llm_calls == []
        assert prov.load_sidecar(session.session_dir) is None


# ── 产物绑定 ────────────────────────────────────────────────────────────

class TestBindArtifact:

    def test_bind_records_sha(self, session, tmp_path):
        artifact = tmp_path / "arch.md"
        artifact.write_text("# arch\n", encoding="utf-8")
        _record(session)
        binding = prov.bind_artifact(session, "arch-review", "arch-review", str(artifact))
        assert binding is not None
        assert binding["sha256"] == prov._sha256_file(artifact)
        assert binding["call_id"] == "arch-review#1"

    def test_bind_without_call_returns_none(self, session, tmp_path):
        artifact = tmp_path / "x.md"
        artifact.write_text("x", encoding="utf-8")
        assert prov.bind_artifact(session, "spec-check", "spec-check", str(artifact)) is None


# ── 对账 ────────────────────────────────────────────────────────────────

def _clean_run(session, tmp_path, step="arch-review"):
    artifact = tmp_path / f"{step}.md"
    artifact.write_text("# generated\n", encoding="utf-8")
    _record(session, step=step)
    session.steps.append({
        "step": 1, "name": step, "agent": "小克", "action": "arch",
        "status": "completed", "started_at": None, "completed_at": None,
        "output_path": str(artifact), "errors": [],
    })
    session.set_artifact(step, str(artifact))
    prov.bind_artifact(session, step, step, str(artifact))
    return artifact


class TestAuditRun:

    def test_clean_run_passes(self, session, tmp_path):
        _clean_run(session, tmp_path)
        report = prov.audit_run(session)
        assert report["status"] == "pass", report
        assert report["summary"]["calls"] == 1
        assert [r["id"] for r in report["rules"]] == [
            "R1", "R2", "R3", "R4", "R5", "R6", "R7",
        ]

    def test_mock_run_skipped(self, session):
        session.mock_mode = True
        report = prov.audit_run(session)
        assert report["status"] == "skipped"

    def test_r1_missing_field_fails(self, session, tmp_path):
        _clean_run(session, tmp_path)
        del session.llm_calls[0]["model"]
        report = prov.audit_run(session)
        assert report["status"] == "fail"
        assert "R1" in report["summary"]["failed_rules"]

    def test_r2_seq_gap_fails(self, session, tmp_path):
        _clean_run(session, tmp_path)
        session.llm_calls[0]["seq"] = 5
        report = prov.audit_run(session)
        assert "R2" in report["summary"]["failed_rules"]

    def test_r3_tampered_record_fails(self, session, tmp_path):
        _clean_run(session, tmp_path)
        session.llm_calls[0]["params"]["temperature"] = 0.9
        report = prov.audit_run(session)
        assert "R3" in report["summary"]["failed_rules"]

    def test_r5_skipped_by_default_and_fails_in_strict(self, session, tmp_path):
        _clean_run(session, tmp_path)
        report = prov.audit_run(session)
        r5 = next(r for r in report["rules"] if r["id"] == "R5")
        assert r5["status"] == "skip"

        strict = prov.audit_run(session, policy={"mode": prov.POLICY_STRICT,
                                                "params": dict(prov.STRICT_PARAMS)})
        assert "R5" in strict["summary"]["failed_rules"]

    def test_r6_tampered_artifact_fails(self, session, tmp_path):
        artifact = _clean_run(session, tmp_path)
        artifact.write_text("# rewritten after the run\n", encoding="utf-8")
        report = prov.audit_run(session)
        assert "R6" in report["summary"]["failed_rules"]

    def test_r6_missing_binding_fails(self, session, tmp_path):
        artifact = _clean_run(session, tmp_path)
        session.llm_artifact_bindings = []
        report = prov.audit_run(session)
        assert "R6" in report["summary"]["failed_rules"]

    def test_r7_missing_sidecar_warns_by_default_fails_in_strict(self, session, tmp_path):
        _clean_run(session, tmp_path)
        prov.sidecar_path(session).unlink()
        relaxed = prov.audit_run(session)
        r7 = next(r for r in relaxed["rules"] if r["id"] == "R7")
        assert r7["status"] == "warn"
        assert relaxed["status"] == "pass"

        strict = prov.audit_run(session, policy={"mode": prov.POLICY_STRICT})
        assert "R7" in strict["summary"]["failed_rules"]

    def test_audit_from_session_dir(self, session, tmp_path):
        _clean_run(session, tmp_path)
        session._save()
        report = prov.audit_run(session.session_dir)
        assert report["status"] == "pass"
        assert report["run_id"] == session.run_id


class TestAuditStep:

    def test_record_mode_always_ok(self, session, tmp_path):
        _clean_run(session, tmp_path)
        session.llm_provenance_policy = {"mode": prov.POLICY_RECORD}
        assert prov.audit_step(session, "arch-review")["ok"] is True

    def test_strict_detects_tampered_artifact(self, session, tmp_path):
        artifact = _clean_run(session, tmp_path)
        session.llm_provenance_policy = {
            "mode": prov.POLICY_STRICT, "params": dict(prov.STRICT_PARAMS),
        }
        assert prov.audit_step(session, "arch-review")["ok"] is False
        artifact.write_text("# generated\n", encoding="utf-8")
        # 参数仍是调用方 0.3 —— 严格档要求 greedy，仍应判红
        verdict = prov.audit_step(session, "arch-review")
        assert verdict["ok"] is False
        assert any("temperature" in p for p in verdict["problems"])

    def test_strict_ok_when_greedy_and_bound(self, session, tmp_path):
        artifact = tmp_path / "arch-review.md"
        artifact.write_text("# generated\n", encoding="utf-8")
        prov.record_call(
            session, step_key="arch-review", system_prompt="sys",
            user_prompt="usr", content="# generated\n", model="m",
            params=dict(prov.STRICT_PARAMS),
        )
        session.steps.append({
            "step": 1, "name": "arch-review", "agent": "小克", "action": "arch",
            "status": "completed", "started_at": None, "completed_at": None,
            "output_path": str(artifact), "errors": [],
        })
        session.set_artifact("arch-review", str(artifact))
        prov.bind_artifact(session, "arch-review", "arch-review", str(artifact))
        session.llm_provenance_policy = {
            "mode": prov.POLICY_STRICT, "params": dict(prov.STRICT_PARAMS),
        }
        assert prov.audit_step(session, "arch-review") == {
            "ok": True, "problems": [], "policy": prov.POLICY_STRICT,
        }

    def test_sidecar_json_is_valid(self, session):
        _record(session)
        raw = json.loads(prov.sidecar_path(session).read_text(encoding="utf-8"))
        assert raw["calls"][0]["call_id"] == "arch-review#1"
