import { useQuery } from '@tanstack/react-query';

import { directorApi, type SalaryRun } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { formatMarkClock } from '@/features/control-panel/sections/director.utils';
import { money, ratePair } from '@/lib/money';

/** «01.08 — 31.08», the way the period is written on the sheet's own title. */
const period = (run: SalaryRun) => {
    const short = (iso: string) => {
        const [, month, day] = iso.split('-');
        return day && month ? `${day}.${month}` : iso;
    };
    return `${short(run.period_start)} — ${short(run.period_end)}`;
};

/**
 * «26.08, 14:33» — the day and minute the workbook was made, in plant time.
 *
 * Read out of the string rather than through `new Date()`, for the reason
 * `formatMarkClock` spells out: the backend sends the stamp already converted
 * to Europe/Kyiv, and re-parsing renders it in the viewer's own zone instead. A
 * director reading from anywhere else would be told the payroll was run at a
 * time nobody was in the building — and the run this list exists to identify is
 * then identified by the wrong minute.
 */
const stamp = (iso: string) => {
    const clock = formatMarkClock(iso);
    const [, month, day] = (iso.split('T')[0] ?? '').split('-');
    return day && month && clock ? `${day}.${month}, ${clock}` : iso;
};

/**
 * What the last payroll workbooks were priced with.
 *
 * The two rates in the modal above live in THIS browser — a second director on
 * a second machine has a second pair, and neither sheet said which was used.
 * The high-rate set is read off «Довідник посад» at the moment the button is
 * pressed, so flipping «Висока ставка» today changed what last month's payroll
 * would print (audit 26.08.2026, H-2). The server records every run; this is
 * that record, so the numbers about to be typed can be compared with the ones
 * the plant actually paid.
 */
/**
 * The pair a run made before «Щ» was priced at; null on a run made since,
 * which carries the stamp's sentence (`pricing_note`) on its own line.
 */
function runPair(run: SalaryRun): string | null {
    if (run.rate_high !== null && run.rate_low !== null)
        return ratePair(run.rate_high, run.rate_low);
    return null;
}

export default function SalaryRunsList() {
    const { data: runs = [], isLoading } = useQuery({
        queryKey: directorKeys.salaryRuns(),
        queryFn: () => directorApi.getSalaryRuns(),
    });

    if (isLoading) {
        return <p className="mt-5 text-sm text-ink-muted">Завантаження попередніх розрахунків…</p>;
    }

    if (runs.length === 0) {
        return (
            <p className="mt-5 text-sm text-ink-muted">
                Це буде перший записаний розрахунок. Далі тут буде видно, за якими ставками рахували
                минулого разу.
            </p>
        );
    }

    return (
        <div className="mt-6 border-t border-line pt-4">
            <span className="overline">Попередні розрахунки</span>
            <ul className="mt-3 flex flex-col gap-3">
                {runs.map((run) => (
                    <li key={run.id} className="text-sm">
                        <p className="font-semibold text-ink">
                            {period(run)}
                            {runPair(run) ? ` — ${runPair(run)}` : ''}
                        </p>
                        {run.pricing_note && <p className="text-xs text-ink">{run.pricing_note}</p>}
                        <p className="text-xs text-ink-muted">
                            {stamp(run.generated_at)}
                            {run.generated_by ? `, ${run.generated_by}` : ''} · людей:{' '}
                            {run.row_count} · годин: {run.total_hours} · сума:{' '}
                            {money(run.total_salary)}
                        </p>
                    </li>
                ))}
            </ul>
        </div>
    );
}
