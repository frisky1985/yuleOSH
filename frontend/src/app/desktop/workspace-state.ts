import { getDesktopBridge } from "@/lib/desktop-bridge";
import type { ReviewFilter } from "@/lib/review-status";

export interface ProjectMeta {
  id: string;
  name: string;
  description: string;
  created_at: string;
  updated_at: string;
  pipeline_runs: number;
  last_pipeline_status: string | null;
  cloud_synced: boolean;
  last_synced_at: string | null;
  artifacts?: Record<string, { path: string; exists: boolean; file_count: number }>;
}

export interface PipelineRun {
  job_id: string;
  status: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  timestamp: string;
}

export const WORKSPACE_STATE_KEY = "yuleosh.desktop.workspace.v1";

export interface PersistedWorkspaceState {
  activeId?: string | null;
  openSections?: Record<string, boolean>;
  selectedFile?: string | null;
  query?: string;
  onlyWithFiles?: boolean;
  reviewFilter?: ReviewFilter;
  /** 最近打开的文件（按时间倒序，最多 8 个）。 */
  recentFiles?: string[];
  /** 桌面通知开关。 */
  notificationsOn?: boolean;
}

export const NOTIFY_STATE_KEY = "yuleosh.desktop.notify.v1";

export function loadWorkspaceState(): PersistedWorkspaceState {
  if (typeof window === "undefined") return {};
  try {
    const raw = window.localStorage.getItem(WORKSPACE_STATE_KEY);
    return raw ? (JSON.parse(raw) as PersistedWorkspaceState) : {};
  } catch {
    return {};
  }
}

export function saveWorkspaceState(state: PersistedWorkspaceState) {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(WORKSPACE_STATE_KEY, JSON.stringify(state));
  } catch {
    /* 隐私模式 / 配额不足时静默忽略 */
  }
}

/** 读取桌面通知开关（默认开启）。 */
export function notificationsEnabled(): boolean {
  if (typeof window === "undefined") return true;
  try {
    return window.localStorage.getItem(NOTIFY_STATE_KEY) !== "off";
  } catch {
    return true;
  }
}

/** 长任务完成后弹桌面通知；在 Electron 里由主进程负责（窗口聚焦时跳过）。 */
export function notifyDesktop(title: string, body: string) {
  if (typeof window === "undefined") return;
  if (!notificationsEnabled()) return;
  const api = getDesktopBridge();
  if (api?.notify) {
    api.notify({ title, body }).catch(() => {});
    return;
  }
  try {
    if (typeof Notification !== "undefined" && Notification.permission === "granted") {
      new Notification(title, { body });
    }
  } catch {
    /* 浏览器不支持时忽略 */
  }
}

/** 批量评审后「撤销上一批」入口的可见窗口（毫秒）。 */
export const BULK_UNDO_WINDOW_MS = 15_000;
