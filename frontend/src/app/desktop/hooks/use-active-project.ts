"use client";

import { useCallback, useEffect } from "react";
import type { Dispatch, SetStateAction } from "react";

import { apiFetch } from "@/lib/api-fetch";
import { sectionOf, type TreeNode } from "@/lib/artifact-sections";

import type {
  PersistedWorkspaceState,
  PipelineRun,
  ProjectMeta,
} from "../workspace-state";

interface HistoryRef {
  current: { list: string[]; index: number };
}

/**
 * 当前工程的详情、产物树与流水线记录加载。
 *
 * 切换工程时重置文件前进/后退栈，并在树加载后恢复上次选中的文件
 * （若仍存在），否则回落到 `requirements/requirements.md`。
 */
export function useActiveProjectWorkspace({
  activeId,
  restoredRef,
  historyRef,
  setActiveProject,
  setTree,
  setSelectedFile,
  setFileContent,
  setFileNotice,
  setHighlightLine,
  setLineStart,
  setLineEnd,
  setOpenSections,
  setRecentFiles,
  setHistory,
  setHistoryIndex,
  setRuns,
}: {
  activeId: string | null;
  restoredRef: { current: PersistedWorkspaceState };
  historyRef: HistoryRef;
  setActiveProject: Dispatch<SetStateAction<ProjectMeta | null>>;
  setTree: Dispatch<SetStateAction<TreeNode | null>>;
  setSelectedFile: Dispatch<SetStateAction<string | null>>;
  setFileContent: Dispatch<SetStateAction<string>>;
  setFileNotice: Dispatch<SetStateAction<string | null>>;
  setHighlightLine: Dispatch<SetStateAction<number | null>>;
  setLineStart: Dispatch<SetStateAction<string>>;
  setLineEnd: Dispatch<SetStateAction<string>>;
  setOpenSections: Dispatch<SetStateAction<Record<string, boolean>>>;
  setRecentFiles: Dispatch<SetStateAction<string[]>>;
  setHistory: Dispatch<SetStateAction<string[]>>;
  setHistoryIndex: Dispatch<SetStateAction<number>>;
  setRuns: Dispatch<SetStateAction<PipelineRun[]>>;
}): {
  findArtifactPath: (node: TreeNode | null | undefined, target: string) => string | null;
} {
  const findArtifactPath = useCallback((node: TreeNode | null | undefined, target: string): string | null => {
    if (!node) return null;
    if (node.type === "file" && node.path === target) return node.path;
    for (const c of node.children || []) {
      const hit = findArtifactPath(c, target);
      if (hit) return hit;
    }
    return null;
  }, []);

  useEffect(() => {
    if (!activeId) return;
    let cancelled = false;
    // 切换工程时重置当前工程的文件前进/后退栈
    historyRef.current = { list: [], index: -1 };
    setHistory([]);
    setHistoryIndex(-1);
    (async () => {
      try {
        const proj = await apiFetch<{ project: ProjectMeta }>(`/api/v1/desktop/projects/${activeId}`);
        if (cancelled) return;
        setActiveProject(proj.project);

        const t = await apiFetch<{ tree: TreeNode }>(`/api/v1/desktop/projects/${activeId}/artifacts`);
        if (cancelled) return;
        setTree(t.tree);

        // 需求只有一份数据源：requirements/requirements.md。
        // 若上次退出时选中的文件仍存在，优先恢复到该文件；否则回落到需求文档。
        setSelectedFile(null);
        setFileContent("");
        setFileNotice(null);
        setHighlightLine(null);
        setLineStart("");
        setLineEnd("");
        const preferred = restoredRef.current.activeId === activeId
          ? restoredRef.current.selectedFile
          : null;
        const preferredPath = preferred ? findArtifactPath(t.tree, preferred) : null;
        const targetPath = preferredPath || findArtifactPath(t.tree, "requirements/requirements.md");
        if (targetPath) {
          try {
            const f = await apiFetch<{ content: string; message?: string }>(
              `/api/v1/desktop/projects/${activeId}/artifacts/${encodeURIComponent(targetPath).replace(/%2F/g, "/")}`,
            );
            if (cancelled) return;
            setSelectedFile(targetPath);
            // 初始文件也进入历史栈，保证「后退」在打开工程后立即可用。
            historyRef.current = { list: [targetPath], index: 0 };
            setHistory([targetPath]);
            setHistoryIndex(0);
            setRecentFiles((prev) =>
              [targetPath, ...prev.filter((p) => p !== targetPath)].slice(0, 8),
            );
            setFileContent(f.content || "");
            setFileNotice(f.message ?? null);
            setOpenSections((s) => ({ ...s, [sectionOf(targetPath)]: true }));
          } catch { /* 读不到内容也没关系，文件路径存在就够了 */ }
        }

        const r = await apiFetch<{ runs: PipelineRun[] }>(`/api/v1/desktop/projects/${activeId}/pipeline/runs`);
        if (cancelled) return;
        setRuns(r.runs || []);
      } catch (e) {
        console.error("Failed to load project", e);
      }
    })();
    return () => { cancelled = true; };
  }, [
    activeId,
    findArtifactPath,
    historyRef,
    restoredRef,
    setActiveProject,
    setTree,
    setSelectedFile,
    setFileContent,
    setFileNotice,
    setHighlightLine,
    setLineStart,
    setLineEnd,
    setOpenSections,
    setRecentFiles,
    setHistory,
    setHistoryIndex,
    setRuns,
  ]);

  return { findArtifactPath };
}
