import { groupSteps, STAGE_DEFINITIONS, type PipelineStepDef } from "@/lib/pipeline-stages";

function makeDefs(indices: number[]): PipelineStepDef[] {
  return indices.map((index) => ({
    index,
    key: `step-${index}`,
    agent: "agent",
    name: `步骤 ${index}`,
  }));
}

function allIndices(count = 104): number[] {
  return Array.from({ length: count }, (_, i) => i + 1);
}

describe("groupSteps", () => {
  it("把完整 104 步聚合为 7 个阶段，且不丢步、不重复", () => {
    const stages = groupSteps(makeDefs(allIndices()));

    expect(stages).toHaveLength(7);
    expect(stages.map((s) => s.label)).toEqual([
      "需求与系统设计",
      "编码实现",
      "测试与验证",
      "质量门禁",
      "产品确认与测量",
      "过程与合规证据",
      "证据包与交付",
    ]);
    expect(stages.map((s) => s.steps.length)).toEqual([12, 5, 10, 4, 6, 66, 1]);

    const flattened = stages.flatMap((s) => s.steps.map((step) => step.index));
    expect(flattened).toEqual(allIndices());
    expect(new Set(flattened).size).toBe(104);
  });

  it("按步骤序号升序分组，乱序输入也能稳定归位", () => {
    const stages = groupSteps(makeDefs([13, 1, 104, 28, 38]));

    expect(stages.map((s) => s.id)).toEqual([
      "requirements",
      "implementation",
      "quality-gates",
      "process-evidence",
      "delivery",
    ]);
    expect(stages[0].steps.map((s) => s.index)).toEqual([1]);
    expect(stages[1].steps.map((s) => s.index)).toEqual([13]);
  });

  it("只返回有步骤的阶段，避免展示空阶段", () => {
    const stages = groupSteps(makeDefs([1, 2, 3]));

    expect(stages).toHaveLength(1);
    expect(stages[0].id).toBe("requirements");
  });

  it("超出预定义范围的步骤归入最后一个阶段，避免静默丢弃", () => {
    const stages = groupSteps(makeDefs([1, 104, 120]));

    expect(stages[stages.length - 1].steps.map((s) => s.index)).toEqual([104, 120]);
  });

  it("阶段定义覆盖完整编号区间，无空档", () => {
    for (let i = 1; i < STAGE_DEFINITIONS.length; i++) {
      expect(STAGE_DEFINITIONS[i].from).toBe(STAGE_DEFINITIONS[i - 1].to + 1);
    }
  });
});
