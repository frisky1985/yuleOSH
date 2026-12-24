# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""项目级访问控制。

严格模式下按项目归属收敛，复用组织成员语义：
- 管理员可跨组织访问；
- 项目 owner 可访问；
- 同组织成员可访问；
- 无归属的 legacy 项目仅管理员可访问，避免历史数据被任意组织读取。
非严格模式（桌面演示 / 既有测试）保持原有本地行为。
"""

from __future__ import annotations

import logging
import os

_TRUE_FLAGS = {"1", "true", "yes", "on"}
logger = logging.getLogger("yuleosh.access")


def _strict() -> bool:
    return os.environ.get("YULEOSH_GOVERNANCE_STRICT", "").strip().lower() in _TRUE_FLAGS


def _local_membership_ok(org_id, email) -> bool:
    """本地数字组织回查成员表；外部组织标识无法回查时沿用已验签声明。"""
    try:
        local_id = int(str(org_id))
    except (TypeError, ValueError):
        return True
    if not email:
        return False
    try:
        from yuleosh.store import Store

        members = Store().list_users(local_id)
    except Exception:
        logger.warning("membership lookup failed", exc_info=True)
        return False
    return any(
        str(item.get("email") or "").lower() == str(email).lower()
        for item in members
    )


def access_error_for_meta(meta: dict | None, user: dict | None) -> tuple[str, int] | None:
    """按项目元数据判定访问权；桌面与服务端共用同一套归属语义。"""
    if not _strict():
        return None
    if not user:
        return ("Authentication required", 401)
    if meta is None:
        return None  # 交由下游返回 404，避免把不存在当成越权

    from yuleosh.rbac.model import get_role_from_user_info

    if get_role_from_user_info(user) == "admin":
        return None

    org_id = meta.get("org_id")
    owner = meta.get("owner")
    if not org_id:
        return ("Project has no owner; only admin may access legacy projects", 403)
    if owner and str(user.get("user_id") or "") == str(owner):
        return None
    if user.get("org_id") and str(user["org_id"]) == str(org_id):
        if _local_membership_ok(org_id, user.get("email")):
            return None
        return ("Authenticated identity is not a member of the project organization", 403)
    return ("Project belongs to another organization", 403)


def project_access_error(project_id: str, user: dict | None) -> tuple[str, int] | None:
    """返回 (错误信息, 状态码)；None 表示允许访问。"""
    if not _strict():
        return None

    from yuleosh.desktop import workspace

    try:
        meta = workspace._load_meta(project_id)
    except FileNotFoundError:
        return None  # 交由下游返回 404，避免把不存在当成越权
    return access_error_for_meta(meta, user)
