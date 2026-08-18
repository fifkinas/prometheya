import { useLayoutEffect, useState, type RefObject } from 'react';

/**
 * Anything smaller is sub-pixel noise from a fractional layout, not a move.
 * The guard below turns it into "no change", which is what keeps this hook
 * from re-rendering forever — see the ResizeObserver note.
 */
const EPSILON_PX = 0.5;

/**
 * Where a window-virtualized list begins in the document.
 *
 * NOT WIRED UP TODAY — nothing imports this. Both rosters that used to call it
 * (control panel and mobile admin) went back to a plain grid, because at fifty
 * workers window virtualization cost more than it saved and its range collapse
 * was showing twelve cards above an empty band. The hook itself was never the
 * bug; it is kept, with its tests, for the day the factory grows past roughly
 * three hundred people and the lists need it again. See RosterPanel.
 *
 * `useWindowVirtualizer` positions every row absolutely inside a container and
 * learns where that container starts from one number, `scrollMargin`. If the
 * number disagrees with reality, EVERY row is displaced by exactly the
 * difference — the list looks empty and the cards sit far above or below.
 *
 * Two things this gets right that the hand-rolled copies did not:
 *
 * 1. **getBoundingClientRect + scrollY, never `offsetTop`.** `offsetTop` is
 *    measured from `offsetParent` — the nearest ancestor with a `position` —
 *    not from the document. Today nothing above these lists is positioned, so
 *    the two happen to agree; adding `relative` to a Card or a layout wrapper
 *    would silently break the roster, and the file at fault would look
 *    innocent. It also rounds to an integer, while layout positions are
 *    fractional under browser zoom.
 *
 * 2. **A ResizeObserver, not a lone `resize` listener.** The panels above the
 *    roster change height when text rewraps, when a dashboard push arrives and
 *    when the column count flips — the counters, the day card, the phases
 *    chart, the «Статуси бригадирів» board, the export panel. None of that
 *    fires `resize`. Browser zoom does, but the handler measures synchronously,
 *    before the re-layout it triggered has settled. The observer is
 *    level-triggered: it reports the value after the layout came to rest,
 *    whatever moved it.
 *
 * @param ref     the element whose document offset is wanted
 * @param enabled false while the list is not mounted (empty/loading states
 *                render different markup, so there is nothing to measure)
 */
export function useWindowListOffset(ref: RefObject<HTMLElement | null>, enabled: boolean): number {
    const [offset, setOffset] = useState(0);

    useLayoutEffect(() => {
        const el = ref.current;
        if (!enabled || !el) return;

        const measure = () => {
            const next = el.getBoundingClientRect().top + window.scrollY;
            // NOT an optimization. The list's own container grows as rows are
            // measured, which changes the height of <body>, which wakes this
            // observer. Without the equality guard that is an endless render
            // loop; with it, a settled layout reports itself once.
            setOffset((prev) => (Math.abs(prev - next) < EPSILON_PX ? prev : next));
        };

        measure();
        // <body>, not the element: what matters is everything ABOVE the list,
        // and body's height moves whenever any of it reflows.
        const observer = new ResizeObserver(measure);
        observer.observe(document.body);
        // Belt and braces for a rotation, which resizes the viewport without
        // necessarily changing the document's own box.
        window.addEventListener('resize', measure);

        return () => {
            observer.disconnect();
            window.removeEventListener('resize', measure);
        };
    }, [ref, enabled]);

    return offset;
}
