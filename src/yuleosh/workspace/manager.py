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
from datetime import datetime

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

# ── P1 问答（ADR-003）：确定性、只读、带引用 ──────────────────────────
_CODE_QUESTION_HINTS = ("代码", "生成", "codegen", "护栏", "哪条需求", "为什么这样写", "注解", "实现")
_CODE_ARTIFACT_HINTS = ("generated-code", "codegen-report")
_CITE_LIMIT = {"normal": 8, "reference": 4, "over_limit": 1}
_MAX_QUESTION_LEN = 2000

# ── P2 冲突（ADR-003）：评审结论互斥 → 人工裁决 ────────────────────────
_PASS_VERDICTS = {"passed", "completed", "done"}
_FAIL_VERDICTS = {"failed"}
_REVIEW_STEP_HINT = "review"
_CONFLICT_DECISIONS = ("accept_pass", "accept_fail", "override")


def _review_claims(run: dict | None) -> list[dict]:
    """收集当前 run 里 review 类步骤的结论（只认 pass / fail 两种终态）。"""
    claims: list[dict] = []
    for step in (run or {}).get("steps", []) or []:
        step_id = str(step.get("step_id") or "")
        if _REVIEW_STEP_HINT not in step_id.lower():
            continue
        status = step.get("status")
        if status in _PASS_VERDICTS:
            verdict = "pass"
        elif status in _FAIL_VERDICTS:
            verdict = "fail"
        else:
            continue
        claims.append({
            "agent": step.get("agent"),
            "step_id": step_id,
            "verdict": verdict,
            "artifact": step.get("output_path"),
        })
    return claims


def _claims_signature(claims: list[dict]) -> str:
    return "|".join(sorted(f"{c['step_id']}:{c['verdict']}" for c in claims))


def _conflict_text(claims: list[dict]) -> str:
    def _fmt(verdict: str, label: str) -> str:
        items = [f"{c['agent']}「{c['step_id']}」{label}" for c in claims
                 if c["verdict"] == verdict]
        return "、".join(items)

    return (f"评审结论冲突：{_fmt('pass', '通过')}；{_fmt('fail', '失败')}。"
            "需要人工裁决后才能签批。")


