import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

/**
 * A worker's own print counters, shown in the phone cabinet.
 *
 * The backend substitutes the string "-" for a zero count, so every numeric
 * field is a union — that is not a modelling accident worth "fixing" on this
 * side, it is what the shop floor sees on the label counter.
 */
const CountSchema = z.union([z.number(), z.string()]);

/**
 * What the shift credited, as opposed to what came off a printer.
 *
 * `state` is the same three-way the control panel uses: «unmarked» is a state
 * of its own and not a kind of absence — before the foreman fills the shift in,
 * nobody has decided about this person yet, which is what every morning looks
 * like.
 *
 * No money here, deliberately. Rates and payroll stay with the accounting
 * office; hours and pieces are facts a worker can check the same day.
 */
export const WorkSummarySchema = z.object({
    today: z.object({
        state: z.enum(['present', 'absent', 'unmarked']),
        hours: z.number(),
        minutes: z.number(),
        absence_reason: z.string().nullable(),
        pieces: z.number(),
    }),
    month: z.object({
        days: z.number(),
        hours: z.number(),
        minutes: z.number(),
        pieces: z.number(),
    }),
});
export type WorkSummary = z.infer<typeof WorkSummarySchema>;

export const WorkerStatsSchema = z.object({
    today: CountSchema,
    last_active: CountSchema,
    week_avg: CountSchema,
    trends: z.object({
        vs_last_active: z.number().nullable(),
        vs_week_avg: z.number().nullable(),
    }),
    work: WorkSummarySchema,
});
export type WorkerStats = z.infer<typeof WorkerStatsSchema>;

export const statsApi = {
    getWorkerStats: async (workerCode: string): Promise<WorkerStats> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/stats/${encodeURIComponent(workerCode)}`,
        );
        return validate(WorkerStatsSchema, res.data, 'stats/worker');
    },
};
