import { useCallback, useEffect, useRef, useState } from 'react';
import type { RefObject } from 'react';

/** How long the page may be without the focus before the screen says so («СК-26»). */
export const DEAF_AFTER_MS = 2_000;
/** The check that catches a focus lost without a `blur` — a page that never had it. */
export const LISTEN_CHECK_MS = 2_000;

export const NOT_LISTENING = 'Екран не слухає сканер - торкніться екрана';

/**
 * Whether the station page can hear the scanner, and the tap that gives it
 * back the ear («СК-26», 30.10.2026).
 *
 * A wedge scanner types into whatever window holds the keyboard focus. The
 * scanner hook listens on the document (`useWedgeScanner.ts`), so a page
 * without the focus hears nothing — and says nothing: 30.10.2026 the soldering
 * table's laptop came back from a reboot with the browser open and unfocused,
 * polled and beat for 50 minutes while no key reached it, and neither the
 * server nor the person at the table could tell. A document that has been
 * without the focus for `DEAF_AFTER_MS` is that case, and the screen then
 * says so in a line at the top.
 *
 * Inside the kiosk unit's Chromium and the tablet's Fully Kiosk the document
 * always holds the focus, so the line never shows there — no device detection
 * is needed for it.
 *
 * `focus`, `blur` and `visibilitychange` move the answer as they happen; the
 * `LISTEN_CHECK_MS` check is the floor under them, for a page that never had
 * the focus at all and so never lost it with an event. While the line shows,
 * any press on the page asks the window for the focus back and focuses the
 * station root (`tabIndex=-1`): a press that lands on a field moves the focus
 * on to it by the browser's own default a moment later, so nothing is taken
 * from a field. `window.focus()` is asked once on load as well, and the root takes the
 * focus then when nothing else holds it.
 */
export function useScreenListens(root: RefObject<HTMLElement | null>): { listening: boolean } {
    const [listening, setListening] = useState(true);
    /** When the page was first seen without the focus; null while it holds it. */
    const lostAt = useRef<number | null>(null);

    const check = useCallback(() => {
        if (document.hasFocus()) {
            lostAt.current = null;
            setListening(true);
            return;
        }
        const now = Date.now();
        if (lostAt.current === null) lostAt.current = now;
        if (now - lostAt.current >= DEAF_AFTER_MS) setListening(false);
    }, []);

    useEffect(() => {
        window.focus();
        // A page that loads with nothing focused takes the focus onto its own
        // root, so the first scan has somewhere to land even before a tap.
        if (document.activeElement === null || document.activeElement === document.body) {
            root.current?.focus({ preventScroll: true });
        }
        // The clock starts now; the state is only ever set from the events
        // and the check below, never in this effect's own body.
        if (!document.hasFocus()) lostAt.current = Date.now();
        let pending: ReturnType<typeof setTimeout> | undefined;
        // A blur is looked at again once the grace is over: a focus that
        // only passed through a dialog for a moment never draws the line.
        const later = () => {
            check();
            clearTimeout(pending);
            pending = setTimeout(check, DEAF_AFTER_MS);
        };
        const interval = setInterval(check, LISTEN_CHECK_MS);
        window.addEventListener('focus', check);
        window.addEventListener('blur', later);
        document.addEventListener('visibilitychange', later);
        return () => {
            clearInterval(interval);
            clearTimeout(pending);
            window.removeEventListener('focus', check);
            window.removeEventListener('blur', later);
            document.removeEventListener('visibilitychange', later);
        };
    }, [check, root]);

    useEffect(() => {
        if (listening) return undefined;
        const regain = () => {
            window.focus();
            root.current?.focus({ preventScroll: true });
            check();
        };
        // Capture, so a press that a child stops from bubbling still counts.
        document.addEventListener('pointerdown', regain, true);
        document.addEventListener('touchstart', regain, { capture: true, passive: true });
        document.addEventListener('click', regain, true);
        return () => {
            document.removeEventListener('pointerdown', regain, true);
            document.removeEventListener('touchstart', regain, { capture: true });
            document.removeEventListener('click', regain, true);
        };
    }, [listening, root, check]);

    return { listening };
}
