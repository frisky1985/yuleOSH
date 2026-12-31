/**
 * 「门禁通过率」卡片 —— 页面级集成测试（dashboard/page.tsx → GatePassRateCard）。
 *
 * 代码审查指出的缺口：组件单测已覆盖四态，但没有任何用例验证页面是否把
 * `sweData?.gates` / `sweError` / `sweLoading` 正确传给卡片。本文件直接渲染
 * 真实的 DashboardPage，只 mock 网络层（global.fetch）与 layout 外壳，覆盖：
 *  1. swe-status 返回 500 → 卡片出现错误态（不得显示 0% / 100%）；
 *  2. 点击重试 → 触发第二次 swe-status 请求（期间 loading，成功后错误态清除）；
 *  3. swe-status 响应不带 gates → 卡片空态，页面不崩溃。
 *
 * fetch 桩沿用 `__tests__/api.test.ts` / `__tests__/demo.test.tsx` 的既有做法
 * （本地 jsonResponse + 路由分发），不新增依赖。
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import DashboardPage from "@/app/dashboard/page";

// layout 只负责提供 activeTab；页面主体（含门禁卡）保持真实实现。
jest.mock("@/app/dashboard/layout", () => ({
  useDashboardShell: () => ({ activeTab: "overview", setActiveTab: jest.fn() }),
}));

// PortfolioCompliance（同屏的「组合合规」表）会自行对每个项目并发请求
// swe-status，与本卡片的传参无关；置空以免抢占 fetch 桩的响应队列。
jest.mock("@/components/dashboard/portfolio-compliance", () => ({
  PortfolioCompliance: () => null,
}));

// ── fetch 桩 ────────────────────────────────────────────────────────────────

function jsonResponse(status: number, body: unknown) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => "application/json" },
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body)),
  };
}

const PROJECT = {
  id: "p1",
  name: "QA 演示项目",
  slug: "qa-demo",
  description: "",
  last_updated: "2026-12-31T00:00:00",
  swe_completed_count: 0,
  swe_total: 6,
};

/** swe-status 的既有字段基线（不含 gates，用于「无 gates 响应」场景） */
const SWE_BASE = {
  swe: {},
  overall_pct: 0,
  completed_count: 0,
  total_count: 6,
  note: null,
};

/** 构造 25 门 G0–G24 快照，G4 为 advisory（与后端 GATES 定义一致） */
function buildGates(overrides: Record<string, string> = {}) {
  return Array.from({ length: 25 }, (_, i) => {
    const gate = `G${i}`;
    return {
      gate,
      name: `门禁 ${gate}`,
      status: overrides[gate] ?? "passed",
      advisory: gate === "G4",
    };
  });
}

type SweResponder = () => unknown;

/** 按 URL 分发 fetch；swe-status 按调用顺序消费 sweResponses（可返回 pending Promise） */
function installFetch(sweResponses: SweResponder[]) {
  const queue = [...sweResponses];
  const fetchMock = jest.fn().mockImplementation((input: RequestInfo | URL) => {
    const url = String(input);

    if (url.includes("/api/auth/session")) {
      return Promise.resolve(
        jsonResponse(200, {
          user_id: 1,
          org_id: 1,
          email: "qa@yuleosh.com",
          role: "admin",
          org_name: "QA",
          org_slug: "qa",
          projects: [],
        }),
      );
    }
    if (url.includes("/api/v1/dashboard/projects")) {
      return Promise.resolve(
        jsonResponse(200, { ok: true, data: { projects: [PROJECT], count: 1, note: null } }),
      );
    }
    if (url.includes("/api/v1/dashboard/swe-status")) {
      const next = queue.shift();
      return Promise.resolve(next ? next() : jsonResponse(200, { ok: true, data: SWE_BASE }));
    }
    if (url.includes("/api/v1/dashboard/coverage")) {
      return Promise.resolve(
        jsonResponse(200, {
          ok: true,
          data: {
            line_pct: 0,
            branch_pct: 0,
            function_pct: 0,
            trend: [],
            modules: [],
            note: null,
          },
        }),
      );
    }
    if (url.includes("/api/v1/dashboard-v2/overview")) {
      return Promise.resolve(
        jsonResponse(200, {
          ok: true,
          data: {
            compliance_score: 0,
            dimensions: [],
            coverage: 0,
            test_pass_rate: 0,
            misra_violations: 0,
            active_pipelines: 0,
            projects_count: 1,
            devices_summary: {},
            generated_at: "2026-12-31T00:00:00",
            note: "QA：无真实五维数据",
          },
        }),
      );
    }
    if (url.includes("/api/v1/tests/layers")) {
      return Promise.resolve(jsonResponse(200, { ok: true, data: { layers: [] } }));
    }
    if (url.includes("/api/v1/dashboard/llm-health")) {
      return Promise.resolve(jsonResponse(200, { ok: true, data: { summary: "", providers: [] } }));
    }

    return Promise.resolve(jsonResponse(200, { ok: true, data: {} }));
  });

  global.fetch = fetchMock as unknown as typeof fetch;
  return fetchMock;
}

