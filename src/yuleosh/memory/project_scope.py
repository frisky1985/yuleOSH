# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""v3: 解析一次 pipeline 运行应读取的记忆 bank。

约定（与 workspace b1/b2 一致）：
  * 项目专属记忆：``project:{project_id}``
  * workspace 共享记忆：``workspaces.memory_bank_id``（形如 ``ws:{wid}``）

解析是「失败即无作用」的：当项目没有绑定 workspace（CLI / 非桌面场景），
或任何查询出错，返回 ``None`` —— 调用方据此保持原有「跨全部 bank」召回，
因此对外行为不会被悄悄改变。
"""
from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger("yuleosh.memory.scope")


def project_id_from_dir(project_dir: str | Path) -> str:
    """桌面工程目录 ``<workspace_root>/<project_id>`` → ``project_id``。"""
    return Path(project_dir).resolve().name


def resolve_bank_ids(project_id: str | None,
                     store=None) -> list[str] | None:
    """返回 ``[project:{pid}, ws:{wid}]``；项目无 workspace 时返回 ``None``。"""
    if not project_id:
        return None
    try:
        if store is None:
            from yuleosh.store import Store

            store = Store()
        ws = store.get_workspace_by_project(project_id)
    except Exception as e:  # noqa: BLE001 — 解析失败必须非致命
        log.warning("Resolve memory banks failed (non-fatal): %s", e)
        return None
    if not ws:
        return None
    banks = [f"project:{project_id}"]
    shared = (ws.get("memory_bank_id") or "").strip()
    if shared and shared != "default":
        banks.append(shared)
    return banks


def resolve_bank_ids_for_dir(project_dir: str | Path | None,
                             store=None) -> list[str] | None:
    """按工程目录解析 bank 列表（目录名即 project_id）。"""
    if not project_dir:
        return None
    return resolve_bank_ids(project_id_from_dir(project_dir), store=store)
