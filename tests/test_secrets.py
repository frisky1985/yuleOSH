# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Regression tests for the encrypted provider-secret vault (SEC-PK)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from yuleosh import secret_vault as vault
from yuleosh.store import Store


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    """Point the default Store at a temp DB and reset the singleton."""
    monkeypatch.setenv("YULEOSH_JWT_SECRET", "test-master-secret-do-not-use")
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("YULEOSH_DB", str(tmp_path / ".yuleosh" / "store.db"))
    Store.reset()
    yield tmp_path
    Store.reset()


def test_encrypt_decrypt_roundtrip(tmp_db):
    ct = vault.encrypt_secret("sk-deepseek-12345")
    assert ct != "sk-deepseek-12345"
    assert vault.decrypt_secret(ct) == "sk-deepseek-12345"


def test_vault_available_depends_on_secret(monkeypatch):
    monkeypatch.delenv("YULEOSH_MASTER_KEY", raising=False)
    monkeypatch.delenv("YULEOSH_JWT_SECRET", raising=False)
    assert vault.vault_available() is False
    monkeypatch.setenv("YULEOSH_JWT_SECRET", "x")
    assert vault.vault_available() is True


def test_store_set_get_list_delete(tmp_db):
    rec = vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "sk-plaintext-secret")
    assert rec["provider"] == "deepseek"
    assert rec["key_name"] == "DEEPSEEK_API_KEY"
    assert "id" in rec

    # get returns decrypted plaintext
    assert vault.get_provider_secret("deepseek", "DEEPSEEK_API_KEY") == "sk-plaintext-secret"

    # list returns metadata ONLY (no value / no ciphertext leaked)
    listing = vault.list_provider_secrets()
    assert any(s["key_name"] == "DEEPSEEK_API_KEY" for s in listing)
    assert all("ciphertext" not in s for s in listing)

    # ciphertext stored (not plaintext) — verify at the DB layer
    stored = Store().get_provider_secret_ciphertext("deepseek", "DEEPSEEK_API_KEY")
    assert stored != "sk-plaintext-secret"

    assert vault.delete_provider_secret(rec["id"]) is True
    assert vault.get_provider_secret("deepseek", "DEEPSEEK_API_KEY") is None


def test_resolver_env_first_then_vault(tmp_db, monkeypatch):
    # vault has a value
    vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "vault-key")

    # env takes priority
    monkeypatch.setenv("DEEPSEEK_API_KEY", "env-key")
    assert vault.resolve_provider_api_key("deepseek") == "env-key"
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    # vault fallback when env empty
    assert vault.resolve_provider_api_key("deepseek") == "vault-key"


