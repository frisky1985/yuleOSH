"use client";

import type { Dispatch, SetStateAction } from "react";
import { AlertTriangle } from "lucide-react";

import { Input } from "@/components/ui/input";
import { sectionMeta } from "@/lib/artifact-sections";

import { BULK_UNDO_WINDOW_MS } from "../workspace-state";

export interface ReviewPanelItem {
  id: string;
  artifact: string;
  status: string;
  comment: string;
  line_start?: number | null;
  line_end?: number | null;
}

export interface LastBulkLite {
  label: string;
  ts: number;
}

type ReviewStatus = "approved" | "rejected" | "needs_revision";

export function ReviewPanel({
  selectedFile,
  stale,
  reviews,
  onBulkReview,
  lastBulk,
  onUndoBulk,
  onExport,
  lineStart,
  lineEnd,
  setLineStart,
  setLineEnd,
  reviewComment,
  setReviewComment,
  onSubmitReview,
}: {
  selectedFile: string;
  stale: boolean;
  reviews: ReviewPanelItem[];
  onBulkReview: (
    scope: "section" | "all",
    section?: string,
    status?: ReviewStatus,
  ) => void;
  lastBulk: LastBulkLite | null;
  onUndoBulk: () => void;
  onExport: () => void;
  lineStart: string;
  lineEnd: string;
  setLineStart: Dispatch<SetStateAction<string>>;
  setLineEnd: Dispatch<SetStateAction<string>>;
  reviewComment: string;
  setReviewComment: Dispatch<SetStateAction<string>>;
  onSubmitReview: (status: ReviewStatus) => void;
}) {
  return (
    <div className="border-t border-[#1e293b] bg-[#0d111f] shrink-0 px-4 py-3 space-y-2">
      {stale && (
        <div
          data-testid="stale-banner"
          className="flex items-center gap-1.5 rounded border border-[#f59e0b]/40 bg-[#f59e0b]/10 px-2 py-1 text-[11px] text-[#fbbf24]"
        >
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
          该文件在最近一次评审后被修改，评审结论可能已过期，请重新确认。
        </div>
      )}
      {(() => {
        const mine = reviews.filter((r) => r.artifact === selectedFile);
        if (mine.length === 0) return null;
        const shown = mine.slice(-4);
        return (
          <div className="flex flex-wrap items-center gap-1.5">
            {mine.length > shown.length && (
              <span className="text-[10px] text-[#475569]">共 {mine.length} 条 ·</span>
            )}
            {shown.map((r) => (
              <span key={r.id} className={
                `inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-full border ${
                  r.status === "approved" ? "border-[#10b981]/40 text-[#10b981] bg-[#10b981]/10" :
                  r.status === "rejected" ? "border-[#ef4444]/40 text-[#ef4444] bg-[#ef4444]/10" :
                  "border-[#f59e0b]/40 text-[#fbbf24] bg-[#f59e0b]/10"
                }`}>
                {r.status === "approved" ? "✅ 通过" : r.status === "rejected" ? "❌ 退回" : "🔍 修改"}
                {r.line_start ? (
                  <span className="text-[#93c5fd]">
                    L{r.line_start}{r.line_end && r.line_end !== r.line_start ? `-${r.line_end}` : ""}
                  </span>
                ) : null}
                {r.comment && <span className="truncate max-w-[120px] text-[#94a3b8]">· {r.comment}</span>}
              </span>
            ))}
          </div>
        );
      })()}

      {/* 批量操作栏 */}
      <div className="flex items-center gap-1.5 flex-wrap">
        <span className="text-[10px] text-[#475569] uppercase tracking-wider mr-1">批量：</span>
        {(["requirements", "design", "code", "tests", "evidence"] as const).map((sec) => {
          const meta = sectionMeta(sec);
          const Icon = meta.icon;
          return (
            <button key={sec}
              onClick={() => onBulkReview("section", sec, "approved")}
              className="inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded border border-[#10b981]/30 text-[#6ee7b7] hover:bg-[#10b981]/15">
              <Icon className="w-3 h-3" /> 全过 {meta.label}
            </button>
          );
        })}
        <button
          onClick={() => onBulkReview("all", undefined, "approved")}
          className="inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded border border-[#10b981]/30 text-[#6ee7b7] hover:bg-[#10b981]/15">
          ✅ 全过全部
        </button>
        {lastBulk && (
          <button
            onClick={onUndoBulk}
            data-testid="bulk-undo-button"
            className="inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded border border-[#f59e0b]/40 text-[#fbbf24] bg-[#f59e0b]/10 hover:bg-[#f59e0b]/20 animate-pulse">
            {/* eslint-disable-next-line react-hooks/purity */}
            ↶ 撤销上一批 ({Math.max(0, Math.ceil((lastBulk.ts + BULK_UNDO_WINDOW_MS - Date.now()) / 1000))}s)
          </button>
        )}
        <button
          onClick={onExport}
          className="inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded border border-[#64748b]/40 text-[#94a3b8] hover:bg-[#1e293b] ml-auto">
          📄 导出评审报告
        </button>
      </div>

      <div className="flex items-center gap-2 text-[11px] text-[#64748b]">
        <span className="shrink-0">行范围</span>
        <Input
          value={lineStart}
          onChange={(e) => setLineStart(e.target.value.replace(/[^\d]/g, ""))}
          placeholder="起始"
          inputMode="numeric"
          aria-label="评审起始行"
          data-testid="review-line-start"
          className="bg-[#111827] border-[#1e293b] text-xs h-7 w-16"
        />
        <span>–</span>
        <Input
          value={lineEnd}
          onChange={(e) => setLineEnd(e.target.value.replace(/[^\d]/g, ""))}
          placeholder="结束"
          inputMode="numeric"
          aria-label="评审结束行"
          data-testid="review-line-end"
          className="bg-[#111827] border-[#1e293b] text-xs h-7 w-16"
        />
        {(lineStart || lineEnd) && (
          <button
            type="button"
            onClick={() => { setLineStart(""); setLineEnd(""); }}
            className="rounded px-1.5 py-0.5 hover:bg-[#1e293b]"
          >
            清除
          </button>
        )}
        <span className="ml-auto text-[10px] text-[#475569]">点击预览行号可快速定位</span>
      </div>

      <div className="flex items-center gap-2">
        <Input
          value={reviewComment}
          onChange={(e) => setReviewComment(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && (e.metaKey || e.ctrlKey)}
          placeholder="批注（可选，Ctrl+Enter 提交）"
          className="bg-[#111827] border-[#1e293b] text-xs flex-1 h-8"
        />
        <button onClick={() => onSubmitReview("approved")}
          className="inline-flex items-center gap-1 text-xs px-2.5 py-1.5 rounded border border-[#10b981]/40 text-[#10b981] hover:bg-[#10b981]/15">
          ✅ 通过
        </button>
        <button onClick={() => onSubmitReview("needs_revision")}
          className="inline-flex items-center gap-1 text-xs px-2.5 py-1.5 rounded border border-[#f59e0b]/40 text-[#fbbf24] hover:bg-[#f59e0b]/15">
          🔍 修改
        </button>
        <button onClick={() => onSubmitReview("rejected")}
          className="inline-flex items-center gap-1 text-xs px-2.5 py-1.5 rounded border border-[#ef4444]/40 text-[#ef4444] hover:bg-[#ef4444]/15">
          ❌ 退回
        </button>
      </div>
    </div>
  );
}
