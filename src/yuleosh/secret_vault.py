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

log = logging.getLogger("yuleosh.secret_vault")

# Provider -> ordered list of env-var names that may carry its API key.
# Mirrors llm/provider_fallback.PROVIDER_KEY_ENV.
PROVIDER_KEY_ENV: dict[str, tuple[str, ...]] = {
    "deepseek": ("DEEPSEEK_API_KEY", "LLM_API_KEY"),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "openai": ("OPENAI_API_KEY", "LLM_API_KEY"),
    # 火山引擎方舟：ARK_API_KEY 为官方约定名，VOLCENGINE_API_KEY 为兼容别名。
    "volcengine": ("ARK_API_KEY", "VOLCENGINE_API_KEY", "LLM_API_KEY"),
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
    "ARK_API_KEY",
    "VOLCENGINE_API_KEY",
    "LLM_API_KEY",
    "LLM_BASE_URL",
    "LLM_MODEL",
    "YULEOSH_EMBED_API_KEY",
}


# ── Per-agent key context (P1: sparse per-agent overrides) ──────────────
#
# An agent may carry its own API key, stored in the vault under
# ``provider="agent:<label>"``. While an LLM call executes for a known agent,
# ``resolve_provider_api_key`` prefers that agent's key over the global
# env/vault. The context is bound/cleared by ``LLMClient.call`` so a reused
# thread can never leak one agent's key into another agent's call.

AGENT_PROVIDER_PREFIX = "agent:"

_current_agent: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "yuleosh_current_agent", default=None
)


def set_current_agent(label: str | None) -> None:
    """Bind the agent label for the current call chain (None clears it)."""
    _current_agent.set(label)


def get_current_agent() -> str | None:
    return _current_agent.get()


def reset_current_agent() -> None:
    _current_agent.set(None)


# ── Per-org key context (P2: multi-tenant isolation) ──────────────────
#
# provider_secrets rows are scoped by org_id. A request bound to an org
# resolves that org's own key first, then falls back to the shared global
# namespace (org_id == 0). The context is bound by the auth middleware
# (_apply_org_llm_override) and read by vault resolution so a reused thread
# can never leak one org's key into another org's call.

_current_org_id: contextvars.ContextVar[int] = contextvars.ContextVar(
    "yuleosh_current_org_id", default=0
)


def set_current_org_id(org_id: int | None) -> None:
    """Bind the org for the current call chain (None/0 → global namespace)."""
    _current_org_id.set(int(org_id) if org_id else 0)


def get_current_org_id() -> int:
    return _current_org_id.get() or 0


def reset_current_org_id() -> None:
    _current_org_id.set(0)


def _eff_org_id(org_id: int | None) -> int:
    """Effective org: explicit arg > request context > global (0)."""
    if org_id is not None:
        return int(org_id)
    return get_current_org_id()


# ── Audit actor context (P3: who changed a key) ──────────────────────
#
# Every key write/delete records an audit row carrying the actor (email or
# user_id) so the trail is attributable. Bound by the auth middleware
# (_apply_org_llm_override); CLI/worker paths fall back to "system".

_current_actor: contextvars.ContextVar[str] = contextvars.ContextVar(
    "yuleosh_current_actor", default="system"
)


def set_current_actor(actor: str | None) -> None:
    """Bind the actor for the current call chain (None/empty → "system")."""
    _current_actor.set(str(actor) if actor else "system")


def get_current_actor() -> str:
    return _current_actor.get() or "system"


def reset_current_actor() -> None:
    _current_actor.set("system")


def _audit_key_change(provider: str, key_name: str, action: str,
                      org_id: int | None = None) -> None:
    """Best-effort audit write — must never break the key write/delete.

    Records only identifiers + action (actor/org_id/provider/key_name);
    never plaintext or ciphertext. Swallows all errors so an audit failure
    can never block a key operation.
    """
    try:
        from yuleosh.store import Store

        Store().add_provider_secret_audit(
            actor=get_current_actor(),
            org_id=_eff_org_id(org_id),
            provider=provider,
            key_name=key_name,
            action=action,
        )
    except Exception:
        log.debug("provider_secret audit write failed", exc_info=True)


