import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Download } from 'lucide-react';

import { productionApi, type DashboardPerson, type RefusalsQuery } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import type { PeriodRefusals } from '@/api/refusals.schema';
import { Button, Input, Select, Skeleton, useToast, type SelectOption } from '@/components/ui';
import { REFUSAL_REASONS, refusalBreakdown, refusalWord } from '@/features/production/refusals';
import { stationErrorText } from '@/features/stations/stationErrors';
import { daysBeforeISO, todayKyivISO } from '@/lib/date';

import { serialForPeople } from '@/lib/serial';
import { kyivDayClock } from './kyivClock';

const FREE_TABLE = 'стіл вільний';
const ALL = { value: '', label: 'Усі' } satisfies SelectOption;

const REASON_OPTIONS: SelectOption[] = [
    ALL,
    ...REFUSAL_REASONS.map((reason) => ({ value: reason, label: refusalWord(reason) })),
];

/**
 * The person filter: the board's people first, in the board's order — the
 * reader's own since «КЯ-16», so the filter offers nobody the server would
 * refuse — then anybody else who refused in the period. A masked or deleted
 * card has no id to ask by and is not offered.
 */
function personOptions(
    board: DashboardPerson[] | undefined,
    data: PeriodRefusals | undefined,
): SelectOption[] {
    const seen = new Set<number>();
    const options: SelectOption[] = [ALL];
    const offer = (id: number | null, name: string | null) => {
        if (id === null || seen.has(id)) return;
        seen.add(id);
        options.push({ value: id, label: name ?? '—' });
    };
    for (const person of board ?? []) offer(person.worker_id, person.full_name);
    for (const person of data?.by_person ?? []) offer(person.worker_id, person.worker_name);
    return options;
}

function tableOptions(data: PeriodRefusals | undefined): SelectOption[] {
    const tables = (data?.by_table ?? []).flatMap((t) =>
        t.workplace_id === null
            ? []
            : [{ value: t.workplace_id, label: t.label_uk ?? t.workplace_code ?? '—' }],
    );
    return [ALL, ...tables];
}

const idOrNull = (value: string): number | null => (value === '' ? null : Number(value));

/**
 * «Відмови за період» on «Звірка» («КЯ-2», 25.10.2026) — the refused scans kept
 * for good, not the week-long counters above them.
 *
 * The totals per person come first, in the plant's order of people with the
 * free table last; then the rows themselves, newest first, each with the
 * sentence the station said. The filters narrow both; their choices come from
 * the whole period, so a filter never hides the other names. A refusal is a
 * fact about a scan, not a verdict on a person, and the words stay plain.
 *
 * The person filter is drawn for every reader of the board («КЯ-13»): since
 * «КЯ-16» the server narrows the whole report to the reader's people and
 * answers 403 only to a person outside them, so the filter needs no right of
 * its own — until then it asked view_all_logs.
 */
