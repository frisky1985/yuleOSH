"use client";

import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import {
  buildReplayTimeline,
  groupReplaySteps,
  loadReplayManifest,
  replayStepStatusAt,
  getReplayArtifactUrl,
  type ReplayManifest,
  type ReplayPlaybackStatus,
} from "@/lib/demo-replay";
import { ReplayEvidencePanel } from "@/components/demo/replay-evidence-panel";

const PLAYBACK_TARGET_MS = 30_000; // 默认 30s 播完（speed=1）
const SPEEDS = [1, 2, 4] as const;

type Phase = "loading" | "ready" | "error";

interface State {
  phase: Phase;
  manifest: ReplayManifest | null;
  error: string | null;
}

type Action =
  | { type: "LOAD_OK"; manifest: ReplayManifest }
  | { type: "LOAD_ERR"; error: string };

function reducer(state: State, action: Action): State {
  switch (action.type) {
    case "LOAD_OK":
      return { phase: "ready", manifest: action.manifest, error: null };
    case "LOAD_ERR":
      return { phase: "error", manifest: null, error: action.error };
    default:
      return state;
  }
}

function outcomeBadge(outcome: string | null): { label: string; cls: string } {
  switch (outcome) {
    case "green":
    case "passed":
      return { label: "通过 · GREEN", cls: "bg-green-900/40 text-green-300 border-green-700/60" };
    case "unverified":
      return { label: "未验证 · UNVERIFIED", cls: "bg-amber-900/40 text-amber-300 border-amber-700/60" };
    case "red":
    case "failed":
      return { label: "未通过 · RED", cls: "bg-red-900/40 text-red-300 border-red-700/60" };
    default:
      return { label: outcome ? outcome.toUpperCase() : "未知", cls: "bg-gray-800 text-gray-300 border-gray-700" };
  }
}

function statusCls(s: ReplayPlaybackStatus): string {
  switch (s) {
    case "completed":
      return "bg-green-900/20 border-green-700/50 text-green-300";
    case "failed":
      return "bg-red-900/20 border-red-700/60 text-red-300";
    case "skipped":
      return "bg-gray-800/40 border-gray-600/50 text-gray-400";
    case "running":
      return "bg-blue-900/30 border-blue-500 text-blue-300";
    case "pending":
      return "bg-gray-800/20 border-gray-700/30 text-gray-500";
    case "not-run":
    default:
      return "bg-gray-900/30 border-gray-800 text-gray-600";
  }
}

function statusLabel(s: ReplayPlaybackStatus): string {
  switch (s) {
    case "completed":
      return "完成";
    case "failed":
      return "失败";
    case "skipped":
      return "跳过";
    case "running":
      return "运行中";
    case "pending":
      return "等待";
    case "not-run":
    default:
      return "未运行";
  }
}

