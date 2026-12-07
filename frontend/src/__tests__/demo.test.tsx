import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import DemoPage from "@/app/demo/page";
import { REPLAY_SCHEMA, type ReplayManifest, type ReplayStep } from "@/lib/demo-replay";

function step(overrides: Partial<ReplayStep>): ReplayStep {
  return {
    index: 1,
    key: "sys-requirements",
    agent: "小明",
    name: "系统需求获取 (SYS.1)",
    status: "completed",
    started_at: "2026-12-07T00:00:00",
    completed_at: "2026-12-07T00:00:10",
    errors: [],
    artifact_ids: [],
    ...overrides,
  };
}

function fixture(overrides: Partial<ReplayManifest> = {}): ReplayManifest {
  return {
    schema: REPLAY_SCHEMA,
    base_url: "/demo-replay",
    run: {
      id: "d21cb0a7f8ab",
      project: "gpio-led-chaser",
      status: "completed",
      outcome: "unverified",
      reason: "G2 failed",
      source_commit: "343a3052a9",
      spec_sha256: "570e45c06d69ab",
    },
    steps: [
      step({ index: 1, key: "sys-requirements" }),
      step({ index: 2, key: "sys-architecture", name: "系统架构设计 (SYS.2)", agent: "Claude" }),
      step({ index: 3, key: "spec-check", name: "OpenSpec 合规检查", status: "failed" }),
      step({
        index: 4,
        key: "prd",
        name: "产品需求分析",
        status: "not-run",
        started_at: null,
        completed_at: null,
      }),
    ],
    gates: {
      worst_gate_status: "failed",
      gates: [
        { gate: "G2", name: "Architecture", status: "failed" },
        { gate: "G6", name: "Trace", status: "not-run" },
      ],
    },
    artifacts: {
      "sys-requirements": {
        url: "/demo-replay/artifacts/sys-requirements.md",
        size: 12,
        sha256: "abc123",
      },
    },
    source_spec: { url: "/demo-replay/source-spec.md", sha256: "deadbeef1234" },
    evidence_pack: { url: "/demo-replay/evidence-pack.zip", sha256: "cafebabe1234" },
    timeline_supported: true,
    ...overrides,
  };
}

function mockFetch(payload: ReplayManifest | null, ok = true) {
  const fn = jest.fn().mockResolvedValue({
    ok,
    status: ok ? 200 : 404,
    json: async () => payload,
  });
  global.fetch = fn as unknown as typeof fetch;
  return fn;
}

describe("DemoPage (real-run replay)", () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  it("renders the real run identity and an honest UNVERIFIED verdict", async () => {
    mockFetch(fixture());
    render(<DemoPage />);

    await waitFor(() => expect(screen.getAllByText("d21cb0a7f8ab").length).toBeGreaterThan(0));
    expect(screen.getAllByText("gpio-led-chaser").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/UNVERIFIED/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/真实运行回放/).length).toBeGreaterThan(0);
    expect(screen.getByText("REAL RUN · 非合成数据")).toBeInTheDocument();
  });

  it("renders every exported step, including not-run ones", async () => {
    mockFetch(fixture());
    render(<DemoPage />);

    await waitFor(() => expect(screen.getByText("OpenSpec 合规检查")).toBeInTheDocument());
    expect(screen.getAllByText("系统需求获取 (SYS.1)").length).toBeGreaterThan(0);
    expect(screen.getAllByText("产品需求分析").length).toBeGreaterThan(0);
    expect(screen.getAllByText("未运行").length).toBeGreaterThan(0);
    expect(screen.getAllByText("失败").length).toBeGreaterThan(0);
  });

  it("loads only the static manifest — never the backend API", async () => {
    const fetchMock = mockFetch(fixture());
    render(<DemoPage />);

    await waitFor(() => expect(screen.getAllByText("d21cb0a7f8ab").length).toBeGreaterThan(0));
    const urls = fetchMock.mock.calls.map((call) => String(call[0]));
    expect(urls).toEqual(["/demo-replay/manifest.json"]);
    expect(urls.some((url) => url.includes("/api/"))).toBe(false);
  });

  it("toggles playback on the recorded timeline", async () => {
    mockFetch(fixture());
    render(<DemoPage />);

    const play = await screen.findByRole("button", { name: "播放" });
    expect(play).toBeEnabled();
    await userEvent.click(play);
    expect(screen.getByRole("button", { name: "暂停" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "暂停" }));
    expect(screen.getByRole("button", { name: "播放" })).toBeInTheDocument();
  });

  it("disables playback when the run has no usable timeline", async () => {
    mockFetch(fixture({ timeline_supported: false }));
    render(<DemoPage />);

    expect(await screen.findByRole("button", { name: "播放" })).toBeDisabled();
    expect(screen.getByText(/时间线不可播放/)).toBeInTheDocument();
  });

  it("shows an honest error when the bundle is missing", async () => {
    mockFetch(null, false);
    render(<DemoPage />);

    expect(await screen.findByText("回放数据加载失败")).toBeInTheDocument();
    expect(screen.getByText(/HTTP 404/)).toBeInTheDocument();
  });
});
