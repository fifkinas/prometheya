import { useEffect, useState } from 'react';

import { useMotionAllowed } from '@/hooks/useMotionAllowed';

/** `--dur-3` in `index.css`: how long a digit rolls. */
export const ROLL_MS = 320;

interface Roll {
    from: string;
    to: string;
    up: boolean;
    /** Restarts the columns when the figure moves again mid-roll. */
    id: number;
}

/** Pads the shorter writing on the left: a place with no character in it. */
const NONE = '\u0000';

/** «214» the way the plant reads it: digit grouping, no decimals. */
const plain = (n: number): string => n.toLocaleString('uk-UA');

/**
 * A figure that shows it changed («Р-27i» pass i-3, sentence 4 of «Рух»).
 *
 * When the value changes while it is on screen, each digit that changed
 * rolls in its own clipped column for 320 ms — the new digit from below
 * when the figure grew, from above when it fell — and the digits and
 * separators that stayed do not move. Never on load: the first render draws
 * the value as it is, and a value that comes back unchanged from a refetch
 * moves nothing. Never counts up: the figure is the new value from the first
 * frame, only its changed digits travel. Not played at all under reduced
 * motion or on a station's screen (`useMotionAllowed`), nor in a hidden tab.
 *
 * Settled, it is the bare text, so a screen reader and a search by text read
 * the figure as they always did; while it rolls the columns are hidden from
 * the reader and the whole figure is said once, beside them.
 */
export function RollingFigure({
    value,
    format = plain,
}: {
    value: number;
    /** How the figure is written; the roll aligns the two writings at the right. */
    format?: (n: number) => string;
}) {
    const allowed = useMotionAllowed();
    const text = format(value);
    const [last, setLast] = useState({ value, text });
    const [roll, setRoll] = useState<Roll | null>(null);

    // Derived from the previous render, during render — the roll's classes
    // must be on the very first frame of the new value, never one frame late.
    if (value !== last.value || text !== last.text) {
        setLast({ value, text });
        const wanted =
            allowed && text !== last.text && !(typeof document !== 'undefined' && document.hidden);
        setRoll(
            wanted
                ? { from: last.text, to: text, up: value >= last.value, id: (roll?.id ?? 0) + 1 }
                : null,
        );
    }

    useEffect(() => {
        if (roll === null) return undefined;
        const timer = window.setTimeout(() => setRoll(null), ROLL_MS);
        return () => window.clearTimeout(timer);
    }, [roll]);

    if (roll?.to !== text) return <>{text}</>;

    const width = Math.max(roll.from.length, roll.to.length);
    const from = roll.from.padStart(width, NONE);
    const to = roll.to.padStart(width, NONE);
    const way = roll.up ? 'up' : 'down';
    // Every place is one digit, separator or sign: the writing is ASCII and
    // Ukrainian punctuation, nothing a code-unit index would split.
    const cells = Array.from({ length: width }, (_, index) => {
        const char = to.charAt(index);
        const before = from.charAt(index);
        const shown = char === NONE ? '' : char;
        if (char === before) return <span key={index}>{shown}</span>;
        return (
            <span key={index} className="figure-roll-cell" data-roll={way}>
                <span className={`roll-in-${way}`}>{shown}</span>
                {before !== NONE && <span className={`roll-out roll-${way}`}>{before}</span>}
            </span>
        );
    });

    return (
        <>
            <span className="sr-only">{text}</span>
            <span key={roll.id} aria-hidden="true" className="figure-roll">
                {cells}
            </span>
        </>
    );
}
