# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Encrypted provider-secret vault (SEC-PK).

Stores LLM provider API keys (and other sensitive credentials) **encrypted at
rest** using Fernet (AES-128-CBC + HMAC-SHA256, symmetric).

Security model
--------------
- Master key: ``YULEOSH_MASTER_KEY`` if set, else derived from
  ``YULEOSH_JWT_SECRET`` via SHA-256. NEVER stored; only held in process memory.
- Plaintext is only ever held transiently (in memory) at set/resolve time.
  Only ciphertext is persisted (``provider_secrets`` table).
- ``list_provider_secrets`` / ``GET /api/v1/secrets`` return metadata ONLY
  (provider, key_name, timestamps) — never the plaintext or ciphertext.
- Env vars take priority over the vault (backward-compatible with ``.env``
  deployments); the vault is a fallback so secrets need not live in the env.

Rotating the master secret renders all stored ciphertext undecryptable — by
design (re-set the keys after rotation).
"""
from __future__ import annotations

import base64
import contextvars
import hashlib
import logging
import os
from typing import Optional

from cryptography.fernet import Fernet

from yuleosh.store_interface import GLOBAL_ORG_ID

log = logging.getLogger("yuleosh.secret_vault")

# Provider -> ordered list of env-var names that may carry its API key.
# Mirrors llm/provider_fallback.PROVIDER_KEY_ENV.
PROVIDER_KEY_ENV: dict[str, tuple[str, ...]] = {
    "deepseek": ("DEEPSEEK_API_KEY", "LLM_API_KEY"),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "openai": ("OPENAI_API_KEY", "LLM_API_KEY"),
    "embed": ("YULEOSH_EMBED_API_KEY",),
}

# Key names accepted by the vault API (whitelist, prevents storing arbitrary
# sensitive env vars).
#
# OpenAI-compatible endpoints (本机 Ollama / 自定义模型) 需要三类配置：
#   - LLM_BASE_URL  OpenAI 兼容端点地址（如 http://localhost:11434）
#   - LLM_MODEL     模型 tag（如 deepseek-r1:7b / qwen2.5-coder:14b）
#   - LLM_API_KEY   自建端点可填任意非空串（Ollama 通常留空或 "ollama"）
# 三者与 LLM_API_KEY 一并开放入库，使 UI 配置的 Ollama/自定义端点真正被
# openai provider 链路消费（见 resolve_openai_compat）。
ALLOWED_KEY_NAMES = {
    "DEEPSEEK_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "LLM_API_KEY",
    "LLM_BASE_URL",
    "LLM_MODEL",
    "YULEOSH_EMBED_API_KEY",
}


def _master_key_raw() -> bytes:
    """Return the raw master key bytes, or b'' if no secret is configured."""
    raw = os.environ.get("YULEOSH_MASTER_KEY") or os.environ.get("YULEOSH_JWT_SECRET")
    if not raw:
        return b""
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _fernet() -> Optional[Fernet]:
    mk = _master_key_raw()
    if not mk:
        return None
    return Fernet(base64.urlsafe_b64encode(mk))


def vault_available() -> bool:
    """True if a master key is configured and the vault can encrypt/decrypt."""
    return _master_key_raw() != b""


def encrypt_secret(plaintext: str) -> str:
    """Encrypt plaintext -> Fernet token (ascii). Raises if vault unavailable."""
    f = _fernet()
    if f is None:
        raise RuntimeError(
            "Secret vault unavailable: set YULEOSH_JWT_SECRET or YULEOSH_MASTER_KEY"
        )
    return f.encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    """Decrypt a Fernet token -> plaintext. Raises if vault unavailable."""
    f = _fernet()
    if f is None:
        raise RuntimeError("Secret vault unavailable")
    return f.decrypt(ciphertext.encode("ascii")).decode("utf-8")


# ── Store-backed vault operations ───────────────────────────────────────
# Store is imported lazily to avoid import cycles (providers import this
# module; the Store imports nothing from llm).

# Request-scoped org context (P2 per-org key isolation). Set by
# ``api/middleware`` from the authenticated user's org_id; consumed here so
# provider calls are scoped to the caller's org without threading org_id
# through every call site. Default None → system-global (GLOBAL_ORG_ID).
_current_org_id: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "yuleosh_current_org_id", default=None
)


def set_current_org_id(org_id: int | None) -> None:
    """Bind (or clear) the org context used by the resolve chain."""
    _current_org_id.set(org_id)


def get_current_org_id() -> int | None:
    return _current_org_id.get()


# Request-scoped actor (P3 key-change audit). Set by ``api/middleware`` from the
# authenticated user; falls back to "system" for CLI/worker writes.
_current_actor: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "yuleosh_current_actor", default=None
)


def set_current_actor(actor: str | None) -> None:
    _current_actor.set(actor)


def get_current_actor() -> str | None:
    return _current_actor.get()


def _audit_key_change(provider: str, key_name: str, action: str,
                      org: int) -> None:
    """Append a key-change audit row. Best-effort; never records the secret."""
    try:
        from yuleosh.store import Store

        Store().add_provider_secret_audit(
            actor=_current_actor.get() or "system",
            org_id=org,
            provider=provider,
            key_name=key_name,
            action=action,
        )
    except Exception as e:  # noqa: BLE001 - audit must never break the write
        log.debug("key audit skipped: %s", e)


def _eff_org_id(org_id: int | None) -> int:
    """Explicit argument > request context > system-global (0)."""
    if org_id is not None:
        return int(org_id)
    current = _current_org_id.get()
    return GLOBAL_ORG_ID if current is None else int(current)


def set_provider_secret(provider: str, key_name: str, value: str,
                        org_id: int | None = None) -> dict:
    """Encrypt ``value`` and upsert into the vault. Returns metadata (no value)."""
    if key_name not in ALLOWED_KEY_NAMES:
        raise ValueError(f"key_name {key_name!r} is not allowed")
    ciphertext = encrypt_secret(value)
    from yuleosh.store import Store

    store = Store()
    org = _eff_org_id(org_id)
    record = store.set_provider_secret(provider, key_name, ciphertext, org_id=org)
    _audit_key_change(provider, key_name, "set", org)
    return record


def get_provider_secret(provider: str, key_name: str,
                        org_id: int | None = None) -> Optional[str]:
    """Return decrypted secret, or None if absent/unavailable.

    Looks in the active org first, then falls back to the system-global row.
    """
    try:
        from yuleosh.store import Store

        store = Store()
        ct = store.get_provider_secret_ciphertext(provider, key_name,
                                                   org_id=_eff_org_id(org_id))
    except Exception as e:  # vault unavailable / db error -> treat as absent
        log.debug("get_provider_secret failed: %s", e)
        return None
    if not ct:
        return None
    try:
        return decrypt_secret(ct)
    except Exception as e:
        log.warning("Failed to decrypt provider secret %s/%s: %s", provider, key_name, e)
        return None


def list_provider_secrets(org_id: int | None = None) -> list[dict]:
    """List key metadata. ``org_id=None`` lists every row (admin/cleanup use)."""
    from yuleosh.store import Store

    store = Store()
    return store.list_provider_secrets(org_id=org_id)


def delete_provider_secret(secret_id: int) -> bool:
    from yuleosh.store import Store

    store = Store()
    return store.delete_provider_secret(secret_id)


def touch_provider_secret_used(provider: str, key_name: str,
                               org_id: int | None = None) -> None:
    try:
        from yuleosh.store import Store

        Store().touch_provider_secret_used(provider, key_name,
                                           org_id=_eff_org_id(org_id))
    except Exception as e:  # best-effort
        log.debug("touch_provider_secret_used failed: %s", e)


def resolve_api_key(*env_names: str, provider: Optional[str] = None,
                    org_id: int | None = None) -> str:
    """Resolve an API key: env vars first, vault fallback. Returns '' if unset.

    ``env_names`` are the candidate environment variable names (checked in
    order). When ``provider`` is given and env yields nothing, the vault is
    consulted for each env name under that provider, scoped to ``org_id``
    (falling back to the system-global row).
    """
    for n in env_names:
        v = os.environ.get(n)
        if v:
            return v
    if provider:
        for n in env_names:
            secret = get_provider_secret(provider, n, org_id=org_id)
            if secret:
                touch_provider_secret_used(provider, n, org_id=org_id)
                return secret
    return ""


def resolve_provider_api_key(provider: str, org_id: int | None = None) -> str:
    """Convenience: resolve a provider's API key via its known env names.

    P1: when an agent context is active (``set_current_agent``), that agent's
    own key wins; otherwise the global chain (env > vault) applies. P2: the
    vault lookup is scoped to ``org_id`` (explicit) or the request context,
    falling back to the system-global row.
    """
    label = _current_agent.get()
    if label:
        own = get_agent_key(label, provider, org_id=org_id)
        if own:
            return own
    return resolve_api_key(*PROVIDER_KEY_ENV.get(provider, ()), provider=provider,
                           org_id=org_id)


# ── Per-agent key overrides (P1) ─────────────────────────────────────────
#
# An agent may carry its own key, stored under ``provider="agent:<label>"``.
# When absent, resolution falls back to the global chain (env > vault), which
# keeps the override *sparse*: nothing is copied and the effective key always
# traces back to exactly one source layer.

AGENT_PROVIDER_PREFIX = "agent:"

_current_agent: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "yuleosh_current_agent", default=None
)


def set_current_agent(label: str | None) -> None:
    """Bind (or clear) the agent label used by the resolve chain."""
    _current_agent.set(label)


def get_current_agent() -> str | None:
    return _current_agent.get()


def agent_provider(label: str) -> str:
    """Vault ``provider`` value holding an agent's own key."""
    return f"{AGENT_PROVIDER_PREFIX}{label}"


