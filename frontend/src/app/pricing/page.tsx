"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

type Plan = {
  id: string;
  name: string;
  price: string;
  note: string;
  summary: string;
  features: string[];
  cta: { label: string; href: string };
  accent: string;
  badge?: string;
  highlight?: boolean;
};

const PLANS: Plan[] = [
  {
    id: "oss",
    name: "开源版",
    price: "免费",
    note: "Elastic License 2.0",
    summary: "个人与团队自托管，永久免费。",
    features: [
      "核心流水线 · 104 步 Agent 编排",
      "AI Code Review 基础",
      "ESP32 / STM32 + QEMU 仿真",
      "ASPICE 合规报告（基础）",
      "社区支持",
    ],
    cta: { label: "免费开始", href: "/register" },
    accent: "#10b981",
  },
  {
    id: "team",
    name: "团队版",
    price: "联系销售",
    note: "3–10 人团队",
    summary: "面向小团队的完整交付能力。",
    features: [
      "包含开源版全部能力",
      "SDD → DDD → TDD 全管线",
      "ASPICE 合规包（基础）",
      "团队协作与角色权限",
      "工作日支持",
    ],
    cta: { label: "联系销售", href: "mailto:sales@yuleosh.com" },
    accent: "#1677ff",
  },
  {
    id: "enterprise",
    name: "企业版",
    price: "定制",
    note: "私有化部署",
    summary: "面向规模化团队的合规与交付。",
    features: [
      "包含团队版全部能力",
      "私有化部署（K8s Helm）",
      "ASPICE 现场检查 CL1–CL3",
      "SLA 99.95% + 专属 CSM",
      "自定义合规规则与审计留痕",
    ],
    cta: { label: "联系销售", href: "mailto:sales@yuleosh.com" },
    accent: "#722ed1",
    badge: "企业定制",
    highlight: true,
  },
];

const COMPARISON: Array<{
  label: string;
  values: [string, string, string];
}> = [
  { label: "核心流水线（104 步 Agent 编排）", values: ["✓", "✓", "✓"] },
  { label: "AI Code Review", values: ["基础", "完整", "完整 + 自定义规则"] },
  { label: "ESP32 / STM32 + QEMU 仿真", values: ["✓", "✓", "✓"] },
  { label: "SDD → DDD → TDD 全管线", values: ["—", "✓", "✓"] },
  { label: "ASPICE 合规包", values: ["基础", "基础", "完整（CL1–CL3）"] },
  { label: "团队协作与角色权限", values: ["—", "✓", "✓"] },
  { label: "私有化部署（K8s Helm）", values: ["—", "—", "✓"] },
  { label: "SLA 与支持", values: ["社区", "工作日", "99.95% + 专属 CSM"] },
  { label: "数据驻留", values: ["自托管", "自托管", "专属部署"] },
];

const FAQ: Array<{ q: string; a: string }> = [
  {
    q: "开源版是否真的免费？",
    a: "是。开源版基于 Elastic License 2.0 发布，可自行部署并永久免费使用；社区版不收取任何 License 费用。",
  },
  {
    q: "14 天试用包含哪些功能？",
    a: "注册即获得全部 Pro 功能 14 天访问权限，无需信用卡，到期后可继续使用开源版或联系销售升级。",
  },
  {
    q: "是否支持私有化部署？",
    a: "支持。企业版提供基于 Kubernetes / Helm 的私有化部署方案，代码与数据不出你的环境。",
  },
  {
    q: "LLM 调用费用如何计算？",
    a: "平台本身按方案收费，模型调用可使用你自己的 API Key，或接入企业内自托管模型，费用由你自行控制。",
  },
  {
    q: "可以用于商业闭源项目吗？",
    a: "可以用于内部商业项目。Elastic License 2.0 限制的是将本软件作为托管服务对外提供，具体条款以仓库中的 LICENSE 为准。",
  },
];

function Check({ color }: { color: string }) {
  return (
    <svg className="w-3.5 h-3.5 mt-0.5 shrink-0" style={{ color }} fill="none" stroke="currentColor" viewBox="0 0 24 24">
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M5 13l4 4L19 7" />
    </svg>
  );
}

