/**
 * Pipeline 步骤 → V 模型 / ASPICE 展示分组的公共逻辑。
 *
 * 后端 `/api/v1/pipeline/steps` 是唯一事实来源（返回每个 step 的 `phase` 与
 * `aspice`，以及阶段清单 `phases`）。这里的 `FALLBACK_PHASES` 仅用于接口
 * 不可用时的离线展示，顺序必须与 `src/yuleosh/pipeline/step_phases.py` 一致。
 *
 * 分组只影响界面：勾选、重跑、checkpoint 与证据包仍按原始 step key 工作。
 */

export interface PipelinePhase {
  id: string;
  name: string;
  aspice: string;
  branch: "left" | "bottom" | "right" | "support";
}

export const FALLBACK_PHASES: PipelinePhase[] = [
  { id: "sys", name: "系统需求与架构", aspice: "SYS.1–SYS.5", branch: "left" },
  { id: "swe1", name: "软件需求分析", aspice: "SWE.1", branch: "left" },
  { id: "swe2", name: "软件架构设计", aspice: "SWE.2", branch: "left" },
  { id: "swe3", name: "详细设计与实现", aspice: "SWE.3", branch: "left" },
  { id: "swe4", name: "单元验证", aspice: "SWE.4", branch: "bottom" },
  { id: "swe5", name: "集成验证", aspice: "SWE.5", branch: "right" },
  { id: "swe6", name: "合格性测试", aspice: "SWE.6", branch: "right" },
  { id: "val", name: "产品确认", aspice: "VAL.1", branch: "right" },
  { id: "release", name: "发布与报告", aspice: "SPL.2", branch: "right" },
  {
    id: "support",
    name: "管理与支持过程",
    aspice: "MAN / SUP / ACQ / REU / PIM / HWE / MLE",
    branch: "support",
  },
];

const UNMAPPED_PHASE: PipelinePhase = {
  id: "support",
  name: "未分类步骤",
  aspice: "—",
  branch: "support",
};

export interface StepGroup<T> {
  phase: PipelinePhase;
  steps: T[];
}

/**
 * 按阶段分组，阶段顺序固定为 `phases` 的顺序（阶段内部保持传入顺序，
 * 即后端的执行顺序）。未标注或标注了未知阶段的步骤归入 support，
 * 保证任何新步骤都不会从界面上消失。
 */
export function groupSteps<T extends { phase?: string }>(
  steps: T[],
  phases: PipelinePhase[] = FALLBACK_PHASES,
): StepGroup<T>[] {
  const known = new Set(phases.map((p) => p.id));
  const buckets = new Map<string, T[]>();
  for (const step of steps) {
    const id = step.phase && known.has(step.phase) ? step.phase : "support";
    const bucket = buckets.get(id);
    if (bucket) bucket.push(step);
    else buckets.set(id, [step]);
  }

  const groups: StepGroup<T>[] = [];
  for (const phase of phases) {
    const bucket = buckets.get(phase.id);
    if (bucket?.length) {
      groups.push({ phase, steps: bucket });
      buckets.delete(phase.id);
    }
  }
  // 接口只返回了部分阶段时，避免把剩余步骤丢掉
  const leftovers = Array.from(buckets.values()).flat();
  if (leftovers.length > 0) {
    groups.push({ phase: UNMAPPED_PHASE, steps: leftovers });
  }
  return groups;
}

/** 主链（V 模型左右半 + 单元验证 + 发布），demo 只展示这部分。 */
export function isMainChainPhase(phase: PipelinePhase): boolean {
  return phase.branch !== "support";
}
