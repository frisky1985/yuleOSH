import { TextDecoder as NodeTextDecoder } from "util";
import {
  ASPICE_PROCESSES,
  buildAspiceView,
  decodeBase64Text,
  isRevisionConflict,
  normalizeExceptionQueue,
  parseArgvInput,
  testStatusLabel,
} from "@/lib/evidence-workbench";

beforeAll(() => {
  Object.defineProperty(global, "TextDecoder", { value: NodeTextDecoder, configurable: true });
});

describe("evidence-workbench 纯函数", () => {
  it("按服务端八类异常优先级归组，并保留无对象 ID 的全局完整性异常", () => {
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

  it("ASPICE 始终覆盖 SWE1-6/SUP8-10，缺项形成 gap，且 certification 永远为 false", () => {
    const view = buildAspiceView({
      certification: true,
      coverage: [{ process: "SWE.1", coverage_pct: 100, evidence_count: 3 }],
      gaps: [{ process: "SUP.8", message: "缺少基线", object_id: "wp-8" }],
    });

    expect(view.rows.map((row) => row.process)).toEqual(ASPICE_PROCESSES);
    expect(view.rows).toHaveLength(9);
    expect(view.rows.find((row) => row.process === "SWE.2")?.missing).toBe(true);
    expect(view.gaps[0]).toMatchObject({ process: "SUP.8", objectId: "wp-8" });
    expect(view.certification).toBe(false);
  });

  it("识别修订冲突并给出可刷新语义", () => {
    expect(isRevisionConflict(new Error("409 expected_revision mismatch"))).toBe(true);
    expect(isRevisionConflict(new Error("revision conflict, reload required"))).toBe(true);
    expect(isRevisionConflict(new Error("network unavailable"))).toBe(false);
  });
});
