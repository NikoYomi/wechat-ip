import type { ReactNode } from "react";
import { useState } from "react";

import { EventRow } from "../components/EventRow";
import { SessionExpiredBanner, type TabId } from "../components/AppShell";
import { Button, Card, EmptyState, PageHeader, Skeleton, StatusPill, type Tone } from "../components/ui";
import { formatClock, formatCountdown, shortSource, splitIps, timeAgo } from "../format";
import {
  IconActivity,
  IconAlertTriangle,
  IconApps,
  IconArrowRight,
  IconBell,
  IconCheckCircle,
  IconClock,
  IconGlobe,
  IconInfo,
  IconList,
  IconLogOut,
  IconQrCode,
  IconRefresh,
  IconSend,
  IconShieldCheck,
  IconXCircle,
} from "../icons";
import type {
  AppRecord,
  AppStatus,
  EventRecord,
  IpInfo,
  SessionStatus,
  StatusResponse,
} from "../types";

interface BadgeMeta {
  label: string;
  tone: Tone;
  icon: ReactNode;
}

const SMALL = "h-3.5 w-3.5";

function sessionMeta(status: SessionStatus): BadgeMeta {
  switch (status) {
    case "valid":
      return {
        label: "会话有效",
        tone: "ok",
        icon: <IconCheckCircle className={SMALL} />,
      };
    case "expired":
      return { label: "登录已过期", tone: "danger", icon: <IconXCircle className={SMALL} /> };
    case "unknown":
      return { label: "待校验", tone: "info", icon: <IconClock className={SMALL} /> };
    default:
      return { label: "未登录", tone: "neutral", icon: <IconInfo className={SMALL} /> };
  }
}

function appStatusMeta(status: AppStatus): BadgeMeta {
  switch (status) {
    case "success":
      return { label: "成功", tone: "ok", icon: <IconCheckCircle className={SMALL} /> };
    case "failed":
      return { label: "失败", tone: "danger", icon: <IconXCircle className={SMALL} /> };
    default:
      return { label: "未更新", tone: "neutral", icon: <IconClock className={SMALL} /> };
  }
}

function ipSyncMeta(ip: IpInfo): BadgeMeta {
  if (!ip.current) {
    return { label: "等待首次检测", tone: "neutral", icon: <IconClock className={SMALL} /> };
  }
  if (ip.last_update_ok === false && ip.last_update_at) {
    return { label: "同步失败", tone: "danger", icon: <IconXCircle className={SMALL} /> };
  }
  if (ip.last_synced_ip === ip.current && ip.last_update_ok !== false) {
    return { label: "已同步", tone: "ok", icon: <IconCheckCircle className={SMALL} /> };
  }
  if (ip.last_update_ok === true) {
    return { label: "IP 已变化，待同步", tone: "warn", icon: <IconAlertTriangle className={SMALL} /> };
  }
  return { label: "尚未同步", tone: "neutral", icon: <IconClock className={SMALL} /> };
}

function notifyMeta(notify: StatusResponse["settings"]["notify"]): BadgeMeta {
  if (notify.enabled && notify.configured) {
    return { label: "已启用", tone: "ok", icon: <IconCheckCircle className={SMALL} /> };
  }
  if (notify.enabled && !notify.configured) {
    return { label: "配置不完整", tone: "warn", icon: <IconAlertTriangle className={SMALL} /> };
  }
  if (notify.configured) {
    return { label: "已关闭", tone: "neutral", icon: <IconInfo className={SMALL} /> };
  }
  return { label: "未配置", tone: "neutral", icon: <IconInfo className={SMALL} /> };
}

function MetaItem({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="rounded-xl border border-line bg-surface-raised px-3 py-2.5">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-ink-faint">{label}</dt>
      <dd className="mt-0.5 text-sm text-ink">{children}</dd>
    </div>
  );
}

