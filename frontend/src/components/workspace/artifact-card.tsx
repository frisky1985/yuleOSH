// ArtifactCard — 单个产物卡片（b1）：标题 + 类型，点击展开显示完整路径。
import { useState } from "react";
import { FileText, ChevronDown, ChevronUp } from "lucide-react";

import type { Artifact } from "@/lib/use-workspace";

export interface ArtifactCardProps {
  artifact: Artifact;
}

export function ArtifactCard({ artifact }: ArtifactCardProps) {
  const [open, setOpen] = useState(false);
  return (
    <button
      type="button"
      data-testid={`artifact-${artifact.path}`}
      onClick={() => setOpen((v) => !v)}
      className="w-full text-left rounded-md border border-[#1e293b] bg-[#0a0e17] px-2.5 py-2 hover:border-[#722ed1]/40 transition-colors"
    >
      <div className="flex items-center gap-2">
        <FileText className="h-3.5 w-3.5 shrink-0 text-[#94a3b8]" />
        <span className="min-w-0 flex-1 truncate text-xs text-[#e2e8f0]" title={artifact.name}>
          {artifact.name || artifact.path}
        </span>
        {open ? (
          <ChevronUp className="h-3 w-3 shrink-0 text-[#64748b]" />
        ) : (
          <ChevronDown className="h-3 w-3 shrink-0 text-[#64748b]" />
        )}
      </div>
      {open && (
        <div className="mt-1.5 border-t border-[#1e293b] pt-1.5">
          <div className="text-[10px] uppercase tracking-wide text-[#64748b]">路径</div>
          <div className="mt-0.5 break-all font-mono text-[10px] text-[#94a3b8]">{artifact.path}</div>
        </div>
      )}
    </button>
  );
}
