import React from "react";
import { render, screen, waitFor } from "@testing-library/react";

import { SWECard } from "@/components/dashboard/swe-card";
import VModelPage from "@/app/dashboard/v-model/page";

jest.mock("@/lib/api-fetch", () => ({
  apiFetch: jest.fn((path: string) => Promise.resolve(
    path.endsWith("/overview") ? {
      compliance_score: null,
      score_status: "unavailable",
      dimensions: [
        { key: "coverage", label: "覆盖率", score: null, weight: 0.3, status: "unknown", note: "无覆盖率数据" },
        { key: "test_pass_rate", label: "测试通过率", score: null, weight: 0.25, status: "unknown", note: "无测试数据" },
        { key: "misra", label: "MISRA", score: null, weight: 0.2, status: "unknown", note: "无 MISRA 数据" },
        { key: "traceability", label: "追溯", score: null, weight: 0.15, status: "unknown", note: "无追溯数据" },
        { key: "evidence", label: "证据", score: null, weight: 0.1, status: "unknown", note: "无证据数据" },
      ],
      coverage: 0,
      test_pass_rate: 0,
      misra_violations: 0,
      active_pipelines: 0,
      projects_count: 1,
      devices_summary: null,
      generated_at: "2026-12-04T00:00:00Z",
      note: "无真实指标数据",
    } : {
      families: {
        SWE: {
          label: "软件工程",
          dimensions: { "SWE.1": { coverage_pct: 0, evidence_count: 0 } },
          avg_coverage: 0,
          status: "unknown",
        },
      },
      note: "无证据数据",
    },
  )),
}));

jest.mock("@/lib/sidebar-persistence", () => ({
  usePersistentState: (_namespace: string, _key: string, initial: unknown) => [initial, jest.fn()],
}));

jest.mock("@/components/dashboard/engineer-sidebar", () => ({
  useSidebarExtras: () => jest.fn(),
}));

describe("ASPICE 展示可信度", () => {
  it("SWE 过程域无证据时显示中文未知状态", () => {
    render(<SWECard swe={{
      name: "SWE.1 软件需求分析",
      short: "SWE.1",
      status: "unknown",
      label: "未知",
      color: "#64748b",
      details_url: "/dashboard/swe/swe1",
      description: "暂无该项目真实证据",
      last_updated: "-",
    }} />);
    expect(screen.getByText("未知")).toBeInTheDocument();
    expect(screen.queryByText("已完成")).toBeNull();
    expect(screen.queryByText(/Invalid Date/)).toBeNull();
  });

  it("无真实指标时 V-Model 显示未知而不是 0 分", async () => {
    render(<VModelPage />);
    await waitFor(() => expect(screen.getByText("工程证据健康度")).toBeInTheDocument());
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(6);
    expect(screen.queryByText("0.0")).toBeNull();
    expect(screen.getAllByText("未知").length).toBeGreaterThan(0);
    expect(screen.getByText(/不构成 ASPICE 能力等级或正式评估结论/)).toBeInTheDocument();
  });
});
