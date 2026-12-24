import React, { memo, useCallback, useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';

import { useMotionAllowed } from '@/hooks/useMotionAllowed';
import { usePrefersReducedMotion } from '@/hooks/usePrefersReducedMotion';

import { dialogStack } from './dialogStack';
import { LAYER_EXIT_MS } from './layerMotion';

export interface ModalProps {
    isOpen: boolean;
    onClose: () => void;
    title?: React.ReactNode;
    description?: React.ReactNode;
    children: React.ReactNode;
    footer?: React.ReactNode;
    size?: 'sm' | 'md' | 'lg' | 'xl';
    /** Disable closing by backdrop click and by the Escape key. */
    dismissible?: boolean;
    /**
     * What the header's cross says to a screen reader. «Закрити» by default;
     * a dialog whose close means something more — the trial question comes
     * back in an hour («Р-17») — names that instead.
     */
    closeLabel?: string;
    /**
     * bottom -- a sheet from the bottom of the screen. Not cosmetic: on a shop
     * tablet the top of the screen is out of thumb reach, so choosing an absence
     * reason and filing a shift complaint open down there.
     *
     * fullscreen -- the whole screen, no gutter and no width cap («Т-7»): a badge
     * held up to a scanner is the only thing on the phone while it is open.
     *
     * side -- a drawer from the right edge («Р-27» pass 3, the person card): 480 px
     * at 1024 and up with a fine pointer, the whole screen on a touch panel or
     * anything narrower. The same portal, Escape, focus trap and `inert` page as
     * every other dialog; the content draws its own frame (`chrome={false}`).
     *
     * dock -- the phone panel's sheet «Ще» («Р-27d» 3d-5): full width, standing on
     * the dock (`--panel-dock-h` plus the safe area) and leaving the dock in view
     * under it. No gutter and no width cap; the content draws its own frame.
     */
    placement?: 'center' | 'bottom' | 'fullscreen' | 'side' | 'dock';
    /**
     * The dialog's name to a screen reader when no `title` is drawn, which is the
     * case for a `chrome={false}` dialog: `title` is what its header would show.
     */
    ariaLabel?: string;
    /**
     * false -- the primitive supplies only the portal, backdrop, Escape, focus trap
     * and role="dialog", while the content draws its own frame and padding. Needed
     * where the dialog looks like a list of actions rather than a card with a header.
     */
    chrome?: boolean;
    className?: string;
    /**
     * Called once the dialog has left the screen after `isOpen` went false:
     * when its exit ends, or at once under reduced motion. For a parent that
     * keeps the dialog mounted only to let it leave (the person drawer).
     */
    onExited?: () => void;
    /**
     * «Р-27z-5» (the owner, 19.12.2026): the entry and the exit play on a
     * station's screen too — the windows that change who holds the table
     * opened there with a jump. The one exception to m8; reduced motion still
     * means no motion.
     */
    stationMotion?: boolean;
}

const sizes = {
    sm: 'max-w-sm',
    md: 'max-w-md',
    lg: 'max-w-2xl',
    xl: 'max-w-4xl',
};

// The open dialogs live in `dialogStack.ts` — the rule for their order is there.

/** On <html> while any dialog is open; `html.dialog-open` in index.css locks the page. */
const PAGE_LOCK = 'dialog-open';

/**
 * What a closing dialog shows: the content of its last open render, held.
 *
 * A caller often closes by clearing what the dialog shows — `isOpen={rack !==
 * null}` with `rack` read inside — so re-rendering the content while it leaves
 * would draw an empty or broken card for 140 ms, or throw. While `held` is
 * true the comparator answers «unchanged» and React keeps the previous output.
 */
const HeldContent = memo(
    function HeldContent({ children }: { children: React.ReactNode; held: boolean }) {
        return <>{children}</>;
    },
    (_previous, next) => next.held,
);

/** Elements reachable with the Tab key. */
const FOCUSABLE =
    'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * Modal dialog.
 *
 * Before this, twelve components each reinvented a portal with a backdrop in
 * three different ways, and not one of them closed on Escape, kept focus inside
 * or returned it afterwards. On a tablet in the shop that was a dead end: the
 * only way to close a dialog was to hit a small cross with a finger.
 *
 *
 * The primitive was written back in Phase 4 but adopted in exactly one place --
 * everything else stayed on its own `fixed inset-0 z-[999999]`. All of them are
 * on it now, and the `placement` and `chrome` props exist precisely so that two
 * unusual dialogs (the reasons sheet and the coloured warehouse card) do not
 * remain exceptions "because the primitive cannot do it".
 */
export const Modal: React.FC<ModalProps> = ({
    isOpen,
    onClose,
    title,
    description,
    children,
    footer,
    size = 'md',
    dismissible = true,
    closeLabel = 'Закрити',
    placement = 'center',
    chrome = true,
    ariaLabel,
    className = '',
    onExited,
    stationMotion = false,
}) => {
    // m8: a station keeps no layer motion either (`useMotionAllowed`), except
    // where the dialog asks for it (`stationMotion`).
    const motionAllowed = useMotionAllowed();
    const prefersReduced = usePrefersReducedMotion();
    const reduceMotion = stationMotion ? prefersReduced : !motionAllowed;
    const exitMs = placement === 'side' ? LAYER_EXIT_MS.drawer : LAYER_EXIT_MS.dialog;

    // «Р-27i» i-2: the closing state. When `isOpen` turns false the dialog
    // stays drawn for its exit (140 ms, the drawer 200) — `inert`, hidden from
    // the accessibility tree and out of `dialogStack`, because the effect below
    // is keyed on `isOpen` and its cleanup has already handed back the keyboard,
    // the scroll, the page and the focus. Closing is closed; only the picture
    // lingers. Under reduced motion there is no closing state at all.
    const [closing, setClosing] = useState(false);
    const [wasOpen, setWasOpen] = useState(isOpen);
    if (wasOpen !== isOpen) {
        setWasOpen(isOpen);
        setClosing(!isOpen && !reduceMotion);
    }
    useEffect(() => {
        if (!closing) return;
        const timer = window.setTimeout(() => setClosing(false), exitMs);
        return () => window.clearTimeout(timer);
    }, [closing, exitMs]);

    const shown = isOpen || closing;
    const onExitedRef = useRef(onExited);
    useEffect(() => {
        onExitedRef.current = onExited;
    }, [onExited]);
    const wasShown = useRef(shown);
    useEffect(() => {
        if (wasShown.current && !shown) onExitedRef.current?.();
        wasShown.current = shown;
    }, [shown]);

    const panelRef = useRef<HTMLDivElement>(null);
    const previouslyFocused = useRef<HTMLElement | null>(null);
    /** This instance's entry in `dialogStack`; set while the dialog is open. */
    const stackToken = useRef<symbol | null>(null);
    // useId rather than useRef(Math.random()).current: reading .current during
    // render breaks React's rules (and the React Compiler is enabled here),
    // and on the server such an id would not match the client's.
    const baseId = useId();
    const titleId = `${baseId}-title`;
    const descId = `${baseId}-desc`;

    const handleKeyDown = useCallback(
        (e: KeyboardEvent) => {
            // Only the dialog on top of the stack answers the keyboard. The
            // ones beneath it are covered, and a covered dialog acting on
            // Escape or Tab is how one keypress used to close two dialogs.
            if (dialogStack.top() !== stackToken.current) return;

            if (e.key === 'Escape' && dismissible) {
                e.stopPropagation();
                onClose();
                return;
            }

            if (e.key !== 'Tab' || !panelRef.current) return;

            // Focus trap: Tab must not let the user escape into the content
            // beneath the dialog, which is currently unreachable.
            const items = Array.from(
                panelRef.current.querySelectorAll<HTMLElement>(FOCUSABLE),
            ).filter((el) => el.offsetParent !== null);

            if (items.length === 0) {
                e.preventDefault();
                return;
            }

            const first = items[0];
            const last = items[items.length - 1];
            if (!first || !last) return;

            if (e.shiftKey && document.activeElement === first) {
                e.preventDefault();
                last.focus();
            } else if (!e.shiftKey && document.activeElement === last) {
                e.preventDefault();
                first.focus();
            }
        },
        [dismissible, onClose],
    );

    // The latest-ref pattern keeps `handleKeyDown` out of the effect below.
    // Callers pass `onClose` as an inline arrow, so its identity changes on
    // every parent render — e.g. on each keystroke in a controlled input
    // inside the dialog. An effect keyed on it would tear down and redo the
    // whole focus setup mid-typing: the cleanup hands focus back to the
    // opener, the rAF hands it to the first focusable (the × button), and the
    // next space bar "clicks" that button and closes the dialog under the
    // user's fingers.
    const keyDownRef = useRef(handleKeyDown);
    useEffect(() => {
        keyDownRef.current = handleKeyDown;
    }, [handleKeyDown]);

    useEffect(() => {
        if (!isOpen) return;

        previouslyFocused.current = document.activeElement as HTMLElement;

        // The page under the dialog must not scroll along with it: the first
        // dialog puts `PAGE_LOCK` on <html>, the last one takes it off (the
        // rule is in index.css). Never an overflow on <body>: the page scrolls
        // on <html>, so a hidden <body> becomes a scroll container that never
        // scrolls, every sticky bar inside resolves against it, and on a
        // scrolled page the panel's header and side menu flew up and away
        // (the owner, 16.12.2026). And one class for the whole stack, not a
        // value saved and restored per dialog: a parent unmounted before its
        // child restored first, and the child then put its saved «hidden» back
        // for good.
        //
        // And the page must not be usable either. `inert` takes the whole app
        // root out of the tab order, out of the accessibility tree and out of
        // hit testing in one attribute: a screen reader used to read the fifty
        // cards behind the dossier as though they were part of it, and the
        // browser kept hit-testing every one of them. The dialog itself is
        // portalled into <body>, beside this element rather than inside it, so
        // nothing of the dialog is frozen with the page.
        const background = document.getElementById('root');
        if (dialogStack.size === 0) {
            background?.setAttribute('inert', '');
            document.documentElement.classList.add(PAGE_LOCK);
        }
        const token = Symbol('modal');
        stackToken.current = token;
        dialogStack.push(token);

        const onKeyDown = (e: KeyboardEvent) => keyDownRef.current(e);
        document.addEventListener('keydown', onKeyDown, true);

        // Move focus inside, otherwise the keyboard stays
        // on the button that opened the dialog.
        const raf = requestAnimationFrame(() => {
            const target =
                panelRef.current?.querySelector<HTMLElement>(FOCUSABLE) ?? panelRef.current;
            target?.focus();
        });

        return () => {
            cancelAnimationFrame(raf);
            document.removeEventListener('keydown', onKeyDown, true);
            // Out of order is fine: a parent may unmount with its child
            // confirm still open.
            dialogStack.remove(token);
            stackToken.current = null;
            if (dialogStack.size === 0) {
                background?.removeAttribute('inert');
                document.documentElement.classList.remove(PAGE_LOCK);
            }
            // Return focus where it was taken from. After the page is live
            // again: focus lands nowhere on an inert element.
            previouslyFocused.current?.focus?.();
        };
    }, [isOpen]);

    if (!shown) return null;

    // The entry plays once, on the mount of an open dialog — a re-render keeps
    // the same class and replays nothing. No class at all under reduced motion:
    // neither the from-state nor the closing frames are ever painted there.
    const backdropMotion = reduceMotion
        ? ''
        : closing
          ? placement === 'side'
              ? 'backdrop-out-drawer'
              : 'backdrop-out'
          : 'backdrop-in';
    const panelMotion = reduceMotion
        ? ''
        : placement === 'side'
          ? closing
              ? 'drawer-out'
              : 'animate-drawer-in'
          : closing
            ? 'dialog-out'
            : 'dialog-in';

    return createPortal(
        // The backdrop is deliberately left non-interactive for the keyboard:
        // closing from the keyboard is Escape (handled above), and duplicating it
        // with a focusable backdrop as well would add a stop to the focus trap
        // that nothing could announce.
        // eslint-disable-next-line jsx-a11y/no-static-element-interactions
        <div
            // A closing dialog is closed for everything but the eye.
            inert={closing || undefined}
            aria-hidden={closing || undefined}
            data-closing={closing || undefined}
            // Lifts the kiosk's net off these two layers (index.css, m8).
            data-station-motion={stationMotion || undefined}
            // The backdrop is described here rather than by a .modal-overlay class in
            // index.css. That class was declared twice -- cleanly in index.css and
            // again in DirectorDashboard.scss with eleven !important declarations --
            // so the same dialog looked different depending on which screen
            // had opened it.
            // No backdrop-blur here. It was the single most expensive thing
            // the app drew: a full-screen blur re-composited the entire page
            // beneath it every frame, on a «Персонал та явка» carrying fifty
            // cards, on tablets — and half the layers underneath were blurring
            // their own backgrounds as well, so it was blur over blur. The
            // overlay is opaque enough to do the same job for nothing
            // («модалки лагают» — the owner, 19.08.2026).
            // The centred backdrop keeps a narrower gutter on a phone. Every
            // padding on this primitive is charged twice — once each side — and
            // it is charged to every dialog in the product, so 5 and 6 at 390px
            // spent 44 of 390 pixels on empty margin before the content began.
            // The bottom sheet keeps its own: it is a tablet shape, and the gap
            // under it is thumb reach rather than decoration.
            className={[
                placement === 'dock'
                    ? 'fixed inset-x-0 top-0 bottom-[calc(var(--panel-dock-h)+env(safe-area-inset-bottom))]'
                    : 'fixed inset-0',
                'z-[999999] flex justify-center bg-[var(--p-overlay)]',
                backdropMotion,
                closing ? 'pointer-events-none' : '',
                placement === 'bottom'
                    ? 'items-end p-4 pb-8'
                    : placement === 'dock'
                      ? 'items-end'
                      : placement === 'fullscreen'
                        ? 'items-stretch'
                        : placement === 'side'
                          ? 'items-stretch justify-end'
                          : 'items-center p-3 sm:p-5',
            ]
                .filter(Boolean)
                .join(' ')}
            onMouseDown={(e) => {
                // mousedown specifically, and on the backdrop specifically: otherwise the dialog
                // would close when the user started selecting text inside it and released the
                // button outside the panel.
                if (dismissible && !closing && e.target === e.currentTarget) onClose();
            }}
        >
            <div
                ref={panelRef}
                data-station-motion={stationMotion || undefined}
                role="dialog"
                aria-modal="true"
                aria-label={ariaLabel}
                aria-labelledby={title ? titleId : undefined}
                aria-describedby={description ? descId : undefined}
                tabIndex={-1}
                className={[
                    panelMotion,
                    'w-full outline-none',
                    placement === 'fullscreen'
                        ? 'h-dvh overflow-y-auto'
                        : placement === 'dock'
                          ? 'max-h-[80dvh] overflow-y-auto'
                          : placement === 'side'
                            ? 'flex h-dvh flex-col bg-surface shadow-3 lg:pointer-fine:max-w-[480px] lg:pointer-fine:border-l lg:pointer-fine:border-line'
                            : sizes[size],
                    chrome && placement !== 'fullscreen' && placement !== 'side'
                        ? 'max-h-[90vh] overflow-y-auto rounded-lg border border-line bg-surface shadow-3'
                        : '',
                    chrome && placement === 'fullscreen' ? 'bg-surface' : '',
                    className,
                ]
                    .filter(Boolean)
                    .join(' ')}
            >
                <HeldContent held={closing}>
                    {!chrome ? (
                        children
                    ) : (
                        <>
                            {(title || dismissible) && (
                                <div className="flex items-start justify-between gap-4 border-b border-line px-4 py-5 sm:px-6">
                                    <div className="min-w-0">
                                        {title && (
                                            <h2
                                                id={titleId}
                                                className="text-lg font-semibold tracking-tight text-ink"
                                            >
                                                {title}
                                            </h2>
                                        )}
                                        {description && (
                                            <p id={descId} className="mt-1 text-sm text-ink-muted">
                                                {description}
                                            </p>
                                        )}
                                    </div>

                                    {dismissible && (
                                        <button
                                            type="button"
                                            onClick={onClose}
                                            aria-label={closeLabel}
                                            // 44px, the touch minimum Button's
                                            // `icon` size already uses. This one
                                            // was 36 — and it is the close button
                                            // of every modal in the app, tapped on
                                            // a wall tablet with gloves on.
                                            className="-mr-1 flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink"
                                        >
                                            <X size={18} aria-hidden="true" />
                                        </button>
                                    )}
                                </div>
                            )}

                            <div className="px-4 py-5 text-ink sm:px-6">{children}</div>

                            {footer && (
                                <div className="flex flex-wrap justify-end gap-3 border-t border-line px-4 py-4 sm:px-6">
                                    {footer}
                                </div>
                            )}
                        </>
                    )}
                </HeldContent>
            </div>
        </div>,
        document.body,
    );
};
