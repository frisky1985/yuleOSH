/**
 * demo-replay 回放库测试。
 *
 * 覆盖：
 *  - parseReplayManifest: 合法 manifest 解析；schema/步骤非法时抛错
 *  - appBasePath: 根路径 → ""，/yuleOSH 子路径 → "/yuleOSH"
 *  - getReplayArtifactUrl: 在 url 前拼接 base
 *  - groupReplaySteps: 104 步分组，顺序与总数守恒
 *  - buildReplayTimeline: 从起止时间戳构建可播放时间线
 *  - replayStepStatusAt: 游标状态机（pending → running → terminal）
 *  - loadReplayManifest: 从 base 拉取 manifest，网络失败抛错
 */
import {
  appBasePath,
  buildReplayTimeline,
  getReplayArtifactUrl,
  groupReplaySteps,
  loadReplayManifest,
  parseReplayManifest,
  replayStepStatusAt,
} from "@/lib/demo-replay";

function makeManifest(overrides: Partial<Record<string, unknown>> = {}) {
  const steps = Array.from({ length: 104 }, (_, i) => ({
    index: i + 1,
    key: `step-${i + 1}`,
    agent: "agent",
    name: `Step ${i + 1}${i < 5 ? " (SYS.1)" : i < 10 ? " (SWE.4)" : " (SUP.8)"}`,
    status: "completed" as const,
    started_at: "2026-12-07T00:00:00",
    completed_at: "2026-12-07T00:01:00",
    errors: [],
    artifact_ids: [],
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
    gates: { verdict: "unverified" },
    artifacts: { a: { url: "/demo-replay/artifacts/a.md", size: 1, sha256: "x", source_path: "/x" } },
    source_spec: { url: "/demo-replay/source-spec.md", sha256: "y" },
    evidence_pack: { url: "/demo-replay/evidence-pack.zip", sha256: "z" },
    timeline_supported: true,
    ...overrides,
  };
}

describe("parseReplayManifest", () => {
  it("解析合法 manifest 并保留 104 步", () => {
    const m = parseReplayManifest(makeManifest());
    expect(m.schema).toBe("yuleosh-demo-replay/1.0");
    expect(m.steps).toHaveLength(104);
    expect(m.run.id).toBe("real-run-001");
  });

  it("schema 不匹配抛错", () => {
    expect(() => parseReplayManifest(makeManifest({ schema: "wrong" }))).toThrow();
  });

  it("steps 非数组或为空抛错", () => {
    expect(() => parseReplayManifest(makeManifest({ steps: [] }))).toThrow();
    expect(() => parseReplayManifest(makeManifest({ steps: null }))).toThrow();
  });
});

describe("appBasePath & getReplayArtifactUrl", () => {
  it("根路径 /demo/ → base 为空", () => {
    expect(appBasePath("/demo/")).toBe("");
  });
  it("/yuleOSH/demo/ → base 为 /yuleOSH", () => {
    expect(appBasePath("/yuleOSH/demo/")).toBe("/yuleOSH");
  });
  it("/yuleOSH/demo（无尾斜杠）也能识别", () => {
    expect(appBasePath("/yuleOSH/demo")).toBe("/yuleOSH");
  });
  it("getReplayArtifactUrl 拼接 base", () => {
    expect(getReplayArtifactUrl("/demo-replay/artifacts/a.md", "")).toBe("/demo-replay/artifacts/a.md");
    expect(getReplayArtifactUrl("/demo-replay/artifacts/a.md", "/yuleOSH")).toBe(
      "/yuleOSH/demo-replay/artifacts/a.md"
    );
  });
});

describe("groupReplaySteps", () => {
  it("分组后顺序与总数守恒", () => {
    const m = parseReplayManifest(makeManifest());
    const groups = groupReplaySteps(m.steps);
    const total = groups.reduce((n, g) => n + g.steps.length, 0);
    expect(total).toBe(104);
    // 每组内步骤 index 单调递增
    for (const g of groups) {
      const idx = g.steps.map((s) => s.index);
      for (let i = 1; i < idx.length; i++) expect(idx[i]).toBeGreaterThan(idx[i - 1]);
    }
    // 所有组都有 label
    expect(groups.every((g) => g.label.length > 0)).toBe(true);
  });
});

describe("timeline", () => {
  function manifestWithTimestamps() {
    const steps = [
      { index: 1, key: "s1", agent: "a", name: "S1 (SYS.1)", status: "completed" as const,
        started_at: "2026-12-07T00:00:00", completed_at: "2026-12-07T00:00:10", errors: [], artifact_ids: [] },
      { index: 2, key: "s2", agent: "a", name: "S2 (SYS.2)", status: "completed" as const,
        started_at: "2026-12-07T00:00:05", completed_at: "2026-12-07T00:00:20", errors: [], artifact_ids: [] },
      { index: 3, key: "s3", agent: "a", name: "S3 (SYS.3)", status: "not-run" as const,
        started_at: null, completed_at: null, errors: [], artifact_ids: [] },
    ];
    return parseReplayManifest(makeManifest({ steps, timeline_supported: true }));
  }

  it("buildReplayTimeline 计算起止偏移与总时长", () => {
    const tl = buildReplayTimeline(manifestWithTimestamps());
    expect(tl.supported).toBe(true);
    expect(tl.totalMs).toBe(20_000);
    expect(tl.steps[0].startMs).toBe(0);
    expect(tl.steps[0].endMs).toBe(10_000);
    expect(tl.steps[1].startMs).toBe(5_000);
    // not-run 步骤无时间
    expect(tl.steps[2].startMs).toBeNull();
  });

  it("timeline_supported false 时 supported=false", () => {
    const m = parseReplayManifest(makeManifest({ timeline_supported: false }));
    expect(buildReplayTimeline(m).supported).toBe(false);
  });

  it("replayStepStatusAt 状态机", () => {
    const m = manifestWithTimestamps();
    const tl = buildReplayTimeline(m);
    expect(replayStepStatusAt(tl, 0, 0)).toBe("running");   // s1 起点
    expect(replayStepStatusAt(tl, 5_000, 0)).toBe("running"); // s1 进行中
    expect(replayStepStatusAt(tl, 10_000, 0)).toBe("completed"); // s1 完成
    expect(replayStepStatusAt(tl, 4_999, 1)).toBe("pending"); // s2 未开始
    expect(replayStepStatusAt(tl, 5_000, 1)).toBe("running");
    expect(replayStepStatusAt(tl, 2, 2)).toBe("not-run"); // s3 永远 not-run
  });
});

describe("loadReplayManifest", () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  it("从 base 拉取并解析", async () => {
    const manifest = makeManifest();
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => "application/json" },
      json: async () => manifest,
    });
    (global as unknown as { fetch: jest.Mock }).fetch = fetchMock;
    const m = await loadReplayManifest(undefined, "/yuleOSH");
    expect(m.run.id).toBe("real-run-001");
    expect(fetchMock).toHaveBeenCalledWith("/yuleOSH/demo-replay/manifest.json", expect.anything());
  });

  it("网络失败抛错", async () => {
    (global as unknown as { fetch: jest.Mock }).fetch = jest.fn().mockRejectedValue(new Error("boom"));
    await expect(loadReplayManifest(undefined, "")).rejects.toThrow();
  });
});
