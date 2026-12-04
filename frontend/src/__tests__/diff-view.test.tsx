/**
 * DiffView 单元测试。
 *
 * 覆盖点：
 *  - parseUnifiedDiff 正确分类 meta/hunk/add/del/ctx 并维护行号
 *  - DiffView 渲染增删行，且行带 data-diff-type 便于断言
 *  - 空 patch 显示「无差异」
 */
import React from "react";
import { render, screen } from "@testing-library/react";
import { DiffView, parseUnifiedDiff } from "@/components/desktop/diff-view";

const PATCH = [
  "--- a/code/main.c",
  "+++ b/code/main.c",
  "@@ -1,3 +1,3 @@",
  " keep",
  "-old",
  "+new",
  " tail",
].join("\n");

describe("parseUnifiedDiff", () => {
  it("分类并维护新旧行号", () => {
    const rows = parseUnifiedDiff(PATCH);
    expect(rows.map((r) => r.type)).toEqual([
      "meta",
      "meta",
      "hunk",
      "ctx",
      "del",
      "add",
      "ctx",
    ]);
    const del = rows.find((r) => r.type === "del")!;
    expect(del.text).toBe("-old");
    expect(del.oldNo).toBe(2);
    const add = rows.find((r) => r.type === "add")!;
    expect(add.text).toBe("+new");
    expect(add.newNo).toBe(2);
    const ctx = rows.filter((r) => r.type === "ctx");
    expect(ctx[0].oldNo).toBe(1);
    expect(ctx[0].newNo).toBe(1);
    expect(ctx[1].oldNo).toBe(3);
    expect(ctx[1].newNo).toBe(3);
  });

  it("跳过尾部空串并忽略未带内容的空 patch", () => {
    expect(parseUnifiedDiff("")).toEqual([]);
  });
});

describe("DiffView", () => {
  it("渲染增删行并带类型标记", () => {
    render(<DiffView patch={PATCH} />);
    const view = screen.getByTestId("diff-view");
    expect(view).toBeInTheDocument();
    expect(view.querySelectorAll('[data-diff-type="add"]').length).toBe(1);
    expect(view.querySelectorAll('[data-diff-type="del"]').length).toBe(1);
    expect(view.querySelectorAll('[data-diff-type="hunk"]').length).toBe(1);
    expect(view).toHaveTextContent("+new");
    expect(view).toHaveTextContent("-old");
  });

  it("空 patch 显示无差异占位", () => {
    render(<DiffView patch="" />);
    expect(screen.getByTestId("diff-view")).toHaveTextContent("无差异");
  });
});
