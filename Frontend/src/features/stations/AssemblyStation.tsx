import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { ApiError } from '@/api/client';
import {
    productionApi,
    type CreateUnitsResult,
    type LabelRunView,
    type StationView,
    type TablePrinter,
} from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { LoadFailed } from '@/components/ui';
import { isOpenRun } from '@/features/production/labelRun';
import { tableHasLabels } from '@/features/production/tableLabels';
import { eventStageLabel } from '@/features/production/stageLabels';
import { UNIT_ROW_TONE, unitRow } from '@/features/production/unitRowState';
import BatteryPicker from '@/TabletApp/components/tabs/worklogs/BatteryPicker';
import { serialForPeople } from '@/lib/serial';
import BatchPanel from './BatchPanel';
import { lastSerialOf } from './floorDefect';
import LabelRunCard from './LabelRunCard';
import LastScanFeedback from './LastScanFeedback';
import OrderPicker from './OrderPicker';
import PrinterNotReadyNotice from './PrinterNotReadyNotice';
import RunConfirmCard from './RunConfirmCard';
import {
    count,
    hasPrintLeft,
    subjectOfBattery,
    subjectOfCurrent,
    subjectOfOrderItem,
    type RunSubject,
} from './runSubject';
import { deliver } from './scanOutbox';
import { scanOfSitting, usePersonFeedback, useSittingReset } from './sitting';
import { useArticleWatch } from './scanWatch';
import { stationErrorText } from './stationErrors';
import { isStationGesture } from './scans';
import { DefectButton, StationButton } from './StationButton';
import { useFreeTableTile } from './stationLogin';
import { LoginQrTile } from './StationLoginQrCard';
import {
    CHOICE_BASE,
    CHOICE_OFF,
    CHOICE_ON,
    STATION_ACTIONS,
    STATION_SCROLL,
} from './stationStyles';
import StationWorkArea from './StationWorkArea';
import TableLabelsPane from './TableLabelsPane';
import { lastAtTable, offerWhen, rememberArticle } from './tableArticle';
import { useFloorDefect } from './useFloorDefect';
import { stationRunTransport, useLabelRun } from './useLabelRun';
import { useReprintPick } from './useReprintPick';
import { diagnosticFeedback, queuedFeedback, useOutbox, useOutboxAnswers } from './useOutbox';
import { useTableLabels } from './useTableLabels';
import { useWedgeScanner } from './useWedgeScanner';
import { useChrome } from './stationChrome';
import DeskAfterPrint from './desk/DeskAfterPrint';
import { DeskButton } from './desk/DeskButton';
import DeskDay from './desk/DeskDay';
import DeskDefect from './desk/DeskDefect';
import DeskOrders from './desk/DeskOrders';
import DeskPerson from './desk/DeskPerson';
import DeskPersonPane from './desk/DeskPersonPane';
import DeskProduct from './desk/DeskProduct';
import DeskProducts from './desk/DeskProducts';
import StationDesk from './desk/StationDesk';
import { deskBody, type DeskPane } from './desk/deskBody';
import { orderLeftLine } from './desk/deskText';
import { useRefusalHold } from './desk/useRefusalHold';

interface ReprintState {
    ok: boolean;
    text: string;
}

/** Which list the assembler picks the run from («У-4»). */
type PickTab = 'orders' | 'battery';

/**
 * What the work area shows («СК-17»): the last scan, one of the two pick
 * lists with the confirmation card, or the run just printed with its
 * reprints. One at a time — the screen is one screen.
 */
type AssemblyPane = 'scan' | PickTab | 'batch';

/** «СК-20»: a serial whose scan this device still holds — not on the server yet. */
const HELD_ROW = { text: 'Очікує', reprintable: true, tone: 'gone' } as const;

/** «У-8»: the server's tag for a run against an order whose article is printed in full. */
const ORDER_ITEM_FULL = 'order_item_full';

/**
 * «ПГ-1»: the run's refusal, unless it is the printer sentence the body
 * already draws whole above the card — one sentence said once.
 */
function runError(error: string | null, printer: TablePrinter | null): string | null {
    if (error && printer?.detail && error === printer.detail) return null;
    return error;
}

/** «У-8»: one article of an order printed in full — what the notice and the batch head say. */
interface OrderFull {
    orderId: number;
    batteryId: number;
    article: string;
    quantity: number;
    /** When the event was seen: only a poll answered after it may reopen the article. */
    at: number;
}

interface AssemblyStationProps {
    code: string;
    view: StationView;
    /**
     * «Р-27w-1» (P-217 W1): draw the assembly desk instead of today's work
     * area. The logic below is the same for both; only the drawing differs.
     */
    desk?: boolean;
}

/** The desk's panes the person opens; «Брак» is `useFloorDefect`'s own. */
type DeskOwnPane = Exclude<DeskPane, 'defect'>;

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
 * The article is whatever the assembler tapped, and nothing until he taps:
 * since «СК-19» (30.10.2026) the page opens with no article chosen after
 * every load, «Друк» disabled and saying why, and two offers on top of
 * «За виробом» — the article last made at this table and the plant's
 * current one. On 28.10.2026 the station pre-picked the current battery and
 * thirteen packs were labelled as another article; a name on the screen
 * that nobody has to touch is a name nobody reads. The request names the
 * article the screen shows, rather than leaving it to the server's
 * «current» — a foreman changing the current battery between the last poll
 * and the press must not turn a roll of labels into another product's.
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
 *
 * Since «СК-17» (29.10.2026) the bench is one screen. The work area shows one
 * pane at a time, and the actions row under it switches them:
 * «За замовленням», «За виробом» and, once a run is printed, «Передрукувати»
 * are toggles — pressed, the pane is theirs; pressed again, the last scan
 * comes back. A scan always brings the last scan back by itself, and a printed run
 * opens its own list. The confirmation card's print button stands in the same
 * row, beside «Брак». A free table opens on its login code; an occupied one
 * on the pick, where the day starts.
 *
 * Since «У-8» (16.11.2026) the print by an order stops at its quantity. The
 * page learns that an article is printed in full from three places — its own
 * run's `order_left`, the half-minute poll (another table printed the rest)
 * and the server's refusal `order_item_full` — and treats them as one event:
 * the order's card closes, and the pick area opens on a notice in place of the
 * card that says whom to ask. No band over the screen, no tone, no modal. When
 * the whole order is printed, the plant picks both ways and its current
 * product is in production, the notice carries one button naming it; the tap
 * is the pick, so «СК-19» holds — nothing is chosen for the assembler.
 *
 * Since «ДР-2» (27.11.2026) the run is followed, not waited for: the print
 * asks the server to answer at once (`follow`), and the run card shows it
 * label by label from the server's own record — the counter, the label in
 * hand, the stop button, and, when it stops, one question and
 * «Продовжити друк» on the same run. The card opens on the table's unfinished run too,
 * so a reload, a slept tablet or a second screen show the same run. While a
 * run is printing or stopped the card is the whole work area and the pick
 * waits: a table decides its stopped run before it starts another.
 */
