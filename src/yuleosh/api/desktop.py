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
import hmac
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
from yuleosh.api.desktop_domains.workproducts import _dispatch_workproducts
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

LLM_PROVIDERS: tuple = ("deepseek", "openai", "anthropic", "volcengine", "mock")

# Provider → default API base URL (mirrors yuleosh.llm.providers.*).
_LLM_DEFAULT_BASE_URLS: dict[str, str] = {
    "deepseek": "https://api.deepseek.com",
    "openai": "https://api.openai.com",
    "anthropic": "https://api.anthropic.com",
    "volcengine": "https://ark.cn-beijing.volces.com/api/coding/v3",
}

# Provider → env vars consumed by the LLM provider implementations.
_ALL_KEY_ENVS = (
    "LLM_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
    "ARK_API_KEY", "VOLCENGINE_API_KEY",
)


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
    # The file may contain an API key — keep it private to the OS user.
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _mask_key(key: str) -> str:
    if not key:
        return ""
    return "••••" + key[-4:] if len(key) > 4 else "••••"


def _llm_env_key_configured(provider: str) -> bool:
    return any(os.environ.get(env) for env in _LLM_KEY_ENVS.get(provider, ()))


# ── Vault-backed API key helpers (P0: plaintext never on disk / in env) ──
#
# Keys live encrypted in ``provider_secrets`` (secret_vault) and are resolved at
# call time. settings.json only ever carries provider / model / base_url.

def _llm_vault_key_name(provider: str) -> str:
    """First env alias for ``provider`` — used as the vault key_name."""
    envs = _LLM_KEY_ENVS.get(provider, ())
    return envs[0] if envs else "LLM_API_KEY"


def _vault_key_plaintext(provider: str) -> str:
    """Return the decrypted vault key for ``provider``, or '' if absent."""
    if provider == "mock":
        return ""
    from yuleosh import secret_vault

    try:
        return secret_vault.get_provider_secret(
            provider, _llm_vault_key_name(provider)
        ) or ""
    except Exception:  # noqa: BLE001 — vault read failure must look like "absent"
        return ""


def _vault_key_configured(provider: str) -> bool:
    return bool(_vault_key_plaintext(provider))


def _store_llm_key(provider: str, key: str) -> None:
    """Encrypt and persist ``key`` into the vault. Raises if vault unavailable."""
    from yuleosh import secret_vault

    secret_vault.set_provider_secret(provider, _llm_vault_key_name(provider), key)


def _clear_llm_key(provider: str) -> None:
    """Delete the vault key for ``provider`` (best-effort, idempotent)."""
    if provider == "mock":
        return
    from yuleosh import secret_vault

    key_name = _llm_vault_key_name(provider)
    try:
        for row in secret_vault.list_provider_secrets():
            if row.get("provider") == provider and row.get("key_name") == key_name:
                secret_vault.delete_provider_secret(int(row["id"]))
    except Exception:
        log.debug("clear vault key failed (best-effort)", exc_info=True)


def _apply_llm_env(cfg: dict, clear_key: bool = False) -> None:
    """Mirror non-sensitive config into os.environ (read per-call by providers).

    P0: API keys are NEVER written to the process environment. They live only
    in the encrypted vault and are resolved at call time by
    ``secret_vault.resolve_provider_api_key``. ``clear_key`` scrubs any legacy
    key env leftovers so a cleared desktop config can't keep using a stale key.
    Env-set keys (system-global fallback) are left intact unless explicitly
    cleared.
    """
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

    if clear_key:
        for env in _ALL_KEY_ENVS:
            os.environ.pop(env, None)


def _migrate_plaintext_llm_key() -> None:
    """One-shot, idempotent: move a legacy plaintext llm.api_key into the vault.

    Older desktop versions persisted the API key in settings.json. On first
    startup after upgrading, encrypt it into the vault and remove it from the
    file so plaintext never remains at rest. Safe to call repeatedly; if the
    vault is unavailable the legacy key is left in place and retried next run.
    """
    settings = _read_settings()
    llm = settings.get("llm")
    if not isinstance(llm, dict):
        return
    legacy = llm.get("api_key")
    if not isinstance(legacy, str) or not legacy.strip():
        return
    provider = str(llm.get("provider") or "deepseek")
    try:
        _store_llm_key(provider, legacy.strip())
    except Exception as e:  # noqa: BLE001 — migration must not crash startup if vault is down
        log.warning("Plaintext LLM key migration skipped (vault unavailable): %s", e)
        return
    llm.pop("api_key", None)
    settings["llm"] = llm
    try:
        _write_settings(settings)
        log.info("Migrated legacy plaintext LLM key into vault (provider=%s)", provider)
    except OSError:
        log.warning("Failed to remove legacy plaintext key from settings", exc_info=True)


