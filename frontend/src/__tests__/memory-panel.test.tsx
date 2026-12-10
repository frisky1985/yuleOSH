/**
 * MemoryPanel 渲染测试（v2）：
 *  - 两区展示：本项目记忆 + 共享到工作区；项目记忆可点「共享」→ onShare(id)
 *  - 添加表单：scope 选择 + content + 可选 category → onAdd(input)
 *  - 空内容禁用提交；分区空态；error 展示
 */
import { fireEvent, render, screen } from "@testing-library/react";

import { MemoryPanel } from "@/components/workspace/memory-panel";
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

describe("MemoryPanel", () => {
  it("渲染两区记忆，项目记忆可共享", () => {
    const onShare = jest.fn();
    render(
      <MemoryPanel
        project={[fact({ id: 1, content: "项目决策A" })]}
        shared={[fact({ id: 2, content: "共享规范B", bankId: "ws:7" })]}
        loading={false}
        error={null}
        onAdd={jest.fn()}
        onShare={onShare}
      />,
    );
    expect(screen.getByTestId("fact-project-1")).toHaveTextContent("项目决策A");
    expect(screen.getByTestId("fact-shared-2")).toHaveTextContent("共享规范B");
    expect(screen.getByTestId("fact-source-1")).toHaveTextContent("本项目");
    expect(screen.getByTestId("fact-source-2")).toHaveTextContent("工作区共享");
    fireEvent.click(screen.getByTestId("share-1"));
    expect(onShare).toHaveBeenCalledWith(1);
  });

  it("来源分区：非 project/ws bank 标注为未标注", () => {
    render(
      <MemoryPanel
        project={[fact({ id: 3, content: "历史记忆C", bankId: "default" })]}
        shared={[]}
        loading={false}
        error={null}
        onAdd={jest.fn()}
        onShare={jest.fn()}
      />,
    );
    expect(screen.getByTestId("fact-source-3")).toHaveTextContent("未标注");
  });

  it("提交添加：默认 scope=project，带 category", () => {
    const onAdd = jest.fn();
    render(
      <MemoryPanel project={[]} shared={[]} loading={false} error={null} onAdd={onAdd} onShare={jest.fn()} />,
    );
    fireEvent.change(screen.getByTestId("memory-content-input"), { target: { value: "新事实" } });
    fireEvent.change(screen.getByTestId("memory-category-input"), { target: { value: "decision" } });
    fireEvent.click(screen.getByTestId("memory-add-btn"));
    expect(onAdd).toHaveBeenCalledWith({ scope: "project", content: "新事实", category: "decision" });
  });

  it("切换 scope=shared 提交", () => {
    const onAdd = jest.fn();
    render(
      <MemoryPanel project={[]} shared={[]} loading={false} error={null} onAdd={onAdd} onShare={jest.fn()} />,
    );
    fireEvent.change(screen.getByTestId("memory-scope-select"), { target: { value: "shared" } });
    fireEvent.change(screen.getByTestId("memory-content-input"), { target: { value: "全局约定" } });
    fireEvent.click(screen.getByTestId("memory-add-btn"));
    expect(onAdd).toHaveBeenCalledWith({ scope: "shared", content: "全局约定" });
  });

  it("空内容禁用提交按钮", () => {
    render(
      <MemoryPanel project={[]} shared={[]} loading={false} error={null} onAdd={jest.fn()} onShare={jest.fn()} />,
    );
    expect(screen.getByTestId("memory-add-btn")).toBeDisabled();
  });

  it("分区空态文案", () => {
    render(
      <MemoryPanel project={[]} shared={[]} loading={false} error={null} onAdd={jest.fn()} onShare={jest.fn()} />,
    );
    expect(screen.getByTestId("project-empty")).toBeInTheDocument();
    expect(screen.getByTestId("shared-empty")).toBeInTheDocument();
  });

  it("展示 error", () => {
    render(
      <MemoryPanel project={[]} shared={[]} loading={false} error="boom" onAdd={jest.fn()} onShare={jest.fn()} />,
    );
    expect(screen.getByTestId("memory-error")).toHaveTextContent("boom");
  });
});
