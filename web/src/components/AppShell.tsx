import type { ReactNode } from "react";

import {
  IconApps,
  IconDashboard,
  IconList,
  IconLock,
  IconLogOut,
  IconMoon,
  IconShieldAlert,
  IconShieldCheck,
  IconSliders,
  IconSun,
  IconUser,
} from "../icons";
import type { SessionStatus } from "../types";

export type TabId = "dashboard" | "apps" | "events" | "settings";

const NAV: Array<{ id: TabId; label: string; icon: typeof IconDashboard }> = [
  { id: "dashboard", label: "总览", icon: IconDashboard },
  { id: "apps", label: "应用管理", icon: IconApps },
  { id: "events", label: "事件日志", icon: IconList },
  { id: "settings", label: "设置", icon: IconSliders },
];

function SessionChip({ status }: { status: SessionStatus }) {
  const map: Record<SessionStatus, { label: string; dot: string; text: string }> = {
    valid: { label: "会话有效", dot: "bg-ok", text: "text-ok" },
    expired: { label: "登录已过期", dot: "bg-danger", text: "text-danger" },
    unknown: { label: "会话待校验", dot: "bg-info", text: "text-info" },
    none: { label: "尚未登录", dot: "bg-ink-faint", text: "text-ink-muted" },
  };
  const meta = map[status] ?? map.none;
  return (
    <div className="flex items-center gap-2.5 rounded-xl border border-line bg-surface-raised px-3 py-2.5">
      <span aria-hidden="true" className={`h-2 w-2 shrink-0 rounded-full ${meta.dot}`} />
      <div className="min-w-0">
        <p className={`text-xs font-medium ${meta.text}`}>{meta.label}</p>
        <p className="text-[11px] text-ink-faint">企业微信管理后台</p>
      </div>
    </div>
  );
}

