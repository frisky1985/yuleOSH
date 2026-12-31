"use client";

import { Loader2, RefreshCw, ShieldCheck } from "lucide-react";

// 「门禁通过率」指标卡。
//
// 口径：passed 的硬门数 / 硬门总数。advisory 门（当前仅 G4 claude-review）不计入
// 分子与分母，分母由 gates[].advisory 动态计算 —— 禁止硬编码 25/24，否则后端
// GATES 增删门禁后此处会静默错口径。
//
// 数据源：GET /api/v1/dashboard/swe-status 的 gates[]（_load_gates_summary 读
// <OSH_HOME>/.osh/sessions/*/gate-summary.json 的最后一份），即「最近一次 pipeline
// run 的全局快照」。卡片复用页面已加载的 swe-status 数据，不新增请求。
//
// 已知限制（与验收要点第 13/14 条一致）：
//   1. _load_gates_summary 直接读 <OSH_HOME>/.osh/sessions，未按 org 过滤 ——
//      本指标当前未做租户隔离，口径是「全局最近一次运行」而非「当前组织」。
//   2. 同上，该接口未遵循 OSH_SESSIONS_DIR 覆盖；运维改数据目录后 gates 会为空，
//      卡片按空态处理，不会伪造成 0% 或 100%。
//   3. swe-status 命中 audit-manifest 的 swe_status 分支时会不带 gates 字段，
//      缺少 gates 是正常状态，必须走空态。

/** gates[] 单项（swe-status 实际返回的最小字段集） */
export interface GateLike {
  gate?: string;
  name?: string;
  status?: string;
  advisory?: boolean;
}

export interface GatePassRate {
  /** 硬门总数（已剔除 advisory） */
  total: number;
  /** 通过的硬门数 */
  passed: number;
  /** 通过率百分比，保留 1 位小数；null = 无分母（不得兜底成 0 或 100） */
  percent: number | null;
  /** 硬门中未运行（not-run）的数量 */
  notRun: number;
  /** 硬门中证据过期（stale）的数量 */
  stale: number;
  /** advisory 门总数 */
  advisoryCount: number;
  /** advisory 门编号，如 ["G4"] */
  advisoryGates: string[];
  /** gates 是否为非空数组 */
  hasData: boolean;
}

/** 状态归一：去空白 + 小写，并兼容 not_run / not-run 两种写法 */
function normalizeStatus(status?: string): string {
  return (status ?? "").trim().toLowerCase().replace(/_/g, "-");
}

/** 是否咨询性门禁（advisory 门不参与分子/分母计算） */
export function isAdvisoryGate(gate: GateLike): boolean {
  return gate?.advisory === true;
}

/**
 * 聚合成「门禁通过率」。
 *
 * 分子只认 status === "passed"；skipped / stale / not-run / retry / warning /
 * failed 一律计为未通过（与 gates.py 的 fail-closed 语义一致）。
 */
export function computeGatePassRate(gates?: GateLike[] | null): GatePassRate {
  const list = Array.isArray(gates) ? gates : [];
  const hardGates: GateLike[] = [];
  const advisoryGates: string[] = [];

  for (const gate of list) {
    if (!gate) continue;
    if (isAdvisoryGate(gate)) {
      advisoryGates.push(gate.gate ?? gate.name ?? "?");
      continue;
    }
    hardGates.push(gate);
  }

  const passed = hardGates.filter((g) => normalizeStatus(g.status) === "passed").length;
  const notRun = hardGates.filter((g) => normalizeStatus(g.status) === "not-run").length;
  const stale = hardGates.filter((g) => normalizeStatus(g.status) === "stale").length;
  const total = hardGates.length;

  return {
    total,
    passed,
    // 分母为 0 时返回 null，避免 NaN / Infinity 被渲染成 0% 或 100%
    percent: total === 0 ? null : Math.round((passed / total) * 1000) / 10,
    notRun,
    stale,
    advisoryCount: advisoryGates.length,
    advisoryGates,
    hasData: list.length > 0,
  };
}

