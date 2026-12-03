/**
 * yuleOSH Unified API Client
 *
 * Centralizes all backend API calls. Handles auth via httpOnly cookies
 * (T1 v3.9.0 — no more localStorage JWT): the browser carries
 * ``yuleosh_at``/``yuleosh_rt`` automatically; on 401 the client tries
 * one silent refresh and replays the request once.
 */

// ⚠️  SECURITY NOTE (S-P2-03, RESOLVED in v3.9.0 T1):
//    The tenant JWT used to live in localStorage where any XSS could
//    exfiltrate it.  It is now delivered as HttpOnly cookies
//    (yuleosh_at access + yuleosh_rt refresh) issued by the server —
//    JavaScript can neither read nor forge them.  The legacy token
//    helpers below are memory-only (no persistence) and are kept only
//    for import-surface compatibility; nothing writes them anymore.

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface UserInfo {
  user_id: number;
  org_id: number;
  email: string;
  role: string;
  org_name: string;
  org_slug: string;
  projects: ProjectItem[];
}

export interface ProjectItem {
  id: number;
  name: string;
  slug: string;
  description?: string;
  created_at: string;
}

export interface ProjectDetail {
  id: number;
  name: string;
  description: string;
  spec_path: string | null;
  created_at: string;
  updated_at: string;
  pipeline_run_count?: number;
  last_active_at?: string | null;
}

export interface PipelineSession {
  name?: string;
  spec_path?: string;
  status: string;
  created_at?: string;
  updated_at?: string;
  steps?: string[];
  artifacts?: Record<string, unknown>;
  errors?: string[];
}

export interface SigninResult {
  token?: string;
  redirect?: string;
  needs_org?: boolean;
  user_id?: number;
  org_id?: number;
  role?: string;
  error?: string;
}

interface ApiEnvelope<T> {
  ok?: boolean;
  data?: T;
  error?: string;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Token helpers (T1 v3.9.0: memory-only — HttpOnly cookies are the store)
// ---------------------------------------------------------------------------

// Kept for import-surface compatibility (dashboard/onboarding no longer use
// it).  In cookie mode nothing ever writes this, so it stays null.
let memoryToken: string | null = null;

function getToken(): string | null {
  return memoryToken;
}

function setToken(token: string) {
  memoryToken = token;
}

function clearToken() {
  memoryToken = null;
}

function redirectToLogin() {
  if (typeof window !== "undefined") {
    // This helper lives outside React (called from the fetch layer after an
    // unrecoverable 401), so the app-router alternatives are not available.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign("/login");
  }
}

// ---------------------------------------------------------------------------
// Base request
// ---------------------------------------------------------------------------

// ── T1 (v3.9.0): single-flight refresh — concurrent 401s share one call ──
let refreshPromise: Promise<boolean> | null = null;

async function tryRefreshSession(): Promise<boolean> {
  if (refreshPromise) return refreshPromise;
  refreshPromise = (async () => {
    try {
      const res = await fetch("/api/auth/refresh", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
        credentials: "same-origin",
      });
      return res.status === 200;
    } catch {
      return false;
    } finally {
      refreshPromise = null;
    }
  })();
  return refreshPromise;
}

// Endpoints whose 401 means "credentials rejected" (not "session expired")
// must NOT trigger a refresh — a failed login is not a renewal case, and
// the refresh endpoint itself must never loop back into refresh.
const NO_REFRESH_PATHS = ["/api/auth/signin", "/api/auth/refresh"];

