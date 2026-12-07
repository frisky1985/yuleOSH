import {
  REPLAY_SCHEMA,
  appBasePath,
  buildReplayTimeline,
  formatDuration,
  getReplayArtifactUrl,
  groupReplaySteps,
  loadReplayManifest,
  outcomeMeta,
  parseReplayManifest,
  replayStepStatusAt,
  statusLabel,
  type ReplayManifest,
  type ReplayStep,
} from "@/lib/demo-replay";

function step(overrides: Partial<ReplayStep> = {}): ReplayStep {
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

function manifest(overrides: Partial<ReplayManifest> = {}): ReplayManifest {
  return {
    schema: REPLAY_SCHEMA,
    base_url: "/demo-replay",
    run: {
      id: "d21cb0a7f8ab",
      project: "gpio-led-chaser",
      status: "completed",
      outcome: "unverified",
      source_commit: "343a3052a9",
      spec_sha256: "570e45c06d69",
    },
    steps: [step()],
    gates: { gates: [] },
    artifacts: {},
    source_spec: null,
    evidence_pack: null,
    timeline_supported: true,
    ...overrides,
  };
}

describe("parseReplayManifest", () => {
  it("accepts a valid manifest", () => {
    const parsed = parseReplayManifest(manifest());
    expect(parsed.run.id).toBe("d21cb0a7f8ab");
    expect(parsed.steps).toHaveLength(1);
  });

  it("rejects an unknown schema", () => {
    expect(() => parseReplayManifest({ ...manifest(), schema: "x/0" })).toThrow(/版本/);
  });

  it("rejects a manifest without run id", () => {
    const raw = manifest();
    expect(() => parseReplayManifest({ ...raw, run: { ...raw.run, id: "" } })).toThrow(/run.id/);
  });

  it("rejects empty steps", () => {
    expect(() => parseReplayManifest({ ...manifest(), steps: [] })).toThrow(/步骤/);
  });

  it("normalises an unknown step status to not-run", () => {
    const raw = manifest({ steps: [{ ...step(), status: "weird" as ReplayStep["status"] }] });
    expect(parseReplayManifest(raw).steps[0].status).toBe("not-run");
  });
});

describe("appBasePath", () => {
  it.each([
    ["/demo/", ""],
    ["/demo", ""],
    ["/yuleOSH/demo/", "/yuleOSH"],
    ["/yuleOSH/demo", "/yuleOSH"],
    ["/", ""],
    ["/dashboard/", ""],
  ])("%s -> %s", (pathname, expected) => {
    expect(appBasePath(pathname)).toBe(expected);
  });
});

describe("getReplayArtifactUrl", () => {
  it("joins the deployment base", () => {
    expect(getReplayArtifactUrl("/demo-replay/artifacts/a.md", "/yuleOSH")).toBe(
      "/yuleOSH/demo-replay/artifacts/a.md",
    );
    expect(getReplayArtifactUrl("/demo-replay/artifacts/a.md", "")).toBe(
      "/demo-replay/artifacts/a.md",
    );
  });

  it("leaves absolute URLs alone", () => {
    expect(getReplayArtifactUrl("https://example.com/a.md", "/x")).toBe("https://example.com/a.md");
  });

  it("returns empty string for empty input", () => {
    expect(getReplayArtifactUrl("", "/x")).toBe("");
  });
});

describe("groupReplaySteps", () => {
  it("groups by ASPICE area in first-seen order", () => {
    const stages = groupReplaySteps([
      step({ index: 1, key: "a", name: "系统需求获取 (SYS.1)" }),
      step({ index: 2, key: "b", name: "系统架构设计 (SYS.2)" }),
      step({ index: 3, key: "c", name: "OpenSpec 合规检查" }),
      step({ index: 4, key: "d", name: "产品确认计划/报告 (VAL.1)" }),
    ]);
    expect(stages.map((s) => s.id)).toEqual(["SYS", "OTHER", "VAL"]);
    expect(stages[0].label).toBe("系统工程 (SYS)");
    expect(stages[1].label).toBe("综合 / 其他");
    expect(stages[0].steps).toHaveLength(2);
  });
});

describe("buildReplayTimeline", () => {
  it("returns relative seconds and total duration", () => {
    const timeline = buildReplayTimeline([
      step({ key: "a", started_at: "2026-12-07T00:00:00", completed_at: "2026-12-07T00:00:10" }),
      step({ key: "b", started_at: "2026-12-07T00:00:08", completed_at: "2026-12-07T00:00:18" }),
    ]);
    expect(timeline).not.toBeNull();
    expect(timeline!.duration).toBeCloseTo(18);
    expect(timeline!.spans.find((s) => s.key === "b")!.start).toBeCloseTo(8);
  });

  it("returns null when timestamps are missing", () => {
    expect(
      buildReplayTimeline([step({ started_at: null, completed_at: null })]),
    ).toBeNull();
  });
});

describe("replayStepStatusAt", () => {
  const timeline = buildReplayTimeline([
    step({ key: "a", started_at: "2026-12-07T00:00:00", completed_at: "2026-12-07T00:00:10" }),
    step({ key: "b", started_at: "2026-12-07T00:00:20", completed_at: "2026-12-07T00:00:30" }),
  ])!;

  it("is pending before the step starts", () => {
    expect(replayStepStatusAt(step({ key: "b" }), timeline, 0)).toBe("pending");
  });

  it("is running inside the window", () => {
    expect(replayStepStatusAt(step({ key: "a" }), timeline, 5)).toBe("running");
  });

  it("returns the recorded status after the window", () => {
    expect(replayStepStatusAt(step({ key: "a", status: "failed" }), timeline, 11)).toBe("failed");
  });

  it("never hides not-run steps", () => {
    expect(replayStepStatusAt(step({ key: "z", status: "not-run" }), null, 0)).toBe("not-run");
  });
});

describe("presentation helpers", () => {
  it("formats durations", () => {
    expect(formatDuration(0)).toBe("0.0s");
    expect(formatDuration(151.8)).toBe("2m 31.8s");
  });

  it("labels every status", () => {
    expect(statusLabel("completed")).toBe("完成");
    expect(statusLabel("not-run")).toBe("未运行");
  });

  it("never upgrades unverified to green", () => {
    expect(outcomeMeta("unverified").label).toContain("UNVERIFIED");
    expect(outcomeMeta("unverified").tone).toBe("amber");
    expect(outcomeMeta("green").tone).toBe("green");
    expect(outcomeMeta("whatever").tone).toBe("slate");
  });
});

describe("loadReplayManifest", () => {
  it("fetches with no-store and validates", async () => {
    const fetchImpl = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => manifest(),
    }) as unknown as typeof fetch;

    const loaded = await loadReplayManifest("/demo-replay/manifest.json", fetchImpl);
    expect(loaded.run.id).toBe("d21cb0a7f8ab");
    expect(fetchImpl).toHaveBeenCalledWith("/demo-replay/manifest.json", { cache: "no-store" });
  });

  it("throws on a non-200 response", async () => {
    const fetchImpl = jest.fn().mockResolvedValue({ ok: false, status: 404 }) as unknown as typeof fetch;
    await expect(loadReplayManifest("/x", fetchImpl)).rejects.toThrow(/404/);
  });
});
