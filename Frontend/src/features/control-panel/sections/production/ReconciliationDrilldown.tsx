import { useId } from 'react';
import { useQuery } from '@tanstack/react-query';

import type { ForemanLine, ReconciliationRow } from '@/api/production.api';
import { productionApi } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Modal, Skeleton } from '@/components/ui';
import { eventStageLabel, STATION_KIND_LABELS } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';
import { formatFullDate } from '@/lib/date';
import { timePeriodLabel } from '@/types';
import { serialForPeople } from '@/lib/serial';
import { kyivClock } from './kyivClock';

export interface DrilldownSubject {
    worker_id: number;
    full_name: string;
}

interface ReconciliationDrilldownProps {
    /** Whose day is open; null keeps the dialog shut. */
    subject: DrilldownSubject | null;
    date: string;
    /** The reconciliation's rows for this person — the consolidated figures «Звірка» compares. */
    rows: ReconciliationRow[];
    onClose: () => void;
}

/** One foreman's book for the day: the lines of one shift, in written order. */
interface ForemanBook {
    shiftId: number;
    foremanName: string | null;
    lines: ForemanLine[];
}

/** The lines grouped by shift, in the order the server sent the shifts. */
function byShift(lines: readonly ForemanLine[]): ForemanBook[] {
    const books = new Map<number, ForemanBook>();
    for (const line of lines) {
        const book = books.get(line.shift_id);
        if (book) book.lines.push(line);
        else
            books.set(line.shift_id, {
                shiftId: line.shift_id,
                foremanName: line.foreman_name,
                lines: [line],
            });
    }
    return [...books.values()];
}

function ForemanBookSection({ book }: { book: ForemanBook }) {
    const headingId = useId();
    return (
        <section aria-labelledby={headingId} className="min-w-0">
            <h5 id={headingId} className="mb-1 text-xs font-semibold text-ink-muted">
                {book.foremanName ?? 'Бригадира не вказано'}
            </h5>
            <ul className="rounded-md border border-line">
                {book.lines.map((line) => (
                    <li
                        key={line.id}
                        data-testid="foreman-line"
                        className="flex items-baseline justify-between gap-3 border-t border-line px-3 py-2 text-sm first:border-t-0"
                    >
                        <span className="min-w-0">
                            <span className="text-ink">{line.battery_name}</span>{' '}
                            <span className="text-xs text-ink-muted">
                                {STATION_KIND_LABELS[line.task]} ·{' '}
                                {timePeriodLabel(line.time_period)}
                            </span>
                            {line.is_defect && (
                                <span className="block text-xs font-semibold text-danger">
                                    {line.defect_reason ? `Брак: ${line.defect_reason}` : 'Брак'}
                                </span>
                            )}
                        </span>
                        <span
                            className={`tnum shrink-0 ${line.is_defect ? 'text-danger' : 'text-ink'}`}
                        >
                            {line.amount} шт.
                        </span>
                    </li>
                ))}
            </ul>
        </section>
    );
}

/**
 * One person's day from both books, side by side («З-8»).
 *
 * Left, every scan with its time; right, every line the foreman wrote for
 * this person that day (`/production/worker/{id}/foreman-lines`): grouped by
 * shift, so two foremen's books stand apart, each line with its article,
 * task, half of the day and — for scrap — its reason. Those lines are raw.
 * «Звірка» compares scans against them only after `consolidate_output` has
 * merged them, so the reconciliation's own per-article figures stay below the
 * lines, with the merge rule in one sentence: a delta the lines do not
 * explain is usually that rule at work.
 *
 * Both reads are behind view_all_logs on the server, one step wider than the
 * panel's view_production; a viewer without it gets the server's refusal
 * sentence here, not an empty column.
 */
