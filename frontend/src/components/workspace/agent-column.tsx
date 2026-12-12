// AgentColumn — 单智能体列：状态点 + 角色 + 当前步骤高亮 + 步骤列表 + 产物卡片。
import { AlertTriangle, FileText, RotateCw } from "lucide-react";

import type { AgentColumn as AgentColumnType, ColumnStatus } from "@/lib/use-workspace";
import { ArtifactCard } from "@/components/workspace/artifact-card";

const STATUS_STYLES: Record<
  ColumnStatus,
  { dot: string; label: string; accent: string }
> = {
  idle: { dot: "bg-[#64748b]", label: "空闲", accent: "border-l-transparent" },
  running: { dot: "bg-[#722ed1] animate-pulse", label: "进行中", accent: "border-l-[#722ed1]" },
  done: { dot: "bg-[#10b981]", label: "完成", accent: "border-l-[#10b981]" },
  failed: { dot: "bg-[#ef4444]", label: "失败", accent: "border-l-[#ef4444]" },
};

export interface AgentColumnProps {
  column: AgentColumnType;
  activeRunId?: string | null;
  onOpenArtifact?: (path: string, line?: number) => void;
  onOpenFailure?: (runId: string, stepId: string) => void;
}

export function AgentColumn({ column, activeRunId, onOpenArtifact, onOpenFailure }: AgentColumnProps) {
  const s = STATUS_STYLES[column.status] ?? STATUS_STYLES.idle;
  const showHighlight = column.status === "running" || column.status === "failed";
  return (
    <div
      data-testid={`agent-column-${column.agent}`}
      data-status={column.status}
      className={`flex min-h-[220px] flex-col rounded-lg border border-[#1e293b] border-l-4 bg-[#0a0e17]/60 p-3 ${s.accent}`}
    >
      {/* header */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className={`h-2 w-2 shrink-0 rounded-full ${s.dot}`} />
          <span className="truncate text-sm font-semibold text-[#e2e8f0]">{column.agent}</span>
        </div>
        <span className="shrink-0 rounded bg-[#1e293b] px-1.5 py-0.5 text-[10px] uppercase tracking-wide text-[#94a3b8]">
          {column.role}
        </span>
      </div>
      <div className="mt-0.5 text-[10px] text-[#64748b]">{s.label}</div>

      {/* current step highlight */}
      {showHighlight && column.currentStep && (
        <div
          data-testid="current-step-highlight"
          className={`mt-2 rounded-md border px-2 py-1.5 text-xs ${
            column.status === "failed"
              ? "border-[#ef4444]/40 bg-[#ef4444]/10 text-[#fecaca]"
              : "border-[#722ed1]/40 bg-[#722ed1]/10 text-[#ddd6fe]"
          }`}
        >
          {column.currentStep.name || column.currentStep.stepId || "处理中…"}
        </div>
      )}

      {/* steps */}
      {column.steps.length > 0 && (
        <ul className="mt-2 space-y-1" data-testid="step-list">
          {column.steps.map((st, i) => (
            <li key={st.stepId || i} className="text-[11px] text-[#94a3b8]">
              <div className="flex items-center gap-1.5">
                <span
                  className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                    st.status === "running"
                      ? "bg-[#722ed1]"
                      : st.status === "failed"
                        ? "bg-[#ef4444]"
                        : st.status === "passed" || st.status === "completed" || st.status === "done"
                          ? "bg-[#10b981]"
                          : "bg-[#475569]"
                  }`}
                />
                <span className="truncate" title={st.name || st.stepId || ""}>
                  {st.name || st.stepId || `步骤 ${i + 1}`}
                </span>
              </div>
              {st.status === "failed" && (
                <div className="mt-1.5 rounded border border-[#ef4444]/30 bg-[#ef4444]/10 p-2">
                  {st.error && (
                    <div data-testid={`step-error-${st.stepId}`} className="flex items-start gap-1.5 whitespace-pre-wrap break-words text-[10px] text-[#fca5a5]">
                      <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" /> {st.error}
                    </div>
                  )}
                  {onOpenFailure && activeRunId && st.stepId && (
                    <button
                      type="button"
                      data-testid={`step-open-failure-${st.stepId}`}
                      onClick={() => onOpenFailure(activeRunId, st.stepId || "")}
                      className="mt-1.5 inline-flex items-center gap-1 rounded border border-[#ef4444]/40 px-2 py-1 text-[10px] text-[#fecaca] hover:bg-[#ef4444]/20"
                    >
                      <RotateCw className="h-3 w-3" /> 查看日志并重试
                    </button>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}

      {/* artifacts */}
      <div className="mt-auto pt-3">
        {column.artifacts.length > 0 ? (
          <>
            <div className="mb-1.5 flex items-center gap-1 text-[10px] uppercase tracking-wide text-[#64748b]">
              <FileText className="h-3 w-3" />
              产物 {column.artifacts.length}
            </div>
            <div className="space-y-1.5">
              {column.artifacts.map((a) => (
                <ArtifactCard key={a.path} artifact={a} onOpen={onOpenArtifact} />
              ))}
            </div>
          </>
        ) : (
          column.steps.length === 0 && (
            <div className="rounded-md border border-dashed border-[#1e293b] px-2 py-3 text-center text-[11px] text-[#475569]">
              暂无活动
            </div>
          )
        )}
      </div>
    </div>
  );
}
