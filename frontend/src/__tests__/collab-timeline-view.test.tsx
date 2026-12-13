/**
 * CollabTimeline 渲染测试（ADR-003 P0）：
 *  - 按投影顺序渲染事件，data-kind / data-status 与事件一致
 *  - 产物事件展示完整路径
 *  - 无 active run → 空状态引导启动流水线；loading → 骨架
 */
import { render, screen } from "@testing-library/react";

import { CollabTimeline } from "@/components/workspace/collab-timeline";
import type { ActiveRun, AgentColumn, WorkspaceState } from "@/lib/use-workspace";

const AGENTS: [string, string][] = [
  ["小明", "pm"],
  ["小克", "developer"],
  ["小马", "qa"],
];

function step(overrides: Partial<AgentColumn["steps"][number]>) {
  return {
    stepId: null,
    name: null,
    agent: null,
    status: "pending",
    startedAt: null,
    completedAt: null,
    durationS: 0,
    error: null,
    outputPath: null,
    ...overrides,
  };
}

function makeState(opts: { run?: Partial<ActiveRun> | null; columns?: AgentColumn[] } = {}): WorkspaceState {
  const run: ActiveRun | null =
    opts.run === null
      ? null
      : {
          runId: "r1",
          pipelineName: "full",
          status: "running",
          startedAt: "2026-12-13T10:00:00",
          finishedAt: null,
          steps: [],
          ...opts.run,
        };
  return {
    workspace: { id: 1, name: "测试空间", status: "idle", memoryBankId: "default", activeProjectId: "p1" },
    projects: [{ projectId: "p1", role: "primary", joinedAt: null, projectName: null }],
    columns:
      opts.columns ??
      AGENTS.map(([agent, role]) => ({
        agent,
        role,
        status: "idle" as const,
        currentStep: null,
        steps: [],
        artifacts: [],
      })),
    activeRun: run,
    activeProjectId: "p1",
    connection: "live",
    lastEventId: 0,
    error: null,
    loading: false,
  };
}

describe("CollabTimeline", () => {
  it("按投影顺序渲染 step / artifact / run_done 事件", () => {
    const columns = makeState().columns.map((c) => ({ ...c, steps: [], artifacts: [] }));
    columns[0].steps = [
      step({ stepId: "sys-requirements", name: "需求", agent: "小明", status: "passed", durationS: 3 }),
    ];
    columns[0].artifacts = [{ path: "/proj/design/srs.md", name: "srs.md", stepId: "sys-requirements" }];
    const state = makeState({
      columns,
      run: {
        status: "completed",
        finishedAt: "2026-12-13T10:10:00",
        steps: columns[0].steps,
      },
    });

    render(<CollabTimeline state={state} />);

    const items = screen.getAllByTestId("timeline-item");
    expect(items.map((i) => i.getAttribute("data-kind"))).toEqual([
      "stage_end",
      "file_produced",
      "run_done",
    ]);
    expect(items[0].getAttribute("data-status")).toBe("passed");
    expect(screen.getByText("小明 完成「需求」（耗时 3.0s）")).toBeInTheDocument();
    expect(screen.getByText("/proj/design/srs.md")).toBeInTheDocument();
    expect(screen.getByText("流水线完成（共 1 步 · 1 个产物）")).toBeInTheDocument();
  });

  it("失败步骤以 failed 状态渲染", () => {
    const columns = makeState().columns.map((c) => ({ ...c, steps: [], artifacts: [] }));
    columns[2].steps = [
      step({ stepId: "sys-review", name: "代码评审", agent: "小马", status: "failed", error: "覆盖率不足" }),
    ];
    render(<CollabTimeline state={makeState({ columns, run: { steps: columns[2].steps } })} />);

    const item = screen.getByTestId("timeline-item");
    expect(item.getAttribute("data-status")).toBe("failed");
    expect(screen.getByText("小马 判定「代码评审」失败：覆盖率不足")).toBeInTheDocument();
  });

  it("无 active run 时显示空状态与启动入口", () => {
    render(<CollabTimeline state={makeState({ run: null })} />);
    expect(screen.getByTestId("timeline-empty")).toBeInTheDocument();
    expect(screen.getByText("返回桌面启动流水线")).toBeInTheDocument();
    expect(screen.queryByTestId("timeline-list")).not.toBeInTheDocument();
  });

  it("加载中显示骨架", () => {
    render(<CollabTimeline state={{ ...makeState({ run: null }), loading: true }} />);
    expect(screen.getByTestId("timeline-loading")).toBeInTheDocument();
    expect(screen.queryByTestId("timeline-empty")).not.toBeInTheDocument();
  });
});
