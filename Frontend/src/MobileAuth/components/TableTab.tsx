import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { authApi, type MyTable } from '@/api/authService';
import { authKeys, productionKeys } from '@/api/queryKeys';
import { productionApi, type CreateUnitsResult } from '@/api/production.api';
import { Button, Card, LoadFailed } from '@/components/ui';
import BatteryPicker from '@/TabletApp/components/tabs/worklogs/BatteryPicker';
import FitWarning from '@/features/production/FitWarning';
import { isOpenRun } from '@/features/production/labelRun';
import { printerLine } from '@/features/production/printerLine';
import { tableHasLabels } from '@/features/production/tableLabels';
import { UNIT_ROW_TONE, unitRow } from '@/features/production/unitRowState';
import LabelRunCard from '@/features/stations/LabelRunCard';
import { stationErrorText } from '@/features/stations/stationErrors';
import TableLabelsPane from '@/features/stations/TableLabelsPane';
import { useTableLabels } from '@/features/stations/useTableLabels';
import { MY_TABLE_RUN_TRANSPORT, useLabelRun } from '@/features/stations/useLabelRun';
import { useReprintPick } from '@/features/stations/useReprintPick';
import { formatKyivMoment } from '@/features/workplace/kyivTime';
import { todayKyivISO } from '@/lib/date';
import { serialForPeople } from '@/lib/serial';
import LatestScanCard from './LatestScanCard';

/** The route's own ceiling (`quantity: 1..200`), said here so the button can refuse first. */
const MAX_UNITS = 200;

/** «Друк 1 етикетки», «Друк 3 етикеток»: the genitive after «Друк». */
function labelsWord(n: number): string {
    return n % 10 === 1 && n % 100 !== 11 ? 'етикетки' : 'етикеток';
}

const STAGE_LABELS: Record<string, string> = {
    welded: 'Зварювання',
    soldered: 'Паяння',
    tested_ok: 'Готово',
    tested_defect: 'Брак',
    reprint: 'Передрук',
};

interface TableTabProps {
    /** Always a table in hand: the cabinet drops the tab when the binding goes. */
    table: MyTable;
    /** The table was let go — the cabinet refetches and goes back to «Огляд». */
    onReleased: () => void;
    /**
     * Mounted inside «Мій кабінет» on the table's own screen («Т-2a»), not on
     * the phone. Only the orders-only card reads it: «на планшеті столу» would
     * point the person at the screen already in front of them.
     */
    atStation?: boolean;
    /**
     * Who the station draws in this seat. A phone is one person's and logging
     * out clears its cache; a table's screen passes from hand to hand with no
     * logout, so today's scans are cached under the person there.
     */
    seatedWorkerId?: number;
}

/**
 * «Стіл»: the table this person is standing at, and what they may do from it.
 *
 * The tab exists at all only while the person holds a table, and it holds no
 * table picker: the binding they scanned IS the authorisation, so there is
 * nothing here to point at somebody else's bench. An assembly table gets the
 * print form — pick the pack, say how many, press once — and every other kind
 * gets what their own scans came to at this table today, because a welder has
 * no print button and would be shown a form they cannot use.
 *
 * The printer is named on screen before anything is pressed. It is the whole
 * point of «М»: the paper now comes out of a machine an arm's length away, on
 * the table's own PC, and when it does not, the sentence says which cable to
 * check rather than leaving a person waiting at a printer in the server room.
 *
 * Since «ДР-2» (27.11.2026) the phone follows its run as the wall does: the
 * same run card, label by label, with «Зупинити друк» and the one question
 * when it stops. The table's unfinished run is read on opening, so a run
 * started at the wall shows here too, and while it is open the card takes
 * the print form's place — the table decides it before it starts another.
 */
