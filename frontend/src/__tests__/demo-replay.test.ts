import {
  buildReplayTimeline,
  getReplayArtifactUrl,
  groupReplaySteps,
  loadReplayManifest,
  parseReplayManifest,
  replayStepStatusAt,
} from "@/lib/demo-replay";
import { makeReplayManifest } from "./demo-replay-fixture";

describe("demo replay data", () => {
  it("解析真实 manifest，并按七阶段保留全部 104 步", () => {
    const manifest = parseReplayManifest(makeReplayManifest());
    const stages = groupReplaySteps(manifest);

    expect(stages).toHaveLength(7);
    expect(stages.map((stage) => stage.steps.length)).toEqual([12, 5, 10, 4, 6, 66, 1]);
    expect(stages.every((stage) => stage.finalStatus === "completed")).toBe(true);
    expect(stages.flatMap((stage) => stage.steps)).toHaveLength(104);
  });

  it("阶段状态不会被 completed 步骤掩盖失败", () => {
    const raw = makeReplayManifest();
    raw.steps[12].status = "failed";
    raw.steps[12].errors = ["real compiler failure"];
    const stages = groupReplaySteps(parseReplayManifest(raw));

    expect(stages[1].id).toBe("implementation");
    expect(stages[1].finalStatus).toBe("failed");
  });

  it("时间线只来自真实时间戳，并保留步骤最终失败状态", () => {
    const raw = makeReplayManifest();
    raw.steps[0].status = "failed";
    const manifest = parseReplayManifest(raw);
    const timeline = buildReplayTimeline(manifest);
    const step = manifest.steps[0];
    const started = Date.parse(step.started_at!);
    const completed = Date.parse(step.completed_at!);

    expect(timeline).not.toBeNull();
    expect(timeline!.events).toHaveLength(208);
    expect(timeline!.events[0]).toMatchObject({ stepIndex: 1, kind: "started" });
    expect(replayStepStatusAt(step, started - 1)).toBe("not-run");
    expect(replayStepStatusAt(step, started + 1)).toBe("running");
    expect(replayStepStatusAt(step, completed)).toBe("failed");
  });

  it("缺少完整时间线时禁用自动播放", () => {
    const raw = makeReplayManifest();
    raw.timeline_supported = false;
    raw.steps[0].started_at = null;

    expect(buildReplayTimeline(parseReplayManifest(raw))).toBeNull();
  });

  it("拒绝错误 schema，不退回模拟快照", () => {
    const raw = makeReplayManifest() as Record<string, unknown>;
    raw.schema = "other";

    expect(() => parseReplayManifest(raw)).toThrow(/schema/);
  });

  it("静态 artifact 与证据 URL 都限定在 demo-replay 下", () => {
    const manifest = parseReplayManifest(makeReplayManifest());

    expect(getReplayArtifactUrl(manifest.artifacts[0])).toBe("/demo-replay/artifacts/001.md");
    expect(getReplayArtifactUrl(manifest.source_spec)).toBe("/demo-replay/artifacts/source-spec.md");
    expect(getReplayArtifactUrl(manifest.evidence_pack)).toBe("/demo-replay/evidence-pack.zip");
  });

  it("HTTP 错误不会被当成有效回放", async () => {
    const fetcher = jest.fn().mockResolvedValue({ ok: false, status: 404 });

    await expect(loadReplayManifest(fetcher as unknown as typeof fetch)).rejects.toThrow("404");
  });
});
