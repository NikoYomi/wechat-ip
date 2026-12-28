export type SessionStatus = "valid" | "expired" | "unknown" | "none";
export type LoginState = "idle" | "qr_pending" | "need_captcha" | "success" | "expired" | "error";
export type AppStatus = "never" | "success" | "failed";
export type AppNameStatus = "" | "pending" | "ok" | "failed" | "manual";
export type EventLevel = "info" | "success" | "warning" | "error";
export type EventCategory = "login" | "ip" | "update" | "system" | (string & {});

export interface IpInfo {
  current: string | null;
  check_ok: boolean | null;
  check_error: string | null;
  source: string | null;
  agreement: number;
  last_check_at: number | null;
  next_check_at: number | null;
  last_synced_ip: string | null;
  last_update_at: number | null;
  last_update_ok: boolean | null;
}

export interface SessionInfo {
  status: SessionStatus;
  updated_at: number | null;
  checked_at: number | null;
  keepalive_at: number | null;
  next_keepalive_at: number | null;
  check_error?: string | null;
}

export interface LoginInfo {
  state: LoginState;
  qr_image: string | null;
  expires_at: number | null;
  ttl: number;
  message: string;
}

export interface SchedulerInfo {
  running: boolean;
  busy: boolean;
}

export interface NotifySettingsInfo {
  enabled: boolean;
  corpid: string;
  agent_id: number | null;
  touser: string;
  base_url: string;
  has_secret: boolean;
  configured: boolean;
  has_callback_token: boolean;
  has_callback_aes_key: boolean;
  callback_configured: boolean;
  notify_on_ip_update: boolean;
  max_qr_pushes: number;
  min_interval: number;
  active: boolean;
  pushes: number;
}

export interface ServerSettingsInfo {
  port: number;
  callback_port: number | null;
}

export interface SettingsInfo {
  ip_check_interval: number;
  keepalive_interval: number;
  auto_update: boolean;
  trusted_ip_limit: number;
  server: ServerSettingsInfo;
  notify: NotifySettingsInfo;
}

export interface AppsSummary {
  total: number;
  enabled: number;
  ok: number;
  failed: number;
}

export interface StatusResponse {
  server_time: number;
  ip: IpInfo;
  session: SessionInfo;
  login: LoginInfo;
  scheduler: SchedulerInfo;
  settings: SettingsInfo;
  apps_summary: AppsSummary;
}

export interface AppRecord {
  id: number;
  app_id: string;
  name: string;
  name_status: AppNameStatus;
  name_message: string;
  name_checked_at: number | null;
  enabled: boolean;
  last_status: AppStatus;
  last_message: string;
  last_run_at: number | null;
  last_success_at: number | null;
  created_at: number;
}

export interface EventRecord {
  id: number;
  ts: number;
  level: EventLevel;
  category: EventCategory;
  message: string;
}

export type EventCleanupScope = "all" | "done";

export interface EventCleanupSettings {
  enabled: boolean;
  interval_days: number;
  scope: EventCleanupScope;
}

export interface EventCleanupInfo {
  settings: EventCleanupSettings;
  counts: { all: number; done: number };
  next_cleanup_at: number | null;
}

export interface EventCleanupRunResult extends EventCleanupInfo {
  ok: boolean;
  deleted: number;
  scope: EventCleanupScope;
  message: string;
}

export interface AppBatchSkipped {
  input: string;
  app_id: string;
  reason: string;
}

export interface AppBatchInvalid {
  input: string;
  message: string;
}

export interface AppBatchResult {
  added: AppRecord[];
  skipped: AppBatchSkipped[];
  invalid: AppBatchInvalid[];
  summary: string;
  counts: { added: number; skipped: number; invalid: number };
}

export interface UpdateResultItem {
  app_id: string;
  ok: boolean;
  message: string;
}

export interface IpCheckResult {
  ok: boolean;
  changed: boolean;
  message: string;
  ip_text: string | null;
  ips: string[];
  source: string | null;
  agreement: number;
  results: UpdateResultItem[];
}

export interface UpdateAllResult extends IpCheckResult {
  session_expired?: boolean;
}

export interface VersionInfo {
  current: string;
  latest: string;
  has_update: boolean;
  release_url: string;
  published_at: string;
  release_notes: string;
  checked_at: number;
  error: string;
}
