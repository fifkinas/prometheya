import type {
    ScanEvent,
    StationDay,
    StationDayRow,
    StationOrder,
    StationOrderItem,
    StationView,
} from '@/api/production.api';
import { plural } from '@/lib/plural';
import { SERIAL_RE, serialForPeople, shortSerial } from '@/lib/serial';

import { count, dayMonth, labelsAfterVerb, pointsWord, type RunSubject } from '../runSubject';
import { decimalUk } from '../stationDayText';

/*
 * «Р-27w-1» (P-217): the assembly desk's words, kept apart from its
 * components so the zero states and the rows can be tested as plain
 * functions. No long dash anywhere: a range is «2873-2892».
 */

const KYIV_HM = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    hour: '2-digit',
    minute: '2-digit',
});

/** «11:52» in Kyiv from an ISO time; '' for a time that does not parse. */
export function hm(iso: string): string {
    const at = new Date(iso);
    return Number.isNaN(at.getTime()) ? '' : KYIV_HM.format(at);
}

/** A label number as a person reads it, without the sign: «2808». */
function digits(serial: string): string {
    return SERIAL_RE.test(serial) && /[1-9]/.test(serial) ? shortSerial(serial) : serial;
}

/** The zero state of the day block: said, never drawn as «0» or «0 %». */
export const NOTHING_YET = 'Сьогодні ще нічого не зроблено';

/**
 * W7: the day block's big figure - the packs the person assembled today,
 * with the words every other screen counts them by. `null` when the server
 * does not send it (an older server): the block then draws no figure.
 */
export function dayFigure(
    day: StationDay | null | undefined,
): { value: string; words: string } | { zero: string } | null {
    const assembled = day?.assembled;
    if (assembled === null || assembled === undefined) return null;
    if (assembled === 0) return { zero: NOTHING_YET };
    return { value: count(assembled), words: 'зібрано сьогодні' };
}

/**
 * W0: the norm's lines, only when the server sends a percent. Assembly has
 * none today (the owner, 07.11.2026), so this is null there and lights up by
 * itself the day a norm exists.
 */
export function normLines(
    day: StationDay | null | undefined,
): { percent: number; text: string; left: string | null } | null {
    const percent = day?.percent ?? null;
    if (percent === null) return null;
    const remaining = day?.remaining ?? null;
    return {
        percent,
        text: `${decimalUk(percent)} % норми`,
        left: remaining ? `До норми ${count(remaining.count)} шт` : null,
    };
}

/** The person's last action at this table: the print or the scan, whichever came later. */
export function lastAction(
    view: StationView,
    lastScan: ScanEvent | null,
): { time: string; text: string } | null {
    const since = view.binding ? hm(view.binding.bound_at) : '';
    const batch = view.batch;
    const print =
        batch && batch.printed > 0 && batch.printed_at >= since
            ? {
                  time: batch.printed_at,
                  text: `друк, ${count(batch.printed)} ${plural(batch.printed, 'етикетка', 'етикетки', 'етикеток')}`,
              }
            : null;
    const scan = lastScan
        ? { time: hm(lastScan.scanned_at), text: `зібрано, ${serialForPeople(lastScan.serial)}` }
        : null;
    if (print && scan) return scan.time >= print.time ? scan : print;
    return print ?? scan;
}

/** «Замовлення № 2, ВІМСАП» - the order as its rows and lines name it. */
function orderName(order: StationOrder): string {
    const customer = order.customer.trim();
    return customer ? `Замовлення № ${order.id}, ${customer}` : `Замовлення № ${order.id}`;
}

/** The order row's second line: «Замовлення № 2, ВІМСАП, до 31.12». */
export function orderRowLine(order: StationOrder): string {
    return order.due_date
        ? `${orderName(order)}, до ${dayMonth(order.due_date)}`
        : orderName(order);
}

/** Under the product's band: «Замовлення № 2, ВІМСАП, залишилось 18 317 з 20 500». */
export function orderLeftLine(order: StationOrder, item: StationOrderItem): string {
    return `${orderName(order)}, залишилось ${count(item.remaining)} з ${count(item.quantity)}`;
}

/** The orders printed in full, one quiet line: «Замовлення № 1, № 5 надруковано повністю». */
export function printedOrdersLine(ids: readonly number[]): string | null {
    if (ids.length === 0) return null;
    return `Замовлення ${ids.map((id) => `№ ${id}`).join(', ')} надруковано повністю`;
}

/** «1-5 з 8». */
export function pageRange(from: number, to: number, total: number): string {
    return from === to ? `${from} з ${total}` : `${from}-${to} з ${total}`;
}