export default function AssemblyStation({ code, view, desk = false }: AssemblyStationProps) {
    const queryClient = useQueryClient();
    /** The pane the assembler chose; null until he taps one, and then the table decides. */
    const [chosenPane, setPane] = useState<AssemblyPane | null>(null);
    /** Where the confirmation card puts its print button: the actions row. */
    const [printSlot, setPrintSlot] = useState<HTMLSpanElement | null>(null);
    const freeTile = useFreeTableTile(view.binding !== null);
    /**
     * «За виробом»: the card the assembler tapped, '' until he taps one
     * («СК-19»). It lives for the page's life — a refetch of the view keeps
     * it, a reload asks again — and is never filled from memory or from the
     * plant's current battery.
     */
    const [batteryPick, setBatteryPick] = useState('');
    const [orderPick, setOrderPick] = useState<{ orderId: number; batteryId: number } | null>(null);
    /** «У-8»: the order article just printed in full, until the assembler picks again. */
    const [orderFull, setOrderFull] = useState<OrderFull | null>(null);
    /** «У-8»: the same, when it was this page's own run that printed the last labels. */
    const [batchFull, setBatchFull] = useState<OrderFull | null>(null);
    /** Bumped by every printed run, so the card's ticks are asked for again. */
    const [runCount, setRunCount] = useState(0);
    const [batch, setBatch] = useState<CreateUnitsResult | null>(null);
    const [reprints, setReprints] = useState<Record<string, ReprintState>>({});
    /** The serials of the run that never reached paper, and the run's own sentence. */
    const [owed, setOwed] = useState<string[]>([]);
    const [note, setNote] = useState<string | null>(null);
    /**
     * «Р-27r» (P-176 D7): the last answer, the pane, and the pick are the
     * person's who sits here, and leave with them; the run that prints and
     * the order notices are the table's and stay.
     */
    const { sitting, feedback, setFeedback, isCurrent } = usePersonFeedback(view);
    /** «Р-27w-1»: the desk's pane, its product card, and «До замовлень» on the batch. */
    const [deskPane, setDeskPane] = useState<DeskOwnPane | null>(null);
    const [productShown, setProductShown] = useState(false);
    const [restOnOrders, setRestOnOrders] = useState(false);
    /** Which list the desk's product was picked from: «Інший виріб» goes back to it. */
    const [deskTab, setDeskTab] = useState<PickTab>('orders');
    const chrome = useChrome();
    useSittingReset(sitting, () => {
        setPane(null);
        setOrderPick(null);
        setBatteryPick('');
        // W9: a seat change closes any pane.
        setDeskPane(null);
        setProductShown(false);
        setRestOnOrders(false);
    });
    // «Мій день» is the person's: nothing cached under the one who left stays
    // for the one who sits down. After the render, not in it: removing a
    // query notifies its observers, and a render may not update another.
    useEffect(() => {
        queryClient.removeQueries({ queryKey: productionKeys.stationDayAll(code) });
    }, [sitting, code, queryClient]);
    const lastScan = scanOfSitting(view);
    /** The scan sent last, and the one whose answer is on screen. */
    const lastSent = useRef(0);
    const lastShown = useRef(0);
    /** The run just printed, until its first pack is scanned («У-4a»). */
    const firstPending = useRef<Set<string> | null>(null);
    const watchArticle = useArticleWatch(view.last_scan);
    /**
     * «ДР-2»: the run the card follows — this page's own print, or the
     * table's unfinished run read on opening. Kept after the run ends, so
     * its card still says what came of it once the table has none open.
     */
    const [followedId, setFollowedId] = useState<number | null>(null);

    const batteries = useQuery({
        queryKey: productionKeys.batteries(code),
        queryFn: () => productionApi.getStationBatteries(code),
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
    /** «Останній на цьому столі», offered only while the card is still in production. */
    const tableLast = lastAtTable(code, view);
    const lastOffer =
        tableLast && batteries.data?.some((b) => b.id === String(tableLast.id)) ? tableLast : null;
    const mode = orders.data?.mode ?? 'both';
    const placed = orders.data?.orders ?? [];

    /**
     * «У-8»: one event whoever printed the last labels — the card closes and
     * the notice takes its place. A pick pane the table chose for itself
     * stays the orders', where the notice is; a pane the assembler chose is
     * left alone.
     */
    const closeOrder = (full: OrderFull) => {
        setOrderPick(null);
        setOrderFull(full);
        setPane((prev) => prev ?? (freeTile ? null : 'orders'));
    };

    // «У-8»: the poll says the picked article has nothing left — another
    // table printed the rest. Set during render (React's «information from
    // previous renders» pattern), so the card never draws a dead order.
    const pickedOrder = orderPick ? placed.find((o) => o.id === orderPick.orderId) : undefined;
    const pickedItem = pickedOrder?.items.find((i) => i.battery_id === orderPick?.batteryId);
    const pickedFull =
        pickedOrder !== undefined && pickedItem !== undefined && pickedItem.remaining <= 0;
    if (pickedFull) {
        closeOrder({
            orderId: pickedOrder.id,
            batteryId: pickedItem.battery_id,
            article: pickedItem.battery?.name ?? pickedItem.article,
            quantity: pickedItem.quantity,
            at: orders.dataUpdatedAt,
        });
    }

    // «У-8»: a pack written off to «Брак» opens the article again. A poll
    // answered after the event that reads something left drops the notice,
    // so it never says «не друкуємо» beside a list that offers the article.
    // A poll answered before it (one in flight while the labels printed)
    // still carries the old count and is not believed.
    const reopened =
        orderFull !== null &&
        orders.dataUpdatedAt > orderFull.at &&
        placed.some(
            (o) =>
                o.id === orderFull.orderId &&
                o.items.some((i) => i.battery_id === orderFull.batteryId && i.remaining > 0),
        );
    if (reopened) setOrderFull(null);

    // «ДР-6» (P-169): the table's labels as the server keeps them. Read once
    // shut, so the toggle stands whenever the table has a label (F1); every
    // half minute while the pane is open; and after every scan and print of
    // this table (`tableLabelsAll` below).
    const labelsWhere = `station:${code}`;
    const labels = useTableLabels(
        labelsWhere,
        (history) => productionApi.getTableLabels(code, history),
        chosenPane === 'batch' || (desk && deskPane === 'reprint'),
    );
    const invalidateLabels = () =>
        void queryClient.invalidateQueries({
            queryKey: productionKeys.tableLabelsAll(labelsWhere),
        });
    /** F1: the toggle stands for this page's run (F7's list) or any label of the table. */
    const hasReprints = batch !== null || tableHasLabels(labels.query.data);

    // «У-8»: only an order with something left to print opens the station on its tab.
    const defaultPick: PickTab =
        mode === 'order' || placed.some(hasPrintLeft) ? 'orders' : 'battery';
    let pane: AssemblyPane = chosenPane ?? (freeTile ? 'scan' : defaultPick);
    // «лише за замовленням» prints nothing without an order; a run that is gone has no list.
    if (pane === 'battery' && mode === 'order') pane = 'orders';
    if (pane === 'batch' && !hasReprints) pane = 'scan';
    // «Р-27w-1»: the desk keeps the list its product came from, whatever a
    // scan or a print did to the pane of today's frame.
    const pickTab: PickTab = desk
        ? mode === 'order'
            ? 'orders'
            : deskTab
        : pane === 'orders' || pane === 'battery'
          ? pane
          : defaultPick;

    let subject: RunSubject | null = null;
    if (pickTab === 'orders') {
        if (pickedOrder && pickedItem && !pickedFull) {
            subject = subjectOfOrderItem(pickedOrder, pickedItem);
        }
    } else if (!batteries.isPending && batteryPick !== '') {
        const row = batteries.data?.find((b) => b.id === batteryPick);
        if (row) subject = subjectOfBattery(row);
        else if (current && String(current.id) === batteryPick) subject = subjectOfCurrent(current);
    }

    const invalidateStation = () =>
        void queryClient.invalidateQueries({ queryKey: productionKeys.station(code) });

    // «ДР-2»: the table's unfinished run, asked on opening (D3) and at the
    // station's half-minute, so a run started from the phone or another
    // screen shows here as well.
    const tableRun = useQuery({
        queryKey: productionKeys.tableRun(code),
        queryFn: () => productionApi.getTableRun(code),
        refetchInterval: 30_000,
    });
    const openRunId = tableRun.data?.run_id ?? null;
    // Set during render, as `closeOrder` above is: the scan pane is where
    // the card stays once the run is over.
    if (openRunId !== null && openRunId !== followedId) {
        setFollowedId(openRunId);
        setPane('scan');
    }
    const runCtl = useLabelRun(
        stationRunTransport(code),
        followedId,
        tableRun.data?.run_id === followedId ? tableRun.data : null,
        () => {
            invalidateStation();
            invalidateLabels();
            void queryClient.invalidateQueries({ queryKey: productionKeys.tableRun(code) });
        },
    );
    const run: LabelRunView | null = runCtl.run;
    const runOpen = isOpenRun(run);
    // «ДР-4»: «Вийшли не всі» on the followed run. The reprint is a run of
    // its own, followed from its first answer like any other.
    const pick = useReprintPick(
        run,
        (id, first, last) => productionApi.reprintLabelRun(id, code, first, last),
        (view) => {
            queryClient.setQueryData(
                productionKeys.labelRun(stationRunTransport(code).where, view.run_id),
                view,
            );
            setFollowedId(view.run_id);
            setPane('scan');
            invalidateStation();
            invalidateLabels();
            void queryClient.invalidateQueries({ queryKey: productionKeys.tableRun(code) });
        },
    );
    // The open picker takes the work area as an undecided run does (R-D).
    const runBig = runOpen || pick.open;
    /**
     * «Р-27s» (P-176 D8): the finished run whose card a scan has since
     * folded. Once the packs of a printed run are being scanned, the batch
     * line under the work area carries that run, and the card above the last
     * scan only took its height: on 28.11.2026 it squeezed the scan's tile
     * until the batch line lay over it. A run that is printing or stopped is
     * never folded — it is the whole work area until it is decided.
     */
    const [foldedRun, setFoldedRun] = useState<number | null>(null);
    const runId = run?.run_id ?? null;
    const runCardShown = runId !== null && (runOpen || foldedRun !== runId);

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

    // «СК-20»: the flush's answer to a scan kept on this device, and the
    // run's rows that read «Очікує» while their scan is still held here.
    useOutboxAnswers(setFeedback);
    const outbox = useOutbox();

    const scan = useMutation({
        // «АУ-1»: the default holds the call while the device is offline, and the scan
        // would never reach `deliver`, which keeps it.
        networkMode: 'always',
        // «СК-20»: an unanswered scan is kept on this device and comes back
        // `queued`; only the server's refusal reaches `onError`.
        mutationFn: ({ serial }: { serial: string; seq: number; sitting: string }) =>
            deliver({ kind: 'scan', serial, workplace_code: code, source: 'station' }),
        // Hook-level callbacks, not per-call: React Query runs a per-call
        // onSuccess only for the latest mutate, and a burst of scans would
        // lose every answer but one.
        onSuccess: (delivery, { serial, seq, sitting: sentUnder }) => {
            // «Р-27r»: an answer whose sender has left is not the next person's.
            if (!isCurrent(sentUnder) || !isNewest(seq)) return;
            if (delivery.status === 'queued') {
                setFeedback(queuedFeedback(delivery.row));
                return;
            }
            // «Р-27p»: the printer's test label — the scanner works, nothing recorded.
            if (delivery.status === 'diagnostic') {
                setFeedback(diagnosticFeedback(serial, delivery.detail));
                return;
            }
            const { result } = delivery;
            const changedFrom = watchArticle(result);
            // The first pack of the run just printed gets one more look
            // against the model while the run is still one pack deep.
            const firstOfRun = firstPending.current?.has(result.unit.serial) ?? false;
            if (firstOfRun) firstPending.current = null;
            // «КЯ-13»: nobody at the table is said in amber, not as a credit.
            const kind = result.credited ? 'result' : 'unattributed';
            setFeedback({ kind, result, at: Date.now(), changedFrom, firstOfRun });
        },
        onError: (error, { serial, seq, sitting: sentUnder }) => {
            if (!isCurrent(sentUnder) || !isNewest(seq)) return;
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
            invalidateLabels();
            void queryClient.invalidateQueries({ queryKey: productionKeys.units(serials) });
        },
    });

    const defect = useFloorDefect({
        code,
        kind: 'assembly',
        lastSerial: lastSerialOf(feedback, lastScan),
        setFeedback,
        sitting,
    });

    const { fieldKeyDown, notice } = useWedgeScanner({
        enabled: true,
        notices: true,
        onScan: (serial) => {
            // A table sticker («О-4») and a badge («Т-1») are the station's
            // own business: the homing and seat hooks read the same burst,
            // and passing this one on would come back as the server's
            // malformed-serial refusal over a table that is working.
            if (isStationGesture(serial)) {
                // «Р-27w-1» W9: a badge or a sticker closes the desk's panes.
                if (desk) {
                    setDeskPane(null);
                    setProductShown(false);
                    if (defect.isOpen) defect.close();
                }
                return;
            }
            // «КЯ-1»: while «Брак» is open a scan names the pack in the
            // form; recording a stage on it would be the opposite of what
            // the person is doing.
            if (defect.isOpen) {
                defect.takeScan(serial);
                return;
            }
            // «ДР-4»: «Відсканувати останню цілу» waits for this scan.
            if (pick.takeScan(serial)) return;
            // «ДР-2»: scanning the label the stopped run asks about answers
            // «Так, ціла» — the card takes it, as «Брак» takes its pack.
            if (runCtl.takeScan(serial)) return;
            if (runId !== null && !runOpen) setFoldedRun(runId);
            // «Р-27w-1» W9: a scan closes the desk's panes and its product
            // card, and ends «До замовлень» on the batch.
            setDeskPane(null);
            setProductShown(false);
            setRestOnOrders(false);
            lastSent.current += 1;
            setPane('scan');
            scan.mutate({ serial, seq: lastSent.current, sitting });
        },
    });
    // «Р-27w-1» W5: the refused scan's card is the desk's body for 8 s or until a touch.
    const refusalHeld = useRefusalHold(feedback, notice);

    const create = useMutation({
        networkMode: 'always',
        mutationFn: (vars: {
            batteryId: number;
            quantity: number;
            /** The order the run is picked by, with what the notice needs to name it («У-8»). */
            order: { id: number; quantity: number; article: string } | null;
        }) =>
            productionApi.createUnits({
                workplace_code: code,
                battery_id: vars.batteryId,
                quantity: vars.quantity,
                ...(vars.order !== null ? { order_id: vars.order.id } : {}),
                // Whom this page drew. Somebody may have scanned themselves
                // onto the table while the picker was open, and the run would
                // otherwise land in their output instead of the assembler's.
                ...(view.binding ? { expected_worker_id: view.binding.worker_id } : {}),
                // «ДР-2»: answer at once; the run card follows the run.
                follow: true,
            }),
        onSuccess: (result, vars) => {
            // The next load's first offer, never its pick («СК-19»).
            rememberArticle(code, {
                id: result.battery.id,
                name: result.battery.name,
                displayName: result.battery.display_name,
                at: new Date().toISOString(),
            });
            setBatch(result);
            setReprints({});
            setOwed(result.unprinted);
            setNote(result.detail);
            firstPending.current = new Set(result.units.map(({ serial }) => serial));
            setRunCount((n) => n + 1);
            // «Р-27w-1»: the print ends the desk's product card and its panes.
            setProductShown(false);
            setDeskPane(null);
            setRestOnOrders(false);
            if (result.run) {
                // «ДР-2»: the card takes the run from here; the list of its
                // serials stays behind «Передрукувати» for a creased label.
                queryClient.setQueryData(
                    productionKeys.labelRun(`station:${code}`, result.run.run_id),
                    result.run,
                );
                setFollowedId(result.run.run_id);
                setPane('scan');
            } else {
                setPane('batch');
            }
            // «У-8»: this run printed the order's last labels of the article.
            const full =
                vars.order && result.order_left === 0
                    ? {
                          orderId: vars.order.id,
                          batteryId: result.battery.id,
                          article: result.battery.name,
                          quantity: vars.order.quantity,
                          at: Date.now(),
                      }
                    : null;
            setBatchFull(full);
            if (full) closeOrder(full);
        },
        onError: (error, vars) => {
            // «У-8»: the server says the article is already printed in full —
            // the same event as the poll's, and the card closes on it.
            if (vars.order && error instanceof ApiError && error.code === ORDER_ITEM_FULL) {
                closeOrder({
                    orderId: vars.order.id,
                    batteryId: vars.batteryId,
                    article: vars.order.article,
                    quantity: vars.order.quantity,
                    at: Date.now(),
                });
            }
        },
        onSettled: () => {
            invalidateStation();
            invalidateLabels();
            void queryClient.invalidateQueries({ queryKey: productionKeys.stationOrders(code) });
            // A refusal for an undecided run (`run_undecided`) means the
            // table holds one this page has not seen yet: ask for it.
            void queryClient.invalidateQueries({ queryKey: productionKeys.tableRun(code) });
        },
    });

    const pickOrderItem = (orderId: number, batteryId: number) => {
        create.reset();
        setOrderFull(null);
        setOrderPick({ orderId, batteryId });
    };
    const pickBattery = (id: string) => {
        create.reset();
        setOrderFull(null);
        setBatteryPick(id);
    };
    const dismiss = () => {
        create.reset();
        if (pickTab === 'orders') setOrderPick(null);
        else setBatteryPick('');
    };

    const finish = useMutation({
        networkMode: 'always',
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
        onSettled: () => {
            invalidateStation();
            invalidateLabels();
        },
    });

    const reprint = useMutation({
        networkMode: 'always',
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
        pickTab === 'orders'
            ? 'Виберіть позицію замовлення - тут відкриється картка з моделлю.'
            : 'Виберіть батарею зі списку - тут відкриється картка з моделлю.';

    /** A toggle in the actions row: pressed shows its view, pressed again goes back to the scan. */
    const toggle = (target: AssemblyPane) => setPane(pane === target ? 'scan' : target);

    // «У-8»: the notice in place of the card. Whether the whole order is
    // printed is read from the list as it stands, so a poll that brings the
    // order's other articles to 0 turns one notice into the other. The
    // closed article counts as printed: a newer poll that reads it open
    // has already dropped the notice above.
    const fullOrder = orderFull ? placed.find((o) => o.id === orderFull.orderId) : undefined;
    const wholeOrderPrinted =
        orderFull !== null &&
        (fullOrder === undefined ||
            fullOrder.items.every((i) => i.battery_id === orderFull.batteryId || i.remaining <= 0));
    /** Card «В-123», answer a: the plant's current product, offered by name — a tap is the pick. */
    const nextProduct =
        current && batteries.data?.some((b) => b.id === String(current.id)) ? current : null;
    const orderNotice =
        orderFull && pickTab === 'orders' && !subject ? (
            <section
                role="status"
                aria-label="Друк за замовленням закрито"
                className="flex shrink-0 flex-col gap-[1vmin] rounded-lg border border-line-strong bg-surface px-[2.5vmin] py-[2vmin]"
            >
                {wholeOrderPrinted ? (
                    <>
                        <h2 className="text-st-header font-semibold text-ink">
                            {`Замовлення № ${orderFull.orderId} закрито для друку`}
                        </h2>
                        <p className="text-st-body text-ink">
                            {`«${orderFull.article}»: надруковано всі ${count(orderFull.quantity)} шт. Більше за цим замовленням не друкуємо. Потрібно ще - зверніться до керівника зміни або старшого.`}
                        </p>
                        {mode === 'order' ? (
                            <p className="text-st-body text-ink">Виберіть наступне замовлення.</p>
                        ) : !current ? (
                            <p className="text-st-body text-ink">
                                Поточний виріб заводу не вибрано - зверніться до керівника зміни або
                                старшого.
                            </p>
                        ) : nextProduct ? (
                            <StationButton
                                tone="primary"
                                className="self-start"
                                onClick={() => {
                                    setPane('battery');
                                    pickBattery(String(nextProduct.id));
                                }}
                            >
                                {`Далі - поточний виріб заводу: «${nextProduct.name}»`}
                            </StationButton>
                        ) : null}
                    </>
                ) : (
                    <>
                        <h2 className="text-st-header font-semibold text-ink">
                            {`Замовлення № ${orderFull.orderId}: «${orderFull.article}» надруковано повністю`}
                        </h2>
                        <p className="text-st-body text-ink">
                            {`${count(orderFull.quantity)} з ${count(orderFull.quantity)}. У цьому замовленні ще є що друкувати - виберіть виріб зі списку.`}
                        </p>
                    </>
                )}
            </section>
        ) : null;

    /** Today's scan card: one element, mounted in whichever frame is up. */
    const scanFeedback = (
        <LastScanFeedback
            feedback={feedback}
            lastScan={lastScan}
            notice={notice}
            sitting={sitting}
            counters={
                view.binding
                    ? []
                    : [
                          {
                              label: `${eventStageLabel('assembled')} на цьому столі сьогодні`,
                              value: view.today.assembled,
                          },
                      ]
            }
            idle={pane === 'scan' && freeTile ? <LoginQrTile /> : undefined}
            foundAt="assembly"
            stage={view.effective_kind ?? view.workplace.station_kind}
        />
    );

    /** «Передрукувати» as today: the table's labels, the last run's rows, the remainder. */
    const reprintSection = (
        <section
            aria-label="Надруковані етикетки"
            className="flex h-full min-h-0 flex-1 flex-col gap-[1.5vmin] rounded-lg border border-line bg-surface px-[2.5vmin] py-[2vmin]"
        >
            {batch && (
                <div className="flex shrink-0 flex-wrap items-baseline justify-between gap-x-[3vmin] gap-y-[0.5vmin]">
                    <span className="overline">{`Надіслано на друк: ${batch.printer_label}`}</span>
                    <p className="text-st-body text-ink-muted">{batch.battery.name}</p>
                </div>
            )}
            {batchFull && (
                <p className="shrink-0 text-st-body font-semibold text-ink">
                    {`Останні етикетки замовлення № ${batchFull.orderId}: «${batchFull.article}» надруковано повністю - ${count(batchFull.quantity)} з ${count(batchFull.quantity)}.`}
                </p>
            )}

            {/* The whole sentence the server built: how many of how
                    many, what stopped, and what to do about it. */}
            {note && (
                <p role="status" className="shrink-0 text-st-body font-semibold text-warning">
                    {note}
                </p>
            )}
            {batch && owed.length > 0 && (
                <StationButton
                    className="shrink-0 self-start"
                    isLoading={finish.isPending}
                    onClick={() => finish.mutate(batch.run_id)}
                >
                    Надрукувати решту
                </StationButton>
            )}

            {/* «ДР-6»: the table's labels from the server. F7: a
                    server without them leaves this page's last run,
                    the list of before. */}
            <TableLabelsPane
                variant="station"
                labels={labels}
                search={(digits) => productionApi.searchTableLabels(code, digits)}
                reprint={(serial) => productionApi.reprint(serial, code)}
                onReprinted={invalidateStation}
                onPickRun={
                    runOpen
                        ? undefined
                        : (runId) => {
                              pick.show(runId);
                              setFoldedRun(null);
                              setFollowedId(runId);
                              setPane('scan');
                          }
                }
                isHeld={(serial) => outbox.rows.some((held) => held.serial === serial)}
                fieldKeyDown={fieldKeyDown}
                fallback={
                    batch ? (
                        <ul className="flex flex-col divide-y divide-line">
                            {batch.units.map(({ serial }) => {
                                const state = reprints[serial];
                                const busy = reprint.isPending && reprint.variables === serial;
                                const row = outbox.rows.some((held) => held.serial === serial)
                                    ? HELD_ROW
                                    : unitRow(serial, unitStates.data);
                                return (
                                    <li
                                        key={serial}
                                        className="flex flex-wrap items-center justify-between gap-x-[3vmin] gap-y-[0.5vmin] py-[1vmin]"
                                    >
                                        <span className="text-st-header font-semibold tnum text-ink">
                                            {serialForPeople(serial)}
                                        </span>
                                        {row.text && (
                                            <span
                                                className={`text-st-body ${UNIT_ROW_TONE[row.tone]}`}
                                            >
                                                {row.text}
                                            </span>
                                        )}
                                        {row.reprintable && (
                                            <StationButton
                                                size="header"
                                                aria-label={`Передрукувати ${serialForPeople(serial)}`}
                                                isLoading={busy}
                                                onClick={() => reprint.mutate(serial)}
                                            >
                                                Передрукувати
                                            </StationButton>
                                        )}
                                        {state && (
                                            <p
                                                role={state.ok ? 'status' : 'alert'}
                                                className={`basis-full text-st-body ${state.ok ? 'text-success' : 'font-semibold text-danger'}`}
                                            >
                                                {state.text}
                                            </p>
                                        )}
                                    </li>
                                );
                            })}
                        </ul>
                    ) : null
                }
            />
        </section>
    );

    if (desk) {
        const stageKind = view.effective_kind ?? view.workplace.station_kind;
        const ownPane: DeskPane | null = defect.isOpen ? 'defect' : deskPane;
        const body = deskBody({
            runOpen: runBig,
            refusalHeld,
            product: productShown && subject !== null,
            pane: ownPane,
            batchWaiting: (view.batch?.waiting ?? 0) > 0,
            restOnOrders,
        });
        /** A pane the person opens; pressed again, it closes. */
        const openPane = (target: DeskOwnPane) => {
            if (defect.isOpen) defect.close();
            setProductShown(false);
            setDeskPane((prev) => (prev === target ? null : target));
        };
        const closePane = () => setDeskPane(null);
        const showProduct = () => {
            setDeskPane(null);
            setRestOnOrders(false);
            setProductShown(true);
        };
        const otherProduct = () => {
            create.reset();
            setProductShown(false);
            setDeskPane(pickTab === 'battery' ? 'products' : null);
        };
        // The run this screen followed, once it is over: what the batch came from.
        // Read from `runCtl`: `isOpenRun` is a type guard, and `run` past it
        // narrows to never.
        const doneRun: LabelRunView | null = runOpen ? null : runCtl.run;
        const followedOrder = doneRun?.order_id
            ? placed.find((o) => o.id === doneRun.order_id)
            : undefined;
        const followedItem = followedOrder?.items.find((i) => i.battery_id === doneRun?.battery_id);
        const printedId = doneRun?.battery_id ?? tableLast?.id ?? null;
        const printedCard =
            printedId === null
                ? undefined
                : batteries.data?.find((b) => b.id === String(printedId));
        // Picture 05's «Друкувати ще»: the product in hand, or, on a screen
        // opened after the print, the batch's own: its order line while it
        // has labels left, else its article where the table may pick by one.
        const printAgain: (() => void) | null = subject
            ? showProduct
            : followedOrder && followedItem && followedItem.remaining > 0
              ? () => {
                    setDeskTab('orders');
                    pickOrderItem(followedOrder.id, followedItem.battery_id);
                    showProduct();
                }
              : printedCard && mode !== 'order'
                ? () => {
                      setDeskTab('battery');
                      pickBattery(printedCard.id);
                      showProduct();
                  }
                : null;
        const ordersMessage = orders.isPending
            ? 'Завантаження замовлень…'
            : !orders.data
              ? stationErrorText(orders.error)
              : placed.some(hasPrintLeft)
                ? null
                : mode === 'order'
                  ? 'Замовлень у роботі немає. Зверніться до бригадира.'
                  : 'Замовлень у роботі немає.';

        let content: ReactNode = null;
        let lead: ReactNode = null;
        switch (body) {
            case 'run':
                content = run ? (
                    <div className="flex min-h-0 flex-1 flex-col">
                        <LabelRunCard
                            control={{ ...runCtl, run }}
                            variant="station"
                            reprint={{ pick, canScan: true }}
                        />
                    </div>
                ) : null;
                break;
            case 'refusal':
                break;
            case 'product':
                content = subject ? (
                    <DeskProduct
                        key={`${subject.key}#${runCount}`}
                        subject={subject}
                        orderLine={
                            subject.order && pickedOrder && pickedItem
                                ? orderLeftLine(pickedOrder, pickedItem)
                                : null
                        }
                        cellsFrom={view.cells_from ?? null}
                        printing={create.isPending}
                        error={runError(
                            create.isError ? stationErrorText(create.error) : null,
                            view.printer,
                        )}
                        onPrint={(quantity) =>
                            create.mutate({
                                batteryId: subject.batteryId,
                                quantity,
                                order:
                                    subject.order && pickedItem
                                        ? {
                                              id: subject.order.id,
                                              quantity: pickedItem.quantity,
                                              article: subject.name,
                                          }
                                        : null,
                            })
                        }
                        onOther={otherProduct}
                        fieldKeyDown={fieldKeyDown}
                        stage={stageKind}
                        defaultRun={orders.data?.label_run_default_quantity}
                    />
                ) : null;
                break;
            case 'products':
                lead = (
                    <>
                        <DeskButton size="small" onClick={closePane}>
                            До замовлень
                        </DeskButton>
                        <h2 className="min-w-0 truncate text-dk-head font-semibold text-ink">
                            Оберіть виріб
                        </h2>
                    </>
                );
                content = (
                    <DeskProducts
                        batteries={batteries.data ?? []}
                        message={
                            batteries.isPending
                                ? 'Завантаження списку батарей…'
                                : !batteries.data
                                  ? stationErrorText(batteries.error)
                                  : batteries.data.length === 0
                                    ? 'Батарей у виробництві немає.'
                                    : null
                        }
                        currentId={current ? String(current.id) : null}
                        lastId={lastOffer ? String(lastOffer.id) : null}
                        onPick={(id) => {
                            setDeskTab('battery');
                            pickBattery(id);
                            showProduct();
                        }}
                    />
                );
                break;
            case 'reprint':
                content = (
                    <div className="flex min-h-0 flex-1 flex-col gap-[1.33vmin]">
                        <div className="flex h-dk-target shrink-0 items-center justify-between">
                            <h2 className="text-dk-title font-bold text-ink">Передрукувати</h2>
                            <DeskButton size="small" onClick={closePane}>
                                Закрити
                            </DeskButton>
                        </div>
                        {reprintSection}
                    </div>
                );
                break;
            case 'defect':
                content = (
                    <DeskDefect
                        serial={defect.serial}
                        setSerial={defect.setSerial}
                        lastSerial={lastSerialOf(feedback, lastScan)}
                        isPending={defect.isPending}
                        error={defect.error}
                        onSubmit={defect.submit}
                        onCancel={defect.close}
                        fieldKeyDown={fieldKeyDown}
                    />
                );
                break;
            case 'day':
                content = (
                    <DeskDay
                        key={view.binding?.worker_id ?? 0}
                        code={code}
                        view={view}
                        onClose={closePane}
                    />
                );
                break;
            case 'person':
                content = chrome ? (
                    <DeskPersonPane view={view} chrome={chrome} onClose={closePane} />
                ) : null;
                break;
            case 'after-print':
                content = view.batch ? (
                    <div className="flex min-h-0 flex-1 flex-col gap-[1.66vmin]">
                        <DeskAfterPrint
                            batch={view.batch}
                            asked={
                                doneRun
                                    ? { requested: doneRun.requested, printed: doneRun.printed }
                                    : null
                            }
                            article={doneRun?.battery_name ?? tableLast?.name ?? null}
                            color={printedCard?.color ?? null}
                            orderLine={
                                followedOrder && followedItem
                                    ? orderLeftLine(followedOrder, followedItem)
                                    : null
                            }
                        />
                        <div className="flex shrink-0 items-stretch gap-[1.66vmin]">
                            <DeskButton onClick={() => setRestOnOrders(true)}>
                                До замовлень
                            </DeskButton>
                            {doneRun && (
                                <DeskButton
                                    onClick={() => {
                                        pick.show(doneRun.run_id);
                                        setFoldedRun(null);
                                    }}
                                >
                                    Вийшли не всі
                                </DeskButton>
                            )}
                            {printAgain && (
                                <DeskButton tone="go" onClick={printAgain}>
                                    Друкувати ще
                                </DeskButton>
                            )}
                        </div>
                    </div>
                ) : null;
                break;
            case 'orders':
                content = (
                    <div className="flex min-h-0 flex-1 flex-col gap-[1.66vmin]">
                        {orderFull && !subject && (
                            <p
                                role="status"
                                className="shrink-0 text-dk-body font-semibold text-ink"
                            >
                                {wholeOrderPrinted
                                    ? `Замовлення № ${orderFull.orderId} закрито для друку: «${orderFull.article}», надруковано всі ${count(orderFull.quantity)} шт. Потрібно ще: зверніться до керівника зміни або старшого.`
                                    : `Замовлення № ${orderFull.orderId}: «${orderFull.article}» надруковано повністю. Виберіть інший виріб цього замовлення.`}
                            </p>
                        )}
                        <DeskOrders
                            orders={placed}
                            message={ordersMessage}
                            onPick={(order, item) => {
                                setDeskTab('orders');
                                pickOrderItem(order.id, item.battery_id);
                                showProduct();
                            }}
                        />
                        {(hasReprints || mode === 'both') && (
                            <div className="flex shrink-0 items-stretch gap-[1.66vmin]">
                                {hasReprints && (
                                    <DeskButton onClick={() => openPane('reprint')}>
                                        Передрукувати
                                    </DeskButton>
                                )}
                                <span className="flex-1" />
                                {mode === 'both' && (
                                    <DeskButton onClick={() => openPane('products')}>
                                        За виробом
                                    </DeskButton>
                                )}
                            </div>
                        )}
                    </div>
                );
                break;
        }

        return (
            <StationDesk
                view={view}
                lead={lead}
                body={content}
                feedback={scanFeedback}
                feedbackShown={body === 'refusal'}
                person={
                    <DeskPerson
                        view={view}
                        lastScan={lastScan}
                        clock={chrome?.clock ?? ''}
                        pane={
                            defect.isOpen
                                ? 'defect'
                                : deskPane === 'day' || deskPane === 'person'
                                  ? deskPane
                                  : null
                        }
                        onDefect={() => {
                            setDeskPane(null);
                            setProductShown(false);
                            defect.open();
                        }}
                        onDay={() => openPane('day')}
                        onCabinet={() => chrome?.openCabinet()}
                        onPerson={() => openPane('person')}
                    />
                }
            />
        );
    }

    return (
        <>
            <StationWorkArea view={view}>
                {/* The scan half. Since «П-1» this is the repeated action at
                    this bench, so it reads the way it does at welding and
                    soldering. Mounted under the other views too, only out of
                    sight: the tone and the flash of an answer are its
                    effects, and a card mounted afresh on every return would
                    play the last answer again. */}
                <div
                    className={
                        pane === 'scan' || runBig
                            ? 'flex h-full min-h-0 flex-1 flex-col gap-[2vmin]'
                            : 'hidden'
                    }
                >
                    {/* «ДР-2»: the run card — the whole work area while the
                        run prints or waits for a decision, above the last
                        scan once it is over. */}
                    {run && runCardShown && (
                        <div className={runBig ? 'flex min-h-0 flex-1 flex-col' : 'shrink-0'}>
                            <LabelRunCard
                                control={{ ...runCtl, run }}
                                variant="station"
                                reprint={{ pick, canScan: true }}
                            />
                        </div>
                    )}
                    <div className={runBig ? 'hidden' : 'h-full min-h-0 flex-1'}>
                        {scanFeedback}
                    </div>
                </div>

                {!runOpen && (pane === 'orders' || pane === 'battery') && (
                    <div className="flex h-full min-h-0 flex-1 flex-col gap-[2vmin]">
                        {/* «ПГ-1»: why the printer will not print, whole; over
                            an open confirm card it folds to one line («Р-27t»). */}
                        <PrinterNotReadyNotice printer={view.printer} />
                        {orderNotice}
                        {/* «Р-27»: the list until a run is picked, then the
                            card alone with room for its picture and its
                            ticks; «Ні, інший виріб» brings the list back. */}
                        <div
                            className={
                                subject
                                    ? 'hidden'
                                    : `flex min-h-0 flex-1 flex-col gap-[1.5vmin] ${STATION_SCROLL}`
                            }
                        >
                            {orders.isPending ? (
                                <p className="text-st-body text-ink-muted">
                                    Завантаження замовлень…
                                </p>
                            ) : pickTab === 'orders' ? (
                                orders.data ? (
                                    <>
                                        {/* A failed poll takes nothing from under the
                                            assembler: the list stays good to pick from. */}
                                        {orders.isError && (
                                            <LoadFailed
                                                quiet
                                                textClass="text-st-body"
                                                text={`Список замовлень не оновився, показано останній: ${stationErrorText(orders.error)}`}
                                                onRetry={() => void orders.refetch()}
                                                busy={orders.isFetching}
                                            />
                                        )}
                                        {placed.length === 0 ? (
                                            <p className="text-st-header text-ink-muted">
                                                {mode === 'order'
                                                    ? 'Замовлень у роботі немає - зверніться до бригадира.'
                                                    : 'Замовлень у роботі немає.'}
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
                                        {/* «Р-27x»: side by side in the actions row
                                            «За замовленням» and «За виробом» were
                                            taken for one another, so the rare one
                                            stands here, after the last order.
                                            «лише за замовленням» takes it away
                                            altogether: a button that is there and
                                            refuses is a door painted on a wall. */}
                                        {mode === 'both' && (
                                            <StationButton
                                                size="header"
                                                className="self-start"
                                                onClick={() => setPane('battery')}
                                            >
                                                Друк без замовлення
                                            </StationButton>
                                        )}
                                    </>
                                ) : (
                                    <LoadFailed
                                        textClass="text-st-body"
                                        text={stationErrorText(orders.error)}
                                        onRetry={() => void orders.refetch()}
                                    />
                                )
                            ) : (
                                <>
                                    <StationButton
                                        size="header"
                                        className="self-start"
                                        onClick={() => setPane('orders')}
                                    >
                                        Назад до замовлень
                                    </StationButton>
                                    {/* «СК-19»: two offers, and a tap on one is the pick.
                                        Neither is chosen for the assembler. */}
                                    <div className="flex flex-col gap-[1vmin]">
                                        <span className="overline">Оберіть виріб</span>
                                        {lastOffer && (
                                            <button
                                                type="button"
                                                aria-pressed={batteryPick === String(lastOffer.id)}
                                                className={`${CHOICE_BASE} ${batteryPick === String(lastOffer.id) ? CHOICE_ON : CHOICE_OFF}`}
                                                onClick={() => pickBattery(String(lastOffer.id))}
                                            >
                                                {`Останній на цьому столі: ${lastOffer.name} (${offerWhen(lastOffer.at)})`}
                                            </button>
                                        )}
                                        {current ? (
                                            <button
                                                type="button"
                                                aria-pressed={batteryPick === String(current.id)}
                                                className={`${CHOICE_BASE} ${batteryPick === String(current.id) ? CHOICE_ON : CHOICE_OFF}`}
                                                onClick={() => pickBattery(String(current.id))}
                                            >
                                                {`Поточний на заводі: ${current.name}`}
                                            </button>
                                        ) : (
                                            <p className="text-st-body text-warning">
                                                Поточний виріб не вибрано. Виберіть батарею зі
                                                списку або попросіть керівника зміни встановити
                                                поточну.
                                            </p>
                                        )}
                                    </div>

                                    {batteries.isPending ? (
                                        <p className="text-st-body text-ink-muted">
                                            Завантаження списку батарей…
                                        </p>
                                    ) : batteries.data ? (
                                        <>
                                            {batteries.isError && (
                                                <LoadFailed
                                                    quiet
                                                    textClass="text-st-body"
                                                    text={`Список батарей не оновився, показано останній: ${stationErrorText(batteries.error)}`}
                                                    onRetry={() => void batteries.refetch()}
                                                    busy={batteries.isFetching}
                                                />
                                            )}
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
                                        </>
                                    ) : (
                                        <LoadFailed
                                            textClass="text-st-body"
                                            text={stationErrorText(batteries.error)}
                                            onRetry={() => void batteries.refetch()}
                                        />
                                    )}
                                </>
                            )}
                        </div>

                        <div className={subject ? 'min-h-0 min-w-0 flex-1' : 'shrink-0'}>
                            {subject ? (
                                <RunConfirmCard
                                    key={`${subject.key}#${runCount}`}
                                    subject={subject}
                                    printing={create.isPending}
                                    error={runError(
                                        create.isError ? stationErrorText(create.error) : null,
                                        view.printer,
                                    )}
                                    onPrint={(quantity) =>
                                        create.mutate({
                                            batteryId: subject.batteryId,
                                            quantity,
                                            order:
                                                subject.order && pickedItem
                                                    ? {
                                                          id: subject.order.id,
                                                          quantity: pickedItem.quantity,
                                                          article: subject.name,
                                                      }
                                                    : null,
                                        })
                                    }
                                    onDismiss={dismiss}
                                    fieldKeyDown={fieldKeyDown}
                                    printSlot={printSlot}
                                    stage={view.effective_kind ?? view.workplace.station_kind}
                                    defaultRun={orders.data?.label_run_default_quantity}
                                />
                            ) : orderNotice ? null : (
                                <p className="rounded-lg border border-line bg-surface px-[2.5vmin] py-[3vmin] text-st-header text-ink-muted">
                                    {pickHint}
                                </p>
                            )}
                        </div>
                    </div>
                )}

                {!runOpen && pane === 'batch' && reprintSection}

                {/* «Р-27»: the table's last print job under whatever the
                    work area shows, while somebody holds the table. */}
                {view.binding && <BatchPanel batch={view.batch} />}
            </StationWorkArea>

            <div className={STATION_ACTIONS}>
                {/* «КЯ-1»: a bad pack picked up here is put aside here, with
                    the same weight as the testing bench's «Брак». «Р-27n»
                    (P-165 D6): only while somebody holds the table. */}
                {view.binding && <DefectButton armed={defect.isOpen} onClick={defect.open} />}
                {defect.dialog}
                {/* The confirmation card puts its print button here, so the
                    run is printed from the row every other action is in. */}
                <span ref={setPrintSlot} className="contents" />
                {/* «СК-19»: with nothing picked the print button is still in
                    its place, disabled, and says why under itself. */}
                {!runOpen && (pane === 'orders' || pane === 'battery') && !subject && (
                    <div className="flex flex-col gap-[0.5vmin]">
                        <StationButton
                            size="header"
                            className="grow"
                            disabled
                            aria-describedby="station-print-reason"
                        >
                            Друкувати етикетки
                        </StationButton>
                        <p id="station-print-reason" className="text-st-body text-ink-muted">
                            Оберіть виріб - нічого не вибрано
                        </p>
                    </div>
                )}
                <div className="ml-auto flex flex-wrap gap-[1.5vmin]">
                    {/* «ДР-2»: a table with an open run decides it first. */}
                    <StationButton
                        aria-pressed={pane === 'orders'}
                        disabled={runOpen}
                        onClick={() => toggle('orders')}
                    >
                        Замовлення
                    </StationButton>
                    {hasReprints && (
                        <StationButton
                            aria-pressed={pane === 'batch'}
                            disabled={runOpen}
                            onClick={() => toggle('batch')}
                        >
                            Передрукувати
                        </StationButton>
                    )}
                </div>
            </div>
        </>
    );
}
