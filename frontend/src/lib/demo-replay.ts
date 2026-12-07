/**
 * Static replay data for the /demo page.
 *
 * The page used to animate a hard-coded script.  It now replays a real
 * pipeline run exported by `scripts/export_demo_replay.py` (see
 * `yuleosh.pipeline.replay`).  Everything here is pure data handling so it can
 * be unit-tested without a browser.
 */

export const REPLAY_SCHEMA = "yuleosh-demo-replay/1.0";

export type ReplayStepStatus =
  | "completed"
  | "failed"
  | "skipped"
  | "pending"
  | "running"
  | "not-run";

export type ReplayOutcome = "green" | "unverified" | "red" | "unknown";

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
  source_path?: string;
}

export interface ReplayRun {
  id: string;
  name?: string;
  project: string;
  status: string;
  outcome: ReplayOutcome | string;
  reason?: string;
  created_at?: string | null;
  updated_at?: string | null;
  source_commit?: string | null;
  spec_sha256?: string | null;
  mock_mode?: boolean;
  token_usage_total?: number | null;
}

export interface ReplayGate {
  gate: string;
  name?: string;
  status: string;
  step_keys?: string[];
  advisory?: boolean;
}

export interface ReplayGateSummary {
  schema?: string;
  worst_gate_status?: string;
  gates?: ReplayGate[];
  not_run_gates?: string[];
  stale_gates?: string[];
  [key: string]: unknown;
}

export interface ReplayFileRef {
  url: string;
  sha256: string;
  size?: number;
}

export interface ReplayManifest {
  schema: string;
  base_url: string;
  run: ReplayRun;
  steps: ReplayStep[];
  gates: ReplayGateSummary | null;
  artifacts: Record<string, ReplayArtifact>;
  source_spec: ReplayFileRef | null;
  evidence_pack: ReplayFileRef | null;
  timeline_supported: boolean;
}

const STEP_STATUSES: ReplayStepStatus[] = [
  "completed", "failed", "skipped", "pending", "running", "not-run",
];

/** Validate and normalise a decoded manifest. Throws on an unusable bundle. */
export function parseReplayManifest(raw: unknown): ReplayManifest {
  if (!raw || typeof raw !== "object") {
    throw new Error("回放清单不是 JSON 对象");
  }
  const m = raw as Record<string, unknown>;
  if (m.schema !== REPLAY_SCHEMA) {
    throw new Error(`不支持的回放清单版本: ${String(m.schema)}`);
  }
  const run = m.run as Record<string, unknown> | undefined;
  if (!run || typeof run.id !== "string" || run.id.length === 0) {
    throw new Error("回放清单缺少 run.id");
  }
  if (!Array.isArray(m.steps) || m.steps.length === 0) {
    throw new Error("回放清单缺少步骤数据");
  }

  const steps = m.steps.map((raw_step, i) => {
    if (!raw_step || typeof raw_step !== "object") {
      throw new Error(`第 ${i + 1} 个步骤格式非法`);
    }
    const s = raw_step as Record<string, unknown>;
    const status = String(s.status) as ReplayStepStatus;
    return {
      index: Number(s.index ?? i + 1),
      key: String(s.key ?? ""),
      agent: String(s.agent ?? ""),
      name: String(s.name ?? ""),
      status: STEP_STATUSES.includes(status) ? status : "not-run",
      started_at: (s.started_at as string | null) ?? null,
      completed_at: (s.completed_at as string | null) ?? null,
      errors: Array.isArray(s.errors) ? s.errors.map(String) : [],
      artifact_ids: Array.isArray(s.artifact_ids) ? s.artifact_ids.map(String) : [],
    } satisfies ReplayStep;
  });

  return {
    schema: REPLAY_SCHEMA,
    base_url: String(m.base_url ?? "/demo-replay"),
    run: {
      ...(run as unknown as ReplayRun),
      id: run.id,
      project: String(run.project ?? ""),
      status: String(run.status ?? ""),
      outcome: String(run.outcome ?? "unknown"),
    },
    steps,
    gates: (m.gates as ReplayGateSummary | null) ?? null,
    artifacts: (m.artifacts as Record<string, ReplayArtifact>) ?? {},
    source_spec: (m.source_spec as ReplayFileRef | null) ?? null,
    evidence_pack: (m.evidence_pack as ReplayFileRef | null) ?? null,
    timeline_supported: Boolean(m.timeline_supported),
  };
}

/** Fetch and validate the manifest. `no-store` so a re-export is visible. */
export async function loadReplayManifest(
  url: string,
  fetchImpl: typeof fetch = fetch,
): Promise<ReplayManifest> {
  const res = await fetchImpl(url, { cache: "no-store" });
  if (!res.ok) {
    throw new Error(`加载回放清单失败: HTTP ${res.status}`);
  }
  return parseReplayManifest(await res.json());
}

/**
 * Deployment base path derived from the current URL.
 * `/demo/` -> `""`, `/yuleOSH/demo/` -> `/yuleOSH`.
 */
