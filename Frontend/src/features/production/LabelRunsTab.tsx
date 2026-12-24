import { Fragment, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { productionApi, type LabelRunRow, type LabelRunView } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Badge, Button, Card, LoadFailed, type BadgeTone } from '@/components/ui';
import ReprintPicker from '@/features/stations/ReprintPicker';
import { stationErrorText } from '@/features/stations/stationErrors';
import { useReprintPick } from '@/features/stations/useReprintPick';
import { formatKyivMoment } from '@/features/workplace/kyivTime';
import { serialForPeople } from '@/lib/serial';
import {
    canReprintFrom,
    confirmModeWord,
    fateWord,
    LABEL_TONE,
    remainingCount,
    RUN_CLOSED,
    RUN_DONE,
    RUN_PRINTING,
    RUN_STOPPED,
    stoppedTitle,
    uncertainLabels,
} from './labelRun';

/** The panel's list moves while somebody prints; a stopped run waits for a person. */
const LIST_POLL_MS = 15_000;
const OPEN_POLL_MS = 3_000;

/** On the server's own printers `sent` is all that is known: it counts as done. */
function doneOf(row: Pick<LabelRunRow, 'printed' | 'sent' | 'confirm_mode'>): number {
    return row.printed + (row.confirm_mode === null ? row.sent : 0);
}

function stateBadge(row: LabelRunRow): { tone: BadgeTone; text: string } {
    switch (row.state) {
        case RUN_STOPPED:
            return { tone: 'warning', text: 'Зупинився' };
        case RUN_PRINTING:
            return { tone: 'info', text: 'Друкується' };
        case RUN_DONE:
            return { tone: 'success', text: 'Готово' };
        case RUN_CLOSED:
            return {
                tone: 'neutral',
                text: row.dropped > 0 ? `Закрито · ${row.dropped} не надруковано` : 'Закрито',
            };
        default:
            return { tone: 'neutral', text: row.state };
    }
}

/**
 * «Запуски друку» («ДР-2», P-166): the day's unit runs, a state each, and the
 * opened run label by label.
 *
 * «ДР-4» gives the opened run its presses (picture R-P): a stopped run is
 * continued or closed on its own table, and «Вийшли не всі» prints the chosen
 * labels again on that table's printer. A stopped run stands first until
 * somebody decides it, whatever day it began: the server orders the list, and
 * the night closes what nobody decided.
 */
