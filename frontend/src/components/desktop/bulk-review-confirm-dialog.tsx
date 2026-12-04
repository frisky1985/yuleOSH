"use client";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { AlertTriangle, Loader2 } from "lucide-react";

export type BulkReviewStatus = "approved" | "rejected" | "needs_revision";

const STATUS_LABEL: Record<BulkReviewStatus, string> = {
  approved: "通过",
  rejected: "退回",
  needs_revision: "需修改",
};

interface BulkReviewConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** 批量范围的可读名称，例如「代码」或「全部产物」。 */
  scopeLabel: string;
  status: BulkReviewStatus;
  /** 签批身份（姓名/角色），用于电子签名前确认「谁在签」。 */
  signerLabel?: string;
  onConfirm: () => void;
  busy?: boolean;
}

/** 批量评审二次确认：避免「一键全过/退回」造成误操作。
 *  确认后由父组件执行批量打标；成功后父组件会展示「撤销上一批」入口。 */
export function BulkReviewConfirmDialog({
  open,
  onOpenChange,
  scopeLabel,
  status,
  signerLabel,
  onConfirm,
  busy = false,
}: BulkReviewConfirmDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="sm" data-testid="bulk-review-confirm-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-[#f59e0b]" />
            确认批量评审
          </DialogTitle>
          <DialogDescription>
            将把 <span className="text-[#e2e8f0] font-medium">「{scopeLabel}」</span>
            下的所有产物批量标记为
            <span className="text-[#e2e8f0] font-medium">
              「{STATUS_LABEL[status]}」
            </span>
            。此操作可在完成后短时间内撤销。
          </DialogDescription>
          {signerLabel && (
            <div
              className="rounded-md border border-[#1e293b] bg-[#0b1020] px-2.5 py-1.5 text-[11px] text-[#94a3b8]"
              data-testid="bulk-review-signer"
            >
              电子签名：<span className="text-[#e2e8f0]">{signerLabel}</span>
            </div>
          )}
        </DialogHeader>
        <DialogFooter>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => onOpenChange(false)}
            disabled={busy}
          >
            取消
          </Button>
          <Button
            variant="default"
            size="sm"
            onClick={() => onConfirm()}
            disabled={busy}
            data-testid="bulk-review-confirm-ok"
          >
            {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            确认批量{STATUS_LABEL[status]}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