def test_resolver_returns_empty_when_unset(tmp_db, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    assert vault.resolve_provider_api_key("deepseek") == ""


# ── OpenAI-compatible endpoint resolver (Ollama / 自定义) ──────────────────


def test_openai_compat_whitelist_allows_endpoint_keys(tmp_db):
    # LLM_BASE_URL / LLM_MODEL 现在在白名单内，可入库。
    for kn in ("LLM_BASE_URL", "LLM_MODEL"):
        rec = vault.set_provider_secret("ollama", kn, f"val-{kn}")
        assert rec["key_name"] == kn
        assert vault.get_provider_secret("ollama", kn) == f"val-{kn}"


def test_openai_compat_empty_when_unset(tmp_db, monkeypatch):
    for e in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(e, raising=False)
    assert vault.resolve_openai_compat() == {}


def test_openai_compat_env_first(tmp_db, monkeypatch):
    # 环境变量优先于保险库。注意 api_key 取值链 OPENAI_API_KEY 先于 LLM_API_KEY，
    # 故断言前清除 OPENAI_API_KEY，确保验证的是 LLM_API_KEY env 优先于 vault 同名。
    for e in ("OPENAI_API_KEY", "LLM_API_KEY", "LLM_BASE_URL"):
        monkeypatch.delenv(e, raising=False)
    monkeypatch.setenv("LLM_BASE_URL", "http://env:11434")
    monkeypatch.setenv("LLM_API_KEY", "env-key")
    assert vault.resolve_openai_compat().get("base_url") == "http://env:11434"
    assert vault.resolve_openai_compat().get("api_key") == "env-key"
    # 保险库里的同名配置不被优先采用
    vault.set_provider_secret("ollama", "LLM_BASE_URL", "http://vault:11434")
    assert vault.resolve_openai_compat().get("base_url") == "http://env:11434"


def test_openai_compat_vault_fallback(tmp_db, monkeypatch):
    # 环境变量清空时，跨 ollama/custom 命名空间兜底。
    for e in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(e, raising=False)
    base_rec = vault.set_provider_secret("ollama", "LLM_BASE_URL", "http://localhost:11434")
    model_rec = vault.set_provider_secret("ollama", "LLM_MODEL", "deepseek-r1:7b")
    key_rec = vault.set_provider_secret("ollama", "LLM_API_KEY", "ollama")
    compat = vault.resolve_openai_compat()
    assert compat.get("base_url") == "http://localhost:11434"
    assert compat.get("model") == "deepseek-r1:7b"
    assert compat.get("api_key") == "ollama"
    # 仅存的字段才返回（删除 LLM_MODEL 后不应再有 model 键）
    assert vault.delete_provider_secret(model_rec["id"]) is True
    compat2 = vault.resolve_openai_compat()
    assert "model" not in compat2
    assert compat2.get("base_url") == "http://localhost:11434"
    # 清理其余
    vault.delete_provider_secret(base_rec["id"])
    vault.delete_provider_secret(key_rec["id"])


# ── Per-agent key overrides (P1) ─────────────────────────────────────────


def _clear_key_envs(monkeypatch):
    for e in ("DEEPSEEK_API_KEY", "LLM_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(e, raising=False)


def test_agent_key_set_get_delete(tmp_db, monkeypatch):
    _clear_key_envs(monkeypatch)
    vault.reset_current_agent()

    assert vault.resolve_agent_key("小明") is None
    vault.set_agent_key("小明", "sk-agent-0001")
    assert vault.get_agent_key("小明") == "sk-agent-0001"
    assert vault.resolve_agent_key("小明") == "sk-agent-0001"

    # stored under provider="agent:小明"; listing is metadata-only (no leak)
    rows = vault.list_provider_secrets()
    agent_rows = [r for r in rows if r.get("provider") == "agent:小明"]
    assert len(agent_rows) == 1
    assert agent_rows[0]["key_name"] == "DEEPSEEK_API_KEY"
    serialized = str(rows)
    assert "ciphertext" not in serialized
    assert "sk-agent-0001" not in serialized

    assert vault.delete_agent_key("小明") is True
    assert vault.get_agent_key("小明") is None
    assert vault.resolve_agent_key("小明") is None


def test_agent_key_override_priority(tmp_db, monkeypatch):
    _clear_key_envs(monkeypatch)
    vault.reset_current_agent()

    vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "sk-global")
    vault.set_agent_key("小明", "sk-agent-0002")

    # no agent bound -> global wins
    assert vault.resolve_provider_api_key("deepseek") == "sk-global"

    vault.set_current_agent("小明")
    try:
        # agent bound + routed provider matches -> agent key wins
        assert vault.resolve_provider_api_key("deepseek") == "sk-agent-0002"
        # override must NOT leak to a different provider (no cross-provider leak)
        assert vault.resolve_provider_api_key("openai") == ""
    finally:
        vault.reset_current_agent()

    # context cleared -> back to global
    assert vault.resolve_provider_api_key("deepseek") == "sk-global"


def test_agent_override_without_global(tmp_db, monkeypatch):
    _clear_key_envs(monkeypatch)
    vault.reset_current_agent()
    vault.set_agent_key("小克", "sk-agent-0003")
    vault.set_current_agent("小克")
    try:
        assert vault.resolve_provider_api_key("deepseek") == "sk-agent-0003"
    finally:
        vault.reset_current_agent()


def test_unknown_agent_label_no_override(tmp_db, monkeypatch):
    _clear_key_envs(monkeypatch)
    vault.reset_current_agent()
    vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "sk-global")
    vault.set_current_agent("not-a-real-agent")
    try:
        assert vault.resolve_provider_api_key("deepseek") == "sk-global"
    finally:
        vault.reset_current_agent()


