# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""治理安全事件的不可变审计写入。

严格治理模式下，授权拒绝必须进入审计链，而不是只留在滚动日志里。
写入失败不阻断主流程（fail-open）：拒绝本身仍返回 403，丢审计只记警告。
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger("yuleosh.audit.governance")

_TRUE_FLAGS = {"1", "true", "yes", "on"}


def strict_enabled() -> bool:
    return os.environ.get("YULEOSH_GOVERNANCE_STRICT", "").strip().lower() in _TRUE_FLAGS


def record_denied(user: dict | None, resource: str, action: str,
                  reason: str = "rbac") -> None:
    """记录一次已认证身份的授权拒绝。"""
    if not strict_enabled():
        return
    try:
        from yuleosh.audit.model import AuditLog

        user = user or {}
        actor = str(user.get("email") or user.get("user_id") or "anonymous")
        AuditLog().record(
            actor=actor,
            action="authz.denied",
            target=f"{resource}.{action}",
            detail={"role": user.get("role"), "reason": reason},
        )
    except Exception:
        logger.warning("governance audit write failed", exc_info=True)
