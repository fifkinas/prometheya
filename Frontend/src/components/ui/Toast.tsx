import React, { createContext, use, useCallback, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';

export type ToastKind = 'success' | 'error' | 'info' | 'warning';

export interface ToastItem {
    id: number;
    kind: ToastKind;
    message: string;
    /** 0 -- do not auto-hide (for errors that have to be read). */
    duration: number;
}

interface ToastApi {
    show: (message: string, kind?: ToastKind, duration?: number) => void;
    success: (message: string, duration?: number) => void;
    error: (message: string, duration?: number) => void;
    info: (message: string, duration?: number) => void;
    warning: (message: string, duration?: number) => void;
    dismiss: (id: number) => void;
}

const ToastContext = createContext<ToastApi | null>(null);

const STYLES: Record<ToastKind, { bar: string; icon: string; label: string }> = {
    success: { bar: 'bg-success', icon: '✓', label: 'Успішно' },
    error: { bar: 'bg-danger', icon: '✕', label: 'Помилка' },
    warning: { bar: 'bg-warning', icon: '!', label: 'Увага' },
    info: { bar: 'bg-info', icon: 'i', label: 'Повідомлення' },
};

/**
 * Notifications instead of the native alert().
 *
 * The project had 30 calls to alert()/confirm(). On a tablet in the shop a system
 * dialog blocks the ENTIRE interface until "OK" is pressed -- and while it is up
 * the tablet accepts neither prints nor attendance marks. Worse, alert() was in
 * places doing the job of form validation.
 */
export const ToastProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
    const [items, setItems] = useState<ToastItem[]>([]);
    const nextId = useRef(1);
    const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());

    const dismiss = useCallback((id: number) => {
        const timer = timers.current.get(id);
        if (timer) {
            clearTimeout(timer);
            timers.current.delete(id);
        }
        setItems((prev) => prev.filter((t) => t.id !== id));
    }, []);

    const show = useCallback(
        (message: string, kind: ToastKind = 'info', duration = 4000) => {
            const id = nextId.current++;
            setItems((prev) => {
                // More than five on screen is pointless: nobody will read the bottom ones in time.
                const next = [...prev, { id, kind, message, duration }];
                return next.slice(-5);
            });

            if (duration > 0) {
                timers.current.set(
                    id,
                    setTimeout(() => dismiss(id), duration),
                );
            }
        },
        [dismiss],
    );

    const api = useMemo<ToastApi>(
        () => ({
            show,
            // An error is not auto-hidden: there has to be time to read it.
            error: (m, d = 0) => show(m, 'error', d),
            success: (m, d = 3000) => show(m, 'success', d),
            info: (m, d = 4000) => show(m, 'info', d),
            warning: (m, d = 6000) => show(m, 'warning', d),
            dismiss,
        }),
        [show, dismiss],
    );

    return (
        <ToastContext value={api}>
            {children}
            {typeof document !== 'undefined' &&
                createPortal(
                    <div
                        // polite rather than assertive: a notification must not interrupt
                        // whatever the screen reader is announcing right now.
                        aria-live="polite"
                        aria-relevant="additions"
                        className="pointer-events-none fixed bottom-4 right-4 z-[1000000] flex w-[min(92vw,26rem)] flex-col gap-3"
                    >
                        {items.map((t) => {
                            const style = STYLES[t.kind];
                            return (
                                <div
                                    key={t.id}
                                    role={t.kind === 'error' ? 'alert' : 'status'}
                                    className="animate-fade-in-up pointer-events-auto flex items-start gap-3 overflow-hidden rounded-lg border border-line bg-surface-raised p-4 shadow-2"
                                >
                                    <span
                                        aria-hidden="true"
                                        className={`mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-sm font-semibold text-on-accent ${style.bar}`}
                                    >
                                        {style.icon}
                                    </span>

                                    <div className="min-w-0 flex-1">
                                        <span className="sr-only">{style.label}: </span>
                                        <p className="break-words text-sm leading-snug text-ink">
                                            {t.message}
                                        </p>
                                    </div>

                                    <button
                                        type="button"
                                        onClick={() => dismiss(t.id)}
                                        aria-label="Приховати сповіщення"
                                        // Was 28px — the smallest tap target in
                                        // the app, and it appears over whatever
                                        // the person is working on.
                                        className="-mr-2 -mt-2 flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-ink-subtle transition-colors hover:bg-surface-hover hover:text-ink"
                                    >
                                        <X size={16} aria-hidden="true" />
                                    </button>
                                </div>
                            );
                        })}
                    </div>,
                    document.body,
                )}
        </ToastContext>
    );
};

// ToastProvider and its hook deliberately share one file: splitting the provider
// from the hook means two files per primitive purely for fast refresh
// in development.
// eslint-disable-next-line react-refresh/only-export-components
export function useToast(): ToastApi {
    const ctx = use(ToastContext);
    if (!ctx) {
        throw new Error(
            'useToast викликано поза ToastProvider — оберніть застосунок у <ToastProvider>.',
        );
    }
    return ctx;
}
