import React, {
    createContext,
    use,
    useCallback,
    useEffect,
    useLayoutEffect,
    useMemo,
    useRef,
    useState,
} from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';

import { useMotionAllowed } from '@/hooks/useMotionAllowed';

import { LAYER_EXIT_MS } from './layerMotion';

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
    /**
     * Dismissed and leaving («Р-27i» i-2): drawn for its 160 ms exit, hidden
     * from the accessibility tree and from the pointer, then removed.
     */
    closing?: boolean;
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
    // m8: a station keeps no layer motion either (`useMotionAllowed`).
    const reduceMotion = !useMotionAllowed();
    // Read by `dismiss`, which keeps one identity for the timers that call it.
    const reduceRef = useRef(reduceMotion);
    useEffect(() => {
        reduceRef.current = reduceMotion;
    }, [reduceMotion]);

    const remove = useCallback((id: number) => {
        setItems((prev) => prev.filter((t) => t.id !== id));
    }, []);

    // «Р-27i» i-2: a dismissed notification leaves in 160 ms rather than in
    // one frame — marked `closing`, then removed. Under reduced motion it goes
    // at once. A second dismiss of a leaving one changes nothing.
    const dismiss = useCallback(
        (id: number) => {
            const timer = timers.current.get(id);
            if (timer) {
                clearTimeout(timer);
                timers.current.delete(id);
            }
            if (reduceRef.current) {
                remove(id);
                return;
            }
            setItems((prev) => prev.map((t) => (t.id === id ? { ...t, closing: true } : t)));
            setTimeout(() => remove(id), LAYER_EXIT_MS.toast);
        },
        [remove],
    );

    // The stack closes a gap by moving, never by snapping (FLIP): after every
    // change each notification that stays is put back where it stood with a
    // transform and let go over `--dur-2`. A new one has no old place and
    // enters by its own class. Nothing travels under reduced motion.
    const nodes = useRef(new Map<number, HTMLDivElement>());
    const tops = useRef(new Map<number, number>());
    useLayoutEffect(() => {
        const next = new Map<number, number>();
        for (const [id, node] of nodes.current) {
            const top = node.getBoundingClientRect().top;
            next.set(id, top);
            const before = tops.current.get(id);
            if (reduceMotion || before === undefined || before === top) continue;
            node.style.transition = 'none';
            node.style.transform = `translateY(${before - top}px)`;
            // Commit the old place before letting it go.
            void node.offsetHeight;
            node.style.transition = 'transform var(--dur-2) var(--ease-swift)';
            node.style.transform = '';
            const settle = (event: TransitionEvent) => {
                if (event.target !== node) return;
                node.style.transition = '';
                node.removeEventListener('transitionend', settle);
            };
            node.addEventListener('transitionend', settle);
        }
        tops.current = next;
    }, [items, reduceMotion]);

    const push = useCallback(
        (message: string, kind: ToastKind, duration: number, action?: ToastAction) => {
            const id = nextId.current++;
            setItems((prev) => {
                // More than five on screen is pointless: nobody will read the bottom ones in time.
                // Spread rather than `action` outright: exactOptionalPropertyTypes
                // treats an explicit undefined as a different thing from absent.
                // A leaving one does not count against the five.
                const next: ToastItem[] = [
                    ...prev,
                    { id, kind, message, duration, ...(action ? { action } : {}) },
                ];
                const staying = next.filter((t) => !t.closing);
                const dropped = new Set(staying.slice(0, -5).map((t) => t.id));
                return next.filter((t) => !dropped.has(t.id));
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
                                    ref={(node) => {
                                        if (node) nodes.current.set(t.id, node);
                                        else nodes.current.delete(t.id);
                                    }}
                                    role={t.kind === 'error' ? 'alert' : 'status'}
                                    aria-hidden={t.closing || undefined}
                                    inert={t.closing || undefined}
                                    data-closing={t.closing || undefined}
                                    className={[
                                        // In on mount only, so a re-render replays
                                        // nothing; no class under reduced motion.
                                        reduceMotion ? '' : t.closing ? 'toast-out' : 'toast-in',
                                        t.closing ? 'pointer-events-none' : 'pointer-events-auto',
                                        'flex items-start gap-3 overflow-hidden rounded-lg border border-line bg-surface-raised p-4 shadow-2',
                                    ]
                                        .filter(Boolean)
                                        .join(' ')}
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
            'useToast викликано поза ToastProvider - оберніть застосунок у <ToastProvider>.',
        );
    }
    return ctx;
}
