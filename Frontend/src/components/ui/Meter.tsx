import { useId, type ReactNode } from 'react';

export type MeterTone = 'success' | 'warning' | 'danger';

export interface MeterProps {
    /** What is measured, sentence case — also the meter's accessible name. */
    label: string;
    /** The measured value, between `min` and `max`. Clamped, never trusted. */
    value: number;
    min?: number;
    max?: number;
    /**
     * The value as a person reads it («37%»). Drawn beside the label and read
     * out as `aria-valuetext`, so a screen reader hears the same words.
     */
    valueText: string;
    /** The fill colour: the caller decides the thresholds, the meter only draws them. */
    tone: MeterTone;
    /** One line under the bar — what the figure is a figure of. */
    hint?: ReactNode;
}

const fillClass: Record<MeterTone, string> = {
    success: 'bg-success',
    warning: 'bg-warning',
    danger: 'bg-danger',
};

/**
 * A measured amount against a known range: a label, the value, a filled bar.
 *
 * Added for «К-N13» (11.09.2026) — the server load card — and reused by the
 * ElevenLabs quota («К-N14»). Not a progress bar: nothing here is on its way
 * to finishing, and `role="progressbar"` would tell a screen reader it is.
 * `role="meter"` with `aria-valuenow/min/max` is the ARIA 1.2 role for exactly
 * this, and the `valueText` is what it announces instead of a bare number.
 *
 * The colour is never the only carrier of the state: the number is always
 * printed, and a caller whose red means «act now» says so in a sentence.
 */
export function Meter({ label, value, min = 0, max = 100, valueText, tone, hint }: MeterProps) {
    const labelId = useId();
    const clamped = Math.min(Math.max(value, min), max);
    const share = max > min ? ((clamped - min) / (max - min)) * 100 : 0;

    return (
        <div className="flex flex-col gap-1.5">
            <div className="flex items-baseline justify-between gap-3 text-sm">
                <span id={labelId} className="font-medium text-ink">
                    {label}
                </span>
                <span className="font-semibold text-ink tnum">{valueText}</span>
            </div>
            <div
                role="meter"
                aria-labelledby={labelId}
                aria-valuenow={clamped}
                aria-valuemin={min}
                aria-valuemax={max}
                aria-valuetext={valueText}
                data-tone={tone}
                className="h-2 w-full overflow-hidden rounded-full bg-surface-hover"
            >
                {/* «Р-27i» i-3: grows by `scaleX` from the left edge (`meter-fill`,
                    320 ms) — a transition, so the first paint stands at the
                    value and never grows from 0. Square at its moving end: a
                    scaled radius would squash; the track rounds the left. */}
                <div
                    className={`meter-fill h-full w-full ${fillClass[tone]}`}
                    style={{ transform: `scaleX(${String(share / 100)})` }}
                />
            </div>
            {hint && <span className="text-sm text-ink-muted">{hint}</span>}
        </div>
    );
}
