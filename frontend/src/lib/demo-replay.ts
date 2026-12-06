/**
 * demo-replay — 真实运行回放的前端数据层。
 *
 * 唯一读取方，与后端 src/yuleosh/pipeline/replay.py 写出的 manifest 契约同步
 * （schema yuleosh-demo-replay/1.0）。不依赖后端 API：manifest 与产物都是静态
 * 文件，部署在 <base>/demo-replay/ 下，离线即可回放。
 */

export const REPLAY_SCHEMA = "yuleosh-demo-replay/1.0";
export const REPLAY_PREFIX = "/demo-replay";
export const MANIFEST_PATH = `${REPLAY_PREFIX}/manifest.json`;

export type ReplayStepStatus = "completed" | "failed" | "skipped" | "not-run";
export type ReplayPlaybackStatus = ReplayStepStatus | "pending" | "running";

export interface ReplayStep {
  index: number;
  key: string;
  agent: string;
  name: string;
  status: ReplayStepStatus;
  started_at: string | null;
  completed_at: string | null;
  errors: string[];
  artifact_ids: string[];
}

export interface ReplayArtifact {
  url: string;
  size: number;
  sha256: string;
  source_path: string;
}

export interface ReplayRun {
  id: string;
  project: string;
  status: string | null;
  outcome: string | null;
  created_at: string | null;
  updated_at: string | null;
  source_commit: string | null;
  spec_sha256: string | null;
}

export interface ReplayManifest {
  schema: typeof REPLAY_SCHEMA;
  run: ReplayRun;
  steps: ReplayStep[];
  gates: Record<string, unknown>;
  artifacts: Record<string, ReplayArtifact>;
  source_spec: { url: string; sha256: string };
  evidence_pack: { url: string; sha256: string };
  timeline_supported: boolean;
}

export interface ReplayGroup {
  label: string;
  steps: ReplayStep[];
}

export interface TimelineStep {
  index: number;
  startMs: number | null;
  endMs: number | null;
  status: ReplayStepStatus;
}

export interface ReplayTimeline {
  supported: boolean;
  totalMs: number;
  steps: TimelineStep[];
}

// ──────────────────────────────────────────────────────────────────────
// 路径前缀：兼容根路径部署与 /yuleOSH 子路径部署
// ──────────────────────────────────────────────────────────────────────

/**
 * 推导应用的 base 前缀。demo 页位于 <base>/demo/（trailingSlash），
 * 因此把路径末尾的 /demo（可选尾斜杠）去掉即为 base。
 *   /demo/        → ""
 *   /yuleOSH/demo → "/yuleOSH"
 */
export function appBasePath(pathname?: string): string {
  const p = pathname ?? (typeof window !== "undefined" ? window.location.pathname : "/");
  const m = p.match(/^(.*?)\/demo\/?$/);
  return m ? m[1] : "";
}

/** 把 manifest 里的 /demo-replay/... 相对根 URL 拼上当前 base。 */
export function getReplayArtifactUrl(url: string, base?: string): string {
  const b = base ?? appBasePath();
  return `${b}${url}`;
}

// ──────────────────────────────────────────────────────────────────────
// 解析与加载
// ──────────────────────────────────────────────────────────────────────

export function parseReplayManifest(raw: unknown): ReplayManifest {
  if (!raw || typeof raw !== "object") {
    throw new Error("replay manifest 不是对象");
  }
  const obj = raw as Record<string, unknown>;
  if (obj.schema !== REPLAY_SCHEMA) {
    throw new Error(`replay schema 不匹配: ${String(obj.schema)}（期望 ${REPLAY_SCHEMA}）`);
  }
  if (!Array.isArray(obj.steps) || obj.steps.length === 0) {
    throw new Error("replay manifest 缺少 steps");
  }
  const run = obj.run as Record<string, unknown> | undefined;
  if (!run || typeof run.id !== "string") {
    throw new Error("replay manifest 缺少 run.id");
  }
  return obj as unknown as ReplayManifest;
}

