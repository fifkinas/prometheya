import { useLayoutEffect, useState, type RefObject } from 'react';

import { usePrefersReducedMotion } from '@/hooks/usePrefersReducedMotion';

/** The box a mark covers, in its container's own coordinates. */
export interface MarkBox {
    left: number;
    top: number;
    width: number;
    height: number;
}

const sameBox = (a: MarkBox, b: MarkBox) =>
    a.left === b.left && a.top === b.top && a.width === b.width && a.height === b.height;

/**
 * One mark that travels between the entries of a list («Р-27i», m3): the
 * rail's highlight in `PanelNav`, the pill in `PanelDock`. The recipe of the
 * segmented `Tabs` thumb — the selected entry's box is MEASURED and the mark,
 * one absolutely placed element, is moved there by `transform`.
 *
 * `selector` finds the selected entry inside `container` (null: nothing is
 * selected, and there is no mark). `key` names what is selected; the mark
 * travels only once it has changed since the mount, so its first placement —
 * the page opening — never slides in from the corner. Under reduced motion it
 * never travels: it stands in its new place on the first frame.
 *
 * Re-measured when the selection changes and whenever the container or an
 * entry resizes — the sidebar becoming the rail on a resize, a badge widening
 * an entry — which React alone does not see.
 */
export function useTravellingMark(
    container: RefObject<HTMLElement | null>,
    selector: string | null,
    key: string,
): { box: MarkBox | null; travels: boolean } {
    const reduced = usePrefersReducedMotion();
    const [box, setBox] = useState<MarkBox | null>(null);
    const [mountedKey] = useState(key);
    const [switched, setSwitched] = useState(false);
    if (!switched && key !== mountedKey) setSwitched(true);

    useLayoutEffect(() => {
        const root = container.current;
        if (!root) return;
        const measure = () => {
            const el = selector ? root.querySelector<HTMLElement>(selector) : null;
            if (!el) {
                setBox((prev) => (prev === null ? prev : null));
                return;
            }
            const next = {
                left: el.offsetLeft,
                top: el.offsetTop,
                width: el.offsetWidth,
                height: el.offsetHeight,
            };
            setBox((prev) => (prev && sameBox(prev, next) ? prev : next));
        };
        measure();
        const ro = new ResizeObserver(measure);
        ro.observe(root);
        for (const child of root.children) ro.observe(child);
        return () => ro.disconnect();
    }, [container, selector, key]);

    return { box, travels: switched && !reduced };
}
