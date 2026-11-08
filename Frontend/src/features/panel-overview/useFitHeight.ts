import { useLayoutEffect, useState, type RefObject } from 'react';

/** The `lg:` breakpoint: below it the screen stacks and scrolls like a page. */
export const FIT_FROM_WIDTH = 1024;

const px = (value: string): number => Number.parseFloat(value) || 0;

/**
 * How much of the page stands below `el`: at every level up to the body, the
 * siblings drawn under it (a version line, a footer) and the parent's bottom
 * padding and border. Siblings beside it — a side bar, a column — are not
 * below it and do not count. Read from the layout, so whatever the shell puts
 * under a section is accounted for without this file knowing about it.
 */
export function tailBelow(el: HTMLElement): number {
    let tail = 0;
    let node: HTMLElement = el;
    while (node.parentElement && node !== document.body) {
        const parent = node.parentElement;
        const box = node.getBoundingClientRect();
        let last = box.bottom;
        for (let s = node.nextElementSibling; s; s = s.nextElementSibling) {
            const style = getComputedStyle(s);
            if (
                style.display === 'none' ||
                style.position === 'fixed' ||
                style.position === 'absolute'
            ) {
                continue;
            }
            const r = s.getBoundingClientRect();
            if (r.height === 0 || r.top < box.bottom - 1) continue;
            last = Math.max(last, r.bottom + px(style.marginBottom));
        }
        const ps = getComputedStyle(parent);
        tail += last - box.bottom + px(ps.paddingBottom) + px(ps.borderBottomWidth);
        node = parent;
    }
    return tail;
}

/** The box's siblings and parents at every level up to the body. */
function aroundBox(el: HTMLElement | null): Element[] {
    const around: Element[] = [document.body];
    for (let node = el; node?.parentElement && node !== document.body; node = node.parentElement) {
        around.push(node.parentElement);
        for (const sibling of node.parentElement.children) {
            if (sibling !== node) around.push(sibling);
        }
    }
    return around;
}

/**
 * The height that takes a box from where it starts down to the bottom of the
 * window, less whatever the page draws under it — what «Огляд» and
 * «Хто де сидить» are sized by, so the screen never grows a scroll. Null below
 * `FIT_FROM_WIDTH` (a phone stacks the cards and scrolls) and before the
 * first measure; never below `min`, where the page scrolls rather than
 * squeezing a card into a sliver.
 */
export function useFitHeight(
    ref: RefObject<HTMLElement | null>,
    min: number,
    /** Flips when the box mounts after a loading state, so it is measured then. */
    mounted = true,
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
            setHeight(Math.max(min, Math.floor(window.innerHeight - top - tailBelow(el))));
        };
        // Re-measured at most once a frame, whatever asks for it.
        let frame = 0;
        const schedule = () => {
            if (frame === 0) {
                frame = requestAnimationFrame(() => {
                    frame = 0;
                    measure();
                });
            }
        };
        measure();
        window.addEventListener('resize', schedule);
        // An entering panel that slides into place moves the box without a
        // resize or a mutation: its end is the moment to measure again.
        document.addEventListener('animationend', schedule, true);
        document.addEventListener('transitionend', schedule, true);
        // Whatever sits above or below the box (a strip of fresh changes, a
        // version line, the shell's padding while it settles) may change after
        // the first paint and move it. The shell's scroll box keeps its own
        // size when its content moves, so a resize alone is not heard: every
        // level's siblings and parents are watched for size, and the page for
        // an element coming or going or changing its class or style.
        const observer =
            typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(schedule);
        for (const node of aroundBox(ref.current)) observer?.observe(node);
        const changes =
            typeof MutationObserver === 'undefined' ? null : new MutationObserver(schedule);
        changes?.observe(document.body, {
            subtree: true,
            childList: true,
            attributes: true,
            attributeFilter: ['class', 'style'],
        });
        return () => {
            window.removeEventListener('resize', schedule);
            document.removeEventListener('animationend', schedule, true);
            document.removeEventListener('transitionend', schedule, true);
            observer?.disconnect();
            changes?.disconnect();
            cancelAnimationFrame(frame);
        };
    }, [ref, min, mounted]);
    return height;
}

/** A box's own size, followed as it changes — what the plan is framed to. */
export function useBoxSize(
    ref: RefObject<HTMLElement | null>,
    mounted = true,
): { width: number; height: number } {
    const [size, setSize] = useState({ width: 0, height: 0 });
    useLayoutEffect(() => {
        const el = ref.current;
        if (!el) return;
        const read = () =>
            setSize((old) =>
                old.width === el.clientWidth && old.height === el.clientHeight
                    ? old
                    : { width: el.clientWidth, height: el.clientHeight },
            );
        read();
        if (typeof ResizeObserver === 'undefined') return;
        const observer = new ResizeObserver(read);
        observer.observe(el);
        return () => observer.disconnect();
    }, [ref, mounted]);
    return size;
}

/**
 * How many of a list's rows stand whole inside it. A side list that cannot
 * hold all its rows shows the ones that fit and leaves the rest to its link
 * («Журнал»), instead of cutting a row in half. Read from the layout whenever
 * the list or its rows change size; `key` names a change of the rows.
 */
export function useRowsThatFit(ref: RefObject<HTMLElement | null>, key: string): number | null {
    const [fit, setFit] = useState<{ key: string; rows: number } | null>(null);
    useLayoutEffect(() => {
        const list = ref.current;
        if (!list || typeof ResizeObserver === 'undefined') return;
        const read = () => {
            const bottom = list.getBoundingClientRect().bottom + 0.5;
            let rows = 0;
            for (const row of list.children) {
                if (row.getBoundingClientRect().bottom > bottom) break;
                rows += 1;
            }
            setFit((old) => (old?.key === key && old.rows === rows ? old : { key, rows }));
        };
        const observer = new ResizeObserver(read);
        observer.observe(list);
        for (const row of list.children) observer.observe(row);
        return () => observer.disconnect();
    }, [ref, key]);
    return fit?.key === key ? fit.rows : null;
}
