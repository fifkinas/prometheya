import { useEffect, useState, type ReactNode } from 'react';

import { useMotionAllowed } from '@/hooks/useMotionAllowed';

/** `--dur-1` in `index.css`: the length of the cross-fade. */
export const CHIP_SWAP_MS = 120;

interface Shown {
    key: string;
    node: ReactNode;
}

/**
 * A status chip that changes in place by a 120 ms cross-fade («Р-27i» pass
 * i-3, sentence 4): the old chip fades out over the new one fading in, in
 * the same cell, and is gone after 120 ms. `swapKey` names what the chip
 * says — its words and its tone — so a re-render that says the same thing
 * fades nothing. Never on the first render; under reduced motion or on a
 * station's screen (`useMotionAllowed`) the new chip simply stands there.
 *
 * The leaving chip is hidden from a screen reader and the pointer: the
 * person is told the new status once.
 */
export function ChipSwap({ swapKey, children }: { swapKey: string; children: ReactNode }) {
    const allowed = useMotionAllowed();
    const [shown, setShown] = useState<Shown>({ key: swapKey, node: children });
    const [leaving, setLeaving] = useState<Shown | null>(null);

    // During render: the new chip's class must be on its first frame.
    if (swapKey !== shown.key) {
        setShown({ key: swapKey, node: children });
        setLeaving(allowed ? shown : null);
    }

    useEffect(() => {
        if (leaving === null) return undefined;
        const timer = window.setTimeout(() => setLeaving(null), CHIP_SWAP_MS);
        return () => window.clearTimeout(timer);
    }, [leaving]);

    return (
        <span className="chip-swap">
            <span key={swapKey} className={leaving ? 'chip-in' : undefined}>
                {children}
            </span>
            {leaving && (
                <span key={`out-${leaving.key}`} aria-hidden="true" className="chip-out">
                    {leaving.node}
                </span>
            )}
        </span>
    );
}
