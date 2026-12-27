import { IconArrowRight, IconArrowUp } from "../icons";
import type { VersionInfo } from "../types";
import { Button } from "./ui";

const RELEASES_FALLBACK = "https://github.com/NikoYomi/wechat-ip/releases";

export function UpdateNotice({
  info,
  onIgnore,
  onSnooze,
}: {
  info: VersionInfo;
  onIgnore: () => void;
  onSnooze: () => void;
}) {
  const url = info.release_url || RELEASES_FALLBACK;
  return (
    <section
      role="status"
      aria-live="polite"
      className="mb-8 rounded-xl bg-accent/8 px-4 py-3.5 sm:px-5 sm:py-4"
    >
      <div className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <IconArrowUp className="h-4 w-4 shrink-0 text-accent" />
            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5">
              <p className="text-sm font-semibold text-ink">
                发现新版本 v{info.latest}
              </p>
              <p className="flex flex-wrap items-center gap-1.5 text-xs text-ink-muted">
                <span className="font-mono">v{info.current || "?"}</span>
                <IconArrowRight className="h-3 w-3" />
                <span className="font-mono font-semibold text-ink">v{info.latest}</span>
                {info.published_at ? (
                  <span>· 发布于 {info.published_at.slice(0, 10)}</span>
                ) : null}
              </p>
            </div>
          </div>
          <a
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            className="focus-ring inline-flex h-11 cursor-pointer items-center justify-center gap-2 rounded-[0.625rem] bg-accent px-3.5 text-sm font-semibold text-accent-ink transition-colors hover:bg-accent/90 sm:h-9"
          >
            前往 GitHub 查看 Release
            <IconArrowRight className="h-3.5 w-3.5" />
          </a>
        </div>

        {info.release_notes ? (
          <div className="border-l-2 border-line pl-3">
            <p className="mb-1 text-[11px] font-medium text-ink-faint">Release 说明</p>
            <div className="max-h-36 overflow-y-auto whitespace-pre-wrap pr-1 text-xs leading-relaxed text-ink-muted [overflow-wrap:anywhere]">
              {info.release_notes}
            </div>
          </div>
        ) : null}

        <div className="flex flex-wrap items-center gap-1">
          <Button
            variant="ghost"
            size="sm"
            onClick={onIgnore}
            title={`忽略 v${info.latest}，之后不再提示此版本`}
          >
            忽略此版本
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={onSnooze}
            title="本次浏览器会话不再提示，下次打开页面会再次提醒"
          >
            本次不再提醒
          </Button>
        </div>
      </div>
    </section>
  );
}
