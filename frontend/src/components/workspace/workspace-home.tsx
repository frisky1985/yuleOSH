"use client";

import { useEffect, useState } from "react";
import { ArrowLeft } from "lucide-react";

import { apiFetch } from "@/lib/api-fetch";
import { useWorkspace } from "@/lib/use-workspace";
import { useWorkspaceMemory } from "@/lib/use-workspace-memory";
import { WorkspaceKanban } from "@/components/workspace/workspace-kanban";
import { WorkspaceOverview } from "@/components/workspace/workspace-overview";
import { ProjectManager } from "@/components/workspace/project-manager";
import { MemoryPanel } from "@/components/workspace/memory-panel";

export interface WorkspaceHomeProps {
  projectId: string;
  /** 桌面壳直接传入已加载工程；独立路由未传时自行加载同一列表。 */
  availableProjects?: Array<{ id: string; name: string }>;
  onSelectProject?: (projectId: string) => void;
  onOpenArtifact: (path: string, line?: number, projectId?: string) => void;
  onOpenFailure: (runId: string, stepId: string, projectId?: string) => void;
  onRun?: () => void;
  onClose?: () => void;
}

export function WorkspaceHome({
  projectId,
  availableProjects,
  onSelectProject,
  onOpenArtifact,
  onOpenFailure,
  onRun,
  onClose,
}: WorkspaceHomeProps) {
  const ws = useWorkspace(projectId);
  const memory = useWorkspaceMemory(ws.state.workspace?.id, ws.state.activeProjectId);
  const { state, selectProject, addProject, removeProject } = ws;
  const [loadedProjects, setLoadedProjects] = useState<Array<{ id: string; name: string }>>([]);

  useEffect(() => {
    if (availableProjects) return;
    let alive = true;
    apiFetch<{ projects: Array<{ id: string; name: string }> }>("/api/v1/desktop/projects")
      .then((data) => { if (alive) setLoadedProjects(data.projects || []); })
      .catch(() => { if (alive) setLoadedProjects([]); });
    return () => { alive = false; };
  }, [availableProjects]);

  const select = async (pid: string) => {
    if (await selectProject(pid)) onSelectProject?.(pid);
  };

  return (
    <div className="flex flex-col gap-4" data-testid="workspace-home">
      {onClose && (
        <div className="flex items-center justify-between gap-3">
          <div className="text-[11px] text-[#64748b]">文件、评审与聊天上下文保留在当前桌面中</div>
          <button
            type="button"
            data-testid="workspace-close"
            onClick={onClose}
            className="inline-flex shrink-0 items-center gap-1 rounded-md border border-[#1e293b] px-2.5 py-1.5 text-xs text-[#94a3b8] hover:border-[#722ed1]/50 hover:text-white"
          >
            <ArrowLeft className="h-3.5 w-3.5" /> 返回文件
          </button>
        </div>
      )}

      <WorkspaceOverview
        projects={state.projects}
        activeProjectId={state.activeProjectId}
        pendingAction={state.pendingAction}
        onSelect={(pid) => void select(pid)}
      />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_320px]">
        <WorkspaceKanban
          projectId={projectId}
          workspaceApi={ws}
          onOpenArtifact={(path, line) => onOpenArtifact(path, line, state.activeProjectId ?? projectId)}
          onOpenFailure={(runId, stepId) => onOpenFailure(runId, stepId, state.activeProjectId ?? projectId)}
          onRun={onRun}
        />
        <ProjectManager
          projects={state.projects}
          availableProjects={availableProjects ?? loadedProjects}
          activeProjectId={state.activeProjectId}
          pendingAction={state.pendingAction}
          notice={state.notice}
          onAdd={addProject}
          onRemove={removeProject}
          error={state.error}
        />
      </div>
      <MemoryPanel
        project={memory.project}
        shared={memory.shared}
        loading={memory.loading}
        error={memory.error}
        pendingAction={memory.pendingAction}
        notice={memory.notice}
        lastArchived={memory.lastArchived}
        onAdd={memory.addMemory}
        onShare={memory.shareFact}
        onArchive={memory.archiveFact}
        onRestore={memory.restoreFact}
        onRetry={() => void memory.refresh()}
      />
    </div>
  );
}
