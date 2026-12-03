import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import PipelinePage from "@/app/dashboard/pipeline/page";

jest.mock("@/lib/use-realtime-feed", () => ({
  useRealtimeFeed: jest.fn(),
}));

jest.mock("@/components/dashboard/llm-live-output-panel", () => ({
  LLMLiveOutputPanel: () => null,
}));

function jsonResponse(body: unknown) {
  return Promise.resolve({
    ok: true,
    status: 200,
    headers: { get: () => "application/json" },
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response);
}

beforeEach(() => {
  window.localStorage.clear();
  global.fetch = jest.fn().mockImplementation((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.startsWith("/api/v1/pipeline/list")) {
      return jsonResponse({ pipelines: [], projects: [], runnable_projects: [], user_projects: [], count: 0 });
    }
    if (url.startsWith("/api/v1/pipeline/steps")) {
      return jsonResponse({
        steps: [
          { index: 0, key: "requirements", agent: "requirements", name: "requirements" },
          { index: 1, key: "architecture", agent: "architecture", name: "architecture" },
        ],
      });
    }
    if (url.startsWith("/api/v1/pipeline/checkpoint/runs")) return jsonResponse({ runs: [] });
    if (url.startsWith("/api/v1/pipeline/checkpoint")) {
      return jsonResponse({ state: { status: "idle" }, steps: [], op_active: false, count: 0 });
    }
    if (url.startsWith("/api/v1/pipeline/evidence")) return jsonResponse({ packages: [] });
    if (url.startsWith("/api/v1/artifacts/list")) return jsonResponse({ runs: [], count: 0 });
    return jsonResponse({});
  }) as jest.Mock;
});

describe("Pipeline command center", () => {
  it("disables actions that cannot run in the current state", async () => {
    render(<PipelinePage />);

    expect(await screen.findByRole("button", { name: "运行选中" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "续跑" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "停止" })).toBeDisabled();
  });

  it("keeps stage customization collapsed and never duplicates a stage label", async () => {
    render(<PipelinePage />);

    expect(await screen.findByRole("button", { name: /自定义阶段/ })).toBeInTheDocument();
    expect(screen.queryByText("requirements")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /自定义阶段/ }));

    expect(screen.getAllByText("requirements")).toHaveLength(1);
  });

  it("places run history in a secondary tab instead of stacking every panel", async () => {
    render(<PipelinePage />);

    const historyTab = await screen.findByRole("tab", { name: "运行记录" });
    expect(screen.queryByText("证据包")).not.toBeInTheDocument();

    fireEvent.click(historyTab);

    expect(screen.getByText("证据包")).toBeInTheDocument();
  });
});
