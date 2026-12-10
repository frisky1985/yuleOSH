/**
 * ProjectManager 渲染测试（v2）：
 *  - 成员列表 + 移除按钮（点击 → onRemove(pid)）
 *  - 添加输入框 + 按钮（提交 → onAdd(pid, name?)），提交后清空
 *  - 空输入时添加按钮禁用；error 展示
 */
import { fireEvent, render, screen } from "@testing-library/react";

import { ProjectManager } from "@/components/workspace/project-manager";
import type { WorkspaceProject } from "@/lib/use-workspace";

const PROJECTS: WorkspaceProject[] = [
  { projectId: "p1", role: "primary", joinedAt: null, projectName: "官网改版" },
  { projectId: "p2", role: "member", joinedAt: null, projectName: null },
];

describe("ProjectManager", () => {
  it("渲染成员列表，点击移除触发 onRemove(pid)", () => {
    const onRemove = jest.fn();
    render(
      <ProjectManager
        projects={PROJECTS}
        activeProjectId="p1"
        onAdd={jest.fn()}
        onRemove={onRemove}
      />,
    );
    expect(screen.getByTestId("member-p1")).toBeInTheDocument();
    expect(screen.getByTestId("member-p2")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("remove-p2"));
    expect(onRemove).toHaveBeenCalledWith("p2");
  });

  it("填写 projectId 提交触发 onAdd 并清空输入", () => {
    const onAdd = jest.fn();
    render(
      <ProjectManager
        projects={PROJECTS}
        activeProjectId="p1"
        onAdd={onAdd}
        onRemove={jest.fn()}
      />,
    );
    const input = screen.getByTestId("add-project-input");
    fireEvent.change(input, { target: { value: "p3" } });
    fireEvent.click(screen.getByTestId("add-project-btn"));
    expect(onAdd).toHaveBeenCalledWith("p3", undefined);
    expect(input).toHaveValue("");
  });

  it("填写名称时 onAdd 带上 name", () => {
    const onAdd = jest.fn();
    render(
      <ProjectManager
        projects={PROJECTS}
        activeProjectId="p1"
        onAdd={onAdd}
        onRemove={jest.fn()}
      />,
    );
    fireEvent.change(screen.getByTestId("add-project-input"), { target: { value: "p3" } });
    fireEvent.change(screen.getByTestId("add-name-input"), { target: { value: "新成员" } });
    fireEvent.click(screen.getByTestId("add-project-btn"));
    expect(onAdd).toHaveBeenCalledWith("p3", "新成员");
  });

  it("空输入时添加按钮禁用", () => {
    render(
      <ProjectManager
        projects={[]}
        activeProjectId={null}
        onAdd={jest.fn()}
        onRemove={jest.fn()}
      />,
    );
    expect(screen.getByTestId("add-project-btn")).toBeDisabled();
  });

  it("展示 error", () => {
    render(
      <ProjectManager
        projects={PROJECTS}
        activeProjectId="p1"
        onAdd={jest.fn()}
        onRemove={jest.fn()}
        error="project_already_member"
      />,
    );
    expect(screen.getByTestId("pm-error")).toHaveTextContent("project_already_member");
  });
});
