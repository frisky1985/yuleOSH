/** ProjectManager：现有工程选择、写操作反馈与移除确认。 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ProjectManager, type ProjectManagerProps } from "@/components/workspace/project-manager";
import type { WorkspaceProject } from "@/lib/use-workspace";

const PROJECTS: WorkspaceProject[] = [
  { projectId: "p1", role: "primary", joinedAt: null, projectName: "官网改版" },
  { projectId: "p2", role: "member", joinedAt: null, projectName: null },
];

function renderManager(overrides: Partial<ProjectManagerProps> = {}) {
  const props: ProjectManagerProps = {
    projects: PROJECTS,
    availableProjects: [
      { id: "p1", name: "官网改版" },
      { id: "p2", name: "成员项目" },
      { id: "p3", name: "待加入工程" },
    ],
    activeProjectId: "p1",
    pendingAction: null,
    notice: null,
    onAdd: jest.fn().mockResolvedValue(true),
    onRemove: jest.fn().mockResolvedValue(true),
    ...overrides,
  };
  render(<ProjectManager {...props} />);
  return props;
}

describe("ProjectManager", () => {
  it("从现有工程选择添加，成功后清空选择", async () => {
    const props = renderManager();
    const select = screen.getByTestId("add-project-select");
    expect(screen.queryByTestId("add-project-input")).not.toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "官网改版" })).not.toBeInTheDocument();

    fireEvent.change(select, { target: { value: "p3" } });
    fireEvent.click(screen.getByTestId("add-project-btn"));
    expect(props.onAdd).toHaveBeenCalledWith("p3");
    await waitFor(() => expect(select).toHaveValue(""));
  });

  it("添加失败保留所选工程", async () => {
    const props = renderManager({ onAdd: jest.fn().mockResolvedValue(false) });
    const select = screen.getByTestId("add-project-select");
    fireEvent.change(select, { target: { value: "p3" } });
    fireEvent.click(screen.getByTestId("add-project-btn"));
    await waitFor(() => expect(props.onAdd).toHaveBeenCalledWith("p3"));
    expect(select).toHaveValue("p3");
  });

  it("pending 时禁用添加与移除，防止重复写入", () => {
    renderManager({ pendingAction: "add" });
    expect(screen.getByTestId("add-project-select")).toBeDisabled();
    expect(screen.getByTestId("add-project-btn")).toBeDisabled();
    expect(screen.getByTestId("remove-p2")).toBeDisabled();
  });

  it("移除必须二次确认，成功后才关闭确认条", async () => {
    const props = renderManager();
    fireEvent.click(screen.getByTestId("remove-p2"));
    expect(props.onRemove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("confirm-remove-p2"));
    await waitFor(() => expect(props.onRemove).toHaveBeenCalledWith("p2"));
    await waitFor(() => expect(screen.queryByTestId("remove-confirm-p2")).not.toBeInTheDocument());
  });

  it("没有可加入工程或尚未选择时禁用添加", () => {
    renderManager({ availableProjects: [] });
    expect(screen.getByTestId("add-project-btn")).toBeDisabled();
  });

  it("展示错误与成功结果", () => {
    renderManager({ error: "project_already_member", notice: "项目已添加" });
    expect(screen.getByTestId("pm-error")).toHaveTextContent("project_already_member");
    expect(screen.getByTestId("pm-notice")).toHaveTextContent("项目已添加");
  });
});
