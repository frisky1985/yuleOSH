/**
 * 能力检测单测：浏览器不得拿到桌面桥接，只有 preload 明确标记 isDesktop
 * 才允许走原生能力。
 */
import { renderHook } from "@testing-library/react";
import { getDesktopBridge, useHasMounted, useIsDesktop } from "@/lib/desktop-bridge";

describe("desktop-bridge", () => {
  afterEach(() => {
    delete window.electronAPI;
  });

  it("浏览器环境返回 null", () => {
    expect(getDesktopBridge()).toBeNull();
  });

  it("非桌面标识返回 null", () => {
    window.electronAPI = { isDesktop: false };
    expect(getDesktopBridge()).toBeNull();
  });

  it("桌面环境返回同一个桥接对象", () => {
    const bridge = { isDesktop: true };
    window.electronAPI = bridge;
    expect(getDesktopBridge()).toBe(bridge);
  });

  it("useIsDesktop 在挂载后识别桌面环境", () => {
    window.electronAPI = { isDesktop: true };
    const { result } = renderHook(() => useIsDesktop());
    expect(result.current).toBe(true);
  });

  it("useIsDesktop 在浏览器环境保持 false", () => {
    const { result } = renderHook(() => useIsDesktop());
    expect(result.current).toBe(false);
  });

  it("useHasMounted 在客户端挂载后为 true", () => {
    const { result } = renderHook(() => useHasMounted());
    expect(result.current).toBe(true);
  });
});
