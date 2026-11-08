import { useLayoutEffect, useState, type RefObject } from 'react';

/** The `lg:` breakpoint: below it the screen stacks and scrolls like a page. */
export const FIT_FROM_WIDTH = 1024;

/**
 * The height that takes a box from where it starts down to the bottom of
 * the window, less `bottom` — what «Огляд» and «Хто де сидить» are sized by,
 * so the screen never grows a scroll. Null below `FIT_FROM_WIDTH` (a phone
 * stacks the cards and scrolls) and before the first measure.
 *
 * The top is measured from the document, not the viewport, so a page that
 * was scrolled when the tab opened still gets the right answer.
 */
export function useFitHeight(
    ref: RefObject<HTMLElement | null>,
    bottom: number,
    min: number,
): number | null {
    const [height, setHeight] = useState<number | null>(null);
    useLayoutEffect(() => {
        const measure = () => {
            const el = ref.current;
            if (!el || window.innerWidth < FIT_FROM_WIDTH) {
                setHeight(null);
                return;
            }
            const top = el.getBoundingClientRect().top + window.scrollY;
            setHeight(Math.max(min, Math.floor(window.innerHeight - top - bottom)));
        };
        measure();
        window.addEventListener('resize', measure);
        // Whatever sits above the box (a strip of fresh changes, a banner)
        // may arrive after the first paint and push it down.
        const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
        if (ref.current?.parentElement) observer?.observe(ref.current.parentElement);
        observer?.observe(document.body);
        return () => {
            window.removeEventListener('resize', measure);
            observer?.disconnect();
        };
    }, [ref, bottom, min]);
    return height;
}
