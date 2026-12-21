import { render, screen } from "@testing-library/react";
import { YuleASRStatus } from "@/components/dashboard/yuleasr-status";

function response(body: unknown) {
  return Promise.resolve({ ok: true, json: async () => body } as Response);
}

beforeEach(() => {
  jest.restoreAllMocks();
});

describe("YuleASRStatus 能力边界", () => {
  it("SIL 显示 SIMULATED 与非完成声明，缺失指标显示未测量", async () => {
    jest.spyOn(global, "fetch").mockReturnValue(response({
      ok: true, available: true, compile_status: "passed",
      misra_violations: null,
      coverage: { line_rate: null, branch_rate: null, function_rate: null },
      qemu_status: "passed", qemu_execution_mode: "SIMULATED",
      qemu_verification_completed: false,
      qemu_capability_statement: "SIL 输出为 SIMULATED；不代表验证完成。",
      recent_autosar_runs: [],
    }) as Promise<Response>);
    render(<YuleASRStatus />);

    expect(await screen.findByTestId("yuleasr-sil")).toHaveTextContent("SIMULATED");
    expect(screen.getByTestId("yuleasr-sil")).toHaveTextContent("不代表验证完成");
    expect(screen.getByTestId("yuleasr-misra")).toHaveTextContent("未测量");
    expect(screen.getByTestId("yuleasr-line-coverage")).toHaveTextContent("未测量");
    expect(screen.getByTestId("yuleasr-branch-coverage")).toHaveTextContent("未测量");
    expect(screen.getByTestId("yuleasr-function-coverage")).toHaveTextContent("未测量");
  });

  it("真实零值仍显示 0，不改写为未测量", async () => {
    jest.spyOn(global, "fetch").mockReturnValue(response({
      ok: true, available: true, misra_violations: 0,
      coverage: { line_rate: 0, branch_rate: 0, function_rate: 0 },
      recent_autosar_runs: [],
    }) as Promise<Response>);
    render(<YuleASRStatus />);

    expect(await screen.findByTestId("yuleasr-misra")).toHaveTextContent("0");
    expect(screen.getByTestId("yuleasr-misra")).not.toHaveTextContent("未测量");
    expect(screen.getByTestId("yuleasr-line-coverage")).toHaveTextContent("0.0%");
    expect(screen.getByTestId("yuleasr-branch-coverage")).toHaveTextContent("0.0%");
    expect(screen.getByTestId("yuleasr-function-coverage")).toHaveTextContent("0.0%");
  });
});
