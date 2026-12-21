"use client";

import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Bot,
  Bug,
  CheckCircle2,
  FileDiff,
  FileText,
  FlaskConical,
  GitBranch,
  Layers,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Save,
  Send,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  UserCheck,
  XCircle,
} from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { apiFetch } from "@/lib/api-fetch";
import {
  buildAspiceView,
  decodeBase64Text,
  impactExclusionsFrom,
  isRevisionConflict,
  normalizeExceptionQueue,
  normalizeNotifications,
  parseArgvInput,
  testStatusLabel,
  type AspiceView,
  type ExceptionGroup,
  type ImpactExclusion,
  type RawLogPayload,
  type WorkNotification,
} from "@/lib/evidence-workbench";

export interface EvidenceWorkProduct {
  id: string;
  kind: string;
  title: string;
  content: string;
  status: string;
  revision: number;
  metadata: Record<string, unknown>;
  origin?: string;
  created_by?: string;
  updated_at?: string;
  machine_check?: MachineCheck | null;
  reviews: Record<string, unknown>[];
}

export interface MachineFinding {
  id: string;
  severity: string;
  code: string;
  message: string;
  path: string;
  line?: number;
  status: string;
}

export interface MachineCheck {
  id: string;
  status: string;
  revision?: number;
  findings: MachineFinding[];
  created_at?: string;
}

interface RelationRow {
  id: string;
  objectId: string;
  sourceId: string;
  targetId: string;
  title: string;
  kind: string;
  status: string;
  revision?: number;
  expectedRevision?: number;
  drift: boolean;
  message: string;
}

interface TraceState {
  upstream: RelationRow[];
  downstream: RelationRow[];
  drift: RelationRow[];
}

interface EvidenceEvent {
  id: string;
  action: string;
  actor: string;
  message: string;
  revision?: number;
  created_at?: string;
}

interface TestRun {
  id: string;
  status: string;
  exit_code: number | null;
  sha256: string;
  test_case_id?: string;
  execution_mode: string;
  external_reports: Record<string, unknown>[];
}

type RawStream = "stdout" | "stderr" | "execution";
interface DecodedRawLog {
  stream: RawStream;
  payload: RawLogPayload | null;
  text: string;
  error: string;
}

interface BaselineSummary {
  id: string;
  name: string;
  label: string;
  created_at: string;
  manifest_sha256: string;
  member_count: number;
}

interface BaselineMember {
  id: string;
  title: string;
  kind: string;
  revision?: number;
  sha256: string;
}

interface BaselineSodWarning {
  code: string;
  message: string;
}

interface BaselineDetail extends BaselineSummary {
  members: BaselineMember[];
  sodWarnings: BaselineSodWarning[];
}

interface BaselineDiffState {
  from: string;
  to: string;
  added: Record<string, unknown>[];
  removed: Record<string, unknown>[];
  modified: Record<string, unknown>[];
  summary?: Record<string, unknown>;
}

type DefectStatus = "open" | "analyzed" | "resolved" | "verified" | "closed";
interface DefectRow {
  id: string;
  source_id: string;
  title: string;
  description: string;
  severity: string;
  status: string;
}

interface AuditPackState {
  path: string;
  manifestSha256: string;
}

interface AuditVerificationState {
  valid: boolean;
  manifestSha256: string;
  recomputedSha256: string;
  message: string;
}

type WorkbenchTab = "editor" | "trace" | "tests" | "baselines" | "defects" | "aspice" | "audit";

interface ProjectionRole {
  id: string;
  role: string;
  roleLabel: string;
  name: string;
  path: string;
  description: string;
}

interface ProjectionArtifact {
  path: string;
  stale: boolean;
  reasons: string[];
}

interface ProjectionState {
  stale: boolean;
  statement: string;
  roles: ProjectionRole[];
  artifacts: ProjectionArtifact[];
}

function projectionFrom(payload: unknown): ProjectionState {
  const root = recordOf(recordOf(payload).projection ?? payload);
  return {
    stale: root.stale === true,
    statement: textOf(root.statement),
    roles: (Array.isArray(root.roles) ? root.roles : []).map(recordOf).map((item) => ({
      id: textOf(item.id), role: textOf(item.role), roleLabel: textOf(item.role_label),
      name: textOf(item.name), path: textOf(item.path), description: textOf(item.description),
    })),
    artifacts: (Array.isArray(root.artifacts) ? root.artifacts : []).map(recordOf).map((item) => ({
      path: textOf(item.path), stale: item.stale === true,
      reasons: (Array.isArray(item.reasons) ? item.reasons : []).map(String),
    })),
  };
}

const KINDS = ["Requirement", "DesignItem", "Architecture", "Component", "CodeChange", "TestCase", "Review"];
// REQ-WP-151：AI 只起草四类材料。评审结论属于人类职责，因此 AI 类型不含 Review。
const AI_KINDS = ["Requirement", "DesignItem", "CodeChange", "TestCase"];
const SEVERITIES = ["critical", "high", "medium", "low"];
const DEFECT_TRANSITIONS: Record<string, DefectStatus[]> = {
  open: ["analyzed"],
  analyzed: ["resolved"],
  resolved: ["verified", "analyzed"],
  verified: ["closed"],
  closed: [],
};
const DEFECT_ACTION_LABEL: Record<DefectStatus, string> = {
  open: "重新打开",
  analyzed: "记录分析",
  resolved: "提交修复",
  verified: "人工验证",
  closed: "人工关闭",
};
const INPUT_CLASS = "h-8 border-[#1e293b] bg-[#111827] text-xs";
const SELECT_CLASS = "h-8 rounded-md border border-[#1e293b] bg-[#111827] px-2 text-xs text-[#e2e8f0] outline-none focus:border-[#1677ff]";
const TEXTAREA_CLASS = "w-full resize-none rounded-md border border-[#1e293b] bg-[#0b1020] px-3 py-2 font-mono text-xs leading-relaxed text-[#e2e8f0] outline-none focus:border-[#1677ff] scrollbar-dark";

function recordOf(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function textOf(value: unknown): string {
  return typeof value === "string" || typeof value === "number" ? String(value) : "";
}

function positiveNumber(value: unknown): number | undefined {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? number : undefined;
}

function normalizeMachineCheck(value: unknown): MachineCheck | null {
  const root = recordOf(value);
  const nested = root.machine_check ?? root.latest_machine_check ?? root.check ?? root.result
    ?? recordOf(root.workproduct ?? root.object).machine_check;
  const raw = recordOf(nested ?? value);
  if (!Object.keys(raw).length) return null;
  if (nested === undefined && raw.status === undefined && raw.findings === undefined && raw.check_id === undefined) {
    return null;
  }
  const rawFindings = raw.findings ?? raw.issues ?? root.findings ?? [];
  const findings = (Array.isArray(rawFindings) ? rawFindings : []).map((entry, index) => {
    const finding = recordOf(entry);
    const line = positiveNumber(finding.line ?? finding.line_no);
    return {
      id: textOf(finding.id ?? finding.code) || `finding-${index + 1}`,
      severity: textOf(finding.severity) || "INFO",
      code: textOf(finding.code ?? finding.rule ?? finding.kind),
      message: textOf(finding.message ?? finding.description ?? finding.detail) || "未提供发现说明",
      path: textOf(finding.path ?? finding.file ?? finding.location),
      ...(line ? { line } : {}),
      status: textOf(finding.status),
    };
  });
  const revision = positiveNumber(raw.revision ?? raw.workproduct_revision ?? raw.checked_revision);
  return {
    id: textOf(raw.id ?? raw.check_id),
    status: textOf(raw.status ?? raw.verdict)
      || (raw.ok === true ? "MACHINE_CHECKED" : findings.length ? "CHECK_FAILED" : "COMPLETED"),
    ...(revision ? { revision } : {}),
    findings,
    created_at: textOf(raw.created_at ?? raw.checked_at),
  };
}

function normalizeWorkProduct(value: unknown): EvidenceWorkProduct | null {
  const root = recordOf(value);
  const raw = recordOf(root.workproduct ?? root.object ?? root.candidate ?? root.item ?? value);
  const id = textOf(raw.id ?? raw.object_id ?? raw.workproduct_id);
  if (!id) return null;
  return {
    id,
    kind: textOf(raw.kind ?? raw.object_type ?? raw.type) || "Other",
    title: textOf(raw.title) || id,
    content: typeof raw.content === "string" ? raw.content : textOf(raw.body ?? raw.text),
    status: textOf(raw.status) || "DRAFT",
    revision: positiveNumber(raw.revision ?? raw.rev) ?? 1,
    metadata: recordOf(raw.metadata),
    origin: textOf(raw.origin ?? raw.source ?? raw.created_by),
    created_by: textOf(raw.created_by),
    updated_at: textOf(raw.updated_at),
    machine_check: normalizeMachineCheck(raw.machine_check ?? raw.latest_machine_check),
    reviews: (Array.isArray(raw.reviews) ? raw.reviews : []).map(recordOf),
  };
}

function workproductsFrom(payload: unknown): EvidenceWorkProduct[] {
  const root = recordOf(payload);
  const list = Array.isArray(payload)
    ? payload
    : root.workproducts ?? root.items ?? root.objects ?? root.results ?? [];
  return (Array.isArray(list) ? list : [])
    .map(normalizeWorkProduct)
    .filter((item): item is EvidenceWorkProduct => Boolean(item));
}

function normalizeRelation(value: unknown, direction?: "upstream" | "downstream"): RelationRow {
  const raw = recordOf(value);
  const nested = recordOf(raw.object ?? raw.workproduct ?? raw.target ?? raw.source);
  const sourceId = textOf(raw.source_id ?? raw.sourceId ?? recordOf(raw.source).id);
  const targetId = textOf(raw.target_id ?? raw.targetId ?? recordOf(raw.target).id);
  const objectId = textOf(raw.object_id ?? raw.workproduct_id ?? nested.id)
    || (direction === "upstream" ? sourceId : targetId)
    || textOf(raw.id);
  const revision = positiveNumber(raw.revision ?? raw.current_revision ?? raw.object_revision ?? nested.revision);
  const expectedRevision = positiveNumber(
    raw.expected_revision ?? raw.linked_revision
      ?? (direction === "upstream" ? raw.source_revision : raw.target_revision),
  );
  return {
    id: textOf(raw.id ?? raw.event_id) || `${sourceId}->${targetId || objectId}`,
    objectId,
    sourceId,
    targetId,
    title: textOf(raw.title ?? raw.object_title ?? nested.title) || objectId,
    kind: textOf(raw.kind ?? raw.object_kind ?? nested.kind),
    status: textOf(raw.status ?? raw.object_status ?? nested.status),
    ...(revision ? { revision } : {}),
    ...(expectedRevision ? { expectedRevision } : {}),
    drift: Boolean(raw.drift ?? raw.stale ?? raw.version_drift)
      || raw.valid === false
      || (Array.isArray(raw.findings) && raw.findings.length > 0)
      || Boolean(revision && expectedRevision && revision !== expectedRevision),
    message: textOf(raw.message ?? raw.description ?? raw.reason ?? raw.detail),
  };
}

function relationList(value: unknown, direction?: "upstream" | "downstream"): RelationRow[] {
  return (Array.isArray(value) ? value : []).map((entry) => normalizeRelation(entry, direction));
}

function traceFrom(payload: unknown): TraceState {
  const root = recordOf(recordOf(payload).trace ?? payload);
  const links = Array.isArray(root.links) ? root.links : [];
  const isUpstream = (link: unknown) => {
    const raw = recordOf(link);
    return textOf(raw.direction).toLowerCase() === "upstream" || (!raw.target_id && Boolean(raw.source_id));
  };
  return {
    upstream: relationList(root.upstream ?? root.incoming ?? root.sources, "upstream")
      .concat(links.filter(isUpstream).map((link) => normalizeRelation(link, "upstream"))),
    downstream: relationList(root.downstream ?? root.outgoing ?? root.targets, "downstream")
      .concat(links.filter((link) => !isUpstream(link)).map((link) => normalizeRelation(link, "downstream"))),
    drift: relationList(root.drift ?? root.drifts ?? root.version_drift),
  };
}

function eventsFrom(payload: unknown): EvidenceEvent[] {
  const root = recordOf(payload);
  const list = Array.isArray(payload) ? payload : root.events ?? root.items ?? [];
  return (Array.isArray(list) ? list : []).map((entry, index) => {
    const raw = recordOf(entry);
    const revision = positiveNumber(raw.revision ?? raw.object_revision);
    return {
      id: textOf(raw.id ?? raw.event_id) || `event-${index + 1}`,
      action: textOf(raw.action ?? raw.event_type ?? raw.type) || "event",
      actor: textOf(raw.actor ?? raw.user ?? raw.created_by),
      message: textOf(raw.message ?? raw.detail ?? raw.description),
      ...(revision ? { revision } : {}),
      created_at: textOf(raw.created_at ?? raw.timestamp),
    };
  });
}

function descendantsFrom(payload: unknown): RelationRow[] {
  const root = recordOf(recordOf(payload).impact ?? payload);
  return relationList(root.descendants ?? root.items ?? root.impacted ?? root.objects, "downstream");
}

function testRunFrom(payload: unknown): TestRun | null {
  const root = recordOf(payload);
  const raw = recordOf(root.test_run ?? root.run ?? root.execution ?? payload);
  const id = textOf(raw.id ?? raw.test_run_id ?? raw.run_id);
  if (!id) return null;
  const exitCode = raw.exit_code === null || raw.exit_code === undefined ? null : Number(raw.exit_code);
  return {
    id,
    status: textOf(raw.status) || "UNKNOWN",
    exit_code: exitCode === null || Number.isFinite(exitCode) ? exitCode : null,
    sha256: textOf(raw.sha256 ?? raw.output_sha256 ?? raw.log_sha256),
    test_case_id: textOf(raw.test_case_id),
    execution_mode: textOf(raw.execution_mode) || "NOT_EXECUTED",
    external_reports: (Array.isArray(raw.external_reports) ? raw.external_reports : []).map(recordOf),
  };
}

function rawLogFrom(payload: unknown): RawLogPayload {
  const root = recordOf(payload);
  const nested = root.raw ?? root.log ?? (typeof root.stream === "object" ? root.stream : undefined);
  const raw = recordOf(nested ?? payload);
  return {
    encoding: textOf(raw.encoding) || "base64",
    data: textOf(raw.data ?? raw.data_base64),
    sha256: textOf(raw.sha256),
    size: Number(raw.size) || 0,
  };
}

function baselineSummary(value: unknown): BaselineSummary {
  const raw = recordOf(value);
  const name = textOf(raw.name ?? raw.title ?? raw.id ?? raw.baseline_id);
  const members = raw.members ?? raw.workproducts;
  const count = Number(raw.member_count ?? raw.file_count ?? (Array.isArray(members) ? members.length : 0));
  return {
    id: textOf(raw.id ?? raw.baseline_id ?? raw.name) || name,
    name,
    label: textOf(raw.label),
    created_at: textOf(raw.created_at),
    manifest_sha256: textOf(raw.manifest_sha256 ?? raw.sha256),
    member_count: Number.isFinite(count) ? count : 0,
  };
}

function baselinesFrom(payload: unknown): BaselineSummary[] {
  const root = recordOf(payload);
  const list = Array.isArray(payload) ? payload : root.baselines ?? root.items ?? [];
  return (Array.isArray(list) ? list : []).map(baselineSummary);
}

function baselineDetailFrom(payload: unknown): BaselineDetail | null {
  const root = recordOf(payload);
  const raw = recordOf(root.baseline ?? root.item ?? payload);
  const summary = baselineSummary(raw);
  if (!summary.id) return null;
  const members = raw.members ?? raw.workproducts ?? raw.items ?? [];
  return {
    ...summary,
    sodWarnings: (Array.isArray(raw.sod_warnings) ? raw.sod_warnings : []).map(recordOf).map((item) => ({
      code: textOf(item.code), message: textOf(item.message),
    })),
    members: (Array.isArray(members) ? members : []).map((entry) => {
      const member = recordOf(entry);
      const nested = recordOf(member.workproduct ?? member.object);
      return {
        id: textOf(member.workproduct_id ?? member.object_id ?? member.id ?? nested.id),
        title: textOf(member.title ?? nested.title),
        kind: textOf(member.kind ?? member.object_type ?? nested.object_type ?? nested.kind),
        revision: positiveNumber(member.revision ?? member.expected_revision ?? nested.revision),
        sha256: textOf(member.sha256 ?? member.content_sha256),
      };
    }),
  };
}

function diffRecords(value: unknown): Record<string, unknown>[] {
  return (Array.isArray(value) ? value : []).map(recordOf);
}

function baselineDiffFrom(payload: unknown): BaselineDiffState {
  const root = recordOf(recordOf(payload).diff ?? payload);
  return {
    from: textOf(root.from ?? root.from_baseline),
    to: textOf(root.to ?? root.to_baseline),
    added: diffRecords(root.added),
    removed: diffRecords(root.removed),
    modified: diffRecords(root.modified ?? root.changed),
    summary: recordOf(root.summary),
  };
}

function defectFrom(value: unknown): DefectRow | null {
  const root = recordOf(value);
  const raw = recordOf(root.defect ?? root.issue ?? root.item ?? value);
  const id = textOf(raw.id ?? raw.defect_id);
  if (!id) return null;
  return {
    id,
    source_id: textOf(raw.source_id ?? raw.object_id ?? raw.workproduct_id),
    title: textOf(raw.title) || id,
    description: textOf(raw.description ?? raw.content),
    severity: textOf(raw.severity) || "medium",
    status: textOf(raw.status).toLowerCase() || "open",
  };
}

function defectsFrom(payload: unknown): DefectRow[] {
  const root = recordOf(payload);
  const list = root.defects ?? root.issues ?? [];
  return (Array.isArray(list) ? list : []).map(defectFrom).filter((row): row is DefectRow => Boolean(row));
}

function fmtTime(value?: string): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}

