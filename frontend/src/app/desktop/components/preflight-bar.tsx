"use client";

import { AlertTriangle } from "lucide-react";

export interface PreflightCheck {
  key: string;
  label: string;
  status: string;
  detail: string;
  hint: string;
}

export interface PreflightState {
  ready: boolean;
  checks: PreflightCheck[];
}

export function PreflightBar({
  preflight,
  pendingRun,
  onCancel,
  onContinue,
}: {
  preflight: PreflightState;
  pendingRun: string | null;
  onCancel: () => void;
  onContinue: (resumeFrom: string | null) => void;
}) {
  return (
    <div
      data-testid="pipeline-preflight"
      className="shrink-0 border-b border-[#7f1d1d] bg-[#1f1214] px-4 py-2"
    >
      <div className="flex items-center gap-2 text-xs text-[#fca5a5]">
        <AlertTriangle className="h-3.5 w-3.5" />
        运行前检查未通过
        <button
          type="button"
          onClick={onCancel}
          className="ml-auto rounded border border-[#334155] px-2 py-0.5 text-[11px] text-[#94a3b8] hover:text-white"
        >
          取消
        </button>
        <button
          type="button"
          data-testid="preflight-continue"
          onClick={() => onContinue(pendingRun)}
          className="rounded border border-[#7f1d1d] px-2 py-0.5 text-[11px] text-[#f87171] hover:bg-[#7f1d1d]/30"
        >
          仍然运行
        </button>
      </div>
      <ul className="mt-1 space-y-0.5 text-[11px]">
        {preflight.checks.map((c) => (
          <li
            key={c.key}
            className={
              c.status === "fail"
                ? "text-[#f87171]"
                : c.status === "warn"
                  ? "text-[#fbbf24]"
                  : "text-[#64748b]"
            }
          >
            {c.label}：{c.detail}
            {c.hint ? ` — ${c.hint}` : ""}
          </li>
        ))}
      </ul>
    </div>
  );
}
