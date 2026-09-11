interface NormBarProps {
    /** The share of the norm, 100 = the norm. Null when no article of the day has one. */
    percent: number | null;
    /** Units counted against articles that carry no norm, beside the figure. */
    withoutNorm?: number;
}

/**
 * How far into the norm somebody is («З-8», 11.09.2026).
 *
 * Local to the panel and not a kit primitive until a second caller wants it.
 *
 * Two rules the plan fixes. No norm is said in words, «норму не задано», and
 * never as 0 %: a card nobody timed is not a person who did nothing, and a
 * zero bar on the board would read as exactly that. Over 100 % the bar stops
 * at its end and the figure does not — 140 % is the fact worth seeing, and a
 * bar that grew past its track would push the row's other columns about.
 */
export default function NormBar({ percent, withoutNorm = 0 }: NormBarProps) {
    if (percent === null) {
        return <span className="text-xs text-ink-subtle">норму не задано</span>;
    }

    const shown = Math.round(percent);
    const width = Math.max(0, Math.min(100, percent));

    return (
        <span className="flex min-w-0 items-center gap-2">
            <span
                role="meter"
                aria-label="Виконання норми"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.min(100, Math.max(0, shown))}
                aria-valuetext={`${shown}%`}
                className="block h-2 w-24 shrink-0 overflow-hidden rounded-full bg-surface-hover"
            >
                <span
                    data-testid="norm-fill"
                    className={`block h-full rounded-full ${percent >= 100 ? 'bg-success' : 'bg-accent'}`}
                    style={{ width: `${width}%` }}
                />
            </span>
            <span className="tnum text-sm font-semibold text-ink">{shown}%</span>
            {withoutNorm > 0 && (
                <span className="tnum text-xs text-ink-subtle">+{withoutNorm} шт. без норми</span>
            )}
        </span>
    );
}
