'use client';

import { useCallback, useEffect, useReducer, useState } from 'react';
import snapshot from '@/lib/demo-pipeline-snapshot.generated.json';
import {
  groupSteps,
  type PipelineStepDef,
  type StageDefinition,
} from '@/lib/pipeline-stages';

/* ─── Types ─── */

type Phase = 'idle' | 'running' | 'complete';
type StepStatus = 'pending' | 'running' | 'completed';
type DefinitionSource = 'backend' | 'snapshot' | null;

interface StepState extends PipelineStepDef {
  status: StepStatus;
}

interface StageState extends StageDefinition {
  steps: StepState[];
  status: StepStatus;
}

interface State {
  phase: Phase;
  stages: StageState[];
  definitionSource: DefinitionSource;
  loadError: boolean;
}

type Action =
  | { type: 'SET_DEFS'; defs: PipelineStepDef[]; source: Exclude<DefinitionSource, null> }
  | { type: 'LOAD_ERROR' }
  | { type: 'START' }
  | { type: 'MARK_STAGE_RUNNING'; index: number }
  | { type: 'MARK_STAGE_COMPLETED'; index: number }
  | { type: 'FINISH' };

const STAGE_DURATION_MS = 900;
const STAGE_GAP_MS = 150;

/* ─── Reducer ─── */

function initState(): State {
  return { phase: 'idle', stages: [], definitionSource: null, loadError: false };
}

function toStageStates(defs: PipelineStepDef[]): StageState[] {
  return groupSteps(defs).map((stage) => ({
    ...stage,
    status: 'pending' as const,
    steps: stage.steps.map((step) => ({ ...step, status: 'pending' as const })),
  }));
}

function applyStatus(stages: StageState[], index: number, status: StepStatus): StageState[] {
  return stages.map((stage, stageIndex) => {
    const nextStatus: StepStatus =
      stageIndex < index ? 'completed' : stageIndex === index ? status : 'pending';
    return {
      ...stage,
      status: nextStatus,
      steps: stage.steps.map((step) => ({ ...step, status: nextStatus })),
    };
  });
}

function reducer(state: State, action: Action): State {
  switch (action.type) {
    case 'SET_DEFS':
      return {
        ...state,
        stages: toStageStates(action.defs),
        definitionSource: action.source,
        loadError: false,
      };

    case 'LOAD_ERROR':
      return { ...state, stages: [], definitionSource: null, loadError: true };

    case 'START':
      return {
        ...state,
        phase: 'running',
        stages: state.stages.map((stage) => ({
          ...stage,
          status: 'pending' as const,
          steps: stage.steps.map((step) => ({ ...step, status: 'pending' as const })),
        })),
      };

    case 'MARK_STAGE_RUNNING':
      return { ...state, phase: 'running', stages: applyStatus(state.stages, action.index, 'running') };

    case 'MARK_STAGE_COMPLETED':
      return { ...state, stages: applyStatus(state.stages, action.index, 'completed') };

    case 'FINISH':
      return {
        ...state,
        phase: 'complete',
        stages: state.stages.map((stage) => ({
          ...stage,
          status: 'completed' as const,
          steps: stage.steps.map((step) => ({ ...step, status: 'completed' as const })),
        })),
      };

    default:
      return state;
  }
}

/* ─── Component ─── */

