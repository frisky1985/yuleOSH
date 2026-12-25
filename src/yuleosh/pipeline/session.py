#!/usr/bin/env python3

# @req RS-001  @req SWR-001.1
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""
Pipeline Session — session state management and persistence.

Exports:
  PipelineSession — session data, step tracking, disk persistence
  PipelineStepError — hard-failure exception (stops pipeline)

Zero dependency on other pipeline modules.  Only depends on stdlib.
"""

import json
import logging
import os
import sys
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from uuid import uuid4

log = logging.getLogger("pipeline.session")


# ------------------------------------------------------------------
# Store reference (lazy init — only when store module is available)
# ------------------------------------------------------------------

try:
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
    from store import Store
    _store = Store()
except Exception as e:
    logging.getLogger("pipeline.session").warning("Store init failed: %s", e)
    _store = None
finally:
    # Keep sys.path clean — remove the temp insertion
    _p = os.path.join(os.path.dirname(__file__), "..")
    while _p in sys.path:
        sys.path.remove(_p)


# ------------------------------------------------------------------
# Exception — no silent degradation
# ------------------------------------------------------------------

class PipelineStepError(RuntimeError):
    """Raised when a pipeline step encounters a hard failure.

    Replaces silent degradation (try/except/pass) with an explicit,
    interruptible error that stops the pipeline.
    """


# ------------------------------------------------------------------
# Sessions root resolution
# ------------------------------------------------------------------

def resolve_sessions_root() -> Path:
    """Return the root directory that holds one folder per run.

    Precedence:

      1. ``OSH_SESSIONS_DIR`` — explicit override, independent of
         ``OSH_HOME``.  Two uses: keep run evidence on a separate volume
         from the code (storage sizing), and keep the test suite from
         writing into the repository's own ``.osh/sessions``.
      2. ``<OSH_HOME>/.osh/sessions`` — the historical default.  ``OSH_HOME``
         falls back to ``"."`` (cwd).

    Callers must keep ``<root>/<run_id>`` two levels below a project
    directory, because ``to_dict`` reverse-derives ``project_dir`` by
    walking up three parents.
    """
    explicit = os.environ.get("OSH_SESSIONS_DIR", "").strip()
    if explicit:
        return Path(explicit)
    return Path(os.environ.get("OSH_HOME", ".")) / ".osh" / "sessions"


# ------------------------------------------------------------------
# Session
# ------------------------------------------------------------------

class PipelineSession:
    """Represents a running pipeline session."""

    def __init__(
        self,
        name: str,
        spec_path: str,
        llm_client: Callable | None = None,
        agent_constraints: str | None = None,
        development_mode: str | None = None,
        config: dict | None = None,
        org_id: int = 0,
        user_id: int | None = None,
        user_email: str | None = None,
        run_id: str | None = None,
    ):
        self.name = name
        self.spec_path = str(Path(spec_path).resolve())
        self.project_dir = str(Path(os.environ.get("OSH_HOME", ".")).resolve())
        # AUD-ASPICE-001 NC-01: 评审 → 生产者返工轮次台账
        # {review_step_key: rounds_used}
        self.rework_rounds: dict[str, int] = {}
        # AUD-ASPICE-001 NC-03: 验证独立性台账
        # {step_key: {level: isolated|degraded|none, channel, reason, ...}}
        self.verification_independence: dict = {}
        # Portal 方案 B (2026-08-10): 消费计量归属组织（JWT org_id，CLI 默认 0）。
        self.org_id: int = org_id
        # Phase 9 (2026-08-10): 用户归因 + run 唯一标识。
        #   user_id/user_email — 触发用户（JWT 上下文；CLI 为 None）。
        #   run_id — 每次运行唯一（uuid4 hex 短码），目录命名以此为准，
        #     根治同名 pipeline 跨用户/跨次覆盖 session.json 的问题。
        self.user_id: int | None = user_id
        self.user_email: str | None = user_email
        self.run_id: str = run_id or uuid4().hex[:12]
        self.created_at = datetime.now().isoformat()
        self.updated_at = self.created_at
        self.status = "created"  # created -> running -> completed | failed
        self.current_step = 0
        self.steps: list[dict] = []
        self.artifacts: dict = {}
        self.errors: list[str] = []
        self.session_dir = self._ensure_session_dir()
        self.artifacts_dir = str(self.session_dir)
        self.llm_client = llm_client
        # Agent constraints loaded from .yuleosh/agents/ or default spec
        self.agent_constraints = agent_constraints or ""
        # A1-A4 (2026-08-08): per-role agent constraints (role isolation).
        #   agent_constraints_by_role — dict[role, text] scanned from
        #     .yuleosh/agents/*.md (see yuleosh.agent_registry).  Empty
        #     dict means "legacy path" (use self.agent_constraints).
        #   agent_shared_baseline — role-agnostic minimal safety baseline
        #     injected alongside the current step's role constraints.
        self.agent_constraints_by_role: dict = {}
        self.agent_shared_baseline: str = ""
        # Token usage tracking across all steps
        self.token_usage_total: int = 0
        self.token_usage_steps: list[dict] = []
        # D2 (2026-08-19): 并行组执行时多线程同时累加 token usage —
        # += 是读-加-写三步非原子, 需要锁保护。
        self._usage_lock = threading.RLock()
        # 2026-09-13: 步骤状态落盘需要跨线程串行化。D2 并行组内多个 worker
        # 线程会并发调用 start_step/complete_step → 并发写同一个 session.json,
        # 不加锁会出现半截 JSON / 互相覆盖。用独立 RLock 保护 _save 的磁盘写入。
        self._save_lock = threading.RLock()
        # D3 codegen: "planning" (default) or "generate-code".
        # Accepts None (default planning), "generate-code", or "planning".
        self.development_mode: str | None = development_mode
        # Arbitrary session config (e.g. {"codegen": {...}}).
        self.config: dict = config or {}
        # Mock mode flag — set by run_pipeline(..., mock=True).
        # When True, LLM outputs are placeholders and code-quality gates
        # (coverage, critical safety) SHALL skip real scanning.
        self.mock_mode: bool = False
        # 门禁结论 (2026-09-23): run 级判定 —
        #   {outcome: green|unverified|red, reason, worst_gate_status,
        #    blocking_gates}
        # 由 orchestrator 在 gate-summary 写盘后调用
        # gates.classify_run_outcome 写入。落盘后 API/dashboard 可读, 避免
        # "步骤全 completed 即视为全绿" (run 57fa80e754ed 的失效模式)。
        self.gate_verdict: dict | None = None
        # 方向2 (2026-08-11): diff 裁剪决策（OSH_DIFF_SKIP=1 时由 orchestrator 写入）
        # G2: skip 显式报告 —— 每个决策 {step, reason} 进 session，禁止静默消失。
        self.diff_skip_decisions: list[dict] = []
        # Unified per-run decision view. The 104-step registry remains unchanged;
        # this field records profile/user/diff/resume actions for this run only.
        self.run_plan: dict | None = None
        # 9.3.1 (2026-08-19 第九轮): 上下文安全强制化 — context_guard 水位
        # 检查结果（normal/reference/over_limit + 估算 tokens + 触发原因）。
        # 由 stages/llm.py _call_llm 写入, 报告 JSON 可见, 不静默降质。
        self.context_guard: dict | None = None
        # B1/B2 (2026-08-08): current step context — set by
        # agent_checkpoint._make_session_factory / subprocess worker so
        # handlers can read which step they're running as.  Declared here
        # for type-checker cleanliness (assigned dynamically otherwise).
        self.step_id: str = ""
        self.step_name: str = ""
        self.agent: str = ""
        # B2-2 (2026-08-08): artifact consistency markers —
        # {artifact_key: "missing"|"empty"} set by set_artifact soft check.
        self.artifact_missing: dict = {}
        # 方案 A (2026-08-07): pipeline knowledge injection state.
        # pipeline_knowledge_step_key — current step key (set by orchestrator).
        # pipeline_knowledge_config — cached .yuleosh/pipeline-knowledge.yaml.
        self.pipeline_knowledge_step_key: str = ""
        # 断点续跑 (2026-08-12): --from-step N 时记录起点 (0 = 从头跑)。
        self.from_step: int = 0
        # Type is yuleosh.pipeline.knowledge_injection.PipelineKnowledgeConfig
        # (avoid import cycle; cached by _call_llm on first use).
        self.pipeline_knowledge_config: object = None
        # ── LLM 调用溯源（provenance）──
        # llm_calls — 每次 LLM 调用一条记录（模型/参数/prompt 摘要/输出摘要/
        #   用量/耗时/状态 + 哈希链）；默认档只记录，严格档据此 fail-closed。
        # llm_artifact_bindings — 产物 → 产生它的调用的 SHA-256 绑定。
        # llm_provenance_policy — 本轮策略 {mode: record|strict, source, params}，
        #   由 orchestrator 在开跑前解析并写入（见 pipeline.llm_provenance）。
        self.llm_calls: list[dict] = []
        self.llm_artifact_bindings: list[dict] = []
        self.llm_provenance_policy: dict | None = None
        # D2 并行组: 多 worker 并发记录 provenance，需独立锁保护。
        self._provenance_lock = threading.RLock()

    def _ensure_session_dir(self) -> Path:
        """Ensure the session directory exists and return its path.

        Phase 9 (2026-08-10): directory is named by run_id (unique per run)
        instead of pipeline name — two runs of the same pipeline (or by two
        users) no longer overwrite each other's session.json.

        Root resolution lives in ``resolve_sessions_root`` so this and
        ``engine.subprocess_executor._resolve_session_dir`` cannot drift.
        """
        sdir = resolve_sessions_root() / self.run_id
        sdir.mkdir(parents=True, exist_ok=True)
        return sdir

    def add_step(self, step_name: str, agent: str, action: str) -> dict:
        """Add a new step to the pipeline and return it."""
        step = {
            "step": len(self.steps) + 1,
            "name": step_name,
            "agent": agent,
            "action": action,
            "status": "pending",
            "started_at": None,
            "completed_at": None,
            "output_path": None,
            "errors": [],
        }
        self.steps.append(step)
        return step

    def start_step(self, step_idx: int) -> None:
        """Mark a step as running and record the start timestamp."""
        if step_idx < len(self.steps):
            self.steps[step_idx]["status"] = "running"
            self.steps[step_idx]["started_at"] = datetime.now().isoformat()
            self.current_step = step_idx
            # 2026-09-13: 落盘。否则 session.json 在运行期间不更新, 前端 1s 轮询
            # 永远读到旧 current_step, 看板「当前正在跑」横幅无法实时推进。
            self._save(persist=True)

    def complete_step(self, step_idx: int, output_path: str) -> None:
        """Mark a step as completed with its output path."""
        if step_idx < len(self.steps):
            self.steps[step_idx]["status"] = "completed"
            self.steps[step_idx]["completed_at"] = datetime.now().isoformat()
            self.steps[step_idx]["output_path"] = output_path
            self.updated_at = datetime.now().isoformat()
            # 2026-09-13: 落盘, 与 start_step 一致, 让前端轮询看到步骤推进。
            self._save(persist=True)

    def fail_step(self, step_idx: int, error: str) -> None:
        """Fail a step, record the error, and set session status to failed."""
        if step_idx < len(self.steps):
            self.steps[step_idx]["status"] = "failed"
            self.steps[step_idx]["completed_at"] = datetime.now().isoformat()
            self.steps[step_idx]["errors"].append(error)
            self.errors.append(error)
            self.status = "failed"
            self.updated_at = datetime.now().isoformat()
            self._save()

    def set_artifact(self, key: str, path: str) -> None:
        """Register a generated artifact and persist session state.

        B2-2 (2026-08-08): consistency check — a registered artifact whose
        file is missing or empty is flagged (non-fatal warning + marker).
        Hard enforcement lives in CheckpointEngine (step FAILED); this is a
        soft check so orchestrator-path callers aren't broken by missing
        files that later steps may legitimately generate.
        """
        self.artifacts[key] = str(path)
        # B2-2 soft check: flag missing/empty artifacts without raising.
        _ap = Path(str(path))
        if not _ap.exists():
            self.artifact_missing[key] = "missing"
        elif _ap.stat().st_size == 0:
            self.artifact_missing[key] = "empty"
        else:
            self.artifact_missing.pop(key, None)
        self._save(persist=False)

    def add_token_usage(self, step_key: str, usage: dict) -> None:
        """Thread-safe token usage accumulation (D2 parallel groups).

        并行组执行时多个 worker 线程同时调用; ``+=`` 与 ``append`` 需要
        原子性 — 用 _usage_lock 保护, 防止丢失更新/交叉写入。
        """
        with self._usage_lock:
            self.token_usage_total += int(usage.get("total_tokens", 0) or 0)
            self.token_usage_steps.append({"step": step_key, "usage": usage})

    def _save(self, persist: bool = True) -> None:
        """Persist session state to disk (JSON) and SQLite store.

        Args:
            persist: If True, write to disk & store.  Set False for
                     intermediate calls to avoid file I/O churn.
        """
        if not persist:
            return
        # 2026-09-13: 跨线程串行化磁盘写入 (D2 并行组并发 _save 同一文件)。
        with self._save_lock:
            data = self.to_dict()
            with open(self.session_dir / "session.json", "w") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        # Also persist to SQLite
        if _store:
            try:
                _store.save_pipeline(self.name, data)
            except Exception as e:
                log.warning(f"Store save_pipeline failed (non-fatal): {e}")

    def to_dict(self) -> dict:
        """Serialize session to a dictionary for storage."""
        # project_dir: 由 session_dir 反推 (<project_dir>/.osh/sessions/<id>
        # 上溯 3 级)。让会话自带项目归属，供 dashboard 按项目聚合最新结果，
        # 不依赖 spec_path 推断或 SSE stats_by_project 事件。
        try:
            project_dir = str(Path(self.session_dir).resolve().parent.parent.parent)
        except (OSError, ValueError):
            project_dir = None
        from yuleosh.pipeline.activity_results import build_activity_results

        activity_results = [
            result.to_dict()
            for result in build_activity_results(
                self.steps,
                getattr(self, "verification_independence", {}),
                self.artifacts,
                diff_skip_decisions=getattr(self, "diff_skip_decisions", []),
                run_plan=getattr(self, "run_plan", None),
            )
        ]
        return {
            "name": self.name,
            "run_id": self.run_id,
            "project_dir": project_dir,
            "spec_path": self.spec_path,
            "status": self.status,
            "current_step": self.current_step,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "steps": self.steps,
            "artifacts": self.artifacts,
            "errors": self.errors,
            "org_id": self.org_id,
            "user_id": self.user_id,
            "user_email": self.user_email,
            "token_usage_total": self.token_usage_total,
            "token_usage_steps": self.token_usage_steps,
            # Evidence-chain provenance (2026-09-03): a mock run produces
            # placeholder artifacts.  Without this flag a consumer of the
            # evidence pack cannot tell mock output from a real LLM run.
            "mock_mode": bool(getattr(self, "mock_mode", False)),
            # Gate verdict (2026-09-23): the run-level conclusion derived from
            # gate evidence, not from "every step finished".  None means the
            # pipeline has not reached the gate-summary stage yet.
            "gate_verdict": getattr(self, "gate_verdict", None),
            # Verification independence ledger (AUD-ASPICE-001 NC-03):
            # per-step {level: isolated|degraded|none}.  ASPICE assessors need
            # this to judge whether verification was independent.
            "verification_independence": getattr(
                self, "verification_independence", {}
            ),
            # Derived ASPICE activity view; execution facts remain in steps/ledger.
            "activity_results": activity_results,
            "run_plan": getattr(self, "run_plan", None),
            # LLM 调用溯源（provenance）：记录 + 产物绑定的可审计快照。
            # 侧车文件同内容写在 <session_dir>/llm-provenance.json，供离线对账。
            "llm_provenance": {
                "policy": getattr(self, "llm_provenance_policy", None),
                "calls": getattr(self, "llm_calls", []) or [],
                "artifact_bindings": getattr(self, "llm_artifact_bindings", []) or [],
            },
        }


# ------------------------------------------------------------------
# Store reference (populated by the first importer that sets it up)
# ------------------------------------------------------------------

