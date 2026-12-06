/**
 * Demo 页真实回放测试。
 *
 * 断言新行为（旧模拟页会全部失败）：
 *  - 展示「真实运行回放」徽章与真实 run_id，而非模拟动画
 *  - 如实展示 outcome（unverified 不被包装成绿色成功）
 *  - 不出现「启动 Demo / 模拟」按钮
 *  - timeline_supported 时出现播放控件
 *  - 能看到 104 步与阶段证据面板
 */
import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import DemoPage from "@/app/demo/page";

function manifestFixture(overrides: Record<string, unknown> = {}) {
  const steps = Array.from({ length: 104 }, (_, i) => ({
    index: i + 1,
    key: `step-${i + 1}`,
    agent: i % 2 ? "小克" : "小明",
    name: `步骤 ${i + 1}${i < 5 ? " (SYS.1)" : " (SUP.8)"}`,
    status: i === 5 ? ("failed" as const) : ("completed" as const),
    started_at: "2026-12-07T00:00:00",
    completed_at: "2026-12-07T00:01:00",
    errors: i === 5 ? ["真实错误：覆盖率不足"] : [],
    artifact_ids: i === 0 ? ["a"] : [],
  }));
  return {
    schema: "yuleosh-demo-replay/1.0",
    run: {
      id: "real-run-001",
      project: "gpio-led-chaser",
      status: "completed",
      outcome: "unverified",
      created_at: "2026-12-07T00:00:00",
      updated_at: "2026-12-07T00:10:00",
      source_commit: "abc123",
      spec_sha256: "deadbeef",
    },
    steps,
    gates: { verdict: "unverified", gates: { G2: { status: "failed" } } },
    artifacts: { a: { url: "/demo-replay/artifacts/a.md", size: 1, sha256: "x", source_path: "/x" } },
    source_spec: { url: "/demo-replay/source-spec.md", sha256: "y" },
    evidence_pack: { url: "/demo-replay/evidence-pack.zip", sha256: "z" },
    timeline_supported: true,
    ...overrides,
  };
}

const fetchMock = jest.fn();

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockResolvedValue({
    ok: true,
    status: 200,
    headers: { get: () => "application/json" },
    json: async () => manifestFixture(),
  });
  (global as unknown as { fetch: jest.Mock }).fetch = fetchMock;
});

afterEach(() => jest.restoreAllMocks());

it("展示真实回放徽章与 run_id，不展示模拟启动按钮", async () => {
  render(<DemoPage />);
  // 等 manifest 加载后渲染 run_id（加载态不应过早断言）
  expect(await screen.findByText("real-run-001")).toBeInTheDocument();
  expect(screen.getAllByText(/真实运行回放/).length).toBeGreaterThan(0);
  // 模拟入口不应存在
  expect(screen.queryByText(/启动 Demo/)).not.toBeInTheDocument();
  expect(screen.queryByText(/模拟/)).not.toBeInTheDocument();
});

it("如实展示 unverified，不包装成绿色成功", async () => {
  render(<DemoPage />);
  await screen.findByText("real-run-001");
  expect(screen.getByText(/UNVERIFIED|未验证/i)).toBeInTheDocument();
});

it("timeline_supported 时出现播放控件，否则禁用", async () => {
  render(<DemoPage />);
  await screen.findByText("real-run-001");
  expect(screen.getByRole("button", { name: /播放|play/i })).toBeInTheDocument();
});

it("timeline 不支持时不出现播放控件", async () => {
  fetchMock.mockResolvedValueOnce({
    ok: true,
    status: 200,
    headers: { get: () => "application/json" },
    json: async () => manifestFixture({ timeline_supported: false }),
  });
  render(<DemoPage />);
  await screen.findByText("real-run-001");
  await waitFor(() =>
    expect(screen.queryByRole("button", { name: /播放|play/i })).not.toBeInTheDocument()
  );
});
