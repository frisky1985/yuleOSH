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


# ── P2: per-org key isolation ────────────────────────────────────────────


def test_provider_secret_org_isolation(tmp_db):
    """A org 的 key 不能被 B org 解析；org 行优先、缺失回退全局行。"""
    store = Store()
    store.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "ct-a", org_id=1)
    store.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "ct-b", org_id=2)
    store.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "ct-global", org_id=0)

    assert store.get_provider_secret_ciphertext(
        "deepseek", "DEEPSEEK_API_KEY", org_id=1) == "ct-a"
    assert store.get_provider_secret_ciphertext(
        "deepseek", "DEEPSEEK_API_KEY", org_id=2) == "ct-b"
    # 未配置的 org 回退系统全局行。
    assert store.get_provider_secret_ciphertext(
        "deepseek", "DEEPSEEK_API_KEY", org_id=3) == "ct-global"
    assert store.get_provider_secret_ciphertext(
        "deepseek", "DEEPSEEK_API_KEY", org_id=0) == "ct-global"

    # 删除 A org 的行不影响 B org。
    store.delete_provider_secret(
        store.set_provider_secret("deepseek", "ONLY_A", "ct-x", org_id=1)["id"]
    )
    assert store.get_provider_secret_ciphertext("deepseek", "ONLY_A", org_id=2) is None


def test_resolve_provider_api_key_org_then_global(tmp_db, monkeypatch):
    """解析链：当前 org 行 > 系统全局行；ContextVar 与显式参数等价。"""
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "sk-org1", org_id=1)
    vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "sk-global", org_id=0)

    assert vault.resolve_provider_api_key("deepseek", org_id=1) == "sk-org1"
    assert vault.resolve_provider_api_key("deepseek", org_id=2) == "sk-global"

    vault.set_current_org_id(1)
    try:
        assert vault.resolve_provider_api_key("deepseek") == "sk-org1"
    finally:
        vault.set_current_org_id(None)

    # 清空上下文 → 系统全局（org 0）。
    assert vault.resolve_provider_api_key("deepseek") == "sk-global"


def test_agent_key_is_org_scoped(tmp_db, monkeypatch):
    """agent 覆盖同样是 org 维度：A org 的 agent key 不泄漏给 B org。"""
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    vault.set_agent_key("小克", "deepseek", "sk-a-agent", org_id=1)
    vault.set_agent_key("小克", "deepseek", "sk-b-agent", org_id=2)
    vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "sk-global", org_id=0)

    assert vault.resolve_agent_key("小克", "deepseek", org_id=1) == "sk-a-agent"
    assert vault.resolve_agent_key("小克", "deepseek", org_id=2) == "sk-b-agent"
    # 未配置 agent key 的 org 回退全局链。
    assert vault.resolve_agent_key("小克", "deepseek", org_id=3) == "sk-global"


def test_migration_v18_adds_org_id_and_backfills(tmp_path, monkeypatch):
    """v17 旧库升级到 v18：重建 provider_secrets 且历史行回填 org_id=0。"""
    import sqlite3

    db_path = tmp_path / ".yuleosh" / "store.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    legacy = sqlite3.connect(str(db_path))
    legacy.executescript("""
        CREATE TABLE _meta (key TEXT PRIMARY KEY, value TEXT);
        INSERT INTO _meta (key, value) VALUES ('migration_version', '17');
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
        INSERT INTO provider_secrets
            (provider, key_name, ciphertext, created_at, updated_at)
        VALUES ('deepseek', 'DEEPSEEK_API_KEY', 'legacy-ct', '2026-01-01', '2026-01-01');
    """)
    legacy.commit()
    legacy.close()

    monkeypatch.setenv("YULEOSH_JWT_SECRET", "test-master-secret-do-not-use")
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("YULEOSH_DB", str(db_path))
    Store.reset()
    try:
        store = Store()
        assert store.get_migration_version() == 18
        cols = {
            r["name"]
            for r in store.conn.execute("PRAGMA table_info(provider_secrets)").fetchall()
        }
        assert "org_id" in cols

        rows = store.list_provider_secrets()
        assert len(rows) == 1
        assert rows[0]["org_id"] == 0            # 历史行 = 系统全局
        # 历史密文在重建后仍可读取（metadata 列表按设计不含 ciphertext）。
        assert store.get_provider_secret_ciphertext(
            "deepseek", "DEEPSEEK_API_KEY", org_id=0) == "legacy-ct"

        # 幂等：重复执行不重建、不丢数据。
        store._run_migration_v18()
        assert len(store.list_provider_secrets()) == 1
    finally:
        Store.reset()


# ── P3: key-change audit ─────────────────────────────────────────────────


def test_key_change_audit_records_actor_and_action(tmp_db):
    """set/delete 写审计：记录 actor + action，绝不记录密钥。"""
    vault.set_current_actor("alice@example.com")
    try:
        vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "sk-audit-9999",
                                  org_id=1)
        vault.delete_provider_secret_by_name("deepseek", "DEEPSEEK_API_KEY", org_id=1)
    finally:
        vault.set_current_actor(None)

    rows = Store().list_provider_secret_audit(org_id=1)
    assert [r["action"] for r in rows] == ["delete", "set"]   # newest first
    assert all(r["actor"] == "alice@example.com" for r in rows)
    assert all(r["provider"] == "deepseek" for r in rows)
    # 审计绝不包含密钥明文（也不含密文）。
    assert "sk-audit-9999" not in str(rows)


def test_key_audit_is_org_scoped(tmp_db):
    """审计按 org 隔离；无 org 过滤时返回全部。"""
    vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "sk-o1", org_id=1)
    vault.set_provider_secret("deepseek", "DEEPSEEK_API_KEY", "sk-o2", org_id=2)

    assert len(Store().list_provider_secret_audit(org_id=1)) == 1
    assert len(Store().list_provider_secret_audit(org_id=2)) == 1
    assert len(Store().list_provider_secret_audit()) == 2


def test_agent_key_change_is_audited(tmp_db):
    """agent 覆盖的写入同样落入审计。"""
    vault.set_agent_key("小克", "deepseek", "sk-agent-audit", org_id=1)

    rows = Store().list_provider_secret_audit(org_id=1)
    assert len(rows) == 1
    assert rows[0]["provider"] == "agent:小克"
    assert rows[0]["action"] == "set"
