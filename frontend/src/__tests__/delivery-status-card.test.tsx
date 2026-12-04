import React from "react";
import { render, screen } from "@testing-library/react";

import { DeliveryStatusCard } from "@/components/dashboard/delivery-status-card";

describe("DeliveryStatusCard", () => {
  it("首屏直接给出项目、阻塞数量和处理入口", () => {
    render(<DeliveryStatusCard projectName="UART" gates={[
      { gate: "G1", name: "需求", status: "failed" },
      { gate: "G2", name: "设计", status: "stale" },
      { gate: "G3", name: "测试", status: "not-run" },
    ]} />);

    expect(screen.getByText("交付与审核准备")).toBeInTheDocument();
    expect(screen.getByText(/项目：UART/)).toBeInTheDocument();
    expect(screen.getByText("存在阻塞")).toBeInTheDocument();
    expect(screen.getByText("1 失败")).toBeInTheDocument();
    expect(screen.getByText("1 过期")).toBeInTheDocument();
    expect(screen.getByText("1 未完整")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "处理阻塞项" })).toHaveAttribute("href", "/dashboard/pipeline");
    expect(screen.getByRole("link", { name: "查看证据链" })).toHaveAttribute("href", "/dashboard/evidence");
    expect(screen.getByText(/不等同 ASPICE 正式评估/)).toBeInTheDocument();
  });

  it("无 Gate 记录时明确未验证", () => {
    render(<DeliveryStatusCard projectName="空项目" gates={[]} />);
    expect(screen.getByText("未验证")).toBeInTheDocument();
    expect(screen.getByText(/尚无 Gate 记录/)).toBeInTheDocument();
  });
});
