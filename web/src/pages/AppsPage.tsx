import { useEffect, useRef, useState, type FormEvent } from "react";

import { api, errorMessage } from "../api";
import { useToast } from "../components/Toast";
import {
  Button,
  Card,
  EmptyState,
  IconButton,
  InlineError,
  PageHeader,
  Skeleton,
  StatusPill,
  Toggle,
  type Tone,
} from "../components/ui";
import { previewAppBatch, timeAgo } from "../format";
import {
  IconAlertTriangle,
  IconApps,
  IconCheckCircle,
  IconClock,
  IconInfo,
  IconPencil,
  IconPlus,
  IconRefresh,
  IconTrash,
  IconXCircle,
} from "../icons";
import type { AppBatchResult, AppRecord, AppStatus } from "../types";

const APP_NAME_MAX_LEN = 64;

function appStatusMeta(status: AppStatus): { label: string; tone: Tone } {
  switch (status) {
    case "success":
      return { label: "成功", tone: "ok" };
    case "failed":
      return { label: "失败", tone: "danger" };
    default:
      return { label: "未更新", tone: "neutral" };
  }
}

export function AppsPage({
  apps,
  nowSec,
  onChanged,
}: {
  apps: AppRecord[] | null;
  nowSec: number;
  onChanged: () => Promise<void>;
}) {
  const pushToast = useToast();
  const [input, setInput] = useState("");
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<AppBatchResult | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [nameEditId, setNameEditId] = useState<string | null>(null);
  const [nameDraft, setNameDraft] = useState("");
  const [nameError, setNameError] = useState<string | null>(null);
  const [nameSaving, setNameSaving] = useState(false);
  const [nameFetching, setNameFetching] = useState<string | null>(null);
  const refreshTimers = useRef<number[]>([]);

  useEffect(() => {
    return () => {
      for (const timer of refreshTimers.current) window.clearTimeout(timer);
      refreshTimers.current = [];
    };
  }, []);

  const anyNamePending = apps?.some((app) => app.name_status === "pending") ?? false;
  const anyUnnamed = apps?.some((app) => !app.name) ?? false;

  useEffect(() => {
    if (!anyNamePending) return;
    // 后台正在串行获取名称（弱性能设备可能较慢）：短间隔刷新直到不再是 pending（最长 90 秒）
    const startedAt = Date.now();
    const timer = window.setInterval(() => {
      if (Date.now() - startedAt > 90_000) {
        window.clearInterval(timer);
        return;
      }
      void onChanged();
    }, 1500);
    return () => window.clearInterval(timer);
  }, [anyNamePending, onChanged]);

  const preview = previewAppBatch(input);
  const hasInput = input.trim() !== "";

  const scheduleNameRefresh = () => {
    // 后端在添加后后台尝试读取应用名称：稍后自动刷新几次，名称出现后即可展示
    for (const delay of [900, 2500]) {
      const timer = window.setTimeout(() => {
        void onChanged();
      }, delay);
      refreshTimers.current.push(timer);
    }
  };

  const handleAdd = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = input.trim();
    if (!value) {
      setError("请输入至少一个应用 ID 或应用地址");
      return;
    }
    setAdding(true);
    setError(null);
    setResult(null);
    try {
      const res = await api.addApps(value);
      setResult(res);
      if (res.added.length > 0) {
        setInput("");
        pushToast("success", res.summary);
        scheduleNameRefresh();
      } else if (res.invalid.length > 0 && res.skipped.length === 0) {
        pushToast("error", res.summary);
      } else {
        pushToast("info", res.summary);
      }
      await onChanged();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setAdding(false);
    }
  };

  const handleToggle = async (app: AppRecord, next: boolean) => {
    setBusyId(app.app_id);
    try {
      await api.setAppEnabled(app.app_id, next);
      pushToast("success", `应用 ${app.app_id} 已${next ? "启用" : "停用"}`);
      await onChanged();
    } catch (err) {
      pushToast("error", errorMessage(err));
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (appId: string) => {
    setBusyId(appId);
    try {
      await api.deleteApp(appId);
      pushToast("success", `已删除应用 ${appId}`);
      setConfirmId(null);
      if (nameEditId === appId) setNameEditId(null);
      await onChanged();
    } catch (err) {
      pushToast("error", errorMessage(err));
    } finally {
      setBusyId(null);
    }
  };

  const startEditName = (app: AppRecord) => {
    setNameEditId(app.app_id);
    setNameDraft(app.name || "");
    setNameError(null);
  };

  const handleNameSubmit = async (event: FormEvent<HTMLFormElement>, app: AppRecord) => {
    event.preventDefault();
    const next = nameDraft.trim();
    if (next.length > APP_NAME_MAX_LEN) {
      setNameError(`应用名称过长（最多 ${APP_NAME_MAX_LEN} 个字符）`);
      return;
    }
    setNameSaving(true);
    setNameError(null);
    try {
      await api.setAppName(app.app_id, next);
      pushToast("success", next ? "应用名称已保存" : "已清空应用名称");
      setNameEditId(null);
      setNameDraft("");
      await onChanged();
    } catch (err) {
      setNameError(errorMessage(err));
    } finally {
      setNameSaving(false);
    }
  };

  const handleFetchName = async (app: AppRecord) => {
    setNameFetching(app.app_id);
    try {
      const res = await api.fetchAppName(app.app_id);
      pushToast("info", res.message || "已开始获取应用名称，请稍候…");
      await onChanged();
    } catch (err) {
      pushToast("error", errorMessage(err));
    } finally {
      setNameFetching(null);
    }
  };

  const handleFetchAllNames = async () => {
    setNameFetching("all");
    try {
      const res = await api.fetchAllAppNames();
      pushToast("info", res.message || "已开始获取应用名称，请稍候…");
      await onChanged();
    } catch (err) {
      pushToast("error", errorMessage(err));
    } finally {
      setNameFetching(null);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="应用管理"
        description="添加多个企业微信自建应用；IP 变化时会把新 IP 合并进每个已启用应用的企业可信 IP。"
      />

      <Card className="p-5 sm:p-6">
        <form onSubmit={handleAdd} className="space-y-2.5" noValidate>
          <label htmlFor="app-input" className="block text-sm font-medium text-ink">
            应用管理页地址或应用 ID
          </label>
          <div className="flex flex-col gap-2.5 sm:flex-row sm:items-start">
            <textarea
              id="app-input"
              name="app"
              rows={3}
              autoComplete="off"
              spellCheck={false}
              placeholder={
                "两种写法都可以：\n" +
                "① 应用 ID：例如 1000002, 1000003\n" +
                "② 完整应用管理页地址：https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000004"
              }
              value={input}
              onChange={(event) => {
                setInput(event.target.value);
                setError(null);
              }}
              aria-describedby="app-input-help"
              aria-invalid={error ? true : undefined}
              className="focus-ring min-h-[6rem] w-full min-w-0 flex-1 resize-y rounded-xl border border-line bg-surface-raised px-3.5 py-2.5 font-mono text-[13px] leading-relaxed text-ink placeholder:font-sans placeholder:text-ink-faint"
            />
            <Button
              type="submit"
              variant="primary"
              loading={adding}
              disabled={!input.trim()}
              icon={<IconPlus className="h-4 w-4" />}
              className="shrink-0"
            >
              添加应用
            </Button>
          </div>
          <p id="app-input-help" className="text-xs leading-relaxed text-ink-muted">
            支持<b className="font-medium text-ink">一次输入多个</b>：每个可以是纯应用 ID（4–20 位数字）或完整应用管理页地址（含{" "}
            <code className="rounded bg-ink/5 px-1 py-0.5 font-mono text-[11px]">
              #apps/modApiApp/&lt;应用ID&gt;
            </code>
            ），用英文/中文逗号（, ，）、分号（; ；）、顿号（、）、空格或换行分隔；重复的自动跳过，无效项逐条提示原因。添加后会自动尝试读取应用名称（已有的未命名应用会在启动/登录后自动回填，也可点「获取名称」/「重新获取」）；读取失败时卡片会显示原因，也可以手动「编辑名称」。
          </p>
          <p className="min-h-5 text-xs text-ink-muted" aria-live="polite">
            {preview.ids.length > 0 ? (
              <>
                将添加 {preview.ids.length} 个应用：
                <span className="font-mono font-medium text-ink">
                  {preview.ids.slice(0, 5).join("、")}
                  {preview.ids.length > 5 ? " 等" : ""}
                </span>
                {preview.duplicateCount > 0
                  ? `（已合并 ${preview.duplicateCount} 项重复输入）`
                  : ""}
                {preview.invalidCount > 0
                  ? `（另有 ${preview.invalidCount} 项无法识别）`
                  : ""}
              </>
            ) : hasInput && preview.invalidCount > 0 ? (
              `未识别到应用 ID（${preview.invalidCount} 项无法识别），请检查格式。`
            ) : null}
          </p>
          {error ? <InlineError>{error}</InlineError> : null}

          {result ? (
            <div className="space-y-2.5 border-t border-line pt-4" aria-live="polite">
              <p
                className={`text-sm font-medium [overflow-wrap:anywhere] ${
                  result.added.length > 0
                    ? "text-ink"
                    : result.invalid.length > 0
                      ? "text-danger"
                      : "text-ink-muted"
                }`}
              >
                {result.summary}
              </p>
              {result.added.length > 0 ? (
                <ul className="flex flex-wrap gap-1.5" aria-label="已添加的应用">
                  {result.added.map((item) => (
                    <li
                      key={item.app_id}
                      className="inline-flex items-center gap-1.5 rounded-full border border-ok/30 bg-ok/10 px-2.5 py-1 text-xs font-medium text-ok"
                    >
                      <IconCheckCircle className="h-3.5 w-3.5" />
                      已添加 <span className="font-mono">{item.app_id}</span>
                    </li>
                  ))}
                </ul>
              ) : null}
              {result.skipped.length > 0 ? (
                <ul className="space-y-1" aria-label="跳过的重复项">
                  {result.skipped.map((item, index) => (
                    <li
                      key={`${item.app_id}-${index}-skip`}
                      className="flex items-start gap-1.5 text-xs text-ink-muted"
                    >
                      <IconInfo className="mt-0.5 h-3.5 w-3.5 shrink-0 text-info" />
                      <span className="[overflow-wrap:anywhere]">
                        <span className="font-mono">{item.app_id}</span>：{item.reason}
                      </span>
                    </li>
                  ))}
                </ul>
              ) : null}
              {result.invalid.length > 0 ? (
                <ul className="space-y-1" aria-label="无效的输入项">
                  {result.invalid.map((item, index) => (
                    <li
                      key={`${item.input}-${index}-invalid`}
                      className="flex items-start gap-1.5 text-xs text-danger"
                    >
                      <IconAlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span className="[overflow-wrap:anywhere]">
                        <span className="font-mono">{item.input || "（空）"}</span>：
                        {item.message}
                      </span>
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
        </form>
      </Card>

      <section aria-labelledby="apps-list-title" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="apps-list-title" className="text-base font-semibold tracking-tight text-ink">
            已配置的应用
          </h2>
          <div className="flex items-center gap-2">
            {apps ? <span className="text-xs text-ink-muted">共 {apps.length} 个</span> : null}
            {apps && anyUnnamed ? (
              <Button
                variant="secondary"
                size="sm"
                loading={nameFetching === "all"}
                disabled={nameFetching !== null || anyNamePending}
                onClick={() => void handleFetchAllNames()}
                icon={<IconRefresh className="h-3.5 w-3.5" />}
              >
                获取全部名称
              </Button>
            ) : null}
          </div>
        </div>

        {apps === null ? (
          <div className="grid gap-4 md:grid-cols-2">
            <Skeleton className="h-40" />
            <Skeleton className="h-40" />
          </div>
        ) : apps.length === 0 ? (
          <Card>
            <EmptyState
              icon={<IconApps className="h-5 w-5" />}
              title="还没有添加应用"
              description="把企业微信自建应用的完整管理页地址，或应用 ID（如 1000002），粘贴到上方输入框即可（支持一次粘贴多个、自动尝试读取应用名称）。"
            />
          </Card>
        ) : (
          <ul className="grid gap-4 md:grid-cols-2">
            {apps.map((app) => {
              const meta = appStatusMeta(app.last_status);
              const busy = busyId === app.app_id;
              const confirming = confirmId === app.app_id;
              const editingName = nameEditId === app.app_id;
              return (
                <li
                  key={app.app_id}
                  className={`card flex flex-col gap-3 p-5 ${app.enabled ? "" : "opacity-70"}`}
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      {editingName ? (
                        <form
                          onSubmit={(event) => void handleNameSubmit(event, app)}
                          className="space-y-2"
                          noValidate
                        >
                          <label
                            htmlFor={`app-name-${app.app_id}`}
                            className="block text-xs font-medium text-ink-muted"
                          >
                            应用名称（留空表示不命名）
                          </label>
                          <div className="flex flex-col gap-2 sm:flex-row">
                            <input
                              id={`app-name-${app.app_id}`}
                              name="name"
                              type="text"
                              autoComplete="off"
                              spellCheck={false}
                              maxLength={APP_NAME_MAX_LEN}
                              placeholder="例如：影视插件"
                              value={nameDraft}
                              onChange={(event) => {
                                setNameDraft(event.target.value);
                                setNameError(null);
                              }}
                              aria-label={`应用 ${app.app_id} 名称`}
                              className="focus-ring h-10 w-full min-w-0 rounded-xl border border-line bg-surface-raised px-3 text-sm text-ink placeholder:text-ink-faint"
                            />
                            <div className="flex shrink-0 items-center gap-1.5">
                              <Button
                                type="submit"
                                variant="primary"
                                size="sm"
                                loading={nameSaving}
                                disabled={nameSaving}
                              >
                                保存名称
                              </Button>
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                disabled={nameSaving}
                                onClick={() => {
                                  setNameEditId(null);
                                  setNameError(null);
                                }}
                              >
                                取消
                              </Button>
                            </div>
                          </div>
                          <p className="font-mono text-[11px] text-ink-faint">
                            应用编号：{app.app_id}
                          </p>
                          {nameError ? <InlineError>{nameError}</InlineError> : null}
                        </form>
                      ) : (
                        <>
                          <div className="flex flex-wrap items-center gap-2">
                            <span
                              className={`truncate text-base font-semibold tracking-tight ${
                                app.name ? "text-ink" : "text-ink-faint"
                              }`}
                              title={app.name || undefined}
                            >
                              {app.name || "未命名应用"}
                            </span>
                            {!app.enabled ? <span className="chip">已停用</span> : null}
                          </div>
                          <p className="mt-0.5 font-mono text-xs text-ink-muted">
                            应用编号：{app.app_id}
                          </p>
                          {app.name_status === "pending" ? (
                            <p
                              className="mt-1 flex items-center gap-1.5 text-xs text-info"
                              role="status"
                            >
                              <IconRefresh className="h-3.5 w-3.5 animate-spin" />
                              {app.name ? "正在重新获取应用名称…" : "正在获取应用名称…"}
                            </p>
                          ) : null}
                          {!app.name && app.name_status === "failed" && app.name_message ? (
                            <p className="mt-1 flex items-start gap-1.5 text-xs leading-relaxed text-ink-muted [overflow-wrap:anywhere]">
                              <IconAlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn" />
                              <span>未获取到名称：{app.name_message}</span>
                            </p>
                          ) : null}
                        </>
                      )}
                    </div>
                    <StatusPill
                      tone={meta.tone}
                      icon={
                        meta.tone === "ok" ? (
                          <IconCheckCircle className="h-3.5 w-3.5" />
                        ) : meta.tone === "danger" ? (
                          <IconXCircle className="h-3.5 w-3.5" />
                        ) : (
                          <IconClock className="h-3.5 w-3.5" />
                        )
                      }
                    >
                      {meta.label}
                    </StatusPill>
                  </div>

                  <p className="min-h-[2.5rem] text-sm leading-relaxed text-ink-muted [overflow-wrap:anywhere]">
                    {app.last_message ||
                      (app.last_status === "never" ? "尚未更新过可信 IP" : "没有详细信息")}
                  </p>
                  <p className="text-xs text-ink-faint">
                    最近尝试：{timeAgo(app.last_run_at, nowSec)} · 最近成功：
                    {timeAgo(app.last_success_at, nowSec)}
                  </p>

                  <div className="mt-auto flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={busy || editingName || nameSaving}
                        onClick={() => startEditName(app)}
                        icon={<IconPencil className="h-3.5 w-3.5" />}
                        aria-label={`编辑应用名称 ${app.app_id}`}
                      >
                        编辑名称
                      </Button>
                      {app.name_status !== "manual" ? (
                        <Button
                          variant="ghost"
                          size="sm"
                          loading={nameFetching === app.app_id}
                          disabled={
                            busy ||
                            editingName ||
                            nameSaving ||
                            nameFetching !== null ||
                            app.name_status === "pending"
                          }
                          onClick={() => void handleFetchName(app)}
                          icon={<IconRefresh className="h-3.5 w-3.5" />}
                          aria-label={`${
                            !app.name && app.name_status !== "failed" ? "获取" : "重新获取"
                          }应用名称 ${app.app_id}`}
                        >
                          {!app.name && app.name_status !== "failed" ? "获取名称" : "重新获取"}
                        </Button>
                      ) : null}
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <div className="flex items-center gap-1.5">
                        <span className="text-xs text-ink-muted">
                          {app.enabled ? "已启用" : "已停用"}
                        </span>
                        <Toggle
                          checked={app.enabled}
                          onChange={(next) => void handleToggle(app, next)}
                          label={`${app.enabled ? "停用" : "启用"}应用 ${app.app_id}`}
                          disabled={busy}
                        />
                      </div>
                      {confirming ? (
                        <div className="flex items-center gap-1.5">
                          <Button
                            variant="danger"
                            size="sm"
                            loading={busy}
                            onClick={() => void handleDelete(app.app_id)}
                          >
                            确认删除
                          </Button>
                          <Button
                            variant="ghost"
                            size="sm"
                            disabled={busy}
                            onClick={() => setConfirmId(null)}
                          >
                            取消
                          </Button>
                        </div>
                      ) : (
                        <IconButton
                          label={`删除应用 ${app.app_id}`}
                          tone="danger"
                          disabled={busy}
                          onClick={() => setConfirmId(app.app_id)}
                        >
                          <IconTrash className="h-4 w-4" />
                        </IconButton>
                      )}
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <p className="text-xs text-ink-faint">
        停用或删除应用不会修改企业微信后台中已配置的可信 IP；需要清理时请前往企业微信管理后台操作。
      </p>
    </div>
  );
}