export default function DemoPage() {
  const [state, dispatch] = useReducer(reducer, undefined, initState);
  const { phase, stages, definitionSource, loadError } = state;

  const totalSteps = stages.reduce((sum, stage) => sum + stage.steps.length, 0);

  useEffect(() => {
    let cancelled = false;

    const loadSnapshotFallback = () => {
      const defs = snapshot.steps;
      if (Array.isArray(defs) && defs.length > 0) {
        dispatch({ type: 'SET_DEFS', defs, source: 'snapshot' });
      } else {
        dispatch({ type: 'LOAD_ERROR' });
      }
    };

    fetch('/api/v1/pipeline/steps')
      .then(async (response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const payload = await response.json();
        const defs = payload?.data?.steps;
        if (!Array.isArray(defs) || defs.length === 0) throw new Error('invalid steps payload');
        return defs as PipelineStepDef[];
      })
      .then((defs) => {
        if (!cancelled) dispatch({ type: 'SET_DEFS', defs, source: 'backend' });
      })
      .catch(() => {
        if (!cancelled) loadSnapshotFallback();
      });

    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (phase !== 'running' || stages.length === 0) return;

    let current = 0;
    let timer: ReturnType<typeof setTimeout>;

    const runStage = () => {
      if (current >= stages.length) {
        dispatch({ type: 'FINISH' });
        return;
      }

      dispatch({ type: 'MARK_STAGE_RUNNING', index: current });
      timer = setTimeout(() => {
        dispatch({ type: 'MARK_STAGE_COMPLETED', index: current });
        current += 1;
        timer = setTimeout(runStage, STAGE_GAP_MS);
      }, STAGE_DURATION_MS);
    };

    runStage();
    return () => clearTimeout(timer);
    // 仅以阶段数量作为「启动一次」的信号：stages 每次 dispatch 都会生成新数组，
    // 纳入依赖会清理计时器并从第一阶段重排。
  }, [phase, stages.length]);

  const handleStart = useCallback(() => dispatch({ type: 'START' }), []);

  const completedStages = stages.filter((stage) => stage.status === 'completed').length;
  const progress = stages.length > 0 ? Math.round((completedStages / stages.length) * 100) : 0;
  const running = phase === 'running' || phase === 'complete';

  return (
    <main className="min-h-screen bg-gradient-to-br from-gray-900 via-gray-950 to-black text-white">
      <div className="max-w-5xl mx-auto px-4 py-12">
        <header className="text-center mb-10">
          <h1 className="text-4xl font-bold mb-3 bg-gradient-to-r from-blue-400 to-purple-500 bg-clip-text text-transparent">
            yuleOSH Pipeline Demo
          </h1>
          <p className="text-gray-400">
            从需求到证据包 — {stages.length || 7} 个阶段、{totalSteps || 104} 个步骤的可审核交付
          </p>
        </header>

        {definitionSource === 'snapshot' && (
          <div
            data-testid="offline-snapshot-notice"
            role="status"
            className="mb-8 rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm text-amber-200"
          >
            离线快照演示：实时后端不可用，当前 {totalSteps} 个步骤来自构建时 PIPELINE_STEPS
            只读快照，不代表后端在线。
          </div>
        )}

        {loadError && (
          <div role="alert" className="mb-8 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-200">
            步骤定义加载失败，请确认后端 /api/v1/pipeline/steps 可用后重试。
          </div>
        )}

        {!loadError && stages.length === 0 && (
          <div className="text-center py-16">
            <div className="animate-pulse text-gray-500">加载步骤定义中...</div>
          </div>
        )}

        {!loadError && stages.length > 0 && phase === 'idle' && (
          <div className="space-y-8">
            <div className="grid gap-3 sm:grid-cols-2">
              {stages.map((stage, index) => (
                <StageCard key={stage.id} stage={stage} order={index + 1} />
              ))}
            </div>

            <div className="text-center">
              <button
                onClick={handleStart}
                className="px-8 py-3 bg-gradient-to-r from-blue-600 to-purple-600 hover:from-blue-500 hover:to-purple-500 rounded-xl font-semibold text-lg transition shadow-lg shadow-purple-500/20"
              >
                🎮 启动 Demo
              </button>
              <p className="mt-4 text-sm text-gray-500">
                模拟播放，不执行真实 Pipeline，也不产生工程证据
              </p>
            </div>

            <StepBrowser stages={stages} totalSteps={totalSteps} />
          </div>
        )}

        {running && (
          <div className="space-y-8">
            <div>
              <div className="bg-gray-800 rounded-full h-3 mb-3 overflow-hidden">
                <div
                  className="h-full bg-gradient-to-r from-blue-500 to-purple-600 transition-all duration-500 ease-out"
                  style={{ width: `${progress}%` }}
                />
              </div>
              <div className="flex justify-between text-sm text-gray-500">
                <span>
                  {completedStages}/{stages.length} 阶段完成
                </span>
                <span className={phase === 'complete' ? 'text-green-400' : 'text-blue-400'}>
                  {phase === 'complete' ? '✅ 已完成' : '⏳ 运行中...'}
                </span>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              {stages.map((stage, index) => (
                <StageCard key={stage.id} stage={stage} order={index + 1} />
              ))}
            </div>

            <StepBrowser stages={stages} totalSteps={totalSteps} />

            {phase === 'complete' && (
              <div className="text-center bg-gradient-to-r from-blue-600/20 to-purple-600/20 border border-blue-800/50 rounded-2xl p-8">
                <h2 className="text-2xl font-bold mb-2">🎉 全流程演示完成</h2>
                <p className="text-gray-400 mb-6">
                  {stages.length} 个阶段、{totalSteps} 个步骤的模拟编排已结束。注册后可运行真实 Pipeline。
                </p>
                <div className="flex flex-wrap gap-4 justify-center">
                  <a
                    href="/pricing"
                    className="px-8 py-3 bg-gradient-to-r from-blue-600 to-purple-600 hover:from-blue-500 hover:to-purple-500 rounded-xl font-semibold transition"
                  >
                    查看定价 →
                  </a>
                  <button
                    onClick={handleStart}
                    className="px-8 py-3 bg-gray-800 hover:bg-gray-700 border border-gray-700 rounded-xl font-semibold transition"
                  >
                    重新播放
                  </button>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </main>
  );
}

/* ─── Step browser (drill-down) ─── */

function StepBrowser({ stages, totalSteps }: { stages: StageState[]; totalSteps: number }) {
  const [open, setOpen] = useState(false);

  return (
    <div className="space-y-6">
      <div className="text-center">
        <button
          onClick={() => setOpen((value) => !value)}
          data-testid="toggle-all-steps"
          className="px-5 py-2 bg-gray-800 hover:bg-gray-700 border border-gray-700 rounded-lg text-sm transition"
        >
          {open ? '收起完整步骤' : `查看完整 ${totalSteps} 步`}
        </button>
      </div>

      {open && (
        <div className="space-y-6">
          {stages.map((stage) => (
            <section key={stage.id} className="rounded-xl border border-gray-800 bg-gray-900/40 p-4">
              <h2 className="mb-3 text-sm font-semibold text-gray-300">
                {stage.icon} {stage.label}
                <span className="ml-2 font-normal text-gray-500">{stage.steps.length} 步</span>
              </h2>
              <div className="space-y-1">
                {stage.steps.map((step) => (
                  <div
                    key={step.key}
                    data-testid="step-row"
                    className={`flex items-center gap-3 rounded-lg px-3 py-2 text-xs ${
                      step.status === 'completed'
                        ? 'text-green-300'
                        : step.status === 'running'
                          ? 'text-blue-300'
                          : 'text-gray-500'
                    }`}
                  >
                    <span className="w-10 text-right text-gray-500">#{step.index}</span>
                    <span className="flex-1">{step.name}</span>
                    <span className="text-gray-500">{step.agent}</span>
                    <span className="w-5 text-right">
                      {step.status === 'completed' ? '✅' : step.status === 'running' ? '⏳' : '⏸️'}
                    </span>
                  </div>
                ))}
              </div>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}

/* ─── Stage card ─── */

function StageCard({ stage, order }: { stage: StageState; order: number }) {
  return (
    <div
      data-testid="stage-card"
      className={`rounded-xl border p-4 transition-all duration-500 ${
        stage.status === 'completed'
          ? 'bg-green-900/20 border-green-700/50 text-green-300'
          : stage.status === 'running'
            ? 'bg-blue-900/20 border-blue-500 text-blue-300'
            : 'bg-gray-800/30 border-gray-700/30 text-gray-400'
      }`}
    >
      <div className="flex items-start gap-3">
        <span className="text-2xl">{stage.icon}</span>
        <div className="flex-1">
          <div className="flex items-center gap-2 text-sm font-medium">
            <span className="text-gray-500">阶段 {order}</span>
            <span>{stage.label}</span>
          </div>
          <p className="mt-1 text-xs opacity-80">{stage.description}</p>
          <p className="mt-2 text-xs text-gray-500">{stage.steps.length} 个步骤</p>
        </div>
        <span className="text-sm">
          {stage.status === 'completed' && '✅'}
          {stage.status === 'running' && (
            <span className="inline-block h-4 w-4 border-2 border-blue-400 border-t-transparent rounded-full animate-spin" />
          )}
          {stage.status === 'pending' && '⏸️'}
        </span>
      </div>
    </div>
  );
}
