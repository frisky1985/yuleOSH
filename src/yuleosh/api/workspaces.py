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
  POST   /api/v1/workspaces/{wid}/questions               定向问答（ADR-003 P1，只读）
  GET    /api/v1/workspaces/{wid}/questions               问答审计回放（ADR-003 P1）
  GET    /api/v1/workspaces/{wid}/conflicts               冲突扫描/列表（ADR-003 P2）
  POST   /api/v1/workspaces/{wid}/conflicts/{cid}/resolve 人工裁决（ADR-003 P2）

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

    # DELETE /workspaces/{wid}/memory/{fact_id}?project_id={pid}（v4 归档）
    if len(parts) == 3 and parts[1] == "memory":
        if method == "DELETE":
            return _archive_memory(wid, parts[2], query)
        return json_error("Method not allowed", 405)

    # GET/POST /workspaces/{wid}/questions（ADR-003 P1 定向问答）
    if len(parts) == 2 and parts[1] == "questions":
        if method == "POST":
            return _ask_question(wid, body, handler)
        if method == "GET":
            return _list_questions(wid, query)
        return json_error("Method not allowed", 405)

    # GET /workspaces/{wid}/conflicts（ADR-003 P2 冲突扫描/列表）
    if len(parts) == 2 and parts[1] == "conflicts":
        if method == "GET":
            return _list_conflicts(wid, query)
        return json_error("Method not allowed", 405)

    # POST /workspaces/{wid}/conflicts/{cid}/resolve（人工裁决）
    if len(parts) == 4 and parts[1] == "conflicts" and parts[3] == "resolve":
        if method == "POST":
            return _resolve_conflict(wid, parts[2], body, handler)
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


# ── ADR-003 P1：定向单 agent 问答 ────────────────────────────────────
#
# 只允许结构化意图：一次问一个角色，回答必须带工件引用；不提供任何
# "直接改代码 / 直接要代码" 的通道（写代码只有 codegen-deploy 一条路）。


def _acting_user(handler):
    """解析调用者身份；本地免登录模式返回 None（不视为匿名云调用）。"""
    if handler is None:
        return None
    from yuleosh.ui.auth import AUTH_ENABLED
    if not AUTH_ENABLED:
        return None
    from yuleosh.api.desktop import _desktop_user
    return _desktop_user(handler)


def _write_gate(handler, mgr, what: str):
    """写操作门禁：返回 ``(user, error_response)``。

    handler=None 是受信宿主进程内的调用（CLI/测试/桌面本地）；只有真实 HTTP
    请求在开启认证时才要求可归责身份（fail closed）。demo 租户一律只读。
    """
    from yuleosh.ui.auth import AUTH_ENABLED

    user = _acting_user(handler)
    if handler is not None and AUTH_ENABLED and not user:
        return None, json_error(f"需要登录身份才能{what}", 401)
    if user and user.get("org_id") is not None:
        from yuleosh.demo_cloud_sync import is_demo_org
        if is_demo_org(mgr.store, user.get("org_id")):
            return None, json_error(
                {"error": "demo_readonly", "message": f"演示租户为只读，不能{what}"}, 403)
    return user, None


def _ask_question(wid, body, handler):
    b = body or {}
    agent = b.get("agent")
    question = b.get("question")
    if not agent:
        return json_error("Missing agent", 400)
    if not question:
        return json_error("Missing question", 400)

    mgr = get_workspace_manager()
    user, denied = _write_gate(handler, mgr, "发起协作问答")
    if denied:
        return denied
    return _wrap(lambda: mgr.ask_question(
        wid, agent, question, project_id=b.get("project_id"), user=user))


def _list_questions(wid, query):
    q = query or {}

    def _first(key):
        return (q.get(key) or [None])[0]

    limit = _first("limit")
    try:
        limit = int(limit) if limit else 200
    except (TypeError, ValueError):
        return json_error("Invalid limit", 400)
    return _wrap(lambda: get_workspace_manager().list_collab_messages(
        wid, run_id=_first("run_id"), project_id=_first("project_id"),
        kind=_first("kind"), limit=max(1, min(limit, 500))))


# ── ADR-003 P2：冲突裁决 ─────────────────────────────────────────────


def _list_conflicts(wid, query):
    pid = (query or {}).get("project_id", [None])[0]
    return _wrap(lambda: get_workspace_manager().detect_conflicts(wid, project_id=pid))


def _resolve_conflict(wid, conflict_id, body, handler):
    try:
        cid = int(conflict_id)
    except (TypeError, ValueError):
        return json_error("Invalid conflict_id", 400)
    b = body or {}
    if not b.get("decision"):
        return json_error("Missing decision", 400)

    mgr = get_workspace_manager()
    user, denied = _write_gate(handler, mgr, "裁决冲突")
    if denied:
        return denied
    return _wrap(lambda: mgr.resolve_conflict(
        wid, cid, b.get("decision"), b.get("rationale", ""), user=user))
