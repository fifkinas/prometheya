import { Boxes, Flame, PackageCheck, Zap, type LucideIcon } from 'lucide-react';
import type { UseQueryResult } from '@tanstack/react-query';

import type { Order } from '@/api/orders.api';
import type { ProductionToday } from '@/api/overview.api';
import { kyivClock } from '@/features/control-panel/sections/production/kyivClock';
import type { BarStage } from '@/features/production/stageColors';

import { listOf } from './listOf';

/**
 * The words and number formats the cards of «Огляд» share — kept out of the
 * component files so each of those exports components only (fast refresh).
 */

/** «214» at arm's length: the plant's digit grouping, no decimals. */
export const count = (n: number): string => n.toLocaleString('uk-UA');

/** «1,8 %»: one decimal, the comma the plant writes. */
export const percent = (n: number): string =>
    `${n.toLocaleString('uk-UA', { maximumFractionDigits: 1, minimumFractionDigits: 0 })} %`;

/** «08.11» from «2026-11-08»: the card has no room for the year. */
export const dayMonth = (iso: string): string => `${iso.slice(8, 10)}.${iso.slice(5, 7)}`;

export interface Stage {
    key: keyof ProductionToday & BarStage;
    word: string;
    icon: LucideIcon;
    /** The station kind whose seated tables are «за столами» for this stage. */
    kind: string | null;
}

/** The floor's order, the words the retired wall display and the mock-up used. */
export const STAGES: readonly Stage[] = [
    { key: 'assembled', word: 'Зібрано', icon: Boxes, kind: 'assembly' },
    { key: 'welded', word: 'Зварено', icon: Zap, kind: 'welding' },
    { key: 'soldered', word: 'Спаяно', icon: Flame, kind: 'soldering' },
    { key: 'ready', word: 'Готово', icon: PackageCheck, kind: null },
];

/** The articles of an order, once each. */
export const articlesOf = (order: Pick<Order, 'items'>): string =>
    [...new Set(listOf(order.items).map((item) => item.article))].join(', ');

/** The nearest due date first, the undated last; the number breaks a tie. */
export function byDue(a: Order, b: Order): number {
    if (a.due_date !== b.due_date) {
        if (a.due_date === null) return 1;
        if (b.due_date === null) return -1;
        return a.due_date.localeCompare(b.due_date);
    }
    return a.id - b.id;
}

/** Lines the phone shows before «ще N»: the approved picture's three. */
export const PHONE_LINES = 3;

/** The first `limit` entries and how many are left behind them. */
export function visibleChanges<T>(
    entries: readonly T[],
    limit: number,
): { shown: T[]; more: number } {
    return { shown: entries.slice(0, limit), more: Math.max(0, entries.length - limit) };
}

/**
 * What a card says about a read that failed. With an earlier answer still in
 * the cache the card keeps drawing it and names its hour; with none it says
 * the read failed, and offers to ask again.
 */
export function readFailure(
    query: Pick<UseQueryResult, 'isError' | 'data' | 'dataUpdatedAt'>,
    what: string,
): { stale: string | null; failed: string | null } {
    if (!query.isError) return { stale: null, failed: null };
    if (query.data !== undefined && query.dataUpdatedAt > 0) {
        const at = kyivClock(new Date(query.dataUpdatedAt).toISOString());
        return { stale: `Сервер не відповів - показано дані на ${at}`, failed: null };
    }
    return { stale: null, failed: `Сервер не відповів: ${what} не прочитано.` };
}
