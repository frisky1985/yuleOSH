"use client";

// MemoryPanel — 分层记忆面板：
//   v2 本项目/共享两区 + 添加/共享；v3 来源徽标；v4 搜索、分类筛选与归档。
// 纯展示：数据与 onAdd / onShare / onArchive 由页面层接 useWorkspaceMemory。
import { useMemo, useState } from "react";
import { Database, Share2, Plus, Sparkles, Loader2, Archive, Search } from "lucide-react";

import type { MemoryFact, MemoryScope, AddMemoryInput } from "@/lib/use-workspace-memory";

/** 按 bankId 标注记忆来源（v3）：project:* → 本项目，ws:* → 工作区共享。 */
function sourceBadge(bankId: string): { label: string; className: string } {
  if (bankId.startsWith("project:")) {
    return { label: "本项目", className: "border-[#722ed1]/30 bg-[#722ed1]/10 text-[#a78bfa]" };
  }
  if (bankId.startsWith("ws:")) {
    return { label: "工作区共享", className: "border-[#34d399]/30 bg-[#34d399]/10 text-[#34d399]" };
  }
  return { label: "未标注", className: "border-[#1e293b] bg-[#0a0e17] text-[#64748b]" };
}

export interface MemoryPanelProps {
  project: MemoryFact[];
  shared: MemoryFact[];
  loading: boolean;
  error: string | null;
  pendingAction: string | null;
  notice: string | null;
  lastArchived: MemoryFact | null;
  onAdd: (input: AddMemoryInput) => Promise<boolean>;
  onShare: (factId: number) => Promise<boolean>;
  onArchive: (factId: number) => Promise<boolean>;
  onRestore: (factId: number) => Promise<boolean>;
  /** v4：错误态「重试」（通常接 memory.refresh） */
  onRetry: () => void;
}

