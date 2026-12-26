import { useEffect, useState } from "react";

import { api, errorMessage } from "../api";
import { useToast } from "../components/Toast";
import { Button, Card, PageHeader, Toggle } from "../components/ui";
import { IconClock, IconRefresh, IconShieldCheck } from "../icons";
import type { StatusResponse } from "../types";

const IP_OPTIONS: Array<{ value: number; label: string }> = [
  { value: 60, label: "每 1 分钟" },
  { value: 120, label: "每 2 分钟" },
  { value: 180, label: "每 3 分钟（默认）" },
  { value: 300, label: "每 5 分钟" },
  { value: 600, label: "每 10 分钟" },
];

const KEEPALIVE_OPTIONS: Array<{ value: number; label: string }> = [
  { value: 120, label: "每 2 分钟" },
  { value: 300, label: "每 5 分钟（默认）" },
  { value: 600, label: "每 10 分钟" },
  { value: 900, label: "每 15 分钟" },
];

function withCurrent(
  options: Array<{ value: number; label: string }>,
  current: number,
): Array<{ value: number; label: string }> {
  if (options.some((item) => item.value === current)) return options;
  return [...options, { value: current, label: `每 ${current} 秒（当前）` }].sort(
    (a, b) => a.value - b.value,
  );
}

export function SettingsPage({
  status,
  onChanged,
}: {
  status: StatusResponse;
  onChanged: () => Promise<void>;
}) {
  const pushToast = useToast();
  const settings = status.settings;
  const [ipInterval, setIpInterval] = useState(settings.ip_check_interval);
  const [keepaliveInterval, setKeepaliveInterval] = useState(settings.keepalive_interval);
  const [autoUpdate, setAutoUpdate] = useState(settings.auto_update);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setIpInterval(settings.ip_check_interval);
    setKeepaliveInterval(settings.keepalive_interval);
    setAutoUpdate(settings.auto_update);
  }, [settings.ip_check_interval, settings.keepalive_interval, settings.auto_update]);

  const dirty =
    ipInterval !== settings.ip_check_interval ||
    keepaliveInterval !== settings.keepalive_interval ||
    autoUpdate !== settings.auto_update;

  const handleSave = async () => {
    setSaving(true);
    try {
      await api.updateSettings({
        ip_check_interval: ipInterval,
        keepalive_interval: keepaliveInterval,
        auto_update: autoUpdate,
      });
      pushToast("success", "设置已保存，新的定时间隔已生效");
      await onChanged();
    } catch (err) {
      pushToast("error", errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const selectClass =
    "focus-ring h-11 w-full cursor-pointer rounded-xl border border-line bg-surface-raised px-3 pr-8 text-sm text-ink";

  return (
    <div className="space-y-6">
      <PageHeader
        title="设置"
        description="调整 IP 检测与 Cookie 保活的定时间隔，修改后立即生效并持久化保存"
      />

      <Card className="p-5 sm:p-6">
        <h2 className="flex items-center gap-2 text-base font-semibold tracking-tight text-ink">
          <IconClock className="h-4 w-4 text-ink-muted" />
          IP 检测与更新
        </h2>
        <div className="mt-5 grid gap-5 sm:grid-cols-2">
          <div className="space-y-1.5">
            <label htmlFor="ip-interval" className="block text-sm font-medium text-ink">
              IP 检测间隔
            </label>
            <select
              id="ip-interval"
              value={ipInterval}
              onChange={(event) => setIpInterval(Number(event.target.value))}
              className={selectClass}
            >
              {withCurrent(IP_OPTIONS, ipInterval).map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
            <p className="text-xs text-ink-muted">定期查询本机公网出口 IP 并交叉验证。</p>
          </div>
          <div className="space-y-1.5">
            <p className="block text-sm font-medium text-ink">可信 IP 上限</p>
            <div className="flex h-11 items-center rounded-xl border border-line bg-surface-raised px-3 text-sm text-ink">
              最多 {settings.trusted_ip_limit} 个
            </div>
            <p className="text-xs text-ink-muted">
              由环境变量{" "}
              <code className="rounded bg-ink/5 px-1 py-0.5 font-mono text-[11px]">
                WECHATIP_TRUSTED_IP_LIMIT
              </code>{" "}
              配置；超出时自动淘汰最旧的 IP。
            </p>
          </div>
        </div>

        <div className="mt-5 flex items-start justify-between gap-4 rounded-2xl border border-line bg-surface-raised p-4">
          <div className="space-y-0.5">
            <p className="text-sm font-medium text-ink">
              检测到 IP 变化后自动更新可信 IP
            </p>
            <p className="text-xs text-ink-muted">
              关闭后仅记录检测到的 IP，需手动点击「立即更新可信 IP」才会写入企业微信。
            </p>
          </div>
          <Toggle
            checked={autoUpdate}
            onChange={setAutoUpdate}
            label="检测到 IP 变化后自动更新可信 IP"
            disabled={saving}
          />
        </div>
      </Card>

      <Card className="p-5 sm:p-6">
        <h2 className="flex items-center gap-2 text-base font-semibold tracking-tight text-ink">
          <IconShieldCheck className="h-4 w-4 text-ink-muted" />
          会话保活
        </h2>
        <div className="mt-5 max-w-sm space-y-1.5">
          <label htmlFor="keepalive-interval" className="block text-sm font-medium text-ink">
            Cookie 保活间隔
          </label>
          <select
            id="keepalive-interval"
            value={keepaliveInterval}
            onChange={(event) => setKeepaliveInterval(Number(event.target.value))}
            className={selectClass}
          >
            {withCurrent(KEEPALIVE_OPTIONS, keepaliveInterval).map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
          <p className="text-xs text-ink-muted">
            定期用已保存的会话访问管理后台以维持登录；每次访问后会把最新的 Cookie
            落盘保存。
          </p>
        </div>
      </Card>

      <div className="flex flex-wrap items-center gap-3">
        <Button
          variant={dirty ? "primary" : "secondary"}
          onClick={handleSave}
          loading={saving}
          disabled={!dirty}
          icon={<IconRefresh className="h-4 w-4" />}
        >
          保存设置
        </Button>
        <span className="text-xs text-ink-muted" role="status" aria-live="polite">
          {dirty ? "有未保存的修改" : "当前设置已生效"}
        </span>
      </div>

      <div className="rounded-2xl border border-line bg-surface/60 p-4 text-xs leading-relaxed text-ink-muted">
        <p className="font-medium text-ink">部署提示</p>
        <p className="mt-1">
          端口与数据目录等基础配置通过 docker-compose.yml 的环境变量设置（默认端口 8723，数据目录
          /app/data）。页面本身没有登录鉴权，请只在可信内网中访问，不要直接暴露到公网。
        </p>
      </div>
    </div>
  );
}
