/**
 * WorkspaceKanban / AgentColumn / ArtifactCard 渲染测试（b1 / A10）：
 *  - 8 列按 agent 顺序渲染
 *  - running 列高亮 currentStep；idle 列无高亮
 *  - 空状态：无 active run → 「启动流水线」入口
 *  - 产物卡片点击展开显示路径
 */
import { fireEvent, render, screen } from "@testing-library/react";

jest.mock("@/lib/use-workspace");

import { useWorkspace } from "@/lib/use-workspace";
import { WorkspaceKanban } from "@/components/workspace/workspace-kanban";
import type { WorkspaceState, AgentColumn as AgentColumnType } from "@/lib/use-workspace";

const useWsMock = useWorkspace as unknown as jest.Mock;

const AGENT_ORDER = ["小明", "小克", "小马", "小仓", "Hermes", "Claude", "Codex", "QEMU"];

function makeColumns(): AgentColumnType[] {
  return AGENT_ORDER.map((agent, i) => ({
    agent,
    role: ["pm", "developer", "qa", "cm", "requirements", "architect", "verifier", "tool"][i],
    status: "idle" as const,
    currentStep: null,
    steps: [],
    artifacts: [],
  }));
}

function makeState(overrides: Partial<WorkspaceState> = {}): WorkspaceState {
  return {
    workspace: { id: 1, name: "测试空间", status: "idle", memoryBankId: "default", activeProjectId: "p1" },
    projects: [{ projectId: "p1", role: "primary", joinedAt: null, projectName: null }],
    columns: makeColumns(),
    activeRun: null,
    activeProjectId: "p1",
    connection: "live",
    lastEventId: 0,
    error: null,
    loading: false,
    pendingAction: null,
    notice: null,
    ...overrides,
  };
}

describe("WorkspaceKanban", () => {
  beforeEach(() => useWsMock.mockReset());

  it("渲染 8 列并按 agent 顺序排列", () => {
    useWsMock.mockReturnValue({ state: makeState(), refresh: jest.fn() });
    render(<WorkspaceKanban projectId="p1" />);
    const cols = screen.getAllByTestId(/^agent-column-/);
    expect(cols).toHaveLength(8);
    expect(cols.map((c) => c.getAttribute("data-testid"))).toEqual(
      AGENT_ORDER.map((a) => `agent-column-${a}`),
    );
  });

  it("running 列高亮 currentStep，idle 列无高亮", () => {
    const cols = makeColumns();
    const xiaoke = cols.find((c) => c.agent === "小克")!;
    xiaoke.status = "running";
    xiaoke.currentStep = {
      stepId: "sys-verification",
      name: "集成验证",
      agent: "小克",
      status: "running",
      startedAt: null,
      completedAt: null,
      durationS: 0,
      error: null,
      outputPath: null,
    };
    useWsMock.mockReturnValue({ state: makeState({ columns: cols }), refresh: jest.fn() });

    render(<WorkspaceKanban projectId="p1" />);
    const xiaokeCol = screen.getByTestId("agent-column-小克");
    expect(xiaokeCol.getAttribute("data-status")).toBe("running");
    expect(screen.getAllByTestId("current-step-highlight")).toHaveLength(1);

    const xiaomingCol = screen.getByTestId("agent-column-小明");
    expect(xiaomingCol.getAttribute("data-status")).toBe("idle");
    expect(() => screen.getByText("集成验证")).not.toThrow(); // 高亮文案出现
  });

  it("无 active run 且无列时显示空状态与启动入口", () => {
    useWsMock.mockReturnValue({
      state: makeState({ columns: [], activeRun: null, loading: false }),
      refresh: jest.fn(),
    });
    render(<WorkspaceKanban projectId="p1" />);
    expect(screen.getByTestId("kanban-empty")).toBeInTheDocument();
    expect(screen.getByText("返回桌面启动流水线")).toBeInTheDocument();
    expect(screen.queryByTestId("kanban-columns")).not.toBeInTheDocument();
  });

  it("加载中显示骨架屏", () => {
    useWsMock.mockReturnValue({ state: makeState({ loading: true, columns: [] }), refresh: jest.fn() });
    render(<WorkspaceKanban projectId="p1" />);
    expect(screen.getByTestId("kanban-loading")).toBeInTheDocument();
  });

  it("连接断开显示 degraded 横幅", () => {
    useWsMock.mockReturnValue({ state: makeState({ connection: "degraded" }), refresh: jest.fn() });
    render(<WorkspaceKanban projectId="p1" />);
    expect(screen.getByTestId("conn-degraded")).toBeInTheDocument();
  });

  it("产物卡片点击展开显示路径", () => {
    const cols = makeColumns();
    cols[0].artifacts = [{ path: "/proj/design/srs.md", name: "srs.md", stepId: "sys-requirements" }];
    useWsMock.mockReturnValue({ state: makeState({ columns: cols }), refresh: jest.fn() });
    render(<WorkspaceKanban projectId="p1" />);

    const card = screen.getByTestId("artifact-/proj/design/srs.md");
    expect(screen.queryByText("/proj/design/srs.md")).not.toBeInTheDocument();
    fireEvent.click(card);
    expect(screen.getByText("/proj/design/srs.md")).toBeInTheDocument();
  });

  it("产物打开入口回传路径与行号", () => {
    const onOpenArtifact = jest.fn();
    const cols = makeColumns();
    cols[0].artifacts = [{
      path: "/proj/design/srs.md", name: "srs.md", stepId: "sys-requirements", line: 12,
    } as AgentColumnType["artifacts"][number]];
    useWsMock.mockReturnValue({ state: makeState({ columns: cols }), refresh: jest.fn() });
    render(<WorkspaceKanban {...({ projectId: "p1", onOpenArtifact } as any)} />);

    fireEvent.click(screen.getByTestId("artifact-open-/proj/design/srs.md"));
    expect(onOpenArtifact).toHaveBeenCalledWith("/proj/design/srs.md", 12);
  });

  it("失败步骤展示错误摘要并提供日志与重试入口", () => {
    const onOpenFailure = jest.fn();
    const cols = makeColumns();
    cols[0].status = "failed";
    cols[0].steps = [{
      stepId: "sys-requirements", name: "需求生成", agent: "小明", status: "failed",
      startedAt: null, completedAt: null, durationS: 1, error: "模型输出不完整", outputPath: null,
    }];
    useWsMock.mockReturnValue({
      state: makeState({
        columns: cols,
        activeRun: {
          runId: "r1", pipelineName: "full", status: "failed",
          startedAt: null, finishedAt: null, steps: cols[0].steps,
        },
      }),
      refresh: jest.fn(),
    });
    render(<WorkspaceKanban {...({ projectId: "p1", onOpenFailure } as any)} />);

    expect(screen.getByTestId("step-error-sys-requirements")).toHaveTextContent("模型输出不完整");
    fireEvent.click(screen.getByTestId("step-open-failure-sys-requirements"));
    expect(onOpenFailure).toHaveBeenCalledWith("r1", "sys-requirements");
  });
});
