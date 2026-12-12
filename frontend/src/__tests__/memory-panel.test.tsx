/**
 * MemoryPanel 渲染测试：
 *  - v2 两区展示 + 添加表单 + 空态 + error
 *  - v3 来源徽标（本项目 / 工作区共享 / 未标注）
 *  - v4 搜索过滤、分类筛选、归档回调、无匹配空态
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { MemoryPanel, type MemoryPanelProps } from "@/components/workspace/memory-panel";
import type { MemoryFact } from "@/lib/use-workspace-memory";

function fact(overrides: Partial<MemoryFact> = {}): MemoryFact {
  return {
    id: 1,
    content: "事实内容",
    entity: "",
    category: "general",
    trust: 0.5,
    tags: "",
    source: "workspace-ui",
    bankId: "project:p1",
    createdAt: "2026-01-01T00:00:00",
    updatedAt: "2026-01-01T00:00:00",
    ...overrides,
  };
}

function renderPanel(props: Partial<MemoryPanelProps> = {}): MemoryPanelProps {
  const all: MemoryPanelProps = {
    project: [],
    shared: [],
    loading: false,
    error: null,
    onAdd: jest.fn(),
    onShare: jest.fn(),
    onArchive: jest.fn(),
    onRestore: jest.fn(),
    onRetry: jest.fn(),
    pendingAction: null,
    notice: null,
    lastArchived: null,
    ...props,
  };
  render(<MemoryPanel {...all} />);
  return all;
}

describe("MemoryPanel", () => {
  it("渲染两区记忆，项目记忆可共享", () => {
    const onShare = jest.fn();
    renderPanel({
      project: [fact({ id: 1, content: "项目决策A" })],
      shared: [fact({ id: 2, content: "共享规范B", bankId: "ws:7" })],
      onShare,
    });
    expect(screen.getByTestId("fact-project-1")).toHaveTextContent("项目决策A");
    expect(screen.getByTestId("fact-shared-2")).toHaveTextContent("共享规范B");
    expect(screen.getByTestId("fact-source-1")).toHaveTextContent("本项目");
    expect(screen.getByTestId("fact-source-2")).toHaveTextContent("工作区共享");
    fireEvent.click(screen.getByTestId("share-1"));
    expect(onShare).toHaveBeenCalledWith(1);
  });

  it("来源分区：非 project/ws bank 标注为未标注", () => {
    renderPanel({ project: [fact({ id: 3, content: "历史记忆C", bankId: "default" })] });
    expect(screen.getByTestId("fact-source-3")).toHaveTextContent("未标注");
  });

  it("提交添加：默认 scope=project，带 category", () => {
    const onAdd = jest.fn();
    renderPanel({ onAdd });
    fireEvent.change(screen.getByTestId("memory-content-input"), { target: { value: "新事实" } });
    fireEvent.change(screen.getByTestId("memory-category-input"), { target: { value: "decision" } });
    fireEvent.click(screen.getByTestId("memory-add-btn"));
    expect(onAdd).toHaveBeenCalledWith({ scope: "project", content: "新事实", category: "decision" });
  });

  it("切换 scope=shared 提交", () => {
    const onAdd = jest.fn();
    renderPanel({ onAdd });
    fireEvent.change(screen.getByTestId("memory-scope-select"), { target: { value: "shared" } });
    fireEvent.change(screen.getByTestId("memory-content-input"), { target: { value: "全局约定" } });
    fireEvent.click(screen.getByTestId("memory-add-btn"));
    expect(onAdd).toHaveBeenCalledWith({ scope: "shared", content: "全局约定" });
  });

  it("空内容禁用提交按钮", () => {
    renderPanel();
    expect(screen.getByTestId("memory-add-btn")).toBeDisabled();
  });

  it("分区空态文案", () => {
    renderPanel();
    expect(screen.getByTestId("project-empty")).toHaveTextContent("暂无项目记忆");
    expect(screen.getByTestId("shared-empty")).toHaveTextContent("暂无共享记忆");
  });

  it("展示 error，可点击重试", () => {
    const onRetry = jest.fn();
    renderPanel({ error: "后端服务暂不可用，请确认服务已启动后点击重试", onRetry });
    expect(screen.getByTestId("memory-error")).toHaveTextContent("后端服务暂不可用");
    fireEvent.click(screen.getByTestId("memory-retry-btn"));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("业务错误原文透传展示", () => {
    renderPanel({ error: "boom" });
    expect(screen.getByTestId("memory-error")).toHaveTextContent("boom");
  });

  // ── v4：搜索 / 筛选 / 归档 ────────────────────────────────────────

  it("搜索过滤：仅展示内容/标签匹配的条目", () => {
    renderPanel({
      project: [
        fact({ id: 1, content: "鉴权走 JWT" }),
        fact({ id: 2, content: "提交用中文摘要" }),
      ],
      shared: [fact({ id: 3, content: "共享规范", bankId: "ws:7" })],
    });
    fireEvent.change(screen.getByTestId("memory-search-input"), { target: { value: "JWT" } });
    expect(screen.getByTestId("fact-project-1")).toBeInTheDocument();
    expect(screen.queryByTestId("fact-project-2")).not.toBeInTheDocument();
    // 共享区同样被过滤
    expect(screen.queryByTestId("fact-shared-3")).not.toBeInTheDocument();
    expect(screen.getByTestId("shared-empty")).toHaveTextContent("没有匹配的共享记忆");
  });

  it("分类筛选：仅展示选中的 category", () => {
    renderPanel({
      project: [
        fact({ id: 1, content: "鉴权决策", category: "decision" }),
        fact({ id: 2, content: "流程约定", category: "process" }),
      ],
    });
    fireEvent.change(screen.getByTestId("memory-category-filter"), { target: { value: "decision" } });
    expect(screen.getByTestId("fact-project-1")).toBeInTheDocument();
    expect(screen.queryByTestId("fact-project-2")).not.toBeInTheDocument();
    // 回到全部分类恢复
    fireEvent.change(screen.getByTestId("memory-category-filter"), { target: { value: "" } });
    expect(screen.getByTestId("fact-project-2")).toBeInTheDocument();
  });

  it("归档按钮：项目与共享条目都触发 onArchive(id)", () => {
    const onArchive = jest.fn();
    renderPanel({
      project: [fact({ id: 1, content: "项目决策A" })],
      shared: [fact({ id: 2, content: "共享规范B", bankId: "ws:7" })],
      onArchive,
    });
    fireEvent.click(screen.getByTestId("archive-1"));
    expect(onArchive).toHaveBeenCalledWith(1);
    fireEvent.click(screen.getByTestId("archive-2"));
    expect(onArchive).toHaveBeenCalledWith(2);
  });

  it("搜索无匹配时项目区显示无匹配文案", () => {
    renderPanel({ project: [fact({ id: 1, content: "鉴权走 JWT" })] });
    fireEvent.change(screen.getByTestId("memory-search-input"), { target: { value: "不存在xyz" } });
    expect(screen.getByTestId("project-empty")).toHaveTextContent("没有匹配的项目记忆");
  });

  it("添加成功后才清空内容，失败保留输入", async () => {
    const onAdd = jest.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    renderPanel({ onAdd });
    const input = screen.getByTestId("memory-content-input");
    fireEvent.change(input, { target: { value: "不能丢失的决策" } });
    fireEvent.click(screen.getByTestId("memory-add-btn"));
    await waitFor(() => expect(onAdd).toHaveBeenCalledTimes(1));
    expect(input).toHaveValue("不能丢失的决策");

    fireEvent.click(screen.getByTestId("memory-add-btn"));
    await waitFor(() => expect(input).toHaveValue(""));
  });

  it("pending 禁用所有记忆写操作并展示结果提示", () => {
    renderPanel({
      project: [fact({ id: 1 })],
      pendingAction: "add",
      notice: "记忆已添加",
    });
    expect(screen.getByTestId("memory-add-btn")).toBeDisabled();
    expect(screen.getByTestId("memory-content-input")).toBeDisabled();
    expect(screen.getByTestId("share-1")).toBeDisabled();
    expect(screen.getByTestId("archive-1")).toBeDisabled();
    expect(screen.getByTestId("memory-notice")).toHaveTextContent("记忆已添加");
  });

  it("归档后提供撤销入口", () => {
    const onRestore = jest.fn();
    renderPanel({ lastArchived: fact({ id: 8, content: "待恢复决策" }), onRestore });
    expect(screen.getByTestId("memory-archived")).toHaveTextContent("待恢复决策");
    fireEvent.click(screen.getByTestId("memory-undo-archive"));
    expect(onRestore).toHaveBeenCalledWith(8);
  });
});
