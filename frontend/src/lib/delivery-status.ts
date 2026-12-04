export interface DeliveryGate {
  gate: string;
  name: string;
  status: string;
  advisory?: boolean;
}

export interface DeliverySummary {
  state: "unknown" | "blocked" | "stale" | "incomplete" | "ready";
  label: string;
  counts: {
    total: number;
    failed: number;
    stale: number;
    incomplete: number;
    passed: number;
    advisorySkipped: number;
  };
}

/** 将最近一次 Gate 证据汇总成交付状态；没有记录绝不视为通过。 */
export function summarizeDeliveryGates(gates: DeliveryGate[]): DeliverySummary {
  const counts = {
    total: gates.length,
    failed: 0,
    stale: 0,
    incomplete: 0,
    passed: 0,
    advisorySkipped: 0,
  };

  for (const gate of gates) {
    const status = gate.status.toLowerCase();
    if (status === "failed") counts.failed += 1;
    else if (status === "stale") counts.stale += 1;
    else if (status === "passed") counts.passed += 1;
    else if (status === "skipped" && gate.advisory) counts.advisorySkipped += 1;
    else counts.incomplete += 1;
  }

  const state = counts.total === 0 ? "unknown"
    : counts.failed > 0 ? "blocked"
      : counts.stale > 0 ? "stale"
        : counts.incomplete > 0 ? "incomplete" : "ready";
  const labels: Record<DeliverySummary["state"], string> = {
    unknown: "未验证",
    blocked: "存在阻塞",
    stale: "证据已过期",
    incomplete: "未完整验证",
    ready: "门禁已通过",
  };
  return { state, label: labels[state], counts };
}
