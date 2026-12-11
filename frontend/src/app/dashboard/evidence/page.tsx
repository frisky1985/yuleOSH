"use client";

import { apiFetch } from "@/lib/api-fetch";
import { getDashboardProjects, type DashboardProject } from "@/lib/api";

import { useCallback, useEffect, useState } from "react";
import {
  Archive,
  ChevronDown,
  ChevronUp,
  Download,
  FileText,
  FolderOpen,
  Loader2,
  RefreshCw,
  CheckCircle2,
  Eye,
} from "lucide-react";
// 导航（顶栏/左栏）由 dashboard/layout 统一渲染，页面只提供内容
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { usePersistentState } from "@/lib/sidebar-persistence";
import { EvidencePreviewDialog } from "@/components/dashboard/evidence-preview-dialog";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

interface EvidenceFile {
  name: string;
  size: number;
  mtime: number;
  type: string;
}

interface HistoryVersion {
  name: string;
  size: number;
  mtime: number;
  type: string;
}

/** P1 渐进执行状态（从 GET /api/v1/evidence/status 返回）。 */
interface IncrementalStatus {
  stage: string;
  status: string;             // pending | running | waiting_confirm | done | failed
  stage_label?: string;
  progress_pct?: number;      // 0–100，后端计算好
  started_at?: string | null;
  current_stage_started_at?: string | null;
  completed_stages: string[];
  artifacts_so_far: string[];
  error?: string | null;
  version: string;
}


