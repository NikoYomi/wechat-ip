import { useState } from "react";

import { EventRow } from "../components/EventRow";
import { Button, Card, EmptyState, PageHeader, Skeleton } from "../components/ui";
import { levelLabel } from "../format";
import { IconList, IconRefresh } from "../icons";
import type { EventLevel, EventRecord } from "../types";

const FILTERS: Array<{ value: EventLevel | "all"; label: string }> = [
  { value: "all", label: "全部" },
  { value: "info", label: levelLabel("info") },
  { value: "success", label: levelLabel("success") },
  { value: "warning", label: levelLabel("warning") },
  { value: "error", label: levelLabel("error") },
];

export function EventsPage({
  events,
  refreshing,
  onRefresh,
}: {
  events: EventRecord[] | null;
  refreshing: boolean;
  onRefresh: () => void;
}) {
  const [filter, setFilter] = useState<EventLevel | "all">("all");
  const filtered =
    events === null
      ? null
      : filter === "all"
        ? events
        : events.filter((event) => event.level === filter);

  return (
    <div className="space-y-6">
      <PageHeader
        title="事件日志"
        description="登录、IP 检测与可信 IP 更新记录（最多保留最近 500 条，不记录 Cookie 等敏感信息）"
        actions={
          <Button
            variant="secondary"
            onClick={onRefresh}
            loading={refreshing}
            icon={<IconRefresh className="h-4 w-4" />}
          >
            刷新
          </Button>
        }
      />

      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="按级别筛选">
        {FILTERS.map((item) => {
          const active = filter === item.value;
          return (
            <button
              key={item.value}
              type="button"
              aria-pressed={active}
              onClick={() => setFilter(item.value)}
              className={`focus-ring h-11 cursor-pointer rounded-full border px-4 text-sm font-medium transition-colors duration-200 sm:h-9 ${
                active
                  ? "border-transparent bg-brand text-white"
                  : "border-line bg-surface text-ink-muted hover:border-line-strong hover:text-ink"
              }`}
            >
              {item.label}
            </button>
          );
        })}
      </div>

      <Card className="p-5 sm:p-6">
        {filtered === null ? (
          <div className="space-y-3">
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
          <ul className="divide-y divide-line">
            {filtered.map((event) => (
              <EventRow key={event.id} event={event} />
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
