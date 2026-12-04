"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { Dispatch, SetStateAction } from "react";

import { apiFetch } from "@/lib/api-fetch";
import { sectionMeta, type TreeNode } from "@/lib/artifact-sections";
import {
  REVIEW_TONES,
  countReviewTones,
  latestReviewByArtifact,
  reviewToneByArtifact,
  staleArtifactsByTree,
} from "@/lib/review-status";

import { BULK_UNDO_WINDOW_MS } from "../workspace-state";

export interface ReviewRecord {
  id: string;
  artifact: string;
  status: string;
  comment: string;
  author: string;
  created_at: string;
  line_start?: number | null;
  line_end?: number | null;
}

export interface BulkConfirmState {
  scope: "section" | "all";
  section?: string;
  status: "approved" | "rejected" | "needs_revision";
  label: string;
}

export interface BulkTouched {
  id: string;
  artifact: string;
  prev_status: string | null;
  prev_comment: string;
  is_new: boolean;
}

export interface LastBulkState {
  touched: BulkTouched[];
  label: string;
  ts: number;
}

type ReviewStatus = "approved" | "rejected" | "needs_revision";

/**
 * 评审数据与批量操作。
 *
 * 统一维护评审记录、批量确认/撤销快照、评审色系与缺口派生数据，
 * 并在工程切换时自动拉取最新评审。
 */