export default function PricingPage() {
  const [mobileOpen, setMobileOpen] = useState(false);
  // demo 租户感知：演示租户不可升级（后端 upgrade 已 403）。仅客户端探测，
  // 匿名 / 失败一律保持 isDemo=false，默认渲染与无会话时完全一致。
  const [isDemo, setIsDemo] = useState(false);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        // 用原生 fetch 而非 api.request：后者对 401 会跳 /login，
        // 公开定价页不能把匿名访客踢走；401 / 网络错误 → 忽略。
        const res = await fetch("/api/auth/session", {
          method: "GET",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
        });
        if (!res.ok) return;
        const data = await res.json();
        if (alive && data?.org_slug === "demo") setIsDemo(true);
      } catch {
        /* 未登录 / 网络异常 → 保持非 demo */
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  return (
    <div className="relative min-h-screen bg-[#0a0e17] text-[#e2e8f0] overflow-x-hidden">
      {/* Nav */}
      <nav className="fixed top-0 left-0 right-0 z-50 border-b border-[#1e293b]/60 nav-blur" style={{ background: "rgba(10,14,23,.85)" }}>
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
          <div className="flex items-center justify-between h-16">
            <Link href="/" className="flex items-center gap-2.5 group">
              <span className="text-2xl font-black tracking-tight">
                <span className="text-[#10b981]">yule</span><span className="text-[#1677ff]">OSH</span>
              </span>
            </Link>
            <div className="hidden md:flex items-center gap-8">
              <Link href="/#features" className="text-sm text-[#94a3b8] hover:text-[#e2e8f0] transition-colors">功能</Link>
              <Link href="/#how-it-works" className="text-sm text-[#94a3b8] hover:text-[#e2e8f0] transition-colors">工作流</Link>
              <Link href="/pricing" className="text-sm text-white font-medium transition-colors">定价</Link>
              <Link href="/login" className="text-sm text-[#94a3b8] hover:text-[#e2e8f0] transition-colors">登录</Link>
              <Link href="/register"
                className="text-sm inline-flex items-center gap-1.5 px-5 py-2.5 rounded-lg font-semibold min-h-[48px] bg-gradient-to-r from-[#10b981] to-[#059669] text-white shadow-lg shadow-[#10b981]/20 hover:from-[#10b981]/90 hover:to-[#059669]/90 transition-all"
              >
                免费试用
              </Link>
              <Link href="/demo"
                className="text-sm inline-flex items-center gap-1.5 px-4 py-2 rounded-lg font-semibold border border-[#1e293b] text-[#94a3b8] hover:border-[#10b981]/40 hover:text-white transition-all"
              >
                🎮 Try Demo
              </Link>
            </div>
            <div className="md:hidden">
              <button
                onClick={() => setMobileOpen(!mobileOpen)}
                aria-label={mobileOpen ? "关闭菜单" : "打开菜单"}
                aria-expanded={mobileOpen}
                className="p-2 rounded-lg border border-[#1e293b] text-[#94a3b8] hover:text-white transition-all"
              >
                <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  {mobileOpen
                    ? <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M6 18L18 6M6 6l12 12" />
                    : <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M4 6h16M4 12h16M4 18h16" />}
                </svg>
              </button>
            </div>
          </div>
        </div>
        {mobileOpen && (
          <div className="md:hidden border-t border-[#1e293b] bg-[#0a0e17]/95 nav-blur">
            <div className="px-4 py-4 space-y-3">
              <Link href="/#features" onClick={() => setMobileOpen(false)} className="block text-sm text-[#94a3b8] hover:text-white transition-colors">功能</Link>
              <Link href="/#how-it-works" onClick={() => setMobileOpen(false)} className="block text-sm text-[#94a3b8] hover:text-white transition-colors">工作流</Link>
              <Link href="/pricing" onClick={() => setMobileOpen(false)} className="block text-sm text-white font-medium">定价</Link>
              <Link href="/login" onClick={() => setMobileOpen(false)} className="block text-sm text-[#94a3b8] hover:text-white transition-colors">登录</Link>
              <Link href="/register" onClick={() => setMobileOpen(false)}
                className="block text-sm px-4 py-3 rounded-lg font-semibold bg-gradient-to-r from-[#10b981] to-[#059669] text-white text-center"
              >
                免费试用
              </Link>
            </div>
          </div>
        )}
      </nav>

      <main className="pt-16">
        {isDemo && (
          <div className="bg-[#722ed1]/10 border-b border-[#722ed1]/30">
            <div className="max-w-4xl mx-auto px-4 py-2 text-center text-xs text-[#c4b5fd]">
              DEMO · 不计费 —— 演示租户仅供体验，不可升级套餐
            </div>
          </div>
        )}
        {/* Hero */}
        <section className="relative bg-grid py-20 sm:py-24 overflow-hidden">
          <div className="absolute top-1/3 left-1/4 w-96 h-96 bg-[#722ed1]/5 rounded-full blur-[120px]"></div>
          <div className="absolute bottom-0 right-1/4 w-80 h-80 bg-[#10b981]/5 rounded-full blur-[120px]"></div>
          <div className="relative max-w-4xl mx-auto px-4 text-center">
            <div className="inline-flex items-center gap-2 px-4 py-1.5 rounded-full border border-[#10b981]/30 bg-[#10b981]/5 text-[#10b981] text-xs font-medium mb-6">
              <span className="w-2 h-2 rounded-full bg-[#10b981]"></span>
              开源免费 · 无隐藏费用 · 无需 NDA
            </div>
            <h1 className="text-4xl sm:text-5xl font-black tracking-tight leading-[1.15] mb-5">
              简单透明的<span className="gradient-text">定价</span>
            </h1>
            <p className="text-lg text-[#94a3b8] max-w-2xl mx-auto leading-relaxed">
              开源版永久免费；团队版与企业版按团队规模与部署方式定制。
              注册即享 <strong className="text-[#e2e8f0]">14 天 Pro 全功能试用</strong>，无需信用卡。
            </p>
          </div>
        </section>

        {/* Plans */}
        <section className="pb-20 bg-[#0a0e17]">
          <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8">
            <div className="grid md:grid-cols-3 gap-5">
              {PLANS.map((plan) => (
                <div
                  key={plan.id}
                  className={`relative rounded-2xl p-6 flex flex-col bg-[#111827] ${
                    plan.highlight ? "border-2" : "border"
                  }`}
                  style={{ borderColor: plan.highlight ? `${plan.accent}66` : "#1e293b" }}
                >
                  {plan.badge && (
                    <div className="absolute -top-3 left-1/2 -translate-x-1/2 px-3 py-0.5 rounded-full bg-gradient-to-r from-[#722ed1] to-[#1677ff] text-white text-[10px] font-bold shadow-lg whitespace-nowrap">
                      {plan.badge}
                    </div>
                  )}
                  <h2 className="text-lg font-bold text-[#e2e8f0]">{plan.name}</h2>
                  <p className="mt-1 text-xs text-[#64748b]">{plan.summary}</p>
                  <div className="mt-4 mb-5">
                    <span className="text-3xl font-black text-[#e2e8f0]">{plan.price}</span>
                    <span className="text-xs text-[#64748b] ml-1">{plan.note}</span>
                  </div>
                  <ul className="space-y-2.5 text-xs text-[#94a3b8] flex-1">
                    {plan.features.map((feature) => (
                      <li key={feature} className="flex items-start gap-2">
                        <Check color={plan.accent} />
                        {feature}
                      </li>
                    ))}
                  </ul>
                  {isDemo && plan.id !== "oss" ? (
                    <button
                      type="button"
                      disabled
                      title="演示租户不可升级，请注册正式账号后联系销售"
                      className="mt-5 block w-full text-center py-2.5 rounded-lg text-xs font-semibold cursor-not-allowed opacity-60"
                      style={{
                        border: `1px solid ${plan.accent}55`,
                        background: `${plan.accent}12`,
                        color: plan.accent,
                      }}
                    >
                      演示租户不可升级
                    </button>
                  ) : (
                    <Link
                      href={plan.cta.href}
                      className="mt-5 block w-full text-center py-2.5 rounded-lg text-xs font-semibold transition-all"
                      style={{
                        border: `1px solid ${plan.accent}55`,
                        background: `${plan.accent}12`,
                        color: plan.accent,
                      }}
                    >
                      {plan.cta.label}
                    </Link>
                  )}
                </div>
              ))}
            </div>
            <p className="mt-6 text-center text-xs text-[#64748b]">
              价格与额度可按团队规模调整；企业采购无需 License 谈判，可直接对接销售。
            </p>
          </div>
        </section>

        {/* Comparison */}
        <section className="py-20 bg-[#0d111f] border-y border-[#1e293b]">
          <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8">
            <h2 className="text-3xl sm:text-4xl font-black text-[#e2e8f0] text-center mb-3">
              方案<span className="gradient-text">对比</span>
            </h2>
            <p className="text-[#94a3b8] text-center mb-10 max-w-xl mx-auto">
              从个人自托管到企业私有化交付，能力逐级增强。
            </p>
            <div className="overflow-x-auto rounded-2xl border border-[#1e293b]">
              <table className="w-full min-w-[720px] text-left text-sm">
                <thead className="bg-[#111827] text-[#94a3b8]">
                  <tr>
                    <th scope="col" className="px-4 py-3 font-medium">能力</th>
                    <th scope="col" className="px-4 py-3 font-medium">开源版</th>
                    <th scope="col" className="px-4 py-3 font-medium">团队版</th>
                    <th scope="col" className="px-4 py-3 font-medium">企业版</th>
                  </tr>
                </thead>
                <tbody>
                  {COMPARISON.map((row, i) => (
                    <tr key={row.label} className={i % 2 === 0 ? "bg-[#0a0e17]" : "bg-[#0d111f]"}>
                      <th scope="row" className="px-4 py-3 font-normal text-[#e2e8f0]">{row.label}</th>
                      {row.values.map((value, j) => (
                        <td
                          key={j}
                          className={`px-4 py-3 ${
                            value === "✓"
                              ? "text-[#10b981]"
                              : value === "—"
                                ? "text-[#393e4a]"
                                : "text-[#94a3b8]"
                          }`}
                        >
                          {value}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </section>

        {/* FAQ */}
        <section className="py-20 bg-[#0a0e17]">
          <div className="max-w-3xl mx-auto px-4 sm:px-6 lg:px-8">
            <h2 className="text-3xl sm:text-4xl font-black text-[#e2e8f0] text-center mb-10">
              常见<span className="gradient-text">问题</span>
            </h2>
            <div className="space-y-3">
              {FAQ.map((item) => (
                <details key={item.q} className="group rounded-xl border border-[#1e293b] bg-[#111827] px-4 py-3">
                  <summary className="flex cursor-pointer items-center justify-between gap-3 text-sm font-medium text-[#e2e8f0]">
                    {item.q}
                    <svg className="w-4 h-4 shrink-0 text-[#64748b] transition-transform group-open:rotate-180" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M19 9l-7 7-7-7" />
                    </svg>
                  </summary>
                  <p className="mt-2 text-sm leading-relaxed text-[#94a3b8]">{item.a}</p>
                </details>
              ))}
            </div>
          </div>
        </section>

        {/* CTA */}
        <section className="py-20 bg-[#0d111f] border-t border-[#1e293b]">
          <div className="max-w-3xl mx-auto px-4 text-center">
            <h2 className="text-3xl sm:text-4xl font-black text-[#e2e8f0] mb-4">
              准备好了吗？<span className="gradient-text">14 天免费试用</span>
            </h2>
            <p className="text-[#94a3b8] mb-8 max-w-lg mx-auto">
              无需信用卡。注册即获得全部 Pro 功能访问权限。
            </p>
            <div className="flex flex-col sm:flex-row items-center justify-center gap-4">
              <Link href="/register"
                className="inline-flex items-center gap-2 px-8 py-3.5 rounded-xl bg-gradient-to-r from-[#10b981] to-[#059669] text-white font-semibold text-sm shadow-lg shadow-[#10b981]/20 hover:from-[#10b981]/90 hover:to-[#059669]/90 transition-all"
              >
                免费开始试用
              </Link>
              <Link href="/demo"
                className="inline-flex items-center gap-2 px-8 py-3.5 rounded-xl border border-[#1e293b] text-[#94a3b8] hover:border-white/20 hover:text-white text-sm font-medium transition-all"
              >
                🎮 查看真实运行回放
              </Link>
            </div>
          </div>
        </section>

        {/* Footer */}
        <footer className="py-12 border-t border-[#1e293b] bg-[#0a0e17]">
          <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
            <div className="flex flex-col md:flex-row items-center justify-between gap-6">
              <div className="flex items-center gap-3">
                <Link href="/" className="text-lg font-black tracking-tight">
                  <span className="text-[#10b981]">yule</span><span className="text-[#1677ff]">OSH</span>
                </Link>
                <span className="text-xs text-[#64748b]">v0.1.0 · Elastic License 2.0</span>
              </div>
              <div className="flex items-center gap-6">
                <Link href="/#features" className="text-xs text-[#64748b] hover:text-[#94a3b8] transition-colors">功能</Link>
                <Link href="/pricing" className="text-xs text-[#10b981] font-medium">定价</Link>
                <Link href="/login" className="text-xs text-[#64748b] hover:text-[#94a3b8] transition-colors">登录</Link>
                <Link href="/register" className="text-xs text-[#10b981] hover:text-[#10b981]/80 transition-colors font-medium">免费开始试用</Link>
                <a href="https://github.com/frisky1985/yuleOSH" target="_blank" rel="noreferrer" className="text-xs text-[#64748b] hover:text-[#94a3b8] transition-colors">GitHub</a>
              </div>
            </div>
            <div className="mt-6 text-center text-xs text-[#393e4a]">
              Built for embedded developers. Open source and community driven.
            </div>
          </div>
        </footer>
      </main>
    </div>
  );
}
