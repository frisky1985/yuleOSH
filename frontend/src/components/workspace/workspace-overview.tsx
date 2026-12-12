"use client";

// WorkspaceOverview — 项目总览卡片网格（v2）。
// 纯展示：接收 projects + 当前 active + onSelect，点击卡片切换活动项目。
import { FolderKanban } from "lucide-react";

import type { WorkspaceProject } from "@/lib/use-workspace";

export interface WorkspaceOverviewProps {
  projects: WorkspaceProject[];
  activeProjectId: string | null;
  pendingAction?: string | null;
  onSelect: (projectId: string) => void;
}

function fmtDate(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString("zh-CN");
}

export function WorkspaceOverview({ projects, activeProjectId, pendingAction, onSelect }: WorkspaceOverviewProps) {
  return (
    <div className="flex flex-col gap-3" data-testid="workspace-overview">
      <div className="flex items-center gap-2">
        <FolderKanban className="h-4 w-4 text-[#722ed1]" />
        <h2 className="text-sm font-semibold text-[#e2e8f0]">项目总览</h2>
        <span className="text-[11px] text-[#64748b]">{projects.length} 个项目</span>
      </div>

      {projects.length === 0 ? (
        <div
          data-testid="overview-empty"
          className="rounded-lg border border-dashed border-[#1e293b] bg-[#0a0e17]/40 px-4 py-8 text-center text-xs text-[#64748b]"
        >
          工作区还没有项目，在右侧「项目管理」中添加。
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-4">
          {projects.map((p) => {
            const active = p.projectId === activeProjectId;
            return (
              <button
                key={p.projectId}
                type="button"
                data-testid={`project-card-${p.projectId}`}
                data-active={active ? "true" : "false"}
                disabled={Boolean(pendingAction)}
                onClick={() => onSelect(p.projectId)}
                className={`flex flex-col gap-1 rounded-lg border px-3 py-3 text-left transition-colors ${
                  active
                    ? "border-[#722ed1] bg-[#722ed1]/10"
                    : "border-[#1e293b] bg-[#0a0e17]/60 hover:border-[#722ed1]/50"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm font-medium text-[#e2e8f0]">
                    {p.projectName || p.projectId}
                  </span>
                  {active && <span className="shrink-0 text-[10px] text-[#a78bfa]">当前</span>}
                </div>
                <div className="flex items-center gap-2 text-[11px] text-[#64748b]">
                  <span
                    className={`rounded px-1.5 py-0.5 ${
                      p.role === "primary"
                        ? "bg-[#722ed1]/20 text-[#c4b5fd]"
                        : "bg-[#1e293b] text-[#94a3b8]"
                    }`}
                  >
                    {p.role === "primary" ? "主项目" : "成员"}
                  </span>
                  {p.joinedAt && <span>{fmtDate(p.joinedAt)}</span>}
                </div>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
