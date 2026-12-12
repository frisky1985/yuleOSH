# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Workspace 状态层（b1）：组装看板快照 + 事件投影 reducer。

单一数据源：前端 ``useWorkspace`` 首屏 GET 本模块输出的快照，后续用
``useRealtimeFeed``（SSE pipeline topic）把事件喂给与 ``apply_event``
对齐的前端 reducer。看板、未来群聊/画布都只读这一份 state。
"""
from __future__ import annotations

import json
import logging

from yuleosh.store import Store
from yuleosh.agent_registry import AGENT_ROLES, resolve_agent_for_step
from yuleosh.memory.store import MemoryStore
from yuleosh.memory.banks import BankManager

log = logging.getLogger("yuleosh.workspace")


class WorkspaceError(Exception):
    """语义错误，由 API 层转成对应 HTTP 码（404 / 409 / 400）。"""

    def __init__(self, code: str, status: int = 400,
                 details: dict | None = None, message: str | None = None):
        self.code = code
        self.status = status
        self.details = details or {}
        super().__init__(message or code)


# step.status（engine/checkpoint.py StepStatus）→ 看板列状态归并
_STEP_RUNNING = {"running"}
_STEP_DONE = {"passed", "completed", "done"}
_STEP_FAILED = {"failed"}
_RUN_TO_WS = {"running": "running", "failed": "failed",
              "completed": "done", "passed": "done"}


class WorkspaceManager:
    def __init__(self, store=None, memory_store=None):
        self.store = store if store is not None else Store()
        self.memory = memory_store if memory_store is not None else MemoryStore()
        self.banks = BankManager(self.memory)

    # ── 写入/绑定 ────────────────────────────────────────────────────

    def get_or_create_for_project(self, project_id: int, name: str | None = None) -> dict:
        """幂等：project 首次访问隐式建 workspace 并绑定 role=primary（b1）。"""
        ws = self.store.ensure_workspace_for_project(project_id, name)
        self._ensure_bank(f"ws:{ws['id']}", ws.get("name"))
        return ws

    # ── v2: 多项目成员管理 ───────────────────────────────────────────

    def _members(self, workspace_id: int) -> list[dict]:
        return self.store.list_workspace_projects(workspace_id)

    def _require_member(self, workspace_id: int, project_id) -> None:
        pid = str(project_id)
        if not any(p["project_id"] == pid for p in self._members(workspace_id)):
            raise WorkspaceError("project_not_in_workspace", status=404)

    def _ensure_bank(self, bank_id: str, name: str | None = None) -> None:
        """幂等建 bank 行；失败非致命（看板不受影响）。"""
        try:
            self.banks.ensure(bank_id, name or bank_id)
        except Exception as e:  # noqa: BLE001
            log.warning("ensure bank %s failed (non-fatal): %s", bank_id, e)

    def _ensure_project_bank(self, project_id: str) -> None:
        self._ensure_bank(f"project:{project_id}", f"项目 {project_id} 记忆")

    def _ws_bank(self, workspace_id: int) -> str:
        ws = self.store.get_workspace(workspace_id) or {}
        return ws.get("memory_bank_id") or f"ws:{workspace_id}"

    def add_project(self, workspace_id: int, project_id,
                    name: str | None = None) -> dict:
        pid = str(project_id)
        existing = self.store.get_workspace_by_project(pid)
        if existing is not None:
            if existing["id"] == workspace_id:
                raise WorkspaceError("project_already_member", status=409)
            raise WorkspaceError("project_belongs_to_other", status=409,
                                 details={"other_workspace_id": existing["id"]})
        self.store.add_project_to_workspace(workspace_id, pid, role="member")
        self._ensure_project_bank(pid)
        return self.get_snapshot(workspace_id)

    def remove_project(self, workspace_id: int, project_id) -> dict:
        pid = str(project_id)
        self._require_member(workspace_id, pid)
        persisted = self.store.get_workspace(workspace_id) or {}
        was_active = persisted.get("active_project_id") == pid
        self.store.remove_project_from_workspace(workspace_id, pid)
        if was_active:
            remaining = self._members(workspace_id)
            new_active = None
            primary = next((p for p in remaining if p.get("role") == "primary"), None)
            if primary is not None:
                new_active = primary["project_id"]
            elif remaining:
                new_active = remaining[0]["project_id"]
            self.store.set_active_project(workspace_id, new_active)
        return self.get_snapshot(workspace_id)

    def set_active_project(self, workspace_id: int, project_id) -> dict:
        pid = str(project_id)
        self._require_member(workspace_id, pid)
        self.store.set_active_project(workspace_id, pid)
        return self.get_snapshot(workspace_id)

    # ── v2: 分层记忆（项目记忆 + workspace 共享记忆） ─────────────────

    def get_memory(self, workspace_id: int, project_id) -> dict:
        pid = str(project_id)
        self._require_member(workspace_id, pid)
        ws_bank = self._ws_bank(workspace_id)
        try:
            project = self.memory.list_facts(bank_id=f"project:{pid}", limit=50)
        except Exception as e:  # noqa: BLE001
            log.warning("project memory read failed (non-fatal): %s", e)
            project = []
        try:
            shared = self.memory.list_facts(bank_id=ws_bank, limit=50)
        except Exception as e:  # noqa: BLE001
            log.warning("shared memory read failed (non-fatal): %s", e)
            shared = []
        return {"project": project, "shared": shared}

    def add_memory(self, workspace_id: int, project_id, scope: str,
                   content: str, entity: str = "", category: str = "general",
                   tags: str = "") -> dict:
        if scope not in ("project", "shared"):
            raise WorkspaceError("invalid_scope", status=400)
        if not content or not str(content).strip():
            raise WorkspaceError("empty_content", status=400)
        pid = str(project_id)
        if scope == "project":
            self._require_member(workspace_id, pid)
            bank = f"project:{pid}"
        else:
            # shared：只要 workspace 存在即可（不强制 pid 成员，便于跨项目写共享）
            if self.store.get_workspace(workspace_id) is None:
                raise WorkspaceError("workspace_not_found", status=404)
            bank = self._ws_bank(workspace_id)
        self._ensure_bank(bank)
        return self.memory.remember(
            str(content).strip(), entity=entity, category=category,
            tags=tags, bank_id=bank, source="workspace-ui",
        )

    def share_fact(self, workspace_id: int, project_id, fact_id: int) -> dict:
        pid = str(project_id)
        self._require_member(workspace_id, pid)
        fact = self.memory.get_fact(int(fact_id))
        if fact is None:
            raise WorkspaceError("fact_not_found", status=404)
        ws_bank = self._ws_bank(workspace_id)
        self._ensure_bank(ws_bank)
        return self.memory.remember(
            fact.get("content", ""),
            entity=fact.get("entity", ""),
            category=fact.get("category", "general"),
            tags=fact.get("tags", ""),
            bank_id=ws_bank,
            source=f"shared:project:{pid}#{fact_id}",
        )

    def archive_memory(self, workspace_id: int, project_id, fact_id: int) -> dict:
        """归档一条记忆（v4）：不再参与召回/面板展示，可恢复、不删除。"""
        pid = str(project_id)
        self._require_member(workspace_id, pid)
        fact = self.memory.get_fact(int(fact_id))
        if fact is None:
            raise WorkspaceError("fact_not_found", status=404)
        # 只允许归档本项目 project bank 或本 workspace 共享 bank 的事实，
        # 防止凭 wid/fid 越权归档其它项目的记忆。
        allowed = {f"project:{pid}", self._ws_bank(workspace_id)}
        if fact.get("bank_id") not in allowed:
            raise WorkspaceError("fact_not_in_workspace", status=403)
        archived = self.memory.archive_fact(int(fact_id))
        if archived is None:
            raise WorkspaceError("fact_not_active", status=409)
        return archived

    def restore_memory(self, workspace_id: int, project_id, fact_id: int) -> dict:
        """撤销归档，仅允许恢复本工作区中已归档的事实。"""
        pid = str(project_id)
        self._require_member(workspace_id, pid)
        fact = self.memory.get_fact(int(fact_id))
        if fact is None:
            raise WorkspaceError("fact_not_found", status=404)
        allowed = {f"project:{pid}", self._ws_bank(workspace_id)}
        if fact.get("bank_id") not in allowed:
            raise WorkspaceError("fact_not_in_workspace", status=403)
        if fact.get("status") != "archived":
            raise WorkspaceError("fact_not_archived", status=409)
        restored = self.memory.unarchive_fact(int(fact_id))
        if restored is None:
            raise WorkspaceError("fact_not_archived", status=409)
        return restored

    # ── 快照（看板首屏 + 轮询兜底） ──────────────────────────────────

    def get_snapshot(self, workspace_id: int, project_id=None) -> dict | None:
        ws = self.store.get_workspace(workspace_id)
        if ws is None:
            return None
        projects = self.store.list_workspace_projects(workspace_id)
        member_ids = {p["project_id"] for p in projects}
        persisted_active = ws.get("active_project_id")
        if project_id is not None:
            pid = str(project_id)
            if pid not in member_ids:
                return None
            active_pid = pid
        else:
            active_pid = persisted_active
            if active_pid is None and projects:
                active_pid = projects[0]["project_id"]

        columns = self._empty_columns()
        active_run = None
        ws_status = ws.get("status") or "idle"

        if active_pid is not None:
            run = self.store.get_latest_pipeline_run_for_project(active_pid)
            if run is not None:
                steps = self._parse_snapshot_steps(run.get("snapshot"))
                columns = self._group_steps(steps)
                active_run = {
                    "run_id": run.get("run_id"),
                    "pipeline_name": run.get("pipeline_name"),
                    "status": run.get("status"),
                    "started_at": run.get("started_at"),
                    "finished_at": run.get("finished_at"),
                    "steps": steps,
                }
                ws_status = self._workspace_status(run.get("status"), columns)

        return {
            "workspace": {
                "id": ws["id"],
                "name": ws["name"],
                "status": ws_status,
                "memory_bank_id": ws.get("memory_bank_id"),
                "active_project_id": persisted_active,
            },
            "projects": [
                {
                    "project_id": p["project_id"],
                    "role": p.get("role"),
                    "joined_at": p.get("joined_at"),
                    "project_name": p.get("project_name"),
                }
                for p in projects
            ],
            "active_project_id": active_pid,
            "active_run": active_run,
            "columns": columns,
        }

    # ── 快照组装 helpers ─────────────────────────────────────────────

    def _empty_columns(self) -> list[dict]:
        return [
            {
                "agent": label,
                "role": role,
                "status": "idle",
                "current_step": None,
                "steps": [],
                "artifacts": [],
            }
            for label, role in AGENT_ROLES.items()
        ]

    @staticmethod
    def _parse_snapshot_steps(snapshot) -> list[dict]:
        if not snapshot:
            return []
        try:
            data = json.loads(snapshot) if isinstance(snapshot, str) else snapshot
        except (ValueError, TypeError):
            return []
        return data.get("steps", []) or []

    @staticmethod
    def _agent_for_step(step: dict) -> str | None:
        agent = resolve_agent_for_step(step.get("step_id"))
        return agent or step.get("agent") or None

    def _group_steps(self, steps: list[dict]) -> list[dict]:
        columns = self._empty_columns()
        by_agent = {c["agent"]: c for c in columns}
        for step in steps:
            agent = self._agent_for_step(step)
            col = by_agent.get(agent)
            if col is None:
                continue  # 未知 agent 不硬塞进 8 列
            norm = self._normalize_step(step)
            col["steps"].append(norm)
            if norm["output_path"]:
                col["artifacts"].append({
                    "path": norm["output_path"],
                    "name": norm["name"] or norm["output_path"],
                    "step_id": norm["step_id"],
                })
        for col in columns:
            col["status"] = self._column_status(col["steps"])
            col["current_step"] = self._current_step(col["steps"])
        return columns

    @staticmethod
    def _normalize_step(step: dict) -> dict:
        return {
            "step_id": step.get("step_id"),
            "name": step.get("name"),
            "agent": step.get("agent") or WorkspaceManager._agent_for_step(step),
            "status": step.get("status") or "pending",
            "started_at": step.get("started_at"),
            "completed_at": step.get("completed_at"),
            "duration_s": step.get("duration_s"),
            "error": step.get("error"),
            "output_path": step.get("output_path"),
        }

    @staticmethod
    def _column_status(steps: list[dict]) -> str:
        statuses = {s["status"] for s in steps}
        if statuses & _STEP_FAILED:
            return "failed"
        if statuses & _STEP_RUNNING:
            return "running"
        if steps and (statuses & _STEP_DONE) and statuses <= (_STEP_DONE | {"skipped"}):
            return "done"
        return "idle"

    @staticmethod
    def _current_step(steps: list[dict]) -> dict | None:
        for s in steps:
            if s["status"] in _STEP_RUNNING:
                return {"step_id": s["step_id"], "name": s["name"], "status": s["status"]}
        done = [s for s in steps if s["status"] in _STEP_DONE]
        if done:
            last = done[-1]
            return {"step_id": last["step_id"], "name": last["name"], "status": last["status"]}
        return None

    @staticmethod
    def _workspace_status(run_status, columns) -> str:
        if run_status in ("running",):
            return "running"
        if run_status in ("failed",):
            return "failed"
        if run_status in ("completed", "passed", "done"):
            return "failed" if any(c["status"] == "failed" for c in columns) else "done"
        return "idle"

    # ── 事件投影 reducer（前端 useWorkspace 的 reducer 与此对齐） ───

    def apply_event(self, snapshot: dict, event) -> dict:
        """不可变更新：返回新 snapshot。未知/不匹配事件原样返回（非致命）。"""
        payload = self._event_payload(event)
        kind = payload.get("kind")
        if not kind:
            return snapshot

        run_id = payload.get("run_id")
        active_run = snapshot.get("active_run")
        # 只处理当前 active run 的事件；无 active_run 时只认 run_done 之外忽略
        if active_run and run_id and run_id != active_run.get("run_id"):
            return snapshot

        columns = [
            dict(c, steps=[dict(s) for s in c["steps"]],
                 artifacts=list(c["artifacts"]))
            for c in snapshot.get("columns", [])
        ]
        new_run = dict(active_run) if active_run else None
        new_ws = dict(snapshot.get("workspace", {}))

        if kind in ("stage_start", "stage_end"):
            step_key = payload.get("step_key")
            agent = payload.get("agent") or resolve_agent_for_step(step_key)
            col = next((c for c in columns if c["agent"] == agent), None)
            if col is not None:
                existing = next((s for s in col["steps"] if s["step_id"] == step_key), None)
                if kind == "stage_start":
                    st = {"step_id": step_key, "name": payload.get("step_title"),
                          "agent": agent, "status": "running", "started_at": None,
                          "completed_at": None, "duration_s": 0.0, "error": None,
                          "output_path": None}
                    if existing:
                        existing.update(st)
                    else:
                        col["steps"].append(st)
                    col["status"] = "running"
                    col["current_step"] = {"step_id": step_key,
                                           "name": payload.get("step_title"),
                                           "status": "running"}
                else:  # stage_end
                    if existing is not None:
                        existing["status"] = payload.get("status") or "passed"
                        if payload.get("error") is not None:
                            existing["error"] = payload["error"]
                        if payload.get("output_path") is not None:
                            existing["output_path"] = payload["output_path"]
                        completed_at = payload.get("completed_at") or payload.get("finished_at")
                        if completed_at is not None:
                            existing["completed_at"] = completed_at
                        if payload.get("duration_s") is not None:
                            existing["duration_s"] = payload["duration_s"]
                        elif payload.get("duration_ms") is not None:
                            existing["duration_s"] = payload["duration_ms"] / 1000
                    col["status"] = self._column_status(col["steps"])
                    col["current_step"] = self._current_step(col["steps"])
                if new_run is not None:
                    new_run["status"] = "running"
                new_ws["status"] = "running"

        elif kind == "run_done":
            final = payload.get("status")
            if new_run is not None and final:
                new_run["status"] = final
            new_ws["status"] = self._workspace_status(final, columns)

        elif kind == "file_produced":
            agent = resolve_agent_for_step(payload.get("step_key")) \
                if payload.get("step_key") else None
            target = next((c for c in columns if c["agent"] == agent), None) if agent else None
            if target is not None:
                target["artifacts"].append({
                    "path": payload.get("file_path"),
                    "name": payload.get("file_path"),
                    "step_id": payload.get("step_key"),
                })

        new = dict(snapshot)
        new["columns"] = columns
        new["active_run"] = new_run
        new["workspace"] = new_ws
        return new

    @staticmethod
    def _event_payload(event) -> dict:
        if isinstance(event, dict):
            return event.get("payload", event)
        return getattr(event, "payload", {}) or {}


# ── 单例入口 ──────────────────────────────────────────────────────────

_manager: WorkspaceManager | None = None


def get_workspace_manager() -> WorkspaceManager:
    global _manager
    if _manager is None:
        _manager = WorkspaceManager()
    return _manager
