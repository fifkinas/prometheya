import { useSyncExternalStore } from 'react';

const REDUCE = '(prefers-reduced-motion: reduce)';

function subscribe(onChange: () => void): () => void {
    if (typeof window.matchMedia !== 'function') return () => undefined;
    const query = window.matchMedia(REDUCE);
    query.addEventListener('change', onChange);
    return () => query.removeEventListener('change', onChange);
}

const readReduce = (): boolean =>
    typeof window.matchMedia === 'function' && window.matchMedia(REDUCE).matches;

/**
 * The device asks for less motion («Р-27i», P-126).
 *
 * Every entry and every travelling mark of the panel reads this and, when it
 * is true, leaves its motion class off altogether. The global rule in
 * `index.css` that collapses durations to 0.01 ms is not enough on its own: a
 * collapsed animation still paints its first keyframe — one frame of the
 * screen 16 px aside at opacity 0.35 — and a collapsed transition holds a
 * mark one frame in its old place. Not played is the only correct «less».
 *
 * Live: turning the setting on mid-session takes effect at the next switch.
 */
export function usePrefersReducedMotion(): boolean {
    return useSyncExternalStore(subscribe, readReduce, () => false);
}