export default function DemoPage() {
  const [state, dispatch] = useReducer(reducer, { phase: "loading", manifest: null, error: null });
  const [playing, setPlaying] = useState(false);
  const [cursorMs, setCursorMs] = useState(0);
  const [speed, setSpeed] = useState<number>(1);
  const [groupIdx, setGroupIdx] = useState(0);
  const cursorRef = useRef(0);

  const manifest = state.manifest;
  const timeline = useMemo(() => (manifest ? buildReplayTimeline(manifest) : null), [manifest]);
  const groups = useMemo(() => (manifest ? groupReplaySteps(manifest.steps) : []), [manifest]);

  const load = useCallback(async () => {
    dispatch({ type: "LOAD_ERR", error: "" });
    try {
      const m = await loadReplayManifest();
      dispatch({ type: "LOAD_OK", manifest: m });
    } catch (e) {
      dispatch({ type: "LOAD_ERR", error: e instanceof Error ? e.message : String(e) });
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // 播放游标：单一 interval，依赖 [playing, manifest]，用 ref 避免每帧重建
  useEffect(() => {
    if (!playing || !timeline || !timeline.supported) return;
    const total = timeline.totalMs;
    const id = window.setInterval(() => {
      const advance = Math.max(1, Math.round((total / PLAYBACK_TARGET_MS) * 100 * speed));
      let next = cursorRef.current + advance;
      if (next >= total) {
        next = total;
        cursorRef.current = next;
        setCursorMs(next);
        setPlaying(false);
      } else {
        cursorRef.current = next;
        setCursorMs(next);
      }
    }, 100);
    return () => window.clearInterval(id);
  }, [playing, timeline, speed]);

  const handlePlay = useCallback(() => {
    if (!timeline?.supported) return;
    if (cursorRef.current >= timeline.totalMs) {
      cursorRef.current = 0;
      setCursorMs(0);
    }
    setPlaying(true);
  }, [timeline]);

  const handleSeek = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const v = Number(e.target.value);
      cursorRef.current = v;
      setCursorMs(v);
    },
    []
  );

  const showPlayback = timeline?.supported && (playing || cursorMs > 0);

  return (
    <main className="min-h-screen bg-gradient-to-br from-gray-900 via-gray-950 to-black text-white">
      <div className="max-w-6xl mx-auto px-4 py-10">
        {/* 头部 */}
        <header className="mb-8">
          <div className="flex items-center gap-2 mb-3">
            <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-blue-900/50 text-blue-300 border border-blue-700/50">
              真实运行回放
            </span>
            <span className="text-xs text-gray-500">REAL RUN · 非合成数据</span>
          </div>
          <h1 className="text-3xl font-bold mb-2 bg-gradient-to-r from-blue-400 to-purple-500 bg-clip-text text-transparent">
            yuleOSH Pipeline · 真实运行回放
          </h1>

          {state.phase === "loading" && (
            <p className="text-gray-500 animate-pulse">加载回放数据中…</p>
          )}
          {state.phase === "error" && (
            <div className="mt-4 rounded-xl border border-red-700/60 bg-red-900/20 p-4">
              <p className="text-red-300 text-sm">加载失败：{state.error}</p>
              <button
                onClick={load}
                className="mt-2 px-4 py-1.5 text-sm rounded-lg bg-gray-800 hover:bg-gray-700 border border-gray-700"
              >
                重试
              </button>
            </div>
          )}
        </header>

        {manifest && timeline && (
          <>
            {/* 运行元信息 */}
            <section className="rounded-2xl border border-gray-700/50 bg-gray-900/50 p-5 mb-6">
              <dl className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-sm">
                <div>
                  <dt className="text-gray-500 text-xs">Run ID</dt>
                  <dd className="font-mono text-blue-300">
                    <span>{manifest.run.id}</span>
                  </dd>
                </div>
                <div>
                  <dt className="text-gray-500 text-xs">项目</dt>
                  <dd className="text-gray-200">{manifest.run.project}</dd>
                </div>
                <div>
                  <dt className="text-gray-500 text-xs">结果</dt>
                  <dd>
                    <span
                      className={`inline-block px-2 py-0.5 rounded-md text-xs border ${outcomeBadge(manifest.run.outcome).cls}`}
                    >
                      {outcomeBadge(manifest.run.outcome).label}
                    </span>
                  </dd>
                </div>
                <div>
                  <dt className="text-gray-500 text-xs">步数</dt>
                  <dd className="text-gray-200">{manifest.steps.length} 步</dd>
                </div>
                <div>
                  <dt className="text-gray-500 text-xs">时间线</dt>
                  <dd className={timeline.supported ? "text-green-300" : "text-amber-400"}>
                    {timeline.supported ? "可播放" : "不可用（缺时间戳）"}
                  </dd>
                </div>
                <div>
                  <dt className="text-gray-500 text-xs">源 Commit</dt>
                  <dd className="font-mono text-gray-400 text-xs">
                    {manifest.run.source_commit?.slice(0, 10) ?? "—"}
                  </dd>
                </div>
                <div>
                  <dt className="text-gray-500 text-xs">产物数</dt>
                  <dd className="text-gray-200">{Object.keys(manifest.artifacts).length}</dd>
                </div>
                <div>
                  <dt className="text-gray-500 text-xs">Spec SHA-256</dt>
                  <dd className="font-mono text-gray-400 text-xs">
                    {manifest.run.spec_sha256?.slice(0, 12) ?? "—"}…
                  </dd>
                </div>
              </dl>
            </section>

            {/* 时间线控件 */}
            {timeline.supported ? (
              <section className="rounded-2xl border border-gray-700/50 bg-gray-900/50 p-4 mb-6">
                <div className="flex items-center gap-3 mb-2">
                  <button
                    onClick={playing ? () => setPlaying(false) : handlePlay}
                    aria-label={playing ? "暂停播放" : "开始播放"}
                    className="px-4 py-2 rounded-lg bg-gradient-to-r from-blue-600 to-purple-600 hover:from-blue-500 hover:to-purple-500 text-sm font-semibold"
                  >
                    {playing ? "⏸ 暂停" : "▶ 播放"}
                  </button>
                  <div className="flex gap-1">
                    {SPEEDS.map((s) => (
                      <button
                        key={s}
                        onClick={() => setSpeed(s)}
                        className={`px-2 py-1 text-xs rounded ${
                          speed === s ? "bg-blue-700 text-white" : "bg-gray-800 text-gray-400 hover:bg-gray-700"
                        }`}
                      >
                        {s}x
                      </button>
                    ))}
                  </div>
                  <span className="text-xs text-gray-500 ml-auto">
                    {(cursorMs / 1000).toFixed(1)}s / {(timeline.totalMs / 1000).toFixed(1)}s
                  </span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={timeline.totalMs}
                  value={cursorMs}
                  onChange={handleSeek}
                  className="w-full accent-blue-500"
                  aria-label="回放进度"
                />
              </section>
            ) : (
              <p className="text-xs text-amber-400/80 mb-6">
                ⚠ 时间线不可用：部分步骤缺起止时间戳，已禁用自动播放。下方展示各步骤终态。
              </p>
            )}

            <div className="grid lg:grid-cols-[1fr_360px] gap-6">
              {/* 步骤列表（按阶段分组） */}
              <div className="space-y-5">
                {groups.map((g, gi) => (
                  <div
                    key={g.label}
                    className={`rounded-xl border p-4 transition ${
                      gi === groupIdx ? "border-blue-600/60 bg-gray-900/60" : "border-gray-700/40 bg-gray-900/30"
                    }`}
                  >
                    <button
                      onClick={() => setGroupIdx(gi)}
                      className="w-full text-left flex items-center justify-between mb-2"
                    >
                      <h2 className="font-semibold text-sm text-gray-200">{g.label}</h2>
                      <span className="text-xs text-gray-500">{g.steps.length} 步</span>
                    </button>
                    <ul className="space-y-1">
                      {g.steps.map((step) => {
                        const idx = step.index - 1;
                        const disp = showPlayback
                          ? replayStepStatusAt(timeline, cursorMs, idx)
                          : step.status;
                        return (
                          <li
                            key={step.key}
                            className={`flex items-center gap-2 rounded-lg border px-2.5 py-1.5 text-xs ${statusCls(disp)}`}
                          >
                            <span className="text-gray-500 w-7">#{step.index}</span>
                            <span className="flex-1 truncate">{step.name}</span>
                            <span className="text-gray-500">{step.agent}</span>
                            <span className="font-medium">{statusLabel(disp)}</span>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                ))}
              </div>

              {/* 证据面板 */}
              <div className="lg:sticky lg:top-4 h-fit">
                {groups[groupIdx] && (
                  <ReplayEvidencePanel manifest={manifest} group={groups[groupIdx]} />
                )}
                <div className="mt-4 text-xs text-gray-600 leading-relaxed">
                  回放数据由
                  <a
                    href={getReplayArtifactUrl(manifest.source_spec.url)}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-blue-500 hover:underline mx-1"
                  >
                    源 Spec
                  </a>
                  驱动，门禁与产物均来自本次真实运行，未做任何美化。
                </div>
              </div>
            </div>
          </>
        )}
      </div>
    </main>
  );
}
