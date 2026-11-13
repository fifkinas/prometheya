import React, { createContext, use, useCallback, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';

export type ToastKind = 'success' | 'error' | 'info' | 'warning';

export interface ToastAction {
    label: string;
    onClick: () => void;
}

export interface ToastItem {
    id: number;
    kind: ToastKind;
    message: string;
    /** 0 -- do not auto-hide (for errors that have to be read). */
    duration: number;
    /** «Скасувати», and what it undoes. See `undo` below. */
    action?: ToastAction;
}

interface ToastApi {
    show: (message: string, kind?: ToastKind, duration?: number) => void;
    success: (message: string, duration?: number) => void;
    error: (message: string, duration?: number) => void;
    info: (message: string, duration?: number) => void;
    warning: (message: string, duration?: number) => void;
    /**
     * «Запис видалено · Скасувати» — do it, then offer the way back.
     *
     * The alternative is a confirm dialog, and on a reversible action a
     * confirm is worse than nothing. A foreman deleting output entries taps
     * «Так» dozens of times in a shift and stops reading the question by the
     * fourth one, so the dialog costs a tap every time and protects on none of
     * them: it has become a reflex, which is the opposite of a safeguard. Undo
     * asks nothing, and the one time in fifty that the wrong row went is the
     * one time the foreman actually looks at this toast.
     *
     * Seven seconds rather than the usual three: long enough to notice the
     * mistake and reach the button on a tablet held in one hand.
     *
     * Reversible only. A confirm is still right where there is no way back --
     * the final export to Drive, deleting a person outright, pulling back a
     * report that has already been uploaded.
     */
    undo: (message: string, onUndo: () => void, duration?: number) => void;
    dismiss: (id: number) => void;
}

const ToastContext = createContext<ToastApi | null>(null);

// The glyph's ink is the one each fill carries (index.css «on-status»): dark on
// the dark theme's light fills, white on the light theme's, ink on the yellow.
const STYLES: Record<ToastKind, { bar: string; icon: string; label: string }> = {
    success: { bar: 'bg-success text-on-status', icon: '✓', label: 'Успішно' },
    error: { bar: 'bg-danger text-on-status', icon: '✕', label: 'Помилка' },
    warning: { bar: 'bg-warning text-on-warning', icon: '!', label: 'Увага' },
    info: { bar: 'bg-info text-on-status', icon: 'i', label: 'Повідомлення' },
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

    const push = useCallback(
        (message: string, kind: ToastKind, duration: number, action?: ToastAction) => {
            const id = nextId.current++;
            setItems((prev) => {
                // More than five on screen is pointless: nobody will read the bottom ones in time.
                // Spread rather than `action` outright: exactOptionalPropertyTypes
                // treats an explicit undefined as a different thing from absent.
                const next: ToastItem[] = [
                    ...prev,
                    { id, kind, message, duration, ...(action ? { action } : {}) },
                ];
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

    // `show` keeps its three-argument shape, and the action is reachable only
    // through `undo`: no call site gets to invent its own wording for the way
    // back, and none gets to hang an arbitrary button off a notification.
    const show = useCallback(
        (message: string, kind: ToastKind = 'info', duration = 4000) =>
            push(message, kind, duration),
        [push],
    );

    const api = useMemo<ToastApi>(
        () => ({
            show,
            // An error is not auto-hidden: there has to be time to read it.
            error: (m, d = 0) => show(m, 'error', d),
            success: (m, d = 3000) => show(m, 'success', d),
            info: (m, d = 4000) => show(m, 'info', d),
            warning: (m, d = 6000) => show(m, 'warning', d),
            undo: (m, onUndo, d = 7000) =>
                push(m, 'success', d, { label: 'Скасувати', onClick: onUndo }),
            dismiss,
        }),
        [show, push, dismiss],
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
                                        className={`mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-sm font-semibold ${style.bar}`}
                                    >
                                        {style.icon}
                                    </span>

                                    <div className="min-w-0 flex-1">
                                        <span className="sr-only">{style.label}: </span>
                                        <p className="break-words text-sm leading-snug text-ink">
                                            {t.message}
                                        </p>
                                    </div>

                                    {t.action && (
                                        <button
                                            type="button"
                                            onClick={() => {
                                                t.action?.onClick();
                                                dismiss(t.id);
                                            }}
                                            // Full tap height, like the close button
                                            // beside it. This is pressed on a tablet,
                                            // in a hurry, by somebody who has just
                                            // realised the wrong row went.
                                            className="-my-1 flex h-11 shrink-0 items-center rounded-md px-3 text-sm font-semibold text-accent-text transition-colors hover:bg-surface-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                                        >
                                            {t.action.label}
                                        </button>
                                    )}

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
