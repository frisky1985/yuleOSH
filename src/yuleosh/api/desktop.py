# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Desktop workspace API — local project management, requirements import,
pipeline triggering with on-disk artifact folders, and cloud sync.

All endpoints live under ``/api/v1/desktop/*`` and are intended for the
yuleOSH Desktop app (local, auth-disabled mode). They operate on the local
filesystem workspace managed by :mod:`yuleosh.desktop.workspace`.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs

from yuleosh.desktop import project_mgmt, templates, workspace

from yuleosh.api.desktop_common import (
    _LLM_KEY_ENVS,
    _artifact_sha256,
    _iter_project_files,
    _json,
    _load_reviews,
    _review_section,
    _save_reviews,
)
from yuleosh.api.desktop_domains.baselines import _dispatch_baselines
from yuleosh.api.desktop_domains.change_requests import _dispatch_change_requests
from yuleosh.api.desktop_domains.compliance import _dispatch_compliance
from yuleosh.api.desktop_domains.evidence_chain import _dispatch_evidence_chain
from yuleosh.api.desktop_domains.issues import _dispatch_issues
from yuleosh.api.desktop_domains.milestones import _dispatch_milestones
from yuleosh.api.desktop_domains.qa import _dispatch_qa
from yuleosh.api.desktop_domains.quality_gates import _dispatch_quality_gates
from yuleosh.api.desktop_domains.risks import _dispatch_risks
from yuleosh.api.desktop_domains.signoffs import _dispatch_signoffs
from yuleosh.api.desktop_domains.templates import _dispatch_templates
from yuleosh.api.desktop_domains.traceability import _dispatch_traceability
from yuleosh.api.desktop_domains.projects import (
    _collect_real_artifacts,
    _dispatch_projects,
    _ensure_artifact_baseline,
    classify_artifact,
)

log = logging.getLogger("api.desktop")

# Project dir that pipeline writes into. For the desktop we point it at the
# project's own directory so generated code/tests land inside the artifact
# folders. The existing pipeline runner accepts a project_dir argument.


# ── LLM settings (desktop-local, no account required) ─────────────────────
#
# The desktop app runs the backend with auth disabled, so the org-scoped
# LLM config endpoints are unavailable. Persist the user's model config in
# the desktop workspace and mirror it into the process environment, which
# is what yuleosh.llm resolves at call time.

LLM_PROVIDERS: tuple = ("deepseek", "openai", "anthropic", "mock")

# Provider → default API base URL (mirrors yuleosh.llm.providers.*).
_LLM_DEFAULT_BASE_URLS: dict[str, str] = {
    "deepseek": "https://api.deepseek.com",
    "openai": "https://api.openai.com",
    "anthropic": "https://api.anthropic.com",
}

# Provider → env vars consumed by the LLM provider implementations.
_ALL_KEY_ENVS = ("LLM_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")


def _vault_key_name(provider: str) -> str:
    """Primary vault key_name for a provider (whitelisted in secret_vault)."""
    envs = _LLM_KEY_ENVS.get(provider, ())
    return envs[0] if envs else "LLM_API_KEY"


def _resolve_llm_key(provider: str) -> tuple[str, str]:
    """Resolve the active LLM key for a provider → (plaintext, source).

    ``source`` ∈ {'env', 'vault', ''}. Env first (operator override, existing
    contract), then the encrypted vault (UI-configured). The plaintext is
    returned only for in-memory use (masking / connection test); callers must
    never persist or echo it.
    """
    for env in _LLM_KEY_ENVS.get(provider, ()):
        v = os.environ.get(env)
        if v:
            return v, "env"
    from yuleosh import secret_vault

    key = secret_vault.resolve_provider_api_key(provider)
    if key:
        return key, "vault"
    return "", ""


def _llm_key_configured(provider: str) -> bool:
    return bool(_resolve_llm_key(provider)[0])


def _migrate_plaintext_key(settings: dict, cfg: dict) -> None:
    """Move a legacy plaintext ``llm.api_key`` from settings.json into the vault.

    Idempotent and best-effort: once migrated, settings.json holds no plaintext
    key. If the vault is unavailable the plaintext is left untouched so the
    user's key is never destroyed (providers keep reading it via env fallback).
    """
    plaintext = str(cfg.get("api_key") or "")
    if not plaintext:
        return
    from yuleosh import secret_vault

    if not secret_vault.vault_available():
        return
    provider = str(cfg.get("provider") or "deepseek")
    key_name = _vault_key_name(provider)
    try:
        secret_vault.set_provider_secret(provider, key_name, plaintext)
    except Exception:  # never destroy the user's key on failure
        log.warning("Failed to migrate LLM key into vault; keeping plaintext", exc_info=True)
        return
    cfg["api_key"] = ""
    cfg["key_name"] = key_name
    settings["llm"] = cfg
    try:
        _write_settings(settings)
        log.info("Migrated legacy plaintext LLM key into the vault (provider=%s)", provider)
    except OSError:
        log.warning("Failed to persist migrated LLM settings", exc_info=True)


def _read_settings_migrated() -> dict:
    """Read settings, migrating any legacy plaintext key to the vault first."""
    settings = _read_settings()
    cfg = settings.get("llm")
    if isinstance(cfg, dict):
        _migrate_plaintext_key(settings, cfg)
    return settings


def _ensure_local_master_key() -> None:
    """Ensure a vault master key exists in local/desktop/auth-disabled mode.

    The vault derives its master key solely from ``YULEOSH_MASTER_KEY`` /
    ``YULEOSH_JWT_SECRET`` (env-only by contract — see
    ``test_vault_available_depends_on_secret``). Desktop runs auth-disabled
    with neither set, so the vault would be unavailable and UI keys couldn't be
    stored. Reuse the dev default ``auth_extended`` already resolves — but only
    in local modes. Production (auth enabled) must set its own secret; we never
    invent one there.
    """
    if os.environ.get("YULEOSH_MASTER_KEY") or os.environ.get("YULEOSH_JWT_SECRET"):
        return
    local = (
        os.environ.get("YULEOSH_AUTH_DISABLED") == "1"
        or os.environ.get("YULEOSH_DESKTOP_MODE") == "1"
    )
    if not local:
        return
    try:
        from yuleosh.ui import auth_extended

        os.environ["YULEOSH_JWT_SECRET"] = auth_extended.JWT_SECRET
    except Exception:  # best-effort; vault stays unavailable
        log.debug("Could not bootstrap local vault master key", exc_info=True)


def _settings_path() -> Path:
    return workspace.workspace_root() / "settings.json"


def _read_settings() -> dict:
    path = _settings_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        log.warning("Failed to read desktop settings from %s", path)
        return {}
    return data if isinstance(data, dict) else {}


def _write_settings(settings: dict) -> None:
    path = _settings_path()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
    # Plaintext API keys are never persisted here (they live encrypted in the
    # vault); keep the file user-private as defense-in-depth for other config.
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _mask_key(key: str) -> str:
    if not key:
        return ""
    return "••••" + key[-4:] if len(key) > 4 else "••••"


def _apply_llm_env(cfg: dict, clear_key: bool = False) -> None:
    """Mirror the saved config into os.environ (read per-call by providers)."""
    provider = str(cfg.get("provider") or "")
    if provider:
        os.environ["YULEOSH_LLM_PROVIDER"] = provider

    model = str(cfg.get("model") or "")
    if model:
        os.environ["LLM_MODEL"] = model
    else:
        os.environ.pop("LLM_MODEL", None)

    base_url = str(cfg.get("base_url") or "")
    if base_url:
        os.environ["LLM_BASE_URL"] = base_url
    else:
        os.environ.pop("LLM_BASE_URL", None)

    # Keys are intentionally NOT mirrored into the process environment:
    # UI-configured keys live encrypted in the vault and are resolved per-call
    # by the providers; operators may still set *_API_KEY env vars (env-first
    # contract preserved). clear_key removes env keys we previously managed.
    if clear_key:
        for env in _ALL_KEY_ENVS:
            os.environ.pop(env, None)


def _bootstrap_llm_settings() -> None:
    """Apply persisted settings on startup (desktop mode only)."""
    if os.environ.get("YULEOSH_DESKTOP_MODE") != "1":
        return
    cfg = _read_settings_migrated().get("llm")
    if isinstance(cfg, dict) and cfg:
        _apply_llm_env(cfg)


# The router imports this module lazily on the first /api/v1/desktop/* call,
# which happens on desktop app startup — early enough for subsequent runs.
# Master-key bootstrap must run before settings are applied (vault migration).
_ensure_local_master_key()
_bootstrap_llm_settings()


def _llm_stats() -> dict:
    """Connection-test counters persisted alongside the settings."""
    saved = _read_settings().get("llm_stats")
    stats = saved if isinstance(saved, dict) else {}
    return {
        "success": int(stats.get("success") or 0),
        "failure": int(stats.get("failure") or 0),
        "last_tested_at": str(stats.get("last_tested_at") or ""),
        "last_latency_ms": stats.get("last_latency_ms"),
        "last_ok": bool(stats.get("last_ok")),
        "last_error": str(stats.get("last_error") or ""),
    }


def _record_llm_test(ok: bool, latency_ms: int, error: str = "") -> dict:
    settings = _read_settings()
    stats = _llm_stats()
    stats["success"] += 0 if not ok else 1
    stats["failure"] += 1 if not ok else 0
    stats["last_tested_at"] = datetime.now().isoformat(timespec="seconds")
    stats["last_latency_ms"] = latency_ms
    stats["last_ok"] = bool(ok)
    stats["last_error"] = "" if ok else error
    settings["llm_stats"] = stats
    try:
        _write_settings(settings)
    except OSError:
        log.warning("Failed to persist LLM test stats", exc_info=True)
    return stats


def _effective_llm_config(cfg: dict) -> dict:
    """Resolve what the pipeline will actually use right now."""
    from yuleosh.llm.client import PROVIDER_DEFAULT_MODELS

    provider = str(cfg.get("provider") or os.environ.get("YULEOSH_LLM_PROVIDER") or "deepseek")
    default_model = PROVIDER_DEFAULT_MODELS.get(provider, "")
    model = str(cfg.get("model") or os.environ.get("LLM_MODEL") or "")
    base_url = str(cfg.get("base_url") or os.environ.get("LLM_BASE_URL") or "")
    _key, key_source = _resolve_llm_key(provider)
    return {
        "provider": provider,
        "model": model or default_model,
        "model_is_default": not model,
        "base_url": base_url or _LLM_DEFAULT_BASE_URLS.get(provider, ""),
        "base_url_is_default": not base_url,
        "api_key_set": provider == "mock" or bool(key_source),
        "api_key_source": key_source,
    }


def _llm_settings_response() -> dict:
    from yuleosh.llm.client import PROVIDER_DEFAULT_MODELS

    saved = _read_settings_migrated().get("llm")
    cfg = saved if isinstance(saved, dict) else {}
    provider = str(cfg.get("provider") or os.environ.get("YULEOSH_LLM_PROVIDER") or "deepseek")
    resolved_key, key_source = _resolve_llm_key(provider)
    model = str(cfg.get("model") or os.environ.get("LLM_MODEL") or "")
    base_url = str(cfg.get("base_url") or os.environ.get("LLM_BASE_URL") or "")
    key_configured = provider != "mock" and bool(key_source)

    return {
        "ok": True,
        "provider": provider,
        "model": model,
        "base_url": base_url,
        "default_model": PROVIDER_DEFAULT_MODELS.get(provider, ""),
        "default_models": PROVIDER_DEFAULT_MODELS,
        "providers": list(LLM_PROVIDERS),
        "api_key_set": key_configured,
        "api_key_masked": _mask_key(resolved_key),
        "api_key_source": key_source,
        "effective": _effective_llm_config(cfg),
        "stats": _llm_stats(),
    }


def _update_llm_settings(body: Any) -> tuple:
    data = body if isinstance(body, dict) else {}

    provider = str(data.get("provider") or "deepseek").strip().lower()
    if provider not in LLM_PROVIDERS:
        return _json({
            "ok": False,
            "error": f"provider 必须是 {list(LLM_PROVIDERS)} 之一",
        }, 400)

    model = str(data.get("model") or "").strip()
    base_url = str(data.get("base_url") or "").strip()
    if base_url and not base_url.startswith(("http://", "https://")):
        return _json({"ok": False, "error": "base_url 必须以 http:// 或 https:// 开头"}, 400)

    # Read through the migration path so any legacy plaintext key is moved to
    # the vault first — otherwise re-saving here would re-persist plaintext.
    settings = _read_settings_migrated()
    saved = settings.get("llm")
    cfg = dict(saved) if isinstance(saved, dict) else {}
    cfg["provider"] = provider
    cfg["model"] = model
    cfg["base_url"] = base_url

    clear_key = bool(data.get("clear_api_key"))
    raw_key = data.get("api_key")
    key_name = _vault_key_name(provider)
    from yuleosh import secret_vault

    if clear_key:
        cfg.pop("api_key", None)
        cfg.pop("key_name", None)
        try:
            secret_vault.delete_provider_secret_by_name(provider, key_name)
        except Exception:  # best-effort; settings still cleared
            log.debug("Failed to delete LLM key from vault", exc_info=True)
    elif isinstance(raw_key, str) and raw_key.strip():
        new_key = raw_key.strip()
        # Persist the key encrypted in the vault; settings.json keeps only the
        # (non-secret) key_name reference. Plaintext is never written to disk.
        if not secret_vault.vault_available():
            return _json({
                "ok": False,
                "error": "密钥保险库不可用：请设置 YULEOSH_JWT_SECRET 或 YULEOSH_MASTER_KEY 后重试",
            }, 503)
        try:
            secret_vault.set_provider_secret(provider, key_name, new_key)
        except Exception as e:  # surface to user; never persist plaintext
            log.exception("Failed to store LLM key in vault")
            return _json({"ok": False, "error": f"保存 API Key 失败: {e}"}, 500)
        cfg.pop("api_key", None)
        cfg["key_name"] = key_name
    # else: no key change — keep the existing key_name reference (key stays in vault)

    settings["llm"] = cfg
    try:
        _write_settings(settings)
    except OSError as e:
        log.exception("Failed to persist LLM settings")
        return _json({"ok": False, "error": f"保存设置失败: {e}"}, 500)

    _apply_llm_env(cfg, clear_key=clear_key)
    log.info("Desktop LLM settings updated: provider=%s model=%s", provider, model or "(default)")
    return _json(_llm_settings_response(), 200)


# ── P1: per-agent LLM key overrides (sparse coverage) ─────────────────────
#
# Each agent may optionally have its own API key, encrypted in the vault under
# the ``agent:<label>`` namespace. When set it wins for that agent's calls
# (agent → global env → global vault); otherwise the agent inherits the global
# key. settings.json is never touched and plaintext is never returned.

def _agent_provider(label: str) -> str:
    """Provider an agent routes to — determines its per-agent key_name."""
    from yuleosh.llm.client import AGENT_MODEL_ROUTES
    route = AGENT_MODEL_ROUTES.get(label)
    return str(route["provider"]) if route else "deepseek"


def _agent_key_status(label: str) -> dict:
    """Masked, never-plaintext status of one agent's LLM key.

    An agent vault override reports ``api_key_source='vault'`` and
    ``inherited=False``; otherwise the agent inherits the global key
    (source 'env'/'vault'/''), so the UI can show '继承全局'.
    """
    from yuleosh import secret_vault
    provider = _agent_provider(label)
    agent_key = secret_vault.resolve_agent_key(label, provider)
    if agent_key:
        return {
            "agent": label,
            "provider": provider,
            "api_key_set": True,
            "api_key_masked": _mask_key(agent_key),
            "api_key_source": "vault",
            "inherited": False,
        }
    gkey, gsource = _resolve_llm_key(provider)
    return {
        "agent": label,
        "provider": provider,
        "api_key_set": bool(gkey),
        "api_key_masked": _mask_key(gkey),
        "api_key_source": gsource,
        "inherited": True,
    }


def _list_agent_keys() -> dict:
    from yuleosh.llm.client import AGENT_MODEL_ROUTES
    agents = [_agent_key_status(label) for label in sorted(AGENT_MODEL_ROUTES)]
    return {"ok": True, "agents": agents}


def _dispatch_llm_agents(method: str, label: str, body: Any) -> tuple:
    from urllib.parse import unquote

    from yuleosh.llm.client import AGENT_MODEL_ROUTES
    # Non-ASCII agent labels (小克 / 小明 / …) arrive percent-encoded in the
    # URL path; decode once here so they match AGENT_MODEL_ROUTES. ASCII and
    # already-decoded labels pass through unquote unchanged.
    if label:
        label = unquote(label)
    if label and label not in AGENT_MODEL_ROUTES:
        return _json({"ok": False, "error": f"未知 agent: {label}"}, 400)
    if method == "GET":
        if label:
            return _json(_agent_key_status(label), 200)
        return _json(_list_agent_keys(), 200)
    if method in ("PUT", "POST"):
        if not label:
            return _json({"ok": False, "error": "缺少 agent 标签"}, 400)
        return _update_agent_key(label, body)
    if method == "DELETE":
        if not label:
            return _json({"ok": False, "error": "缺少 agent 标签"}, 400)
        return _delete_agent_key(label)
    return _json({"ok": False, "error": "Method not allowed"}, 405)


def _update_agent_key(label: str, body: Any) -> tuple:
    data = body if isinstance(body, dict) else {}
    raw_key = data.get("api_key")
    if not isinstance(raw_key, str) or not raw_key.strip():
        return _json({"ok": False, "error": "api_key 不能为空"}, 400)
    new_key = raw_key.strip()
    provider = _agent_provider(label)
    if provider not in LLM_PROVIDERS:
        return _json(
            {"ok": False, "error": f"agent {label} 的 provider {provider} 不受支持"}, 400
        )
    from yuleosh import secret_vault
    if not secret_vault.vault_available():
        return _json({
            "ok": False,
            "error": "密钥保险库不可用：请设置 YULEOSH_JWT_SECRET 或 YULEOSH_MASTER_KEY 后重试",
        }, 503)
    try:
        secret_vault.set_agent_secret(label, provider, new_key)
    except Exception as e:  # surface to user; never persist plaintext
        log.exception("Failed to store agent LLM key in vault")
        return _json({"ok": False, "error": f"保存 agent API Key 失败: {e}"}, 500)
    log.info("Desktop agent LLM key updated: agent=%s provider=%s", label, provider)
    return _json(_agent_key_status(label), 200)


def _delete_agent_key(label: str) -> tuple:
    provider = _agent_provider(label)
    from yuleosh import secret_vault
    try:
        secret_vault.delete_agent_secret(label, provider)
    except Exception:  # best-effort; idempotent
        log.debug("Failed to delete agent LLM key from vault", exc_info=True)
    log.info("Desktop agent LLM key deleted: agent=%s provider=%s", label, provider)
    return _json(_agent_key_status(label), 200)


# ── LLM connection test ───────────────────────────────────────────────────
#
# The test mirrors the real provider protocols with a 1-token request, so a
# green result means the endpoint, key and model name are all usable. Stats
# are persisted so the settings dialog can show recent test history.

def _llm_endpoint(base_url: str, path: str) -> str:
    base = (base_url or "").rstrip("/")
    # Accept both root URLs and endpoints already ending in /v1.
    if base.endswith("/v1"):
        return f"{base}{path}"
    return f"{base}/v1{path}"


def _http_error_hint(code: int, body_text: str) -> str:
    if code == 401:
        return "认证失败（401）：API Key 无效或已过期"
    if code == 403:
        return "无权限（403）：该 Key 不被允许访问此模型"
    if code == 404:
        return "端点或模型不存在（404）：请检查 Base URL 与模型名"
    if code == 429:
        return "请求被限流（429）：请稍后重试或检查配额"
    if code >= 500:
        return f"服务端错误（{code}）：服务商暂时不可用"
    snippet = " ".join((body_text or "").split())[:160]
    return f"请求失败（{code}）{snippet}".strip()


def _llm_test_request(provider: str, model: str, base_url: str, api_key: str,
                      timeout: float = 12.0) -> tuple:
    """Call the provider with a minimal prompt → (ok, reply, error)."""
    if provider == "mock":
        return True, "mock provider 无需网络请求，配置有效", ""

    if provider == "anthropic":
        url = _llm_endpoint(base_url, "/messages")
        payload = {
            "model": model,
            "max_tokens": 1,
            "messages": [{"role": "user", "content": "ping"}],
        }
        headers = {
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        }
    else:
        url = _llm_endpoint(base_url, "/chat/completions")
        payload = {
            "model": model,
            "max_tokens": 1,
            "stream": False,
            "messages": [{"role": "user", "content": "ping"}],
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }

    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        body_text = ""
        try:
            body_text = e.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - best-effort error body
            pass
        return False, "", _http_error_hint(e.code, body_text)
    except urllib.error.URLError as e:
        return False, "", f"无法连接 {url}：{e.reason}"
    except TimeoutError:
        return False, "", f"连接 {url} 超时（>{timeout:.0f}s）"
    except (OSError, ValueError) as e:
        return False, "", f"请求 {url} 失败：{e}"

    if provider == "anthropic":
        blocks = data.get("content") if isinstance(data, dict) else None
        reply = ""
        if isinstance(blocks, list):
            reply = "".join(
                str(b.get("text") or "") for b in blocks if isinstance(b, dict)
            )
    else:
        choices = data.get("choices") if isinstance(data, dict) else None
        reply = ""
        if isinstance(choices, list) and choices:
            message = choices[0].get("message") if isinstance(choices[0], dict) else None
            reply = str((message or {}).get("content") or "")
    return True, (reply or "").strip(), ""


def _test_llm_settings(body: Any) -> tuple:
    """Test the config currently in the form (falls back to saved values)."""
    from yuleosh.llm.client import PROVIDER_DEFAULT_MODELS

    data = body if isinstance(body, dict) else {}
    saved = _read_settings_migrated().get("llm")
    cfg = saved if isinstance(saved, dict) else {}

    provider = str(
        data.get("provider") or cfg.get("provider")
        or os.environ.get("YULEOSH_LLM_PROVIDER") or "deepseek"
    ).strip().lower()
    if provider not in LLM_PROVIDERS:
        return _json({
            "ok": False,
            "error": f"provider 必须是 {list(LLM_PROVIDERS)} 之一",
        }, 400)

    model = str(data.get("model") or cfg.get("model") or os.environ.get("LLM_MODEL") or "").strip()
    model = model or PROVIDER_DEFAULT_MODELS.get(provider, "")
    base_url = str(
        data.get("base_url") or cfg.get("base_url") or os.environ.get("LLM_BASE_URL") or ""
    ).strip()
    if base_url and not base_url.startswith(("http://", "https://")):
        return _json({"ok": False, "error": "base_url 必须以 http:// 或 https:// 开头"}, 400)
    base_url = base_url or _LLM_DEFAULT_BASE_URLS.get(provider, "")

    submitted_key = data.get("api_key")
    if isinstance(submitted_key, str) and submitted_key.strip():
        api_key = submitted_key.strip()
    else:
        api_key, _src = _resolve_llm_key(provider)

    path = "/messages" if provider == "anthropic" else "/chat/completions"
    endpoint = base_url if provider == "mock" else _llm_endpoint(base_url, path)

    if provider != "mock" and not api_key:
        stats = _llm_stats()
        return _json({
            "ok": False,
            "error": "请先填写 API Key，或先在服务商处获取 Key 后再测试",
            "provider": provider,
            "model": model,
            "endpoint": endpoint,
            "stats": stats,
        }, 400)

    started = time.monotonic()
    ok, reply, error = _llm_test_request(provider, model, base_url, api_key)
    latency_ms = int((time.monotonic() - started) * 1000)
    stats = _record_llm_test(ok, latency_ms, error)
    log.info(
        "Desktop LLM test: provider=%s model=%s ok=%s latency=%dms",
        provider, model, ok, latency_ms,
    )
    return _json({
        "ok": ok,
        "provider": provider,
        "model": model,
        "endpoint": endpoint,
        "latency_ms": latency_ms,
        "reply": reply,
        "error": error,
        "tested_at": stats["last_tested_at"],
        "stats": stats,
    }, 200)


def handle_desktop(method: str, path_tail: str, body: Any, query: dict,
                   handler=None) -> tuple:
    """Dispatcher for /api/v1/desktop/* routes.

    path_tail examples:
      projects                 → list (GET) / create (POST)
      projects/{id}            → get (GET) / delete (DELETE)
      projects/{id}/requirements → get (GET) / import (POST)
      projects/{id}/pipeline/run  → run pipeline (POST)
      projects/{id}/pipeline/runs → list runs (GET)
      projects/{id}/artifacts    → artifact tree (GET)
      projects/{id}/artifacts/*  → read artifact file (GET)
      projects/{id}/sync         → sync to cloud (POST)
      settings/llm             → LLM config (GET) / update (PUT)
    """
    parts = (path_tail or "").strip("/").split("/")
    resource = parts[0] if parts else ""

    if resource == "projects":
        return _dispatch_projects(method, parts[1:], body, query, handler=handler)
    if resource == "project-templates":
        if method == "GET":
            return _json({"ok": True, "templates": templates.list_project_templates()})
        return _json({"ok": False, "error": "Method not allowed"}, 405)
    if resource == "settings":
        sub = parts[1] if len(parts) > 1 else ""
        if sub == "llm":
            action = parts[2] if len(parts) > 2 else ""
            if action == "test":
                if method in ("POST", "PUT"):
                    return _test_llm_settings(body)
                return _json({"ok": False, "error": "Method not allowed"}, 405)
            if action == "agents":
                label = parts[3] if len(parts) > 3 else ""
                return _dispatch_llm_agents(method, label, body)
            if action:
                return _json({"ok": False, "error": f"Unknown llm action: {action}"}, 404)
            if method == "GET":
                return _json(_llm_settings_response(), 200)
            if method in ("PUT", "POST"):
                return _update_llm_settings(body)
            return _json({"ok": False, "error": "Method not allowed"}, 405)
        return _json({"ok": False, "error": f"Unknown settings resource: {sub}"}, 404)
    if resource == "openapi.json":
        if method == "GET":
            from yuleosh.api.openapi import build_openapi_spec
            return _json(build_openapi_spec(), 200)
        return _json({"ok": False, "error": "Method not allowed"}, 405)
    return _json({"ok": False, "error": f"Unknown desktop resource: {resource}"}, 404)


# ── Review handlers (evidence/review.json) ──────────────────────────────────

import secrets as _secrets

_REVIEW_STATUS = {"approved", "rejected", "needs_revision"}


# ── Approval role gate + electronic signature ─────────────────────────────
#
# 评审「通过 / 退回 / 需修改」是对产物的审批决策，必须具备两项属性：
#   1. 角色门禁：只有 review.approve / review.reject 权限的角色可签批
#      （RBAC 单一事实来源 rbac/model.py，admin / reviewer / quality_manager）；
#   2. 电子签名：记录签批人、角色、时间与被签批产物的 SHA-256。产物在签批后
#      被改动时，签名即失效（与 evidence/signoff.py 的「先签后改」判定一致）。

# 决策 → RBAC 动作。needs_revision 同为评审结论，按 approve 档校验。
_REVIEW_DECISION_ACTION = {
    "approved": "approve",
    "rejected": "reject",
    "needs_revision": "approve",
}


def _desktop_user(handler) -> Optional[dict]:
    """Resolve the acting user for desktop governance actions.

    - 无 HTTP handler（进程内调用 / 测试）→ 本地管理员：调用方是受信宿主进程。
    - 本地免登录模式（桌面端默认）→ local-dev 管理员。
    - 启用认证 → 必须提供可校验的 Bearer/cookie 身份，否则返回 None（fail closed）。
    """
    if handler is None:
        from yuleosh.api.middleware import _resolve_local_dev_user
        return _resolve_local_dev_user()

    from yuleosh.ui.auth import AUTH_ENABLED
    if not AUTH_ENABLED:
        from yuleosh.api.middleware import _resolve_local_dev_user
        return _resolve_local_dev_user()

    from yuleosh.api.middleware import _extract_token
    from yuleosh.ui.auth_extended import verify_token

    token = _extract_token(getattr(handler, "headers", {}) or {})
    return verify_token(token) if token else None


def _authorize_review_action(user: Optional[dict], action: str,
                             what: str) -> Optional[tuple]:
    """Return an error response when ``user`` may not ``action`` on reviews."""
    if not user:
        return _json({
            "ok": False,
            "error": f"需要登录身份才能{what}（操作必须可归责到具体责任人）",
        }, 401)

    from yuleosh.rbac.model import check_role

    if not check_role(user, "review", action):
        role = str(user.get("role") or "unknown")
        return _json({
            "ok": False,
            "error": f"当前角色 {role} 无{what}权限（需要 admin / reviewer / quality_manager）",
            "role": role,
            "required_roles": ["admin", "reviewer", "quality_manager"],
        }, 403)
    return None


def _authorize_review_decision(user: Optional[dict], status: str) -> Optional[tuple]:
    """Return an error response when ``user`` may not record ``status``; else None."""
    action = _REVIEW_DECISION_ACTION.get(status, "approve")
    return _authorize_review_action(user, action, "评审签批")


def _review_actor(user: Optional[dict], fallback: str = "") -> str:
    if not user:
        return (fallback or "local").strip()
    return str(user.get("email") or user.get("user_id") or fallback or "local").strip()




def _review_signature(project_id: str, artifact: str, status: str,
                      comment: str, user: Optional[dict]) -> dict:
    """Build the signature fields persisted on a review decision.

    签名摘要覆盖决策内容与被签批产物的内容摘要，使「签的是哪一版」可验证。
    """
    proj_dir = workspace._project_dir(project_id)
    digest = _artifact_sha256(proj_dir / artifact)
    signed_at = datetime.now().isoformat()
    actor_id = str((user or {}).get("user_id") or "local")
    role = str((user or {}).get("role") or "admin")
    payload = {
        "artifact": artifact,
        "status": status,
        "comment": comment,
        "actor_id": actor_id,
        "role": role,
        "signed_at": signed_at,
        "artifact_sha256": digest,
    }
    signature = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return {
        "actor_id": actor_id,
        "role": role,
        "signed_at": signed_at,
        "artifact_sha256": digest,
        "signature": signature,
    }


def _add_review(project_id: str, body: Any, user: Optional[dict] = None) -> tuple:
    """Create a new review entry.

    body fields:
        artifact    str — 产物文件路径（如 code/src/main.c）
        status      str — approved | rejected | needs_revision
        comment     str — 批注（可选）
        author      str — 评审人（可选，默认 "local"）
        line_start  int — 行号范围（可选）
        line_end    int
    """
    data = body if isinstance(body, dict) else {}
    artifact = (data.get("artifact") or "").strip()
    status = (data.get("status") or "").strip().lower()
    comment = (data.get("comment") or "").strip()
    author = (data.get("author") or "local").strip()

    if not artifact:
        return _json({"ok": False, "error": "artifact is required"}, 400)
    if status not in _REVIEW_STATUS:
        return _json({"ok": False, "error": f"status must be one of {_REVIEW_STATUS}"}, 400)

    denied = _authorize_review_decision(user, status)
    if denied is not None:
        return denied

    # 防路径穿越：artifact 必须在已知产物目录下
    proj_dir = workspace._project_dir(project_id)
    target = (proj_dir / artifact).resolve()
    try:
        target.relative_to(proj_dir.resolve())
    except ValueError:
        return _json({"ok": False, "error": "artifact path escapes project dir"}, 400)

    entry = {
        "id": _secrets.token_hex(6),
        "artifact": artifact,
        "status": status,
        "comment": comment,
        # 签批人来自已校验的登录身份，客户端自报的 author 仅在无身份时兜底。
        "author": _review_actor(user, author),
        "created_at": datetime.now().isoformat(),
        "line_start": data.get("line_start"),
        "line_end": data.get("line_end"),
        **_review_signature(project_id, artifact, status, comment, user),
    }

    store = _load_reviews(project_id)
    store["reviews"][entry["id"]] = entry
    if entry["id"] not in store.get("index", []):
        store.setdefault("index", []).append(entry["id"])
    _save_reviews(project_id, store)

    return _json({"ok": True, "review": entry}, 201)


def _list_reviews(project_id: str, user: Optional[dict] = None) -> tuple:
    """List reviews plus the cross-artifact review coverage.

    Beyond the raw review entries this returns one row per artifact file so the
    review center can show *unreviewed* files too, which is what makes the
    coverage numbers trustworthy (reviews alone can't prove absence).
    """
    store = _load_reviews(project_id)
    reviews = list(store["reviews"].values())
    reviews.sort(key=lambda r: r.get("created_at", ""), reverse=True)

    # 按 artifact 分组的汇总（给前端侧栏用）
    by_artifact: dict[str, dict] = {}
    for r in reviews:
        art = r["artifact"]
        agg = by_artifact.setdefault(art, {"artifact": art, "approved": 0, "rejected": 0, "needs_revision": 0, "total": 0})
        agg[r["status"]] = agg.get(r["status"], 0) + 1
        agg["total"] += 1

    # 每个文件的最新一次评审（reviews 已按时间倒序）
    latest: dict[str, dict] = {}
    for r in reviews:
        latest.setdefault(r["artifact"], r)

    proj_dir = workspace._project_dir(project_id)
    files = _iter_project_files(project_id)
    artifacts: list[dict] = []
    for path in files:
        rev = latest.get(path)
        signed_digest = (rev or {}).get("artifact_sha256") or ""
        current_digest = _artifact_sha256(proj_dir / path) if rev else ""
        signature_valid = bool(
            signed_digest and current_digest and signed_digest == current_digest
        )
        artifacts.append({
            "artifact": path,
            "section": _review_section(path),
            "status": rev["status"] if rev else "unreviewed",
            "review_id": rev["id"] if rev else None,
            "comment": rev.get("comment", "") if rev else "",
            "author": rev.get("author", "") if rev else "",
            "reviewed_at": rev.get("created_at") if rev else None,
            # 电子签名：签名绑定了签批时的产物摘要，产物变更即失效。
            "role": rev.get("role", "") if rev else "",
            "signed": bool(signed_digest),
            "signature_valid": signature_valid,
            "artifact_changed": bool(
                signed_digest and current_digest and signed_digest != current_digest
            ),
        })
    section_counts: dict[str, dict] = {}
    for row in artifacts:
        agg = section_counts.setdefault(row["section"], {
            "section": row["section"], "total": 0,
            "approved": 0, "rejected": 0, "needs_revision": 0, "unreviewed": 0,
        })
        agg["total"] += 1
        agg[row["status"]] += 1

    counts = {
        "total_files": len(artifacts),
        "approved": sum(1 for a in artifacts if a["status"] == "approved"),
        "rejected": sum(1 for a in artifacts if a["status"] == "rejected"),
        "needs_revision": sum(1 for a in artifacts if a["status"] == "needs_revision"),
        "unreviewed": sum(1 for a in artifacts if a["status"] == "unreviewed"),
    }

    # 仅做能力探测，不走 check_role（避免只读访问触发「RBAC DENIED」误告警）。
    from yuleosh.rbac.model import Role, get_role_from_user_info
    can_approve = bool(user) and Role(get_role_from_user_info(user)).can(
        "review", "approve"
    )
    return _json({
        "ok": True,
        "reviews": reviews,
        "summary_by_artifact": list(by_artifact.values()),
        "artifacts": artifacts,
        "sections": [section_counts[k] for k in sorted(section_counts)],
        "counts": counts,
        "total": len(reviews),
        # 当前签批身份：前端据此展示签名人并提前禁用无权限的审批操作。
        "actor": {
            "name": _review_actor(user),
            "role": str((user or {}).get("role") or ""),
            "can_approve": can_approve,
        },
        "signature_summary": {
            "signed": sum(1 for a in artifacts if a["signed"]),
            "valid": sum(1 for a in artifacts if a["signature_valid"]),
            "invalid": sum(
                1 for a in artifacts if a["signed"] and not a["signature_valid"]
            ),
            "unsigned": sum(1 for a in artifacts if not a["signed"]),
        },
    })


def _get_review(project_id: str, rev_id: str) -> tuple:
    store = _load_reviews(project_id)
    rev = store["reviews"].get(rev_id)
    if not rev:
        return _json({"ok": False, "error": "Review not found"}, 404)
    return _json({"ok": True, "review": rev})


def _delete_review(project_id: str, rev_id: str, user: Optional[dict] = None) -> tuple:
    denied = _authorize_review_action(user, "approve", "删除评审记录")
    if denied is not None:
        return denied
    store = _load_reviews(project_id)
    if rev_id not in store["reviews"]:
        return _json({"ok": False, "error": "Review not found"}, 404)
    store["reviews"].pop(rev_id)
    store["index"] = [x for x in store.get("index", []) if x != rev_id]
    _save_reviews(project_id, store)
    return _json({"ok": True})


def _bulk_reviews(project_id: str, body: Any, user: Optional[dict] = None) -> tuple:
    """批量给多个产物打同一个评审标签。

    body 字段:
        scope        "artifact" | "section" | "glob" | "all"
        artifacts    list[str]   — scope="artifact" 时指定文件路径
        section      str         — scope="section" 时指定分区名（如 code / tests）
        pattern      str/list    — scope="glob" 时指定 glob（支持逗号分隔或多条）
        status       str         — approved | rejected | needs_revision
        comment      str         — 可选批注
    """
    data = body if isinstance(body, dict) else {}
    scope = str(data.get("scope") or "all").strip().lower()
    status = (data.get("status") or "").strip().lower()
    comment = (data.get("comment") or "").strip()

    if status not in _REVIEW_STATUS:
        return _json({"ok": False, "error": f"status must be one of {_REVIEW_STATUS}"}, 400)

    denied = _authorize_review_decision(user, status)
    if denied is not None:
        return denied

    all_files = _iter_project_files(project_id)

    if scope == "artifact":
        targets = [p for p in (data.get("artifacts") or []) if p in all_files]
    elif scope == "section":
        section = str(data.get("section") or "").strip().strip("/")
        if not section:
            return _json({"ok": False, "error": "section is required"}, 400)
        targets = [p for p in all_files if p.startswith(section + "/")]
    elif scope == "glob":
        raw = data.get("pattern") or data.get("patterns") or ""
        if isinstance(raw, (list, tuple)):
            patterns = [str(p).strip() for p in raw if str(p).strip()]
        else:
            patterns = [p.strip() for p in str(raw).split(",") if p.strip()]
        if not patterns:
            return _json({"ok": False, "error": "pattern is required"}, 400)
        # 匹配的是工程相对路径，因此拒绝绝对路径和上级穿越写法
        bad = [p for p in patterns if p.startswith("/") or ".." in p]
        if bad:
            return _json({
                "ok": False,
                "error": f"pattern must be project-relative: {bad}",
            }, 400)
        targets = [
            p for p in all_files
            if any(fnmatch.fnmatchcase(p, pat) for pat in patterns)
        ]
    else:  # all
        targets = all_files

    if not targets:
        return _json({
            "ok": True, "scope": scope, "matched": 0,
            "created": 0, "updated": 0, "touched": [],
            "message": "no files matched",
        }, 200)

    store = _load_reviews(project_id)
    existing_by_artifact: dict[str, str] = {
        r["artifact"]: rid for rid, r in store["reviews"].items()
    }
    created = 0
    skipped = 0
    # touched 快照：返回给前端做「撤销上一批」，逐项记录还原所需信息。
    touched: list[dict] = []

    actor = _review_actor(user)
    for artifact in targets:
        prior = store["reviews"].get(existing_by_artifact.get(artifact, ""))
        # 空批注不覆盖旧批注，签名也必须覆盖最终落盘的批注内容。
        effective_comment = comment or (prior.get("comment", "") if prior else "")
        signature = _review_signature(
            project_id, artifact, status, effective_comment, user
        )
        if artifact in existing_by_artifact:
            # 同一文件已有评审记录 — 更新而非重复创建
            rid = existing_by_artifact[artifact]
            existing = store["reviews"][rid]
            touched.append({
                "id": rid,
                "artifact": artifact,
                "prev_status": existing.get("status"),
                "prev_comment": existing.get("comment", ""),
                "prev_author": existing.get("author", ""),
                "prev_role": existing.get("role", ""),
                "prev_actor_id": existing.get("actor_id", ""),
                "prev_signed_at": existing.get("signed_at", ""),
                "prev_artifact_sha256": existing.get("artifact_sha256", ""),
                "prev_signature": existing.get("signature", ""),
                "is_new": False,
            })
            existing["status"] = status
            if comment:
                existing["comment"] = comment
            existing["author"] = actor
            existing["created_at"] = datetime.now().isoformat()
            existing.update(signature)
            skipped += 1
            continue
        rid = _secrets.token_hex(6)
        store["reviews"][rid] = {
            "id": rid,
            "artifact": artifact,
            "status": status,
            "comment": comment,
            "author": actor,
            "created_at": datetime.now().isoformat(),
            **signature,
        }
        store.setdefault("index", []).append(rid)
        touched.append({
            "id": rid,
            "artifact": artifact,
            "prev_status": None,
            "prev_comment": "",
            "is_new": True,
        })
        created += 1

    _save_reviews(project_id, store)
    return _json({
        "ok": True,
        "scope": scope,
        "matched": len(targets),
        "created": created,
        "updated": skipped,
        "touched": touched,
    })


def _bulk_undo_reviews(project_id: str, body: Any, user: Optional[dict] = None) -> tuple:
    """撤销最近一次批量评审：还原被更新条目的状态/批注，并删除批量新建的条目。

    body 字段:
        touched  list[dict] — 来自 _bulk_reviews 返回值的 touched 列表，
                              每项含 id / artifact / prev_status / prev_comment / is_new。
    仅做最近一批的客户端快照还原，不维护历史栈；若条目在此期间已被手动改动，
    仍按快照覆盖（撤销窗口由前端控制，默认很短）。
    """
    data = body if isinstance(body, dict) else {}
    touched = data.get("touched") or []
    if not isinstance(touched, list):
        return _json({"ok": False, "error": "touched must be a list"}, 400)

    denied = _authorize_review_action(user, "approve", "撤销评审记录")
    if denied is not None:
        return denied

    store = _load_reviews(project_id)
    reviews = store.setdefault("reviews", {})
    restored = 0

    for item in touched:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("id") or "")
        if not rid or rid not in reviews:
            continue
        if item.get("is_new"):
            reviews.pop(rid, None)
            restored += 1
        else:
            prev_status = item.get("prev_status")
            if prev_status in _REVIEW_STATUS:
                reviews[rid]["status"] = prev_status
            if "prev_comment" in item:
                reviews[rid]["comment"] = item.get("prev_comment") or ""
            # 撤销批量签批：连同电子签名一起还原到上一版，避免留下
            # 「状态已回滚、签名却指向新决策」的不一致证据。
            for key in ("author", "role", "actor_id", "signed_at",
                        "artifact_sha256", "signature"):
                prev_key = f"prev_{key}"
                if prev_key not in item:
                    continue
                if item.get(prev_key) in (None, ""):
                    reviews[rid].pop(key, None)
                else:
                    reviews[rid][key] = item.get(prev_key)
            restored += 1

    store["index"] = [x for x in store.get("index", []) if x in reviews]
    _save_reviews(project_id, store)
    return _json({"ok": True, "restored": restored}, 200)


def _export_reviews(project_id: str) -> tuple:
    """把 review.json 导出成 evidence/review-report.md 并返回其内容。"""
    store = _load_reviews(project_id)
    reviews = list(store["reviews"].values())
    reviews.sort(key=lambda r: r.get("artifact", ""))

    proj_dir = workspace._project_dir(project_id)
    meta_path = proj_dir / "project.json"
    proj_name = "unknown"
    if meta_path.exists():
        try:
            proj_name = json.loads(meta_path.read_text(encoding="utf-8")).get("name", "unknown")
        except (json.JSONDecodeError, OSError):
            pass

    # 汇总
    summary = {"approved": 0, "rejected": 0, "needs_revision": 0}
    for r in reviews:
        summary[r.get("status", "needs_revision")] = summary.get(r.get("status", "needs_revision"), 0) + 1

    # 按分区分组
    sections: dict[str, list[dict]] = {}
    for r in reviews:
        sections.setdefault(_review_section(r["artifact"]), []).append(r)

    # 覆盖度：评审记录无法证明「未评审」，所以按产物清单反算
    reviewed_artifacts = {r["artifact"] for r in reviews}
    all_files = _iter_project_files(project_id)
    unreviewed = [p for p in all_files if p not in reviewed_artifacts]

    # 电子签名有效性：签名绑定签批时的产物摘要，产物变更即失效。
    sig = {"valid": 0, "invalid": 0, "unsigned": 0}
    for r in reviews:
        signed_digest = r.get("artifact_sha256") or ""
        if not signed_digest:
            sig["unsigned"] += 1
        elif _artifact_sha256(proj_dir / r["artifact"]) == signed_digest:
            sig["valid"] += 1
        else:
            sig["invalid"] += 1

    # 生成 Markdown
    lines = [
        f"# 评审报告 — {proj_name}",
        "",
        f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  ",
        f"> 评审总数：{len(reviews)}  ✅ 通过 {summary['approved']}  ❌ 退回 {summary['rejected']}  🔍 修改 {summary['needs_revision']}",
        f"> 覆盖：已评审 {len(reviewed_artifacts)}/{len(all_files)} 个产物，未评审 {len(unreviewed)} 个",
        f"> 电子签名：有效 {sig['valid']} · 失效 {sig['invalid']} · 未签名 {sig['unsigned']}",
        "",
        "## 概览",
        "",
        f"| 分区 | 通过 | 退回 | 修改 | 合计 |",
        "|---|---|---|---|---|",
    ]
    for sec in sorted(sections.keys()):
        sec_reviews = sections[sec]
        s = {"approved": 0, "rejected": 0, "needs_revision": 0}
        for r in sec_reviews:
            s[r.get("status", "needs_revision")] = s.get(r.get("status", "needs_revision"), 0) + 1
        lines.append(f"| {sec} | {s['approved']} | {s['rejected']} | {s['needs_revision']} | {len(sec_reviews)} |")
    lines.append("")

    for sec in sorted(sections.keys()):
        sec_reviews = sections[sec]
        lines.extend([f"## {sec}", ""])
        for r in sec_reviews:
            tag = {"approved": "✅ 通过", "rejected": "❌ 退回", "needs_revision": "🔍 修改"}.get(r.get("status"), r.get("status"))
            signed_digest = r.get("artifact_sha256") or ""
            if not signed_digest:
                sig_tag = "未签名"
            elif _artifact_sha256(proj_dir / r["artifact"]) == signed_digest:
                sig_tag = "签名有效"
            else:
                sig_tag = "签名失效（产物已变更）"
            lines.append(f"- **`{r['artifact']}`** — {tag}  ")
            if r.get("comment"):
                lines.append(f"  > {r['comment']}  ")
            role = f"（{r.get('role')}）" if r.get("role") else ""
            lines.append(
                f"  _by {r.get('author', 'local')}{role} · "
                f"{r.get('created_at', '').replace('T', ' ')} · {sig_tag}_  "
            )
            lines.append("")

    if unreviewed:
        lines.extend(["## 未评审产物", ""])
        for p in unreviewed:
            lines.append(f"- `{p}`")
        lines.append("")

    content = "\n".join(lines)

    # 落盘到 evidence/review-report.md
    report_path = proj_dir / "evidence" / "review-report.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(content, encoding="utf-8")

    return _json({
        "ok": True,
        "path": "evidence/review-report.md",
        "content": content,
        "total": len(reviews),
        "summary": summary,
        "signature_summary": sig,
        "reviewed_files": len(reviewed_artifacts),
        "unreviewed_files": len(unreviewed),
        "total_files": len(all_files),
    })
