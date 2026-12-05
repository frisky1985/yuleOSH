import {
  groupSteps,
  type PipelineStage,
  type PipelineStepDef,
} from "@/lib/pipeline-stages";

export const REPLAY_BASE_URL = "/demo-replay";
export const REPLAY_SCHEMA = "yuleosh-demo-replay/1.0";

export interface ReplayStep extends PipelineStepDef {
  status: string;
  started_at: string | null;
  completed_at: string | null;
  errors: string[];
  artifact_ids: string[];
}

export interface ReplayFile {
  name?: string;
  url: string;
  size: number;
  sha256: string;
}

export interface ReplayArtifact extends ReplayFile {
  id: string;
  step_key: string | null;
  name: string;
  source_path: string;
}

export interface ReplayGate {
  gate: string;
  name: string;
  status: string;
  step_keys: string[];
  advisory: boolean;
}

export interface ReplayManifest {
  schema: typeof REPLAY_SCHEMA;
  run: {
    id: string;
    name: string;
    project: string;
    status: string;
    outcome: string;
    reason: string;
    created_at: string | null;
    updated_at: string | null;
    source_commit: string;
    spec_sha256: string | null;
  };
  registry_sha256: string;
  source_spec: ReplayFile;
  timeline_supported: boolean;
  steps: ReplayStep[];
  gates: ReplayGate[];
  gate_verdict: Record<string, unknown>;
  artifacts: ReplayArtifact[];
  evidence_pack: ReplayFile;
  errors: string[];
}

export interface ReplayStage extends Omit<PipelineStage, "steps"> {
  steps: ReplayStep[];
  finalStatus: string;
}

export interface ReplayEvent {
  timeMs: number;
  stepIndex: number;
  kind: "started" | "completed";
}

export interface ReplayTimeline {
  startMs: number;
  endMs: number;
  durationMs: number;
  events: ReplayEvent[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function parseReplayManifest(value: unknown): ReplayManifest {
  if (!isRecord(value) || value.schema !== REPLAY_SCHEMA) {
    throw new Error(`Unsupported replay schema; expected ${REPLAY_SCHEMA}`);
  }
  if (!isRecord(value.run) || typeof value.run.id !== "string" || !value.run.id) {
    throw new Error("Replay manifest is missing a real run id");
  }
  if (!Array.isArray(value.steps) || value.steps.length === 0) {
    throw new Error("Replay manifest has no recorded steps");
  }
  if (!Array.isArray(value.gates) || !Array.isArray(value.artifacts)) {
    throw new Error("Replay manifest is missing gates or artifacts");
  }
  if (!isRecord(value.source_spec) || !isRecord(value.evidence_pack)) {
    throw new Error("Replay manifest is missing source spec or evidence pack metadata");
  }

  const indices = new Set<number>();
  for (const raw of value.steps) {
    if (!isRecord(raw) || typeof raw.index !== "number" || typeof raw.key !== "string") {
      throw new Error("Replay manifest contains an invalid step");
    }
    if (indices.has(raw.index)) {
      throw new Error(`Replay manifest contains duplicate step #${raw.index}`);
    }
    indices.add(raw.index);
  }

  const manifest = value as unknown as ReplayManifest;
  getReplayArtifactUrl(manifest.source_spec);
  getReplayArtifactUrl(manifest.evidence_pack);
  manifest.artifacts.forEach(getReplayArtifactUrl);
  return manifest;
}

export async function loadReplayManifest(
  fetcher: typeof fetch = fetch
): Promise<ReplayManifest> {
  const response = await fetcher(`${REPLAY_BASE_URL}/manifest.json`, { cache: "no-store" });
  if (!response.ok) {
    throw new Error(`Replay manifest HTTP ${response.status}`);
  }
  return parseReplayManifest(await response.json());
}

export function getReplayArtifactUrl(file: ReplayFile): string {
  const url = file?.url;
  if (
    typeof url !== "string" ||
    !url ||
    url.startsWith("/") ||
    url.includes("\\") ||
    !/^[A-Za-z0-9._/-]+$/.test(url) ||
    url.split("/").some((segment) => segment === ".." || segment === ".")
  ) {
    throw new Error("Unsafe replay artifact URL");
  }
  return `${REPLAY_BASE_URL}/${url}`;
}

const FINAL_STATUS_PRIORITY = [
  "failed",
  "stale",
  "retry",
  "warning",
  "skipped",
  "not-run",
  "running",
];

function deriveFinalStatus(steps: ReplayStep[]): string {
  for (const status of FINAL_STATUS_PRIORITY) {
    if (steps.some((step) => step.status === status)) return status;
  }
  return steps.every((step) => step.status === "completed") ? "completed" : "unknown";
}

export function groupReplaySteps(manifest: ReplayManifest): ReplayStage[] {
  return groupSteps(manifest.steps).map((stage) => {
    const steps = stage.steps as ReplayStep[];
    return { ...stage, steps, finalStatus: deriveFinalStatus(steps) };
  });
}

export function buildReplayTimeline(manifest: ReplayManifest): ReplayTimeline | null {
  if (!manifest.timeline_supported) return null;
  const events: ReplayEvent[] = [];

  for (const step of manifest.steps) {
    const needsTimestamps = ["completed", "failed", "skipped"].includes(step.status);
    const startMs = step.started_at ? Date.parse(step.started_at) : Number.NaN;
    const endMs = step.completed_at ? Date.parse(step.completed_at) : Number.NaN;
    if (needsTimestamps && (!Number.isFinite(startMs) || !Number.isFinite(endMs))) {
      return null;
    }
    if (Number.isFinite(startMs)) {
      events.push({ timeMs: startMs, stepIndex: step.index, kind: "started" });
    }
    if (Number.isFinite(endMs)) {
      events.push({ timeMs: endMs, stepIndex: step.index, kind: "completed" });
    }
  }

  if (events.length === 0) return null;
  events.sort((a, b) => a.timeMs - b.timeMs || a.stepIndex - b.stepIndex || a.kind.localeCompare(b.kind));
  const startMs = events[0].timeMs;
  const endMs = events[events.length - 1].timeMs;
  return { startMs, endMs, durationMs: Math.max(0, endMs - startMs), events };
}

export function replayStepStatusAt(step: ReplayStep, cursorMs: number): string {
  const startMs = step.started_at ? Date.parse(step.started_at) : Number.POSITIVE_INFINITY;
  const endMs = step.completed_at ? Date.parse(step.completed_at) : Number.POSITIVE_INFINITY;
  if (cursorMs < startMs) return "not-run";
  if (cursorMs >= endMs) return step.status;
  return "running";
}
