"use client";

// WorkspaceKanban — 多智能体协同看板（b1）。
// 单一状态源 useWorkspace：首屏 GET 快照 + pipeline SSE 增量投影到 8 列。
import Link from "next/link";
import { Play, RefreshCw, Wifi, WifiOff, Loader2, AlertCircle, Users } from "lucide-react";

import { useWorkspace, type UseWorkspaceResult } from "@/lib/use-workspace";
import { AgentColumn } from "@/components/workspace/agent-column";

export interface WorkspaceKanbanProps {
  projectId: string;
  /** 可选：页面层共享的 useWorkspace 实例（多组件共用单一状态源）。不传则自建。 */
  workspaceApi?: UseWorkspaceResult;
  onOpenArtifact?: (path: string, line?: number) => void;
  onOpenFailure?: (runId: string, stepId: string) => void;
  onRun?: () => void;
}

function ConnectionBanner({ connection }: { connection: string }) {
  if (connection === "live") {
    return (
      <div className="flex items-center gap-1.5 text-[11px] text-[#10b981]" data-testid="conn-live">
        <Wifi className="h-3.5 w-3.5" /> 实时连接
      </div>
    );
  }
  if (connection === "degraded") {
    return (
      <div className="flex items-center gap-1.5 text-[11px] text-[#f59e0b]" data-testid="conn-degraded">
        <WifiOff className="h-3.5 w-3.5" /> 连接已断开，当前显示的可能不是最新状态
      </div>
    );
  }
  return (
    <div className="flex items-center gap-1.5 text-[11px] text-[#64748b]" data-testid="conn-connecting">
      <Loader2 className="h-3.5 w-3.5 animate-spin" /> 连接中…
    </div>
  );
}

export function WorkspaceKanban({
  projectId,
  workspaceApi,
  onOpenArtifact,
  onOpenFailure,
  onRun,
}: WorkspaceKanbanProps) {
  // 页面层共享实例优先；未传时自建（保持 v1 独立可用）。
  const internal = useWorkspace(projectId);
  const { state, refresh } = workspaceApi ?? internal;
  const { workspace, columns, activeRun, connection, loading, error } = state;
  const hasRun = Boolean(activeRun);

  return (
    <div className="flex flex-col gap-3" data-testid="workspace-kanban">
      {/* 顶部栏：标题 + 连接状态 + 刷新 */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#1e293b] bg-[#0a0e17]/80 px-4 py-3">
        <div className="flex items-center gap-2">
          <Users className="h-5 w-5 text-[#722ed1]" />
          <div>
            <h1 className="text-base font-semibold text-[#e2e8f0]">
              {workspace?.name ?? "协作空间"}
            </h1>
            <div className="text-[11px] text-[#64748b]">
              多智能体协同看板 · 项目 {projectId}
              {activeRun ? ` · 运行 ${activeRun.runId}` : ""}
            </div>
          </div>
        </div>
        <div className="flex items-center gap-4">
          <ConnectionBanner connection={connection} />
          <button
            type="button"
            onClick={() => void refresh()}
            className="inline-flex items-center gap-1 rounded-md border border-[#1e293b] px-2.5 py-1.5 text-xs text-[#94a3b8] hover:border-[#722ed1]/50 hover:text-white"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} /> 刷新
          </button>
        </div>
      </div>

      {error && (
        <div
          data-testid="kanban-error"
          className="flex items-center gap-2 rounded-md border border-[#ef4444]/30 bg-[#ef4444]/10 px-3 py-2 text-xs text-[#fecaca]"
        >
          <AlertCircle className="h-4 w-4 shrink-0" /> 加载失败：{error}
        </div>
      )}

      {/* 空状态：无 active run → 引导启动流水线（A8 降级） */}
      {!loading && !hasRun && columns.length === 0 && (
        <div
          data-testid="kanban-empty"
          className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-[#1e293b] bg-[#0a0e17]/40 px-6 py-16 text-center"
        >
          <div className="text-sm font-medium text-[#cbd5e1]">该项目还没有运行中的流水线</div>
          <div className="text-xs text-[#64748b]">启动流水线后，8 个智能体的进度会在这里实时亮起。</div>
          {onRun ? (
            <button
              type="button"
              data-testid="workspace-run"
              onClick={onRun}
              className="inline-flex items-center gap-1.5 rounded-md bg-[#722ed1] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#722ed1]/80"
            >
              <Play className="h-3.5 w-3.5" /> 启动流水线
            </button>
          ) : (
            <Link
              href="/desktop"
              className="inline-flex items-center gap-1.5 rounded-md bg-[#722ed1] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#722ed1]/80"
            >
              <Play className="h-3.5 w-3.5" /> 返回桌面启动流水线
            </Link>
          )}
        </div>
      )}

      {/* 加载骨架 */}
      {loading && columns.length === 0 && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4" data-testid="kanban-loading">
          {Array.from({ length: 8 }).map((_, i) => (
            <div key={i} className="h-[220px] animate-pulse rounded-lg bg-[#1e293b]/40" />
          ))}
        </div>
      )}

      {/* 8 列看板 */}
      {columns.length > 0 && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4" data-testid="kanban-columns">
          {columns.map((c) => (
            <AgentColumn
              key={c.agent}
              column={c}
              activeRunId={activeRun?.runId}
              onOpenArtifact={onOpenArtifact}
              onOpenFailure={onOpenFailure}
            />
          ))}
        </div>
      )}
    </div>
  );
}
