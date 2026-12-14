import type { Trend, TrendCounts } from '@/api/orderInsight.api';

/** The trend as `services/order_insight.py` answers it («ЗВ-13»): Monday, 14:05 in Kyiv. */

export function trendCounts(over: Partial<TrendCounts> = {}): TrendCounts {
    return {
        now: 775,
        prev: 0,
        prev_whole: 0,
        last_worked: { date: '2026-12-12', count: 731, whole: 1310 },
        ...over,
    };
}

const SPANS: Record<Trend['period'], Trend['spans']> = {
    day: {
        now: { from: '2026-12-14T00:00:00+02:00', to: '2026-12-14T14:05:00+02:00' },
        prev: { from: '2026-12-13T00:00:00+02:00', to: '2026-12-13T14:05:00+02:00' },
        prev_whole: { from: '2026-12-13T00:00:00+02:00', to: '2026-12-14T00:00:00+02:00' },
    },
    week: {
        now: { from: '2026-12-14T00:00:00+02:00', to: '2026-12-14T14:05:00+02:00' },
        prev: { from: '2026-12-07T00:00:00+02:00', to: '2026-12-07T14:05:00+02:00' },
        prev_whole: { from: '2026-12-07T00:00:00+02:00', to: '2026-12-14T00:00:00+02:00' },
    },
    month: {
        now: { from: '2026-12-01T00:00:00+02:00', to: '2026-12-14T14:05:00+02:00' },
        prev: { from: '2026-11-01T00:00:00+02:00', to: '2026-11-14T14:05:00+02:00' },
        prev_whole: { from: '2026-11-01T00:00:00+02:00', to: '2026-12-01T00:00:00+02:00' },
    },
};

export function trend(over: Partial<Trend> = {}): Trend {
    const period = over.period ?? 'day';
    return { period, spans: SPANS[period], plant: trendCounts(), orders: [], ...over };
}
