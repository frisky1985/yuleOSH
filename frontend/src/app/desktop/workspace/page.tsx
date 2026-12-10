"use client";

// 多智能体协同工作空间路由页（b1）：/desktop/workspace/?projectId=xxx
// 用 query 传 projectId（桌面 project 是字符串 uuid，且 output:export 不支持
// 未在 generateStaticParams 列出的动态路径段）。整页 CSR，包在 Suspense 里。
import { Suspense } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { ArrowLeft } from "lucide-react";

import { useWorkspace } from "@/lib/use-workspace";
import { useWorkspaceMemory } from "@/lib/use-workspace-memory";
import { WorkspaceKanban } from "@/components/workspace/workspace-kanban";
import { WorkspaceOverview } from "@/components/workspace/workspace-overview";
import { ProjectManager } from "@/components/workspace/project-manager";
import { MemoryPanel } from "@/components/workspace/memory-panel";

function WorkspaceContent() {
  const params = useSearchParams();
  const projectId = params.get("projectId") ?? "";
  // 单一状态源：页面层持有 useWorkspace，看板 / 总览 / 项目管理共享同一实例。
  const ws = useWorkspace(projectId);
  const memory = useWorkspaceMemory(ws.state.workspace?.id, ws.state.activeProjectId);
  const { state, selectProject, addProject, removeProject } = ws;

  return (
    <div className="flex flex-col gap-4">
      <WorkspaceOverview
        projects={state.projects}
        activeProjectId={state.activeProjectId}
        onSelect={(pid) => void selectProject(pid)}
      />
      <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
        <WorkspaceKanban projectId={projectId} workspaceApi={ws} />
        <ProjectManager
          projects={state.projects}
          activeProjectId={state.activeProjectId}
          onAdd={(pid, name) => void addProject(pid, name)}
          onRemove={(pid) => void removeProject(pid)}
          error={state.error}
        />
      </div>
      <MemoryPanel
        project={memory.project}
        shared={memory.shared}
        loading={memory.loading}
        error={memory.error}
        onAdd={(input) => void memory.addMemory(input)}
        onShare={(id) => void memory.shareFact(id)}
        onArchive={(id) => void memory.archiveFact(id)}
        onRetry={() => void memory.refresh()}
      />
    </div>
  );
}

export default function WorkspaceRoutePage() {
  return (
    <div className="min-h-screen bg-[#05070d] text-white">
      <div className="mx-auto max-w-7xl px-4 py-6">
        <Link
          href="/desktop"
          className="mb-4 inline-flex items-center gap-1 text-xs text-[#64748b] transition-colors hover:text-white"
        >
          <ArrowLeft className="h-3.5 w-3.5" /> 返回桌面
        </Link>
        <Suspense
          fallback={
            <div className="flex items-center gap-2 text-xs text-[#64748b]">
              加载协作空间…
            </div>
          }
        >
          <WorkspaceContent />
        </Suspense>
      </div>
    </div>
  );
}
