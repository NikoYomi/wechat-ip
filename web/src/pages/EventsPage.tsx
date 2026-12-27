import { useCallback, useEffect, useState } from "react";

import { api, errorMessage } from "../api";
import { EventRow } from "../components/EventRow";
import { Modal } from "../components/Modal";
import { useToast } from "../components/Toast";
import { Button, EmptyState, InlineError, PageHeader, Skeleton, Toggle } from "../components/ui";
import { formatDateTime, levelLabel } from "../format";
import { IconClock, IconList, IconRefresh, IconTrash } from "../icons";
import type {
  EventCleanupInfo,
  EventCleanupScope,
  EventLevel,
  EventRecord,
} from "../types";

const FILTERS: Array<{ value: EventLevel | "all"; label: string }> = [
  { value: "all", label: "全部" },
  { value: "info", label: levelLabel("info") },
  { value: "success", label: levelLabel("success") },
  { value: "warning", label: levelLabel("warning") },
  { value: "error", label: levelLabel("error") },
];

const INTERVAL_OPTIONS: Array<{ value: number; label: string }> = [
  { value: 1, label: "每天" },
  { value: 3, label: "每 3 天" },
  { value: 7, label: "每 7 天" },
  { value: 14, label: "每 14 天" },
  { value: 30, label: "每 30 天" },
];

function intervalOptions(current: number): Array<{ value: number; label: string }> {
  if (INTERVAL_OPTIONS.some((item) => item.value === current)) return INTERVAL_OPTIONS;
  return [...INTERVAL_OPTIONS, { value: current, label: `每 ${current} 天` }].sort(
    (a, b) => a.value - b.value,
  );
}

