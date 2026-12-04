"use client";

import type { Dispatch, SetStateAction } from "react";

import { apiFetch } from "@/lib/api-fetch";
import { sectionOf } from "@/lib/artifact-sections";
import { getDesktopBridge } from "@/lib/desktop-bridge";

interface HistoryRef {
  current: { list: string[]; index: number };
}

/**
 * 产物文件选择、最近打开历史与前进/后退。
 *
 * `handleSelectFile` 会把文件写入历史栈与最近打开，并展开所属分区；
 * `goHistory` 复用同一读取逻辑但不重复入栈，避免前进/后退污染历史。
 */
export function useFileNavigation({
  activeId,
  selectedFile,
  openSections,
  historyRef,
  goHistoryRef,
  setSelectedFile,
  setHighlightLine,
  setLineStart,
  setLineEnd,
  setFileContent,
  setFileNotice,
  setOpenSections,
  setRecentFiles,
  setHistory,
  setHistoryIndex,
  setCopiedPath,
  pushAssistant,
}: {
  activeId: string | null;
  selectedFile: string | null;
  openSections: Record<string, boolean>;
  historyRef: HistoryRef;
  goHistoryRef: { current: (delta: number) => void };
  setSelectedFile: Dispatch<SetStateAction<string | null>>;
  setHighlightLine: Dispatch<SetStateAction<number | null>>;
  setLineStart: Dispatch<SetStateAction<string>>;
  setLineEnd: Dispatch<SetStateAction<string>>;
  setFileContent: Dispatch<SetStateAction<string>>;
  setFileNotice: Dispatch<SetStateAction<string | null>>;
  setOpenSections: Dispatch<SetStateAction<Record<string, boolean>>>;
  setRecentFiles: Dispatch<SetStateAction<string[]>>;
  setHistory: Dispatch<SetStateAction<string[]>>;
  setHistoryIndex: Dispatch<SetStateAction<number>>;
  setCopiedPath: Dispatch<SetStateAction<boolean>>;
  pushAssistant: (content: string) => void;
}) {
  const handleSelectFile = async (
    relPath: string,
    opts?: { pushHistory?: boolean },
  ) => {
    if (!activeId) return;
    const currentEntry = historyRef.current.list[historyRef.current.index];
    if (opts?.pushHistory !== false && currentEntry !== relPath) {
      const cur = historyRef.current;
      const next = [...cur.list.slice(0, cur.index + 1), relPath].slice(-50);
      historyRef.current = { list: next, index: next.length - 1 };
      setHistory(next);
      setHistoryIndex(next.length - 1);
      setRecentFiles((prev) => [relPath, ...prev.filter((p) => p !== relPath)].slice(0, 8));
    }
    setSelectedFile(relPath);
    setHighlightLine(null);
    setLineStart("");
    setLineEnd("");
    // 展开该文件所属分区（若未展开）
    const section = sectionOf(relPath);
    if (section && !openSections[section]) {
      setOpenSections((s) => ({ ...s, [section]: true }));
    }
    try {
      const res = await apiFetch<{
        content: string | null; binary: boolean; message?: string; truncated?: boolean;
      }>(
        `/api/v1/desktop/projects/${activeId}/artifacts/${encodeURIComponent(relPath).replace(/%2F/g, "/")}`,
      );
      setFileContent(res.binary ? res.message || "(二进制文件)" : res.content || "");
      setFileNotice(res.truncated ? (res.message || "文件过大，仅显示部分内容") : null);
    } catch (e) {
      setFileContent(`读取失败: ${(e as Error).message}`);
      setFileNotice(null);
    }
  };

  const copySelectedPath = async () => {
    if (!selectedFile) return;
    try {
      await navigator.clipboard.writeText(selectedFile);
      setCopiedPath(true);
      window.setTimeout(() => setCopiedPath(false), 1500);
    } catch {
      pushAssistant("复制路径失败：当前环境不允许访问剪贴板。");
    }
  };

  const revealSelectedFile = async () => {
    if (!activeId || !selectedFile) return;
    const api = getDesktopBridge();
    if (!api?.revealArtifact) {
      pushAssistant("「在文件管理器中显示」仅在桌面端可用。");
      return;
    }
    const res = await api.revealArtifact(activeId, selectedFile);
    if (!res?.ok) {
      pushAssistant(`无法在文件管理器中显示: ${res?.error || "未知错误"}`);
    }
  };

  const goHistory = (delta: number) => {
    const cur = historyRef.current;
    const next = cur.index + delta;
    if (next < 0 || next >= cur.list.length) return;
    historyRef.current = { ...cur, index: next };
    setHistoryIndex(next);
    void handleSelectFile(cur.list[next], { pushHistory: false });
  };
  goHistoryRef.current = goHistory;

  return { handleSelectFile, copySelectedPath, revealSelectedFile, goHistory };
}
