"use client";

import { RefreshCw } from "lucide-react";

import type { ReviewFilter } from "@/lib/review-status";

export interface GapsData {
  stale: string[];
  revision: string[];
  unreviewed: string[];
}

export interface OpenIssueLite {
  id: string;
  title: string;
  status: string;
  severity?: string;
}

export function GapsPanel({
  gapCount,
  gapsData,
  openIssues,
  onLocate,
  onRefresh,
  onOpenIssues,
}: {
  gapCount: number;
  gapsData: GapsData;
  openIssues: OpenIssueLite[];
  onLocate: (path: string, filter?: ReviewFilter) => void;
  onRefresh: () => void;
  onOpenIssues: () => void;
}) {
  return (
    <div data-testid="sidebar-gaps" className="flex-1 overflow-y-auto px-3 py-3">
      <div className="mb-2 flex items-center justify-between">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-[#64748b]">证据缺口 {gapCount}</span>
        <button type="button" data-testid="gaps-refresh" onClick={onRefresh}
          className="text-[#64748b] hover:text-white" title="刷新缺口">
          <RefreshCw className="h-3.5 w-3.5" />
        </button>
      </div>
      {gapCount === 0 && (
        <div className="rounded border border-[#10b981]/30 bg-[#10b981]/5 px-2 py-3 text-center text-[11px] text-[#34d399]">
          评审与问题均已闭环
        </div>
      )}
      {([
        { key: "stale", title: "过期评审", hint: "文件在评审后被修改", items: gapsData.stale, filter: "needs_revision" as ReviewFilter, cls: "text-[#fbbf24]" },
        { key: "revision", title: "待修订 / 已拒绝", hint: "需要修改后重新评审", items: gapsData.revision, filter: "needs_revision" as ReviewFilter, cls: "text-[#f87171]" },
        { key: "unreviewed", title: "未评审", hint: "尚无任何评审结论", items: gapsData.unreviewed, filter: "unreviewed" as ReviewFilter, cls: "text-[#93c5fd]" },
      ]).map((group) => group.items.length > 0 && (
        <div key={group.key} className="mb-3">
          <div className={`px-1 py-1 text-[11px] ${group.cls}`}>
            {group.title} <span className="tabular-nums">{group.items.length}</span>
            <span className="ml-1 text-[10px] text-[#475569]">{group.hint}</span>
          </div>
          {group.items.map((p) => (
            <button
              key={`${group.key}-${p}`}
              type="button"
              data-testid={`gap-${group.key}-${p}`}
              onClick={() => onLocate(p, group.filter)}
              className="block w-full truncate rounded px-2 py-1 text-left font-mono text-[10px] text-[#94a3b8] hover:bg-[#1e293b]/60 hover:text-white"
              title={`${p}（点击定位到文件视角）`}
            >
              {p}
            </button>
          ))}
        </div>
      ))}
      {openIssues.length > 0 && (
        <div className="mb-3">
          <div className="px-1 py-1 text-[11px] text-[#f87171]">
            未闭环问题 <span className="tabular-nums">{openIssues.length}</span>
          </div>
          {openIssues.map((issue) => (
            <button
              key={`issue-${issue.id}`}
              type="button"
              data-testid={`gap-issue-${issue.id}`}
              onClick={onOpenIssues}
              className="block w-full truncate rounded px-2 py-1 text-left text-[10px] text-[#fca5a5] hover:bg-[#1e293b]/60"
              title={`${issue.title}（${issue.status}）`}
            >
              {issue.title}
              <span className="ml-1 text-[#64748b]">{issue.status}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