export function EventsPage({
  events,
  refreshing,
  onRefresh,
}: {
  events: EventRecord[] | null;
  refreshing: boolean;
  onRefresh: () => void;
}) {
  const pushToast = useToast();
  const [filter, setFilter] = useState<EventLevel | "all">("all");

  const [cleanupInfo, setCleanupInfo] = useState<EventCleanupInfo | null>(null);
  const [cleanupOpen, setCleanupOpen] = useState(false);
  const [cleanupScope, setCleanupScope] = useState<EventCleanupScope>("done");
  const [cleaning, setCleaning] = useState(false);

  const [autoOpen, setAutoOpen] = useState(false);
  const [autoEnabled, setAutoEnabled] = useState(false);
  const [autoDays, setAutoDays] = useState(7);
  const [autoScope, setAutoScope] = useState<EventCleanupScope>("done");
  const [autoSaving, setAutoSaving] = useState(false);
  const [autoError, setAutoError] = useState<string | null>(null);

  const loadCleanupInfo = useCallback(async () => {
    try {
      const info = await api.eventCleanupInfo();
      setCleanupInfo(info);
      return info;
    } catch {
      return null;
    }
  }, []);

  useEffect(() => {
    void loadCleanupInfo();
  }, [loadCleanupInfo]);

  const filtered =
    events === null
      ? null
      : filter === "all"
        ? events
        : events.filter((event) => event.level === filter);

  const counts = cleanupInfo?.counts ?? { all: 0, done: 0 };
  const cleanupCount = cleanupScope === "all" ? counts.all : counts.done;

  const openCleanup = () => {
    setCleanupScope(cleanupInfo?.settings.scope ?? "done");
    setCleanupOpen(true);
    void loadCleanupInfo();
  };

  const openAutoCleanup = () => {
    const saved = cleanupInfo?.settings;
    setAutoEnabled(saved?.enabled ?? false);
    setAutoDays(saved?.interval_days ?? 7);
    setAutoScope(saved?.scope ?? "done");
    setAutoError(null);
    setAutoOpen(true);
    void loadCleanupInfo();
  };

  const handleCleanup = async () => {
    setCleaning(true);
    try {
      const res = await api.cleanupEvents(cleanupScope);
      pushToast("success", res.message);
      setCleanupInfo(res);
      setCleanupOpen(false);
      onRefresh();
      await loadCleanupInfo();
    } catch (err) {
      pushToast("error", errorMessage(err));
    } finally {
      setCleaning(false);
    }
  };

  const handleAutoSave = async () => {
    setAutoSaving(true);
    setAutoError(null);
    try {
      const info = await api.updateEventCleanup({
        enabled: autoEnabled,
        interval_days: autoDays,
        scope: autoScope,
      });
      setCleanupInfo(info);
      setAutoOpen(false);
      pushToast("success", "自动清理设置已保存");
    } catch (err) {
      setAutoError(errorMessage(err));
    } finally {
      setAutoSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="事件日志"
        actions={
          <>
            <Button
              variant="ghost"
              size="sm"
              onClick={openAutoCleanup}
              icon={<IconClock className="h-4 w-4" />}
            >
              自动清理
            </Button>
            <Button
              variant="danger"
              size="sm"
              onClick={openCleanup}
              icon={<IconTrash className="h-4 w-4" />}
            >
              清理日志
            </Button>
            <Button
              variant="secondary"
              size="sm"
              onClick={onRefresh}
              loading={refreshing}
              icon={<IconRefresh className="h-4 w-4" />}
            >
              刷新
            </Button>
          </>
        }
      />

      <div
        className="inline-flex flex-wrap items-center gap-1 rounded-lg bg-ink/4 p-1"
        role="group"
        aria-label="按级别筛选"
      >
        {FILTERS.map((item) => {
          const active = filter === item.value;
          return (
            <button
              key={item.value}
              type="button"
              aria-pressed={active}
              onClick={() => setFilter(item.value)}
              className={`focus-ring h-11 cursor-pointer rounded-md px-3 text-sm font-medium transition-colors duration-150 sm:h-9 ${
                active
                  ? "bg-surface text-ink shadow-sm"
                  : "text-ink-muted hover:text-ink"
              }`}
            >
              {item.label}
            </button>
          );
        })}
      </div>

      <div className="mt-5">
        {filtered === null ? (
          <div className="space-y-3 border-t border-line pt-3">
            <Skeleton className="h-12" />
            <Skeleton className="h-12" />
            <Skeleton className="h-12" />
          </div>
        ) : filtered.length === 0 ? (
          <EmptyState
            icon={<IconList className="h-5 w-5" />}
            title={filter === "all" ? "暂无事件记录" : "当前筛选条件下没有事件"}
            description={
              filter === "all"
                ? "登录、检测 IP 或更新可信 IP 后，这里会记录事件。"
                : "切换到「全部」查看其它级别的事件。"
            }
          />
        ) : (
          <ul className="divide-y divide-line border-t border-line">
            {filtered.map((event) => (
              <EventRow key={event.id} event={event} />
            ))}
          </ul>
        )}
      </div>

      <Modal
        open={cleanupOpen}
        title="清理日志"
        onClose={() => {
          if (!cleaning) setCleanupOpen(false);
        }}
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setCleanupOpen(false)} disabled={cleaning}>
              取消
            </Button>
            <Button
              variant="danger"
              onClick={() => void handleCleanup()}
              loading={cleaning}
              disabled={cleaning || cleanupCount === 0}
              icon={<IconTrash className="h-4 w-4" />}
            >
              确认清理
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <fieldset className="space-y-1.5">
            <legend className="sr-only">清理范围</legend>
            <label
              className={`flex cursor-pointer items-start gap-3 rounded-lg px-3 py-2.5 transition-colors ${
                cleanupScope === "done" ? "bg-ink/6" : "hover:bg-ink/4"
              }`}
            >
              <input
                type="radio"
                name="cleanup-scope"
                value="done"
                checked={cleanupScope === "done"}
                onChange={() => setCleanupScope("done")}
                className="mt-1 accent-[var(--c-accent)]"
              />
              <span className="min-w-0 flex-1">
                <span className="block text-sm font-medium text-ink">已完成</span>
                <span className="block text-xs text-ink-muted">
                  保留警告和错误 · {counts.done} 条
                </span>
              </span>
            </label>
            <label
              className={`flex cursor-pointer items-start gap-3 rounded-lg px-3 py-2.5 transition-colors ${
                cleanupScope === "all" ? "bg-ink/6" : "hover:bg-ink/4"
              }`}
            >
              <input
                type="radio"
                name="cleanup-scope"
                value="all"
                checked={cleanupScope === "all"}
                onChange={() => setCleanupScope("all")}
                className="mt-1 accent-[var(--c-accent)]"
              />
              <span className="min-w-0 flex-1">
                <span className="block text-sm font-medium text-ink">全部日志</span>
                <span className="block text-xs text-ink-muted">
                  含警告和错误 · {counts.all} 条
                </span>
              </span>
            </label>
          </fieldset>
          <div>
            <p className="text-sm text-ink">
              将清理{" "}
              <span className="font-semibold tabular-nums text-danger">{cleanupCount}</span> 条日志
            </p>
            <p className="mt-1 text-xs text-ink-faint">此操作不可恢复。</p>
          </div>
        </div>
      </Modal>

      <Modal
        open={autoOpen}
        title="自动清理日志"
        onClose={() => {
          if (!autoSaving) setAutoOpen(false);
        }}
        footer={
          <>
            <Button variant="ghost" onClick={() => setAutoOpen(false)} disabled={autoSaving}>
              取消
            </Button>
            <Button
              variant="primary"
              onClick={() => void handleAutoSave()}
              loading={autoSaving}
              disabled={autoSaving}
            >
              保存设置
            </Button>
          </>
        }
      >
        <div className="space-y-5">
          <div className="flex items-center justify-between gap-4">
            <p className="text-sm font-medium text-ink">开启自动清理</p>
            <Toggle
              checked={autoEnabled}
              onChange={setAutoEnabled}
              label="开启自动清理"
              disabled={autoSaving}
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="event-cleanup-interval" className="block text-xs font-medium text-ink-muted">
              清理间隔
            </label>
            <select
              id="event-cleanup-interval"
              value={autoDays}
              onChange={(event) => setAutoDays(Number(event.target.value))}
              className="input cursor-pointer"
            >
              {intervalOptions(autoDays).map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>
          <fieldset className="space-y-2">
            <legend className="text-xs font-medium text-ink-muted">清理范围</legend>
            <label className="flex cursor-pointer items-start gap-3">
              <input
                type="radio"
                name="auto-cleanup-scope"
                value="done"
                checked={autoScope === "done"}
                onChange={() => setAutoScope("done")}
                className="mt-1 accent-[var(--c-accent)]"
              />
              <span className="text-sm text-ink">
                已完成
                <span className="block text-xs text-ink-muted">保留警告和错误</span>
              </span>
            </label>
            <label className="flex cursor-pointer items-start gap-3">
              <input
                type="radio"
                name="auto-cleanup-scope"
                value="all"
                checked={autoScope === "all"}
                onChange={() => setAutoScope("all")}
                className="mt-1 accent-[var(--c-accent)]"
              />
              <span className="text-sm text-ink">全部日志</span>
            </label>
          </fieldset>
          {cleanupInfo?.next_cleanup_at && autoEnabled ? (
            <p className="text-xs text-ink-faint">
              下次自动清理：{formatDateTime(cleanupInfo.next_cleanup_at)}
            </p>
          ) : null}
          {autoError ? <InlineError>{autoError}</InlineError> : null}
        </div>
      </Modal>
    </div>
  );
}
