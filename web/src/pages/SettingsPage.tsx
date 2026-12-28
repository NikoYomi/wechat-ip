import { useEffect, useState, type FormEvent, type ReactNode } from "react";

import { api, errorMessage, type NotifyTestResult, type SettingsPatch } from "../api";
import { useToast } from "../components/Toast";
import { Button, InlineError, PageHeader, StatusPill, Toggle, type Tone } from "../components/ui";
import { validatePasswordChange, validateUsername } from "../authValidation";
import { formatDateTime } from "../format";
import { buildCallbackUrl, validateCallbackInputs } from "../notifyValidation";
import {
  IconAlertTriangle,
  IconArrowUp,
  IconBell,
  IconCheck,
  IconCheckCircle,
  IconClock,
  IconCopy,
  IconEye,
  IconEyeOff,
  IconInfo,
  IconLock,
  IconLogOut,
  IconRefresh,
  IconSend,
  IconShieldCheck,
  IconUser,
} from "../icons";
import type { NotifySettingsInfo, StatusResponse, VersionInfo } from "../types";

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

type SettingsTab = "account" | "ip" | "notify" | "about";

const TABS: Array<{ id: SettingsTab; label: string }> = [
  { id: "account", label: "账号与安全" },
  { id: "ip", label: "IP 检测与更新" },
  { id: "notify", label: "企业微信通知" },
  { id: "about", label: "关于与版本" },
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

interface NotifyFormState {
  enabled: boolean;
  corpid: string;
  agentId: string;
  secret: string;
  touser: string;
  callbackToken: string;
  callbackAesKey: string;
  notifyOnIpUpdate: boolean;
}

function notifyFormFrom(notify: NotifySettingsInfo): NotifyFormState {
  return {
    enabled: notify.enabled,
    corpid: notify.corpid,
    agentId: notify.agent_id != null ? String(notify.agent_id) : "",
    secret: "",
    touser: notify.touser,
    callbackToken: "",
    callbackAesKey: "",
    notifyOnIpUpdate: notify.notify_on_ip_update,
  };
}

function notifyStatusMeta(notify: NotifySettingsInfo): {
  label: string;
  tone: Tone;
  icon: ReactNode;
} {
  if (notify.active) {
    return {
      label: `推送登录二维码中（${notify.pushes}/${notify.max_qr_pushes}）`,
      tone: "info",
      icon: <IconSend className="h-3.5 w-3.5" />,
    };
  }
  if (notify.enabled && notify.configured) {
    return { label: "已启用", tone: "ok", icon: <IconCheckCircle className="h-3.5 w-3.5" /> };
  }
  if (notify.enabled && !notify.configured) {
    return {
      label: "配置不完整",
      tone: "warn",
      icon: <IconAlertTriangle className="h-3.5 w-3.5" />,
    };
  }
  if (notify.configured) {
    return { label: "已配置，未启用", tone: "neutral", icon: <IconInfo className="h-3.5 w-3.5" /> };
  }
  return { label: "未配置", tone: "neutral", icon: <IconInfo className="h-3.5 w-3.5" /> };
}

function SwitchRow({
  title,
  checked,
  onChange,
  label,
  disabled,
}: {
  title: string;
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <div className="flex items-center justify-between gap-4 py-3">
      <p className="text-sm font-medium text-ink">{title}</p>
      <Toggle checked={checked} onChange={onChange} label={label} disabled={disabled} />
    </div>
  );
}

function Field({
  label,
  htmlFor,
  children,
  className = "",
}: {
  label: string;
  htmlFor: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={`space-y-1.5 ${className}`}>
      <label htmlFor={htmlFor} className="block text-xs font-medium text-ink-muted">
        {label}
      </label>
      {children}
    </div>
  );
}

export function SettingsPage({
  status,
  onChanged,
  versionInfo,
  versionLoading,
  onCheckVersion,
  username,
  onLogoutAuth,
  onUsernameChanged,
}: {
  status: StatusResponse;
  onChanged: () => Promise<void>;
  versionInfo: VersionInfo | null;
  versionLoading: boolean;
  onCheckVersion: (force?: boolean) => Promise<void>;
  username: string;
  onLogoutAuth: () => void;
  onUsernameChanged: (username: string) => void;
}) {
  const pushToast = useToast();
  const settings = status.settings;
  const notify = settings.notify;

  const [activeTab, setActiveTab] = useState<SettingsTab>("account");

  const [ipInterval, setIpInterval] = useState(settings.ip_check_interval);
  const [keepaliveInterval, setKeepaliveInterval] = useState(settings.keepalive_interval);
  const [autoUpdate, setAutoUpdate] = useState(settings.auto_update);
  const [notifyForm, setNotifyForm] = useState<NotifyFormState>(() => notifyFormFrom(notify));
  const [notifyExpanded, setNotifyExpanded] = useState(false);
  const [showSecret, setShowSecret] = useState(false);
  const [showCallbackSecrets, setShowCallbackSecrets] = useState(false);
  const [callbackError, setCallbackError] = useState<string | null>(null);
  const [copiedCallbackUrl, setCopiedCallbackUrl] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<NotifyTestResult | null>(null);

  // 账号与安全
  const [editingUsername, setEditingUsername] = useState(false);
  const [usernameInput, setUsernameInput] = useState(username);
  const [usernameSaving, setUsernameSaving] = useState(false);
  const [usernameError, setUsernameError] = useState<string | null>(null);
  const [pwOpen, setPwOpen] = useState(false);
  const [pwCurrent, setPwCurrent] = useState("");
  const [pwNew, setPwNew] = useState("");
  const [pwConfirm, setPwConfirm] = useState("");
  const [showNewPassword, setShowNewPassword] = useState(false);
  const [pwSaving, setPwSaving] = useState(false);
  const [pwError, setPwError] = useState<string | null>(null);
  const [pwSuccess, setPwSuccess] = useState<string | null>(null);

  useEffect(() => {
    setUsernameInput(username);
  }, [username]);

  const handleUsernameSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const next = usernameInput.trim();
    const invalid = validateUsername(next);
    if (invalid) {
      setUsernameError(invalid);
      return;
    }
    if (next === username) {
      setEditingUsername(false);
      setUsernameError(null);
      return;
    }
    setUsernameSaving(true);
    setUsernameError(null);
    try {
      const res = await api.updateUsername(next);
      onUsernameChanged(res.username);
      setEditingUsername(false);
      pushToast("success", res.message || "用户名已修改");
    } catch (err) {
      setUsernameError(errorMessage(err));
    } finally {
      setUsernameSaving(false);
    }
  };

  const handlePasswordSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const invalid = validatePasswordChange(pwCurrent, pwNew, pwConfirm);
    if (invalid) {
      setPwError(invalid);
      setPwSuccess(null);
      return;
    }
    setPwSaving(true);
    setPwError(null);
    setPwSuccess(null);
    try {
      const res = await api.changePassword({
        current_password: pwCurrent,
        new_password: pwNew,
        confirm_password: pwConfirm,
      });
      setPwCurrent("");
      setPwNew("");
      setPwConfirm("");
      setShowNewPassword(false);
      setPwSuccess(res.message || "密码已修改，当前会话保持登录，其它已登录会话已失效");
      pushToast("success", "密码已修改");
    } catch (err) {
      setPwError(errorMessage(err));
    } finally {
      setPwSaving(false);
    }
  };

  useEffect(() => {
    setIpInterval(settings.ip_check_interval);
    setKeepaliveInterval(settings.keepalive_interval);
    setAutoUpdate(settings.auto_update);
  }, [settings.ip_check_interval, settings.keepalive_interval, settings.auto_update]);

  useEffect(() => {
    // 保存/刷新后以服务端已保存的通知配置为准；Secret / 回调密钥输入框始终清空（不回显）
    setNotifyForm(notifyFormFrom(notify));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    notify.enabled,
    notify.corpid,
    notify.agent_id,
    notify.touser,
    notify.has_callback_token,
    notify.has_callback_aes_key,
    notify.callback_configured,
    notify.notify_on_ip_update,
  ]);

  const intervalDirty =
    ipInterval !== settings.ip_check_interval ||
    keepaliveInterval !== settings.keepalive_interval ||
    autoUpdate !== settings.auto_update;

  const savedAgentId = notify.agent_id != null ? String(notify.agent_id) : "";
  const notifyDirty =
    notifyForm.enabled !== notify.enabled ||
    notifyForm.corpid.trim() !== notify.corpid ||
    notifyForm.agentId.trim() !== savedAgentId ||
    notifyForm.touser.trim() !== notify.touser ||
    notifyForm.secret.trim() !== "" ||
    notifyForm.callbackToken.trim() !== "" ||
    notifyForm.callbackAesKey.trim() !== "" ||
    notifyForm.notifyOnIpUpdate !== notify.notify_on_ip_update;

  const dirty = intervalDirty || notifyDirty;
  const notifyCollapsed = notify.enabled && notify.configured && !notifyExpanded;

  const updateNotifyForm = (patch: Partial<NotifyFormState>) => {
    setNotifyForm((prev) => ({ ...prev, ...patch }));
    setTestResult(null);
    if ("callbackToken" in patch || "callbackAesKey" in patch) {
      setCallbackError(null);
    }
  };

  const handleSave = async () => {
    if (notifyDirty) {
      const invalid = validateCallbackInputs(
        notifyForm.callbackToken,
        notifyForm.callbackAesKey,
        {
          hasToken: notify.has_callback_token,
          hasAesKey: notify.has_callback_aes_key,
        },
      );
      if (invalid) {
        setCallbackError(invalid);
        pushToast("error", invalid);
        return;
      }
    }
    setSaving(true);
    try {
      const payload: SettingsPatch = {};
      if (intervalDirty) {
        payload.ip_check_interval = ipInterval;
        payload.keepalive_interval = keepaliveInterval;
        payload.auto_update = autoUpdate;
      }
      if (notifyDirty) {
        // 只发送与已保存值不同的字段（Secret / 回调密钥始终只写不读）
        const patch: NonNullable<SettingsPatch["notify"]> = {};
        if (notifyForm.enabled !== notify.enabled) patch.enabled = notifyForm.enabled;
        if (notifyForm.corpid.trim() !== notify.corpid) patch.corpid = notifyForm.corpid.trim();
        if (notifyForm.agentId.trim() !== savedAgentId) {
          patch.agent_id = notifyForm.agentId.trim();
        }
        if (notifyForm.touser.trim() !== notify.touser) patch.touser = notifyForm.touser.trim();
        if (notifyForm.notifyOnIpUpdate !== notify.notify_on_ip_update) {
          patch.notify_on_ip_update = notifyForm.notifyOnIpUpdate;
        }
        const secret = notifyForm.secret.trim();
        if (secret) patch.secret = secret;
        const callbackToken = notifyForm.callbackToken.trim();
        const callbackAesKey = notifyForm.callbackAesKey.trim();
        if (callbackToken) patch.callback_token = callbackToken;
        if (callbackAesKey) patch.callback_aes_key = callbackAesKey;
        payload.notify = patch;
      }
      await api.updateSettings(payload);
      setNotifyForm((prev) => ({
        ...prev,
        secret: "",
        callbackToken: "",
        callbackAesKey: "",
      }));
      setShowSecret(false);
      setShowCallbackSecrets(false);
      setCallbackError(null);
      setTestResult(null);
      setNotifyExpanded(false);
      pushToast("success", "设置已保存，新配置已生效");
      await onChanged();
    } catch (err) {
      pushToast("error", errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const handleTestNotify = async () => {
    if (notifyDirty) {
      pushToast("info", "请先保存通知设置，再发送测试消息");
      return;
    }
    setTesting(true);
    setTestResult(null);
    try {
      const result = await api.testNotify();
      setTestResult(result);
      pushToast(result.ok ? "success" : "error", result.ok ? "测试消息已发送" : result.message);
      await onChanged();
    } catch (err) {
      const message = errorMessage(err);
      setTestResult({ ok: false, message });
      pushToast("error", message);
    } finally {
      setTesting(false);
    }
  };

  const notifyBadge = notifyStatusMeta(notify);
  const callbackUrl = buildCallbackUrl("", window.location.origin, settings.server);

  const handleCopyCallbackUrl = async () => {
    const markCopied = () => {
      setCopiedCallbackUrl(true);
      pushToast("success", "回调地址已复制");
      window.setTimeout(() => setCopiedCallbackUrl(false), 2000);
    };
    try {
      if (!navigator.clipboard?.writeText) throw new Error("clipboard unavailable");
      await navigator.clipboard.writeText(callbackUrl);
      markCopied();
      return;
    } catch {
      // 非安全上下文或未授权剪贴板：退回旧式复制
    }
    try {
      const helper = document.createElement("textarea");
      helper.value = callbackUrl;
      helper.setAttribute("readonly", "");
      helper.style.position = "fixed";
      helper.style.opacity = "0";
      document.body.appendChild(helper);
      helper.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(helper);
      if (!ok) throw new Error("copy failed");
      markCopied();
    } catch {
      pushToast("error", "复制失败，请手动选择回调地址复制");
    }
  };

  const saveBar = (
    <div className="flex flex-wrap items-center justify-end gap-3">
      <span className="text-xs text-ink-muted" role="status" aria-live="polite">
        {dirty ? "有未保存的修改" : "当前设置已生效"}
      </span>
      <Button
        variant={dirty ? "primary" : "secondary"}
        onClick={handleSave}
        loading={saving}
        disabled={!dirty}
        icon={<IconRefresh className="h-4 w-4" />}
      >
        保存设置
      </Button>
    </div>
  );

  return (
    <div>
      <PageHeader title="设置" />

      <div
        role="tablist"
        aria-label="设置分类"
        className="flex gap-4 overflow-x-auto border-b border-line sm:gap-6"
      >
        {TABS.map((item) => {
          const selected = activeTab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => setActiveTab(item.id)}
              className={`focus-ring -mb-px h-11 shrink-0 cursor-pointer whitespace-nowrap border-b-2 px-0.5 text-[13px] font-medium transition-colors sm:text-sm ${
                selected
                  ? "border-accent text-ink"
                  : "border-transparent text-ink-muted hover:text-ink"
              }`}
            >
              {item.label}
            </button>
          );
        })}
      </div>

      <div className="mt-7">
        {activeTab === "account" ? (
          <section aria-label="账号与安全">
            <h2 className="flex items-center gap-2 text-base font-semibold tracking-tight text-ink">
              <IconUser className="h-4 w-4 text-ink-muted" />
              账号与安全
            </h2>

            <div className="mt-4 divide-y divide-line border-y border-line">
              <div className="flex flex-col gap-2 py-4 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
                <p className="text-sm font-medium text-ink">当前用户名</p>
                {editingUsername ? (
                  <form
                    onSubmit={handleUsernameSubmit}
                    className="w-full space-y-2 sm:w-[22rem]"
                    noValidate
                  >
                    <input
                      id="account-username"
                      name="username"
                      type="text"
                      autoComplete="off"
                      spellCheck={false}
                      value={usernameInput}
                      onChange={(event) => {
                        setUsernameInput(event.target.value);
                        setUsernameError(null);
                      }}
                      aria-label="新用户名"
                      className="input"
                    />
                    <div className="flex flex-wrap items-center justify-end gap-1.5">
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        disabled={usernameSaving}
                        onClick={() => {
                          setEditingUsername(false);
                          setUsernameInput(username);
                          setUsernameError(null);
                        }}
                      >
                        取消
                      </Button>
                      <Button
                        type="submit"
                        variant="primary"
                        size="sm"
                        loading={usernameSaving}
                        disabled={usernameSaving}
                      >
                        保存用户名
                      </Button>
                    </div>
                    {usernameError ? <InlineError>{usernameError}</InlineError> : null}
                  </form>
                ) : (
                  <div className="flex items-center gap-1.5">
                    <span className="text-sm font-medium text-ink">{username}</span>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setUsernameInput(username);
                        setUsernameError(null);
                        setEditingUsername(true);
                      }}
                      icon={<IconShieldCheck className="h-4 w-4" />}
                    >
                      编辑
                    </Button>
                  </div>
                )}
              </div>

              <div className="flex flex-col gap-2 py-4 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
                <p className="text-sm font-medium text-ink">登录操作</p>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => {
                      setPwOpen((prev) => !prev);
                      setPwError(null);
                      setPwSuccess(null);
                    }}
                    icon={<IconLock className="h-4 w-4" />}
                  >
                    {pwOpen ? "收起修改密码" : "修改密码"}
                  </Button>
                  <Button
                    variant="danger"
                    size="sm"
                    onClick={onLogoutAuth}
                    icon={<IconLogOut className="h-4 w-4" />}
                  >
                    退出当前登录
                  </Button>
                </div>
              </div>
            </div>

            {pwOpen ? (
              <form onSubmit={handlePasswordSubmit} className="space-y-4 border-b border-line py-5" noValidate>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="flex items-center gap-2 text-sm font-semibold text-ink">
                    <IconLock className="h-4 w-4 text-ink-muted" />
                    修改登录密码
                  </h3>
                  <button
                    type="button"
                    onClick={() => {
                      setShowNewPassword((prev) => !prev);
                      setPwError(null);
                      setPwSuccess(null);
                    }}
                    aria-label={showNewPassword ? "隐藏新密码" : "显示新密码"}
                    aria-pressed={showNewPassword}
                    className="focus-ring inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-lg px-2.5 text-xs text-ink-muted transition-colors hover:bg-ink/6 hover:text-ink"
                  >
                    {showNewPassword ? (
                      <IconEyeOff className="h-4 w-4" />
                    ) : (
                      <IconEye className="h-4 w-4" />
                    )}
                    {showNewPassword ? "隐藏密码" : "显示密码"}
                  </button>
                </div>
                <div className="grid gap-4 sm:grid-cols-3">
                  <Field label="当前密码" htmlFor="pw-current">
                    <input
                      id="pw-current"
                      name="current_password"
                      type={showNewPassword ? "text" : "password"}
                      autoComplete="current-password"
                      spellCheck={false}
                      placeholder="请输入当前密码"
                      value={pwCurrent}
                      onChange={(event) => {
                        setPwCurrent(event.target.value);
                        setPwError(null);
                        setPwSuccess(null);
                      }}
                      className="input"
                    />
                  </Field>
                  <Field label="新密码" htmlFor="pw-new">
                    <input
                      id="pw-new"
                      name="new_password"
                      type={showNewPassword ? "text" : "password"}
                      autoComplete="new-password"
                      spellCheck={false}
                      placeholder="至少 8 位"
                      value={pwNew}
                      onChange={(event) => {
                        setPwNew(event.target.value);
                        setPwError(null);
                        setPwSuccess(null);
                      }}
                      className="input"
                    />
                  </Field>
                  <Field label="确认新密码" htmlFor="pw-confirm">
                    <input
                      id="pw-confirm"
                      name="confirm_password"
                      type={showNewPassword ? "text" : "password"}
                      autoComplete="new-password"
                      spellCheck={false}
                      placeholder="再次输入新密码"
                      value={pwConfirm}
                      onChange={(event) => {
                        setPwConfirm(event.target.value);
                        setPwError(null);
                        setPwSuccess(null);
                      }}
                      className="input"
                    />
                  </Field>
                </div>
                {pwError ? <InlineError>{pwError}</InlineError> : null}
                {pwSuccess ? (
                  <div
                    role="status"
                    aria-live="polite"
                    className="flex items-start gap-2 rounded-lg bg-ok/10 px-3 py-2 text-sm text-ok"
                  >
                    <IconCheckCircle className="mt-0.5 h-4 w-4 shrink-0" />
                    <span className="[overflow-wrap:anywhere]">{pwSuccess}</span>
                  </div>
                ) : null}
                <div className="flex justify-end">
                  <Button
                    type="submit"
                    variant="primary"
                    loading={pwSaving}
                    disabled={pwSaving || (!pwCurrent && !pwNew && !pwConfirm)}
                    icon={<IconLock className="h-4 w-4" />}
                  >
                    保存新密码
                  </Button>
                </div>
              </form>
            ) : null}
          </section>
        ) : null}

        {activeTab === "ip" ? (
          <section aria-label="IP 检测与更新">
            <h2 className="flex items-center gap-2 text-base font-semibold tracking-tight text-ink">
              <IconClock className="h-4 w-4 text-ink-muted" />
              IP 检测与更新
            </h2>
            <div className="mt-4 divide-y divide-line border-y border-line">
              <div className="flex flex-col gap-2 py-4 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
                <label htmlFor="ip-interval" className="text-sm font-medium text-ink">
                  IP 检测间隔
                </label>
                <select
                  id="ip-interval"
                  value={ipInterval}
                  onChange={(event) => setIpInterval(Number(event.target.value))}
                  className="input cursor-pointer sm:w-[18rem]"
                >
                  {withCurrent(IP_OPTIONS, ipInterval).map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex flex-col gap-2 py-4 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
                <label htmlFor="keepalive-interval" className="text-sm font-medium text-ink">
                  Cookie 保活间隔
                </label>
                <select
                  id="keepalive-interval"
                  value={keepaliveInterval}
                  onChange={(event) => setKeepaliveInterval(Number(event.target.value))}
                  className="input cursor-pointer sm:w-[18rem]"
                >
                  {withCurrent(KEEPALIVE_OPTIONS, keepaliveInterval).map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </div>
              <SwitchRow
                title="自动更新可信 IP"
                checked={autoUpdate}
                onChange={setAutoUpdate}
                label="自动更新可信 IP"
                disabled={saving}
              />
            </div>
            <div className="mt-6">{saveBar}</div>
          </section>
        ) : null}

        {activeTab === "notify" ? (
          <section aria-label="企业微信通知" className="space-y-6">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <h2 className="flex items-center gap-2 text-base font-semibold tracking-tight text-ink">
                <IconBell className="h-4 w-4 text-ink-muted" />
                企业微信通知
              </h2>
              <div className="flex flex-wrap items-center gap-2">
                <StatusPill tone={notifyBadge.tone} icon={notifyBadge.icon}>
                  {notifyBadge.label}
                </StatusPill>
                <StatusPill
                  tone={notify.callback_configured ? "ok" : "neutral"}
                  icon={
                    notify.callback_configured ? (
                      <IconCheckCircle className="h-3.5 w-3.5" />
                    ) : (
                      <IconInfo className="h-3.5 w-3.5" />
                    )
                  }
                >
                  {notify.callback_configured ? "回调已配置" : "回调未配置"}
                </StatusPill>
              </div>
            </div>

            <div className="divide-y divide-line border-y border-line">
              <SwitchRow
                title="启用/关闭微信通知"
                checked={notifyForm.enabled}
                onChange={(next) => updateNotifyForm({ enabled: next })}
                label="启用/关闭微信通知"
                disabled={saving}
              />
              <SwitchRow
                title="开启更新IP通知"
                checked={notifyForm.notifyOnIpUpdate}
                onChange={(next) => updateNotifyForm({ notifyOnIpUpdate: next })}
                label="开启更新IP通知"
                disabled={saving}
              />
            </div>

            {notifyCollapsed ? (
              <div className="flex justify-end">
                <Button
                  variant="secondary"
                  onClick={() => setNotifyExpanded(true)}
                  icon={<IconBell className="h-4 w-4" />}
                >
                  修改配置
                </Button>
              </div>
            ) : (
              <div className="space-y-6">
                {notify.enabled && notify.configured ? (
                  <div className="flex justify-end">
                    <Button variant="ghost" size="sm" onClick={() => setNotifyExpanded(false)}>
                      收起配置
                    </Button>
                  </div>
                ) : null}

                <div className="grid gap-x-6 gap-y-5 sm:grid-cols-2">
                  <Field label="企业ID（corpid）" htmlFor="notify-corpid">
                    <input
                      id="notify-corpid"
                      name="corpid"
                      type="text"
                      autoComplete="off"
                      spellCheck={false}
                      placeholder="ww…，在「我的企业」页面底部查看"
                      value={notifyForm.corpid}
                      onChange={(event) => updateNotifyForm({ corpid: event.target.value })}
                      className="input"
                    />
                  </Field>
                  <Field label="应用 AgentId" htmlFor="notify-agent-id">
                    <input
                      id="notify-agent-id"
                      name="agent_id"
                      type="text"
                      inputMode="numeric"
                      autoComplete="off"
                      placeholder="用于发送通知的自建应用 ID，如 1000002"
                      value={notifyForm.agentId}
                      onChange={(event) => updateNotifyForm({ agentId: event.target.value })}
                      className="input"
                    />
                  </Field>
                  <Field label="应用 Secret" htmlFor="notify-secret">
                    <div className="relative">
                      <input
                        id="notify-secret"
                        name="secret"
                        type={showSecret ? "text" : "password"}
                        autoComplete="new-password"
                        spellCheck={false}
                        placeholder={
                          notify.has_secret
                            ? "已配置，留空保持不变（只写不读）"
                            : "只写不读，填入应用 Secret"
                        }
                        value={notifyForm.secret}
                        onChange={(event) => updateNotifyForm({ secret: event.target.value })}
                        className="input pr-12"
                      />
                      <button
                        type="button"
                        onClick={() => setShowSecret((prev) => !prev)}
                        aria-label={showSecret ? "隐藏 Secret" : "显示 Secret"}
                        aria-pressed={showSecret}
                        className="focus-ring absolute right-1 top-1/2 inline-flex h-10 w-10 -translate-y-1/2 cursor-pointer items-center justify-center rounded-lg text-ink-muted transition-colors hover:bg-ink/6 hover:text-ink"
                      >
                        {showSecret ? <IconEyeOff className="h-4 w-4" /> : <IconEye className="h-4 w-4" />}
                      </button>
                    </div>
                  </Field>
                  <Field label="接收人（touser）" htmlFor="notify-touser">
                    <input
                      id="notify-touser"
                      name="touser"
                      type="text"
                      autoComplete="off"
                      spellCheck={false}
                      placeholder="多个成员用 | 分隔；@all 表示全部可见成员"
                      value={notifyForm.touser}
                      onChange={(event) => updateNotifyForm({ touser: event.target.value })}
                      className="input"
                    />
                  </Field>
                </div>

                <div className="space-y-5 border-t border-line pt-6">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold text-ink">短信验证码回调（可选）</h3>
                    <button
                      type="button"
                      onClick={() => setShowCallbackSecrets((prev) => !prev)}
                      aria-label={showCallbackSecrets ? "隐藏回调密钥" : "显示回调密钥"}
                      aria-pressed={showCallbackSecrets}
                      className="focus-ring inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-lg px-2.5 text-xs text-ink-muted transition-colors hover:bg-ink/6 hover:text-ink"
                    >
                      {showCallbackSecrets ? (
                        <IconEyeOff className="h-4 w-4" />
                      ) : (
                        <IconEye className="h-4 w-4" />
                      )}
                      {showCallbackSecrets ? "隐藏密钥" : "显示密钥"}
                    </button>
                  </div>

                  <Field label="回调地址" htmlFor="notify-callback-url">
                    <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                      <input
                        id="notify-callback-url"
                        name="callback_url"
                        type="text"
                        readOnly
                        placeholder="企业微信后台「接收消息 → 设置 API 接收」的 URL 填此地址"
                        value={callbackUrl}
                        onFocus={(event) => event.currentTarget.select()}
                        className="input min-w-0 flex-1 font-mono text-xs sm:text-sm"
                      />
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => void handleCopyCallbackUrl()}
                        icon={
                          copiedCallbackUrl ? (
                            <IconCheck className="h-4 w-4" />
                          ) : (
                            <IconCopy className="h-4 w-4" />
                          )
                        }
                        className="shrink-0"
                      >
                        {copiedCallbackUrl ? "已复制" : "复制回调地址"}
                      </Button>
                    </div>
                  </Field>

                  <div className="grid gap-x-6 gap-y-5 sm:grid-cols-2">
                    <Field label="回调 Token" htmlFor="notify-callback-token">
                      <input
                        id="notify-callback-token"
                        name="callback_token"
                        type={showCallbackSecrets ? "text" : "password"}
                        autoComplete="new-password"
                        spellCheck={false}
                        placeholder={
                          notify.has_callback_token
                            ? "已配置，留空保持不变（只写不读）"
                            : "只写不读，企业微信后台设置的 Token（字母数字）"
                        }
                        value={notifyForm.callbackToken}
                        onChange={(event) => updateNotifyForm({ callbackToken: event.target.value })}
                        className="input"
                      />
                    </Field>
                    <Field label="回调 EncodingAESKey" htmlFor="notify-callback-aes-key">
                      <input
                        id="notify-callback-aes-key"
                        name="callback_aes_key"
                        type={showCallbackSecrets ? "text" : "password"}
                        autoComplete="new-password"
                        spellCheck={false}
                        placeholder={
                          notify.has_callback_aes_key
                            ? "已配置，留空保持不变（只写不读）"
                            : "43 位 Base64 字符（只写不读）"
                        }
                        value={notifyForm.callbackAesKey}
                        onChange={(event) => updateNotifyForm({ callbackAesKey: event.target.value })}
                        className="input"
                      />
                    </Field>
                  </div>

                  {callbackError ? <InlineError>{callbackError}</InlineError> : null}
                </div>

                <div className="flex flex-wrap items-center justify-end gap-3">
                  {notifyDirty ? (
                    <span className="text-xs text-ink-muted">
                      通知设置有未保存的修改，保存后才能发送测试消息
                    </span>
                  ) : null}
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => void handleTestNotify()}
                    loading={testing}
                    disabled={saving || testing}
                    icon={<IconSend className="h-4 w-4" />}
                  >
                    发送测试消息
                  </Button>
                </div>
                {testResult ? (
                  <div
                    role={testResult.ok ? "status" : "alert"}
                    className={`flex items-start gap-2 rounded-lg px-3 py-2 text-sm ${
                      testResult.ok ? "bg-ok/10 text-ok" : "bg-danger/10 text-danger"
                    }`}
                  >
                    {testResult.ok ? (
                      <IconCheckCircle className="mt-0.5 h-4 w-4 shrink-0" />
                    ) : (
                      <IconAlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                    )}
                    <span className="[overflow-wrap:anywhere]">
                      {testResult.ok ? "测试消息已发送，请在企业微信中查看。" : testResult.message}
                    </span>
                  </div>
                ) : null}
              </div>
            )}
            <div>{saveBar}</div>
          </section>
        ) : null}

        {activeTab === "about" ? (
          <section aria-label="关于与版本" className="space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="flex items-center gap-2 text-base font-semibold tracking-tight text-ink">
                <IconInfo className="h-4 w-4 text-ink-muted" />
                关于与版本
              </h2>
              <StatusPill tone="neutral">v{versionInfo?.current || "…"}</StatusPill>
            </div>
            <p className="text-sm text-ink-muted">
              WeChatIP · 企业微信可信 IP 自动维护工具 · MIT License
            </p>

            <div className="flex flex-wrap items-center justify-end gap-2">
              <a
                href="https://github.com/NikoYomi/wechat-ip"
                target="_blank"
                rel="noopener noreferrer"
                className="focus-ring inline-flex h-11 items-center rounded-lg px-2.5 text-xs text-ink-muted underline-offset-2 transition-colors hover:text-ink hover:underline sm:h-9"
              >
                项目主页
              </a>
              <a
                href="https://github.com/NikoYomi/wechat-ip/releases"
                target="_blank"
                rel="noopener noreferrer"
                className="focus-ring inline-flex h-11 items-center rounded-lg px-2.5 text-xs text-ink-muted underline-offset-2 transition-colors hover:text-ink hover:underline sm:h-9"
              >
                Releases
              </a>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => void onCheckVersion(true)}
                loading={versionLoading}
                disabled={versionLoading}
                icon={<IconRefresh className="h-4 w-4" />}
              >
                检查更新
              </Button>
            </div>

            <div role="status" aria-live="polite">
              {versionInfo?.error ? (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-lg bg-danger/10 px-3 py-2 text-sm text-danger"
                >
                  <IconAlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span className="[overflow-wrap:anywhere]">
                    检查更新失败：{versionInfo.error}（可点击「检查更新」重试）
                  </span>
                </div>
              ) : versionInfo?.latest ? (
                versionInfo.has_update ? (
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-accent/8 px-3.5 py-3 text-sm">
                    <span className="flex flex-wrap items-center gap-2 font-medium text-ink">
                      <IconArrowUp className="h-4 w-4 text-accent" />
                      发现新版本 v{versionInfo.latest}（当前 v{versionInfo.current}）
                      {versionInfo.published_at ? (
                        <span className="text-xs font-normal text-ink-muted">
                          · 发布于 {versionInfo.published_at.slice(0, 10)}
                        </span>
                      ) : null}
                    </span>
                    <a
                      href={
                        versionInfo.release_url ||
                        "https://github.com/NikoYomi/wechat-ip/releases"
                      }
                      target="_blank"
                      rel="noopener noreferrer"
                      className="focus-ring inline-flex h-11 items-center rounded-[0.625rem] bg-accent px-3.5 text-xs font-semibold text-accent-ink transition-colors hover:bg-accent/90 sm:h-9"
                    >
                      查看 Release
                    </a>
                  </div>
                ) : (
                  <p className="flex flex-wrap items-center gap-2 text-sm text-ink-muted">
                    <IconCheckCircle className="h-4 w-4 text-ok" />
                    已是最新版本
                    <span className="text-xs text-ink-faint">
                      （检查时间：{formatDateTime(versionInfo.checked_at)}）
                    </span>
                  </p>
                )
              ) : (
                <p className="text-sm text-ink-muted">
                  {versionLoading ? "正在检查更新…" : "尚未检查更新"}
                </p>
              )}
            </div>
          </section>
        ) : null}
      </div>
    </div>
  );
}
