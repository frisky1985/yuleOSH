"use client";

import type { Dispatch, SetStateAction } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ChevronsDownUp,
  ChevronsUpDown,
  Clock,
  Filter,
  RefreshCw,
  Search,
  XCircle,
} from "lucide-react";

import { Input } from "@/components/ui/input";
import { apiFetch } from "@/lib/api-fetch";
import {
  buildSections,
  countFiles,
  filterTree,
  filterTreeByPaths,
  firstFile,
  flattenFiles,
  sectionMeta,
  sectionOf,
  type TreeNode,
} from "@/lib/artifact-sections";
import {
  REVIEW_TONES,
  REVIEW_TONE_META,
  aggregateReviewTone,
  matchesReviewFilter,
  reviewCoverage,
  type ReviewFilter,
  type ReviewTone,
} from "@/lib/review-status";
import { timeAgo } from "@/lib/time-ago";

import { ArtifactTreeLite } from "./artifact-tree-lite";
import type { PipelineRun } from "../workspace-state";

export function ArtifactFilesPanel({
  activeId,
  tree,
  setTree,
  query,
  setQuery,
  openSections,
  setOpenSections,
  onlyWithFiles,
  setOnlyWithFiles,
  reviewFilter,
  setReviewFilter,
  reviewTones,
  reviewCounts,
  reviewedTotal,
  stalePaths,
  searchResults,
  setHighlightLine,
  selectedFile,
  setSelectedFile,
  setFileContent,
  onSelectFile,
  runs,
  setRunDetailJob,
}: {
  activeId: string | null;
  tree: TreeNode | null;
  setTree: (tree: TreeNode) => void;
  query: string;
  setQuery: Dispatch<SetStateAction<string>>;
  openSections: Record<string, boolean>;
  setOpenSections: Dispatch<SetStateAction<Record<string, boolean>>>;
  onlyWithFiles: boolean;
  setOnlyWithFiles: Dispatch<SetStateAction<boolean>>;
  reviewFilter: ReviewFilter;
  setReviewFilter: Dispatch<SetStateAction<ReviewFilter>>;
  reviewTones: Record<string, ReviewTone>;
  reviewCounts: Record<ReviewTone, number>;
  reviewedTotal: number;
  stalePaths: Set<string>;
  searchResults: Array<{ path: string; line: number; text: string }>;
  setHighlightLine: Dispatch<SetStateAction<number | null>>;
  selectedFile: string | null;
  setSelectedFile: Dispatch<SetStateAction<string | null>>;
  setFileContent: Dispatch<SetStateAction<string>>;
  onSelectFile: (path: string) => void;
  runs: PipelineRun[];
  setRunDetailJob: Dispatch<SetStateAction<string | null>>;
}) {
  return (
    <>
      <div className="px-3 py-2 text-xs font-semibold text-[#64748b] uppercase tracking-wider flex items-center justify-between shrink-0">
        <span>产出物分区</span>
        <button onClick={() => activeId && apiFetch<{ tree: TreeNode }>(`/api/v1/desktop/projects/${activeId}/artifacts`).then(d => setTree(d.tree))}
          className="text-[#64748b] hover:text-white" title="刷新">
          <RefreshCw className="w-3.5 h-3.5" />
        </button>
      </div>

      {/* 工具栏：搜索 + 展开/折叠 + 过滤 */}
      <div className="px-3 pb-2 space-y-1.5 shrink-0">
        <div className="relative">
          <Search className="absolute left-2 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-[#475569]" />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索文件..."
            className="bg-[#111827] border-[#1e293b] text-xs h-7 pl-7"
          />
        </div>
        <div className="flex items-center gap-1.5 text-[11px] text-[#64748b]">
          <button
            onClick={() => setOpenSections(Object.fromEntries(Object.keys(openSections).map(k => [k, true])))}
            className="flex items-center gap-1 px-1.5 py-0.5 rounded hover:bg-[#1e293b]"
            title="全部展开">
            <ChevronsDownUp className="w-3 h-3" /> 展开
          </button>
          <button
            onClick={() => setOpenSections(Object.fromEntries(Object.keys(openSections).map(k => [k, false])))}
            className="flex items-center gap-1 px-1.5 py-0.5 rounded hover:bg-[#1e293b]"
            title="全部折叠">
            <ChevronsUpDown className="w-3 h-3" /> 折叠
          </button>
          <button
            onClick={() => setOnlyWithFiles((v) => !v)}
            className={`flex items-center gap-1 px-1.5 py-0.5 rounded ${onlyWithFiles ? "text-[#93c5fd] bg-[#1e293b]" : "hover:bg-[#1e293b]"}`}>
            <Filter className="w-3 h-3" /> 有产物
          </button>
        </div>
        <div className="flex items-center gap-1.5">
          <span className="text-[11px] text-[#64748b] shrink-0">评审</span>
          <select
            data-testid="review-filter"
            value={reviewFilter}
            onChange={(e) => setReviewFilter(e.target.value as ReviewFilter)}
            className="min-w-0 flex-1 rounded border border-[#1e293b] bg-[#111827] px-1.5 py-0.5 text-[11px] text-[#94a3b8] focus:border-[#1677ff] focus:outline-none"
          >
            <option value="all">全部状态</option>
            <option value="needs_revision">待修订 / 已过期</option>
            <option value="unreviewed">未评审</option>
            <option value="approved">已通过</option>
          </select>
        </div>
        {reviewedTotal > 0 && (
          <div
            data-testid="review-legend"
            className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[10px] text-[#64748b]"
            title={`${reviewedTotal} 个产物已有评审结论`}
          >
            {REVIEW_TONES.filter((tone) => reviewCounts[tone] > 0).map((tone) => (
              <span key={tone} className="flex items-center gap-1">
                <span className={`h-1.5 w-1.5 rounded-full ${REVIEW_TONE_META[tone].dot}`} />
                {REVIEW_TONE_META[tone].label}
                <span className="tabular-nums text-[#475569]">{reviewCounts[tone]}</span>
              </span>
            ))}
            {stalePaths.size > 0 && (
              <span data-testid="stale-summary" className="flex items-center gap-1 text-[#f59e0b]">
                <AlertTriangle className="h-3 w-3" />
                过期 <span className="tabular-nums">{stalePaths.size}</span>
              </span>
            )}
          </div>
        )}
        {searchResults.length > 0 && (
          <div
            data-testid="artifact-search-results"
            className="overflow-hidden rounded border border-[#1e293b] bg-[#111827]"
          >
            <div className="border-b border-[#1e293b] px-2 py-1 text-[10px] text-[#64748b]">
              内容命中 {searchResults.length} 条 · 点击跳转
            </div>
            <div className="max-h-40 overflow-y-auto">
              {searchResults.slice(0, 20).map((hit, i) => (
                <button
                  key={`${hit.path}:${hit.line}:${i}`}
                  type="button"
                  onClick={async () => {
                    setQuery("");
                    await onSelectFile(hit.path);
                    setHighlightLine(hit.line);
                  }}
                  className="block w-full px-2 py-1 text-left hover:bg-[#1e293b]/60"
                >
                  <div className="truncate font-mono text-[10px] text-[#93c5fd]">
                    {hit.path}:{hit.line}
                  </div>
                  <div className="truncate text-[10px] text-[#64748b]">{hit.text}</div>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* 5 大固定分区 */}
      <div className="flex-1 overflow-y-auto px-1 pb-2">
        {(() => {
          const sections = buildSections(tree).map((sec) => {
            const allFiles = flattenFiles(sec);
            const coverage = reviewCoverage(allFiles, reviewTones);
            const aggregate = aggregateReviewTone(allFiles.map((p) => reviewTones[p]));
            const filtered = filterTreeByPaths(
              filterTree(sec, query),
              (path) => matchesReviewFilter(path, reviewTones, reviewFilter, stalePaths),
            );
            return { sec, filtered, count: countFiles(filtered), coverage, aggregate };
          }).filter(({ count }) => (reviewFilter !== "all" ? count > 0 : (!onlyWithFiles || count > 0)));
          if (sections.length === 0) {
            return (
              <div className="px-2 py-4 text-xs text-[#475569] text-center">
                {reviewFilter !== "all" ? "没有符合评审筛选的产物" : "暂无产物"}
              </div>
            );
          }

          return sections.map(({ sec, filtered, count, coverage, aggregate }) => {
            const isOpen = query.trim() ? true : (openSections[sec.name] ?? true);
            const meta = sectionMeta(sec.name);
            const Icon = meta.icon;
            return (
              <div key={sec.name} className="mb-1">
                <button
                  onClick={() => {
                    const willOpen = !isOpen;
                    setOpenSections((s) => ({ ...s, [sec.name]: willOpen }));
                    // 点击分区标题：若展开且当前文件不属于该分区，自动打开首个文件
                    if (willOpen && (!selectedFile || sectionOf(selectedFile) !== sec.name)) {
                      const first = firstFile(filtered);
                      if (first) {
                        onSelectFile(first);
                      } else {
                        setSelectedFile(null);
                        setFileContent("");
                      }
                    }
                  }}
                  className={`w-full flex items-center gap-1.5 px-2 py-1.5 text-xs font-medium rounded transition-colors ${
                    selectedFile && sectionOf(selectedFile) === sec.name
                      ? "bg-[#1e293b] text-white"
                      : "text-[#94a3b8] hover:text-white hover:bg-[#1e293b]/60"
                  }`}>
                  {isOpen ? <ChevronDown className="w-3 h-3 shrink-0" /> : <ChevronRight className="w-3 h-3 shrink-0" />}
                  <Icon className={`w-3.5 h-3.5 shrink-0 ${meta.warn ? "text-[#f59e0b]" : ""}`} />
                  <span className={`flex-1 text-left ${meta.warn ? "text-[#fbbf24]" : ""}`}>{meta.label}</span>
                  {aggregate && (
                    <span
                      data-testid={`section-review-dot-${sec.name}`}
                      title={`分区评审：${REVIEW_TONE_META[aggregate].label}`}
                      className={`h-1.5 w-1.5 shrink-0 rounded-full ${REVIEW_TONE_META[aggregate].dot}`}
                    />
                  )}
                  {coverage.reviewed > 0 && (
                    <span
                      data-testid={`section-review-coverage-${sec.name}`}
                      className="shrink-0 text-[10px] tabular-nums text-[#64748b]"
                      title={`已评审 ${coverage.reviewed} / ${coverage.total} 个产物`}
                    >
                      {coverage.reviewed}/{coverage.total}
                    </span>
                  )}
                  <span className={`text-[10px] tabular-nums ${count === 0 ? "text-[#475569]" : meta.warn ? "text-[#f59e0b]" : "text-[#64748b]"}`}>{count}</span>
                </button>
                {meta.hint && isOpen && count > 0 && (
                  <div className="px-2 pb-1 text-[10px] leading-relaxed text-[#f59e0b]/70">{meta.hint}</div>
                )}
                {isOpen && filtered && filtered.children && filtered.children.length > 0 && (
                  <ArtifactTreeLite
                    nodes={filtered.children}
                    depth={0}
                    onSelect={onSelectFile}
                    selectedFile={selectedFile}
                    reviewTones={reviewTones}
                    stalePaths={stalePaths}
                  />
                )}
              </div>
            );
          });
        })()}
      </div>

      {/* Pipeline runs */}
      <div className="px-3 py-2 border-t border-[#1e293b] shrink-0">
        <div className="text-xs font-semibold text-[#64748b] uppercase tracking-wider mb-2">流水线记录</div>
        {runs.length === 0 ? (
          <div className="text-xs text-[#475569]">暂无运行记录</div>
        ) : (
          <ul className="max-h-44 space-y-0.5 overflow-y-auto">
            {runs.map((r) => (
              <li key={r.job_id}>
                <button
                  type="button"
                  onClick={() => setRunDetailJob(r.job_id)}
                  title={`查看运行详情 ${r.job_id}`}
                  className="flex w-full items-center gap-2 rounded px-1 py-1 text-left text-xs text-[#94a3b8] transition-colors hover:bg-[#1e293b]/60 hover:text-white"
                >
                  {r.status === "passed" ? (
                    <CheckCircle2 className="w-3.5 h-3.5 text-[#10b981] shrink-0" />
                  ) : r.status === "failed" ? (
                    <XCircle className="w-3.5 h-3.5 text-[#ef4444] shrink-0" />
                  ) : (
                    <Clock className="w-3.5 h-3.5 text-[#f59e0b] shrink-0" />
                  )}
                  <span className="truncate">{r.job_id.slice(0, 10)}</span>
                  <span className="ml-auto text-[#475569]">{timeAgo(r.completed_at || r.started_at)}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </>
  );
}
