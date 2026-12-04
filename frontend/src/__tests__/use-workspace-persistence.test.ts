/**
 * useWorkspacePersistence 单测：验证首帧恢复、恢复后写回与损坏数据回落。
 */
import { act, renderHook, waitFor } from "@testing-library/react";

import { useWorkspacePersistence } from "@/app/desktop/hooks/use-workspace-persistence";
import { NOTIFY_STATE_KEY, WORKSPACE_STATE_KEY } from "@/app/desktop/workspace-state";

describe("useWorkspacePersistence", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("首帧恢复已保存的工作现场并同步通知开关", async () => {
    window.localStorage.setItem(
      WORKSPACE_STATE_KEY,
      JSON.stringify({
        activeId: "p1",
        query: "arch",
        onlyWithFiles: true,
        openSections: { requirements: false, code: true },
        reviewFilter: "needs_revision",
        recentFiles: ["design/arch.md"],
        notificationsOn: false,
        selectedFile: "design/arch.md",
      }),
    );

    const { result } = renderHook(() => useWorkspacePersistence());

    await waitFor(() => expect(result.current.activeId).toBe("p1"));
    expect(result.current.query).toBe("arch");
    expect(result.current.onlyWithFiles).toBe(true);
    expect(result.current.openSections).toEqual({ requirements: false, code: true });
    expect(result.current.reviewFilter).toBe("needs_revision");
    expect(result.current.recentFiles).toEqual(["design/arch.md"]);
    expect(result.current.notificationsOn).toBe(false);
    expect(result.current.restoredRef.current.activeId).toBe("p1");
    expect(window.localStorage.getItem(NOTIFY_STATE_KEY)).toBe("off");
  });

  it("恢复完成后把状态变更写回 localStorage", async () => {
    const { result } = renderHook(() => useWorkspacePersistence());

    await waitFor(() => expect(window.localStorage.getItem(WORKSPACE_STATE_KEY)).not.toBeNull());

    act(() => result.current.setQuery("hello"));

    await waitFor(() => {
      const saved = JSON.parse(window.localStorage.getItem(WORKSPACE_STATE_KEY) || "{}");
      expect(saved.query).toBe("hello");
    });
  });

  it("存储内容损坏时回落到默认值", async () => {
    window.localStorage.setItem(WORKSPACE_STATE_KEY, "{oops");

    const { result } = renderHook(() => useWorkspacePersistence());

    await waitFor(() => expect(result.current.notificationsOn).toBe(true));
    expect(result.current.activeId).toBeNull();
    expect(result.current.query).toBe("");
    expect(result.current.openSections.requirements).toBe(true);
    expect(result.current.restoredRef.current).toEqual({});
  });
});
