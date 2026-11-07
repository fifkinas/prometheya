import { useEffect, useState } from 'react';

import { FLASH_TIMING, type ScanFlashEvent } from './scanFlashCue';

type Step = 'solid' | 'rest' | 'settled' | 'gone';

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
 * Accepted: green at half strength, then a fade to nothing. Half, since the
 * owner's note on the round-2 clip (07.11.2026): the green must not fill the
 * screen — its transparency cut at least in two, the timing as it is.
 *
 * Refused (the approved picture S2, «Р-27»): solid red, then the red held at
 * 30 % with the refusal's sentence large on a red card of its own, then the
 * wash thinned to a trace with the card still up — until the next scan or
 * «Брак» takes it down. Under `prefers-reduced-motion` the colours change
 * in steps, never by a fade — the flash is the requirement, the motion is not.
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
        const reduced = prefersReducedMotion();
        if (event.tone === 'accepted') {
            if (!reduced) {
                timers.push(setTimeout(() => setReached({ id: event.id, step: 'rest' }), solidMs));
            }
            timers.push(
                setTimeout(() => setReached({ id: event.id, step: 'gone' }), solidMs + restMs),
            );
        } else {
            timers.push(setTimeout(() => setReached({ id: event.id, step: 'rest' }), solidMs));
            timers.push(
                setTimeout(() => setReached({ id: event.id, step: 'settled' }), solidMs + restMs),
            );
        }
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
                        : 'opacity-50'
                }`}
            />
        );
    }

    const wash =
        step === 'solid'
            ? 'opacity-100'
            : step === 'rest'
              ? 'opacity-30 motion-safe:transition-opacity motion-safe:duration-200 motion-safe:ease-out'
              : 'opacity-[0.08] motion-safe:transition-opacity motion-safe:duration-[400ms] motion-safe:ease-out';
    return (
        <div
            key={event.id}
            aria-hidden="true"
            data-testid="scan-flash"
            data-tone="refused"
            data-step={step}
            className={`${layer} flex items-center justify-center p-6`}
        >
            <div className={`absolute inset-0 bg-danger-solid ${wash}`} />
            {event.text && (
                <p className="relative max-w-[40ch] rounded-lg bg-danger-solid px-[3.2vmin] py-[2.4vmin] text-center text-st-title font-bold text-white shadow-3">
                    {event.text}
                </p>
            )}
        </div>
    );
}
