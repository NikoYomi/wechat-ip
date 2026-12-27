import type { ReactNode } from "react";

import {
  IconApps,
  IconDashboard,
  IconList,
  IconLogOut,
  IconMoon,
  IconShieldAlert,
  IconSliders,
  IconSun,
} from "../icons";
import type { SessionStatus } from "../types";
import { StatusDot, type Tone } from "./ui";

export type TabId = "dashboard" | "apps" | "events" | "settings";

const NAV: Array<{ id: TabId; label: string; icon: typeof IconDashboard }> = [
  { id: "dashboard", label: "总览", icon: IconDashboard },
  { id: "apps", label: "应用管理", icon: IconApps },
  { id: "events", label: "事件日志", icon: IconList },
  { id: "settings", label: "设置", icon: IconSliders },
];

const SESSION_META: Record<SessionStatus, { label: string; tone: Tone }> = {
  valid: { label: "会话有效", tone: "ok" },
  expired: { label: "登录已过期", tone: "danger" },
  unknown: { label: "会话待校验", tone: "info" },
  none: { label: "尚未登录", tone: "neutral" },
};

function SessionStatusRow({ status }: { status: SessionStatus }) {
  const meta = SESSION_META[status] ?? SESSION_META.none;
  return (
    <span className="flex items-center gap-2 text-xs text-ink-muted">
      <StatusDot tone={meta.tone} pulse={status === "expired"} />
      {meta.label}
    </span>
  );
}

function Logo({ compact = false }: { compact?: boolean }) {
  return (
    <div className="flex items-center gap-3">
      <img
        src="/logo.svg"
        alt=""
        aria-hidden="true"
        className="h-9 w-9 shrink-0 rounded-[0.7rem]"
      />
      <div className="leading-tight">
        <p className="text-[15px] font-semibold tracking-tight text-ink">WeChatIP</p>
        {compact ? null : <p className="text-[11px] text-ink-faint">企业可信 IP 守护</p>}
      </div>
    </div>
  );
}

