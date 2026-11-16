import { useEffect, useState } from 'react';

import { useMotionAllowed } from './useMotionAllowed';

/**
 * How long a new row keeps `row-enter`: the 600 ms `row-flash` it carries,
 * and a frame over. Then the class goes, so a later change of the same row
 * can flash it again through `data-flash`.
 */
export const ROW_ENTER_CLEAR_MS = 700;

const NONE: ReadonlySet<never> = new Set();

/** The list is not read yet (`keys === null`): nothing on it is new. */
const NOT_READ = '\u0000not-read';

interface Seen<K> {
    signature: string;
    known: ReadonlySet<K>;
    entering: ReadonlySet<K>;
}

/**
 * The rows of a live list that arrived while it was on screen («Р-27i» pass
 * i-3): each gets `row-enter` — 8 px from above at 0.35, 200 ms, with the
 * existing `row-flash` — on its very first frame.
 *
 * Never on load: the keys of the first render are known, not new, and so are
 * the keys of the first read after `null` (pass `null` while the list is
 * still being read). A refetch that brings the same keys moves nothing; a
 * reorder brings nothing new. A row that leaves and comes back is new again.
 * Nothing enters under reduced motion or on a station's screen
 * (`useMotionAllowed`).
 *
 * The comparison is made during render, from the keys of the previous one —
 * set from an effect, the class would arrive a frame after the row, and the
 * row would blink in place before it entered.
 */
export function useEnteringRows<K extends string | number>(
    keys: readonly K[] | null,
): ReadonlySet<K> {
    const allowed = useMotionAllowed();
    const signature = keys === null ? NOT_READ : keys.join('\u0001');
    const [seen, setSeen] = useState<Seen<K>>(() => ({
        signature,
        known: new Set(keys ?? []),
        entering: NONE,
    }));

    if (signature !== seen.signature) {
        const entering =
            allowed && keys !== null && seen.signature !== NOT_READ
                ? new Set(keys.filter((key) => !seen.known.has(key)))
                : NONE;
        setSeen({
            signature,
            known: new Set(keys ?? []),
            entering: entering.size > 0 ? entering : NONE,
        });
    }

    useEffect(() => {
        if (seen.entering.size === 0) return undefined;
        const timer = window.setTimeout(
            () => setSeen((current) => ({ ...current, entering: NONE })),
            ROW_ENTER_CLEAR_MS,
        );
        return () => window.clearTimeout(timer);
    }, [seen.entering]);

    return seen.entering;
}
