import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Printer } from 'lucide-react';

import { productionApi, type PrintedLabels, type PrintedRun } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Badge, Button, Card, CardHeader, Skeleton } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { daysBeforeISO, daysInRange, todayKyivISO } from '@/lib/date';
import { kyivDayClock } from './kyivClock';

/** The server's own ceiling, so the screen refuses before the request does. */
const MAX_DAYS = 92;

/**
 * Where a run was asked for. The four codes the server may write; an unknown
 * one is drawn as itself rather than swallowed, because a source this build
 * has not heard of is drift worth seeing.
 */
const SOURCE_LABELS: Record<string, string> = {
    station: 'зі столу',
    phone: 'з телефона',
    panel: 'з панелі',
    tablet: 'з планшета',
};

interface Preset {
    id: string;
    label: string;
    /** Days back from today for the start; the end is today unless `single`. */
    back: number;
    /** A one-day preset: both ends land on that day. */
    single?: boolean;
}

/** What the card opens on, and the first button in the row. */
const TODAY: Preset = { id: 'today', label: 'Сьогодні', back: 0, single: true };

const PRESETS: Preset[] = [
    TODAY,
    { id: 'yesterday', label: 'Вчора', back: 1, single: true },
    { id: 'three', label: '3 дні', back: 2 },
    { id: 'week', label: 'Тиждень', back: 6 },
];

function rangeOf(preset: Preset): { start: string; end: string } {
    const today = todayKyivISO();
    const start = daysBeforeISO(today, preset.back);
    return { start, end: preset.single ? start : today };
}

/** A figure with its caption, and the one sentence that qualifies it. */
function Figure({
    label,
    value,
    hint,
}: {
    label: string;
    value: string;
    hint?: string | undefined;
}) {
    return (
        <div className="flex min-w-0 flex-col gap-0.5">
            <span className="text-xs uppercase tracking-wide text-ink-muted">{label}</span>
            <span className="tnum text-2xl font-semibold text-ink">{value}</span>
            {hint && <span className="text-xs text-ink-muted">{hint}</span>}
        </div>
    );
}

