import { summarizeDeliveryGates } from "@/lib/delivery-status";

describe("交付与审核准备状态", () => {
  it("没有 Gate 记录时是未知，而不是通过", () => {
    expect(summarizeDeliveryGates([])).toMatchObject({ state: "unknown", label: "未验证" });
  });

  it("失败优先于过期和未运行，并给出真实阻塞计数", () => {
    const result = summarizeDeliveryGates([
      { gate: "G1", name: "需求", status: "failed" },
      { gate: "G2", name: "设计", status: "stale" },
      { gate: "G3", name: "验证", status: "not-run" },
      { gate: "G4", name: "发布", status: "passed" },
    ]);
    expect(result).toMatchObject({ state: "blocked", label: "存在阻塞" });
    expect(result.counts).toMatchObject({ failed: 1, stale: 1, incomplete: 1, passed: 1 });
  });

  it("只有过期证据时不能显示门禁已通过", () => {
    expect(summarizeDeliveryGates([
      { gate: "G1", name: "需求", status: "stale" },
      { gate: "G2", name: "设计", status: "passed" },
    ]).state).toBe("stale");
  });

  it("建议项跳过不阻塞，必跑项跳过属于未完整验证", () => {
    expect(summarizeDeliveryGates([
      { gate: "G1", name: "需求", status: "passed" },
      { gate: "G2", name: "建议检查", status: "skipped", advisory: true },
    ]).state).toBe("ready");

    expect(summarizeDeliveryGates([
      { gate: "G1", name: "需求", status: "passed" },
      { gate: "G2", name: "发布", status: "skipped" },
    ]).state).toBe("incomplete");
  });
});
