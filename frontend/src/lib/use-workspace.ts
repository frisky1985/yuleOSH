"use client";

/**
 * useWorkspace — 多智能体协同工作空间的单一状态源（b1）。
 *
 * 与后端 `yuleosh.workspace.manager.WorkspaceManager` 对齐：
 *  - 首屏：`GET /api/v1/workspaces/by-project/{projectId}` 拿快照 → 填 state
 *  - 实时增量：复用 `useRealtimeFeed({ topics: ["pipeline"] })`，把 SSE 帧喂给
 *    与后端 `apply_event` 等价的纯 reducer `applyWorkspaceFrame`，只更新 columns /
 *    activeRun / workspace.status；run_id 不匹配当前 activeRun 的事件原样忽略（非致命）。
 *  - 连接状态横幅：connecting → live（onConnect）/ degraded（onDisconnect）。
 *
 * 看板、未来群聊/画布都只读这一个 state；任何视图不得自建 SSE 或自维护 step 状态
 * （防多处管状态 → 切换冲突）。
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { apiFetch } from "@/lib/api-fetch";
import { friendlyApiError } from "@/lib/api-error-text";
import { useRealtimeFeed, type RealtimeFrame } from "@/lib/use-realtime-feed";

// ── 类型 ──────────────────────────────────────────────────────────────

export type ColumnStatus = "idle" | "running" | "done" | "failed";
export type ConnectionState = "connecting" | "live" | "degraded";

export interface WorkspaceStep {
  stepId: string | null;
  name: string | null;
  agent: string | null;
  status: string;
  startedAt: string | null;
  completedAt: string | null;
  durationS: number;
  error: string | null;
  outputPath: string | null;
}

export interface Artifact {
  path: string;
  name: string;
  stepId: string | null;
  /** 可选的证据行号；未提供时打开文件第 1 行。 */
  line?: number | null;
}

export interface AgentColumn {
  agent: string;
  role: string;
  status: ColumnStatus;
  currentStep: WorkspaceStep | null;
  steps: WorkspaceStep[];
  artifacts: Artifact[];
}

export interface WorkspaceProject {
  projectId: string;
  role: string | null;
  joinedAt: string | null;
  projectName: string | null;
}

export interface ActiveRun {
  runId: string;
  pipelineName: string | null;
  status: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  steps: WorkspaceStep[];
}

export interface WorkspaceInfo {
  id: number;
  name: string;
  status: ColumnStatus;
  memoryBankId: string | null;
  activeProjectId: string | null;
}

export interface WorkspaceState {
  workspace: WorkspaceInfo | null;
  projects: WorkspaceProject[];
  columns: AgentColumn[];
  activeRun: ActiveRun | null;
  activeProjectId: string | null;
  connection: ConnectionState;
  lastEventId: number;
  error: string | null;
  loading: boolean;
  /** 当前写操作标识；所有项目写操作共享，避免并发覆盖快照。 */
  pendingAction: string | null;
  /** 最近一次写操作成功结果。 */
  notice: string | null;
}

// 后端快照（snake_case，由 manager.get_snapshot 输出）
interface BackendColumn {
  agent: string;
  role: string;
  status: string;
  current_step: { step_id: string; name: string; status: string } | null;
  steps: WorkspaceStepSnake[];
  artifacts: { path: string; name: string; step_id: string | null; line?: number | null }[];
}
interface WorkspaceStepSnake {
  step_id: string | null;
  name: string | null;
  agent: string | null;
  status: string;
  started_at: string | null;
  completed_at: string | null;
  duration_s: number;
  error: string | null;
  output_path: string | null;
}
interface BackendSnapshot {
  workspace: {
    id: number;
    name: string;
    status: string;
    memory_bank_id: string | null;
    active_project_id: string | null;
  };
  projects: {
    project_id: string;
    role: string | null;
    joined_at: string | null;
    project_name: string | null;
  }[];
  active_project_id: string | null;
  active_run: {
    run_id: string;
    pipeline_name: string | null;
    status: string | null;
    started_at: string | null;
    finished_at: string | null;
    steps: WorkspaceStepSnake[];
  } | null;
  columns: BackendColumn[];
}

const STEP_RUNNING = new Set(["running"]);
const STEP_DONE = new Set(["passed", "completed", "done"]);
const STEP_FAILED = new Set(["failed"]);

function columnStatus(steps: WorkspaceStep[]): ColumnStatus {
  const statuses = new Set(steps.map((s) => s.status));
  if (setsIntersect(statuses, STEP_FAILED)) return "failed";
  if (setsIntersect(statuses, STEP_RUNNING)) return "running";
  if (
    steps.length > 0 &&
    setsIntersect(statuses, STEP_DONE) &&
    isSubset(statuses, union(STEP_DONE, new Set(["skipped"])))
  ) {
    return "done";
  }
  return "idle";
}

