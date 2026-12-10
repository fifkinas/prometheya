import { useState, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { ReprintResult, TableLabelRow, TableLabelSearch } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, LoadFailed } from '@/components/ui';
import {
    capLine,
    hasServerPane,
    isUncertainLabel,
    kyivDay,
    labelSteps,
    printedWhere,
    runHead,
    UNCERTAIN_LABEL_WORD,
} from '@/features/production/tableLabels';
import { UNIT_ROW_TONE, unitRow } from '@/features/production/unitRowState';
import { serialForPeople } from '@/lib/serial';
import { stationErrorText } from './stationErrors';
import { StationButton } from './StationButton';
import { STATION_SCROLL } from './stationStyles';
import type { TableLabelsControl } from './useTableLabels';
import type { WedgeScanner } from './useWedgeScanner';

/** «СК-20»: a serial whose scan this device still holds — not on the server yet. */
const HELD_ROW = { text: 'Очікує', tone: 'gone' } as const;

interface ReprintState {
    ok: boolean;
    text: string;
}

interface TableLabelsPaneProps {
    variant: 'station' | 'phone';
    labels: TableLabelsControl;
    search: (digits: string) => Promise<TableLabelSearch>;
    reprint: (serial: string) => Promise<ReprintResult>;
    /** What else moves on a reprint: the station's header, the phone's table. */
    onReprinted?: () => void;
    /** «СК-20»: a scan of this serial is still held on this device. */
    isHeld?: (serial: string) => boolean;
    /** The station's scanner: a burst typed into the search field stays a scan. */
    fieldKeyDown?: WedgeScanner['fieldKeyDown'];
    /**
     * F7: the page's own last-run list, drawn when the server's answer has no
     * pane in it (a server from before «ДР-6»), or null when the page printed
     * nothing yet.
     */
    fallback: ReactNode;
    /**
     * «ДР-4»: «Вийшли не всі» at a run's head opens that run's picker on the
     * card; left out (the table has a run in progress), no run offers it.
     */
    onPickRun?: ((runId: number) => void) | undefined;
}

/**
 * «Передрукувати» as the server keeps it («ДР-6», P-169), for the wall and
 * the phone alike.
 *
 * The pane used to list the page's last run from memory: a reload, a slept
 * tablet or a second screen emptied it, and a label scanned an hour ago sat
 * beside the paper with the same button. Now it reads the table's labels:
 *
 * - the paper nobody scanned, run by run, newest run first, each in print
 *   order, a «Передрукувати» on every row (F2);
 * - «Відскановані наклейки», folded and read on opening; a row opens on its
 *   steps and one «Надрукувати цю наклейку ще раз» — a scanned label is a
 *   pack, and a button on every row of packs would be pressed by mistake (F3);
 * - «Номер наклейки»: from three digits, any live label of the plant, this
 *   table's first — how a table names a label that no longer scans (F4).
 *
 * A refusal says the server's own sentence under its row (invariant 29).
 */
