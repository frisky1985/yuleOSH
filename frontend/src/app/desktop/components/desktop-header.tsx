"use client";

import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Clock,
  FolderPlus,
  Loader2,
  Play,
  Search,
  ShieldCheck,
  UploadCloud,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { ProjectActionsMenu } from "@/components/desktop/project-actions-menu";
import type { ProjectRef } from "@/components/desktop/project-actions-menu";
import { GovernanceMenu } from "@/components/desktop/governance-menu";
import type { GovernanceKey } from "@/components/desktop/governance-menu";

import { SyncStatusChip, type SyncStatus } from "./sync-status-chip";
import type { ProjectMeta } from "../workspace-state";

export interface HeaderStats {
  reviewed: number;
  total: number;
  runs: number;
  coverage: number;
}

export interface HeaderStateMeta {
  label: string;
  cls: string;
}

export function DesktopHeader({
  isDesktop,
  mounted,
  isWeb,
  onBackDashboard,
  projects,
  activeId,
  activeProject,
  onSelectProject,
  onNewProject,
  syncing,
  onSync,
  onProjectUpdated,
  onProjectDeleted,
  running,
  pollStage,
  pollProgress,
  etaText,
  logTail,
  lastLogLine,
  headerStats,
  headerState,
  staleCount,
  revisionCount,
  openIssueCount,
  complianceGaps,
  backendUp,
  syncStatus,
  onOpenReviews,
  onOpenIssues,
  onOpenCompliance,
  onOpenPalette,
  onGovernance,
  onRun,
  onCancel,
  cancelling,
  runJobId,
}: {
  isDesktop: boolean;
  mounted: boolean;
  isWeb: boolean;
  onBackDashboard: () => void;
  projects: Array<{ id: string; name: string }>;
  activeId: string | null;
  activeProject: ProjectMeta | null;
  onSelectProject: (id: string) => void;
  onNewProject: () => void;
  syncing: boolean;
  onSync: () => void;
  onProjectUpdated: (updated: ProjectRef) => void;
  onProjectDeleted: (id: string) => void;
  running: boolean;
  pollStage: string | null;
  pollProgress: number;
  etaText: string;
  logTail: string;
  lastLogLine: string;
  headerStats: HeaderStats;
  headerState: HeaderStateMeta;
  staleCount: number;
  revisionCount: number;
  openIssueCount: number;
  complianceGaps: number;
  backendUp: boolean | null;
  syncStatus: SyncStatus | null;
  onOpenReviews: () => void;
  onOpenIssues: () => void;
  onOpenCompliance: () => void;
  onOpenPalette: () => void;
  onGovernance: (key: GovernanceKey) => void;
  onRun: () => void;
  onCancel: () => void;
  cancelling: boolean;
  runJobId: string | null;
}) {
  return (
    <header className="flex items-center justify-between gap-3 px-4 py-3 border-b border-[#1e293b] bg-gradient-to-b from-[#0f1526] to-[#0d111f] shrink-0">
      <div className="flex min-w-0 shrink-0 items-center gap-3 whitespace-nowrap">
        <span className="text-xl font-black">
          <span className="text-[#10b981]">yule</span>
          <span className="text-[#1677ff]">OSH</span>
          <span className="text-xs text-[#64748b] ml-2 font-normal">
            {isDesktop ? "Desktop" : mounted ? "Web" : ""}
          </span>
        </span>
        {isWeb && (
          <button
            type="button"
            data-testid="back-to-dashboard"
            onClick={onBackDashboard}
            title="返回 Web 控制台"
            className="inline-flex items-center gap-1 rounded-md border border-[#1e293b] px-2 py-1 text-xs text-[#94a3b8] transition-colors hover:text-white"
          >
            <ArrowLeft className="w-3.5 h-3.5" /> 返回控制台
          </button>
        )}
        <div className="h-6 w-px bg-[#1e293b]" />
        <select
          value={activeId || ""}
          onChange={(e) => onSelectProject(e.target.value)}
          className="bg-[#111827] border border-[#1e293b] rounded-md px-3 py-1.5 text-sm text-[#e2e8f0] focus:outline-none focus:border-[#1677ff]"
        >
          {projects.length === 0 && <option value="">（无工程）</option>}
          {projects.map((p) => (
            <option key={p.id} value={p.id}>{p.name}</option>
          ))}
        </select>
        <Button variant="outline" size="sm" onClick={onNewProject} className="border-[#1e293b] text-[#94a3b8] hover:text-white">
          <FolderPlus className="w-4 h-4 mr-1" /> 新建
        </Button>
        <ProjectActionsMenu
          project={activeProject}
          syncing={syncing}
          onSync={onSync}
          onUpdated={onProjectUpdated}
          onDeleted={onProjectDeleted}
        />
      </div>

      {/* 驾驶舱 · 运行 Stage 看板 */}
      <div
        data-testid="header-stage-board"
        className="hidden xl:flex min-w-0 flex-1 items-center gap-2 px-2"
        title={running ? "流水线实时阶段与日志" : "当前没有运行中的流水线"}
      >
        {running ? (
          <>
            <span className="flex shrink-0 items-center gap-1 rounded border border-[#1677ff]/40 bg-[#1677ff]/10 px-2 py-0.5 text-[11px] text-[#93c5fd]">
              <Loader2 className="h-3 w-3 animate-spin" />
              {pollStage || "准备中"}
            </span>
            <div className="h-1.5 w-20 shrink-0 overflow-hidden rounded-full bg-[#1e293b]">
              <div
                className="h-full bg-gradient-to-r from-[#722ed1] to-[#1677ff] transition-all duration-500"
                style={{ width: `${pollProgress}%` }}
              />
            </div>
            <span className="shrink-0 text-[11px] tabular-nums text-[#94a3b8]">{pollProgress}%</span>
            {etaText && (
              <span className="flex shrink-0 items-center gap-1 text-[11px] text-[#64748b]">
                <Clock className="h-3 w-3" />{etaText}
              </span>
            )}
            {logTail && (
              <span data-testid="header-log-tail" className="min-w-0 flex-1 truncate font-mono text-[10px] text-[#475569]" title={lastLogLine}>
                {logTail}
              </span>
            )}
          </>
        ) : (
          <div className="flex min-w-0 items-center gap-3 overflow-hidden text-[11px]">
            {/* 空闲时在这里展示工程快照，避免与左侧工程操作区争抢宽度 */}
            <span
              data-testid="header-snapshot"
              className="flex shrink-0 items-center gap-1 rounded-md border border-[#1e293b] bg-[#111827] px-2 py-0.5"
              title={`已评审 ${headerStats.reviewed} / ${headerStats.total} 个产物 · 运行 ${headerStats.runs} 次`}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${running ? "bg-[#60a5fa] animate-pulse" : "bg-current"} ${headerState.cls}`} />
              <span className={headerState.cls}>{headerState.label}</span>
              <span className="text-[#475569]">·</span>
              <span className="text-[#64748b]">覆盖率 <span className="tabular-nums text-[#94a3b8]">{headerStats.coverage}%</span></span>
            </span>
            <span className="truncate text-[#475569]">
              {activeId ? "空闲 · 点击「运行流水线」开始构建" : "请先选择工程"}
            </span>
          </div>
        )}
      </div>

      <div className="flex shrink-0 items-center gap-2 whitespace-nowrap">
        {/* 驾驶舱 · 治理角标 */}
        <div className="hidden lg:flex items-center gap-1.5">
          <button
            type="button"
            data-testid="badge-reviews"
            onClick={onOpenReviews}
            title="打开评审中心（有待修订/过期时自动预筛）"
            className="flex items-center gap-1 rounded-full border border-[#1e293b] px-2 py-0.5 text-[11px] text-[#94a3b8] hover:text-white"
          >
            <CheckCircle2 className="h-3 w-3" />
            评审
            <span className={`tabular-nums ${revisionCount + staleCount > 0 ? "text-[#fbbf24]" : "text-[#64748b]"}`}>
              {revisionCount + staleCount}
            </span>
          </button>
          <button
            type="button"
            data-testid="badge-issues"
            onClick={onOpenIssues}
            title="未闭环问题"
            className="flex items-center gap-1 rounded-full border border-[#1e293b] px-2 py-0.5 text-[11px] text-[#94a3b8] hover:text-white"
          >
            <AlertTriangle className="h-3 w-3" />
            问题
            <span className={`tabular-nums ${openIssueCount > 0 ? "text-[#f87171]" : "text-[#64748b]"}`}>{openIssueCount}</span>
          </button>
          <button
            type="button"
            data-testid="badge-compliance"
            onClick={onOpenCompliance}
            title="合规缺口（未通过的 best practice）"
            className="flex items-center gap-1 rounded-full border border-[#1e293b] px-2 py-0.5 text-[11px] text-[#94a3b8] hover:text-white"
          >
            <ShieldCheck className="h-3 w-3" />
            合规
            <span className={`tabular-nums ${complianceGaps > 0 ? "text-[#fbbf24]" : "text-[#64748b]"}`}>{complianceGaps}</span>
          </button>
        </div>
        {backendUp === false && (
          <span
            data-testid="backend-offline"
            title="Python 后端未就绪，请点击「重试启动」或稍候"
            className="flex items-center gap-1 rounded-full border border-[#ef4444]/40 bg-[#ef4444]/10 px-2 py-0.5 text-[11px] text-[#f87171]"
          >
            <span className="h-1.5 w-1.5 rounded-full bg-[#ef4444]" />
            后端离线
          </span>
        )}
        <div className="shrink-0">
          <SyncStatusChip status={syncStatus} onSync={onSync} disabled={!activeId || syncing} />
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={onSync}
          disabled={!activeId || syncing}
          className="shrink-0 whitespace-nowrap border-[#1e293b] text-[#94a3b8] hover:text-white"
        >
          {syncing ? <Loader2 className="w-4 h-4 mr-1 animate-spin" /> : <UploadCloud className="w-4 h-4 mr-1" />}
          同步云端
        </Button>
        <button
          type="button"
          onClick={onOpenPalette}
          data-testid="palette-trigger"
          aria-label="命令面板"
          title="命令面板 (Ctrl+K)"
          className="rounded-md border border-[#1e293b] p-1.5 text-[#94a3b8] transition-colors hover:text-white"
        >
          <Search className="h-4 w-4" />
        </button>
        <GovernanceMenu disabled={!activeId} onSelect={onGovernance} />
        <Button size="sm" onClick={onRun} disabled={!activeId || running}
          className="bg-gradient-to-r from-[#722ed1] to-[#1677ff] text-white">
          {running ? <Loader2 className="w-4 h-4 mr-1 animate-spin" /> : <Play className="w-4 h-4 mr-1" />}
          运行流水线
        </Button>
        {running && (
          <div className="flex items-center gap-2 min-w-[180px]">
            <div className="h-1.5 w-24 bg-[#1e293b] rounded-full overflow-hidden">
              <div className="h-full bg-gradient-to-r from-[#722ed1] to-[#1677ff] transition-all duration-500"
                style={{ width: `${pollProgress}%` }} />
            </div>
            <span className="text-xs text-[#f59e0b] tabular-nums">
              {pollProgress}% {pollStage ? `· ${pollStage}` : ""}
            </span>
            <button
              type="button"
              data-testid="cancel-run"
              onClick={onCancel}
              disabled={cancelling || !runJobId}
              title="取消运行（在当前阶段结束后停止）"
              className="rounded border border-[#7f1d1d] px-1.5 py-0.5 text-[11px] text-[#f87171] transition-colors hover:bg-[#7f1d1d]/30 disabled:opacity-50"
            >
              {cancelling ? "取消中…" : "取消"}
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
