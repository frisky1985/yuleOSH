"use client";

import type { ReactNode } from "react";

export function DockMenuItem({
  icon,
  label,
  tone = "default",
  onClick,
}: {
  icon: ReactNode;
  label: string;
  tone?: "default" | "warning";
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      onClick={onClick}
      className={`w-full flex items-center gap-2 text-xs rounded-md px-2 py-1.5 cursor-pointer bg-transparent text-left transition-colors ${
        tone === "warning"
          ? "text-[#f59e0b] hover:bg-[#f59e0b]/10"
          : "text-[#94a3b8] hover:text-white hover:bg-[#1e293b]"
      }`}
    >
      {icon}
      <span>{label}</span>
    </button>
  );
}