export function Dashboard({
  status,
  nowSec,
  apps,
  events,
  actionBusy,
  onOpenLogin,
  onCheckIp,
  onUpdateIps,
  onLogout,
  onNavigate,
}: {
  status: StatusResponse;
  nowSec: number;
  apps: AppRecord[] | null;
  events: EventRecord[] | null;
  actionBusy: "check" | "update" | null;
  onOpenLogin: () => void;
  onCheckIp: () => void;
  onUpdateIps: () => void;
  onLogout: () => Promise<void>;
  onNavigate: (tab: TabId) => void;
}) {
  const [confirmLogout, setConfirmLogout] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);

  const { ip, session, scheduler, apps_summary: summary } = status;
  const ips = splitIps(ip.current);
  const syncMeta = ipSyncMeta(ip);
  const sessMeta = sessionMeta(session.status);
  const notify = status.settings.notify;
  const notifyBadge = notifyMeta(notify);
  const running = scheduler.running;

  const nextCheckText =
    scheduler.running && ip.next_check_at != null
      ? formatCountdown(ip.next_check_at - nowSec)
      : "未启用";
  const nextKeepaliveText =
    scheduler.running && session.next_keepalive_at != null
      ? formatCountdown(session.next_keepalive_at - nowSec)
      : "未启用";

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      await onLogout();
    } finally {
      setLoggingOut(false);
      setConfirmLogout(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="总览"
        description="实时掌握公网出口 IP、登录会话与可信 IP 同步状态"
        actions={
          <>
            <Button
              variant="secondary"
              onClick={onCheckIp}
              loading={actionBusy === "check"}
              disabled={actionBusy !== null}
              icon={<IconRefresh className="h-4 w-4" />}
            >
              立即检测 IP
            </Button>
            <Button
              variant="primary"
              onClick={onUpdateIps}
              loading={actionBusy === "update"}
              disabled={actionBusy !== null}
              icon={<IconShieldCheck className="h-4 w-4" />}
            >
              立即更新可信 IP
            </Button>
          </>
        }
      />

      {session.status === "expired" ? (
        <SessionExpiredBanner
          onLogin={onOpenLogin}
          notifyEnabled={status.settings.notify.enabled && status.settings.notify.configured}
        />
      ) : null}

      <div className="grid gap-4 lg:grid-cols-3">
        {/* 当前公网 IP */}
        <Card className="relative overflow-hidden p-5 sm:p-6 lg:col-span-2">
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -right-24 -top-24 h-64 w-64 rounded-full bg-accent/10 blur-3xl"
          />
          <div className="relative flex flex-wrap items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 text-sm font-medium text-ink-muted">
              <IconGlobe className="h-4 w-4" />
              当前公网 IP
            </h2>
            <StatusPill tone={syncMeta.tone} icon={syncMeta.icon}>
              {syncMeta.label}
            </StatusPill>
          </div>

          <div className="relative mt-4 min-h-[3.5rem]">
            {ips.length > 0 ? (
              <div className="flex flex-wrap items-baseline gap-x-5 gap-y-1">
                {ips.map((address, index) => (
                  <p
                    key={address}
                    className={`font-semibold tabular-nums tracking-tight text-ink ${
                      index === 0 ? "text-4xl sm:text-5xl" : "text-2xl"
                    }`}
                  >
                    {address}
                  </p>
                ))}
              </div>
            ) : (
              <p className="text-3xl font-semibold tracking-tight text-ink-faint sm:text-4xl">
                尚未获取
              </p>
            )}
          </div>

          {ip.check_ok === false && ip.check_error ? (
            <p className="relative mt-3 flex items-start gap-2 rounded-xl border border-warn/25 bg-warn/10 px-3 py-2 text-sm text-warn">
              <IconAlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <span className="[overflow-wrap:anywhere]">
                上次检测失败：{ip.check_error}。已保留上次结果。
              </span>
            </p>
          ) : null}

          <dl className="relative mt-5 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
            <MetaItem label="来源">
              {ip.source ? (
                <span className="block truncate" title={ip.source}>
                  {shortSource(ip.source)}
                </span>
              ) : (
                "—"
              )}
            </MetaItem>
            <MetaItem label="交叉验证">
              {ip.agreement > 1 ? `${ip.agreement} 个源一致` : ip.source ? "仅 1 个源" : "—"}
            </MetaItem>
            <MetaItem label="上次检测">
              <span title={formatClock(ip.last_check_at)}>{timeAgo(ip.last_check_at, nowSec)}</span>
            </MetaItem>
            <MetaItem label="下次检测">
              <span className="tabular-nums">{nextCheckText}</span>
            </MetaItem>
          </dl>

          <div className="relative mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-line pt-4 text-xs text-ink-muted">
            <span>
              {ip.last_update_at
                ? `上次同步：${timeAgo(ip.last_update_at, nowSec)}（${
                    ip.last_update_ok ? "全部成功" : "存在失败"
                  }）`
                : "尚未执行过可信 IP 同步"}
            </span>
            <button
              type="button"
              onClick={() => onNavigate("apps")}
              className="focus-ring inline-flex cursor-pointer items-center gap-1 rounded-lg text-xs font-medium text-ink-muted transition-colors hover:text-ink"
            >
              查看应用状态
              <IconArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </Card>

        {/* 登录会话 */}
        <Card className="flex flex-col p-5 sm:p-6">
          <div className="flex items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 text-sm font-medium text-ink-muted">
              <IconShieldCheck className="h-4 w-4" />
              登录会话
            </h2>
            <StatusPill tone={sessMeta.tone} icon={sessMeta.icon}>
              {sessMeta.label}
            </StatusPill>
          </div>

          <p className="mt-3 text-sm text-ink-muted">
            {session.status === "valid" && (
              <>
                会话有效，后台每{" "}
                <span className="font-medium text-ink">
                  {Math.round(status.settings.keepalive_interval / 60)} 分钟
                </span>{" "}
                自动保活一次。
              </>
            )}
            {session.status === "expired" &&
              "企业微信会话已过期，请重新扫码登录以恢复自动同步。"}
            {session.status === "unknown" && "检测到本地会话文件，等待下一次保活校验。"}
            {session.status === "none" && "尚未登录企业微信管理后台，扫码登录一次即可。"}
          </p>

          <dl className="mt-4 grid grid-cols-2 gap-2.5">
            <MetaItem label="上次保活">
              <span title={formatClock(session.keepalive_at)}>
                {timeAgo(session.keepalive_at, nowSec)}
              </span>
            </MetaItem>
            <MetaItem label="下次保活">
              <span className="tabular-nums">{nextKeepaliveText}</span>
            </MetaItem>
          </dl>

          <div className="mt-3 flex items-center gap-2 text-xs text-ink-faint">
            <IconActivity
              className={`h-3.5 w-3.5 ${session.status === "valid" ? "text-ok" : ""}`}
            />
            <span>
              {session.status === "valid" && "保活心跳正常"}
              {session.status === "expired" && "保活已中断"}
              {session.status === "unknown" && "等待首次心跳"}
              {session.status === "none" && "登录后开始心跳"}
            </span>
          </div>

          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-line bg-surface-raised px-3 py-2">
            <span className="flex items-center gap-1.5 text-xs text-ink-muted">
              <IconBell className="h-3.5 w-3.5" />
              企业微信通知
            </span>
            <span className="flex flex-wrap items-center justify-end gap-1.5">
              {notify.active ? (
                <StatusPill tone="info" icon={<IconSend className={SMALL} />}>
                  正在推送登录二维码（{notify.pushes}/{notify.max_qr_pushes}）
                </StatusPill>
              ) : (
                <StatusPill tone={notifyBadge.tone} icon={notifyBadge.icon}>
                  {notifyBadge.label}
                </StatusPill>
              )}
              {notify.callback_configured ? (
                <StatusPill tone="ok" icon={<IconCheckCircle className={SMALL} />}>
                  回调已配置
                </StatusPill>
              ) : null}
            </span>
          </div>

          {session.check_error ? (
            <p
              role="status"
              className="mt-3 flex items-start gap-1.5 rounded-xl border border-warn/25 bg-warn/10 px-3 py-2 text-xs text-warn"
            >
              <IconAlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span className="[overflow-wrap:anywhere]">
                上次保活校验未完成（页面加载过慢，暂未判定失效）：{session.check_error}
              </span>
            </p>
          ) : null}

          <div className="mt-auto space-y-2 pt-5">
            {confirmLogout ? (
              <div className="flex items-center gap-2">
                <Button
                  variant="danger"
                  size="sm"
                  onClick={handleLogout}
                  loading={loggingOut}
                  className="flex-1"
                >
                  确认退出
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setConfirmLogout(false)}
                  disabled={loggingOut}
                >
                  取消
                </Button>
              </div>
            ) : (
              <div className="flex items-center gap-2">
                <Button
                  variant={session.status === "valid" ? "secondary" : "primary"}
                  onClick={onOpenLogin}
                  icon={<IconQrCode className="h-4 w-4" />}
                  className="flex-1"
                >
                  {session.status === "valid"
                    ? "重新扫码"
                    : session.status === "none"
                      ? "扫码登录"
                      : "重新扫码登录"}
                </Button>
                {session.status !== "none" ? (
                  <Button
                    variant="ghost"
                    onClick={() => setConfirmLogout(true)}
                    icon={<IconLogOut className="h-4 w-4" />}
                    aria-label="退出企业微信登录"
                    className="shrink-0 px-3"
                  >
                    退出
                  </Button>
                ) : null}
              </div>
            )}
          </div>
        </Card>
      </div>

      {/* 应用状态 */}
      <section aria-labelledby="apps-section-title" className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h2 id="apps-section-title" className="text-base font-semibold tracking-tight text-ink">
              应用状态
            </h2>
            <p className="text-xs text-ink-muted">
              共 {summary.total} 个应用 · 启用 {summary.enabled} · 成功 {summary.ok} · 失败{" "}
              {summary.failed}
            </p>
          </div>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => onNavigate("apps")}
            icon={<IconApps className="h-4 w-4" />}
          >
            管理应用
            <IconArrowRight className="h-3.5 w-3.5" />
          </Button>
        </div>

        {apps === null ? (
          <div className="grid gap-3 md:grid-cols-2">
            {[0, 1, 2].map((index) => (
              <Skeleton key={index} className="h-28" />
            ))}
          </div>
        ) : apps.length === 0 ? (
          <Card>
            <EmptyState
              icon={<IconApps className="h-5 w-5" />}
              title="还没有配置应用"
              description="添加企业微信自建应用的 ID 或管理页地址，IP 变化时会自动把新 IP 合并进企业可信 IP。"
              action={
                <Button variant="primary" size="sm" onClick={() => onNavigate("apps")}>
                  添加应用
                </Button>
              }
            />
          </Card>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {apps.map((app) => {
              const meta = appStatusMeta(app.last_status);
              return (
                <Card
                  key={app.app_id}
                  className={`p-4 ${app.enabled ? "" : "opacity-60"}`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p
                        className={`truncate text-sm font-semibold tracking-tight ${
                          app.name ? "text-ink" : "text-ink-faint"
                        }`}
                        title={app.name || undefined}
                      >
                        {app.name || "未命名应用"}
                      </p>
                      <p className="mt-0.5 font-mono text-xs text-ink-muted">
                        应用编号：{app.app_id}
                      </p>
                    </div>
                    <StatusPill tone={meta.tone} icon={meta.icon}>
                      {meta.label}
                    </StatusPill>
                  </div>
                  <p className="mt-2 line-clamp-2 min-h-[2.5rem] text-xs leading-relaxed text-ink-muted [overflow-wrap:anywhere]">
                    {!app.enabled
                      ? "已停用，不参与自动更新"
                      : app.last_message || "尚未更新过可信 IP"}
                  </p>
                  <p className="mt-2 text-[11px] text-ink-faint">
                    {app.enabled
                      ? app.last_run_at
                        ? `最近尝试：${timeAgo(app.last_run_at, nowSec)}`
                        : "尚未执行更新"
                      : "已停用"}
                  </p>
                </Card>
              );
            })}
          </div>
        )}
      </section>

      {/* 最近事件 */}
      <section aria-labelledby="events-section-title">
        <Card className="p-5 sm:p-6">
          <div className="flex items-center justify-between gap-2">
            <h2
              id="events-section-title"
              className="flex items-center gap-2 text-base font-semibold tracking-tight text-ink"
            >
              <IconList className="h-4 w-4 text-ink-muted" />
              最近事件
            </h2>
            <Button variant="ghost" size="sm" onClick={() => onNavigate("events")}>
              查看全部
              <IconArrowRight className="h-3.5 w-3.5" />
            </Button>
          </div>
          {events === null ? (
            <div className="mt-4 space-y-3">
              <Skeleton className="h-12" />
              <Skeleton className="h-12" />
            </div>
          ) : events.length === 0 ? (
            <p className="py-6 text-center text-sm text-ink-muted">暂无事件记录。</p>
          ) : (
            <ul className="mt-2 divide-y divide-line">
              {events.slice(0, 5).map((event) => (
                <EventRow key={event.id} event={event} />
              ))}
            </ul>
          )}
        </Card>
      </section>

      {/* 供屏幕阅读器感知后台任务状态 */}
      <p className="sr-only" role="status" aria-live="polite">
        {running ? "后台定时任务运行中" : "后台定时任务未运行"}
      </p>
    </div>
  );
}
