/**
 * Kiosk viewport handling for the wall tablet.
 *
 * The kiosk used to pin `maximum-scale=1.0, user-scalable=no`, and Lighthouse
 * held /tablet at 89 on accessibility because of it. The reasoning was real —
 * the tablet is shared, and one worker's accidental pinch left it zoomed for the
 * next — but the trade was the wrong way round. WCAG 1.4.4 exists for the people
 * most likely to be standing at that tablet: it is mounted on a wall, at a fixed
 * distance, and someone who needs larger text has no other way to get it.
 *
 * Locking a shared device between users is a *device* responsibility, and the
 * platforms already do it properly: an Android kiosk launcher, iPadOS Guided
 * Access, or Chrome started with `--kiosk`. Each of those resets state between
 * sessions and cannot be defeated by the page. Spending an accessibility
 * requirement to buy a weaker version of something the OS already provides is a
 * bad deal, so the page no longer tries.
 *
 * What is left here is the honest remainder: zoom is allowed, and the kiosk asks
 * the browser to return to 1x when it resets for the next worker.
 */

/** What the kiosk sets: full-width, no scale limits. */
export const KIOSK_VIEWPORT = 'width=device-width, initial-scale=1.0, viewport-fit=cover';

function viewportMeta(): HTMLMetaElement | null {
    return document.querySelector<HTMLMetaElement>('meta[name="viewport"]');
}

/**
 * Best-effort return to 1x, for the kiosk reset between workers.
 *
 * There is no API for "reset the zoom", so this does the only thing that works:
 * briefly declare `maximum-scale=1`, which makes the browser clamp the current
 * scale, then take it straight back off.
 *
 * Two independent restores, both idempotent — a double rAF for the normal case
 * and a timer for when the tab is backgrounded and frames are not being served.
 * That matters: the failure this must never produce is a tablet left permanently
 * clamped, which is the very accessibility problem being removed. If neither
 * restore ran, the page would still be reloaded by the next kiosk cycle, and
 * `index.html` carries no clamp.
 *
 * If a browser ignores the clamp, nothing happens and the tablet stays at
 * whatever zoom the worker chose — the accessible default. The enhancement is
 * allowed to fail; the accessible behaviour is not conditional on it.
 */
export function requestZoomReset(): void {
    const meta = viewportMeta();
    if (!meta) return;

    const original = meta.getAttribute('content') ?? KIOSK_VIEWPORT;
    // Already clamped by someone else — leave it alone rather than fight over it
    // and risk restoring a value we did not set.
    if (original.includes('maximum-scale')) return;

    meta.setAttribute('content', `${original}, maximum-scale=1`);

    let restored = false;
    const restore = () => {
        if (restored) return;
        restored = true;
        meta.setAttribute('content', original);
    };

    if (typeof requestAnimationFrame === 'function') {
        requestAnimationFrame(() => requestAnimationFrame(restore));
    }
    setTimeout(restore, 300);
}

/**
 * Applies the kiosk's viewport and PWA meta tags; returns the teardown.
 *
 * The teardown restores exactly what `index.html` had rather than our own idea
 * of a default: leaving the kiosk must not carry kiosk viewport rules onto the
 * phone cabinet or the director's screen.
 */
export function applyKioskViewport(): () => void {
    const meta = viewportMeta();
    const previous = meta?.getAttribute('content') ?? null;
    meta?.setAttribute('content', KIOSK_VIEWPORT);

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
        appleCapable.remove();
        appleStatus.remove();
    };
}
