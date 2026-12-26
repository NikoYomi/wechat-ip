/** 纯格式化/计算函数（有单元测试覆盖）。 */

export function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

export function formatCountdown(totalSeconds: number | null | undefined): string {
  if (totalSeconds == null || !Number.isFinite(totalSeconds)) return "0:00";
  const total = Math.max(0, Math.ceil(totalSeconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (hours > 0) return `${hours}:${pad2(minutes)}:${pad2(seconds)}`;
  return `${minutes}:${pad2(seconds)}`;
}

export function timeAgo(ts: number | null | undefined, nowSec: number): string {
  if (ts == null) return "—";
  const diff = Math.max(0, nowSec - ts);
  if (diff < 5) return "刚刚";
  if (diff < 60) return `${Math.floor(diff)} 秒前`;
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  return `${Math.floor(diff / 86400)} 天前`;
}

export function formatClock(ts: number | null | undefined): string {
  if (ts == null) return "—";
  const d = new Date(ts * 1000);
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
}

export function formatDateTime(ts: number | null | undefined): string {
  if (ts == null) return "—";
  const d = new Date(ts * 1000);
  return `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

export function shortSource(url: string | null | undefined): string {
  if (!url) return "未知来源";
  try {
    const parsed = new URL(url);
    const host = parsed.hostname.replace(/^www\./i, "");
    return parsed.port ? `${host}:${parsed.port}` : host || url;
  } catch {
    return url.slice(0, 48);
  }
}

export function splitIps(current: string | null | undefined): string[] {
  if (!current) return [];
  return current
    .split(";")
    .map((item) => item.trim())
    .filter(Boolean);
}

export interface QrProgress {
  remaining: number;
  percent: number;
}

export function qrProgress(
  expiresAt: number | null | undefined,
  ttl: number,
  nowSec: number,
): QrProgress {
  if (expiresAt == null || ttl <= 0) return { remaining: 0, percent: 0 };
  const remaining = Math.min(ttl, Math.max(0, Math.ceil(expiresAt - nowSec)));
  return { remaining, percent: Math.round((remaining / ttl) * 100) };
}

const CATEGORY_LABELS: Record<string, string> = {
  login: "登录",
  ip: "IP 检测",
  update: "可信 IP",
  system: "系统",
};

export function categoryLabel(category: string): string {
  return CATEGORY_LABELS[category] ?? category;
}

const LEVEL_LABELS: Record<string, string> = {
  info: "信息",
  success: "成功",
  warning: "警告",
  error: "错误",
};

export function levelLabel(level: string): string {
  return LEVEL_LABELS[level] ?? level;
}

/** 从用户输入中预览规范化后的应用 ID（仅用于提示，最终以后端为准）。 */
export function previewAppId(raw: string): string | null {
  const text = raw.trim();
  if (!text) return null;
  if (/^\d{4,20}$/.test(text)) return text;
  const match =
    text.match(/modApiApp\/(\d{4,20})(?!\d)/) ?? text.match(/(?:#|\/)apps\/(\d{4,20})(?!\d)/);
  if (match) return match[1];
  const stripped = text.replace(/\/+$/, "");
  return /^\d{4,20}$/.test(stripped) ? stripped : null;
}

export interface AppInputPreview {
  ids: string[];
  invalidCount: number;
  duplicateCount: number;
}

const BATCH_SPLIT_RE = /[,，;；、\s]+/;

/** 批量输入预览：按与后端一致的规则切分并规范化（, ， ; ； 、 空白/换行）。 */
export function previewAppBatch(raw: string): AppInputPreview {
  const ids: string[] = [];
  const seen = new Set<string>();
  let invalidCount = 0;
  let duplicateCount = 0;
  for (const token of raw.trim().split(BATCH_SPLIT_RE)) {
    if (!token) continue;
    const id = previewAppId(token);
    if (id === null) {
      invalidCount += 1;
      continue;
    }
    if (seen.has(id)) {
      duplicateCount += 1;
      continue;
    }
    seen.add(id);
    ids.push(id);
  }
  return { ids, invalidCount, duplicateCount };
}
