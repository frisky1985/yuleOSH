export const EXCEPTION_DEFINITIONS = [
  { key: "EVIDENCE_INTEGRITY", label: "证据完整性", hint: "记录、事件链或原始文件校验异常" },
  { key: "STALE", label: "证据失效", hint: "关联定义变化，原批准已失效" },
  { key: "TEST_FAILED", label: "测试异常", hint: "真实执行非 PASS、超时或执行错误" },
  { key: "CHECK_FAILED", label: "机器校验发现", hint: "逐条处理发现；机器结果不是批准" },
  { key: "REJECTED", label: "人工退回", hint: "等待修订并重新送审" },
  { key: "TRACE_DRIFT", label: "追溯漂移", hint: "链接端点 revision 或 SHA 已变化" },
  { key: "MISSING_TRACE", label: "追溯缺失", hint: "工程对象没有版本化追溯链接" },
  { key: "REVIEW_PENDING", label: "待人工评审", hint: "等待可归责的人作出决定" },
  { key: "AI_UNREVIEWED", label: "AI 候选未接管", hint: "机器生成内容尚未经人工接管" },
  { key: "BP_UNMAPPED", label: "BP 映射缺失", hint: "缺少 process_area/bp，无法进入证据视图" },
] as const;

export type ExceptionKey = (typeof EXCEPTION_DEFINITIONS)[number]["key"];

export interface ExceptionItem {
  objectId: string;
  title: string;
  status: string;
  kind: string;
  severity: string;
  message: string;
  revision?: number;
  raw: Record<string, unknown>;
}

export interface ExceptionGroup {
  key: string;
  label: string;
  hint: string;
  items: ExceptionItem[];
}

export interface RawLogPayload {
  encoding: string;
  data: string;
  sha256: string;
  size: number;
}

export const ASPICE_PROCESSES = [
  "SWE.1",
  "SWE.2",
  "SWE.3",
  "SWE.4",
  "SWE.5",
  "SWE.6",
  "SUP.8",
  "SUP.9",
  "SUP.10",
  "MAN.3",
] as const;

export interface AspiceGap {
  process: string;
  message: string;
  objectId: string;
}

export interface AspiceBp {
  id: string;
  title: string;
  evidenceCount: number;
  status: string;
  missing: boolean;
  gap: string;
}

export interface AspiceRow {
  process: string;
  coveragePct: number | null;
  evidenceCount: number;
  status: string;
  missing: boolean;
  bpCount: number;
  bpCovered: number;
  bps: AspiceBp[];
  // REQ-WP-186：不同过程域的证据模型不同，界面必须显式区分。
  evidenceModel: string;
  evidenceModelLabel: string;
  deferred: boolean;
}

export interface AspiceView {
  rows: AspiceRow[];
  gaps: AspiceGap[];
  certification: false;
  processAreaCount: number;
  bpTotal: number;
  bpWithEvidenceTotal: number;
}

