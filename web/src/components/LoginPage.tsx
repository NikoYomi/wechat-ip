import { useRef, useState, type FormEvent } from "react";

import { api, errorMessage } from "../api";
import { validateLoginInput } from "../authValidation";
import { IconEye, IconEyeOff, IconMoon, IconSun } from "../icons";
import { Button, InlineError } from "./ui";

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
    <div className="relative flex min-h-dvh flex-col overflow-hidden bg-bg">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -top-48 left-1/2 h-[34rem] w-[34rem] -translate-x-1/2 rounded-full bg-accent/8 blur-3xl"
      />

      <button
        type="button"
        onClick={onToggleTheme}
        aria-label={theme === "dark" ? "切换为亮色主题" : "切换为暗色主题"}
        className="focus-ring absolute right-4 top-4 z-10 inline-flex h-11 w-11 cursor-pointer items-center justify-center rounded-lg text-ink-muted transition-colors hover:bg-ink/6 hover:text-ink sm:right-6 sm:top-6"
      >
        {theme === "dark" ? <IconSun className="h-5 w-5" /> : <IconMoon className="h-5 w-5" />}
      </button>

      <main className="relative mx-auto flex w-full max-w-[400px] flex-1 flex-col justify-center px-6 py-14">
        <div className="mb-10 flex items-center gap-3.5">
          <img
            src="/logo.svg"
            alt="WeChatIP Logo"
            className="h-12 w-12 rounded-2xl"
          />
          <div className="leading-tight">
            <h1 className="text-[1.35rem] font-semibold tracking-tight text-ink">WeChatIP</h1>
            <p className="mt-0.5 text-xs text-ink-muted">企业微信可信 IP 自动维护工具</p>
          </div>
        </div>

        <section aria-labelledby="login-title">
          <h2 id="login-title" className="text-2xl font-semibold tracking-tight text-ink">
            登录管理面板
          </h2>

          {notice ? (
            <div
              role="status"
              aria-live="polite"
              className="mt-4 rounded-lg bg-info/10 px-3 py-2 text-xs text-info [overflow-wrap:anywhere]"
            >
              {notice}
            </div>
          ) : null}

          <form onSubmit={handleSubmit} className="mt-7 space-y-5" noValidate>
            <div className="space-y-1.5">
              <label htmlFor="login-username" className="block text-xs font-medium text-ink-muted">
                用户名
              </label>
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
                className="input h-12 text-base sm:text-sm"
              />
            </div>

            <div className="space-y-1.5">
              <label htmlFor="login-password" className="block text-xs font-medium text-ink-muted">
                密码
              </label>
              <div className="relative">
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
                  className="input h-12 pr-12 text-base sm:text-sm"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? "隐藏密码" : "显示密码"}
                  aria-pressed={showPassword}
                  className="focus-ring absolute right-1 top-1/2 inline-flex h-10 w-10 -translate-y-1/2 cursor-pointer items-center justify-center rounded-lg text-ink-muted transition-colors hover:bg-ink/6 hover:text-ink"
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

            <Button type="submit" variant="primary" loading={submitting} className="mt-2 h-12 w-full">
              登录
            </Button>
          </form>
        </section>
      </main>
    </div>
  );
}