/** «Ще 3 замовлення», «Ще 5 замовлень». */
export function moreOrders(n: number): string {
    return `Ще ${count(n)} ${plural(n, 'замовлення', 'замовлення', 'замовлень')}`;
}

/** «Ще 12 виробів». */
export function moreProducts(n: number): string {
    return `Ще ${count(n)} ${plural(n, 'виріб', 'вироби', 'виробів')}`;
}

const cellsWord = (n: number): string => plural(n, 'комірка', 'комірки', 'комірок');

/**
 * The facts ticked before the print (picture 03), the card's own rows in the
 * desk's words: «Комірки на столі: EVE50E», «Холдер: 8S4P, 32 комірки».
 * The same facts as `runSubject.checkRows`, one row per fact the card has.
 */
export function deskCheckRows(subject: RunSubject): string[] {
    const rows: string[] = [];
    if (subject.cellCode) rows.push(`Комірки на столі: ${subject.cellCode}`);
    if (subject.series && subject.parallel) {
        const total = subject.series * subject.parallel;
        rows.push(`Холдер: ${subject.series}S${subject.parallel}P, ${total} ${cellsWord(total)}`);
    }
    if (rows.length === 0) rows.push(`Виріб: ${subject.name}`);
    if (subject.media?.model3d) rows.push('Виріб на вигляд як модель');
    else if (subject.media?.photo) rows.push('Виріб на вигляд як на фото');
    return rows;
}

/** The print button while rows are unticked: «Підтвердіть ще 2 пункти». */
export function confirmLeft(n: number): string {
    return `Підтвердіть ще ${n} ${pointsWord(n)}`;
}

/** «Друкувати 10 етикеток». */
export function printWords(n: number): string {
    return `Друкувати ${count(n)} ${labelsAfterVerb(n)}`;
}

/** W6: the defect button follows the choice. */
export function defectWords(reason: string | null): string {
    return reason ? `Записати брак: ${reason}` : 'Записати брак без причини';
}

/** One row of «Мій день» in words: the time, what happened, the article or reason, how much. */
export interface DayRowWords {
    time: string;
    what: string;
    detail: string | null;
    amount: string | null;
}

function minutesBetween(from: string, to: string | null): number | null {
    if (!to) return null;
    const ms = new Date(to).getTime() - new Date(from).getTime();
    return Number.isFinite(ms) && ms >= 0 ? Math.round(ms / 60_000) : null;
}

function joined(...parts: (string | null)[]): string | null {
    const kept = parts.filter((part): part is string => part !== null && part !== '');
    return kept.length > 0 ? kept.join(', ') : null;
}

/**
 * W8: the words of a row of the person's day. The server sends the facts;
 * the station names them. A row from another table names that table.
 */
export function dayRowWords(row: StationDayRow): DayRowWords {
    const where = row.other_table && row.table_code ? `стіл ${row.table_code}` : null;
    // `article` is the card's article («PRO-8S4P-…», picture 13); the display
    // name only stands in for a card without one.
    const article = row.article ?? row.battery_name;
    const time = hm(row.at);
    switch (row.kind) {
        case 'run': {
            const first = row.first_number ? digits(row.first_number) : null;
            const last = row.last_number ? digits(row.last_number) : null;
            const numbers = first && last && first !== last ? `${first}-${last}` : first;
            return {
                time,
                what: numbers ? `Друк № ${numbers}` : 'Друк',
                detail: joined(article, where),
                amount:
                    row.count === null
                        ? null
                        : `${count(row.count)} ${plural(row.count, 'етикетка', 'етикетки', 'етикеток')}`,
            };
        }
        case 'scans':
            return {
                time,
                what: 'Зібрано',
                detail: joined(article, where),
                amount: row.count === null ? null : `${count(row.count)} шт`,
            };
        case 'defect':
            return {
                time,
                what: row.first_number ? `Брак № ${digits(row.first_number)}` : 'Брак',
                detail: joined(row.reason ?? 'без причини', where),
                amount: null,
            };
        case 'break': {
            const minutes = minutesBetween(row.at, row.until);
            return {
                time,
                what: 'Перерва',
                detail: null,
                amount: minutes === null ? null : `${minutes} хв`,
            };
        }
        case 'seat_in':
            return { time, what: 'Вхід за стіл', detail: where, amount: null };
        case 'seat_out':
            return { time, what: 'Стіл звільнено', detail: where, amount: null };
    }
}

/** «1-6», «7-12»: which rows of the day are on screen, counted from the newest. */
export function feedRange(offset: number, shown: number): string {
    if (shown <= 1) return String(offset + 1);
    return `${offset + 1}-${offset + shown}`;
}