async function request<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };

  // T1 (v3.9.0): no manual Authorization header — the browser sends the
  // httpOnly access cookie itself (SHALL-T1.3, T-T1-09-neg).
  const fetchOptions: RequestInit = {
    ...options,
    headers,
    credentials: "same-origin",
  };
  let res = await fetch(path, fetchOptions);

  // T1 (v3.9.0, SHALL-T1.5): 401 on an expired access token → silent
  // refresh (single-flight) → replay the original request exactly once.
  if (res.status === 401 && !NO_REFRESH_PATHS.includes(path)) {
    if (await tryRefreshSession()) {
      res = await fetch(path, fetchOptions);
    }
  }

  // 401 处理分两类：
  //  - 登录/刷新类端点 (NO_REFRESH_PATHS)：401 是业务结果（凭据被拒），
  //    透传后端 body 给调用方按其 error 字段展示，绝不跳登录页、绝不抛
  //    "Unauthorized"（否则登录页会把"密码错误"误显成系统级未授权）。
  //  - 其它端点：401 = 会话过期/未登录 → 失效会话缓存并跳登录页。
  if (res.status === 401) {
    if (NO_REFRESH_PATHS.includes(path)) {
      const ct = res.headers.get("content-type") || "";
      if (ct.includes("application/json")) {
        const b = await res.json().catch(() => ({}));
        return (b && typeof b === "object" ? b : {}) as T;
      }
      throw new Error("Invalid credentials");
    }
    redirectToLogin();
    throw new Error("Unauthorized — redirecting to login");
  }

  // Parse response body
  let body: unknown;
  const contentType = res.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    body = await res.json();
  } else {
    const text = await res.text();
    throw new Error(`Non-JSON response (${res.status}): ${text.slice(0, 200)}`);
  }

  // Check API v1 ok/error envelope
  if (body && typeof body === "object" && (body as { ok?: unknown }).ok === false) {
    const error = (body as { error?: unknown }).error;
    throw new Error(typeof error === "string" && error ? error : `API error (${res.status})`);
  }

  return body as T;
}

// Unwrap the API v1 `{ ok, data }` envelope, falling back to the raw body
// when the server does not wrap the response.
async function requestV1<T>(path: string, options: RequestInit = {}): Promise<T> {
  const body = await request<ApiEnvelope<T>>(path, options);
  if (body && body.ok === true) return body.data as T;
  return body as unknown as T;
}

// ---------------------------------------------------------------------------
// Multi-tenant auth endpoints (under /api/auth/ and /api/org/)
// ---------------------------------------------------------------------------