def test_delete_provider_secret_by_name(tmp_db, monkeypatch):
    _clear_key_envs(monkeypatch)
    vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "sk-del-name")
    assert vault.get_provider_secret("deepseek", "DEEPSEEK_API_KEY") == "sk-del-name"
    assert vault.delete_provider_secret_by_name("deepseek", "DEEPSEEK_API_KEY") is True
    assert vault.get_provider_secret("deepseek", "DEEPSEEK_API_KEY") is None
    # idempotent: deleting again returns False (no row matched)
    assert vault.delete_provider_secret_by_name("deepseek", "DEEPSEEK_API_KEY") is False


def test_llmclient_call_binds_and_clears_agent_context(tmp_db, monkeypatch):
    """LLMClient.call binds the agent context for resolution and clears it in finally."""
    import asyncio

    from yuleosh import secret_vault
    from yuleosh.llm import client as llm_client

    captured = {}

    async def fake_call_with_fallback(msgs, config, skip_primary_reason=None):
        captured["agent_during_call"] = secret_vault.get_current_agent()
        return llm_client.LLMResponse(
            content="ok", model=config.model, provider=config.provider,
            token_usage={}, cost=0.0,
        )

    monkeypatch.setattr(llm_client, "call_with_fallback", fake_call_with_fallback)
    secret_vault.reset_current_agent()

    cfg = llm_client.LLMConfig(model="mock-model", provider="mock")
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(
            llm_client.LLMClient.call("hi", task_type="小明", config=cfg)
        )
    finally:
        loop.close()

    assert captured["agent_during_call"] == "小明"
    # finally must clear the context so a reused thread can't leak the agent key
    assert secret_vault.get_current_agent() is None

    # a non-agent task_type binds no agent context
    captured.clear()
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(
            llm_client.LLMClient.call("hi", task_type="code_generation", config=cfg)
        )
    finally:
        loop.close()
    assert captured.get("agent_during_call") is None
    assert secret_vault.get_current_agent() is None


# ── P2: per-org multi-tenant key isolation ──────────────────────────────


def test_org_key_isolation(tmp_db, monkeypatch):
    """Org A's key is never resolvable by Org B (fail closed, no leak)."""
    _clear_key_envs(monkeypatch)
    vault.reset_current_agent()
    vault.reset_current_org_id()

    vault.set_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", "sk-org-5", org_id=5
    )

    # org 5 sees its own key
    assert vault.get_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", org_id=5, fallback=False
    ) == "sk-org-5"
    # org 7 must NOT see org 5's key — exact lookup or with global fallback
    assert vault.get_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", org_id=7, fallback=False
    ) is None
    assert vault.get_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", org_id=7, fallback=True
    ) is None
    assert vault.resolve_provider_api_key("deepseek", org_id=7) == ""

    # metadata row is org-scoped and never carries ciphertext
    rows = vault.list_provider_secrets(org_id=5)
    assert len(rows) == 1
    assert rows[0]["org_id"] == 5
    assert "ciphertext" not in rows[0]
    assert vault.list_provider_secrets(org_id=7) == []


def test_org_key_falls_back_to_global(tmp_db, monkeypatch):
    """Org with no own key inherits the shared global key (org_id=0)."""
    _clear_key_envs(monkeypatch)
    vault.reset_current_agent()
    vault.reset_current_org_id()

    vault.set_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", "sk-global", org_id=0
    )

    # org 5 has no own key -> resolves global via fallback
    assert vault.resolve_provider_api_key("deepseek", org_id=5) == "sk-global"
    # exact-org lookup (fallback=False) reports nothing -> "inherited"
    assert vault.get_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", org_id=5, fallback=False
    ) is None
    assert vault.get_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", org_id=5, fallback=True
    ) == "sk-global"


def test_delete_org_key_preserves_global(tmp_db, monkeypatch):
    """Clearing one org's key must not erase another org's or the global key."""
    _clear_key_envs(monkeypatch)
    vault.reset_current_agent()
    vault.reset_current_org_id()

    vault.set_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", "sk-global", org_id=0
    )
    vault.set_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", "sk-org-5", org_id=5
    )
    assert vault.resolve_provider_api_key("deepseek", org_id=5) == "sk-org-5"

    assert vault.delete_provider_secret_by_name(
        "deepseek", "DEEPSEEK_API_KEY", org_id=5
    ) is True

    # org 5 now falls back to global; global key untouched
    assert vault.resolve_provider_api_key("deepseek", org_id=5) == "sk-global"
    assert vault.get_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", org_id=0, fallback=False
    ) == "sk-global"


