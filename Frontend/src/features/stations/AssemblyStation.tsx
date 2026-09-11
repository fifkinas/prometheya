import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { productionApi, type CreateUnitsResult, type StationView } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Card } from '@/components/ui';
import BatteryPicker from '@/TabletApp/components/tabs/worklogs/BatteryPicker';
import { stationErrorText } from './stationErrors';
import { QUANTITY_INPUT, STEPPER_BUTTON } from './stationStyles';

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
 * The assembly table: mint serials and print one label per unit.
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
 */
export default function AssemblyStation({ code, view }: AssemblyStationProps) {
    const queryClient = useQueryClient();
    const [pickedId, setPickedId] = useState('');
    const [quantityText, setQuantityText] = useState('1');
    const [batch, setBatch] = useState<CreateUnitsResult | null>(null);
    const [reprints, setReprints] = useState<Record<string, ReprintState>>({});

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

    const create = useMutation({
        mutationFn: (vars: { batteryId: number; quantity: number }) =>
            productionApi.createUnits({
                workplace_code: code,
                battery_id: vars.batteryId,
                quantity: vars.quantity,
            }),
        onSuccess: (result) => {
            setBatch(result);
            setReprints({});
        },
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
                                aria-describedby={tooMany ? 'station-quantity-error' : undefined}
                                onChange={(e) =>
                                    setQuantityText(e.target.value.replace(/\D/g, '').slice(0, 3))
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
                        onClick={() => create.mutate({ batteryId: Number(selectedId), quantity })}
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
                        <ul className="flex flex-col divide-y divide-line">
                            {batch.units.map(({ serial }) => {
                                const state = reprints[serial];
                                const busy = reprint.isPending && reprint.variables === serial;
                                return (
                                    <li
                                        key={serial}
                                        className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3"
                                    >
                                        <span className="text-2xl font-semibold tnum text-ink">
                                            {serial}
                                        </span>
                                        <Button
                                            variant="secondary"
                                            size="md"
                                            aria-label={`Передрукувати ${serial}`}
                                            isLoading={busy}
                                            onClick={() => reprint.mutate(serial)}
                                        >
                                            Передрукувати
                                        </Button>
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
    );
}
