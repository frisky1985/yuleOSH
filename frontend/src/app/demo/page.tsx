"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ReplayEvidencePanel } from "@/components/demo/replay-evidence-panel";
import {
  appBasePath,
  buildReplayTimeline,
  formatDuration,
  groupReplaySteps,
  loadReplayManifest,
  outcomeMeta,
  replayStepStatusAt,
  statusLabel,
  type ReplayManifest,
  type ReplayStepStatus,
} from "@/lib/demo-replay";

const SPEEDS = [1, 2, 4] as const;

const STATUS_TONE: Record<ReplayStepStatus, string> = {
  completed: "text-emerald-400",
  failed: "text-red-400",
  skipped: "text-amber-400",
  running: "text-blue-400",
  pending: "text-slate-500",
  "not-run": "text-slate-600",
};

const OUTCOME_TONE = {
  green: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
  amber: "border-amber-500/40 bg-amber-500/10 text-amber-300",
  red: "border-red-500/40 bg-red-500/10 text-red-300",
  slate: "border-slate-600/40 bg-slate-600/10 text-slate-300",
} as const;

export default function DemoPage() {
  const [manifest, setManifest] = useState<ReplayManifest | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>(1);
  const elapsedRef = useRef(0);

  const base = useMemo(
    () => (typeof window === "undefined" ? "" : appBasePath(window.location.pathname)),
    [],
  );

  useEffect(() => {
    let cancelled = false;
    loadReplayManifest(`${base}/demo-replay/manifest.json`)
      .then((data) => {
        if (!cancelled) setManifest(data);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [base]);

  const timeline = useMemo(
    () => (manifest ? (manifest.timeline_supported ? buildReplayTimeline(manifest.steps) : null) : null),
    [manifest],
  );
  const duration = timeline?.duration ?? 0;
  const stages = useMemo(() => (manifest ? groupReplaySteps(manifest.steps) : []), [manifest]);

  useEffect(() => {
    if (!playing || !timeline) return;
    const id = setInterval(() => {
      const next = Math.min(timeline.duration, elapsedRef.current + 0.1 * speed);
      elapsedRef.current = next;
      setElapsed(next);
      if (next >= timeline.duration) {
        clearInterval(id);
        setPlaying(false);
      }
    }, 100);
    return () => clearInterval(id);
  }, [playing, speed, timeline]);

  const seek = useCallback((value: number) => {
    elapsedRef.current = value;
    setElapsed(value);
  }, []);

  const togglePlay = useCallback(() => {
    if (!timeline) return;
    if (playing) {
      setPlaying(false);
      return;
    }
    if (elapsedRef.current >= timeline.duration) seek(0);
    setPlaying(true);
  }, [playing, timeline, seek]);

  if (error) {
    return (
      <main className="min-h-screen bg-slate-950 px-4 py-20 text-slate-200">
        <div className="mx-auto max-w-2xl rounded-2xl border border-red-500/30 bg-red-500/5 p-6">
          <h1 className="mb-2 text-xl font-semibold text-red-300">回放数据加载失败</h1>
          <p className="mb-4 text-sm text-slate-400">{error}</p>
          <p className="text-xs text-slate-500">
            该页面只展示真实运行导出物。请先执行
            <code className="mx-1 rounded bg-slate-900 px-1.5 py-0.5 text-slate-300">
              python3 scripts/export_demo_replay.py --session-dir &lt;run&gt; --project &lt;name&gt;
            </code>
            生成 <code className="rounded bg-slate-900 px-1.5 py-0.5 text-slate-300">frontend/public/demo-replay</code> 后再构建。
          </p>
        </div>
      </main>
    );
  }

  if (!manifest) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-slate-950 text-slate-400">
        <p className="animate-pulse text-sm">加载真实运行回放…</p>
      </main>
    );
  }

  const outcome = outcomeMeta(manifest.run.outcome);
  const artifactCount = Object.keys(manifest.artifacts).length;

  return (
    <main className="min-h-screen bg-slate-950 text-slate-100">
      <div className="mx-auto max-w-6xl px-4 py-10">
        <header className="mb-8">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <span className="rounded-full border border-blue-500/40 bg-blue-500/10 px-3 py-1 text-xs font-medium text-blue-300">
              真实运行回放
            </span>
            <span className="rounded-full border border-slate-700 px-3 py-1 text-xs text-slate-400">
              REAL RUN · 非合成数据
            </span>
          </div>
          <h1 className="text-2xl font-bold text-slate-50 sm:text-3xl">
            yuleOSH Pipeline · 真实运行回放
          </h1>
          <p className="mt-2 text-sm text-slate-400">
            {manifest.run.project} · Run {manifest.run.id}
            {manifest.run.source_commit ? ` · ${manifest.run.source_commit.slice(0, 10)}` : ""}
          </p>
        </header>

        <section className="mb-6 grid grid-cols-2 gap-3 sm:grid-cols-4" aria-label="运行概况">
          <Stat label="Run ID" value={manifest.run.id} mono />
          <Stat label="项目" value={manifest.run.project} />
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3">
            <p className="text-xs text-slate-500">结果</p>
            <span className={`mt-1 inline-block rounded-full border px-2 py-0.5 text-xs ${OUTCOME_TONE[outcome.tone]}`}>
              {outcome.label}
            </span>
          </div>
          <Stat label="步数" value={`${manifest.steps.length} 步`} />
          <Stat label="时间线" value={timeline ? "可播放" : "不可用"} />
          <Stat label="产物数" value={String(artifactCount)} />
          <Stat label="源 Commit" value={manifest.run.source_commit?.slice(0, 10) ?? "—"} mono />
          <Stat label="Spec SHA-256" value={manifest.run.spec_sha256 ? `${manifest.run.spec_sha256.slice(0, 12)}…` : "—"} mono />
        </section>

        <section className="mb-6 rounded-2xl border border-slate-800 bg-slate-900/60 p-5" aria-label="回放控制">
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={togglePlay}
              disabled={!timeline}
              aria-label={playing ? "暂停" : "播放"}
              className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition hover:bg-blue-500 disabled:cursor-not-allowed disabled:bg-slate-700 disabled:text-slate-400"
            >
              {playing ? "⏸ 暂停" : "▶ 播放"}
            </button>
            <div className="flex gap-1">
              {SPEEDS.map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => setSpeed(s)}
                  aria-pressed={speed === s}
                  className={`rounded px-2 py-1 text-xs ${
                    speed === s
                      ? "bg-blue-500/20 text-blue-300"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {s}x
                </button>
              ))}
            </div>
            <span className="text-xs tabular-nums text-slate-400">
              {formatDuration(elapsed)} / {formatDuration(duration)}
            </span>
          </div>
          <input
            type="range"
            min={0}
            max={Math.max(duration, 0.1)}
            step={0.1}
            value={elapsed}
            disabled={!timeline}
            aria-label="时间线进度"
            onChange={(e) => seek(Number(e.target.value))}
            className="mt-3 w-full accent-blue-500 disabled:opacity-40"
          />
          {!timeline && (
            <p className="mt-2 text-xs text-amber-400">
              本次运行缺少完整起止时间戳，时间线不可播放（不会用模拟时长代替）。
            </p>
          )}
        </section>

        <section className="mb-6 space-y-4" aria-label="步骤明细">
          {stages.map((stage) => (
            <div key={stage.id} className="rounded-2xl border border-slate-800 bg-slate-900/40 p-4">
              <div className="mb-2 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-slate-200">{stage.label}</h2>
                <span className="text-xs text-slate-500">{stage.steps.length} 步</span>
              </div>
              <ul className="divide-y divide-slate-800/70">
                {stage.steps.map((step) => {
                  const replayStatus = replayStepStatusAt(step, timeline, elapsed);
                  const isCurrent = replayStatus === "running";
                  const isFuture = timeline ? replayStatus === "pending" : false;
                  return (
                    <li
                      key={step.key}
                      className={`flex flex-wrap items-center gap-2 py-1.5 transition-opacity ${
                        isFuture ? "opacity-40" : "opacity-100"
                      } ${isCurrent ? "rounded bg-blue-500/5 ring-1 ring-blue-500/30" : ""}`}
                    >
                      <span className="w-10 shrink-0 text-xs text-slate-500">#{step.index}</span>
                      <span className="min-w-0 flex-1 truncate text-sm text-slate-200">{step.name}</span>
                      <span className="text-xs text-slate-500">{step.agent}</span>
                      <span className={`w-14 text-right text-xs ${STATUS_TONE[step.status]}`}>
                        {statusLabel(step.status)}
                      </span>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </section>

        <ReplayEvidencePanel manifest={manifest} base={base} />

        <footer className="mt-8 border-t border-slate-800 pt-4 text-xs text-slate-500">
          回放数据由源 Spec 驱动，门禁与产物均来自本次真实运行，未做任何美化。
        </footer>
      </div>
    </main>
  );
}

function Stat({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3">
      <p className="text-xs text-slate-500">{label}</p>
      <p className={`mt-1 truncate text-sm text-slate-200 ${mono ? "font-mono" : ""}`} title={value}>
        {value}
      </p>
    </div>
  );
}
