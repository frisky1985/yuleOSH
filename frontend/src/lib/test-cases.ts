/**
 * 逐用例下钻的行构建逻辑。
 *
 * 后端 /api/v1/tests 在 run 上返回 `case_details`（结构化逐用例明细）；
 * 旧数据可能只有 `cases`（纯名字）。这里统一成表格行：
 *  - 有独立状态时用它，否则显式标记 `inherited=true`（沿用 run 状态），
 *    避免把「整次 run 失败」伪装成「每个用例都失败」。
 */

export const TEST_LAYERS = ["unit", "integration", "qualification"] as const;
export type TestLayerKey = (typeof TEST_LAYERS)[number];

/** 校验 URL ?layer= 参数；非法或缺失返回 null（保持默认 tab）。 */
export function parseLayerParam(param: string | null | undefined): TestLayerKey | null {
  return (TEST_LAYERS as readonly string[]).includes(param ?? "")
    ? (param as TestLayerKey)
    : null;
}

export interface CaseDetail {
  name: string;
  status?: string;
  duration?: number;
  message?: string;
  stacktrace?: string;
  source?: string;
  covered?: boolean;
}

export interface CaseRunInput {
  run_id: string;
  layer: string;
  status: string;
  cases?: string[];
  case_details?: CaseDetail[];
}

export interface CaseRow {
  /** 渲染 key：run + 层级 + 用例名 + 序号，保证跨 run 不冲突。 */
  key: string;
  name: string;
  /** 展示用状态：优先逐用例状态，缺失时回退 run 状态。 */
  status: string;
  /** true 表示 status 来自 run，而非用例自身。 */
  inherited: boolean;
  duration?: number;
  message?: string;
  stacktrace?: string;
  source?: string;
  covered?: boolean;
  runId: string;
  runStatus: string;
  layer: string;
}

export function buildCaseRows(runs: CaseRunInput[]): CaseRow[] {
  const rows: CaseRow[] = [];
  for (const run of runs) {
    const details: CaseDetail[] =
      run.case_details && run.case_details.length > 0
        ? run.case_details
        : (run.cases ?? []).map((name) => ({ name }));
    details.forEach((detail, index) => {
      rows.push({
        key: `${run.run_id}::${run.layer}::${detail.name}::${index}`,
        name: detail.name,
        status: detail.status ?? run.status,
        inherited: !detail.status,
        duration: detail.duration,
        message: detail.message,
        stacktrace: detail.stacktrace,
        source: detail.source,
        covered: detail.covered,
        runId: run.run_id,
        runStatus: run.status,
        layer: run.layer,
      });
    });
  }
  return rows;
}
