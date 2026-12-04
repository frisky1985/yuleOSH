import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";

import {
  defaultSelectedStepKeys,
  PipelineGateBoard,
  selectedRunPayload,
  type PipelineGateDefinition,
  type PipelineGateStep,
} from "@/components/dashboard/pipeline-gate-board";

const gates: PipelineGateDefinition[] = [
  {
    gate: "G1",
    name: "SWE.1 需求 Gate",
    step_keys: ["spec-check", "prd-review"],
    advisory: false,
    default_selected: true,
  },
  {
    gate: "G17",
    name: "HWE 硬件工程 Gate",
    step_keys: ["hwe1-requirements"],
    advisory: false,
    default_selected: false,
  },
];

const steps: PipelineGateStep[] = [
  { index: 1, key: "spec-check", name: "规范检查", agent: "小明", gate: "G1", default_selected: true },
  { index: 2, key: "prd-review", name: "需求评审", agent: "小马", gate: "G1", default_selected: true },
  { index: 3, key: "hwe1-requirements", name: "硬件需求", agent: "小克", gate: "G17", default_selected: false },
];

describe("Pipeline Gate 信息架构", () => {
  it("默认只选择核心范围，并保留显式全选能力", () => {
    expect(defaultSelectedStepKeys(steps, gates)).toEqual(["spec-check", "prd-review"]);
  });

  it("Gate 默认折叠，展开后才显示步骤并可勾选", () => {
    const onToggleStep = jest.fn();
    render(
      <PipelineGateBoard
        gates={gates}
        steps={steps}
        selected={new Set(["spec-check"])}
        onToggleStep={onToggleStep}
      />,
    );

    expect(screen.getByText(/2 个 Gate · 3 个步骤/)).toBeInTheDocument();
    expect(screen.getByText(/步骤默认折叠/)).toBeInTheDocument();
    expect(screen.getByText("按需加入")).toBeInTheDocument();
    expect(screen.queryByText("spec-check")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /G1 SWE\.1 需求 Gate/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /prd-review/ }));
    expect(onToggleStep).toHaveBeenCalledWith("prd-review");
  });

  it("运行看板在 Gate 折叠时仍显示失败、过期、运行中数量及失败原因", () => {
    render(
      <PipelineGateBoard
        gates={gates}
        steps={steps}
        records={[
          { step_id: "spec-check", name: "规范检查", agent: "小明", status: "failed", error: "需求缺少验收标准" },
          { step_id: "prd-review", name: "需求评审", agent: "小马", status: "running" },
          { step_id: "hwe1-requirements", name: "硬件需求", agent: "小克", status: "stale" },
        ]}
      />,
    );

    expect(screen.getByText("1 失败")).toBeInTheDocument();
    expect(screen.getByText("1 运行中")).toBeInTheDocument();
    expect(screen.getByText("1 过期")).toBeInTheDocument();
    expect(screen.getByText(/需求缺少验收标准/)).toBeInTheDocument();
    expect(screen.queryByText("spec-check")).toBeNull();
  });

  it("选中运行请求携带项目真实 spec 和显式步骤范围", () => {
    expect(selectedRunPayload(
      { path: "/work/demo", spec: "/work/demo/spec.yaml" },
      ["spec-check", "prd-review"],
    )).toEqual({
      step_ids: ["spec-check", "prd-review"],
      project_dir: "/work/demo",
      pipeline: "agent-pipeline",
      spec_path: "/work/demo/spec.yaml",
    });
  });
});
