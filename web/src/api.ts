import type {
  AppBatchResult,
  AppRecord,
  EventCleanupInfo,
  EventCleanupRunResult,
  EventCleanupScope,
  EventCleanupSettings,
  EventRecord,
  IpCheckResult,
  LoginInfo,
  SettingsInfo,
  StatusResponse,
  UpdateAllResult,
  VersionInfo,
} from "./types";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return String(err);
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  signal?: AbortSignal;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = "GET", body, signal } = options;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers,
      credentials: "same-origin",
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
  } catch {
    throw new ApiError("无法连接到服务，请检查 WeChatIP 服务是否正在运行", 0);
  }
  if (!res.ok) {
    let detail = `请求失败（HTTP ${res.status}）`;
    try {
      const data: unknown = await res.json();
      if (data && typeof data === "object" && "detail" in data) {
        const raw = (data as { detail: unknown }).detail;
        if (typeof raw === "string") detail = raw;
        else if (Array.isArray(raw)) detail = "请求参数格式不正确，请检查输入";
      }
    } catch {
      /* 响应不是 JSON，使用默认文案 */
    }
    if (
      res.status === 401 &&
      !path.startsWith("/auth/login") &&
      !path.startsWith("/auth/me")
    ) {
      // 登录过期 / 会话被踢：通知 App 回到登录页（保留当前 hash，登录后回到原页面）
      unauthorizedHandler?.();
    }
    throw new ApiError(detail, res.status);
  }
  return (await res.json()) as T;
}

export interface NotifySettingsPatch {
  enabled?: boolean;
  corpid?: string;
  agent_id?: number | string;
  secret?: string;
  touser?: string;
  base_url?: string;
  callback_token?: string;
  callback_aes_key?: string;
  notify_on_ip_update?: boolean;
}

export interface SettingsPatch {
  ip_check_interval?: number;
  keepalive_interval?: number;
  auto_update?: boolean;
  notify?: NotifySettingsPatch;
}

export interface NotifyTestResult {
  ok: boolean;
  message: string;
}

export interface AuthMe {
  authenticated: boolean;
  username: string | null;
  expires_at: number | null;
}

export interface AuthLoginResult {
  ok: boolean;
  username: string;
  expires_at: number;
}

export interface ChangePasswordResult {
  ok: boolean;
  message: string;
  revoked_sessions: number;
}

export interface ChangePasswordPayload {
  current_password: string;
  new_password: string;
  confirm_password: string;
}

export interface ChangeUsernameResult {
  ok: boolean;
  username: string;
  message: string;
}

let unauthorizedHandler: (() => void) | null = null;

/** 注册「会话失效（401）」回调：App 用它自动回到登录页。 */
export function setUnauthorizedHandler(handler: (() => void) | null) {
  unauthorizedHandler = handler;
}

export const api = {
  authMe: () => request<AuthMe>("/auth/me"),
  authLogin: (username: string, password: string) =>
    request<AuthLoginResult>("/auth/login", {
      method: "POST",
      body: { username, password },
    }),
  authLogout: () => request<{ ok: boolean }>("/auth/logout", { method: "POST" }),
  changePassword: (payload: ChangePasswordPayload) =>
    request<ChangePasswordResult>("/auth/password", { method: "POST", body: payload }),
  updateUsername: (username: string) =>
    request<ChangeUsernameResult>("/auth/username", {
      method: "POST",
      body: { username },
    }),
  status: () => request<StatusResponse>("/status"),
  apps: () => request<AppRecord[]>("/apps"),
  addApp: (input: string) => request<AppRecord>("/apps", { method: "POST", body: { input } }),
  addApps: (input: string) =>
    request<AppBatchResult>("/apps/batch", { method: "POST", body: { input } }),
  setAppEnabled: (appId: string, enabled: boolean) =>
    request<AppRecord>(`/apps/${encodeURIComponent(appId)}`, {
      method: "PATCH",
      body: { enabled },
    }),
  setAppName: (appId: string, name: string) =>
    request<AppRecord>(`/apps/${encodeURIComponent(appId)}`, {
      method: "PATCH",
      body: { name },
    }),
  fetchAppName: (appId: string) =>
    request<{ ok: boolean; queued: boolean; message: string }>(
      `/apps/${encodeURIComponent(appId)}/fetch-name`,
      { method: "POST" },
    ),
  fetchAllAppNames: () =>
    request<{ ok: boolean; queued: string[]; count: number; message: string }>(
      "/apps/fetch-names",
      { method: "POST" },
    ),
  deleteApp: (appId: string) =>
    request<{ ok: boolean; message: string }>(`/apps/${encodeURIComponent(appId)}`, {
      method: "DELETE",
    }),
  checkIp: () => request<IpCheckResult>("/ip/check", { method: "POST" }),
  updateIps: () => request<UpdateAllResult>("/ip/update", { method: "POST" }),
  loginStart: () => request<LoginInfo>("/login/start", { method: "POST" }),
  loginRefresh: () => request<LoginInfo>("/login/refresh", { method: "POST" }),
  loginCaptcha: (code: string) =>
    request<LoginInfo>("/login/captcha", { method: "POST", body: { code } }),
  loginCancel: () => request<LoginInfo>("/login/cancel", { method: "POST" }),
  logout: () => request<{ ok: boolean; message: string }>("/logout", { method: "POST" }),
  events: (limit = 100) => request<EventRecord[]>(`/events?limit=${limit}`),
  eventCleanupInfo: () => request<EventCleanupInfo>("/events/cleanup"),
  cleanupEvents: (scope: EventCleanupScope) =>
    request<EventCleanupRunResult>("/events/cleanup", { method: "POST", body: { scope } }),
  updateEventCleanup: (patch: Partial<EventCleanupSettings>) =>
    request<EventCleanupInfo>("/events/cleanup", { method: "PATCH", body: patch }),
  updateSettings: (patch: SettingsPatch) =>
    request<SettingsInfo>("/settings", { method: "PATCH", body: patch }),
  testNotify: () => request<NotifyTestResult>("/settings/notify/test", { method: "POST" }),
  version: (force = false) => request<VersionInfo>(`/version${force ? "?force=1" : ""}`),
};
