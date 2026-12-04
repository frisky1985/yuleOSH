/**
 * useActiveProjectWorkspace 单测：验证工程详情/产物树/运行记录加载、
 * 上次文件恢复与需求文档回落、以及 findArtifactPath 查找。
 */
import { renderHook, waitFor } from "@testing-library/react";

import { apiFetch } from "@/lib/api-fetch";
import type { TreeNode } from "@/lib/artifact-sections";
import { useActiveProjectWorkspace } from "@/app/desktop/hooks/use-active-project";

jest.mock("@/lib/api-fetch", () => ({ apiFetch: jest.fn() }));

const apiMock = apiFetch as unknown as jest.Mock;

const tree: TreeNode = {
  name: "root",
  path: "",
  type: "dir",
  children: [
    {
      name: "requirements",
      path: "requirements",
      type: "dir",
      children: [{ name: "requirements.md", path: "requirements/requirements.md", type: "file" }],
    },
    {
      name: "design",
      path: "design",
      type: "dir",
      children: [{ name: "arch.md", path: "design/arch.md", type: "file" }],
    },
  ],
};

const project = {
  id: "p1",
  name: "工程一",
  description: "",
  created_at: "",
  updated_at: "",
  pipeline_runs: 1,
  last_pipeline_status: "passed",
  cloud_synced: false,
  last_synced_at: null,
};

function buildArgs(activeId: string | null, restored: { activeId?: string | null; selectedFile?: string | null } = {}) {
  return {
    activeId,
    restoredRef: { current: restored },
    historyRef: { current: { list: ["old.md"], index: 0 } },
    setActiveProject: jest.fn(),
    setTree: jest.fn(),
    setSelectedFile: jest.fn(),
    setFileContent: jest.fn(),
    setFileNotice: jest.fn(),
    setHighlightLine: jest.fn(),
    setLineStart: jest.fn(),
    setLineEnd: jest.fn(),
    setOpenSections: jest.fn(),
    setRecentFiles: jest.fn(),
    setHistory: jest.fn(),
    setHistoryIndex: jest.fn(),
    setRuns: jest.fn(),
  };
}

describe("useActiveProjectWorkspace", () => {
  beforeEach(() => {
    apiMock.mockReset();
    apiMock.mockImplementation((url: string) => {
      if (url.endsWith("/pipeline/runs")) {
        return Promise.resolve({ runs: [{ job_id: "j1", status: "passed", started_at: null, completed_at: null }] });
      }
      if (url.includes("/artifacts/")) return Promise.resolve({ content: "文件内容" });
      if (url.endsWith("/artifacts")) return Promise.resolve({ tree });
      if (url.endsWith("/projects/p1")) return Promise.resolve({ project });
      return Promise.reject(new Error(`unexpected url: ${url}`));
    });
  });

  it("加载工程、产物树并默认打开需求文档", async () => {
    const args = buildArgs("p1");
    renderHook(() => useActiveProjectWorkspace(args));

    await waitFor(() => expect(args.setSelectedFile).toHaveBeenCalledWith("requirements/requirements.md"));

    expect(args.setActiveProject).toHaveBeenCalledWith(project);
    expect(args.setTree).toHaveBeenCalledWith(tree);
    expect(args.setFileContent).toHaveBeenCalledWith("文件内容");
    expect(args.setHistory).toHaveBeenCalledWith(["requirements/requirements.md"]);
    expect(args.setHistoryIndex).toHaveBeenCalledWith(0);
    expect(args.setRuns).toHaveBeenCalledWith([
      { job_id: "j1", status: "passed", started_at: null, completed_at: null },
    ]);
    expect(args.setOpenSections).toHaveBeenCalled();
    expect(args.setRecentFiles).toHaveBeenCalled();
    expect(apiFetch).toHaveBeenCalledWith(
      "/api/v1/desktop/projects/p1/artifacts/requirements/requirements.md",
    );
  });

  it("优先恢复上次选中且仍存在的文件", async () => {
    const args = buildArgs("p1", { activeId: "p1", selectedFile: "design/arch.md" });
    renderHook(() => useActiveProjectWorkspace(args));

    await waitFor(() => expect(args.setSelectedFile).toHaveBeenCalledWith("design/arch.md"));
    expect(apiFetch).toHaveBeenCalledWith(
      "/api/v1/desktop/projects/p1/artifacts/design/arch.md",
    );
  });

  it("未选择工程时不发起请求", () => {
    const args = buildArgs(null);
    renderHook(() => useActiveProjectWorkspace(args));
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("findArtifactPath 可递归查找文件并返回 null", () => {
    const args = buildArgs(null);
    const { result } = renderHook(() => useActiveProjectWorkspace(args));

    expect(result.current.findArtifactPath(tree, "design/arch.md")).toBe("design/arch.md");
    expect(result.current.findArtifactPath(tree, "requirements/requirements.md")).toBe(
      "requirements/requirements.md",
    );
    expect(result.current.findArtifactPath(tree, "missing.md")).toBeNull();
  });
});
