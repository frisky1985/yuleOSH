"use client";

// 多智能体协同工作空间路由页（b1）：/desktop/workspace/?projectId=xxx
// 用 query 传 projectId（桌面 project 是字符串 uuid，且 output:export 不支持
// 未在 generateStaticParams 列出的动态路径段）。整页 CSR，包在 Suspense 里。
import { Suspense } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { ArrowLeft } from "lucide-react";

import { WorkspaceKanban } from "@/components/workspace/workspace-kanban";

function WorkspaceContent() {
  const params = useSearchParams();
  const projectId = params.get("projectId") ?? "";
  return <WorkspaceKanban projectId={projectId} />;
}

export default function WorkspaceRoutePage() {
  return (
    <div className="min-h-screen bg-[#05070d] text-white">
      <div className="mx-auto max-w-7xl px-4 py-6">
        <Link
          href="/desktop"
          className="mb-4 inline-flex items-center gap-1 text-xs text-[#64748b] transition-colors hover:text-white"
        >
          <ArrowLeft className="h-3.5 w-3.5" /> 返回桌面
        </Link>
        <Suspense
          fallback={
            <div className="flex items-center gap-2 text-xs text-[#64748b]">
              加载协作空间…
            </div>
          }
        >
          <WorkspaceContent />
        </Suspense>
      </div>
    </div>
  );
}
