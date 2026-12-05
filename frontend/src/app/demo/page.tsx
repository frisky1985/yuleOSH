'use client';

import { useEffect, useMemo, useState } from 'react';
import ReplayEvidencePanel from '@/components/demo/replay-evidence-panel';
import {
  buildReplayTimeline,
  getReplayArtifactUrl,
  groupReplaySteps,
  loadReplayManifest,
  replayStepStatusAt,
  type ReplayManifest,
  type ReplayStage,
  type ReplayStep,
} from '@/lib/demo-replay';

const OUTCOME_LABELS: Record<string, string> = {
  green: '全部硬门禁通过',
  red: '真实运行失败',
  unverified: '证据不完整，未验证',
  'awaiting-signoff': '等待人工签批',
  unknown: '结论未知',
};

function outcomeClass(outcome: string): string {
  if (outcome === 'green') return 'border-green-700 bg-green-950/40 text-green-300';
  if (outcome === 'red') return 'border-red-800 bg-red-950/40 text-red-300';
  return 'border-amber-700 bg-amber-950/30 text-amber-300';
}

export default function DemoPage() {
  const [manifest, setManifest] = useState<ReplayManifest | null>(null);
  const [loadError, setLoadError] = useState('');
  const [selectedStageId, setSelectedStageId] = useState('requirements');
  const [showSteps, setShowSteps] = useState(false);
  const [cursorMs, setCursorMs] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);

  useEffect(() => {
    let cancelled = false;
    loadReplayManifest()
      .then((value) => {
        if (!cancelled) setManifest(value);
      })
      .catch((error) => {
        if (!cancelled) setLoadError(error instanceof Error ? error.message : '未知错误');
      });
    return () => { cancelled = true; };
  }, []);

  const timeline = useMemo(() => manifest ? buildReplayTimeline(manifest) : null, [manifest]);

  useEffect(() => {
    if (!playing || !timeline) return;
    const startedAt = Date.now();
    const fromMs = cursorMs ?? timeline.startMs;
    const speed = timeline.durationMs > 60_000 ? timeline.durationMs / 60_000 : 1;
    const timer = setInterval(() => {
      const next = Math.min(timeline.endMs, fromMs + (Date.now() - startedAt) * speed);
      setCursorMs(next);
      if (next >= timeline.endMs) setPlaying(false);
    }, 100);
    return () => clearInterval(timer);
  }, [playing, timeline, cursorMs]);

  const finalStages = useMemo(() => manifest ? groupReplaySteps(manifest) : [], [manifest]);
  const displayStages = useMemo(() => {
    if (!manifest) return [];
    if (cursorMs === null) return finalStages;
    const replayManifest = {
      ...manifest,
      steps: manifest.steps.map((step) => ({ ...step, status: replayStepStatusAt(step, cursorMs) })),
    };
    return groupReplaySteps(replayManifest);
  }, [manifest, finalStages, cursorMs]);

  const selectedStage = finalStages.find((stage) => stage.id === selectedStageId) ?? finalStages[0];
  const replayProgress = timeline && cursorMs !== null
    ? Math.min(100, Math.max(0, ((cursorMs - timeline.startMs) / Math.max(1, timeline.durationMs)) * 100))
    : 0;

  const startReplay = () => {
    if (!timeline) return;
    setCursorMs(timeline.startMs);
    setPlaying(true);
  };

  return (
    <main className="min-h-screen bg-gradient-to-br from-gray-900 via-gray-950 to-black text-white">
      <div className="mx-auto max-w-6xl px-4 py-10">
        <header className="mb-8 text-center">
          <div data-testid="real-replay-badge" className="mb-3 inline-flex rounded-full border border-blue-700 bg-blue-950/40 px-3 py-1 text-xs text-blue-300">
            真实历史运行回放
          </div>
          <h1 className="mb-3 bg-gradient-to-r from-blue-400 to-purple-500 bg-clip-text text-4xl font-bold text-transparent">
            yuleOSH Pipeline 实证演示
          </h1>
          <p className="text-gray-400">七阶段价值视图，完整真实步骤与证据按需下钻</p>
        </header>

        {loadError && (
          <div role="alert" className="rounded-xl border border-red-800 bg-red-950/40 p-5 text-red-200">
            <h2 className="font-semibold">真实回放加载失败</h2>
            <p className="mt-2 text-sm">{loadError}</p>
            <p className="mt-2 text-xs text-red-300">请发布由真实 PipelineSession 导出的 ReplayBundle；本页不会回退到模拟动画。</p>
          </div>
        )}

        {!manifest && !loadError && <div className="py-20 text-center text-gray-500">读取真实运行记录中...</div>}

        {manifest && (
          <div className="space-y-7">
            <section className={`rounded-2xl border p-5 ${outcomeClass(manifest.run.outcome)}`}>
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                  <p className="text-sm opacity-80">本次真实 run 最终结果</p>
                  <h2 className="mt-1 text-2xl font-semibold">{OUTCOME_LABELS[manifest.run.outcome] ?? manifest.run.outcome}</h2>
                  <p className="mt-2 text-sm opacity-80">{manifest.run.reason}</p>
                </div>
                <div className="text-right text-sm">
                  <div>Run ID</div>
                  <code className="mt-1 block rounded bg-black/30 px-2 py-1">{manifest.run.id}</code>
                </div>
              </div>
              <dl className="mt-5 grid gap-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
                <Meta label="样例项目" value={manifest.run.project} />
                <Meta label="源码 commit" value={manifest.run.source_commit || '未记录'} />
                <Meta label="开始时间" value={formatTime(manifest.run.created_at)} />
                <Meta label="步骤 / Gate" value={`${manifest.steps.length} / ${manifest.gates.length}`} />
              </dl>
              <div className="mt-5 flex flex-wrap gap-3">
                <a href={getReplayArtifactUrl(manifest.evidence_pack)} download className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium hover:bg-blue-500">
                  下载证据包
                </a>
                <a href={getReplayArtifactUrl(manifest.source_spec)} target="_blank" rel="noreferrer" className="rounded-lg border border-gray-600 px-4 py-2 text-sm hover:border-gray-400">
                  查看源 spec
                </a>
                {timeline && !playing && (
                  <button onClick={startReplay} className="rounded-lg border border-purple-500 px-4 py-2 text-sm text-purple-200 hover:bg-purple-950/40">
                    {cursorMs === null ? '播放真实记录' : '重新播放真实记录'}
                  </button>
                )}
                {playing && <span className="rounded-lg border border-blue-500 px-4 py-2 text-sm text-blue-200">正在回放真实记录</span>}
              </div>
            </section>

            {timeline && cursorMs !== null && (
              <section aria-label="历史回放进度">
                <div className="mb-2 flex justify-between text-xs text-gray-400">
                  <span>回放进度（不是实时执行）</span>
                  <span>{Math.round(replayProgress)}%</span>
                </div>
                <div className="h-2 overflow-hidden rounded-full bg-gray-800">
                  <div className="h-full bg-blue-500 transition-all" style={{ width: `${replayProgress}%` }} />
                </div>
              </section>
            )}

            <section>
              <div className="mb-3 flex items-center justify-between">
                <h2 className="text-lg font-semibold">七个价值阶段</h2>
                <span className="text-xs text-gray-500">点击阶段查看真实证据</span>
              </div>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {displayStages.map((stage, index) => (
                  <StageCard
                    key={stage.id}
                    stage={stage}
                    order={index + 1}
                    selected={selectedStage?.id === stage.id}
                    onSelect={() => setSelectedStageId(stage.id)}
                  />
                ))}
              </div>
            </section>

            {selectedStage && <ReplayEvidencePanel stage={selectedStage} manifest={manifest} />}

            <section>
              <div className="text-center">
                <button
                  data-testid="toggle-all-steps"
                  onClick={() => setShowSteps((value) => !value)}
                  className="rounded-lg border border-gray-700 bg-gray-800 px-5 py-2 text-sm hover:bg-gray-700"
                >
                  {showSteps ? '收起完整步骤' : `查看完整 ${manifest.steps.length} 步`}
                </button>
              </div>
              {showSteps && <StepBrowser stages={displayStages} />}
            </section>
          </div>
        )}
      </div>
    </main>
  );
}

