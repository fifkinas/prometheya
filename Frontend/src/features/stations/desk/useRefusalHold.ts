import { useEffect, useState } from 'react';

import type { StationFeedback } from '../LastScanFeedback';
import type { ScannerNotice } from '../useWedgeScanner';

/** P-163: a refused scan's card stays this long, or until a touch. */
export const REFUSAL_HOLD_MS = 8_000;

/**
 * «Р-27w-1» (P-217 W5): whether the desk's body is still the refused scan's
 * card. Today's card (`LastScanFeedback`) is the body for 8 s after a refusal,
 * the test label's «Сканер працює» or a broken burst, or until a touch
 * anywhere outside the card itself (its «Що робити?» must stay pressable);
 * then the desk returns to what it was showing.
 */
export function useRefusalHold(
    feedback: StationFeedback | null,
    notice: ScannerNotice | null,
): boolean {
    const token: object | null =
        notice && notice.kind !== 'slow'
            ? notice
            : feedback && (feedback.kind === 'refusal' || feedback.kind === 'diagnostic')
              ? feedback
              : null;
    const [released, setReleased] = useState<object | null>(null);

    useEffect(() => {
        if (!token) return undefined;
        const timer = window.setTimeout(() => setReleased(token), REFUSAL_HOLD_MS);
        const onDown = (event: PointerEvent) => {
            if (event.target instanceof Element && event.target.closest('[data-refusal-hold]')) {
                return;
            }
            setReleased(token);
        };
        document.addEventListener('pointerdown', onDown, true);
        return () => {
            window.clearTimeout(timer);
            document.removeEventListener('pointerdown', onDown, true);
        };
    }, [token]);

    return token !== null && released !== token;
}
