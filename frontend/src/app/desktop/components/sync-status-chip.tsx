"use client";

import { CheckCircle2, Clock, UploadCloud } from "lucide-react";

import { timeAgo } from "@/lib/time-ago";

export interface SyncStatus {
  configured: boolean;
  cloud_url: string | null;
  synced: boolean;
  last_synced_at: string | null;
  changed_files: number;
  removed_files: number;
  total_files: number;
  pending: boolean;
}

export function SyncStatusChip({
  status,
  onSync,
  disabled,
}: {
  status: SyncStatus | null;
  onSync: () => void;
  disabled: boolean;
}) {
  if (!status) return null;

  if (!status.configured) {
    return (
      <span
        title="未配置云端地址（YULEOSH_CLOUD_URL），产物目前仅保存在本地"
        data-testid="sync-status"
        className="flex items-center gap-1 text-[11px] px-2 py-1 rounded-md border border-[#1e293b] text-[#64748b]"
      >
        <UploadCloud className="w-3 h-3" /> 云端未配置
      </span>
    );
  }

  if (status.pending) {
    const count = status.changed_files + status.removed_files;
    return (
      <button
        type="button"
        onClick={onSync}
        disabled={disabled}
        title="点击立即同步到云端"
        data-testid="sync-status"
        className="flex items-center gap-1 text-[11px] px-2 py-1 rounded-md border border-[#f59e0b]/40 bg-[#f59e0b]/10 text-[#f59e0b] hover:bg-[#f59e0b]/20 disabled:opacity-60"
      >
        <Clock className="w-3 h-3" />
        {status.synced ? `待同步 ${count} 个文件` : "尚未同步"}
      </button>
    );
  }

  return (
    <span
      title={status.last_synced_at ?? ""}
      data-testid="sync-status"
      className="flex items-center gap-1 text-[11px] px-2 py-1 rounded-md border border-[#10b981]/40 bg-[#10b981]/10 text-[#10b981]"
    >
      <CheckCircle2 className="w-3 h-3" /> 已同步 · {timeAgo(status.last_synced_at)}
    </span>
  );
}
