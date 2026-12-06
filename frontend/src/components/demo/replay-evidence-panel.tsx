"use client";

import type { ReplayManifest, ReplayGroup } from "@/lib/demo-replay";
import { getReplayArtifactUrl } from "@/lib/demo-replay";

interface Props {
  manifest: ReplayManifest;
  group: ReplayGroup;
}

const GATE_STATUS_LABEL: Record<string, string> = {
  passed: "通过",
  failed: "未通过",
  skipped: "跳过",
  "not-run": "未运行",
};

function gateStatusColor(status: unknown): string {
  switch (status) {
    case "passed":
      return "text-green-400";
    case "failed":
      return "text-red-400";
    case "skipped":
      return "text-amber-400";
    case "not-run":
      return "text-gray-500";
    default:
      return "text-gray-400";
  }
}

/**
 * 阶段证据面板：展示所选阶段的步骤及其产物链接，以及本次 run 的门禁汇总、
 * 源 spec 与证据包下载入口。所有数据来自真实 manifest，不伪造。
 */
export function ReplayEvidencePanel({ manifest, group }: Props) {
  const gates = manifest.gates;
  const gateEntries =
    gates && typeof gates === "object" && gates.gates && typeof gates.gates === "object"
      ? Object.entries(gates.gates as Record<string, { status?: string }>)
      : [];

  return (
    <section
      aria-label={`${group.label} 证据`}
      className="rounded-2xl border border-gray-700/50 bg-gray-900/60 p-5"
    >
      <h3 className="text-lg font-semibold mb-1 text-blue-300">{group.label}</h3>
      <p className="text-xs text-gray-500 mb-4">{group.steps.length} 个步骤 · 真实产物链接</p>

      <ul className="space-y-3">
        {group.steps.map((step) => {
          const arts = step.artifact_ids
            .map((id) => manifest.artifacts[id])
            .filter(Boolean);
          return (
            <li key={step.key} className="border-l-2 border-gray-700 pl-3">
              <div className="flex items-center gap-2 text-sm">
                <span className="text-gray-500">#{step.index}</span>
                <span className="font-medium text-gray-200">{step.name}</span>
                <span className="text-xs text-gray-500">({step.agent})</span>
              </div>
              {step.errors.length > 0 && (
                <ul className="mt-1 text-xs text-red-400 list-disc pl-4">
                  {step.errors.map((e, i) => (
                    <li key={i}>{e}</li>
                  ))}
                </ul>
              )}
              {arts.length > 0 ? (
                <div className="mt-1 flex flex-wrap gap-2">
                  {arts.map((a) => (
                    <a
                      key={a.url}
                      href={getReplayArtifactUrl(a.url)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-xs text-blue-400 hover:underline"
                    >
                      📄 {a.url.split("/").pop()}
                    </a>
                  ))}
                </div>
              ) : (
                <div className="mt-1 text-xs text-gray-600">（无预览产物）</div>
              )}
            </li>
          );
        })}
      </ul>

      <div className="mt-5 pt-4 border-t border-gray-700/50">
        <h4 className="text-sm font-semibold text-gray-300 mb-2">门禁汇总（真实）</h4>
        {gateEntries.length > 0 ? (
          <ul className="grid grid-cols-2 sm:grid-cols-3 gap-x-4 gap-y-1 text-xs">
            {gateEntries.map(([g, v]) => (
              <li key={g} className="flex justify-between">
                <span className="text-gray-400">{g}</span>
                <span className={gateStatusColor(v?.status)}>
                  {GATE_STATUS_LABEL[v?.status ?? ""] ?? String(v?.status ?? "—")}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-xs text-gray-500">无门禁明细</p>
        )}
      </div>

      <div className="mt-4 flex flex-wrap gap-3 text-xs">
        <a
          href={getReplayArtifactUrl(manifest.source_spec.url)}
          target="_blank"
          rel="noopener noreferrer"
          className="text-blue-400 hover:underline"
        >
          📄 源 Spec
        </a>
        <a
          href={getReplayArtifactUrl(manifest.evidence_pack.url)}
          className="text-blue-400 hover:underline"
        >
          📦 证据包 ZIP (sha256: {manifest.evidence_pack.sha256.slice(0, 12)}…)
        </a>
      </div>
    </section>
  );
}
