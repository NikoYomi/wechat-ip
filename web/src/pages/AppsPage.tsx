import { useState, type FormEvent } from "react";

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
  IconPlus,
  IconTrash,
  IconXCircle,
} from "../icons";
import type { AppBatchResult, AppRecord, AppStatus } from "../types";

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

  const preview = previewAppBatch(input);
  const hasInput = input.trim() !== "";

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
      await onChanged();
    } catch (err) {
      pushToast("error", errorMessage(err));
    } finally {
      setBusyId(null);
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
            应用地址或应用 ID
          </label>
          <div className="flex flex-col gap-2.5 sm:flex-row sm:items-start">
            <textarea
              id="app-input"
              name="app"
              rows={3}
              autoComplete="off"
              spellCheck={false}
              placeholder={
                "例如：1000002, 1000003\n" +
                "或粘贴多个应用管理页地址：#apps/modApiApp/1000004"
              }
              value={input}
              onChange={(event) => {
                setInput(event.target.value);
                setError(null);
              }}
              aria-describedby="app-input-help"
              aria-invalid={error ? true : undefined}
              className="focus-ring min-h-[5.5rem] w-full min-w-0 flex-1 resize-y rounded-xl border border-line bg-surface-raised px-3.5 py-2.5 font-mono text-[13px] leading-relaxed text-ink placeholder:font-sans placeholder:text-ink-faint"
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
          <p id="app-input-help" className="text-xs text-ink-muted">
            支持<b className="font-medium text-ink">一次输入多个</b>：用英文/中文逗号（, ，）、分号（; ；）、顿号（、）、空格或换行分隔；每个可以是纯应用 ID（4–20 位数字）或完整应用管理页地址（含{" "}
            <code className="rounded bg-ink/5 px-1 py-0.5 font-mono text-[11px]">
              #apps/modApiApp/&lt;应用ID&gt;
            </code>
            ），系统自动规范化；重复的会自动跳过，无效项会逐条提示原因。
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
        <div className="flex items-center justify-between">
          <h2 id="apps-list-title" className="text-base font-semibold tracking-tight text-ink">
            已配置的应用
          </h2>
          {apps ? <span className="text-xs text-ink-muted">共 {apps.length} 个</span> : null}
        </div>

        {apps === null ? (
          <div className="space-y-3">
            <Skeleton className="h-28" />
            <Skeleton className="h-28" />
          </div>
        ) : apps.length === 0 ? (
          <Card>
            <EmptyState
              icon={<IconApps className="h-5 w-5" />}
              title="还没有添加应用"
              description="在企业微信管理后台打开「应用管理」→ 选择自建应用，复制页面地址或 URL 末尾的应用 ID，粘贴到上方输入框即可（支持一次粘贴多个）。"
            />
          </Card>
        ) : (
          <ul className="space-y-3">
            {apps.map((app) => {
              const meta = appStatusMeta(app.last_status);
              const busy = busyId === app.app_id;
              const confirming = confirmId === app.app_id;
              return (
                <li
                  key={app.app_id}
                  className={`card flex flex-col gap-4 p-5 sm:flex-row sm:items-start sm:justify-between ${
                    app.enabled ? "" : "opacity-70"
                  }`}
                >
                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-base font-semibold tracking-tight text-ink">
                        {app.app_id}
                      </span>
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
                      {!app.enabled ? <span className="chip">已停用</span> : null}
                    </div>
                    <p className="text-sm leading-relaxed text-ink-muted [overflow-wrap:anywhere]">
                      {app.last_message ||
                        (app.last_status === "never" ? "尚未更新过可信 IP" : "没有详细信息")}
                    </p>
                    <p className="text-xs text-ink-faint">
                      最近尝试：{timeAgo(app.last_run_at, nowSec)} · 最近成功：
                      {timeAgo(app.last_success_at, nowSec)}
                    </p>
                  </div>

                  <div className="flex shrink-0 items-center gap-2 sm:flex-col sm:items-end">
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