export function useReviewWorkspace({
  activeId,
  tree,
  selectedFile,
  lineStart,
  lineEnd,
  reviewComment,
  setLineStart,
  setLineEnd,
  setReviewComment,
  setTree,
  pushAssistant,
}: {
  activeId: string | null;
  tree: TreeNode | null;
  selectedFile: string | null;
  lineStart: string;
  lineEnd: string;
  reviewComment: string;
  setLineStart: Dispatch<SetStateAction<string>>;
  setLineEnd: Dispatch<SetStateAction<string>>;
  setReviewComment: Dispatch<SetStateAction<string>>;
  setTree: Dispatch<SetStateAction<TreeNode | null>>;
  pushAssistant: (content: string) => void;
}) {
  const [reviews, setReviews] = useState<ReviewRecord[]>([]);
  const [bulkConfirm, setBulkConfirm] = useState<BulkConfirmState | null>(null);
  const [lastBulk, setLastBulk] = useState<LastBulkState | null>(null);
  // 驱动撤销倒计时的刷新节拍
  const [, setUndoTick] = useState(0);

  const loadReviews = useCallback(async () => {
    if (!activeId) return;
    try {
      const r = await apiFetch<{ reviews: ReviewRecord[] }>(
        `/api/v1/desktop/projects/${activeId}/review`,
      );
      setReviews(r.reviews || []);
    } catch { /* evidence/review.json 不存在时 404，正常 */ }
  }, [activeId]);

  const submitReview = async (status: ReviewStatus) => {
    if (!activeId || !selectedFile) return;
    const start = parseInt(lineStart, 10);
    const end = parseInt(lineEnd, 10);
    const hasRange = Number.isFinite(start) && start > 0;
    try {
      await apiFetch<{ review: ReviewRecord }>(
        `/api/v1/desktop/projects/${activeId}/review`,
        {
          method: "POST",
          body: JSON.stringify({
            artifact: selectedFile,
            status,
            comment: reviewComment.trim() || undefined,
            line_start: hasRange ? start : undefined,
            line_end: hasRange
              ? (Number.isFinite(end) && end >= start ? end : start)
              : undefined,
          }),
        },
      );
      setReviewComment("");
      setLineStart("");
      setLineEnd("");
      await loadReviews();
    } catch (e) {
      pushAssistant(`评审提交失败: ${(e as Error).message}`);
    }
  };

  const bulkReview = (scope: "section" | "all", section?: string,
                     status: ReviewStatus = "approved") => {
    // 一键全过/退回前先二次确认，避免误操作；确认后由 executeBulk 真正打标。
    const label =
      scope === "all"
        ? "全部产物"
        : section
          ? sectionMeta(section)?.label ?? section
          : "未命名分区";
    setBulkConfirm({ scope, section, status, label });
  };

  const executeBulk = async () => {
    if (!bulkConfirm || !activeId) return;
    const { scope, section, status, label } = bulkConfirm;
    setBulkConfirm(null);
    try {
      const payload: Record<string, string> = { scope, status };
      if (scope === "section" && section) payload.section = section;
      const r = await apiFetch<{
        created: number;
        updated: number;
        touched?: BulkTouched[];
      }>(
        `/api/v1/desktop/projects/${activeId}/review/bulk`,
        { method: "POST", body: JSON.stringify(payload) },
      );
      await loadReviews();
      if (r.touched && r.touched.length > 0) {
        setLastBulk({ touched: r.touched, label, ts: Date.now() });
      }
      pushAssistant(
        `✅ 批量评审完成：创建 ${r.created} 条，更新 ${r.updated} 条。` +
          (r.touched?.length ? " 可点击「撤销上一批」回退。" : ""),
      );
    } catch (e) {
      pushAssistant(`批量评审失败: ${(e as Error).message}`);
    }
  };

  const undoLastBulk = async () => {
    if (!lastBulk || !activeId) return;
    const snapshot = lastBulk;
    setLastBulk(null);
    try {
      await apiFetch(
        `/api/v1/desktop/projects/${activeId}/review/bulk/undo`,
        { method: "POST", body: JSON.stringify({ touched: snapshot.touched }) },
      );
      await loadReviews();
      pushAssistant(`↶ 已撤销「${snapshot.label}」的上一批批量评审。`);
    } catch (e) {
      pushAssistant(`撤销批量评审失败: ${(e as Error).message}`);
      // 撤销失败时恢复入口，允许重试
      setLastBulk(snapshot);
    }
  };

  const exportReviews = async () => {
    if (!activeId) return;
    try {
      const r = await apiFetch<{ content: string; path: string; total: number; summary?: unknown }>(
        `/api/v1/desktop/projects/${activeId}/review/export`,
      );
      pushAssistant(`📄 评审报告已导出到 \`${r.path}\`（${r.total} 条评审）。可在 evidence 分区查看。`);
      // 刷新产物树，让 review-report.md 出现
      const t = await apiFetch<{ tree: TreeNode }>(`/api/v1/desktop/projects/${activeId}/artifacts`);
      setTree(t.tree);
    } catch (e) {
      pushAssistant(`导出评审失败: ${(e as Error).message}`);
    }
  };

  /* eslint-disable react-hooks/set-state-in-effect */
  // 切换工程时自动加载评审记录
  useEffect(() => {
    if (activeId) loadReviews();
  }, [activeId, loadReviews]);

  // 撤销入口：窗口结束后自动隐藏；每秒刷新节拍以更新倒计时显示。
  useEffect(() => {
    if (!lastBulk) return;
    const remaining = lastBulk.ts + BULK_UNDO_WINDOW_MS - Date.now();
    if (remaining <= 0) {
      setLastBulk(null);
      return;
    }
    const expire = window.setTimeout(() => setLastBulk(null), remaining);
    const tick = window.setInterval(() => setUndoTick((n) => n + 1), 1000);
    return () => {
      window.clearTimeout(expire);
      window.clearInterval(tick);
    };
  }, [lastBulk]);
  /* eslint-enable react-hooks/set-state-in-effect */

  // 产物树评审标记：每个文件取最新一条评审结果，映射成状态色。
  const reviewTones = useMemo(() => reviewToneByArtifact(reviews), [reviews]);
  const reviewCounts = useMemo(() => countReviewTones(reviewTones), [reviewTones]);
  const reviewedTotal = REVIEW_TONES.reduce((n, t) => n + reviewCounts[t], 0);
  const latestReviews = useMemo(() => latestReviewByArtifact(reviews), [reviews]);
  // 文件在评审后被修改 → 评审结论过期；筛选「待修订」时也会带上这些文件。
  const stalePaths = useMemo(
    () => staleArtifactsByTree(tree, latestReviews),
    [tree, latestReviews],
  );

  return {
    reviews,
    loadReviews,
    submitReview,
    bulkReview,
    executeBulk,
    undoLastBulk,
    exportReviews,
    bulkConfirm,
    setBulkConfirm,
    lastBulk,
    reviewTones,
    reviewCounts,
    reviewedTotal,
    latestReviews,
    stalePaths,
  };
}