def provider_key_name(provider: str) -> str:
    """First env alias (canonical vault key_name) for a provider."""
    envs = PROVIDER_KEY_ENV.get(provider, ())
    return envs[0] if envs else "LLM_API_KEY"


def _agent_provider(label: str) -> str:
    return f"{AGENT_PROVIDER_PREFIX}{label}"


def _agent_routed_provider(label: str) -> str | None:
    """Provider this agent routes to (None if label unknown / import fails)."""
    try:
        from yuleosh.llm.client import AGENT_MODEL_ROUTES
    except Exception:  # import-cycle guard; treat as unknown agent
        log.debug("AGENT_MODEL_ROUTES import failed in vault", exc_info=True)
        return None
    return AGENT_MODEL_ROUTES.get(label, {}).get("provider")


def _agent_key_name(label: str) -> str:
    """First env alias of the provider this agent routes to."""
    return provider_key_name(_agent_routed_provider(label) or "deepseek")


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


def set_provider_secret(provider: str, key_name: str, value: str,
                        org_id: int | None = None) -> dict:
    """Encrypt ``value`` and upsert into the vault. Returns metadata (no value)."""
    if key_name not in ALLOWED_KEY_NAMES:
        raise ValueError(f"key_name {key_name!r} is not allowed")
    ciphertext = encrypt_secret(value)
    from yuleosh.store import Store

    store = Store()
    record = store.set_provider_secret(
        provider, key_name, ciphertext, org_id=_eff_org_id(org_id)
    )
    _audit_key_change(provider, key_name, "set", org_id=org_id)
    return record


def get_provider_secret(provider: str, key_name: str,
                        org_id: int | None = None,
                        fallback: bool = True) -> Optional[str]:
    """Return decrypted secret, or None if absent/unavailable.

    ``fallback=True`` (default) resolves the org's own key first and falls
    back to the shared global (org_id=0); ``fallback=False`` matches the
    exact org only (used to distinguish own vs inherited keys).
    """
    eff = _eff_org_id(org_id)
    try:
        from yuleosh.store import Store

        store = Store()
        ct = store.get_provider_secret_ciphertext(
            provider, key_name, org_id=eff, fallback=fallback
        )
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
    from yuleosh.store import Store

    store = Store()
    return store.list_provider_secrets(org_id=org_id)


def delete_provider_secret(secret_id: int) -> bool:
    from yuleosh.store import Store

    store = Store()
    return store.delete_provider_secret(secret_id)


def delete_provider_secret_by_name(provider: str, key_name: str,
                                   org_id: int | None = None) -> bool:
    """Delete vault row(s) matching ``(org_id, provider, key_name)``.

    Only rows in the effective org are deleted, so clearing one org's key
    never touches another org's or the global key. Returns True if at least
    one row was deleted.
    """
    eff = _eff_org_id(org_id)
    try:
        rows = list_provider_secrets(org_id=eff)
    except Exception:  # vault read failure -> nothing to delete
        log.debug("list failed in delete_provider_secret_by_name", exc_info=True)
        return False
    deleted = False
    for row in rows:
        if row.get("provider") == provider and row.get("key_name") == key_name:
            try:
                delete_provider_secret(int(row["id"]))
                _audit_key_change(provider, key_name, "delete", org_id=eff)
                deleted = True
            except Exception:  # best-effort per-row delete
                log.debug("row delete failed in delete-by-name", exc_info=True)
    return deleted


# ── Per-agent key operations (P1) ────────────────────────────────────────


def set_agent_key(label: str, key: str, org_id: int | None = None) -> dict:
    """Encrypt and store an agent-specific API key override (org-scoped)."""
    return set_provider_secret(
        _agent_provider(label), _agent_key_name(label), key, org_id=org_id
    )


