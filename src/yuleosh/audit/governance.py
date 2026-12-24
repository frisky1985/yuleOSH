# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""治理安全事件的不可变审计写入。

严格治理模式下，授权拒绝、登录失败与身份变更必须进入审计链，
而不是只留在滚动日志里。写入失败不阻断主流程（fail-open）：
拒绝仍返回原状态码，丢审计只记警告。
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger("yuleosh.audit.governance")

_TRUE_FLAGS = {"1", "true", "yes", "on"}


def strict_enabled() -> bool:
    return os.environ.get("YULEOSH_GOVERNANCE_STRICT", "").strip().lower() in _TRUE_FLAGS


def _write(action: str, actor: str, target: str, detail: dict | None = None) -> None:
    if not strict_enabled():
        return
    try:
        from yuleosh.audit.model import AuditLog

        AuditLog().record(
            actor=actor or "unknown",
            action=action,
            target=target or "unknown",
            detail=detail or {},
        )
    except Exception:
        logger.warning("governance audit write failed", exc_info=True)


def record_denied(user: dict | None, resource: str, action: str,
                  reason: str = "rbac") -> None:
    """记录一次已认证身份的授权拒绝。"""
    user = user or {}
    _write(
        "authz.denied",
        str(user.get("email") or user.get("user_id") or "anonymous"),
        f"{resource}.{action}",
        {"role": user.get("role"), "reason": reason},
    )


def record_login_failed(email: str, reason: str = "invalid_credentials") -> None:
    """记录一次登录失败；actor 用被尝试的账号，便于识别撞库。"""
    _write("auth.login_failed", str(email or "unknown"), "password", {"reason": reason})


def record_identity_change(actor: str, target_email: str, change: str,
                           **detail) -> None:
    """记录成员角色变更 / 移除等身份事件。"""
    payload = {"change": change}
    payload.update({key: value for key, value in detail.items() if value is not None})
    _write("identity.changed", str(actor or "unknown"), str(target_email or "unknown"), payload)
