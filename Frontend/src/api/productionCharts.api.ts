import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

/**
 * The norm balance («КЯ-5») and «Графіки» («КЯ-6»), as
 * `services/norm_balance.py` and `services/production_charts.py` answer them.
 *
 * The balance is Σ (the day's percent − 100) over the counted days no live
 * receipt has settled: a short day is made up on a good one until the days
 * are paid. Every number here is the server's; the screens only say it.
 */

export const NormBalanceSummarySchema = z.object({
    worker_id: z.number().int(),
    /** Σ Δ % over the unpaid counted days; null when none had a norm. */
    balance_percent: z.number().nullable(),
    /** The same in days: −40 % reads «−0,4 дня». */
    balance_days: z.number().nullable(),
    /** In units of the dominant article; null without one. */
    balance_units: z.number().int().nullable(),
    unit_article: z.string().nullable(),
    unit_task: z.string().nullable(),
    /** The first unpaid counted day — the balance runs from it. */
    since: z.string().nullable(),
    unpaid_days: z.number().int(),
    paid_days: z.number().int(),
    /** The server's own sentence, «−0,4 дня ≈ −9 шт PRO-6S3P». */
    text: z.string().nullable(),
});
export type NormBalanceSummary = z.infer<typeof NormBalanceSummarySchema>;

/** The person's own phone: the window's balance (null when silent). */
export const OwnNormBalanceSchema = NormBalanceSummarySchema.extend({
    window_start: z.string(),
});
export type OwnNormBalance = z.infer<typeof OwnNormBalanceSchema>;

export const NormBalanceDaySchema = z.object({
    date: z.string(),
    paid: z.boolean(),
    source: z.enum(['scans', 'foreman']),
    percent: z.number(),
    delta_percent: z.number(),
    tasks: z.array(
        z.object({
            task: z.string(),
            percent: z.number().nullable(),
            articles: z.array(
                z.object({
                    battery_name: z.string(),
                    count: z.number().int(),
                    norm: z.number().int().nullable(),
                    delta_units: z.number().int().nullable(),
                }),
            ),
        }),
    ),
});
export type NormBalanceDay = z.infer<typeof NormBalanceDaySchema>;

export const PersonNormBalanceSchema = NormBalanceSummarySchema.extend({
    start: z.string(),
    end: z.string(),
    days: z.array(NormBalanceDaySchema),
});
export type PersonNormBalance = z.infer<typeof PersonNormBalanceSchema>;

export const BoardNormBalanceSchema = z.object({
    start: z.string(),
    end: z.string(),
    people: z.array(NormBalanceSummarySchema),
});
export type BoardNormBalance = z.infer<typeof BoardNormBalanceSchema>;

export const OUTPUT_STAGES = ['assembled', 'welded', 'soldered', 'tested_ok'] as const;
export type OutputStage = (typeof OUTPUT_STAGES)[number];

export const ProductionChartsSchema = z.object({
    start: z.string(),
    end: z.string(),
    output_by_day: z.array(
        z.object({
            date: z.string(),
            assembled: z.number().int(),
            welded: z.number().int(),
            soldered: z.number().int(),
            tested_ok: z.number().int(),
        }),
    ),
    norm_by_person_by_day: z.array(
        z.object({
            worker_id: z.number().int(),
            full_name: z.string(),
            post_label: z.string().nullable(),
            output: z.number().int(),
            /** One of the eight with the most scans: drawn as a line. */
            top: z.boolean(),
            days: z.array(z.object({ date: z.string(), percent: z.number() })),
        }),
    ),
    defects_by_reason: z.array(
        z.object({ reason: z.string().nullable(), count: z.number().int() }),
    ),
    defects_by_producer: z.object({
        people: z.array(
            z.object({
                worker_id: z.number().int(),
                full_name: z.string(),
                count: z.number().int(),
            }),
        ),
        unattributed: z.number().int(),
    }),
    /** The seven-day counters of «СК-2», whatever the period («КЯ-6b» switches the source). */
    refusals_by_day: z.object({
        available: z.boolean(),
        start: z.string(),
        end: z.string(),
        days: z.array(
            z.object({
                date: z.string(),
                total: z.number().int(),
                by_reason: z.record(z.string(), z.number().int()),
            }),
        ),
    }),
    tempo_by_article_by_week: z.array(
        z.object({
            battery_id: z.number().int(),
            battery_name: z.string(),
            stage: z.enum(['assembled', 'welded', 'soldered', 'testing']),
            n: z.number().int(),
            points: z.array(
                z.object({
                    week: z.string(),
                    median_seconds: z.number(),
                    n: z.number().int(),
                }),
            ),
        }),
    ),
    reworks_by_week: z.array(z.object({ week: z.string(), count: z.number().int() })),
});
export type ProductionCharts = z.infer<typeof ProductionChartsSchema>;

interface Envelope {
    status: string;
    data: unknown;
}

const BASE = '/api/v1/production';

export const productionChartsApi = {
    personNormBalance: async (
        workerId: number,
        start: string,
        end: string,
    ): Promise<PersonNormBalance> => {
        const res = await api.get<Envelope>(`${BASE}/people/${workerId}/norm-balance`, {
            params: { start, end },
        });
        return validate(PersonNormBalanceSchema, res.data, 'production/person-norm-balance');
    },

    boardNormBalance: async (date: string): Promise<BoardNormBalance> => {
        const res = await api.get<Envelope>(`${BASE}/people/norm-balance`, { params: { date } });
        return validate(BoardNormBalanceSchema, res.data, 'production/board-norm-balance');
    },

    charts: async (start: string, end: string): Promise<ProductionCharts> => {
        const res = await api.get<Envelope>(`${BASE}/charts`, { params: { start, end } });
        return validate(ProductionChartsSchema, res.data, 'production/charts');
    },
};
