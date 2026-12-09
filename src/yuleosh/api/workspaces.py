# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Workspace API：看板快照端点（b1）。

  GET /api/v1/workspaces/by-project/{project_id}     → 首屏快照（隐式创建 workspace）
  GET /api/v1/workspaces/{wid}/projects/{pid}         → 单 project 看板（b2 切换预留）

实时增量复用现有 SSE ``GET /api/v1/events/stream?topics=pipeline``，不新建通道。
"""
from __future__ import annotations

from . import json_ok, json_error
from yuleosh.workspace import get_workspace_manager


def handle_workspaces(method, path_tail, body, query, handler):
    if method != "GET":
        return json_error("Method not allowed", 405)

    parts = [p for p in (path_tail or "").split("/") if p]

    # GET /workspaces/by-project/{project_id}
    # project_id 是 TEXT：桌面是字符串 uuid，云端是整数 id；路径段原样保留，
    # store 层统一 coerce str。空段由 parts 过滤后落到 404。
    if len(parts) >= 2 and parts[0] == "by-project":
        project_id = parts[1]
        if not project_id:
            return json_error("Invalid project_id", 400)
        mgr = get_workspace_manager()
        ws = mgr.get_or_create_for_project(project_id)
        snap = mgr.get_snapshot(ws["id"])
        if snap is None:
            return json_error("Workspace not found", 404)
        return json_ok(snap)

    # GET /workspaces/{workspace_id}/projects/{project_id}
    # workspace_id 是 INTEGER PK → int 解析；project_id 是 TEXT → 原样保留。
    if len(parts) >= 3 and parts[1] == "projects":
        try:
            workspace_id = int(parts[0])
        except (TypeError, ValueError):
            return json_error("Invalid workspace_id", 400)
        project_id = parts[2]
        if not project_id:
            return json_error("Invalid project_id", 400)
        mgr = get_workspace_manager()
        mgr.get_or_create_for_project(project_id)  # 幂等绑定
        # b2 预留：若该 project 不是当前 active，切到它（b1 恒为唯一 project）
        snap = mgr.get_snapshot(workspace_id)
        if snap is None:
            return json_error("Workspace not found", 404)
        if snap.get("active_project_id") != project_id:
            mgr.store.set_active_project(workspace_id, project_id)
            snap = mgr.get_snapshot(workspace_id)
        return json_ok(snap)

    return json_error("Not found", 404)