export async function loadReplayManifest(
  fetchImpl?: (url: string, init?: RequestInit) => Promise<{ ok: boolean; json: () => Promise<unknown> }>,
  base?: string,
): Promise<ReplayManifest> {
  const url = getReplayArtifactUrl(MANIFEST_PATH, base);
  const doFetch = fetchImpl ?? ((u: string, init?: RequestInit) => fetch(u, init));
  // 不缓存：重新导出后必须拿到最新 manifest
  const res = await doFetch(url, { cache: "no-store" });
  if (!res.ok) {
    throw new Error(`加载 replay manifest 失败: ${url}`);
  }
  return parseReplayManifest(await res.json());
}

// ──────────────────────────────────────────────────────────────────────
// 阶段分组：按步骤名里的 ASPICE 过程标签 (SYS.x / SWE.x / ...) 分组
// ──────────────────────────────────────────────────────────────────────

const PROCESS_LABELS: Record<string, string> = {
  SYS: "系统工程 (SYS)",
  SWE: "软件工程 (SWE)",
  SUP: "支持过程 (SUP)",
  MAN: "管理过程 (MAN)",
  ACQ: "采购 (ACQ)",
  REU: "复用 (REU)",
  HWE: "硬件 (HWE)",
  MLE: "机器学习 (MLE)",
  PIM: "过程改进 (PIM)",
  SPL: "产品发布 (SPL)",
  VAL: "确认 (VAL)",
};

const TAG_RE = /\(([A-Z]+)\.\d+\)/;

export function groupReplaySteps(steps: ReplayStep[]): ReplayGroup[] {
  const groups: ReplayGroup[] = [];
  const indexOf = new Map<string, number>();
  for (const step of steps) {
    const m = step.name.match(TAG_RE);
    const prefix = m ? m[1] : "OTHER";
    const label = PROCESS_LABELS[prefix] ?? "综合 / 其他";
    let gi = indexOf.get(label);
    if (gi === undefined) {
      gi = groups.length;
      indexOf.set(label, gi);
      groups.push({ label, steps: [] });
    }
    groups[gi].steps.push(step);
  }
  return groups;
}

// ──────────────────────────────────────────────────────────────────────
// 时间线与回放游标状态机
// ──────────────────────────────────────────────────────────────────────

function tsToMs(ts: string | null): number | null {
  if (!ts) return null;
  const n = Date.parse(ts);
  return Number.isNaN(n) ? null : n;
}

export function buildReplayTimeline(manifest: ReplayManifest): ReplayTimeline {
  const starts: number[] = [];
  const tlSteps: TimelineStep[] = manifest.steps.map((s) => {
    const startMs = tsToMs(s.started_at);
    const endMs = tsToMs(s.completed_at);
    if (startMs !== null) starts.push(startMs);
    return { index: s.index, startMs, endMs, status: s.status };
  });

  if (!manifest.timeline_supported || starts.length === 0) {
    return { supported: false, totalMs: 0, steps: tlSteps };
  }
  const runStart = Math.min(...starts);
  let totalMs = 0;
  for (const t of tlSteps) {
    if (t.startMs !== null) t.startMs = t.startMs - runStart;
    if (t.endMs !== null) {
      t.endMs = t.endMs - runStart;
      if (t.startMs !== null && t.endMs < t.startMs) t.endMs = t.startMs;
      if (t.endMs > totalMs) totalMs = t.endMs;
    }
  }
  return { supported: true, totalMs, steps: tlSteps };
}

/**
 * 游标 cursorMs 处某步骤的播放状态：
 *   not-run 步骤恒为 not-run；未到 startMs → pending；区间内 → running；到终态 → 原状态。
 */
export function replayStepStatusAt(
  timeline: ReplayTimeline,
  cursorMs: number,
  stepIndex: number,
): ReplayPlaybackStatus {
  const t = timeline.steps[stepIndex];
  if (!t) return "not-run";
  if (t.startMs === null || t.status === "not-run") return "not-run";
  if (cursorMs < t.startMs) return "pending";
  if (t.endMs !== null && cursorMs < t.endMs) return "running";
  return t.status;
}
