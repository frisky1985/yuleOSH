/**
 * CollabQuestions 渲染/交互测试（ADR-003 P1）：
 *  - 进入即拉取该 run 的问答审计记录
 *  - 提问 → POST {agent, question, project_id}；回答展示 citations 与 grounded 标记
 *  - 无依据回答高亮为 ungrounded；demo 只读错误给出可读提示
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

jest.mock("@/lib/api-fetch", () => ({ apiFetch: jest.fn() }));

import { apiFetch } from "@/lib/api-fetch";
import { CollabQuestions } from "@/components/workspace/collab-questions";

const apiMock = apiFetch as unknown as jest.Mock;

function row(overrides: Record<string, unknown>) {
  return {
    id: 1,
    seq: 1,
    actor: "小马",
    role: "qa",
    kind: "question",
    status: null,
    artifact_ref: null,
    text: "",
    created_at: "2026-12-13T10:00:00",
    ...overrides,
  };
}

function answerPayload(overrides: Record<string, unknown> = {}) {
  return {
    agent: "小马",
    role: "qa",
    run_id: "r1",
    answer: "小马 基于当前 run 的可审计记录回答：\n- 「测试执行」状态：failed，失败原因：用例 TC-3 失败",
    citations: [{ artifact: "/proj/qa/report.md", evidence_id: null }],
    grounded: true,
    code_grounded: false,
    context_mode: "normal",
    messages: [],
    ...overrides,
  };
}

describe("CollabQuestions", () => {
  beforeEach(() => apiMock.mockReset());

  it("进入时拉取该 run 的审计记录", async () => {
    apiMock.mockResolvedValueOnce({
      messages: [row({ text: "为什么失败？" }), row({ id: 2, seq: 2, kind: "answer", text: "因为 TC-3" })],
    });
    render(<CollabQuestions workspaceId={7} projectId="p1" runId="r1" />);

    await waitFor(() => expect(screen.getByTestId("qa-history")).toBeInTheDocument());
    expect(apiMock.mock.calls[0][0]).toBe("/api/v1/workspaces/7/questions?limit=50&run_id=r1");
    expect(screen.getByText("为什么失败？")).toBeInTheDocument();
  });

  it("提问后展示带引用的回答，并刷新审计记录", async () => {
    apiMock.mockResolvedValueOnce({ messages: [] });
    apiMock.mockResolvedValueOnce(answerPayload());
    apiMock.mockResolvedValueOnce({
      messages: [row({ text: "为什么失败？" }), row({ id: 2, seq: 2, kind: "answer", text: "因为 TC-3" })],
    });
    render(<CollabQuestions workspaceId={7} projectId="p1" runId="r1" />);
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByTestId("qa-input"), { target: { value: "为什么失败？" } });
    fireEvent.click(screen.getByTestId("qa-send"));

    await waitFor(() => expect(screen.getByTestId("qa-answer")).toBeInTheDocument());
    const [url, opts] = apiMock.mock.calls[1];
    expect(url).toBe("/api/v1/workspaces/7/questions");
    expect(opts.method).toBe("POST");
    expect(JSON.parse(opts.body as string)).toEqual({
      agent: "小明",
      question: "为什么失败？",
      project_id: "p1",
    });
    expect(screen.getByTestId("qa-answer").getAttribute("data-grounded")).toBe("true");
    expect(screen.getByText("/proj/qa/report.md")).toBeInTheDocument();
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(3));
  });

  it("无依据回答标记为 ungrounded", async () => {
    apiMock.mockResolvedValueOnce({ messages: [] });
    apiMock.mockResolvedValueOnce(answerPayload({
      answer: "无工件依据：当前 run 没有该角色可引用的产物。",
      citations: [],
      grounded: false,
    }));
    apiMock.mockResolvedValueOnce({ messages: [] });
    render(<CollabQuestions workspaceId={7} projectId="p1" runId="r1" />);
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByTestId("qa-input"), { target: { value: "有产物吗？" } });
    fireEvent.click(screen.getByTestId("qa-send"));

    await waitFor(() => expect(screen.getByTestId("qa-answer")).toBeInTheDocument());
    expect(screen.getByTestId("qa-answer").getAttribute("data-grounded")).toBe("false");
    expect(screen.queryByTestId("qa-citations")).not.toBeInTheDocument();
  });

  it("demo 只读错误映射为可读提示", async () => {
    apiMock.mockResolvedValueOnce({ messages: [] });
    apiMock.mockRejectedValueOnce(new Error("demo_readonly"));
    render(<CollabQuestions workspaceId={7} projectId="p1" runId="r1" />);
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByTestId("qa-input"), { target: { value: "能做吗？" } });
    fireEvent.click(screen.getByTestId("qa-send"));

    await waitFor(() =>
      expect(screen.getByTestId("qa-error")).toHaveTextContent("演示租户为只读"),
    );
  });

  it("没有 workspace 时不发请求且提问按钮禁用", () => {
    render(<CollabQuestions workspaceId={null} projectId="p1" runId={null} />);
    expect(apiMock).not.toHaveBeenCalled();
    expect(screen.getByTestId("qa-send")).toBeDisabled();
  });
});
