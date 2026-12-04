import Link from "next/link";
import { AlertCircle, ArrowRight, ShieldCheck } from "lucide-react";

import { summarizeDeliveryGates, type DeliveryGate } from "@/lib/delivery-status";

const STATE_STYLE = {
  unknown: "border-[#334155] bg-[#111827] text-[#94a3b8]",
  blocked: "border-[#ef4444]/40 bg-[#ef4444]/5 text-[#ef4444]",
  stale: "border-[#f59e0b]/40 bg-[#f59e0b]/5 text-[#f59e0b]",
  incomplete: "border-[#f59e0b]/30 bg-[#f59e0b]/5 text-[#f59e0b]",
  ready: "border-[#10b981]/40 bg-[#10b981]/5 text-[#10b981]",
} as const;

export function DeliveryStatusCard({ projectName, gates = [] }: {
  projectName?: string;
  gates?: DeliveryGate[];
}) {
  const summary = summarizeDeliveryGates(gates);
  const { counts } = summary;

  return (
    <section
      aria-label="交付与审核准备"
      className={`mb-6 rounded-xl border p-4 sm:p-5 ${STATE_STYLE[summary.state]}`}
    >
      <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            {summary.state === "ready"
              ? <ShieldCheck className="h-5 w-5" />
              : <AlertCircle className="h-5 w-5" />}
            <h2 className="text-sm font-bold text-[#e2e8f0]">交付与审核准备</h2>
            <span className="rounded-full border border-current px-2 py-0.5 text-xs font-semibold">
              {summary.label}
            </span>
          </div>
          <p className="mt-2 text-xs text-[#94a3b8]">
            项目：{projectName || "未选择"} · 依据最近一次 Gate 证据
          </p>
          {summary.state === "unknown" ? (
            <p className="mt-2 text-sm">尚无 Gate 记录。运行流水线后，此处才显示交付结论。</p>
          ) : (
            <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs">
              <span>{counts.failed} 失败</span>
              <span>{counts.stale} 过期</span>
              <span>{counts.incomplete} 未完整</span>
              <span>{counts.passed} 通过</span>
              {counts.advisorySkipped > 0 && <span>{counts.advisorySkipped} 建议项跳过</span>}
            </div>
          )}
          <p className="mt-2 text-[11px] text-[#64748b]">
            Gate 通过仅表示当前内部检查通过，不等同 ASPICE 正式评估。
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap gap-2">
          <Link
            href="/dashboard/pipeline"
            className="inline-flex items-center gap-1.5 rounded-md bg-[#722ed1] px-3 py-2 text-xs font-medium text-white hover:bg-[#854ec6]"
          >
            {summary.state === "ready" ? "查看运行详情" : "处理阻塞项"}
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
          <Link
            href="/dashboard/evidence"
            className="inline-flex items-center rounded-md border border-[#334155] px-3 py-2 text-xs font-medium text-[#e2e8f0] hover:border-[#722ed1]"
          >
            查看证据链
          </Link>
        </div>
      </div>
    </section>
  );
}