export function TableTab({ table, onReleased, atStation = false, seatedWorkerId }: TableTabProps) {
    const queryClient = useQueryClient();
    const binding = table.binding;
    const workplace = binding?.workplace ?? null;
    const isAssembly = workplace?.station_kind === 'assembly';
    // «Лише за замовленням» (E1 (c), 05.10.2026): `create_units` refuses a run
    // without an order and this form sends none, so it would only ever answer
    // the refusal after the tap. The run is picked by order on the table's
    // tablet instead, and the card says so before anybody taps.
    const ordersOnly = isAssembly && table.orders_only;

    const [pickedId, setPickedId] = useState('');
    const [quantityText, setQuantityText] = useState('1');
    const [batch, setBatch] = useState<CreateUnitsResult | null>(null);
    const [owed, setOwed] = useState<string[]>([]);
    const [note, setNote] = useState<string | null>(null);
    /** «ДР-2»: the run the card follows, kept once it ends so the card says how. */
    const [followedId, setFollowedId] = useState<number | null>(null);

    const batteries = useQuery({
        queryKey: productionKeys.batteries(),
        queryFn: () => productionApi.getMyTableBatteries(),
        enabled: isAssembly && !ordersOnly,
        staleTime: 60_000,
    });

    // Today, and not the cabinet's day picker: this block answers «what have I
    // done at this table», which is a question about now. The day picker
    // governs «Огляд», where the same scans are listed by date.
    const today = useQuery({
        queryKey:
            seatedWorkerId === undefined
                ? authKeys.myProduction(todayKyivISO())
                : authKeys.myProductionAtStation(todayKyivISO(), seatedWorkerId),
        queryFn: () => authApi.getMyProduction(todayKyivISO()),
        enabled: !isAssembly,
        staleTime: 30_000,
    });

    /** The run on screen: the serials whose fate the rows below draw. */
    const serials = batch?.units.map(({ serial }) => serial) ?? [];

    const unitStates = useQuery({
        queryKey: productionKeys.units(serials),
        queryFn: () => productionApi.getMyTableUnitStates(serials),
        enabled: serials.length > 0,
        // The scan happens at the bench, not here: the assembler prints on
        // the phone and then walks the holders past the scanner. Half a
        // minute is the station's own cadence, so both screens answer the
        // same question with the same freshness.
        refetchInterval: 30_000,
    });

    // «ДР-6» (P-169): the table's labels as the server keeps them — the same
    // pane as the wall's, read on opening and every half minute while the
    // tab is on screen, since the scans happen at the bench, not here.
    const labelsWhere = MY_TABLE_RUN_TRANSPORT.where;
    const labels = useTableLabels(
        labelsWhere,
        (history) => productionApi.getMyTableLabels(history),
        isAssembly,
    );

    const current = table.current_battery;
    const selectedId = pickedId || (current ? String(current.id) : '');
    /** «НЛ-3a»: the server's sentence for the picked article on this table's printer. */
    const fitWarning = batteries.data?.find((b) => b.id === selectedId)?.fit_warning ?? null;
    const quantity = /^\d+$/.test(quantityText) ? Number(quantityText) : Number.NaN;
    const quantityValid = Number.isInteger(quantity) && quantity >= 1 && quantity <= MAX_UNITS;
    const tooMany = Number.isInteger(quantity) && quantity > MAX_UNITS;

    // «ДР-2»: the table's unfinished run, read on opening and at the half-minute.
    const tableRun = useQuery({
        queryKey: productionKeys.myTableRun(),
        queryFn: () => productionApi.getMyTableRun(),
        enabled: isAssembly,
        refetchInterval: 30_000,
    });
    const openRunId = tableRun.data?.run_id ?? null;
    if (openRunId !== null && openRunId !== followedId) setFollowedId(openRunId);
    const runCtl = useLabelRun(
        MY_TABLE_RUN_TRANSPORT,
        followedId,
        tableRun.data?.run_id === followedId ? tableRun.data : null,
        () => {
            void queryClient.invalidateQueries({ queryKey: authKeys.myTable() });
            void queryClient.invalidateQueries({ queryKey: productionKeys.myTableRun() });
            void queryClient.invalidateQueries({
                queryKey: productionKeys.tableLabelsAll(labelsWhere),
            });
        },
    );
    const run = runCtl.run;
    const runOpen = isOpenRun(run);
    // «ДР-4»: «Вийшли не всі» by touch — the phone's camera is not the
    // card's scanner, so «Відсканувати останню цілу» stays on the wall.
    const pick = useReprintPick(
        run,
        (id, first, last) => productionApi.reprintMyTableRun(id, first, last),
        (view) => {
            queryClient.setQueryData(
                productionKeys.labelRun(MY_TABLE_RUN_TRANSPORT.where, view.run_id),
                view,
            );
            setFollowedId(view.run_id);
            void queryClient.invalidateQueries({ queryKey: productionKeys.myTableRun() });
            void queryClient.invalidateQueries({
                queryKey: productionKeys.tableLabelsAll(labelsWhere),
            });
        },
    );

    const afterPrint = () => {
        void queryClient.invalidateQueries({
            queryKey: productionKeys.tableLabelsAll(labelsWhere),
        });
        void queryClient.invalidateQueries({ queryKey: authKeys.myTable() });
        void queryClient.invalidateQueries({ queryKey: authKeys.myProduction(todayKyivISO()) });
        void queryClient.invalidateQueries({ queryKey: productionKeys.units(serials) });
    };

    const create = useMutation({
        networkMode: 'always',
        mutationFn: (vars: { batteryId: number; quantity: number }) =>
            productionApi.createMyTableUnits(vars.batteryId, vars.quantity),
        onSuccess: (result) => {
            setBatch(result);
            setOwed(result.unprinted);
            setNote(result.detail);
            if (result.run) {
                queryClient.setQueryData(
                    productionKeys.labelRun(MY_TABLE_RUN_TRANSPORT.where, result.run.run_id),
                    result.run,
                );
                setFollowedId(result.run.run_id);
            }
        },
        onSettled: () => {
            afterPrint();
            // A refusal for an undecided run means the table holds one this
            // screen has not seen yet: ask for it.
            void queryClient.invalidateQueries({ queryKey: productionKeys.myTableRun() });
        },
    });

    // «Надрукувати решту» is ONE call, never a reprint per serial: a label that
    // never came out has nothing to reprint, and k reprint rows would tell the
    // person they printed something twice when they printed it once.
    const finish = useMutation({
        networkMode: 'always',
        mutationFn: (runId: number) => productionApi.finishMyTableRun(runId),
        onSuccess: (result) => {
            setOwed(result.unprinted);
            setNote(result.detail ?? (result.unprinted.length === 0 ? 'Решту надруковано.' : null));
            setBatch((prev) => (prev ? { ...prev, run_id: result.run_id } : prev));
        },
        onError: (error) => setNote(stationErrorText(error)),
        onSettled: afterPrint,
    });

    const [reprinted, setReprinted] = useState<Record<string, string>>({});
    const reprint = useMutation({
        networkMode: 'always',
        mutationFn: (serial: string) => productionApi.reprintMyTableUnit(serial),
        onSuccess: (result) =>
            setReprinted((prev) => ({
                ...prev,
                [result.serial]: `Надіслано ще раз: ${result.printer_label}`,
            })),
        onError: (error, serial) =>
            setReprinted((prev) => ({ ...prev, [serial]: stationErrorText(error) })),
        onSettled: afterPrint,
    });

    const release = useMutation({
        mutationFn: () => productionApi.release(),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: authKeys.myTable() });
            onReleased();
        },
    });

    if (!binding || !workplace) return null;

    const scansHere = (today.data?.events ?? []).filter(
        (event) => event.workplace_code === workplace.code,
    );

    return (
        <div className="flex flex-col gap-5 pt-5">
            <Card padding="md" className="flex flex-col gap-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                        <p className="overline">Ваш стіл</p>
                        <h2 className="mt-1 text-xl font-semibold tracking-tight text-ink">
                            {workplace.label_uk}
                        </h2>
                        <p className="mt-1 text-sm text-ink-muted tnum">
                            {`Код ${workplace.code}`}
                            {binding.bound_at &&
                                ` · закріплено з ${formatKyivMoment(binding.bound_at)}`}
                        </p>
                        {/* Said only when the table is narrowed («О-4»): a table
                            that admits everyone needs no notice, and a line
                            «Стіл відкрито для: усіх» on every screen in the
                            plant would be a line nobody reads. */}
                        {binding.allowed_posts_labels.length > 0 && (
                            <p className="mt-1 text-sm text-ink-muted">
                                {`Стіл відкрито для: ${binding.allowed_posts_labels.join(', ')}.`}
                            </p>
                        )}
                    </div>
                    <Button
                        variant="secondary"
                        size="md"
                        isLoading={release.isPending}
                        onClick={() => release.mutate()}
                    >
                        Звільнити стіл
                    </Button>
                </div>

                {/* The move that seated this person here, said once and kept:
                    the bind screen hands them to the cabinet now, so a notice
                    that lived on that screen would have lived a second. */}
                {binding.moved_from && (
                    <p role="status" className="text-sm font-semibold text-warning">
                        {`Вас переміщено зі столу «${binding.moved_from.label_uk}».`}
                    </p>
                )}

                {release.isError && (
                    <p role="alert" className="text-sm font-semibold text-danger">
                        {stationErrorText(release.error)}
                    </p>
                )}

                {table.printer && (
                    <p
                        className={`text-sm ${table.printer.state === 'ok' ? 'text-ink-muted' : 'font-semibold text-warning'}`}
                    >
                        {printerLine(table.printer)}
                    </p>
                )}
            </Card>

            <LatestScanCard stage={workplace.station_kind} />

            {isAssembly ? (
                <>
                    {run && (
                        <LabelRunCard
                            control={{ ...runCtl, run }}
                            variant="phone"
                            reprint={{ pick, canScan: false }}
                        />
                    )}
                    {runOpen ? null : ordersOnly ? (
                        <Card padding="md" className="flex flex-col gap-2">
                            <span className="overline">Друк етикеток</span>
                            <p className="text-lg font-semibold text-ink">
                                {atStation
                                    ? 'Друк - лише за замовленням'
                                    : 'Друк за замовленням - на планшеті столу'}
                            </p>
                            <p className="text-sm text-ink-muted">
                                {atStation
                                    ? 'Цех друкує лише за замовленням. Закрийте кабінет і виберіть виріб у списку «Замовлення».'
                                    : 'Цех друкує лише за замовленням: виріб вибирають на екрані столу збирання, у списку «Замовлення».'}
                            </p>
                        </Card>
                    ) : (
                        <Card padding="md" className="flex flex-col gap-4">
                            <div className="flex flex-col gap-1">
                                <span className="overline">Що збираємо</span>
                                <p className="text-lg font-semibold text-ink">
                                    {current ? current.name : 'Поточний виріб не вибрано'}
                                </p>
                            </div>

                            {batteries.isPending ? (
                                <p className="text-sm text-ink-muted">
                                    Завантаження списку батарей…
                                </p>
                            ) : batteries.data ? (
                                <>
                                    {/* A phone that wakes on bad Wi-Fi refetches first: the
                                        failure takes nothing from under the assembler. */}
                                    {batteries.isError && (
                                        <LoadFailed
                                            quiet
                                            text={`Список батарей не оновився, показано останній: ${stationErrorText(batteries.error)}`}
                                            onRetry={() => void batteries.refetch()}
                                            busy={batteries.isFetching}
                                        />
                                    )}
                                    <BatteryPicker
                                        batteries={batteries.data}
                                        selectedId={selectedId}
                                        onSelect={setPickedId}
                                        heading="Батарея"
                                    />
                                </>
                            ) : (
                                <LoadFailed
                                    text={stationErrorText(batteries.error)}
                                    onRetry={() => void batteries.refetch()}
                                />
                            )}

                            <label className="flex flex-col gap-2" htmlFor="my-table-quantity">
                                <span className="overline">Кількість етикеток</span>
                                <input
                                    id="my-table-quantity"
                                    inputMode="numeric"
                                    autoComplete="off"
                                    className="w-28 rounded-lg border border-line-strong bg-surface-raised/50 px-4 py-3 text-center text-lg font-semibold tnum text-ink outline-none transition-colors focus:border-accent"
                                    value={quantityText}
                                    aria-invalid={tooMany || undefined}
                                    aria-describedby={
                                        tooMany ? 'my-table-quantity-error' : undefined
                                    }
                                    onChange={(e) =>
                                        setQuantityText(
                                            e.target.value.replace(/\D/g, '').slice(0, 3),
                                        )
                                    }
                                />
                            </label>
                            {tooMany && (
                                <p
                                    id="my-table-quantity-error"
                                    role="alert"
                                    className="text-sm font-semibold text-danger"
                                >
                                    {`Не більше ${MAX_UNITS} етикеток за раз.`}
                                </p>
                            )}

                            <FitWarning text={fitWarning} />

                            {/* Disabled while it is in flight: paper is irreversible,
                            and the plant numbers its labels. */}
                            <Button
                                size="xl"
                                disabled={selectedId === '' || !quantityValid}
                                isLoading={create.isPending}
                                onClick={() =>
                                    create.mutate({ batteryId: Number(selectedId), quantity })
                                }
                            >
                                {quantityValid
                                    ? `Друкувати ${quantity} ${labelsWord(quantity)}`
                                    : 'Друкувати етикетки'}
                            </Button>

                            {/* In place, under the button that caused it — not a
                            toast: the refusals here name a cable, a roll or a
                            table, and a person has to be able to read one twice. */}
                            {create.isError && (
                                <p role="alert" className="text-sm font-semibold text-danger">
                                    {stationErrorText(create.error)}
                                </p>
                            )}
                        </Card>
                    )}

                    {!runOpen && (batch !== null || tableHasLabels(labels.query.data)) && (
                        <Card padding="md" className="flex flex-col gap-3">
                            <span className="overline">Передрукувати</span>
                            {batch && (
                                <p className="text-sm text-ink-muted">
                                    {`Надіслано на друк: ${batch.printer_label} · ${batch.battery.name}`}
                                </p>
                            )}

                            {note && (
                                <p role="status" className="text-sm font-semibold text-warning">
                                    {note}
                                </p>
                            )}
                            {batch && owed.length > 0 && (
                                <Button
                                    variant="secondary"
                                    size="lg"
                                    isLoading={finish.isPending}
                                    onClick={() => finish.mutate(batch.run_id)}
                                >
                                    Надрукувати решту
                                </Button>
                            )}

                            {/* «ДР-6»: the table's labels from the server;
                                F7 keeps this phone's last run when the server
                                answers without them. */}
                            <TableLabelsPane
                                variant="phone"
                                labels={labels}
                                search={(digits) => productionApi.searchMyTableLabels(digits)}
                                reprint={(serial) => productionApi.reprintMyTableUnit(serial)}
                                onReprinted={afterPrint}
                                fallback={
                                    batch ? (
                                        <ul className="flex flex-col divide-y divide-line">
                                            {batch.units.map(({ serial }) => {
                                                const row = unitRow(serial, unitStates.data);
                                                return (
                                                    <li
                                                        key={serial}
                                                        className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3"
                                                    >
                                                        <span className="text-lg font-semibold tnum text-ink">
                                                            {serialForPeople(serial)}
                                                        </span>
                                                        {row.text && (
                                                            <span
                                                                className={`text-sm ${UNIT_ROW_TONE[row.tone]}`}
                                                            >
                                                                {row.text}
                                                            </span>
                                                        )}
                                                        {row.reprintable && (
                                                            <Button
                                                                variant="secondary"
                                                                size="sm"
                                                                aria-label={`Передрукувати ${serialForPeople(serial)}`}
                                                                isLoading={
                                                                    reprint.isPending &&
                                                                    reprint.variables === serial
                                                                }
                                                                onClick={() =>
                                                                    reprint.mutate(serial)
                                                                }
                                                            >
                                                                Передрукувати
                                                            </Button>
                                                        )}
                                                        {reprinted[serial] && (
                                                            <p className="basis-full text-sm text-ink-muted">
                                                                {reprinted[serial]}
                                                            </p>
                                                        )}
                                                    </li>
                                                );
                                            })}
                                        </ul>
                                    ) : null
                                }
                            />

                            {/* Said under the serials, where somebody who has just
                                printed a run is looking: the phone makes numbers,
                                the bench makes packs, and the rows above only move
                                once the scanner has read them. */}
                            <p className="text-sm text-ink-muted">
                                Пакети сканують сканером на столі збирання - тут лише друк етикеток.
                            </p>
                        </Card>
                    )}
                </>
            ) : (
                <Card padding="md" className="flex flex-col gap-3">
                    <span className="overline">Ваші сканування за цим столом сьогодні</span>
                    {today.isPending ? (
                        <p className="text-sm text-ink-muted">Завантаження…</p>
                    ) : today.data ? (
                        <>
                            {today.isError && (
                                <LoadFailed
                                    quiet
                                    text={`Сканування не оновилися, показано останні: ${stationErrorText(today.error)}`}
                                    onRetry={() => void today.refetch()}
                                    busy={today.isFetching}
                                />
                            )}
                            {scansHere.length === 0 ? (
                                <p className="text-sm text-ink-muted">
                                    Сьогодні за цим столом ви ще нічого не сканували.
                                </p>
                            ) : (
                                <ul className="flex flex-col divide-y divide-line">
                                    {scansHere.slice(0, 3).map((event) => (
                                        <li
                                            key={`${event.serial}-${event.scanned_at}`}
                                            className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-3"
                                        >
                                            <span className="text-lg font-semibold tnum text-ink">
                                                {serialForPeople(event.serial)}
                                            </span>
                                            <span className="text-sm text-ink-muted">
                                                {`${STAGE_LABELS[event.stage] ?? event.stage} · ${formatKyivMoment(event.scanned_at)}`}
                                            </span>
                                            <span className="basis-full text-sm text-ink-muted">
                                                {event.battery_name}
                                            </span>
                                        </li>
                                    ))}
                                </ul>
                            )}
                        </>
                    ) : (
                        <LoadFailed
                            text={stationErrorText(today.error)}
                            onRetry={() => void today.refetch()}
                        />
                    )}
                </Card>
            )}
        </div>
    );
}