export function AppShell({
  tab,
  onNavigate,
  sessionStatus,
  theme,
  onToggleTheme,
  version,
  username,
  onLogout,
  children,
}: {
  tab: TabId;
  onNavigate: (tab: TabId) => void;
  sessionStatus: SessionStatus;
  theme: "dark" | "light";
  onToggleTheme: () => void;
  version?: string | null;
  username: string;
  onLogout: () => void;
  children: ReactNode;
}) {
  const themeLabel = theme === "dark" ? "切换为亮色主题" : "切换为暗色主题";
  const initial = (username || "?").slice(0, 1).toUpperCase();

  return (
    <div className="min-h-dvh bg-bg">
      <a
        href="#main-content"
        className="focus-ring sr-only z-50 rounded-lg bg-surface px-4 py-2 text-sm text-ink focus:not-sr-only focus:fixed focus:left-4 focus:top-4"
      >
        跳到主要内容
      </a>

      {/* 桌面侧边栏 */}
      <aside className="fixed inset-y-0 left-0 z-40 hidden w-60 flex-col border-r border-line lg:flex">
        <div className="px-5 pb-6 pt-6">
          <Logo />
        </div>
        <nav aria-label="主导航" className="flex-1 space-y-0.5 px-3">
          {NAV.map((item) => {
            const active = tab === item.id;
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onNavigate(item.id)}
                aria-current={active ? "page" : undefined}
                className={`focus-ring flex h-10 w-full cursor-pointer items-center gap-3 rounded-lg px-3 text-sm transition-colors duration-150 ${
                  active
                    ? "bg-ink/6 font-medium text-ink"
                    : "text-ink-muted hover:bg-ink/4 hover:text-ink"
                }`}
              >
                <Icon className={`h-[18px] w-[18px] shrink-0 ${active ? "text-accent" : ""}`} />
                <span>{item.label}</span>
                {active ? (
                  <span aria-hidden="true" className="ml-auto h-1.5 w-1.5 rounded-full bg-accent" />
                ) : null}
              </button>
            );
          })}
        </nav>
        <div className="space-y-1 px-3 pb-4">
          <div className="flex items-center justify-between gap-2 px-2 py-2">
            <span className="flex min-w-0 items-center gap-2.5">
              <span
                aria-hidden="true"
                className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-ink/8 text-[11px] font-semibold text-ink-muted"
              >
                {initial}
              </span>
              <span
                className="truncate text-sm font-medium text-ink"
                title={`当前登录用户：${username}`}
              >
                {username}
              </span>
            </span>
            <button
              type="button"
              onClick={onLogout}
              aria-label="退出登录"
              title="退出网页登录"
              className="focus-ring inline-flex h-9 shrink-0 cursor-pointer items-center gap-1 rounded-lg px-2 text-xs font-medium text-ink-muted transition-colors hover:bg-danger/10 hover:text-danger"
            >
              <IconLogOut className="h-3.5 w-3.5" />
              退出
            </button>
          </div>
          <div className="flex items-center justify-between px-2 py-1">
            <SessionStatusRow status={sessionStatus} />
            <button
              type="button"
              onClick={onToggleTheme}
              aria-label={themeLabel}
              title={themeLabel}
              className="focus-ring inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-lg text-ink-muted transition-colors hover:bg-ink/6 hover:text-ink"
            >
              {theme === "dark" ? (
                <IconSun className="h-4 w-4" />
              ) : (
                <IconMoon className="h-4 w-4" />
              )}
            </button>
          </div>
          <p className="px-2 pt-1 text-[11px] text-ink-faint">
            v{version ?? "…"} · 会话仅保存在本机
          </p>
        </div>
      </aside>

      {/* 移动端顶栏 */}
      <header className="fixed inset-x-0 top-0 z-40 flex h-14 items-center justify-between border-b border-line bg-bg/85 px-4 backdrop-blur lg:hidden">
        <Logo compact />
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={onLogout}
            aria-label="退出登录"
            title="退出网页登录"
            className="focus-ring inline-flex h-11 w-11 cursor-pointer items-center justify-center rounded-lg text-ink-muted transition-colors hover:bg-ink/6 hover:text-ink"
          >
            <IconLogOut className="h-5 w-5" />
          </button>
          <button
            type="button"
            onClick={onToggleTheme}
            aria-label={themeLabel}
            title={themeLabel}
            className="focus-ring inline-flex h-11 w-11 cursor-pointer items-center justify-center rounded-lg text-ink-muted transition-colors hover:bg-ink/6 hover:text-ink"
          >
            {theme === "dark" ? <IconSun className="h-5 w-5" /> : <IconMoon className="h-5 w-5" />}
          </button>
        </div>
      </header>

      {/* 移动端底部导航 */}
      <nav
        aria-label="主导航"
        className="fixed inset-x-0 bottom-0 z-40 border-t border-line bg-bg/92 pb-[env(safe-area-inset-bottom)] backdrop-blur lg:hidden"
      >
        <div className="grid grid-cols-4">
          {NAV.map((item) => {
            const active = tab === item.id;
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onNavigate(item.id)}
                aria-current={active ? "page" : undefined}
                className={`focus-ring flex min-h-16 cursor-pointer flex-col items-center justify-center gap-1 px-1 py-2 text-[11px] font-medium transition-colors ${
                  active ? "text-accent" : "text-ink-muted hover:text-ink"
                }`}
              >
                <Icon className="h-5 w-5" />
                <span>{item.label}</span>
                {active ? (
                  <span aria-hidden="true" className="h-1 w-5 rounded-full bg-accent" />
                ) : (
                  <span aria-hidden="true" className="h-1 w-5" />
                )}
              </button>
            );
          })}
        </div>
      </nav>

      <main id="main-content" tabIndex={-1} className="outline-none lg:pl-60">
        <div className="mx-auto w-full max-w-[1080px] px-4 pb-28 pt-20 sm:px-6 lg:px-10 lg:pb-16 lg:pt-10">
          {children}
        </div>
      </main>
    </div>
  );
}

export function SessionExpiredBanner({
  onLogin,
  notifyEnabled = false,
}: {
  onLogin: () => void;
  notifyEnabled?: boolean;
}) {
  return (
    <div
      role="alert"
      className="mb-8 flex flex-col gap-3 rounded-xl bg-danger/10 px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between"
    >
      <div className="flex items-start gap-3">
        <IconShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-danger" />
        <div>
          <p className="text-sm font-semibold text-ink">登录已失效，请重新扫码</p>
          <p className="mt-0.5 text-xs text-ink-muted">
            {notifyEnabled
              ? "已通过企业微信应用消息推送登录二维码，可直接在企业微信扫码。"
              : "企业微信会话已过期，请重新扫码登录。"}
          </p>
        </div>
      </div>
      <button
        type="button"
        onClick={onLogin}
        className="focus-ring inline-flex h-11 shrink-0 cursor-pointer items-center justify-center rounded-[0.625rem] bg-accent px-4 text-sm font-semibold text-accent-ink transition-colors hover:bg-accent/90 sm:h-9"
      >
        重新扫码登录
      </button>
    </div>
  );
}
