/**
 * The premium's sentences («ПР-2», P-85), out of the strings the server sends.
 *
 * The server sends every amount and percent as a decimal string («1612.00»,
 * «108.4», «1.30») and the reasons as finished Ukrainian sentences; nothing
 * here computes a premium. These helpers only write the numbers the way the
 * floor reads them — the comma, the money formatter, the sign — so the footer
 * on the person page and the line in the list cannot disagree.
 */

import type {
    PremiumDay,
    PremiumPeriod,
    PremiumPersonRow,
    PremiumReceipt,
} from '@/api/premium.api';
import { formatStartDate } from '@/lib/date';
import { money, signedMoney } from '@/lib/money';
import { compareWorkers } from '@/lib/roles';

/** «108.4» → «108,4»: the comma a Ukrainian figure is written with. */
export function comma(decimal: string): string {
    return decimal.replace('.', ',');
}

/** «108,4 %», or a dash when the server had no percent to give. */
export function percentText(decimal: string | null): string {
    return decimal === null ? '-' : `${comma(decimal)} %`;
}

/** «1 612 ₴» out of «1612.00». */
export function moneyOf(decimal: string): string {
    return money(Number(decimal));
}

/** «+1 240 ₴» / «−430 ₴» out of «1240.00» / «-430.00». */
export function signedOf(decimal: string): string {
    return signedMoney(Number(decimal));
}

/** «08.11» — the Kyiv day of a receipt's timestamp, as the list writes a date. */
export function dayOf(timestamp: string): string {
    return formatStartDate(timestamp.slice(0, 10));
}

/**
 * The person page's footer: «Період 01–07.11: 108,4 % · база +1 240 ₴ · × 1,30 = 1 612 ₴».
 *
 * Below «Премія від» there is no premium, so the line stops at the base; the
 * button's reason says what that means. Null with no counted day: there is
 * no percent to state.
 */
export function footerLine(
    period: Pick<PremiumPeriod, 'span' | 'percent' | 'base' | 'coefficient' | 'amount'>,
): string | null {
    if (period.span === null || period.percent === null) return null;
    const head = `Період ${period.span}: ${percentText(period.percent)} · база ${signedOf(period.base)}`;
    if (period.amount === null) return head;
    return `${head} · × ${comma(period.coefficient)} = ${moneyOf(period.amount)}`;
}

/** «Виплатити премію 1 612 ₴» when it may be paid; the bare verb otherwise. */
export function payLabel(period: Pick<PremiumPeriod, 'payable' | 'amount'>): string {
    return period.payable && period.amount !== null
        ? `Виплатити премію ${moneyOf(period.amount)}`
        : 'Виплатити премію';
}

/** A day's percent cell: the day's own, or the defects found on a day with no output. */
export function dayPercentText(day: PremiumDay): string {
    if (day.kind === 'debit') {
        return day.debit_percent === null ? '-' : `${comma(day.debit_percent)} %`;
    }
    return percentText(day.percent);
}

/** «01–07.11 · 1 612 ₴ · 108,4 % · 5 дн.» — one receipt, its money first. */
export function receiptHead(receipt: PremiumReceipt): string {
    return `${receipt.span} · ${moneyOf(receipt.amount)} · ${percentText(receipt.percent)} · ${receipt.days_count} дн.`;
}

/** «виплачено 08.11, Іваненко» / «анульовано 09.11, Іваненко: не той день». */
export function receiptStatus(receipt: PremiumReceipt): string {
    if (!receipt.live && receipt.voided_at) {
        const by = receipt.voided_by ? `, ${receipt.voided_by}` : '';
        const why = receipt.void_reason ? `: ${receipt.void_reason}` : '';
        return `анульовано ${dayOf(receipt.voided_at)}${by}${why}`;
    }
    const by = receipt.paid_by ? `, ${receipt.paid_by}` : '';
    return `виплачено ${dayOf(receipt.paid_at)}${by}`;
}

/** The list's order: «посада → прізвище → id» (invariant 28), never the money. */
export function orderPeople(rows: PremiumPersonRow[]): PremiumPersonRow[] {
    return [...rows].sort((a, b) =>
        compareWorkers(
            { id: a.worker_id, full_name: a.full_name, spec_order: a.spec_order },
            { id: b.worker_id, full_name: b.full_name, spec_order: b.spec_order },
        ),
    );
}

export const COEFFICIENT_INVALID = 'Коефіцієнт премії - від 1,00 до 3,00';
export const THRESHOLD_INVALID =
    '«Премія від» - від 100 до 200 % норми. Введіть ціле число відсотків';

/** «1,30» or «1.3» as the server's «1.30»; null when it is not a coefficient. */
export function readCoefficient(typed: string): string | null {
    const text = typed.trim().replace(',', '.');
    if (!/^\d+(\.\d{1,2})?$/.test(text)) return null;
    const value = Number(text);
    return value >= 1 && value <= 3 ? value.toFixed(2) : null;
}

/** «105» as 105; null outside 100..200 or with anything but digits. */
export function readThreshold(typed: string): number | null {
    const text = typed.trim();
    if (!/^\d+$/.test(text)) return null;
    const value = Number(text);
    return value >= 100 && value <= 200 ? value : null;
}
