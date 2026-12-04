"use client";

import { CheckCircle2, Clock, Loader2, Play, XCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { sectionMeta, type TreeNode } from "@/lib/artifact-sections";
import type { ReviewFilter } from "@/lib/review-status";
import { timeAgo } from "@/lib/time-ago";

import type { PipelineRun } from "../workspace-state";

export interface BoardSection {
  sec: TreeNode;
  total: number;
  reviewed: number;
  percent: number;
  first: string | null;
}

export function BoardPanel({
  headerState,
  running,
  pollStage,
  pollProgress,
  etaText,
  logTail,
  lastLogLine,
  cancelling,
  runJobId,
  activeId,
  boardSections,
  runs,
  onRun,
  onCancel,
  onOpenRun,
  onLocate,
}: {
  headerState: { label: string; cls: string };
  running: boolean;
  pollStage: string | null;
  pollProgress: number;
  etaText: string;
  logTail: string;
  lastLogLine: string;
  cancelling: boolean;
  runJobId: string | null;
  activeId: string | null;
  boardSections: BoardSection[];
  runs: PipelineRun[];
  onRun: () => void;
  onCancel: () => void;
  onOpenRun: (jobId: string) => void;
  onLocate: (path: string, filter?: ReviewFilter) => void;
}) {
  return (
    <div data-testid="sidebar-board" className="flex-1 overflow-y-auto px-3 py-3 space-y-3">
      <div className="rounded-lg border border-[#1e293b] bg-[#111827] p-3">
        <div className="flex items-center justify-between text-[11px]">
          <span className="font-semibold text-[#94a3b8]">当前运行</span>
          <span className={headerState.cls}>{headerState.label}</span>
        </div>
        {running ? (
          <div className="mt-2 space-y-1.5">
            <div className="flex items-center gap-1.5 text-[11px] text-[#93c5fd]">
              <Loader2 className="h-3 w-3 animate-spin" />
              {pollStage || "准备中"}
              {etaText && <span className="ml-auto text-[#64748b]">{etaText}</span>}
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-[#1e293b]">
              <div className="h-full bg-gradient-to-r from-[#722ed1] to-[#1677ff] transition-all duration-500" style={{ width: `${pollProgress}%` }} />
            </div>
            {logTail && <div className="truncate font-mono text-[10px] text-[#475569]" title={lastLogLine}>{logTail}</div>}
            <button
              type="button"
              onClick={onCancel}
              disabled={cancelling || !runJobId}
              className="w-full rounded border border-[#7f1d1d] px-2 py-1 text-[11px] text-[#f87171] hover:bg-[#7f1d1d]/30 disabled:opacity-50"
            >
              {cancelling ? "取消中…" : "取消运行"}
            </button>
          </div>
        ) : (
          <div className="mt-2 space-y-2">
            <p className="text-[11px] leading-relaxed text-[#64748b]">
              {activeId ? "空闲中。运行后会在这里展示阶段、进度、日志与产物就绪度。" : "请先选择工程。"}
            </p>
            <Button size="sm" onClick={onRun} disabled={!activeId || running}
              className="w-full bg-gradient-to-r from-[#722ed1] to-[#1677ff] text-white">
              <Play className="w-3.5 h-3.5 mr-1" /> 运行流水线
            </Button>
          </div>
        )}
      </div>

      <div>
        <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#64748b]">分区产物就绪度</div>
        <div className="space-y-1">
          {boardSections.map(({ sec, total, reviewed, percent, first }) => {
            const meta = sectionMeta(sec.name);
            const Icon = meta.icon;
            return (
              <button
                key={sec.name}
                type="button"
                data-testid={`board-section-${sec.name}`}
                disabled={!first}
                onClick={() => first && onLocate(first)}
                title={first ? `打开 ${first}` : "该分区暂无产物"}
                className="w-full rounded-md border border-[#1e293b] bg-[#111827] px-2 py-1.5 text-left hover:border-[#334155] disabled:opacity-50"
              >
                <span className="flex items-center gap-1.5 text-[11px] text-[#94a3b8]">
                  <Icon className="h-3 w-3 shrink-0" />
                  <span className="flex-1 truncate">{meta.label}</span>
                  <span className="tabular-nums text-[#64748b]">{total} 个</span>
                </span>
                <span className="mt-1 flex items-center gap-1.5">
                  <span className="h-1 flex-1 overflow-hidden rounded-full bg-[#1e293b]">
                    <span className="block h-full bg-[#10b981]" style={{ width: `${percent}%` }} />
                  </span>
                  <span className="text-[10px] tabular-nums text-[#64748b]">{reviewed}/{total} · {percent}%</span>
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {runs.length > 0 && (
        <div>
          <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#64748b]">最近运行</div>
          <ul className="space-y-0.5">
            {runs.slice(0, 5).map((r) => (
              <li key={r.job_id}>
                <button type="button" onClick={() => onOpenRun(r.job_id)}
                  className="flex w-full items-center gap-2 rounded px-1 py-1 text-left text-[11px] text-[#94a3b8] hover:bg-[#1e293b]/60">
                  {r.status === "passed" ? <CheckCircle2 className="w-3 h-3 text-[#10b981]" />
                    : r.status === "failed" ? <XCircle className="w-3 h-3 text-[#ef4444]" />
                    : <Clock className="w-3 h-3 text-[#f59e0b]" />}
                  <span className="truncate">{r.job_id.slice(0, 10)}</span>
                  <span className="ml-auto text-[#475569]">{timeAgo(r.completed_at || r.started_at)}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
