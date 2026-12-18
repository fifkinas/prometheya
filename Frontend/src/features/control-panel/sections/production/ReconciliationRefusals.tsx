import type { DayRefusals } from '@/api/refusals.schema';
import { REFUSALS_UNAVAILABLE, refusalBreakdown } from '@/features/production/refusals';

/**
 * «Звірка»'s refused scans («СК-2», 05.10.2026): every table that turned a scan
 * away that day, the most refused first, each with its classes.
 *
 * A refusal writes no event, so the two books above never see it; this is
 * where a scanner that misreads, a rack brought to the wrong stage or a badge
 * that stopped working shows up without anybody standing at the bench. The
 * counters live a week — an older day says so instead of drawing an empty list.
 */
export default function ReconciliationRefusals({
    refusals,
}: {
    refusals: DayRefusals | null | undefined;
}) {
    if (!refusals) return null;

    let body;
    if (!refusals.kept) {
        body = (
            <p className="text-sm text-ink-muted">
                Відмови сканування зберігаються 7 днів - за цю дату їх уже немає.
            </p>
        );
    } else if (!refusals.available) {
        body = <p className="text-sm text-ink-muted">{REFUSALS_UNAVAILABLE}</p>;
    } else if (refusals.tables.length === 0) {
        body = (
            <p className="text-sm text-ink-muted">Жоден стіл цього дня не відмовив у скануванні.</p>
        );
    } else {
        body = (
            <ul className="m-0 flex list-none flex-col gap-1 p-0 text-sm">
                {refusals.tables.map((table) => (
                    <li key={table.code} className="flex flex-wrap gap-x-2">
                        <span className="font-semibold text-ink">«{table.label_uk}»</span>
                        <span className="tnum text-ink">{table.total}</span>
                        <span className="text-ink-muted">{refusalBreakdown(table.by_reason)}</span>
                    </li>
                ))}
            </ul>
        );
    }

    return (
        <section aria-labelledby="reconciliation-refusals" className="flex flex-col gap-2">
            <h3 id="reconciliation-refusals" className="text-sm font-semibold text-ink">
                Відмови сканування
            </h3>
            {body}
        </section>
    );
}
