import {
  groupByPhase,
  phaseLookup,
  phaseOf,
  type PipelineStep,
} from "@/lib/pipeline-steps";

function mk(overrides: Partial<PipelineStep> & { key: string }): PipelineStep {
  return { index: 1, agent: "x", name: overrides.key, ...overrides };
}

describe("phaseOf", () => {
  it("uses backend phase fields when present", () => {
    const p = phaseOf(mk({ key: "a", phase: "sys", phase_name: "系统层", phase_order: 1 }));
    expect(p).toEqual({ id: "sys", name: "系统层", order: 1 });
  });

  it("falls back to the client gate map when phase is absent", () => {
    const p = phaseOf(mk({ key: "a", gate: "G7" }));
    expect(p.id).toBe("integ");
    expect(p.order).toBe(5);
  });

  it("falls back to 未分组 when neither phase nor gate is known", () => {
    const p = phaseOf(mk({ key: "a" }));
    expect(p.id).toBe("uncategorized");
    expect(p.name).toBe("未分组");
  });
});

describe("groupByPhase", () => {
  it("groups steps by phase and preserves step order within a group", () => {
    const steps = [
      mk({ key: "sys-requirements", phase: "sys", phase_name: "系统层", phase_order: 1 }),
      mk({ key: "spec-check", phase: "req-arch", phase_name: "需求与架构", phase_order: 2 }),
      mk({ key: "prd", phase: "req-arch", phase_name: "需求与架构", phase_order: 2 }),
      mk({ key: "sys-req-review", phase: "sys", phase_name: "系统层", phase_order: 1 }),
    ];
    const groups = groupByPhase(steps);
    expect(groups.map((g) => g.id)).toEqual(["sys", "req-arch"]);
    expect(groups[0].steps.map((s) => s.key)).toEqual(["sys-requirements", "sys-req-review"]);
    expect(groups[1].steps.map((s) => s.key)).toEqual(["spec-check", "prd"]);
  });

  it("orders groups by phase_order ascending", () => {
    const steps = [
      mk({ key: "a", phase: "qual", phase_name: "q", phase_order: 6 }),
      mk({ key: "b", phase: "sys", phase_name: "s", phase_order: 1 }),
    ];
    expect(groupByPhase(steps).map((g) => g.id)).toEqual(["sys", "qual"]);
  });

  it("returns an empty array for no steps", () => {
    expect(groupByPhase([])).toEqual([]);
  });

  it("keeps extra fields on grouped steps (subtype-friendly)", () => {
    type RunStep = PipelineStep & { status: string };
    const steps: RunStep[] = [
      { ...mk({ key: "a", phase: "sys", phase_name: "s", phase_order: 1 }), status: "passed" },
    ];
    const groups = groupByPhase(steps);
    expect(groups[0].steps[0].status).toBe("passed");
  });
});

describe("phaseLookup", () => {
  it("builds a key→phase map usable by step-id-only run records", () => {
    const defs = [
      mk({ key: "spec-check", phase: "req-arch", phase_name: "需求与架构", phase_order: 2 }),
      mk({ key: "final-report", phase: "sup-rel", phase_name: "支持过程与发布", phase_order: 8 }),
    ];
    const lookup = phaseLookup(defs);
    expect(lookup.get("spec-check")?.id).toBe("req-arch");
    expect(lookup.get("final-report")?.id).toBe("sup-rel");
    expect(lookup.get("unknown")).toBeUndefined();
  });
});
