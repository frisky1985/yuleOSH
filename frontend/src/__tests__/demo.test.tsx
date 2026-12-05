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
  it("后端不可用时明确报错，不使用硬编码步骤伪装成加载成功", async () => {
    fetchMock.mockRejectedValue(new Error("offline"));

    render(<DemoPage />);

    expect(await screen.findByRole("alert")).toHaveTextContent("步骤定义加载失败");
    expect(screen.getByText(/步骤定义不可用/)).toBeInTheDocument();
    expect(screen.queryByText(/0 步/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /启动 Demo/ })).not.toBeInTheDocument();
    expect(screen.queryByText("OpenSpec 合规检查")).not.toBeInTheDocument();
  });

  it("HTTP 错误响应不能凭响应体进入模拟演示", async () => {
    fetchMock.mockReturnValue(jsonResponse({
      ok: true,
      data: { steps: [backendStep], count: 1 },
    }, false));

    render(<DemoPage />);

    expect(await screen.findByRole("alert")).toHaveTextContent("步骤定义加载失败");
    expect(screen.queryByRole("button", { name: /启动 Demo/ })).not.toBeInTheDocument();
    expect(screen.queryByText("后端唯一步骤")).not.toBeInTheDocument();
  });

  it("只使用后端步骤，并明确说明模拟播放不产生真实工程证据", async () => {
    fetchMock.mockReturnValue(jsonResponse({
      ok: true,
      data: { steps: [backendStep], count: 1 },
    }));

    render(<DemoPage />);

    expect(await screen.findByRole("button", { name: /启动 Demo/ })).toBeInTheDocument();
    expect(screen.getByText(/共 1 步全流程/)).toBeInTheDocument();
    expect(screen.getByText(/不执行真实 Pipeline/)).toHaveTextContent(/不生成工程证据/);
    expect(screen.queryByText(/共 28 步全流程/)).not.toBeInTheDocument();
  });
});
