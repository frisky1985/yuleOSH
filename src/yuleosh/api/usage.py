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


def _org_mask_key(key: str) -> str:
    from yuleosh.llm.health import _mask_key

    return _mask_key(key)


def _org_key_info(provider: str, org_id: int) -> dict:
    """Org-scoped key metadata (never plaintext).

    ``inherited`` is True when the org has no own key (it resolves the shared
    global key, if any). Distinguishes own-vs-inherited via fallback=False.
    """
    from yuleosh import secret_vault

    key_name = secret_vault.provider_key_name(provider)
    own = secret_vault.get_provider_secret(
        provider, key_name, org_id=org_id, fallback=False
    )
    effective = secret_vault.get_provider_secret(
        provider, key_name, org_id=org_id, fallback=True
    )
    return {
        "provider": provider,
        "key_name": key_name,
        "api_key_set": bool(effective),
        "api_key_masked": _org_mask_key(effective or ""),
        "inherited": not bool(own),
    }


def _org_llm_key(method: str, body: dict | None, query: dict,
                 org_id: int) -> tuple[dict, int]:
    from yuleosh import secret_vault

    provider = str(
        (query or {}).get("provider")
        or (body or {}).get("provider")
        or "deepseek"
    )

    if method == "GET":
        return json_ok(_org_key_info(provider, org_id))

    if method == "PUT":
        key = ""
        if isinstance(body, dict):
            key = str(body.get("api_key") or "").strip()
        if not key:
            return json_error("api_key 不能为空", 400)
        key_name = secret_vault.provider_key_name(provider)
        try:
            secret_vault.set_provider_secret(provider, key_name, key, org_id=org_id)
        except Exception:  # vault down must reject the write, never fall back
            log.warning("Failed to set org llm key (org=%s provider=%s)",
                        org_id, provider, exc_info=True)
            return json_error("密钥保存失败（保险库不可用）", 503)
        return json_ok(_org_key_info(provider, org_id))

    if method == "DELETE":
        key_name = secret_vault.provider_key_name(provider)
        try:
            secret_vault.delete_provider_secret_by_name(
                provider, key_name, org_id=org_id
            )
        except Exception:  # best-effort; surface failure to caller
            log.warning("Failed to delete org llm key (org=%s provider=%s)",
                        org_id, provider, exc_info=True)
            return json_error("密钥删除失败（保险库不可用）", 503)
        return json_ok(_org_key_info(provider, org_id))

    return json_error(f"不支持的方法: {method}", 405)


def _org_agent_key_info(label: str, org_id: int) -> dict:
    from yuleosh import secret_vault
    from yuleosh.llm.client import AGENT_MODEL_ROUTES

    route = AGENT_MODEL_ROUTES.get(label, {})
    own = secret_vault.get_agent_key(label, org_id=org_id) or ""
    return {
        "label": label,
        "provider": route.get("provider", ""),
        "model": route.get("model", ""),
        "task_type": route.get("task_type", ""),
        "risk_level": route.get("risk_level", ""),
        "api_key_set": bool(own),
        "api_key_masked": _org_mask_key(own),
        "inherited": not bool(own),
    }


def _org_llm_agents(method: str, label: str, body: dict | None,
                    org_id: int) -> tuple[dict, int]:
    from yuleosh import secret_vault
    from yuleosh.llm.client import AGENT_MODEL_ROUTES

    if not label:
        if method == "GET":
            agents = [_org_agent_key_info(lbl, org_id) for lbl in AGENT_MODEL_ROUTES]
            return json_ok({"agents": agents})
        return json_error("Method not allowed", 405)
    if label not in AGENT_MODEL_ROUTES:
        return json_error(f"未知 agent: {label}", 404)
    if method in ("PUT", "POST"):
        key = ""
        if isinstance(body, dict):
            key = str(body.get("api_key") or "").strip()
        if not key:
            return json_error("api_key 不能为空", 400)
        try:
            secret_vault.set_agent_key(label, key, org_id=org_id)
        except Exception:  # vault down must reject the write, never fall back
            log.warning("Failed to set org agent key (org=%s agent=%s)",
                        org_id, label, exc_info=True)
            return json_error("密钥保存失败（保险库不可用）", 503)
        return json_ok({"agent": _org_agent_key_info(label, org_id)})
    if method == "DELETE":
        try:
            secret_vault.delete_agent_key(label, org_id=org_id)
        except Exception:  # best-effort; surface failure to caller
            log.warning("Failed to delete org agent key (org=%s agent=%s)",
                        org_id, label, exc_info=True)
            return json_error("密钥删除失败（保险库不可用）", 503)
        return json_ok({"agent": _org_agent_key_info(label, org_id)})
    return json_error("Method not allowed", 405)


@require_auth
def handle_org(method: str, path_tail: str, body: dict | None, query: dict,
               handler: Any = None, **kwargs) -> tuple[dict, int] | None:
    """Org-scoped LLM config & key management (P2 multi-tenant).

    Sub-paths:
        llm-config   — GET/PUT org's pinned LLM provider/model
        llm/key      — GET/PUT/DELETE org's provider API key
        llm/agents   — GET list / PUT|DELETE {label} per-agent keys
        llm/audit    — GET org-scoped key-change audit log

    All routes fail closed (403) when no org context is present. Key writes
    are rejected (503) when the vault is unavailable — never silently dropped
    or written in plaintext.
    """
    current_user = kwargs.get("current_user") or {}
    org_id = current_user.get("org_id")
    if org_id is None:
        return json_error("无法识别当前用户组织 (org_id 缺失)", 403)

    parts = (path_tail or "").strip("/").split("/")

    if parts == ["llm-config"]:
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

    if parts and parts[0] == "llm":
        rest = parts[1:]
        if rest == ["key"]:
            return _org_llm_key(method, body, query, org_id)
        if rest and rest[0] == "agents":
            label = "/".join(rest[1:])
            return _org_llm_agents(method, label, body, org_id)
        if rest == ["audit"]:
            if method == "GET":
                return json_ok(
                    {"audit": Store().list_provider_secret_audit(org_id=org_id)}
                )
            return json_error(f"不支持的方法: {method}", 405)

    return json_error(f"Unknown org sub-path: {path_tail}", 404)
