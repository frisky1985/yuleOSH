"use client";

import { useMemo, useState } from "react";

import {
  getReplayArtifactUrl,
  groupReplaySteps,
  type ReplayGate,
  type ReplayManifest,
} from "@/lib/demo-replay";

interface Props {
  manifest: ReplayManifest;
  base: string;
}

const GATE_TONE: Record<string, string> = {
  passed: "text-emerald-400",
  failed: "text-red-400",
  skipped: "text-amber-400",
  "not-run": "text-slate-400",
  stale: "text-amber-400",
};

const GATE_LABEL: Record<string, string> = {
  passed: "通过",
  failed: "未通过",
  skipped: "跳过",
  "not-run": "未运行",
  stale: "过期",
};

function gateTone(status: string): string {
  return GATE_TONE[status] ?? "text-slate-400";
}

function gateLabel(gate: ReplayGate): string {
  return GATE_LABEL[gate.status] ?? gate.status;
}

/**
 * Stage-by-stage evidence: real artifact links, the run's gate summary, the
 * source spec and the downloadable evidence pack.  Every link resolves through
 * the deployment base path so `/` and `/yuleOSH/` both work.
 */
export function ReplayEvidencePanel({ manifest, base }: Props) {
  const stages = useMemo(() => groupReplaySteps(manifest.steps), [manifest.steps]);
  const withArtifacts = useMemo(
    () => stages.filter((stage) => stage.steps.some((step) => step.artifact_ids.length > 0)),
    [stages],
  );
  const [activeStage, setActiveStage] = useState<string>(withArtifacts[0]?.id ?? stages[0]?.id ?? "");

  const stage = stages.find((s) => s.id === activeStage) ?? withArtifacts[0] ?? stages[0];
  const gates = manifest.gates?.gates ?? [];

  return (
    <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5" aria-label="阶段证据">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg font-semibold text-slate-100">阶段证据（真实产物）</h2>
        <span className="text-xs text-slate-500">门禁与产物均来自本次运行，未做美化</span>
      </div>

      <div className="mb-4 flex flex-wrap gap-2" role="tablist" aria-label="阶段">
        {stages.map((s) => {
          const isActive = s.id === stage?.id;
          const artifactCount = s.steps.reduce((n, step) => n + step.artifact_ids.length, 0);
          return (
            <button
              key={s.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              onClick={() => setActiveStage(s.id)}
              className={`rounded-full border px-3 py-1 text-xs transition ${
                isActive
                  ? "border-blue-500 bg-blue-500/15 text-blue-300"
                  : "border-slate-700 text-slate-400 hover:border-slate-500 hover:text-slate-200"
              }`}
            >
              {s.label}
              {artifactCount > 0 && <span className="ml-1 text-slate-500">{artifactCount}</span>}
            </button>
          );
        })}
      </div>

      {stage && (
        <ul className="mb-6 space-y-2">
          {stage.steps.map((step) => (
            <li key={step.key} className="rounded-lg border border-slate-800 bg-slate-950/50 px-3 py-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-slate-500">#{step.index}</span>
                <span className="text-sm text-slate-200">{step.name}</span>
                <span className="text-xs text-slate-500">({step.agent})</span>
              </div>
              {step.artifact_ids.length > 0 ? (
                <div className="mt-1 flex flex-wrap gap-3">
                  {step.artifact_ids.map((id) => {
                    const artifact = manifest.artifacts[id];
                    if (!artifact) return null;
                    const name = artifact.url.split("/").pop() ?? id;
                    return (
                      <a
                        key={id}
                        href={getReplayArtifactUrl(artifact.url, base)}
                        target="_blank"
                        rel="noreferrer"
                        className="text-xs text-blue-400 underline decoration-blue-500/40 hover:text-blue-300"
                      >
                        📄 {name}
                      </a>
                    );
                  })}
                </div>
              ) : (
                <p className="mt-1 text-xs text-slate-600">该阶段未登记可预览产物</p>
              )}
            </li>
          ))}
        </ul>
      )}

      <div className="mb-6">
        <h3 className="mb-2 text-sm font-medium text-slate-300">门禁汇总（真实）</h3>
        {gates.length === 0 ? (
          <p className="text-xs text-slate-500">本次运行未生成 gate-summary.json</p>
        ) : (
          <ul className="grid grid-cols-2 gap-1.5 sm:grid-cols-3 lg:grid-cols-4">
            {gates.map((gate) => (
              <li
                key={gate.gate}
                className="flex items-center justify-between rounded border border-slate-800 bg-slate-950/50 px-2 py-1"
                title={gate.name ?? gate.gate}
              >
                <span className="text-xs text-slate-400">{gate.gate}</span>
                <span className={`text-xs ${gateTone(gate.status)}`}>{gateLabel(gate)}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="flex flex-wrap gap-4 border-t border-slate-800 pt-4">
        {manifest.source_spec && (
          <a
            href={getReplayArtifactUrl(manifest.source_spec.url, base)}
            target="_blank"
            rel="noreferrer"
            className="text-xs text-blue-400 hover:text-blue-300"
          >
            📄 源 Spec（sha256: {manifest.source_spec.sha256.slice(0, 12)}…）
          </a>
        )}
        {manifest.evidence_pack && (
          <a
            href={getReplayArtifactUrl(manifest.evidence_pack.url, base)}
            download
            className="text-xs text-blue-400 hover:text-blue-300"
          >
            📦 证据包 ZIP（sha256: {manifest.evidence_pack.sha256.slice(0, 12)}…）
          </a>
        )}
      </div>
    </section>
  );
}
