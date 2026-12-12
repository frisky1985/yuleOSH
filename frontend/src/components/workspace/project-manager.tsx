"use client";

// ProjectManager — 项目成员管理（v2）：成员列表 + 移除 + 添加已有 project。
// 纯展示：onAdd / onRemove 由页面层接 useWorkspace actions；error 透传展示。
import { useState } from "react";
import { Plus, Trash2, Users } from "lucide-react";

import type { WorkspaceProject } from "@/lib/use-workspace";

export interface ProjectManagerProps {
  projects: WorkspaceProject[];
  availableProjects: Array<{ id: string; name: string }>;
  activeProjectId: string | null;
  pendingAction: string | null;
  notice?: string | null;
  onAdd: (projectId: string) => Promise<boolean>;
  onRemove: (projectId: string) => Promise<boolean>;
  error?: string | null;
}

export function ProjectManager({
  projects,
  availableProjects,
  activeProjectId,
  pendingAction,
  notice,
  onAdd,
  onRemove,
  error,
}: ProjectManagerProps) {
  const [pid, setPid] = useState("");
  const [confirmRemove, setConfirmRemove] = useState<string | null>(null);
  const busy = Boolean(pendingAction);
  const memberIds = new Set(projects.map((p) => p.projectId));
  const choices = availableProjects.filter((p) => !memberIds.has(p.id));
  const canAdd = choices.some((p) => p.id === pid);

  const submit = async () => {
    if (!canAdd || busy) return;
    if (await onAdd(pid)) setPid("");
  };

  const remove = async (projectId: string) => {
    if (busy) return;
    if (await onRemove(projectId)) setConfirmRemove(null);
  };

  return (
    <div className="flex flex-col gap-3 rounded-lg border border-[#1e293b] bg-[#0a0e17]/60 p-4" data-testid="project-manager">
      <div className="flex items-center gap-2">
        <Users className="h-4 w-4 text-[#722ed1]" />
        <h2 className="text-sm font-semibold text-[#e2e8f0]">项目管理</h2>
      </div>

      {error && (
        <div
          data-testid="pm-error"
          className="rounded-md border border-[#ef4444]/30 bg-[#ef4444]/10 px-3 py-1.5 text-xs text-[#fecaca]"
        >
          {error}
        </div>
      )}

      {notice && (
        <div
          data-testid="pm-notice"
          className="rounded-md border border-[#10b981]/30 bg-[#10b981]/10 px-3 py-1.5 text-xs text-[#a7f3d0]"
        >
          {notice}
        </div>
      )}

      {/* 只从桌面已有工程选择，避免手输 UUID 和无效成员。 */}
      <div className="flex gap-2">
        <select
          data-testid="add-project-select"
          aria-label="选择要添加的现有工程"
          value={pid}
          disabled={busy || choices.length === 0}
          onChange={(e) => setPid(e.target.value)}
          className="min-w-0 flex-1 rounded-md border border-[#1e293b] bg-[#0a0e17] px-2.5 py-1.5 text-xs text-[#e2e8f0] focus:border-[#722ed1]/60 focus:outline-none disabled:opacity-50"
        >
          <option value="">{choices.length > 0 ? "选择现有工程…" : "没有可添加的现有工程"}</option>
          {choices.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
        <button
          type="button"
          data-testid="add-project-btn"
          disabled={!canAdd || busy}
          onClick={() => void submit()}
          className="inline-flex shrink-0 items-center gap-1 rounded-md bg-[#722ed1] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#722ed1]/80 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <Plus className="h-3.5 w-3.5" /> {pendingAction === "add" ? "添加中…" : "添加"}
        </button>
      </div>

      {/* 成员列表 */}
      <div className="flex flex-col gap-1.5">
        {projects.length === 0 ? (
          <div className="rounded-md border border-dashed border-[#1e293b] px-3 py-6 text-center text-xs text-[#64748b]">
            暂无成员项目
          </div>
        ) : (
          projects.map((p) => {
            const isActive = p.projectId === activeProjectId;
            return (
              <div
                key={p.projectId}
                data-testid={`member-${p.projectId}`}
                className="rounded-md border border-[#1e293b] bg-[#0a0e17]/40 px-2.5 py-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="truncate text-xs text-[#e2e8f0]">{p.projectName || p.projectId}</span>
                    <span
                      className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] ${
                        p.role === "primary"
                          ? "bg-[#722ed1]/20 text-[#c4b5fd]"
                          : "bg-[#1e293b] text-[#94a3b8]"
                      }`}
                    >
                      {p.role === "primary" ? "主项目" : "成员"}
                    </span>
                    {isActive && <span className="shrink-0 text-[10px] text-[#a78bfa]">当前</span>}
                  </div>
                  <button
                    type="button"
                    data-testid={`remove-${p.projectId}`}
                    disabled={busy}
                    onClick={() => setConfirmRemove(p.projectId)}
                    title="从工作区移除"
                    className="shrink-0 rounded p-1 text-[#64748b] hover:bg-[#ef4444]/10 hover:text-[#f87171] disabled:opacity-40"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
                {confirmRemove === p.projectId && (
                  <div data-testid={`remove-confirm-${p.projectId}`} className="mt-2 border-t border-[#1e293b] pt-2">
                    <div className="text-[11px] text-[#fca5a5]">确认移出「{p.projectName || p.projectId}」？不会删除工程文件。</div>
                    <div className="mt-1.5 flex justify-end gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setConfirmRemove(null)}
                        className="rounded px-2 py-1 text-[11px] text-[#94a3b8] hover:text-white disabled:opacity-40"
                      >
                        取消
                      </button>
                      <button
                        type="button"
                        data-testid={`confirm-remove-${p.projectId}`}
                        disabled={busy}
                        onClick={() => void remove(p.projectId)}
                        className="rounded bg-[#ef4444]/20 px-2 py-1 text-[11px] text-[#fecaca] hover:bg-[#ef4444]/30 disabled:opacity-40"
                      >
                        {pendingAction === `remove:${p.projectId}` ? "移除中…" : "确认移除"}
                      </button>
                    </div>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
