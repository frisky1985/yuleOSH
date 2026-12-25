"""pipeline LLM 调用溯源接线测试。

覆盖：
- ``_call_llm`` 旧路径 / gateway 路径都留痕，默认档不改变调用参数
- 严格档把参数固定为 greedy（temperature=0 / max_tokens 固定）
- mock 运行不留痕
- 失败调用留痕（status=failed）且仍抛 PipelineStepError
- orchestrator 严格档对账：产物被篡改 → 步骤失败（fail-closed）
"""

# @tests src/yuleosh/pipeline/stages/llm.py
# @tests src/yuleosh/pipeline/llm_gateway.py

from unittest.mock import patch

import pytest

from yuleosh.pipeline import llm_provenance as prov
from yuleosh.pipeline.session import PipelineSession, PipelineStepError
from yuleosh.pipeline.stages.llm import _call_llm


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.delenv("YULEOSH_LLM_GATEWAY_STEPS", raising=False)
    monkeypatch.delenv(prov.STRICT_AUDIT_ENV, raising=False)
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    s = PipelineSession("prov-wire", str(spec))
    s.pipeline_knowledge_step_key = "arch-review"
    s.mock_mode = False
    return s


class TestCallLlmProvenance:

    def test_default_mode_records_without_changing_params(self, session):
        seen = {}

        def fake_client(system, user, **kwargs):
            seen.update(kwargs)
            return {"content": "arch body", "model": "deepseek-v4",
                    "usage": {"prompt_tokens": 3, "completion_tokens": 4,
                              "total_tokens": 7}}

        session.llm_client = fake_client
        result = _call_llm(session, "sys", "usr", temperature=0.42, max_tokens=1024)

        assert result["content"] == "arch body"
        assert seen == {"temperature": 0.42, "max_tokens": 1024}
        assert len(session.llm_calls) == 1
        call = session.llm_calls[0]
        assert call["step_key"] == "arch-review"
        assert call["params"]["temperature"] == 0.42
        assert call["determinism"] == "sampled"
        assert call["model"] == "deepseek-v4"
        assert call["output"]["sha256"] == prov.sha256_text("arch body")
        assert call["policy"] == prov.POLICY_RECORD

    def test_strict_mode_forces_greedy_params(self, session):
        seen = {}

        def fake_client(system, user, **kwargs):
            seen.update(kwargs)
            return {"content": "ok", "model": "m", "usage": {}}

        session.llm_client = fake_client
        session.llm_provenance_policy = prov.resolve_policy(session, strict_audit=True)
        _call_llm(session, "sys", "usr", temperature=0.9, max_tokens=99)

        assert seen["temperature"] == 0.0
        assert seen["max_tokens"] == 4096
        call = session.llm_calls[0]
        assert call["params"]["temperature"] == 0.0
        assert call["determinism"] == "greedy"
        # 旧 chat_completion 路径不下发 top_p/seed —— 记录如实留 None。
        assert call["params"]["top_p"] is None
        assert call["params"]["seed"] is None

    def test_mock_mode_records_nothing(self, session):
        session.mock_mode = True
        session.llm_client = lambda s, u, **kw: {"content": "placeholder"}
        _call_llm(session, "sys", "usr")
        assert session.llm_calls == []

    def test_failed_call_is_recorded_then_raised(self, session):
        def boom(system, user, **kwargs):
            raise RuntimeError("provider down")

        session.llm_client = boom
        with pytest.raises(PipelineStepError):
            _call_llm(session, "sys", "usr")

        assert len(session.llm_calls) == 1
        call = session.llm_calls[0]
        assert call["status"] == "failed"
        assert "provider down" in call["error"]
        assert call["output"] is None

    @patch("yuleosh.pipeline.llm_gateway.LLMClient.call_sync")
    def test_gateway_path_records_meta(self, mock_call_sync, session, monkeypatch):
        mock_call_sync.return_value = {
            "content": "gateway body",
            "model": "deepseek-v4",
            "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
        }
        monkeypatch.setenv("YULEOSH_LLM_GATEWAY_STEPS", "arch-review")

        result = _call_llm(session, "sys", "usr")

        assert result == {"content": "gateway body"}
        assert len(session.llm_calls) == 1
        call = session.llm_calls[0]
        assert call["step_key"] == "arch-review"
        assert call["model"] == "deepseek-v4"
        assert call["output"]["sha256"] == prov.sha256_text("gateway body")
        assert call["usage"]["total_tokens"] == 3

    @patch("yuleosh.pipeline.llm_gateway.LLMClient.call_sync")
    def test_gateway_strict_applies_top_p_and_seed(self, mock_call_sync, session, monkeypatch):
        mock_call_sync.return_value = {
            "content": "ok", "model": "m", "usage": {},
        }
        monkeypatch.setenv("YULEOSH_LLM_GATEWAY_STEPS", "arch-review")
        session.llm_provenance_policy = prov.resolve_policy(session, strict_audit=True)

        _call_llm(session, "sys", "usr")

        config = mock_call_sync.call_args.kwargs["config"]
        assert config.temperature == 0.0
        assert config.top_p == 1.0
        assert config.seed == 0
        params = session.llm_calls[0]["params"]
        assert params == {
            "temperature": 0.0, "top_p": 1.0, "max_tokens": 4096, "seed": 0,
        }