function fmtSize(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

function fmtTime(t: number): string {
  try {
    return new Date(t * 1000).toLocaleString("zh-CN");
  } catch {
    return "—";
  }
}

/** 从 unknown 异常中收窄出可展示的错误信息。 */
function errMessage(e: unknown): string {
  return e instanceof Error ? e.message : "";
}

// 证据文件默认只展示前 N 条（审计时通常只关心最近几份），其余折叠，
// 点「展开全部」再完整列出，避免长列表把「历史版本」挤到屏幕外。
const FILE_COLLAPSE_LIMIT = 10;
const HISTORY_COLLAPSE_LIMIT = 10;

// 下载时可选的派生格式。Markdown 是真源（始终可下载），其余格式在点击
// 下载时才由后端按需转换（缓存于 .exports/），生成阶段不再预产全部格式。
const DOWNLOAD_FORMATS: { id: string; label: string; hint: string }[] = [
  { id: "md", label: "Markdown", hint: "原始报告（真源）" },
  { id: "html", label: "HTML", hint: "网页阅读 / 浏览器打印" },
  { id: "xlsx", label: "Excel", hint: "表格筛选与二次加工" },
  { id: "pdf", label: "PDF", hint: "审计归档（首次转换较慢）" },
];

export default function EvidencePage() {
  const [files, setFiles] = useState<EvidenceFile[]>([]);
  const [history, setHistory] = useState<HistoryVersion[]>([]);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState("");
  const [previewFile, setPreviewFile] = useState<EvidenceFile | null>(null);
  // Stage-6 (2026-09-05): 展开状态持久化 — 关闭浏览器再打开仍在「展开全部」
  const [showAllFiles, setShowAllFiles] = usePersistentState<boolean>(
    "evidence", "showAllFiles", false);
  const [showAllHistory, setShowAllHistory] = usePersistentState<boolean>(
    "evidence", "showAllHistory", false);
  // 下载交互：单文件可选格式；整包可选择随包附带的派生格式。
  const [downloadTarget, setDownloadTarget] = useState<EvidenceFile | null>(null);
  const [packTarget, setPackTarget] = useState<{ version?: string } | null>(null);
  const [packFormats, setPackFormats] = useState<string[]>([]);

  // 项目维度：为空 = 当前工作区（全局 .osh/evidence，兼容旧行为）。
  const [projects, setProjects] = useState<DashboardProject[]>([]);
  const [selectedProject, setSelectedProject] = useState<string>("");

  // 加载项目列表（失败则只保留「当前工作区（全局）」，不阻断证据页）。
  useEffect(() => {
    void (async () => {
      try {
        const res = await getDashboardProjects();
        setProjects(res.projects || []);
      } catch {
        setProjects([]);
      }
    })();
  }, []);

  // P1 渐进执行模式 (2026-10-18)
  const [incremental, setIncremental] = useState<boolean>(false);
  const [incStatus, setIncStatus] = useState<IncrementalStatus | null>(null);
  const [waitingConfirm, setWaitingConfirm] = useState<boolean>(false);
  /** 渐进模式运行中（独立于 generating，让 poll 跨多个 stage 持续）。 */
  const [incRunning, setIncRunning] = useState<boolean>(false);

  /** Poll GET /api/v1/evidence/status —— 渐进模式运行时每 1s 拉一次。 */
  const pollIncStatus = useCallback(async () => {
    try {
      const s = await apiFetch<IncrementalStatus>("/api/v1/evidence/status");
      setIncStatus(s);
      // waiting_confirm → 显示确认对话框
      setWaitingConfirm(s?.status === "waiting_confirm");
      // done/failed → 结束轮询
      if (s?.status === "done" || s?.status === "failed") {
        return false; // 停止轮询
      }
      return true;
    } catch {
      return true; // 继续轮询
    }
  }, []);

  useEffect(() => {
    if (!incRunning) return;
    let alive = true;
    const tick = async () => {
      const cont = await pollIncStatus();
      if (cont && alive) {
        setTimeout(tick, 1000);
      } else if (!cont) {
        setIncRunning(false);
        setWaitingConfirm(false);
      }
    };
    tick();
    return () => { alive = false; };
  }, [incRunning, pollIncStatus]);

  // Stage-6 (2026-09-05): 生成进度可视化
  // 后端 /api/v1/evidence/generate 是同步阻塞调用（无中间进度事件），
  // 所以前端用「耗时 + 阶段提示」做感知反馈：
  //   * 0–8s   收集证据源
  //   * 8–20s  渲染报告
  //   * 20s+   打包归档（提示耗时异常，便于用户判断是否需要查后端日志）
  // 完成后展示真实增量（生成前后文件数差值），而非假进度。
  const [genStartedAt, setGenStartedAt] = useState<number | null>(null);
  const [genElapsed, setGenElapsed] = useState(0);
  const [genResult, setGenResult] = useState<{
    added: number;
    total: number;
    elapsed_ms: number;
  } | null>(null);

  useEffect(() => {
    if (genStartedAt === null) return;
    const t = setInterval(() => {
      setGenElapsed(Date.now() - genStartedAt);
    }, 200);
    return () => clearInterval(t);
  }, [genStartedAt]);

  /** 生成阶段文案 + 进度百分比（软上限 92%，完成才到 100%）。 */
  const genPhase = (() => {
    const s = genElapsed / 1000;
    if (s < 8) return { label: "收集证据源（需求 / 测试 / 评审记录）", pct: 35 };
    if (s < 20) return { label: "渲染合规报告（追溯矩阵 / ASPICE 清单）", pct: 68 };
    if (s < 45) return { label: "打包归档证据包", pct: 88 };
    return { label: "仍在处理（耗时偏长，可查看后端日志）", pct: 92 };
  })();

  /** 返回本次加载到的文件数（供生成后计算真实增量，闭包里的 files 是旧值）。 */
  const fetchEvidence = useCallback(async (): Promise<number> => {
    let count = 0;
    const query = selectedProject
      ? `?project_id=${encodeURIComponent(selectedProject)}`
      : "";
    await apiFetch<{ files: EvidenceFile[]; count: number }>(
      `/api/v1/evidence/files${query}`,
    )
      .then((data) => {
        setFiles(data.files || []);
        count = (data.files || []).length;
        // 历史版本（生成时快照存档）——失败不影响主列表展示
        return apiFetch<{
          versions: HistoryVersion[];
          count: number;
          has_latest: boolean;
        }>(`/api/v1/evidence/history${query}`)
          .then((h) => {
            setHistory(h.versions || []);
          })
          .catch(() => {
            /* history 可选，忽略 */
          });
      })
      .catch((e: unknown) => {
        setError(errMessage(e) || "加载证据文件失败");
      })
      .finally(() => {
        setLoading(false);
      });
    return count;
  }, [selectedProject]);

  const load = useCallback(async (): Promise<number> => {
    setLoading(true);
    setError("");
    return fetchEvidence();
  }, [fetchEvidence]);

  useEffect(() => {
    void fetchEvidence();
  }, [fetchEvidence]);

  const handleGenerate = async () => {
    const before = files.length;
    const started = Date.now();
    setGenerating(true);
    setGenStartedAt(started);
    setGenElapsed(0);
    setGenResult(null);
    setError("");
    setIncStatus(null);
    setWaitingConfirm(false);
    setIncRunning(false);
    try {
      if (incremental) {
        // P1 渐进模式：先重置 → 跑 wait_pipeline → 启动 poll 等待确认
        await apiFetch("/api/v1/evidence/reset", { method: "POST" });
        await apiFetch("/api/v1/evidence/stage", {
          method: "POST",
          body: JSON.stringify({ stage: "wait_pipeline" }),
        });
        setIncRunning(true); // 启动 poll
      } else {
        // 一键模式：原有路径
        const result = await apiFetch<{
          status?: string;
          stderr?: string | null;
          returncode?: number;
        }>("/api/v1/evidence/generate", {
          method: "POST",
          body: JSON.stringify({ incremental: false }),
        });
        if (result?.status === "failed") {
          throw new Error(
            result.stderr?.trim() ||
              `证据生成失败 (returncode=${result.returncode ?? "?"})`,
          );
        }
      }
      const after = await load();
      setGenResult({
        added: Math.max(0, after - before),
        total: after,
        elapsed_ms: Date.now() - started,
      });
    } catch (e: unknown) {
      setError(errMessage(e) || "生成证据包失败");
      setIncRunning(false);
    } finally {
      setGenerating(false);
      setGenStartedAt(null);
      // incRunning 在 poll 停止时自动 false，不在 finally 里清
    }
  };

  /** P1: 渐进模式确认推进到下一阶段。 */
  const handleConfirmResume = async () => {
    try {
      setWaitingConfirm(false);
      // POST resume confirm=true，让后端推进当前 stage 并执行下一 stage
      await apiFetch("/api/v1/evidence/resume", {
        method: "POST",
        body: JSON.stringify({ confirm: true }),
      });
      // poll 会持续拉取状态
    } catch (e: unknown) {
      setError(errMessage(e) || "推进阶段失败");
    }
  };

  /** P1: 渐进模式重置（放弃当前 session）。 */
  const handleResetIncremental = async () => {
    try {
      await apiFetch("/api/v1/evidence/reset", { method: "POST" });
      setIncStatus(null);
      setWaitingConfirm(false);
      setError("");
    } catch (e: unknown) {
      setError(errMessage(e) || "重置失败");
    }
  };

  const handleDownloadPack = (extraFormats: string[] = [], version?: string) => {
    const params = new URLSearchParams();
    if (selectedProject) params.set("project_id", selectedProject);
    if (version) params.set("version", version);
    if (extraFormats.length) params.set("formats", ["md", ...extraFormats].join(","));
    const qs = params.toString();
    const a = document.createElement("a");
    a.href = `/api/v1/evidence/pack${qs ? `?${qs}` : ""}`;
    a.download = "evidence-pack.zip";
    document.body.appendChild(a);
    a.click();
    a.remove();
  };

  const handleDownloadVersion = (name: string) => {
    setPackFormats([]);
    setPackTarget({ version: name });
  };

  // 单个证据文件下载：默认下 md 真源；选择其他格式时由后端按需转换
  // （GET /api/v1/evidence/file?name=x.md&format=pdf）。
  const handleDownloadFile = (name: string, format: string = "md") => {
    const params = new URLSearchParams({ name });
    if (selectedProject) params.set("project_id", selectedProject);
    if (format !== "md") params.set("format", format);
    const a = document.createElement("a");
    a.href = `/api/v1/evidence/file?${params.toString()}`;
    a.download = format === "md" ? name : `${name.replace(/\.[^.]+$/, "")}.${format}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setDownloadTarget(null);
  };

  const visibleFiles = showAllFiles ? files : files.slice(0, FILE_COLLAPSE_LIMIT);
  const hiddenFileCount = files.length - visibleFiles.length;

  const visibleHistory =
    showAllHistory ? history : history.slice(0, HISTORY_COLLAPSE_LIMIT);
  const hiddenHistoryCount = history.length - visibleHistory.length;

  return (
    <div className="min-h-screen bg-[#0a0e17] text-[#e2e8f0]">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6">
        {/* Header */}
        <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold text-[#e2e8f0]">证据包</h1>
            <p className="mt-1 text-sm text-[#94a3b8]">
              合规证据与报告打包（<code className="text-[#64748b]">.osh/evidence</code>）
            </p>
          </div>
          <div className="flex items-center gap-2">
            {/* 项目维度：默认「当前工作区（全局）」= 旧行为不变 */}
            <div className="flex items-center gap-1.5">
              <span className="text-xs text-[#94a3b8]">项目</span>
              <Select
                value={selectedProject || "__global__"}
                onValueChange={(v) => {
                  setSelectedProject(!v || v === "__global__" ? "" : v);
                  // 切换项目时丢弃上一项目的浮层上下文。
                  setPreviewFile(null);
                  setDownloadTarget(null);
                  setPackTarget(null);
                }}
              >
                <SelectTrigger size="sm" className="w-48 border-[#1e293b]">
                  <SelectValue placeholder="当前工作区" />
                </SelectTrigger>
                <SelectContent align="end">
                  <SelectItem value="__global__">当前工作区（全局）</SelectItem>
                  {projects.map((p) => (
                    <SelectItem key={p.id} value={p.id}>
                      {p.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            {/* P1 渐进模式开关 (2026-10-18) */}
            <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={incremental}
                onChange={(e) => {
                  setIncremental(e.target.checked);
                  if (e.target.checked) void handleResetIncremental();
                }}
                className="h-3.5 w-3.5 rounded border-[#1e293b] bg-[#0a0e17] text-[#722ed1] focus:ring-[#722ed1]/50 focus:ring-offset-0"
              />
              <span className="text-xs text-[#94a3b8]">渐进模式</span>
            </label>
            <Button
              variant="outline"
              onClick={() => void load()}
              disabled={loading}
              className="border-[#1e293b] text-[#e2e8f0] hover:bg-[#1e293b]"
            >
              {loading ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <RefreshCw className="h-4 w-4" />
              )}
              刷新
            </Button>
            <Button
              onClick={() => void handleGenerate()}
              disabled={generating}
              title={
                selectedProject
                  ? "生成仍写入当前工作区（全局）；按项目生成将在后续接入"
                  : undefined
              }
              className="bg-gradient-to-r from-[#722ed1] to-[#1677ff] text-white hover:from-[#722ed1]/90 hover:to-[#1677ff]/90"
            >
              {generating ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Archive className="h-4 w-4" />
              )}
              {incremental ? "渐进生成" : "生成证据包"}
            </Button>
          </div>
        </div>

        {error && (
          <div className="mb-4 rounded-lg border border-[#ff4d4f]/20 bg-[#ff4d4f]/10 px-4 py-2.5 text-sm text-[#ff4d4f]">
            {error}
          </div>
        )}

        {/* Stage-6 (2026-09-05): 生成进度可视化
            P1 (2026-10-18): 渐进模式用后端真实状态；一键模式保留原有假进度 + 耗时推断。 */}
        {generating && !incremental && (
          <div className="mb-4 rounded-lg border border-[#722ed1]/30 bg-[#722ed1]/5 px-4 py-3">
            <div className="flex items-center justify-between gap-3 mb-2">
              <span className="flex items-center gap-2 text-xs text-[#c4b5fd]">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                {genPhase.label}
              </span>
              <span className="font-mono text-xs text-[#94a3b8] tabular-nums">
                {(genElapsed / 1000).toFixed(1)}s
              </span>
            </div>
            <div className="h-1.5 rounded-full bg-[#0a0e17] overflow-hidden">
              <div
                className="h-full bg-gradient-to-r from-[#722ed1] to-[#1677ff] transition-all duration-300"
                style={{ width: `${genPhase.pct}%` }}
              />
            </div>
          </div>
        )}

        {/* P1 渐进模式真实进度 (2026-10-18) */}
        {incremental && (generating || incStatus) && (
          <div className="mb-4 rounded-lg border border-[#722ed1]/30 bg-[#722ed1]/5 px-4 py-3">
            <div className="flex items-center justify-between gap-3 mb-2">
              <span className="flex items-center gap-2 text-xs text-[#c4b5fd]">
                {incStatus?.status === "waiting_confirm" ? (
                  <CheckCircle2 className="h-3.5 w-3.5 text-[#95de64]" />
                ) : incStatus?.status === "failed" ? (
                  <span className="text-[#ff4d4f]">⚠</span>
                ) : (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                )}
                {incStatus?.stage_label ?? "初始化..."}
                {incStatus?.error && (
                  <span className="text-[10px] text-[#ff4d4f]">— {incStatus.error}</span>
                )}
              </span>
              <span className="font-mono text-xs text-[#94a3b8] tabular-nums">
                {incStatus?.progress_pct ?? 0}%
              </span>
            </div>
            <div className="h-1.5 rounded-full bg-[#0a0e17] overflow-hidden">
              <div
                className="h-full bg-gradient-to-r from-[#722ed1] to-[#1677ff] transition-all duration-500"
                style={{ width: `${incStatus?.progress_pct ?? 0}%` }}
              />
            </div>
            {/* 阶段步骤指示器 */}
            {incStatus && (
              <div className="mt-2 flex items-center gap-1">
                {["wait_pipeline", "collect", "reports", "pack"].map((stg) => {
                  const done = incStatus.completed_stages?.includes(stg);
                  const current = incStatus.stage === stg && incStatus.status !== "done";
                  return (
                    <span
                      key={stg}
                      className={`flex-1 h-1 rounded-full transition-all ${
                        done
                          ? "bg-[#95de64]"
                          : current
                          ? "bg-[#722ed1]"
                          : "bg-[#1e293b]"
                      }`}
                      title={stg}
                    />
                  );
                })}
              </div>
            )}
          </div>
        )}

        {/* P1 渐进模式：waiting_confirm 确认对话框 */}
        {waitingConfirm && incStatus && (
          <div className="mb-4 rounded-lg border border-[#faad14]/30 bg-[#faad14]/5 px-4 py-3">
            <div className="flex items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <span className="text-[#faad14] text-lg">⏸</span>
                <div>
                  <p className="text-xs text-[#e2e8f0] font-medium">
                    {incStatus.stage_label} 已完成，请确认后进入下一阶段
                  </p>
                  <p className="text-[10px] text-[#94a3b8] mt-0.5">
                    已收集 {incStatus.artifacts_so_far?.length ?? 0} 份产物
                  </p>
                </div>
              </div>
              <div className="flex gap-1.5">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void handleResetIncremental()}
                  className="border-[#ff4d4f]/40 text-[#ff7875] hover:bg-[#ff4d4f]/10 text-xs"
                >
                  重置
                </Button>
                <Button
                  size="sm"
                  onClick={() => void handleConfirmResume()}
                  className="bg-[#722ed1] hover:bg-[#722ed1]/80 text-white text-xs"
                >
                  继续 →
                </Button>
              </div>
            </div>
          </div>
        )}

        {!generating && genResult && (
          <div className="mb-4 flex flex-wrap items-center gap-2 rounded-lg border border-[#10b981]/30 bg-[#10b981]/5 px-4 py-2.5 text-xs">
            <CheckCircle2 className="h-3.5 w-3.5 text-[#95de64]" />
            <span className="text-[#e2e8f0]">证据包生成完成</span>
            <span className="rounded bg-[#10b981]/15 px-1.5 py-0.5 text-[#95de64]">
              新增 {genResult.added} 份
            </span>
            <span className="rounded bg-[#1e293b] px-1.5 py-0.5 text-[#94a3b8]">
              共 {genResult.total} 份
            </span>
            <span className="font-mono text-[#64748b] tabular-nums">
              耗时 {(genResult.elapsed_ms / 1000).toFixed(1)}s
            </span>
            <button
              type="button"
              onClick={() => setGenResult(null)}
              className="ml-auto text-[10px] text-[#64748b] hover:text-white transition-colors"
            >
              关闭
            </button>
          </div>
        )}

        <Card className="border-[#1e293b] bg-[#111827]">
          <CardHeader>
            <CardTitle className="text-[#e2e8f0]">已生成证据文件（{files.length}）</CardTitle>
            <CardDescription className="text-[#64748b]">
              由「生成证据包」产出，涵盖需求追溯、评审记录、测试报告与 ASPICE 合规清单
            </CardDescription>
          </CardHeader>
          <CardContent>
            {loading ? (
              <div className="flex items-center gap-2 py-8 text-sm text-[#64748b]">
                <Loader2 className="h-4 w-4 animate-spin" /> 加载中…
              </div>
            ) : files.length === 0 ? (
              <div className="flex flex-col items-center gap-2 py-10 text-center text-sm text-[#64748b]">
                <FolderOpen className="h-8 w-8 text-[#334155]" />
                暂无证据文件，点击「生成证据包」开始产出合规证据
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-[#1e293b] text-left text-[#64748b]">
                      <th className="px-3 py-2 font-medium">文件</th>
                      <th className="px-3 py-2 font-medium">类型</th>
                      <th className="px-3 py-2 font-medium">大小</th>
                      <th className="px-3 py-2 font-medium">修改时间</th>
                      <th className="px-3 py-2 font-medium text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visibleFiles.map((f) => (
                      <tr
                        key={f.name}
                        className="border-b border-[#1e293b]/60 last:border-0"
                      >
                        <td className="px-3 py-2.5 text-[#e2e8f0]">
                          <span className="inline-flex items-center gap-2">
                            <FileText className="h-4 w-4 text-[#722ed1]" />
                            {f.name}
                          </span>
                        </td>
                        <td className="px-3 py-2.5">
                          <Badge className="border-[#1e293b] bg-[#0a0e17] text-[#94a3b8]">
                            {f.type || "—"}
                          </Badge>
                        </td>
                        <td className="px-3 py-2.5 text-[#94a3b8]">{fmtSize(f.size)}</td>
                        <td className="px-3 py-2.5 text-[#94a3b8]">{fmtTime(f.mtime)}</td>
                        <td className="px-3 py-2.5 text-right">
                          <div className="inline-flex items-center gap-1.5 justify-end">
                            {(f.type === "md" ||
                              f.type === "html" ||
                              f.type === "htm" ||
                              f.type === "pdf" ||
                              f.type === "txt") && (
                              <button
                                onClick={() => setPreviewFile(f)}
                                title={`预览 ${f.name}`}
                                className="inline-flex items-center gap-1.5 rounded-md border border-[#722ed1]/40 bg-[#722ed1]/10 px-2.5 py-1 text-xs text-[#c4b5fd] transition-colors hover:bg-[#722ed1]/20 hover:text-white"
                              >
                                <Eye className="h-3.5 w-3.5" />
                                预览
                              </button>
                            )}
                            <button
                              onClick={() => setDownloadTarget(f)}
                              title={`下载 ${f.name}（可选格式）`}
                              className="inline-flex items-center gap-1.5 rounded-md border border-[#1e293b] px-2.5 py-1 text-xs text-[#e2e8f0] transition-colors hover:bg-[#1e293b]"
                            >
                              <Download className="h-3.5 w-3.5" />
                              下载
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {files.length > FILE_COLLAPSE_LIMIT && (
              <div className="mt-3 flex items-center justify-center gap-2 border-t border-[#1e293b] pt-3">
                <button
                  onClick={() => setShowAllFiles((v) => !v)}
                  className="inline-flex items-center gap-1.5 rounded-md border border-[#1e293b] px-3 py-1.5 text-xs text-[#94a3b8] transition-colors hover:bg-[#1e293b] hover:text-[#e2e8f0]"
                >
                  {showAllFiles ? (
                    <>
                      <ChevronUp className="h-3.5 w-3.5" />
                      收起（仅显示前 {FILE_COLLAPSE_LIMIT} 条）
                    </>
                  ) : (
                    <>
                      <ChevronDown className="h-3.5 w-3.5" />
                      展开剩余 {hiddenFileCount} 条（共 {files.length} 条）
                    </>
                  )}
                </button>
              </div>
            )}
          </CardContent>
        </Card>

        <Card className="mt-4 border-[#1e293b] bg-[#111827]">
          <CardHeader>
            <CardTitle className="text-[#e2e8f0]">历史版本（{history.length}）</CardTitle>
            <CardDescription className="text-[#64748b]">
              每次「生成证据包」会自动快照存档，可随时回看并下载任一历史版本
            </CardDescription>
          </CardHeader>
          <CardContent>
            {loading ? (
              <div className="flex items-center gap-2 py-8 text-sm text-[#64748b]">
                <Loader2 className="h-4 w-4 animate-spin" /> 加载中…
              </div>
            ) : history.length === 0 ? (
              <div className="flex flex-col items-center gap-2 py-10 text-center text-sm text-[#64748b]">
                <FolderOpen className="h-8 w-8 text-[#334155]" />
                暂无历史版本，生成一次证据包后将自动存档
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-[#1e293b] text-left text-[#64748b]">
                      <th className="px-3 py-2 font-medium">版本</th>
                      <th className="px-3 py-2 font-medium">大小</th>
                      <th className="px-3 py-2 font-medium">生成时间</th>
                      <th className="px-3 py-2 font-medium text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visibleHistory.map((v) => (
                      <tr
                        key={v.name}
                        className="border-b border-[#1e293b]/60 last:border-0"
                      >
                        <td className="px-3 py-2.5 text-[#e2e8f0]">
                          <span className="inline-flex items-center gap-2">
                            <Archive className="h-4 w-4 text-[#722ed1]" />
                            {v.name}
                          </span>
                        </td>
                        <td className="px-3 py-2.5 text-[#94a3b8]">{fmtSize(v.size)}</td>
                        <td className="px-3 py-2.5 text-[#94a3b8]">{fmtTime(v.mtime)}</td>
                        <td className="px-3 py-2.5 text-right">
                          <button
                            onClick={() => handleDownloadVersion(v.name)}
                            className="inline-flex items-center gap-1.5 rounded-md border border-[#1e293b] px-2.5 py-1 text-xs text-[#e2e8f0] transition-colors hover:bg-[#1e293b]"
                          >
                            <Download className="h-3.5 w-3.5" />
                            下载
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {history.length > HISTORY_COLLAPSE_LIMIT && (
              <div className="mt-3 flex items-center justify-center gap-2 border-t border-[#1e293b] pt-3">
                <button
                  onClick={() => setShowAllHistory((v) => !v)}
                  className="inline-flex items-center gap-1.5 rounded-md border border-[#1e293b] px-3 py-1.5 text-xs text-[#94a3b8] transition-colors hover:bg-[#1e293b] hover:text-[#e2e8f0]"
                >
                  {showAllHistory ? (
                    <>
                      <ChevronUp className="h-3.5 w-3.5" />
                      收起（仅显示前 {HISTORY_COLLAPSE_LIMIT} 条）
                    </>
                  ) : (
                    <>
                      <ChevronDown className="h-3.5 w-3.5" />
                      展开剩余 {hiddenHistoryCount} 条（共 {history.length} 条）
                    </>
                  )}
                </button>
              </div>
            )}
          </CardContent>
        </Card>

        <div className="mt-4 flex items-center gap-3">
          <Button
            onClick={() => {
              setPackFormats([]);
              setPackTarget({});
            }}
            disabled={files.length === 0}
            variant="outline"
            className="border-[#1e293b] text-[#e2e8f0] hover:bg-[#1e293b] disabled:opacity-50"
          >
            <Download className="h-4 w-4" />
            下载完整合规包（ZIP）
          </Button>
          <span className="text-xs text-[#64748b]">
            默认包含 Markdown 真源与机器校验文件；下载前可按需附加 HTML / Excel / PDF
          </span>
        </div>
      </div>

      {/* 内嵌预览 Dialog —— Portal 渲染到 body，位置无关 */}
      <EvidencePreviewDialog
        open={previewFile !== null}
        file={previewFile}
        projectId={selectedProject}
        onOpenChange={(open) => {
          if (!open) setPreviewFile(null);
        }}
      />

      {/* 单文件下载：选择格式（md 真源即时下载，其余按需转换） */}
      <Dialog
        open={downloadTarget !== null}
        onOpenChange={(open) => {
          if (!open) setDownloadTarget(null);
        }}
      >
        <DialogContent size="sm">
          <DialogHeader>
            <DialogTitle>下载证据文件</DialogTitle>
            <DialogDescription className="break-all">
              {downloadTarget?.name} · 选择保存格式
            </DialogDescription>
          </DialogHeader>
          <div className="grid grid-cols-2 gap-2">
            {DOWNLOAD_FORMATS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => downloadTarget && handleDownloadFile(downloadTarget.name, opt.id)}
                className="flex flex-col items-start gap-0.5 rounded-lg border border-[#1e293b] px-3 py-2 text-left transition-colors hover:border-[#722ed1]/50 hover:bg-[#722ed1]/10"
              >
                <span className="flex items-center gap-1.5 text-xs font-medium text-[#e2e8f0]">
                  <FileText className="h-3.5 w-3.5 text-[#c4b5fd]" />
                  {opt.label}
                </span>
                <span className="text-[10px] text-[#64748b]">{opt.hint}</span>
              </button>
            ))}
          </div>
          <p className="text-[10px] text-[#64748b]">
            Markdown 为生成真源；其他格式由服务端即时转换，首次可能稍慢，之后命中缓存。
          </p>
        </DialogContent>
      </Dialog>

      {/* 整包下载：勾选随包附带的派生格式 */}
      <Dialog
        open={packTarget !== null}
        onOpenChange={(open) => {
          if (!open) setPackTarget(null);
        }}
      >
        <DialogContent size="sm">
          <DialogHeader>
            <DialogTitle>下载合规包</DialogTitle>
            <DialogDescription>
              {packTarget?.version ? `历史版本 ${packTarget.version}` : "当前版本"} · 选择随包附带的格式
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-wrap gap-2">
            {DOWNLOAD_FORMATS.filter((f) => f.id !== "md").map((opt) => {
              const selected = packFormats.includes(opt.id);
              return (
                <button
                  key={opt.id}
                  type="button"
                  title={opt.hint}
                  onClick={() =>
                    setPackFormats((prev) =>
                      prev.includes(opt.id)
                        ? prev.filter((f) => f !== opt.id)
                        : [...prev, opt.id],
                    )
                  }
                  className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs transition-colors ${
                    selected
                      ? "border-[#722ed1]/60 bg-[#722ed1]/15 text-[#c4b5fd]"
                      : "border-[#1e293b] text-[#64748b] hover:bg-[#1e293b] hover:text-[#e2e8f0]"
                  }`}
                >
                  {selected && <CheckCircle2 className="h-3 w-3" />}
                  {opt.label}
                </button>
              );
            })}
          </div>
          <p className="text-[10px] text-[#64748b]">
            包内始终含 Markdown 与机器校验文件；勾选后转换产物会追加进 ZIP 并同步写入
            manifest.json。PDF 首次转换较慢。
          </p>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setPackTarget(null)}
              className="border-[#1e293b] text-[#94a3b8]"
            >
              取消
            </Button>
            <Button
              onClick={() => {
                if (!packTarget) return;
                handleDownloadPack(packFormats, packTarget.version);
                setPackTarget(null);
              }}
              className="bg-gradient-to-r from-[#722ed1] to-[#1677ff] text-white"
            >
              <Download className="h-4 w-4" />
              开始下载
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
