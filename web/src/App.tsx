import { useCallback, useEffect, useReducer, useRef, useState } from "react";

import { api, errorMessage } from "./api";
import { AppShell, SessionExpiredBanner, type TabId } from "./components/AppShell";
import { LoginModal } from "./components/LoginModal";
import { useToast } from "./components/Toast";
import { UpdateNotice } from "./components/UpdateNotice";
import { Button, Spinner } from "./components/ui";
import { useServerNow, useStatus, useTheme, useVersionInfo } from "./hooks";
import { IconShieldCheck } from "./icons";
import { AppsPage } from "./pages/AppsPage";
import { Dashboard } from "./pages/Dashboard";
import { EventsPage } from "./pages/EventsPage";
import { SettingsPage } from "./pages/SettingsPage";
import type { AppRecord, EventRecord } from "./types";
import { ignoreVersion, shouldShowUpdateNotice, snoozeVersion } from "./version";

const TABS: TabId[] = ["dashboard", "apps", "events", "settings"];

function tabFromHash(): TabId | null {
  const raw = window.location.hash.replace(/^#\/?/, "");
  return (TABS as string[]).includes(raw) ? (raw as TabId) : null;
}

export default function App() {
  const pushToast = useToast();
  const { theme, toggleTheme } = useTheme();
  const [tab, setTab] = useState<TabId>(() => tabFromHash() ?? "dashboard");
  const [loginOpen, setLoginOpen] = useState(false);
  const autoLoginHandled = useRef(false);
  const { status, error: statusError, refresh } = useStatus(loginOpen ? 1500 : 4000);
  const nowSec = useServerNow(status);
  const { info: versionInfo, loading: versionLoading, check: checkVersion } = useVersionInfo();
  const [, bumpVersionNotice] = useReducer((n: number) => n + 1, 0);

  // 通知消息里的链接带 ?login=1：进入页面自动打开登录弹窗（可能复用在途的登录流程）
  useEffect(() => {
    if (autoLoginHandled.current) return;
    autoLoginHandled.current = true;
    const params = new URLSearchParams(window.location.search);
    if (params.get("login") === "1") {
      setLoginOpen(true);
      params.delete("login");
      const query = params.toString();
      const nextUrl = `${window.location.pathname}${query ? `?${query}` : ""}${window.location.hash}`;
      window.history.replaceState(null, "", nextUrl);
    }
  }, []);

  const [apps, setApps] = useState<AppRecord[] | null>(null);
  const [events, setEvents] = useState<EventRecord[] | null>(null);
  const [eventsRefreshing, setEventsRefreshing] = useState(false);
  const [actionBusy, setActionBusy] = useState<"check" | "update" | null>(null);

  useEffect(() => {
    const onHash = () => {
      const next = tabFromHash();
      if (next) setTab(next);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const navigate = useCallback((next: TabId) => {
    window.location.hash = `/${next}`;
    setTab(next);
  }, []);

  const reloadApps = useCallback(async () => {
    try {
      setApps(await api.apps());
    } catch (err) {
      pushToast("error", errorMessage(err));
    }
  }, [pushToast]);

  const reloadEvents = useCallback(async () => {
    try {
      setEvents(await api.events(200));
    } catch {
      /* 事件加载失败不影响其它功能，可手动刷新 */
    }
  }, []);

  useEffect(() => {
    void reloadApps();
  }, [reloadApps]);

  useEffect(() => {
    if (tab === "apps") void reloadApps();
    if (tab === "dashboard" || tab === "events") void reloadEvents();
  }, [tab, reloadApps, reloadEvents]);

  const summaryKey = status
    ? [
        status.apps_summary.total,
        status.apps_summary.enabled,
        status.apps_summary.ok,
        status.apps_summary.failed,
        status.ip.last_update_at ?? 0,
        status.session.status,
        status.session.updated_at ?? 0,
        status.ip.current ?? "",
      ].join("|")
    : "";

  useEffect(() => {
    if (!summaryKey) return;
    void reloadApps();
    if (tab === "dashboard" || tab === "events") void reloadEvents();
    // 仅当摘要/状态关键字段变化时刷新列表
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [summaryKey]);

  useEffect(() => {
    if (tab !== "events") return;
    const id = window.setInterval(() => {
      if (!document.hidden) void reloadEvents();
    }, 8000);
    return () => window.clearInterval(id);
  }, [tab, reloadEvents]);

  const onChanged = useCallback(async () => {
    await Promise.all([reloadApps(), refresh(), reloadEvents()]);
  }, [reloadApps, refresh, reloadEvents]);

  const handleOpenLogin = useCallback(() => setLoginOpen(true), []);
  const handleCloseLogin = useCallback(() => setLoginOpen(false), []);

  const handleIgnoreVersion = useCallback(() => {
    if (versionInfo?.latest) ignoreVersion(versionInfo.latest);
    bumpVersionNotice();
  }, [versionInfo]);

  const handleSnoozeVersion = useCallback(() => {
    if (versionInfo?.latest) snoozeVersion(versionInfo.latest);
    bumpVersionNotice();
  }, [versionInfo]);

  const handleLoginSuccess = useCallback(() => {
    pushToast("success", "登录成功，会话已保存并开始保活");
    void onChanged();
  }, [onChanged, pushToast]);

  const handleCheckIp = useCallback(async () => {
    setActionBusy("check");
    try {
      const res = await api.checkIp();
      if (res.ok) {
        pushToast(res.changed ? "success" : "info", res.message || "IP 检测完成");
      } else {
        pushToast("error", res.message || "IP 检测失败");
      }
    } catch (err) {
      pushToast("error", errorMessage(err));
    } finally {
      setActionBusy(null);
      await onChanged();
    }
  }, [onChanged, pushToast]);

  const handleUpdateIps = useCallback(async () => {
    setActionBusy("update");
    try {
      const res = await api.updateIps();
      pushToast(res.ok ? "success" : "error", res.message || (res.ok ? "可信 IP 更新完成" : "可信 IP 更新失败"));
    } catch (err) {
      pushToast("error", errorMessage(err));
    } finally {
      setActionBusy(null);
      await onChanged();
    }
  }, [onChanged, pushToast]);

  const handleLogout = useCallback(async () => {
    try {
      const res = await api.logout();
      pushToast("success", res.message || "已退出登录");
    } catch (err) {
      pushToast("error", errorMessage(err));
    } finally {
      await onChanged();
    }
  }, [onChanged, pushToast]);

  const handleRefreshEvents = useCallback(async () => {
    setEventsRefreshing(true);
    await reloadEvents();
    setEventsRefreshing(false);
  }, [reloadEvents]);

  if (!status) {
    return (
      <div className="flex min-h-dvh flex-col items-center justify-center gap-4 bg-bg px-6 text-center">
        <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-accent text-accent-ink">
          <IconShieldCheck className="h-6 w-6" />
        </div>
        {statusError ? (
          <div className="space-y-3">
            <p className="max-w-sm text-sm text-danger">{statusError}</p>
            <Button variant="secondary" onClick={() => void refresh()}>
              重试
            </Button>
          </div>
        ) : (
          <div className="flex items-center gap-2 text-sm text-ink-muted">
            <Spinner />
            正在连接 WeChatIP 服务…
          </div>
        )}
      </div>
    );
  }

  const showUpdateNotice = shouldShowUpdateNotice(versionInfo);

  return (
    <AppShell
      tab={tab}
      onNavigate={navigate}
      sessionStatus={status.session.status}
      theme={theme}
      onToggleTheme={toggleTheme}
      version={versionInfo?.current}
    >
      {showUpdateNotice && versionInfo ? (
        <UpdateNotice
          info={versionInfo}
          onIgnore={handleIgnoreVersion}
          onSnooze={handleSnoozeVersion}
        />
      ) : null}

      {statusError ? (
        <div
          role="alert"
          className="mb-4 rounded-xl border border-danger/40 bg-danger/10 px-4 py-3 text-sm text-danger [overflow-wrap:anywhere]"
        >
          无法连接服务：{statusError}（当前显示的是上次获取的数据）
        </div>
      ) : null}

      {status.session.status === "expired" && tab !== "dashboard" ? (
        <SessionExpiredBanner
          onLogin={handleOpenLogin}
          notifyEnabled={status.settings.notify.enabled && status.settings.notify.configured}
        />
      ) : null}

      {tab === "dashboard" ? (
        <Dashboard
          status={status}
          nowSec={nowSec}
          apps={apps}
          events={events}
          actionBusy={actionBusy}
          onOpenLogin={handleOpenLogin}
          onCheckIp={() => void handleCheckIp()}
          onUpdateIps={() => void handleUpdateIps()}
          onLogout={handleLogout}
          onNavigate={navigate}
        />
      ) : null}
      {tab === "apps" ? (
        <AppsPage apps={apps} nowSec={nowSec} onChanged={onChanged} />
      ) : null}
      {tab === "events" ? (
        <EventsPage
          events={events}
          refreshing={eventsRefreshing}
          onRefresh={() => void handleRefreshEvents()}
        />
      ) : null}
      {tab === "settings" ? (
        <SettingsPage
          status={status}
          onChanged={onChanged}
          versionInfo={versionInfo}
          versionLoading={versionLoading}
          onCheckVersion={checkVersion}
        />
      ) : null}

      <LoginModal
        open={loginOpen}
        login={status.login}
        nowSec={nowSec}
        onClose={handleCloseLogin}
        refresh={refresh}
        onSuccess={handleLoginSuccess}
      />
    </AppShell>
  );
}