function statusClass(status: string): string {
  const value = status.toUpperCase();
  if (["PASS", "PASSED", "APPROVED", "CLOSED", "VERIFIED", "COMPLETED"].includes(value)) {
    return "border-[#10b981]/40 bg-[#10b981]/10 text-[#34d399]";
  }
  if (["SKIPPED", "NOT_RUN", "PENDING", "PENDING_REVIEW", "DRAFT", "PARTIAL", "UNKNOWN"].includes(value)) {
    return "border-[#64748b]/40 bg-[#64748b]/10 text-[#94a3b8]";
  }
  if (["FAILED", "FAIL", "ERROR", "REJECTED", "TIMEOUT", "OPEN"].includes(value)) {
    return "border-[#ef4444]/40 bg-[#ef4444]/10 text-[#f87171]";
  }
  return "border-[#f59e0b]/40 bg-[#f59e0b]/10 text-[#fbbf24]";
}

function StatusPill({ status, testId }: { status: string; testId?: string }) {
  const label = testStatusLabel(status);
  return (
    <span data-testid={testId} className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] ${statusClass(status)}`}>
      {label}
    </span>
  );
}

function EmptyState({ children, testId }: { children: React.ReactNode; testId?: string }) {
  return (
    <div data-testid={testId} className="rounded-md border border-dashed border-[#273449] px-3 py-5 text-center text-[11px] text-[#64748b]">
      {children}
    </div>
  );
}

function PanelTitle({ icon, children, aside }: { icon?: React.ReactNode; children: React.ReactNode; aside?: React.ReactNode }) {
  return (
    <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#64748b]">
      {icon}
      <span>{children}</span>
      {aside && <span className="ml-auto normal-case tracking-normal">{aside}</span>}
    </div>
  );
}

/** 异常优先的证据治理桌面工作台。AI 与机器结果只提供候选/发现，不作人工批准。 */
export function EvidenceWorkbenchDialog({
  open,
  onOpenChange,
  projectId,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: string | null;
}) {
  const base = projectId ? `/api/v1/desktop/projects/${projectId}/workproducts` : "";
  const [tab, setTab] = useState<WorkbenchTab>("editor");
  const [workproducts, setWorkproducts] = useState<EvidenceWorkProduct[]>([]);
  const [queue, setQueue] = useState<ExceptionGroup[]>(() => normalizeExceptionQueue({ queue: [] }));
  const [notifications, setNotifications] = useState<WorkNotification[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<EvidenceWorkProduct | null>(null);
  const [loading, setLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const detailSequence = useRef(0);

  const [kindFilter, setKindFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [newKind, setNewKind] = useState("Requirement");
  const [draftTitle, setDraftTitle] = useState("");
  const [draftContent, setDraftContent] = useState("");
  const [draftMetadata, setDraftMetadata] = useState<Record<string, unknown>>({});
  const [machineCheck, setMachineCheck] = useState<MachineCheck | null>(null);
  const [reviewComment, setReviewComment] = useState("");
  const [sodAuthor, setSodAuthor] = useState("");
  const [sodExpires, setSodExpires] = useState("");
  const [sodReason, setSodReason] = useState("");
  const [sodNotice, setSodNotice] = useState("");

  const [aiOpen, setAiOpen] = useState(false);
  const [aiKind, setAiKind] = useState("Requirement");
  const [aiTitle, setAiTitle] = useState("");
  const [aiContext, setAiContext] = useState("");
  const [aiNotice, setAiNotice] = useState("");

  const [trace, setTrace] = useState<TraceState>({ upstream: [], downstream: [], drift: [] });
  const [impact, setImpact] = useState<RelationRow[]>([]);
  const [impactExclusions, setImpactExclusions] = useState<ImpactExclusion[]>([]);
  const [impactTarget, setImpactTarget] = useState("");
  const [impactReason, setImpactReason] = useState("");
  const [events, setEvents] = useState<EvidenceEvent[]>([]);
  const [traceLoading, setTraceLoading] = useState(false);
  const [traceTarget, setTraceTarget] = useState("");

  const [testCaseId, setTestCaseId] = useState("");
  const [argvInput, setArgvInput] = useState("");
  const [timeoutInput, setTimeoutInput] = useState("30");
  const [testRun, setTestRun] = useState<TestRun | null>(null);
  const [rawLogs, setRawLogs] = useState<DecodedRawLog[]>([]);
  const [testRunning, setTestRunning] = useState(false);

  const [baselines, setBaselines] = useState<BaselineSummary[]>([]);
  const [baselineId, setBaselineId] = useState("");
  const [baselineDetail, setBaselineDetail] = useState<BaselineDetail | null>(null);
  const [baselineName, setBaselineName] = useState("");
  const [baselineMemberIds, setBaselineMemberIds] = useState<string[]>([]);
  const [baselineFrom, setBaselineFrom] = useState("");
  const [baselineTo, setBaselineTo] = useState("");
  const [baselineDiff, setBaselineDiff] = useState<BaselineDiffState | null>(null);
  const [baselineLoading, setBaselineLoading] = useState(false);

  const [defects, setDefects] = useState<DefectRow[]>([]);
  const [defectSource, setDefectSource] = useState("");
  const [defectTitle, setDefectTitle] = useState("");
  const [defectDescription, setDefectDescription] = useState("");
  const [defectSeverity, setDefectSeverity] = useState("medium");

  const [aspice, setAspice] = useState<AspiceView | null>(null);
  const [aspiceLoading, setAspiceLoading] = useState(false);
  const [expandedProcess, setExpandedProcess] = useState<string | null>(null);
  const [auditBaselineId, setAuditBaselineId] = useState("");
  const [auditPack, setAuditPack] = useState<AuditPackState | null>(null);
  const [auditPath, setAuditPath] = useState("");
  const [auditVerification, setAuditVerification] = useState<AuditVerificationState | null>(null);
  const [projection, setProjection] = useState<ProjectionState | null>(null);

  const actionError = useCallback((cause: unknown, fallback: string) => {
    const message = cause instanceof Error && cause.message ? cause.message : fallback;
    setError(
      isRevisionConflict(cause)
        ? `修订冲突：${message}。当前草稿已保留，请点击“刷新对象”获取最新 revision 后再保存。`
        : message,
    );
  }, []);

  const applyDetail = useCallback((workproduct: EvidenceWorkProduct) => {
    setDetail(workproduct);
    setDraftTitle(workproduct.title);
    setDraftContent(workproduct.content);
    setDraftMetadata(workproduct.metadata);
    setMachineCheck(workproduct.machine_check ?? null);
    setReviewComment("");
    setSodAuthor(workproduct.created_by ?? "");
    setSodExpires("");
    setSodReason("");
    setSodNotice("");
  }, []);

  const loadDetail = useCallback(async (id: string, showLoading = true) => {
    if (!base) return;
    const sequence = ++detailSequence.current;
    if (showLoading) setDetailLoading(true);
    try {
      const payload = await apiFetch<unknown>(`${base}/${encodeURIComponent(id)}`);
      if (sequence !== detailSequence.current) return;
      const workproduct = normalizeWorkProduct(payload);
      if (!workproduct) throw new Error("对象详情响应缺少 workproduct");
      applyDetail(workproduct);
      const responseCheck = normalizeMachineCheck(payload);
      if (responseCheck) setMachineCheck(responseCheck);
    } catch (cause) {
      if (sequence === detailSequence.current) actionError(cause, "加载对象详情失败");
    } finally {
      if (sequence === detailSequence.current) setDetailLoading(false);
    }
  }, [actionError, applyDetail, base]);

  const loadOverview = useCallback(async () => {
    if (!base) return;
    setLoading(true);
    setError("");
    const [objectsResult, queueResult, notificationsResult] = await Promise.allSettled([
      apiFetch<unknown>(base),
      apiFetch<unknown>(`${base}/queue`),
      apiFetch<unknown>(`${base}/notifications`),
    ]);
    if (objectsResult.status === "fulfilled") {
      const list = workproductsFrom(objectsResult.value);
      setWorkproducts(list);
      setDefects(defectsFrom(objectsResult.value));
      setSelectedId((current) => {
        if (current && list.some((item) => item.id === current)) return current;
        return list[0]?.id ?? null;
      });
    }
    if (queueResult.status === "fulfilled") {
      setQueue(normalizeExceptionQueue(queueResult.value));
    }
    if (notificationsResult.status === "fulfilled") {
      setNotifications(normalizeNotifications(notificationsResult.value));
    }
    const failures = [objectsResult, queueResult, notificationsResult]
      .filter((result): result is PromiseRejectedResult => result.status === "rejected")
      .map((result) => result.reason instanceof Error ? result.reason.message : "加载失败");
    if (failures.length) setError(failures.join("；"));
    setLoading(false);
  }, [base]);

  /* eslint-disable react-hooks/set-state-in-effect -- 弹窗打开/对象切换立即进入加载态并同步外部 API，与现有桌面治理弹窗模式一致。 */
  useEffect(() => {
    if (open && projectId) void loadOverview();
  }, [loadOverview, open, projectId]);

  useEffect(() => {
    if (open && projectId && selectedId) void loadDetail(selectedId);
  }, [loadDetail, open, projectId, selectedId]);
  /* eslint-enable react-hooks/set-state-in-effect */

  const locateObject = useCallback((id: string) => {
    if (!id) return;
    setSelectedId(id);
    setTab("editor");
    setAiOpen(false);
    setError("");
    setNotice("");
  }, []);

  const filteredWorkproducts = useMemo(() => workproducts.filter((item) =>
    (kindFilter === "all" || item.kind === kindFilter)
    && (statusFilter === "all" || item.status === statusFilter),
  ), [kindFilter, statusFilter, workproducts]);
  const filterKindOptions = useMemo(() => Array.from(new Set(workproducts.map((item) => item.kind))).sort(), [workproducts]);
  const statusOptions = useMemo(() => Array.from(new Set(workproducts.map((item) => item.status))).sort(), [workproducts]);
  const testCases = useMemo(() => workproducts.filter((item) => item.kind.toLowerCase().includes("testcase")), [workproducts]);
  const baselineCandidates = useMemo(() => workproducts.filter((item) => item.status === "APPROVED"), [workproducts]);
  const exceptionCount = queue.reduce((sum, group) => sum + group.items.length, 0);
  const selected = detail?.id === selectedId ? detail : null;
  const dirty = Boolean(selected && (draftTitle !== selected.title || draftContent !== selected.content));
  const isAiCandidate = Boolean(
    selected && (
      selected.origin?.toUpperCase() === "AI"
      || selected.metadata.ai_candidate === true
      || selected.metadata.candidate === true
      || selected.metadata.ai_provenance
    ),
  );
  const coverageMeasured = Boolean(testRun?.external_reports.some(
    (report) => textOf(report.kind) === "cobertura" && report.measurement_status === "MEASURED",
  ));
  const staticAnalysisMeasured = Boolean(testRun?.external_reports.some(
    (report) => textOf(report.kind) === "cppcheck" && report.measurement_status === "MEASURED",
  ));

  const createBlank = async () => {
    if (!base || working) return;
    setWorking(true);
    setError("");
    setNotice("");
    try {
      const payload = await apiFetch<unknown>(base, {
        method: "POST",
        body: JSON.stringify({ kind: newKind, title: `未命名${newKind}`, content: "", metadata: {} }),
      });
      const created = normalizeWorkProduct(payload);
      if (!created) throw new Error("创建响应缺少 workproduct");
      setWorkproducts((current) => [created, ...current.filter((item) => item.id !== created.id)]);
      setSelectedId(created.id);
      applyDetail(created);
      setNotice(`已创建空白对象 ${created.id}，请编辑完整正文后保存。`);
    } catch (cause) {
      actionError(cause, "创建对象失败");
    } finally {
      setWorking(false);
    }
  };

  const patchObject = async (metadata: Record<string, unknown>, successMessage: string) => {
    if (!base || !selected || working) return;
    if (!draftTitle.trim()) {
      setError("对象标题不能为空");
      return;
    }
    setWorking(true);
    setError("");
    setNotice("");
    try {
      const payload = await apiFetch<unknown>(`${base}/${encodeURIComponent(selected.id)}`, {
        method: "PATCH",
        body: JSON.stringify({
          expected_revision: selected.revision,
          title: draftTitle,
          content: draftContent,
          metadata,
        }),
      });
      const updated = normalizeWorkProduct(payload) ?? {
        ...selected,
        title: draftTitle,
        content: draftContent,
        metadata,
        revision: selected.revision + 1,
      };
      applyDetail(updated);
      setWorkproducts((current) => current.map((item) => item.id === updated.id ? { ...item, ...updated } : item));
      setNotice(successMessage.replace("{rev}", String(updated.revision)));
    } catch (cause) {
      actionError(cause, "保存对象失败");
    } finally {
      setWorking(false);
    }
  };

  const submitForReview = async () => {
    if (!base || !selected || working) return;
    if (dirty) {
      setError("正文或标题有未保存修改，请先保存，再送审。");
      return;
    }
    setWorking(true);
    setError("");
    setNotice("");
    try {
      const payload = await apiFetch<unknown>(`${base}/${encodeURIComponent(selected.id)}/submit`, {
        method: "POST",
        body: JSON.stringify({ expected_revision: selected.revision }),
      });
      const updated = normalizeWorkProduct(payload) ?? { ...selected, status: "READY_FOR_REVIEW" };
      applyDetail(updated);
      setWorkproducts((current) => current.map((item) => item.id === updated.id ? { ...item, ...updated } : item));
      setNotice(`已送审 rev ${updated.revision}；等待具备权限且可归责的人工作出决定。`);
    } catch (cause) {
      actionError(cause, "送审失败；机器校验通过并不等于可以送审");
    } finally {
      setWorking(false);
    }
  };

  const generateCandidate = async () => {
    if (!base || working) return;
    if (!aiTitle.trim() || !aiContext.trim()) {
      setError("AI 候选的标题与项目上下文均不能为空");
      return;
    }
    setWorking(true);
    setError("");
    setAiNotice("");
    try {
      const payload = await apiFetch<unknown>(`${base}/generate`, {
        method: "POST",
        body: JSON.stringify({
          kind: aiKind,
          title: aiTitle.trim(),
          context: aiContext,
          ...(selected
            ? { object_id: selected.id, expected_revision: selected.revision }
            : { type: aiKind }),
        }),
      });
      const candidate = normalizeWorkProduct(payload);
      if (!candidate) throw new Error("生成响应缺少候选 workproduct");
      setWorkproducts((current) => [candidate, ...current.filter((item) => item.id !== candidate.id)]);
      setSelectedId(candidate.id);
      applyDetail(candidate);
      setAiNotice(`AI 候选 rev ${candidate.revision} 已生成，未获人工批准；请核对、编辑并送审。`);
    } catch (cause) {
      actionError(cause, "AI 候选生成失败");
    } finally {
      setWorking(false);
    }
  };

  const runMachineCheck = async () => {
    if (!base || !selected || working) return;
    setWorking(true);
    setError("");
    setNotice("");
    try {
      const options = {
        method: "POST",
        body: JSON.stringify({ expected_revision: selected.revision }),
      };
      let payload: unknown;
      try {
        payload = await apiFetch<unknown>(`${base}/${encodeURIComponent(selected.id)}/machine-check/submit`, options);
      } catch (cause) {
        // 兼容早期桌面后端的 /machine-check 路径；业务/修订错误绝不当成路由回退。
        if (!/Unknown workproducts action|\b404\b|not found/i.test(cause instanceof Error ? cause.message : "")) {
          throw cause;
        }
        payload = await apiFetch<unknown>(`${base}/${encodeURIComponent(selected.id)}/machine-check`, options);
      }
      const check = normalizeMachineCheck(payload);
      if (!check) throw new Error("机器校验响应缺少结果");
      setMachineCheck(check);
      const responseRoot = recordOf(payload);
      const updated = responseRoot.workproduct || responseRoot.object || responseRoot.candidate
        ? normalizeWorkProduct(payload)
        : null;
      if (updated) applyDetail(updated);
      setNotice(`机器校验已记录 ${check.status}，发现 ${check.findings.length} 条；这不是人工批准。`);
    } catch (cause) {
      actionError(cause, "机器校验失败");
    } finally {
      setWorking(false);
    }
  };

  const review = async (decision: "APPROVED" | "REJECTED") => {
    if (!base || !selected || working) return;
    const comment = reviewComment.trim();
    if (!comment) {
      setError("人工批准或退回必须填写评审意见");
      return;
    }
    const label = decision === "APPROVED" ? "人工批准" : "人工退回";
    if (!window.confirm(`确认对 ${selected.id} rev ${selected.revision} 作出${label}决定吗？\n该决定由你本人负责；AI 候选和机器校验均不能代替人工批准。`)) {
      return;
    }
    setWorking(true);
    setError("");
    setNotice("");
    try {
      const payload = await apiFetch<unknown>(`${base}/${encodeURIComponent(selected.id)}/review`, {
        method: "POST",
        body: JSON.stringify({ expected_revision: selected.revision, decision, comment }),
      });
      const updated = normalizeWorkProduct(payload);
      if (updated) {
        applyDetail(updated);
        setWorkproducts((current) => current.map((item) => item.id === updated.id ? { ...item, ...updated } : item));
      } else {
        setDetail({ ...selected, status: decision });
        setWorkproducts((current) => current.map((item) => item.id === selected.id ? { ...item, status: decision } : item));
      }
      setReviewComment("");
      setNotice(`已记录${label}决定及意见。最终合规仍由负责人结合全部证据判断。`);
      const queuePayload = await apiFetch<unknown>(`${base}/queue`).catch(() => null);
      if (queuePayload) setQueue(normalizeExceptionQueue(queuePayload));
    } catch (cause) {
      actionError(cause, `${label}失败`);
    } finally {
      setWorking(false);
    }
  };

  const registerSodExemption = async () => {
    if (!base || !selected || working) return;
    if (!sodAuthor.trim() || !sodExpires.trim() || !sodReason.trim()) {
      setError("SoD 豁免必须填写作者、有效期与理由");
      return;
    }
    setWorking(true);
    setError("");
    setSodNotice("");
    try {
      const payload = await apiFetch<unknown>(
        `${base}/${encodeURIComponent(selected.id)}/sod-exemption`,
        {
          method: "POST",
          body: JSON.stringify({
            expected_revision: selected.revision,
            author_id: sodAuthor.trim(),
            reason: sodReason.trim(),
            expires_at: sodExpires.trim(),
          }),
        },
      );
      const exemption = recordOf(recordOf(payload).exemption);
      const approvedBy = textOf(exemption.approved_by);
      setSodNotice(
        `SoD 豁免已登记：${textOf(exemption.id) || "已生成记录"} · 批准人 ${approvedBy || "admin"}；仅覆盖 ${selected.id} rev ${selected.revision}。`,
      );
      setSodReason("");
    } catch (cause) {
      actionError(cause, "SoD 豁免登记失败；仅 admin 可登记");
    } finally {
      setWorking(false);
    }
  };

  const loadTrace = useCallback(async () => {
    if (!base || !selectedId) return;
    setTraceLoading(true);
    setError("");
    const id = encodeURIComponent(selectedId);
    const results = await Promise.allSettled([
      apiFetch<unknown>(`${base}/${id}/trace`),
      apiFetch<unknown>(`${base}/${id}/impact`),
      apiFetch<unknown>(`${base}/${id}/events`),
    ]);
    if (results[0].status === "fulfilled") setTrace(traceFrom(results[0].value));
    if (results[1].status === "fulfilled") {
      setImpact(descendantsFrom(results[1].value));
      setImpactExclusions(impactExclusionsFrom(results[1].value));
    }
    if (results[2].status === "fulfilled") setEvents(eventsFrom(results[2].value));
    const failure = results.find((result) => result.status === "rejected");
    if (failure?.status === "rejected") actionError(failure.reason, "加载追溯或影响分析失败");
    setTraceLoading(false);
  }, [actionError, base, selectedId]);

  const excludeImpact = async () => {
    if (!base || !selected || !impactTarget || !impactReason.trim() || working) return;
    setWorking(true);
    setError("");
    try {
      await apiFetch<unknown>(`${base}/${encodeURIComponent(selected.id)}/impact/exclusions`, {
        method: "POST",
        body: JSON.stringify({
          target_id: impactTarget,
          reason: impactReason.trim(),
          expected_revision: selected.revision,
        }),
      });
      setImpactReason("");
      setImpactTarget("");
      await loadTrace();
      setNotice("已记录人工影响排除及理由；追溯链接与历史事件均保留。");
    } catch (cause) {
      actionError(cause, "记录影响排除失败");
    } finally {
      setWorking(false);
    }
  };

  const mutateTrace = async (sourceId: string, targetId: string, method: "POST" | "DELETE") => {
    if (!base || !sourceId || !targetId || working) return;
    const sourceRevision = sourceId === selected?.id
      ? selected.revision
      : workproducts.find((item) => item.id === sourceId)?.revision;
    if (!sourceRevision) {
      setError(`无法确定 ${sourceId} 的当前 revision，请刷新对象列表后重试`);
      return;
    }
    const targetRevision = targetId === selected?.id
      ? selected.revision
      : workproducts.find((item) => item.id === targetId)?.revision;
    setWorking(true);
    setError("");
    try {
      const payload = await apiFetch<unknown>(`${base}/${encodeURIComponent(sourceId)}/trace`, {
        method,
        body: JSON.stringify({
          target_id: targetId,
          expected_revision: sourceRevision,
          ...(method === "POST" && targetRevision ? { target_expected_revision: targetRevision } : {}),
        }),
      });
      const root = recordOf(payload);
      const source = normalizeWorkProduct(root.source);
      const target = normalizeWorkProduct(root.target);
      const changed = [source, target].filter((item): item is EvidenceWorkProduct => Boolean(item));
      if (changed.length) {
        setWorkproducts((current) => current.map((item) => changed.find((next) => next.id === item.id) ?? item));
      }
      const selectedUpdate = changed.find((item) => item.id === selectedId);
      if (selectedUpdate) applyDetail(selectedUpdate);
      setNotice(method === "POST" ? "双向追溯关系已保存，并绑定两端 revision/SHA。" : "追溯关系已删除，影响分析已重新计算。 ");
      await loadTrace();
    } catch (cause) {
      actionError(cause, "追溯关系变更失败");
    } finally {
      setWorking(false);
    }
  };

  const loadBaselines = useCallback(async () => {
    if (!base) return;
    setBaselineLoading(true);
    try {
      const payload = await apiFetch<unknown>(`${base}/baselines`);
      const list = baselinesFrom(payload);
      setBaselines(list);
      setBaselineId((current) => list.some((item) => item.id === current) ? current : list[0]?.id ?? "");
      setAuditBaselineId((current) => list.some((item) => item.id === current) ? current : list[0]?.id ?? "");
      setBaselineFrom((current) => list.some((item) => item.id === current) ? current : list[1]?.id ?? "");
      setBaselineTo((current) => list.some((item) => item.id === current) ? current : list[0]?.id ?? "");
    } catch (cause) {
      actionError(cause, "加载基线失败");
    } finally {
      setBaselineLoading(false);
    }
  }, [actionError, base]);

  const loadBaselineDetail = async (id: string) => {
    if (!base || !id) return;
    setBaselineId(id);
    setBaselineLoading(true);
    setError("");
    try {
      const payload = await apiFetch<unknown>(`${base}/baselines/${encodeURIComponent(id)}`);
      const detailValue = baselineDetailFrom(payload);
      if (!detailValue) throw new Error("基线详情响应缺少 baseline");
      setBaselineDetail(detailValue);
    } catch (cause) {
      actionError(cause, "加载基线成员失败");
    } finally {
      setBaselineLoading(false);
    }
  };

  const createBaseline = async () => {
    if (!base || working) return;
    const name = baselineName.trim();
    if (!name || baselineMemberIds.length === 0) {
      setError("基线名称不能为空，并至少选择一个当前为人工 APPROVED 的成员");
      return;
    }
    const expectedRevisions = Object.fromEntries(baselineMemberIds.map((id) => [
      id,
      workproducts.find((item) => item.id === id)?.revision,
    ]));
    setWorking(true);
    setError("");
    setNotice("");
    try {
      await apiFetch<unknown>(`${base}/baselines`, {
        method: "POST",
        body: JSON.stringify({
          name,
          title: name,
          member_ids: baselineMemberIds,
          expected_revisions: expectedRevisions,
        }),
      });
      setBaselineName("");
      setBaselineMemberIds([]);
      setNotice("基线已创建；成员 revision 与摘要已固定，可继续比对。 ");
      await loadBaselines();
    } catch (cause) {
      actionError(cause, "创建基线失败");
    } finally {
      setWorking(false);
    }
  };

  const compareBaselines = async () => {
    if (!base || !baselineFrom || !baselineTo || baselineFrom === baselineTo) {
      setError("请选择两个不同的基线进行比对");
      return;
    }
    setBaselineLoading(true);
    setError("");
    try {
      const query = `from=${encodeURIComponent(baselineFrom)}&to=${encodeURIComponent(baselineTo)}`;
      const payload = await apiFetch<unknown>(`${base}/baselines/diff?${query}`);
      setBaselineDiff(baselineDiffFrom(payload));
    } catch (cause) {
      actionError(cause, "基线比对失败");
    } finally {
      setBaselineLoading(false);
    }
  };

  const loadAspice = useCallback(async () => {
    if (!base) return;
    setAspiceLoading(true);
    setError("");
    try {
      const payload = await apiFetch<unknown>(`${base}/aspice`);
      setAspice(buildAspiceView(payload));
    } catch (cause) {
      actionError(cause, "加载 ASPICE 覆盖失败");
    } finally {
      setAspiceLoading(false);
    }
  }, [actionError, base]);

  const loadDefects = useCallback(async () => {
    if (!base) return;
    try {
      const payload = await apiFetch<unknown>(`${base}/defects`);
      setDefects(defectsFrom(payload));
    } catch (cause) {
      actionError(cause, "加载缺陷失败");
    }
  }, [actionError, base]);

  const loadProjections = useCallback(async () => {
    if (!base) return;
    try {
      setProjection(projectionFrom(await apiFetch<unknown>(`${base}/projections`)));
    } catch (cause) {
      actionError(cause, "加载真相源与投影状态失败");
    }
  }, [actionError, base]);

  const selectTab = (next: WorkbenchTab) => {
    setTab(next);
    setError("");
    if (next === "trace") void loadTrace();
    if (next === "baselines" || next === "audit") void loadBaselines();
    if (next === "audit") void loadProjections();
    if (next === "aspice") void loadAspice();
    if (next === "defects") {
      if (!defectSource) setDefectSource(selectedId ?? "");
      void loadDefects();
    }
    if (next === "tests") {
      setTestCaseId((current) => current || (selected?.kind.toLowerCase().includes("testcase") ? selected.id : testCases[0]?.id ?? ""));
    }
  };

  const executeTest = async () => {
    if (!base || testRunning) return;
    let argv: string[];
    try {
      argv = parseArgvInput(argvInput);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "argv 格式无效");
      return;
    }
    const timeout = Number(timeoutInput);
    if (!testCaseId.trim()) {
      setError("请选择或输入 TestCase 对象 ID");
      return;
    }
    if (!Number.isFinite(timeout) || timeout <= 0) {
      setError("timeout_s 必须是大于 0 的数字");
      return;
    }
    setTestRunning(true);
    setError("");
    setNotice("");
    setTestRun(null);
    setRawLogs([]);
    try {
      const payload = await apiFetch<unknown>(`${base}/test-runs/execute`, {
        method: "POST",
        body: JSON.stringify({ test_case_id: testCaseId.trim(), argv, timeout_s: timeout }),
      });
      const run = testRunFrom(payload);
      if (!run) throw new Error("TestRun 响应缺少 id");
      setTestRun(run);
      const results = await Promise.allSettled((["stdout", "stderr", "execution"] as RawStream[]).map(async (stream) => {
        const rawPayload = await apiFetch<unknown>(`${base}/test-runs/${encodeURIComponent(run.id)}/raw?stream=${stream}`);
        const raw = rawLogFrom(rawPayload);
        return { stream, payload: raw, text: decodeBase64Text(raw), error: "" } satisfies DecodedRawLog;
      }));
      setRawLogs(results.map((result, index) => {
        const stream = (["stdout", "stderr", "execution"] as RawStream[])[index];
        if (result.status === "fulfilled") return result.value;
        return {
          stream,
          payload: null,
          text: "",
          error: result.reason instanceof Error ? result.reason.message : "原始日志读取或解码失败",
        };
      }));
    } catch (cause) {
      actionError(cause, "TestRun 执行失败");
    } finally {
      setTestRunning(false);
    }
  };

  const createDefect = async () => {
    if (!base || working) return;
    if (!defectSource.trim() || !defectTitle.trim() || !defectDescription.trim()) {
      setError("缺陷的来源对象、标题与描述均不能为空");
      return;
    }
    setWorking(true);
    setError("");
    try {
      const payload = await apiFetch<unknown>(`${base}/defects`, {
        method: "POST",
        body: JSON.stringify({
          source_id: defectSource.trim(),
          title: defectTitle.trim(),
          description: defectDescription,
          severity: defectSeverity,
        }),
      });
      const created = defectFrom(payload);
      if (!created) throw new Error("缺陷响应缺少 defect");
      if (!created.source_id) created.source_id = defectSource.trim();
      setDefects((current) => [created, ...current.filter((item) => item.id !== created.id)]);
      setDefectTitle("");
      setDefectDescription("");
      setNotice(`缺陷 ${created.id} 已登记，等待分析。`);
    } catch (cause) {
      actionError(cause, "创建缺陷失败");
    } finally {
      setWorking(false);
    }
  };

  const transitionDefect = async (defect: DefectRow, status: DefectStatus) => {
    if (!base || working) return;
    setWorking(true);
    setError("");
    try {
      const payload = await apiFetch<unknown>(`${base}/defects/${encodeURIComponent(defect.id)}/transition`, {
        method: "POST",
        body: JSON.stringify({ status }),
      });
      const updated = defectFrom(payload) ?? { ...defect, status };
      setDefects((current) => current.map((item) => item.id === updated.id ? updated : item));
      setNotice(`缺陷 ${updated.id} 已流转为 ${updated.status}；状态操作由人确认并留痕。`);
    } catch (cause) {
      actionError(cause, "缺陷流转失败");
    } finally {
      setWorking(false);
    }
  };

  const generateAuditPack = async () => {
    if (!base || working) return;
    setWorking(true);
    setError("");
    setAuditVerification(null);
    try {
      const payload = await apiFetch<unknown>(`${base}/audit-pack`, {
        method: "POST",
        body: JSON.stringify(auditBaselineId ? { baseline_id: auditBaselineId } : {}),
      });
      const root = recordOf(payload);
      const raw = recordOf(root.audit_pack ?? root.pack ?? payload);
      const path = textOf(raw.path ?? raw.audit_pack_path);
      if (!path) throw new Error("审核包响应缺少 path");
      const next = { path, manifestSha256: textOf(raw.manifest_sha256 ?? raw.manifestSha256 ?? raw.sha256) };
      setAuditPack(next);
      setAuditPath(path);
      setNotice("审核包已生成；请独立复算 manifest，完整性仍不等于人工批准。 ");
    } catch (cause) {
      actionError(cause, "生成审核包失败");
    } finally {
      setWorking(false);
    }
  };

  const verifyAuditPack = async () => {
    if (!base || !auditPath.trim() || working) return;
    setWorking(true);
    setError("");
    try {
      const payload = await apiFetch<unknown>(`${base}/audit-pack/verify`, {
        method: "POST",
        body: JSON.stringify({ path: auditPath.trim() }),
      });
      const root = recordOf(payload);
      const raw = recordOf(root.verification ?? root.result ?? payload);
      setAuditVerification({
        valid: raw.valid === true || raw.ok === true || raw.match === true,
        manifestSha256: textOf(raw.manifest_sha256 ?? raw.expected_sha256 ?? raw.expected),
        recomputedSha256: textOf(raw.recomputed_sha256 ?? raw.actual_sha256 ?? raw.recomputed ?? raw.actual ?? raw.sha256),
        message: textOf(raw.message ?? raw.detail ?? raw.error),
      });
    } catch (cause) {
      actionError(cause, "审核包复算失败");
    } finally {
      setWorking(false);
    }
  };

  const refreshProjections = async () => {
    if (!base || working) return;
    setWorking(true);
    setError("");
    try {
      setProjection(projectionFrom(await apiFetch<unknown>(`${base}/projections`, { method: "POST" })));
      setNotice("只读投影已从对象存储重建；投影内容不会反向修改权威记录。");
    } catch (cause) {
      actionError(cause, "重建只读投影失败");
    } finally {
      setWorking(false);
    }
  };

  const openAiPanel = () => {
    const next = !aiOpen;
    setAiOpen(next);
    setAiNotice("");
    if (next) {
      const preferred = selected?.kind ?? newKind;
      setAiKind(AI_KINDS.includes(preferred) ? preferred : "Requirement");
      setAiTitle(selected ? `${selected.title}（AI 候选）` : "");
      setAiContext("");
    }
  };

  const tabs: Array<{ key: WorkbenchTab; label: string }> = [
    { key: "editor", label: "对象与评审" },
    { key: "trace", label: "追溯与影响" },
    { key: "tests", label: "TestRun" },
    { key: "baselines", label: "基线" },
    { key: "defects", label: "缺陷" },
    { key: "aspice", label: "ASPICE" },
    { key: "audit", label: "审核包" },
  ];

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="lg" className="h-[92vh] w-[min(97vw,1480px)] max-w-none max-h-[92vh] gap-3 overflow-hidden p-4">
        <DialogHeader className="shrink-0 pr-8">
          <DialogTitle className="flex items-center gap-2">
            <ShieldAlert className="h-5 w-5 text-[#f59e0b]" />
            证据治理工作台
            <span className="rounded-full border border-[#f59e0b]/30 bg-[#f59e0b]/10 px-2 py-0.5 text-[10px] font-normal text-[#fbbf24]">
              异常优先
            </span>
          </DialogTitle>
          <DialogDescription className="text-[11px] leading-relaxed text-[#64748b]">
            AI 仅生成候选；机器校验只报告发现，不是批准；最终合规明确由人判断并保留意见。
          </DialogDescription>
        </DialogHeader>

        {!projectId ? (
          <EmptyState testId="workbench-no-project">请先选择一个工程，再进入证据治理工作台。</EmptyState>
        ) : (
          <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-hidden lg:grid-cols-[320px_minmax(0,1fr)]" data-testid="evidence-workbench">
            <aside className="flex min-h-0 flex-col gap-2 overflow-hidden rounded-lg border border-[#1e293b] bg-[#0b1020] p-2">
              <div className="flex shrink-0 items-center justify-between px-1">
                <div className="flex items-center gap-2 text-[11px] font-semibold text-[#e2e8f0]">
                  <AlertTriangle className="h-3.5 w-3.5 text-[#f59e0b]" />
                  异常队列
                  <span className={`rounded-full px-1.5 py-0.5 text-[10px] ${exceptionCount ? "bg-[#7f1d1d] text-[#fca5a5]" : "bg-[#1e293b] text-[#94a3b8]"}`}>
                    {exceptionCount}
                  </span>
                </div>
                <button type="button" onClick={() => void loadOverview()} disabled={loading} title="刷新异常与对象" data-testid="workbench-reload" className="text-[#64748b] hover:text-white disabled:opacity-40">
                  {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                </button>
              </div>

              <div className="max-h-[38%] shrink-0 space-y-1 overflow-y-auto pr-1 scrollbar-dark" data-testid="exception-queue">
                {queue.map((group) => (
                  <section key={group.key} data-testid={`exception-group-${group.key}`} className={`rounded border px-2 py-1 ${group.items.length ? "border-[#7f1d1d]/60 bg-[#7f1d1d]/5" : "border-[#1e293b]"}`}>
                    <div className="flex items-center gap-1.5 text-[10px]">
                      <span className={group.items.length ? "text-[#fca5a5]" : "text-[#64748b]"}>{group.label}</span>
                      <span className="ml-auto tabular-nums text-[#64748b]">{group.items.length}</span>
                    </div>
                    {group.items.length > 0 && (
                      <div className="mt-1 space-y-1">
                        {group.items.map((item, index) => (
                          <button
                            key={`${group.key}-${item.objectId}-${index}`}
                            type="button"
                            onClick={() => item.objectId && locateObject(item.objectId)}
                            disabled={!item.objectId}
                            data-testid={item.objectId ? `exception-locate-${item.objectId}` : `exception-global-${group.key}`}
                            className={`w-full rounded border px-1.5 py-1 text-left hover:border-[#f59e0b]/50 hover:bg-[#111827] disabled:cursor-not-allowed disabled:opacity-70 ${selectedId === item.objectId && item.objectId ? "border-[#f59e0b]/50 bg-[#f59e0b]/5" : "border-[#1e293b]"}`}
                          >
                            <span className="flex items-center gap-1">
                              <span className="min-w-0 flex-1 truncate text-[11px] text-[#e2e8f0]">{item.title || item.objectId || item.message || "全局证据异常"}</span>
                              {item.severity && <span data-testid={`exception-level-${group.key}`} className={`shrink-0 rounded px-1 text-[9px] ${item.severity === "BLOCKING" ? "bg-[#7f1d1d] text-[#fca5a5]" : item.severity === "PENDING" ? "bg-[#78350f] text-[#fbbf24]" : "bg-[#1e293b] text-[#94a3b8]"}`}>{item.severity}</span>}
                              <span className="shrink-0 text-[9px] text-[#fbbf24]">{item.objectId ? "定位" : "工程级"}</span>
                            </span>
                            <span className="mt-0.5 block truncate font-mono text-[9px] text-[#64748b]">
                              {item.objectId || "project scope"}{item.revision ? ` · rev ${item.revision}` : ""}{item.status ? ` · ${item.status}` : ""}
                            </span>
                            {item.message && <span className="mt-0.5 block truncate text-[9px] text-[#94a3b8]" title={item.message}>{item.message}</span>}
                          </button>
                        ))}
                      </div>
                    )}
                  </section>
                ))}
                {!loading && exceptionCount === 0 && (
                  <div className="px-2 py-1 text-[10px] text-[#64748b]">当前十类异常均为空；这不代表合规通过。</div>
                )}
              </div>

              <section className="max-h-28 shrink-0 space-y-1 overflow-y-auto border-t border-[#1e293b] pt-2 scrollbar-dark" data-testid="workbench-notifications">
                <div className="text-[10px] font-semibold text-[#94a3b8]">项目内任务通知（{notifications.length}）</div>
                {notifications.slice(0, 8).map((item) => (
                  <button key={item.id} type="button" data-testid={`notification-${item.id}`} onClick={() => locateObject(item.objectId)} className="block w-full rounded px-1.5 py-1 text-left text-[10px] text-[#94a3b8] hover:bg-[#111827]">
                    <span className="block truncate">{item.message}</span>
                    <span className="block truncate font-mono text-[9px] text-[#64748b]">{item.objectId} · 仅打开材料</span>
                  </button>
                ))}
                {notifications.length === 0 && <div className="text-[10px] text-[#64748b]">暂无当前角色的任务通知；未配置邮件或 IM 外发。</div>}
              </section>

              <div className="grid shrink-0 grid-cols-[1fr_auto] gap-1 border-t border-[#1e293b] pt-2">
                <select aria-label="新建对象类型" value={newKind} onChange={(event) => setNewKind(event.target.value)} className={SELECT_CLASS}>
                  {KINDS.map((kind) => <option key={kind} value={kind}>{kind}</option>)}
                </select>
                <Button size="sm" variant="outline" onClick={() => void createBlank()} disabled={working} className="h-8 border-[#1e293b] text-[11px] text-[#94a3b8]">
                  <Plus className="h-3 w-3" />空白对象
                </Button>
              </div>

              <div className="grid shrink-0 grid-cols-2 gap-1" data-testid="workproduct-filters">
                <select aria-label="对象类型筛选" data-testid="workproduct-kind-filter" value={kindFilter} onChange={(event) => setKindFilter(event.target.value)} className={SELECT_CLASS}>
                  <option value="all">全部类型</option>
                  {filterKindOptions.map((kind) => <option key={kind} value={kind}>{kind}</option>)}
                </select>
                <select aria-label="对象状态筛选" data-testid="workproduct-status-filter" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)} className={SELECT_CLASS}>
                  <option value="all">全部状态</option>
                  {statusOptions.map((status) => <option key={status} value={status}>{status}</option>)}
                </select>
              </div>

              <div className="flex min-h-0 flex-1 flex-col">
                <PanelTitle aside={<span>{filteredWorkproducts.length}/{workproducts.length}</span>}>对象列表</PanelTitle>
                <div className="min-h-0 flex-1 space-y-1 overflow-y-auto pr-1 scrollbar-dark" data-testid="workproduct-list">
                  {!loading && filteredWorkproducts.length === 0 && (
                    <EmptyState testId="workproduct-empty">{workproducts.length ? "当前筛选条件下没有对象。" : "暂无工作产物，可新建空白对象或生成 AI 候选。"}</EmptyState>
                  )}
                  {filteredWorkproducts.map((item) => (
                    <button key={item.id} type="button" onClick={() => locateObject(item.id)} data-testid={`workproduct-row-${item.id}`} className={`w-full rounded-md border px-2 py-1.5 text-left ${selectedId === item.id ? "border-[#1677ff]/60 bg-[#1677ff]/10" : "border-[#1e293b] hover:bg-[#111827]"}`}>
                      <span className="flex items-center gap-1.5">
                        <span className="rounded bg-[#1e293b] px-1 py-0.5 text-[9px] text-[#94a3b8]">{item.kind}</span>
                        <StatusPill status={item.status} />
                        <span className="ml-auto text-[9px] tabular-nums text-[#64748b]">rev {item.revision}</span>
                      </span>
                      <span className="mt-1 block truncate text-[11px] text-[#e2e8f0]">{item.title}</span>
                      <span className="mt-0.5 block truncate font-mono text-[9px] text-[#475569]">{item.id}</span>
                    </button>
                  ))}
                </div>
              </div>
            </aside>

            <main className="flex min-h-0 min-w-0 flex-col overflow-hidden rounded-lg border border-[#1e293b] bg-[#0d111f]">
              <div className="flex shrink-0 items-center gap-0.5 overflow-x-auto border-b border-[#1e293b] px-2 scrollbar-dark" role="tablist" aria-label="证据治理视图">
                {tabs.map((item) => (
                  <button key={item.key} type="button" role="tab" aria-selected={tab === item.key} data-testid={`tab-${item.key}`} onClick={() => selectTab(item.key)} className={`shrink-0 border-b-2 px-2.5 py-2 text-[11px] ${tab === item.key ? "border-[#1677ff] text-[#e2e8f0]" : "border-transparent text-[#64748b] hover:text-[#cbd5e1]"}`}>
                    {item.label}
                  </button>
                ))}
                <Button size="sm" variant="outline" onClick={openAiPanel} data-testid="ai-open" className="ml-auto h-7 border-[#7c3aed]/40 text-[10px] text-[#c4b5fd] hover:bg-[#7c3aed]/10">
                  <Sparkles className="h-3 w-3" />AI 生成候选
                </Button>
              </div>

              {(error || notice) && (
                <div className="shrink-0 space-y-1 px-3 pt-2">
                  {error && <div role="alert" data-testid="workbench-error" className="rounded-md border border-[#ef4444]/30 bg-[#ef4444]/10 px-3 py-2 text-[11px] text-[#f87171]">{error}</div>}
                  {notice && <div role="status" data-testid="workbench-notice" className="rounded-md border border-[#1677ff]/30 bg-[#1677ff]/10 px-3 py-2 text-[11px] text-[#93c5fd]">{notice}</div>}
                </div>
              )}

              <div className="min-h-0 flex-1 overflow-y-auto p-3 scrollbar-dark">
                {aiOpen && (
                  <section className="mb-3 rounded-md border border-[#7c3aed]/30 bg-[#7c3aed]/5 p-3" data-testid="ai-panel">
                    <PanelTitle icon={<Bot className="h-3.5 w-3.5 text-[#a78bfa]" />} aside={<button type="button" onClick={() => setAiOpen(false)} className="text-[#64748b] hover:text-white">收起</button>}>AI 候选生成</PanelTitle>
                    <div id="ai-candidate-disclaimer" data-testid="ai-candidate-disclaimer" className="mb-2 rounded border border-[#f59e0b]/30 bg-[#f59e0b]/5 px-2 py-1.5 text-[10px] text-[#fbbf24]">
                      AI 仅生成候选，不自动送审或批准。编辑既有对象时会基于当前 rev 生成新候选 revision。
                    </div>
                    <div className="grid gap-2 md:grid-cols-[180px_1fr]">
                      <select aria-label="AI 对象类型" data-testid="ai-kind" value={aiKind} onChange={(event) => setAiKind(event.target.value)} className={SELECT_CLASS}>
                        {AI_KINDS.map((kind) => <option key={kind} value={kind}>{kind}</option>)}
                      </select>
                      <Input aria-label="AI 候选标题" data-testid="ai-title" value={aiTitle} onChange={(event) => setAiTitle(event.target.value)} placeholder="候选标题（必填）" className={INPUT_CLASS} />
                    </div>
                    <textarea aria-label="AI 项目上下文" data-testid="ai-context" value={aiContext} onChange={(event) => setAiContext(event.target.value)} placeholder="项目上下文、约束、输入证据与验收要求（必填）" className={`${TEXTAREA_CLASS} mt-2 h-24 overflow-y-auto`} />
                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      <Button size="sm" onClick={() => void generateCandidate()} disabled={working} data-testid="ai-generate" className="bg-[#7c3aed] text-white hover:bg-[#6d31d9]">
                        {working ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                        生成新候选 rev
                      </Button>
                      {selected && <span className="font-mono text-[10px] text-[#64748b]">object_id={selected.id} · expected_revision={selected.revision}</span>}
                    </div>
                    {aiNotice && <div data-testid="ai-candidate-notice" className="mt-2 rounded border border-[#a78bfa]/30 bg-[#111827] px-2 py-1.5 text-[11px] text-[#c4b5fd]">{aiNotice}</div>}
                  </section>
                )}

                {tab === "editor" && (
                  detailLoading && !selected ? (
                    <div className="flex items-center justify-center gap-2 py-16 text-xs text-[#64748b]"><Loader2 className="h-4 w-4 animate-spin" />加载对象完整正文…</div>
                  ) : !selected ? (
                    <EmptyState testId="workproduct-detail-empty">从异常队列或对象列表定位一个对象，查看并编辑完整正文。</EmptyState>
                  ) : (
                    <div className="space-y-3" data-testid="workproduct-editor">
                      <section className="rounded-md border border-[#1e293b] bg-[#0b1020] p-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="rounded bg-[#1e293b] px-2 py-1 text-[10px] text-[#94a3b8]">{selected.kind}</span>
                          <StatusPill status={selected.status} />
                          <span data-testid="workproduct-revision" className="font-mono text-[11px] tabular-nums text-[#93c5fd]">rev {selected.revision}</span>
                          {isAiCandidate && <span className="rounded-full border border-[#a78bfa]/40 px-2 py-0.5 text-[10px] text-[#c4b5fd]">AI 候选 · 未获人工批准</span>}
                          <span className="ml-auto font-mono text-[10px] text-[#64748b]">{selected.id}</span>
                          <Button size="sm" variant="outline" onClick={() => void loadDetail(selected.id)} disabled={detailLoading} className="h-7 border-[#1e293b] text-[10px] text-[#94a3b8]">
                            <RefreshCw className={`h-3 w-3 ${detailLoading ? "animate-spin" : ""}`} />刷新对象
                          </Button>
                        </div>
                        <Input aria-label="对象标题" data-testid="workproduct-title" value={draftTitle} onChange={(event) => setDraftTitle(event.target.value)} className={`${INPUT_CLASS} mt-3 h-9 text-sm font-semibold`} />
                        <label htmlFor="workproduct-content" className="mb-1 mt-3 flex items-center justify-between text-[10px] text-[#64748b]">
                          <span>完整正文（长文可在编辑区滚动，不会截断）</span>
                          <span>{draftContent.length.toLocaleString("zh-CN")} 字符{dirty ? " · 未保存" : ""}</span>
                        </label>
                        <textarea id="workproduct-content" aria-label="完整正文" data-testid="workproduct-content" value={draftContent} onChange={(event) => setDraftContent(event.target.value)} spellCheck={false} className={`${TEXTAREA_CLASS} h-[42vh] min-h-[280px] overflow-y-auto whitespace-pre-wrap`} />
                        <div className="mt-2 flex flex-wrap items-center gap-2">
                          <Button size="sm" onClick={() => void patchObject(draftMetadata, "已保存 rev {rev}；后续操作将携带新 revision。 ")} disabled={working || !dirty} data-testid="workproduct-save" className="bg-[#1677ff] text-white hover:bg-[#1677ff]/90">
                            {working ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}保存完整正文
                          </Button>
                          <Button size="sm" variant="outline" onClick={() => void submitForReview()} disabled={working || dirty} data-testid="workproduct-submit-review" className="border-[#1677ff]/40 text-[#93c5fd] hover:bg-[#1677ff]/10">
                            <Send className="h-3.5 w-3.5" />送审（等待人工决定）
                          </Button>
                          <span className="text-[10px] text-[#64748b]">保存与送审均携带 expected_revision={selected.revision}</span>
                        </div>
                      </section>

                      <section className="rounded-md border border-[#1e293b] p-3" data-testid="machine-check-panel">
                        <PanelTitle icon={<ShieldCheck className="h-3.5 w-3.5" />} aside={<Button size="sm" variant="outline" onClick={() => void runMachineCheck()} disabled={working} data-testid="machine-check-run" className="h-6 border-[#1e293b] text-[10px] text-[#94a3b8]"><Play className="h-3 w-3" />运行机器校验</Button>}>机器校验发现</PanelTitle>
                        <div className="mb-2 text-[10px] text-[#fbbf24]">机器校验不是批准；PASS 也不能替代下方的人工评审意见。</div>
                        {!machineCheck ? (
                          <EmptyState>尚未提交机器校验。</EmptyState>
                        ) : (
                          <div className="space-y-1.5">
                            <div className="flex flex-wrap items-center gap-2 text-[10px] text-[#64748b]">
                              <StatusPill status={machineCheck.status} testId="machine-check-status" />
                              <span>{machineCheck.id || "machine-check"}</span>
                              {machineCheck.revision && <span>checked rev {machineCheck.revision}</span>}
                              <span>发现 {machineCheck.findings.length} 条</span>
                            </div>
                            {machineCheck.findings.length === 0 ? (
                              <EmptyState>本次校验没有发现；仍需人工评审，不构成合规结论。</EmptyState>
                            ) : machineCheck.findings.map((finding, index) => (
                              <div key={`${finding.id}-${index}`} data-testid={`machine-finding-${finding.id}`} className="rounded border border-[#ef4444]/20 bg-[#ef4444]/5 px-2 py-1.5">
                                <div className="flex flex-wrap items-center gap-2 text-[10px]">
                                  <span className="rounded bg-[#ef4444]/15 px-1.5 py-0.5 text-[#fca5a5]">{finding.severity}</span>
                                  {finding.code && <span className="font-mono text-[#e2e8f0]">{finding.code}</span>}
                                  {finding.status && <StatusPill status={finding.status} />}
                                  {(finding.path || finding.line) && <span className="ml-auto font-mono text-[#64748b]">{finding.path}{finding.line ? `:${finding.line}` : ""}</span>}
                                </div>
                                <div className="mt-1 text-[11px] leading-relaxed text-[#cbd5e1]">{finding.message}</div>
                              </div>
                            ))}
                          </div>
                        )}
                      </section>

                      <section className="rounded-md border border-[#f59e0b]/30 bg-[#f59e0b]/5 p-3" data-testid="human-review-panel">
                        <PanelTitle icon={<UserCheck className="h-3.5 w-3.5 text-[#fbbf24]" />}>人工评审决定</PanelTitle>
                        <label htmlFor="review-comment" className="text-[10px] font-semibold text-[#fbbf24]">评审意见（批准或退回均必填）</label>
                        <textarea id="review-comment" aria-label="人工评审意见" data-testid="review-comment" value={reviewComment} onChange={(event) => setReviewComment(event.target.value)} placeholder="说明人工核验范围、依据、遗留风险或退回原因；不得仅写“机器通过”。" className={`${TEXTAREA_CLASS} mt-1 h-20 overflow-y-auto font-sans`} />
                        <div className="mt-2 flex flex-wrap items-center gap-2">
                          <Button size="sm" onClick={() => void review("APPROVED")} disabled={working || !reviewComment.trim()} data-testid="review-approve" className="bg-[#10b981] text-white hover:bg-[#10b981]/90"><CheckCircle2 className="h-3.5 w-3.5" />人工批准（本人决定）</Button>
                          <Button size="sm" variant="outline" onClick={() => void review("REJECTED")} disabled={working || !reviewComment.trim()} data-testid="review-reject" className="border-[#ef4444]/40 text-[#f87171] hover:bg-[#ef4444]/10"><XCircle className="h-3.5 w-3.5" />人工退回（本人决定）</Button>
                          <span className="text-[10px] text-[#64748b]">提交前 window.confirm 二次确认；最终决定由人负责。</span>
                        </div>
                        {selected.reviews.map((review, index) => {
                          const signature = recordOf(review.decision_signature);
                          const signed = Boolean(textOf(signature.signature));
                          const status = signed ? "signed" : textOf(signature.status) || "unsigned";
                          const reason = textOf(signature.reason) || (signed ? "" : "未记录决策签名");
                          return (
                            <div key={textOf(review.id) || `review-${index}`} data-testid={`review-signature-${textOf(review.id) || `review-${index}`}`} className={`mt-2 rounded border px-2 py-1.5 text-[10px] ${signed ? "border-[#1e293b] text-[#94a3b8]" : "border-[#f59e0b]/40 text-[#fbbf24]"}`}>
                              决策签名：{status}{signed ? "（已记录，仍需独立验签）" : ""}
                              {reason && <span className="mt-0.5 block">原因：{reason}</span>}
                            </div>
                          );
                        })}
                      </section>

                      <section className="rounded-md border border-[#f59e0b]/25 p-3" data-testid="sod-exemption-panel">
                        <PanelTitle icon={<ShieldAlert className="h-3.5 w-3.5 text-[#fbbf24]" />}>SoD 豁免登记（仅 admin）</PanelTitle>
                        <div className="mb-2 text-[10px] leading-relaxed text-[#fbbf24]">仅用于组织明确允许的兼任；范围固定为当前对象、rev {selected.revision} 与作者，不绕过签名、证据或基线门禁。</div>
                        <div className="grid gap-2 md:grid-cols-2">
                          <Input aria-label="SoD 豁免作者" data-testid="sod-exemption-author" value={sodAuthor} onChange={(event) => setSodAuthor(event.target.value)} placeholder="作者 identity（须与 created_by 一致）" className={INPUT_CLASS} />
                          <Input aria-label="SoD 豁免有效期" data-testid="sod-exemption-expires" value={sodExpires} onChange={(event) => setSodExpires(event.target.value)} placeholder="未来 ISO-8601，含时区" className={INPUT_CLASS} />
                        </div>
                        <textarea aria-label="SoD 豁免理由" data-testid="sod-exemption-reason" value={sodReason} onChange={(event) => setSodReason(event.target.value)} placeholder="必填：组织为何需要同一人兼任" className={`${TEXTAREA_CLASS} mt-2 h-16 overflow-y-auto font-sans`} />
                        <Button size="sm" variant="outline" onClick={() => void registerSodExemption()} disabled={working || !sodAuthor.trim() || !sodExpires.trim() || !sodReason.trim()} data-testid="sod-exemption-register" className="mt-2 border-[#f59e0b]/40 text-[#fbbf24]">登记限时豁免</Button>
                        {sodNotice && <div data-testid="sod-exemption-notice" className="mt-2 rounded border border-[#f59e0b]/30 px-2 py-1 text-[10px] text-[#fbbf24]">{sodNotice}</div>}
                      </section>
                    </div>
                  )
                )}

                {tab === "trace" && (
                  !selectedId ? <EmptyState>先定位一个对象，再查看双向追溯与 descendants 影响。</EmptyState> : (
                    <div className="space-y-3" data-testid="trace-view">
                      <section className="rounded-md border border-[#1e293b] p-3">
                        <PanelTitle icon={<GitBranch className="h-3.5 w-3.5" />} aside={<Button size="sm" variant="ghost" onClick={() => void loadTrace()} disabled={traceLoading} className="h-6 text-[#94a3b8]"><RefreshCw className={`h-3 w-3 ${traceLoading ? "animate-spin" : ""}`} />刷新</Button>}>双向追溯 · {selectedId}</PanelTitle>
                        <div className="flex flex-wrap gap-2">
                          <Input aria-label="追溯目标对象 ID" data-testid="trace-target" value={traceTarget} onChange={(event) => setTraceTarget(event.target.value)} placeholder="目标对象 ID" className={`${INPUT_CLASS} max-w-sm flex-1`} />
                          <Button size="sm" variant="outline" disabled={!traceTarget.trim() || working} onClick={() => void mutateTrace(selectedId, traceTarget.trim(), "POST")} data-testid="trace-add-downstream" className="border-[#1e293b] text-[#94a3b8]">添加为下游</Button>
                          <Button size="sm" variant="outline" disabled={!traceTarget.trim() || working} onClick={() => void mutateTrace(traceTarget.trim(), selectedId, "POST")} data-testid="trace-add-upstream" className="border-[#1e293b] text-[#94a3b8]">添加为上游</Button>
                        </div>
                      </section>
                      {traceLoading ? <div className="flex items-center gap-2 text-xs text-[#64748b]"><Loader2 className="h-4 w-4 animate-spin" />加载追溯、版本漂移与影响…</div> : (
                        <>
                          <div className="grid gap-3 xl:grid-cols-2">
                            <RelationPanel title="上游（被当前对象追溯）" rows={trace.upstream} direction="upstream" selectedId={selectedId} onLocate={locateObject} onDelete={(row) => void mutateTrace(row.sourceId || row.objectId, row.targetId || selectedId, "DELETE")} />
                            <RelationPanel title="下游（追溯当前对象）" rows={trace.downstream} direction="downstream" selectedId={selectedId} onLocate={locateObject} onDelete={(row) => void mutateTrace(row.sourceId || selectedId, row.targetId || row.objectId, "DELETE")} />
                          </div>
                          <section className="rounded-md border border-[#f59e0b]/30 p-3">
                            <PanelTitle icon={<AlertTriangle className="h-3.5 w-3.5 text-[#fbbf24]" />}>版本漂移（{trace.drift.length}）</PanelTitle>
                            {trace.drift.length === 0 ? <EmptyState>未报告版本漂移；空结果不是合规批准。</EmptyState> : <RelationRows rows={trace.drift} onLocate={locateObject} />}
                          </section>
                          <section className="rounded-md border border-[#1e293b] p-3" data-testid="impact-view">
                            <PanelTitle icon={<GitBranch className="h-3.5 w-3.5" />}>影响 descendants（{impact.length}）</PanelTitle>
                            {impact.length === 0 ? <EmptyState>没有 descendants 影响项。</EmptyState> : <RelationRows rows={impact} onLocate={locateObject} />}
                            {impact.length > 0 && (
                              <div className="mt-2 grid grid-cols-[1fr_1.5fr_auto] gap-1" data-testid="impact-exclusion-form">
                                <select aria-label="影响排除对象" value={impactTarget} onChange={(event) => setImpactTarget(event.target.value)} className={SELECT_CLASS}>
                                  <option value="">选择影响项</option>
                                  {impact.map((item) => <option key={item.objectId} value={item.objectId}>{item.objectId}</option>)}
                                </select>
                                <Input aria-label="影响排除理由" value={impactReason} onChange={(event) => setImpactReason(event.target.value)} placeholder="必填：为何经评审不受影响" className="h-8 border-[#1e293b] bg-[#0f172a] text-[11px]" />
                                <Button type="button" size="sm" variant="outline" onClick={() => void excludeImpact()} disabled={working || !impactTarget || !impactReason.trim()} className="h-8 border-[#1e293b] text-[10px]">记录排除</Button>
                              </div>
                            )}
                            {impactExclusions.length > 0 && (
                              <div className="mt-2 space-y-1" data-testid="impact-exclusions">
                                {impactExclusions.map((item) => (
                                  <div key={`${item.targetId}-${item.recordedAt}`} className="rounded border border-[#1e293b] px-2 py-1 text-[10px]">
                                    <span className={item.active ? "text-[#fbbf24]" : "text-[#64748b]"}>{item.active ? "当前排除" : "已随新修订失效"}</span>
                                    <span className="ml-2 font-mono text-[#94a3b8]">{item.targetId}</span>
                                    <span className="ml-2 text-[#94a3b8]">{item.reason} · {item.actorId}</span>
                                  </div>
                                ))}
                              </div>
                            )}
                          </section>
                          <section className="rounded-md border border-[#1e293b] p-3">
                            <PanelTitle icon={<FileText className="h-3.5 w-3.5" />}>对象事件（{events.length}）</PanelTitle>
                            {events.length === 0 ? <EmptyState>暂无事件记录。</EmptyState> : <div className="space-y-1">{events.map((event) => <div key={event.id} className="grid gap-1 rounded border border-[#1e293b] px-2 py-1.5 text-[10px] md:grid-cols-[140px_160px_1fr]"><span className="text-[#64748b]">{fmtTime(event.created_at)}</span><span className="font-mono text-[#93c5fd]">{event.action}{event.revision ? ` · rev ${event.revision}` : ""}{event.actor ? ` · ${event.actor}` : ""}</span><span className="text-[#94a3b8]">{event.message || "—"}</span></div>)}</div>}
                          </section>
                        </>
                      )}
                    </div>
                  )
                )}

                {tab === "tests" && (
                  <div className="space-y-3" data-testid="test-run-view">
                    <section className="rounded-md border border-[#1e293b] p-3">
                      <PanelTitle icon={<FlaskConical className="h-3.5 w-3.5" />}>执行 TestCase → TestRun</PanelTitle>
                      <div className="grid gap-2 md:grid-cols-[1fr_120px]">
                        <Input aria-label="TestCase 对象 ID" list="evidence-test-cases" data-testid="test-case-id" value={testCaseId} onChange={(event) => setTestCaseId(event.target.value)} placeholder="TestCase 对象 ID" className={INPUT_CLASS} />
                        <datalist id="evidence-test-cases">{testCases.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</datalist>
                        <Input aria-label="执行超时秒数" data-testid="test-timeout" type="number" min="1" value={timeoutInput} onChange={(event) => setTimeoutInput(event.target.value)} className={INPUT_CLASS} />
                      </div>
                      <label htmlFor="test-argv" className="mb-1 mt-3 block text-[10px] text-[#64748b]">argv：JSON 字符串数组，或每行一个参数；不会拼接 shell 命令</label>
                      <textarea id="test-argv" aria-label="TestRun argv" data-testid="test-argv" value={argvInput} onChange={(event) => setArgvInput(event.target.value)} placeholder={'["pytest","-q","tests/test_a.py"]\n或\npytest\n-q\ntests/test_a.py'} className={`${TEXTAREA_CLASS} h-28 overflow-y-auto`} />
                      <Button size="sm" onClick={() => void executeTest()} disabled={testRunning} data-testid="test-execute" className="mt-2 bg-[#1677ff] text-white hover:bg-[#1677ff]/90">
                        {testRunning ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}执行并读取原始日志
                      </Button>
                    </section>
                    {testRun && (
                      <section className="rounded-md border border-[#1e293b] p-3" data-testid="test-run-result">
                        <div className="flex flex-wrap items-center gap-2">
                          <StatusPill status={testRun.status} testId="test-run-status" />
                          <span className="font-mono text-xs text-[#e2e8f0]">{testRun.id}</span>
                          <span className="text-[11px] text-[#94a3b8]">exit code {testRun.exit_code ?? "—"}</span>
                          <span className="font-mono text-[10px] text-[#64748b]">SHA {testRun.sha256 || "—"}</span>
                          <span className="rounded border border-[#f59e0b]/40 px-1.5 py-0.5 font-mono text-[10px] text-[#fbbf24]">execution_mode={testRun.execution_mode}</span>
                        </div>
                        <div className="mt-1 text-[10px] text-[#64748b]">状态、exit code 与 SHA 来自本次 TestRun 记录；SKIPPED / NOT_RUN 不会显示为 PASS。</div>
                        {testRun.execution_mode !== "REAL" && <div className="mt-1 text-[10px] text-[#fbbf24]">非 REAL 执行不代表验证完成，不得作为真实验证证据进入基线。</div>}
                        <div className="mt-2 flex flex-wrap gap-3 text-[10px] text-[#94a3b8]">
                          <span data-testid="coverage-measurement">覆盖率：{coverageMeasured ? "已采集报告（详见原件）" : "未测量"}</span>
                          <span data-testid="static-analysis-measurement">静态分析：{staticAnalysisMeasured ? "已采集报告（详见原件）" : "未测量"}</span>
                        </div>
                      </section>
                    )}
                    {rawLogs.map((log) => <RawLogView key={log.stream} log={log} />)}
                    {!testRun && !testRunning && <EmptyState>尚未执行 TestRun。执行后会分别显示 stdout、stderr 与 execution 原始流。</EmptyState>}
                  </div>
                )}

                {tab === "baselines" && (
                  <div className="space-y-3" data-testid="evidence-baseline-view">
                    <section className="rounded-md border border-[#1e293b] p-3">
                      <PanelTitle icon={<Plus className="h-3.5 w-3.5" />}>创建配置基线</PanelTitle>
                      <div className="flex flex-wrap gap-2">
                        <Input aria-label="基线名称" data-testid="evidence-baseline-name" value={baselineName} onChange={(event) => setBaselineName(event.target.value)} placeholder="基线名称（必填）" className={`${INPUT_CLASS} max-w-sm flex-1`} />
                        <Button size="sm" onClick={() => void createBaseline()} disabled={working} data-testid="evidence-baseline-create" className="bg-[#1677ff] text-white"><Layers className="h-3.5 w-3.5" />冻结所选成员</Button>
                      </div>
                      <div className="mt-2 text-[10px] text-[#64748b]">仅可选择当前为人工 APPROVED 的对象；AI 候选、DRAFT、STALE 与机器通过状态均不可冻结。</div>
                      <div className="mt-2 max-h-36 space-y-1 overflow-y-auto rounded border border-[#1e293b] p-2 scrollbar-dark" data-testid="baseline-member-selector">
                        {baselineCandidates.length === 0 ? <span className="text-[10px] text-[#64748b]">暂无人工 APPROVED 对象。先完成机器校验、送审和人工批准。</span> : baselineCandidates.map((item) => (
                          <label key={item.id} data-testid={`baseline-member-${item.id}`} className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 text-[10px] hover:bg-[#111827]">
                            <input type="checkbox" checked={baselineMemberIds.includes(item.id)} onChange={(event) => setBaselineMemberIds((current) => event.target.checked ? [...current, item.id] : current.filter((id) => id !== item.id))} className="accent-[#1677ff]" />
                            <span className="text-[#34d399]">APPROVED</span>
                            <span className="min-w-0 flex-1 truncate text-[#e2e8f0]">{item.title}</span>
                            <span className="font-mono text-[#64748b]">{item.id} · rev {item.revision}</span>
                          </label>
                        ))}
                      </div>
                    </section>
                    <div className="grid gap-3 xl:grid-cols-2">
                      <section className="rounded-md border border-[#1e293b] p-3">
                        <PanelTitle aside={<button type="button" onClick={() => void loadBaselines()} className="text-[#94a3b8]"><RefreshCw className={`h-3 w-3 ${baselineLoading ? "animate-spin" : ""}`} /></button>}>基线（{baselines.length}）</PanelTitle>
                        {baselines.length === 0 ? <EmptyState>{baselineLoading ? "正在加载基线…" : "暂无基线。"}</EmptyState> : <div className="space-y-1">{baselines.map((baseline) => <button key={baseline.id} type="button" onClick={() => void loadBaselineDetail(baseline.id)} data-testid={`evidence-baseline-${baseline.id}`} className={`w-full rounded border px-2 py-1.5 text-left ${baselineId === baseline.id ? "border-[#1677ff]/50 bg-[#1677ff]/10" : "border-[#1e293b]"}`}><span className="flex items-center gap-2 text-[11px] text-[#e2e8f0]"><span className="font-mono">{baseline.name || baseline.id}</span>{baseline.label && <span className="rounded bg-[#1e293b] px-1 text-[#94a3b8]">{baseline.label}</span>}<span className="ml-auto text-[#64748b]">成员 {baseline.member_count}</span></span><span className="mt-1 block truncate font-mono text-[9px] text-[#64748b]">record SHA {baseline.manifest_sha256 || "—"}</span></button>)}</div>}
                      </section>
                      <section className="rounded-md border border-[#1e293b] p-3" data-testid="baseline-members">
                        <PanelTitle>基线成员{selectedBaselineName(baselineDetail)}</PanelTitle>
                        {baselineDetail?.sodWarnings.map((warning) => <div key={warning.code} data-testid="baseline-sod-warning" className="mb-2 rounded border border-[#f59e0b]/40 bg-[#f59e0b]/5 px-2 py-1.5 text-[10px] text-[#fbbf24]">SoD 提示：{warning.message} 此提示不构成自动放行。</div>)}
                        {!baselineDetail ? <EmptyState>点击基线查看固定 revision 的成员与内容 SHA。</EmptyState> : baselineDetail.members.length === 0 ? <EmptyState>该基线没有成员。</EmptyState> : <div className="max-h-64 space-y-1 overflow-y-auto scrollbar-dark">{baselineDetail.members.map((member) => <div key={member.id} className="rounded border border-[#1e293b] px-2 py-1.5"><button type="button" onClick={() => locateObject(member.id)} className="text-left text-[11px] text-[#93c5fd] hover:underline">{member.title || member.id}</button><div className="mt-0.5 font-mono text-[9px] text-[#64748b]">{member.id} · {member.kind || "Object"} · rev {member.revision ?? "—"}</div><div className="mt-0.5 break-all font-mono text-[9px] text-[#475569]">SHA {member.sha256 || "—"}</div></div>)}</div>}
                      </section>
                    </div>
                    <section className="rounded-md border border-[#1e293b] p-3">
                      <PanelTitle icon={<FileDiff className="h-3.5 w-3.5" />}>基线 diff</PanelTitle>
                      <div className="flex flex-wrap items-center gap-2">
                        <select aria-label="diff 起点基线" value={baselineFrom} onChange={(event) => setBaselineFrom(event.target.value)} className={SELECT_CLASS}><option value="">起点基线</option>{baselines.map((item) => <option key={item.id} value={item.id}>{item.name || item.id}</option>)}</select>
                        <span className="text-[#64748b]">→</span>
                        <select aria-label="diff 终点基线" value={baselineTo} onChange={(event) => setBaselineTo(event.target.value)} className={SELECT_CLASS}><option value="">终点基线</option>{baselines.map((item) => <option key={item.id} value={item.id}>{item.name || item.id}</option>)}</select>
                        <Button size="sm" variant="outline" onClick={() => void compareBaselines()} disabled={baselineLoading || baselines.length < 2} data-testid="evidence-baseline-diff" className="border-[#1e293b] text-[#94a3b8]">比对成员与 SHA</Button>
                      </div>
                      {baselineDiff && <div className="mt-3 space-y-2" data-testid="evidence-baseline-diff-result"><div className="text-[11px] text-[#94a3b8]">{baselineDiff.from} → {baselineDiff.to} · 新增 {baselineDiff.added.length} · 删除 {baselineDiff.removed.length} · 修改 {baselineDiff.modified.length}</div><DiffGroup title="新增" rows={baselineDiff.added} /><DiffGroup title="删除" rows={baselineDiff.removed} /><DiffGroup title="修改" rows={baselineDiff.modified} />{baselineDiff.added.length + baselineDiff.removed.length + baselineDiff.modified.length === 0 && <EmptyState>两个基线的成员与摘要一致。</EmptyState>}</div>}
                    </section>
                  </div>
                )}

                {tab === "defects" && (
                  <div className="space-y-3" data-testid="defect-view">
                    <section className="rounded-md border border-[#1e293b] p-3">
                      <PanelTitle icon={<Bug className="h-3.5 w-3.5 text-[#f87171]" />}>登记来源对象缺陷</PanelTitle>
                      <div className="grid gap-2 md:grid-cols-[1fr_1fr_140px]">
                        <Input aria-label="缺陷来源对象" data-testid="defect-source" value={defectSource} onChange={(event) => setDefectSource(event.target.value)} placeholder="source_id" className={INPUT_CLASS} />
                        <Input aria-label="缺陷标题" data-testid="defect-title" value={defectTitle} onChange={(event) => setDefectTitle(event.target.value)} placeholder="缺陷标题" className={INPUT_CLASS} />
                        <select aria-label="缺陷严重度" value={defectSeverity} onChange={(event) => setDefectSeverity(event.target.value)} className={SELECT_CLASS}>{SEVERITIES.map((severity) => <option key={severity} value={severity}>{severity}</option>)}</select>
                      </div>
                      <textarea aria-label="缺陷描述" data-testid="defect-description" value={defectDescription} onChange={(event) => setDefectDescription(event.target.value)} placeholder="缺陷现象、复现条件与影响" className={`${TEXTAREA_CLASS} mt-2 h-20 overflow-y-auto font-sans`} />
                      <Button size="sm" onClick={() => void createDefect()} disabled={working} data-testid="defect-create" className="mt-2 bg-[#ef4444] text-white"><Plus className="h-3.5 w-3.5" />创建缺陷</Button>
                    </section>
                    <section className="rounded-md border border-[#1e293b] p-3">
                      <PanelTitle>缺陷闭环（analyzed → resolved → verified → closed）</PanelTitle>
                      {defects.length === 0 ? <EmptyState>暂无缺陷。异常队列中的缺陷会在刷新对象列表后同步到这里。</EmptyState> : <div className="space-y-2">{defects.map((defect) => <div key={defect.id} data-testid={`defect-${defect.id}`} className="rounded border border-[#1e293b] px-2 py-2"><div className="flex flex-wrap items-center gap-2"><StatusPill status={defect.status} /><span className="rounded bg-[#ef4444]/10 px-1.5 py-0.5 text-[10px] text-[#fca5a5]">{defect.severity}</span><span className="text-[11px] font-semibold text-[#e2e8f0]">{defect.title}</span><button type="button" onClick={() => locateObject(defect.source_id)} className="ml-auto font-mono text-[10px] text-[#93c5fd] hover:underline">{defect.source_id}</button></div><div className="mt-1 whitespace-pre-wrap text-[11px] text-[#94a3b8]">{defect.description}</div><div className="mt-2 flex flex-wrap gap-1">{(DEFECT_TRANSITIONS[defect.status] ?? []).map((status) => <Button key={status} size="sm" variant="outline" onClick={() => void transitionDefect(defect, status)} disabled={working} data-testid={`defect-${defect.id}-${status}`} className="h-6 border-[#1e293b] text-[10px] text-[#94a3b8]">{DEFECT_ACTION_LABEL[status]}（{status}）</Button>)}{defect.status === "closed" && <span className="text-[10px] text-[#64748b]">已闭环；历史记录保留。</span>}</div></div>)}</div>}
                    </section>
                  </div>
                )}

                {tab === "aspice" && (
                  <div className="space-y-3" data-testid="aspice-view">
                    <section className="rounded-md border border-[#f59e0b]/30 bg-[#f59e0b]/5 p-3">
                      <div className="flex flex-wrap items-center gap-2"><ShieldAlert className="h-4 w-4 text-[#fbbf24]" /><span className="text-xs font-semibold text-[#e2e8f0]">ASPICE 证据覆盖，不是认证证书</span><span data-testid="aspice-certification" className="rounded-full border border-[#64748b]/40 px-2 py-0.5 font-mono text-[10px] text-[#94a3b8]">certification: false</span><Button size="sm" variant="ghost" onClick={() => void loadAspice()} disabled={aspiceLoading} className="ml-auto h-6 text-[#94a3b8]"><RefreshCw className={`h-3 w-3 ${aspiceLoading ? "animate-spin" : ""}`} />刷新覆盖</Button></div>
                      <p className="mt-1 text-[10px] text-[#64748b]">覆盖 profile 内全部过程域（含 SWE.1–SWE.6、SUP.8–SUP.10、MAN.3 及 SYS/HWE/MLE/ACQ/SPL/PIM/REU/VAL 等）；点击过程域可下钻到 BP 与具体证据，无证据的 BP 显示「无证据」而不是折叠为通过。覆盖率仅用于示范链路，不表示 176 个 BP 已全覆盖。</p>
                      {aspice && <p data-testid="aspice-summary" className="mt-1 text-[10px] text-[#94a3b8]">共 {aspice.processAreaCount} 个过程域 / {aspice.bpTotal} 个 BP，其中 {aspice.bpWithEvidenceTotal} 个找到证据；系统/硬件/机器学习过程域的证据模型尚未设计，仅登记声明文件是否存在。</p>}
                      <p data-testid="aspice-checks-note" className="mt-1 text-[10px] text-[#fbbf24]">BP 的 check 条目属于人工判断，机器未评估（checks_evaluated: false）；「有证据」只说明找到可复算的文件或受治理对象，不代表该 BP 已通过。</p>
                    </section>
                    {aspiceLoading && !aspice ? <div className="flex items-center gap-2 py-8 text-xs text-[#64748b]"><Loader2 className="h-4 w-4 animate-spin" />加载 ASPICE 覆盖与 gaps…</div> : aspice && <>
                      <div className="overflow-x-auto rounded-md border border-[#1e293b]"><table className="w-full text-left text-[11px]"><thead className="bg-[#0b1020] text-[#64748b]"><tr><th className="px-3 py-2 font-medium">过程域</th><th className="px-3 py-2 font-medium">状态</th><th className="px-3 py-2 font-medium">证据数</th><th className="px-3 py-2 font-medium">覆盖率</th><th className="px-3 py-2 font-medium">缺口</th></tr></thead><tbody>{aspice.rows.map((row) => (
                        <Fragment key={row.process}>
                          <tr data-testid={`aspice-row-${row.process}`} onClick={() => setExpandedProcess(expandedProcess === row.process ? null : row.process)} className="cursor-pointer border-t border-[#1e293b] hover:bg-[#0b1020]/60">
                            <td className="px-3 py-2 font-mono text-[#e2e8f0]">{expandedProcess === row.process ? "▾" : "▸"} {row.process}{row.bpCount > 0 && <span className="ml-1 text-[10px] text-[#64748b]">BP {row.bpCovered}/{row.bpCount}</span>}{row.evidenceModelLabel && <div data-testid={`aspice-model-${row.process}`} className={`mt-0.5 font-sans text-[10px] ${row.deferred ? "text-[#f87171]" : "text-[#64748b]"}`}>{row.evidenceModelLabel}</div>}</td>
                            <td className="px-3 py-2"><StatusPill status={row.status} /></td>
                            <td className="px-3 py-2 tabular-nums text-[#94a3b8]">{row.evidenceCount}</td>
                            <td className="px-3 py-2 tabular-nums text-[#94a3b8]">{row.coveragePct === null ? "未测量" : `${row.coveragePct}%`}</td>
                            <td className={`px-3 py-2 ${row.missing ? "text-[#fbbf24]" : "text-[#64748b]"}`}>{row.missing ? "存在 gap / 待补证据" : "未报告 gap"}</td>
                          </tr>
                          {expandedProcess === row.process && (
                            <tr data-testid={`aspice-bp-panel-${row.process}`}><td colSpan={5} className="bg-[#0b1020]/60 px-3 py-2">
                              {row.bps.length === 0 ? <div className="text-[11px] text-[#fbbf24]">未找到该过程域的 BP 定义文件；视图不会伪造 BP 清单。</div> : (
                                <table className="w-full text-left text-[11px]">
                                  <thead className="text-[#64748b]"><tr><th className="py-1 font-medium">BP</th><th className="py-1 font-medium">标题</th><th className="py-1 font-medium">证据数</th><th className="py-1 font-medium">最新评审状态</th><th className="py-1 font-medium">缺口</th></tr></thead>
                                  <tbody>{row.bps.map((bp) => (
                                    <tr key={bp.id} data-testid={`aspice-bp-${bp.id}`} className="border-t border-[#1e293b]">
                                      <td className="py-1 font-mono text-[#e2e8f0]">{bp.id}</td>
                                      <td className="py-1 text-[#94a3b8]">{bp.title}</td>
                                      <td className="py-1 tabular-nums text-[#94a3b8]">{bp.evidenceCount}</td>
                                      <td className="py-1 font-mono text-[#94a3b8]">{bp.status}</td>
                                      <td className={`py-1 ${bp.missing ? "text-[#fbbf24]" : "text-[#64748b]"}`}>{bp.missing ? bp.gap || "无证据" : "—"}</td>
                                    </tr>
                                  ))}</tbody>
                                </table>
                              )}
                            </td></tr>
                          )}
                        </Fragment>
                      ))}</tbody></table></div>
                      <section className="rounded-md border border-[#1e293b] p-3"><PanelTitle>ASPICE gaps（{aspice.gaps.length}）</PanelTitle>{aspice.gaps.length === 0 ? <EmptyState>未返回 gaps；仍需人工判断证据充分性。</EmptyState> : <div className="space-y-1">{aspice.gaps.map((gap, index) => <div key={`${gap.process}-${index}`} className="flex items-start gap-2 rounded border border-[#f59e0b]/20 px-2 py-1.5 text-[11px]"><span className="shrink-0 font-mono text-[#fbbf24]">{gap.process || "ASPICE"}</span><span className="text-[#94a3b8]">{gap.message}</span>{gap.objectId && <button type="button" onClick={() => locateObject(gap.objectId)} data-testid={`aspice-gap-locate-${gap.objectId}`} className="ml-auto shrink-0 text-[#93c5fd] hover:underline">定位 {gap.objectId}</button>}</div>)}</div>}</section>
                    </>}
                  </div>
                )}

                {tab === "audit" && (
                  <div className="space-y-3" data-testid="audit-pack-view">
                    <section className="rounded-md border border-[#1e293b] p-3" data-testid="projection-view">
                      <div className="flex items-center justify-between gap-2">
                        <PanelTitle icon={<ShieldCheck className="h-3.5 w-3.5" />}>真相源与只读投影</PanelTitle>
                        <Button size="sm" variant="outline" onClick={() => void refreshProjections()} disabled={working} data-testid="projection-refresh" className="border-[#1e293b] text-[#94a3b8]"><RefreshCw className="h-3.5 w-3.5" />从真相源重建</Button>
                      </div>
                      <p className="mt-1 text-[10px] text-[#64748b]">角色明确区分：权威 / 投影 / 校验器 / 采集器。投影不一致只标记过期，不回写对象存储。</p>
                      {projection && (
                        <div className="mt-2 space-y-1" data-testid="projection-status">
                          <div className={`text-[11px] ${projection.stale ? "text-[#fbbf24]" : "text-[#34d399]"}`}>{projection.stale ? "存在过期或不一致的投影" : "投影与当前对象存储一致"}</div>
                          {projection.roles.map((item) => (
                            <div key={item.id} data-testid={`projection-role-${item.id}`} className="grid grid-cols-[52px_1fr] gap-2 rounded border border-[#1e293b] px-2 py-1 text-[10px]">
                              <span className={item.role === "authority" ? "text-[#93c5fd]" : "text-[#fbbf24]"}>{item.roleLabel}</span>
                              <span className="text-[#94a3b8]"><span className="text-[#e2e8f0]">{item.name}</span> · {item.path}<br />{item.description}</span>
                            </div>
                          ))}
                          {projection.artifacts.map((item) => (
                            <div key={item.path} data-testid={`projection-artifact-${item.path}`} className="flex justify-between gap-2 px-2 text-[10px]"><span className="break-all font-mono text-[#64748b]">{item.path}</span><span className={item.stale ? "text-[#fbbf24]" : "text-[#34d399]"}>{item.stale ? `过期：${item.reasons.join("、")}` : "一致"}</span></div>
                          ))}
                        </div>
                      )}
                    </section>
                    <section className="rounded-md border border-[#1e293b] p-3">
                      <PanelTitle icon={<ShieldCheck className="h-3.5 w-3.5" />}>生成审核包</PanelTitle>
                      <div className="flex flex-wrap items-center gap-2"><select aria-label="审核包基线" value={auditBaselineId} onChange={(event) => setAuditBaselineId(event.target.value)} className={SELECT_CLASS}><option value="">当前全部证据（不绑定基线）</option>{baselines.map((item) => <option key={item.id} value={item.id}>{item.name || item.id}</option>)}</select><Button size="sm" onClick={() => void generateAuditPack()} disabled={working} data-testid="audit-pack-generate" className="bg-[#1677ff] text-white"><FileText className="h-3.5 w-3.5" />生成审核包</Button></div>
                      {auditPack && <div data-testid="audit-pack-result" className="mt-3 rounded border border-[#1677ff]/30 bg-[#1677ff]/5 p-2 text-[11px]"><div className="break-all font-mono text-[#93c5fd]">路径：{auditPack.path}</div><div className="mt-1 break-all font-mono text-[#94a3b8]">manifest SHA / 包 SHA：{auditPack.manifestSha256 || "—"}</div></div>}
                    </section>
                    <section className="rounded-md border border-[#1e293b] p-3">
                      <PanelTitle icon={<RefreshCw className="h-3.5 w-3.5" />}>独立复算 manifest</PanelTitle>
                      <div className="flex flex-wrap gap-2"><Input aria-label="审核包复算路径" data-testid="audit-pack-path" value={auditPath} onChange={(event) => setAuditPath(event.target.value)} placeholder="审核包路径" className={`${INPUT_CLASS} min-w-0 flex-1`} /><Button size="sm" variant="outline" onClick={() => void verifyAuditPack()} disabled={working || !auditPath.trim()} data-testid="audit-pack-verify" className="border-[#1e293b] text-[#94a3b8]">复算并核对 SHA</Button></div>
                      {auditVerification && <div data-testid="audit-pack-verification" className={`mt-3 rounded border p-3 text-[11px] ${auditVerification.valid ? "border-[#10b981]/30 bg-[#10b981]/5" : "border-[#ef4444]/30 bg-[#ef4444]/5"}`}><div className={`flex items-center gap-1 font-semibold ${auditVerification.valid ? "text-[#34d399]" : "text-[#f87171]"}`}>{auditVerification.valid ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}{auditVerification.valid ? "复算一致" : "复算不一致"}</div><div className="mt-2 break-all font-mono text-[#94a3b8]">manifest SHA：{auditVerification.manifestSha256 || "—"}</div><div className="mt-1 break-all font-mono text-[#94a3b8]">复算 SHA：{auditVerification.recomputedSha256 || "—"}</div>{auditVerification.message && <div className="mt-2 text-[#cbd5e1]">{auditVerification.message}</div>}<div className="mt-2 text-[10px] text-[#fbbf24]">仅验证文件完整性；完整性校验不构成人工批准或合规认证。</div></div>}
                    </section>
                  </div>
                )}
              </div>
            </main>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function selectedBaselineName(detail: BaselineDetail | null): string {
  return detail ? ` · ${detail.name || detail.id}` : "";
}

function RawLogView({ log }: { log: DecodedRawLog }) {
  return (
    <section className="rounded-md border border-[#1e293b] bg-[#080d16] p-3" data-testid={`raw-${log.stream}`}>
      <div className="flex flex-wrap items-center gap-2 text-[10px]">
        <span className="font-mono font-semibold uppercase text-[#93c5fd]">{log.stream}</span>
        <span className="text-[#64748b]">encoding base64 → TextDecoder</span>
        <span className="ml-auto text-[#64748b]">size {log.payload?.size ?? "—"}</span>
      </div>
      <div className="mt-1 break-all font-mono text-[9px] text-[#64748b]">SHA {log.payload?.sha256 || "—"}</div>
      {log.error ? <div className="mt-2 text-[11px] text-[#f87171]">{log.error}</div> : <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded border border-[#1e293b] bg-[#0b1020] p-2 font-mono text-[11px] leading-relaxed text-[#cbd5e1] scrollbar-dark">{log.text || "（空日志）"}</pre>}
    </section>
  );
}

function RelationPanel({
  title,
  rows,
  direction,
  selectedId,
  onLocate,
  onDelete,
}: {
  title: string;
  rows: RelationRow[];
  direction: "upstream" | "downstream";
  selectedId: string;
  onLocate: (id: string) => void;
  onDelete: (row: RelationRow) => void;
}) {
  return (
    <section className="rounded-md border border-[#1e293b] p-3">
      <PanelTitle>{title}（{rows.length}）</PanelTitle>
      {rows.length === 0 ? <EmptyState>暂无{direction === "upstream" ? "上游" : "下游"}关系。</EmptyState> : (
        <div className="space-y-1">
          {rows.map((row, index) => (
            <div key={`${row.id}-${index}`} className="rounded border border-[#1e293b] px-2 py-1.5">
              <div className="flex items-center gap-2">
                <button type="button" onClick={() => onLocate(row.objectId)} className="min-w-0 truncate text-left text-[11px] text-[#93c5fd] hover:underline">{row.title || row.objectId}</button>
                {row.drift && <span className="rounded bg-[#f59e0b]/15 px-1.5 py-0.5 text-[9px] text-[#fbbf24]">版本漂移</span>}
                <button type="button" onClick={() => onDelete(row)} title={`删除 ${selectedId} 的${direction === "upstream" ? "上游" : "下游"}关系`} className="ml-auto shrink-0 text-[10px] text-[#64748b] hover:text-[#f87171]">删除关系</button>
              </div>
              <div className="mt-0.5 font-mono text-[9px] text-[#64748b]">{row.objectId} · rev {row.revision ?? "—"}{row.expectedRevision ? ` / linked rev ${row.expectedRevision}` : ""}{row.status ? ` · ${row.status}` : ""}</div>
              {row.message && <div className="mt-1 text-[10px] text-[#94a3b8]">{row.message}</div>}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

function RelationRows({ rows, onLocate }: { rows: RelationRow[]; onLocate: (id: string) => void }) {
  return (
    <div className="space-y-1">
      {rows.map((row, index) => (
        <div key={`${row.id}-${index}`} className="flex flex-wrap items-center gap-2 rounded border border-[#1e293b] px-2 py-1.5 text-[11px]">
          <button type="button" onClick={() => onLocate(row.objectId)} className="font-mono text-[#93c5fd] hover:underline">{row.objectId || row.id}</button>
          <span className="text-[#e2e8f0]">{row.title}</span>
          {row.kind && <span className="text-[#64748b]">{row.kind}</span>}
          <span className="text-[#64748b]">rev {row.revision ?? "—"}{row.expectedRevision ? ` / expected ${row.expectedRevision}` : ""}</span>
          {row.drift && <span className="text-[#fbbf24]">版本漂移</span>}
          {row.message && <span className="w-full text-[10px] text-[#94a3b8]">{row.message}</span>}
        </div>
      ))}
    </div>
  );
}

function DiffGroup({ title, rows }: { title: string; rows: Record<string, unknown>[] }) {
  if (!rows.length) return null;
  return (
    <div>
      <div className="mb-1 text-[10px] font-semibold text-[#94a3b8]">{title}（{rows.length}）</div>
      <div className="space-y-1">{rows.map((row, index) => {
        const id = textOf(row.workproduct_id ?? row.object_id ?? row.id ?? row.path);
        const from = recordOf(row.from);
        const to = recordOf(row.to);
        const fromRevision = positiveNumber(row.from_revision ?? row.revision_from ?? from.revision);
        const toRevision = positiveNumber(row.to_revision ?? row.revision_to ?? row.revision ?? to.revision);
        const fromSha = textOf(row.sha256_from ?? row.from_sha256 ?? from.sha256);
        const toSha = textOf(row.sha256_to ?? row.to_sha256 ?? row.sha256 ?? to.sha256);
        return <div key={`${id}-${index}`} className="rounded border border-[#1e293b] px-2 py-1.5 text-[10px]"><div className="font-mono text-[#e2e8f0]">{id || "unknown"}</div><div className="mt-0.5 text-[#64748b]">rev {fromRevision ?? "—"} → {toRevision ?? "—"}</div><div className="mt-0.5 break-all font-mono text-[#475569]">SHA {fromSha || "—"} → {toSha || "—"}</div></div>;
      })}</div>
    </div>
  );
}
