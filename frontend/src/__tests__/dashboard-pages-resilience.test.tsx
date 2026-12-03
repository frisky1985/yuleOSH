import React from "react";
import { render, screen } from "@testing-library/react";
import TraceabilityPage from "@/app/dashboard/traceability/page";
import VModelPage from "@/app/dashboard/v-model/page";

jest.mock("@/components/dashboard/v-model-diagram", () => ({
  VModelDiagram: () => null,
}));

jest.mock("@/components/dashboard/engineer-sidebar", () => ({
  useSidebarExtras: () => () => {},
}));

jest.mock("@/lib/sidebar-persistence", () => ({
  usePersistentState: () => [[], jest.fn()],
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

const sparsePayload = {
  items: [],
  requirements: [],
  gaps: [],
  summary: {},
  note: "demo preview: no live backend",
};

beforeEach(() => {
  global.fetch = jest.fn().mockImplementation((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.startsWith("/api/v1/project")) {
      return jsonResponse({
        ok: true,
        data: { projects: [{ id: 1, name: "demo-1" }], count: 1 },
      });
    }
    return jsonResponse({ ok: true, data: sparsePayload });
  }) as jest.Mock;
});

describe("dashboard pages tolerate sparse API payloads", () => {
  it("追溯矩阵 displays an empty state instead of crashing", async () => {
    render(<TraceabilityPage />);

    expect(await screen.findByText("暂无追溯数据")).toBeInTheDocument();
  });

  it("V-Model renders its overview instead of crashing", async () => {
    render(<VModelPage />);

    expect(await screen.findByRole("heading", { name: "ASPICE V-Model" })).toBeInTheDocument();
    expect(await screen.findByText("合规总分")).toBeInTheDocument();
  });
});
