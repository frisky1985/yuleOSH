'use client';

import { useState } from 'react';
import {
  getReplayArtifactUrl,
  type ReplayArtifact,
  type ReplayManifest,
  type ReplayStage,
} from '@/lib/demo-replay';

const PREVIEW_LIMIT = 100_000;

interface Props {
  stage: ReplayStage;
  manifest: ReplayManifest;
}

export default function ReplayEvidencePanel({ stage, manifest }: Props) {
  const [preview, setPreview] = useState<{ name: string; content: string; truncated: boolean } | null>(null);
  const [previewError, setPreviewError] = useState('');
  const stepKeys = new Set(stage.steps.map((step) => step.key));
  const gates = manifest.gates.filter((gate) => gate.step_keys.some((key) => stepKeys.has(key)));
  const artifacts = manifest.artifacts.filter((artifact) =>
    artifact.step_key ? stepKeys.has(artifact.step_key) : stage.id === 'delivery'
  );
  const errors = stage.steps.flatMap((step) => step.errors);

  const openArtifact = async (artifact: ReplayArtifact) => {
    setPreviewError('');
    try {
      const response = await fetch(getReplayArtifactUrl(artifact));
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const content = await response.text();
      setPreview({
        name: artifact.name,
        content: content.slice(0, PREVIEW_LIMIT),
        truncated: content.length > PREVIEW_LIMIT,
      });
    } catch (error) {
      setPreview(null);
      setPreviewError(error instanceof Error ? error.message : '产物读取失败');
    }
  };

  return (
    <section
      data-testid="selected-stage-evidence"
      className="rounded-2xl border border-gray-800 bg-gray-900/60 p-5"
    >
      <div className="mb-4">
        <p className="text-xs uppercase tracking-wide text-gray-500">真实 run 最终证据</p>
        <h2 className="mt-1 text-lg font-semibold text-gray-100">{stage.label}</h2>
      </div>

      <div className="grid gap-5 md:grid-cols-2">
        <div>
          <h3 className="mb-2 text-sm font-medium text-gray-300">质量 Gate</h3>
          {gates.length > 0 ? (
            <ul className="space-y-2">
              {gates.map((gate) => (
                <li key={gate.gate} className="flex items-center justify-between rounded-lg bg-gray-800/60 px-3 py-2 text-sm">
                  <span>{gate.gate} · {gate.name}</span>
                  <span className={gate.status === 'passed' ? 'text-green-400' : 'text-amber-300'}>{gate.status}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-gray-500">本阶段没有单独关联的 Gate。</p>
          )}
        </div>

        <div>
          <h3 className="mb-2 text-sm font-medium text-gray-300">真实产物</h3>
          {artifacts.length > 0 ? (
            <div className="flex flex-wrap gap-2">
              {artifacts.map((artifact) => (
                <button
                  key={artifact.id}
                  onClick={() => openArtifact(artifact)}
                  className="rounded-lg border border-gray-700 bg-gray-800/60 px-3 py-2 text-sm text-blue-300 hover:border-blue-500"
                >
                  {artifact.name}
                </button>
              ))}
            </div>
          ) : (
            <p className="text-sm text-gray-500">本阶段无已登记产物；未运行不代表通过。</p>
          )}
        </div>
      </div>

      {errors.length > 0 && (
        <div className="mt-4 rounded-lg border border-red-900/60 bg-red-950/30 p-3 text-sm text-red-300">
          {errors.map((error, index) => <div key={`${index}-${error}`}>{error}</div>)}
        </div>
      )}

      {previewError && <p role="alert" className="mt-4 text-sm text-red-300">产物读取失败：{previewError}</p>}
      {preview && (
        <div className="mt-5">
          <div className="mb-2 flex items-center justify-between text-sm text-gray-400">
            <span>{preview.name}</span>
            {preview.truncated && <span>预览已截断，原始文件可从证据包下载</span>}
          </div>
          <pre data-testid="artifact-preview" className="max-h-96 overflow-auto whitespace-pre-wrap rounded-xl bg-black/50 p-4 text-xs text-gray-300">
            {preview.content}
          </pre>
        </div>
      )}
    </section>
  );
}