def delete_provider_secret_by_name(provider: str, key_name: str,
                                   org_id: int | None = None) -> bool:
    """Delete a vault row by (provider, key_name) within the effective org."""
    from yuleosh.store import Store

    store = Store()
    org = _eff_org_id(org_id)
    for row in store.list_provider_secrets(org_id=org):
        if row.get("provider") == provider and row.get("key_name") == key_name:
            deleted = store.delete_provider_secret(int(row["id"]))
            if deleted:
                _audit_key_change(provider, key_name, "delete", org)
            return deleted
    return False


def get_agent_key(label: str, provider: str,
                  org_id: int | None = None) -> str:
    """Return the agent's own key only (no global fallback); '' if unset."""
    for key_name in PROVIDER_KEY_ENV.get(provider, ()):
        secret = get_provider_secret(agent_provider(label), key_name, org_id=org_id)
        if secret:
            return secret
    return ""


def set_agent_key(label: str, provider: str, value: str,
                  org_id: int | None = None) -> dict:
    """Encrypt an agent-specific key. Raises if the vault is unavailable."""
    env_names = PROVIDER_KEY_ENV.get(provider)
    if not env_names:
        raise ValueError(f"provider {provider!r} is not supported")
    return set_provider_secret(agent_provider(label), env_names[0], value,
                               org_id=org_id)


