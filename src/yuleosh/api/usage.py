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


def _provider_key_name(provider: str) -> str:
    """Vault key_name for a provider (its first env alias)."""
    from yuleosh import secret_vault

    env_names = secret_vault.PROVIDER_KEY_ENV.get(provider)
    if not env_names:
        raise ValueError(f"provider {provider!r} is not supported")
    return env_names[0]


def _org_llm_config(method: str, body: dict | None, org_id: int) -> tuple[dict, int]:
    """GET/PUT /api/v1/org/llm-config — org-pinned LLM provider/model."""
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


def _org_llm_key(method: str, body: dict | None, query: dict,
                 org_id: int) -> tuple[dict, int]:
    """GET/PUT/DELETE /api/v1/org/llm/key — org-scoped provider key."""
    from yuleosh import secret_vault

    if method == "GET":
        keys = [
            {
                "provider": r.get("provider"),
                "key_name": r.get("key_name"),
                "created_at": r.get("created_at"),
                "updated_at": r.get("updated_at"),
                "last_used_at": r.get("last_used_at"),
            }
            for r in secret_vault.list_provider_secrets(org_id=org_id)
            if not str(r.get("provider") or "").startswith(
                secret_vault.AGENT_PROVIDER_PREFIX
            )
        ]
        return json_ok({"keys": keys})

    provider = str(
        (body or {}).get("provider") or (query or {}).get("provider") or ""
    ).strip().lower()
    if not provider:
        return json_error("provider 不能为空", 400)

    if method == "PUT":
        api_key = (body or {}).get("api_key")
        if not isinstance(api_key, str) or not api_key.strip():
            return json_error("api_key 不能为空", 400)
        try:
            secret_vault.set_provider_secret(
                provider, _provider_key_name(provider), api_key.strip(), org_id=org_id
            )
        except (RuntimeError, ValueError) as e:
            return json_error(str(e), 400)
        return json_ok({"provider": provider, "api_key_set": True})

    if method == "DELETE":
        secret_vault.delete_provider_secret_by_name(
            provider, _provider_key_name(provider), org_id=org_id
        )
        return json_ok({"provider": provider, "api_key_set": False})

    return json_error(f"不支持的方法: {method}", 405)


def _org_llm_agents(method: str, label: str | None, body: dict | None,
                    org_id: int) -> tuple[dict, int]:
    """GET /api/v1/org/llm/agents and PUT|DELETE .../agents/{label}."""
    from yuleosh import secret_vault
    from yuleosh.llm.client import AGENT_MODEL_ROUTES

    if label is None:
        if method != "GET":
            return json_error(f"不支持的方法: {method}", 405)
        agents = []
        for name, route in AGENT_MODEL_ROUTES.items():
            provider = str(route.get("provider") or "deepseek")
            own = secret_vault.get_agent_key(name, provider, org_id=org_id)
            agents.append({
                "label": name,
                "provider": provider,
                "model": str(route.get("model") or ""),
                "risk_level": str(route.get("risk_level") or ""),
                "api_key_set": bool(own),
                "inherited": not own,
            })
        return json_ok({"agents": agents})

    route = AGENT_MODEL_ROUTES.get(label)
    if route is None:
        return json_error(f"未知 agent: {label}", 404)
    provider = str((body or {}).get("provider") or route.get("provider") or "deepseek")

    if method == "PUT":
        api_key = (body or {}).get("api_key")
        if not isinstance(api_key, str) or not api_key.strip():
            return json_error("api_key 不能为空", 400)
        try:
            secret_vault.set_agent_key(label, provider, api_key.strip(), org_id=org_id)
        except (RuntimeError, ValueError) as e:
            return json_error(str(e), 400)
        return json_ok({"label": label, "provider": provider, "api_key_set": True})

    if method == "DELETE":
        secret_vault.delete_agent_key(label, provider, org_id=org_id)
        return json_ok({"label": label, "provider": provider, "api_key_set": False})

    return json_error(f"不支持的方法: {method}", 405)


def _org_llm_audit(method: str, query: dict, org_id: int) -> tuple[dict, int]:
    """GET /api/v1/org/llm/audit — recent key changes for this org."""
    if method != "GET":
        return json_error(f"不支持的方法: {method}", 405)
    try:
        limit = int((query or {}).get("limit") or 50)
    except (TypeError, ValueError):
        limit = 50
    rows = Store().list_provider_secret_audit(org_id=org_id, limit=limit)
    return json_ok({"audit": rows})


@require_auth
def handle_org(method: str, path_tail: str, body: Optional[dict], query: dict,
               handler: Any = None, **kwargs) -> Optional[tuple[dict, int]]:
    """Org-scoped endpoints: llm-config + per-org LLM keys / agent overrides."""
    current_user = kwargs.get("current_user") or {}
    org_id = current_user.get("org_id")
    if org_id is None:
        return json_error("无法识别当前用户组织 (org_id 缺失)", 403)

    tail = (path_tail or "").strip("/")

    if tail == "llm-config":
        return _org_llm_config(method, body, org_id)
    if tail == "llm/key":
        return _org_llm_key(method, body, query, org_id)
    if tail == "llm/audit":
        return _org_llm_audit(method, query, org_id)
    if tail == "llm/agents":
        return _org_llm_agents(method, None, body, org_id)
    if tail.startswith("llm/agents/"):
        return _org_llm_agents(method, tail[len("llm/agents/"):], body, org_id)

    return json_error(f"Unknown org sub-path: {path_tail}", 404)