function Meta({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg bg-black/20 p-3">
      <dt className="opacity-60">{label}</dt>
      <dd className="mt-1 break-all font-mono">{value}</dd>
    </div>
  );
}

function formatTime(value: string | null): string {
  if (!value) return '未记录';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString('zh-CN');
}

function StageCard({ stage, order, selected, onSelect }: {
  stage: ReplayStage;
  order: number;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <div data-testid="stage-card" className={`rounded-xl border transition ${selected ? 'border-blue-500 bg-blue-950/30' : 'border-gray-800 bg-gray-900/50'}`}>
      <button data-testid={`stage-card-${stage.id}`} onClick={onSelect} className="h-full w-full p-4 text-left">
        <div className="flex items-start gap-3">
          <span className="text-2xl" aria-hidden="true">{stage.icon}</span>
          <span className="flex-1">
            <span className="block text-xs text-gray-500">阶段 {order}</span>
            <span className="mt-1 block font-medium text-gray-100">{stage.label}</span>
            <span className="mt-2 block text-xs leading-5 text-gray-400">{stage.description}</span>
          </span>
          <StatusBadge status={stage.finalStatus} />
        </div>
        <span className="mt-3 block text-xs text-gray-500">{stage.steps.length} 个步骤</span>
      </button>
    </div>
  );
}

function StatusBadge({ status }: { status: string }) {
  const color = status === 'completed' || status === 'passed'
    ? 'bg-green-950 text-green-300'
    : status === 'failed'
      ? 'bg-red-950 text-red-300'
      : 'bg-gray-800 text-gray-300';
  return <span className={`rounded px-2 py-1 text-xs ${color}`}>{status}</span>;
}

function StepBrowser({ stages }: { stages: ReplayStage[] }) {
  return (
    <div className="mt-6 space-y-5">
      {stages.map((stage) => (
        <section key={stage.id} className="rounded-xl border border-gray-800 bg-gray-900/40 p-4">
          <h3 className="mb-3 text-sm font-semibold text-gray-300">{stage.label} · {stage.steps.length} 步</h3>
          <div className="space-y-1">
            {stage.steps.map((step) => <StepRow key={step.key} step={step} />)}
          </div>
        </section>
      ))}
    </div>
  );
}

function StepRow({ step }: { step: ReplayStep }) {
  return (
    <div data-testid="step-row" className="rounded-lg bg-black/20 px-3 py-2">
      <div data-testid={`step-row-${step.index}`} className="text-xs">
        <div className="flex flex-wrap items-center gap-3">
          <span className="w-10 text-gray-500">#{step.index}</span>
          <span className="min-w-40 flex-1 text-gray-300">{step.name}</span>
          <span className="text-gray-500">{step.agent}</span>
          <StatusBadge status={step.status} />
        </div>
        {step.errors.map((error, index) => (
          <p key={`${index}-${error}`} className="ml-12 mt-2 text-red-300">{error}</p>
        ))}
      </div>
    </div>
  );
}