def delete_agent_key(label: str, provider: str,
                     org_id: int | None = None) -> bool:
    env_names = PROVIDER_KEY_ENV.get(provider)
    if not env_names:
        return False
    return delete_provider_secret_by_name(agent_provider(label), env_names[0],
                                          org_id=org_id)


def resolve_agent_key(label: str, provider: str,
                      org_id: int | None = None) -> str:
    """Agent key first, then the global chain (env > vault)."""
    own = get_agent_key(label, provider, org_id=org_id)
    if own:
        return own
    return resolve_provider_api_key(provider, org_id=org_id)


def _resolve_one(env_names: tuple[str, ...], vault_providers: tuple[str, ...]) -> str:
    """Resolve a single logical value: env vars first, then vault across providers.

    Returns the first non-empty hit (env checked before vault; within each
    layer the given order is respected). Returns '' if nothing found.
    """
    for n in env_names:
        v = os.environ.get(n)
        if v:
            return v
    for prov in vault_providers:
        for n in env_names:
            secret = get_provider_secret(prov, n)
            if secret:
                touch_provider_secret_used(prov, n)
                return secret
    return ""


def resolve_openai_compat(
    *,
    vault_providers: tuple[str, ...] = ("openai", "ollama", "custom"),
) -> dict[str, str]:
    """Resolve an OpenAI-compatible endpoint config (本机 Ollama / 自定义模型).

    Ollama 与自定义模型在架构上就是 ``openai`` provider 的
    ``LLM_BASE_URL`` / ``LLM_MODEL`` / ``LLM_API_KEY`` 三件套，复用现有
    OpenAI 传输层，无需新增 provider 类。本函数统一按
    **环境变量优先、保险库兜底** 的取值链解析三者，便于 UI 在
    ``provider=ollama`` / ``custom`` 下写入的配置被 LLM 链路真正消费。

    Returns a dict containing only the keys found (``base_url`` / ``api_key``
    / ``model``); callers fall back to defaults for the rest.
    """
    out: dict[str, str] = {}
    base_url = _resolve_one(("LLM_BASE_URL",), vault_providers)
    if base_url:
        out["base_url"] = base_url
    api_key = _resolve_one(("OPENAI_API_KEY", "LLM_API_KEY"), vault_providers)
    if api_key:
        out["api_key"] = api_key
    model = _resolve_one(("LLM_MODEL",), vault_providers)
    if model:
        out["model"] = model
    return out