export default function ReconciliationPeriodRefusals({
    attDate,
    people,
}: {
    attDate: string;
    /** The board's people, the reader's own («КЯ-16») — the person filter's first options. */
    people?: DashboardPerson[] | undefined;
}) {
    const today = todayKyivISO();
    const [start, setStart] = useState(daysBeforeISO(attDate, 6));
    const [end, setEnd] = useState(attDate);
    const [workerId, setWorkerId] = useState('');
    const [workplaceId, setWorkplaceId] = useState('');
    const [reason, setReason] = useState('');
    const toast = useToast();

    const ready = start !== '' && end !== '';
    const query: RefusalsQuery = {
        start,
        end,
        workerId: idOrNull(workerId),
        workplaceId: idOrNull(workplaceId),
        reason: reason || null,
    };
    const filtered = workerId !== '' || workplaceId !== '' || reason !== '';

    const whole = useQuery({
        queryKey: productionKeys.refusals(start, end, null, null, null),
        queryFn: () => productionApi.getRefusals({ start, end }),
        enabled: ready,
        retry: false,
    });
    const narrowed = useQuery({
        queryKey: productionKeys.refusals(
            start,
            end,
            query.workerId ?? null,
            query.workplaceId ?? null,
            query.reason ?? null,
        ),
        queryFn: () => productionApi.getRefusals(query),
        enabled: ready && filtered,
        retry: false,
    });
    const shown = filtered ? narrowed : whole;

    const download = useMutation({
        mutationFn: () => productionApi.downloadRefusals(query),
        onError: (error: Error) =>
            toast.error(error.message || 'Таблицю не вивантажено — спробуйте ще раз', 6000),
    });

    let body;
    if (!ready) {
        body = <p className="m-0 text-sm text-ink-muted">Вкажіть обидві дати.</p>;
    } else if (shown.isPending) {
        body = <Skeleton lines={3} />;
    } else if (shown.isError) {
        body = (
            <p role="alert" className="m-0 text-sm font-semibold text-danger">
                {stationErrorText(shown.error)}
            </p>
        );
    } else if (shown.data.total === 0) {
        body = (
            <p className="m-0 text-sm text-ink-muted">
                {filtered
                    ? 'З цими умовами відмов за період не було.'
                    : 'За цей період жоден стіл не відмовив у скануванні.'}
            </p>
        );
    } else {
        const data = shown.data;
        body = (
            <div className="flex flex-col gap-3">
                <div className="flex flex-col gap-1">
                    <h4 className="m-0 text-xs font-semibold text-ink-muted">Відмови за людиною</h4>
                    <ul className="m-0 flex list-none flex-col gap-1 p-0 text-sm">
                        {data.by_person.map((person) => (
                            <li
                                key={`${person.worker_id ?? 'none'}:${person.worker_name ?? ''}`}
                                className="flex flex-wrap gap-x-2"
                            >
                                <span className="font-semibold text-ink">
                                    {person.worker_name ?? FREE_TABLE}
                                </span>
                                <span className="tnum text-ink">{person.total}</span>
                                <span className="text-ink-muted">
                                    {refusalBreakdown(person.by_reason)}
                                </span>
                            </li>
                        ))}
                    </ul>
                </div>
                <div className="overflow-x-auto">
                    <table className="w-full min-w-[640px] border-collapse text-left text-sm">
                        <thead>
                            <tr className="border-b border-line text-xs text-ink-muted">
                                <th className="py-1 pr-3 font-medium">Час</th>
                                <th className="py-1 pr-3 font-medium">Стіл</th>
                                <th className="py-1 pr-3 font-medium">Людина</th>
                                <th className="py-1 pr-3 font-medium">Номер або текст</th>
                                <th className="py-1 pr-3 font-medium">Клас</th>
                                <th className="py-1 font-medium">Що сказала станція</th>
                            </tr>
                        </thead>
                        <tbody>
                            {data.rows.map((row) => (
                                <tr key={row.id} className="border-b border-line align-top">
                                    <td className="tnum py-1 pr-3 whitespace-nowrap text-ink-muted">
                                        {kyivDayClock(row.at)}
                                    </td>
                                    <td className="py-1 pr-3 text-ink">
                                        {row.workplace_label ?? row.workplace_code ?? '—'}
                                    </td>
                                    <td className="py-1 pr-3 text-ink">
                                        {row.worker_name ?? FREE_TABLE}
                                    </td>
                                    <td className="py-1 pr-3 font-mono text-ink">
                                        {row.serial
                                            ? serialForPeople(row.serial)
                                            : (row.scanned_text ?? '—')}
                                    </td>
                                    <td className="py-1 pr-3 text-ink">
                                        {refusalWord(row.reason)}
                                    </td>
                                    <td className="py-1 text-ink-muted">{row.detail}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
                {data.capped && (
                    <p className="m-0 text-sm text-ink-muted">
                        Показано {data.rows.length} найновіших з {data.rows_total ?? data.total}.
                        Усі рядки — у файлі Excel.
                    </p>
                )}
            </div>
        );
    }

    return (
        <section aria-labelledby="reconciliation-period-refusals" className="flex flex-col gap-3">
            <h3 id="reconciliation-period-refusals" className="m-0 text-sm font-semibold text-ink">
                Відмови за період
            </h3>
            <div className="flex flex-wrap items-end gap-3">
                <div className="w-40">
                    <Input
                        label="Від"
                        type="date"
                        inputSize="sm"
                        value={start}
                        max={today}
                        onChange={(e) => setStart(e.target.value)}
                    />
                </div>
                <div className="w-40">
                    <Input
                        label="До"
                        type="date"
                        inputSize="sm"
                        value={end}
                        max={today}
                        onChange={(e) => setEnd(e.target.value)}
                    />
                </div>
                <div className="w-48">
                    <Select
                        selectSize="sm"
                        label="Людина"
                        options={personOptions(people, whole.data)}
                        value={workerId}
                        onChange={(e) => setWorkerId(e.target.value)}
                    />
                </div>
                <div className="w-48">
                    <Select
                        selectSize="sm"
                        label="Стіл"
                        options={tableOptions(whole.data)}
                        value={workplaceId}
                        onChange={(e) => setWorkplaceId(e.target.value)}
                    />
                </div>
                <div className="w-48">
                    <Select
                        selectSize="sm"
                        label="Клас"
                        options={REASON_OPTIONS}
                        value={reason}
                        onChange={(e) => setReason(e.target.value)}
                    />
                </div>
                <Button
                    variant="outline"
                    size="sm"
                    isLoading={download.isPending}
                    disabled={!ready || shown.isError}
                    onClick={() => download.mutate()}
                >
                    <Download size={16} aria-hidden="true" />
                    Завантажити Excel
                </Button>
            </div>
            {body}
        </section>
    );
}
