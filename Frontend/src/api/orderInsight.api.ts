import { z } from 'zod';

import { CatalogMediaSchema } from '@/api/catalog.api';
import { api } from '@/api/client';
import { EtaStageCodeSchema, StockAnswerSchema } from '@/api/orders.api';
import { validate } from '@/api/validate';
import { BatteryColorSchema } from '@/lib/batteryColor';

/**
 * The trend beside an order and the page of one battery («ЗВ-13», «ЗВ-14»),
 * as `services/order_insight.py` answers them.
 *
 * Nothing is estimated on either side: a block the plant has no scans for
 * comes with `data: null` and a code in `why`, and `sections/orders/insight/`
 * says it in words.
 */

export type TrendPeriod = 'day' | 'week' | 'month';

/** The last day the plant worked: what it had by this clock time, and by the end. */
const LastWorkedSchema = z.object({
    date: z.string(),
    count: z.number().int(),
    whole: z.number().int(),
});

export const TrendCountsSchema = z.object({
    now: z.number().int(),
    /** The period before, cut at the same moment of it. */
    prev: z.number().int(),
    prev_whole: z.number().int(),
    /** One day for every row, and of the `day` period only; null when none in two weeks. */
    last_worked: LastWorkedSchema.nullable(),
});
export type TrendCounts = z.infer<typeof TrendCountsSchema>;

const SpanSchema = z.object({ from: z.string(), to: z.string() });

export const TrendSpansSchema = z.object({
    now: SpanSchema,
    prev: SpanSchema,
    prev_whole: SpanSchema,
});
export type TrendSpans = z.infer<typeof TrendSpansSchema>;

export const TrendSchema = z.object({
    period: z.enum(['day', 'week', 'month']),
    spans: TrendSpansSchema,
    plant: TrendCountsSchema,
    orders: z.array(
        TrendCountsSchema.extend({
            order_id: z.number().int(),
            items: z.array(
                TrendCountsSchema.extend({
                    item_id: z.number().int(),
                    battery_id: z.number().int(),
                    article: z.string(),
                }),
            ),
        }),
    ),
});
export type Trend = z.infer<typeof TrendSchema>;

/** Why a block, or one line of it, has nothing to show. */
export const WhyCodeSchema = z.enum([
    'not_ordered',
    'no_scans',
    'few_scans',
    'no_norm',
    'norm_hidden',
    'no_scrap',
    'no_bom',
    'no_right',
]);
export type WhyCode = z.infer<typeof WhyCodeSchema>;

const block = <S extends z.ZodType>(data: S) =>
    z.object({ data: data.nullable(), why: WhyCodeSchema.nullable() });

const TotalsSchema = z.object({
    ordered: z.number().int(),
    ready: z.number().int(),
    sent: z.number().int(),
    on_shelf: z.number().int(),
    left: z.number().int(),
});

const BatteryOrderSchema = TotalsSchema.extend({
    order_id: z.number().int(),
    order_number: z.string().nullable(),
    customer: z.string(),
    external_number: z.string().nullable(),
    due_date: z.string().nullable(),
    item_id: z.number().int(),
    /** The order's own ticked stages, each with the packs past it. */
    stages: z.array(z.object({ stage: z.string(), word: z.string(), count: z.number().int() })),
});
export type BatteryOrder = z.infer<typeof BatteryOrderSchema>;

const TempoStageSchema = z.object({
    stage: EtaStageCodeSchema,
    scans: z.number().int(),
    per_hour: z.number().nullable(),
    seconds: z.number().nullable(),
    why: WhyCodeSchema.nullable(),
    norm: z.number().nullable(),
    norm_why: WhyCodeSchema.nullable(),
});
export type TempoStage = z.infer<typeof TempoStageSchema>;

const BatteryPersonSchema = z.object({
    /** Null: scans nobody stood behind, or of a card that has been deleted. */
    worker_id: z.number().int().nullable(),
    full_name: z.string().nullable(),
    post_label: z.string().nullable(),
    stages: z.array(z.object({ stage: z.string(), packs: z.number().int() })),
});
export type BatteryPerson = z.infer<typeof BatteryPersonSchema>;

export const BatteryInsightSchema = z.object({
    at: z.string(),
    card: z.object({
        id: z.number().int(),
        article: z.string(),
        display_name: z.string().nullable(),
        color: BatteryColorSchema.nullable(),
        cell_code: z.string().nullable(),
        is_active: z.boolean().nullable(),
        media: CatalogMediaSchema,
    }),
    orders: block(z.object({ orders: z.array(BatteryOrderSchema), totals: TotalsSchema })),
    tempo: block(z.object({ days: z.number().int(), stages: z.array(TempoStageSchema) })),
    made: block(
        z.object({
            today: z.number().int(),
            yesterday_same_time: z.number().int(),
            /** Seven calendar days, the oldest first, today the last. */
            days: z.array(z.object({ date: z.string(), count: z.number().int() })),
        }),
    ),
    scrap: block(
        z.object({
            days: z.number().int(),
            defects: z.number().int(),
            total: z.number().int(),
            share: z.number().nullable(),
            reasons: z.array(z.object({ reason: z.string().nullable(), count: z.number().int() })),
        }),
    ),
    /** The order check's own answer, asked for one pack. */
    stock: block(StockAnswerSchema),
    people: block(z.array(BatteryPersonSchema)),
});
export type BatteryInsight = z.infer<typeof BatteryInsightSchema>;

interface Envelope {
    data: unknown;
}

const BASE = '/api/v1/order-insight';

export const orderInsightApi = {
    /** Packs ready for their own order: this period so far against the one before. */
    trend: async (period: TrendPeriod): Promise<Trend> => {
        const res = await api.get<Envelope>(`${BASE}/trend`, { params: { period } });
        return validate(TrendSchema, res.data, 'order-insight/trend');
    },

    battery: async (batteryId: number): Promise<BatteryInsight> => {
        const res = await api.get<Envelope>(`${BASE}/battery/${batteryId}`);
        return validate(BatteryInsightSchema, res.data, 'order-insight/battery');
    },
};
