import { useEffect, useRef, useState } from 'react';

/**
 * A waiting flag that neither blinks nor flickers («Р-27i», m2).
 *
 * True only once `active` has held for `delayMs` — a wait shorter than that
 * shows nothing, because a skeleton that flashes for 90 ms is a blink, not a
 * state. Once true it stays true for at least `minShowMs`, even if the wait
 * ends a moment later: a skeleton that appears and is replaced within one
 * glance reads as a glitch. The panel's skeleton uses `(180, 320)`.
 */
export function useDelayedFlag(active: boolean, delayMs = 180, minShowMs = 320): boolean {
    const [shown, setShown] = useState(false);
    const shownAt = useRef(0);

    useEffect(() => {
        if (active && !shown) {
            const timer = setTimeout(() => {
                shownAt.current = Date.now();
                setShown(true);
            }, delayMs);
            return () => clearTimeout(timer);
        }
        if (!active && shown) {
            const left = Math.max(0, minShowMs - (Date.now() - shownAt.current));
            const timer = setTimeout(() => setShown(false), left);
            return () => clearTimeout(timer);
        }
        return undefined;
    }, [active, shown, delayMs, minShowMs]);

    return shown;
}
