import type { ReactNode } from "react";

import { categoryLabel, formatClock, formatDateTime, levelLabel } from "../format";
import { IconAlertTriangle, IconCheckCircle, IconInfo, IconXCircle } from "../icons";
import type { EventRecord, EventLevel } from "../types";

const LEVEL_META: Record<EventLevel, { icon: ReactNode; badge: string }> = {
  info: {
    icon: <IconInfo className="h-4 w-4" />,
    badge: "border-info/25 bg-info/10 text-info",
  },
  success: {
    icon: <IconCheckCircle className="h-4 w-4" />,
    badge: "border-ok/25 bg-ok/10 text-ok",
  },
  warning: {
    icon: <IconAlertTriangle className="h-4 w-4" />,
    badge: "border-warn/25 bg-warn/10 text-warn",
  },
  error: {
    icon: <IconXCircle className="h-4 w-4" />,
    badge: "border-danger/30 bg-danger/10 text-danger",
  },
};

export function levelMeta(level: EventLevel) {
  return LEVEL_META[level] ?? LEVEL_META.info;
}

export function EventRow({ event }: { event: EventRecord }) {
  const meta = levelMeta(event.level);
  return (
    <li className="flex items-start gap-3 px-1 py-3">
      <span
        role="img"
        aria-label={`级别：${levelLabel(event.level)}`}
        className={`mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border ${meta.badge}`}
      >
        {meta.icon}
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-sm leading-relaxed text-ink [overflow-wrap:anywhere]">{event.message}</p>
        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-ink-faint">
          <time
            dateTime={new Date(event.ts * 1000).toISOString()}
            title={formatClock(event.ts)}
            className="tabular-nums"
          >
            {formatDateTime(event.ts)}
          </time>
          <span className="chip">{categoryLabel(event.category)}</span>
        </div>
      </div>
    </li>
  );
}
