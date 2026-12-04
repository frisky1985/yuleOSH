"use client";

import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";

export interface PipelineGateDefinition {
  gate: string;
  name: string;
  step_keys: string[];
  advisory: boolean;
  default_selected: boolean;
}

export interface PipelineGateStep {
  index: number;
  key: string;
  agent: string;
  name: string;
  gate?: string | null;
  gate_name?: string | null;
  advisory?: boolean;
  default_selected?: boolean;
}

export interface PipelineGateStepRecord {
  step_id: string;
  name: string;
  agent: string;
  status: string;
  duration_s?: number | null;
  error?: string | null;
}

export function defaultSelectedStepKeys(
  steps: PipelineGateStep[],
  gates: PipelineGateDefinition[],
): string[] {
  const scope = new Map(gates.map((gate) => [gate.gate, gate.default_selected]));
  return steps
    .filter((step) => step.default_selected ?? scope.get(step.gate ?? "") ?? false)
    .map((step) => step.key);
}

export function selectedRunPayload(
  project: { path: string; spec: string },
  stepIds: string[],
) {
  return {
    step_ids: stepIds,
    project_dir: project.path,
    pipeline: "agent-pipeline",
    spec_path: project.spec,
  };
}

const STATUS_LABEL: Record<string, string> = {
  passed: "已通过",
  failed: "失败",
  stale: "过期",
  running: "运行中",
  skipped: "已跳过",
  pending: "待运行",
  "not-run": "未运行",
};

const STATUS_COLOR: Record<string, string> = {
  passed: "#10b981",
  failed: "#ff4d4f",
  stale: "#f59e0b",
  running: "#1677ff",
  skipped: "#f59e0b",
  pending: "#64748b",
  "not-run": "#64748b",
};

function normalizedStatus(status?: string): string {
  return (status || "pending").toLowerCase();
}