async function signin(
  email: string,
  password: string,
  inviteCode?: string,
): Promise<SigninResult> {
  // invite_code is the target organisation slug.  When supplied the backend
  // creates a "member" user inside that existing org (join-by-invite) instead
  // of diverting to the create-org flow.  Omitted => behaviour unchanged.
  const payload: Record<string, string> = { email, password };
  if (inviteCode && inviteCode.trim()) {
    payload.invite_code = inviteCode.trim().toLowerCase();
  }
  const result = await request<SigninResult>("/api/auth/signin", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  return result;
}

async function createOrg(body: {
  org_name: string;
  org_slug: string;
  project_name: string;
  project_slug: string;
  email: string;
  password: string;
}): Promise<{ token?: string; error?: string }> {
  return request("/api/org/create", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

async function getSession(): Promise<UserInfo> {
  const data = await request<UserInfo>("/api/auth/session", { method: "GET" });
  return data;
}

async function getProjects(): Promise<{ projects: ProjectItem[] }> {
  return request<{ projects: ProjectItem[] }>("/api/project/list", {
    method: "GET",
  });
}

async function createProject(
  name: string,
  slug: string
): Promise<ProjectItem> {
  return request<ProjectItem>("/api/project/create", {
    method: "POST",
    body: JSON.stringify({ name, slug }),
  });
}

async function logout(): Promise<void> {
  await request("/api/auth/logout", { method: "POST" });
  clearToken();
}

// ---------------------------------------------------------------------------
// API v1 endpoints (under /api/v1/)
// ---------------------------------------------------------------------------

async function getV1Health(): Promise<Record<string, unknown>> {
  return requestV1<Record<string, unknown>>("/api/v1/health", { method: "GET" });
}

async function getV1Project(name: string): Promise<ProjectDetail> {
  return requestV1<ProjectDetail>(`/api/v1/project/${encodeURIComponent(name)}`, {
    method: "GET",
  });
}

async function getV1Projects(): Promise<{ projects: ProjectDetail[]; count: number }> {
  return requestV1<{ projects: ProjectDetail[]; count: number }>("/api/v1/project", {
    method: "GET",
  });
}

async function createV1Project(name: string, description?: string): Promise<ProjectDetail> {
  return requestV1<ProjectDetail>("/api/v1/project", {
    method: "POST",
    body: JSON.stringify({ name, description: description || "" }),
  });
}

async function seedDemoProject(
  body?: { name?: string; slug?: string; description?: string }
): Promise<ProjectDetail> {
  return requestV1<ProjectDetail>("/api/v1/project/seed-demo", {
    method: "POST",
    body: JSON.stringify(body || {}),
  });
}

async function getPipelineStatus(): Promise<{ sessions: PipelineSession[]; count: number }> {
  return requestV1<{ sessions: PipelineSession[]; count: number }>("/api/v1/pipeline/status", {
    method: "GET",
  });
}

// ── Pipeline 运行控制（重跑 / 续跑 / 选中某几项 / 停止）──
// projectDir 不传时后端自动用 OSH_HOME（当前项目根）。
async function getPipelineSteps(): Promise<{
  steps: { index: number; key: string; agent: string; name: string }[];
  count: number;
}> {
  return request<{
    steps: { index: number; key: string; agent: string; name: string }[];
    count: number;
  }>("/api/v1/pipeline/steps", { method: "GET" });
}

async function rerunPipeline(projectDir?: string): Promise<ApiEnvelope<Record<string, unknown>>> {
  return request<ApiEnvelope<Record<string, unknown>>>("/api/v1/pipeline/rerun", {
    method: "POST",
    body: JSON.stringify(projectDir ? { project_dir: projectDir } : {}),
  });
}

async function resumePipeline(projectDir?: string): Promise<ApiEnvelope<Record<string, unknown>>> {
  return request<ApiEnvelope<Record<string, unknown>>>("/api/v1/pipeline/resume", {
    method: "POST",
    body: JSON.stringify(projectDir ? { project_dir: projectDir } : {}),
  });
}

async function retryPipelineStep(
  stepId: string,
  projectDir?: string
): Promise<ApiEnvelope<Record<string, unknown>>> {
  return request<ApiEnvelope<Record<string, unknown>>>("/api/v1/pipeline/retry", {
    method: "POST",
    body: JSON.stringify(projectDir ? { step_id: stepId, project_dir: projectDir } : { step_id: stepId }),
  });
}

async function retryPipelineSteps(
  stepIds: string[],
  projectDir?: string
): Promise<ApiEnvelope<Record<string, unknown>>> {
  return request<ApiEnvelope<Record<string, unknown>>>("/api/v1/pipeline/retry", {
    method: "POST",
    body: JSON.stringify(
      projectDir ? { step_ids: stepIds, project_dir: projectDir } : { step_ids: stepIds }
    ),
  });
}

async function stopPipeline(projectDir?: string): Promise<ApiEnvelope<Record<string, unknown>>> {
  return request<ApiEnvelope<Record<string, unknown>>>("/api/v1/pipeline/stop", {
    method: "POST",
    body: JSON.stringify(projectDir ? { project_dir: projectDir } : {}),
  });
}

async function getV1Stats(): Promise<Record<string, unknown>> {
  return requestV1<Record<string, unknown>>("/api/v1/project/stats", { method: "GET" });
}

// Stage-4 (2026-09-05): per-project aggregate counters for the
// ActiveProjectsCard. Mounted at GET /api/v1/projects-stats/stats.
//
// Why a separate helper instead of going through v1.projects.get: the
// stats endpoint ignores session state and re-scans project files on
// every call, so it's better to fetch once per project_dir seen on the
// dashboard and cache it in the realtime store.
export interface ProjectStats {
  project: string;
  missing_requirements: number;
  pending_tests: number;
  evidence_count: number;
  note?: string | null;
}

async function getV1ProjectsStats(projectName: string): Promise<ProjectStats> {
  const data = await request<ApiEnvelope<ProjectStats>>(
    `/api/v1/projects-stats/stats?project=${encodeURIComponent(projectName)}`,
    { method: "GET" },
  );
  if (data && data.ok === true) return data.data as ProjectStats;
  // Defensive: if the server returns an error envelope, surface zeros so
  // the card does not crash (the active run banner is still useful).
  return {
    project: projectName,
    missing_requirements: 0,
    pending_tests: 0,
    evidence_count: 0,
    note: typeof data?.error === "string" ? data.error : null,
  };
}

// v9: per-user usage + org LLM model config (cockpit panel)
// Callers consume the envelope (`ok`/`data`), so always return that shape —
// wrapping a raw (non-enveloped) response as `{ ok: true, data: raw }`.
async function getMyUsage(): Promise<ApiEnvelope<unknown>> {
  const data = await request<ApiEnvelope<unknown>>("/api/v1/me/usage", { method: "GET" });
  // Preserve server envelopes as-is (including ok:false); only wrap raw bodies.
  if (data && typeof data.ok === "boolean") return data;
  return { ok: true, data };
}

// v10: 完整账户信息 / 注销（决策者顶栏用户菜单）
export interface AccountInfo {
  user: { id: number | string; email: string; role: string; status: string; created_at: string | null };
  org: { id: number; name: string; slug: string };
  active_sessions: number | null;
}

async function getMyAccount(): Promise<AccountInfo> {
  return requestV1<AccountInfo>("/api/v1/me/account", { method: "GET" });
}

async function deleteMyAccount(payload: {
  confirmation_code: string;
  password: string;
}): Promise<{ status: string; user_id: number | string; note: string }> {
  return requestV1<{ status: string; user_id: number | string; note: string }>("/api/v1/me/account", {
    method: "DELETE",
    body: JSON.stringify(payload),
  });
}

interface LLMConfig {
  provider?: string | null;
  model?: string | null;
}

// Callers consume both the envelope (`ok`/`data`) and the model fields, so the
// returned value keeps the envelope shape while remaining assignable to
// `LLMConfig`.
type LLMConfigResult = ApiEnvelope<LLMConfig> & LLMConfig;

async function getOrgLLMConfig(): Promise<LLMConfigResult> {
  const data = await request<LLMConfigResult>("/api/v1/org/llm-config", { method: "GET" });
  // Preserve server envelopes as-is (including ok:false); only wrap raw bodies.
  if (data && typeof data.ok === "boolean") return data;
  return { ok: true, data };
}

async function updateOrgLLMConfig(payload: {
  provider?: string | null;
  model?: string | null;
}): Promise<LLMConfigResult> {
  const data = await request<LLMConfigResult>("/api/v1/org/llm-config", {
    method: "PUT",
    body: JSON.stringify(payload || {}),
  });
  // Preserve server envelopes as-is (including ok:false); only wrap raw bodies.
  if (data && typeof data.ok === "boolean") return data;
  return { ok: true, data };
}

// ── Encrypted provider-secret vault (SEC-PK): API Keys panel ─────────────
export interface SecretMeta {
  id: number;
  provider: string;
  key_name: string;
  created_at: string | null;
  updated_at: string | null;
  last_used_at: string | null;
}

async function listSecrets(): Promise<{ secrets: SecretMeta[]; count: number }> {
  return requestV1<{ secrets: SecretMeta[]; count: number }>("/api/v1/secrets", { method: "GET" });
}

async function createSecret(payload: {
  provider: string;
  key_name: string;
  value: string;
}): Promise<SecretMeta> {
  return requestV1<SecretMeta>("/api/v1/secrets", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

async function deleteSecret(id: number): Promise<void> {
  await request<unknown>(`/api/v1/secrets/${id}`, { method: "DELETE" });
}

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

export const api = {
  auth: {
    signin,
    createOrg,
    session: getSession,
    logout,
  },
  projects: {
    list: getProjects,
    create: createProject,
  },
  v1: {
    health: getV1Health,
    projects: {
      list: getV1Projects,
      get: getV1Project,
      create: createV1Project,
      seed: seedDemoProject,
    },
    pipeline: {
      status: getPipelineStatus,
      steps: getPipelineSteps,
      rerun: rerunPipeline,
      resume: resumePipeline,
      retryStep: retryPipelineStep,
      retrySteps: retryPipelineSteps,
      stop: stopPipeline,
    },
    stats: getV1Stats,
    // Stage-4 (2026-09-05): per-project counters consumed by
    // ActiveProjectsCard. Lazy-fetched per project_dir.
    projectsStats: {
      get: getV1ProjectsStats,
    },
    me: {
      usage: getMyUsage,
      account: getMyAccount,
      deleteAccount: deleteMyAccount,
    },
    org: {
      llmConfig: getOrgLLMConfig,
      updateLLMConfig: updateOrgLLMConfig,
    },
    secrets: {
      list: listSecrets,
      create: createSecret,
      remove: deleteSecret,
    },
  },
};

// ───────────────────────────────────────────────────────────────────────────
// Dashboard API endpoints (under /api/v1/dashboard/)
// ───────────────────────────────────────────────────────────────────────────

interface DashboardProject {
  id: string;
  name: string;
  slug: string;
  description: string;
  last_updated: string;
  swe_completed_count: number;
  swe_total: number;
}

interface DashboardProjectsResponse {
  projects: DashboardProject[];
  count: number;
  note: string | null;
}

interface SWEStatus {
  name: string;
  short: string;
  status: "completed" | "partial" | "not_started";
  label: string;
  color: string;
  details_url: string;
  description: string;
  last_updated: string;
}

interface SysLayerStatus {
  status: string;
  note: string;
}

interface GateStatus {
  gate: string;
  name: string;
  status: string;
  step_keys?: string[];
  advisory?: boolean;
}

interface SWEStatusResponse {
  swe: Record<string, SWEStatus>;
  // M1.5 链路D: 系统层 (SYS.1–5) 状态 + 门禁 (含 G0)
  sys_status?: Record<string, SysLayerStatus>;
  gates?: GateStatus[];
  overall_pct: number;
  completed_count: number;
  total_count: number;
  note: string | null;
}

interface GapItem {
  id: string;
  swe_area: string;
  description: string;
  severity: "critical" | "major" | "minor";
  status: string;
  suggestion: string;
}

interface GapSummary {
  total: number;
  critical: number;
  major: number;
  minor: number;
}

interface GapAnalysisResponse {
  items: GapItem[];
  summary: GapSummary;
  page: number;
  limit: number;
  has_more: boolean;
  total_items: number;
  note: string | null;
}

interface EvidenceTask {
  task_id: string;
  project_id: string;
  status: string;
  progress_pct: number;
  started_at: string;
  download_url: string | null;
  valid: boolean;
  error: string | null;
  note?: string;
}

interface CoverageModule {
  name: string;
  line_pct: number;
  branch_pct: number;
}

interface CoverageTrendPoint {
  date: string;
  line_pct: number;
}

interface CoverageResponse {
  line_pct: number;
  branch_pct: number;
  function_pct: number;
  trend: CoverageTrendPoint[];
  modules: CoverageModule[];
  note: string | null;
  display_mode?: string;
}

function numberOr(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function stringOr(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

async function getDashboardProjects(): Promise<DashboardProjectsResponse> {
  return requestV1<DashboardProjectsResponse>("/api/v1/dashboard/projects", { method: "GET" });
}

async function getSWEStatus(projectId?: string): Promise<SWEStatusResponse> {
  const path = projectId
    ? `/api/v1/dashboard/swe-status?project_id=${encodeURIComponent(projectId)}`
    : "/api/v1/dashboard/swe-status";
  const data = await requestV1<Record<string, unknown>>(path, { method: "GET" });
  return {
    swe:
      data.swe && typeof data.swe === "object" && !Array.isArray(data.swe)
        ? (data.swe as SWEStatusResponse["swe"])
        : {},
    sys_status:
      data.sys_status && typeof data.sys_status === "object" && !Array.isArray(data.sys_status)
        ? (data.sys_status as SWEStatusResponse["sys_status"])
        : {},
    gates: Array.isArray(data.gates) ? (data.gates as GateStatus[]) : [],
    overall_pct: numberOr(data.overall_pct),
    completed_count: numberOr(data.completed_count),
    total_count: numberOr(data.total_count, 6),
    note: typeof data.note === "string" ? data.note : null,
  };
}

async function getGapAnalysis(params?: {
  projectId?: string;
  page?: number;
  limit?: number;
  severity?: string;
}): Promise<GapAnalysisResponse> {
  const sp = new URLSearchParams();
  if (params?.projectId) sp.set("project_id", params.projectId);
  if (params?.page) sp.set("page", String(params.page));
  if (params?.limit) sp.set("limit", String(params.limit));
  if (params?.severity) sp.set("severity", params.severity);
  const qs = sp.toString();
  const path = qs ? `/api/v1/dashboard/gap-analysis?${qs}` : "/api/v1/dashboard/gap-analysis";
  const data = await requestV1<Record<string, unknown>>(path, { method: "GET" });
  const summary =
    data.summary && typeof data.summary === "object" && !Array.isArray(data.summary)
      ? (data.summary as Record<string, unknown>)
      : {};
  const items = Array.isArray(data.items) ? (data.items as GapItem[]) : [];
  return {
    items,
    summary: {
      total: numberOr(summary.total),
      critical: numberOr(summary.critical),
      major: numberOr(summary.major),
      minor: numberOr(summary.minor),
    },
    page: numberOr(data.page, params?.page ?? 1),
    limit: numberOr(data.limit, params?.limit ?? 10),
    has_more: typeof data.has_more === "boolean" ? data.has_more : false,
    total_items: numberOr(data.total_items, items.length),
    note: typeof data.note === "string" ? data.note : null,
  };
}

// ── Gap detail / run (per-item analysis & remediation) ────────────────

interface GapFixStep {
  step: string;
}

interface GapRelatedRequirement {
  req_id: string;
  source: string;
}

interface GapRunRecord {
  run_id: string;
  status: string;
  started_at: string;
  finished_at: string | null;
  progress_pct: number;
}

interface GapDetailResponse {
  item: GapItem;
  swe_label: string;
  fix_steps: string[];
  related_requirements: GapRelatedRequirement[];
  related_artifacts: Array<Record<string, unknown>>;
  run_history: GapRunRecord[];
  note: string | null;
}

interface GapRunResponse {
  run_id: string;
  gap_id: string;
  status: string;
}

interface GapRunStatus {
  run_id: string;
  gap_id: string;
  status: string;
  progress_pct: number;
  started_at: string;
  finished_at: string | null;
  log: string[];
}

interface GapBatchItem {
  gap_id: string;
  status: string;
  progress_pct: number;
  run_id: string | null;
}

interface GapBatchStatus {
  batch_id: string;
  status: string;
  total: number;
  done: number;
  failed: number;
  running: number;
  started_at: string;
  finished_at: string | null;
  items: GapBatchItem[];
}

async function getGapDetail(gapId: string): Promise<GapDetailResponse> {
  return requestV1<GapDetailResponse>(
    `/api/v1/dashboard/gap-analysis/${encodeURIComponent(gapId)}`,
    { method: "GET" }
  );
}

async function runGap(gapId: string): Promise<GapRunResponse> {
  return requestV1<GapRunResponse>(
    `/api/v1/dashboard/gap-analysis/${encodeURIComponent(gapId)}/run`,
    { method: "POST", body: JSON.stringify({}) }
  );
}

async function getGapRunStatus(
  gapId: string,
  runId: string
): Promise<GapRunStatus> {
  return requestV1<GapRunStatus>(
    `/api/v1/dashboard/gap-analysis/${encodeURIComponent(gapId)}/status?run_id=${encodeURIComponent(runId)}`,
    { method: "GET" }
  );
}

async function batchRunGap(ids?: string[]): Promise<{ batch_id: string; total: number; status: string }> {
  return requestV1<{ batch_id: string; total: number; status: string }>(
    "/api/v1/dashboard/gap-analysis/batch-run",
    { method: "POST", body: JSON.stringify({ ids: ids || [] }) }
  );
}

async function getGapBatchStatus(batchId: string): Promise<GapBatchStatus> {
  return requestV1<GapBatchStatus>(
    `/api/v1/dashboard/gap-analysis/batch/${encodeURIComponent(batchId)}`,
    { method: "GET" }
  );
}

async function generateEvidence(projectId?: string): Promise<{ task_id: string; status: string }> {
  return requestV1<{ task_id: string; status: string }>("/api/v1/dashboard/evidence/generate", {
    method: "POST",
    body: JSON.stringify({ project_id: projectId || "default" }),
  });
}

async function getEvidenceStatus(taskId: string): Promise<EvidenceTask> {
  return requestV1<EvidenceTask>(
    `/api/v1/dashboard/evidence/status?task_id=${encodeURIComponent(taskId)}`,
    { method: "GET" }
  );
}

async function getCoverage(projectId?: string): Promise<CoverageResponse> {
  const path = projectId
    ? `/api/v1/dashboard/coverage?project_id=${encodeURIComponent(projectId)}`
    : "/api/v1/dashboard/coverage";
  const data = await requestV1<Record<string, unknown>>(path, { method: "GET" });
  return {
    line_pct: numberOr(data.line_pct),
    branch_pct: numberOr(data.branch_pct),
    function_pct: numberOr(data.function_pct),
    trend: Array.isArray(data.trend) ? (data.trend as CoverageTrendPoint[]) : [],
    modules: Array.isArray(data.modules) ? (data.modules as CoverageModule[]) : [],
    note: typeof data.note === "string" ? data.note : null,
    display_mode: typeof data.display_mode === "string" ? data.display_mode : undefined,
  };
}

// ───────────────────────────────────────────────────────────────────────────
// KB (Knowledge Base) API endpoints (under /api/v1/kb/)
// ───────────────────────────────────────────────────────────────────────────

interface KbArticle {
  id: number;
  title: string;
  content: string;
  source: string;
  source_ref: string;
  tags: string;
  created_at: string | null;
  updated_at: string | null;
}

interface KbArticlesResponse {
  items: KbArticle[];
  total: number;
  limit: number;
  offset: number;
}

interface FmeaEntry {
  id: number;
  item: string;
  failure_mode: string;
  effect: string;
  cause: string;
  severity: number;
  occurence: number;
  detection: number;
  rpn: number;
  recommendation: string;
  created_at: string | null;
}

interface FmeaResponse {
  items: FmeaEntry[];
  total: number;
  limit: number;
  offset: number;
}

async function getKBArticles(params?: {
  search?: string;
  limit?: number;
  offset?: number;
}): Promise<KbArticlesResponse> {
  const sp = new URLSearchParams();
  if (params?.search) sp.set("search", params.search);
  if (params?.limit) sp.set("limit", String(params.limit));
  if (params?.offset) sp.set("offset", String(params.offset));
  const qs = sp.toString();
  const path = qs ? `/api/v1/kb/articles?${qs}` : "/api/v1/kb/articles";
  return requestV1<KbArticlesResponse>(path, { method: "GET" });
}

async function getKBArticle(id: number): Promise<KbArticle> {
  return requestV1<KbArticle>(`/api/v1/kb/articles/${id}`, { method: "GET" });
}

async function getFMEAEntries(params?: {
  sort_by?: string;
  sort_desc?: boolean;
  limit?: number;
  offset?: number;
}): Promise<FmeaResponse> {
  const sp = new URLSearchParams();
  if (params?.sort_by) sp.set("sort_by", params.sort_by);
  if (params?.sort_desc !== undefined) sp.set("sort_desc", String(params.sort_desc));
  if (params?.limit) sp.set("limit", String(params.limit));
  if (params?.offset) sp.set("offset", String(params.offset));
  const qs = sp.toString();
  const path = qs ? `/api/v1/kb/fmea?${qs}` : "/api/v1/kb/fmea";
  return requestV1<FmeaResponse>(path, { method: "GET" });
}

// ───────────────────────────────────────────────────────────────────────────
// MISRA Dashboard endpoint (under /api/v1/dashboard/misra-trend)
// ───────────────────────────────────────────────────────────────────────────

interface MisraTrendPoint {
  week: string;
  violations: number;
  required: number;
  advisory: number;
}

interface MisraDistribution {
  required: number;
  advisory: number;
}

interface MisraViolationItem {
  rule_id: string;
  category: string;
  file: string;
  line: number;
  message: string;
  severity: string;
}

interface MisraTrendResponse {
  weekly_trend: MisraTrendPoint[];
  distribution: MisraDistribution;
  recent_violations: MisraViolationItem[];
  note: string | null;
}

async function getMISRATrend(projectId?: string): Promise<MisraTrendResponse> {
  const path = projectId
    ? `/api/v1/dashboard/misra-trend?project_id=${encodeURIComponent(projectId)}`
    : "/api/v1/dashboard/misra-trend";
  return requestV1<MisraTrendResponse>(path, { method: "GET" });
}

// ── LLM health (项⑪ 真实 LLM 链路诊断) ───────────────────────────────
export interface LLMProviderHealth {
  provider: string;
  model: string;
  key_set: boolean;
  key_preview: string | null;
  status: "ok" | "error" | "configured" | "unconfigured";
  detail: string | null;
}
export interface LLMHealth {
  active_provider: string;
  active_model: string;
  live: boolean;
  providers: LLMProviderHealth[];
  summary: string;
  error?: boolean;
}
export async function getLLMHealth(live = false): Promise<LLMHealth> {
  const qs = live ? "?live=1" : "";
  const data = await requestV1<Record<string, unknown>>(`/api/v1/dashboard/llm-health${qs}`, {
    method: "GET",
  });
  return {
    active_provider: stringOr(data.active_provider),
    active_model: stringOr(data.active_model),
    live: typeof data.live === "boolean" ? data.live : false,
    providers: Array.isArray(data.providers) ? (data.providers as LLMProviderHealth[]) : [],
    summary: stringOr(data.summary, stringOr(data.note)),
    error: typeof data.error === "boolean" ? data.error : undefined,
  };
}

// ── Dashboard v2: overview + ASPICE status ────────────────────────────────

interface OverviewDimension {
  key: string;
  label: string;
  score: number;
  weight: number;
  status: "good" | "warning" | "critical";
  note: string | null;
}

interface DevicesSummary {
  total?: number;
  online?: number;
  offline?: number;
  [key: string]: unknown;
}

interface OverviewResponse {
  compliance_score: number;
  dimensions: OverviewDimension[];
  coverage: number;
  test_pass_rate: number;
  misra_violations: number;
  active_pipelines: number;
  projects_count: number;
  devices_summary: DevicesSummary | null;
  generated_at: string;
  note: string | null;
}

interface ASPICEDimension {
  coverage_pct: number;
  evidence_count?: number;
  status?: string;
  [key: string]: unknown;
}

interface ASPICEFamily {
  label: string;
  dimensions: Record<string, ASPICEDimension>;
  avg_coverage: number;
  status: "good" | "warning" | "critical" | "unknown";
}

interface ASPICEStatusResponse {
  families: Record<string, ASPICEFamily>;
  note: string | null;
}

async function getDashboardOverview(): Promise<OverviewResponse> {
  const data = await requestV1<Record<string, unknown>>("/api/v1/dashboard-v2/overview", {
    method: "GET",
  });
  return {
    compliance_score: numberOr(data.compliance_score),
    dimensions: Array.isArray(data.dimensions) ? (data.dimensions as OverviewDimension[]) : [],
    coverage: numberOr(data.coverage),
    test_pass_rate: numberOr(data.test_pass_rate),
    misra_violations: numberOr(data.misra_violations),
    active_pipelines: numberOr(data.active_pipelines),
    projects_count: numberOr(data.projects_count),
    devices_summary:
      data.devices_summary && typeof data.devices_summary === "object" && !Array.isArray(data.devices_summary)
        ? (data.devices_summary as DevicesSummary)
        : null,
    generated_at: stringOr(data.generated_at),
    note: typeof data.note === "string" ? data.note : null,
  };
}

async function getASPICEStatus(): Promise<ASPICEStatusResponse> {
  const data = await requestV1<Record<string, unknown>>("/api/v1/dashboard-v2/aspice-status", {
    method: "GET",
  });
  return {
    families:
      data.families && typeof data.families === "object" && !Array.isArray(data.families)
        ? (data.families as ASPICEStatusResponse["families"])
        : {},
    note: typeof data.note === "string" ? data.note : null,
  };
}

export {
  getToken,
  setToken,
  clearToken,
  redirectToLogin,
  // Dashboard
  getDashboardProjects,
  getSWEStatus,
  getGapAnalysis,
  getGapDetail,
  runGap,
  getGapRunStatus,
  batchRunGap,
  getGapBatchStatus,
  generateEvidence,
  getEvidenceStatus,
  getCoverage,
  // Dashboard v2
  getDashboardOverview,
  getASPICEStatus,
  // KB
  getKBArticles,
  getKBArticle,
  getFMEAEntries,
  // MISRA
  getMISRATrend,
};
export type {
  DashboardProject,
  DashboardProjectsResponse,
  SWEStatus,
  SWEStatusResponse,
  GapItem,
  GapSummary,
  GapAnalysisResponse,
  GapDetailResponse,
  GapRunResponse,
  GapRunStatus,
  GapRunRecord,
  GapBatchItem,
  GapBatchStatus,
  GapFixStep,
  GapRelatedRequirement,
  EvidenceTask,
  CoverageResponse,
  CoverageModule,
  CoverageTrendPoint,
  // Dashboard v2
  OverviewResponse,
  OverviewDimension,
  DevicesSummary,
  ASPICEStatusResponse,
  ASPICEFamily,
  ASPICEDimension,
  // KB
  KbArticle,
  KbArticlesResponse,
  FmeaEntry,
  FmeaResponse,
  // MISRA
  MisraTrendPoint,
  MisraDistribution,
  MisraViolationItem,
  MisraTrendResponse,
};