const sweCalls = (mock: jest.Mock) =>
  mock.mock.calls.filter(([url]) => String(url).includes("/api/v1/dashboard/swe-status"));

const realFetch = global.fetch;

afterEach(() => {
  global.fetch = realFetch;
  jest.restoreAllMocks();
});

// ── 用例 ────────────────────────────────────────────────────────────────────

describe("DashboardPage × 门禁通过率卡片（页面级集成）", () => {
  it("swe-status 返回 500 → 卡片出现错误态，不渲染 0% / 100%", async () => {
    const fetchMock = installFetch([
      () => jsonResponse(500, { ok: false, error: "HTTP 500: 后端内部错误" }),
    ]);

    render(<DashboardPage />);

    const errorCard = await screen.findByTestId("gate-pass-rate-error");
    expect(errorCard).toHaveTextContent("门禁数据加载失败");
    expect(errorCard).toHaveTextContent("HTTP 500: 后端内部错误");
    expect(screen.getByTestId("gate-pass-rate-retry")).toBeInTheDocument();

    // 错误态优先于数值/空态，不能把失败误报成 0% 或 100%
    expect(screen.queryByTestId("gate-pass-rate-value")).not.toBeInTheDocument();
    expect(screen.queryByTestId("gate-pass-rate-empty")).not.toBeInTheDocument();
    expect(sweCalls(fetchMock)).toHaveLength(1);
  });

  it("点击重试 → 触发第二次 swe-status 请求（期间 loading），成功后错误态清除并渲染 gates", async () => {
    let resolveRetry!: (value: unknown) => void;
    const pending = new Promise<unknown>((resolve) => {
      resolveRetry = resolve;
    });

    const fetchMock = installFetch([
      () => jsonResponse(500, { ok: false, error: "HTTP 500" }),
      () => pending,
    ]);

    render(<DashboardPage />);
    await screen.findByTestId("gate-pass-rate-error");
    expect(sweCalls(fetchMock)).toHaveLength(1);

    fireEvent.click(screen.getByTestId("gate-pass-rate-retry"));

    // 第二次请求已发出但未返回：页面必须把 loading 透传给卡片
    await waitFor(() => expect(sweCalls(fetchMock)).toHaveLength(2));
    expect(screen.getByTestId("gate-pass-rate-loading")).toHaveTextContent("加载门禁数据");
    expect(screen.queryByTestId("gate-pass-rate-error")).not.toBeInTheDocument();

    resolveRetry(
      jsonResponse(200, {
        ok: true,
        data: { ...SWE_BASE, gates: buildGates({ G9: "failed", G10: "not-run" }) },
      }),
    );

    await waitFor(() =>
      expect(screen.getByTestId("gate-pass-rate-value")).toHaveTextContent("91.7%"),
    );
    expect(screen.queryByTestId("gate-pass-rate-error")).not.toBeInTheDocument();
    expect(screen.getByTestId("gate-pass-rate-detail")).toHaveTextContent("通过 22 / 24");
    expect(screen.getByTestId("gate-pass-rate-scope")).toHaveTextContent("硬门禁 24 门");
  });

  it("swe-status 返回不带 gates 的响应 → 卡片空态，页面不崩溃", async () => {
    const fetchMock = installFetch([
      () =>
        jsonResponse(200, {
          ok: true,
          data: { ...SWE_BASE, overall_pct: 50, note: "QA：本次响应不含 gates 字段" },
        }),
    ]);

    render(<DashboardPage />);

    // note 横幅出现 = 响应已落地，排除「首帧尚未加载完」的伪空态
    expect(await screen.findByText("QA：本次响应不含 gates 字段")).toBeInTheDocument();
    await waitFor(() => expect(sweCalls(fetchMock)).toHaveLength(1));

    const empty = await screen.findByTestId("gate-pass-rate-empty");
    expect(empty).toHaveTextContent("暂无门禁证据");
    expect(empty).toHaveTextContent("—");
    expect(screen.queryByTestId("gate-pass-rate-value")).not.toBeInTheDocument();
    expect(screen.queryByTestId("gate-pass-rate-error")).not.toBeInTheDocument();

    // 页面其余部分仍正常渲染（没有因 gates 缺失抛错白屏）
    expect(screen.getAllByText("门禁通过率").length).toBeGreaterThan(0);
    expect(screen.getByText("合规总览（五维加权）")).toBeInTheDocument();
  });
});
