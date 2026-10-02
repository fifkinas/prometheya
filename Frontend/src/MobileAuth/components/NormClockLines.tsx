import type { NormClock } from '@/api/production.api';
import { clockLines, segmentText } from '@/features/production/normClock';

/**
 * «До норми» on the person's own phone («У-5», «У-5a», 02.10.2026).
 *
 * The headline is what is left and the hour it lands on; under it the article
 * and the tempo, the premium as a display; then the day in segments — the
 * owner's «полдня одну, потом другую» drawn as the person lived it. One
 * segment is the headline already, so the list starts at two.
 */
export function NormClockLines({ clock }: { clock: NormClock }) {
    const { main, details } = clockLines(clock, true);
    return (
        <div className="flex flex-col gap-1 border-t border-line pt-2">
            <p className="text-base font-semibold tnum text-ink">{main}</p>
            {details.map((line) => (
                <p key={line} className="text-sm text-ink-muted">
                    {line}
                </p>
            ))}
            {clock.segments.length > 1 && (
                <ul className="mt-1 flex flex-col gap-0.5">
                    {clock.segments.map((segment) => (
                        <li
                            key={`${segment.battery_id}-${segment.start}`}
                            className="text-sm tnum text-ink-muted"
                        >
                            {segmentText(segment)}
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
}