export function appBasePath(pathname: string): string {
  const match = /^(.*?)\/demo\/?$/.exec(pathname || "");
  if (!match) return "";
  const base = match[1].replace(/\/+$/, "");
  return base === "/" ? "" : base;
}

/** Join a manifest-relative URL onto the deployment base path. */
export function getReplayArtifactUrl(url: string, base: string): string {
  if (!url) return "";
  if (/^[a-z]+:\/\//i.test(url)) return url;
  const normalized = url.startsWith("/") ? url : `/${url}`;
  return `${base}${normalized}`;
}

/* ─── Stage grouping ─── */

export interface ReplayStage {
  id: string;
  label: string;
  steps: ReplayStep[];
}

const STAGE_LABELS: Record<string, string> = {
  SYS: "系统工程 (SYS)",
  VAL: "确认 (VAL)",
  MAN: "管理过程 (MAN)",
  ACQ: "采购 (ACQ)",
  REU: "复用 (REU)",
  PIM: "过程改进 (PIM)",
  HWE: "硬件 (HWE)",
  MLE: "机器学习 (MLE)",
  SUP: "支持过程 (SUP)",
  SPL: "产品发布 (SPL)",
};

const OTHER_STAGE = "OTHER";

function stageIdFor(step: ReplayStep): string {
  const match = /\(([A-Z]{2,3})\.\d+\)/.exec(step.name);
  return match ? match[1] : OTHER_STAGE;
}

/** Group steps by ASPICE process area, preserving first-seen order. */
export function groupReplaySteps(steps: ReplayStep[]): ReplayStage[] {
  const order: string[] = [];
  const buckets = new Map<string, ReplayStep[]>();
  for (const step of steps) {
    const id = stageIdFor(step);
    if (!buckets.has(id)) {
      buckets.set(id, []);
      order.push(id);
    }
    buckets.get(id)!.push(step);
  }
  return order.map((id) => ({
    id,
    label: id === OTHER_STAGE ? "综合 / 其他" : (STAGE_LABELS[id] ?? id),
    steps: buckets.get(id)!,
  }));
}

/* ─── Timeline ─── */

export interface ReplayTimelineSpan {
  index: number;
  key: string;
  /** Seconds since the earliest step started. */
  start: number;
  end: number;
  status: ReplayStepStatus;
}

export interface ReplayTimeline {
  duration: number;
  spans: ReplayTimelineSpan[];
}

/**
 * Build a playback timeline from recorded timestamps.
 * Returns null when no step has a usable interval, so the UI can disable
 * auto-play instead of inventing durations.
 */
export function buildReplayTimeline(steps: ReplayStep[]): ReplayTimeline | null {
  const raw: Array<{ step: ReplayStep; start: number; end: number }> = [];
  for (const step of steps) {
    if (!step.started_at || !step.completed_at) continue;
    const start = Date.parse(step.started_at);
    const end = Date.parse(step.completed_at);
    if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) continue;
    raw.push({ step, start, end });
  }
  if (raw.length === 0) return null;

  const origin = Math.min(...raw.map((r) => r.start));
  const finish = Math.max(...raw.map((r) => r.end));
  if (!(finish > origin)) return null;

  return {
    duration: (finish - origin) / 1000,
    spans: raw.map(({ step, start, end }) => ({
      index: step.index,
      key: step.key,
      start: (start - origin) / 1000,
      end: (end - origin) / 1000,
      status: step.status,
    })),
  };
}

/**
 * Display status of a step at `elapsedSeconds` into the replay:
 * pending before it starts, running inside its window, final status after.
 */
export function replayStepStatusAt(
  step: ReplayStep,
  timeline: ReplayTimeline | null,
  elapsedSeconds: number,
): ReplayStepStatus {
  if (step.status === "not-run") return "not-run";
  if (step.status === "pending" || step.status === "running") return "pending";
  if (!timeline) return step.status;
  const span = timeline.spans.find((s) => s.key === step.key);
  if (!span) return step.status;
  if (elapsedSeconds < span.start) return "pending";
  if (elapsedSeconds >= span.end) return step.status;
  return "running";
}

/* ─── Presentation helpers ─── */

export function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0.0s";
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const m = Math.floor(seconds / 60);
  const s = seconds - m * 60;
  return `${m}m ${s.toFixed(1)}s`;
}

export function statusLabel(status: ReplayStepStatus): string {
  switch (status) {
    case "completed": return "完成";
    case "failed": return "失败";
    case "skipped": return "跳过";
    case "running": return "运行中";
    case "pending": return "待运行";
    default: return "未运行";
  }
}

export interface OutcomeMeta {
  label: string;
  tone: "green" | "amber" | "red" | "slate";
}

/** Map the run-level verdict to a badge. Never upgrades "unverified". */
export function outcomeMeta(outcome: string): OutcomeMeta {
  switch (outcome) {
    case "green": return { label: "已通过 · GREEN", tone: "green" };
    case "unverified": return { label: "未验证 · UNVERIFIED", tone: "amber" };
    case "red": return { label: "未通过 · RED", tone: "red" };
    default: return { label: "未知 · UNKNOWN", tone: "slate" };
  }
}
