import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

/**
 * A worker's own печатні counters, shown in the phone cabinet.
 *
 * The backend substitutes the string "-" for a zero count, so every numeric
 * field is a union — that is not a modelling accident worth "fixing" on this
 * side, it is what the shop floor sees on the label counter.
 */
const CountSchema = z.union([z.number(), z.string()]);

export const WorkerStatsSchema = z.object({
    today: CountSchema,
    last_active: CountSchema,
    week_avg: CountSchema,
    trends: z.object({
        vs_last_active: z.number().nullable(),
        vs_week_avg: z.number().nullable(),
    }),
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
