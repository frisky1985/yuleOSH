/** 桌面内协作空间：不跳路由，保留聊天，产物回到文件行号。 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

const mockPush = jest.fn();

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush }),
}));
jest.mock("@/lib/desktop-bridge", () => ({
  getDesktopBridge: () => null,
  useHasMounted: () => true,
  useIsDesktop: () => false,
}));
jest.mock("@/lib/api-fetch", () => ({ apiFetch: jest.fn() }));
jest.mock("@/lib/use-workspace", () => ({
  useWorkspace: () => ({
    state: {
      workspace: { id: 1, name: "协作空间", status: "idle", memoryBankId: null, activeProjectId: "p1" },
      projects: [{ projectId: "p1", role: "primary", joinedAt: null, projectName: "工程一" }],
      columns: [], activeRun: null, activeProjectId: "p1", connection: "live", lastEventId: 0,
      error: null, loading: false, pendingAction: null, notice: null,
    },
    refresh: jest.fn(), selectProject: jest.fn().mockResolvedValue(true),
    viewProject: jest.fn(), addProject: jest.fn(), removeProject: jest.fn(),
  }),
}));
jest.mock("@/lib/use-workspace-memory", () => ({
  useWorkspaceMemory: () => ({
    project: [], shared: [], loading: false, error: null, pendingAction: null, notice: null,
    lastArchived: null, refresh: jest.fn(), addMemory: jest.fn(), shareFact: jest.fn(),
    archiveFact: jest.fn(), restoreFact: jest.fn(),
  }),
}));
jest.mock("@/components/workspace/workspace-kanban", () => ({
  WorkspaceKanban: (props: {
    onOpenArtifact: (path: string, line?: number) => void;
    onOpenFailure: (runId: string, stepId: string) => void;
  }) => (
    <div>
      <button data-testid="mock-open-artifact" onClick={() => props.onOpenArtifact("/tmp/p1/code/main.c", 7)}>open</button>
      <button data-testid="mock-open-failure" onClick={() => props.onOpenFailure("job-1", "build")}>failure</button>
    </div>
  ),
}));
jest.mock("@/components/workspace/workspace-overview", () => ({ WorkspaceOverview: () => null }));
jest.mock("@/components/workspace/project-manager", () => ({ ProjectManager: () => null }));
jest.mock("@/components/workspace/memory-panel", () => ({ MemoryPanel: () => null }));
jest.mock("@/app/desktop/hooks/use-review-workspace", () => ({
  useReviewWorkspace: () => ({
    reviews: [], loadReviews: jest.fn(), submitReview: jest.fn(), bulkReview: jest.fn(),
    executeBulk: jest.fn(), undoLastBulk: jest.fn(), exportReviews: jest.fn(),
    bulkConfirm: false, setBulkConfirm: jest.fn(), lastBulk: null,
    reviewTones: {}, reviewCounts: {}, reviewedTotal: 0, latestReviews: new Map(), stalePaths: new Set(),
  }),
}));
jest.mock("@/app/desktop/components/desktop-header", () => ({ DesktopHeader: () => null }));
jest.mock("@/app/desktop/components/artifact-files-panel", () => ({ ArtifactFilesPanel: () => null }));
jest.mock("@/app/desktop/components/board-panel", () => ({ BoardPanel: () => null }));
jest.mock("@/app/desktop/components/desktop-dialogs", () => ({
  DesktopDialogs: (props: { runDetailJob: string | null }) => (
    <div data-testid="run-detail-job">{props.runDetailJob || ""}</div>
  ),
}));
jest.mock("@/app/desktop/components/gaps-panel", () => ({ GapsPanel: () => null }));
jest.mock("@/app/desktop/components/preflight-bar", () => ({ PreflightBar: () => null }));
jest.mock("@/app/desktop/components/review-panel", () => ({ ReviewPanel: () => null }));
jest.mock("@/app/desktop/components/user-dock", () => ({ UserDock: () => null }));
jest.mock("@/components/code-block", () => ({
  CodeBlock: (props: { path: string; lineRange: { start: number } | null }) => (
    <div data-testid="file-view">{props.path}:{props.lineRange?.start ?? ""}</div>
  ),
}));

import { apiFetch } from "@/lib/api-fetch";
import DesktopWorkspacePage from "@/app/desktop/page";
import { WORKSPACE_STATE_KEY } from "@/app/desktop/workspace-state";

const apiMock = apiFetch as unknown as jest.Mock;
const PROJECT = {
  id: "p1", name: "工程一", description: "", created_at: "", updated_at: "",
  pipeline_runs: 0, last_pipeline_status: null, cloud_synced: false, last_synced_at: null,
};
const TREE = {
  name: "root", path: "", type: "dir", children: [
    { name: "requirements.md", path: "requirements/requirements.md", type: "file" },
    { name: "main.c", path: "code/main.c", type: "file" },
  ],
};

describe("DesktopWorkspacePage 协作空间集成", () => {
  beforeEach(() => {
    Element.prototype.scrollIntoView = jest.fn();
    window.history.pushState({}, "", "/desktop");
    mockPush.mockReset();
    apiMock.mockReset();
    window.localStorage.setItem(WORKSPACE_STATE_KEY, JSON.stringify({ activeId: "p1" }));
    Object.assign(global, {
      fetch: jest.fn().mockResolvedValue({ ok: true, json: async () => ({}) }),
    });
    apiMock.mockImplementation(async (url: string) => {
      if (url === "/api/v1/desktop/projects") return { projects: [PROJECT] };
      if (url === "/api/v1/desktop/projects/p1") return { project: PROJECT };
      if (url === "/api/v1/desktop/projects/p1/artifacts") return { tree: TREE };
      if (url.includes("/artifacts/")) return { content: "1\n2\n3\n4\n5\n6\n7", binary: false };
      if (url.endsWith("/pipeline/runs")) return { runs: [] };
      return {};
    });
  });

  it("协作空间在桌面壳内打开且聊天保持挂载", async () => {
    render(<DesktopWorkspacePage />);
    expect(await screen.findByTestId("file-view")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("workspace-entry"));

    expect(await screen.findByTestId("workspace-home")).toBeInTheDocument();
    expect(mockPush).not.toHaveBeenCalled();
    expect(screen.queryByTestId("file-view")).not.toBeInTheDocument();
    expect(screen.getByPlaceholderText(/输入需求/)).toBeInTheDocument();
  });

  it("浏览器文件深链定位到绝对路径对应的产物与行号", async () => {
    window.history.pushState({}, "", "/desktop?projectId=p1&file=%2Ftmp%2Fp1%2Fcode%2Fmain.c&line=7");
    render(<DesktopWorkspacePage />);
    expect(await screen.findByTestId("file-view")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId("file-view")).toHaveTextContent("code/main.c:7"));
  });

  it("产物与失败步骤回到桌面文件和运行详情", async () => {
    render(<DesktopWorkspacePage />);
    expect(await screen.findByTestId("file-view")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("workspace-entry"));
    fireEvent.click(await screen.findByTestId("mock-open-artifact"));

    await waitFor(() => expect(screen.getByTestId("file-view")).toHaveTextContent("code/main.c:7"));
    expect(screen.queryByTestId("workspace-home")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("workspace-entry"));
    fireEvent.click(await screen.findByTestId("mock-open-failure"));
    expect(screen.getByTestId("run-detail-job")).toHaveTextContent("job-1");
  });
});
