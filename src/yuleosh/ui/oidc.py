"""M2.3：OIDC 令牌校验（JWKS + issuer/audience）。

只在配置了 ``YULEOSH_OIDC_ISSUER`` / ``YULEOSH_OIDC_AUDIENCE`` /
``YULEOSH_OIDC_JWKS_URL`` 时启用；未配置时不影响本地 HMAC 登录。

设计约束：
- 只接受非对称算法，显式拒绝 ``none`` 与 HS*，避免算法混淆；
- JWKS 按 kid 选择公钥，遇到未知 kid 强制刷新一次以支持轮换；
- 任一步失败返回 None（fail closed），不回落本地流程。
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.request

_ALLOWED_ALGS = ("RS256", "RS384", "RS512", "ES256", "ES384")
_CACHE_TTL = 300
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()

# 角色从高到低；多角色声明取最高权限，未知角色按 viewer 处理。
_ROLE_ORDER = (
    "admin", "quality_manager", "reviewer", "auditor", "developer", "ci_service", "viewer",
)


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def issuer() -> str:
    return _env("YULEOSH_OIDC_ISSUER")


def audience() -> str:
    return _env("YULEOSH_OIDC_AUDIENCE")


def jwks_url() -> str:
    return _env("YULEOSH_OIDC_JWKS_URL")


def configured() -> bool:
    return bool(issuer() and audience() and jwks_url())


def reset_cache() -> None:
    with _lock:
        _cache.clear()


def peek_issuer(token: str) -> str | None:
    """不验签读取 iss，仅用于判断是否走 OIDC 分支。"""
    try:
        import jwt

        payload = jwt.decode(token, options={"verify_signature": False})
    except Exception:
        return None
    return payload.get("iss") if isinstance(payload, dict) else None


def _fetch(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("JWKS payload is not an object")
    return data


def _jwks(url: str, force: bool = False) -> dict:
    now = time.time()
    with _lock:
        hit = _cache.get(url)
        if hit and not force and hit[0] > now:
            return hit[1]
    data = _fetch(url)
    with _lock:
        _cache[url] = (now + _CACHE_TTL, data)
    return data


def _key_for(kid: str | None, alg: str, force: bool = False):
    try:
        import jwt
    except Exception:
        return None

    url = jwks_url()
    data = _jwks(url, force=force)
    for item in data.get("keys", []):
        if not isinstance(item, dict):
            continue
        if kid and item.get("kid") != kid:
            continue
        if item.get("kty") not in ("RSA", "EC"):
            continue
        try:
            return jwt.PyJWK(item, algorithm=alg).key
        except Exception:
            continue
    return None


def _normalize_role(value) -> str:
    if isinstance(value, str):
        candidates = [part.strip().lower() for part in value.replace(",", " ").split()]
    elif isinstance(value, (list, tuple, set)):
        candidates = [str(part).strip().lower() for part in value]
    else:
        candidates = []
    for role in _ROLE_ORDER:
        if role in candidates:
            return role
    return "viewer"


def verify_oidc_token(token: str) -> dict | None:
    """校验外部 IdP 签发的令牌，返回统一用户字典；失败返回 None。"""
    try:
        import jwt
    except Exception:
        return None

    try:
        header = jwt.get_unverified_header(token)
    except Exception:
        return None
    alg = header.get("alg")
    if alg not in _ALLOWED_ALGS:
        return None
    kid = header.get("kid")

    key = _key_for(kid, alg)
    if key is None:
        # 轮换：kid 未知时强制刷新一次
        key = _key_for(kid, alg, force=True)
    if key is None:
        return None

    role_claim = _env("YULEOSH_OIDC_ROLE_CLAIM") or "role"
    org_claim = _env("YULEOSH_OIDC_ORG_CLAIM") or "org_id"
    email_claim = _env("YULEOSH_OIDC_EMAIL_CLAIM") or "email"

    try:
        payload = jwt.decode(
            token,
            key=key,
            algorithms=[alg],
            audience=audience(),
            issuer=issuer(),
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except Exception:
        return None

    sub = payload.get("sub")
    if not sub:
        return None
    org_id = payload.get(org_claim)
    if org_id is None:
        org_id = payload.get("org")
    return {
        "user_id": str(sub),
        "org_id": org_id,
        "email": payload.get(email_claim) or "",
        "role": _normalize_role(payload.get(role_claim)),
        "identity_source": "oidc",
    }