export default function LabelRunsTab() {
    const [openId, setOpenId] = useState<number | null>(null);
    const runs = useQuery({
        queryKey: productionKeys.labelRuns(),
        queryFn: () => productionApi.getLabelRuns(),
        refetchInterval: LIST_POLL_MS,
    });

    return (
        <Card padding="md" className="flex flex-col gap-4">
            <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
                <h2 className="text-base font-semibold text-ink">Запуски друку сьогодні</h2>
                <p className="text-sm text-ink-muted">
                    Зупинений запуск стоїть першим, доки його не вирішать
                </p>
            </div>
            {runs.isPending ? (
                <p className="text-sm text-ink-muted">Завантаження запусків…</p>
            ) : runs.data ? (
                <>
                    {runs.isError && (
                        <LoadFailed
                            quiet
                            text={`Список не оновився, показано останній: ${stationErrorText(runs.error)}`}
                            onRetry={() => void runs.refetch()}
                            busy={runs.isFetching}
                        />
                    )}
                    {runs.data.length === 0 ? (
                        <p className="text-sm text-ink-muted">
                            Сьогодні ще не друкували жодного запуску наклейок.
                        </p>
                    ) : (
                        <div className="overflow-x-auto">
                            <table className="w-full min-w-[720px] text-left text-sm">
                                <thead>
                                    <tr className="overline">
                                        <th className="py-2 pr-4 font-semibold">Початок</th>
                                        <th className="py-2 pr-4 font-semibold">Стіл</th>
                                        <th className="py-2 pr-4 font-semibold">Принтер</th>
                                        <th className="py-2 pr-4 font-semibold">Виріб</th>
                                        <th className="py-2 pr-4 font-semibold">Замовлення</th>
                                        <th className="py-2 pr-4 text-right font-semibold">
                                            Наклейки
                                        </th>
                                        <th className="py-2 font-semibold">Стан</th>
                                    </tr>
                                </thead>
                                <tbody className="divide-y divide-line">
                                    {runs.data.map((row) => {
                                        const open = openId === row.run_id;
                                        const badge = stateBadge(row);
                                        return (
                                            <Fragment key={row.run_id}>
                                                <tr className={open ? 'bg-surface-hover' : ''}>
                                                    <td className="py-3 pr-4 tnum">
                                                        <button
                                                            type="button"
                                                            aria-expanded={open}
                                                            aria-label={`Відкрити запуск ${row.created_at ? formatKyivMoment(row.created_at) : ''}, ${row.workplace_label ?? row.workplace_code ?? ''}`}
                                                            className="font-semibold text-ink underline-offset-4 hover:underline"
                                                            onClick={() =>
                                                                setOpenId(open ? null : row.run_id)
                                                            }
                                                        >
                                                            {row.created_at
                                                                ? formatKyivMoment(row.created_at)
                                                                : '-'}
                                                        </button>
                                                    </td>
                                                    <td className="py-3 pr-4 text-ink">
                                                        {row.workplace_label ??
                                                            row.workplace_code ??
                                                            '-'}
                                                    </td>
                                                    <td className="py-3 pr-4 text-ink">
                                                        {row.printer_label}
                                                    </td>
                                                    <td className="py-3 pr-4 font-semibold text-ink">
                                                        {row.battery_name ?? '-'}
                                                    </td>
                                                    <td className="py-3 pr-4 text-ink">
                                                        {row.order_id !== null
                                                            ? `№ ${row.order_id}`
                                                            : '-'}
                                                    </td>
                                                    <td className="py-3 pr-4 text-right tnum text-ink">
                                                        {`${doneOf(row)} із ${row.requested}`}
                                                    </td>
                                                    <td className="py-3">
                                                        <Badge tone={badge.tone} size="sm">
                                                            {badge.text}
                                                        </Badge>
                                                    </td>
                                                </tr>
                                                {open && (
                                                    <tr className="bg-surface-hover">
                                                        <td colSpan={7} className="px-3 pt-1 pb-4">
                                                            <OpenedRun
                                                                runId={row.run_id}
                                                                onOpen={setOpenId}
                                                            />
                                                        </td>
                                                    </tr>
                                                )}
                                            </Fragment>
                                        );
                                    })}
                                </tbody>
                            </table>
                        </div>
                    )}
                </>
            ) : (
                <LoadFailed
                    text={stationErrorText(runs.error)}
                    onRetry={() => void runs.refetch()}
                />
            )}
        </Card>
    );
}

function runTitle(run: LabelRunView): { text: string; tone: string } {
    if (run.state === RUN_STOPPED) return { text: stoppedTitle(run), tone: 'text-warning' };
    if (run.state === RUN_PRINTING) return { text: 'Друкується', tone: 'text-ink' };
    if (run.state === RUN_DONE) {
        return { text: `Надруковано ${run.printed} із ${run.requested}`, tone: 'text-ink' };
    }
    return { text: `Закрито: надруковано ${run.printed} із ${run.requested}`, tone: 'text-ink' };
}

type PanelPress = 'resume' | 'close';

/**
 * The opened run: its cause, its counts, its presses and every label, the
 * newest first.
 *
 * The panel asks nobody whether the label in question came out (R-P draws no
 * question) and never guesses («ДР-4», 10.12.2026): the office cannot see the
 * paper, so «Продовжити друк» prints only the labels after it — the count on
 * the button says so — and leaves it for the table's «Передрукувати», marked
 * «Невідомо, чи вийшла». «Не друкувати решту» keeps its number, since the
 * system never erases a label that may exist.
 */
