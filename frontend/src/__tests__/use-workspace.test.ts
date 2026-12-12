/**
 * useWorkspace 单测（b1 / A9）：
 *  - 纯 reducer applyWorkspaceFrame：快照 + pipeline 事件序列 → state 演进
 *  - run_id 不匹配 / 未知事件 → 原样忽略（非致命）
 *  - hook 首屏 GET 快照填充 state；SSE 连接 live / 断连 degraded
 */
import { act, renderHook, waitFor } from "@testing-library/react";

jest.mock("@/lib/api-fetch", () => ({ apiFetch: jest.fn() }));
jest.mock("@/lib/use-realtime-feed");

import { apiFetch } from "@/lib/api-fetch";
import { useRealtimeFeed } from "@/lib/use-realtime-feed";
import {
  applyWorkspaceFrame,
  emptyState,
  snapshotToState,
  useWorkspace,
  type WorkspaceState,
} from "@/lib/use-workspace";
import type { RealtimeFrame } from "@/lib/use-realtime-feed";

const apiMock = apiFetch as unknown as jest.Mock;
const feedMock = useRealtimeFeed as unknown as jest.Mock;

function frame(overrides: Record<string, unknown> = {}): RealtimeFrame {
  return {
    id: 1,
    ts: Date.now(),
    topic: "pipeline",
    payload: {},
    ...overrides,
  } as unknown as RealtimeFrame;
}

function baseSnapshot() {
  return {
    workspace: {
      id: 7,
      name: "项目 p1 的协作空间",
      status: "idle",
      memory_bank_id: "default",
      active_project_id: "p1",
    },
    projects: [
      { project_id: "p1", role: "primary", joined_at: "2026-01-01T00:00:00", project_name: null },
    ],
    active_project_id: "p1",
    active_run: {
      run_id: "r1",
      pipeline_name: "full",
      status: "running",
      started_at: "2026-01-01T00:00:00",
      finished_at: null,
      steps: [],
    },
    columns: [
      { agent: "小明", role: "pm", status: "idle", current_step: null, steps: [], artifacts: [] },
      { agent: "小克", role: "developer", status: "idle", current_step: null, steps: [], artifacts: [] },
    ],
  };
}

function stateFrom(snap: ReturnType<typeof baseSnapshot>): WorkspaceState {
  return snapshotToState(snap as never, emptyState());
}

