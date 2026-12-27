import type { ReactNode } from "react";

import { categoryLabel, formatClock, formatDateTime, levelLabel } from "../format";
import { IconAlertTriangle, IconCheckCircle, IconInfo, IconXCircle } from "../icons";
import type { EventRecord, EventLevel } from "../types";

const LEVEL_META: Record<EventLevel, { icon: ReactNode; color: string }> = {
  info: {
    icon: <IconInfo className="h-4 w-4" />,
    color: "text-info",
  },
  success: {
    icon: <IconCheckCircle className="h-4 w-4" />,
    color: "text-ok",
  },
  warning: {
    icon: <IconAlertTriangle className="h-4 w-4" />,
    color: "text-warn",
  },
  error: {
    icon: <IconXCircle className="h-4 w-4" />,
    color: "text-danger",
  },
};

export function levelMeta(level: EventLevel) {
  return LEVEL_META[level] ?? LEVEL_META.info;
}

export function EventRow({ event }: { event: EventRecord }) {
  const meta = levelMeta(event.level);
  return (
    <li className="flex items-start gap-3 py-3.5">
      <span
        role="img"
        aria-label={`级别：${levelLabel(event.level)}`}
        className={`mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center ${meta.color}`}
      >
        {meta.icon}
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-sm leading-relaxed text-ink [overflow-wrap:anywhere]">{event.message}</p>
        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-ink-faint">
          <time
            dateTime={new Date(event.ts * 1000).toISOString()}
            title={formatClock(event.ts)}
            className="tabular-nums"
          >
            {formatDateTime(event.ts)}
          </time>
          <span aria-hidden="true" className="text-ink-faint/60">
            ·
          </span>
          <span>{categoryLabel(event.category)}</span>
        </div>
      </div>
    </li>
  );
}
