import { TextDecoder as NodeTextDecoder } from "util";
import {
  ASPICE_PROCESSES,
  buildAspiceView,
  decodeBase64Text,
  impactExclusionsFrom,
  isRevisionConflict,
  normalizeExceptionQueue,
  normalizeNotifications,
  parseArgvInput,
  testStatusLabel,
} from "@/lib/evidence-workbench";

beforeAll(() => {
  Object.defineProperty(global, "TextDecoder", { value: NodeTextDecoder, configurable: true });
});

describe("evidence-workbench 纯函数", () => {
  it("按服务端十类异常优先级归组，并保留无对象 ID 的全局完整性异常", () => {
    const groups = normalizeExceptionQueue({
      queue: [
        { category: "REVIEW_PENDING", object_id: "wp-review", message: "等待人工评审" },
        { category: "TEST_FAILED", object_id: "wp-test", message: "测试失败" },
        { category: "CHECK_FAILED", object_id: "wp-check", message: "校验失败" },
        { category: "EVIDENCE_INTEGRITY", message: "哈希链损坏" },
      ],
    });
    const nonEmpty = groups.filter((group) => group.items.length > 0);

    expect(nonEmpty.map((group) => group.key)).toEqual([
      "EVIDENCE_INTEGRITY",
      "TEST_FAILED",
      "CHECK_FAILED",
      "REVIEW_PENDING",
    ]);
    expect(nonEmpty[0].items[0].message).toBe("哈希链损坏");
    expect(groups.map((group) => group.key)).toEqual([
      "EVIDENCE_INTEGRITY", "STALE", "TEST_FAILED", "CHECK_FAILED",
      "REJECTED", "TRACE_DRIFT", "MISSING_TRACE", "REVIEW_PENDING",
      "AI_UNREVIEWED", "BP_UNMAPPED",
    ]);
  });

  it("通知只保留对象入口，影响排除保留理由与新修订失效状态", () => {
    const notifications = normalizeNotifications({
      notifications: [{
        id: "n1", object_id: "wp-1", message: "请人工复核", event_type: "stale",
        action: { type: "open_object", object_id: "wp-1" },
      }],
    });
    expect(notifications).toEqual([{
      id: "n1", objectId: "wp-1", message: "请人工复核", eventType: "stale", createdAt: "",
    }]);
    expect(notifications[0]).not.toHaveProperty("action");

    expect(impactExclusionsFrom({ excluded: [
      { target_id: "wp-old", reason: "历史排除", actor_id: "reviewer-1", active: false },
      { target_id: "wp-new", reason: "当前排除", actor_id: "reviewer-1", active: true },
    ] })).toEqual([
      { targetId: "wp-old", reason: "历史排除", actorId: "reviewer-1", active: false, recordedAt: "" },
      { targetId: "wp-new", reason: "当前排除", actorId: "reviewer-1", active: true, recordedAt: "" },
    ]);
  });

  it("argv 同时支持 JSON 字符串数组和每行一个参数，并拒绝非字符串数组", () => {
    expect(parseArgvInput('["pytest","-q","tests/test demo.py"]')).toEqual([
      "pytest",
      "-q",
      "tests/test demo.py",
    ]);
    expect(parseArgvInput("pytest\n-q\n\ntests/test demo.py\n")).toEqual([
      "pytest",
      "-q",
      "tests/test demo.py",
    ]);
    expect(() => parseArgvInput('["pytest", 2]')).toThrow("字符串");
  });

  it("原始日志通过 base64 字节和 TextDecoder 解码，保留中文与空字符", () => {
    const source = "第一行 ✅\nNUL:\u0000:end";
    const data = Buffer.from(source, "utf8").toString("base64");

    expect(decodeBase64Text({ encoding: "base64", data, sha256: "abc", size: 20 })).toBe(source);
    expect(() => decodeBase64Text({ encoding: "utf8", data, sha256: "abc", size: 20 })).toThrow(
      "base64",
    );
  });

  it("SKIPPED 与 NOT_RUN 保持真实状态，不会映射成 PASS", () => {
    expect(testStatusLabel("SKIPPED")).toBe("SKIPPED");
    expect(testStatusLabel("NOT_RUN")).toBe("NOT_RUN");
    expect(testStatusLabel("SKIPPED")).not.toBe("PASS");
    expect(testStatusLabel("PASSED")).toBe("PASS");
  });

  it("ASPICE 始终覆盖 SWE1-6/SUP8-10/MAN.3，缺项形成 gap，且 certification 永远为 false", () => {
    const view = buildAspiceView({
      certification: true,
      coverage: [{
        process: "SWE.1", coverage_pct: 33, evidence_count: 1,
        bps: [
          { id: "SWE.1.BP1", title: "识别需求", evidence_count: 1, latest_review_status: "APPROVED" },
          { id: "SWE.1.BP2", title: "分析需求", evidence_count: 0, missing: true, gap: "无证据" },
        ],
      }],
      gaps: [{ process: "SUP.8", message: "缺少基线", object_id: "wp-8" }],
    });

    expect(view.rows.map((row) => row.process)).toEqual(ASPICE_PROCESSES);
    expect(view.rows).toHaveLength(10);
    expect(view.rows.find((row) => row.process === "SWE.2")?.missing).toBe(true);
    const swe1 = view.rows.find((row) => row.process === "SWE.1");
    expect(swe1?.bpCount).toBe(2);
    expect(swe1?.bpCovered).toBe(1);
    // REQ-WP-138：无证据 BP 保留并标记 missing，而不是被隐藏。
    expect(swe1?.bps[1]).toMatchObject({ id: "SWE.1.BP2", missing: true, evidenceCount: 0 });
    expect(view.gaps[0]).toMatchObject({ process: "SUP.8", objectId: "wp-8" });
    expect(view.certification).toBe(false);
  });

  it("ASPICE 缺失覆盖率保留 null 语义，真实零值仍保持为零", () => {
    const view = buildAspiceView({
      scope: ["SWE.1", "SWE.2"],
      processes: {
        "SWE.1": { coverage_pct: null },
        "SWE.2": { coverage_pct: 0 },
      },
    });
    expect(view.rows[0].coveragePct).toBeNull();
    expect(view.rows[1].coveragePct).toBe(0);
  });

  it("识别修订冲突并给出可刷新语义", () => {
    expect(isRevisionConflict(new Error("409 expected_revision mismatch"))).toBe(true);
    expect(isRevisionConflict(new Error("revision conflict, reload required"))).toBe(true);
    expect(isRevisionConflict(new Error("network unavailable"))).toBe(false);
  });
});
