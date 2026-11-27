import { useEffect, useState } from 'react';

import { FLASH_TIMING, NEUTRAL_TEXT, NEUTRAL_TITLE, type ScanFlashEvent } from './scanFlashCue';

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
 * wash thinned to a trace with the card still up. Since «Р-27p» (P-163, the
 * owner's photo of 25.11.2026: a card on the glass «for several minutes») it
 * has an end: eight seconds from the scan the card and the trace leave
 * together, and the sentence stays readable in «Останнє сканування».
 *
 * Neutral («Р-27p», D4): the printer's test label. No wash — it is neither
 * work recorded nor a refusal — only a card on the raised surface,
 * «Сканер працює» and the line under it, gone after four seconds.
 *
 * A touch anywhere takes the red or the neutral card down at once (D2), and
 * the touch still does its job: the layer stays `pointer-events-none`, and a
 * capture-phase `pointerdown` on `window` — passive, never cancelled — only
 * ends the flash, so a press on «Брак» both closes the card and opens the
 * form. It listens only after the solid step, so a finger already on its way
 * when the scan lands does not erase the red before it was seen. Of the
 * keys only Escape closes: the scanner types as a keyboard, and its digits
 * must never close the card (the next scan replaces it anyway).
 *
 * Under `prefers-reduced-motion` the colours change in steps on the same
 * clock, never by a fade — the flash is the requirement, the motion is not.
 *
 * A new event restarts it: the step reached is kept per event id, so the
 * render of a fresh event starts solid, and the overlay is keyed by that id
 * so the fade begins from full colour rather than from where the last left.
 */
export default function ScanFlash({ event }: { event: ScanFlashEvent | null }) {
    const [reached, setReached] = useState<{ id: number; step: Step } | null>(null);

    useEffect(() => {
        if (!event) return;
        const { id, tone } = event;
        const { solidMs, restMs, holdMs } = FLASH_TIMING[tone];
        const timers: ReturnType<typeof setTimeout>[] = [];
        const step = (next: Step) => () => setReached({ id, step: next });
        if (tone === 'accepted') {
            if (!prefersReducedMotion()) timers.push(setTimeout(step('rest'), solidMs));
            timers.push(setTimeout(step('gone'), solidMs + restMs));
            return () => timers.forEach((timer) => clearTimeout(timer));
        }

        const gone = step('gone');
        const onPointer = () => gone();
        const onKey = (key: KeyboardEvent) => {
            if (key.key === 'Escape') gone();
        };
        const listen = { capture: true, passive: true } as const;
        window.addEventListener('keydown', onKey, true);
        timers.push(
            setTimeout(() => {
                window.addEventListener('pointerdown', onPointer, listen);
                if (tone === 'refused') setReached({ id, step: 'rest' });
            }, solidMs),
        );
        if (tone === 'refused') timers.push(setTimeout(step('settled'), solidMs + restMs));
        timers.push(setTimeout(gone, solidMs + restMs + holdMs));
        return () => {
            timers.forEach((timer) => clearTimeout(timer));
            window.removeEventListener('keydown', onKey, true);
            window.removeEventListener('pointerdown', onPointer, listen);
        };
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

    if (event.tone === 'neutral') {
        return (
            <div
                key={event.id}
                aria-hidden="true"
                data-testid="scan-flash"
                data-tone="neutral"
                data-step={step}
                className={`${layer} flex items-center justify-center p-6`}
            >
                <div className="flex max-w-[40ch] flex-col items-center gap-[1vmin] rounded-lg border border-line-strong bg-surface-raised px-[4vmin] py-[3vmin] text-center text-ink shadow-3">
                    <p className="text-st-serial leading-none font-extrabold tracking-tight">
                        {NEUTRAL_TITLE}
                    </p>
                    <p className="text-st-header">{NEUTRAL_TEXT}</p>
                </div>
            </div>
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
