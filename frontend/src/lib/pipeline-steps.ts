/**
 * Shared pipeline-step metadata helpers.
 *
 * The backend `GET /api/v1/pipeline/steps` enriches each step with
 * `phase`, `gate`, and `aspice_process` (see
 * `src/yuleosh/pipeline/step_metadata.py`). This module groups steps into
 * phases for UI display and carries a client-side fallback phase map for
 * resilience against older backends that do not yet return `phase`.
 *
 * Honesty: the phase/ASPICE fields are a traceability aid for grouping,
 * never a compliance claim. The backend ships a `disclaimer` that the UI
 * surfaces verbatim where these fields are shown.
 */

// ─── Types ────────────────────────────────────────────────────────────────

export interface PipelineStep {
  index: number;
  key: string;
  agent: string;
  name: string;
  gate?: string | null;
  gate_name?: string | null;
  advisory?: boolean;
  phase?: string | null;
  phase_name?: string | null;
  phase_order?: number | null;
  aspice_process?: string | null;
  is_custom?: boolean;
}

export interface PhaseGate {
  gate: string;
  name?: string | null;
  step_count: number;
  advisory?: boolean;
  aspice_process?: string | null;
}

export interface PhaseManifest {
  id: string;
  name: string;
  order: number;
  gate_count: number;
  step_count: number;
  gates: PhaseGate[];
}

export interface PipelineStepsResponse {
  steps: PipelineStep[];
  count: number;
  phases?: PhaseManifest[];
  disclaimer?: string;
}

export interface PhaseRef {
  id: string;
  name: string;
  order: number;
}

export interface PhaseGroup<T extends PipelineStep = PipelineStep> {
  id: string;
  name: string;
  order: number;
  steps: T[];
}

// ─── Client-side fallback (mirrors backend PHASES) ────────────────────────
// Used only when a step has no `phase` field, i.e. an older backend.
const GATE_TO_PHASE: Record<string, PhaseRef> = {
  G0: { id: "sys", name: "系统层", order: 1 },
  G1: { id: "req-arch", name: "需求与架构", order: 2 },
  G2: { id: "req-arch", name: "需求与架构", order: 2 },
  G3: { id: "impl", name: "实现与方案评审", order: 3 },
  G4: { id: "impl", name: "实现与方案评审", order: 3 },
  G5: { id: "unit", name: "测试规划与单元验证", order: 4 },
  G6: { id: "unit", name: "测试规划与单元验证", order: 4 },
  G7: { id: "integ", name: "集成与安全门禁", order: 5 },
  G8: { id: "integ", name: "集成与安全门禁", order: 5 },
  G9: { id: "integ", name: "集成与安全门禁", order: 5 },
  G10: { id: "qual", name: "合格性与确认", order: 6 },
  G11: { id: "qual", name: "合格性与确认", order: 6 },
  G12: { id: "mgmt-eng", name: "管理与专项工程", order: 7 },
  G13: { id: "mgmt-eng", name: "管理与专项工程", order: 7 },
  G14: { id: "mgmt-eng", name: "管理与专项工程", order: 7 },
  G15: { id: "mgmt-eng", name: "管理与专项工程", order: 7 },
  G16: { id: "mgmt-eng", name: "管理与专项工程", order: 7 },
  G17: { id: "mgmt-eng", name: "管理与专项工程", order: 7 },
  G18: { id: "mgmt-eng", name: "管理与专项工程", order: 7 },
  G19: { id: "sup-rel", name: "支持过程与发布", order: 8 },
  G20: { id: "sup-rel", name: "支持过程与发布", order: 8 },
  G21: { id: "sup-rel", name: "支持过程与发布", order: 8 },
  G22: { id: "sup-rel", name: "支持过程与发布", order: 8 },
  G23: { id: "sup-rel", name: "支持过程与发布", order: 8 },
  G24: { id: "sup-rel", name: "支持过程与发布", order: 8 },
};

const FALLBACK_PHASE: PhaseRef = { id: "uncategorized", name: "未分组", order: 99 };

// ─── Helpers ──────────────────────────────────────────────────────────────

export function phaseOf(step: PipelineStep): PhaseRef {
  if (step.phase && step.phase_name) {
    return { id: step.phase, name: step.phase_name, order: step.phase_order ?? 99 };
  }
  if (step.gate && GATE_TO_PHASE[step.gate]) return GATE_TO_PHASE[step.gate];
  return FALLBACK_PHASE;
}

/**
 * Group an ordered step list into phases, preserving step order within each
 * phase and phase order by `order`. Works for any subtype of PipelineStep
 * (e.g. demo run-steps that carry a `status`).
 */
export function groupByPhase<T extends PipelineStep>(steps: readonly T[]): PhaseGroup<T>[] {
  const map = new Map<string, PhaseGroup<T>>();
  for (const s of steps) {
    const ph = phaseOf(s);
    let group = map.get(ph.id);
    if (!group) {
      group = { id: ph.id, name: ph.name, order: ph.order, steps: [] };
      map.set(ph.id, group);
    }
    group.steps.push(s);
  }
  return Array.from(map.values()).sort((a, b) => a.order - b.order);
}

/**
 * Build a `step key → phase` lookup from step definitions, so run-time
 * step records (which only carry `step_id`) can be grouped by phase too.
 */
export function phaseLookup(steps: readonly PipelineStep[]): Map<string, PhaseRef> {
  const m = new Map<string, PhaseRef>();
  for (const s of steps) m.set(s.key, phaseOf(s));
  return m;
}
