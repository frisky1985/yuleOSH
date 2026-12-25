"""火山引擎方舟（Ark）OpenAI 兼容接入：端点、密钥、注册与端到端请求构造."""

from __future__ import annotations

import asyncio
import json
import urllib.request

import pytest

from yuleosh.llm.providers.base import LLMConfig
from yuleosh.llm.providers.openai import chat_completions_url
from yuleosh.llm.providers.volcengine import (
    DEFAULT_API_MODEL,
    DEFAULT_BASE_URL,
    VolcengineProvider,
)

ARK_BASE = "https://ark.cn-beijing.volces.com/api/coding/v3"


def test_chat_completions_url_handles_root_and_versioned_bases():
    assert chat_completions_url(ARK_BASE) == f"{ARK_BASE}/chat/completions"
    assert chat_completions_url(ARK_BASE + "/") == f"{ARK_BASE}/chat/completions"
    assert chat_completions_url("https://api.openai.com") == (
        "https://api.openai.com/v1/chat/completions"
    )
    assert chat_completions_url("https://api.openai.com/v1") == (
        "https://api.openai.com/v1/chat/completions"
    )
    assert chat_completions_url("http://127.0.0.1:11434") == (
        "http://127.0.0.1:11434/v1/chat/completions"
    )


def test_desktop_endpoint_builder_matches_ark_layout():
    from yuleosh.api.desktop import _llm_endpoint

    assert _llm_endpoint(ARK_BASE, "/chat/completions") == f"{ARK_BASE}/chat/completions"
    assert _llm_endpoint("https://api.openai.com", "/chat/completions") == (
        "https://api.openai.com/v1/chat/completions"
    )
    assert _llm_endpoint("https://api.anthropic.com", "/messages") == (
        "https://api.anthropic.com/v1/messages"
    )


def test_volcengine_is_registered_everywhere():
    from yuleosh.api.desktop import LLM_PROVIDERS
    from yuleosh.llm import client as llm_client
    from yuleosh.llm import provider_fallback

    assert "volcengine" in llm_client.VALID_PROVIDERS
    assert "volcengine" in provider_fallback.VALID_PROVIDERS
    assert "volcengine" in LLM_PROVIDERS
    assert llm_client.PROVIDER_DEFAULT_MODELS["volcengine"] == DEFAULT_API_MODEL
    provider = llm_client._get_provider("volcengine")
    assert isinstance(provider, VolcengineProvider)
    assert provider.provider_name == "volcengine"
    assert provider._resolve_base_url() == DEFAULT_BASE_URL


class _FakeResponse:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")
        self.status = 200

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def _chat_payload(model: str, content: str = "ok") -> dict:
    return {
        "model": model,
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
    }


def test_provider_uses_ark_endpoint_key_and_model(monkeypatch):
    monkeypatch.setenv("YULEOSH_LLM_PROVIDER", "volcengine")
    monkeypatch.setenv("ARK_API_KEY", "ark-test-key")
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    captured: dict = {}

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["auth"] = req.get_header("Authorization")
        captured["body"] = json.loads(req.data)
        return _FakeResponse(_chat_payload(DEFAULT_API_MODEL))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    provider = VolcengineProvider()
    messages = [{"role": "user", "content": "hello"}]
    response = asyncio.run(provider.chat(
        messages, LLMConfig(model=DEFAULT_API_MODEL, max_retries=1),
    ))

    assert response.content == "ok"
    assert captured["url"] == f"{DEFAULT_BASE_URL}/chat/completions"
    assert captured["auth"] == "Bearer ark-test-key"
    assert captured["body"]["model"] == DEFAULT_API_MODEL


def test_provider_honours_explicit_base_url_override(monkeypatch):
    monkeypatch.setenv("ARK_API_KEY", "ark-test-key")
    captured: dict = {}

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        return _FakeResponse(_chat_payload("any-model"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    provider = VolcengineProvider()
    provider._base_url_override = "https://example.test/api/coding/v3"
    asyncio.run(provider.chat(
        [{"role": "user", "content": "u"}], LLMConfig(model="any-model", max_retries=1),
    ))

    assert captured["url"] == "https://example.test/api/coding/v3/chat/completions"


def test_legacy_chat_completion_uses_ark_provider(monkeypatch, tmp_path):
    from yuleosh.llm.client import chat_completion

    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("YULEOSH_LLM_PROVIDER", "volcengine")
    monkeypatch.setenv("ARK_API_KEY", "ark-test-key")
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("YULEOSH_JWT_SECRET", raising=False)
    monkeypatch.delenv("YULEOSH_MASTER_KEY", raising=False)
    monkeypatch.setenv("YULEOSH_LLM_FALLBACK_ENABLED", "0")
    captured: dict = {}

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["body"] = json.loads(req.data)
        return _FakeResponse(_chat_payload(DEFAULT_API_MODEL, "ark-ok"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    result = chat_completion("system", "hello")

    assert result["content"] == "ark-ok"
    assert captured["url"] == f"{DEFAULT_BASE_URL}/chat/completions"
    assert captured["body"]["model"] == DEFAULT_API_MODEL


def test_missing_key_names_the_ark_environment_variable(monkeypatch, tmp_path):
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    for env in (
        "ARK_API_KEY", "VOLCENGINE_API_KEY", "LLM_API_KEY",
        "YULEOSH_JWT_SECRET", "YULEOSH_MASTER_KEY",
    ):
        monkeypatch.delenv(env, raising=False)

    provider = VolcengineProvider()
    with pytest.raises(RuntimeError, match="ARK_API_KEY"):
        asyncio.run(provider.chat(
            [{"role": "user", "content": "u"}],
            LLMConfig(model=DEFAULT_API_MODEL, max_retries=1),
        ))


def test_secret_vault_whitelists_ark_key():
    from yuleosh import secret_vault

    assert "ARK_API_KEY" in secret_vault.ALLOWED_KEY_NAMES
    assert secret_vault.PROVIDER_KEY_ENV["volcengine"][0] == "ARK_API_KEY"


def test_pipeline_key_check_accepts_ark_key(monkeypatch, tmp_path):
    from yuleosh.pipeline.stages import _check_llm_key

    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("YULEOSH_JWT_SECRET", raising=False)
    monkeypatch.setenv("ARK_API_KEY", "ark-test-key")

    assert _check_llm_key() == "ark-test-key"
