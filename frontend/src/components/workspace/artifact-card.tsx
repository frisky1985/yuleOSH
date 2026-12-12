// ArtifactCard — 单个产物卡片（b1）：标题 + 类型，点击展开显示完整路径。
import { useState } from "react";
import { FileText, ChevronDown, ChevronUp, ExternalLink } from "lucide-react";

import type { Artifact } from "@/lib/use-workspace";

export interface ArtifactCardProps {
  artifact: Artifact;
  onOpen?: (path: string, line?: number) => void;
}

export function ArtifactCard({ artifact, onOpen }: ArtifactCardProps) {
  const [open, setOpen] = useState(false);
  return (
    <div className="w-full rounded-md border border-[#1e293b] bg-[#0a0e17] px-2.5 py-2 text-left transition-colors hover:border-[#722ed1]/40">
      <button
        type="button"
        data-testid={`artifact-${artifact.path}`}
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 text-left"
      >
        <FileText className="h-3.5 w-3.5 shrink-0 text-[#94a3b8]" />
        <span className="min-w-0 flex-1 truncate text-xs text-[#e2e8f0]" title={artifact.name}>
          {artifact.name || artifact.path}
        </span>
        {open ? (
          <ChevronUp className="h-3 w-3 shrink-0 text-[#64748b]" />
        ) : (
          <ChevronDown className="h-3 w-3 shrink-0 text-[#64748b]" />
        )}
      </button>
      {open && (
        <div className="mt-1.5 border-t border-[#1e293b] pt-1.5">
          <div className="text-[10px] uppercase tracking-wide text-[#64748b]">路径</div>
          <div className="mt-0.5 break-all font-mono text-[10px] text-[#94a3b8]">{artifact.path}</div>
        </div>
      )}
      {onOpen && (
        <button
          type="button"
          data-testid={`artifact-open-${artifact.path}`}
          onClick={() => onOpen(artifact.path, artifact.line ?? 1)}
          className="mt-2 inline-flex items-center gap-1 rounded border border-[#722ed1]/30 px-2 py-1 text-[10px] text-[#c4b5fd] hover:bg-[#722ed1]/10"
        >
          <ExternalLink className="h-3 w-3" />
          打开文件{artifact.line ? ` · 第 ${artifact.line} 行` : ""}
        </button>
      )}
    </div>
  );
}
