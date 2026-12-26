import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { IconAlertTriangle, IconCheckCircle, IconInfo, IconX } from "../icons";

export type ToastKind = "success" | "error" | "info";
type PushToast = (kind: ToastKind, message: string) => void;

interface ToastItem {
  id: number;
  kind: ToastKind;
  message: string;
}

const ToastContext = createContext<PushToast>(() => undefined);

export function useToast(): PushToast {
  return useContext(ToastContext);
}

const ICONS: Record<ToastKind, ReactNode> = {
  success: <IconCheckCircle className="h-4 w-4 text-ok" />,
  error: <IconAlertTriangle className="h-4 w-4 text-danger" />,
  info: <IconInfo className="h-4 w-4 text-info" />,
};

const BORDERS: Record<ToastKind, string> = {
  success: "border-ok/35",
  error: "border-danger/40",
  info: "border-line",
};

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const counter = useRef(0);

  const dismiss = useCallback((id: number) => {
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const push = useCallback<PushToast>(
    (kind, message) => {
      counter.current += 1;
      const id = counter.current;
      setToasts((prev) => [...prev.slice(-2), { id, kind, message }]);
      window.setTimeout(() => dismiss(id), kind === "error" ? 6000 : 4000);
    },
    [dismiss],
  );

  const value = useMemo(() => push, [push]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div
        className="pointer-events-none fixed inset-x-0 bottom-24 z-[60] flex flex-col items-center gap-2 px-4 lg:bottom-6 lg:items-end lg:px-8"
        aria-live="polite"
      >
        {toasts.map((toast) => (
          <div
            key={toast.id}
            role={toast.kind === "error" ? "alert" : "status"}
            className={`pointer-events-auto flex w-full max-w-sm items-start gap-2.5 rounded-2xl border bg-surface px-4 py-3 text-sm text-ink shadow-[0_24px_48px_-24px_rgba(0,0,0,0.6)] ${BORDERS[toast.kind]}`}
          >
            <span aria-hidden="true" className="mt-0.5 inline-flex shrink-0">
              {ICONS[toast.kind]}
            </span>
            <p className="min-w-0 flex-1 leading-relaxed [overflow-wrap:anywhere]">
              {toast.message}
            </p>
            <button
              type="button"
              onClick={() => dismiss(toast.id)}
              aria-label="关闭提示"
              className="focus-ring -m-1 inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg text-ink-muted transition-colors hover:bg-ink/5 hover:text-ink"
            >
              <IconX className="h-4 w-4" />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}
