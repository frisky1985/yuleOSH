/**
 * 「门禁通过率」卡片单元测试。
 *
 * 覆盖点（对应验收要点 #15/#16）：
 *  - computeGatePassRate 纯函数：空数组、全 advisory、status 大小写/空串、
 *    分母为 0 时不产生 NaN、advisory 剔除、fail-closed 计数
 *  - 组件：100%、非 passed 计未通过、advisory 排除、空态、加载态、错误态+重试
 *  - 颜色阈值沿用 complianceScoreColor（≥80 绿 / ≥60 黄 / <60 红）
 */
import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import {
  GatePassRateCard,
  computeGatePassRate,
  type GateLike,
} from "@/components/dashboard/gate-pass-rate-card";

/** 构造 25 门 G0–G24 快照，G4 为 advisory（与真实 GATES 定义一致） */
function buildGates(
  overrides: Record<string, string> = {},
  advisory: string[] = ["G4"],
): GateLike[] {
  return Array.from({ length: 25 }, (_, i) => {
    const gate = `G${i}`;
    return {
      gate,
      name: `门禁 ${gate}`,
      status: overrides[gate] ?? "passed",
      advisory: advisory.includes(gate),
    };
  });
}

describe("computeGatePassRate", () => {
  it("空数组 / undefined / null 均视为无数据，且不产生 NaN", () => {
    for (const input of [[], undefined, null]) {
      const rate = computeGatePassRate(input as GateLike[] | null | undefined);
      expect(rate.hasData).toBe(false);
      expect(rate.total).toBe(0);
      expect(rate.passed).toBe(0);
      expect(rate.percent).toBeNull();
      expect(Number.isNaN(rate.percent as unknown as number)).toBe(false);
    }
  });

  it("全部为 advisory 时分母为 0，不返回 0% 或 100%", () => {
    const rate = computeGatePassRate([
      { gate: "G4", status: "passed", advisory: true },
      { gate: "G5", status: "failed", advisory: true },
    ]);
    expect(rate.hasData).toBe(true);
    expect(rate.total).toBe(0);
    expect(rate.percent).toBeNull();
    expect(rate.advisoryCount).toBe(2);
    expect(rate.advisoryGates).toEqual(["G4", "G5"]);
  });

  it("status 大小写与空白归一，空串/缺失一律计为未通过", () => {
    const rate = computeGatePassRate([
      { gate: "G0", status: "PASSED" },
      { gate: "G1", status: " Passed " },
      { gate: "G2", status: "" },
      { gate: "G3", status: "   " },
      { gate: "G4", status: undefined },
    ]);
    expect(rate.total).toBe(5);
    expect(rate.passed).toBe(2);
    expect(rate.percent).toBe(40);
  });

  it("skipped / stale / not-run / retry / warning / failed 均计为未通过（fail-closed）", () => {
    const rate = computeGatePassRate([
      { gate: "G0", status: "passed" },
      { gate: "G1", status: "skipped" },
      { gate: "G2", status: "stale" },
      { gate: "G3", status: "not-run" },
      { gate: "G4", status: "retry" },
      { gate: "G5", status: "warning" },
      { gate: "G6", status: "failed" },
    ]);
    expect(rate.total).toBe(7);
    expect(rate.passed).toBe(1);
    expect(rate.notRun).toBe(1);
    expect(rate.stale).toBe(1);
    expect(rate.percent).toBe(14.3);
  });

  it("advisory 门不进入分子与分母，分母动态计算", () => {
    const allPassed = computeGatePassRate(buildGates());
    expect(allPassed.total).toBe(24);
    expect(allPassed.passed).toBe(24);
    expect(allPassed.percent).toBe(100);
    expect(allPassed.advisoryGates).toEqual(["G4"]);

    // G4（advisory）失败不影响通过率
    const advisoryFailed = computeGatePassRate(buildGates({ G4: "failed" }));
    expect(advisoryFailed.total).toBe(24);
    expect(advisoryFailed.passed).toBe(24);
    expect(advisoryFailed.percent).toBe(100);
    expect(advisoryFailed.stale).toBe(0);
  });

  it("保留 1 位小数（22/24 → 91.7）", () => {
    const rate = computeGatePassRate(
      buildGates({ G9: "failed", G10: "not-run" }),
    );
    expect(rate.passed).toBe(22);
    expect(rate.total).toBe(24);
    expect(rate.percent).toBe(91.7);
  });
});

