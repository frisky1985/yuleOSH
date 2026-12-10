"use client";

// ProjectManager — 项目成员管理（v2）：成员列表 + 移除 + 添加已有 project。
// 纯展示：onAdd / onRemove 由页面层接 useWorkspace actions；error 透传展示。
import { useState } from "react";
import { Plus, Trash2, Users } from "lucide-react";

import type { WorkspaceProject } from "@/lib/use-workspace";

export interface ProjectManagerProps {
  projects: WorkspaceProject[];
  activeProjectId: string | null;
  onAdd: (projectId: string, name?: string) => void;
  onRemove: (projectId: string) => void;
  error?: string | null;
}

export function ProjectManager({ projects, activeProjectId, onAdd, onRemove, error }: ProjectManagerProps) {
  const [pid, setPid] = useState("");
  const [name, setName] = useState("");

  const canAdd = pid.trim().length > 0;

  const submit = () => {
    if (!canAdd) return;
    onAdd(pid.trim(), name.trim() || undefined);
    setPid("");
    setName("");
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

      {/* 添加已有 project */}
      <div className="flex flex-col gap-2">
        <input
          data-testid="add-project-input"
          value={pid}
          onChange={(e) => setPid(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") submit();
          }}
          placeholder="项目 ID（桌面端为字符串 uuid）"
          className="w-full rounded-md border border-[#1e293b] bg-[#0a0e17] px-2.5 py-1.5 text-xs text-[#e2e8f0] placeholder:text-[#475569] focus:border-[#722ed1]/60 focus:outline-none"
        />
        <div className="flex gap-2">
          <input
            data-testid="add-name-input"
            value={name}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") submit();
            }}
            placeholder="显示名称（可选）"
            className="flex-1 rounded-md border border-[#1e293b] bg-[#0a0e17] px-2.5 py-1.5 text-xs text-[#e2e8f0] placeholder:text-[#475569] focus:border-[#722ed1]/60 focus:outline-none"
          />
          <button
            type="button"
            data-testid="add-project-btn"
            disabled={!canAdd}
            onClick={submit}
            className="inline-flex items-center gap-1 rounded-md bg-[#722ed1] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#722ed1]/80 disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Plus className="h-3.5 w-3.5" /> 添加
          </button>
        </div>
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
                className="flex items-center justify-between gap-2 rounded-md border border-[#1e293b] bg-[#0a0e17]/40 px-2.5 py-2"
              >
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
                  onClick={() => onRemove(p.projectId)}
                  title="从工作区移除"
                  className="shrink-0 rounded p-1 text-[#64748b] hover:bg-[#ef4444]/10 hover:text-[#f87171]"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
