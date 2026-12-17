import type {
    BatteryCard,
    BatteryColor,
    CurrentBattery,
    StationBattery,
    StationOrder,
    StationOrderItem,
} from '@/api/production.api';

/**
 * What a run of labels is about, whichever tab picked it («У-4», 02.10.2026).
 *
 * «За замовленням» and «За виробом» arrive at the same card: the article, what
 * the bench can check by hand, the picture, and — when an order picked it —
 * the order and what it still needs. The card never asks which tab it came
 * from; it reads this.
 */
export interface RunSubject {
    /** Unique per pick, so the card is drawn afresh — ticks cleared — on every open. */
    key: string;
    batteryId: number;
    name: string;
    displayName: string | null;
    cellCode: string | null;
    series: number | null;
    parallel: number | null;
    media: BatteryCard['media'] | null;
    order: { id: number; remaining: number } | null;
    /** The article's colour for the band («Ж-8»); absent on an old card. */
    color?: BatteryColor | null;
    /** «НЛ-3a»: the server's sentence when the name may not fit the table's roll. */
    fitWarning?: string | null;
}

/** The route's own ceiling (`quantity: 1..200`); one roll of labels is less. */
export const MAX_UNITS = 200;

/**
 * «ДР-7»: what a run by order offers first when the plant's setting has not
 * arrived (an older server, or the orders still loading) — the setting's own
 * default, never the 200 ceiling.
 */
export const DEFAULT_RUN_QUANTITY = 10;

export function subjectOfBattery(battery: StationBattery): RunSubject {
    return {
        key: `battery:${battery.id}`,
        batteryId: Number(battery.id),
        name: battery.name,
        displayName: battery.display_name,
        cellCode: battery.cell_code,
        series: battery.cells_series ?? null,
        parallel: battery.cells_parallel ?? null,
        media: battery.media ?? null,
        order: null,
        color: battery.color ?? null,
        fitWarning: battery.fit_warning ?? null,
    };
}

/**
 * The plant's current battery when the list does not carry it (a card taken
 * out of production after the foreman set it): the article alone, and the
 * card then asks for the one tick it can.
 */
export function subjectOfCurrent(current: CurrentBattery): RunSubject {
    return {
        key: `battery:${current.id}`,
        batteryId: current.id,
        name: current.name,
        displayName: current.display_name,
        cellCode: null,
        series: null,
        parallel: null,
        media: null,
        order: null,
        color: current.color ?? null,
    };
}

export function subjectOfOrderItem(order: StationOrder, item: StationOrderItem): RunSubject {
    const card = item.battery;
    return {
        key: `order:${order.id}:${item.battery_id}`,
        batteryId: item.battery_id,
        name: card?.name ?? item.article,
        displayName: card?.display_name ?? null,
        cellCode: card?.cell_code ?? null,
        series: card?.cells_series ?? null,
        parallel: card?.cells_parallel ?? null,
        media: card?.media ?? null,
        order: { id: order.id, remaining: item.remaining },
        color: card?.color ?? null,
        fitWarning: item.fit_warning ?? null,
    };
}

/**
 * «У-8»: an order with something left to print — the orders the picker offers
 * and the station's default tab counts. One printed in full stays in work until
 * its last truck, with nothing in it for an assembly table.
 */
export function hasPrintLeft(order: StationOrder): boolean {
    return order.items.some((item) => item.remaining > 0);
}

/**
 * The quantity a card opens with («ДР-7», P-176 D5): by order, the plant's
 * setting held to what the order still needs — an order with 11 774 left
 * offers 10, one with 4 left offers 4 — and at least one. Without an order,
 * one. More can always be typed, up to `MAX_UNITS`.
 */
export function defaultQuantity(subject: RunSubject, setting?: number | null): number {
    if (!subject.order) return 1;
    const offer = setting ?? DEFAULT_RUN_QUANTITY;
    return Math.max(1, Math.min(offer, subject.order.remaining, MAX_UNITS));
}

/** The Ukrainian plural of a count: one, a few (2–4), many. */
function plural(n: number, one: string, few: string, many: string): string {
    const tens = n % 100;
    const units = n % 10;
    if (tens >= 11 && tens <= 14) return many;
    if (units === 1) return one;
    if (units >= 2 && units <= 4) return few;
    return many;
}

/** «Друкувати 1 етикетку», «… 3 етикетки», «… 12 етикеток» — the accusative after the verb. */
export const labelsAfterVerb = (n: number): string => plural(n, 'етикетку', 'етикетки', 'етикеток');

/** «Підтвердіть 2 пункти вище». */
export const pointsWord = (n: number): string => plural(n, 'пункт', 'пункти', 'пунктів');

const cellsWord = (n: number): string => plural(n, 'комірка', 'комірки', 'комірок');

/** «1 500» with the plant's non-breaking thousands. */
export const count = (n: number): string => n.toLocaleString('uk-UA');

/** «08.10» from an ISO date. */
export const dayMonth = (iso: string): string => `${iso.slice(8, 10)}.${iso.slice(5, 7)}`;

/**
 * The facts the assembler ticks before the button prints («У-4a»).
 *
 * One row per fact the card really has, each something a hand can disprove in
 * a second: the code on the box of cells, the count of the holder, the look
 * of the thing. A card that names neither a cell nor a scheme
 * («Без артикула», «Р-3») has one row — the article itself — so the button
 * is never pressed unread.
 */
export function checkRows(subject: RunSubject): string[] {
    const rows: string[] = [];
    if (subject.cellCode) rows.push(`Комірки на столі - ${subject.cellCode}`);
    if (subject.series && subject.parallel) {
        const total = subject.series * subject.parallel;
        rows.push(`Холдер - ${subject.series}S${subject.parallel}P, ${total} ${cellsWord(total)}`);
    }
    if (rows.length === 0) rows.push(`Виріб - ${subject.name}`);
    if (subject.media?.model3d) rows.push('Виріб на вигляд як модель');
    else if (subject.media?.photo) rows.push('Виріб на вигляд як на фото');
    return rows;
}