describe("GatePassRateCard", () => {
  it("全部门禁通过时渲染 100.0% 与口径文案", () => {
    render(<GatePassRateCard gates={buildGates()} />);

    expect(screen.getByTestId("gate-pass-rate-value")).toHaveTextContent("100.0%");
    expect(screen.getByTestId("gate-pass-rate-scope")).toHaveTextContent(
      "最近一次运行 · 硬门禁 24 门",
    );
    expect(screen.getByTestId("gate-pass-rate-detail")).toHaveTextContent("通过 24 / 24");
    expect(screen.getByTestId("gate-pass-rate-advisory")).toHaveTextContent(
      "不含咨询性门禁 G4",
    );
  });

  it("failed / skipped / stale / not-run 均计为未通过", () => {
    render(
      <GatePassRateCard
        gates={buildGates({ G1: "failed", G2: "skipped", G3: "stale", G5: "not-run" })}
      />,
    );

    expect(screen.getByTestId("gate-pass-rate-value")).toHaveTextContent("83.3%");
    expect(screen.getByTestId("gate-pass-rate-detail")).toHaveTextContent("通过 20 / 24");
    expect(screen.getByTestId("gate-pass-rate-sub")).toHaveTextContent("未运行 1 · 证据过期 1");
  });

  it("advisory 门在明细中不隐形，但不参与计算", () => {
    render(<GatePassRateCard gates={buildGates({ G4: "failed" })} />);

    expect(screen.getByTestId("gate-pass-rate-value")).toHaveTextContent("100.0%");
    expect(screen.getByTestId("gate-pass-rate-advisory")).toHaveTextContent("G4");
    expect(screen.getByTestId("gate-pass-rate-scope")).toHaveTextContent("硬门禁 24 门");
  });

  it("颜色阈值沿用 complianceScoreColor（≥80 绿 / ≥60 黄 / <60 红）", () => {
    const { rerender } = render(<GatePassRateCard gates={buildGates()} />);
    expect(screen.getByTestId("gate-pass-rate-value")).toHaveStyle({ color: "#10b981" });

    // 18/24 = 75.0% → 黄
    rerender(
      <GatePassRateCard
        gates={buildGates({ G1: "failed", G2: "failed", G3: "failed", G5: "failed", G6: "failed", G7: "failed" })}
      />,
    );
    expect(screen.getByTestId("gate-pass-rate-value")).toHaveTextContent("75.0%");
    expect(screen.getByTestId("gate-pass-rate-value")).toHaveStyle({ color: "#faad14" });

    // 12/24 = 50.0% → 红
    rerender(
      <GatePassRateCard
        gates={buildGates({
          G1: "failed",
          G2: "failed",
          G3: "failed",
          G5: "failed",
          G6: "failed",
          G7: "failed",
          G8: "failed",
          G9: "failed",
          G10: "failed",
          G11: "failed",
          G12: "failed",
          G13: "failed",
        })}
      />,
    );
    expect(screen.getByTestId("gate-pass-rate-value")).toHaveTextContent("50.0%");
    expect(screen.getByTestId("gate-pass-rate-value")).toHaveStyle({ color: "#ff4d4f" });
  });

  it("gates 缺失或为空数组时显示空态，不显示 0%/100%", () => {
    const { rerender } = render(<GatePassRateCard gates={undefined} />);
    expect(screen.getByTestId("gate-pass-rate-empty")).toHaveTextContent("—");
    expect(screen.getByTestId("gate-pass-rate-empty")).toHaveTextContent(
      "暂无门禁证据（未运行流水线或接口未返回门禁数据）",
    );
    expect(screen.queryByTestId("gate-pass-rate-value")).not.toBeInTheDocument();

    rerender(<GatePassRateCard gates={[]} />);
    expect(screen.getByTestId("gate-pass-rate-empty")).toHaveTextContent("—");
    expect(screen.queryByTestId("gate-pass-rate-value")).not.toBeInTheDocument();
  });

  it("只有 advisory 门时也按空态处理（分母为 0）", () => {
    render(
      <GatePassRateCard gates={[{ gate: "G4", name: "claude-review", status: "passed", advisory: true }]} />,
    );
    expect(screen.getByTestId("gate-pass-rate-empty")).toBeInTheDocument();
    expect(screen.queryByTestId("gate-pass-rate-value")).not.toBeInTheDocument();
  });

  it("加载中显示加载态，不先渲染 0%", () => {
    render(<GatePassRateCard gates={undefined} loading />);
    expect(screen.getByTestId("gate-pass-rate-loading")).toHaveTextContent("加载门禁数据");
    expect(screen.queryByTestId("gate-pass-rate-value")).not.toBeInTheDocument();
    expect(screen.queryByTestId("gate-pass-rate-empty")).not.toBeInTheDocument();
  });

  it("请求失败显示错误态并可重试", () => {
    const onRetry = jest.fn();
    render(<GatePassRateCard gates={undefined} error="HTTP 500" onRetry={onRetry} />);

    expect(screen.getByTestId("gate-pass-rate-error")).toHaveTextContent("门禁数据加载失败");
    expect(screen.getByTestId("gate-pass-rate-error")).toHaveTextContent("HTTP 500");
    expect(screen.queryByTestId("gate-pass-rate-value")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("gate-pass-rate-retry"));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});