export default function ReconciliationDrilldown({
    subject,
    date,
    rows,
    onClose,
}: ReconciliationDrilldownProps) {
    const workerId = subject?.worker_id ?? 0;

    const scans = useQuery({
        queryKey: productionKeys.workerScans(workerId, date),
        queryFn: () => productionApi.getWorkerScans(workerId, date),
        enabled: subject !== null,
    });

    const lines = useQuery({
        queryKey: productionKeys.foremanLines(workerId, date),
        queryFn: () => productionApi.getForemanLines(workerId, date),
        enabled: subject !== null,
    });

    return (
        <Modal
            isOpen={subject !== null}
            onClose={onClose}
            size="xl"
            title={subject?.full_name}
            description={`Сканування і табель бригадира за ${formatFullDate(date)}`}
        >
            <div className="grid gap-6 md:grid-cols-2">
                <section className="min-w-0">
                    <h4 className="mb-2 text-sm font-semibold text-ink">Сканування</h4>
                    {scans.isPending ? (
                        <Skeleton lines={4} />
                    ) : scans.isError ? (
                        <p role="alert" className="text-sm text-danger">
                            {stationErrorText(scans.error)}
                        </p>
                    ) : scans.data.events.length === 0 ? (
                        <p className="text-sm text-ink-muted">За цей день сканувань немає.</p>
                    ) : (
                        <ol className="max-h-[420px] overflow-y-auto rounded-md border border-line">
                            {scans.data.events.map((event) => (
                                <li
                                    key={event.id}
                                    className="flex items-baseline gap-3 border-t border-line px-3 py-2 text-sm first:border-t-0"
                                >
                                    <span className="tnum w-12 shrink-0 text-ink-muted">
                                        {kyivClock(event.scanned_at)}
                                    </span>
                                    <span className="min-w-0 flex-1">
                                        <span className="font-semibold text-ink">
                                            {eventStageLabel(event.stage)}
                                        </span>{' '}
                                        <span className="text-ink-muted">{event.battery_name}</span>
                                        {event.pass_no > 1 && (
                                            <span className="text-xs text-warning">
                                                {' '}
                                                прохід {event.pass_no}
                                            </span>
                                        )}
                                        {event.source === 'manual' && (
                                            <span className="text-xs text-ink-subtle"> вручну</span>
                                        )}
                                    </span>
                                    <span className="shrink-0 font-mono text-xs text-ink-muted">
                                        {serialForPeople(event.serial)}
                                    </span>
                                </li>
                            ))}
                        </ol>
                    )}
                </section>

                <section className="min-w-0">
                    <h4 className="mb-2 text-sm font-semibold text-ink">Табель бригадира</h4>
                    {lines.isPending ? (
                        <Skeleton lines={4} />
                    ) : lines.isError ? (
                        <p role="alert" className="text-sm text-danger">
                            {stationErrorText(lines.error)}
                        </p>
                    ) : lines.data.length === 0 ? (
                        <p className="text-sm text-ink-muted">
                            Бригадир за цей день нічого не записав.
                        </p>
                    ) : (
                        <div className="flex max-h-[420px] flex-col gap-3 overflow-y-auto">
                            {byShift(lines.data).map((book) => (
                                <ForemanBookSection key={book.shiftId} book={book} />
                            ))}
                        </div>
                    )}

                    {rows.length > 0 && (
                        <div className="mt-4">
                            <h5 className="text-xs font-semibold text-ink-muted">
                                Що порівнює звірка
                            </h5>
                            <p className="mb-2 text-xs text-ink-subtle">
                                Придатні рядки однієї зміни складаються, брак — окремо. Якщо
                                записали двоє бригадирів, береться менший виробіток і більший брак.
                                Потім брак віднімається від придатних — так виходить число табеля.
                            </p>
                            <ul className="rounded-md border border-line">
                                {rows.map((row) => (
                                    <li
                                        key={`${row.battery_name}:${row.task}`}
                                        className="flex items-baseline justify-between gap-3 border-t border-line px-3 py-2 text-sm first:border-t-0"
                                    >
                                        <span className="min-w-0">
                                            <span className="text-ink">{row.battery_name}</span>{' '}
                                            <span className="text-xs text-ink-muted">
                                                {STATION_KIND_LABELS[row.task]}
                                            </span>
                                        </span>
                                        <span className="tnum shrink-0 text-ink">
                                            скан. {row.scanned} / табель {row.foreman}
                                        </span>
                                    </li>
                                ))}
                            </ul>
                        </div>
                    )}
                </section>
            </div>
        </Modal>
    );
}