def test_org_context_binding_isolation(tmp_db, monkeypatch):
    """set_current_org_id drives resolution (middleware path); no cross-org leak."""
    _clear_key_envs(monkeypatch)
    vault.reset_current_agent()
    vault.reset_current_org_id()

    vault.set_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", "sk-org-5", org_id=5
    )
    vault.set_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", "sk-org-7", org_id=7
    )

    # bind org 5 -> resolve uses context (no explicit org_id arg)
    vault.set_current_org_id(5)
    try:
        assert vault.get_current_org_id() == 5
        assert vault.resolve_provider_api_key("deepseek") == "sk-org-5"
    finally:
        vault.reset_current_org_id()

    # after reset -> global namespace (0), nothing set there
    assert vault.get_current_org_id() == 0
    assert vault.resolve_provider_api_key("deepseek") == ""

    # bind org 7 -> its own key, never org 5's
    vault.set_current_org_id(7)
    try:
        assert vault.resolve_provider_api_key("deepseek") == "sk-org-7"
    finally:
        vault.reset_current_org_id()


# ── P3: LLM key audit trail ────────────────────────────────────────────


def test_set_writes_audit_row_without_plaintext(tmp_db, monkeypatch):
    _clear_key_envs(monkeypatch)
    vault.reset_current_agent()
    vault.reset_current_org_id()
    vault.reset_current_actor()

    vault.set_current_actor("auditor@example.com")
    vault.set_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", "sk-audit-secret-123", org_id=5
    )

    rows = Store().list_provider_secret_audit(org_id=5)
    assert len(rows) == 1
    row = rows[0]
    assert row["actor"] == "auditor@example.com"
    assert row["org_id"] == 5
    assert row["provider"] == "deepseek"
    assert row["key_name"] == "DEEPSEEK_API_KEY"
    assert row["action"] == "set"
    assert row.get("changed_at")
    # audit must never carry plaintext or ciphertext
    blob = repr(row)
    assert "sk-audit-secret-123" not in blob
    assert "ciphertext" not in row
    assert "api_key" not in row


def test_delete_writes_audit_row(tmp_db, monkeypatch):
    _clear_key_envs(monkeypatch)
    vault.reset_current_agent()
    vault.reset_current_org_id()
    vault.reset_current_actor()

    vault.set_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", "sk-audit-del-456", org_id=5
    )
    vault.set_current_actor("cleaner@example.com")
    assert vault.delete_provider_secret_by_name(
        "deepseek", "DEEPSEEK_API_KEY", org_id=5
    ) is True

    rows = Store().list_provider_secret_audit(org_id=5)
    actions = [r["action"] for r in rows]
    assert "set" in actions
    assert "delete" in actions
    del_row = next(r for r in rows if r["action"] == "delete")
    assert del_row["actor"] == "cleaner@example.com"
    assert del_row["org_id"] == 5
    assert "sk-audit-del-456" not in repr(del_row)


def test_actor_context_binding_reflected_in_audit(tmp_db, monkeypatch):
    _clear_key_envs(monkeypatch)
    vault.reset_current_agent()
    vault.reset_current_org_id()
    vault.reset_current_actor()

    vault.set_current_actor("actor-a@example.com")
    vault.set_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", "sk-ctx-a", org_id=0
    )
    vault.reset_current_actor()
    vault.set_provider_secret(
        "deepseek", "DEEPSEEK_API_KEY", "sk-ctx-b", org_id=9
    )

    rows_0 = Store().list_provider_secret_audit(org_id=0)
    assert len(rows_0) == 1
    assert rows_0[0]["actor"] == "actor-a@example.com"

    rows_9 = Store().list_provider_secret_audit(org_id=9)
    assert len(rows_9) == 1
    # default actor after reset is "system" (CLI/worker fallback)
    assert rows_9[0]["actor"] == "system"

    # rows are org-scoped: org 99 sees nothing; all-org list sees both
    assert Store().list_provider_secret_audit(org_id=99) == []
    assert len(Store().list_provider_secret_audit(org_id=None)) == 2