function OpenedRun({ runId, onOpen }: { runId: number; onOpen: (runId: number) => void }) {
    const queryClient = useQueryClient();
    const query = useQuery({
        queryKey: productionKeys.panelLabelRun(runId),
        queryFn: () => productionApi.getPanelLabelRun(runId),
        refetchInterval: (q) => (q.state.data?.state === RUN_PRINTING ? OPEN_POLL_MS : false),
    });
    const settle = (view: LabelRunView) => {
        queryClient.setQueryData(productionKeys.panelLabelRun(view.run_id), view);
        void queryClient.invalidateQueries({ queryKey: productionKeys.labelRuns() });
    };
    const press = useMutation({
        networkMode: 'always',
        mutationFn: (action: PanelPress) =>
            action === 'resume'
                ? productionApi.continuePanelLabelRun(runId)
                : productionApi.closePanelLabelRun(runId, null),
        onSuccess: settle,
    });
    const pick = useReprintPick(
        query.data ?? null,
        (id, first, last) => productionApi.reprintPanelLabelRun(id, first, last),
        (view) => {
            settle(view);
            onOpen(view.run_id);
        },
    );
    if (query.isPending) return <p className="text-sm text-ink-muted">Завантаження запуску…</p>;
    if (!query.data) {
        return (
            <LoadFailed text={stationErrorText(query.error)} onRetry={() => void query.refetch()} />
        );
    }
    const run = query.data;
    const title = runTitle(run);
    const uncertain = uncertainLabels(run);
    const facts: [string, string][] = [
        ['Надруковано', String(run.printed)],
        [
            'Невідомо',
            uncertain.length > 0
                ? `${uncertain.length} · ${uncertain.map((l) => serialForPeople(l.serial)).join(', ')}`
                : '0',
        ],
        ['Не надіслано', String(run.owed)],
        ...(run.dropped > 0 ? [['Не надруковано', String(run.dropped)] as [string, string]] : []),
        ['Принтер', confirmModeWord(run.confirm_mode)],
    ];
    const labels = [...run.labels].sort((a, b) => b.position - a.position);
    // «Продовжити» sends the never-sent labels only; «Не друкувати решту»
    // names the uncertain one too, whose number it keeps.
    const resumeCount = run.owed;
    const remaining = remainingCount(run, false);
    const stopped = run.state === RUN_STOPPED;
    const busy = press.isPending || pick.pending;

    return (
        <div className="grid gap-6 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
            <div className="flex flex-col gap-3">
                <h3 className={`text-lg font-semibold ${title.tone}`}>{title.text}</h3>
                {run.stop_detail && <p className="text-sm text-ink">{run.stop_detail}</p>}
                <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
                    {facts.map(([term, value]) => (
                        <Fragment key={term}>
                            <dt className="text-ink-muted">{term}</dt>
                            <dd className="font-semibold tnum text-ink">{value}</dd>
                        </Fragment>
                    ))}
                </dl>
                {(stopped || canReprintFrom(run)) && (
                    <div className="flex flex-wrap gap-2">
                        {stopped && (
                            <Button
                                variant="primary"
                                size="md"
                                disabled={busy && press.variables !== 'resume'}
                                isLoading={press.isPending && press.variables === 'resume'}
                                onClick={() => press.mutate('resume')}
                            >
                                {resumeCount > 0
                                    ? `Продовжити друк: ще ${resumeCount}`
                                    : 'Завершити запуск'}
                            </Button>
                        )}
                        {stopped && remaining > 0 && (
                            <Button
                                variant="secondary"
                                size="md"
                                disabled={busy && press.variables !== 'close'}
                                isLoading={press.isPending && press.variables === 'close'}
                                onClick={() => press.mutate('close')}
                            >
                                {`Не друкувати решту (${remaining})`}
                            </Button>
                        )}
                        {canReprintFrom(run) && (
                            <Button
                                variant="secondary"
                                size="md"
                                aria-expanded={pick.open}
                                disabled={press.isPending}
                                onClick={pick.toggle}
                            >
                                Вийшли не всі
                            </Button>
                        )}
                    </div>
                )}
                {press.isError && (
                    <p role="alert" className="text-sm font-semibold text-danger">
                        {stationErrorText(press.error)}
                    </p>
                )}
            </div>
            {pick.open ? (
                <div className="flex min-w-0 flex-col gap-3">
                    <span className="overline">Вийшли не всі</span>
                    <ReprintPicker run={run} pick={pick} variant="phone" canScan={false} />
                </div>
            ) : (
                <div className="flex min-w-0 flex-col gap-2">
                    <span className="overline">Наклейки запуску</span>
                    <ul className="flex max-h-72 flex-col divide-y divide-line overflow-y-auto">
                        {labels.map((label) => {
                            const word = fateWord(label, run.confirm_mode);
                            return (
                                <li
                                    key={label.serial}
                                    className="flex items-center justify-between gap-4 py-1.5"
                                >
                                    <span className="font-semibold tnum text-ink">
                                        {serialForPeople(label.serial)}
                                    </span>
                                    <span className={LABEL_TONE[word.tone]}>{word.text}</span>
                                </li>
                            );
                        })}
                    </ul>
                </div>
            )}
        </div>
    );
}
