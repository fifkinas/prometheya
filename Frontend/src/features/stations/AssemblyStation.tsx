import { useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { productionApi, type CreateUnitsResult, type StationView } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Card, StatCard } from '@/components/ui';
import { eventStageLabel } from '@/features/production/stageLabels';
import { UNIT_ROW_TONE, unitRow } from '@/features/production/unitRowState';
import BatteryPicker from '@/TabletApp/components/tabs/worklogs/BatteryPicker';
import LastScanFeedback, { type StationFeedback } from './LastScanFeedback';
import { stationErrorText } from './stationErrors';
import { tableCodeFromScan } from './stationHoming';
import { QUANTITY_INPUT, STEPPER_BUTTON } from './stationStyles';
import { useWedgeScanner } from './useWedgeScanner';

/** The route's own ceiling (`quantity: 1..200`); one roll of labels is less. */
const MAX_UNITS = 200;

/** «Друк 1 етикетки», «Друк 3 етикеток»: the genitive after «Друк». */
function labelsWord(n: number): string {
    return n % 10 === 1 && n % 100 !== 11 ? 'етикетки' : 'етикеток';
}

interface ReprintState {
    ok: boolean;
    text: string;
}

interface AssemblyStationProps {
    code: string;
    view: StationView;
}

/**
 * The assembly table: mint serials, print a label each, scan the holders.
 *
 * Both halves of the bench live here since «П-1» (20.09.2026). Printing a
 * label makes a number and nothing else; the pack exists once somebody has
 * filled a holder, stuck the label on it and read it with the scanner on
 * this table — that scan is «Зібрано», and every other bench refuses a
 * serial that never got one.
 *
 * There is no «Ввести серійний номер вручну» here, unlike the welding and
 * soldering tables. A typed event counts exactly like a scanned one, two
 * hundred fresh numbers sit on the screen beside where that field would be,
 * and a label that will not read seconds after coming off the roll is
 * repaired by «Передрукувати» below rather than by typing.
 *
 * The article is the plant's current battery unless the assembler picks
 * another card. Either way the request names the article the screen shows,
 * rather than leaving it to the server's «current» — a foreman changing the
 * current battery between the last poll and the press must not turn a
 * roll of labels into another product's.
 *
 * The serials just minted stay listed with a reprint each, for the label that
 * came out creased. A reprint keeps the serial: it is the same unit, and a new
 * number would be a second unit that was never built.
 *
 * Since «М-1» the run is answered, not merely queued: a printer that stopped
 * half-way says how far it got, and «Надрукувати решту» finishes that run. It
 * is one call for the whole remainder, never a reprint per serial — a label
 * that never came out has nothing to reprint, and a reprint row would tell the
 * assembler they printed something twice when they printed it once.
 */
