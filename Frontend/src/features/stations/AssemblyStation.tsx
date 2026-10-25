import { useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { productionApi, type CreateUnitsResult, type StationView } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Card, StatCard, TabPanel, Tabs } from '@/components/ui';
import { eventStageLabel } from '@/features/production/stageLabels';
import { UNIT_ROW_TONE, unitRow } from '@/features/production/unitRowState';
import BatteryPicker from '@/TabletApp/components/tabs/worklogs/BatteryPicker';
import { lastSerialOf } from './floorDefect';
import LastScanFeedback, { type StationFeedback } from './LastScanFeedback';
import OrderPicker from './OrderPicker';
import RunConfirmCard from './RunConfirmCard';
import {
    subjectOfBattery,
    subjectOfCurrent,
    subjectOfOrderItem,
    type RunSubject,
} from './runSubject';
import { useArticleWatch } from './scanWatch';
import { stationErrorText } from './stationErrors';
import { isStationGesture } from './scans';
import { VERDICT_DEFECT } from './stationStyles';
import { useFloorDefect } from './useFloorDefect';
import { useWedgeScanner } from './useWedgeScanner';

interface ReprintState {
    ok: boolean;
    text: string;
}

/** Which list the assembler picks the run from («У-4»). */
type PickTab = 'orders' | 'battery';

const PICK_TABS: Record<PickTab, { id: string; label: string }> = {
    orders: { id: 'pick-orders', label: 'За замовленням' },
    battery: { id: 'pick-battery', label: 'За виробом' },
};
const PICK_ORDER: readonly PickTab[] = ['orders', 'battery'];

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
 *
 * Since «У-4» (02.10.2026) the run is picked by ORDER first: «За замовленням»
 * lists the orders in work with what each still needs, and the run it prints
 * carries the order, which is what the order's bar is read from. «За виробом»
 * is the picker of before, offered beside it until the foreman switches the
 * plant to «лише за замовленням». Either way the pick opens the confirmation
 * card, and nothing prints until its rows are ticked.
 */