export default function TableLabelsPane({
    variant,
    labels,
    search,
    reprint: reprintCall,
    onReprinted,
    isHeld,
    fieldKeyDown,
    fallback,
    onPickRun,
}: TableLabelsPaneProps) {
    const queryClient = useQueryClient();
    const station = variant === 'station';
    const text = station
        ? { serial: 'text-st-header', body: 'text-st-body', title: 'text-st-header' }
        : { serial: 'text-lg', body: 'text-sm', title: 'text-base' };

    const [digits, setDigits] = useState('');
    const [opened, setOpened] = useState<string | null>(null);
    const [reprints, setReprints] = useState<Record<string, ReprintState>>({});

    const { where, query, pages, setPages } = labels;
    const searching = digits.length >= 3;
    const found = useQuery({
        queryKey: productionKeys.tableLabelSearch(where, digits),
        queryFn: () => search(digits),
        enabled: searching,
        staleTime: 10_000,
    });

    const reprint = useMutation({
        mutationFn: (serial: string) => reprintCall(serial),
        onSuccess: (result) =>
            setReprints((prev) => ({
                ...prev,
                [result.serial]: { ok: true, text: `Надіслано ще раз: ${result.printer_label}` },
            })),
        onError: (error, serial) =>
            setReprints((prev) => ({
                ...prev,
                [serial]: { ok: false, text: stationErrorText(error) },
            })),
        onSettled: () => {
            onReprinted?.();
            void queryClient.invalidateQueries({ queryKey: productionKeys.tableLabelsAll(where) });
        },
    });

    const reprintButton = (serial: string, label = 'Передрукувати') => {
        const busy = reprint.isPending && reprint.variables === serial;
        const aria = `${label} ${serialForPeople(serial)}`;
        return station ? (
            <StationButton
                size="header"
                aria-label={aria}
                isLoading={busy}
                onClick={() => reprint.mutate(serial)}
            >
                {label}
            </StationButton>
        ) : (
            <Button
                variant="secondary"
                size="sm"
                aria-label={aria}
                isLoading={busy}
                onClick={() => reprint.mutate(serial)}
            >
                {label}
            </Button>
        );
    };

    const outcome = (serial: string) => {
        const state = reprints[serial];
        if (!state) return null;
        return (
            <p
                role={state.ok ? 'status' : 'alert'}
                className={`basis-full ${text.body} ${state.ok ? 'text-success' : 'font-semibold text-danger'}`}
            >
                {state.text}
            </p>
        );
    };

    const field = (
        <label className="flex shrink-0 flex-col gap-[0.5vmin]" htmlFor={`${where}-label-search`}>
            <span className="overline">Номер наклейки</span>
            <input
                id={`${where}-label-search`}
                type="search"
                inputMode="numeric"
                autoComplete="off"
                enterKeyHint="search"
                placeholder="від трьох цифр"
                className={
                    station
                        ? 'h-[clamp(44px,6vmin,64px)] w-[18ch] rounded-md border-2 border-line-strong bg-surface px-3 text-st-header font-semibold tnum text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent'
                        : 'w-52 rounded-lg border border-line-strong bg-surface-raised/50 px-4 py-3 text-lg font-semibold tnum text-ink outline-none transition-colors focus:border-accent'
                }
                value={digits}
                onChange={(e) => setDigits(e.target.value.replace(/\D/g, '').slice(0, 10))}
                onKeyDown={(e) => fieldKeyDown?.(e, setDigits)}
            />
        </label>
    );

    const data = query.data;
    let body: ReactNode;
    if (searching) {
        body = (
            <SearchRows
                digits={digits}
                found={found}
                text={text}
                reprintButton={reprintButton}
                outcome={outcome}
            />
        );
    } else if (hasServerPane(data)) {
        const cap = capLine(data.open);
        const scanned = data.scanned ?? 0;
        const history = data.history ?? null;
        const foldOpen = pages > 0;
        body = (
            <>
                {cap && <p className={`${text.body} text-ink-muted`}>{cap}</p>}
                {data.open.runs.length === 0 ? (
                    <p className={`${text.title} text-ink-muted`}>
                        Усі надруковані наклейки відскановано.
                    </p>
                ) : (
                    data.open.runs.map((run) => (
                        <section
                            key={run.run_id}
                            aria-label={runHead(run)}
                            className="flex flex-col gap-[0.5vmin]"
                        >
                            {/* «ДР-4»: the right of the head opens the run's picker. */}
                            <div className="flex flex-wrap items-baseline justify-between gap-x-[2vmin]">
                                <h3 className={`${text.body} font-semibold text-ink`}>
                                    {runHead(run)}
                                </h3>
                                {onPickRun && (
                                    <button
                                        type="button"
                                        className={`${text.body} text-ink-muted underline-offset-4 hover:underline`}
                                        onClick={() => onPickRun(run.run_id)}
                                    >
                                        Вийшли не всі
                                    </button>
                                )}
                            </div>
                            <ul
                                className={
                                    station
                                        ? 'grid grid-cols-2 gap-x-[3vmin] divide-line'
                                        : 'flex flex-col divide-y divide-line'
                                }
                            >
                                {run.serials.map((serial) => {
                                    const held = isHeld?.(serial) ?? false;
                                    return (
                                        <li
                                            key={serial}
                                            className="flex flex-wrap items-center justify-between gap-x-[2vmin] gap-y-[0.5vmin] border-b border-line py-[1vmin]"
                                        >
                                            <span
                                                className={`${text.serial} font-semibold tnum text-ink`}
                                            >
                                                {serialForPeople(serial)}
                                            </span>
                                            {held && (
                                                <span
                                                    className={`${text.body} ${UNIT_ROW_TONE[HELD_ROW.tone]}`}
                                                >
                                                    {HELD_ROW.text}
                                                </span>
                                            )}
                                            {isUncertainLabel(run, serial) && (
                                                <span
                                                    className={`${text.body} font-semibold text-warning`}
                                                >
                                                    {UNCERTAIN_LABEL_WORD}
                                                </span>
                                            )}
                                            {reprintButton(serial)}
                                            {outcome(serial)}
                                        </li>
                                    );
                                })}
                            </ul>
                        </section>
                    ))
                )}

                {scanned > 0 && (
                    <div className="flex flex-col gap-[0.5vmin]">
                        <button
                            type="button"
                            aria-expanded={foldOpen}
                            className={`flex min-h-11 items-center justify-between gap-[2vmin] rounded-md border border-line bg-surface-raised/40 px-3 text-left ${text.body} font-semibold text-ink`}
                            onClick={() => {
                                setPages(foldOpen ? 0 : 1);
                                setOpened(null);
                            }}
                        >
                            <span>{`Відскановані наклейки · ${scanned}`}</span>
                            <span aria-hidden="true">{foldOpen ? '−' : '+'}</span>
                        </button>
                        {foldOpen &&
                            (history === null ? (
                                query.isError ? (
                                    <LoadFailed
                                        textClass={text.body}
                                        text={stationErrorText(query.error)}
                                        onRetry={() => void query.refetch()}
                                    />
                                ) : (
                                    <p className={`${text.body} text-ink-muted`}>
                                        Завантаження відсканованих наклейок…
                                    </p>
                                )
                            ) : (
                                <>
                                    <ul className="flex flex-col divide-y divide-line">
                                        {history.rows.map((row) => (
                                            <ScannedRow
                                                key={row.serial}
                                                row={row}
                                                open={opened === row.serial}
                                                onToggle={() =>
                                                    setOpened((now) =>
                                                        now === row.serial ? null : row.serial,
                                                    )
                                                }
                                                text={text}
                                                action={reprintButton(
                                                    row.serial,
                                                    'Надрукувати цю наклейку ще раз',
                                                )}
                                                outcome={outcome(row.serial)}
                                            />
                                        ))}
                                    </ul>
                                    {history.more &&
                                        (station ? (
                                            <StationButton
                                                size="header"
                                                className="self-start"
                                                isLoading={query.isFetching}
                                                onClick={() => setPages(pages + 1)}
                                            >
                                                Показати ще 50
                                            </StationButton>
                                        ) : (
                                            <Button
                                                variant="secondary"
                                                size="sm"
                                                className="self-start"
                                                isLoading={query.isFetching}
                                                onClick={() => setPages(pages + 1)}
                                            >
                                                Показати ще 50
                                            </Button>
                                        ))}
                                </>
                            ))}
                    </div>
                )}
            </>
        );
    } else if (query.isPending) {
        body = <p className={`${text.body} text-ink-muted`}>Завантаження…</p>;
    } else if (fallback) {
        // F7: a server without the pane, or a read that failed — the page's
        // own last run, as before «ДР-6», rather than an empty pane.
        body = fallback;
    } else {
        body = (
            <LoadFailed
                textClass={text.body}
                text={stationErrorText(query.error)}
                onRetry={() => void query.refetch()}
            />
        );
    }

    return (
        <div
            className={
                station
                    ? `flex min-h-0 flex-1 flex-col gap-[1.5vmin] ${STATION_SCROLL}`
                    : 'flex flex-col gap-3'
            }
        >
            {field}
            {body}
        </div>
    );
}