def _load_payload(raw) -> dict:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _payload_field(row: dict, key: str):
    return _load_payload(row.get("payload")).get(key)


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

    # ── P1: 定向单 agent 问答（ADR-003）─────────────────────────────
    #
    # 约束（产品红线：写代码只有 codegen-deploy 一条路）：
    #  - 只回答"当前 run 的可审计记录"，不生成/改写任何代码；
    #  - 回答文案由步骤与工件字段确定性生成，不调用 LLM（可复现、可回放）；
    #  - citations 为空 → grounded=False 且在正文显式标注"无工件依据"；
    #  - 涉及代码的问题，citations 必须含代码/报告工件，否则视为未落地回答；
    #  - 上下文组装走 context_guard，>50% 降级、>80% 只留引用（写回 context_mode）。

    @staticmethod
    def _is_code_artifact(path: str) -> bool:
        p = (path or "").replace("\\", "/")
        return any(h in p for h in _CODE_ARTIFACT_HINTS)

    def _question_context(self, agent: str, steps: list[dict],
                          artifacts: list[dict]) -> str:
        lines = [f"# {agent} 的当前 run 记录"]
        for s in steps:
            line = f"- 步骤：{s.get('name') or s.get('step_id')} | 状态：{s.get('status')}"
            if s.get("error"):
                line += f" | 错误：{s.get('error')}"
            if s.get("output_path"):
                line += f" | 产物：{s.get('output_path')}"
            lines.append(line)
        for a in artifacts:
            lines.append(f"- 工件：{a.get('path')}")
        return "\n".join(lines)

    def ask_question(self, workspace_id: int, agent: str, question: str,
                     project_id=None, user: dict | None = None) -> dict:
        """定向问一个 agent：返回带引用的确定性回答，并把问答对写入审计表。"""
        agent = (agent or "").strip()
        question = (question or "").strip()
        if agent not in AGENT_ROLES:
            raise WorkspaceError("unknown_agent", status=400,
                                 details={"agents": list(AGENT_ROLES)})
        if not question:
            raise WorkspaceError("empty_question", status=400)
        if len(question) > _MAX_QUESTION_LEN:
            raise WorkspaceError("question_too_long", status=400,
                                 details={"max_length": _MAX_QUESTION_LEN})

        ws = self.store.get_workspace(workspace_id)
        if ws is None:
            raise WorkspaceError("workspace_not_found", status=404)
        pid = str(project_id) if project_id else ws.get("active_project_id")
        if pid is None:
            raise WorkspaceError("project_not_in_workspace", status=404)
        self._require_member(workspace_id, pid)

        snap = self.get_snapshot(workspace_id, project_id=pid) or {}
        run = snap.get("active_run")
        run_id = run.get("run_id") if run else None
        role = AGENT_ROLES[agent]
        col = next((c for c in snap.get("columns", []) if c.get("agent") == agent), None)
        steps = list(col.get("steps", [])) if col else []
        artifacts = list(col.get("artifacts", [])) if col else []

        # context_guard：把该角色的记录当作用户上下文估算水位，超阈值不静默截断。
        from yuleosh.agent_registry import AGENT_SAFE_BASELINE
        from yuleosh.pipeline.context_guard import estimate_context_level

        context = self._question_context(agent, steps, artifacts)
        level = estimate_context_level(AGENT_SAFE_BASELINE, f"{question}\n\n{context}")
        context_mode = level.get("mode", "normal")

        # 引用：失败步骤的产物优先，其余按路径稳定排序；数量随水位降级。
        failed_paths = {s.get("output_path") for s in steps if s.get("status") == "failed"}
        ordered = sorted(
            artifacts,
            key=lambda a: (0 if a.get("path") in failed_paths else 1, a.get("path") or ""),
        )
        limit = _CITE_LIMIT.get(context_mode, 4)
        citations = [
            {"artifact": a.get("path"), "evidence_id": None}
            for a in ordered if a.get("path")
        ][:limit]

        is_code_question = any(h in question for h in _CODE_QUESTION_HINTS)
        code_grounded = any(self._is_code_artifact(c["artifact"]) for c in citations)
        grounded = bool(citations) and (code_grounded if is_code_question else True)

        answer = self._compose_answer(
            agent, steps, citations, context_mode, is_code_question, code_grounded,
        )

        actor = (user or {}).get("email") or (user or {}).get("user_id") or "user"
        q_msg = self.store.add_collab_message(
            workspace_id, kind="question", text=question, actor=str(actor),
            role="human", run_id=run_id, project_id=pid,
        )
        a_msg = self.store.add_collab_message(
            workspace_id, kind="answer", text=answer, actor=agent, role=role,
            run_id=run_id, project_id=pid,
            status="grounded" if grounded else "ungrounded",
            artifact_ref=citations[0]["artifact"] if citations else None,
            evidence_id=citations[0]["evidence_id"] if citations else None,
        )
        return {
            "agent": agent,
            "role": role,
            "run_id": run_id,
            "answer": answer,
            "citations": citations,
            "grounded": grounded,
            "code_grounded": code_grounded,
            "context_mode": context_mode,
            "messages": [q_msg, a_msg],
        }

    @staticmethod
    def _compose_answer(agent: str, steps: list[dict], citations: list[dict],
                        context_mode: str, is_code_question: bool,
                        code_grounded: bool) -> str:
        """确定性文案：只复述步骤状态与工件路径，不做推断。"""
        lines = [f"{agent} 基于当前 run 的可审计记录回答："]
        if not steps:
            lines.append("- 该角色在当前 run 中没有执行记录（可能尚未运行或步骤未落到该角色）。")
        for s in steps:
            name = s.get("name") or s.get("step_id") or "未命名步骤"
            line = f"- 「{name}」状态：{s.get('status')}"
            if s.get("error"):
                line += f"，失败原因：{s.get('error')}"
            if s.get("output_path"):
                line += f"，产物：{s.get('output_path')}"
            lines.append(line)
        if citations:
            lines.append("- 依据工件：" + "、".join(c["artifact"] for c in citations))
        else:
            lines.append("- 无工件依据：当前 run 没有该角色可引用的产物，不能据此确认实现细节。")
        if is_code_question and not code_grounded:
            lines.append(
                "- 未找到代码/代码生成报告工件（artifacts/generated-code/** 或 codegen-report.md），"
                "本次回答不构成对生成代码实现的确认；如需逐行解释，请先跑 codegen-deploy。"
            )
        if context_mode != "normal":
            lines.append(f"- 上下文水位：{context_mode}（已按引用方式降级，未静默截断记录）。")
        return "\n".join(lines)

    def list_collab_messages(self, workspace_id: int, run_id: str | None = None,
                             project_id=None, kind: str | None = None,
                             limit: int = 200) -> dict:
        if self.store.get_workspace(workspace_id) is None:
            raise WorkspaceError("workspace_not_found", status=404)
        pid = str(project_id) if project_id else None
        if pid is not None:
            self._require_member(workspace_id, pid)
        return {
            "messages": self.store.list_collab_messages(
                workspace_id, run_id=run_id, project_id=pid, kind=kind, limit=limit,
            )
        }

    # ── P2: 冲突裁决（ADR-003）───────────────────────────────────────
    #
    # 规则（确定性、可审计）：同一 run 内 review 类步骤出现「通过」与「失败」
    # 并存 = 评审结论互斥，必须人工裁决；不让 agent 互吵，裁决记录才是工件。
    # 未裁决（status=open）的冲突会阻断基线签批。

    def detect_conflicts(self, workspace_id: int, project_id=None) -> dict:
        """扫描当前 run 并幂等落一条 conflict 事件；返回全部冲突记录。"""
        ws = self.store.get_workspace(workspace_id)
        if ws is None:
            raise WorkspaceError("workspace_not_found", status=404)
        pid = str(project_id) if project_id else ws.get("active_project_id")
        if pid is None:
            return {"run_id": None, "conflicts": []}
        self._require_member(workspace_id, pid)

        snap = self.get_snapshot(workspace_id, project_id=pid) or {}
        run = snap.get("active_run")
        run_id = (run or {}).get("run_id")
        existing = (self.store.list_collab_messages(
            workspace_id, run_id=run_id, kind="conflict") if run_id else [])

        claims = _review_claims(run)
        if {"pass", "fail"} <= {c["verdict"] for c in claims}:
            signature = _claims_signature(claims)
            if not any(_payload_field(m, "signature") == signature for m in existing):
                self.store.add_collab_message(
                    workspace_id, kind="conflict", actor="system", role="system",
                    run_id=run_id, project_id=pid, status="open",
                    artifact_ref=next(
                        (c["artifact"] for c in claims
                         if c["verdict"] == "fail" and c["artifact"]), None),
                    text=_conflict_text(claims),
                    payload=json.dumps(
                        {"claims": claims, "signature": signature, "resolution": None},
                        ensure_ascii=False),
                )
                existing = self.store.list_collab_messages(
                    workspace_id, run_id=run_id, kind="conflict")
        return {
            "run_id": run_id,
            "conflicts": [self._conflict_view(m) for m in existing],
        }

    def resolve_conflict(self, workspace_id: int, message_id: int, decision: str,
                         rationale: str = "", user: dict | None = None) -> dict:
        """人工裁决：decision ∈ accept_pass / accept_fail / override，必须写理由。"""
        if self.store.get_workspace(workspace_id) is None:
            raise WorkspaceError("workspace_not_found", status=404)
        row = self.store.get_collab_message(int(message_id))
        if row is None or row.get("workspace_id") != workspace_id \
                or row.get("kind") != "conflict":
            raise WorkspaceError("conflict_not_found", status=404)
        if row.get("status") == "resolved":
            raise WorkspaceError("conflict_already_resolved", status=409)
        decision = (decision or "").strip()
        if decision not in _CONFLICT_DECISIONS:
            raise WorkspaceError("invalid_decision", status=400,
                                 details={"allowed": list(_CONFLICT_DECISIONS)})
        rationale = (rationale or "").strip()
        if not rationale:
            raise WorkspaceError("rationale_required", status=400)

        payload = _load_payload(row.get("payload"))
        payload["resolution"] = {
            "by": (user or {}).get("email") or (user or {}).get("user_id") or "user",
            "decision": decision,
            "rationale": rationale,
            "ts": datetime.now().isoformat(),
        }
        updated = self.store.update_collab_message(
            int(message_id), status="resolved",
            payload=json.dumps(payload, ensure_ascii=False))
        return {"conflict": self._conflict_view(updated)}

    @staticmethod
    def _conflict_view(row: dict) -> dict:
        payload = _load_payload(row.get("payload"))
        return {
            **row,
            "claims": payload.get("claims", []),
            "resolution": payload.get("resolution"),
        }


# ── 单例入口 ──────────────────────────────────────────────────────────

_manager: WorkspaceManager | None = None


def get_workspace_manager() -> WorkspaceManager:
    global _manager
    if _manager is None:
        _manager = WorkspaceManager()
    return _manager


def open_conflicts_for_project(project_id: str) -> list[dict]:
    """签批前检查：该项目是否还有未裁决的结论冲突。

    没有 workspace（CLI/历史项目）时不产生冲突，保持既有签批行为不变。
    """
    mgr = get_workspace_manager()
    ws = mgr.store.get_workspace_by_project(str(project_id))
    if ws is None:
        return []
    data = mgr.detect_conflicts(ws["id"], project_id=str(project_id))
    return [c for c in data.get("conflicts", []) if c.get("status") == "open"]
