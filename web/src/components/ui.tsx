import type { ButtonHTMLAttributes, HTMLAttributes, ReactNode } from "react";

import { IconAlertTriangle, IconLoader } from "../icons";

export type Tone = "ok" | "warn" | "danger" | "info" | "neutral";

const TONE_CLASS: Record<Tone, string> = {
  ok: "bg-ok/12 text-ok",
  warn: "bg-warn/12 text-warn",
  danger: "bg-danger/12 text-danger",
  info: "bg-info/12 text-info",
  neutral: "bg-ink/6 text-ink-muted",
};

export function Card({ className = "", ...rest }: HTMLAttributes<HTMLDivElement>) {
  return <div className={`panel ${className}`} {...rest} />;
}

export function StatusPill({
  tone,
  icon,
  children,
  className = "",
}: {
  tone: Tone;
  icon?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-1 text-[11px] font-medium leading-none ${TONE_CLASS[tone]} ${className}`}
    >
      {icon ? (
        <span aria-hidden="true" className="inline-flex">
          {icon}
        </span>
      ) : null}
      {children}
    </span>
  );
}

export function StatusDot({ tone, pulse = false }: { tone: Tone; pulse?: boolean }) {
  const dot: Record<Tone, string> = {
    ok: "bg-ok",
    warn: "bg-warn",
    danger: "bg-danger",
    info: "bg-info",
    neutral: "bg-ink-faint",
  };
  return (
    <span
      aria-hidden="true"
      className={`inline-block h-1.5 w-1.5 shrink-0 rounded-full ${dot[tone]} ${pulse ? "animate-pulse-dot" : ""}`}
    />
  );
}

type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";
type ButtonSize = "md" | "sm";

const VARIANT_CLASS: Record<ButtonVariant, string> = {
  primary:
    "bg-accent text-accent-ink font-semibold hover:bg-accent/90 active:bg-accent/80",
  secondary: "bg-ink/6 text-ink hover:bg-ink/10 active:bg-ink/15",
  ghost: "text-ink-muted hover:bg-ink/6 hover:text-ink active:bg-ink/10",
  danger: "text-danger hover:bg-danger/10 active:bg-danger/15",
};

const SIZE_CLASS: Record<ButtonSize, string> = {
  md: "h-11 px-5 text-sm sm:h-10 sm:px-4",
  sm: "h-11 px-3.5 text-sm sm:h-9 sm:px-3",
};

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  icon?: ReactNode;
}

export function Button({
  variant = "secondary",
  size = "md",
  loading = false,
  icon,
  children,
  className = "",
  disabled,
  type = "button",
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={`focus-ring inline-flex cursor-pointer select-none items-center justify-center gap-2 whitespace-nowrap rounded-[0.625rem] font-medium transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-45 ${VARIANT_CLASS[variant]} ${SIZE_CLASS[size]} ${className}`}
      {...rest}
    >
      {loading ? (
        <IconLoader className="h-4 w-4 animate-spin" />
      ) : icon ? (
        <span aria-hidden="true" className="inline-flex shrink-0 items-center">
          {icon}
        </span>
      ) : null}
      {children}
    </button>
  );
}

export function IconButton({
  label,
  tone = "default",
  children,
  className = "",
  type = "button",
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  label: string;
  tone?: "default" | "danger";
}) {
  return (
    <button
      type={type}
      aria-label={label}
      title={label}
      className={`focus-ring inline-flex h-11 w-11 shrink-0 cursor-pointer items-center justify-center rounded-[0.625rem] transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-45 sm:h-9 sm:w-9 ${
        tone === "danger"
          ? "text-ink-faint hover:bg-danger/10 hover:text-danger"
          : "text-ink-muted hover:bg-ink/6 hover:text-ink"
      } ${className}`}
      {...rest}
    >
      {children}
    </button>
  );
}

export function Toggle({
  checked,
  onChange,
  label,
  disabled = false,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className="focus-ring inline-flex h-11 w-12 shrink-0 cursor-pointer items-center justify-center rounded-lg disabled:cursor-not-allowed disabled:opacity-45"
    >
      <span
        aria-hidden="true"
        className={`relative inline-flex h-6 w-10 items-center rounded-full transition-colors duration-200 ${
          checked ? "bg-accent" : "bg-ink/15"
        }`}
      >
        <span
          className={`inline-block h-[18px] w-[18px] rounded-full bg-white shadow-sm transition-transform duration-200 ${
            checked ? "translate-x-[20px]" : "translate-x-[3px]"
          }`}
        />
      </span>
    </button>
  );
}

export function Skeleton({ className = "" }: { className?: string }) {
  return <div className={`skeleton ${className}`} aria-hidden="true" />;
}

export function Spinner({ className = "h-5 w-5" }: { className?: string }) {
  return <IconLoader className={`${className} animate-spin`} />;
}

export function InlineError({ children }: { children: ReactNode }) {
  return (
    <p role="alert" className="flex items-start gap-1.5 text-sm text-danger">
      <IconAlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
      <span className="[overflow-wrap:anywhere]">{children}</span>
    </p>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 px-6 py-14 text-center">
      <div className="flex h-10 w-10 items-center justify-center rounded-full bg-ink/5 text-ink-faint">
        {icon}
      </div>
      <div className="space-y-1">
        <p className="text-sm font-medium text-ink">{title}</p>
        {description ? (
          <p className="mx-auto max-w-sm text-xs text-ink-muted">{description}</p>
        ) : null}
      </div>
      {action}
    </div>
  );
}

export function PageHeader({
  title,
  actions,
}: {
  title: string;
  actions?: ReactNode;
}) {
  return (
    <header className="mb-8 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
      <h1 className="text-[1.7rem] font-semibold leading-tight tracking-[-0.025em] text-ink sm:text-[2rem]">
        {title}
      </h1>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  );
}

export function SectionHeader({
  id,
  title,
  meta,
  action,
}: {
  id?: string;
  title: string;
  meta?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-2">
      <div className="min-w-0">
        <h2 id={id} className="text-sm font-semibold tracking-tight text-ink">
          {title}
        </h2>
        {meta ? <p className="mt-0.5 text-xs text-ink-faint">{meta}</p> : null}
      </div>
      {action ? <div className="flex items-center gap-1.5">{action}</div> : null}
    </div>
  );
}