function recordOf(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function textOf(value: unknown): string {
  return typeof value === "string" || typeof value === "number" ? String(value) : "";
}

function tokenOf(value: unknown): string {
  return textOf(value).trim().toUpperCase().replace(/[^A-Z0-9]+/g, "_");
}

const EXCEPTION_ALIASES: Record<string, ExceptionKey> = {
  EVIDENCE_INTEGRITY: "EVIDENCE_INTEGRITY",
  INTEGRITY: "EVIDENCE_INTEGRITY",
  STALE: "STALE",
  VERSION_STALE: "STALE",
  TEST_FAILED: "TEST_FAILED",
  TEST_FAILURE: "TEST_FAILED",
  TEST_RUN_FAILED: "TEST_FAILED",
  CHECK_FAILED: "CHECK_FAILED",
  MACHINE_CHECK_FAILED: "CHECK_FAILED",
  MACHINE_CHECK: "CHECK_FAILED",
  VALIDATION_FAILED: "CHECK_FAILED",
  REJECTED: "REJECTED",
  REVIEW_REJECTED: "REJECTED",
  TRACE_DRIFT: "TRACE_DRIFT",
  VERSION_DRIFT: "TRACE_DRIFT",
  DRIFT: "TRACE_DRIFT",
  MISSING_TRACE: "MISSING_TRACE",
  TRACE_MISSING: "MISSING_TRACE",
  TRACE_GAP: "MISSING_TRACE",
  REVIEW_PENDING: "REVIEW_PENDING",
  PENDING_REVIEW: "REVIEW_PENDING",
  READY_FOR_REVIEW: "REVIEW_PENDING",
  AI_UNREVIEWED: "AI_UNREVIEWED",
  BP_UNMAPPED: "BP_UNMAPPED",
};

function exceptionKey(value: unknown): string {
  const token = tokenOf(value);
  const aliased = EXCEPTION_ALIASES[token];
  if (aliased) return aliased;
  return token || "EVIDENCE_INTEGRITY";
}

function exceptionItem(value: unknown): ExceptionItem {
  const raw = recordOf(value);
  const nested = recordOf(raw.object ?? raw.workproduct);
  const revision = Number(raw.revision ?? raw.object_revision ?? nested.revision);
  return {
    objectId: textOf(
      raw.object_id ?? raw.workproduct_id ?? raw.objectId ?? raw.target_id ?? nested.id ?? raw.id,
    ),
    title: textOf(raw.title ?? raw.object_title ?? nested.title) || textOf(raw.object_id ?? raw.id),
    status: textOf(raw.status ?? raw.object_status ?? nested.status),
    kind: textOf(raw.kind ?? raw.object_type ?? raw.object_kind ?? nested.object_type ?? nested.kind),
    severity: textOf(raw.severity ?? raw.level),
    message: textOf(raw.message ?? raw.detail ?? raw.description ?? raw.reason),
    ...(Number.isFinite(revision) && revision > 0 ? { revision } : {}),
    raw,
  };
}

/** 将分组或扁平 queue 响应统一为稳定的十类异常视图。 */
export function normalizeExceptionQueue(payload: unknown): ExceptionGroup[] {
  const root = recordOf(payload);
  const source = root.queue ?? root.groups ?? root.exceptions ?? payload;
  const buckets = new Map<string, ExceptionItem[]>();
  const labels = new Map<string, string>();

  const add = (keyValue: unknown, items: unknown, label?: unknown) => {
    const key = exceptionKey(keyValue);
    if (!buckets.has(key)) buckets.set(key, []);
    if (textOf(label)) labels.set(key, textOf(label));
    const values = Array.isArray(items) ? items : [];
    buckets.get(key)?.push(...values.map(exceptionItem));
  };

  if (Array.isArray(source)) {
    for (const entry of source) {
      const raw = recordOf(entry);
      const items = raw.items ?? raw.objects ?? raw.workproducts ?? raw.entries;
      if (Array.isArray(items)) {
        add(raw.key ?? raw.kind ?? raw.type ?? raw.category, items, raw.label);
      } else {
        add(raw.exception_kind ?? raw.category ?? raw.queue ?? raw.kind ?? raw.type, [entry]);
      }
    }
  } else {
    for (const [key, value] of Object.entries(recordOf(source))) {
      const raw = recordOf(value);
      add(key, Array.isArray(value) ? value : raw.items ?? raw.objects ?? raw.entries, raw.label);
    }
  }

  const known = EXCEPTION_DEFINITIONS.map((definition) => ({
    ...definition,
    items: buckets.get(definition.key) ?? [],
  }));
  const knownKeys = new Set<string>(EXCEPTION_DEFINITIONS.map((definition) => definition.key));
  const unknown = Array.from(buckets.keys())
    .filter((key) => !knownKeys.has(key))
    .sort()
    .map((key) => ({
      key,
      label: labels.get(key) || key,
      hint: "其他待处理异常",
      items: buckets.get(key) ?? [],
    }));
  return [...known, ...unknown];
}

export interface WorkNotification {
  id: string;
  objectId: string;
  message: string;
  eventType: string;
  createdAt: string;
}

/** REQ-WP-213：只保留任务入口字段，不把通知解析成审批动作。 */
export function normalizeNotifications(payload: unknown): WorkNotification[] {
  const root = recordOf(payload);
  const values = root.notifications ?? root.items;
  if (!Array.isArray(values)) return [];
  return values.map((value, index) => {
    const raw = recordOf(value);
    return {
      id: textOf(raw.id ?? raw.event_id) || `notification-${index + 1}`,
      objectId: textOf(raw.object_id ?? raw.objectId),
      message: textOf(raw.message),
      eventType: textOf(raw.event_type ?? raw.eventType),
      createdAt: textOf(raw.created_at ?? raw.createdAt),
    };
  });
}

export interface ImpactExclusion {
  targetId: string;
  reason: string;
  actorId: string;
  active: boolean;
  recordedAt: string;
}

/** REQ-WP-214：排除历史始终可见；active=false 表示来源已有新修订。 */
export function impactExclusionsFrom(payload: unknown): ImpactExclusion[] {
  const root = recordOf(recordOf(payload).impact ?? payload);
  const values = root.excluded;
  if (!Array.isArray(values)) return [];
  return values.map((value) => {
    const raw = recordOf(value);
    return {
      targetId: textOf(raw.target_id ?? raw.targetId),
      reason: textOf(raw.reason),
      actorId: textOf(raw.actor_id ?? raw.actorId),
      active: raw.active === true,
      recordedAt: textOf(raw.recorded_at ?? raw.recordedAt),
    };
  });
}

/** argv 可粘贴 JSON 字符串数组；普通文本按每行一个 argv 元素处理。 */
export function parseArgvInput(input: string): string[] {
  const trimmed = input.trim();
  if (!trimmed) return [];
  if (trimmed.startsWith("[")) {
    const parsed: unknown = JSON.parse(trimmed);
    if (!Array.isArray(parsed) || parsed.some((item) => typeof item !== "string")) {
      throw new Error("argv JSON 必须是字符串数组");
    }
    return parsed;
  }
  return trimmed.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
}

/** base64 → 字节 → TextDecoder，避免对二进制字节直接做 URI 解码。 */
export function decodeBase64Text(payload: RawLogPayload): string {
  if (payload.encoding.toLowerCase() !== "base64") {
    throw new Error(`不支持的日志编码 ${payload.encoding}，需要 base64`);
  }
  const binary = globalThis.atob(payload.data);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return new TextDecoder("utf-8", { fatal: false }).decode(bytes);
}

export function testStatusLabel(status: unknown): string {
  const value = textOf(status).trim().toUpperCase() || "UNKNOWN";
  if (value === "PASSED" || value === "SUCCESS" || value === "SUCCEEDED") return "PASS";
  if (value === "FAILURE") return "FAIL";
  return value;
}

export function isRevisionConflict(error: unknown): boolean {
  const message = error instanceof Error ? error.message : String(error);
  return /(?:\b409\b|expected[_ ]revision|revision\s+(?:conflict|mismatch)|\bstale\b|修订冲突|版本冲突)/i.test(
    message,
  );
}

function canonicalProcess(value: unknown): string {
  const token = tokenOf(value).replace(/_/g, "");
  const match = /^(SWE|SUP)\.?(\d+)$/.exec(token);
  return match ? `${match[1]}.${Number(match[2])}` : textOf(value);
}

function numberOrNull(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

/** 补齐 ASPICE 过程行；覆盖统计与缺口永远不是合规认证。 */
export function buildAspiceView(payload: unknown): AspiceView {
  const root = recordOf(payload);
  const rawCoverage = root.coverage ?? root.processes ?? root.rows ?? [];
  const coverage: Record<string, unknown>[] = Array.isArray(rawCoverage)
    ? rawCoverage.map(recordOf)
    : Object.entries(recordOf(rawCoverage)).map(([process, value]) => recordOf({ process, ...recordOf(value) }));

  const rawGaps = root.gaps ?? root.missing ?? [];
  const gapEntries = Array.isArray(rawGaps)
    ? rawGaps
    : Object.entries(recordOf(rawGaps)).flatMap(([process, values]) =>
        (Array.isArray(values) ? values : [values]).map((value) => ({ process, ...recordOf(value) })),
      );
  const gaps = gapEntries.map((entry) => {
    const raw = typeof entry === "string" ? { message: entry } : recordOf(entry);
    return {
      process: canonicalProcess(raw.process ?? raw.process_id ?? raw.domain),
      message: textOf(raw.message ?? raw.description ?? raw.reason ?? raw.title) || "缺少过程证据",
      objectId: textOf(raw.object_id ?? raw.workproduct_id ?? raw.objectId ?? raw.id),
    };
  });

  const scope = Array.isArray(root.scope)
    ? root.scope.map((entry) => canonicalProcess(String(entry))).filter(Boolean)
    : [];
  const order = scope.length ? scope : ASPICE_PROCESSES;
  const rows = order.map((process) => {
    const raw = coverage.find(
      (entry) => canonicalProcess(entry.process ?? entry.process_id ?? entry.id ?? entry.key) === process,
    );
    const evidence = raw?.evidence ?? raw?.workproducts;
    const evidenceCount = Number(
      raw?.evidence_count ?? raw?.count ?? (Array.isArray(evidence) ? evidence.length : 0),
    );
    const count = Number.isFinite(evidenceCount) ? evidenceCount : 0;
    const rawBps = Array.isArray(raw?.bps) ? raw.bps.map(recordOf) : [];
    const bps: AspiceBp[] = rawBps.map((bp) => {
      const bpEvidence = bp.evidence;
      const bpCount = Number(
        bp.evidence_count ?? bp.count ?? (Array.isArray(bpEvidence) ? bpEvidence.length : 0),
      );
      const bpEvidenceCount = Number.isFinite(bpCount) ? bpCount : 0;
      return {
        id: textOf(bp.id ?? bp.bp),
        title: textOf(bp.title),
        evidenceCount: bpEvidenceCount,
        status: textOf(bp.latest_review_status) || (bpEvidenceCount > 0 ? "MAPPED" : "NO_EVIDENCE"),
        // REQ-WP-138：无证据的 BP 必须可见并显示为「无证据」，不得折叠为通过。
        missing: bp.missing === true || bpEvidenceCount === 0,
        gap: textOf(bp.gap),
      };
    });
    const bpCount = Number(raw?.bp_count ?? bps.length);
    const bpCovered = Number(raw?.bp_with_evidence ?? bps.filter((bp) => !bp.missing).length);
    return {
      process,
      coveragePct: numberOrNull(raw?.coverage_pct ?? raw?.percent ?? raw?.coverage),
      evidenceCount: count,
      status: textOf(raw?.status) || (count > 0 ? "MAPPED" : "NOT_RUN"),
      missing: count === 0 || gaps.some((gap) => gap.process === process),
      bpCount: Number.isFinite(bpCount) ? bpCount : 0,
      bpCovered: Number.isFinite(bpCovered) ? bpCovered : 0,
      bps,
      evidenceModel: textOf(raw?.evidence_model),
      evidenceModelLabel: textOf(raw?.evidence_model_label),
      deferred: raw?.deferred === true,
    };
  });
  const derivedGaps = rows
    .filter((row) => row.evidenceCount === 0 && !gaps.some((gap) => gap.process === row.process))
    .map((row) => ({ process: row.process, message: "未映射到工作产物证据", objectId: "" }));

  return {
    rows,
    gaps: [...gaps, ...derivedGaps],
    certification: false,
    processAreaCount: Number(root.process_area_count ?? rows.length) || rows.length,
    bpTotal: Number(root.bp_total ?? rows.reduce((sum, row) => sum + row.bpCount, 0)) || 0,
    bpWithEvidenceTotal:
      Number(root.bp_with_evidence_total ?? rows.reduce((sum, row) => sum + row.bpCovered, 0)) || 0,
  };
}
