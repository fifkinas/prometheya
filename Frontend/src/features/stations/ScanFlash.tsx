import { useEffect, useState } from 'react';

import { FLASH_TIMING, type ScanFlashEvent } from './scanFlashCue';

type Step = 'solid' | 'rest' | 'gone';

function prefersReducedMotion(): boolean {
    try {
        return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    } catch {
        return false;
    }
}

/**
 * The whole screen turns green or red for a moment on every scan («СК-14»).
 *
 * Mounted once by `StationApp`, over the whole viewport. It takes no input
 * (`pointer-events-none`), so a scan never stops the next tap, and it sits one
 * rung under every dialog on the ladder — `Modal` is `z-[999999]`, the update
 * banner `z-[999998]` — so an open «Брак» form is never covered by its own
 * answer. Nothing on it is read aloud: the card under it already announces the
 * same sentence (`role="status"`), and a second voice would say it twice.
 *
 * Accepted: solid green, then a fade to nothing. Refused: solid red, then the
 * red held dimmed with the refusal's sentence large on it — on a red panel of
 * its own, so the white text stays readable over whatever the dimmed layer
 * lets through. Under `prefers-reduced-motion` neither changes on the way:
 * the solid colour holds for the same total time and is gone — the flash is
 * the requirement, the motion is not.
 *
 * A new event restarts it: the step reached is kept per event id, so the
 * render of a fresh event starts solid, and the overlay is keyed by that id
 * so the fade begins from full colour rather than from where the last left.
 */
export default function ScanFlash({ event }: { event: ScanFlashEvent | null }) {
    const [reached, setReached] = useState<{ id: number; step: Step } | null>(null);

    useEffect(() => {
        if (!event) return;
        const { solidMs, restMs } = FLASH_TIMING[event.tone];
        const timers: ReturnType<typeof setTimeout>[] = [];
        if (!prefersReducedMotion()) {
            timers.push(setTimeout(() => setReached({ id: event.id, step: 'rest' }), solidMs));
        }
        timers.push(setTimeout(() => setReached({ id: event.id, step: 'gone' }), solidMs + restMs));
        return () => timers.forEach((timer) => clearTimeout(timer));
    }, [event]);

    if (!event) return null;
    const step = reached?.id === event.id ? reached.step : 'solid';
    if (step === 'gone') return null;

    const layer = 'pointer-events-none fixed inset-0 z-[999997]';

    if (event.tone === 'accepted') {
        return (
            <div
                key={event.id}
                aria-hidden="true"
                data-testid="scan-flash"
                data-tone="accepted"
                data-step={step}
                className={`${layer} bg-success ${
                    step === 'rest'
                        ? 'opacity-0 transition-opacity duration-[600ms] ease-out'
                        : 'opacity-100'
                }`}
            />
        );
    }

    return (
        <div
            key={event.id}
            aria-hidden="true"
            data-testid="scan-flash"
            data-tone="refused"
            data-step={step}
            className={`${layer} flex items-center justify-center p-6`}
        >
            <div
                className={`absolute inset-0 bg-danger-solid ${step === 'rest' ? 'opacity-35' : 'opacity-100'}`}
            />
            {event.text && (
                <p className="relative max-w-[40ch] rounded-3xl bg-danger-solid px-8 py-6 text-center text-4xl font-bold text-white">
                    {event.text}
                </p>
            )}
        </div>
    );
}
