import type { Order, OrderFilter } from '@/api/orders.api';
import { daysBeforeISO } from '@/lib/date';

import { kyivClock, kyivDate } from '../../production/kyivClock';
import { CANCEL_KIND_WORDS, pieces } from '../words';

/**
 * The closed lists of «Замовлення» in words («ЗВ-9»): how an order ended, what
 * of it did not leave, who and when. Every number is the server's; a fact the
 * server did not send (an older answer) is left out, never guessed.
 */

export type ClosedPeriod = 'week' | 'month' | 'year' | 'all' | 'custom';

export const PERIOD_OPTIONS: readonly { id: ClosedPeriod; label: string }[] = [
    { id: 'week', label: 'Тиждень' },
    { id: 'month', label: 'Місяць' },
    { id: 'year', label: 'Рік' },
    { id: 'all', label: 'Весь час' },
    { id: 'custom', label: 'Свій період' },
];

const DAYS: Record<'week' | 'month' | 'year', number> = { week: 7, month: 30, year: 365 };

/** What the closed lists are searched by; kept by the tab while an order is open. */
export interface ClosedSearch {
    q: string;
    period: ClosedPeriod;
    /** Of «Свій період», YYYY-MM-DD; an end left empty is open. */
    from: string | null;
    to: string | null;
}

/** The period's days, today the last of them; a custom one is whatever was typed. */
export function periodRange(
    { period, from, to }: Pick<ClosedSearch, 'period' | 'from' | 'to'>,
    today: string,
): Pick<OrderFilter, 'date_from' | 'date_to'> {
    if (period === 'all') return {};
    if (period === 'custom') {
        return { ...(from ? { date_from: from } : {}), ...(to ? { date_to: to } : {}) };
    }
    return { date_from: daysBeforeISO(today, DAYS[period] - 1), date_to: today };
}

/** «14.12.2026 о 14:20, Мельник Олег». */
export const whenWho = (at: string | null | undefined, who: string | null | undefined): string =>
    [at ? `${kyivDate(at)} о ${kyivClock(at)}` : null, who || null].filter(Boolean).join(', ');

const sum = (order: Order, pick: 'shipped' | 'ready'): number =>
    order.items.reduce((total, item) => total + (item[pick] ?? 0), 0);

/** «1 920 з 2 010»: what left, of what was ordered. */
export const sentWords = (order: Order): string =>
    `${pieces(sum(order, 'shipped'))} з ${pieces(order.total)}`;

/** «140 з 500»: what was made of a cancelled order. */
export const madeWords = (order: Order): string =>
    `${pieces(sum(order, 'ready'))} з ${pieces(order.total)}`;

const unsent = (order: Order): number =>
    (order.unsent ?? []).reduce((total, line) => total + line.quantity, 0);

/** How a shipped order was closed: everything left, or by hand and with what short. */
export function closedHow(order: Order): {
    text: string;
    tone: 'success' | 'ink';
    short: string | null;
} {
    if (!order.closed_short) {
        return { text: 'відвантажено все', tone: 'success', short: null };
    }
    const left = unsent(order);
    return {
        text: `закрито вручну${order.close_reason ? `: ${order.close_reason}` : ''}`,
        tone: 'ink',
        short: left > 0 ? `не відвантажено ${pieces(left)}` : null,
    };
}

/**
 * Why an order was cancelled: the kind's words, and what the person typed
 * beside it. A listed kind with nothing typed stores its own words as the
 * reason, so they are said once.
 */
export function cancelledWhy(order: Order): { kind: string | null; reason: string } {
    const kind = order.cancel_kind ? CANCEL_KIND_WORDS[order.cancel_kind] : null;
    const reason = order.cancel_reason?.trim() ?? '';
    return { kind, reason: reason === kind ? '' : reason };
}

/** The archive's «Чим закінчилось», one line for either ending. */
export function endedWords(order: Order): string {
    if (order.status === 'cancelled') {
        const { kind, reason } = cancelledWhy(order);
        const why = kind === null || (order.cancel_kind === 'other' && reason) ? reason : kind;
        return [why || 'скасовано', order.cancelled_at ? kyivDate(order.cancelled_at) : null]
            .filter(Boolean)
            .join(', ');
    }
    const how = closedHow(order);
    return [how.text, order.shipped_at ? kyivDate(order.shipped_at) : null]
        .filter(Boolean)
        .join(how.tone === 'success' ? ' ' : ', ');
}

/** «в архіві з 14.12.2026, Керівник зміни». */
export const archivedWords = (order: Order): string =>
    [
        `в архіві${order.archived_at ? ` з ${kyivDate(order.archived_at)}` : ''}`,
        order.archived_by_name || null,
    ]
        .filter(Boolean)
        .join(', ');
