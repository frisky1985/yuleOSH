"use client";

import { useState, useEffect, FormEvent } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { Mail, ArrowRight, Lock, Loader2, Eye, EyeOff, User, Building2, Ticket } from "lucide-react";
import { GithubIcon } from "@/components/github-icon";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import { api } from "@/lib/api";  // T1 (v3.9.0): token 由服务端 Set-Cookie，前端不再落盘
import { resetSessionCache } from "@/lib/use-session-role";

type AuthMode = "login" | "register";

// Mirrors the backend rule in auth_extended._validate_password_strength
// (min 8 chars + upper + lower + digit) so the surfaced message matches what
// the server would otherwise reject after a wasted round-trip.
function passwordError(pwd: string): string | null {
  if (pwd.length < 8) return "密码至少需要8个字符";
  if (!/[A-Z]/.test(pwd)) return "密码需包含至少一个大写字母";
  if (!/[a-z]/.test(pwd)) return "密码需包含至少一个小写字母";
  if (!/[0-9]/.test(pwd)) return "密码需包含至少一个数字";
  return null;
}

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<AuthMode>("login");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [showPassword, setShowPassword] = useState(false);

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [orgName, setOrgName] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [showInvite, setShowInvite] = useState(false);
  const [needAuth, setNeedAuth] = useState(false);

  // 探测后端鉴权态：AUTH_ENABLED=True 时 /api/auth/session 不带 cookie 返回
  // 401，说明「无需登录」链接在当前环境不可用（进 dashboard 后 API 仍 401
  // 会被踢回登录页），此时隐藏该链接并提示用演示账号。
  useEffect(() => {
    let alive = true;
    fetch("/api/auth/session", { credentials: "same-origin" })
      .then((r) => {
        if (alive && r.status === 401) setNeedAuth(true);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    // 任何登录/注册尝试都先失效会话缓存：本次很可能正切换到另一个账号，
    // 否则进入 dashboard 后仍会读到上一个账号的身份（骨架/邮箱/组织）。
    resetSessionCache();
    setError("");
    setLoading(true);

    try {
      if (mode === "login") {
        // --- LOGIN FLOW ---
        if (!email || !password) {
          setError("请填写邮箱和密码");
          setLoading(false);
          return;
        }
        // With an invite code the backend may create a brand-new member
        // account, so the same strength rules apply as on signup.
        if (inviteCode.trim()) {
          const pwdErr = passwordError(password);
          if (pwdErr) {
            setError(pwdErr);
            setLoading(false);
            return;
          }
        }
        // Only pass the third argument when an invite code is actually
        // supplied — keeps the original 2-arg contract for normal signin.
        const result = inviteCode.trim()
          ? await api.auth.signin(email, password, inviteCode)
          : await api.auth.signin(email, password);

        if (result.error) {
          setError(result.error);
          setLoading(false);
          return;
        }

        if (result.needs_org) {
          // First-time user – auto-create org + project
          const slug = (orgName || "my-org")
            .toLowerCase()
            .replace(/[^a-z0-9-]/g, "-")
            .replace(/-+/g, "-")
            .replace(/^-|-$/g, "");
          const projSlug = "my-first-project";

          const orgResult = await api.auth.createOrg({
            org_name: orgName || "我的组织",
            org_slug: slug || "my-org",
            project_name: "My First Project",
            project_slug: projSlug,
            email,
            password,
          });

          if (orgResult.error) {
            setError(orgResult.error);
            setLoading(false);
            return;
          }

          if (orgResult.token) {
            router.push("/dashboard");
            return;
          }
          setError("注册失败，请重试");
          setLoading(false);
          return;
        }

        // Normal login
        if (result.token) {
          router.push("/dashboard");
        } else {
          setError("登录失败，请重试");
        }
      } else {
        // --- REGISTER FLOW ---
        if (!email || !password || !name) {
          setError("请填写所有必填字段");
          setLoading(false);
          return;
        }
        // Baseline matches handle_org_create, which only requires a password.
        if (password.length < 8) {
          setError("密码至少需要8个字符");
          setLoading(false);
          return;
        }
        // With an invite code the member account is created by handle_signin,
        // which DOES enforce the full strength rules — check up front.
        if (inviteCode.trim()) {
          const pwdErr = passwordError(password);
          if (pwdErr) {
            setError(pwdErr);
            setLoading(false);
            return;
          }
        }

        // First try signin
        const signinResult = inviteCode.trim()
          ? await api.auth.signin(email, password, inviteCode)
          : await api.auth.signin(email, password);

        // Joined an existing org via invite code: the backend already created
        // the member account and issued a session — no org creation needed.
        if (signinResult.token && !signinResult.needs_org) {
          router.push("/dashboard");
          return;
        }

        if (signinResult.error && !signinResult.needs_org) {
          setError(signinResult.error);
          setLoading(false);
          return;
        }

        if (signinResult.needs_org) {
          // Create org automatically
          const slug = (orgName || name + "-org")
            .toLowerCase()
            .replace(/[^a-z0-9-]/g, "-")
            .replace(/-+/g, "-")
            .replace(/^-|-$/g, "");
          const projSlug = "my-first-project";

          const orgResult = await api.auth.createOrg({
            org_name: orgName || `${name}的组织`,
            org_slug: slug || `${name.toLowerCase().replace(/[^a-z0-9]/g, "")}-org`,
            project_name: "My First Project",
            project_slug: projSlug,
            email,
            password,
          });

          if (orgResult.error) {
            setError(orgResult.error);
            setLoading(false);
            return;
          }

          if (orgResult.token) {
            router.push("/dashboard");
            return;
          }
        }

        // User already exists — try normal login
        const result = await api.auth.signin(email, password);
        if (result.error) {
          setError(result.error);
          setLoading(false);
          return;
        }
        if (result.token) {
          router.push("/dashboard");
          return;
        }
        setError("注册失败，请重试");
      }
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message || "请求失败，请检查网络连接" : "请求失败，请检查网络连接",
      );
    } finally {
      setLoading(false);
    }
  }

  function toggleMode() {
    setMode(mode === "login" ? "register" : "login");
    setError("");
    setInviteCode("");
  }

  return (
    <div className="relative min-h-screen bg-[#0a0e17] text-[#e2e8f0] flex items-center justify-center p-4">
      {/* Background orbs */}
      <div className="absolute top-1/4 right-1/4 w-96 h-96 bg-[#722ed1]/5 rounded-full blur-[120px]"></div>
      <div className="absolute bottom-1/3 left-1/4 w-80 h-80 bg-[#1677ff]/5 rounded-full blur-[120px]"></div>

      <div className="relative w-full max-w-md">
        {/* Logo */}
        <div className="text-center mb-8">
          <Link href="/" className="text-3xl font-black tracking-tight">
            <span className="text-[#10b981]">yule</span><span className="text-[#1677ff]">OSH</span>
          </Link>
          <p className="text-sm text-[#94a3b8] mt-2">嵌入式AI开发全流程平台</p>
        </div>

        <Card className="border-[#1e293b] bg-[#111827]">
          <CardHeader className="text-center">
            <CardTitle className="text-xl text-[#e2e8f0]">
              {mode === "login" ? "登录" : "注册"}
            </CardTitle>
            <CardDescription className="text-[#94a3b8]">
              {mode === "login"
                ? "使用邮箱或 GitHub 账号登录"
                : "创建你的账号并开始使用"}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleSubmit} className="space-y-4">
              {/* Error banner */}
              {error && (
                <div className="rounded-lg bg-[#ff4d4f]/10 border border-[#ff4d4f]/20 px-4 py-2.5 text-sm text-[#ff4d4f]">
                  {error}
                </div>
              )}

              {/* GitHub OAuth */}
              <Button
                type="button"
                variant="outline"
                className="w-full h-11 border-[#1e293b] text-[#e2e8f0] hover:bg-[#1e293b] hover:text-white gap-2"
              >
                <GithubIcon className="w-4 h-4" />
                GitHub OAuth 登录
              </Button>

              {/* 演示账号：决策者 / 工程师 两角色视图不同，一键填入即可体验。
                  后端 ensure_view_test_accounts 幂等 seed（admin / developer）；
                  demo@yuleosh.com 为通用管理员（同决策视角），保留历史凭据。 */}
              {mode === "login" && (
                <div className="rounded-lg bg-[#722ed1]/10 border border-[#722ed1]/20 px-3 py-3 text-xs text-[#c4b5fd] space-y-2.5">
                  <p className="text-[#94a3b8] leading-relaxed">
                    演示账号（一键填入，体验不同角色视图）：
                  </p>

                  {/* 决策者 → 决策视角（顶部横向导航） */}
                  <div className="flex items-center justify-between gap-3">
                    <div className="leading-relaxed min-w-0">
                      <span className="text-[#e2e8f0] font-medium">决策者</span>
                      <span className="ml-1 inline-flex items-center rounded-full border border-[#722ed1]/40 bg-[#722ed1]/10 px-1.5 py-0.5 text-[10px] leading-none text-[#a78bfa]">决策视角</span>
                      <span className="text-[#64748b]">（顶栏）</span>
                      <div className="text-[#c4b5fd] truncate">decision@yuleosh.com / Demo2026!decision</div>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        setEmail("decision@yuleosh.com");
                        setPassword("Demo2026!decision");
                        setError("");
                      }}
                      className="text-[#a78bfa] hover:text-white underline bg-transparent border-none cursor-pointer whitespace-nowrap shrink-0"
                      data-testid="demo-fill-decision"
                    >
                      一键填入
                    </button>
                  </div>

                  <Separator className="bg-[#722ed1]/20" />

                  {/* 工程师 → 工程视角（左侧纵向导航） */}
                  <div className="flex items-center justify-between gap-3">
                    <div className="leading-relaxed min-w-0">
                      <span className="text-[#e2e8f0] font-medium">工程师</span>
                      <span className="ml-1 inline-flex items-center rounded-full border border-[#1677ff]/40 bg-[#1677ff]/10 px-1.5 py-0.5 text-[10px] leading-none text-[#60a5fa]">工程视角</span>
                      <span className="text-[#64748b]">（左栏）</span>
                      <div className="text-[#c4b5fd] truncate">engineer@yuleosh.com / Demo2026!engineer</div>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        setEmail("engineer@yuleosh.com");
                        setPassword("Demo2026!engineer");
                        setError("");
                      }}
                      className="text-[#a78bfa] hover:text-white underline bg-transparent border-none cursor-pointer whitespace-nowrap shrink-0"
                      data-testid="demo-fill-engineer"
                    >
                      一键填入
                    </button>
                  </div>

                  <Separator className="bg-[#722ed1]/20" />

                  {/* 通用管理员（同决策视角），保留历史演示账号 */}
                  <div className="flex items-center justify-between gap-3">
                    <div className="leading-relaxed min-w-0">
                      <span className="text-[#e2e8f0] font-medium">通用管理员</span>
                      <span className="ml-1 inline-flex items-center rounded-full border border-[#722ed1]/40 bg-[#722ed1]/10 px-1.5 py-0.5 text-[10px] leading-none text-[#a78bfa]">决策视角</span>
                      <div className="text-[#c4b5fd] truncate">demo@yuleosh.com / Demo2026!yuleosh</div>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        setEmail("demo@yuleosh.com");
                        setPassword("Demo2026!yuleosh");
                        setError("");
                      }}
                      className="text-[#a78bfa] hover:text-white underline bg-transparent border-none cursor-pointer whitespace-nowrap shrink-0"
                      data-testid="demo-fill-demo"
                    >
                      一键填入
                    </button>
                  </div>
                </div>
              )}

              <div className="relative">
                <Separator className="bg-[#1e293b]" />
                <span className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 bg-[#111827] px-3 text-xs text-[#64748b]">
                  或使用邮箱
                </span>
              </div>

              {/* Name (register only) */}
              {mode === "register" && (
                <div className="space-y-1">
                  <Label htmlFor="name" className="text-sm text-[#94a3b8]">
                    姓名 <span className="text-[#ff4d4f]">*</span>
                  </Label>
                  <div className="relative">
                    <User className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-[#64748b]" />
                    <Input
                      id="name"
                      type="text"
                      placeholder="你的姓名"
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      className="pl-9 border-[#1e293b] bg-[#0a0e17] text-[#e2e8f0] placeholder:text-[#64748b] focus-visible:ring-[#722ed1]"
                    />
                  </div>
                </div>
              )}

              {/* Email */}
              <div className="space-y-1">
                <Label htmlFor="email" className="text-sm text-[#94a3b8]">
                  邮箱 <span className="text-[#ff4d4f]">*</span>
                </Label>
                <Input
                  id="email"
                  type="email"
                  placeholder="you@example.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className="border-[#1e293b] bg-[#0a0e17] text-[#e2e8f0] placeholder:text-[#64748b] focus-visible:ring-[#722ed1]"
                />
              </div>

              {/* Password */}
              <div className="space-y-1">
                <div className="flex items-center justify-between">
                  <Label htmlFor="password" className="text-sm text-[#94a3b8]">
                    密码 <span className="text-[#ff4d4f]">*</span>
                  </Label>
                  {mode === "login" && (
                    <button
                      type="button"
                      className="text-xs text-[#1677ff] hover:text-[#1677ff]/80 transition-colors"
                    >
                      忘记密码？
                    </button>
                  )}
                </div>
                <div className="relative">
                  <Input
                    id="password"
                    type={showPassword ? "text" : "password"}
                    placeholder={mode === "register" ? "至少8个字符" : "输入密码"}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    className="pr-10 border-[#1e293b] bg-[#0a0e17] text-[#e2e8f0] placeholder:text-[#64748b] focus-visible:ring-[#722ed1]"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword(!showPassword)}
                    className="absolute right-3 top-1/2 -translate-y-1/2 text-[#64748b] hover:text-[#94a3b8] transition-colors"
                  >
                    {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                  </button>
                </div>
              </div>

              {/* Organization name (register only) */}
              {mode === "register" && (
                <div className="space-y-1">
                  <Label htmlFor="orgName" className="text-sm text-[#94a3b8]">
                    组织名称
                  </Label>
                  <div className="relative">
                    <Building2 className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-[#64748b]" />
                    <Input
                      id="orgName"
                      type="text"
                      placeholder="我的组织 (可选)"
                      value={orgName}
                      onChange={(e) => setOrgName(e.target.value)}
                      className="pl-9 border-[#1e293b] bg-[#0a0e17] text-[#e2e8f0] placeholder:text-[#64748b] focus-visible:ring-[#722ed1]"
                    />
                  </div>
                </div>
              )}

              {/* Invite code — join an existing org instead of creating one */}
              <div className="space-y-2">
                {!showInvite ? (
                  <button
                    type="button"
                    onClick={() => setShowInvite(true)}
                    className="text-xs text-[#1677ff] hover:text-[#1677ff]/80 transition-colors bg-transparent border-none cursor-pointer"
                  >
                    使用邀请码加入已有组织
                  </button>
                ) : (
                  <div className="space-y-1">
                    <Label htmlFor="inviteCode" className="text-sm text-[#94a3b8]">
                      邀请码 / 组织标识
                    </Label>
                    <div className="relative">
                      <Ticket className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-[#64748b]" />
                      <Input
                        id="inviteCode"
                        type="text"
                        placeholder="例如 demo"
                        value={inviteCode}
                        onChange={(e) => setInviteCode(e.target.value)}
                        className="pl-9 border-[#1e293b] bg-[#0a0e17] text-[#e2e8f0] placeholder:text-[#64748b] focus-visible:ring-[#722ed1]"
                      />
                    </div>
                    <p className="text-xs text-[#64748b] leading-relaxed">
                      填写后将以成员身份加入该组织，而不是新建组织。留空则保持原有流程。
                    </p>
                    <button
                      type="button"
                      onClick={() => {
                        setShowInvite(false);
                        setInviteCode("");
                      }}
                      className="text-xs text-[#64748b] hover:text-[#94a3b8] transition-colors bg-transparent border-none cursor-pointer"
                    >
                      取消使用邀请码
                    </button>
                  </div>
                )}
              </div>

              {mode === "register" && (
                <p className="text-xs text-[#64748b] leading-relaxed">
                  注册即表示您同意我们的{" "}
                  <a href="#" className="text-[#1677ff] hover:underline">服务条款</a>
                  {" "}和{" "}
                  <a href="#" className="text-[#1677ff] hover:underline">隐私政策</a>
                </p>
              )}

              <Button
                type="submit"
                disabled={loading}
                className="w-full h-11 bg-gradient-to-r from-[#722ed1] to-[#1677ff] text-white hover:from-[#722ed1]/90 hover:to-[#1677ff]/90 shadow-lg shadow-[#722ed1]/20 gap-2 disabled:opacity-60"
              >
                {loading ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Mail className="w-4 h-4" />
                )}
                {loading
                  ? "处理中..."
                  : mode === "login"
                  ? "登录"
                  : "注册"}
                {!loading && <ArrowRight className="w-3.5 h-3.5" />}
              </Button>
            </form>
          </CardContent>
          <CardFooter className="flex-col gap-3">
            <p className="text-xs text-[#64748b]">
              {mode === "login" ? (
                <>
                  还没有账号？
                  <button
                    type="button"
                    onClick={toggleMode}
                    className="text-[#1677ff] hover:underline ml-1 bg-transparent border-none cursor-pointer"
                  >
                    立即注册
                  </button>
                </>
              ) : (
                <>
                  已有账号？
                  <button
                    type="button"
                    onClick={toggleMode}
                    className="text-[#1677ff] hover:underline ml-1 bg-transparent border-none cursor-pointer"
                  >
                    立即登录
                  </button>
                </>
              )}
            </p>
            {needAuth ? (
              <span className="text-xs text-[#64748b] flex items-center gap-1">
                <Lock className="w-3 h-3" />
                当前为鉴权模式，请使用上方演示账号登录
              </span>
            ) : (
              <Link
                href="/dashboard"
                className="text-xs text-[#64748b] hover:text-[#94a3b8] transition-colors flex items-center gap-1"
              >
                <Lock className="w-3 h-3" />
                无需登录，直接体验 Dashboard
              </Link>
            )}
          </CardFooter>
        </Card>
      </div>
    </div>
  );
}
