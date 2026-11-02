import { z } from 'zod';

import { api } from '@/api/client';
import { PersonRefusalsSchema } from '@/api/refusals.schema';
import { validate, validateList } from '@/api/validate';

/**
 * Productivity over a period («У-3», «У-3b», 02.10.2026), as
 * `services/productivity.py` answers it: a person × a stage family, never a
 * person × a post, because people change trades.
 */

export const WorkStageSchema = z.enum(['assembled', 'welded', 'soldered', 'testing']);
export type WorkStage = z.infer<typeof WorkStageSchema>;

export const ProductivityStageSchema = z.object({
    stage: WorkStageSchema,
    packs: z.number().int(),
    days: z.number().int(),
    packs_a_day: z.number(),
    /** The median of the range, each day timed on its own; null under two intervals. */
    tempo: z.object({ median_seconds: z.number(), n: z.number().int() }).nullable(),
    /** Σ of the days' norm fractions; null where the stage has no norm. */
    norm_days: z.number().nullable(),
});
export type ProductivityStage = z.infer<typeof ProductivityStageSchema>;

export const ProductivityPersonSchema = z.object({
    /** Null on a row the reader may not name («M2-21a»): a hidden person's output, masked. */
    worker_id: z.number().int().nullable(),
    full_name: z.string(),
    post_label: z.string().nullable(),
    stages: z.array(ProductivityStageSchema),
});
export type ProductivityPerson = z.infer<typeof ProductivityPersonSchema>;

export const PersonProductivitySchema = ProductivityPersonSchema.extend({
    start: z.string(),
    end: z.string(),
    /** A day without a scan is absent, never a row of zeros. */
    days: z.array(z.object({ date: z.string(), packs: z.record(z.string(), z.number().int()) })),
    defects_made: z.number().int(),
    /** The scans the stations refused this person over the period («КЯ-2»). */
    refusals: PersonRefusalsSchema.optional(),
});
export type PersonProductivity = z.infer<typeof PersonProductivitySchema>;

interface Envelope {
    status: string;
    data: unknown;
}

const BASE = '/api/v1/production/people';

export const productivityApi = {
    people: async (start: string, end: string): Promise<ProductivityPerson[]> => {
        const res = await api.get<Envelope>(`${BASE}/productivity`, { params: { start, end } });
        return validateList(ProductivityPersonSchema, res.data ?? [], 'productivity');
    },

    person: async (workerId: number, start: string, end: string): Promise<PersonProductivity> => {
        const res = await api.get<Envelope>(`${BASE}/${workerId}/productivity`, {
            params: { start, end },
        });
        return validate(PersonProductivitySchema, res.data, 'productivity/person');
    },

    downloadPeople: (start: string, end: string) =>
        api.download(`${BASE}/productivity`, `Продуктивність_${start}_${end}.xlsx`, {
            params: { start, end, format: 'xlsx' },
        }),

    downloadPerson: (workerId: number, name: string, start: string, end: string) =>
        api.download(`${BASE}/${workerId}/productivity`, `${name}_${start}_${end}.xlsx`, {
            params: { start, end, format: 'xlsx' },
        }),
};