export function MemoryPanel({
  project,
  shared,
  loading,
  error,
  pendingAction,
  notice,
  lastArchived,
  onAdd,
  onShare,
  onArchive,
  onRestore,
  onRetry,
}: MemoryPanelProps) {
  const [content, setContent] = useState("");
  const [scope, setScope] = useState<MemoryScope>("project");
  const [category, setCategory] = useState("");
  // v4：客户端检索/筛选（数据量 = 后端 limit 50，无需为此加分页接口）
  const [query, setQuery] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");

  const busy = Boolean(pendingAction);
  const canAdd = content.trim().length > 0;

  const categories = useMemo(
    () => Array.from(new Set([...project, ...shared].map((f) => f.category).filter(Boolean))).sort(),
    [project, shared],
  );

  const matches = (f: MemoryFact) => {
    if (categoryFilter && f.category !== categoryFilter) return false;
    const q = query.trim().toLowerCase();
    if (!q) return true;
    return `${f.content} ${f.entity} ${f.tags} ${f.category}`.toLowerCase().includes(q);
  };
  const filteredProject = project.filter(matches);
  const filteredShared = shared.filter(matches);

  const submit = async () => {
    if (!canAdd || busy) return;
    const input: AddMemoryInput = { scope, content: content.trim() };
    if (category.trim()) input.category = category.trim();
    if (await onAdd(input)) {
      setContent("");
      setCategory("");
    }
  };

  const archiveButton = (id: number) => (
    <button
      type="button"
      data-testid={`archive-${id}`}
      disabled={busy}
      onClick={() => void onArchive(id)}
      title="归档（不再参与召回，可撤销）"
      className="shrink-0 rounded p-1 text-[#64748b] hover:bg-[#ef4444]/10 hover:text-[#fca5a5] disabled:opacity-40"
    >
      <Archive className="h-3.5 w-3.5" />
    </button>
  );

  const metaLine = (f: MemoryFact) => (
    <div className="mt-0.5 flex items-center gap-1.5 text-[10px] text-[#475569]">
      <span
        data-testid={`fact-source-${f.id}`}
        className={`rounded border px-1 py-px ${sourceBadge(f.bankId).className}`}
      >
        {sourceBadge(f.bankId).label}
      </span>
      <span>
        {f.category} · 可信度 {f.trust.toFixed(2)}
      </span>
    </div>
  );

  return (
    <div className="flex flex-col gap-3 rounded-lg border border-[#1e293b] bg-[#0a0e17]/60 p-4" data-testid="memory-panel">
      <div className="flex items-center gap-2">
        <Database className="h-4 w-4 text-[#722ed1]" />
        <h2 className="text-sm font-semibold text-[#e2e8f0]">分层记忆</h2>
      </div>

      {error && (
        <div
          data-testid="memory-error"
          className="flex items-center justify-between gap-2 rounded-md border border-[#ef4444]/30 bg-[#ef4444]/10 px-3 py-1.5 text-xs text-[#fecaca]"
        >
          <span className="min-w-0">{error}</span>
          <button
            type="button"
            data-testid="memory-retry-btn"
            onClick={onRetry}
            className="shrink-0 rounded border border-[#ef4444]/40 px-2 py-0.5 text-[11px] transition-colors hover:bg-[#ef4444]/20"
          >
            重试
          </button>
        </div>
      )}

      {notice && (
        <div data-testid="memory-notice" className="rounded-md border border-[#10b981]/30 bg-[#10b981]/10 px-3 py-1.5 text-xs text-[#a7f3d0]">
          {notice}
        </div>
      )}

      {lastArchived && (
        <div data-testid="memory-archived" className="flex items-center justify-between gap-3 rounded-md border border-[#f59e0b]/30 bg-[#f59e0b]/10 px-3 py-2 text-xs text-[#fde68a]">
          <span className="min-w-0 truncate">已归档：{lastArchived.content}</span>
          <button
            type="button"
            data-testid="memory-undo-archive"
            disabled={busy}
            onClick={() => void onRestore(lastArchived.id)}
            className="shrink-0 rounded border border-[#f59e0b]/40 px-2 py-1 text-[11px] hover:bg-[#f59e0b]/20 disabled:opacity-40"
          >
            {pendingAction === `restore:${lastArchived.id}` ? "恢复中…" : "撤销归档"}
          </button>
        </div>
      )}

      {/* 添加表单 */}
      <div className="flex flex-col gap-2 rounded-md border border-[#1e293b] bg-[#0a0e17]/40 p-3">
        <div className="flex gap-2">
          <select
            data-testid="memory-scope-select"
            value={scope}
            disabled={busy}
            onChange={(e) => setScope(e.target.value as MemoryScope)}
            className="rounded-md border border-[#1e293b] bg-[#0a0e17] px-2 py-1.5 text-xs text-[#e2e8f0] focus:border-[#722ed1]/60 focus:outline-none"
          >
            <option value="project">写入本项目</option>
            <option value="shared">共享到工作区</option>
          </select>
          <input
            data-testid="memory-category-input"
            value={category}
            disabled={busy}
            onChange={(e) => setCategory(e.target.value)}
            placeholder="分类（可选，默认 general）"
            className="flex-1 rounded-md border border-[#1e293b] bg-[#0a0e17] px-2.5 py-1.5 text-xs text-[#e2e8f0] placeholder:text-[#475569] focus:border-[#722ed1]/60 focus:outline-none"
          />
        </div>
        <div className="flex gap-2">
          <input
            data-testid="memory-content-input"
            value={content}
            disabled={busy}
            onChange={(e) => setContent(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void submit();
            }}
            placeholder="记录一条记忆…"
            className="flex-1 rounded-md border border-[#1e293b] bg-[#0a0e17] px-2.5 py-1.5 text-xs text-[#e2e8f0] placeholder:text-[#475569] focus:border-[#722ed1]/60 focus:outline-none"
          />
          <button
            type="button"
            data-testid="memory-add-btn"
            disabled={!canAdd || busy}
            onClick={() => void submit()}
            className="inline-flex items-center gap-1 rounded-md bg-[#722ed1] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#722ed1]/80 disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Plus className="h-3.5 w-3.5" /> {pendingAction === "add" ? "添加中…" : "添加"}
          </button>
        </div>
      </div>

      {loading ? (
        <div data-testid="memory-loading" className="flex items-center gap-2 px-1 py-4 text-xs text-[#64748b]">
          <Loader2 className="h-3.5 w-3.5 animate-spin" /> 加载记忆…
        </div>
      ) : (
        <>
          {/* v4：搜索 + 分类筛选 */}
          <div className="flex gap-2">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute left-2 top-2 h-3.5 w-3.5 text-[#475569]" />
              <input
                data-testid="memory-search-input"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="搜索记忆内容 / 标签…"
                className="w-full rounded-md border border-[#1e293b] bg-[#0a0e17] py-1.5 pl-7 pr-2.5 text-xs text-[#e2e8f0] placeholder:text-[#475569] focus:border-[#722ed1]/60 focus:outline-none"
              />
            </div>
            <select
              data-testid="memory-category-filter"
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
              className="rounded-md border border-[#1e293b] bg-[#0a0e17] px-2 py-1.5 text-xs text-[#e2e8f0] focus:border-[#722ed1]/60 focus:outline-none"
            >
              <option value="">全部分类</option>
              {categories.map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
          </div>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {/* 本项目记忆 */}
            <section className="flex flex-col gap-2">
              <div className="flex items-center gap-1.5 text-[11px] font-medium text-[#94a3b8]">
                <Sparkles className="h-3.5 w-3.5 text-[#a78bfa]" /> 本项目记忆
              </div>
              {filteredProject.length === 0 ? (
                <div
                  data-testid="project-empty"
                  className="rounded-md border border-dashed border-[#1e293b] px-3 py-6 text-center text-[11px] text-[#475569]"
                >
                  {project.length === 0 ? "暂无项目记忆，添加一条试试" : "没有匹配的项目记忆"}
                </div>
              ) : (
                filteredProject.map((f) => (
                  <div
                    key={f.id}
                    data-testid={`fact-project-${f.id}`}
                    className="flex items-start justify-between gap-2 rounded-md border border-[#1e293b] bg-[#0a0e17]/40 px-2.5 py-2"
                  >
                    <div className="min-w-0">
                      <div className="text-xs text-[#e2e8f0]">{f.content}</div>
                      {metaLine(f)}
                    </div>
                    <div className="flex shrink-0 items-center">
                      <button
                        type="button"
                        data-testid={`share-${f.id}`}
                        disabled={busy}
                        onClick={() => void onShare(f.id)}
                        title="共享到工作区"
                        className="rounded p-1 text-[#64748b] hover:bg-[#722ed1]/10 hover:text-[#a78bfa] disabled:opacity-40"
                      >
                        <Share2 className="h-3.5 w-3.5" />
                      </button>
                      {archiveButton(f.id)}
                    </div>
                  </div>
                ))
              )}
            </section>

            {/* 共享到工作区 */}
            <section className="flex flex-col gap-2">
              <div className="flex items-center gap-1.5 text-[11px] font-medium text-[#94a3b8]">
                <Database className="h-3.5 w-3.5 text-[#34d399]" /> 共享到工作区
              </div>
              {filteredShared.length === 0 ? (
                <div
                  data-testid="shared-empty"
                  className="rounded-md border border-dashed border-[#1e293b] px-3 py-6 text-center text-[11px] text-[#475569]"
                >
                  {shared.length === 0 ? "暂无共享记忆" : "没有匹配的共享记忆"}
                </div>
              ) : (
                filteredShared.map((f) => (
                  <div
                    key={f.id}
                    data-testid={`fact-shared-${f.id}`}
                    className="flex items-start justify-between gap-2 rounded-md border border-[#1e293b] bg-[#0a0e17]/40 px-2.5 py-2"
                  >
                    <div className="min-w-0">
                      <div className="text-xs text-[#e2e8f0]">{f.content}</div>
                      {metaLine(f)}
                    </div>
                    {archiveButton(f.id)}
                  </div>
                ))
              )}
            </section>
          </div>
        </>
      )}
    </div>
  );
}
