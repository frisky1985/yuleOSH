"use client";

// CollabTimeline — 结构化协作时间线（ADR-003 P0）。
// 只读 useWorkspace 的同一份 state，通过纯投影 projectCollabTimeline 生成消息；
// 不自建 SSE、不调用 LLM、不提供任何改代码通道。
import Link from "next/link";
import { Activity, FileText, Play } from "lucide-react";

import { projectCollabTimeline } from "@/lib/collab-timeline";
import type { WorkspaceState } from "@/lib/use-workspace";

export interface CollabTimelineProps {
  state: WorkspaceState;
}

function dotClass(kind: string, status?: string): string {
  if (status === "failed") return "bg-[#ef4444]";
  if (status === "running") return "bg-[#722ed1] animate-pulse";
  if (status === "skipped" || status === "pending") return "bg-[#475569]";
  if (kind === "run_done") return "bg-[#10b981]";
  if (kind === "file_produced") return "bg-[#38bdf8]";
  return "bg-[#10b981]";
}

function textClass(kind: string, status?: string): string {
  if (status === "failed") return "text-[#fecaca]";
  if (kind === "file_produced") return "text-[#94a3b8]";
  if (status === "running") return "text-[#ddd6fe]";
  return "text-[#cbd5e1]";
}

function formatTs(ts: string): string {
  if (!ts) return "";
  const m = ts.match(/T(\d{2}:\d{2}:\d{2})/);
  return m ? m[1] : ts;
}

export function CollabTimeline({ state }: CollabTimelineProps) {
  const { messages, runId } = projectCollabTimeline(state);
  const { loading } = state;

  return (
    <div className="flex flex-col gap-3" data-testid="collab-timeline">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#1e293b] bg-[#0a0e17]/80 px-4 py-3">
        <div className="flex items-center gap-2">
          <Activity className="h-5 w-5 text-[#722ed1]" />
          <div>
            <h2 className="text-base font-semibold text-[#e2e8f0]">协作时间线</h2>
            <div className="text-[11px] text-[#64748b]">
              结构化事件流 · 只读
              {runId ? ` · 运行 ${runId}` : ""}
              {messages.length > 0 ? ` · ${messages.length} 条事件` : ""}
            </div>
          </div>
        </div>
      </div>

      {loading && messages.length === 0 && (
        <div
          data-testid="timeline-loading"
          className="animate-pulse rounded-lg border border-[#1e293b] bg-[#0a0e17]/40 px-4 py-16"
        />
      )}

      {!loading && messages.length === 0 && (
        <div
          data-testid="timeline-empty"
          className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-[#1e293b] bg-[#0a0e17]/40 px-6 py-16 text-center"
        >
          <div className="text-sm font-medium text-[#cbd5e1]">该项目还没有运行中的流水线</div>
          <div className="text-xs text-[#64748b]">
            启动流水线后，智能体的每一步都会以结构化事件记录在这里。
          </div>
          <Link
            href="/desktop"
            className="inline-flex items-center gap-1.5 rounded-md bg-[#722ed1] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#722ed1]/80"
          >
            <Play className="h-3.5 w-3.5" /> 返回桌面启动流水线
          </Link>
        </div>
      )}

      {messages.length > 0 && (
        <ol
          data-testid="timeline-list"
          className="relative ml-2 space-y-3 border-l border-[#1e293b] pl-4"
        >
          {messages.map((m) => (
            <li
              key={m.id}
              data-testid="timeline-item"
              data-kind={m.kind}
              data-status={m.status ?? ""}
              className="relative"
            >
              <span
                className={`absolute -left-[21px] top-1.5 h-2.5 w-2.5 rounded-full ring-2 ring-[#0a0e17] ${dotClass(m.kind, m.status)}`}
              />
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="text-xs font-semibold text-[#e2e8f0]">{m.actor}</span>
                <span className="rounded bg-[#1e293b] px-1.5 py-0.5 text-[10px] uppercase tracking-wide text-[#94a3b8]">
                  {m.role}
                </span>
                <span className={`text-xs ${textClass(m.kind, m.status)}`}>{m.text}</span>
                {m.artifactRef && (
                  <span
                    title={m.artifactRef}
                    className="inline-flex max-w-full items-center gap-1 rounded border border-[#1e293b] bg-[#0a0e17]/80 px-1.5 py-0.5 text-[10px] text-[#7dd3fc]"
                  >
                    <FileText className="h-3 w-3 shrink-0" />
                    <span className="truncate">{m.artifactRef}</span>
                  </span>
                )}
                {formatTs(m.ts) && (
                  <span className="ml-auto text-[10px] tabular-nums text-[#475569]">{formatTs(m.ts)}</span>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
