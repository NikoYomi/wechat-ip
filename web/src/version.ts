/** 更新提示的本地偏好：忽略某版本（localStorage）与本次会话不再提醒（sessionStorage）。 */

export const IGNORE_STORAGE_KEY = "wechatip-update-ignored";
export const SNOOZE_STORAGE_KEY = "wechatip-update-snoozed";

export interface VersionStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

function defaultStorage(kind: "local" | "session"): VersionStorage | null {
  try {
    return kind === "local" ? window.localStorage : window.sessionStorage;
  } catch {
    return null;
  }
}

function resolveStorage(
  kind: "local" | "session",
  storage: VersionStorage | null | undefined,
): VersionStorage | null {
  return storage === undefined ? defaultStorage(kind) : storage;
}

export function isVersionIgnored(version: string, storage?: VersionStorage | null): boolean {
  if (!version) return false;
  try {
    return resolveStorage("local", storage)?.getItem(IGNORE_STORAGE_KEY) === version;
  } catch {
    return false;
  }
}

export function isVersionSnoozed(version: string, storage?: VersionStorage | null): boolean {
  if (!version) return false;
  try {
    return resolveStorage("session", storage)?.getItem(SNOOZE_STORAGE_KEY) === version;
  } catch {
    return false;
  }
}

export function ignoreVersion(version: string, storage?: VersionStorage | null): void {
  if (!version) return;
  try {
    resolveStorage("local", storage)?.setItem(IGNORE_STORAGE_KEY, version);
  } catch {
    /* 受限环境（隐私模式/禁用存储）下静默失败 */
  }
}

export function snoozeVersion(version: string, storage?: VersionStorage | null): void {
  if (!version) return;
  try {
    resolveStorage("session", storage)?.setItem(SNOOZE_STORAGE_KEY, version);
  } catch {
    /* 同上 */
  }
}

export function shouldShowUpdateNotice(
  info: { has_update: boolean; latest: string } | null | undefined,
  storages?: { local?: VersionStorage | null; session?: VersionStorage | null },
): boolean {
  if (!info || !info.has_update || !info.latest) return false;
  return (
    !isVersionIgnored(info.latest, storages?.local) &&
    !isVersionSnoozed(info.latest, storages?.session)
  );
}
