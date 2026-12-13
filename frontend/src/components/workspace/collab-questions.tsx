"use client";

// CollabQuestions — 定向单 agent 问答（ADR-003 P1）。
//
// 只读约束：问答不改流水线状态、不产出代码，回答必须带工件引用（citations）。
// 数据来源是审计表 GET/POST /workspaces/{wid}/questions，与看板/时间线的
// useWorkspace state 相互独立（审计记录由后端落库，不参与 SSE 投影）。
import { useCallback, useEffect, useState } from "react";
import { AlertCircle, FileText, Loader2, MessageSquare, Send } from "lucide-react";

import { apiFetch } from "@/lib/api-fetch";

/** 与后端 agent_registry.AGENT_ROLES 的键保持一致（1:1 角色）。 */
const AGENTS = ["小明", "小克", "小马", "小仓", "Hermes", "Claude", "Codex", "QEMU"];

export interface QaCitation {
  artifact: string;
  evidence_id: string | null;
}

export interface QaMessageRow {
  id: number;
  seq: number;
  actor: string;
  role: string | null;
  kind: string;
  status: string | null;
  artifact_ref: string | null;
  text: string;
  created_at: string;
}

export interface QaAnswer {
  agent: string;
  role: string;
  run_id: string | null;
  answer: string;
  citations: QaCitation[];
  grounded: boolean;
  code_grounded: boolean;
  context_mode: string;
  messages: QaMessageRow[];
}

export interface CollabQuestionsProps {
  workspaceId: number | null;
  projectId: string;
  runId: string | null;
}

function friendlyError(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err);
  if (raw === "demo_readonly") return "演示租户为只读，不能发起协作问答";
  if (raw === "unknown_agent") return "该角色不支持问答";
  if (raw === "question_too_long") return "问题过长（上限 2000 字）";
  return raw;
}

export function CollabQuestions({ workspaceId, projectId, runId }: CollabQuestionsProps) {
  const [agent, setAgent] = useState(AGENTS[0]);
  const [question, setQuestion] = useState("");
  const [rows, setRows] = useState<QaMessageRow[]>([]);
  const [answer, setAnswer] = useState<QaAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [sending, setSending] = useState(false);

  const load = useCallback(async () => {
    if (workspaceId == null) {
      setRows([]);
      return;
    }
    setLoading(true);
    try {
      const qs = new URLSearchParams({ limit: "50" });
      if (runId) qs.set("run_id", runId);
      const data = await apiFetch<{ messages: QaMessageRow[] }>(
        `/api/v1/workspaces/${workspaceId}/questions?${qs.toString()}`,
      );
      setRows(data.messages ?? []);
      setError(null);
    } catch (err) {
      setError(friendlyError(err));
    } finally {
      setLoading(false);
    }
  }, [workspaceId, runId]);

  useEffect(() => {
    void load();
  }, [load]);

  const ask = async () => {
    const text = question.trim();
    if (workspaceId == null || !text || sending) return;
    setSending(true);
    setError(null);
    try {
      const data = await apiFetch<QaAnswer>(`/api/v1/workspaces/${workspaceId}/questions`, {
        method: "POST",
        body: JSON.stringify({ agent, question: text, project_id: projectId }),
      });
      setAnswer(data);
      setQuestion("");
      await load();
    } catch (err) {
      setError(friendlyError(err));
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="flex flex-col gap-3 rounded-lg border border-[#1e293b] bg-[#0a0e17]/60 p-4" data-testid="collab-questions">
      <div className="flex items-center gap-2">
        <MessageSquare className="h-4 w-4 text-[#722ed1]" />
        <h3 className="text-sm font-semibold text-[#e2e8f0]">定向问答（只读）</h3>
        <span className="text-[11px] text-[#64748b]">一次问一个角色，回答必须带工件依据</span>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <select
          data-testid="qa-agent"
          value={agent}
          onChange={(e) => setAgent(e.target.value)}
          aria-label="选择角色"
          className="rounded-md border border-[#1e293b] bg-[#111827] px-2 py-1.5 text-xs text-[#cbd5e1]"
        >
          {AGENTS.map((a) => (
            <option key={a} value={a}>
              {a}
            </option>
          ))}
        </select>
        <input
          data-testid="qa-input"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && void ask()}
          placeholder="例如：小马为什么判测试失败？失败用例在哪个产物里？"
          className="min-w-[240px] flex-1 rounded-md border border-[#1e293b] bg-[#111827] px-2 py-1.5 text-xs text-[#e2e8f0]"
        />
        <button
          type="button"
          data-testid="qa-send"
          onClick={() => void ask()}
          disabled={sending || workspaceId == null || !question.trim()}
          className="inline-flex items-center gap-1 rounded-md bg-[#722ed1] px-2.5 py-1.5 text-xs font-medium text-white disabled:opacity-40"
        >
          {sending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
          提问
        </button>
      </div>

      {error && (
        <div
          data-testid="qa-error"
          className="flex items-center gap-2 rounded-md border border-[#ef4444]/30 bg-[#ef4444]/10 px-3 py-2 text-xs text-[#fecaca]"
        >
          <AlertCircle className="h-4 w-4 shrink-0" /> {error}
        </div>
      )}

      {answer && (
        <div
          data-testid="qa-answer"
          data-grounded={answer.grounded ? "true" : "false"}
          className={`rounded-md border px-3 py-2 text-xs whitespace-pre-wrap ${
            answer.grounded
              ? "border-[#1e293b] bg-[#0a0e17]/80 text-[#cbd5e1]"
              : "border-[#f59e0b]/40 bg-[#f59e0b]/10 text-[#fde68a]"
          }`}
        >
          <div className="mb-1 flex items-center gap-2 text-[10px] uppercase tracking-wide text-[#64748b]">
            <span>{answer.agent}</span>
            <span>{answer.grounded ? "grounded" : "ungrounded"}</span>
            <span>context: {answer.context_mode}</span>
          </div>
          {answer.answer}
          {answer.citations.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1.5" data-testid="qa-citations">
              {answer.citations.map((c) => (
                <span
                  key={c.artifact}
                  title={c.artifact}
                  className="inline-flex max-w-full items-center gap-1 rounded border border-[#1e293b] bg-[#0a0e17] px-1.5 py-0.5 text-[10px] text-[#7dd3fc]"
                >
                  <FileText className="h-3 w-3 shrink-0" />
                  <span className="truncate">{c.artifact}</span>
                </span>
              ))}
            </div>
          )}
        </div>
      )}

      {rows.length > 0 && (
        <ol className="space-y-1.5" data-testid="qa-history">
          {rows.map((r) => (
            <li key={r.id} className="flex gap-2 text-[11px]">
              <span className="w-14 shrink-0 text-[#64748b]">{r.actor}</span>
              <span className="shrink-0 rounded bg-[#1e293b] px-1.5 text-[10px] uppercase text-[#94a3b8]">
                {r.kind}
              </span>
              <span className={r.kind === "answer" ? "text-[#cbd5e1]" : "text-[#94a3b8]"}>{r.text}</span>
            </li>
          ))}
        </ol>
      )}

      {loading && rows.length === 0 && (
        <div className="text-[11px] text-[#64748b]">加载问答记录…</div>
      )}
    </div>
  );
}
