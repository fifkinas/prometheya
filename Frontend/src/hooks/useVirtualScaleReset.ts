import { useLayoutEffect, type RefObject } from 'react';

/**
 * Anything smaller is sub-pixel noise from a fractional layout, not a reflow.
 * Browser zoom leaves widths fractional, so an exact comparison would fire
 * forever on a page that is standing still.
 */
const EPSILON_PX = 0.5;

/**
 * Throws away a virtualizer's measured row heights when the layout changes scale.
 *
 * NOT WIRED UP TODAY — nothing imports this, for the same reason as
 * useWindowListOffset: both rosters dropped window virtualization and went back
 * to a plain grid. Kept with its tests against the day the lists are long
 * enough to need virtualizing again.
 *
 * A virtualizer remembers how tall every row turned out to be, in
 * `itemSizeCache`. Verified in
 * `@tanstack/virtual-core/dist/esm/index.js`: that cache is cleared in exactly
 * three places — `measure()` (line 1113), `enabled: false` (line 586) and a
 * change of lane count (line 601). **A change of layout clears nothing.** Make
 * the window narrower and the cards start wrapping their text: the rows on
 * screen re-measure themselves, and every row below the fold keeps the height
 * it had before, forever. `getTotalSize()` then adds up numbers from two
 * different layouts and the list ends somewhere its rows do not.
 *
 * Width is the signal, because everything here is laid out in CSS pixels: the
 * list's own width changes under browser zoom, on a window resize, when the
 * sidebar folds away and when the card grid drops a column. One rule covers
 * all four.
 *
 * Do NOT replace this with a `getItemKey` that folds the column count into the
 * key. That was the previous attempt: it keeps the old layout's heights alive
 * on purpose, hoping the user zooms back — which is precisely the stale data
 * this hook exists to drop.
 *
 * @param ref        the list container, the same element the rows are placed in
 * @param virtualizer anything with `measure()`; kept structural so the test can
 *                    pass a spy and so this never depends on the adapter
 * @param onRescale  given the width ratio, so the caller can carry its size
 *                   estimate across the change — the estimate is used for every
 *                   row nobody has looked at yet, and after `measure()` that is
 *                   all of them. Under zoom the ratio is exact; on a resize it
 *                   is an approximation that settles once a row is measured.
 * @param enabled    false while the list is not mounted (the empty state renders
 *                   different markup, so there is nothing to observe)
 */
export function useVirtualScaleReset(
    ref: RefObject<HTMLElement | null>,
    virtualizer: { measure: () => void },
    onRescale: ((ratio: number) => void) | undefined,
    enabled: boolean,
): void {
    useLayoutEffect(() => {
        const el = ref.current;
        if (!enabled || !el) return;

        let lastWidth = el.getBoundingClientRect().width;

        const check = () => {
            const width = el.getBoundingClientRect().width;
            const previous = lastWidth;
            if (Math.abs(width - previous) < EPSILON_PX) return;
            lastWidth = width;

            // Growing out of nothing is the list appearing, not a reflow: there
            // is no cache worth dropping yet, and a ratio against zero is not a
            // number. Without this the first paint would rescale the estimate
            // to infinity.
            if (previous <= 0) return;

            onRescale?.(width / previous);
            virtualizer.measure();
        };

        // The container, not the body: its width is what decides how tall a row
        // comes out. Its HEIGHT changes constantly as rows are measured, which
        // wakes this observer too — the width guard above is what stops that
        // from becoming an endless measure/render loop.
        const observer = new ResizeObserver(check);
        observer.observe(el);

        return () => observer.disconnect();
    }, [ref, virtualizer, onRescale, enabled]);
}
