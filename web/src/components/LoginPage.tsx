import { useRef, useState, type FormEvent } from "react";

import { api, errorMessage } from "../api";
import { validateLoginInput } from "../authValidation";
import {
  IconEye,
  IconEyeOff,
  IconLock,
  IconMoon,
  IconShieldCheck,
  IconSun,
  IconUser,
} from "../icons";
import { Button, InlineError } from "./ui";

const INPUT_CLASS =
  "focus-ring h-11 w-full rounded-xl border border-line bg-surface-raised pl-9 text-sm text-ink placeholder:text-ink-faint";

export function LoginPage({
  theme,
  onToggleTheme,
  notice,
  onLoggedIn,
}: {
  theme: "dark" | "light";
  onToggleTheme: () => void;
  notice?: string | null;
  onLoggedIn: (username: string) => void;
}) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const usernameRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const invalid = validateLoginInput(username, password);
    if (invalid) {
      setError(invalid);
      if (!username.trim()) usernameRef.current?.focus();
      else passwordRef.current?.focus();
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.authLogin(username.trim(), password);
      onLoggedIn(res.username);
    } catch (err) {
      setError(errorMessage(err));
      passwordRef.current?.focus();
      passwordRef.current?.select();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="relative flex min-h-dvh flex-col items-center justify-center overflow-hidden bg-bg px-4 py-10">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -top-36 left-1/2 h-[30rem] w-[30rem] -translate-x-1/2 rounded-full bg-accent/10 blur-3xl"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -bottom-44 -right-28 h-[26rem] w-[26rem] rounded-full bg-brand/40 blur-3xl"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -bottom-56 -left-28 h-[22rem] w-[22rem] rounded-full bg-brand/25 blur-3xl"
      />

      <button
        type="button"
        onClick={onToggleTheme}
        aria-label={theme === "dark" ? "切换为亮色主题" : "切换为暗色主题"}
        className="focus-ring absolute right-4 top-4 z-10 inline-flex h-11 w-11 cursor-pointer items-center justify-center rounded-xl border border-line bg-surface/80 text-ink-muted backdrop-blur transition-colors hover:bg-ink/5 hover:text-ink sm:right-6 sm:top-6"
      >
        {theme === "dark" ? <IconSun className="h-5 w-5" /> : <IconMoon className="h-5 w-5" />}
      </button>

      <main className="relative w-full max-w-sm">
        <div className="mb-6 flex flex-col items-center gap-3 text-center">
          <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-accent text-accent-ink shadow-[0_18px_40px_-18px_var(--c-accent)]">
            <IconShieldCheck className="h-7 w-7" />
          </div>
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-ink">WeChatIP</h1>
            <p className="mt-1 text-sm text-ink-muted">企业微信可信 IP 自动维护工具</p>
          </div>
        </div>

        <section
          aria-labelledby="login-title"
          className="card p-6 shadow-[0_32px_64px_-32px_rgba(0,0,0,0.55)] sm:p-7"
        >
          <h2 id="login-title" className="text-lg font-semibold tracking-tight text-ink">
            登录管理面板
          </h2>
          <p className="mt-1 text-xs text-ink-muted">请输入管理员账号和密码继续访问。</p>

          {notice ? (
            <div
              role="status"
              aria-live="polite"
              className="mt-4 rounded-xl border border-info/25 bg-info/10 px-3 py-2 text-xs text-info [overflow-wrap:anywhere]"
            >
              {notice}
            </div>
          ) : null}

          <form onSubmit={handleSubmit} className="mt-4 space-y-4" noValidate>
            <div className="space-y-1.5">
              <label htmlFor="login-username" className="block text-sm font-medium text-ink">
                用户名
              </label>
              <div className="relative">
                <IconUser className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-faint" />
                <input
                  ref={usernameRef}
                  id="login-username"
                  name="username"
                  type="text"
                  autoComplete="username"
                  autoCapitalize="none"
                  autoFocus
                  spellCheck={false}
                  placeholder="请输入用户名（默认 admin）"
                  value={username}
                  onChange={(event) => {
                    setUsername(event.target.value);
                    setError(null);
                  }}
                  aria-describedby={error ? "login-error" : undefined}
                  aria-invalid={error ? true : undefined}
                  className={INPUT_CLASS}
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <label htmlFor="login-password" className="block text-sm font-medium text-ink">
                密码
              </label>
              <div className="relative">
                <IconLock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-faint" />
                <input
                  ref={passwordRef}
                  id="login-password"
                  name="password"
                  type={showPassword ? "text" : "password"}
                  autoComplete="current-password"
                  placeholder="请输入密码"
                  value={password}
                  onChange={(event) => {
                    setPassword(event.target.value);
                    setError(null);
                  }}
                  aria-describedby={error ? "login-error" : undefined}
                  aria-invalid={error ? true : undefined}
                  className={`${INPUT_CLASS} pr-12`}
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? "隐藏密码" : "显示密码"}
                  aria-pressed={showPassword}
                  className="focus-ring absolute right-1 top-1/2 inline-flex h-9 w-9 -translate-y-1/2 cursor-pointer items-center justify-center rounded-lg text-ink-muted transition-colors hover:bg-ink/5 hover:text-ink"
                >
                  {showPassword ? (
                    <IconEyeOff className="h-4 w-4" />
                  ) : (
                    <IconEye className="h-4 w-4" />
                  )}
                </button>
              </div>
            </div>

            {error ? (
              <div id="login-error" aria-live="assertive">
                <InlineError>{error}</InlineError>
              </div>
            ) : null}

            <Button type="submit" variant="primary" loading={submitting} className="w-full">
              登录
            </Button>
          </form>

          <p className="mt-4 border-t border-line pt-4 text-xs leading-relaxed text-ink-faint">
            首次部署默认账号为 <span className="font-mono text-ink-muted">admin</span>
            、默认密码见 README；登录后请尽快在「设置 → 账号与安全」中修改密码。用户名由环境变量{" "}
            <span className="font-mono text-ink-muted">WECHATIP_USERNAME</span> 设置，不能在页面修改。
          </p>
        </section>
      </main>
    </div>
  );
}