def get_agent_key(label: str, org_id: int | None = None,
                  fallback: bool = False) -> str | None:
    """Return the agent's own decrypted key for this org, or None if not set.

    ``fallback`` defaults False: an agent key is owned by exactly one org and
    never inherits from another org or the global namespace.
    """
    return get_provider_secret(
        _agent_provider(label), _agent_key_name(label),
        org_id=org_id, fallback=fallback,
    )


def delete_agent_key(label: str, org_id: int | None = None) -> bool:
    return delete_provider_secret_by_name(
        _agent_provider(label), _agent_key_name(label), org_id=org_id
    )


def resolve_agent_key(label: str, org_id: int | None = None) -> str | None:
    """Return the agent's own key if set, else None (no global fallback)."""
    return get_agent_key(label, org_id=org_id)


def touch_provider_secret_used(provider: str, key_name: str,
                               org_id: int | None = None) -> None:
    try:
        from yuleosh.store import Store

        Store().touch_provider_secret_used(
            provider, key_name, org_id=_eff_org_id(org_id)
        )
    except Exception as e:  # best-effort
        log.debug("touch_provider_secret_used failed: %s", e)


def resolve_api_key(*env_names: str, provider: Optional[str] = None,
                    org_id: int | None = None) -> str:
    """Resolve an API key: env vars first, vault fallback. Returns '' if unset.

    ``env_names`` are the candidate environment variable names (checked in
    order). When ``provider`` is given and env yields nothing, the vault is
    consulted for each env name under that provider (org-scoped, with global
    fallback).
    """
    for n in env_names:
        v = os.environ.get(n)
        if v:
            return v
    if provider:
        eff = _eff_org_id(org_id)
        for n in env_names:
            secret = get_provider_secret(provider, n, org_id=eff)
            if secret:
                touch_provider_secret_used(provider, n, org_id=eff)
                return secret
    return ""


def resolve_provider_api_key(provider: str,
                             org_id: int | None = None) -> str:
    """Resolve a provider's API key. Priority: agent override > env > vault.

    A per-agent override only applies when the call is executing for a known
    agent (context bound by ``LLMClient.call``) AND the provider being
    resolved is the one that agent routes to. On provider downgrade the
    override does not leak to a different provider; the global env/vault is
    consulted instead.

    ``org_id`` resolves via the request context when omitted (bound by the
    auth middleware): the org's own vault key wins, with the shared global
    namespace (org_id=0) as fallback.
    """
    eff = _eff_org_id(org_id)
    agent = get_current_agent()
    if agent and _agent_routed_provider(agent) == provider:
        agent_key = resolve_agent_key(agent, org_id=eff)
        if agent_key:
            touch_provider_secret_used(
                _agent_provider(agent), _agent_key_name(agent), org_id=eff
            )
            return agent_key
    return resolve_api_key(
        *PROVIDER_KEY_ENV.get(provider, ()), provider=provider, org_id=eff
    )


def _resolve_one(env_names: tuple[str, ...], vault_providers: tuple[str, ...],
                 org_id: int | None = None) -> str:
    """Resolve a single logical value: env vars first, then vault across providers.

    Returns the first non-empty hit (env checked before vault; within each
    layer the given order is respected). Returns '' if nothing found.
    """
    for n in env_names:
        v = os.environ.get(n)
        if v:
            return v
    eff = _eff_org_id(org_id)
    for prov in vault_providers:
        for n in env_names:
            secret = get_provider_secret(prov, n, org_id=eff)
            if secret:
                touch_provider_secret_used(prov, n, org_id=eff)
                return secret
    return ""


def resolve_openai_compat(
    *,
    vault_providers: tuple[str, ...] = ("openai", "ollama", "custom"),
    org_id: int | None = None,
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
    base_url = _resolve_one(("LLM_BASE_URL",), vault_providers, org_id=org_id)
    if base_url:
        out["base_url"] = base_url
    api_key = _resolve_one(("OPENAI_API_KEY", "LLM_API_KEY"), vault_providers,
                           org_id=org_id)
    if api_key:
        out["api_key"] = api_key
    model = _resolve_one(("LLM_MODEL",), vault_providers, org_id=org_id)
    if model:
        out["model"] = model
    return out
