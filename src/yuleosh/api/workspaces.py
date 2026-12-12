# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Workspace API：多项目协同 + 分层记忆端点（b2）。

  GET    /api/v1/workspaces/by-project/{pid}              首屏快照（隐式建 workspace）
  GET    /api/v1/workspaces/{wid}/projects/{pid}          单 project 看板（纯读取，不切 active）
  POST   /api/v1/workspaces/{wid}/projects                添加项目到 workspace
  DELETE /api/v1/workspaces/{wid}/projects/{pid}          从 workspace 移除项目
  PUT    /api/v1/workspaces/{wid}/active-project          切换当前项目（持久化）
  GET    /api/v1/workspaces/{wid}/memory?project_id={pid} 分区记忆（项目 + 共享）
  POST   /api/v1/workspaces/{wid}/memory                  写一条记忆（project/shared）
  POST   /api/v1/workspaces/{wid}/memory/share            把项目记忆共享到 workspace
  DELETE /api/v1/workspaces/{wid}/memory/{fid}?project_id={pid}  归档一条记忆（v4）
  POST   /api/v1/workspaces/{wid}/memory/{fid}/restore?project_id={pid}  撤销归档

实时增量复用现有 SSE ``GET /api/v1/events/stream?topics=pipeline``，不新建通道。
"""
from __future__ import annotations

from . import json_ok, json_error
from yuleosh.workspace import get_workspace_manager
from yuleosh.workspace.manager import WorkspaceError


def _wid(part):
    try:
        return int(part)
    except (TypeError, ValueError):
        return None


def _ok_or_404(snap):
    return json_ok(snap) if snap is not None else json_error("Not found", 404)


def _wrap(fn):
    """把 manager 的 WorkspaceError 转成 json_error（保留 details）。"""
    try:
        return json_ok(fn())
    except WorkspaceError as e:
        return json_error({"error": e.code, **e.details}, e.status)


def handle_workspaces(method, path_tail, body, query, handler):
    parts = [p for p in (path_tail or "").split("/") if p]

    # GET /workspaces/by-project/{project_id}  （仅 GET，幂等隐式建 workspace）
    if parts and parts[0] == "by-project":
        if method != "GET":
            return json_error("Method not allowed", 405)
        if len(parts) < 2 or not parts[1]:
            return json_error("Not found", 404)
        project_id = parts[1]
        mgr = get_workspace_manager()
        ws = mgr.get_or_create_for_project(project_id)
        return _ok_or_404(mgr.get_snapshot(ws["id"]))

    # /workspaces/{wid}/...  后续路由都需要合法 INTEGER wid
    if not parts:
        return json_error("Not found", 404)
    wid = _wid(parts[0])
    if wid is None:
        return json_error("Invalid workspace_id", 400)

    # GET/DELETE /workspaces/{wid}/projects/{pid}
    if len(parts) >= 3 and parts[1] == "projects":
        pid = parts[2]
        if not pid:
            return json_error("Invalid project_id", 400)
        if method == "GET":
            return _get_project(wid, pid)
        if method == "DELETE":
            return _delete_project(wid, pid)
        return json_error("Method not allowed", 405)

    # POST /workspaces/{wid}/projects
    if len(parts) == 2 and parts[1] == "projects":
        if method == "POST":
            return _add_project(wid, body)
        return json_error("Method not allowed", 405)

    # PUT /workspaces/{wid}/active-project
    if len(parts) == 2 and parts[1] == "active-project":
        if method == "PUT":
            return _set_active(wid, body)
        return json_error("Method not allowed", 405)

    # GET/POST /workspaces/{wid}/memory
    if len(parts) == 2 and parts[1] == "memory":
        if method == "GET":
            return _get_memory(wid, query)
        if method == "POST":
            return _add_memory(wid, body)
        return json_error("Method not allowed", 405)

    # POST /workspaces/{wid}/memory/share
    if len(parts) == 3 and parts[1] == "memory" and parts[2] == "share":
        if method == "POST":
            return _share_memory(wid, body)
        return json_error("Method not allowed", 405)

    # POST /workspaces/{wid}/memory/{fact_id}/restore?project_id={pid}（撤销归档）
    if len(parts) == 4 and parts[1] == "memory" and parts[3] == "restore":
        if method == "POST":
            return _restore_memory(wid, parts[2], query)
        return json_error("Method not allowed", 405)

    # DELETE /workspaces/{wid}/memory/{fact_id}?project_id={pid}（v4 归档）
    if len(parts) == 3 and parts[1] == "memory":
        if method == "DELETE":
            return _archive_memory(wid, parts[2], query)
        return json_error("Method not allowed", 405)

    return json_error("Not found", 404)


def _get_project(wid, pid):
    # 纯读取：不切 active、不隐式创建；非成员 → 404。
    mgr = get_workspace_manager()
    return _ok_or_404(mgr.get_snapshot(wid, project_id=pid))


def _add_project(wid, body):
    b = body or {}
    pid = b.get("project_id")
    if not pid:
        return json_error("Missing project_id", 400)
    return _wrap(lambda: get_workspace_manager().add_project(wid, pid, b.get("name")))


def _delete_project(wid, pid):
    return _wrap(lambda: get_workspace_manager().remove_project(wid, pid))


def _set_active(wid, body):
    b = body or {}
    pid = b.get("project_id")
    if not pid:
        return json_error("Missing project_id", 400)
    return _wrap(lambda: get_workspace_manager().set_active_project(wid, pid))


def _get_memory(wid, query):
    pid = (query or {}).get("project_id", [None])[0]
    if not pid:
        return json_error("Missing project_id", 400)
    return _wrap(lambda: get_workspace_manager().get_memory(wid, pid))


def _add_memory(wid, body):
    b = body or {}
    scope = b.get("scope")
    content = b.get("content")
    if scope not in ("project", "shared"):
        return json_error("Invalid scope", 400)
    if not content:
        return json_error("Missing content", 400)
    return _wrap(lambda: get_workspace_manager().add_memory(
        wid, b.get("project_id", ""), scope, content,
        entity=b.get("entity", ""), category=b.get("category", "general"),
        tags=b.get("tags", "")))


def _share_memory(wid, body):
    b = body or {}
    pid = b.get("project_id")
    fid = b.get("fact_id")
    if not pid or fid is None:
        return json_error("Missing project_id/fact_id", 400)
    return _wrap(lambda: get_workspace_manager().share_fact(wid, pid, fid))


def _archive_memory(wid, fact_id, query):
    pid = (query or {}).get("project_id", [None])[0]
    if not pid:
        return json_error("Missing project_id", 400)
    try:
        fid = int(fact_id)
    except (TypeError, ValueError):
        return json_error("Invalid fact_id", 400)
    return _wrap(lambda: get_workspace_manager().archive_memory(wid, pid, fid))


def _restore_memory(wid, fact_id, query):
    pid = (query or {}).get("project_id", [None])[0]
    if not pid:
        return json_error("Missing project_id", 400)
    try:
        fid = int(fact_id)
    except (TypeError, ValueError):
        return json_error("Invalid fact_id", 400)
    return _wrap(lambda: get_workspace_manager().restore_memory(wid, pid, fid))