class TestOrchestratorStrictAudit:

    def test_strict_audit_fails_step_when_artifact_tampered(self, session, tmp_path):
        from yuleosh.pipeline.orchestrator import _audit_llm_provenance

        artifact = tmp_path / "arch-review.md"
        artifact.write_text("# body\n", encoding="utf-8")
        prov.record_call(
            session, step_key="arch-review", system_prompt="s", user_prompt="u",
            content="# body\n", model="m",
            params={"temperature": 0.0, "top_p": 1.0, "max_tokens": 4096, "seed": 0},
        )
        session.set_artifact("arch-review", str(artifact))
        prov.bind_artifact(session, "arch-review", "arch-review", str(artifact))
        session.llm_provenance_policy = {
            "mode": prov.POLICY_STRICT, "params": dict(prov.STRICT_PARAMS),
        }
        # 绑定后产物被改写 → 证据与事实不符，严格档必须判红
        artifact.write_text("# tampered\n", encoding="utf-8")
        with pytest.raises(PipelineStepError, match="provenance incomplete"):
            _audit_llm_provenance(session, "arch-review")

    def test_record_mode_never_fails_step(self, session, tmp_path):
        from yuleosh.pipeline.orchestrator import _audit_llm_provenance

        artifact = tmp_path / "arch-review.md"
        artifact.write_text("# body\n", encoding="utf-8")
        prov.record_call(
            session, step_key="arch-review", system_prompt="s", user_prompt="u",
            content="# body\n", model="m",
            params={"temperature": 0.3, "top_p": None, "max_tokens": 4096, "seed": None},
        )
        session.set_artifact("arch-review", str(artifact))
        artifact.write_text("# tampered\n", encoding="utf-8")
        session.llm_provenance_policy = {"mode": prov.POLICY_RECORD}
        _audit_llm_provenance(session, "arch-review")  # 默认档不抛错

    def test_strict_audit_passes_when_evidence_complete(self, session, tmp_path):
        from yuleosh.pipeline.orchestrator import _audit_llm_provenance

        artifact = tmp_path / "arch-review.md"
        artifact.write_text("# body\n", encoding="utf-8")
        prov.record_call(
            session, step_key="arch-review", system_prompt="s", user_prompt="u",
            content="# body\n", model="m",
            params={"temperature": 0.0, "top_p": 1.0, "max_tokens": 4096, "seed": 0},
        )
        session.set_artifact("arch-review", str(artifact))
        prov.bind_artifact(session, "arch-review", "arch-review", str(artifact))
        session.llm_provenance_policy = {
            "mode": prov.POLICY_STRICT, "params": dict(prov.STRICT_PARAMS),
        }
        _audit_llm_provenance(session, "arch-review")
