/**
 * projectCollabTimeline 纯投影测试（ADR-003 P0）：
 *  - 事件 → 消息：stage_start / stage_end / file_produced / run_done
 *  - text 由字段确定性生成（无 LLM），id = `${runId}:${seq}` 且 seq 连续
 *  - 幂等：同一 state 重复投影完全一致（断线重连不重复、不丢消息）
 *  - 与看板一致：步骤数 / 产物数与 columns 汇总相等
 */
jest.mock("@/lib/use-realtime-feed");

import { projectCollabTimeline } from "@/lib/collab-timeline";
import { emptyState, snapshotToState, type WorkspaceState } from "@/lib/use-workspace";

type StepSeed = {
  step_id: string;
  name: string;
  agent: string;
  status: string;
  started_at?: string | null;
  completed_at?: string | null;
  duration_s?: number | null;
  error?: string | null;
  output_path?: string | null;
};

const AGENT_ROLES: Record<string, string> = { 小明: "pm", 小克: "developer", 小马: "qa" };

/** 与后端 WorkspaceManager._group_steps 等价：步骤按 agent 归列，output_path 落成 artifact。 */
function buildColumns(steps: StepSeed[]) {
  const columns = Object.entries(AGENT_ROLES).map(([agent, role]) => ({
    agent,
    role,
    status: "idle",
    current_step: null,
    steps: [] as Record<string, unknown>[],
    artifacts: [] as { path: string; name: string; step_id: string | null }[],
  }));
  for (const s of steps) {
    const col = columns.find((c) => c.agent === s.agent);
    if (!col) continue;
    const norm = {
      step_id: s.step_id,
      name: s.name,
      agent: s.agent,
      status: s.status,
      started_at: s.started_at ?? null,
      completed_at: s.completed_at ?? null,
      duration_s: s.duration_s ?? null,
      error: s.error ?? null,
      output_path: s.output_path ?? null,
    };
    col.steps.push(norm);
    if (norm.output_path) {
      col.artifacts.push({ path: norm.output_path, name: norm.name, step_id: norm.step_id });
    }
  }
  return columns;
}

function snap(opts: { status?: string; steps?: StepSeed[]; finished_at?: string | null } = {}) {
  const steps = (opts.steps ?? []).map((s) => ({
    started_at: null,
    completed_at: null,
    duration_s: null,
    error: null,
    output_path: null,
    ...s,
  }));
  return {
    workspace: {
      id: 7,
      name: "项目 p1 的协作空间",
      status: "running",
      memory_bank_id: "default",
      active_project_id: "p1",
    },
    projects: [{ project_id: "p1", role: "primary", joined_at: null, project_name: null }],
    active_project_id: "p1",
    active_run:
      steps.length > 0
        ? {
            run_id: "r1",
            pipeline_name: "full",
            status: opts.status ?? "running",
            started_at: "2026-12-13T10:00:00",
            finished_at: opts.finished_at ?? null,
            steps,
          }
        : null,
    columns: buildColumns(steps),
  };
}

function state(s: ReturnType<typeof snap>): WorkspaceState {
  return snapshotToState(s as never, emptyState());
}

