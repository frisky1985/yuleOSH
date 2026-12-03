"use client";

/**
 * 桌面能力检测桥接。
 *
 * 设计边界（Web / 桌面 / CLI）：
 *  - HTTP 能完成的操作（流水线、评审、证据、角色等）在浏览器与桌面端都可用；
 *  - 只有依赖本地原生能力的操作（文件对话框、文件管理器定位、托盘、通知、
 *    后端生命周期）才需要 Electron preload 暴露的 `window.electronAPI`。
 *
 * 因此 Web 端不应调用这些原生方法，而是通过本模块判断能力后再降级，
 * 同一份 UI 不做分叉。
 *
 * 注意：`isDesktop` 不能在模块作用域判断——静态导出/SSR 首次渲染时
 * `window` 不存在，模块级常量会与客户端 hydration 结果不一致。
 * 必须使用 `useIsDesktop()` / `useDesktopBridge()` 在挂载后再修正。
 */

import { useSyncExternalStore } from "react";

/** Electron preload 暴露给我方前端的最小桥接面（只列实际用到的能力）。 */
export interface DesktopBridge {
  isDesktop?: boolean;
  platform?: string;
  getBackendStatus?: () => Promise<{ running?: boolean; url?: string | null }>;
  onBackendReady?: (callback: () => void) => () => void;
  onBackendError?: (callback: (message?: string) => void) => () => void;
  getVersion?: () => Promise<string>;
  notify?: (payload: { title?: string; body?: string }) => Promise<boolean>;
  openFile?: (options?: {
    title?: string;
    filters?: { name: string; extensions: string[] }[];
  }) => Promise<string | null>;
  readFile?: (filePath: string) => Promise<{ ok: boolean; content?: string; error?: string }>;
  revealArtifact?: (
    projectId: string,
    relPath: string,
  ) => Promise<{ ok: boolean; path?: string; error?: string }>;
  updateTray?: (payload: {
    recentProjects?: { id: string; name: string }[];
    pipeline?: { running: boolean; progress: number; stage?: string | null };
  }) => Promise<{ ok: boolean }>;
  onOpenProject?: (callback: (projectId: string) => void) => () => void;
  onDeepLink?: (callback: (url: string) => void) => () => void;
}

declare global {
  interface Window {
    electronAPI?: DesktopBridge;
  }
}

/** 当前是否运行在 Electron 渲染进程；非桌面环境返回 null。 */
export function getDesktopBridge(): DesktopBridge | null {
  if (typeof window === "undefined") return null;
  const api = window.electronAPI;
  return api?.isDesktop === true ? api : null;
}

/** 桥接对象在页面生命周期内不会变化，无需订阅。 */
const subscribe = () => () => {};

/** 服务端/静态预渲染阶段没有 window，视为非桌面。 */
const getServerSnapshot = () => null;

/**
 * SSR 安全的桥接对象：服务端快照为 null，客户端直接读取 preload 注入的对象。
 * 用 useSyncExternalStore 而非 effect + setState，避免级联渲染与 hydration 不一致。
 */
export function useDesktopBridge(): DesktopBridge | null {
  return useSyncExternalStore(subscribe, getDesktopBridge, getServerSnapshot);
}

/** 当前是否处于桌面端（SSR 首帧为 false，挂载后修正）。 */
export function useIsDesktop(): boolean {
  return useDesktopBridge() !== null;
}

const emptySubscribe = () => () => {};

/**
 * 是否已完成客户端挂载。
 * 用于区分「服务端预渲染、环境未知」与「浏览器环境」：
 * 挂载前不渲染仅 Web 可见的品牌/入口，避免桌面端启动时闪出 Web 文案。
 */
export function useHasMounted(): boolean {
  return useSyncExternalStore(emptySubscribe, () => true, () => false);
}