export default function AssemblyStation({ code, view }: AssemblyStationProps) {
    const queryClient = useQueryClient();
    /** The tab the assembler chose; null until he taps one, and then the data decides. */
    const [tab, setTab] = useState<PickTab | null>(null);
    /** «За виробом»: null is the plant's current battery, '' is «nothing picked». */
    const [batteryPick, setBatteryPick] = useState<string | null>(null);
    const [orderPick, setOrderPick] = useState<{ orderId: number; batteryId: number } | null>(null);
    /** Bumped by every printed run, so the card's ticks are asked for again. */
    const [runCount, setRunCount] = useState(0);
    const [batch, setBatch] = useState<CreateUnitsResult | null>(null);
    const [reprints, setReprints] = useState<Record<string, ReprintState>>({});
    /** The serials of the run that never reached paper, and the run's own sentence. */
    const [owed, setOwed] = useState<string[]>([]);
    const [note, setNote] = useState<string | null>(null);
    const [feedback, setFeedback] = useState<StationFeedback | null>(null);
    /** The scan sent last, and the one whose answer is on screen. */
    const lastSent = useRef(0);
    const lastShown = useRef(0);
    /** The run just printed, until its first pack is scanned («У-4a»). */
    const firstPending = useRef<Set<string> | null>(null);
    const watchArticle = useArticleWatch(view.last_scan);

    const batteries = useQuery({
        queryKey: productionKeys.batteries(),
        queryFn: () => productionApi.getStationBatteries(),
        staleTime: 60_000,
    });

    // Polled at the station's half-minute rather than over a second socket:
    // `remaining` moves one run at a time, and a bench that refreshes it on
    // its own print (below) never waits for the poll for its own numbers.
    const orders = useQuery({
        queryKey: productionKeys.stationOrders(code),
        queryFn: () => productionApi.getStationOrders(code),
        refetchInterval: 30_000,
    });

    const current = view.current_battery;
    const mode = orders.data?.mode ?? 'both';
    const placed = orders.data?.orders ?? [];
    const activeTab: PickTab =
        mode === 'order' ? 'orders' : (tab ?? (placed.length > 0 ? 'orders' : 'battery'));

    let subject: RunSubject | null = null;
    if (activeTab === 'orders') {
        const order = orderPick ? placed.find((o) => o.id === orderPick.orderId) : undefined;
        const item = order?.items.find((i) => i.battery_id === orderPick?.batteryId);
        if (order && item) subject = subjectOfOrderItem(order, item);
    } else if (!batteries.isPending) {
        const id = batteryPick ?? (current ? String(current.id) : '');
        const row = batteries.data?.find((b) => b.id === id);
        if (row) subject = subjectOfBattery(row);
        else if (current && String(current.id) === id) subject = subjectOfCurrent(current);
    }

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
            if (!isNewest(seq)) return;
            const changedFrom = watchArticle(result);
            // The first pack of the run just printed gets one more look
            // against the model while the run is still one pack deep.
            const firstOfRun = firstPending.current?.has(result.unit.serial) ?? false;
            if (firstOfRun) firstPending.current = null;
            setFeedback({ kind: 'result', result, at: Date.now(), changedFrom, firstOfRun });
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

    const defect = useFloorDefect({
        code,
        kind: 'assembly',
        lastSerial: lastSerialOf(feedback, view.last_scan),
        setFeedback,
    });

    const { fieldKeyDown, notice } = useWedgeScanner({
        enabled: true,
        notices: true,
        onScan: (serial) => {
            // A table sticker («О-4») and a badge («Т-1») are the station's
            // own business: the homing and seat hooks read the same burst,
            // and passing this one on would come back as the server's
            // malformed-serial refusal over a table that is working.
            if (isStationGesture(serial)) return;
            // «КЯ-1»: while «Брак» is open a scan names the pack in the
            // form; recording a stage on it would be the opposite of what
            // the person is doing.
            if (defect.isOpen) {
                defect.takeScan(serial);
                return;
            }
            lastSent.current += 1;
            scan.mutate({ serial, seq: lastSent.current });
        },
    });

    const create = useMutation({
        mutationFn: (vars: { batteryId: number; quantity: number; orderId: number | null }) =>
            productionApi.createUnits({
                workplace_code: code,
                battery_id: vars.batteryId,
                quantity: vars.quantity,
                ...(vars.orderId !== null ? { order_id: vars.orderId } : {}),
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
            firstPending.current = new Set(result.units.map(({ serial }) => serial));
            setRunCount((n) => n + 1);
        },
        onSettled: () => {
            invalidateStation();
            void queryClient.invalidateQueries({ queryKey: productionKeys.stationOrders(code) });
        },
    });

    const pickOrderItem = (orderId: number, batteryId: number) => {
        create.reset();
        setOrderPick({ orderId, batteryId });
    };
    const pickBattery = (id: string) => {
        create.reset();
        setBatteryPick(id);
    };
    const dismiss = () => {
        create.reset();
        if (activeTab === 'orders') setOrderPick(null);
        else setBatteryPick('');
    };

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

    const pickHint =
        activeTab === 'orders'
            ? 'Виберіть позицію замовлення — тут відкриється картка з моделлю.'
            : 'Виберіть батарею зі списку — тут відкриється картка з моделлю.';

    return (
        <div className="flex flex-col gap-4">
            {/* The scan half. Since «П-1» this is the repeated action at
                this bench, so it reads the way it does at welding and
                soldering: the last pack large, the day beside it. */}
            <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
                <LastScanFeedback feedback={feedback} lastScan={view.last_scan} notice={notice} />
                <div className="flex min-w-0 flex-col gap-4">
                    <StatCard
                        label={`${eventStageLabel('assembled')} на цьому столі сьогодні`}
                        value={view.today.assembled}
                        size="lg"
                    />
                    <StatCard label="Надруковано етикеток сьогодні" value={view.today.printed} />
                    {/* «КЯ-1»: a bad pack picked up here is put aside here, with
                        the same weight as the testing bench's «Брак». */}
                    <button type="button" className={VERDICT_DEFECT} onClick={defect.open}>
                        Брак
                    </button>
                    {defect.dialog}
                </div>
            </div>

            <div className="grid gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
                <div className="flex min-w-0 flex-col gap-4">
                    {orders.isPending ? (
                        <p className="text-lg text-ink-muted">Завантаження замовлень…</p>
                    ) : (
                        <>
                            {/* «лише за замовленням» takes the other tab away
                                altogether: a tab that is there and refuses is
                                a door painted on a wall. */}
                            {mode === 'both' && (
                                <Tabs
                                    tabs={PICK_ORDER.map((t) => ({
                                        id: PICK_TABS[t].id,
                                        label: PICK_TABS[t].label,
                                    }))}
                                    active={PICK_TABS[activeTab].id}
                                    onChange={(id) =>
                                        setTab(id === PICK_TABS.orders.id ? 'orders' : 'battery')
                                    }
                                    size="lg"
                                    fill
                                    label="Вибір виробу"
                                />
                            )}

                            <TabPanel id={PICK_TABS.orders.id} active={PICK_TABS[activeTab].id}>
                                {orders.isError ? (
                                    <p role="alert" className="text-lg font-semibold text-danger">
                                        {stationErrorText(orders.error)}
                                    </p>
                                ) : placed.length === 0 ? (
                                    <p className="text-xl text-ink-muted">
                                        {mode === 'order'
                                            ? 'Замовлень у роботі немає — зверніться до бригадира.'
                                            : 'Замовлень у роботі немає. Виберіть виріб на вкладці «За виробом».'}
                                    </p>
                                ) : (
                                    <OrderPicker
                                        orders={placed}
                                        selectedKey={subject?.key ?? null}
                                        onPick={(order, item) =>
                                            pickOrderItem(order.id, item.battery_id)
                                        }
                                    />
                                )}
                            </TabPanel>

                            <TabPanel id={PICK_TABS.battery.id} active={PICK_TABS[activeTab].id}>
                                <div className="flex flex-col gap-4">
                                    <Card padding="lg" className="flex flex-col gap-2">
                                        <span className="overline">Поточний виріб</span>
                                        {current ? (
                                            <>
                                                <p className="text-3xl font-semibold tracking-tight text-ink">
                                                    {current.name}
                                                </p>
                                                {current.display_name &&
                                                    current.display_name !== current.name && (
                                                        <p className="text-lg text-ink-muted">
                                                            {current.display_name}
                                                        </p>
                                                    )}
                                            </>
                                        ) : (
                                            <p className="text-xl text-warning">
                                                Поточний виріб не вибрано. Виберіть батарею зі
                                                списку або попросіть керівника зміни встановити
                                                поточну.
                                            </p>
                                        )}
                                    </Card>

                                    {batteries.isPending ? (
                                        <p className="text-lg text-ink-muted">
                                            Завантаження списку батарей…
                                        </p>
                                    ) : batteries.isError ? (
                                        <p
                                            role="alert"
                                            className="text-lg font-semibold text-danger"
                                        >
                                            {stationErrorText(batteries.error)}
                                        </p>
                                    ) : (
                                        <BatteryPicker
                                            batteries={batteries.data}
                                            selectedId={
                                                subject && !subject.order
                                                    ? String(subject.batteryId)
                                                    : ''
                                            }
                                            onSelect={pickBattery}
                                            heading="Батарея"
                                        />
                                    )}
                                </div>
                            </TabPanel>
                        </>
                    )}
                </div>

                <div className="flex min-w-0 flex-col gap-4">
                    {subject ? (
                        <RunConfirmCard
                            key={`${subject.key}#${runCount}`}
                            subject={subject}
                            printing={create.isPending}
                            error={create.isError ? stationErrorText(create.error) : null}
                            onPrint={(quantity) =>
                                create.mutate({
                                    batteryId: subject.batteryId,
                                    quantity,
                                    orderId: subject.order?.id ?? null,
                                })
                            }
                            onDismiss={dismiss}
                            fieldKeyDown={fieldKeyDown}
                        />
                    ) : (
                        <Card padding="lg">
                            <p className="text-xl text-ink-muted">{pickHint}</p>
                        </Card>
                    )}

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
