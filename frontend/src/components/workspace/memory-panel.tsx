"use client";

// MemoryPanel — 分层记忆面板（v2）：本项目记忆 + 共享到工作区 两区展示，
// 支持添加（scope=project|shared）与把单条项目记忆共享到 workspace。
// 纯展示：数据与 onAdd / onShare 由页面层接 useWorkspaceMemory。
import { useState } from "react";
import { Database, Share2, Plus, Sparkles, Loader2 } from "lucide-react";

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
  onAdd: (input: AddMemoryInput) => void;
  onShare: (factId: number) => void;
}

export function MemoryPanel({ project, shared, loading, error, onAdd, onShare }: MemoryPanelProps) {
  const [content, setContent] = useState("");
  const [scope, setScope] = useState<MemoryScope>("project");
  const [category, setCategory] = useState("");

  const canAdd = content.trim().length > 0;

  const submit = () => {
    if (!canAdd) return;
    const input: AddMemoryInput = { scope, content: content.trim() };
    if (category.trim()) input.category = category.trim();
    onAdd(input);
    setContent("");
    setCategory("");
  };

  return (
    <div className="flex flex-col gap-3 rounded-lg border border-[#1e293b] bg-[#0a0e17]/60 p-4" data-testid="memory-panel">
      <div className="flex items-center gap-2">
        <Database className="h-4 w-4 text-[#722ed1]" />
        <h2 className="text-sm font-semibold text-[#e2e8f0]">分层记忆</h2>
      </div>

      {error && (
        <div
          data-testid="memory-error"
          className="rounded-md border border-[#ef4444]/30 bg-[#ef4444]/10 px-3 py-1.5 text-xs text-[#fecaca]"
        >
          {error}
        </div>
      )}

      {/* 添加表单 */}
      <div className="flex flex-col gap-2 rounded-md border border-[#1e293b] bg-[#0a0e17]/40 p-3">
        <div className="flex gap-2">
          <select
            data-testid="memory-scope-select"
            value={scope}
            onChange={(e) => setScope(e.target.value as MemoryScope)}
            className="rounded-md border border-[#1e293b] bg-[#0a0e17] px-2 py-1.5 text-xs text-[#e2e8f0] focus:border-[#722ed1]/60 focus:outline-none"
          >
            <option value="project">写入本项目</option>
            <option value="shared">共享到工作区</option>
          </select>
          <input
            data-testid="memory-category-input"
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            placeholder="分类（可选，默认 general）"
            className="flex-1 rounded-md border border-[#1e293b] bg-[#0a0e17] px-2.5 py-1.5 text-xs text-[#e2e8f0] placeholder:text-[#475569] focus:border-[#722ed1]/60 focus:outline-none"
          />
        </div>
        <div className="flex gap-2">
          <input
            data-testid="memory-content-input"
            value={content}
            onChange={(e) => setContent(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") submit();
            }}
            placeholder="记录一条记忆…"
            className="flex-1 rounded-md border border-[#1e293b] bg-[#0a0e17] px-2.5 py-1.5 text-xs text-[#e2e8f0] placeholder:text-[#475569] focus:border-[#722ed1]/60 focus:outline-none"
          />
          <button
            type="button"
            data-testid="memory-add-btn"
            disabled={!canAdd}
            onClick={submit}
            className="inline-flex items-center gap-1 rounded-md bg-[#722ed1] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#722ed1]/80 disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Plus className="h-3.5 w-3.5" /> 添加
          </button>
        </div>
      </div>

      {loading ? (
        <div data-testid="memory-loading" className="flex items-center gap-2 px-1 py-4 text-xs text-[#64748b]">
          <Loader2 className="h-3.5 w-3.5 animate-spin" /> 加载记忆…
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {/* 本项目记忆 */}
          <section className="flex flex-col gap-2">
            <div className="flex items-center gap-1.5 text-[11px] font-medium text-[#94a3b8]">
              <Sparkles className="h-3.5 w-3.5 text-[#a78bfa]" /> 本项目记忆
            </div>
            {project.length === 0 ? (
              <div
                data-testid="project-empty"
                className="rounded-md border border-dashed border-[#1e293b] px-3 py-6 text-center text-[11px] text-[#475569]"
              >
                暂无项目记忆，添加一条试试
              </div>
            ) : (
              project.map((f) => (
                <div
                  key={f.id}
                  data-testid={`fact-project-${f.id}`}
                  className="flex items-start justify-between gap-2 rounded-md border border-[#1e293b] bg-[#0a0e17]/40 px-2.5 py-2"
                >
                  <div className="min-w-0">
                    <div className="text-xs text-[#e2e8f0]">{f.content}</div>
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
                  </div>
                  <button
                    type="button"
                    data-testid={`share-${f.id}`}
                    onClick={() => onShare(f.id)}
                    title="共享到工作区"
                    className="shrink-0 rounded p-1 text-[#64748b] hover:bg-[#722ed1]/10 hover:text-[#a78bfa]"
                  >
                    <Share2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))
            )}
          </section>

          {/* 共享到工作区 */}
          <section className="flex flex-col gap-2">
            <div className="flex items-center gap-1.5 text-[11px] font-medium text-[#94a3b8]">
              <Database className="h-3.5 w-3.5 text-[#34d399]" /> 共享到工作区
            </div>
            {shared.length === 0 ? (
              <div
                data-testid="shared-empty"
                className="rounded-md border border-dashed border-[#1e293b] px-3 py-6 text-center text-[11px] text-[#475569]"
              >
                暂无共享记忆
              </div>
            ) : (
              shared.map((f) => (
                <div
                  key={f.id}
                  data-testid={`fact-shared-${f.id}`}
                  className="rounded-md border border-[#1e293b] bg-[#0a0e17]/40 px-2.5 py-2"
                >
                  <div className="text-xs text-[#e2e8f0]">{f.content}</div>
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
                </div>
              ))
            )}
          </section>
        </div>
      )}
    </div>
  );
}
