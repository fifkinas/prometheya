import { useCallback, useState, useSyncExternalStore } from 'react';

import type { StationView } from '@/api/production.api';

/**
 * «Р-27w-1» (P-217 W1, W4): where the assembly desk is drawn, and the one
 * measure its lists count rows by.
 */

const LANDSCAPE = '(orientation: landscape)';

function landscapeNow(): boolean {
    return (
        typeof window !== 'undefined' &&
        typeof window.matchMedia === 'function' &&
        window.matchMedia(LANDSCAPE).matches
    );
}

/** The screen lies on its long side: the desk's two columns fit. */
export function useLandscape(): boolean {
    return useSyncExternalStore(
        (onChange) => {
            if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
                return () => undefined;
            }
            const list = window.matchMedia(LANDSCAPE);
            list.addEventListener('change', onChange);
            return () => list.removeEventListener('change', onChange);
        },
        landscapeNow,
        () => false,
    );
}

/**
 * «Р-27z-8»: the owner, 21.12.2026 - roll the assembly stage back to the old
 * design, fully, as it was. The desk is OFF: an assembly table draws today's
 * frame like every other table. The desk's code stays; this flag is the
 * whole way back, and `deskLayout.test.ts` pins the shipped value.
 */
export const ASSEMBLY_DESK_ON = false;

/**
 * W1: the desk is an ASSEMBLY table's frame while somebody HOLDS it, on a
 * screen lying on its side, at every size. A free table, a table switched
 * off, a portrait screen and every other kind keep today's frame - one table
 * never has two faces on two screens of the same shape. `on` is
 * `ASSEMBLY_DESK_ON` at the call site.
 */
export function deskApplies(view: StationView, landscape: boolean, on: boolean): boolean {
    return (
        on &&
        landscape &&
        view.effective_kind === 'assembly' &&
        view.binding !== null &&
        view.workplace.is_active
    );
}

/** A length that grows with the short side, never under `floor`, never over `ceiling`. */
export function vminPx(share: number, floor: number, ceiling: number): number {
    const side =
        typeof window === 'undefined' ? 601 : Math.min(window.innerWidth, window.innerHeight);
    return Math.round(Math.min(ceiling, Math.max(floor, (side * share) / 100)));
}

/**
 * The height a list box has for its rows, from its own box as laid out
 * (W4: «lists count their rows from the measured height»). Null until the
 * first measure, and where nothing measures (jsdom): the caller then shows
 * what it has, as if all of it fits.
 */
export function useBoxHeight(): [(element: HTMLElement | null) => void, number | null] {
    const [height, setHeight] = useState<number | null>(null);
    const ref = useCallback((element: HTMLElement | null) => {
        if (!element || typeof ResizeObserver === 'undefined') return;
        const read = () => {
            const box = element.getBoundingClientRect().height;
            setHeight(box > 0 ? Math.floor(box) : null);
        };
        read();
        const watch = new ResizeObserver(read);
        watch.observe(element);
        // React 19: a callback ref's return is its cleanup.
        return () => watch.disconnect();
    }, []);
    return [ref, height];
}

/** How many rows of `row` px, `gap` px apart, a box of `height` px holds; null = all. */
export function rowsThatFit(height: number | null, row: number, gap: number): number | null {
    if (height === null) return null;
    return Math.max(1, Math.floor((height + gap) / (row + gap)));
}
