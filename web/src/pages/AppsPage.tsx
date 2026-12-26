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
import { previewAppId, timeAgo } from "../format";
import {
  IconApps,
  IconCheckCircle,
  IconClock,
  IconPlus,
  IconTrash,
  IconXCircle,
} from "../icons";
import type { AppRecord, AppStatus } from "../types";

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
  const [busyId, setBusyId] = useState<string | null>(null);
  const [confirmId, setConfirmId] = useState<string | null>(null);

  const preview = previewAppId(input);

  const handleAdd = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = input.trim();
    if (!value) {
      setError("请输入应用地址或应用 ID");
      return;
    }
    setAdding(true);
    setError(null);
    try {
      const record = await api.addApp(value);
      setInput("");
      pushToast("success", `已添加应用 ${record.app_id}`);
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
          <div className="flex flex-col gap-2.5 sm:flex-row">
            <input
              id="app-input"
              name="app"
              type="text"
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
              placeholder="https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000002"
              value={input}
              onChange={(event) => {
                setInput(event.target.value);
                setError(null);
              }}
              aria-describedby="app-input-help"
              aria-invalid={error ? true : undefined}
              className="focus-ring h-11 min-w-0 flex-1 rounded-xl border border-line bg-surface-raised px-3.5 text-sm text-ink placeholder:text-ink-faint"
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
            支持完整的应用管理页地址（包含{" "}
            <code className="rounded bg-ink/5 px-1 py-0.5 font-mono text-[11px]">
              #apps/modApiApp/&lt;应用ID&gt;
            </code>
            ），或直接输入纯应用 ID（4–20 位数字），系统会自动规范化。
          </p>
          <p className="min-h-5 text-xs text-ink-muted" aria-live="polite">
            {preview ? (
              <>
                将添加应用 ID：
                <span className="font-mono font-medium text-ink">{preview}</span>
              </>
            ) : input.trim() && !error ? (
              "未识别到应用 ID，请检查地址是否为应用管理页地址。"
            ) : null}
          </p>
          {error ? <InlineError>{error}</InlineError> : null}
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
              description="在企业微信管理后台打开「应用管理」→ 选择自建应用，复制页面地址或 URL 末尾的应用 ID，粘贴到上方输入框即可。"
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
