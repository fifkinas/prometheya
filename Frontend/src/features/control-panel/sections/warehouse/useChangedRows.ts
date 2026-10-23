import { useEffect, useRef, useState } from 'react';

/* The row flash is 600 ms (index.css, `[data-flash]`); the attribute is
   cleared just after, so the next change can set it again. */
const FLASH_CLEAR_MS = 700;

/**
 * The ids whose stamp moved since the last data — the rows to flash once.
 *
 * `stamps` is id → whatever describes the row's numbers; pass a memoised map
 * so a re-render with the same data compares nothing.
 *
 * Compared on the data, not on «this screen just sent a write»: a receipt the
 * storekeeper records at the shelf arrives here through the socket and lights
 * its row on the director's table too, and a write the server refused moves
 * no number and flashes nothing. The first data flashes nothing — that is the
 * screen opening, not a change. Under `prefers-reduced-motion` the global rule
 * in index.css shortens the animation to nothing.
 */
export function useChangedRows(stamps: ReadonlyMap<number, string>): ReadonlySet<number> {
    const previous = useRef<ReadonlyMap<number, string> | null>(null);
    const [changed, setChanged] = useState<ReadonlySet<number>>(() => new Set());

    useEffect(() => {
        const before = previous.current;
        previous.current = stamps;
        if (before === null) return;
        const moved = new Set<number>();
        for (const [id, stamp] of stamps) {
            const was = before.get(id);
            if (was !== undefined && was !== stamp) moved.add(id);
        }
        if (moved.size === 0) return;
        const raf = requestAnimationFrame(() => setChanged(moved));
        const timer = setTimeout(
            () => setChanged((current) => (current.size === 0 ? current : new Set())),
            FLASH_CLEAR_MS,
        );
        return () => {
            cancelAnimationFrame(raf);
            clearTimeout(timer);
        };
    }, [stamps]);

    return changed;
}