describe("projectCollabTimeline", () => {
  it("无 active run 时返回空时间线", () => {
    const t = projectCollabTimeline(state(snap()));
    expect(t.runId).toBeNull();
    expect(t.messages).toEqual([]);
  });

  it("running 步骤投影为 stage_start", () => {
    const t = projectCollabTimeline(
      state(
        snap({
          steps: [
            { step_id: "sys-verification", name: "集成验证", agent: "小克", status: "running", started_at: "2026-12-13T10:01:00" },
          ],
        }),
      ),
    );
    expect(t.messages).toHaveLength(1);
    expect(t.messages[0]).toMatchObject({
      id: "r1:1",
      seq: 1,
      actor: "小克",
      role: "developer",
      kind: "stage_start",
      status: "running",
      text: "小克 开始「集成验证」",
      ts: "2026-12-13T10:01:00",
    });
  });

  it("终态步骤投影为 stage_end，并带上耗时 / 失败原因", () => {
    const t = projectCollabTimeline(
      state(
        snap({
          steps: [
            {
              step_id: "sys-requirements",
              name: "需求",
              agent: "小明",
              status: "passed",
              completed_at: "2026-12-13T10:02:00",
              duration_s: 12.34,
            },
            {
              step_id: "sys-review",
              name: "代码评审",
              agent: "小马",
              status: "failed",
              completed_at: "2026-12-13T10:03:00",
              error: "覆盖率不足",
            },
          ],
        }),
      ),
    );
    expect(t.messages[0]).toMatchObject({
      kind: "stage_end",
      status: "passed",
      text: "小明 完成「需求」（耗时 12.3s）",
    });
    expect(t.messages[1]).toMatchObject({
      kind: "stage_end",
      status: "failed",
      text: "小马 判定「代码评审」失败：覆盖率不足",
    });
  });

  it("skipped / pending 步骤也有确定性文案", () => {
    const t = projectCollabTimeline(
      state(
        snap({
          steps: [
            { step_id: "a", name: "跳过项", agent: "小克", status: "skipped" },
            { step_id: "b", name: "待执行项", agent: "小克", status: "pending" },
          ],
        }),
      ),
    );
    expect(t.messages[0]).toMatchObject({ kind: "stage_end", text: "小克 跳过「跳过项」" });
    expect(t.messages[1]).toMatchObject({ kind: "stage_start", status: "pending", text: "小克 等待「待执行项」执行" });
  });

  it("步骤产物投影为 file_produced，artifactRef 为完整路径", () => {
    const t = projectCollabTimeline(
      state(
        snap({
          steps: [
            {
              step_id: "sys-requirements",
              name: "需求",
              agent: "小明",
              status: "passed",
              completed_at: "2026-12-13T10:02:00",
              output_path: "/proj/design/srs.md",
            },
          ],
        }),
      ),
    );
    expect(t.messages.map((m) => m.kind)).toEqual(["stage_end", "file_produced"]);
    expect(t.messages[1]).toMatchObject({
      actor: "小明",
      artifactRef: "/proj/design/srs.md",
      text: "小明 产出产物 srs.md",
      ts: "2026-12-13T10:02:00",
    });
  });

  it("run_done 作为最后一条消息，并汇总步数与产物数", () => {
    const t = projectCollabTimeline(
      state(
        snap({
          status: "completed",
          finished_at: "2026-12-13T10:10:00",
          steps: [
            {
              step_id: "sys-requirements",
              name: "需求",
              agent: "小明",
              status: "passed",
              output_path: "/proj/design/srs.md",
            },
          ],
        }),
      ),
    );
    const last = t.messages[t.messages.length - 1];
    expect(last).toMatchObject({
      actor: "system",
      role: "system",
      kind: "run_done",
      status: "completed",
      text: "流水线完成（共 1 步 · 1 个产物）",
      ts: "2026-12-13T10:10:00",
    });
  });

  it("id 唯一且为 runId:seq，seq 从 1 连续递增", () => {
    const t = projectCollabTimeline(
      state(
        snap({
          steps: [
            { step_id: "a", name: "A", agent: "小明", status: "passed" },
            { step_id: "b", name: "B", agent: "小克", status: "failed" },
          ],
        }),
      ),
    );
    expect(t.messages.map((m) => m.id)).toEqual(["r1:1", "r1:2"]);
    expect(t.messages.map((m) => m.seq)).toEqual([1, 2]);
    expect(new Set(t.messages.map((m) => m.id)).size).toBe(t.messages.length);
  });

  it("幂等：同一 state 重复投影结果完全一致（重连不重复、不丢消息）", () => {
    const s = state(
      snap({
        steps: [
          {
            step_id: "sys-requirements",
            name: "需求",
            agent: "小明",
            status: "passed",
            output_path: "/proj/design/srs.md",
          },
        ],
      }),
    );
    expect(projectCollabTimeline(s)).toEqual(projectCollabTimeline(s));
  });

  it("与看板一致：步骤消息数 / 产物消息数与 columns 汇总相等", () => {
    const s = state(
      snap({
        steps: [
          { step_id: "a", name: "A", agent: "小明", status: "passed", output_path: "/p/a.md" },
          { step_id: "b", name: "B", agent: "小克", status: "failed", output_path: "/p/b.md" },
          { step_id: "c", name: "C", agent: "小马", status: "running" },
        ],
      }),
    );
    const stepCount = s.columns.reduce((n, c) => n + c.steps.length, 0);
    const artifactCount = s.columns.reduce((n, c) => n + c.artifacts.length, 0);
    const t = projectCollabTimeline(s);
    expect(t.messages.filter((m) => m.kind === "stage_start" || m.kind === "stage_end")).toHaveLength(stepCount);
    expect(t.messages.filter((m) => m.kind === "file_produced")).toHaveLength(artifactCount);
  });
});
