import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import pipelineSnapshot from "@/lib/demo-pipeline-snapshot.generated.json";
import DemoPage from "@/app/demo/page";

const fetchMock = jest.fn();

function jsonResponse(payload: unknown, ok = true) {
  return Promise.resolve({
    ok,
    status: ok ? 200 : 500,
    json: async () => payload,
  } as Response);
}

beforeEach(() => {
  fetchMock.mockReset();
  global.fetch = fetchMock as unknown as typeof fetch;
});

describe("DemoPage", () => {
  it("后端不可用时使用真实注册表快照，并明确标识离线来源", async () => {
    fetchMock.mockRejectedValue(new TypeError("offline"));

    render(<DemoPage />);

    const notice = await screen.findByTestId("offline-snapshot-notice");
    expect(notice).toHaveTextContent("PIPELINE_STEPS");
    expect(notice).toHaveTextContent("不代表后端在线");
    expect(screen.getAllByTestId("stage-card")).toHaveLength(7);
    expect(screen.getByRole("button", { name: /启动 Demo/ })).toBeInTheDocument();
  });

  it("默认只展示 7 个阶段，104 个步骤需主动下钻", async () => {
    fetchMock.mockRejectedValue(new TypeError("offline"));

    render(<DemoPage />);

    await screen.findAllByTestId("stage-card");
    expect(screen.queryAllByTestId("step-row")).toHaveLength(0);
    expect(screen.getByText(/7 个阶段、104 个步骤/)).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("toggle-all-steps"));

    expect(screen.getAllByTestId("step-row")).toHaveLength(104);
    expect(screen.getByText("需求与系统设计")).toBeInTheDocument();
    expect(screen.getByText("证据包与交付")).toBeInTheDocument();
  });

  it("后端可用时使用实时步骤，且不显示离线提示", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ ok: true, data: { steps: pipelineSnapshot.steps, count: 104 } })
    );

    render(<DemoPage />);

    expect(await screen.findAllByTestId("stage-card")).toHaveLength(7);
    expect(screen.queryByTestId("offline-snapshot-notice")).not.toBeInTheDocument();
    expect(screen.getByText(/7 个阶段、104 个步骤/)).toBeInTheDocument();
  });

  it("HTTP 错误响应不能凭响应体进入演示", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        { ok: true, data: { steps: [{ index: 1, key: "x", agent: "a", name: "伪步骤" }], count: 1 } },
        false
      )
    );

    render(<DemoPage />);

    expect(await screen.findByTestId("offline-snapshot-notice")).toBeInTheDocument();
    expect(screen.queryByText("伪步骤")).not.toBeInTheDocument();
  });

  it("启动后按阶段推进，进度分母是阶段数而不是步骤数", async () => {
    fetchMock.mockRejectedValue(new TypeError("offline"));

    render(<DemoPage />);

    fireEvent.click(await screen.findByRole("button", { name: /启动 Demo/ }));

    expect(screen.getByText("0/7 阶段完成")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /启动 Demo/ })).not.toBeInTheDocument();
    expect(screen.getByTestId("toggle-all-steps")).toHaveTextContent("查看完整 104 步");
  });
});
