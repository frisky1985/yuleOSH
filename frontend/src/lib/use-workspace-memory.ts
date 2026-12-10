"use client";

/**
 * useWorkspaceMemory — 分层记忆取数（v2）。
 *
 * 与后端 `WorkspaceManager.get_memory / add_memory / share_fact` 对齐：
 *  - GET  /api/v1/workspaces/{wid}/memory?project_id={pid} → { project, shared }
 *  - POST /api/v1/workspaces/{wid}/memory        写一条（scope=project|shared）
 *  - POST /api/v1/workspaces/{wid}/memory/share  把项目记忆共享到 workspace
 *
 * 写操作成功后自动 refresh 重新拉取分区，保持 UI 与后端一致；
 * 失败只写 error，不污染已有列表。
 */
import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/lib/api-fetch";
import { friendlyApiError } from "@/lib/api-error-text";

// ── 类型 ──────────────────────────────────────────────────────────────

export interface MemoryFact {
  id: number;
  content: string;
  entity: string;
  category: string;
  trust: number;
  tags: string;
  source: string;
  bankId: string;
  createdAt: string;
  updatedAt: string;
}

export type MemoryScope = "project" | "shared";

export interface AddMemoryInput {
  scope: MemoryScope;
  content: string;
  entity?: string;
  category?: string;
  tags?: string;
}

export interface UseWorkspaceMemoryResult {
  project: MemoryFact[];
  shared: MemoryFact[];
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  addMemory: (input: AddMemoryInput) => Promise<void>;
  shareFact: (factId: number) => Promise<void>;
  archiveFact: (factId: number) => Promise<void>;
}

// 后端 snake_case fact（dict(row) 全集，这里只取 UI 用到的字段）
interface BackendFact {
  id: number;
  content: string | null;
  entity: string | null;
  category: string | null;
  trust: number | null;
  tags: string | null;
  source: string | null;
  bank_id: string | null;
  created_at: string | null;
  updated_at: string | null;
}
interface BackendMemory {
  project: BackendFact[];
  shared: BackendFact[];
}

interface MemoryState {
  project: MemoryFact[];
  shared: MemoryFact[];
  loading: boolean;
  error: string | null;
}

function emptyState(): MemoryState {
  return { project: [], shared: [], loading: true, error: null };
}

function normalizeFact(f: BackendFact): MemoryFact {
  return {
    id: f.id,
    content: f.content ?? "",
    entity: f.entity ?? "",
    category: f.category ?? "general",
    trust: typeof f.trust === "number" ? f.trust : 0.5,
    tags: f.tags ?? "",
    source: f.source ?? "",
    bankId: f.bank_id ?? "",
    createdAt: f.created_at ?? "",
    updatedAt: f.updated_at ?? "",
  };
}

function errMsg(err: unknown): string {
  // v4：502/非 JSON 等网关层错误统一映射为友好提示
  return friendlyApiError(err);
}

// ── Hook ──────────────────────────────────────────────────────────────

export function useWorkspaceMemory(
  workspaceId: number | null | undefined,
  projectId: string | null | undefined,
): UseWorkspaceMemoryResult {
  const [state, setState] = useState<MemoryState>(emptyState);

  const load = useCallback(async () => {
    if (workspaceId == null || !projectId) {
      setState((s) => ({ ...s, loading: false }));
      return;
    }
    setState((s) => ({ ...s, loading: true, error: null }));
    try {
      const data = await apiFetch<BackendMemory>(
        `/api/v1/workspaces/${workspaceId}/memory?project_id=${encodeURIComponent(projectId)}`,
      );
      setState({
        project: (data.project || []).map(normalizeFact),
        shared: (data.shared || []).map(normalizeFact),
        loading: false,
        error: null,
      });
    } catch (err) {
      setState((s) => ({ ...s, loading: false, error: errMsg(err) }));
    }
  }, [workspaceId, projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const addMemory = useCallback(
    async (input: AddMemoryInput) => {
      if (workspaceId == null) {
        setState((s) => ({ ...s, error: "工作区未加载" }));
        return;
      }
      // 只发显式字段：entity/category/tags 未提供时不带，让后端走默认值。
      const body: Record<string, unknown> = { scope: input.scope, content: input.content };
      if (projectId) body.project_id = projectId;
      if (input.entity) body.entity = input.entity;
      if (input.category) body.category = input.category;
      if (input.tags) body.tags = input.tags;
      try {
        await apiFetch<BackendFact>(`/api/v1/workspaces/${workspaceId}/memory`, {
          method: "POST",
          body: JSON.stringify(body),
        });
        await load();
      } catch (err) {
        setState((s) => ({ ...s, error: errMsg(err) }));
      }
    },
    [workspaceId, projectId, load],
  );

  const shareFact = useCallback(
    async (factId: number) => {
      if (workspaceId == null || !projectId) {
        setState((s) => ({ ...s, error: "工作区未加载" }));
        return;
      }
      try {
        await apiFetch<BackendFact>(`/api/v1/workspaces/${workspaceId}/memory/share`, {
          method: "POST",
          body: JSON.stringify({ project_id: projectId, fact_id: factId }),
        });
        await load();
      } catch (err) {
        setState((s) => ({ ...s, error: errMsg(err) }));
      }
    },
    [workspaceId, projectId, load],
  );

  // v4：归档一条记忆（后端 DELETE，归档后不再参与召回；成功后 refresh）
  const archiveFact = useCallback(
    async (factId: number) => {
      if (workspaceId == null || !projectId) {
        setState((s) => ({ ...s, error: "工作区未加载" }));
        return;
      }
      try {
        await apiFetch<BackendFact>(
          `/api/v1/workspaces/${workspaceId}/memory/${factId}?project_id=${encodeURIComponent(projectId)}`,
          { method: "DELETE" },
        );
        await load();
      } catch (err) {
        setState((s) => ({ ...s, error: errMsg(err) }));
      }
    },
    [workspaceId, projectId, load],
  );

  return {
    project: state.project,
    shared: state.shared,
    loading: state.loading,
    error: state.error,
    refresh: load,
    addMemory,
    shareFact,
    archiveFact,
  };
}
