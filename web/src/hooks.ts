import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "./api";
import type { StatusResponse, VersionInfo } from "./types";

/** 轮询 /api/status；页面不可见时暂停，返回时立即刷新。 */
export function useStatus(pollMs: number) {
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const refresh = useCallback(async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    try {
      const next = await api.status();
      if (!mounted.current) return;
      setStatus(next);
      setError(null);
    } catch (err) {
      if (!mounted.current) return;
      setError(err instanceof Error ? err.message : "无法连接服务");
    } finally {
      inFlight.current = false;
    }
  }, []);

  useEffect(() => {
    void refresh();
    const id = window.setInterval(() => {
      if (!document.hidden) void refresh();
    }, pollMs);
    const onVisible = () => {
      if (!document.hidden) void refresh();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [pollMs, refresh]);

  return { status, error, refresh };
}

/** 以服务端时间为准的“当前时间”（秒），每 intervalMs 更新一次。 */
export function useServerNow(status: StatusResponse | null, intervalMs = 500): number {
  const offsetRef = useRef(0);
  useEffect(() => {
    if (status) offsetRef.current = status.server_time * 1000 - Date.now();
  }, [status]);
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs]);
  return (nowMs + offsetRef.current) / 1000;
}

/** 版本信息：挂载时自动检查一次（非强制，后端有 5 分钟缓存）；失败保持静默，不打扰正常使用。 */
export function useVersionInfo() {
  const [info, setInfo] = useState<VersionInfo | null>(null);
  const [loading, setLoading] = useState(false);
  const inFlight = useRef(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const check = useCallback(async (force = false) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setLoading(true);
    try {
      const next = await api.version(force);
      if (mounted.current) setInfo(next);
    } catch (err) {
      // 网络/接口异常不打扰使用，仅在设置页给出可重试的错误
      if (mounted.current) {
        setInfo((prev) =>
          prev ?? {
            current: "",
            latest: "",
            has_update: false,
            release_url: "",
            published_at: "",
            release_notes: "",
            checked_at: Math.floor(Date.now() / 1000),
            error: err instanceof Error ? err.message : "检查更新失败",
          },
        );
      }
    } finally {
      inFlight.current = false;
      if (mounted.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void check(false);
  }, [check]);

  return { info, loading, check };
}

/** 记住用户选择的主题（dark 为默认）。 */
export function useTheme() {
  const [theme, setTheme] = useState<"dark" | "light">(() => {
    try {
      const saved = window.localStorage.getItem("wechatip-theme");
      if (saved === "light" || saved === "dark") return saved;
    } catch {
      /* 忽略受限环境 */
    }
    return "dark";
  });
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      window.localStorage.setItem("wechatip-theme", theme);
    } catch {
      /* ignore */
    }
  }, [theme]);
  const toggleTheme = useCallback(() => {
    setTheme((prev) => (prev === "dark" ? "light" : "dark"));
  }, []);
  return { theme, toggleTheme };
}
