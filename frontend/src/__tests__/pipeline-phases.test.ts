import { FALLBACK_PHASES, groupSteps } from "@/lib/pipeline-phases";

interface Step {
  key: string;
  phase?: string;
}

describe("groupSteps", () => {
  it("按阶段固定顺序分组，组内保持后端执行顺序", () => {
    const steps: Step[] = [
      { key: "spec-check", phase: "swe1" },
      { key: "sys-requirements", phase: "sys" },
      { key: "prd", phase: "swe1" },
      { key: "test-qualification", phase: "swe6" },
    ];

    const groups = groupSteps(steps);

    expect(groups.map((g) => g.phase.id)).toEqual(["sys", "swe1", "swe6"]);
    expect(groups[1].steps.map((s) => s.key)).toEqual(["spec-check", "prd"]);
  });

  it("缺失或未知阶段归入 support，步骤不会丢失", () => {
    const steps: Step[] = [
      { key: "legacy-step" },
      { key: "renamed-step", phase: "not-a-phase" },
      { key: "hwe1-requirements", phase: "support" },
    ];

    const groups = groupSteps(steps);

    expect(groups).toHaveLength(1);
    expect(groups[0].phase.id).toBe("support");
    expect(groups[0].steps.map((s) => s.key)).toEqual([
      "legacy-step",
      "renamed-step",
      "hwe1-requirements",
    ]);
  });

  it("没有步骤的阶段不会渲染为空分组", () => {
    const groups = groupSteps([{ key: "sys-requirements", phase: "sys" }]);
    expect(groups.map((g) => g.phase.id)).toEqual(["sys"]);
  });

  it("接口只返回部分阶段时，剩余步骤仍归入兜底分组", () => {
    const phases = FALLBACK_PHASES.filter((p) => p.id !== "support");
    const groups = groupSteps([{ key: "sup1-quality", phase: "support" }], phases);

    expect(groups).toHaveLength(1);
    expect(groups[0].phase.branch).toBe("support");
    expect(groups[0].steps[0].key).toBe("sup1-quality");
  });
});
