"""LLM 输出预算解析（max_tokens）单元测试。"""

from __future__ import annotations

import pytest

from yuleosh.llm import budget


@pytest.fixture(autouse=True)
def _clear_budget_env(monkeypatch):
    for key in list(__import__("os").environ):
        if key.startswith("YULEOSH_LLM_MAX_TOKENS"):
            monkeypatch.delenv(key, raising=False)
    yield


def test_default_when_no_env():
    assert budget.resolve_max_tokens("prd") == 24000
    assert budget.resolve_max_tokens("architecture") == 20000
    assert budget.resolve_max_tokens("development") == 20000
    assert budget.resolve_max_tokens("test-planning") == 20000


def test_global_env_overrides_default(monkeypatch):
    monkeypatch.setenv("YULEOSH_LLM_MAX_TOKENS", "30000")
    assert budget.resolve_max_tokens("prd") == 30000
    assert budget.resolve_max_tokens("architecture") == 30000


def test_step_env_wins_over_global(monkeypatch):
    monkeypatch.setenv("YULEOSH_LLM_MAX_TOKENS", "30000")
    monkeypatch.setenv("YULEOSH_LLM_MAX_TOKENS_PRD", "50000")
    assert budget.resolve_max_tokens("prd") == 50000
    assert budget.resolve_max_tokens("architecture") == 30000


def test_step_env_key_normalisation(monkeypatch):
    monkeypatch.setenv("YULEOSH_LLM_MAX_TOKENS_TEST_PLANNING", "26000")
    assert budget.resolve_max_tokens("test-planning") == 26000


def test_invalid_values_are_ignored(monkeypatch):
    monkeypatch.setenv("YULEOSH_LLM_MAX_TOKENS", "abc")
    monkeypatch.setenv("YULEOSH_LLM_MAX_TOKENS_ARCHITECTURE", "-5")
    assert budget.resolve_max_tokens("architecture") == 20000


def test_unknown_step_falls_back(monkeypatch):
    monkeypatch.delenv("YULEOSH_LLM_MAX_TOKENS", raising=False)
    assert budget.resolve_max_tokens("no-such-step", 1234) == 1234
    assert budget.resolve_max_tokens("no-such-step") == 4096
