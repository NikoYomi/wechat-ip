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
      className="mb-6 overflow-hidden rounded-2xl border border-accent/30 bg-accent/10"
    >
      <div className="flex flex-col gap-3 p-4 sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-accent text-accent-ink">
              <IconArrowUp className="h-5 w-5" />
            </span>
            <div>
              <p className="text-sm font-semibold text-ink sm:text-base">
                发现新版本 v{info.latest}
              </p>
              <p className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-ink-muted">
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
            className="focus-ring inline-flex h-11 cursor-pointer items-center justify-center gap-2 rounded-xl bg-accent px-4 text-sm font-medium text-accent-ink transition-colors hover:bg-accent/90 sm:h-9"
          >
            前往 GitHub 查看 Release
            <IconArrowRight className="h-3.5 w-3.5" />
          </a>
        </div>

        {info.release_notes ? (
          <div className="rounded-xl border border-line bg-surface/70 p-3">
            <p className="mb-1.5 text-[11px] font-medium uppercase tracking-wide text-ink-faint">
              Release 说明
            </p>
            <div className="max-h-40 overflow-y-auto whitespace-pre-wrap pr-1 text-xs leading-relaxed text-ink-muted [overflow-wrap:anywhere]">
              {info.release_notes}
            </div>
          </div>
        ) : null}

        <div className="flex flex-wrap items-center gap-2">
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
          <span className="text-xs text-ink-faint">
            Docker 用户拉取新镜像即可升级：docker compose pull &amp;&amp; docker compose up -d
          </span>
        </div>
      </div>
    </section>
  );
}
