/**
 * useFileNavigation 单测：验证文件选择入栈、前进后退、复制路径与桌面定位。
 */
import { act, renderHook } from "@testing-library/react";

import { apiFetch } from "@/lib/api-fetch";
import { getDesktopBridge } from "@/lib/desktop-bridge";
import { useFileNavigation } from "@/app/desktop/hooks/use-file-navigation";

jest.mock("@/lib/api-fetch", () => ({ apiFetch: jest.fn() }));
jest.mock("@/lib/desktop-bridge", () => ({ getDesktopBridge: jest.fn() }));

const apiMock = apiFetch as unknown as jest.Mock;
const bridgeMock = getDesktopBridge as jest.Mock;

function buildArgs(overrides: Record<string, unknown> = {}) {
  const historyRef = { current: { list: [] as string[], index: -1 } };
  const args = {
    activeId: "p1",
    selectedFile: "requirements/requirements.md",
    openSections: { requirements: false } as Record<string, boolean>,
    historyRef,
    goHistoryRef: { current: jest.fn() },
    setSelectedFile: jest.fn(),
    setHighlightLine: jest.fn(),
    setLineStart: jest.fn(),
    setLineEnd: jest.fn(),
    setFileContent: jest.fn(),
    setFileNotice: jest.fn(),
    setOpenSections: jest.fn(),
    setRecentFiles: jest.fn(),
    setHistory: jest.fn(),
    setHistoryIndex: jest.fn(),
    setCopiedPath: jest.fn(),
    pushAssistant: jest.fn(),
    ...overrides,
  };
  return { args, historyRef };
}

describe("useFileNavigation", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    apiMock.mockResolvedValue({ content: "文件内容", binary: false });
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: jest.fn().mockResolvedValue(undefined) },
    });
  });

  it("选择文件时写入历史栈、最近打开并展开分区", async () => {
    const { args, historyRef } = buildArgs();
    const { result } = renderHook(() => useFileNavigation(args));

    await act(async () => {
      await result.current.handleSelectFile("design/arch.md");
    });

    expect(historyRef.current).toEqual({ list: ["design/arch.md"], index: 0 });
    expect(args.setHistory).toHaveBeenCalledWith(["design/arch.md"]);
    expect(args.setHistoryIndex).toHaveBeenCalledWith(0);
    expect(args.setRecentFiles).toHaveBeenCalled();
    expect(args.setSelectedFile).toHaveBeenCalledWith("design/arch.md");
    expect(args.setFileContent).toHaveBeenCalledWith("文件内容");
    expect(args.setOpenSections).toHaveBeenCalled();
    expect(apiFetch).toHaveBeenCalledWith(
      "/api/v1/desktop/projects/p1/artifacts/design/arch.md",
    );
  });

  it("pushHistory=false 时不重复入栈", async () => {
    const historyRef = { current: { list: ["a.md"], index: 0 } };
    const { args } = buildArgs({ historyRef });
    const { result } = renderHook(() => useFileNavigation(args));

    await act(async () => {
      await result.current.handleSelectFile("b.md", { pushHistory: false });
    });

    expect(args.setHistory).not.toHaveBeenCalled();
    expect(historyRef.current).toEqual({ list: ["a.md"], index: 0 });
  });

  it("前进后退切换历史并读取目标文件", async () => {
    const historyRef = { current: { list: ["a.md", "b.md"], index: 1 } };
    const { args } = buildArgs({ historyRef });
    const { result } = renderHook(() => useFileNavigation(args));

    await act(async () => {
      result.current.goHistory(-1);
    });

    expect(historyRef.current.index).toBe(0);
    expect(args.setHistoryIndex).toHaveBeenCalledWith(0);
    expect(apiFetch).toHaveBeenCalledWith("/api/v1/desktop/projects/p1/artifacts/a.md");
  });

  it("复制路径成功后 1.5s 复位提示状态", async () => {
    jest.useFakeTimers();
    const { args } = buildArgs();
    const { result } = renderHook(() => useFileNavigation(args));

    await act(async () => {
      await result.current.copySelectedPath();
    });

    expect(navigator.clipboard.writeText).toHaveBeenCalledWith("requirements/requirements.md");
    expect(args.setCopiedPath).toHaveBeenCalledWith(true);

    act(() => {
      jest.advanceTimersByTime(1500);
    });
    expect(args.setCopiedPath).toHaveBeenCalledWith(false);
    jest.useRealTimers();
  });

  it("桌面桥不可用时提示仅桌面端可用", async () => {
    const { args } = buildArgs();
    bridgeMock.mockReturnValue(null);
    const { result } = renderHook(() => useFileNavigation(args));

    await act(async () => {
      await result.current.revealSelectedFile();
    });

    expect(args.pushAssistant).toHaveBeenCalledWith("「在文件管理器中显示」仅在桌面端可用。");
  });

  it("桌面定位失败时回传错误信息", async () => {
    const { args } = buildArgs();
    bridgeMock.mockReturnValue({
      revealArtifact: jest.fn().mockResolvedValue({ ok: false, error: "not found" }),
    });
    const { result } = renderHook(() => useFileNavigation(args));

    await act(async () => {
      await result.current.revealSelectedFile();
    });

    expect(args.pushAssistant).toHaveBeenCalledWith("无法在文件管理器中显示: not found");
  });
});