/** 颜色阈值沿用 dashboard/page.tsx 的 complianceScoreColor（≥80 绿 / ≥60 黄 / <60 红） */
function gateRateColor(percent: number): string {
  if (percent >= 80) return "#10b981";
  if (percent >= 60) return "#faad14";
  return "#ff4d4f";
}

export function GatePassRateCard({
  gates,
  loading = false,
  error = null,
  onRetry,
}: {
  gates?: GateLike[] | null;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
}) {
  const rate = computeGatePassRate(gates);
  const hasPercent = rate.hasData && rate.percent !== null;

  return (
    <div
      className="rounded-xl border border-[#1e293b] bg-[#0a0e17] p-3"
      data-testid="gate-pass-rate-card"
    >
      <div className="text-[10px] text-[#64748b] flex items-center gap-1">
        <ShieldCheck className="w-3 h-3" /> 门禁通过率
      </div>

      {loading ? (
        <div
          className="flex items-center gap-1.5 text-xs text-[#94a3b8] mt-2"
          data-testid="gate-pass-rate-loading"
        >
          <Loader2 className="w-3.5 h-3.5 animate-spin" />
          加载门禁数据...
        </div>
      ) : error ? (
        <div data-testid="gate-pass-rate-error">
          <div className="text-xs text-[#ff4d4f] mt-2">门禁数据加载失败</div>
          <div className="text-[10px] text-[#64748b] mt-0.5 line-clamp-2" title={error}>
            {error}
          </div>
          <button
            type="button"
            onClick={onRetry}
            data-testid="gate-pass-rate-retry"
            className="mt-2 flex items-center gap-1 text-[10px] text-[#1677ff] hover:bg-[#1677ff]/5 rounded px-1.5 py-0.5 transition-colors"
          >
            <RefreshCw className="w-3 h-3" />
            重试
          </button>
        </div>
      ) : hasPercent ? (
        <>
          <div
            className="text-xl font-black mt-1"
            style={{ color: gateRateColor(rate.percent as number) }}
            data-testid="gate-pass-rate-value"
          >
            {(rate.percent as number).toFixed(1)}%
          </div>
          <div className="text-[10px] text-[#64748b] mt-0.5" data-testid="gate-pass-rate-scope">
            最近一次运行 · 硬门禁 {rate.total} 门
          </div>
          <div className="text-[11px] text-[#94a3b8] mt-1" data-testid="gate-pass-rate-detail">
            通过 {rate.passed} / {rate.total}
          </div>
          <div className="text-[10px] text-[#64748b] mt-0.5" data-testid="gate-pass-rate-sub">
            未运行 {rate.notRun} · 证据过期 {rate.stale}
          </div>
          <div
            className="text-[10px] text-[#64748b] mt-0.5"
            data-testid="gate-pass-rate-advisory"
            title={
              rate.advisoryGates.length > 0
                ? `${rate.advisoryGates.join("、")} 为咨询性门禁，不计入分子与分母`
                : "本次运行无咨询性门禁"
            }
          >
            {rate.advisoryGates.length > 0
              ? `不含咨询性门禁 ${rate.advisoryGates.join("、")}`
              : "无咨询性门禁"}
          </div>
        </>
      ) : (
        <div data-testid="gate-pass-rate-empty">
          <div className="text-xl font-black mt-1 text-[#64748b]">—</div>
          <div className="text-[10px] text-[#64748b] mt-0.5">
            暂无门禁证据（未运行流水线或接口未返回门禁数据）
          </div>
          <details className="mt-1">
            <summary className="cursor-pointer text-[10px] text-[#1677ff]">
              说明
            </summary>
            <p className="text-[10px] text-[#64748b] mt-1 leading-relaxed">
              门禁数据来自最近一次 pipeline 运行的 gate-summary.json；未运行流水线、
              或 swe-status 命中 audit-manifest 分支时接口不带 gates 字段，都会显示为空。
            </p>
          </details>
        </div>
      )}
    </div>
  );
}