def _bootstrap_llm_settings() -> None:
    """Apply persisted settings on startup (desktop mode only)."""
    if os.environ.get("YULEOSH_DESKTOP_MODE") != "1":
        return
    _migrate_plaintext_llm_key()
    cfg = _read_settings().get("llm")
    if isinstance(cfg, dict) and cfg:
        _apply_llm_env(cfg)


# The router imports this module lazily on the first /api/v1/desktop/* call,
# which happens on desktop app startup — early enough for subsequent runs.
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
    vault_key = _vault_key_plaintext(provider)
    key_source = "vault" if vault_key else ("env" if _llm_env_key_configured(provider) else "")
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

    saved = _read_settings().get("llm")
    cfg = saved if isinstance(saved, dict) else {}
    provider = str(cfg.get("provider") or os.environ.get("YULEOSH_LLM_PROVIDER") or "deepseek")
    file_key = _vault_key_plaintext(provider)
    model = str(cfg.get("model") or os.environ.get("LLM_MODEL") or "")
    base_url = str(cfg.get("base_url") or os.environ.get("LLM_BASE_URL") or "")
    key_configured = provider != "mock" and (
        bool(file_key) or _llm_env_key_configured(provider)
    )
    key_source = "vault" if file_key else ("env" if _llm_env_key_configured(provider) else "")

    return {
        "ok": True,
        "provider": provider,
        "model": model,
        "base_url": base_url,
        "default_model": PROVIDER_DEFAULT_MODELS.get(provider, ""),
        "default_models": PROVIDER_DEFAULT_MODELS,
        "providers": list(LLM_PROVIDERS),
        "api_key_set": key_configured,
        "api_key_masked": _mask_key(file_key),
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

    settings = _read_settings()
    saved = settings.get("llm")
    cfg = dict(saved) if isinstance(saved, dict) else {}
    cfg["provider"] = provider
    cfg["model"] = model
    cfg["base_url"] = base_url

    clear_key = bool(data.get("clear_api_key"))
    raw_key = data.get("api_key")

    # P0: API key is never persisted to settings.json. Encrypt it into the
    # vault; if the vault is unavailable the write is rejected so plaintext
    # can never fall back to disk.
    if clear_key:
        _clear_llm_key(provider)
    elif isinstance(raw_key, str) and raw_key.strip():
        key = raw_key.strip()
        try:
            _store_llm_key(provider, key)
        except Exception as e:  # noqa: BLE001 — vault failure must reject the write, never plaintext
            log.warning("Failed to store LLM key in vault: %s", e)
            return _json({"ok": False, "error": f"密钥保存失败（保险库不可用）: {e}"}, 503)

    # Never let a stale plaintext leak into the persisted settings.
    cfg.pop("api_key", None)

    settings["llm"] = cfg
    try:
        _write_settings(settings)
    except OSError as e:
        log.exception("Failed to persist LLM settings")
        return _json({"ok": False, "error": f"保存设置失败: {e}"}, 500)

    _apply_llm_env(cfg, clear_key=clear_key)
    log.info("Desktop LLM settings updated: provider=%s model=%s", provider, model or "(default)")
    return _json(_llm_settings_response(), 200)


# ── LLM connection test ───────────────────────────────────────────────────
#
# The test mirrors the real provider protocols with a 1-token request, so a
# green result means the endpoint, key and model name are all usable. Stats
# are persisted so the settings dialog can show recent test history.

_API_VERSION_SUFFIX = re.compile(r"/v\d+[a-z0-9]*$", re.IGNORECASE)


def _llm_endpoint(base_url: str, path: str) -> str:
    base = (base_url or "").rstrip("/")
    # Accept root URLs, ``/v1`` endpoints and versioned roots such as
    # Volcengine Ark's ``.../api/coding/v3`` (request goes directly under it).
    if _API_VERSION_SUFFIX.search(base):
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
    saved = _read_settings().get("llm")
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
        api_key = _vault_key_plaintext(provider)
        if not api_key:
            api_key = next(
                (os.environ.get(env, "") for env in _LLM_KEY_ENVS.get(provider, ()) if os.environ.get(env)),
                "",
            )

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


# ── Per-agent LLM key overrides (P1) ────────────────────────────────────
#
# Each agent may carry its own API key (stored encrypted in the vault under
# ``provider="agent:<label>"``). When set, it overrides the global key for
# that agent's calls only; agents without one inherit the global config.
# Plaintext never appears in responses — only a masked tail + booleans.


def _agent_key_info(label: str) -> dict:
    """Per-agent key metadata for the settings response (never plaintext)."""
    from yuleosh import secret_vault
    from yuleosh.llm.client import AGENT_MODEL_ROUTES

    route = AGENT_MODEL_ROUTES.get(label, {})
    agent_key = secret_vault.resolve_agent_key(label) or ""
    return {
        "label": label,
        "provider": route.get("provider", ""),
        "model": route.get("model", ""),
        "task_type": route.get("task_type", ""),
        "risk_level": route.get("risk_level", ""),
        "api_key_set": bool(agent_key),
        "api_key_masked": _mask_key(agent_key),
        "inherited": not bool(agent_key),
    }


def _set_agent_key(label: str, body: Any) -> tuple:
    from yuleosh import secret_vault

    key = ""
    if isinstance(body, dict):
        key = str(body.get("api_key") or "").strip()
    if not key:
        return _json({"ok": False, "error": "api_key 不能为空"}, 400)
    try:
        secret_vault.set_agent_key(label, key)
    except Exception:  # vault down must reject the write, never fall back
        log.warning("Failed to set agent key for %s", label, exc_info=True)
        return _json({"ok": False, "error": "密钥保存失败（保险库不可用）"}, 503)
    return _json({"ok": True, "agent": _agent_key_info(label)}, 200)


def _delete_agent_key(label: str) -> tuple:
    from yuleosh import secret_vault

    try:
        secret_vault.delete_agent_key(label)
    except Exception:  # best-effort; surface failure to caller
        log.warning("Failed to delete agent key for %s", label, exc_info=True)
        return _json({"ok": False, "error": "密钥删除失败（保险库不可用）"}, 503)
    return _json({"ok": True, "agent": _agent_key_info(label)}, 200)


def _handle_llm_agents(method: str, label: str, body: Any) -> tuple:
    from yuleosh.llm.client import AGENT_MODEL_ROUTES

    if not label:
        if method == "GET":
            agents = [_agent_key_info(lbl) for lbl in AGENT_MODEL_ROUTES]
            return _json({"ok": True, "agents": agents}, 200)
        return _json({"ok": False, "error": "Method not allowed"}, 405)
    if label not in AGENT_MODEL_ROUTES:
        return _json({"ok": False, "error": f"未知 agent: {label}"}, 404)
    if method in ("PUT", "POST"):
        return _set_agent_key(label, body)
    if method == "DELETE":
        return _delete_agent_key(label)
    return _json({"ok": False, "error": "Method not allowed"}, 405)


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
                return _handle_llm_agents(method, label, body)
            if action == "audit":
                if method == "GET":
                    from yuleosh.store import Store
                    return _json(
                        {"ok": True,
                         "audit": Store().list_provider_secret_audit(org_id=0)},
                        200,
                    )
                return _json({"ok": False, "error": "Method not allowed"}, 405)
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


_TRUE_FLAGS = {"1", "true", "yes", "on"}


def _governance_strict() -> bool:
    """是否启用严格治理模式（默认关闭，生产环境显式开启）。

    开启后不提供 local-dev 兜底：没有可校验身份就拒绝，避免匿名批准、
    冻结基线与导出证据。每次调用读取环境变量，便于部署切换与测试。
    """
    raw = os.environ.get("YULEOSH_GOVERNANCE_STRICT", "")
    return raw.strip().lower() in _TRUE_FLAGS


def _ci_service_user(handler) -> Optional[dict]:
    """CI 服务账号：配置共享令牌后按常量时间比对。

    服务账号只用于执行测试与读取证据，不具备批准、基线与导出权限；
    与人类身份分开命名，避免冲突地占用组织角色词表。
    """
    expected = os.environ.get("YULEOSH_CI_SERVICE_TOKEN", "")
    if not expected or handler is None:
        return None
    from yuleosh.api.middleware import _extract_token

    token = _extract_token(getattr(handler, "headers", {}) or {})
    if not token or not hmac.compare_digest(token, expected):
        return None
    return {
        "user_id": "ci-service",
        "email": "ci-service@local",
        "role": "ci_service",
        "service_account": True,
    }


def _desktop_user(handler) -> Optional[dict]:
    """Resolve the acting user for desktop governance actions.

    - 配置了 CI 服务令牌且请求携带匹配令牌 → `ci_service`（仅执行/读取）。
    - 严格模式 → 无 handler 或未启用认证时一律返回 None（fail closed）。
    - 无 HTTP handler（进程内调用 / 测试）→ 本地管理员：调用方是受信宿主进程。
    - 本地免登录模式（桌面端默认）→ local-dev 管理员。
    - 启用认证 → 必须提供可校验的 Bearer/cookie 身份，否则返回 None（fail closed）。
    """
    strict = _governance_strict()
    service_user = _ci_service_user(handler)
    if service_user:
        return service_user

    if handler is None:
        if strict:
            return None
        from yuleosh.api.middleware import _resolve_local_dev_user
        return _resolve_local_dev_user()

    from yuleosh.ui.auth import AUTH_ENABLED
    if not AUTH_ENABLED:
        if strict:
            return None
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
        from yuleosh.audit.governance import record_denied
        record_denied(user, "review", action)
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