export function PipelineGateBoard({
  gates,
  steps,
  selected = new Set<string>(),
  onToggleStep,
  records,
  disabled = false,
}: {
  gates: PipelineGateDefinition[];
  steps: PipelineGateStep[];
  selected?: Set<string>;
  onToggleStep?: (key: string) => void;
  records?: PipelineGateStepRecord[];
  disabled?: boolean;
}) {
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const stepByKey = useMemo(
    () => new Map(steps.map((step) => [step.key, step])),
    [steps],
  );
  const recordByKey = useMemo(
    () => new Map((records ?? []).map((record) => [record.step_id, record])),
    [records],
  );
  const groups = useMemo(
    () => gates.map((gate) => ({
      ...gate,
      steps: gate.step_keys
        .map((key) => stepByKey.get(key))
        .filter((step): step is PipelineGateStep => Boolean(step)),
    })),
    [gates, stepByKey],
  );

  const toggleGate = (gate: string) => {
    setExpanded((previous) => {
      const next = new Set(previous);
      if (next.has(gate)) next.delete(gate);
      else next.add(gate);
      return next;
    });
  };

  return (
    <div>
      <p className="mb-2 text-[11px] text-[#64748b]">
        {gates.length} 个 Gate · {steps.length} 个步骤 · 步骤默认折叠，点击 Gate 查看详情
      </p>
      <div className="space-y-2">
        {groups.map((group) => {
          const isOpen = expanded.has(group.gate);
          const groupRecords = group.steps.map((step) => recordByKey.get(step.key));
          const counts = groupRecords.reduce<Record<string, number>>((acc, record) => {
            const status = normalizedStatus(record?.status);
            acc[status] = (acc[status] ?? 0) + 1;
            return acc;
          }, {});
          const selectedCount = group.steps.filter((step) => selected.has(step.key)).length;
          const failures = group.steps.filter((step) => {
            const record = recordByKey.get(step.key);
            return normalizedStatus(record?.status) === "failed" && record?.error;
          });

          return (
            <section
              key={group.gate}
              className="overflow-hidden rounded-md border border-[#1e293b] bg-[#0a0e17]"
              aria-label={`${group.gate} ${group.name}`}
            >
              <button
                type="button"
                aria-expanded={isOpen}
                aria-label={`${group.gate} ${group.name}`}
                onClick={() => toggleGate(group.gate)}
                className="flex w-full flex-wrap items-center gap-2 px-3 py-2 text-left text-xs text-[#cbd5e1] hover:bg-[#111827]"
              >
                {isOpen
                  ? <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[#64748b]" />
                  : <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[#64748b]" />}
                <span className="font-mono text-[#94a3b8]">{group.gate}</span>
                <span className="min-w-0 flex-1 truncate font-medium">{group.name}</span>
                <span className="text-[10px] text-[#64748b]">{group.steps.length} 步骤</span>
                {group.advisory && (
                  <span className="rounded border border-[#1677ff]/30 px-1.5 py-0.5 text-[10px] text-[#1677ff]">建议项</span>
                )}
                <span
                  className={`rounded border px-1.5 py-0.5 text-[10px] ${
                    group.default_selected
                      ? "border-[#722ed1]/30 text-[#a779e9]"
                      : "border-[#334155] text-[#64748b]"
                  }`}
                >
                  {group.default_selected ? "默认范围" : "按需加入"}
                </span>
                {records ? (
                  <span className="flex flex-wrap gap-2 text-[10px]">
                    {(["failed", "stale", "running", "skipped"] as const).map((status) => (
                      (counts[status] ?? 0) > 0 && (
                        <span key={status} style={{ color: STATUS_COLOR[status] }}>
                          {counts[status]} {STATUS_LABEL[status]}
                        </span>
                      )
                    ))}
                  </span>
                ) : (
                  <span className="text-[10px] text-[#94a3b8]">{selectedCount}/{group.steps.length} 已选</span>
                )}
              </button>

              {failures.map((step) => (
                <p
                  key={`${step.key}-error`}
                  className="border-t border-[#ff4d4f]/20 bg-[#ff4d4f]/5 px-3 py-2 text-[11px] text-[#ffb4b4]"
                >
                  失败原因：{recordByKey.get(step.key)?.error}
                </p>
              ))}

              {isOpen && (
                <div className="grid grid-cols-1 gap-1.5 border-t border-[#1e293b] p-2 sm:grid-cols-2">
                  {group.steps.map((step) => {
                    const record = recordByKey.get(step.key);
                    const status = normalizedStatus(record?.status);
                    if (!records) {
                      return (
                        <label
                          key={step.key}
                          className={`flex items-center gap-2 rounded border px-2.5 py-1.5 text-xs ${
                            disabled ? "cursor-not-allowed opacity-60" : "cursor-pointer"
                          } ${
                            selected.has(step.key)
                              ? "border-[#722ed1]/50 bg-[#722ed1]/10 text-[#e2e8f0]"
                              : "border-[#1e293b] text-[#64748b]"
                          }`}
                        >
                          <input
                            type="checkbox"
                            checked={selected.has(step.key)}
                            disabled={disabled}
                            onChange={() => onToggleStep?.(step.key)}
                            className="h-3.5 w-3.5 shrink-0 accent-[#722ed1]"
                          />
                          <span className="font-mono text-[10px] opacity-60">{step.key}</span>
                          <span className="truncate">{step.name}</span>
                        </label>
                      );
                    }
                    return (
                      <div
                        key={step.key}
                        className="flex items-center gap-2 rounded border border-[#1e293b] px-2.5 py-1.5 text-[11px]"
                        title={record?.error ?? step.name}
                      >
                        <span className="font-mono text-[10px] text-[#64748b]">{step.key}</span>
                        <span className="min-w-0 flex-1 truncate">{step.name}</span>
                        {typeof record?.duration_s === "number" && record.duration_s > 0 && (
                          <span className="text-[10px] text-[#64748b]">{record.duration_s.toFixed(1)}s</span>
                        )}
                        <span className="text-[10px]" style={{ color: STATUS_COLOR[status] ?? STATUS_COLOR.pending }}>
                          {STATUS_LABEL[status] ?? status}
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}
