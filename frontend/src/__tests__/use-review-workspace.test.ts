/**
 * useReviewWorkspace 单测：验证评审加载、提交、批量确认/撤销与过期标记。
 */
import { act, renderHook, waitFor } from "@testing-library/react";

import { apiFetch } from "@/lib/api-fetch";
import type { TreeNode } from "@/lib/artifact-sections";
import { useReviewWorkspace } from "@/app/desktop/hooks/use-review-workspace";

jest.mock("@/lib/api-fetch", () => ({ apiFetch: jest.fn() }));

const apiMock = apiFetch as unknown as jest.Mock;

const artifact = "requirements/requirements.md";

const tree: TreeNode = {
  name: "root",
  path: "",
  type: "dir",
  children: [
    {
      name: "requirements",
      path: "requirements",
      type: "dir",
      children: [
        // 评审时间 2026-01-01，文件修改时间晚于评审 → 评审过期
        { name: "requirements.md", path: artifact, type: "file", mtime: 1767225700 },
      ],
    },
  ],
};

const reviews = [
  {
    id: "r1",
    artifact,
    status: "approved",
    comment: "ok",
    author: "qa",
    created_at: "2026-01-01T00:00:00Z",
  },
];

function buildArgs(overrides: Record<string, unknown> = {}) {
  return {
    activeId: "p1",
    tree,
    selectedFile: artifact,
    lineStart: "3",
    lineEnd: "5",
    reviewComment: "ok",
    setLineStart: jest.fn(),
    setLineEnd: jest.fn(),
    setReviewComment: jest.fn(),
    setTree: jest.fn(),
    pushAssistant: jest.fn(),
    ...overrides,
  };
}

describe("useReviewWorkspace", () => {
  beforeEach(() => {
    apiMock.mockReset();
    apiMock.mockImplementation((url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      if (url.endsWith("/review/bulk/undo")) return Promise.resolve({});
      if (url.endsWith("/review/bulk")) {
        return Promise.resolve({
          created: 1,
          updated: 1,
          touched: [
            { id: "r1", artifact, prev_status: "approved", prev_comment: "ok", is_new: false },
          ],
        });
      }
      if (url.endsWith("/review") && method === "POST") return Promise.resolve({ review: reviews[0] });
      if (url.endsWith("/review")) return Promise.resolve({ reviews });
      if (url.endsWith("/artifacts")) return Promise.resolve({ tree });
      return Promise.reject(new Error(`unexpected url: ${url}`));
    });
  });

  it("进入工程后加载评审并计算派生状态", async () => {
    const args = buildArgs();
    const { result } = renderHook(() => useReviewWorkspace(args));

    await waitFor(() => expect(result.current.reviews).toHaveLength(1));
    expect(result.current.reviewTones[artifact]).toBe("approved");
    expect(result.current.reviewCounts.approved).toBe(1);
    expect(result.current.reviewedTotal).toBe(1);
    expect(result.current.latestReviews.get(artifact)?.id).toBe("r1");
    expect(result.current.stalePaths.has(artifact)).toBe(true);
    expect(apiFetch).toHaveBeenCalledWith("/api/v1/desktop/projects/p1/review");
  });

  it("提交评审时携带行范围并清空输入、刷新列表", async () => {
    const args = buildArgs();
    const { result } = renderHook(() => useReviewWorkspace(args));
    await waitFor(() => expect(result.current.reviews).toHaveLength(1));
    apiMock.mockClear();

    await act(async () => {
      await result.current.submitReview("approved");
    });

    const post = apiMock.mock.calls.find((c) => (c[1] as RequestInit | undefined)?.method === "POST");
    expect(post?.[0]).toBe("/api/v1/desktop/projects/p1/review");
    expect(JSON.parse((post?.[1] as RequestInit).body as string)).toEqual({
      artifact,
      status: "approved",
      comment: "ok",
      line_start: 3,
      line_end: 5,
    });
    expect(args.setReviewComment).toHaveBeenCalledWith("");
    expect(args.setLineStart).toHaveBeenCalledWith("");
    expect(args.setLineEnd).toHaveBeenCalledWith("");
    expect(apiMock.mock.calls.some((c) => c[0] === "/api/v1/desktop/projects/p1/review" && !c[1])).toBe(true);
  });

  it("批量评审先二次确认，执行后可撤销", async () => {
    const args = buildArgs();
    const { result } = renderHook(() => useReviewWorkspace(args));
    await waitFor(() => expect(result.current.reviews).toHaveLength(1));

    act(() => {
      result.current.bulkReview("section", "tests", "approved");
    });
    expect(result.current.bulkConfirm).toMatchObject({
      scope: "section",
      section: "tests",
      status: "approved",
      label: "测试用例",
    });

    await act(async () => {
      await result.current.executeBulk();
    });
    expect(result.current.bulkConfirm).toBeNull();
    expect(result.current.lastBulk?.touched).toHaveLength(1);
    expect(args.pushAssistant).toHaveBeenCalled();

    await act(async () => {
      await result.current.undoLastBulk();
    });
    expect(result.current.lastBulk).toBeNull();
    expect(
      apiMock.mock.calls.some((c) => c[0] === "/api/v1/desktop/projects/p1/review/bulk/undo"),
    ).toBe(true);
  });

  it("导出评审报告后刷新产物树", async () => {
    const args = buildArgs();
    const { result } = renderHook(() => useReviewWorkspace(args));
    await waitFor(() => expect(result.current.reviews).toHaveLength(1));

    apiMock.mockImplementationOnce(() =>
      Promise.resolve({ content: "md", path: "evidence/review-report.md", total: 1 }),
    );

    await act(async () => {
      await result.current.exportReviews();
    });

    expect(args.pushAssistant).toHaveBeenCalledWith(
      "📄 评审报告已导出到 `evidence/review-report.md`（1 条评审）。可在 evidence 分区查看。",
    );
    expect(args.setTree).toHaveBeenCalledWith(tree);
  });
});
