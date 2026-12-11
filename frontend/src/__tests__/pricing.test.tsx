/**
 * Component tests for src/app/pricing/page.tsx
 * Ensures the pricing page renders every plan, comparison row, FAQ and CTA.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import PricingPage from "@/app/pricing/page";

describe("PricingPage", () => {
  it("renders the three plans and their prices", () => {
    render(<PricingPage />);
    expect(screen.getByRole("heading", { name: /定价/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "开源版" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "团队版" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "企业版" })).toBeInTheDocument();
    expect(screen.getByText("Elastic License 2.0")).toBeInTheDocument();
    expect(screen.getAllByText("联系销售").length).toBeGreaterThan(0);
  });

  it("renders the full comparison table", () => {
    render(<PricingPage />);
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByRole("rowheader", { name: /核心流水线/ })).toBeInTheDocument();
    expect(screen.getByRole("rowheader", { name: /私有化部署/ })).toBeInTheDocument();
    expect(screen.getByRole("rowheader", { name: /ASPICE 合规包/ })).toBeInTheDocument();
  });

  it("renders every FAQ entry", () => {
    render(<PricingPage />);
    expect(screen.getByText("开源版是否真的免费？")).toBeInTheDocument();
    expect(screen.getByText("14 天试用包含哪些功能？")).toBeInTheDocument();
    expect(screen.getByText("是否支持私有化部署？")).toBeInTheDocument();
    expect(screen.getByText("LLM 调用费用如何计算？")).toBeInTheDocument();
    expect(screen.getByText("可以用于商业闭源项目吗？")).toBeInTheDocument();
  });

  it("points signup and sales CTAs at the right destinations", () => {
    render(<PricingPage />);
    const registerLinks = screen.getAllByRole("link", { name: /免费/ }).filter(
      (a) => a.getAttribute("href") === "/register",
    );
    expect(registerLinks.length).toBeGreaterThan(0);
    const sales = screen.getAllByRole("link", { name: "联系销售" });
    expect(sales.every((a) => a.getAttribute("href") === "mailto:sales@yuleosh.com")).toBe(true);
  });

  it("toggles the mobile navigation", async () => {
    render(<PricingPage />);
    const toggle = screen.getByRole("button", { name: "打开菜单" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(toggle);
    expect(screen.getByRole("button", { name: "关闭菜单" })).toHaveAttribute("aria-expanded", "true");
  });
});

describe("PricingPage demo awareness", () => {
  // 首帧 isDemo 恒为 false：只有客户端 /api/auth/session 探测返回 demo 租户
  // 才切换。匿名（401）或非 demo 会话下渲染与无会话完全一致。
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
    jest.clearAllMocks();
  });

  it("shows the demo badge and disables paid upgrade CTAs for the demo tenant", async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ org_slug: "demo" }),
    }) as unknown as typeof fetch;

    render(<PricingPage />);

    expect(await screen.findByText(/DEMO · 不计费/)).toBeInTheDocument();
    // 团队版 + 企业版两个付费 CTA 变为禁用按钮
    expect(screen.getAllByRole("button", { name: "演示租户不可升级" })).toHaveLength(2);
    // 付费 CTA 不再是 mailto 链接
    expect(screen.queryAllByRole("link", { name: "联系销售" })).toHaveLength(0);
  });

  it("keeps upgrade CTAs as links for a non-demo session", async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ org_slug: "acme" }),
    }) as unknown as typeof fetch;

    render(<PricingPage />);

    await waitFor(() =>
      expect(screen.queryByText(/DEMO · 不计费/)).not.toBeInTheDocument()
    );
    expect(screen.getAllByRole("link", { name: "联系销售" }).length).toBeGreaterThan(0);
  });

  it("stays non-demo when the session probe 401s (anonymous visitor)", async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: false, status: 401 }) as unknown as typeof fetch;

    render(<PricingPage />);

    await waitFor(() => expect(global.fetch).toHaveBeenCalled());
    expect(screen.queryByText(/DEMO · 不计费/)).not.toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "联系销售" }).length).toBeGreaterThan(0);
  });
});
