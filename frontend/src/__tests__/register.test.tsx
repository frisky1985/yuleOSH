/**
 * Component tests for src/app/register/page.tsx
 * 覆盖注册表单的密码策略、组织 slug 生成和「邮箱已注册」分支。
 */
import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { api } from "@/lib/api";

jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  api: {
    auth: {
      signin: jest.fn(),
      createOrg: jest.fn(),
    },
  },
}));

// 固定同一个 router 实例，便于断言跳转
jest.mock("next/navigation", () => {
  const router = { push: jest.fn(), replace: jest.fn() };
  return { useRouter: () => router, __router: router };
});

jest.mock("lucide-react", () => {
  const MockIcon = ({ className }: { className?: string }) =>
    React.createElement("svg", { "data-testid": "mock-icon", className });
  return {
    Mail: MockIcon,
    ArrowRight: MockIcon,
    Lock: MockIcon,
    Loader2: MockIcon,
    Eye: MockIcon,
    EyeOff: MockIcon,
    User: MockIcon,
    Building2: MockIcon,
    Sparkles: MockIcon,
  };
});

import RegisterPage from "@/app/register/page";

const mockedSignin = api.auth.signin as jest.Mock;
const mockedCreateOrg = api.auth.createOrg as jest.Mock;
const router = (jest.requireMock("next/navigation") as { __router: { push: jest.Mock } })
  .__router;

function fillForm(password: string) {
  fireEvent.change(screen.getByPlaceholderText("你的姓名"), { target: { value: "张三" } });
  fireEvent.change(screen.getByPlaceholderText("you@example.com"), {
    target: { value: "zhangsan@example.com" },
  });
  fireEvent.change(screen.getByPlaceholderText("≥8位，含大小写字母和数字"), {
    target: { value: password },
  });
}

beforeEach(() => {
  jest.clearAllMocks();
});

describe("RegisterPage password policy", () => {
  it("blocks passwords without uppercase/digit before calling the backend", async () => {
    render(React.createElement(RegisterPage));
    fillForm("password123");
    fireEvent.click(screen.getByRole("button", { name: /免费开始试用/ }));

    expect(await screen.findByText("密码需包含至少 1 个大写字母")).toBeInTheDocument();
    expect(mockedSignin).not.toHaveBeenCalled();
    expect(mockedCreateOrg).not.toHaveBeenCalled();
  });
});

describe("RegisterPage org slug", () => {
  it("generates a valid unique slug for a Chinese-only name", async () => {
    mockedSignin.mockResolvedValue({ needs_org: true, token: "org-setup" });
    mockedCreateOrg.mockResolvedValue({ token: "access" });

    render(React.createElement(RegisterPage));
    fillForm("Password123");
    fireEvent.click(screen.getByRole("button", { name: /免费开始试用/ }));

    await waitFor(() => expect(mockedCreateOrg).toHaveBeenCalledTimes(1));
    const slug = mockedCreateOrg.mock.calls[0][0].org_slug as string;
    // 中文姓名不会退化成固定的 "org"，而是回退到邮箱前缀 + 随机后缀
    expect(slug).toMatch(/^[a-z0-9]+(-[a-z0-9]+)*$/);
    expect(slug).not.toBe("org");
  });
});

describe("RegisterPage existing account", () => {
  it("redirects to the dashboard instead of creating another org", async () => {
    mockedSignin.mockResolvedValue({ token: "access" });

    render(React.createElement(RegisterPage));
    fillForm("Password123");
    fireEvent.click(screen.getByRole("button", { name: /免费开始试用/ }));

    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/dashboard"));
    expect(mockedCreateOrg).not.toHaveBeenCalled();
  });
});