function SplitList({
    title,
    rows,
    empty,
}: {
    title: string;
    rows: { key: string; name: string; count: number }[];
    empty: string;
}) {
    return (
        <div className="min-w-0">
            <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-ink-muted">
                {title}
            </h4>
            {rows.length === 0 ? (
                <p className="text-sm text-ink-muted">{empty}</p>
            ) : (
                <ul className="max-h-[280px] overflow-y-auto">
                    {rows.map((row) => (
                        <li
                            key={row.key}
                            className="flex items-baseline justify-between gap-4 border-t border-line py-2 first:border-t-0"
                        >
                            <span className="min-w-0 truncate text-sm text-ink">{row.name}</span>
                            <span className="tnum shrink-0 text-sm font-semibold text-ink">
                                {row.count}
                            </span>
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
}

/**
 * One run's «надруковано» cell.
 *
 * A printer on the server's own USB never acknowledges a label, so `printed`
 * is null and the cell says so in words rather than showing a zero that would
 * read as a failed run. An agent run that left serials unconfirmed is called
 * out: that is the run somebody still has to finish.
 */
function RunResult({ run }: { run: PrintedRun }) {
    if (run.printed === null) {
        return <span className="text-ink-muted">не підтверджує</span>;
    }
    if (run.unprinted > 0) {
        return (
            <span className="flex items-center justify-end gap-2">
                <span className="tnum">{run.printed}</span>
                <Badge tone="warning" size="sm">
                    не вийшло {run.unprinted}
                </Badge>
            </span>
        );
    }
    return <span className="tnum">{run.printed}</span>;
}

/**
 * «Надруковано етикеток» — how much paper the floor spent («П-0», 19.09.2026).
 *
 * Deliberately here and not on «Потік». Until 19.09.2026 this count was the
 * first column of «Зараз на ділянках» under the word «Зібрано», and the owner
 * read thirteen printed stickers as thirteen assembled packs — which is what
 * the board said. Printing is not building: a label is a blank until somebody
 * puts it on a filled holder and scans it, and that scan does not exist yet
 * («П-1»). So the number stands on the tab where tables and printers are
 * managed, and the board the floor reads shows only scans.
 *
 * Its own period, not the panel's «Дані за день»: the question this answers is
 * «скільки надрукували за тиждень», which a one-day picker cannot ask.
 */
export default function PrintedLabelsCard() {
    const [preset, setPreset] = useState('today');
    const [range, setRange] = useState(() => rangeOf(TODAY));

    const inverted = range.end < range.start;
    const span = daysInRange(range.start, range.end);
    const tooLong = !inverted && span > MAX_DAYS;

    const applyPreset = (next: Preset) => {
        setPreset(next.id);
        setRange(rangeOf(next));
    };

    const setEdge = (edge: 'start' | 'end', value: string) => {
        if (!value) return;
        setPreset('custom');
        setRange((current) => ({ ...current, [edge]: value }));
    };

    const { data, isPending, isError, error, refetch } = useQuery({
        queryKey: productionKeys.printed(range.start, range.end),
        queryFn: () => productionApi.getPrinted(range.start, range.end),
        // Both refusals below are already on screen; there is no reason to make
        // the server repeat them while the director is still typing a date.
        enabled: !inverted && !tooLong,
        staleTime: 30_000,
    });

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Printer size={16} aria-hidden="true" />
                        Надруковано етикеток
                    </span>
                }
                subtitle="Скільки наклейок з QR зійшло з принтерів. Надрукована наклейка — ще не зібраний виріб: виріб порахується, коли його відсканують на столі."
            />

            <div className="mb-4 flex flex-col gap-3 border-b border-line pb-4 lg:flex-row lg:items-center lg:justify-between">
                <div className="flex flex-wrap items-center gap-2">
                    <input
                        type="date"
                        aria-label="Початок періоду"
                        value={range.start}
                        onChange={(e) => setEdge('start', e.target.value)}
                        className="min-w-0 rounded-lg border border-line-strong bg-surface-raised/50 px-3 py-2 text-sm font-semibold text-ink outline-none transition-colors focus:border-accent"
                    />
                    <span className="text-ink-muted">—</span>
                    <input
                        type="date"
                        aria-label="Кінець періоду"
                        value={range.end}
                        onChange={(e) => setEdge('end', e.target.value)}
                        className="min-w-0 rounded-lg border border-line-strong bg-surface-raised/50 px-3 py-2 text-sm font-semibold text-ink outline-none transition-colors focus:border-accent"
                    />
                </div>
                <div className="flex flex-wrap gap-2">
                    {PRESETS.map((item) => (
                        <Button
                            key={item.id}
                            size="sm"
                            variant={preset === item.id ? 'primary' : 'secondary'}
                            onClick={() => applyPreset(item)}
                        >
                            {item.label}
                        </Button>
                    ))}
                </div>
            </div>

            {inverted ? (
                <p role="alert" className="text-sm text-danger">
                    Кінець періоду раніший за початок. Поміняйте дати місцями.
                </p>
            ) : tooLong ? (
                <p role="alert" className="text-sm text-danger">
                    Проміжок довший за {MAX_DAYS} днів ({span}). Виберіть коротший проміжок або
                    відкрийте два.
                </p>
            ) : isPending ? (
                <Skeleton lines={5} />
            ) : isError ? (
                <div role="alert" className="flex flex-col items-start gap-3 text-sm text-danger">
                    {stationErrorText(error)}
                    <Button size="sm" variant="secondary" onClick={() => void refetch()}>
                        Завантажити ще раз
                    </Button>
                </div>
            ) : (
                <PrintedBody data={data} />
            )}
        </Card>
    );
}

function PrintedBody({ data }: { data: PrintedLabels }) {
    if (data.total === 0 && data.runs_total === 0) {
        return (
            <p className="text-sm text-ink-muted">За цей період етикетки виробів не друкували.</p>
        );
    }

    // The three fates are slices of «Етикеток», not figures beside it:
    // every label stands in exactly one of them, and `total` does not move
    // when a slice does. A slice worth naming is one that is not empty —
    // «викинуто 0» is a fact nobody asked for.
    const fates: string[] = [];
    if (data.unscanned > 0) fates.push(`не відскановано ${data.unscanned}`);
    if (data.discarded > 0) fates.push(`викинуто ${data.discarded}`);
    if (data.erased > 0) fates.push(`стерто назавжди ${data.erased}`);

    return (
        <div className="flex flex-col gap-6">
            {/* Two figures, not one: labels minted and buttons pressed answer
                different questions, and a reprint asks again for a serial that
                already exists — so the second figure runs ahead of the first
                and they must never be added together. */}
            <div className="flex flex-wrap gap-x-10 gap-y-4">
                <Figure
                    label="Етикеток"
                    value={String(data.total)}
                    hint={
                        data.unattributed > 0
                            ? `нікому не зараховано: ${data.unattributed}`
                            : undefined
                    }
                />
                <Figure
                    label="Запусків друку"
                    value={String(data.runs_total)}
                    hint={`замовлено наклейок: ${data.requested_total}`}
                />
            </div>

            {data.total > 0 && (
                <p className="text-sm text-ink-muted">
                    {fates.length > 0
                        ? `З них ${fates.join(' · ')}.`
                        : 'Усі етикетки цього періоду відсканували на збиранні.'}
                </p>
            )}

            <div className="grid gap-6 lg:grid-cols-2">
                <SplitList
                    title="За виробами"
                    rows={data.by_battery.map((row) => ({
                        key: String(row.battery_id),
                        name: row.battery_name,
                        count: row.count,
                    }))}
                    empty="Жодної етикетки за цей період."
                />
                <SplitList
                    title="За працівниками"
                    rows={data.by_worker.map((row) => ({
                        key: String(row.worker_id),
                        name: row.worker_name,
                        count: row.count,
                    }))}
                    empty="Етикетки друкували, але за столом ніхто не був закріплений."
                />
            </div>

            <div className="min-w-0">
                <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-ink-muted">
                    Запуски друку
                </h4>
                {data.runs.length === 0 ? (
                    <p className="text-sm text-ink-muted">За цей період кнопку друку не тиснули.</p>
                ) : (
                    <>
                        <div className="max-h-[420px] overflow-auto rounded-md border border-line">
                            <table className="w-full min-w-[640px] border-collapse text-sm">
                                <thead className="sticky top-0 z-10 bg-surface-raised">
                                    <tr className="text-left text-xs uppercase tracking-wide text-ink-muted">
                                        <th scope="col" className="px-3 py-2 font-semibold">
                                            Коли
                                        </th>
                                        <th scope="col" className="px-3 py-2 font-semibold">
                                            Хто
                                        </th>
                                        <th scope="col" className="px-3 py-2 font-semibold">
                                            Стіл і принтер
                                        </th>
                                        <th
                                            scope="col"
                                            className="px-3 py-2 text-right font-semibold"
                                        >
                                            Замовлено
                                        </th>
                                        <th
                                            scope="col"
                                            className="px-3 py-2 text-right font-semibold"
                                        >
                                            Надруковано
                                        </th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {data.runs.map((run) => (
                                        <tr key={run.id} className="border-t border-line">
                                            <td className="tnum whitespace-nowrap px-3 py-2 text-ink-muted">
                                                {kyivDayClock(run.created_at)}
                                            </td>
                                            <td className="max-w-[220px] truncate px-3 py-2 text-ink">
                                                {run.worker_name ?? 'нікому не зараховано'}
                                            </td>
                                            <td className="px-3 py-2 text-ink-muted">
                                                {run.workplace_code ?? '—'} · {run.printer_code} ·{' '}
                                                {SOURCE_LABELS[run.source] ?? run.source}
                                            </td>
                                            <td className="tnum px-3 py-2 text-right text-ink">
                                                {run.requested}
                                            </td>
                                            <td className="px-3 py-2 text-right text-ink">
                                                <RunResult run={run} />
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                        {data.runs_shown < data.runs_total && (
                            <p className="mt-2 text-sm text-ink-muted">
                                Показано {data.runs_shown} останніх запусків із {data.runs_total}.
                                Підсумки вище рахують усі. Виберіть коротший проміжок, щоб побачити
                                решту.
                            </p>
                        )}
                    </>
                )}
            </div>
        </div>
    );
}
