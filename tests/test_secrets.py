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


def test_resolve_any_llm_key_env_first_then_vault(tmp_db, monkeypatch):
    """跨 provider 的“是否有真实 key”判断：env 优先，保险库兜底。"""
    for e in ("LLM_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(e, raising=False)
    assert vault.resolve_any_llm_key() == ""

    vault.set_provider_secret("anthropic", "ANTHROPIC_API_KEY", "vault-ant")
    assert vault.resolve_any_llm_key() == "vault-ant"

    monkeypatch.setenv("LLM_API_KEY", "env-any")
    assert vault.resolve_any_llm_key() == "env-any"


# ── P1: per-agent LLM key overrides (sparse coverage) ─────────────────────


def test_agent_secret_set_resolve_delete(tmp_db, monkeypatch):
    """P1: per-agent key 存 vault、可解析、删除后回退空（AC1 / AC7）。"""
    for e in ("DEEPSEEK_API_KEY", "LLM_API_KEY"):
        monkeypatch.delenv(e, raising=False)
    assert vault.resolve_agent_key("小克", "deepseek") == ""

    rec = vault.set_agent_secret("小克", "deepseek", "sk-agent-5566")
    assert rec["provider"] == "agent:小克"
    assert rec["key_name"] == "DEEPSEEK_API_KEY"

    # 带 agent 上下文解析取到专属 key（AC2 取 key 链路）
    assert vault.resolve_agent_key("小克", "deepseek") == "sk-agent-5566"
    assert vault.resolve_provider_api_key("deepseek", agent="小克") == "sk-agent-5566"
    # 不带 agent 的全局解析不受影响（全局为空时仍为空）
    assert vault.resolve_provider_api_key("deepseek") == ""

    assert vault.delete_agent_secret("小克", "deepseek") is True
    assert vault.resolve_agent_key("小克", "deepseek") == ""


def test_list_agent_secrets_is_metadata_only(tmp_db):
    """list_agent_secrets 只返回元数据，绝不泄漏明文 / 密文（AC9）。"""
    vault.set_agent_secret("小克", "deepseek", "sk-agent-meta-7788")
    listing = vault.list_agent_secrets()
    assert any(s["agent"] == "小克" for s in listing)
    blob = repr(listing)
    assert "sk-agent-meta-7788" not in blob
    assert all("ciphertext" not in s for s in listing)


def test_agent_key_priority_over_env_and_vault(tmp_db, monkeypatch):
    """P1 优先级：agent vault > 全局 env > 全局 vault（AC5 / AC6）。"""
    for e in ("DEEPSEEK_API_KEY", "LLM_API_KEY"):
        monkeypatch.delenv(e, raising=False)
    vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "sk-global-vault")
    vault.set_agent_secret("小克", "deepseek", "sk-agent-wins")

    # 三者齐全：带 agent 时 agent 胜出
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-global-env")
    assert vault.resolve_provider_api_key("deepseek", agent="小克") == "sk-agent-wins"

    # 无 agent override 的调用：env > vault（P0 契约不变）
    assert vault.resolve_provider_api_key("deepseek") == "sk-global-env"
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert vault.resolve_provider_api_key("deepseek") == "sk-global-vault"