describe("applyWorkspaceFrame reducer", () => {
  it("stage_start 标记对应列 running 并设置 currentStep", () => {
    const state = stateFrom(baseSnapshot());
    const next = applyWorkspaceFrame(
      state,
      frame({
        id: 2,
        payload: { kind: "stage_start", run_id: "r1", step_key: "sys-verification", step_title: "集成验证", agent: "小克" },
      }),
    );
    const col = next.columns.find((c) => c.agent === "小克")!;
    expect(col.status).toBe("running");
    expect(col.currentStep?.stepId).toBe("sys-verification");
    expect(col.currentStep?.status).toBe("running");
    expect(next.columns.find((c) => c.agent === "小明")!.status).toBe("idle"); // 其它列不动
    expect(next.workspace?.status).toBe("running");
    expect(next.lastEventId).toBe(2);
  });

  it("stage_end 把步骤置为 passed 并重算列状态为 done", () => {
    let state = stateFrom(baseSnapshot());
    state = applyWorkspaceFrame(
      state,
      frame({ payload: { kind: "stage_start", run_id: "r1", step_key: "sys-requirements", step_title: "需求", agent: "小明" } }),
    );
    const next = applyWorkspaceFrame(
      state,
      frame({ payload: { kind: "stage_end", run_id: "r1", step_key: "sys-requirements", agent: "小明", status: "passed" } }),
    );
    const col = next.columns.find((c) => c.agent === "小明")!;
    expect(col.steps[0].status).toBe("passed");
    expect(col.status).toBe("done");
  });

  it("stage_end 保留失败错误摘要与产物定位信息", () => {
    let state = stateFrom(baseSnapshot());
    state = applyWorkspaceFrame(
      state,
      frame({ payload: { kind: "stage_start", run_id: "r1", step_key: "sys-verification", agent: "小克" } }),
    );
    const next = applyWorkspaceFrame(
      state,
      frame({ payload: {
        kind: "stage_end", run_id: "r1", step_key: "sys-verification", agent: "小克",
        status: "failed", error: "编译失败", output_path: "/tmp/report.json", duration_s: 1.5,
      } }),
    );
    const step = next.columns.find((c) => c.agent === "小克")!.steps[0];
    expect(step.status).toBe("failed");
    expect(step.error).toBe("编译失败");
    expect(step.outputPath).toBe("/tmp/report.json");
    expect(step.durationS).toBe(1.5);
  });

  it("run_done 更新 activeRun 与 workspace 状态", () => {
    const state = stateFrom(baseSnapshot());
    const next = applyWorkspaceFrame(
      state,
      frame({ payload: { kind: "run_done", run_id: "r1", status: "failed" } }),
    );
    expect(next.activeRun?.status).toBe("failed");
    expect(next.workspace?.status).toBe("failed");
  });

  it("file_produced 向对应列追加 artifact", () => {
    let state = stateFrom(baseSnapshot());
    state = applyWorkspaceFrame(
      state,
      frame({ payload: { kind: "stage_start", run_id: "r1", step_key: "sys-requirements", agent: "小明" } }),
    );
    const next = applyWorkspaceFrame(
      state,
      frame({ payload: { kind: "file_produced", run_id: "r1", step_key: "sys-requirements", file_path: "/tmp/srs.md" } }),
    );
    const col = next.columns.find((c) => c.agent === "小明")!;
    expect(col.artifacts).toHaveLength(1);
    expect(col.artifacts[0].path).toBe("/tmp/srs.md");
  });

  it("run_id 不匹配的事件被忽略（不污染列）", () => {
    const state = stateFrom(baseSnapshot());
    const next = applyWorkspaceFrame(
      state,
      frame({ payload: { kind: "stage_start", run_id: "r-other", step_key: "x", agent: "小克" } }),
    );
    expect(next.columns.find((c) => c.agent === "小克")!.status).toBe("idle");
    expect(next).toBe(state); // 原样返回
  });

  it("未知 kind 事件不改变列状态（仅推进 lastEventId）", () => {
    const state = stateFrom(baseSnapshot());
    const next = applyWorkspaceFrame(state, frame({ id: 5, payload: { kind: "something_else" } }));
    expect(next.columns).toEqual(state.columns); // 列不被污染
    expect(next.columns.find((c) => c.agent === "小克")!.status).toBe("idle");
    expect(next.lastEventId).toBe(5);
  });
});

describe("useWorkspace hook", () => {
  beforeEach(() => {
    apiMock.mockReset();
    feedMock.mockReset();
  });

  it("首屏 GET 快照并填充 state", async () => {
    apiMock.mockResolvedValue(baseSnapshot());
    const { result } = renderHook(() => useWorkspace("p1"));
    await waitFor(() => expect(result.current.state.loading).toBe(false));
    expect(apiMock).toHaveBeenCalledWith("/api/v1/workspaces/by-project/p1");
    expect(result.current.state.workspace?.id).toBe(7);
    expect(result.current.state.activeProjectId).toBe("p1");
    expect(result.current.state.columns).toHaveLength(2);
  });

  it("单实例：连接状态随回调演进 + 事件投影到 columns", async () => {
    apiMock.mockResolvedValue(baseSnapshot());
    const { result } = renderHook(() => useWorkspace("p1"));
    await waitFor(() => expect(result.current.state.loading).toBe(false));
    const opts = feedMock.mock.calls[0][0];

    act(() => opts.onConnect());
    expect(result.current.state.connection).toBe("live");

    act(() => opts.onDisconnect());
    expect(result.current.state.connection).toBe("degraded");

    act(() =>
      opts.onEvent(
        frame({
          payload: { kind: "stage_start", run_id: "r1", step_key: "sys-verification", agent: "小克" },
        }),
      ),
    );
    expect(result.current.state.columns.find((c) => c.agent === "小克")!.status).toBe("running");
  });

  it("projectId 为空时不发起首屏请求，且实时订阅被禁用", () => {
    renderHook(() => useWorkspace(null));
    expect(apiMock).not.toHaveBeenCalled();
    expect(feedMock).toHaveBeenCalledWith(expect.objectContaining({ enabled: false }));
  });

  it("GET 失败时记录 error 且不崩", async () => {
    apiMock.mockRejectedValue(new Error("boom"));
    const { result } = renderHook(() => useWorkspace("p1"));
    await waitFor(() => expect(result.current.state.error).toBe("boom"));
    expect(result.current.state.loading).toBe(false);
  });

  it("v4：看板首屏 502/非 JSON 映射为友好提示", async () => {
    apiMock.mockRejectedValue(new Error("Non-JSON response (502): <!DOCTYPE html>"));
    const { result } = renderHook(() => useWorkspace("p1"));
    await waitFor(() =>
      expect(result.current.state.error).toBe("后端服务暂不可用，请确认服务已启动后点击重试"),
    );
  });
});

