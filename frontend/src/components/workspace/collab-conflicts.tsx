"use client";

// CollabConflicts — 评审结论冲突 + 人工裁决（ADR-003 P2）。
//
// 冲突由后端按「同一 run 内 review 步骤 pass/fail 并存」确定性生成；这里只负责
// 展示 claims 与提交裁决。未裁决的冲突会阻断基线签批（后端 gate）。
import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Loader2 } from "lucide-react";

import { apiFetch } from "@/lib/api-fetch";

export interface ConflictClaim {
  agent: string | null;
  step_id: string;
  verdict: string;
  artifact: string | null;
}

export interface ConflictResolution {
  by: string;
  decision: string;
  rationale: string;
  ts: string;
}

export interface ConflictRecord {
  id: number;
  status: string;
  text: string;
  artifact_ref: string | null;
  claims: ConflictClaim[];
  resolution: ConflictResolution | null;
}

export interface CollabConflictsProps {
  workspaceId: number | null;
  projectId: string;
}

function friendlyError(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err);
  if (raw === "demo_readonly") return "演示租户为只读，不能裁决冲突";
  if (raw === "rationale_required") return "裁决必须填写理由";
  if (raw === "conflict_already_resolved") return "该冲突已被裁决";
  return raw;
}

export function CollabConflicts({ workspaceId, projectId }: CollabConflictsProps) {
  const [conflicts, setConflicts] = useState<ConflictRecord[]>([]);
  const [reasons, setReasons] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (workspaceId == null) {
      setConflicts([]);
      return;
    }
    try {
      const qs = new URLSearchParams({ project_id: projectId });
      const data = await apiFetch<{ conflicts: ConflictRecord[] }>(
        `/api/v1/workspaces/${workspaceId}/conflicts?${qs.toString()}`,
      );
      setConflicts(data.conflicts ?? []);
      setError(null);
    } catch (err) {
      setError(friendlyError(err));
    }
  }, [workspaceId, projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const resolve = async (id: number, decision: "accept_pass" | "accept_fail") => {
    if (workspaceId == null || busy != null) return;
    setBusy(id);
    setError(null);
    try {
      await apiFetch(`/api/v1/workspaces/${workspaceId}/conflicts/${id}/resolve`, {
        method: "POST",
        body: JSON.stringify({ decision, rationale: (reasons[id] ?? "").trim() }),
      });
      await load();
    } catch (err) {
      setError(friendlyError(err));
    } finally {
      setBusy(null);
    }
  };

  if (workspaceId == null || (conflicts.length === 0 && !error)) return null;

  return (
    <div className="flex flex-col gap-2 rounded-lg border border-[#f59e0b]/40 bg-[#f59e0b]/5 p-4" data-testid="collab-conflicts">
      <div className="flex items-center gap-2">
        <AlertTriangle className="h-4 w-4 text-[#f59e0b]" />
        <h3 className="text-sm font-semibold text-[#fde68a]">评审结论冲突</h3>
        <span className="text-[11px] text-[#a16207]">未裁决前无法签批</span>
      </div>

      {error && <div className="text-xs text-[#fca5a5]" data-testid="conflict-error">{error}</div>}

      {conflicts.map((c) => {
        const open = c.status === "open";
        return (
          <div
            key={c.id}
            data-testid="conflict-item"
            data-status={c.status}
            className={`rounded-md border px-3 py-2 text-xs ${
              open ? "border-[#f59e0b]/40 bg-[#0a0e17]/70" : "border-[#1e293b] bg-[#0a0e17]/60"
            }`}
          >
            <div className="flex items-start gap-2">
              {open ? (
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#f59e0b]" />
              ) : (
                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#10b981]" />
              )}
              <div className="flex-1">
                <div className="text-[#e2e8f0]">{c.text}</div>
                <ul className="mt-1 space-y-0.5 text-[11px] text-[#94a3b8]">
                  {c.claims.map((claim) => (
                    <li key={`${claim.step_id}-${claim.verdict}`} data-verdict={claim.verdict}>
                      {claim.agent}「{claim.step_id}」{claim.verdict === "pass" ? "通过" : "失败"}
                      {claim.artifact ? ` · ${claim.artifact}` : ""}
                    </li>
                  ))}
                </ul>
                {c.resolution ? (
                  <div className="mt-1 text-[11px] text-[#34d399]" data-testid="conflict-resolution">
                    已裁决：{c.resolution.decision} · {c.resolution.by} · {c.resolution.rationale}
                  </div>
                ) : (
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    <input
                      data-testid={`conflict-rationale-${c.id}`}
                      value={reasons[c.id] ?? ""}
                      onChange={(e) =>
                        setReasons((prev) => ({ ...prev, [c.id]: e.target.value }))
                      }
                      placeholder="裁决理由（必填，写入审计）"
                      className="min-w-[220px] flex-1 rounded border border-[#1e293b] bg-[#111827] px-2 py-1 text-[11px] text-[#e2e8f0]"
                    />
                    <button
                      type="button"
                      data-testid={`conflict-accept-pass-${c.id}`}
                      disabled={busy === c.id || !(reasons[c.id] ?? "").trim()}
                      onClick={() => void resolve(c.id, "accept_pass")}
                      className="rounded bg-[#10b981] px-2 py-1 text-[11px] font-medium text-white disabled:opacity-40"
                    >
                      {busy === c.id ? <Loader2 className="h-3 w-3 animate-spin" /> : "以「通过」为准"}
                    </button>
                    <button
                      type="button"
                      data-testid={`conflict-accept-fail-${c.id}`}
                      disabled={busy === c.id || !(reasons[c.id] ?? "").trim()}
                      onClick={() => void resolve(c.id, "accept_fail")}
                      className="rounded bg-[#ef4444] px-2 py-1 text-[11px] font-medium text-white disabled:opacity-40"
                    >
                      以「失败」为准
                    </button>
                  </div>
                )}
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
}
