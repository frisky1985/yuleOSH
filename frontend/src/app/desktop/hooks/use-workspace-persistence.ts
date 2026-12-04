"use client";

import { useEffect, useRef, useState } from "react";
import type { Dispatch, SetStateAction } from "react";

import type { ReviewFilter } from "@/lib/review-status";

import {
  NOTIFY_STATE_KEY,
  loadWorkspaceState,
  saveWorkspaceState,
  type PersistedWorkspaceState,
} from "../workspace-state";

export interface WorkspacePersistenceState {
  activeId: string | null;
  setActiveId: Dispatch<SetStateAction<string | null>>;
  openSections: Record<string, boolean>;
  setOpenSections: Dispatch<SetStateAction<Record<string, boolean>>>;
  selectedFile: string | null;
  setSelectedFile: Dispatch<SetStateAction<string | null>>;
  query: string;
  setQuery: Dispatch<SetStateAction<string>>;
  onlyWithFiles: boolean;
  setOnlyWithFiles: Dispatch<SetStateAction<boolean>>;
  reviewFilter: ReviewFilter;
  setReviewFilter: Dispatch<SetStateAction<ReviewFilter>>;
  recentFiles: string[];
  setRecentFiles: Dispatch<SetStateAction<string[]>>;
  notificationsOn: boolean;
  setNotificationsOn: Dispatch<SetStateAction<boolean>>;
  /** 首帧恢复的原始快照，供工程切换时判断是否需要恢复上次选中文件。 */
  restoredRef: { current: PersistedWorkspaceState };
}

/**
 * 工作现场恢复 / 持久化。
 *
 * 首帧后再读取 localStorage，避免 Next.js 预渲染水合不一致；恢复完成后
 * 才开始把变更写回，防止初始空状态覆盖已保存的工作现场。
 */
export function useWorkspacePersistence(): WorkspacePersistenceState {
  const [activeId, setActiveId] = useState<string | null>(null);
  const [openSections, setOpenSections] = useState<Record<string, boolean>>({
    requirements: true, design: false, code: false, tests: false, evidence: false,
  });
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [onlyWithFiles, setOnlyWithFiles] = useState(false);
  const [reviewFilter, setReviewFilter] = useState<ReviewFilter>("all");
  const [recentFiles, setRecentFiles] = useState<string[]>([]);
  const [notificationsOn, setNotificationsOn] = useState(true);
  const restoredRef = useRef<PersistedWorkspaceState>({});
  const [persistReady, setPersistReady] = useState(false);

  /* eslint-disable react-hooks/set-state-in-effect */
  useEffect(() => {
    const saved = loadWorkspaceState();
    restoredRef.current = saved;
    if (saved.activeId) setActiveId(saved.activeId);
    if (saved.query) setQuery(saved.query);
    if (typeof saved.onlyWithFiles === "boolean") setOnlyWithFiles(saved.onlyWithFiles);
    if (saved.openSections) setOpenSections(saved.openSections);
    if (saved.reviewFilter) setReviewFilter(saved.reviewFilter);
    if (saved.recentFiles) setRecentFiles(saved.recentFiles);
    if (typeof saved.notificationsOn === "boolean") {
      setNotificationsOn(saved.notificationsOn);
      try {
        window.localStorage.setItem(
          NOTIFY_STATE_KEY,
          saved.notificationsOn ? "on" : "off",
        );
      } catch {
        /* 忽略存储异常 */
      }
    }
    setPersistReady(true);
  }, []);
  /* eslint-enable react-hooks/set-state-in-effect */

  useEffect(() => {
    if (!persistReady) return;
    saveWorkspaceState({
      activeId,
      openSections,
      selectedFile,
      query,
      onlyWithFiles,
      reviewFilter,
      recentFiles,
      notificationsOn,
    });
  }, [
    persistReady,
    activeId,
    openSections,
    selectedFile,
    query,
    onlyWithFiles,
    reviewFilter,
    recentFiles,
    notificationsOn,
  ]);

  return {
    activeId,
    setActiveId,
    openSections,
    setOpenSections,
    selectedFile,
    setSelectedFile,
    query,
    setQuery,
    onlyWithFiles,
    setOnlyWithFiles,
    reviewFilter,
    setReviewFilter,
    recentFiles,
    setRecentFiles,
    notificationsOn,
    setNotificationsOn,
    restoredRef,
  };
}
