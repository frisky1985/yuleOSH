"use client";

import type { RefObject } from "react";
import { Bell, BellOff, LogIn, LogOut, Settings, Sparkles, UserRound } from "lucide-react";

import { DockMenuItem } from "./dock-menu-item";

export interface DockSession {
  email: string;
  org_name?: string | null;
  user_id?: number | string;
}

export function UserDock({
  dockRef,
  menuOpen,
  onToggleMenu,
  onCloseMenu,
  session,
  notificationsOn,
  onToggleNotifications,
  isDesktop,
  appVersion,
  userName,
  userSub,
  onOpenAccount,
  onOpenSettings,
  onOpenLlmSettings,
  onLogout,
  onLogin,
}: {
  dockRef: RefObject<HTMLDivElement | null>;
  menuOpen: boolean;
  onToggleMenu: () => void;
  onCloseMenu: () => void;
  session: DockSession | null;
  notificationsOn: boolean;
  onToggleNotifications: () => void;
  isDesktop: boolean;
  appVersion: string;
  userName: string;
  userSub: string;
  onOpenAccount: () => void;
  onOpenSettings: () => void;
  onOpenLlmSettings: () => void;
  onLogout: () => void;
  onLogin: () => void;
}) {
  return (
    <div ref={dockRef} className="relative px-2 py-2 border-t border-[#1e293b] shrink-0">
      {menuOpen && (
        <div
          role="menu"
          aria-label="用户菜单"
          className="absolute bottom-full left-2 right-2 mb-1 z-30 rounded-lg border border-[#1e293b] bg-[#111827] text-[#e2e8f0] shadow-xl ring-1 ring-black/40 p-1"
        >
          <div className="px-2 py-1.5 mb-1 border-b border-[#1e293b]">
            <div className="text-xs text-[#e2e8f0] truncate">
              {session?.email ?? "未登录"}
            </div>
            <div className="text-[10px] text-[#64748b] truncate">
              {session?.org_name || (session ? "已登录账号" : "数据仅保存在本机")}
            </div>
          </div>
          {session && (
            <DockMenuItem
              icon={<UserRound className="w-3.5 h-3.5" />}
              label="个人信息"
              onClick={() => {
                onCloseMenu();
                onOpenAccount();
              }}
            />
          )}
          <DockMenuItem
            icon={<Settings className="w-3.5 h-3.5" />}
            label="用户设置"
            onClick={() => {
              onCloseMenu();
              onOpenSettings();
            }}
          />
          <DockMenuItem
            icon={<Sparkles className="w-3.5 h-3.5" />}
            label="模型设置"
            onClick={() => {
              onCloseMenu();
              onOpenLlmSettings();
            }}
          />
          <DockMenuItem
            icon={notificationsOn
              ? <Bell className="w-3.5 h-3.5" />
              : <BellOff className="w-3.5 h-3.5" />}
            label={`${isDesktop ? "桌面" : "浏览器"}通知：${notificationsOn ? "开" : "关"}`}
            onClick={onToggleNotifications}
          />
          <div className="my-1 h-px bg-[#1e293b]" />
          {session ? (
            <DockMenuItem
              icon={<LogOut className="w-3.5 h-3.5" />}
              label="退出登录"
              tone="warning"
              onClick={() => {
                onCloseMenu();
                onLogout();
              }}
            />
          ) : (
            <DockMenuItem
              icon={<LogIn className="w-3.5 h-3.5" />}
              label="登录账号"
              onClick={() => {
                onCloseMenu();
                onLogin();
              }}
            />
          )}
          {appVersion && (
            <div className="px-2 pt-1 pb-0.5 text-[10px] text-[#475569]">
              yuleOSH Desktop v{appVersion}
            </div>
          )}
        </div>
      )}

      <div
        className={`flex items-center gap-1 rounded-lg px-2 py-1.5 transition-colors ${
          menuOpen ? "bg-[#1e293b]" : "hover:bg-[#1e293b]"
        }`}
      >
        <button
          type="button"
          aria-haspopup="menu"
          aria-expanded={menuOpen}
          onClick={onToggleMenu}
          className="flex min-w-0 flex-1 items-center gap-2 text-left"
        >
          <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#722ed1]/20 text-[11px] font-bold text-[#a78bfa]">
            {(userName[0] ?? "Y").toUpperCase()}
          </span>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-xs text-[#e2e8f0]">{userName}</span>
            <span className="block truncate text-[10px] text-[#64748b]">{userSub}</span>
          </span>
        </button>
        <button
          type="button"
          title="用户设置"
          aria-label="用户设置"
          onClick={() => {
            onCloseMenu();
            onOpenSettings();
          }}
          className="flex h-6 w-6 shrink-0 items-center justify-center rounded text-[#64748b] hover:text-white hover:bg-[#334155]"
        >
          <Settings className="w-3.5 h-3.5" />
        </button>
      </div>
    </div>
  );
}
