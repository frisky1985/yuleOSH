import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import DemoPage from "@/app/demo/page";
import { makeReplayManifest } from "./demo-replay-fixture";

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

describe("DemoPage real replay", () => {
  it("展示同一真实 run 的七阶段与最终结论，不显示模拟提示", async () => {
    fetchMock.mockResolvedValue(jsonResponse(makeReplayManifest()));

    render(<DemoPage />);

    expect(await screen.findByTestId("real-replay-badge")).toHaveTextContent("真实历史运行回放");
    expect(await screen.findByText("real-run-001")).toBeInTheDocument();
    expect(screen.getAllByTestId("stage-card")).toHaveLength(7);
    expect(screen.queryByText(/模拟播放/)).not.toBeInTheDocument();
    expect(screen.queryByTestId("offline-snapshot-notice")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /下载证据包/ })).toHaveAttribute(
      "href",
      "/demo-replay/evidence-pack.zip"
    );
  });

  it("104 个真实步骤按需展开，并保留真实失败状态", async () => {
    const manifest = makeReplayManifest();
    manifest.steps[12].status = "failed";
    manifest.steps[12].errors = ["compiler exited 1"];
    manifest.run.status = "failed";
    manifest.run.outcome = "red";
    fetchMock.mockResolvedValue(jsonResponse(manifest));

    render(<DemoPage />);

    fireEvent.click(await screen.findByTestId("toggle-all-steps"));

    expect(screen.getAllByTestId("step-row")).toHaveLength(104);
    expect(screen.getByTestId("step-row-13")).toHaveTextContent("failed");
    expect(screen.getByTestId("step-row-13")).toHaveTextContent("compiler exited 1");
  });

  it("点击阶段可查看真实 Gate 与产物预览", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse(makeReplayManifest()))
      .mockResolvedValueOnce(
        Promise.resolve({
          ok: true,
          status: 200,
          text: async () => "# 来自真实 run 的 PRD",
        } as Response)
      );

    render(<DemoPage />);

    fireEvent.click(await screen.findByTestId("stage-card-requirements"));
    expect(screen.getByTestId("selected-stage-evidence")).toHaveTextContent("需求基线");
    fireEvent.click(screen.getByRole("button", { name: /prd.md/ }));

    expect(await screen.findByTestId("artifact-preview")).toHaveTextContent(
      "来自真实 run 的 PRD"
    );
    expect(fetchMock).toHaveBeenLastCalledWith("/demo-replay/artifacts/001.md");
  });

  it("时间线不可用时隐藏播放，但保留手动浏览", async () => {
    const manifest = makeReplayManifest();
    manifest.timeline_supported = false;
    fetchMock.mockResolvedValue(jsonResponse(manifest));

    render(<DemoPage />);

    await screen.findAllByTestId("stage-card");
    expect(screen.queryByRole("button", { name: /播放真实记录/ })).not.toBeInTheDocument();
    expect(screen.getByTestId("toggle-all-steps")).toBeInTheDocument();
  });

  it("回放不可用时报错，绝不加载旧模拟快照", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ schema: "bad" }));

    render(<DemoPage />);

    expect(await screen.findByRole("alert")).toHaveTextContent("真实回放加载失败");
    expect(screen.queryAllByTestId("stage-card")).toHaveLength(0);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(fetchMock).toHaveBeenCalledWith("/demo-replay/manifest.json", { cache: "no-store" });
  });
});
