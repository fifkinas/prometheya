import { useEffect, useState } from 'react';

/**
 * A value as it looks once it has stopped changing.
 *
 * For things drawn FROM live input rather than by it. The registration form's
 * avatar takes its initials and its colour from the name being typed, so
 * «Петренко Іван» repainted the circle eighteen times on the way in — a new
 * letter and a new tint per keystroke, right beside the field somebody is
 * looking at (owner, 28.08.2026). The preview is worth having; watching it
 * churn is not, and the person only cares what it settles on.
 *
 * Deliberately trailing-only: the first keystroke must NOT paint. A leading
 * edge would put «П» on screen instantly and then change it, which is the
 * flicker with an extra step.
 *
 * Not a substitute for debouncing a request — `useLabelPreview` does that with
 * a generation counter, because a stale answer arriving late is a different
 * problem from a stale one on screen. This hook has no async in it at all.
 */
export function useIdleValue<T>(value: T, idleMs: number): T {
    const [settled, setSettled] = useState(value);

    useEffect(() => {
        const timer = setTimeout(() => setSettled(value), idleMs);
        return () => clearTimeout(timer);
    }, [value, idleMs]);

    return settled;
}