function currentStep(steps: WorkspaceStep[]): WorkspaceStep | null {
  for (const s of steps) {
    if (STEP_RUNNING.has(s.status)) return s;
  }
  const done = steps.filter((s) => STEP_DONE.has(s.status));
  if (done.length > 0) return done[done.length - 1];
  return null;
}

function workspaceStatus(runStatus: string | null | undefined, columns: AgentColumn[]): ColumnStatus {
  if (runStatus === "running") return "running";
  if (runStatus === "failed") return "failed";
  if (runStatus === "completed" || runStatus === "passed" || runStatus === "done") {
    return columns.some((c) => c.status === "failed") ? "failed" : "done";
  }
  return "idle";
}

function setsIntersect(a: Set<string>, b: Set<string>): boolean {
  for (const x of a) if (b.has(x)) return true;
  return false;
}
function isSubset(a: Set<string>, b: Set<string>): boolean {
  for (const x of a) if (!b.has(x)) return false;
  return true;
}
function union(a: Set<string>, b: Set<string>): Set<string> {
  return new Set([...a, ...b]);
}

function normalizeStep(s: WorkspaceStepSnake): WorkspaceStep {
  return {
    stepId: s.step_id ?? null,
    name: s.name ?? null,
    agent: s.agent ?? null,
    status: s.status || "pending",
    startedAt: s.started_at ?? null,
    completedAt: s.completed_at ?? null,
    durationS: typeof s.duration_s === "number" ? s.duration_s : 0,
    error: s.error ?? null,
    outputPath: s.output_path ?? null,
  };
}

/** 把后端 snake_case 快照归一化为前端 state（保留 connection/lastEventId/error/loading）。 */
export function snapshotToState(snap: BackendSnapshot, base: WorkspaceState): WorkspaceState {
  const columns: AgentColumn[] = (snap.columns || []).map((c) => {
    const steps = (c.steps || []).map(normalizeStep);
    return {
      agent: c.agent,
      role: c.role,
      status: (c.status as ColumnStatus) || "idle",
      currentStep: c.current_step
        ? {
            stepId: c.current_step.step_id ?? null,
            name: c.current_step.name ?? null,
            agent: null,
            status: c.current_step.status || "pending",
            startedAt: null,
            completedAt: null,
            durationS: 0,
            error: null,
            outputPath: null,
          }
        : null,
      steps,
      artifacts: (c.artifacts || []).map((a) => ({
        path: a.path,
        name: a.name,
        stepId: a.step_id ?? null,
        line: typeof a.line === "number" && a.line > 0 ? a.line : null,
      })),
    };
  });
  return {
    ...base,
    workspace: snap.workspace
      ? {
          id: snap.workspace.id,
          name: snap.workspace.name,
          status: (snap.workspace.status as ColumnStatus) || "idle",
          memoryBankId: snap.workspace.memory_bank_id ?? null,
          activeProjectId: snap.workspace.active_project_id ?? null,
        }
      : null,
    projects: (snap.projects || []).map((p) => ({
      projectId: p.project_id,
      role: p.role ?? null,
      joinedAt: p.joined_at ?? null,
      projectName: p.project_name ?? null,
    })),
    activeProjectId: snap.active_project_id ?? null,
    activeRun: snap.active_run
      ? {
          runId: snap.active_run.run_id,
          pipelineName: snap.active_run.pipeline_name ?? null,
          status: snap.active_run.status ?? null,
          startedAt: snap.active_run.started_at ?? null,
          finishedAt: snap.active_run.finished_at ?? null,
          steps: (snap.active_run.steps || []).map(normalizeStep),
        }
      : null,
    columns,
    error: null,
  };
}

export function emptyState(): WorkspaceState {
  return {
    workspace: null,
    projects: [],
    columns: [],
    activeRun: null,
    activeProjectId: null,
    connection: "connecting",
    lastEventId: 0,
    error: null,
    loading: true,
    pendingAction: null,
    notice: null,
  };
}

/** 在现有列里反查某个 step_key 归属的 agent（file_produced 不带 agent 时用）。 */
function resolveAgentFromColumns(stepKey: string | null | undefined, columns: AgentColumn[]): string | null {
  if (!stepKey) return null;
  for (const col of columns) {
    if (col.steps.some((s) => s.stepId === stepKey)) return col.agent;
  }
  return null;
}

/**
 * 纯 reducer：把一帧 SSE pipeline 事件投影到 state（与后端 apply_event 对齐）。
 * 未知 / run_id 不匹配事件原样返回（非致命）。
 */
