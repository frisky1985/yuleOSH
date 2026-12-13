/**
 * CollabConflicts 渲染/交互测试（ADR-003 P2）：
 *  - 展示冲突文案与 claims（pass/fail 双方）
 *  - 无理由时裁决按钮禁用；填理由后 POST 到 resolve 接口
 *  - 已裁决冲突展示 resolution，不再出现裁决按钮
 *  - 无冲突时不渲染
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

jest.mock("@/lib/api-fetch", () => ({ apiFetch: jest.fn() }));

import { apiFetch } from "@/lib/api-fetch";
import { CollabConflicts, type ConflictRecord } from "@/components/workspace/collab-conflicts";

const apiMock = apiFetch as unknown as jest.Mock;

function conflict(overrides: Partial<ConflictRecord> = {}): ConflictRecord {
  return {
    id: 11,
    status: "open",
    text: "评审结论冲突：小克「development-review」通过；Claude「claude-review」失败。需要人工裁决后才能签批。",
    artifact_ref: "/p/claude-review.md",
    claims: [
      { agent: "小克", step_id: "development-review", verdict: "pass", artifact: "/p/dev-review.md" },
      { agent: "Claude", step_id: "claude-review", verdict: "fail", artifact: "/p/claude-review.md" },
    ],
    resolution: null,
    ...overrides,
  };
}

describe("CollabConflicts", () => {
  beforeEach(() => apiMock.mockReset());

  it("展示冲突与双方结论", async () => {
    apiMock.mockResolvedValueOnce({ conflicts: [conflict()] });
    render(<CollabConflicts workspaceId={7} projectId="p1" />);

    await waitFor(() => expect(screen.getByTestId("conflict-item")).toBeInTheDocument());
    expect(apiMock.mock.calls[0][0]).toBe("/api/v1/workspaces/7/conflicts?project_id=p1");
    expect(screen.getByTestId("conflict-item").getAttribute("data-status")).toBe("open");
    // 概要文案 + claims 明细都会命中同一结论文本
    expect(screen.getAllByText(/小克「development-review」通过/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Claude「claude-review」失败/).length).toBeGreaterThan(0);
  });

  it("必须填写理由才能裁决，提交后刷新为已裁决", async () => {
    apiMock.mockResolvedValueOnce({ conflicts: [conflict()] });
    render(<CollabConflicts workspaceId={7} projectId="p1" />);
    await waitFor(() =>
      expect(screen.getByTestId("conflict-accept-fail-11")).toBeInTheDocument(),
    );

    expect(screen.getByTestId("conflict-accept-fail-11")).toBeDisabled();
    fireEvent.change(screen.getByTestId("conflict-rationale-11"), {
      target: { value: "接口不兼容，以失败结论为准" },
    });
    expect(screen.getByTestId("conflict-accept-fail-11")).not.toBeDisabled();

    apiMock.mockResolvedValueOnce({ conflict: conflict({ status: "resolved" }) });
    apiMock.mockResolvedValueOnce({
      conflicts: [conflict({
        status: "resolved",
        resolution: {
          by: "lead@yuleosh.com",
          decision: "accept_fail",
          rationale: "接口不兼容，以失败结论为准",
          ts: "2026-12-13T11:00:00",
        },
      })],
    });
    fireEvent.click(screen.getByTestId("conflict-accept-fail-11"));

    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(3));
    const [url, opts] = apiMock.mock.calls[1];
    expect(url).toBe("/api/v1/workspaces/7/conflicts/11/resolve");
    expect(opts.method).toBe("POST");
    expect(JSON.parse(opts.body as string)).toEqual({
      decision: "accept_fail",
      rationale: "接口不兼容，以失败结论为准",
    });
    await waitFor(() =>
      expect(screen.getByTestId("conflict-resolution")).toHaveTextContent("accept_fail"),
    );
    expect(screen.queryByTestId("conflict-accept-pass-11")).not.toBeInTheDocument();
  });

  it("无冲突时不渲染", async () => {
    apiMock.mockResolvedValueOnce({ conflicts: [] });
    render(<CollabConflicts workspaceId={7} projectId="p1" />);
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId("collab-conflicts")).not.toBeInTheDocument();
  });

  it("没有 workspace 时不发请求", () => {
    render(<CollabConflicts workspaceId={null} projectId="p1" />);
    expect(apiMock).not.toHaveBeenCalled();
  });
});
