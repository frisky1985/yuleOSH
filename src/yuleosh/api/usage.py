#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Per-user usage & org LLM model config API (v9, 2026-08-30).

Endpoints:
    GET  /api/v1/me/usage        — current user's usage summary
                                    (pipeline runs / LLM calls / tokens / cost /
                                     current model). Org-scoped via current_user.
    GET  /api/v1/org/llm-config   — org's pinned LLM provider/model
    PUT  /api/v1/org/llm-config   — update org's pinned LLM provider/model
    GET  /api/v1/org/llm/key      — list org's vault provider keys (masked)
    PUT  /api/v1/org/llm/key      — set org-global provider API key
    DELETE /api/v1/org/llm/key      — delete org-global provider API key
    GET  /api/v1/org/llm/agents         — list org's per-agent overrides
    GET/PUT /api/v1/org/llm/agents/{label} — inspect / set one agent override
    DELETE   /api/v1/org/llm/agents/{label} — delete agent override (P2)

All routes are org-scoped to the authenticated user (current_user.org_id) and
fail closed (403) when no org context is present.
"""

import logging
from typing import Any, Optional

from . import json_ok, json_error
from .middleware import require_auth
from yuleosh.store import Store

log = logging.getLogger("api.usage")


@require_auth
def handle_me(method: str, path_tail: str, body: Optional[dict], query: dict,
              handler: Any = None, **kwargs) -> Optional[tuple[dict, int]]:
    """GET /api/v1/me/usage — current user usage summary for the cockpit panel.

    Sub-resource dispatcher for /api/v1/me/* — only handles the `usage`
    sub-path; everything else is forwarded to ``yuleosh.api.me.handle_me``
    (account info / account deletion).
    """
    sub = (path_tail or "").strip("/")
    if sub != "usage":
        # Delegate other /me/ sub-resources (e.g. /me/account) to the
        # dedicated me handler.  This avoids registering a second route
        # and keeps the resource key ("me") stable in router.py.
        from .me import handle_me as _me_handle
        return _me_handle(method, path_tail, body, query, handler=handler, **kwargs)

    current_user = kwargs.get("current_user") or {}
    org_id = current_user.get("org_id")
    if org_id is None:
        return json_error("无法识别当前用户组织 (org_id 缺失)", 403)
    if method != "GET":
        return json_error(f"不支持的方法: {method}", 405)

    user_id = current_user.get("user_id")
    store = Store()
    summary = store.get_user_usage_summary(org_id, user_id)
    summary["org_id"] = org_id
    summary["email"] = current_user.get("email") or ""
    return json_ok(summary)


@require_auth
def handle_org(method: str, path_tail: str, body: Optional[dict], query: dict,
               handler: Any = None, **kwargs) -> Optional[tuple[dict, int]]:
    """Org-scoped LLM config & key management (v9 + P2).

    See module docstring for the endpoint list. All routes are org-scoped to
    the authenticated user (current_user.org_id) and fail closed (403) when no
    org context is present. Plaintext keys are never returned or persisted
    outside the encrypted vault; ``org_id`` is passed explicitly (in addition
    to the request-scoped ContextVar) for defense in depth.
    """
    current_user = kwargs.get("current_user") or {}
    org_id = current_user.get("org_id")
    if org_id is None:
        return json_error("无法识别当前用户组织 (org_id 缺失)", 403)

    if path_tail == "llm-config":
        return _org_llm_config(org_id, method, body)
    if path_tail == "llm/key" or path_tail.startswith("llm/key/"):
        return _org_llm_key(org_id, method, body, query)
    if path_tail == "llm/agents" or path_tail.startswith("llm/agents/"):
        return _org_llm_agents(org_id, method, path_tail, body, query)
    return json_error(f"Unknown org sub-path: {path_tail}", 404)


def _org_llm_config(org_id: int, method: str,
                    body: dict | None) -> tuple[dict, int]:
    store = Store()
    if method == "GET":
        return json_ok(store.get_org_llm_config(org_id))
    if method == "PUT":
        provider = (body or {}).get("provider")
        model = (body or {}).get("model")
        # Accept explicit "system"/"default" sentinels as "unset" (NULL).
        if provider in (None, "", "system", "default"):
            provider = None
        if model in (None, "", "system", "default"):
            model = None
        cfg = store.set_org_llm_config(org_id, provider, model)
        return json_ok(cfg)
    return json_error(f"不支持的方法: {method}", 405)


def _mask_key(key: str) -> str:
    if not key:
        return ""
    return "••••" + key[-4:] if len(key) > 4 else "••••"


def _primary_key_name(provider: str) -> str:
    from yuleosh import secret_vault
    envs = secret_vault.PROVIDER_KEY_ENV.get(provider)
    return envs[0] if envs else provider.upper() + "_API_KEY"


def _org_llm_key(org_id: int, method: str, body: dict | None,
                 query: dict) -> tuple[dict, int]:
    """Org-global provider API key management (P2), vault-backed & masked."""
    from yuleosh import secret_vault

    if method == "GET":
        rows = secret_vault.list_provider_secrets(org_id=org_id)
        out = []
        for s in rows:
            provider = str(s.get("provider", ""))
            if provider.startswith("agent:"):
                continue
            key_name = s.get("key_name")
            val = secret_vault.get_provider_secret(provider, key_name, org_id=org_id)
            out.append({
                "provider": provider,
                "key_name": key_name,
                "api_key_source": "vault",
                "api_key_masked": _mask_key(val),
                "org_id": org_id,
            })
        return json_ok({"keys": out})

    if method in ("PUT", "POST"):
        data = body or {}
        provider = data.get("provider")
        raw_key = data.get("api_key") or data.get("key")
        if not provider or provider not in secret_vault.PROVIDER_KEY_ENV:
            return json_error(f"不支持的 provider: {provider}", 400)
        if not isinstance(raw_key, str) or not raw_key.strip():
            return json_error("api_key 不能为空", 400)
        if not secret_vault.vault_available():
            return json_error(
                "密钥保险库不可用：请设置 YULEOSH_JWT_SECRET 或 YULEOSH_MASTER_KEY 后重试",
                503,
            )
        key_name = _primary_key_name(provider)
        secret_vault.set_provider_secret(provider, key_name, raw_key.strip(),
                                         org_id=org_id)
        val = secret_vault.get_provider_secret(provider, key_name, org_id=org_id)
        return json_ok({
            "provider": provider, "key_name": key_name,
            "api_key_source": "vault", "api_key_masked": _mask_key(val),
            "org_id": org_id,
        })

    if method == "DELETE":
        provider = (query or {}).get("provider") or (body or {}).get("provider")
        if isinstance(provider, list):
            provider = provider[0] if provider else None
        if not provider:
            return json_error("缺少 provider 参数", 400)
        key_name = _primary_key_name(provider)
        secret_vault.delete_provider_secret_by_name(provider, key_name, org_id=org_id)
        return json_ok({"provider": provider, "org_id": org_id})

    return json_error(f"不支持的方法: {method}", 405)


def _org_agent_status(org_id: int, label: str) -> dict:
    from yuleosh import secret_vault
    from yuleosh.llm.client import AGENT_MODEL_ROUTES
    provider = AGENT_MODEL_ROUTES[label]["provider"]
    agent_key = secret_vault.resolve_agent_key(label, provider, org_id=org_id)
    if agent_key:
        return {
            "agent": label, "provider": provider, "api_key_set": True,
            "api_key_masked": _mask_key(agent_key), "api_key_source": "vault",
            "inherited": False, "org_id": org_id,
        }
    gkey = secret_vault.resolve_provider_api_key(provider, org_id=org_id)
    return {
        "agent": label, "provider": provider, "api_key_set": bool(gkey),
        "api_key_masked": _mask_key(gkey),
        "api_key_source": "vault" if gkey else "",
        "inherited": True, "org_id": org_id,
    }


def _org_llm_agents(org_id: int, method: str, path_tail: str,
                    body: dict | None, query: dict) -> tuple[dict, int]:
    """Org-scoped per-agent LLM key overrides (P1 + P2 org isolation)."""
    from urllib.parse import unquote

    from yuleosh import secret_vault
    from yuleosh.llm.client import AGENT_MODEL_ROUTES

    label = path_tail[len("llm/agents"):].lstrip("/")
    if label:
        label = unquote(label)
    if label and label not in AGENT_MODEL_ROUTES:
        return json_error(f"未知 agent: {label}", 400)

    if method == "GET":
        if label:
            return json_ok(_org_agent_status(org_id, label))
        agents = [_org_agent_status(org_id, l) for l in sorted(AGENT_MODEL_ROUTES)]
        return json_ok({"agents": agents})

    if method in ("PUT", "POST"):
        if not label:
            return json_error("缺少 agent 标签", 400)
        data = body or {}
        raw_key = data.get("api_key") or data.get("key")
        if not isinstance(raw_key, str) or not raw_key.strip():
            return json_error("api_key 不能为空", 400)
        if not secret_vault.vault_available():
            return json_error(
                "密钥保险库不可用：请设置 YULEOSH_JWT_SECRET 或 YULEOSH_MASTER_KEY 后重试",
                503,
            )
        provider = AGENT_MODEL_ROUTES[label]["provider"]
        secret_vault.set_agent_secret(label, provider, raw_key.strip(), org_id=org_id)
        return json_ok(_org_agent_status(org_id, label))

    if method == "DELETE":
        if not label:
            return json_error("缺少 agent 标签", 400)
        provider = (query or {}).get("provider")
        if isinstance(provider, list):
            provider = provider[0] if provider else None
        secret_vault.delete_agent_secret(label, provider, org_id=org_id)
        return json_ok({"agent": label, "org_id": org_id})

    return json_error(f"不支持的方法: {method}", 405)