function Logo({ compact = false }: { compact?: boolean }) {
  return (
    <div className="flex items-center gap-3">
      <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-accent text-accent-ink">
        <IconShieldCheck className="h-5 w-5" />
      </div>
      <div className="leading-tight">
        <p className="text-base font-semibold tracking-tight text-ink">WeChatIP</p>
        {compact ? null : <p className="text-xs text-ink-faint">企业可信 IP 守护</p>}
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
  return (
    <div className="min-h-dvh bg-bg">
      <a
        href="#main-content"
        className="focus-ring sr-only z-50 rounded-lg bg-surface px-4 py-2 text-sm text-ink focus:not-sr-only focus:fixed focus:left-4 focus:top-4"
      >
        跳到主要内容
      </a>

      {/* 桌面侧边栏 */}
      <aside className="fixed inset-y-0 left-0 z-40 hidden w-64 flex-col border-r border-line bg-surface/90 backdrop-blur lg:flex">
        <div className="px-6 pb-6 pt-7">
          <Logo />
        </div>
        <nav aria-label="主导航" className="flex-1 space-y-1 px-3">
          {NAV.map((item) => {
            const active = tab === item.id;
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onNavigate(item.id)}
                aria-current={active ? "page" : undefined}
                className={`focus-ring flex h-11 w-full cursor-pointer items-center gap-3 rounded-xl px-3 text-sm font-medium transition-colors duration-200 ${
                  active
                    ? "bg-brand text-white shadow-[0_10px_24px_-16px_rgba(0,0,0,0.8)]"
                    : "text-ink-muted hover:bg-ink/5 hover:text-ink"
                }`}
              >
                <Icon className="h-5 w-5 shrink-0" />
                <span>{item.label}</span>
                {active ? (
                  <span aria-hidden="true" className="ml-auto h-1.5 w-1.5 rounded-full bg-accent" />
                ) : null}
              </button>
            );
          })}
        </nav>
        <div className="space-y-2 px-3 pb-5">
          <div className="flex items-center justify-between gap-2 rounded-xl border border-line bg-surface-raised px-3 py-2">
            <span className="flex min-w-0 items-center gap-2 text-xs text-ink">
              <IconUser className="h-4 w-4 shrink-0 text-ink-muted" />
              <span className="truncate font-medium" title={`当前登录用户：${username}`}>
                {username}
              </span>
              <IconLock className="h-3 w-3 shrink-0 text-ink-faint" />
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
          <SessionChip status={sessionStatus} />
          <button
            type="button"
            onClick={onToggleTheme}
            className="focus-ring flex h-11 w-full cursor-pointer items-center gap-3 rounded-xl px-3 text-sm text-ink-muted transition-colors hover:bg-ink/5 hover:text-ink"
          >
            {theme === "dark" ? (
              <IconSun className="h-5 w-5" />
            ) : (
              <IconMoon className="h-5 w-5" />
            )}
            <span>{theme === "dark" ? "切换为亮色主题" : "切换为暗色主题"}</span>
          </button>
          <p className="px-3 text-[11px] text-ink-faint">
            v{version ?? "…"} · 会话仅保存在本机
          </p>
        </div>
      </aside>

      {/* 移动端顶栏 */}
      <header className="fixed inset-x-0 top-0 z-40 flex h-14 items-center justify-between border-b border-line bg-surface/90 px-4 backdrop-blur lg:hidden">
        <Logo compact />
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={onLogout}
            aria-label="退出登录"
            title="退出网页登录"
            className="focus-ring inline-flex h-11 w-11 cursor-pointer items-center justify-center rounded-xl text-ink-muted transition-colors hover:bg-ink/5 hover:text-ink"
          >
            <IconLogOut className="h-5 w-5" />
          </button>
          <button
            type="button"
            onClick={onToggleTheme}
            aria-label={theme === "dark" ? "切换为亮色主题" : "切换为暗色主题"}
            className="focus-ring inline-flex h-11 w-11 cursor-pointer items-center justify-center rounded-xl text-ink-muted transition-colors hover:bg-ink/5 hover:text-ink"
          >
            {theme === "dark" ? <IconSun className="h-5 w-5" /> : <IconMoon className="h-5 w-5" />}
          </button>
        </div>
      </header>

      {/* 移动端底部导航 */}
      <nav
        aria-label="主导航"
        className="fixed inset-x-0 bottom-0 z-40 border-t border-line bg-surface/95 pb-[env(safe-area-inset-bottom)] backdrop-blur lg:hidden"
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
                  <span aria-hidden="true" className="h-1 w-6 rounded-full bg-accent" />
                ) : (
                  <span aria-hidden="true" className="h-1 w-6" />
                )}
              </button>
            );
          })}
        </div>
      </nav>

      <main id="main-content" tabIndex={-1} className="outline-none lg:pl-64">
        <div className="mx-auto w-full max-w-6xl px-4 pb-28 pt-20 sm:px-6 lg:px-10 lg:pb-14 lg:pt-10">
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
      className="mb-6 flex flex-col gap-3 rounded-2xl border border-danger/40 bg-danger/10 p-4 sm:flex-row sm:items-center sm:justify-between"
    >
      <div className="flex items-start gap-3">
        <IconShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-danger" />
        <div>
          <p className="text-sm font-semibold text-ink">登录已失效，请重新扫码</p>
          <p className="text-sm text-ink-muted">
            {notifyEnabled
              ? "企业微信会话已过期，已通过企业微信应用消息推送登录二维码，请直接在企业微信中扫码；也可以点击右侧按钮重新扫码。"
              : "企业微信会话已过期，可信 IP 暂时无法自动更新。重新扫码后会自动恢复。"}
          </p>
        </div>
      </div>
      <button
        type="button"
        onClick={onLogin}
        className="focus-ring inline-flex h-11 shrink-0 cursor-pointer items-center justify-center rounded-xl bg-accent px-4 text-sm font-medium text-accent-ink transition-colors hover:bg-accent/90"
      >
        重新扫码登录
      </button>
    </div>
  );
}
