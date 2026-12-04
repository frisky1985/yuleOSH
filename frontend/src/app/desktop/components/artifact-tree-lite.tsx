"use client";

import { useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  File as FileIcon,
  Folder,
} from "lucide-react";

import { flattenFiles, type TreeNode } from "@/lib/artifact-sections";
import {
  REVIEW_TONE_META,
  aggregateReviewTone,
  type ReviewTone,
} from "@/lib/review-status";

export function ArtifactTreeLite({
  nodes,
  depth = 0,
  onSelect,
  selectedFile,
  reviewTones,
  stalePaths,
}: {
  nodes: TreeNode[];
  depth?: number;
  onSelect: (path: string) => void;
  selectedFile: string | null;
  /** 产物路径 → 最新评审状态色，未评审的文件不显示圆点。 */
  reviewTones?: Record<string, ReviewTone>;
  /** 评审结论已过期的文件集合（文件在评审后被修改）。 */
  stalePaths?: Set<string>;
}) {
  // 目录默认不展开（分区已展开后，再逐层展开文件）
  const [openDirs, setOpenDirs] = useState<Record<string, boolean>>({});

  return (
    <div data-tree-root={depth === 0 ? "true" : undefined}>
      {nodes.map((node) => {
        const isDir = node.type === "dir";
        const isOpen = openDirs[node.path] ?? false;
        const hasChildren = isDir && (node.children?.length ?? 0) > 0;
        const tone = isDir ? null : reviewTones?.[node.path];
        const dirTone = isDir
          ? aggregateReviewTone(flattenFiles(node).map((p) => reviewTones?.[p]))
          : null;
        const stale = !isDir && Boolean(stalePaths?.has(node.path));
        return (
          <div key={node.path}>
            <div
              data-tree-row={node.path}
              role="treeitem"
              tabIndex={0}
              aria-expanded={isDir && hasChildren ? isOpen : undefined}
              aria-selected={!isDir ? selectedFile === node.path : undefined}
              className={`flex items-center gap-1 px-1.5 py-0.5 rounded cursor-pointer text-[11px] hover:bg-[#1e293b] focus:outline-none focus-visible:ring-1 focus-visible:ring-[#1677ff] ${
                selectedFile === node.path ? "bg-[#1e293b] text-white" : "text-[#94a3b8]"
              }`}
              style={{ paddingLeft: `${depth * 10 + 10}px` }}
              onClick={() => {
                if (isDir && hasChildren) {
                  setOpenDirs((s) => ({ ...s, [node.path]: !s[node.path] }));
                } else if (!isDir) {
                  onSelect(node.path);
                }
              }}
              onKeyDown={(e) => {
                const row = e.currentTarget;
                const root = row.closest('[data-tree-root="true"]');
                const rows = root
                  ? Array.from(root.querySelectorAll<HTMLElement>('[data-tree-row]'))
                  : [];
                if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                  e.preventDefault();
                  const next = rows[rows.indexOf(row) + (e.key === "ArrowDown" ? 1 : -1)];
                  next?.focus();
                  return;
                }
                if (e.key === "ArrowRight" && isDir && hasChildren) {
                  e.preventDefault();
                  setOpenDirs((s) => ({ ...s, [node.path]: true }));
                  return;
                }
                if (e.key === "ArrowLeft" && isDir && hasChildren && isOpen) {
                  e.preventDefault();
                  setOpenDirs((s) => ({ ...s, [node.path]: false }));
                  return;
                }
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  if (isDir && hasChildren) {
                    setOpenDirs((s) => ({ ...s, [node.path]: !s[node.path] }));
                  } else if (!isDir) {
                    onSelect(node.path);
                  }
                }
              }}
            >
              {isDir && hasChildren ? (
                isOpen ? <ChevronDown className="w-3 h-3 text-[#64748b]" /> : <ChevronRight className="w-3 h-3 text-[#64748b]" />
              ) : (
                <span className="w-3" />
              )}
              {isDir ? (
                <Folder className="w-3 h-3 text-[#f59e0b]" />
              ) : (
                <FileIcon className="w-3 h-3 text-[#64748b]" />
              )}
              <span className="min-w-0 flex-1 truncate">{node.name}</span>
              {dirTone && (
                <span
                  data-testid={`dir-review-dot-${node.path}`}
                  title={`目录评审：${REVIEW_TONE_META[dirTone].label}`}
                  className={`h-1.5 w-1.5 shrink-0 rounded-full ${REVIEW_TONE_META[dirTone].dot}`}
                />
              )}
              {stale && (
                <span
                  data-testid={`review-stale-${node.path}`}
                  title="评审后文件已修改，评审结论可能过期"
                  aria-label="评审结论已过期"
                  className="shrink-0"
                >
                  <AlertTriangle className="h-3 w-3 text-[#f59e0b]" />
                </span>
              )}
              {tone && (
                <span
                  data-testid={`review-dot-${node.path}`}
                  title={`评审状态：${REVIEW_TONE_META[tone].label}`}
                  aria-label={`评审状态：${REVIEW_TONE_META[tone].label}`}
                  className={`h-1.5 w-1.5 shrink-0 rounded-full ${REVIEW_TONE_META[tone].dot}`}
                />
              )}
            </div>
            {isDir && isOpen && hasChildren && (
              <ArtifactTreeLite
                nodes={node.children!}
                depth={depth + 1}
                onSelect={onSelect}
                selectedFile={selectedFile}
                reviewTones={reviewTones}
                stalePaths={stalePaths}
              />
            )}
          </div>
        );
      })}
    </div>
  );
}