def test_resolve_any_includes_agent_only_key(tmp_db, monkeypatch):
    """只有 per-agent key、无全局 key 时，resolve_any 仍非空（AC4：不误判无 key）。"""
    for e in ("LLM_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(e, raising=False)
    assert vault.resolve_any_llm_key() == ""

    vault.set_agent_secret("小明", "deepseek", "sk-only-agent-9900")
    assert vault.resolve_any_llm_key() == "sk-only-agent-9900"


def test_agent_delete_all_providers(tmp_db):
    """delete_agent_secret 不传 provider 时清除该 agent 所有 provider 的 override。"""
    vault.set_agent_secret("小克", "deepseek", "sk-a-ds")
    vault.set_agent_secret("小克", "openai", "sk-a-oa")
    assert vault.resolve_agent_key("小克", "deepseek") == "sk-a-ds"
    assert vault.resolve_agent_key("小克", "openai") == "sk-a-oa"

    assert vault.delete_agent_secret("小克") is True
    assert vault.resolve_agent_key("小克", "deepseek") == ""
    assert vault.resolve_agent_key("小克", "openai") == ""
    assert vault.delete_agent_secret("小克") is False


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


# ── P2: per-org key isolation (multi-tenant) ─────────────────────────────
# Real org ids autoincrement from 1; these are distinct, non-zero sentinels.
ORG_A, ORG_B = 1001, 1002


class TestP2OrgScopedSecrets:
    @pytest.fixture(autouse=True)
    def _clean_slate(self, monkeypatch):
        """Order-independent: clear the request-scoped org ContextVar and any
        leaked LLM env vars before/after each test (pytest-randomly)."""
        vault.set_current_org_id(None)
        for e in ("LLM_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY",
                  "ANTHROPIC_API_KEY"):
            monkeypatch.delenv(e, raising=False)
        yield
        vault.set_current_org_id(None)

    def test_set_get_isolated_per_org(self, tmp_db):
        vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "org-a", org_id=ORG_A)
        vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "org-b", org_id=ORG_B)
        assert vault.get_provider_secret("deepseek", "DEEPSEEK_API_KEY", org_id=ORG_A) == "org-a"
        assert vault.get_provider_secret("deepseek", "DEEPSEEK_API_KEY", org_id=ORG_B) == "org-b"
        # global (org 0) is untouched
        assert vault.get_provider_secret("deepseek", "DEEPSEEK_API_KEY") is None

    def test_per_org_uniqueness_allows_same_key_name(self, tmp_db):
        # Two orgs can each own the same (provider, key_name). The pre-P2
        # UNIQUE(provider, key_name) would have rejected the second insert.
        r_a = vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "ka", org_id=ORG_A)
        r_b = vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "kb", org_id=ORG_B)
        assert r_a["id"] != r_b["id"]
        assert vault.get_provider_secret("deepseek", "DEEPSEEK_API_KEY", org_id=ORG_A) == "ka"

    def test_org_key_falls_back_to_global(self, tmp_db):
        vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "global-key")  # org 0
        assert vault.get_provider_secret("deepseek", "DEEPSEEK_API_KEY", org_id=ORG_A) == "global-key"

    def test_org_key_wins_over_global(self, tmp_db):
        vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "global-key")
        vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "org-a", org_id=ORG_A)
        assert vault.resolve_provider_api_key("deepseek", org_id=ORG_A) == "org-a"
        assert vault.resolve_provider_api_key("deepseek", org_id=ORG_B) == "global-key"

    def test_agent_secret_isolated_per_org(self, tmp_db):
        vault.set_agent_secret("小克", "deepseek", "agent-a", org_id=ORG_A)
        vault.set_agent_secret("小克", "deepseek", "agent-b", org_id=ORG_B)
        assert vault.resolve_agent_key("小克", "deepseek", org_id=ORG_A) == "agent-a"
        assert vault.resolve_agent_key("小克", "deepseek", org_id=ORG_B) == "agent-b"
        # Full resolve chain respects org boundary.
        assert vault.resolve_provider_api_key("deepseek", agent="小克", org_id=ORG_A) == "agent-a"
        assert vault.resolve_provider_api_key("deepseek", agent="小克", org_id=ORG_B) == "agent-b"

    def test_resolve_any_scoped_to_org(self, tmp_db):
        # Only org A has a key; resolve_any must report keyless for org B
        # (and for the global context), proving no cross-org leakage.
        vault.set_agent_secret("小克", "deepseek", "only-in-a", org_id=ORG_A)
        assert vault.resolve_any_llm_key(org_id=ORG_A) == "only-in-a"
        assert vault.resolve_any_llm_key(org_id=ORG_B) == ""
        assert vault.resolve_any_llm_key() == ""

    def test_list_provider_secrets_org_filtered(self, tmp_db):
        vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "ga")        # org 0
        vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "oa", org_id=ORG_A)
        assert len(vault.list_provider_secrets()) == 2                      # all
        a_rows = vault.list_provider_secrets(org_id=ORG_A)
        assert len(a_rows) == 1 and a_rows[0]["org_id"] == ORG_A
        g_rows = vault.list_provider_secrets(org_id=0)
        assert len(g_rows) == 1 and g_rows[0]["org_id"] == 0

    def test_delete_org_key_is_scoped(self, tmp_db):
        vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "ga")        # org 0
        vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "oa", org_id=ORG_A)
        vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "ob", org_id=ORG_B)
        assert vault.delete_provider_secret_by_name("deepseek", "DEEPSEEK_API_KEY",
                                                    org_id=ORG_A) is True
        # org A now falls back to global; org B untouched.
        assert vault.get_provider_secret("deepseek", "DEEPSEEK_API_KEY", org_id=ORG_A) == "ga"
        assert vault.get_provider_secret("deepseek", "DEEPSEEK_API_KEY", org_id=ORG_B) == "ob"

    def test_contextvar_drives_resolve_chain(self, tmp_db):
        vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "ctx-key", org_id=ORG_A)
        vault.set_current_org_id(ORG_A)
        # No explicit org_id → resolve picks up the request ContextVar.
        assert vault.resolve_provider_api_key("deepseek") == "ctx-key"
        vault.set_current_org_id(ORG_B)
        assert vault.resolve_provider_api_key("deepseek") == ""
        vault.set_current_org_id(None)
        assert vault.resolve_provider_api_key("deepseek") == ""

    def test_migration_v18_rebuilds_old_schema_and_backfills(self, tmp_db, tmp_path, monkeypatch):
        import sqlite3
        # Hand-create a pre-v18 provider_secrets (old UNIQUE, no org_id) + 1 row.
        old_db = tmp_path / "old_store.db"
        conn = sqlite3.connect(str(old_db))
        conn.executescript("""
            CREATE TABLE provider_secrets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                key_name TEXT NOT NULL,
                ciphertext TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_used_at TEXT,
                UNIQUE(provider, key_name)
            );
            INSERT INTO provider_secrets (provider, key_name, ciphertext, created_at, updated_at)
            VALUES ('deepseek', 'DEEPSEEK_API_KEY', 'legacy-ct', 't0', 't0');
        """)
        conn.commit()
        conn.close()

        monkeypatch.setenv("YULEOSH_DB", str(old_db))
        Store.reset()
        store = Store()  # migrations run → v18 rebuilds provider_secrets

        cols = {r["name"] for r in
                store.conn.execute("PRAGMA table_info(provider_secrets)").fetchall()}
        assert "org_id" in cols
        # legacy row backfilled to global (org 0); raw ciphertext preserved.
        assert (store.get_provider_secret_ciphertext("deepseek", "DEEPSEEK_API_KEY",
                                                     org_id=0) == "legacy-ct")
        # idempotent: re-init must not error or duplicate rows.
        Store.reset()
        store2 = Store()
        assert (store2.get_provider_secret_ciphertext("deepseek", "DEEPSEEK_API_KEY")
                == "legacy-ct")
        # migrated DB now supports per-org keys.
        Store.reset()
        store3 = Store()
        ct = vault.encrypt_secret("migrated-org-a")
        store3.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", ct, org_id=ORG_A)
        assert vault.get_provider_secret("deepseek", "DEEPSEEK_API_KEY", org_id=ORG_A) == "migrated-org-a"
