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

# ── Request-scoped org context (P2 per-org key isolation) ────────────────
# Set by ``api/middleware._apply_org_llm_override`` from the authenticated
# user's ``org_id``; consumed by the resolve_* chain so provider calls are
# scoped to the caller's org without threading org_id through every LLM call
# site. Concurrency-safe (ContextVar). Default None → system-global (org 0).
_current_org_id: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "yuleosh_current_org_id", default=None
)


def set_current_org_id(org_id: int | None) -> None:
    """Set the current request's org scope (None → system-global)."""
    _current_org_id.set(org_id)


def get_current_org_id() -> int | None:
    return _current_org_id.get()


def _eff_org_id(org_id: int | None) -> int | None:
    """Explicit ``org_id`` wins; otherwise the request-scoped ContextVar."""
    return org_id if org_id is not None else _current_org_id.get()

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


def _agent_provider(agent: str) -> str:
    """Vault ``provider`` namespace for an agent-scoped secret (P1).

    Per-agent overrides are stored under ``provider="agent:<label>"`` so they
    reuse the existing ``provider_secrets`` table with zero schema migration
    and stay isolated from global keys (``provider="deepseek"`` etc.).
    """
    return f"agent:{agent}"


def _primary_key_name(provider: str) -> str:
    """Primary vault ``key_name`` for a provider (whitelisted above)."""
    envs = PROVIDER_KEY_ENV.get(provider)
    return envs[0] if envs else "LLM_API_KEY"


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
    """Encrypt ``value`` and upsert into the vault. Returns metadata (no value).

    ``org_id`` defaults to the request-scoped org (``set_current_org_id``);
    None/omitted → system-global (org 0).
    """
    if key_name not in ALLOWED_KEY_NAMES:
        raise ValueError(f"key_name {key_name!r} is not allowed")
    ciphertext = encrypt_secret(value)
    from yuleosh.store import Store

    store = Store()
    return store.set_provider_secret(provider, key_name, ciphertext,
                                     org_id=_eff_org_id(org_id))


def get_provider_secret(provider: str, key_name: str,
                        org_id: int | None = None) -> str | None:
    """Return decrypted secret, or None if absent/unavailable.

    When ``org_id`` (or the request context) names an org, the org's own row is
    preferred and the system-global row (0) is the fallback — mirroring the
    resolve chain. Pass ``org_id=GLOBAL_ORG_ID`` to read global-only.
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
    """List secret metadata. ``org_id`` set → only that org's rows; None → all."""
    from yuleosh.store import Store

    store = Store()
    return store.list_provider_secrets(org_id=_eff_org_id(org_id))


def delete_provider_secret(secret_id: int) -> bool:
    from yuleosh.store import Store

    store = Store()
    return store.delete_provider_secret(secret_id)


def delete_provider_secret_by_name(provider: str, key_name: str,
                                   org_id: int | None = None) -> bool:
    """Delete a vault entry by (provider, key_name), scoped to ``org_id``."""
    eff = _eff_org_id(org_id)
    for s in list_provider_secrets(org_id=eff):
        if s.get("provider") == provider and s.get("key_name") == key_name:
            return delete_provider_secret(int(s["id"]))
    return False


def touch_provider_secret_used(provider: str, key_name: str,
                               org_id: int | None = None) -> None:
    try:
        from yuleosh.store import Store

        Store().touch_provider_secret_used(provider, key_name,
                                           org_id=_eff_org_id(org_id))
    except Exception as e:  # best-effort
        log.debug("touch_provider_secret_used failed: %s", e)


def set_agent_secret(agent: str, provider: str, value: str,
                     org_id: int | None = None) -> dict:
    """Encrypt and store an agent-specific API key (P1). Returns metadata.

    Per-agent overrides are org-scoped (P2): stored under the caller's org.
    """
    return set_provider_secret(_agent_provider(agent), _primary_key_name(provider),
                               value, org_id=org_id)


def delete_agent_secret(agent: str, provider: str | None = None,
                        org_id: int | None = None) -> bool:
    """Delete an agent's vault secret(s), scoped to ``org_id``.

    With ``provider`` set, deletes only that provider's override; otherwise
    deletes all overrides for the agent. Returns True if anything was deleted.
    """
    eff = _eff_org_id(org_id)
    prefix = _agent_provider(agent)
    target_key = _primary_key_name(provider) if provider else None
    deleted = False
    for s in list_provider_secrets(org_id=eff):
        if s.get("provider") != prefix:
            continue
        if target_key is not None and s.get("key_name") != target_key:
            continue
        if delete_provider_secret(int(s["id"])):
            deleted = True
    return deleted


