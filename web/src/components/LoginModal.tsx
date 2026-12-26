import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
  type ReactNode,
} from "react";

import { api, errorMessage } from "../api";
import { formatCountdown, qrProgress } from "../format";
import {
  IconAlertTriangle,
  IconCheckCircle,
  IconKey,
  IconQrCode,
  IconRefresh,
  IconShieldCheck,
  IconSmartphone,
  IconX,
} from "../icons";
import type { LoginInfo } from "../types";
import { Button, IconButton, InlineError, Spinner } from "./ui";

function Step({ n, children }: { n: number; children: ReactNode }) {
  return (
    <li className="flex items-center gap-2.5">
      <span
        aria-hidden="true"
        className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-brand text-[11px] font-semibold text-white"
      >
        {n}
      </span>
      <span className="flex items-center gap-1.5">{children}</span>
    </li>
  );
}

export function LoginModal({
  open,
  login,
  nowSec,
  onClose,
  refresh,
  onSuccess,
}: {
  open: boolean;
  login: LoginInfo | null;
  nowSec: number;
  onClose: () => void;
  refresh: () => Promise<void>;
  onSuccess: () => void;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const loginRef = useRef<LoginInfo | null>(login);
  loginRef.current = login;
  const nowSecRef = useRef(nowSec);
  nowSecRef.current = nowSec;
  const staleLoginRef = useRef<LoginInfo | null>(null);
  const successHandledRef = useRef(false);
  const closeTimerRef = useRef<number | null>(null);

  const [started, setStarted] = useState(false);
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [code, setCode] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [captchaError, setCaptchaError] = useState<string | null>(null);

  // 打开前状态可能是上一次登录残留在后端的 success；只有发起新流程后的状态才可信
  const freshLogin = started && login !== staleLoginRef.current ? login : null;
  const state = freshLogin?.state ?? "idle";

  const requestClose = useCallback(() => {
    const current = loginRef.current?.state;
    if (current !== "success") {
      void api.loginCancel().catch(() => undefined);
    }
    onClose();
    void refresh();
  }, [onClose, refresh]);

  // 打开时：若已有进行中的登录流程（例如通知推送的二维码 / 等待验证码）则直接复用，
  // 否则重新生成二维码
  useEffect(() => {
    if (!open) return;
    successHandledRef.current = false;
    const timer = closeTimerRef.current;
    if (timer) {
      window.clearTimeout(timer);
      closeTimerRef.current = null;
    }
    setCode("");
    setCaptchaError(null);
    setStartError(null);

    const current = loginRef.current;
    const reusable =
      current !== null &&
      (current.state === "need_captcha" ||
        (current.state === "qr_pending" &&
          Boolean(current.qr_image) &&
          current.expires_at != null &&
          current.expires_at > nowSecRef.current + 1));
    if (reusable) {
      // 复用共享会话中的登录流程（通知流程/其它页面打开的弹窗）
      staleLoginRef.current = null;
      setStarting(false);
      setStarted(true);
      void refresh();
      return;
    }

    staleLoginRef.current = current;
    setStarted(false);
    setStarting(true);
    let cancelled = false;
    (async () => {
      try {
        await api.loginStart();
      } catch (err) {
        if (!cancelled) setStartError(errorMessage(err));
      }
      if (!cancelled) {
        setStarting(false);
        setStarted(true);
        await refresh();
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [open, refresh]);

  // 打开时把焦点移入对话框
  useEffect(() => {
    if (open) {
      window.setTimeout(() => dialogRef.current?.focus(), 0);
    }
  }, [open]);

  // 登录成功：通知父级、短暂展示后自动关闭
  useEffect(() => {
    if (!open || state !== "success" || successHandledRef.current) return;
    successHandledRef.current = true;
    onSuccess();
    closeTimerRef.current = window.setTimeout(() => {
      onClose();
    }, 1600);
    return () => {
      const timer = closeTimerRef.current;
      if (timer) {
        window.clearTimeout(timer);
        closeTimerRef.current = null;
      }
    };
  }, [open, state, onSuccess, onClose]);

  // 需要验证码时聚焦输入框
  useEffect(() => {
    if (open && state === "need_captcha" && !submitting) {
      inputRef.current?.focus();
    }
  }, [open, state, submitting]);

  useEffect(() => {
    if (!open) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, [open]);

  if (!open) return null;

  const activeLogin = freshLogin;
  const progress = qrProgress(activeLogin?.expires_at ?? null, activeLogin?.ttl ?? 115, nowSec);

  const handleDialogKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      event.stopPropagation();
      requestClose();
      return;
    }
    if (event.key !== "Tab") return;
    const root = dialogRef.current;
    if (!root) return;
    const focusables = Array.from(
      root.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ),
    );
    if (focusables.length === 0) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    const active = document.activeElement;
    if (event.shiftKey) {
      if (active === first || !root.contains(active)) {
        event.preventDefault();
        last.focus();
      }
    } else if (active === last || !root.contains(active)) {
      event.preventDefault();
      first.focus();
    }
  };

  const handleRefresh = async () => {
    setRefreshing(true);
    setStartError(null);
    try {
      await api.loginRefresh();
    } catch (err) {
      setStartError(errorMessage(err));
    } finally {
      setRefreshing(false);
      await refresh();
    }
  };

  const handleCaptcha = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = code.trim();
    if (!/^\d{4,8}$/.test(trimmed)) {
      setCaptchaError("请输入 4–8 位数字验证码");
      return;
    }
    setSubmitting(true);
    setCaptchaError(null);
    try {
      const res = await api.loginCaptcha(trimmed);
      if (res.state === "need_captcha") {
        setCaptchaError(res.message || "验证码未通过，请检查后重新输入");
      } else {
        setCode("");
      }
    } catch (err) {
      setCaptchaError(errorMessage(err));
    } finally {
      setSubmitting(false);
      await refresh();
    }
  };

  const showInitialLoading = starting || state === "idle";
  const showQr = !starting && state === "qr_pending" && Boolean(activeLogin?.qr_image);

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 p-0 backdrop-blur-sm sm:items-center sm:p-6"
      onClick={(event) => {
        if (event.target === event.currentTarget) requestClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="login-modal-title"
        tabIndex={-1}
        onKeyDown={handleDialogKeyDown}
        className="relative max-h-[92dvh] w-full max-w-md overflow-y-auto rounded-t-3xl border border-line bg-surface shadow-2xl outline-none sm:rounded-3xl"
      >
        <div className="flex items-start justify-between gap-4 border-b border-line px-6 py-5">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-brand text-white">
              <IconShieldCheck className="h-5 w-5" />
            </div>
            <div className="space-y-0.5">
              <h2 id="login-modal-title" className="text-base font-semibold tracking-tight text-ink">
                扫码登录企业微信后台
              </h2>
              <p className="text-xs text-ink-muted">登录一次后自动保活，并同步可信 IP</p>
            </div>
          </div>
          <IconButton label="关闭登录窗口" onClick={requestClose} className="-mr-2 -mt-2">
            <IconX className="h-5 w-5" />
          </IconButton>
        </div>

        <div className="px-6 py-6">
          {state === "success" ? (
            <div
              role="status"
              aria-live="polite"
              className="flex flex-col items-center gap-3 py-8 text-center"
            >
              <div className="flex h-14 w-14 items-center justify-center rounded-full border border-ok/30 bg-ok/10 text-ok">
                <IconCheckCircle className="h-7 w-7" />
              </div>
              <p className="text-base font-semibold text-ink">登录成功</p>
              <p className="text-sm text-ink-muted">
                会话已保存并开始保活，正在自动检测并同步可信 IP。
              </p>
            </div>
          ) : state === "need_captcha" ? (
            <form onSubmit={handleCaptcha} className="space-y-4" noValidate>
              <div className="flex items-start gap-3 rounded-2xl border border-info/25 bg-info/10 p-4">
                <IconKey className="mt-0.5 h-5 w-5 shrink-0 text-info" />
                <div className="space-y-0.5 text-sm">
                  <p className="font-medium text-ink">需要短信验证码</p>
                  <p className="text-ink-muted">
                    {activeLogin?.message &&
                    !activeLogin.message.includes("需要短信验证") &&
                    !activeLogin.message.includes("未通过")
                      ? activeLogin.message
                      : "请输入企业微信发送到手机短信的验证码。"}
                  </p>
                </div>
              </div>
              <div className="space-y-1.5">
                <label htmlFor="captcha-code" className="block text-sm font-medium text-ink">
                  短信验证码
                </label>
                <input
                  ref={inputRef}
                  id="captcha-code"
                  name="code"
                  type="text"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  pattern="[0-9]*"
                  maxLength={8}
                  placeholder="请输入 4–8 位数字"
                  value={code}
                  onChange={(event) => {
                    setCode(event.target.value.replace(/\D/g, ""));
                    setCaptchaError(null);
                  }}
                  aria-describedby="captcha-help"
                  aria-invalid={captchaError ? true : undefined}
                  className="focus-ring h-12 w-full rounded-xl border border-line bg-surface-raised px-3.5 text-base tracking-[0.3em] text-ink placeholder:tracking-normal placeholder:text-ink-faint"
                />
                <p id="captcha-help" className="text-xs text-ink-muted">
                  打开手机短信，找到企业微信发来的验证码并输入。
                </p>
                {captchaError ? <InlineError>{captchaError}</InlineError> : null}
              </div>
              <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
                <Button variant="ghost" onClick={requestClose} disabled={submitting}>
                  取消登录
                </Button>
                <Button
                  type="submit"
                  variant="primary"
                  loading={submitting}
                  disabled={code.length < 4}
                >
                  提交验证码
                </Button>
              </div>
            </form>
          ) : state === "expired" ? (
            <div className="flex flex-col items-center gap-4 py-6 text-center">
              <div className="flex h-14 w-14 items-center justify-center rounded-2xl border border-warn/30 bg-warn/10 text-warn">
                <IconQrCode className="h-6 w-6" />
              </div>
              <div className="space-y-1">
                <p className="text-base font-semibold text-ink">二维码已过期</p>
                <p className="text-sm text-ink-muted">请刷新二维码后，使用企业微信重新扫码。</p>
              </div>
              <Button
                variant="primary"
                onClick={handleRefresh}
                loading={refreshing}
                icon={<IconRefresh className="h-4 w-4" />}
              >
                刷新二维码
              </Button>
            </div>
          ) : state === "error" || (startError && !showQr && !showInitialLoading) ? (
            <div className="flex flex-col items-center gap-4 py-6 text-center">
              <div className="flex h-14 w-14 items-center justify-center rounded-2xl border border-danger/30 bg-danger/10 text-danger">
                <IconAlertTriangle className="h-6 w-6" />
              </div>
              <div className="space-y-1">
                <p className="text-base font-semibold text-ink">登录流程出错</p>
                <p className="text-sm text-ink-muted [overflow-wrap:anywhere]">
                  {state === "error" ? activeLogin?.message : startError}
                </p>
              </div>
              <Button
                variant="primary"
                onClick={handleRefresh}
                loading={refreshing}
                icon={<IconRefresh className="h-4 w-4" />}
              >
                重试
              </Button>
            </div>
          ) : showQr && activeLogin?.qr_image ? (
            <div className="flex flex-col items-center gap-4">
              <div className="rounded-2xl bg-white p-3 shadow-inner">
                <img
                  src={activeLogin.qr_image}
                  alt="企业微信管理后台登录二维码，请使用企业微信扫码"
                  width={208}
                  height={208}
                  className="h-52 w-52 rounded-lg"
                />
              </div>
              <div className="w-full space-y-1.5">
                <div
                  className="h-1.5 w-full overflow-hidden rounded-full bg-ink/10"
                  role="progressbar"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={progress.percent}
                  aria-label="二维码剩余有效期"
                >
                  <div
                    className="h-full w-full origin-left rounded-full bg-accent transition-transform duration-500 ease-linear"
                    style={{ transform: `scaleX(${progress.percent / 100})` }}
                  />
                </div>
                <div className="flex items-center justify-between gap-2 text-xs tabular-nums text-ink-muted">
                  <span>二维码剩余 {formatCountdown(progress.remaining)}</span>
                  <span>{progress.remaining <= 15 ? "即将过期，请尽快扫码" : "扫码后在手机上确认"}</span>
                </div>
              </div>
              <ol className="w-full space-y-2 rounded-2xl border border-line bg-surface-raised p-4 text-sm text-ink-muted">
                <Step n={1}>
                  <IconSmartphone className="h-4 w-4 shrink-0" />
                  打开手机上的企业微信 App
                </Step>
                <Step n={2}>
                  <IconQrCode className="h-4 w-4 shrink-0" />
                  点击右上角 + 号，选择「扫一扫」
                </Step>
                <Step n={3}>
                  <IconShieldCheck className="h-4 w-4 shrink-0" />
                  扫描上方二维码，并在手机上确认
                </Step>
              </ol>
              <div className="flex w-full items-center justify-between gap-3">
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={handleRefresh}
                  loading={refreshing}
                  icon={<IconRefresh className="h-4 w-4" />}
                >
                  刷新二维码
                </Button>
                <span className="text-xs text-ink-faint">会话仅保存在服务端</span>
              </div>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-3 py-10 text-center">
              <Spinner className="h-6 w-6 text-ink-muted" />
              <p className="text-sm text-ink-muted">正在获取登录二维码…</p>
              {startError ? (
                <div className="w-full space-y-3 pt-2">
                  <InlineError>{startError}</InlineError>
                  <Button variant="secondary" size="sm" onClick={handleRefresh} loading={refreshing}>
                    重试
                  </Button>
                </div>
              ) : null}
            </div>
          )}
        </div>

        <p className="border-t border-line px-6 py-3 text-center text-xs text-ink-faint">
          Cookie 只保存在服务端数据目录，不会显示在页面或日志中。
        </p>
      </div>
    </div>
  );
}
