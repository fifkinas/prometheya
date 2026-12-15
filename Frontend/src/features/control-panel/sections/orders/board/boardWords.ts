import type { Order, OrderItem } from '@/api/orders.api';
import type { Trend, TrendCounts } from '@/api/orderInsight.api';
import { STAGE_LOOK, type BarStage } from '@/features/production/stageColors';
import { daysInRange, formatFullDate } from '@/lib/date';
import { plural } from '@/lib/plural';

import { isOverdue } from '../words';
import { etaShort, orderStages } from './boardRows';

/** What a row of the board says beside its counts («ЗВ-9», «ЗВ-13»): in words and in colour. */

export type Tone = 'success' | 'warning' | 'danger' | 'muted';
export interface Said {
    text: string;
    tone: Tone;
}

export const TONE_TEXT: Record<Tone, string> = {
    success: 'font-semibold text-success',
    warning: 'font-semibold text-warning',
    danger: 'font-semibold text-danger',
    muted: 'text-ink-muted',
};

/** «31.12.2026» and under it whether the plant makes it: the server's date against the term. */
export function termWords(
    order: Pick<Order, 'due_date' | 'eta' | 'status'>,
    today: string,
): { date: string | null; state: Said | null } {
    const due = order.due_date;
    const date = due ? formatFullDate(due) : null;
    if (due && isOverdue(order, today)) {
        const late = daysInRange(due, today) - 1;
        return {
            date,
            state: {
                text: `прострочено на ${late} ${plural(late, 'день', 'дні', 'днів')}`,
                tone: 'danger',
            },
        };
    }
    const { eta } = order;
    const text = etaShort(eta);
    if (!eta || text === null) return { date, state: null };
    if (eta.state === 'done') return { date, state: { text, tone: 'success' } };
    if (eta.state === 'unknown') return { date, state: { text, tone: 'warning' } };
    if (!due) return { date, state: { text, tone: 'muted' } };
    return {
        date,
        state:
            eta.at <= due
                ? { text: `${text}, встигаємо`, tone: 'success' }
                : { text: `${text}, не встигаємо`, tone: 'danger' },
    };
}

/**
 * Under «Залишилось»: what is owed (still to make plus the shelf, i.e. not yet
 * sent) stands on the shelf already, or its term is gone.
 */
export function leftWords(order: Order, owed: number, shelf: number, today: string): Said | null {
    if (owed <= 0) return null;
    if (shelf >= owed) return { text: 'готово, можна везти', tone: 'success' };
    return isOverdue(order, today) ? { text: 'прострочено', tone: 'danger' } : null;
}

/** The counts of several lines as one: every row stands against the same moments. */
export function sumCounts(parts: readonly TrendCounts[]): TrendCounts | undefined {
    const [first] = parts;
    if (!first) return undefined;
    const sum = (pick: (one: TrendCounts) => number) =>
        parts.reduce((total, one) => total + pick(one), 0);
    return {
        now: sum((one) => one.now),
        prev: sum((one) => one.prev),
        prev_whole: sum((one) => one.prev_whole),
        last_worked: first.last_worked && {
            date: first.last_worked.date,
            count: sum((one) => one.last_worked?.count ?? 0),
            whole: sum((one) => one.last_worked?.whole ?? 0),
        },
    };
}

export const orderTrend = (trend: Trend | undefined, order: number): TrendCounts | undefined =>
    trend?.orders.find((one) => one.order_id === order);

/** One article of one order; by the battery where an older list names no item. */
export function lineTrend(
    trend: Trend | undefined,
    order: number,
    item: Pick<OrderItem, 'item_id' | 'battery_id'>,
): TrendCounts | undefined {
    return trend?.orders
        .find((one) => one.order_id === order)
        ?.items.find((one) =>
            item.item_id === undefined
                ? one.battery_id === item.battery_id
                : one.item_id === item.item_id,
        );
}

export interface LegendKey {
    mark: { stage: BarStage } | { tone: 'shipped' | 'idle' };
    word: string;
}

/**
 * The key to the bars on screen: the stages some order ticks, in the line's
 * order. Packs past the last stage stand on the shelf, and the key says so
 * where every order shown ends on the same one.
 */
export function boardLegend(orders: readonly Order[]): LegendKey[] {
    const routes = orders.map(orderStages);
    const ticked = new Set(routes.flat());
    const lasts = new Set(routes.map((route) => route.at(-1)));
    const last = lasts.size === 1 ? routes[0]?.at(-1) : undefined;
    const stages = (Object.keys(STAGE_LOOK) as BarStage[]).filter((stage) => ticked.has(stage));
    return [
        ...stages.map((stage) => ({
            mark: { stage },
            word: `${STAGE_LOOK[stage].word}${stage === last ? ', на полиці' : ''}`,
        })),
        { mark: { tone: 'shipped' }, word: 'відправлено' },
        { mark: { tone: 'idle' }, word: 'не розпочато' },
    ];
}