interface PaneText {
    serial: string;
    body: string;
    title: string;
}

function ScannedRow({
    row,
    open,
    onToggle,
    text,
    action,
    outcome,
}: {
    row: TableLabelRow;
    open: boolean;
    onToggle: () => void;
    text: PaneText;
    action: ReactNode;
    outcome: ReactNode;
}) {
    const state = unitRow(row.serial, [row]);
    return (
        <li className="flex flex-col gap-[0.5vmin] py-[1vmin]">
            <button
                type="button"
                aria-expanded={open}
                className="flex min-h-11 flex-wrap items-center justify-between gap-x-[2vmin] text-left"
                onClick={onToggle}
            >
                <span className={`${text.serial} font-semibold tnum text-ink`}>
                    {serialForPeople(row.serial)}
                </span>
                {state.text && (
                    <span className={`${text.body} ${UNIT_ROW_TONE[state.tone]}`}>
                        {state.text}
                    </span>
                )}
                <span className={`${text.body} text-ink-muted`}>{kyivDay(row.printed_at)}</span>
            </button>
            {open && (
                <div className="flex flex-col gap-[1vmin] pl-[1vmin]">
                    <ol className={`flex flex-col gap-[0.5vmin] ${text.body} text-ink`}>
                        {labelSteps(row).map((step) => (
                            <li key={step.key}>{step.text}</li>
                        ))}
                    </ol>
                    {state.reprintable && <div className="flex flex-wrap gap-2">{action}</div>}
                    {outcome}
                </div>
            )}
        </li>
    );
}