export function applyWorkspaceFrame(state: WorkspaceState, frame: RealtimeFrame): WorkspaceState {
  const payload = (frame?.payload ?? {}) as Record<string, unknown>;
  const kind = typeof payload.kind === "string" ? payload.kind : null;
  if (!kind) return state;

  const runId = typeof payload.run_id === "string" ? payload.run_id : null;
  const activeRun = state.activeRun;
  if (activeRun && runId && runId !== activeRun.runId) {
    return state; // 非当前 active run 的事件 → 忽略
  }

  const columns: AgentColumn[] = state.columns.map((c) => ({
    ...c,
    steps: c.steps.map((s) => ({ ...s })),
    artifacts: c.artifacts.map((a) => ({ ...a })),
  }));
  let newRun: ActiveRun | null = activeRun ? { ...activeRun } : null;
  const newWs = state.workspace ? { ...state.workspace } : null;

  if (kind === "stage_start" || kind === "stage_end") {
    const stepKey = typeof payload.step_key === "string" ? payload.step_key : null;
    const agent =
      (typeof payload.agent === "string" ? payload.agent : null) ||
      resolveAgentFromColumns(stepKey, columns);
    const col = columns.find((c) => c.agent === agent) || null;
    if (col) {
      const existing = col.steps.find((s) => s.stepId === stepKey) || null;
      if (kind === "stage_start") {
        const st: WorkspaceStep = {
          stepId: stepKey,
          name: typeof payload.step_title === "string" ? payload.step_title : null,
          agent: agent,
          status: "running",
          startedAt: null,
          completedAt: null,
          durationS: 0,
          error: null,
          outputPath: null,
        };
        if (existing) {
          Object.assign(existing, st);
        } else {
          col.steps.push(st);
        }
        col.status = "running";
        col.currentStep = {
          stepId: stepKey,
          name: typeof payload.step_title === "string" ? payload.step_title : null,
          agent,
          status: "running",
          startedAt: null,
          completedAt: null,
          durationS: 0,
          error: null,
          outputPath: null,
        };
      } else {
        // stage_end
        if (existing) {
          existing.status = typeof payload.status === "string" ? payload.status : "passed";
          if (typeof payload.error === "string") existing.error = payload.error;
          if (typeof payload.output_path === "string") existing.outputPath = payload.output_path;
          if (typeof payload.completed_at === "string") existing.completedAt = payload.completed_at;
          if (typeof payload.finished_at === "string") existing.completedAt = payload.finished_at;
          if (typeof payload.duration_s === "number") existing.durationS = payload.duration_s;
          if (typeof payload.duration_ms === "number") existing.durationS = payload.duration_ms / 1000;
        }
        col.status = columnStatus(col.steps);
        col.currentStep = currentStep(col.steps);
      }
      if (newRun) newRun.status = "running";
      if (newWs) newWs.status = "running";
    }
  } else if (kind === "run_done") {
    const final = typeof payload.status === "string" ? payload.status : null;
    if (newRun && final) newRun.status = final;
    if (newWs) newWs.status = workspaceStatus(final, columns);
  } else if (kind === "file_produced") {
    const stepKey = typeof payload.step_key === "string" ? payload.step_key : null;
    const agent =
      (typeof payload.agent === "string" ? payload.agent : null) ||
      resolveAgentFromColumns(stepKey, columns);
    const target = agent ? columns.find((c) => c.agent === agent) || null : null;
    if (target) {
      const filePath = typeof payload.file_path === "string" ? payload.file_path : "";
      const line = typeof payload.line === "number" && payload.line > 0 ? payload.line : null;
      target.artifacts.push({ path: filePath, name: filePath, stepId: stepKey ?? null, line });
    }
  }

  return {
    ...state,
    columns,
    activeRun: newRun,
    workspace: newWs,
    lastEventId: typeof frame.id === "number" && frame.id > state.lastEventId ? frame.id : state.lastEventId,
  };
}

// ── Hook ──────────────────────────────────────────────────────────────

export interface UseWorkspaceResult {
  state: WorkspaceState;
  refresh: () => Promise<void>;
  /** 切换当前活动项目（持久化 active_project_id）：PUT active-project */
  selectProject: (projectId: string) => Promise<boolean>;
  /** 纯查看某项目快照（不改持久化 active）：GET projects/{pid} */
  viewProject: (projectId: string) => Promise<void>;
  /** 把已有 project 加入本 workspace：POST projects；重复加入由后端 409 */
  addProject: (projectId: string, name?: string) => Promise<boolean>;
  /** 从本 workspace 移除项目：DELETE projects/{pid} */
  removeProject: (projectId: string) => Promise<boolean>;
}

