/**
 * collab-timeline — 把 `useWorkspace` 的只读 state 投影成结构化协作时间线（ADR-003 P0）。
 *
 * 约束（见 docs/adr/ADR-003-multi-agent-collaboration-surface.md）：
 *  - 纯函数、无副作用、不新增 SSE：输入只有 `WorkspaceState`，输出 `CollabMessage[]`；
 *  - `text` 由事件字段确定性生成，禁止调用 LLM 生成摘要（保证可复现）；
 *  - 以快照为准：同一 state 重复投影结果完全一致，断线重连不会重复/丢消息；
 *  - `id = ${runId}:${seq}`，可回放去重。
 */
import type { AgentColumn, ActiveRun, WorkspaceState, WorkspaceStep } from "@/lib/use-workspace";

export type CollabMessageKind =
  | "stage_start"
  | "stage_end"
  | "file_produced"
  | "run_done"
  // P1/P2 预留：结构化意图与冲突裁决（P0 投影不会生成）
  | "question"
  | "answer"
  | "interrupt"
  | "reject"
  | "approve"
  | "conflict";

export interface CollabMessage {
  /** `${runId}:${seq}`，用于回放去重与 React key */
  id: string;
  /** 单调递增（1 起），同一 state 下稳定 */
  seq: number;
  actor: string;
  role: string;
  kind: CollabMessageKind;
  /** 步骤终态：passed / failed / skipped；步骤未终态时为 pending / running */
  status?: string;
  /** 产物路径（file_produced 必填） */
  artifactRef?: string;
  /** 证据链 ID（P0 不可解析，留空；P1 问答阶段回填） */
  evidenceId?: string;
  text: string;
  ts: string;
}

export interface CollabTimeline {
  runId: string | null;
  messages: CollabMessage[];
}

const RUN_DONE_STATUSES = new Set(["completed", "passed", "done", "failed"]);
const STEP_DONE_STATUSES = new Set(["passed", "completed", "done"]);
const STEP_SKIPPED = new Set(["skipped"]);
const STEP_FAILED = new Set(["failed"]);

function basename(path: string): string {
  const parts = path.split(/[\\/]/).filter(Boolean);
  return parts.length > 0 ? parts[parts.length - 1] : path;
}

function stepTitle(step: WorkspaceStep): string {
  return step.name || step.stepId || "未命名步骤";
}

function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  return seconds >= 100 ? `${Math.round(seconds)}s` : `${seconds.toFixed(1)}s`;
}

function stepText(actor: string, step: WorkspaceStep): string {
  const title = `「${stepTitle(step)}」`;
  if (STEP_FAILED.has(step.status)) {
    const reason = step.error ? `：${step.error}` : "";
    return `${actor} 判定${title}失败${reason}`;
  }
  if (STEP_SKIPPED.has(step.status)) return `${actor} 跳过${title}`;
  if (STEP_DONE_STATUSES.has(step.status)) {
    const dur = formatDuration(step.durationS);
    return `${actor} 完成${title}${dur ? `（耗时 ${dur}）` : ""}`;
  }
  if (step.status === "running") return `${actor} 开始${title}`;
  return `${actor} 等待${title}执行`;
}

function roleForAgent(agent: string | null, columns: AgentColumn[]): string {
  if (!agent) return "system";
  const hit = columns.find((c) => c.agent === agent);
  return hit?.role ?? "system";
}

/** 步骤 → 一条消息（stage_start / stage_end 按步骤当前状态二选一）。 */
function stepMessage(step: WorkspaceStep, actor: string): Omit<CollabMessage, "id" | "seq"> {
  const kind: CollabMessageKind =
    STEP_DONE_STATUSES.has(step.status) || STEP_FAILED.has(step.status) || STEP_SKIPPED.has(step.status)
      ? "stage_end"
      : "stage_start";
  return {
    actor,
    role: "",
    kind,
    status: step.status,
    text: stepText(actor, step),
    ts: step.completedAt ?? step.startedAt ?? "",
  };
}

/** 收集该 step 的产物（快照 output_path + SSE file_produced 都落在列 artifacts 上）。 */
function artifactsForStep(stepId: string | null, columns: AgentColumn[]): string[] {
  if (!stepId) return [];
  const seen = new Set<string>();
  const paths: string[] = [];
  for (const col of columns) {
    for (const a of col.artifacts) {
      if (a.stepId !== stepId) continue;
      if (seen.has(a.path)) continue;
      seen.add(a.path);
      paths.push(a.path);
    }
  }
  return paths;
}

function runDoneText(run: ActiveRun, stepCount: number, artifactCount: number): string {
  const summary = `共 ${stepCount} 步 · ${artifactCount} 个产物`;
  if (run.status === "completed" || run.status === "passed" || run.status === "done") {
    return `流水线完成（${summary}）`;
  }
  if (run.status === "failed") return `流水线失败（${summary}）`;
  return `流水线结束：${run.status ?? "未知"}（${summary}）`;
}

/**
 * 纯投影：state → 时间线消息。顺序以 `activeRun.steps` 的快照顺序为准，
 * 每条步骤后紧跟它产出的 `file_produced`，最后按需补一条 `run_done`。
 */
export function projectCollabTimeline(state: WorkspaceState): CollabTimeline {
  const run = state.activeRun;
  if (!run) return { runId: null, messages: [] };

  const runId = run.runId;
  const messages: CollabMessage[] = [];
  const known = new Set<string>();
  let artifactTotal = 0;

  const push = (msg: Omit<CollabMessage, "id" | "seq">) => {
    const seq = messages.length + 1;
    messages.push({ ...msg, id: `${runId}:${seq}`, seq });
  };

  for (const step of run.steps) {
    const actor = step.agent ?? "system";
    const role = roleForAgent(step.agent, state.columns);
    push({ ...stepMessage(step, actor), role });
    known.add(step.stepId ?? "");

    for (const path of artifactsForStep(step.stepId, state.columns)) {
      artifactTotal += 1;
      push({
        actor,
        role,
        kind: "file_produced",
        status: step.status,
        artifactRef: path,
        text: `${actor} 产出产物 ${basename(path)}`,
        ts: step.completedAt ?? step.startedAt ?? "",
      });
    }
  }

  // 未挂到具体步骤的产物（step_id 为空）追加在末尾，保证数量与看板一致
  for (const col of state.columns) {
    for (const a of col.artifacts) {
      if (a.stepId && known.has(a.stepId)) continue;
      artifactTotal += 1;
      push({
        actor: col.agent,
        role: col.role,
        kind: "file_produced",
        artifactRef: a.path,
        text: `${col.agent} 产出产物 ${basename(a.path)}`,
        ts: "",
      });
    }
  }

  if (run.status && RUN_DONE_STATUSES.has(run.status)) {
    push({
      actor: "system",
      role: "system",
      kind: "run_done",
      status: run.status,
      text: runDoneText(run, run.steps.length, artifactTotal),
      ts: run.finishedAt ?? "",
    });
  }

  return { runId, messages };
}
