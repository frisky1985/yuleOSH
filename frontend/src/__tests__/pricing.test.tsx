/**
 * Component tests for src/app/pricing/page.tsx
 * Ensures the pricing page renders every plan, comparison row, FAQ and CTA.
 */
import { render, screen } from "@testing-library/react";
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