function SearchRows({
    digits,
    found,
    text,
    reprintButton,
    outcome,
}: {
    digits: string;
    found: {
        data: TableLabelSearch | undefined;
        isPending: boolean;
        isError: boolean;
        error: unknown;
    };
    text: PaneText;
    reprintButton: (serial: string) => ReactNode;
    outcome: (serial: string) => ReactNode;
}) {
    if (found.isPending) return <p className={`${text.body} text-ink-muted`}>Пошук…</p>;
    if (found.isError || !found.data) {
        return (
            <p role="alert" className={`${text.body} font-semibold text-danger`}>
                {stationErrorText(found.error)}
            </p>
        );
    }
    if (found.data.rows.length === 0) {
        return (
            <p className={`${text.title} text-ink-muted`}>
                {`Наклейок із цифрами ${digits} немає.`}
            </p>
        );
    }
    return (
        <ul className="flex flex-col divide-y divide-line">
            {found.data.rows.map((row) => {
                const state = unitRow(row.serial, [row]);
                return (
                    <li
                        key={row.serial}
                        className="flex flex-wrap items-center justify-between gap-x-[2vmin] gap-y-[0.5vmin] py-[1vmin]"
                    >
                        <span className={`${text.serial} font-semibold tnum text-ink`}>
                            {serialForPeople(row.serial)}
                        </span>
                        {state.text && (
                            <span className={`${text.body} ${UNIT_ROW_TONE[state.tone]}`}>
                                {state.text}
                            </span>
                        )}
                        <span className={`basis-full ${text.body} text-ink-muted`}>
                            {printedWhere(row)}
                        </span>
                        {state.reprintable && reprintButton(row.serial)}
                        {outcome(row.serial)}
                    </li>
                );
            })}
        </ul>
    );
}
