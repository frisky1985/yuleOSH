/**
 * buildCaseRows 单元测试：逐用例行构建与状态继承语义。
 */
import { buildCaseRows, parseLayerParam } from "@/lib/test-cases";

describe("parseLayerParam", () => {
  it("接受合法层级参数", () => {
    expect(parseLayerParam("unit")).toBe("unit");
    expect(parseLayerParam("integration")).toBe("integration");
    expect(parseLayerParam("qualification")).toBe("qualification");
  });

  it("缺失或非法参数返回 null（保持默认 tab）", () => {
    expect(parseLayerParam(null)).toBeNull();
    expect(parseLayerParam("")).toBeNull();
    expect(parseLayerParam("hil")).toBeNull();
    expect(parseLayerParam("bogus")).toBeNull();
  });
});

describe("buildCaseRows", () => {
  it("优先使用 case_details 的结构化字段", () => {
    const rows = buildCaseRows([
      {
        run_id: "run1",
        layer: "unit",
        status: "failed",
        cases: ["tc_a"],
        case_details: [
          {
            name: "tc_a",
            status: "passed",
            duration: 0.12,
            message: "ok",
            source: "test_a.c",
            covered: true,
          },
        ],
      },
    ]);

    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({
      name: "tc_a",
      status: "passed",
      inherited: false,
      duration: 0.12,
      message: "ok",
      source: "test_a.c",
      covered: true,
      runId: "run1",
      runStatus: "failed",
      layer: "unit",
    });
  });

  it("缺少 case_details 时回退到用例名并继承 run 状态", () => {
    const rows = buildCaseRows([
      { run_id: "r2", layer: "integration", status: "passed", cases: ["scn_a", "scn_b"] },
    ]);

    expect(rows.map((r) => r.name)).toEqual(["scn_a", "scn_b"]);
    expect(rows.every((r) => r.inherited)).toBe(true);
    expect(rows.every((r) => r.status === "passed")).toBe(true);
  });

  it("跨 run 生成唯一 key 且保留各自 run 状态", () => {
    const rows = buildCaseRows([
      { run_id: "a", layer: "unit", status: "failed", cases: ["tc"] },
      { run_id: "b", layer: "unit", status: "passed", cases: ["tc"] },
    ]);

    expect(rows).toHaveLength(2);
    expect(rows[0].key).not.toBe(rows[1].key);
    expect(rows.map((r) => r.runStatus)).toEqual(["failed", "passed"]);
  });

  it("空输入返回空数组", () => {
    expect(buildCaseRows([])).toEqual([]);
  });
});
