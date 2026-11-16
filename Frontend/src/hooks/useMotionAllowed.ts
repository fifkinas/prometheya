import { useSyncExternalStore } from 'react';

import { KIOSK_CLASS } from '@/features/stations/kioskViewport';

import { usePrefersReducedMotion } from './usePrefersReducedMotion';

function subscribeKiosk(onChange: () => void): () => void {
    if (typeof MutationObserver === 'undefined') return () => undefined;
    const observer = new MutationObserver(onChange);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    return () => observer.disconnect();
}

/** The page is a station's screen: `html.kiosk`, set by `applyKioskViewport`. */
export const isKioskDocument = (): boolean =>
    typeof document !== 'undefined' && document.documentElement.classList.contains(KIOSK_CLASS);

/** Live: the class arrives in the station's first effect and leaves with its teardown. */
export function useIsKiosk(): boolean {
    return useSyncExternalStore(subscribeKiosk, isKioskDocument, () => false);
}

/**
 * Whether the motion of «Рух» plays here at all («Р-27i», P-126 m8).
 *
 * False under reduced motion (`usePrefersReducedMotion` — an entry is not
 * played) and on a station's screen: a weak tablet, read at arm's length mid-
 * work, keeps the press, the scan flash, the batch fill and the figure's tick
 * and nothing else — no layer motion, no roll, no row entry, no chip fade.
 * Every entry, exit and travel that the panel's passes added reads this and
 * leaves its class off when it is false; the press and the station's own
 * three do not read it.
 */
export function useMotionAllowed(): boolean {
    const reduced = usePrefersReducedMotion();
    const kiosk = useIsKiosk();
    return !reduced && !kiosk;
}

/** The same answer outside React (`applyTheme`). */
export function motionAllowedNow(): boolean {
    const reduced =
        typeof window !== 'undefined' &&
        typeof window.matchMedia === 'function' &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    return !reduced && !isKioskDocument();
}
