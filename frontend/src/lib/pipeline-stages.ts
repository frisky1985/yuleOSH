/**
 * Pipeline 阶段聚合
 *
 * 对客户默认只展示 7 个价值阶段；104 个真实步骤作为可下钻的执行清单保留。
 * 阶段按后端真实步骤序号划分，组内顺序即执行顺序。
 */

export interface PipelineStepDef {
  index: number;
  key: string;
  agent: string;
  name: string;
}

export interface StageDefinition {
  id: string;
  label: string;
  description: string;
  icon: string;
  from: number;
  to: number;
}

export interface PipelineStage extends StageDefinition {
  steps: PipelineStepDef[];
}

export const STAGE_DEFINITIONS: StageDefinition[] = [
  {
    id: "requirements",
    label: "需求与系统设计",
    description: "系统需求、架构与 PRD 评审，建立可追踪的需求基线。",
    icon: "📐",
    from: 1,
    to: 12,
  },
  {
    id: "implementation",
    label: "编码实现",
    description: "生成开发计划与代码产物，完成实现预审。",
    icon: "💻",
    from: 13,
    to: 17,
  },
  {
    id: "verification",
    label: "测试与验证",
    description: "生成测试用例，执行单元/集成测试与覆盖率门禁。",
    icon: "🧪",
    from: 18,
    to: 27,
  },
  {
    id: "quality-gates",
    label: "质量门禁",
    description: "关键安全、故障注入、合并门禁与合格性测试。",
    icon: "🚦",
    from: 28,
    to: 31,
  },
  {
    id: "validation",
    label: "产品确认与测量",
    description: "产品确认、测量分析与风险登记。",
    icon: "📊",
    from: 32,
    to: 37,
  },
  {
    id: "process-evidence",
    label: "过程与合规证据",
    description: "ASPICE 支撑过程证据，按项目范围裁剪启用。",
    icon: "🗂️",
    from: 38,
    to: 103,
  },
  {
    id: "delivery",
    label: "证据包与交付",
    description: "汇总产物、报告与审核证据包。",
    icon: "📦",
    from: 104,
    to: Number.MAX_SAFE_INTEGER,
  },
];

export function groupSteps(defs: PipelineStepDef[]): PipelineStage[] {
  const stages: PipelineStage[] = STAGE_DEFINITIONS.map((definition) => ({
    ...definition,
    steps: [],
  }));
  const lastStage = stages[stages.length - 1];

  for (const step of [...defs].sort((a, b) => a.index - b.index)) {
    const stage = stages.find((item) => step.index >= item.from && step.index <= item.to) ?? lastStage;
    stage.steps.push(step);
  }

  return stages.filter((stage) => stage.steps.length > 0);
}