def list_agent_secrets(org_id: int | None = None) -> list[dict]:
    """Metadata-only list of agent-scoped secrets (never plaintext/ciphertext).

    Scoped to ``org_id`` (P2): only the current org's agent overrides.
    """
    out: list[dict] = []
    for s in list_provider_secrets(org_id=org_id):
        prov = str(s.get("provider", ""))
        if prov.startswith("agent:"):
            out.append({
                "agent": prov[len("agent:"):],
                "key_name": s.get("key_name"),
                "created_at": s.get("created_at"),
                "updated_at": s.get("updated_at"),
                "last_used_at": s.get("last_used_at"),
            })
    return out


def resolve_api_key(*env_names: str, provider: str | None = None,
                    org_id: int | None = None) -> str:
    """Resolve an API key: env vars first, vault fallback. Returns '' if unset.

    ``env_names`` are the candidate environment variable names (checked in
    order). When ``provider`` is given and env yields nothing, the vault is
    consulted for each env name under that provider, scoped to ``org_id``
    (P2): the org's own row wins, system-global (0) is the fallback.
    """
    eff = _eff_org_id(org_id)
    for n in env_names:
        v = os.environ.get(n)
        if v:
            return v
    if provider:
        for n in env_names:
            secret = get_provider_secret(provider, n, org_id=eff)
            if secret:
                touch_provider_secret_used(provider, n, org_id=eff)
                return secret
    return ""


def resolve_agent_key(agent: str, provider: str | None = None,
                      org_id: int | None = None) -> str:
    """Resolve an agent-specific API key from the vault (P1), org-scoped (P2).

    Env is intentionally NOT consulted — env keys are global. Returns '' when
    the agent (within ``org_id``) has no override (for ``provider`` when given,
    else any provider).
    """
    if not vault_available():
        return ""
    eff = _eff_org_id(org_id)
    provs = (provider,) if provider else tuple(PROVIDER_KEY_ENV.keys())
    for p in provs:
        key_name = _primary_key_name(p)
        secret = get_provider_secret(_agent_provider(agent), key_name, org_id=eff)
        if secret:
            touch_provider_secret_used(_agent_provider(agent), key_name, org_id=eff)
            return secret
    return ""


def resolve_provider_api_key(provider: str, agent: str | None = None,
                             org_id: int | None = None) -> str:
    """Resolve a provider's API key.

    Priority (P1 + P2 org dimension):
      agent vault key (org-scoped) → global env → org vault → system-global vault.
    ``agent`` is the agent label; when set and a vault override exists under
    the ``agent:<label>`` namespace (within the caller's org) it wins.
    ``org_id`` defaults to the request context; None → system-global.
    Returns '' when nothing is configured.
    """
    eff = _eff_org_id(org_id)
    if agent:
        agent_key = resolve_agent_key(agent, provider, org_id=eff)
        if agent_key:
            return agent_key
    return resolve_api_key(*PROVIDER_KEY_ENV.get(provider, ()),
                           provider=provider, org_id=eff)


def resolve_any_llm_key(org_id: int | None = None) -> str:
    """Resolve any configured LLM key, scoped to ``org_id`` (P2).

    For callers that only need to know *whether* a real key exists (pipeline
    preflight, mock-downgrade guards) without caring which provider. Returns
    '' when nothing is configured. Env is checked first (env-first contract);
    then the org's provider vault (system-global fallback), then the org's
    ``agent:*`` overrides — so an org with only per-agent keys is not
    misreported as keyless, and one org's keys never count for another.
    """
    eff = _eff_org_id(org_id)
    for env in ("LLM_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        v = os.environ.get(env)
        if v:
            return v
    for prov in ("deepseek", "openai", "anthropic"):
        v = resolve_provider_api_key(prov, org_id=eff)
        if v:
            return v
    # P1: per-agent overrides within the current org (env is global, checked above).
    if vault_available():
        for s in list_provider_secrets(org_id=eff):
            prov = str(s.get("provider", ""))
            if prov.startswith("agent:"):
                secret = get_provider_secret(prov, s.get("key_name", ""), org_id=eff)
                if secret:
                    touch_provider_secret_used(prov, s.get("key_name", ""), org_id=eff)
                    return secret
    return ""


def _resolve_one(env_names: tuple[str, ...], vault_providers: tuple[str, ...],
                 org_id: int | None = None) -> str:
    """Resolve a single logical value: env vars first, then vault across providers.

    Returns the first non-empty hit (env checked before vault; within each
    layer the given order is respected). Vault lookups are scoped to ``org_id``
    (P2). Returns '' if nothing found.
    """
    eff = _eff_org_id(org_id)
    for n in env_names:
        v = os.environ.get(n)
        if v:
            return v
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
    api_key = _resolve_one(("OPENAI_API_KEY", "LLM_API_KEY"), vault_providers, org_id=org_id)
    if api_key:
        out["api_key"] = api_key
    model = _resolve_one(("LLM_MODEL",), vault_providers, org_id=org_id)
    if model:
        out["model"] = model
    return out
