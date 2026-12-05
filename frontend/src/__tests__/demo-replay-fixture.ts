export function makeReplayManifest() {
  const start = Date.parse("2026-12-06T10:00:00.000Z");
  const steps = Array.from({ length: 104 }, (_, offset) => {
    const index = indexFromOffset(offset);
    return {
      index,
      key: `step-${index}`,
      agent: offset % 2 === 0 ? "agent-a" : "agent-b",
      name: `真实步骤 ${index}`,
      status: "completed",
      started_at: new Date(start + offset * 1000).toISOString(),
      completed_at: new Date(start + offset * 1000 + 800).toISOString(),
      errors: [],
      artifact_ids: index === 1 ? ["artifact-001"] : [],
    };
  });

  return {
    schema: "yuleosh-demo-replay/1.0",
    run: {
      id: "real-run-001",
      name: "gpio-real-demo",
      project: "gpio-led-chaser",
      status: "completed",
      outcome: "green",
      reason: "all hard gates passed",
      created_at: "2026-12-06T10:00:00.000Z",
      updated_at: "2026-12-06T10:01:43.800Z",
      source_commit: "abc123",
      spec_sha256: "a".repeat(64),
    },
    registry_sha256: "b".repeat(64),
    source_spec: {
      name: "spec.md",
      url: "artifacts/source-spec.md",
      size: 120,
      sha256: "a".repeat(64),
    },
    timeline_supported: true,
    steps,
    gates: [
      { gate: "G1", name: "需求基线", status: "passed", step_keys: ["step-1"], advisory: false },
      { gate: "G2", name: "实现验证", status: "passed", step_keys: ["step-13"], advisory: false },
    ],
    gate_verdict: { outcome: "green", reason: "all hard gates passed" },
    artifacts: [
      {
        id: "artifact-001",
        step_key: "step-1",
        name: "prd.md",
        source_path: "prd.md",
        url: "artifacts/001.md",
        size: 18,
        sha256: "c".repeat(64),
      },
      {
        id: "artifact-002",
        step_key: null,
        name: "gate-summary.json",
        source_path: "gate-summary.json",
        url: "artifacts/002.json",
        size: 220,
        sha256: "d".repeat(64),
      },
    ],
    evidence_pack: {
      url: "evidence-pack.zip",
      size: 1024,
      sha256: "e".repeat(64),
    },
    errors: [],
  };
}

function indexFromOffset(offset: number): number {
  return offset + 1;
}