describe("useWorkspace v2 actions", () => {
  beforeEach(() => {
    apiMock.mockReset();
    feedMock.mockReset();
  });

  function snapWithActive(pid: string) {
    const s = baseSnapshot();
    s.active_project_id = pid;
    s.active_run = { ...s.active_run!, run_id: pid === "p2" ? "r2" : "r1" };
    if (pid === "p2") {
      s.projects = [
        { project_id: "p1", role: "primary", joined_at: "2026-01-01T00:00:00", project_name: null },
        { project_id: "p2", role: "member", joined_at: "2026-01-01T00:00:00", project_name: null },
      ];
    }
    return s;
  }

  it("selectProject 调 PUT 并替换 state", async () => {
    apiMock.mockResolvedValueOnce(baseSnapshot());
    apiMock.mockResolvedValueOnce(snapWithActive("p2"));
    const { result } = renderHook(() => useWorkspace("p1"));
    await waitFor(() => expect(result.current.state.loading).toBe(false));
    await act(async () => { await result.current.selectProject("p2"); });
    const [url, opts] = apiMock.mock.calls[1];
    expect(url).toBe("/api/v1/workspaces/7/active-project");
    expect(opts).toEqual(expect.objectContaining({ method: "PUT" }));
    expect(JSON.parse(opts.body as string)).toEqual({ project_id: "p2" });
    expect(result.current.state.activeProjectId).toBe("p2");
  });

  it("removeProject 调 DELETE", async () => {
    apiMock.mockResolvedValueOnce(baseSnapshot());
    apiMock.mockResolvedValueOnce(snapWithActive("p1"));
    const { result } = renderHook(() => useWorkspace("p1"));
    await waitFor(() => expect(result.current.state.loading).toBe(false));
    await act(async () => { await result.current.removeProject("p2"); });
    const [url, opts] = apiMock.mock.calls[1];
    expect(url).toBe("/api/v1/workspaces/7/projects/p2");
    expect(opts.method).toBe("DELETE");
  });

  it("addProject 调 POST，失败时返回 false、置 error 并清除 pending", async () => {
    apiMock.mockResolvedValueOnce(baseSnapshot());
    apiMock.mockRejectedValueOnce(new Error("project_already_member"));
    const { result } = renderHook(() => useWorkspace("p1"));
    await waitFor(() => expect(result.current.state.loading).toBe(false));
    let added = true;
    await act(async () => { added = await result.current.addProject("p1"); });
    const [url, opts] = apiMock.mock.calls[1];
    expect(url).toBe("/api/v1/workspaces/7/projects");
    expect(opts.method).toBe("POST");
    expect(added).toBe(false);
    expect(result.current.state.error).toBe("project_already_member");
    expect(result.current.state.pendingAction).toBeNull();
    expect(result.current.state.notice).toBeNull();
  });

  it("添加成功返回 true 并给出结果提示", async () => {
    apiMock.mockResolvedValueOnce(baseSnapshot());
    apiMock.mockResolvedValueOnce(snapWithActive("p2"));
    const { result } = renderHook(() => useWorkspace("p1"));
    await waitFor(() => expect(result.current.state.loading).toBe(false));
    let added = false;
    await act(async () => { added = await result.current.addProject("p2"); });
    expect(added).toBe(true);
    expect(result.current.state.pendingAction).toBeNull();
    expect(result.current.state.notice).toBe("项目已添加到协作空间");
  });

  it("viewProject 纯 GET：顶层切到 viewed，但 workspace.activeProjectId（持久化）不变", async () => {
    const viewed = snapWithActive("p2");
    viewed.workspace.active_project_id = "p1"; // 后端：持久化仍 p1，顶层 viewed p2
    apiMock.mockResolvedValueOnce(baseSnapshot());
    apiMock.mockResolvedValueOnce(viewed);
    const { result } = renderHook(() => useWorkspace("p1"));
    await waitFor(() => expect(result.current.state.loading).toBe(false));
    await act(async () => { await result.current.viewProject("p2"); });
    const [url, opts] = apiMock.mock.calls[1];
    expect(url).toBe("/api/v1/workspaces/7/projects/p2");
    expect(opts.method).toBe("GET");
    expect(result.current.state.activeProjectId).toBe("p2");
    expect(result.current.state.workspace?.activeProjectId).toBe("p1");
  });
});
