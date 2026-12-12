/**
 * useWorkspaceMemory 单测（v2）：
 *  - 分区拉取 GET /workspaces/{wid}/memory?project_id={pid} → project / shared
 *  - addMemory POST 后自动刷新；shareFact POST /memory/share 后自动刷新
 *  - wid / pid 缺失空态不请求；失败置 error 不崩
 */
import { act, renderHook, waitFor } from "@testing-library/react";

jest.mock("@/lib/api-fetch", () => ({ apiFetch: jest.fn() }));

import { apiFetch } from "@/lib/api-fetch";
import { useWorkspaceMemory } from "@/lib/use-workspace-memory";

const apiMock = apiFetch as unknown as jest.Mock;

function fact(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    entity: "",
    category: "general",
    content: "事实内容",
    trust: 0.5,
    tags: "",
    source: "workspace-ui",
    created_at: "2026-01-01T00:00:00",
    updated_at: "2026-01-01T00:00:00",
    bank_id: "project:p1",
    recall_count: 0,
    status: "active",
    source_reliability: "llm",
    verified_count: 0,
    last_used_at: null,
    distilled_at: null,
    ...overrides,
  };
}

describe("useWorkspaceMemory", () => {
  beforeEach(() => {
    apiMock.mockReset();
  });

  it("拉取分区记忆（project + shared）并归一化 snake→camel", async () => {
    apiMock.mockResolvedValueOnce({
      project: [fact({ id: 1, bank_id: "project:p1" })],
      shared: [fact({ id: 2, bank_id: "ws:7" })],
    });
    const { result } = renderHook(() => useWorkspaceMemory(7, "p1"));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(apiMock).toHaveBeenCalledWith("/api/v1/workspaces/7/memory?project_id=p1");
    expect(result.current.project).toHaveLength(1);
    expect(result.current.project[0].id).toBe(1);
    expect(result.current.project[0].bankId).toBe("project:p1");
    expect(result.current.shared).toHaveLength(1);
    expect(result.current.shared[0].bankId).toBe("ws:7");
  });

  it("wid 或 pid 缺失时不请求，空态 loading=false", () => {
    const { result } = renderHook(() => useWorkspaceMemory(null, "p1"));
    expect(apiMock).not.toHaveBeenCalled();
    expect(result.current.loading).toBe(false);
    expect(result.current.project).toEqual([]);

    const { result: r2 } = renderHook(() => useWorkspaceMemory(7, null));
    expect(apiMock).not.toHaveBeenCalled();
    expect(r2.current.shared).toEqual([]);
  });

  it("GET 失败置 error 且不崩", async () => {
    apiMock.mockRejectedValueOnce(new Error("boom"));
    const { result } = renderHook(() => useWorkspaceMemory(7, "p1"));
    await waitFor(() => expect(result.current.error).toBe("boom"));
    expect(result.current.loading).toBe(false);
  });

  it("v4：502/非 JSON 网关错误映射为友好提示", async () => {
    apiMock.mockRejectedValueOnce(
      new Error("Non-JSON response (502): <!DOCTYPE html><title>Service Unavailable</title>"),
    );
    const { result } = renderHook(() => useWorkspaceMemory(7, "p1"));
    await waitFor(() =>
      expect(result.current.error).toBe("后端服务暂不可用，请确认服务已启动后点击重试"),
    );
  });

  it("addMemory POST 后刷新，body 仅含显式字段", async () => {
    apiMock.mockResolvedValueOnce({ project: [], shared: [] });
    apiMock.mockResolvedValueOnce(fact({ id: 9 })); // POST 回包
    apiMock.mockResolvedValueOnce({ project: [fact({ id: 9 })], shared: [] }); // 刷新
    const { result } = renderHook(() => useWorkspaceMemory(7, "p1"));
    await waitFor(() => expect(result.current.loading).toBe(false));
    await act(async () => {
      await result.current.addMemory({ scope: "project", content: "新事实", category: "decision" });
    });
    const [url, opts] = apiMock.mock.calls[1];
    expect(url).toBe("/api/v1/workspaces/7/memory");
    expect(opts.method).toBe("POST");
    expect(JSON.parse(opts.body as string)).toEqual({
      scope: "project",
      project_id: "p1",
      content: "新事实",
      category: "decision",
    });
    expect(result.current.project[0].id).toBe(9);
  });

  it("shareFact POST /memory/share 后刷新", async () => {
    apiMock.mockResolvedValueOnce({ project: [fact({ id: 5 })], shared: [] });
    apiMock.mockResolvedValueOnce(fact({ id: 6, bank_id: "ws:7" })); // POST 回包
    apiMock.mockResolvedValueOnce({
      project: [fact({ id: 5 })],
      shared: [fact({ id: 6, bank_id: "ws:7" })],
    }); // 刷新
    const { result } = renderHook(() => useWorkspaceMemory(7, "p1"));
    await waitFor(() => expect(result.current.loading).toBe(false));
    await act(async () => {
      await result.current.shareFact(5);
    });
    const [url, opts] = apiMock.mock.calls[1];
    expect(url).toBe("/api/v1/workspaces/7/memory/share");
    expect(opts.method).toBe("POST");
    expect(JSON.parse(opts.body as string)).toEqual({ project_id: "p1", fact_id: 5 });
    expect(result.current.shared).toHaveLength(1);
    expect(result.current.shared[0].id).toBe(6);
  });

  it("archiveFact DELETE /memory/{fid} 后刷新，归档事实从列表消失", async () => {
    apiMock.mockResolvedValueOnce({ project: [fact({ id: 5 })], shared: [] });
    apiMock.mockResolvedValueOnce(fact({ id: 5, status: "archived" })); // DELETE 回包
    apiMock.mockResolvedValueOnce({ project: [], shared: [] }); // 刷新后不再返回
    const { result } = renderHook(() => useWorkspaceMemory(7, "p1"));
    await waitFor(() => expect(result.current.loading).toBe(false));
    await act(async () => {
      await result.current.archiveFact(5);
    });
    const [url, opts] = apiMock.mock.calls[1];
    expect(url).toBe("/api/v1/workspaces/7/memory/5?project_id=p1");
    expect(opts.method).toBe("DELETE");
    expect(result.current.project).toHaveLength(0);
    expect(result.current.lastArchived?.id).toBe(5);
    expect(result.current.pendingAction).toBeNull();
  });

  it("restoreFact 撤销归档并重新显示记忆", async () => {
    apiMock.mockResolvedValueOnce({ project: [fact({ id: 5 })], shared: [] });
    apiMock.mockResolvedValueOnce(fact({ id: 5, status: "archived" }));
    apiMock.mockResolvedValueOnce({ project: [], shared: [] });
    apiMock.mockResolvedValueOnce(fact({ id: 5, status: "active" }));
    apiMock.mockResolvedValueOnce({ project: [fact({ id: 5 })], shared: [] });
    const { result } = renderHook(() => useWorkspaceMemory(7, "p1"));
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(async () => { await result.current.archiveFact(5); });
    let restored = false;
    await act(async () => { restored = await result.current.restoreFact(5); });

    expect(restored).toBe(true);
    const [url, opts] = apiMock.mock.calls[3];
    expect(url).toBe("/api/v1/workspaces/7/memory/5/restore?project_id=p1");
    expect(opts.method).toBe("POST");
    expect(result.current.lastArchived).toBeNull();
    expect(result.current.project).toHaveLength(1);
    expect(result.current.notice).toBe("已撤销归档");
  });

  it("写入失败返回 false、保留错误并清除 pending", async () => {
    apiMock.mockResolvedValueOnce({ project: [], shared: [] });
    apiMock.mockRejectedValueOnce(new Error("write failed"));
    const { result } = renderHook(() => useWorkspaceMemory(7, "p1"));
    await waitFor(() => expect(result.current.loading).toBe(false));

    let added = true;
    await act(async () => {
      added = await result.current.addMemory({ scope: "project", content: "保留这段输入" });
    });
    expect(added).toBe(false);
    expect(result.current.error).toBe("write failed");
    expect(result.current.pendingAction).toBeNull();
    expect(result.current.notice).toBeNull();
  });
});
