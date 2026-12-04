/**
 * BulkReviewConfirmDialog 单元测试。
 *
 * 覆盖点：
 *  - 关闭时不渲染内容
 *  - 打开时展示范围名与目标状态文案
 *  - 点击「确认」触发 onConfirm，点击「取消」触发 onOpenChange(false)
 *  - busy 时禁用操作按钮
 */
import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import {
  BulkReviewConfirmDialog,
  type BulkReviewStatus,
} from "@/components/desktop/bulk-review-confirm-dialog";

function renderDialog(props: {
  open?: boolean;
  scopeLabel?: string;
  status?: BulkReviewStatus;
  busy?: boolean;
  onConfirm?: () => void;
  onOpenChange?: (open: boolean) => void;
}) {
  const onConfirm = props.onConfirm ?? jest.fn();
  const onOpenChange = props.onOpenChange ?? jest.fn();
  render(
    <BulkReviewConfirmDialog
      open={props.open ?? true}
      onOpenChange={onOpenChange}
      scopeLabel={props.scopeLabel ?? "代码"}
      status={props.status ?? "approved"}
      busy={props.busy}
      onConfirm={onConfirm}
    />,
  );
  return { onConfirm, onOpenChange };
}

describe("BulkReviewConfirmDialog", () => {
  it("关闭时不渲染确认内容", () => {
    renderDialog({ open: false });
    expect(screen.queryByTestId("bulk-review-confirm-dialog")).toBeNull();
  });

  it("打开时展示范围名与目标状态", () => {
    renderDialog({ scopeLabel: "全部产物", status: "approved" });
    const dialog = screen.getByTestId("bulk-review-confirm-dialog");
    expect(dialog).toBeInTheDocument();
    expect(dialog).toHaveTextContent("全部产物");
    expect(dialog).toHaveTextContent("通过");
    expect(screen.getByTestId("bulk-review-confirm-ok")).toHaveTextContent(
      "确认批量通过",
    );
  });

  it("退回状态展示对应文案", () => {
    renderDialog({ scopeLabel: "测试", status: "rejected" });
    const dialog = screen.getByTestId("bulk-review-confirm-dialog");
    expect(dialog).toHaveTextContent("测试");
    expect(dialog).toHaveTextContent("退回");
    expect(screen.getByTestId("bulk-review-confirm-ok")).toHaveTextContent(
      "确认批量退回",
    );
  });

  it("点击确认触发 onConfirm", () => {
    const { onConfirm } = renderDialog({});
    fireEvent.click(screen.getByTestId("bulk-review-confirm-ok"));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("点击取消触发 onOpenChange(false) 且不触发 onConfirm", () => {
    const { onConfirm, onOpenChange } = renderDialog({});
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("busy 时禁用确认与取消按钮", () => {
    const { onConfirm } = renderDialog({ busy: true });
    const ok = screen.getByTestId("bulk-review-confirm-ok") as HTMLButtonElement;
    const cancel = screen.getByRole("button", { name: "取消" }) as HTMLButtonElement;
    expect(ok).toBeDisabled();
    expect(cancel).toBeDisabled();
    fireEvent.click(ok);
    expect(onConfirm).not.toHaveBeenCalled();
  });
});