export function useWorkspace(projectId: string | null | undefined): UseWorkspaceResult {
  const [state, setState] = useState<WorkspaceState>(emptyState);
  // 追踪最新 state，供 actions 读取 workspace.id（避免闭包陈旧 wid）
  const stateRef = useRef(state);
  const pendingRef = useRef<string | null>(null);
  useEffect(() => {
    stateRef.current = state;
  }, [state]);

  const load = useCallback(async () => {
    if (!projectId) {
      setState((s) => ({ ...s, loading: false }));
      return;
    }
    setState((s) => ({ ...s, loading: true, error: null }));
    try {
      const snap = await apiFetch<BackendSnapshot>(`/api/v1/workspaces/by-project/${projectId}`);
      setState((s) => snapshotToState(snap, { ...s, loading: false }));
    } catch (err) {
      setState((s) => ({
        ...s,
        loading: false,
        // v4：502/非 JSON 等网关层错误映射为友好提示（看板「加载失败」）
        error: friendlyApiError(err),
      }));
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const onEvent = useCallback((frame: RealtimeFrame) => {
    setState((prev) => applyWorkspaceFrame(prev, frame));
  }, []);
  const onConnect = useCallback(() => {
    setState((s) => (s.connection === "live" ? s : { ...s, connection: "live" }));
  }, []);
  const onDisconnect = useCallback(() => {
    setState((s) => ({ ...s, connection: "degraded" }));
  }, []);

  useRealtimeFeed({
    topics: ["pipeline"],
    enabled: Boolean(projectId),
    onEvent,
    onConnect,
    onDisconnect,
  });

  // ── v2 actions ────────────────────────────────────────────────────────
  // 成功路径统一用后端返回快照经 snapshotToState 整体替换 state；
  // 失败路径只写 error（不崩、不改现有 state）。
  const fail = useCallback((msg: string) => {
    setState((s) => ({ ...s, error: msg }));
  }, []);
  const replace = useCallback((snap: BackendSnapshot) => {
    setState((s) => snapshotToState(snap, { ...s, loading: false }));
  }, []);
  const workspaceId = () => stateRef.current.workspace?.id ?? null;

  const runMutation = useCallback(
    async (
      action: string,
      notice: string,
      request: (workspaceId: number) => Promise<BackendSnapshot>,
    ): Promise<boolean> => {
      if (pendingRef.current) return false;
      pendingRef.current = action;
      setState((s) => ({ ...s, pendingAction: action, error: null, notice: null }));
      const id = workspaceId();
      if (id == null) {
        pendingRef.current = null;
        setState((s) => ({ ...s, pendingAction: null, error: "工作区未加载" }));
        return false;
      }
      try {
        const snap = await request(id);
        setState((s) => snapshotToState(snap, {
          ...s,
          loading: false,
          pendingAction: null,
          notice,
        }));
        return true;
      } catch (err) {
        setState((s) => ({
          ...s,
          pendingAction: null,
          notice: null,
          error: err instanceof Error ? err.message : String(err),
        }));
        return false;
      } finally {
        pendingRef.current = null;
      }
    },
    [],
  );

  const selectProject = useCallback(
    (projectId: string) => runMutation(
      `select:${projectId}`,
      "已切换当前项目",
      (id) => apiFetch<BackendSnapshot>(`/api/v1/workspaces/${id}/active-project`, {
        method: "PUT",
        body: JSON.stringify({ project_id: projectId }),
      }),
    ),
    [runMutation],
  );

  const viewProject = useCallback(
    async (projectId: string) => {
      const id = workspaceId();
      if (id == null) return fail("工作区未加载");
      try {
        const snap = await apiFetch<BackendSnapshot>(`/api/v1/workspaces/${id}/projects/${projectId}`, {
          method: "GET",
        });
        replace(snap);
      } catch (err) {
        fail(err instanceof Error ? err.message : String(err));
      }
    },
    [fail, replace],
  );

  const addProject = useCallback(
    (projectId: string, name?: string) => runMutation(
      "add",
      "项目已添加到协作空间",
      (id) => {
        const body: Record<string, unknown> = { project_id: projectId };
        if (name) body.name = name;
        return apiFetch<BackendSnapshot>(`/api/v1/workspaces/${id}/projects`, {
          method: "POST",
          body: JSON.stringify(body),
        });
      },
    ),
    [runMutation],
  );

  const removeProject = useCallback(
    (projectId: string) => runMutation(
      `remove:${projectId}`,
      "项目已从协作空间移除",
      (id) => apiFetch<BackendSnapshot>(`/api/v1/workspaces/${id}/projects/${projectId}`, {
        method: "DELETE",
      }),
    ),
    [runMutation],
  );

  return { state, refresh: load, selectProject, viewProject, addProject, removeProject };
}