export default function AssemblyStation({ code, view }: AssemblyStationProps) {
    const queryClient = useQueryClient();
    const [pickedId, setPickedId] = useState('');
    const [quantityText, setQuantityText] = useState('1');
    const [batch, setBatch] = useState<CreateUnitsResult | null>(null);
    const [reprints, setReprints] = useState<Record<string, ReprintState>>({});
    /** The serials of the run that never reached paper, and the run's own sentence. */
    const [owed, setOwed] = useState<string[]>([]);
    const [note, setNote] = useState<string | null>(null);
    const [feedback, setFeedback] = useState<StationFeedback | null>(null);
    /** The scan sent last, and the one whose answer is on screen. */
    const lastSent = useRef(0);
    const lastShown = useRef(0);

    const batteries = useQuery({
        queryKey: productionKeys.batteries(),
        queryFn: () => productionApi.getStationBatteries(),
        staleTime: 60_000,
    });

    const current = view.current_battery;
    const selectedId = pickedId || (current ? String(current.id) : '');
    const selectedName =
        batteries.data?.find((b) => b.id === selectedId)?.name ??
        (current && String(current.id) === selectedId ? current.name : null);

    const quantity = /^\d+$/.test(quantityText) ? Number(quantityText) : Number.NaN;
    const quantityValid = Number.isInteger(quantity) && quantity >= 1 && quantity <= MAX_UNITS;
    const tooMany = Number.isInteger(quantity) && quantity > MAX_UNITS;

    const invalidateStation = () =>
        void queryClient.invalidateQueries({ queryKey: productionKeys.station(code) });

    /** The run on screen: the serials whose fate the rows below draw. */
    const serials = batch?.units.map(({ serial }) => serial) ?? [];

    const unitStates = useQuery({
        queryKey: productionKeys.units(serials),
        queryFn: () => productionApi.getUnitStates(serials),
        enabled: serials.length > 0,
        // A scan at this bench invalidates the key at once. The interval is
        // for what happens elsewhere — a phone binning these very labels —
        // and is the station's own half-minute, so these rows are never
        // staler than the header above them.
        refetchInterval: 30_000,
    });

    // Two scans can be in flight at once and their answers need not come
    // back in order; the screen must show the pack scanned last, not the
    // answer that arrived last (review of 11.09.2026).
    const isNewest = (seq: number) => {
        if (seq < lastShown.current) return false;
        lastShown.current = seq;
        return true;
    };

    const scan = useMutation({
        mutationFn: ({ serial }: { serial: string; seq: number }) =>
            productionApi.scan({ serial, workplace_code: code, source: 'station' }),
        // Hook-level callbacks, not per-call: React Query runs a per-call
        // onSuccess only for the latest mutate, and a burst of scans would
        // lose every answer but one.
        onSuccess: (result, { seq }) => {
            if (isNewest(seq)) setFeedback({ kind: 'result', result, at: Date.now() });
        },
        onError: (error, { serial, seq }) => {
            if (!isNewest(seq)) return;
            setFeedback({
                kind: 'refusal',
                serial,
                message: stationErrorText(error),
                at: Date.now(),
            });
        },
        // The «Зібрано» figure above and the rows of the run below both move
        // on a scan; and a 401 on a station whose password was changed
        // mid-shift is what takes the whole screen to the lock.
        onSettled: () => {
            invalidateStation();
            void queryClient.invalidateQueries({ queryKey: productionKeys.units(serials) });
        },
    });

    useWedgeScanner({
        enabled: true,
        onScan: (serial) => {
            // A table sticker is the station's own business («О-4»): the
            // homing hook above reads the same burst, and passing this one
            // on would come back as the server's malformed-serial refusal
            // over a table that is working.
            if (tableCodeFromScan(serial) !== null) return;
            lastSent.current += 1;
            scan.mutate({ serial, seq: lastSent.current });
        },
    });

    const create = useMutation({
        mutationFn: (vars: { batteryId: number; quantity: number }) =>
            productionApi.createUnits({
                workplace_code: code,
                battery_id: vars.batteryId,
                quantity: vars.quantity,
                // Whom this page drew. Somebody may have scanned themselves
                // onto the table while the picker was open, and the run would
                // otherwise land in their output instead of the assembler's.
                ...(view.binding ? { expected_worker_id: view.binding.worker_id } : {}),
            }),
        onSuccess: (result) => {
            setBatch(result);
            setReprints({});
            setOwed(result.unprinted);
            setNote(result.detail);
        },
        onSettled: invalidateStation,
    });

    const finish = useMutation({
        mutationFn: (runId: number) => productionApi.finishRun(runId, code),
        onSuccess: (result) => {
            setOwed(result.unprinted);
            setNote(result.detail ?? (result.unprinted.length === 0 ? 'Решту надруковано.' : null));
            // The remainder is a run of its own, so the button that finishes IT
            // is addressed by the new id — a table asked twice always holds the
            // newest debt.
            setBatch((prev) => (prev ? { ...prev, run_id: result.run_id } : prev));
        },
        onError: (error) => setNote(stationErrorText(error)),
        onSettled: invalidateStation,
    });

    const reprint = useMutation({
        mutationFn: (serial: string) => productionApi.reprint(serial, code),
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
        onSettled: invalidateStation,
    });

    const canPrint = selectedId !== '' && quantityValid;
    const step = (delta: number) => {
        const base = Number.isInteger(quantity) ? quantity : 1;
        setQuantityText(String(Math.min(MAX_UNITS, Math.max(1, base + delta))));
    };

    return (
        <div className="flex flex-col gap-4">
            {/* The scan half. Since «П-1» this is the repeated action at
                this bench, so it reads the way it does at welding and
                soldering: the last pack large, the day beside it. */}
            <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
                <LastScanFeedback feedback={feedback} lastScan={view.last_scan} />
                <div className="flex min-w-0 flex-col gap-4">
                    <StatCard
                        label={`${eventStageLabel('assembled')} на цьому столі сьогодні`}
                        value={view.today.assembled}
                        size="lg"
                    />
                    <StatCard label="Надруковано етикеток сьогодні" value={view.today.printed} />
                </div>
            </div>

            <div className="grid gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
                <div className="flex min-w-0 flex-col gap-4">
                    <Card padding="lg" className="flex flex-col gap-2">
                        <span className="overline">Поточний виріб</span>
                        {current ? (
                            <>
                                <p className="text-3xl font-semibold tracking-tight text-ink">
                                    {current.name}
                                </p>
                                {current.display_name && current.display_name !== current.name && (
                                    <p className="text-lg text-ink-muted">{current.display_name}</p>
                                )}
                            </>
                        ) : (
                            <p className="text-xl text-warning">
                                Поточний виріб не вибрано. Виберіть батарею зі списку або попросіть
                                керівника зміни встановити поточну.
                            </p>
                        )}
                    </Card>

                    {batteries.isPending ? (
                        <p className="text-lg text-ink-muted">Завантаження списку батарей…</p>
                    ) : batteries.isError ? (
                        <p role="alert" className="text-lg font-semibold text-danger">
                            {stationErrorText(batteries.error)}
                        </p>
                    ) : (
                        <BatteryPicker
                            batteries={batteries.data}
                            selectedId={selectedId}
                            onSelect={setPickedId}
                            heading="Батарея"
                        />
                    )}
                </div>

                <div className="flex min-w-0 flex-col gap-4">
                    <Card padding="lg" className="flex flex-col gap-5">
                        <div className="flex flex-col gap-1">
                            <span className="overline">Артикул</span>
                            <p className="text-2xl font-semibold text-ink">{selectedName ?? '—'}</p>
                        </div>

                        <div className="flex flex-col gap-2">
                            <label htmlFor="station-quantity" className="overline">
                                Кількість етикеток
                            </label>
                            <div className="flex items-center justify-center gap-3">
                                <button
                                    type="button"
                                    aria-label="Менше на одну"
                                    className={STEPPER_BUTTON}
                                    disabled={!Number.isInteger(quantity) || quantity <= 1}
                                    onClick={() => step(-1)}
                                >
                                    −
                                </button>
                                <input
                                    id="station-quantity"
                                    inputMode="numeric"
                                    autoComplete="off"
                                    className={QUANTITY_INPUT}
                                    value={quantityText}
                                    aria-invalid={tooMany || undefined}
                                    aria-describedby={
                                        tooMany ? 'station-quantity-error' : undefined
                                    }
                                    onChange={(e) =>
                                        setQuantityText(
                                            e.target.value.replace(/\D/g, '').slice(0, 3),
                                        )
                                    }
                                />
                                <button
                                    type="button"
                                    aria-label="Більше на одну"
                                    className={STEPPER_BUTTON}
                                    disabled={Number.isInteger(quantity) && quantity >= MAX_UNITS}
                                    onClick={() => step(1)}
                                >
                                    +
                                </button>
                            </div>
                            {tooMany && (
                                <p
                                    id="station-quantity-error"
                                    role="alert"
                                    className="text-center text-base font-semibold text-danger"
                                >
                                    {`Не більше ${MAX_UNITS} етикеток за раз.`}
                                </p>
                            )}
                        </div>

                        <Button
                            size="xl"
                            disabled={!canPrint}
                            isLoading={create.isPending}
                            onClick={() =>
                                create.mutate({ batteryId: Number(selectedId), quantity })
                            }
                        >
                            {quantityValid
                                ? `Друк ${quantity} ${labelsWord(quantity)}`
                                : 'Друк етикеток'}
                        </Button>

                        {create.isError && (
                            <p role="alert" className="text-lg font-semibold text-danger">
                                {stationErrorText(create.error)}
                            </p>
                        )}
                    </Card>

                    {batch && (
                        <Card padding="lg" className="flex flex-col gap-3">
                            <span className="overline">
                                {`Надіслано на друк: ${batch.printer_label}`}
                            </span>
                            <p className="text-lg text-ink-muted">{batch.battery.name}</p>

                            {/* The whole sentence the server built: how many of how
                                many, what stopped, and what to do about it. */}
                            {note && (
                                <p role="status" className="text-lg font-semibold text-warning">
                                    {note}
                                </p>
                            )}
                            {owed.length > 0 && (
                                <Button
                                    variant="secondary"
                                    size="xl"
                                    isLoading={finish.isPending}
                                    onClick={() => finish.mutate(batch.run_id)}
                                >
                                    Надрукувати решту
                                </Button>
                            )}

                            <ul className="flex flex-col divide-y divide-line">
                                {batch.units.map(({ serial }) => {
                                    const state = reprints[serial];
                                    const busy = reprint.isPending && reprint.variables === serial;
                                    const row = unitRow(serial, unitStates.data);
                                    return (
                                        <li
                                            key={serial}
                                            className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3"
                                        >
                                            <span className="text-2xl font-semibold tnum text-ink">
                                                {serial}
                                            </span>
                                            {row.text && (
                                                <span
                                                    className={`text-lg ${UNIT_ROW_TONE[row.tone]}`}
                                                >
                                                    {row.text}
                                                </span>
                                            )}
                                            {row.reprintable && (
                                                <Button
                                                    variant="secondary"
                                                    size="md"
                                                    aria-label={`Передрукувати ${serial}`}
                                                    isLoading={busy}
                                                    onClick={() => reprint.mutate(serial)}
                                                >
                                                    Передрукувати
                                                </Button>
                                            )}
                                            {state && (
                                                <p
                                                    role={state.ok ? 'status' : 'alert'}
                                                    className={`basis-full text-base ${state.ok ? 'text-success' : 'font-semibold text-danger'}`}
                                                >
                                                    {state.text}
                                                </p>
                                            )}
                                        </li>
                                    );
                                })}
                            </ul>
                        </Card>
                    )}
                </div>
            </div>
        </div>
    );
}
