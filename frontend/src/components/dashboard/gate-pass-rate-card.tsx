"use client";

import { Loader2, RefreshCw, ShieldCheck } from "lucide-react";

// 「门禁通过率」指标卡。
//
// 口径：passed 的硬门数 / 硬门总数。advisory 门（当前仅 G4 claude-review）不计入
// 分子与分母，分母由 gates[].advisory 动态计算 —— 禁止硬编码 25/24，否则后端
// GATES 增删门禁后此处会静默错口径。本指标是**全局**口径：不按项目、不按时间窗口。
//
// 数据源：GET /api/v1/dashboard/swe-status 的 gates[]。后端
// _load_gates_summary 读 <OSH_HOME>/.osh/sessions/*/gate-summary.json 后取
// sorted()[-1]，而 session 目录名是随机 hex、**不是时间序**，所以这里只能称
// 「最近可读的运行快照」，不能说「最近一次运行」。卡片复用页面已加载的
// swe-status 数据，不新增请求，也不改后端排序。
//
// 已知限制：
//   1. _load_gates_summary 直接读 <OSH_HOME>/.osh/sessions，未按 org 过滤 ——
//      本指标当前未做租户隔离，口径是「全局最近可读的运行快照」。
//   2. 同上，该接口未遵循 OSH_SESSIONS_DIR 覆盖；运维改数据目录后 gates 会为空，
//      卡片按空态处理，不会伪造成 0% 或 100%。
//   3. gates 缺失是正常状态：swe-status 命中 audit-manifest 的 swe_status 分支时
//      曾不带 gates；该分支已补 gates/sys_status（只加字段），但历史数据或读取
//      失败仍可能为空，必须走空态。
//   4. 同屏「门禁状态 (Gates)」徽标渲染的是全部 25 门（含 G4），本卡片分母是 24
//      硬门，两者数量天然不同；用「不含咨询性门禁 G4」明示差异（本轮产品折中，
//      不改 SysLayerSection）。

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
  /** advisory 门编号，如 ["G4"] */
  advisoryGates: string[];
  /** gates 是否为非空数组 */
  hasData: boolean;
}

/** 状态归一：去空白 + 小写，并兼容 not_run / not-run 两种写法 */
function normalizeStatus(status?: string): string {
  return (status ?? "").trim().toLowerCase().replace(/_/g, "-");
}

/** 是否咨询性门禁（advisory 门不参与分子/分母计算；字段缺失视为硬门） */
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

      {/* 四态优先级：loading > error > 有硬门(数值) > 空态 */}
      {loading ? (
        <div
          className="flex items-center gap-1.5 text-xs text-[#94a3b8] mt-2"
          data-testid="gate-pass-rate-loading"
          role="status"
          aria-live="polite"
        >
          <Loader2 className="w-3.5 h-3.5 animate-spin" />
          加载门禁数据...
        </div>
      ) : error ? (
        <div data-testid="gate-pass-rate-error" role="status" aria-live="polite">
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
            role="status"
            aria-live="polite"
            aria-label={`全局门禁通过率 ${(rate.percent as number).toFixed(1)}%，硬门禁通过 ${
              rate.passed
            } / ${rate.total}`}
          >
            {(rate.percent as number).toFixed(1)}%
          </div>
          <div className="text-[10px] text-[#64748b] mt-0.5" data-testid="gate-pass-rate-scope">
            全局 · 最近可读的运行快照 · 硬门禁 {rate.total} 门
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
                ? `${rate.advisoryGates.join("、")} 为咨询性门禁，不计入本卡片的分子与分母；同屏「门禁状态 (Gates)」徽标含全部 ${
                    rate.total + rate.advisoryGates.length
                  } 门（含 ${rate.advisoryGates.join("、")}），两处数量不同属预期`
                : "本次快照无咨询性门禁；同屏「门禁状态 (Gates)」徽标与本卡片口径一致"
            }
          >
            {rate.advisoryGates.length > 0
              ? `不含咨询性门禁 ${rate.advisoryGates.join("、")}`
              : "无咨询性门禁"}
          </div>
        </>
      ) : (
        <div data-testid="gate-pass-rate-empty" role="status" aria-live="polite">
          <div className="text-xl font-black mt-1 text-[#64748b]">—</div>
          <div className="text-[10px] text-[#64748b] mt-0.5">
            {rate.hasData
              ? "仅咨询性门禁，无硬门可统计"
              : "暂无门禁证据（未运行流水线或接口未返回门禁数据）"}
          </div>
          <details className="mt-1">
            <summary className="cursor-pointer text-[10px] text-[#1677ff]">说明</summary>
            <p className="text-[10px] text-[#64748b] mt-1 leading-relaxed">
              门禁数据来自全局最近可读的 gate-summary.json 快照；未运行流水线、快照读取失败
              或接口未返回 gates 字段时都会显示为空。口径为全局，不按项目、不按时间窗口；
              咨询性门禁（G4）不计入分子与分母。
            </p>
          </details>
        </div>
      )}
    </div>
  );
}
