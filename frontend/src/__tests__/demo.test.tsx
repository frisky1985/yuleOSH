import { render, screen } from "@testing-library/react";
import DemoPage from "@/app/demo/page";

const fetchMock = jest.fn();
const backendStep = {
  index: 1,
  key: "backend-only-step",
  agent: "Backend",
  name: "后端唯一步骤",
};

function jsonResponse(body: unknown, ok = true) {
  return Promise.resolve({ ok, json: async () => body } as Response);
}

beforeEach(() => {
  fetchMock.mockReset();
  (global as unknown as { fetch: jest.Mock }).fetch = fetchMock;
});

describe("DemoPage", () => {
  it("后端不可用时使用真实注册表快照，并明确标识离线来源", async () => {
    fetchMock.mockRejectedValue(new Error("offline"));

    render(<DemoPage />);

    expect(await screen.findByRole("button", { name: /启动 Demo/ })).toBeInTheDocument();
    expect(screen.getByText(/共 [1-9]\d* 步全流程/)).toBeInTheDocument();
    expect(screen.getByTestId("offline-snapshot-notice")).toHaveTextContent(/PIPELINE_STEPS/);
    expect(screen.getByTestId("offline-snapshot-notice")).toHaveTextContent(/不代表后端在线/);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("HTTP 错误响应不能使用其响应体，而是切换到离线快照", async () => {
    fetchMock.mockReturnValue(jsonResponse({
      ok: true,
      data: { steps: [backendStep], count: 1 },
    }, false));

    render(<DemoPage />);

    expect(await screen.findByRole("button", { name: /启动 Demo/ })).toBeInTheDocument();
    expect(screen.getByTestId("offline-snapshot-notice")).toBeInTheDocument();
    expect(screen.queryByText(/共 1 步全流程/)).not.toBeInTheDocument();
    expect(screen.queryByText("后端唯一步骤")).not.toBeInTheDocument();
  });

  it("后端可用时只使用实时步骤，不显示离线快照标识", async () => {
    fetchMock.mockReturnValue(jsonResponse({
      ok: true,
      data: { steps: [backendStep], count: 1 },
    }));

    render(<DemoPage />);

    expect(await screen.findByRole("button", { name: /启动 Demo/ })).toBeInTheDocument();
    expect(screen.getByText(/共 1 步全流程/)).toBeInTheDocument();
    expect(screen.queryByTestId("offline-snapshot-notice")).not.toBeInTheDocument();
    expect(screen.getByText(/不执行真实 Pipeline/)).toHaveTextContent(/不生成工程证据/);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
