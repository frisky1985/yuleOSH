/**
 * WorkspaceOverview 渲染测试（v2）：
 *  - 总览卡片网格：每个 project 一张卡，点击 → onSelect(pid)
 *  - 当前活动卡片高亮（data-active="true"）
 *  - 无项目 → 空态
 */
import { fireEvent, render, screen } from "@testing-library/react";

import { WorkspaceOverview } from "@/components/workspace/workspace-overview";
import type { WorkspaceProject } from "@/lib/use-workspace";

const PROJECTS: WorkspaceProject[] = [
  { projectId: "p1", role: "primary", joinedAt: "2026-01-01T00:00:00", projectName: "官网改版" },
  { projectId: "p2", role: "member", joinedAt: "2026-01-02T00:00:00", projectName: null },
];

describe("WorkspaceOverview", () => {
  it("渲染项目卡片，点击触发 onSelect(pid)", () => {
    const onSelect = jest.fn();
    render(<WorkspaceOverview projects={PROJECTS} activeProjectId="p1" onSelect={onSelect} />);
    expect(screen.getByTestId("project-card-p1")).toBeInTheDocument();
    expect(screen.getByTestId("project-card-p2")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("project-card-p2"));
    expect(onSelect).toHaveBeenCalledWith("p2");
  });

  it("当前活动卡片高亮，非活动不高亮", () => {
    render(<WorkspaceOverview projects={PROJECTS} activeProjectId="p1" onSelect={jest.fn()} />);
    expect(screen.getByTestId("project-card-p1").getAttribute("data-active")).toBe("true");
    expect(screen.getByTestId("project-card-p2").getAttribute("data-active")).toBe("false");
  });

  it("projectName 为空时回退显示 projectId", () => {
    render(<WorkspaceOverview projects={PROJECTS} activeProjectId="p1" onSelect={jest.fn()} />);
    expect(screen.getByText("官网改版")).toBeInTheDocument();
    expect(screen.getByText("p2")).toBeInTheDocument();
  });

  it("无项目显示空态", () => {
    render(<WorkspaceOverview projects={[]} activeProjectId={null} onSelect={jest.fn()} />);
    expect(screen.getByTestId("overview-empty")).toBeInTheDocument();
  });

  it("项目切换 pending 时禁用所有项目卡片", () => {
    render(<WorkspaceOverview
      {...({ projects: PROJECTS, activeProjectId: "p1", onSelect: jest.fn(), pendingAction: "select:p2" } as any)}
    />);
    expect(screen.getByTestId("project-card-p1")).toBeDisabled();
    expect(screen.getByTestId("project-card-p2")).toBeDisabled();
  });
});
