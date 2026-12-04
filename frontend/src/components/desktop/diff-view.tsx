"use client";

export interface DiffViewProps {
  /** unified diff 文本（含 ---/+++/@@ 头与 +/-/空格 行）。 */
  patch: string;
  maxHeight?: string;
}

export type DiffRowType = "meta" | "hunk" | "add" | "del" | "ctx" | "note";

export interface DiffRow {
  type: DiffRowType;
  text: string;
  oldNo: number | null;
  newNo: number | null;
}

const HUNK_RE = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/;

/** 将 unified diff 文本解析为带行号的行描述，供渲染与单测复用。 */
export function parseUnifiedDiff(patch: string): DiffRow[] {
  const rows: DiffRow[] = [];
  let oldNo = 0;
  let newNo = 0;
  for (const line of patch.split("\n")) {
    if (line === "") continue; // split 产生的尾部空串
    if (line.startsWith("@@")) {
      const m = HUNK_RE.exec(line);
      if (m) {
        oldNo = parseInt(m[1], 10);
        newNo = parseInt(m[2], 10);
      }
      rows.push({ type: "hunk", text: line, oldNo: null, newNo: null });
      continue;
    }
    if (line.startsWith("---") || line.startsWith("+++")) {
      rows.push({ type: "meta", text: line, oldNo: null, newNo: null });
      continue;
    }
    if (line.startsWith("\\")) {
      rows.push({ type: "note", text: line, oldNo: null, newNo: null });
      continue;
    }
    if (line.startsWith("+")) {
      rows.push({ type: "add", text: line, oldNo: null, newNo: newNo++ });
      continue;
    }
    if (line.startsWith("-")) {
      rows.push({ type: "del", text: line, oldNo: oldNo++, newNo: null });
      continue;
    }
    // 上下文行（以空格开头）
    rows.push({ type: "ctx", text: line, oldNo: oldNo++, newNo: newNo++ });
  }
  return rows;
}

/** 行级 unified diff 渲染器：双栏行号 + 增/删/上下文着色。 */
export function DiffView({ patch, maxHeight = "320px" }: DiffViewProps) {
  const rows = parseUnifiedDiff(patch);
  return (
    <div
      data-testid="diff-view"
      className="overflow-auto rounded border border-[#1e293b] bg-[#0a0e17] font-mono text-[11px] leading-relaxed"
      style={{ maxHeight }}
    >
      {rows.length === 0 ? (
        <div className="px-3 py-2 text-[#475569]">无差异</div>
      ) : (
        rows.map((r, i) => {
          const { type, text, oldNo, newNo } = r;
          const bg =
            type === "add"
              ? "bg-[#10b981]/10"
              : type === "del"
                ? "bg-[#ef4444]/10"
                : type === "hunk"
                  ? "bg-[#1e293b]/60 text-[#93c5fd]"
                  : type === "meta" || type === "note"
                    ? "text-[#64748b]"
                    : "";
          const fg =
            type === "add" ? "text-[#34d399]" : type === "del" ? "text-[#f87171]" : "";
          return (
            <div
              key={i}
              data-diff-type={type}
              className={`flex min-w-full ${bg} ${fg}`}
            >
              <span className="w-12 shrink-0 select-none border-r border-[#1e293b] pr-2 text-right text-[#3f4b63]">
                {oldNo ?? ""}
              </span>
              <span className="w-12 shrink-0 select-none border-r border-[#1e293b] pr-2 text-right text-[#3f4b63]">
                {newNo ?? ""}
              </span>
              <pre className="flex-1 whitespace-pre px-2">{text || " "}</pre>
            </div>
          );
        })
      )}
    </div>
  );
}
