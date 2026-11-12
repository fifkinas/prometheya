/**
 * Kiosk viewport handling for the one fixed screen: the table's own tablet or
 * monitor (`/station*`) — and only that. The wall tablet (`/tablet`) used it
 * too until it was retired («СК-9b», 11.11.2026).
 *
 * The page locks zoom, on purpose and in three layers («СК-17», the owner,
 * 29.10.2026: one screen, scaled to the screen, impossible to scroll or
 * pinch). The page used to leave zoom open, citing WCAG 1.4.4; that argument
 * belongs to a page a person reads on their own device at their own distance.
 * A kiosk is a fixed physical screen at a fixed distance whose content is
 * already sized to it: every figure scales with the screen through the
 * `--text-st-*` clamps in `index.css`, the serial is drawn at up to 112 px,
 * and nothing on it can be made larger by a pinch without pushing the action
 * buttons off the glass. What a pinch did in practice was leave the shared
 * screen half-zoomed for the next worker, with «Брак» out of reach.
 *
 * The three layers, each covering what the others cannot:
 *  1. the viewport meta here — `maximum-scale=1, user-scalable=no`;
 *  2. `touch-action: none` on the page (`html.kiosk` in `index.css`), with
 *     `pan-y` back on every inner scroll box;
 *  3. `overscroll-behavior: none`, so a drag at an edge neither bounces nor
 *     pulls-to-refresh.
 *
 * Everything else — the phone at `/`, the worker's `/w`, the office — keeps
 * zoom exactly as `index.html` declares it: the teardown restores that tag and
 * removes the class, so nothing of the kiosk follows a navigation away.
 */

/** What the kiosk sets: full width, the notch area, and no zoom. */
export const KIOSK_VIEWPORT =
    'width=device-width, initial-scale=1.0, maximum-scale=1, user-scalable=no, viewport-fit=cover';

/** The class `index.css` keys the kiosk's overflow and touch rules on. */
export const KIOSK_CLASS = 'kiosk';

function viewportMeta(): HTMLMetaElement | null {
    return document.querySelector<HTMLMetaElement>('meta[name="viewport"]');
}

/**
 * Applies the kiosk's viewport, its `html.kiosk` class and the PWA meta tags;
 * returns the teardown.
 *
 * The teardown restores exactly what `index.html` had rather than our own idea
 * of a default: leaving the kiosk must not carry kiosk viewport rules onto the
 * phone cabinet or the director's screen.
 */
export function applyKioskViewport(): () => void {
    const meta = viewportMeta();
    const previous = meta?.getAttribute('content') ?? null;
    meta?.setAttribute('content', KIOSK_VIEWPORT);

    const root = document.documentElement;
    const hadClass = root.classList.contains(KIOSK_CLASS);
    root.classList.add(KIOSK_CLASS);

    const appleCapable = document.createElement('meta');
    appleCapable.name = 'apple-mobile-web-app-capable';
    appleCapable.content = 'yes';
    document.head.appendChild(appleCapable);

    const appleStatus = document.createElement('meta');
    appleStatus.name = 'apple-mobile-web-app-status-bar-style';
    appleStatus.content = 'black-translucent';
    document.head.appendChild(appleStatus);

    return () => {
        if (meta && previous !== null) meta.setAttribute('content', previous);
        if (!hadClass) root.classList.remove(KIOSK_CLASS);
        appleCapable.remove();
        appleStatus.remove();
    };
}
